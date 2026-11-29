from __future__ import annotations

from pathlib import Path
import sys
import time
import zipfile

import pytest
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

from story_audiobook import app as ui
from story_audiobook import backend, local_tts, workflow
from story_audiobook.chat_client import _schema_mismatch
from story_audiobook.importers import DraftChapter
from story_audiobook.store import Project
from story_audiobook.workflow import TARGET, render_book, voice_roles

_WAIT_SECONDS = 5.0


def _qt() -> QApplication:
    return QApplication.instance() or QApplication([])


def _isolated_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ui.MainWindow:
    ini = tmp_path / "machine.ini"
    monkeypatch.setattr(ui, "QSettings", lambda *_: QSettings(str(ini), QSettings.Format.IniFormat))
    monkeypatch.setattr(ui, "get_secret", lambda _base: "")
    return ui.MainWindow(library_dir=tmp_path / "library")


def _pick_project(window, monkeypatch, root: Path, *, create: bool) -> Project:
    window.show()
    if create:
        monkeypatch.setattr(ui.QInputDialog, 'getText', lambda *_, **kw: (root.name, True))
        assert window.new_btn.isVisible() and window.new_btn.isEnabled()
        window.new_btn.click()
        assert window.project is not None and window.project.setting('project_title') == root.name
        assert window.project.root.parent == window._library_dir
    else:
        recent = window.recent_list
        item = next(recent.item(i) for i in range(recent.count()) if recent.item(i).toolTip() == str(root))
        recent.itemActivated.emit(item)
        assert window.project is not None and window.project.root == root
    return window.project


def _append_epub(window, monkeypatch, epub: Path) -> None:
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(epub), ""))
    if window.append_epub_btn.isVisible():
        assert window.append_epub_btn.isEnabled()
        window.append_epub_btn.click()
    else:
        assert window.volume_menu_btn.isVisible() and window.append_epub_action.isEnabled()
        window.append_epub_action.trigger()


def _wait_until(qt: QApplication, window: ui.MainWindow, ready) -> None:
    deadline = time.monotonic() + _WAIT_SECONDS
    while time.monotonic() < deadline:
        qt.processEvents()
        if ready() and not window._busy():
            return
        time.sleep(0.01)
    raise AssertionError(f"Timed out waiting for window; busy={window._busy()}, progress={window.progress_lbl.text()!r}")


def _build_epub(path: Path, languages: list[str], chapters: list[tuple[str, str]]) -> Path:
    manifest = ['<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>']
    spine: list[str] = []
    nav: list[str] = []
    entries: list[tuple[str, bytes]] = [
        ("mimetype", b"application/epub+zip"),
        (
            "META-INF/container.xml",
            (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                "<rootfiles>"
                '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                "</rootfiles>"
                "</container>"
            ).encode("utf-8"),
        ),
    ]
    for idx, (title, body) in enumerate(chapters, 1):
        href = f"ch{idx}.xhtml"
        manifest.append(f'<item id="c{idx}" href="{href}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="c{idx}"/>')
        nav.append(
            f'<navPoint id="n{idx}" playOrder="{idx}">'
            f"<navLabel><text>{title}</text></navLabel>"
            f'<content src="{href}"/></navPoint>'
        )
        xhtml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml">'
            f"<head><title>{title}</title></head>"
            f"<body><h1>{title}</h1><p>{body}</p></body></html>"
        ).encode("utf-8")
        entries.append((f"OEBPS/{href}", xhtml))
    lang_xml = "".join(f"<dc:language>{lang}</dc:language>" for lang in languages)
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package version="2.0" unique-identifier="BookId" xmlns="http://www.idpf.org/2007/opf">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>Sample Book</dc:title>{lang_xml}</metadata>"
        f"<manifest>{''.join(manifest)}</manifest>"
        f'<spine toc="ncx">{"".join(spine)}</spine></package>'
    ).encode("utf-8")
    ncx = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<ncx version="2005-1" xmlns="http://www.daisy.org/z3986/2005/ncx/">'
        f"<navMap>{''.join(nav)}</navMap></ncx>"
    ).encode("utf-8")
    entries.extend([("OEBPS/content.opf", opf), ("OEBPS/toc.ncx", ncx)])
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return path


