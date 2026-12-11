"""Targeted tests for WebService.list_projects() and its summary helpers."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any
from unittest.mock import patch

from story_audiobook.projects import project_library, project_runs
from story_audiobook.projects.audio_integrity import clear_digest_cache, hash_staged_file
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import Project
from story_audiobook.web import WebService
from story_audiobook.web import service as service_module
from story_audiobook.web.i18n import locale_context


class _FakeMachine:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: Any = None) -> Any:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value


def _make_service(lib: Path) -> WebService:
    return WebService(
        lib,
        machine=_FakeMachine(),
        get_secret_fn=lambda _: "",
        installed_tts_fn=lambda _: {},
    )


def _seed_chapter_audio(
    proj: Project,
    chapter_id: int,
    version: str,
    payload: bytes,
    *,
    fingerprint: str = "fp-1",
    with_index: bool = True,
    with_receipt: bool = True,
) -> Path:
    mp3 = proj.audio_path(chapter_id, version)
    mp3.parent.mkdir(parents=True, exist_ok=True)
    mp3.write_bytes(payload)
    digest, st = hash_staged_file(mp3)
    if with_index:
        proj.save_chapter_audio_index(
            chapter_id,
            version,
            audio_fingerprint=fingerprint,
            file_size=int(st.st_size),
            file_mtime_ns=int(st.st_mtime_ns),
            sample_rate=24000,
            frame_count=100,
            peaks=b"\x01\x02",
            cues=[],
            file_sha256=digest if with_receipt else None,
        )
    else:
        with proj.script_transaction():
            proj.db.execute(
                "INSERT OR REPLACE INTO audio(chapter, version, fingerprint, current) VALUES (?,?,?,1)",
                (chapter_id, version, fingerprint),
            )
            if with_receipt:
                proj.db.execute(
                    "INSERT OR REPLACE INTO settings(name, value) VALUES (?,?)",
                    (
                        f"chapter_audio_receipt:{version}:{chapter_id}",
                        json.dumps(
                            {
                                "fingerprint": fingerprint,
                                "file": [int(st.st_size), int(st.st_mtime_ns)],
                                "sha256": digest,
                            }
                        ),
                    ),
                )
    return mp3


def _seed_merged_export(
    proj: Project,
    version: str,
    scope: str,
    chapters: list[tuple[int, str]],
    payload: bytes,
) -> Path:
    filename = "toan-bo.mp3" if scope == "all" else f"tap-{int(scope):04d}.mp3"
    merged = proj.output_root / "audio" / version / filename
    merged.parent.mkdir(parents=True, exist_ok=True)
    merged.write_bytes(payload)
    digest, st = hash_staged_file(merged)
    proj.set_setting(
        f"audio_export:{version}:{scope}",
        json.dumps(
            {
                "chapters": [[cid, fp] for cid, fp in chapters],
                "file": [int(st.st_size), int(st.st_mtime_ns)],
                "sha256": digest,
            }
        ),
    )
    return merged


@contextmanager
def _capture_sqlite_connects() -> Generator[list[str], None, None]:
    opened: list[str] = []
    real_connect = sqlite3.connect

    def _spy(database: Any, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        opened.append(str(database))
        return real_connect(database, *args, **kwargs)

    with patch.object(sqlite3, "connect", side_effect=_spy):
        yield opened


def test_list_projects_multivolume_whitespace_multirun_and_locale_parity(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    root = lib / "multi-book"
    src1 = tmp_path / "v1.txt"
    src2 = tmp_path / "v2.txt"
    src1.write_text("v1", encoding="utf-8")
    src2.write_text("v2", encoding="utf-8")

    with Project(root, create=True) as proj:
        proj.import_book(
            src1,
            [
                DraftChapter("Ch 1", "Body one.", True),
                DraftChapter("Ch 2", "   \n\t  ", True),
                DraftChapter("Ch 3", "Omitted.", False),
            ],
        )
        proj.set_setting("target_language", "en")
        project_library.set_display_title(proj, "Canonical Catalog Title")
        project_runs.new_run(proj)
        proj.append_volume(
            src2,
            [
                DraftChapter("V2 Ch 1", "日本語", True),
                DraftChapter("V2 Ch 2", "\u3000\u00a0", True),
            ],
        )
        en_chapters = [ch for ch in proj.chapters() if ch.included and ch.text.strip()]
        assert len(en_chapters) == 2
        _seed_chapter_audio(proj, en_chapters[0].id, "en", b"ID3-EN-CH1", fingerprint="fp-en-1")

    svc = _make_service(lib)
    try:
        with _capture_sqlite_connects() as db_opens:
            listed_vi = svc.list_projects()
        assert len(listed_vi) == 1
        item = listed_vi[0]
        assert item == {
            "id": "multi-book",
            "title": "Canonical Catalog Title",
            "summary": "2 tập · 5 chương · Audio đã ghi nhận 1/3 · Phiên bản 2",
            "target_language": "en",
            "volumes_count": 2,
            "included_chapters": 2,
            "current_audio_chapters": 1,
            "job_status": "idle",
            "job_active": False,
            "job_message": "",
            "schema_warning": "",
        }
        assert item["summary"] == project_library.progress_summary(root)
        # Only one project.db open (instead of separate display_title + progress_summary + detail opens)!
        project_db_opens = [target for target in db_opens if "project.db" in target]
        assert len(project_db_opens) == 1
        assert "run-000002" in project_db_opens[0]

        with locale_context("en"):
            listed_en = svc.list_projects()
        assert listed_en[0]["summary"] == "2 volumes · 5 chapters · Recorded audio 1/3 · Run 2"
    finally:
        svc.close()


def test_list_projects_detects_external_removal_tamper_and_same_size_mtime_replacement(
    tmp_path: Path,
) -> None:
    lib = tmp_path / "library"
    root = lib / "freshness-book"
    src = tmp_path / "src.txt"
    src.write_text("src", encoding="utf-8")

    with Project(root, create=True) as proj:
        proj.import_book(
            src,
            [
                DraftChapter("Ch 1", "First chapter.", True),
                DraftChapter("Ch 2", "Second chapter.", True),
                DraftChapter("Ch 3", "Third chapter.", True),
            ],
        )
        proj.set_setting("target_language", "vi")
        ch1_mp3 = _seed_chapter_audio(proj, 1, "vi", b"ID3-CH1-ORIGINAL", fingerprint="fp-1")
        ch2_mp3 = _seed_chapter_audio(proj, 2, "vi", b"ID3-CH2-ORIGINAL", fingerprint="fp-2")
        ch3_mp3 = _seed_chapter_audio(proj, 3, "vi", b"ID3-CH3-ORIGINAL", fingerprint="fp-3")
        _seed_merged_export(
            proj,
            "vi",
            "all",
            [(1, "fp-1"), (2, "fp-2"), (3, "fp-3")],
            b"ID3-MERGED-ALL-ORIGINAL",
        )

    svc = _make_service(lib)
    try:
        assert svc.list_projects()[0]["current_audio_chapters"] == 3

        # 1) External removal of ch1 -> covered by valid merged export (toan-bo.mp3), still 3!
        ch1_mp3.unlink()
        assert svc.list_projects()[0]["current_audio_chapters"] == 3

        # 2) External replacement of ch2 with different bytes preserving exact size & mtime_ns ->
        #    rejects ch2 AND invalidates the merged export covering ch1..ch3, leaving only ch3!
        ch2_st = ch2_mp3.stat()
        ch2_tamper = b"ID3-CH2-TAMPERED"
        assert len(ch2_tamper) == len(b"ID3-CH2-ORIGINAL")
        ch2_mp3.write_bytes(ch2_tamper)
        os.utime(ch2_mp3, ns=(ch2_st.st_atime_ns, ch2_st.st_mtime_ns))
        clear_digest_cache()
        assert svc.list_projects()[0]["current_audio_chapters"] == 1

        # 3) Truncate ch3 to 0 bytes -> rejected as damaged.
        ch3_mp3.write_bytes(b"")
        clear_digest_cache()
        assert svc.list_projects()[0]["current_audio_chapters"] == 0
    finally:
        svc.close()


def test_list_projects_active_export_batching_and_tamper_invalidation(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    root = lib / "merged-only-book"
    src = tmp_path / "src.txt"
    src.write_text("src", encoding="utf-8")

    with Project(root, create=True) as proj:
        proj.import_book(
            src,
            [DraftChapter(f"Ch {i}", f"Body {i}.", True) for i in range(1, 6)],
        )
        proj.set_setting("target_language", "vi")
        with proj.script_transaction():
            for cid in range(1, 6):
                proj.db.execute(
                    "INSERT OR REPLACE INTO audio(chapter, version, fingerprint, current) VALUES (?,?,?,1)",
                    (cid, "vi", f"fp-{cid}"),
                )
        merged = _seed_merged_export(
            proj,
            "vi",
            "all",
            [(cid, f"fp-{cid}") for cid in range(1, 6)],
            b"ID3-MERGED-5-CHAPTERS",
        )

    opened_mp3s: list[str] = []

    def _audit(event: str, args: tuple[Any, ...]) -> None:
        if event == "open" and isinstance(args[0], str) and args[0].lower().endswith(".mp3"):
            opened_mp3s.append(Path(args[0]).name)

    sys.addaudithook(_audit)
    svc = _make_service(lib)
    try:
        opened_mp3s.clear()
        listed = svc.list_projects()
        assert listed[0]["current_audio_chapters"] == 5
        # Batched export resolution opens toan-bo.mp3 ONCE instead of O(N) / O(N^2) times.
        assert opened_mp3s == ["toan-bo.mp3"]

        # Tampering toan-bo.mp3 preserving size & mtime invalidates all 5 export-backed chapters.
        st = merged.stat()
        tampered = b"ID3-TAMPER-5-CHAPTERS"
        assert len(tampered) == len(b"ID3-MERGED-5-CHAPTERS")
        merged.write_bytes(tampered)
        os.utime(merged, ns=(st.st_atime_ns, st.st_mtime_ns))
        clear_digest_cache()
        assert svc.list_projects()[0]["current_audio_chapters"] == 0
    finally:
        svc.close()


def test_list_projects_permission_error_and_nonregular_mp3_rejected(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    root = lib / "perm-book"
    src = tmp_path / "src.txt"
    src.write_text("src", encoding="utf-8")

    with Project(root, create=True) as proj:
        proj.import_book(
            src,
            [DraftChapter("Ch 1", "One.", True), DraftChapter("Ch 2", "Two.", True)],
        )
        proj.set_setting("target_language", "vi")
        ch1_mp3 = _seed_chapter_audio(proj, 1, "vi", b"ID3-CH1", fingerprint="fp-1")
        ch2_mp3 = _seed_chapter_audio(proj, 2, "vi", b"ID3-CH2", fingerprint="fp-2")
        _seed_merged_export(
            proj,
            "vi",
            "all",
            [(1, "fp-1"), (2, "fp-2")],
            b"ID3-MERGED-PERM",
        )

    svc = _make_service(lib)
    try:
        from story_audiobook.projects import store as store_module

        real_open_regular = store_module.open_regular_audio

        def _deny_ch1(path: Path) -> Any:
            if path == ch1_mp3:
                raise PermissionError("Access denied")
            return real_open_regular(path)

        with patch.object(store_module, "open_regular_audio", side_effect=_deny_ch1):
            listed = svc.list_projects()
        # Unreadable ch1 is damaged -> NOT counted and does NOT fall back to merged export.
        assert listed[0]["current_audio_chapters"] == 1

        # Directory placed at ch2_mp3 path is non-regular -> damaged -> count drops to 0.
        ch2_mp3.unlink()
        ch2_mp3.mkdir()
        with patch.object(store_module, "open_regular_audio", side_effect=_deny_ch1):
            assert svc.list_projects()[0]["current_audio_chapters"] == 0
    finally:
        svc.close()


def test_list_projects_legacy_v6_predigest_v12_and_corrupt_schema(tmp_path: Path) -> None:
    lib = tmp_path / "library"

    # 1) Legacy v6 DB (no volumes table, no active_chapters view, no volume_id, no index/studio_job).
    v6_root = lib / "legacy-v6"
    v6_root.mkdir(parents=True)
    v6_mp3 = v6_root / "audio" / "vi" / "0001.mp3"
    v6_mp3.parent.mkdir(parents=True)
    v6_mp3.write_bytes(b"ID3-LEGACY-V6")
    conn_v6 = sqlite3.connect(v6_root / "project.db")
    try:
        conn_v6.executescript(
            """
            PRAGMA user_version = 5;
            CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE chapters (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                text TEXT NOT NULL,
                included INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE audio (
                chapter INTEGER NOT NULL,
                version TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                current INTEGER NOT NULL,
                PRIMARY KEY (chapter, version)
            );
            INSERT INTO settings VALUES ('project_title', 'Legacy V6');
            INSERT INTO settings VALUES ('target_language', 'vi');
            INSERT INTO chapters VALUES (1, 'Ch 1', 'Legacy text', 1);
            INSERT INTO chapters VALUES (2, 'Ch 2', '   ', 1);
            INSERT INTO audio VALUES (1, 'vi', 'legacy-fp', 1);
            """
        )
        conn_v6.commit()
    finally:
        conn_v6.close()

    # 2) Pre-digest v12 DB (has chapter_audio_index, no chapter_audio_receipt) - zero DB writes check!
    v12_root = lib / "predigest-v12"
    src = tmp_path / "v12.txt"
    src.write_text("v12", encoding="utf-8")
    with Project(v12_root, create=True) as proj:
        proj.import_book(src, [DraftChapter("Ch 1", "V12 text", True)])
        proj.set_setting("project_title", "Pre-Digest V12")
        proj.set_setting("target_language", "vi")
        _seed_chapter_audio(
            proj,
            1,
            "vi",
            b"ID3-V12-PREDIGEST",
            fingerprint="fp-v12",
            with_index=True,
            with_receipt=False,
        )
    v12_db = v12_root / "project.db"
    v12_sha_before = hashlib.sha256(v12_db.read_bytes()).hexdigest()
    v12_mtime_before = v12_db.stat().st_mtime_ns

    # 3) Corrupt/incomplete DB (missing chapters table) -> schema_warning without breaking listing.
    bad_root = lib / "broken-db"
    bad_root.mkdir(parents=True)
    conn_bad = sqlite3.connect(bad_root / "project.db")
    try:
        conn_bad.execute("CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn_bad.execute("INSERT INTO settings VALUES ('project_title', 'Broken')")
        conn_bad.commit()
    finally:
        conn_bad.close()

    svc = _make_service(lib)
    try:
        by_id = {item["id"]: item for item in svc.list_projects()}
        assert set(by_id) == {"legacy-v6", "predigest-v12", "broken-db"}

        assert by_id["legacy-v6"]["title"] == "Legacy V6"
        assert by_id["legacy-v6"]["summary"] == "Mở dự án để xem tiến độ"
        assert by_id["legacy-v6"]["volumes_count"] == 1
        assert by_id["legacy-v6"]["included_chapters"] == 1
        assert by_id["legacy-v6"]["current_audio_chapters"] == 1
        assert by_id["legacy-v6"]["schema_warning"] == ""

        assert by_id["predigest-v12"]["title"] == "Pre-Digest V12"
        assert by_id["predigest-v12"]["current_audio_chapters"] == 1
        assert by_id["predigest-v12"]["schema_warning"] == ""
        assert hashlib.sha256(v12_db.read_bytes()).hexdigest() == v12_sha_before
        assert v12_db.stat().st_mtime_ns == v12_mtime_before

        assert by_id["broken-db"]["title"] == "Broken"
        assert by_id["broken-db"]["schema_warning"] != ""
    finally:
        svc.close()


def test_list_projects_zero_mp3_opens_when_no_audio_current_and_respects_live_and_deleting_locks(
    tmp_path: Path,
) -> None:
    lib = tmp_path / "library"
    root_idle = lib / "no-audio-book"
    root_del = lib / "deleting-book"
    src = tmp_path / "src.txt"
    src.write_text("src", encoding="utf-8")

    with Project(root_idle, create=True) as proj:
        proj.import_book(src, [DraftChapter("Ch 1", "Body one.", True)])
        proj.set_setting("project_title", "No Audio Yet")
        # Stray MP3 on disk with no audio row in DB must NOT be opened or counted.
        stray = proj.audio_path(1, "vi")
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_bytes(b"ID3-STRAY")

    with Project(root_del, create=True) as proj:
        proj.import_book(src, [DraftChapter("Ch 1", "Deleting.", True)])

    opened_mp3s: list[str] = []

    def _audit(event: str, args: tuple[Any, ...]) -> None:
        if event == "open" and isinstance(args[0], str) and args[0].lower().endswith(".mp3"):
            opened_mp3s.append(args[0])

    sys.addaudithook(_audit)
    svc = _make_service(lib)
    try:
        # Mark root_del as actively deleting -> hidden from listing.
        del_key = os.path.normcase(str(root_del.resolve()))
        with svc._lock:  # pyright: ignore[reportPrivateUsage]
            svc._deleting_keys.add(del_key)  # pyright: ignore[reportPrivateUsage]

        # Borrowed live job owner handle on root_idle works seamlessly without lock conflict.
        with Project(root_idle) as owner_proj:
            job = service_module._ProjectJob(root_idle.name)  # pyright: ignore[reportPrivateUsage]
            job.status = "running"
            job.owner_project = owner_proj
            with svc._lock:  # pyright: ignore[reportPrivateUsage]
                svc._jobs[root_idle.name] = job  # pyright: ignore[reportPrivateUsage]
            try:
                opened_mp3s.clear()
                listed = svc.list_projects()
            finally:
                with svc._lock:  # pyright: ignore[reportPrivateUsage]
                    svc._jobs.pop(root_idle.name, None)  # pyright: ignore[reportPrivateUsage]
                with svc._lock:  # pyright: ignore[reportPrivateUsage]
                    svc._deleting_keys.discard(del_key)  # pyright: ignore[reportPrivateUsage]

        assert [item["id"] for item in listed] == [root_idle.name]
        assert listed[0]["current_audio_chapters"] == 0
        assert listed[0]["job_status"] == "running"
        assert listed[0]["job_active"] is True
        assert opened_mp3s == []
    finally:
        svc.close()
