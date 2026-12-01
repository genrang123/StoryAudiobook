from __future__ import annotations
import sys
from pathlib import Path
import threading

import pytest
from PySide6.QtTest import QTest

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtWidgets import QComboBox, QTableWidget, QTableWidgetItem, QTreeWidget

from story_audiobook import app as ui
from story_audiobook import design
from story_audiobook.importers import DraftChapter
from story_audiobook.store import AnalysisSpan, Project, StoryFact
from test_goal_ui import _build_epub, _isolated_window, _qt, _wait_until


def _create_book(root, title: str, chapters: list[tuple[str, str]]) -> Project:
    project = Project(root, create=True)
    epub = _build_epub(root / f"{root.name}.epub", ["en"], chapters)
    project.append_volume(epub, [DraftChapter(name, text) for name, text in chapters])
    project.set_setting("project_title", title)
    project.set_setting("source_language", "en")
    project.set_setting("target_language", "vi")
    return project


def test_design_tokens_and_idempotent_application():
    qt = _qt()
    design.apply_design(qt)
    first_palette = qt.palette()
    first_qss = qt.styleSheet()

    assert design.ACCENT == "#7775E7"
    assert design.ACCENT_HOVER == "#8A88F0"
    assert design.FONT_SIZE == 13
    assert qt.font().pixelSize() == 13
    assert first_palette.highlight().color().name().lower() == design.ACCENT.lower()
    assert "QWidget#studioSidebar" in first_qss
    assert "QWidget#studioPipeline" in first_qss
    assert "QListWidget#workspaceNav" in first_qss
    assert "QStatusBar" in first_qss

    design.apply_design(qt)
    assert qt.styleSheet() == first_qss

    table = QTableWidget(2, 2)
    table.setItem(0, 0, QTableWidgetItem("Alpha"))
    table.setItem(1, 0, QTableWidgetItem("Beta"))
    original_triggers = table.editTriggers()
    design.style_table(table)
    assert table.editTriggers() == original_triggers
    assert not table.isSortingEnabled()

    visible = design.filter_table(table, "beta")
    assert visible == 1
    assert table.isRowHidden(0)
    assert not table.isRowHidden(1)


def test_library_search_filters_and_opens_matching_project(tmp_path, monkeypatch):
    _qt()
    library = tmp_path / "library"
    _create_book(library / "alpha", "Alpha Tale", [("One", "First text.")]).close()
    _create_book(library / "beta", "Beta Chronicle", [("One", "Second text.")]).close()

    window = _isolated_window(tmp_path, monkeypatch)
    window.show()
    try:
        assert window.pages.currentIndex() == 0
        assert window.recent_list.count() == 2

        window.library_search.setText("beta")
        hidden = [window.recent_list.item(i).isHidden() for i in range(window.recent_list.count())]
        visible_items = [
            window.recent_list.item(i)
            for i in range(window.recent_list.count())
            if not window.recent_list.item(i).isHidden()
        ]
        assert hidden.count(True) == 1
        assert len(visible_items) == 1
        assert "Beta Chronicle" in visible_items[0].text()

        window.recent_list.itemActivated.emit(visible_items[0])
        assert window.project is not None
        assert window.project.setting("project_title") == "Beta Chronicle"

        window.library_search.clear()
        assert all(not window.recent_list.item(i).isHidden() for i in range(window.recent_list.count()))
    finally:
        window.close()