def _install_fake_pipeline(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    kinds: list[str] = []

    def fake_complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
        kinds.append(kind)
        if kind == "script":
            segments = []
            for sentence in payload["sentences"]:
                dialogue = sentence["id"] != payload["sentences"][0]["id"]
                segments.append({
                    "first": sentence["id"], "last": sentence["id"],
                    "type": "dialogue" if dialogue else "narration",
                    "speaker_id": "SYS_EXTRA_MALE" if dialogue else "SYS_NARRATOR",
                    "emotion": "neutral", "text_vi": "Bản dịch: " + sentence["text"],
                    "pov_type": "third_person", "pov_character_id": None,
                    "addressee_kind": "unknown", "addressee_id": None,
                })
            result = {
                "pov_type": "third_person", "pov_character_id": None,
                "segments": segments, "temp_entities": [], "facts": [], "aliases": [], "pauses": [],
            }
        elif kind == "reconcile":
            assert payload["temp_entities"] == []
            result = {"mappings": []}
        elif kind == "voice":
            voice_ids = sorted(payload["voices"])
            result = {
                "assignments": [
                    {"role": role, "voice": voice_ids[idx % len(voice_ids)]}
                    for idx, role in enumerate(sorted(payload["roles"]))
                ]
            }
        else:
            raise AssertionError(f"Unexpected chat kind: {kind}")
        assert _schema_mismatch(result, schema) is None
        return result

    def fake_encode_chapter(clips, output: Path, *, pauses_ms=None) -> None:
        assert clips
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"ID3fake-mp3")

    monkeypatch.setattr(ui.ChatClient, "complete", fake_complete)
    monkeypatch.setattr(workflow, "TtsSession", _DummyTtsSession)
    monkeypatch.setattr(backend, "TtsSession", _DummyTtsSession)
    monkeypatch.setattr(ui, "TtsSession", _DummyTtsSession)
    monkeypatch.setattr(backend, "encode_chapter", fake_encode_chapter)
    monkeypatch.setattr(ui.shutil, "which", lambda name: "ffmpeg" if name == "ffmpeg" else None)
    return kinds


def _project_with_fallback(tmp_path: Path) -> Project:
    text = "Người kể mở đầu. Nhân vật nói: «Xin chào»."
    source = tmp_path / "source.txt"
    source.write_text(text, encoding="utf-8")
    project = Project(tmp_path / "book", create=True)
    project.import_book(source, [DraftChapter("Chương 1", text)])
    split = text.index("Nhân vật nói:")
    with project.db:
        project.db.executemany(
            """INSERT INTO spans(chapter,start,end,role,segment_type,speaker_id,emotion,pov_type)
               VALUES (1,?,?,?,?,?,'neutral','third_person')""",
            [
                (0, split, "narrator", "narration", "SYS_NARRATOR"),
                (split, len(text), "extra_male", "dialogue", "SYS_EXTRA_MALE"),
            ],
        )
        project.db.executemany(
            "INSERT OR REPLACE INTO chapter_runs VALUES (1, ?, ?, 'done')",
            [("analyze", ""), ("scene", ""), ("translate", TARGET)],
        )
        for span in project.spans(1):
            project.db.execute(
                "INSERT OR REPLACE INTO translations VALUES (?, 'vi', ?, NULL, 0)",
                (span.id, span.text),
            )
        project.db.execute(
            "INSERT INTO script_warnings(chapter,start,end,code,message) VALUES (1,?,?,'temp_fallback',?)",
            (split, len(text), "Người nói chưa xác định; đang dùng giọng nam phụ."),
        )
    return project


def test_settings_dialog_goal_checkbox_warning_and_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qt = _qt()
    monkeypatch.setattr(ui, "_warn", lambda *_: None)
    monkeypatch.setattr(ui, "_info", lambda *_: None)

    window = _isolated_window(tmp_path, monkeypatch)
    project = _project_with_fallback(tmp_path)
    project.set_setting("base_url", "http://127.0.0.1:8080/v1")
    project.set_setting("model", "fixture")
    window._set_project(project)
    window.show()
    try:
        observed: dict[str, object] = {}

        def drive_dialog(check_to: bool) -> None:
            def step() -> None:
                dialog = next(
                    (w for w in qt.topLevelWidgets() if isinstance(w, ui.SettingsDialog) and w.isVisible()),
                    None,
                )
                assert dialog is not None
                dialog.section_nav.setCurrentRow(3)
                observed["checked_before"] = dialog.goal_mode.isChecked()
                observed["warning_visible"] = dialog.goal_warning.isVisible()
                dialog.goal_mode.setChecked(check_to)
                dialog.accept()

            QTimer.singleShot(0, step)
            window._open_settings()

        drive_dialog(True)
        assert observed["checked_before"] is False
        assert observed["warning_visible"] is True
        assert project.setting("goal_mode") == "1"
        assert window.machine.value("quick/goal_mode") == "1"

        drive_dialog(False)
        assert observed["checked_before"] is True
        assert project.setting("goal_mode") == "0"
        assert window.machine.value("quick/goal_mode") == "0"
    finally:
        window.close()
        project.close()


