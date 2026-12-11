"""Focused regression tests for request-scoped read_snapshot() and metadata reuse."""
from __future__ import annotations

import collections
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from story_audiobook.pipeline.script_pipeline import (
    DialogueNarratorSpeakerError,
    is_dialogue_narrator_span,
    resolve_voice_role_readonly,
    validate_chapter,
)
from story_audiobook.pipeline.workflow import voice_roles
from story_audiobook.projects import project_runs
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import internal_id, public_id, register_character
from story_audiobook.projects.store import AnalysisSpan, Project, Span, _SCHEMA  # pyright: ignore[reportPrivateUsage]
from story_audiobook.web.service import JsonMachineSettings, WebService, _open_standalone_readonly  # pyright: ignore[reportPrivateUsage]


def _noop_set_secret(_key: str, _value: object) -> None:
    return None


def _build_multi_span_project(proj_dir: Path, *, chapters: int = 3, spans_per_chapter: int = 80) -> tuple[str, str]:
    with Project(proj_dir, create=True) as project:
        drafts: list[DraftChapter] = []
        for idx in range(1, chapters + 1):
            body = "".join(f"S{s:03d}." for s in range(spans_per_chapter))
            drafts.append(DraftChapter(f"Chapter {idx}", body))
        project.edit_chapters(drafts)
        with project.db:
            alice = register_character(project, "Alice")
            bob = register_character(project, "Bob")
            for ch in project.chapters():
                proposed: list[AnalysisSpan] = []
                for s in range(spans_per_chapter):
                    lo = s * 5
                    hi = lo + 5
                    if s % 3 == 0:
                        proposed.append(AnalysisSpan(lo, hi, "narrator", "SYS_NARRATOR"))
                    elif s % 3 == 1:
                        proposed.append(AnalysisSpan(lo, hi, "character", alice))
                    else:
                        proposed.append(AnalysisSpan(lo, hi, "character", bob))
                project.apply_analysis(ch.id, 0, len(ch.text), proposed, [], {})
                generated = {sp.id: f"Dich {sp.text}" for sp in project.spans(ch.id, "vi")}
                project.save_generated(ch.id, "vi", generated)
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "analyze", "", "done"),
                )
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "translate", "vi", "done"),
                )
        return alice, bob


def _trace_detail_sql(
    lib_dir: Path,
    slug: str,
    machine_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[str, object], collections.Counter[str]]:
    sql_counts: collections.Counter[str] = collections.Counter()
    orig_connect = sqlite3.connect

    def traced_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        conn = orig_connect(*args, **kwargs)
        conn.set_trace_callback(lambda sql: sql_counts.update([sql.split("\n", 1)[0][:80]]))
        return conn

    svc = WebService(
        lib_dir,
        machine=JsonMachineSettings(machine_path),
        installed_tts_fn=lambda _: {},
        get_secret_fn=lambda _: "",
        set_secret_fn=_noop_set_secret,
    )
    try:
        monkeypatch.setattr(sqlite3, "connect", traced_connect)
        detail = svc.get_project_detail(slug)
    finally:
        monkeypatch.undo()
        svc.close()
    return detail, sql_counts


def test_get_project_detail_read_snapshot_bounds_registry_and_settings_queries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_small = tmp_path / "lib-small"
    lib_small.mkdir()
    _build_multi_span_project(lib_small / "book", chapters=3, spans_per_chapter=30)
    detail_small, counts_small = _trace_detail_sql(lib_small, "book", tmp_path / "m1.json", monkeypatch)

    lib_large = tmp_path / "lib-large"
    lib_large.mkdir()
    _build_multi_span_project(lib_large / "book", chapters=3, spans_per_chapter=180)
    detail_large, counts_large = _trace_detail_sql(lib_large, "book", tmp_path / "m2.json", monkeypatch)

    assert len(detail_small["chapters"]) == 3  # type: ignore[arg-type]
    assert len(detail_large["chapters"]) == 3  # type: ignore[arg-type]
    # Scaling spans 6x (90 -> 540 spans) must keep registry/novel_id/user_version queries constant O(1).
    assert counts_large["PRAGMA user_version"] == counts_small["PRAGMA user_version"]
    assert counts_large["SELECT value FROM settings WHERE name='novel_id'"] <= 2
    assert counts_large["SELECT value FROM settings WHERE name='novel_id'"] == counts_small[
        "SELECT value FROM settings WHERE name='novel_id'"
    ]
    assert sum(
        cnt
        for sql, cnt in counts_large.items()
        if "FROM characters WHERE id=" in sql or "FROM characters WHERE public_id=" in sql
    ) == 0