def test_chapter_and_span_filters_preserve_indices_and_save_selected_target(tmp_path, monkeypatch):
    _qt()
    ch1_text = "Narrator opens."
    ch2_text = 'Narrator waits. "Hold the gate!" Alice shouted.'
    project = _create_book(
        tmp_path / "library" / "book",
        "Filtered Book",
        [("Morning Gate", ch1_text), ("Night Watch", ch2_text)],
    )
    ch1, ch2 = project.chapters()
    with project.db:
        project.apply_analysis(ch1.id, 0, len(ch1_text), [AnalysisSpan(0, len(ch1_text), "narrator", "")], [], {})
        project.apply_analysis(
            ch2.id,
            0,
            len(ch2_text),
            [AnalysisSpan(0, 16, "narrator", ""), AnalysisSpan(16, len(ch2_text), "review", "")],
            [],
            {},
        )
        spans = project.spans(ch2.id)
        project.save_generated(ch2.id, "vi", {spans[0].id: "Người kể chờ.", spans[1].id: "Alice hét lên."})

    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    try:
        window.chapter_search.setText("Night")
        assert len(window._visible_chapters) == 2
        assert window.chapters_list.item(0).isHidden()
        assert not window.chapters_list.item(1).isHidden()

        window.chapters_list.setCurrentRow(1)
        assert window.source_edit.toPlainText() == ch2_text
        assert len(window._spans) == 2

        window.span_search.setText("Alice")
        assert len(window._spans) == 2
        assert window.spans_table.isRowHidden(0)
        assert not window.spans_table.isRowHidden(1)

        assert window._current_span().id == spans[1].id
        narrator_idx = next(i for i in range(window.role_combo.count())
                            if window.role_combo.itemData(i) == ("narrator", None))
        assert narrator_idx >= 0
        window.role_combo.setCurrentIndex(narrator_idx)
        window.save_role_btn.click()

        updated = project.spans(ch2.id, "vi")
        assert updated[1].role == "narrator"
        assert updated[0].role == "narrator"

        window.span_search.clear()
        assert not window.spans_table.isRowHidden(0)

        window.span_search.setText("no matching segment")
        assert window._current_span() is None
        assert not window.save_role_btn.isEnabled()
        assert not window.save_tr_btn.isEnabled()
        window.span_search.clear()
        if isinstance(window.span_filter, QComboBox) and window.span_filter.count() > 1:
            review_idx = next(
                (
                    i
                    for i in range(1, window.span_filter.count())
                    if "duyệt" in window.span_filter.itemText(i).casefold()
                    or "review" in str(window.span_filter.itemData(i)).casefold()
                ),
                1,
            )
            window.span_filter.setCurrentIndex(review_idx)
            assert len(window._spans) == 2
            window.span_filter.setCurrentIndex(0)
            assert not window.spans_table.isRowHidden(0)
            assert not window.spans_table.isRowHidden(1)
    finally:
        window.close()


def test_translation_preview_readonly_and_manual_input_persistence(tmp_path, monkeypatch):
    _qt()
    text = "Narrator speaks softly."
    project = _create_book(tmp_path / "library" / "trbook", "Translation Book", [("One", text)])
    chapter = project.chapters()[0]
    with project.db:
        project.apply_analysis(chapter.id, 0, len(text), [AnalysisSpan(0, len(text), "narrator", "")], [], {})
        span_id = project.spans(chapter.id)[0].id
        project.save_generated(chapter.id, "vi", {span_id: "Bản dịch máy."})

    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    try:
        assert window.translation_edit.isReadOnly()
        assert "Bản dịch máy." in window.translation_edit.toPlainText()

        window.segments_btn.click()
        window.edit_translation_btn.click()
        assert window.edit_translation_btn.isChecked()
        assert window.translation_edit.isReadOnly()
        assert window.translation_input.isVisible()

        window.translation_input.setPlainText("Bản dịch sửa tay.")
        window.save_tr_btn.click()

        saved_span = project.spans(chapter.id, "vi")[0]
        assert saved_span.translation == "Bản dịch sửa tay."
        assert project.db.execute("SELECT edited FROM translations WHERE span=? AND language='vi'", (saved_span.id,)).fetchone() == ("Bản dịch sửa tay.",)
        assert "Bản dịch sửa tay." in window.translation_edit.toPlainText()
        assert window.translation_edit.isReadOnly()

        window.translation_input.setPlainText("Bản nháp chưa lưu.")
        window.tabs.setCurrentIndex(1)
        window.tabs.setCurrentIndex(2)
        window.tabs.setCurrentIndex(0)
        assert window.translation_input.toPlainText() == "Bản nháp chưa lưu."
        assert window.edit_translation_btn.isChecked()
        assert window.translation_edit.isReadOnly()
    finally:
        window.close()