def test_saving_goal_in_empty_project_persists_machine_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qt = _qt()
    monkeypatch.setattr(ui, "_warn", lambda *_: None)
    window = _isolated_window(tmp_path, monkeypatch)
    try:
        project = _pick_project(window, monkeypatch, tmp_path / "settings_project", create=True)

        def step() -> None:
            dialog = next(
                (w for w in qt.topLevelWidgets() if isinstance(w, ui.SettingsDialog) and w.isVisible()),
                None,
            )
            assert dialog is not None
            assert not dialog.goal_mode.isChecked()
            dialog.goal_mode.setChecked(True)
            dialog.accept()

        assert window.settings_action.isVisible() and window.settings_action.isEnabled()
        QTimer.singleShot(0, step)
        window.settings_action.trigger()
        assert project.setting("goal_mode") == "1"
        assert window.machine.value("quick/goal_mode") == "1"

        reopened = ui.SettingsDialog(
            window._MachineDefaults(window.machine),
            window.machine,
            window,
            log_root=tmp_path,
        )
        try:
            reopened.section_nav.setCurrentRow(3)
            reopened.show()
            qt.processEvents()
            assert reopened.goal_mode.isChecked()
            assert reopened.goal_warning.isVisible()
        finally:
            reopened.done(QDialog.DialogCode.Rejected)
    finally:
        window.close()


def test_goal_fixed_fallback_keeps_phase_reviews_and_consent_without_sample_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qt = _qt()
    warnings: list[str] = []
    asks: list[str] = []
    monkeypatch.setattr(ui, "_warn", lambda _, text: warnings.append(text))
    monkeypatch.setattr(ui.MainWindow, "_schedule_goal", lambda self: None)
    kinds = _install_fake_pipeline(monkeypatch)
    project = _project_with_fallback(tmp_path)
    project_root = project.root
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    tts = local_tts.TtsConfig(engine="kokoro", python=Path(sys.executable), model=model_dir)
    assert set(voice_roles(project)) == {"narrator", "extra_male"}
    project.set_setting("goal_mode", "1")
    assert set(voice_roles(project)) == {"narrator", "extra_male"}
    project.set_setting("quick_import_state", "ready")
    project.set_setting("target_language", TARGET)
    project.set_setting("base_url", "http://127.0.0.1:8080/v1")
    project.set_setting("model", "fixture")
    project.set_voice(TARGET, "narrator", local_tts.model_identity(tts), "v1", True)
    project.set_voice(TARGET, "extra_male", local_tts.model_identity(tts), "v2", True)
    saved_voices = project.voice_assignments(TARGET, "kokoro")

    window = _isolated_window(tmp_path, monkeypatch)
    window.machine.setValue("tts/engine", "kokoro")
    window.machine.setValue("tts/python", sys.executable)
    window.machine.setValue("tts/model", str(model_dir))
    window._set_project(project)
    window.show()
    qt.processEvents()
    try:
        assert "kiểm tra danh tính" in window.spans_table.item(1, 4).text()
        assert "giọng nam phụ" in window.spans_table.item(1, 4).toolTip()
        window.task_combo.setCurrentIndex(window.task_combo.findData("translate"))
        assert not window.approve_btn.isVisible()
        assert window.run_all_btn.isEnabled()

        monkeypatch.setattr(ui, "_ask", lambda _, msg: asks.append(msg) or False)
        assert window._confirm_run(ui._RunScope("translate", TARGET, None)) is None
        assert len(asks) == 1
        assert not project.has_consent("http://127.0.0.1:8080/v1")
        assert not project.approved("translate", TARGET)
        assert project.setting("skip_estimate", "0") == "0"

        asks.clear()
        monkeypatch.setattr(ui, "_ask", lambda _, msg: asks.append(msg) or True)
        confirmed = window._confirm_run(ui._RunScope("translate", TARGET, None))
        assert confirmed is not None and confirmed[0] is not None and confirmed[1] is None
        assert len(asks) == 1
        assert project.has_consent("http://127.0.0.1:8080/v1")
        assert not project.approved("translate", TARGET)
        assert project.setting("skip_estimate", "0") == "0"

        asks.clear()
        audio = window._confirm_run(ui._RunScope("audio", TARGET, None))
        assert audio is not None and audio[0] is None and audio[1] is not None
        assert asks == []
        with pytest.raises(ValueError):
            render_book(project, tts, lambda _: None, lambda: False)
        assert not project.audio_current(1, TARGET)
        with project.db:
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1, 'phase', '1', 'done')")
        workflow.approve_phase(project, 1, engine="kokoro")
        with pytest.raises(ValueError):
            render_book(project, tts, lambda _: None, lambda: False)
        assert not project.audio_current(1, TARGET)
        with project.db:
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1, 'phase', '2', 'done')")
        workflow.approve_phase(project, 2, engine="kokoro")
        render_book(project, tts, lambda _: None, lambda: False)
        assert project.audio_current(1, TARGET)
        assert project.status(1, "audio", TARGET) == "done"
        assert workflow.phase_state(project, 3, engine="kokoro") == "done"
        assert project.voice_assignments(TARGET, "kokoro") == saved_voices
        assert kinds == [] and not warnings
    finally:
        window.close()

    with Project(project_root) as reopened:
        assert reopened.voice_assignments(TARGET, "kokoro") == saved_voices
        assert workflow.phase_state(reopened, 1, engine="kokoro") == "approved"
        assert workflow.phase_state(reopened, 2, engine="kokoro") == "approved"
        assert workflow.phase_state(reopened, 3, engine="kokoro") == "done"
        assert not reopened.approved("audio", TARGET)