def test_read_snapshot_clears_cache_on_exit_and_exception(tmp_path: Path) -> None:
    proj_dir = tmp_path / "book"
    alice, _ = _build_multi_span_project(proj_dir, chapters=1, spans_per_chapter=6)

    with Project(proj_dir) as project:
        assert project._snapshot_cache is None  # pyright: ignore[reportPrivateUsage]
        with project.read_snapshot():
            assert project._snapshot_cache is not None  # pyright: ignore[reportPrivateUsage]
            assert project.db.in_transaction is True
            assert internal_id(project, alice) == 1
            assert public_id(project, 1) == alice
            assert project.setting("novel_id")
        assert project._snapshot_cache is None  # pyright: ignore[reportPrivateUsage]
        assert project.db.in_transaction is False

        with pytest.raises(RuntimeError, match="boom"):
            with project.read_snapshot():
                assert project._snapshot_cache is not None  # pyright: ignore[reportPrivateUsage]
                _ = public_id(project, 1)
                raise RuntimeError("boom")
        assert project._snapshot_cache is None  # pyright: ignore[reportPrivateUsage]
        assert project.db.in_transaction is False


def test_read_snapshot_isolates_concurrent_commit_and_next_detail_sees_edits(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    proj_dir = lib_dir / "edit-book"
    alice, _ = _build_multi_span_project(proj_dir, chapters=1, spans_per_chapter=6)

    with Project(proj_dir) as rw:
        with rw.open_read_only() as ro:
            with ro.read_snapshot():
                assert public_id(ro, 1) == alice
                assert ro.setting("custom_flag", "before") == "before"

                # Commit an external write while ro is inside its snapshot.
                with rw.db:
                    carol = register_character(rw, "Carol")
                rw.set_setting("custom_flag", "after")

                # Snapshot remains consistent until exit.
                assert internal_id(ro, carol) is None
                assert ro.setting("custom_flag", "before") == "before"

            # Cache and snapshot transaction are gone after exit; next read sees the edits.
            assert ro._snapshot_cache is None  # pyright: ignore[reportPrivateUsage]
            assert ro.db.in_transaction is False
            assert internal_id(ro, carol) is not None
            assert ro.setting("custom_flag", "before") == "after"

        # Outside read_snapshot on RW handle, direct writes are seen immediately (no stale cache).
        with rw.db:
            dave = register_character(rw, "Dave")
            rw.db.execute("INSERT OR REPLACE INTO settings(name,value) VALUES ('direct_key','v1')")
        assert internal_id(rw, dave) is not None
        assert rw.setting("direct_key") == "v1"
        with rw.db:
            rw.db.execute("INSERT OR REPLACE INTO settings(name,value) VALUES ('direct_key','v2')")
        assert rw.setting("direct_key") == "v2"

    # Next WebService.get_project_detail reflects edits immediately.
    svc = WebService(
        lib_dir,
        machine=JsonMachineSettings(tmp_path / "machine.json"),
        installed_tts_fn=lambda _: {},
        get_secret_fn=lambda _: "",
        set_secret_fn=_noop_set_secret,
    )
    try:
        detail1 = svc.get_project_detail("edit-book")
        assert detail1["chapters"][0]["title"] == "Chapter 1"
        assign1 = next(p for p in detail1["phases"] if p["id"] == "assign_voices")
        assert assign1["total_units"] == 3
        with Project(proj_dir) as rw:
            with rw.db:
                rw.db.execute("UPDATE chapters SET title='Edited Chapter 1' WHERE id=1")
                eva = register_character(rw, "Eva")
                sp = rw.spans(1)[0]
                eva_id = internal_id(rw, eva)
                assert eva_id is not None
                rw.db.execute(
                    "UPDATE spans SET role='character', character=?, segment_type='dialogue', speaker_id=? WHERE id=?",
                    (eva_id, eva, sp.id),
                )
        detail2 = svc.get_project_detail("edit-book")
        assert detail2["chapters"][0]["title"] == "Edited Chapter 1"
        assign2 = next(p for p in detail2["phases"] if p["id"] == "assign_voices")
        assert assign2["total_units"] == 4
    finally:
        svc.close()


def test_get_project_detail_and_voice_roles_support_legacy_v8_schema_in_snapshot(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    proj_dir = lib_dir / "legacy-v8"
    proj_dir.mkdir()

    conn = sqlite3.connect(proj_dir / "project.db")
    try:
        conn.executescript("BEGIN;\n" + _SCHEMA + "\nCOMMIT;")
        conn.execute("INSERT INTO volumes(id, title) VALUES (1, 'Tập 1')")
        text = "Narration one. Dialogue two."
        conn.execute(
            "INSERT INTO chapters(id, volume_id, run_number, title, text, included) VALUES (1, 1, 1, 'Ch 1', ?, 1)",
            (text,),
        )
        conn.execute("INSERT INTO characters(id, name) VALUES (1, 'Alice')")
        conn.execute("INSERT INTO aliases(name, folded, character) VALUES ('Alice', 'alice', 1)")
        conn.execute(
            "INSERT INTO spans(id, chapter, start, end, role, character, manual) VALUES (1, 1, 0, 14, 'narrator', NULL, 0)"
        )
        conn.execute(
            "INSERT INTO spans(id, chapter, start, end, role, character, manual) VALUES (2, 1, 15, 28, 'character', 1, 0)"
        )
        conn.execute("INSERT INTO translations(span, language, generated, stale) VALUES (1, 'vi', 'D1.', 0)")
        conn.execute("INSERT INTO translations(span, language, generated, stale) VALUES (2, 'vi', 'D2.', 0)")
        conn.execute("PRAGMA user_version = 8")
        conn.commit()
    finally:
        conn.close()

    svc = WebService(
        lib_dir,
        machine=JsonMachineSettings(tmp_path / "machine.json"),
        installed_tts_fn=lambda _: {},
        get_secret_fn=lambda _: "",
        set_secret_fn=_noop_set_secret,
    )
    try:
        detail = svc.get_project_detail("legacy-v8")
        assert detail["chapters"][0]["title"] == "Ch 1"
    finally:
        svc.close()

    # Pure legacy v8 read-only connection via read_snapshot directly (without migrating)
    v8_dir = tmp_path / "v8-ro"
    v8_dir.mkdir()
    c8 = sqlite3.connect(v8_dir / "project.db")
    try:
        c8.executescript("BEGIN;\n" + _SCHEMA + "\nCOMMIT;")
        c8.execute("INSERT INTO volumes(id, title) VALUES (1, 'Tập 1')")
        c8.execute(
            "INSERT INTO chapters(id, volume_id, run_number, title, text, included) VALUES (1, 1, 1, 'Ch 1', 'Hello. World.', 1)"
        )
        c8.execute("INSERT INTO characters(id, name) VALUES (1, 'Alice')")
        c8.execute(
            "INSERT INTO spans(id, chapter, start, end, role, character, manual) VALUES (1, 1, 0, 7, 'narrator', NULL, 0)"
        )
        c8.execute(
            "INSERT INTO spans(id, chapter, start, end, role, character, manual) VALUES (2, 1, 7, 13, 'character', 1, 0)"
        )
        c8.execute("PRAGMA user_version = 8")
        c8.commit()
    finally:
        c8.close()

    with _open_standalone_readonly(v8_dir) as legacy_ro:
        with legacy_ro.read_snapshot():
            assert public_id(legacy_ro, 1) == "legacy_char_1"
            assert internal_id(legacy_ro, "legacy_char_1") == 1
            assert internal_id(legacy_ro, "legacy_char_01") == 1
            assert internal_id(legacy_ro, "char_missing") is None
            assert voice_roles(legacy_ro) == {"narrator": "Người kể chuyện", "character:1": "Alice"}
            validate_chapter(legacy_ro, 1, "original", read_only=True)


def test_get_project_detail_sees_active_run_switch(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    proj_dir = lib_dir / "runs-book"
    _build_multi_span_project(proj_dir, chapters=1, spans_per_chapter=6)

    svc = WebService(
        lib_dir,
        machine=JsonMachineSettings(tmp_path / "machine.json"),
        installed_tts_fn=lambda _: {},
        get_secret_fn=lambda _: "",
        set_secret_fn=_noop_set_secret,
    )
    try:
        det1 = svc.get_project_detail("runs-book")
        assert det1["active_run_number"] == 1
        assert det1["chapters"][0]["title"] == "Chapter 1"

        with Project(proj_dir) as project:
            project_runs.new_run(project)
            with project.db:
                project.db.execute("UPDATE chapters SET title='Run 2 Chapter 1' WHERE id=1")

        det2 = svc.get_project_detail("runs-book")
        assert det2["active_run_number"] == 2
        assert det2["chapters"][0]["title"] == "Run 2 Chapter 1"

        with Project(proj_dir) as project:
            project_runs.select_run(project, 1)

        det3 = svc.get_project_detail("runs-book")
        assert det3["active_run_number"] == 1
        assert det3["chapters"][0]["title"] == "Chapter 1"
    finally:
        svc.close()


def test_dialogue_span_with_narrator_role_and_character_id_remains_flagged(tmp_path: Path) -> None:
    with Project(tmp_path / "book", create=True) as project:
        span = Span(
            id=1,
            start=0,
            end=5,
            text="Hello",
            role="narrator",
            character_id=1,
            manual=False,
            translation=None,
            stale=False,
            segment_type="dialogue",
            speaker_id="",
        )
        assert is_dialogue_narrator_span(project, span) is True
        with pytest.raises(DialogueNarratorSpeakerError):
            resolve_voice_role_readonly(project, span)


def test_read_snapshot_preserves_nullable_public_id(tmp_path: Path) -> None:
    proj_dir = tmp_path / "nullable-pub"
    proj_dir.mkdir()
    conn = sqlite3.connect(proj_dir / "project.db")
    try:
        conn.execute("CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO settings VALUES ('novel_id', 'novel_test')")
        conn.execute(
            "CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL, public_id TEXT, novel_id TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO characters VALUES (1, 'Nameless', NULL, 'novel_test')")
        conn.execute("PRAGMA user_version = 9")
        conn.commit()
    finally:
        conn.close()

    with _open_standalone_readonly(proj_dir) as ro:
        assert public_id(ro, 1) is None
        assert internal_id(ro, "None") is None
        with ro.read_snapshot():
            assert public_id(ro, 1) is None
            assert internal_id(ro, "None") is None