def test_profile_nav_filters_and_glossary_hidden_rows_preserved(tmp_path, monkeypatch):
    _qt()
    monkeypatch.setattr(ui, "_info", lambda *_: None)
    text = "Alice met Bob near the gate."
    project = _create_book(tmp_path / "library" / "profilebook", "Profile Book", [("One", text)])
    chapter = project.chapters()[0]
    with project.db:
        project.apply_analysis(
            chapter.id,
            0,
            len(text),
            [AnalysisSpan(0, len(text), "character", "Alice")],
            [
                StoryFact(0, 5, "role", "Fact Alpha", "Alice"),
                StoryFact(10, 13, "role", "Fact Beta", "Bob"),
            ],
            {"Ali": "Alice", "Bobby": "Bob"},
        )
    project.replace_glossary("vi", {"sword": "kiếm", "shield": "khiên"})

    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    try:
        window.tabs.setCurrentIndex(1)

        window.profile_nav.setCurrentRow(0)
        assert window.profile_pages.currentIndex() == 0
        window.character_search.setText("alice")
        hidden_chars = [window.chars_table.isRowHidden(r) for r in range(window.chars_table.rowCount())]
        assert hidden_chars.count(False) == 1

        window.profile_nav.setCurrentRow(1)
        assert window.profile_pages.currentIndex() == 1
        assert window.glossary_table.rowCount() == 2
        window.glossary_search.setText("sword")
        sword_row = next(
            r for r in range(window.glossary_table.rowCount()) if window.glossary_table.item(r, 0).text() == "sword"
        )
        shield_row = 1 - sword_row
        assert window.glossary_table.isRowHidden(shield_row)
        assert not window.glossary_table.isRowHidden(sword_row)

        window.glossary_table.item(sword_row, 1).setText("trường kiếm")
        window.glossary_save.click()
        assert project.glossary("vi") == {"shield": "khiên", "sword": "trường kiếm"}

        window.profile_nav.setCurrentRow(2)
        assert window.profile_pages.currentIndex() == 2
        window.fact_search.setText("Beta")
        hidden_facts = [window.facts_table.isRowHidden(r) for r in range(window.facts_table.rowCount())]
        assert hidden_facts.count(False) == 1
    finally:
        window.close()


def test_cast_view_toggle_and_search_without_cell_widgets(tmp_path, monkeypatch):
    _qt()
    text = "Alice spoke."
    project = _create_book(tmp_path / "library" / "castbook", "Cast Book", [("One", text)])
    chapter = project.chapters()[0]
    with project.db:
        project.apply_analysis(chapter.id, 0, len(text), [AnalysisSpan(0, len(text), "character", "Alice")], [], {})
    char_id = project.characters()[0][0]
    project.set_voice("vi", "narrator", "vieneu:fixture", "voice-narrator", True)
    project.set_voice("vi", f"character:{char_id}", "vieneu:fixture", "voice-alice", False)

    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    try:
        window.tabs.setCurrentIndex(2)
        assert window.cast_view.currentIndex() == 0
        assert window.cast_stack.currentWidget() is window.cast_table
        assert window.cast_table.cellWidget(0, 2) is None
        assert window.voice_picker is not None
        assert window.cast_lock is not None

        window.cast_search.setText("Alice")
        visible_rows = [r for r in range(window.cast_table.rowCount()) if not window.cast_table.isRowHidden(r)]
        assert len(visible_rows) == 1
        assert "Alice" in window.cast_table.item(visible_rows[0], 0).text()

        assert window.cast_table.item(window.cast_table.currentRow(), 0).text() == "Alice"
        window.cast_view.setCurrentIndex(1)
        assert isinstance(window.voice_groups, QTreeWidget)
        assert window.cast_stack.currentWidget() is window.voice_groups
        assert window.voice_groups.topLevelItemCount() >= 1

        window.tabs.setCurrentIndex(0)
        window.tabs.setCurrentIndex(2)
        assert window.cast_search.text() == "Alice"
        assert window.cast_view.currentIndex() == 1
    finally:
        window.close()