def test_goal_quick_epub_pauses_at_each_phase_for_explicit_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qt = _qt()
    monkeypatch.setattr(ui, "_warn", lambda *_: None)
    monkeypatch.setattr(ui, "_info", lambda *_: None)
    monkeypatch.setattr(ui, "_ask", lambda *_: pytest.fail("Pre-authorized GOAL quick flow must not prompt"))

    model_dir = tmp_path / "model"
    model_dir.mkdir()
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    epub = _build_epub(
        tmp_path / "demo.epub",
        ["en"],
        [
            ("Chapter 1", 'Narrator opens. Alice said: "Hello there."'),
            ("Chapter 2", 'Bob replied: "Good morning." Narrator closes.'),
        ],
    )
    kinds = _install_fake_pipeline(monkeypatch)

    window = _isolated_window(tmp_path, monkeypatch)
    window.machine.setValue("quick/goal_mode", "1")
    window.machine.setValue("quick/base_url", "http://127.0.0.1:8080/v1")
    window.machine.setValue("quick/model", "fixture")
    window.machine.setValue("tts/engine", "kokoro")
    window.machine.setValue("tts/python", sys.executable)
    window.machine.setValue("tts/model", str(model_dir))
    try:
        project = _pick_project(window, monkeypatch, tmp_path / "series", create=True)
        project.allow_endpoint("http://127.0.0.1:8080/v1")
        _append_epub(window, monkeypatch, epub)
        _wait_until(qt, window, lambda: window._quick_action == "review")
        assert window.project is project
        assert project.setting("goal_mode") == "1"
        assert project.setting("quick_voice_approved") != "1"
        assert [c.id for c in project.chapters()] == [1, 2]
        assert kinds.count("script") == 2 and kinds.count("reconcile") == 2
        for cid in (1, 2):
            assert project.status(cid, "analyze", "") == "done"
            assert project.status(cid, "translate", TARGET) == "done"
            assert not project.audio_current(cid, TARGET)
        assert workflow.phase_state(project, 1, engine="kokoro") == "done"
        assert workflow.phase_state(project, 2, engine="kokoro") == "pending"
        assert window.tabs.currentWidget() is window.cast_tab
        assert window.approve_render_btn.isVisible() and window.approve_render_btn.isEnabled()

        prepared_calls = list(kinds)
        window.approve_render_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == "translation_review")
        assert kinds == prepared_calls
        assert workflow.phase_state(project, 1, engine="kokoro") == "approved"
        assert workflow.phase_state(project, 2, engine="kokoro") == "done"
        for cid in (1, 2):
            assert project.status(cid, "translate", TARGET) == "done"
            assert not project.audio_current(cid, TARGET)
        assert window.phase_combo.currentData() == 2
        assert window.approve_phase_btn.isEnabled()

        window.approve_phase_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == "audio_review")
        assert workflow.phase_state(project, 2, engine="kokoro") == "approved"
        assert workflow.phase_state(project, 3, engine="kokoro") == "done"
        for cid in (1, 2):
            assert project.status(cid, "audio", TARGET) == "done"
            assert project.audio_current(cid, TARGET)
        assert (project.root / ui.EXPORT_NAME).is_file()
        assert window.tabs.currentWidget() is window.export_tab
        assert window.phase_combo.currentData() == 3
        assert window.approve_phase_btn.isEnabled()

        window.approve_phase_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == "finished")
        assert workflow.phase_state(project, 3, engine="kokoro") == "approved"
    finally:
        window.close()


