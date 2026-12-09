"""Pytest guards keeping acceptance and web tests isolated from the real Windows Credential Manager."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
import threading
import traceback
from typing import Any

import pytest

from story_audiobook.chat import chat_client

_ACCEPTANCE_VAULT_GUARD_MODULES: frozenset[str] = frozenset(
    {
        "test_cross_volume_voice_continuity.py",
        "test_lazy_voice_catalog.py",
        "test_omni_batch_ui.py",
        "test_omni_preset_ui.py",
        "test_phase_progress.py",
        "test_phase_rerun.py",
        "test_phase_translation.py",
        "test_phase_voices.py",
        "test_sakuga_vfx.py",
        "test_sakuga_visual_acceptance.py",
        "test_settings_persistence.py",
        "test_settings_voice_preload.py",
        "test_studio_i18n_core.py",
        "test_studio_i18n_e2e.py",
        "test_studio_i18n_reader.py",
        "test_studio_i18n_workspace.py",
        "test_studio_pause_cancel.py",
        "test_tts_install_ui.py",
        "test_web.py",
        "test_web_e2e.py",
        "test_web_i18n.py",
        "test_web_i18n_settings_aux.py",
        "test_web_omni_preset_crud.py",
        "test_web_omni_presets.py",
        "test_web_project_and_chapter_actions.py",
        "test_web_studio.py",
        "test_web_tts_install.py",
    }
)


def is_acceptance_vault_guard_target(test_path: Path) -> bool:
    """Return True when *test_path* belongs to acceptance/web/UI regression scope.

    Explicitly excludes standalone native credential tests such as ``test_chat_client.py``.
    """
    name = test_path.name
    if name == "test_chat_client.py":
        return False
    if name in _ACCEPTANCE_VAULT_GUARD_MODULES:
        return True
    return (
        name.startswith("test_web")
        or name.endswith("_e2e.py")
        or name.endswith("_ui.py")
        or name.endswith("_acceptance.py")
    )


class _VaultGuardState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._violations: list[str] = []

    def record(self, message: str) -> None:
        with self._lock:
            self._violations.append(message)

    def snapshot(self) -> list[str]:
        with self._lock:
            return list(self._violations)

    def clear(self) -> None:
        with self._lock:
            self._violations.clear()


@pytest.fixture(autouse=True)
def _forbid_native_windows_vault_in_acceptance_tests(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[_VaultGuardState | None, None, None]:
    """Fail immediately (and at teardown) if an acceptance test touches native Windows Credential Manager."""
    if not is_acceptance_vault_guard_target(Path(str(request.path))):
        yield None
        return

    state = _VaultGuardState()
    nodeid = request.node.nodeid

    def _blocked_advapi32() -> Any:
        stack = "".join(traceback.format_stack(limit=6)[:-1]).strip()
        msg = (
            f"Forbidden native Windows Credential Manager access in acceptance test {nodeid}. "
            "Inject disposable get_secret_fn/set_secret_fn credential adapters instead."
        )
        state.record(f"{msg}\n{stack}")
        raise AssertionError(msg)

    monkeypatch.setattr(chat_client, "_get_advapi32", _blocked_advapi32)
    try:
        yield state
    finally:
        violations = state.snapshot()
        if violations:
            pytest.fail(
                f"Detected {len(violations)} native Windows Credential Manager access(es) "
                f"during {nodeid}:\n{violations[0]}"
            )