def test_filtered_cast_saves_visible_role_and_disables_empty_results(tmp_path, monkeypatch):
    _qt()
    text = "Alice spoke."
    project = _create_book(tmp_path / "library" / "voices", "Voice Book", [("One", text)])
    chapter = project.chapters()[0]
    with project.db:
        project.apply_analysis(chapter.id, 0, len(text), [AnalysisSpan(0, len(text), "character", "Alice")], [], {})
    char_id = project.characters()[0][0]
    project.set_voice("vi", "narrator", "vieneu:saved-model", "narrator", True)
    project.set_voice("vi", f"character:{char_id}", "vieneu:saved-model", "alice", False)
    window = _isolated_window(tmp_path, monkeypatch)
    model = tmp_path / "model"
    model.mkdir()
    (model / "config.json").write_text("{}", encoding="utf-8")
    window.machine.setValue("tts/engine", "vieneu")
    window.machine.setValue("tts/python", sys.executable)
    window.machine.setValue("tts/model", str(model))
    window.machine.setValue("tts/hf_cache", str(tmp_path))
    window._set_project(project)
    window._voices_cache["vi"] = [ui.Voice(name, name, "vi") for name in ("narrator", "alice", "replacement")]
    window._refresh_cast()
    window.show()
    try:
        window.tabs.setCurrentWidget(window.cast_tab)
        window.cast_search.setText("Alice")
        window.voice_picker.setCurrentIndex(window.voice_picker.findData("replacement"))
        window.save_cast_btn.click()
        saved = project.voice_assignments("vi", "vieneu")
        assert saved["narrator"] == ("vieneu:saved-model", "narrator", True)
        assert saved[f"character:{char_id}"][1] == "replacement"

        window.cast_search.setText("no matching role")
        assert not window.save_cast_btn.isEnabled()
        assert not window.voice_picker.isEnabled()
        assert not window.cast_lock.isEnabled()
        assert not window.preview_voice_btn.isEnabled()
    finally:
        window.close()


def test_activity_toggle_fits_status_bar_and_retains_hidden_log(tmp_path, monkeypatch):
    qt = _qt()
    project = _create_book(tmp_path / "library" / "activity", "Activity", [("One", "Local text.")])
    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.resize(1280, 720)
    window.show()
    try:
        qt.processEvents()
        assert window.statusBar().rect().contains(window.activity_btn.geometry())
        window.progress_log.appendPlainText("Local operation completed")
        assert not window.progress_log.isVisible()
        window.activity_btn.click()
        assert window.progress_log.isVisible()
        window.activity_btn.click()
        assert not window.progress_log.isVisible()
        window.activity_btn.click()
        assert window.progress_log.toPlainText() == "Local operation completed"
    finally:
        window.close()