def test_goal_quick_epub_requests_consent_once_when_ungranted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qt = _qt()
    monkeypatch.setattr(ui, "_warn", lambda *_: None)
    monkeypatch.setattr(ui, "_info", lambda *_: None)

    asks: list[str] = []
    allow = {"value": False}
    monkeypatch.setattr(ui, "_ask", lambda _, msg: asks.append(msg) or allow["value"])

    model_dir = tmp_path / "model"
    model_dir.mkdir()
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    epub = _build_epub(
        tmp_path / "unauth.epub",
        ["en"],
        [
            ("Chapter 1", 'Narrator opens. Alice said: "Hello there."'),
            ("Chapter 2", 'Bob replied: "Good morning." Narrator closes.'),
        ],
    )
    kinds = _install_fake_pipeline(monkeypatch)

    window = _isolated_window(tmp_path, monkeypatch)
    window.machine.setValue("quick/goal_mode", "1")
    window.machine.setValue("quick/base_url", "http://127.0.0.1:8080/v1")
    window.machine.setValue("quick/model", "fixture")
    window.machine.setValue("tts/engine", "kokoro")
    window.machine.setValue("tts/python", sys.executable)
    window.machine.setValue("tts/model", str(model_dir))
    try:
        _pick_project(window, monkeypatch, tmp_path / "series", create=True)
        _append_epub(window, monkeypatch, epub)
        _wait_until(qt, window, lambda: window.project is not None and "Chưa cấp quyền" in window.progress_lbl.text())
        assert len(asks) == 1
        assert kinds == []
        assert window.project is not None
        assert not window.project.has_consent("http://127.0.0.1:8080/v1")
        assert window._quick_action == "prepare"

        asks.clear()
        allow["value"] = True
        window.resume_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == "review")
        assert len(asks) == 1
        assert window.project.has_consent("http://127.0.0.1:8080/v1")
        assert window.approve_render_btn.isVisible() and window.approve_render_btn.isEnabled()
        window.approve_render_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == "translation_review")
        assert window.approve_phase_btn.isEnabled()
        window.approve_phase_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == "audio_review")
        assert window.approve_phase_btn.isEnabled()
        window.approve_phase_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == "finished")
        assert len(asks) == 1
        for cid in (1, 2):
            assert window.project.status(cid, "analyze", "") == "done"
            assert window.project.status(cid, "translate", TARGET) == "done"
            assert window.project.status(cid, "audio", TARGET) == "done"
            assert window.project.audio_current(cid, TARGET)
    finally:
        window.close()


