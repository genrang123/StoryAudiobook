"""Regression tests for JsonMachineSettings atomic persistence, rollback, and concurrency."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any
from unittest.mock import patch

import pytest

from story_audiobook.json_types import is_dict
from story_audiobook.web.config import (
    WEB_SETTINGS_FILENAME,
    JsonMachineSettings,
    update_machine_settings,
)


def _read_disk_settings(path: Path) -> dict[str, str]:
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    assert is_dict(payload)
    assert payload["version"] == 1
    settings = payload["settings"]
    assert is_dict(settings)
    return {str(k): str(v) for k, v in settings.items()}


def _leftover_tmp_files(settings_path: Path) -> list[Path]:
    return sorted(settings_path.parent.glob(f".{settings_path.name}.*.tmp"))


def test_failed_set_many_replace_preserves_committed_state_and_allows_retry(tmp_path: Path) -> None:
    settings_path = tmp_path / WEB_SETTINGS_FILENAME
    store = JsonMachineSettings(settings_path)
    store.set_many(
        {
            "quick/base_url": "https://api.example/v1",
            "quick/model": "good-model",
            "tts/engine": "vieneu",
        }
    )

    with patch("os.replace", side_effect=OSError("simulated replace failure")):
        with pytest.raises(OSError, match="simulated replace failure"):
            store.set_many(
                {"quick/model": "rejected-model", "quick/mode": "full"},
                removals=("tts/engine",),
            )

    # Last committed state must remain intact both in memory and on disk.
    assert store.value("quick/model") == "good-model"
    assert store.contains("quick/mode") is False
    assert store.value("tts/engine") == "vieneu"
    assert store.snapshot() == {
        "quick/base_url": "https://api.example/v1",
        "quick/model": "good-model",
        "tts/engine": "vieneu",
    }
    assert _read_disk_settings(settings_path) == store.snapshot()
    assert _leftover_tmp_files(settings_path) == []

    # A subsequent unrelated save must NOT persist the earlier rejected mutation.
    store.setValue("readiness/ffmpeg_verified", "ffmpeg-sig-1")
    expected_after_unrelated = {
        "quick/base_url": "https://api.example/v1",
        "quick/model": "good-model",
        "readiness/ffmpeg_verified": "ffmpeg-sig-1",
        "tts/engine": "vieneu",
    }
    assert store.snapshot() == expected_after_unrelated
    assert _read_disk_settings(settings_path) == expected_after_unrelated

    # Retrying the intended mutation once replacement succeeds commits cleanly.
    store.set_many({"quick/model": "retried-model"})
    assert store.value("quick/model") == "retried-model"
    assert _read_disk_settings(settings_path)["quick/model"] == "retried-model"
    assert _leftover_tmp_files(settings_path) == []


def test_failed_set_value_and_remove_preserve_committed_state(tmp_path: Path) -> None:
    settings_path = tmp_path / WEB_SETTINGS_FILENAME
    store = JsonMachineSettings(settings_path)
    store.set_many({"quick/model": "stable-model", "tts/engine": "vieneu"})

    # Failed setValue must roll back / never expose uncommitted state.
    with patch("os.replace", side_effect=OSError("replace denied on setValue")):
        with pytest.raises(OSError, match="replace denied on setValue"):
            store.setValue("quick/model", "rejected-single")

    assert store.value("quick/model") == "stable-model"
    assert _read_disk_settings(settings_path) == {
        "quick/model": "stable-model",
        "tts/engine": "vieneu",
    }
    assert _leftover_tmp_files(settings_path) == []

    # Failed remove must keep the key in memory and on disk.
    with patch("os.replace", side_effect=OSError("replace denied on remove")):
        with pytest.raises(OSError, match="replace denied on remove"):
            store.remove("quick/model")

    assert store.contains("quick/model") is True
    assert store.value("quick/model") == "stable-model"
    assert _read_disk_settings(settings_path) == {
        "quick/model": "stable-model",
        "tts/engine": "vieneu",
    }
    assert _leftover_tmp_files(settings_path) == []

    # Unrelated write after both failures keeps the committed key intact.
    store.setValue("tts/engine", "kokoro")
    assert _read_disk_settings(settings_path) == {
        "quick/model": "stable-model",
        "tts/engine": "kokoro",
    }

    # Retry remove succeeds cleanly.
    store.remove("quick/model")
    assert store.contains("quick/model") is False
    assert _read_disk_settings(settings_path) == {"tts/engine": "kokoro"}
    assert _leftover_tmp_files(settings_path) == []


def test_temp_file_fsync_failure_cleans_up_temp_and_preserves_state(tmp_path: Path) -> None:
    settings_path = tmp_path / WEB_SETTINGS_FILENAME
    store = JsonMachineSettings(settings_path)
    store.setValue("quick/model", "committed-v1")

    with patch("os.fsync", side_effect=OSError("simulated fsync disk full")):
        with pytest.raises(OSError, match="simulated fsync disk full"):
            update_machine_settings(store, {"quick/model": "failed-v2", "quick/mode": "quick"})

    assert store.snapshot() == {"quick/model": "committed-v1"}
    assert _read_disk_settings(settings_path) == {"quick/model": "committed-v1"}
    assert _leftover_tmp_files(settings_path) == []

    # Retry succeeds and leaves no temporary artifacts.
    update_machine_settings(store, {"quick/model": "committed-v2"})
    assert store.snapshot() == {"quick/model": "committed-v2"}
    assert _read_disk_settings(settings_path) == {"quick/model": "committed-v2"}
    assert _leftover_tmp_files(settings_path) == []


def test_legacy_migration_preserved_across_failed_write_and_read_creates_no_lock(
    tmp_path: Path,
) -> None:
    settings_path = tmp_path / "lib" / WEB_SETTINGS_FILENAME
    lock_path = settings_path.parent / f".{settings_path.name}.lock"
    legacy_data = {
        "quick/base_url": "https://legacy.example/v1",
        "quick/model": "legacy-model",
    }
    store = JsonMachineSettings(settings_path, legacy_reader=lambda: legacy_data)

    assert store.migrated_from_legacy is True
    assert store.value("quick/model") == "legacy-model"
    assert store.contains("quick/base_url") is True
    assert store.snapshot() == legacy_data
    assert not settings_path.exists()
    assert not lock_path.exists()

    # Failed first write must preserve migrated values in memory and keep JSON absent.
    with patch("os.replace", side_effect=OSError("disk unavailable")):
        with pytest.raises(OSError, match="disk unavailable"):
            store.set_many({"quick/model": "rejected-first-write"})

    assert store.migrated_from_legacy is True
    assert store.snapshot() == legacy_data
    assert not settings_path.exists()
    assert _leftover_tmp_files(settings_path) == []

    # Unrelated write later persists migrated defaults plus only the successful write.
    store.setValue("tts/engine", "kokoro")
    expected = {
        "quick/base_url": "https://legacy.example/v1",
        "quick/model": "legacy-model",
        "tts/engine": "kokoro",
    }
    assert store.snapshot() == expected
    assert _read_disk_settings(settings_path) == expected

    # Reading an existing file creates no lock file if absent.
    lock_path.unlink(missing_ok=True)
    reloaded = JsonMachineSettings(settings_path, legacy_reader=lambda: legacy_data)
    assert reloaded.migrated_from_legacy is False
    assert reloaded.value("quick/model") == "legacy-model"
    assert reloaded.contains("tts/engine") is True
    assert reloaded.snapshot() == expected
    assert not lock_path.exists()


def test_explicit_file_removal_never_reintroduces_stale_memory_keys(tmp_path: Path) -> None:
    settings_path = tmp_path / WEB_SETTINGS_FILENAME
    store = JsonMachineSettings(settings_path)
    store.set_many({"quick/model": "old-model", "tts/engine": "vieneu"})

    # Explicit removal followed by remove() clears memory without recreating deleted file.
    settings_path.unlink()
    store.remove("quick/model")
    assert not settings_path.exists()
    assert store.snapshot() == {}

    # Explicit removal followed by setValue() writes only the new key.
    store.set_many({"quick/model": "old-model", "tts/engine": "vieneu"})
    settings_path.unlink()
    store.setValue("quick/base_url", "https://fresh.example/v1")
    assert store.snapshot() == {"quick/base_url": "https://fresh.example/v1"}
    assert _read_disk_settings(settings_path) == {"quick/base_url": "https://fresh.example/v1"}


def test_forbidden_key_rejected_atomically_without_partial_mutation(tmp_path: Path) -> None:
    settings_path = tmp_path / WEB_SETTINGS_FILENAME
    store = JsonMachineSettings(settings_path)
    store.setValue("quick/model", "safe-model")

    with pytest.raises(ValueError):
        store.set_many({"quick/model": "mutated", "quick/api_key": "sk-secret"})

    assert store.snapshot() == {"quick/model": "safe-model"}
    assert _read_disk_settings(settings_path) == {"quick/model": "safe-model"}


def test_in_process_concurrent_threads_and_separate_instances_compose_cleanly(
    tmp_path: Path,
) -> None:
    settings_path = tmp_path / WEB_SETTINGS_FILENAME
    store_a = JsonMachineSettings(settings_path)
    store_a.set_many({"seed/keep": "1", "seed/drop": "bye"})
    store_b = JsonMachineSettings(settings_path)

    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def _writer(store: JsonMachineSettings, prefix: str, count: int) -> None:
        try:
            barrier.wait(timeout=5)
            for idx in range(count):
                if idx % 2 == 0:
                    store.setValue(f"{prefix}/k{idx}", str(idx))
                else:
                    store.set_many({f"{prefix}/k{idx}": str(idx)})
        except BaseException as exc:  # pragma: no cover - asserted empty below
            errors.append(exc)

    def _remover() -> None:
        try:
            barrier.wait(timeout=5)
            store_b.remove("seed/drop")
        except BaseException as exc:  # pragma: no cover - asserted empty below
            errors.append(exc)

    threads = [
        threading.Thread(target=_writer, args=(store_a, "ta1", 15)),
        threading.Thread(target=_writer, args=(store_a, "ta2", 15)),
        threading.Thread(target=_writer, args=(store_b, "tb1", 15)),
        threading.Thread(target=_remover),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
        assert not thread.is_alive()

    assert errors == []
    expected: dict[str, str] = {"seed/keep": "1"}
    for prefix in ("ta1", "ta2", "tb1"):
        for idx in range(15):
            expected[f"{prefix}/k{idx}"] = str(idx)
    assert _read_disk_settings(settings_path) == expected
    assert _leftover_tmp_files(settings_path) == []


def test_multiprocess_same_library_concurrent_writes_preserve_all_updates(tmp_path: Path) -> None:
    settings_path = tmp_path / WEB_SETTINGS_FILENAME
    seed_store = JsonMachineSettings(settings_path)
    seed_store.set_many({"quick/base_url": "https://shared.example/v1", "obsolete/key": "remove-me"})

    worker_script = (
        "import sys\n"
        "from pathlib import Path\n"
        "from story_audiobook.web.config import JsonMachineSettings\n"
        "path = Path(sys.argv[1])\n"
        "worker_id = sys.argv[2]\n"
        "count = int(sys.argv[3])\n"
        "store = JsonMachineSettings(path)\n"
        "if worker_id == '0':\n"
        "    store.remove('obsolete/key')\n"
        "for idx in range(count):\n"
        "    if idx % 3 == 0:\n"
        "        store.setValue(f'proc/{worker_id}/k{idx}', str(idx))\n"
        "    else:\n"
        "        store.set_many({f'proc/{worker_id}/k{idx}': str(idx)})\n"
    )

    repo_src = str(Path(__file__).resolve().parents[1] / "src")
    env = dict(os.environ)
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{repo_src}{os.pathsep}{existing_pythonpath}" if existing_pythonpath else repo_src

    worker_count = 4
    writes_per_worker = 15
    procs: list[subprocess.Popen[str]] = [
        subprocess.Popen(
            [sys.executable, "-c", worker_script, str(settings_path), str(wid), str(writes_per_worker)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        for wid in range(worker_count)
    ]

    failures: list[tuple[int, int, str]] = []
    for wid, proc in enumerate(procs):
        _out, err = proc.communicate(timeout=30)
        if proc.returncode != 0:
            failures.append((wid, proc.returncode, err))

    assert failures == []
    expected: dict[str, Any] = {"quick/base_url": "https://shared.example/v1"}
    for wid in range(worker_count):
        for idx in range(writes_per_worker):
            expected[f"proc/{wid}/k{idx}"] = str(idx)
    assert _read_disk_settings(settings_path) == expected
    assert _leftover_tmp_files(settings_path) == []