def test_engine_switch_restores_saved_cast_without_pending_voices_or_catalog_leaks(tmp_path, monkeypatch):
    qt = _qt()
    warnings = []
    opened = []
    monkeypatch.setattr(ui, "_warn", lambda _, message: warnings.append(message))
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    project = _create_book(tmp_path / "library" / "engines", "Engine Voices", [("One", "First text.")])
    with project.db:
        project.apply_analysis(1, 0, len('First text.'), [AnalysisSpan(0, len('First text.'), 'narrator', '')], [], {})
    project.set_voice("vi", "narrator", "vieneu:fixture", "saved-vieneu", True)
    project.set_voice("vi", "narrator", "omnivoice:fixture", "saved-omni", False)
    model = tmp_path / "model"
    model.mkdir()
    preview = tmp_path / "omni.wav"
    preview.write_bytes(b"RIFFsample")
    window = _isolated_window(tmp_path, monkeypatch)
    window.machine.setValue("tts/engine", "vieneu")
    window._set_project(project)
    window.show()
    window.tabs.setCurrentWidget(window.cast_tab)

    def switch(engine):
        def drive():
            dialog = next(w for w in qt.topLevelWidgets() if isinstance(w, ui.SettingsDialog) and w.isVisible())
            dialog.engine.setCurrentText(engine)
            dialog.python.setText(sys.executable)
            dialog.model_dir.setText(str(model))
            dialog.hf_cache.setText(str(tmp_path) if engine == "vieneu" else "")
            dialog.accept()

        QTimer.singleShot(0, drive)
        window._open_settings()
        assert window.machine.value("tts/engine") == engine

    try:
        window._voices_cache["vi"] = [ui.Voice(v, v, "vi") for v in ("saved-vieneu", "unsaved-vieneu")]
        window._catalog_state["vi"] = "VieNeu catalog"
        window._refresh_cast()
        window.voice_picker.setCurrentIndex(window.voice_picker.findData("unsaved-vieneu"))
        assert window.cast_table.item(0, 4).text() == "Chưa lưu"

        switch("omnivoice")
        assert window.cast_table.item(0, 2).data(Qt.ItemDataRole.UserRole) == "saved-omni"
        assert not window.cast_lock.isChecked()
        assert window.voice_picker.findData("unsaved-vieneu") == -1
        assert not window._voices_cache and not window._catalog_state
        window._voices_cache["vi"] = [ui.Voice("saved-omni", "Omni", "vi", description="low pitch",
                                               sample_text="A sample.", preview=preview)]
        window._refresh_cast()
        assert window.omni_voice_description.text() == "low pitch"
        window.preview_voice_btn.click()
        assert opened == [preview]

        switch("vieneu")
        assert window.cast_table.item(0, 2).data(Qt.ItemDataRole.UserRole) == "saved-vieneu"
        assert window.cast_lock.isChecked()
        assert window.voice_picker.findData("saved-omni") == -1
        assert project.voice_assignments("vi", "vieneu")["narrator"] == ("vieneu:fixture", "saved-vieneu", True)
        assert project.voice_assignments("vi", "omnivoice")["narrator"] == ("omnivoice:fixture", "saved-omni", False)
        assert not warnings
    finally:
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_narrator_character_can_be_reviewed_without_changing_narration_to_dialogue(tmp_path, monkeypatch):
    qt = _qt()
    narration, dialogue = 'My name is Alice. ', '"I will go."'
    text = narration + dialogue
    project = _create_book(tmp_path / "library" / "book", "Narrator identity", [("One", text)])
    chapter = project.chapters()[0]
    with project.db:
        project.apply_analysis(chapter.id, 0, len(text), [
            AnalysisSpan(0, len(narration), "narrator", "Alice"),
            AnalysisSpan(len(narration), len(text), "character", "Alice"),
        ], [], {})
    alice = project.spans(chapter.id)[0].character_id
    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    try:
        qt.processEvents()
        assert window.spans_table.item(0, 2).text() == "Người kể: Alice"
        assert window.role_combo.currentData() == ("narrator", alice)
        independent = next(i for i in range(window.role_combo.count())
                           if window.role_combo.itemData(i) == ("narrator", None))
        window.role_combo.setCurrentIndex(independent)
        window.save_role_btn.click()
        assert project.spans(chapter.id)[0].character_id is None
        identified = next(i for i in range(window.role_combo.count())
                          if window.role_combo.itemData(i) == ("narrator", alice))
        window.role_combo.setCurrentIndex(identified)
        window.save_role_btn.click()
        span = project.spans(chapter.id)[0]
        assert (span.role, span.character_id, span.manual) == ("narrator", alice, True)
        assert window.spans_table.item(0, 2).text() == "Người kể: Alice"
        roles = [window.cast_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                 for row in range(window.cast_table.rowCount())]
        assert f"character:{alice}" in roles and "narrator" not in roles
    finally:
        window.close()


def test_script_warning_and_inner_thought_editor_preserve_bound_voice(tmp_path, monkeypatch):
    from story_audiobook.registry import register_character
    from story_audiobook.script_pipeline import voice_role_for_span

    qt = _qt()
    text = 'I waited. “Hello.”'
    project = _create_book(tmp_path / 'library' / 'script', 'Script', [('One', text)])
    chapter = project.chapters()[0]
    with project.db:
        alice = register_character(project, 'Alice')
        bob = register_character(project, 'Bob')
        project.apply_analysis(chapter.id, 0, len(text), [AnalysisSpan(0, 10, 'narrator', 'Alice'),
                                                        AnalysisSpan(10, len(text), 'extra_male', '')], [], {})
        first, second = project.spans(chapter.id)
        project.db.execute("UPDATE spans SET segment_type='inner_thought', emotion='anxious' WHERE id=?", (first.id,))
        project.db.execute('INSERT INTO script_warnings VALUES (?,?,?,?,?)',
                           (chapter.id, second.start, second.end, 'invalid_speaker', 'ID không hợp lệ; dùng vai phụ nam.'))
        project.save_generated(chapter.id, 'vi', {first.id: 'Mình đợi.', second.id: '“Chào.”'})
    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    try:
        window.segments_btn.click()
        qt.processEvents()
        table = window.spans_table
        assert 'Nội tâm' in table.item(0, 2).text() and 'Alice' in table.item(0, 2).text()
        assert alice in table.item(0, 2).toolTip() and 'anxious' in table.item(0, 2).toolTip()
        assert 'kiểm tra danh tính' in table.item(1, 4).text()
        assert 'ID không hợp lệ' in table.item(1, 4).toolTip()
        assert window.role_combo.currentData() == ('narrator', 1)
        choices = [window.role_combo.itemData(i) for i in range(window.role_combo.count())]
        assert ('crowd', None) in choices and ('extra_female', None) in choices
        window.role_combo.setCurrentIndex(choices.index(('character', 2)))
        window.save_role_btn.click()
        changed = project.spans(chapter.id)[0]
        assert changed.segment_type == 'inner_thought' and changed.pov_character_id == bob
        assert voice_role_for_span(project, changed) == 'character:2'
    finally:
        window.close()