def test_goal_manual_project_auto_schedules_on_settings_save_and_respects_consent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qt = _qt()
    monkeypatch.setattr(ui, "_warn", lambda *_: None)
    monkeypatch.setattr(ui, "_info", lambda *_: None)
    monkeypatch.setattr(ui, "_ask", lambda *_: pytest.fail("Unattended manual GOAL schedule must not prompt"))

    ch1 = 'Người kể mở đầu. Alice nói: "Xin chào."'
    ch2 = 'Bob đáp: "Chào buổi sáng." Người kể kết thúc.'
    source = tmp_path / "manual.txt"
    source.write_text(ch1 + "\n\n" + ch2, encoding="utf-8")
    project = Project(tmp_path / "manual_book", create=True)
    project.import_book(source, [DraftChapter("Chương 1", ch1), DraftChapter("Chương 2", ch2)])
    project.set_setting("base_url", "http://127.0.0.1:8080/v1")
    project.set_setting("model", "fixture")

    kinds = _install_fake_pipeline(monkeypatch)

    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    try:
        def enable_goal() -> None:
            dialog = next(
                (w for w in qt.topLevelWidgets() if isinstance(w, ui.SettingsDialog) and w.isVisible()),
                None,
            )
            assert dialog is not None
            dialog.goal_mode.setChecked(True)
            dialog.accept()

        # Without consent, enabling GOAL in Settings does not auto-send.
        QTimer.singleShot(0, enable_goal)
        window._open_settings()
        qt.processEvents()
        assert kinds == []
        assert "Chưa cấp quyền" in window.progress_lbl.text()

        # With consent, saving GOAL prepares scripts and translations for every chapter.
        project.allow_endpoint("http://127.0.0.1:8080/v1")
        QTimer.singleShot(0, enable_goal)
        window._open_settings()
        _wait_until(
            qt,
            window,
            lambda: not window._busy() and all(project.status(cid, "analyze", "") == "done" for cid in (1, 2)),
        )
        assert kinds.count("script") == 2 and kinds.count("reconcile") == 2
        assert all(project.status(cid, "translate", TARGET) == "done" for cid in (1, 2))
        assert not window.approve_btn.isVisible()
        assert window.run_all_btn.isEnabled()
    finally:
        window.close()
        project.close()