def test_unresolved_first_person_keeps_neutral_role_and_visible_review_warning(tmp_path, monkeypatch):
    from story_audiobook.script_pipeline import validate_chapter

    qt = _qt()
    root = tmp_path / 'library' / 'unknown-narrator'
    with _create_book(root, 'Unknown narrator', [('One', 'I waited.')]) as project:
        chapter = project.chapters()[0]
        with project.db:
            project.apply_analysis(chapter.id, 0, len(chapter.text),
                                   [AnalysisSpan(0, len(chapter.text), 'narrator', '')], [], {})
            span = project.spans(chapter.id)[0]
            project.db.execute("UPDATE spans SET segment_type='narration',speaker_id='SYS_NARRATOR',"
                               "pov_type='first_person',pov_character_id=NULL WHERE id=?", (span.id,))
        project.set_translation(span.id, 'vi', 'Tôi chờ.')
        validate_chapter(project, chapter.id)
    window = _isolated_window(tmp_path, monkeypatch)
    window.show()
    try:
        window._open_project(False, folder=str(root))
        qt.processEvents()
        window._refresh_spans()
        assert window.spans_table.rowCount() == 1
        assert 'kiểm tra danh tính' in window.spans_table.item(0, 4).text()
        assert window.spans_table.item(0, 4).toolTip()
        assert 'first_person' in window.spans_table.item(0, 2).toolTip()
        assert 'Vai phụ' not in window.spans_table.item(0, 2).text()
        assert window.project.spans(chapter.id, 'vi')[0].pov_character_id is None
    finally:
        window.close()


@pytest.mark.parametrize('outcome', ['complete', 'pause', 'error'])
def test_elapsed_timer_ticks_freezes_and_resets_for_worker(tmp_path, monkeypatch, outcome):
    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    clock = [100.0]
    release = threading.Event()
    monkeypatch.setattr(ui, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(ui, '_warn', lambda *_: None)

    def job(progress):
        release.wait(3)
        if outcome == 'error':
            raise ValueError('Local test failure')
        if outcome == 'pause':
            raise ui.PausedError()

    window.show()
    try:
        assert window.elapsed_lbl.isHidden()
        window._start_worker(job, lambda _: None, stage='preview')
        assert window.elapsed_lbl.text() == 'Thời gian: 00:00:00'
        clock[0] += 3661.9
        QTest.qWait(350)
        assert window.elapsed_lbl.isVisible()
        assert window.elapsed_lbl.text() == 'Thời gian: 01:01:01'
        assert window.statusBar().rect().contains(window.elapsed_lbl.geometry())
        if outcome == 'pause':
            window._request_pause()
            assert window._elapsed_timer.isActive()
        release.set()
        _wait_until(qt, window, lambda: True)
        assert not window._elapsed_timer.isActive()
        clock[0] += 10
        QTest.qWait(300)
        assert window.elapsed_lbl.text() == 'Thời gian: 01:01:01'
        assert 'Thời gian: 01:01:01' in window.progress_log.toPlainText()
        window._start_worker(lambda _: None, lambda _: None, stage='preview')
        assert window.elapsed_lbl.text() == 'Thời gian: 00:00:00'
        _wait_until(qt, window, lambda: True)
        assert not window._elapsed_timer.isActive()
    finally:
        release.set()
        _wait_until(qt, window, lambda: True)
        window.close()


def _emotion_import_window(tmp_path, monkeypatch):
    _qt()
    text = "Alice spoke."
    project = _create_book(tmp_path / "library" / "emotions", "Emotion samples", [("One", text)])
    chapter = project.chapters()[0]
    with project.db:
        project.apply_analysis(chapter.id, 0, len(text), [AnalysisSpan(0, len(text), "character", "Alice")], [], {})
    role = f"character:{project.characters()[0][0]}"
    project.set_voice("vi", "narrator", "omnivoice:fixture", "narrator-base", True)
    project.set_voice("vi", role, "omnivoice:fixture", "selected-base", False)
    window = _isolated_window(tmp_path, monkeypatch)
    window.machine.setValue("tts/engine", "omnivoice")
    model = tmp_path / "model"
    window.tabs.setCurrentWidget(window.cast_tab)
    model.mkdir()
    config = ui.TtsConfig("omnivoice", Path(sys.executable), model, voice_dir=tmp_path / "voices")
    monkeypatch.setattr(window, "_tts_config", lambda: config)
    window._set_project(project)
    voices = [ui.Voice("narrator-base", "Người kể", "vi"), ui.Voice("selected-base", "Alice gốc", "vi")]
    window._voices_cache["vi"] = voices
    window._refresh_cast()
    for row in range(window.cast_table.rowCount()):
        if window.cast_table.item(row, 0).data(Qt.ItemDataRole.UserRole) == role:
            window.cast_table.setCurrentCell(row, 0)
            break
    return window, project, voices


@pytest.mark.parametrize("emotion", ["neutral", "angry", "sad", "happy"])
def test_import_emotion_sample_uses_selected_base_and_keeps_cast(tmp_path, monkeypatch, emotion):
    window, project, voices = _emotion_import_window(tmp_path, monkeypatch)
    before = project.voice_assignments("vi", "omnivoice")
    reference = tmp_path / "my-reference.wav"
    transcript = "Đây là đúng lời tôi nói trong bản thu."
    calls = []
    opened = []
    variant = ui.Voice("variant", f"Alice gốc ({emotion})", "vi", preview=reference,
                       base_voice_id="selected-base", emotion=emotion)

    class Session:
        def __init__(self, config):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def create_voice(self, *args, **kwargs):
            calls.append((args, kwargs))
            return variant, reference

        def voices(self, language):
            return voices + [variant]

    monkeypatch.setattr(ui, "TtsSession", Session)
    monkeypatch.setattr(ui.QFileDialog, "getOpenFileName", lambda *_: (str(reference), "WAV (*.wav)"))
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)

    def drive(dialog):
        assert dialog.windowTitle() == "Thêm mẫu cảm xúc"
        assert "Alice gốc" in [label.text() for label in dialog.findChildren(ui.QLabel)]
        combo = next(w for w in dialog.findChildren(QComboBox) if w.accessibleName() == "Cảm xúc của bản thu")
        assert [combo.itemData(i) for i in range(combo.count())] == ["neutral", "angry", "sad", "happy"]
        text = next(w for w in dialog.findChildren(ui.LineEdit) if w.accessibleName() == "Lời chính xác trong bản thu")
        assert not text.text()
        buttons = dialog.findChild(ui.QDialogButtonBox)
        buttons.button(ui.QDialogButtonBox.StandardButton.Ok).click()
        assert dialog.result() != ui.QDialog.DialogCode.Accepted
        text.setText(transcript)
        combo.setCurrentIndex(combo.findData(emotion))
        assert text.text() == transcript
        next(w for w in dialog.findChildren(ui.PushButton) if w.text() == "Chọn WAV…").click()
        buttons.button(ui.QDialogButtonBox.StandardButton.Ok).click()
        return dialog.result()

    monkeypatch.setattr(ui.QDialog, "exec", drive)
    try:
        assert window.add_emotion_sample_btn.isEnabled()
        window.add_emotion_sample_btn.click()
        _wait_until(_qt(), window, lambda: True)
        assert calls == [((f"Alice gốc ({emotion})", "vi", transcript),
                          {"reference": str(reference), "base_voice_id": "selected-base", "emotion": emotion})]
        assert project.voice_assignments("vi", "omnivoice") == before
        assert window.voice_picker.currentData() == "selected-base"
        assert window.voice_picker.findData("variant") == -1
        assert f"{emotion}: {variant.label}" in window.omni_voice_description.text()
        assert opened == [reference]
    finally:
        _wait_until(_qt(), window, lambda: True)
        window.close()