@pytest.mark.parametrize("goal", [False, True])
def test_quick_and_goal_retry_chapter_and_reopen_keep_explicit_phase_reviews(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, goal: bool,
) -> None:
    qt = _qt()
    warnings: list[str] = []
    asks: list[str] = []
    monkeypatch.setattr(ui, "_warn", lambda _, msg: warnings.append(msg))
    monkeypatch.setattr(ui, "_info", lambda *_: None)
    monkeypatch.setattr(ui, "_ask", lambda _, msg: asks.append(msg) or True)

    model_dir = tmp_path / "model"
    model_dir.mkdir()
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    epub = _build_epub(
        tmp_path / "phases.epub",
        ["en"],
        [
            ("Chapter 1", 'Narrator opens. Alice said: "Hello there."'),
            ("Chapter 2", 'Bob replied: "Good morning." Narrator closes.'),
        ],
    )
    _install_fake_pipeline(monkeypatch)
    calls: list[tuple[str, str]] = []
    base_complete = ui.ChatClient.complete

    def record_complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
        if kind == "script":
            text = "".join(s["text"] for s in payload["sentences"])
        elif kind == "reconcile":
            text = payload["source_text"]
        else:
            text = ""
        calls.append((kind, text))
        return base_complete(self, instruction, payload, schema, kind=kind)

    monkeypatch.setattr(ui.ChatClient, "complete", record_complete)

    def configured_window() -> ui.MainWindow:
        win = _isolated_window(tmp_path, monkeypatch)
        win.machine.setValue("quick/goal_mode", "1" if goal else "0")
        win.machine.setValue("quick/base_url", "http://127.0.0.1:8080/v1")
        win.machine.setValue("quick/model", "fixture")
        win.machine.setValue("tts/engine", "kokoro")
        win.machine.setValue("tts/python", sys.executable)
        win.machine.setValue("tts/model", str(model_dir))
        return win

    window = configured_window()
    try:
        project = _pick_project(window, monkeypatch, tmp_path / "series", create=True)
        project.allow_endpoint("http://127.0.0.1:8080/v1")
        _append_epub(window, monkeypatch, epub)
        _wait_until(qt, window, lambda: window._quick_action == "review")
        assert sum(kind == "script" for kind, _ in calls) == 2
        assert sum(kind == "reconcile" for kind, _ in calls) == 2
        assert all(project.status(cid, "translate", TARGET) == "done" for cid in (1, 2))
        assert workflow.phase_state(project, 2, engine="kokoro") == "pending"
        assert not project.audio_current(1, TARGET) and not project.audio_current(2, TARGET)
        project_root = project.root
    finally:
        window.close()

    reopened = configured_window()
    try:
        calls.clear()
        _pick_project(reopened, monkeypatch, project_root, create=False)
        qt.processEvents()
        assert reopened._quick_action == "review"
        assert calls == []
        assert reopened.phase_combo.currentData() == 1
        reopened.resume_btn.click()
        _wait_until(qt, reopened, lambda: not reopened._busy())
        assert reopened._quick_action == "review"
        assert reopened.tabs.currentWidget() is reopened.cast_tab
        assert calls == []

        reopened.chapters_list.setCurrentRow(1)
        assert reopened._current_chapter() is not None and reopened._current_chapter().id == 2
        assert reopened.retry_chapter_btn.isVisible() and reopened.retry_chapter_btn.isEnabled()
        asks.clear()
        calls.clear()
        reopened.retry_chapter_btn.click()
        _wait_until(qt, reopened, lambda: reopened._quick_action == "review")
        assert len(asks) == 1
        script_calls = [text for kind, text in calls if kind == "script"]
        reconcile_calls = [text for kind, text in calls if kind == "reconcile"]
        assert len(script_calls) == 1 and "Bob" in script_calls[0] and "Alice" not in script_calls[0]
        assert len(reconcile_calls) == 1 and "Bob" in reconcile_calls[0] and "Alice" not in reconcile_calls[0]

        assert reopened.approve_render_btn.isVisible() and reopened.approve_render_btn.isEnabled()
        retry_calls = list(calls)
        reopened.approve_render_btn.click()
        _wait_until(qt, reopened, lambda: reopened._quick_action == "translation_review")
        assert calls == retry_calls
        assert reopened.phase_combo.currentData() == 2
        assert not reopened.project.audio_current(1, TARGET) and not reopened.project.audio_current(2, TARGET)
    finally:
        reopened.close()

    reopened2 = configured_window()
    try:
        calls.clear()
        _pick_project(reopened2, monkeypatch, project_root, create=False)
        qt.processEvents()
        assert reopened2._quick_action == "translation_review"
        assert calls == []
        assert not reopened2.project.audio_current(1, TARGET)
        reopened2.resume_btn.click()
        qt.processEvents()
        assert reopened2.tabs.currentIndex() == 0
        assert reopened2._quick_action == "translation_review"
        assert calls == []

        reopened2.chapters_list.setCurrentRow(1)
        assert reopened2._current_chapter() is not None and reopened2._current_chapter().id == 2
        assert reopened2.retry_chapter_btn.isVisible() and reopened2.retry_chapter_btn.isEnabled()
        asks.clear()
        calls.clear()
        reopened2.retry_chapter_btn.click()
        _wait_until(qt, reopened2, lambda: reopened2._quick_action == "translation_review")
        assert len(asks) == 1
        script_calls = [text for kind, text in calls if kind == "script"]
        reconcile_calls = [text for kind, text in calls if kind == "reconcile"]
        assert len(script_calls) == 1 and "Bob" in script_calls[0] and "Alice" not in script_calls[0]
        assert len(reconcile_calls) == 1 and "Bob" in reconcile_calls[0] and "Alice" not in reconcile_calls[0]
        assert not reopened2.project.audio_current(1, TARGET) and not reopened2.project.audio_current(2, TARGET)

        assert reopened2.approve_phase_btn.isEnabled()
        reopened2.approve_phase_btn.click()
        _wait_until(qt, reopened2, lambda: reopened2._quick_action == "audio_review")
        assert reopened2.phase_combo.currentData() == 3
        assert reopened2.project.audio_current(1, TARGET) and reopened2.project.audio_current(2, TARGET)
        assert reopened2.approve_phase_btn.isEnabled()
        reopened2.approve_phase_btn.click()
        _wait_until(qt, reopened2, lambda: reopened2._quick_action == "finished")
        assert workflow.phase_state(reopened2.project, 3, engine="kokoro") == "approved"
        assert not warnings
    finally:
        reopened2.close()

    reopened3 = configured_window()
    try:
        calls.clear()
        _pick_project(reopened3, monkeypatch, project_root, create=False)
        qt.processEvents()
        assert reopened3._quick_action == "finished"
        assert calls == []
        assert all(reopened3.project.audio_current(cid, TARGET) for cid in (1, 2))
    finally:
        reopened3.close()

class _DummyTtsSession:
    def __init__(self, config: local_tts.TtsConfig) -> None:
        self.config = config

    def __enter__(self) -> "_DummyTtsSession":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def voices(self, language: str | None = None) -> list[local_tts.Voice]:
        lang = language or "vi"
        return [
            local_tts.Voice("v1", "V1", lang),
            local_tts.Voice("v2", "V2", lang),
        ]

    def synthesize(self, text: str, voice_id: str, language: str, output: Path) -> None:
        assert text.strip()
        assert voice_id in {"v1", "v2"}
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"RIFFfakewav")