def test_emotion_sample_controls_require_idle_existing_base_omnivoice(tmp_path, monkeypatch):
    window, project, voices = _emotion_import_window(tmp_path, monkeypatch)
    variant = ui.Voice("variant", "Alice buồn", "vi", base_voice_id="selected-base", emotion="sad")
    window._voices_cache["vi"] = voices + [variant, ui.Voice("wrong-language", "English", "en")]
    window._refresh_cast()
    busy = [False]
    monkeypatch.setattr(window, "_busy", lambda: busy[0])
    try:
        assert window.add_emotion_sample_btn.isEnabled()
        assert window.voice_picker.findData("variant") == -1
        busy[0] = True
        window._update_controls()
        assert not window.add_emotion_sample_btn.isEnabled()
        busy[0] = False
        window._update_controls()
        assert window.add_emotion_sample_btn.isEnabled()
        window.voice_picker.setCurrentIndex(window.voice_picker.findData("wrong-language"))
        assert not window.add_emotion_sample_btn.isEnabled()
        window.voice_picker.setCurrentIndex(0)
        assert not window.add_emotion_sample_btn.isEnabled()
        window.voice_picker.setCurrentIndex(window.voice_picker.findData("selected-base"))
        assert window.add_emotion_sample_btn.isEnabled()
        window._voices_cache["vi"] = [voices[0]]
        window._refresh_voice_metadata()
        assert not window.add_emotion_sample_btn.isEnabled()
        window._voices_cache["vi"] = voices + [variant]
        item = window.cast_table.item(window.cast_table.currentRow(), 2)
        item.setData(Qt.ItemDataRole.UserRole, "variant")
        window._refresh_voice_details()
        assert not window.add_emotion_sample_btn.isEnabled()
        item.setData(Qt.ItemDataRole.UserRole, "selected-base")
        window.machine.setValue("tts/engine", "vieneu")
        window._update_controls()
        assert not window.add_emotion_sample_btn.isEnabled()
        window.machine.setValue("tts/engine", "omnivoice")
        window.cast_search.setText("no matching role")
        assert not window.add_emotion_sample_btn.isEnabled()
    finally:
        window.close()


def test_emotion_sample_dialog_explains_existing_mapping_without_overwrite(tmp_path, monkeypatch):
    window, project, voices = _emotion_import_window(tmp_path, monkeypatch)
    variant = ui.Voice("existing-neutral", "Alice calme", "vi", base_voice_id="selected-base", emotion="neutral")
    window._voices_cache["vi"] = voices + [variant]
    window._refresh_voice_metadata()
    submitted = []
    monkeypatch.setattr(window, "_start_worker", lambda *args, **kwargs: submitted.append(args))

    def drive(dialog):
        labels = "\n".join(w.text() for w in dialog.findChildren(ui.QLabel))
        assert "neutral: Alice calme" in labels
        assert "Không ghi đè" in labels
        assert "5–10 giây" in labels
        combo = next(w for w in dialog.findChildren(QComboBox) if w.accessibleName() == "Cảm xúc của bản thu")
        ok = dialog.findChild(ui.QDialogButtonBox).button(ui.QDialogButtonBox.StandardButton.Ok)
        assert not ok.isEnabled()
        combo.setCurrentIndex(combo.findData("sad"))
        assert ok.isEnabled()
        combo.setCurrentIndex(combo.findData("neutral"))
        assert not ok.isEnabled()
        dialog.reject()
        return dialog.result()

    monkeypatch.setattr(ui.QDialog, "exec", drive)
    try:
        window.add_emotion_sample_btn.click()
        assert not submitted
        assert "neutral: Alice calme" in window.omni_voice_description.text()
    finally:
        window.close()
