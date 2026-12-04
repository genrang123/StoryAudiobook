from __future__ import annotations

import json
import sys

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest

from story_audiobook import app as ui, workflow
from story_audiobook.error_dialog import ErrorDialog
from story_audiobook.project_library import progress_summary
from story_audiobook.store import AnalysisSpan, Project
from test_goal_ui import _build_epub, _install_fake_pipeline, _isolated_window, _qt, _wait_until
from test_studio_ui import _create_book


@pytest.fixture
def quick_book(tmp_path, monkeypatch):
    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    model = tmp_path / 'model'
    model.mkdir()
    (model / 'tokens.txt').write_text('a 1\n', encoding='utf-8')
    window.machine.setValue('quick/base_url', 'http://127.0.0.1:8080/v1')
    window.machine.setValue('quick/model', 'fixture')
    window.machine.setValue('tts/engine', 'kokoro')
    window.machine.setValue('tts/python', sys.executable)
    window.machine.setValue('tts/model', str(model))
    calls = _install_fake_pipeline(monkeypatch)
    prompts = []
    monkeypatch.setattr(ui, '_ask', lambda _, text: prompts.append(text) or True)
    monkeypatch.setattr(ui, '_warn', lambda _, text: pytest.fail(text))
    source = _build_epub(tmp_path / 'New book.epub', ['en'], [
        ('One', 'A narrator speaks. A man replies.'),
        ('Two', 'The narrator closes. Another man answers.'),
    ])
    window.show()
    window._import_book(source)
    _wait_until(qt, window, lambda: bool(window.project and len(window.project.chapters()) == 2))
    try:
        yield qt, window, calls, prompts, source
    finally:
        _wait_until(qt, window, lambda: not window._busy())
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_quick_book_runs_to_validated_audio_after_one_start(quick_book):
    qt, window, calls, prompts, source = quick_book
    project = window.project
    assert project.setting('project_title') == source.stem
    assert project.setting('conversion_mode') == 'quick'
    assert calls == [] and prompts == []
    project.set_setting('quick_manual_address', '1')
    window.resume_btn.click()
    _wait_until(qt, window, lambda: window._quick_action == 'finished')
    assert len(prompts) == 1 and project.has_consent('http://127.0.0.1:8080/v1')
    assert calls.count('script') == 2 and calls.count('prescan') == 1
    for chapter in project.chapters():
        assert project.audio_current(chapter.id, 'vi')
        assert project.audio_playback_path(chapter.id, 'vi').read_bytes().startswith(b'ID3')
    assert all(workflow.phase_state(project, phase, engine='kokoro') == 'approved' for phase in (1, 2, 3))
    assert (project.output_root / workflow.quick_export_name(project)).is_file()
    assert window.tabs.currentWidget() is window.export_tab


def test_quick_skip_chapter_changes_scope_without_discarding_source(quick_book):
    qt, window, calls, _, _ = quick_book
    project = window.project
    window.chapters_list.setCurrentRow(1)
    text = window._current_chapter().text
    window.skip_chapter_btn.click()
    window.resume_btn.click()
    _wait_until(qt, window, lambda: window._quick_action == 'finished')
    assert calls.count('script') == 1
    assert project.audio_current(1, 'vi') and not project.audio_current(2, 'vi')
    assert project.chapters()[1].text == text
    assert '1/1' in window.phase_status.text()
    assert '1 chương bỏ qua' in window.phase_status.text()
    assert 'Bỏ qua' in window.audio_table.item(1, 0).text()


def test_quick_consent_decline_and_missing_runtime_make_no_requests(quick_book, monkeypatch):
    qt, window, calls, _, _ = quick_book
    monkeypatch.setattr(ui, '_ask', lambda *_: False)
    window.resume_btn.click()
    qt.processEvents()
    assert calls == [] and not window._busy()
    assert not window.project.has_consent('http://127.0.0.1:8080/v1')
    window.machine.setValue('tts/python', '')
    window.resume_btn.click()
    assert calls == [] and not window._busy()
    assert 'Thiết lập giọng' in window.progress_lbl.text()


def test_quick_uncertain_request_requires_confirmation(quick_book, monkeypatch):
    _, window, calls, _, _ = quick_book
    with window.project.db:
        window.project.db.execute("INSERT INTO work VALUES (1,'script','vi',0,'sent','uncertain')")
    window._refresh_all()
    monkeypatch.setattr(ui, '_ask', lambda *_: False)
    window.resume_btn.click()
    assert calls == [] and not window._busy()
    assert window.project.db.execute("SELECT state FROM work WHERE chapter=1 AND kind='script'").fetchone() == ('uncertain',)
    assert not window.project.audio_current(1, 'vi')


def test_pause_before_automatic_approval_and_reopen_do_not_resume(quick_book, monkeypatch):
    qt, window, calls, _, _ = quick_book
    original = ui.prepare_book

    def prepare(*args, **kwargs):
        result = original(*args, **kwargs)
        window._tasks.request_pause()
        return result

    monkeypatch.setattr(ui, 'prepare_book', prepare)
    window.resume_btn.click()
    _wait_until(qt, window, lambda: window._quick_action == 'review')
    assert workflow.phase_state(window.project, 1, engine='kokoro') == 'done'
    assert not window.project.audio_current(1, 'vi')
    root = window.project.root
    before = list(calls)
    window._set_project(None)
    window._open_project(False, folder=str(root))
    qt.processEvents()
    assert calls == before and not window._busy()
    assert not window._auto_running


def test_drag_and_drop_imports_selected_editing_mode_without_starting(tmp_path, monkeypatch):
    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    window.library_mode.setCurrentIndex(1)
    source = _build_epub(tmp_path / 'Dropped.epub', ['en'], [('One', 'A chapter.')])
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(source))])
    window.show()
    enter = QDragEnterEvent(window.rect().center(), Qt.DropAction.CopyAction, mime,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    drop = QDropEvent(QPointF(window.rect().center()), Qt.DropAction.CopyAction, mime,
                     Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    try:
        window.dragEnterEvent(enter)
        assert enter.isAccepted()
        window.dropEvent(drop)
        _wait_until(qt, window, lambda: bool(window.project and window.project.chapters()))
        assert window.project.setting('conversion_mode') == 'edit'
        assert not window.project.spans(1)
        assert not window.project.audio_current(1, 'vi')
    finally:
        window.close()


def test_drafts_follow_their_chapters_and_flush_on_close(tmp_path, monkeypatch):
    qt = _qt()
    project = _create_book(tmp_path / 'book', 'Draft book', [('One', 'First.'), ('Two', 'Second.')])
    root = project.root
    ids = []
    with project.db:
        for chapter in project.chapters():
            project.apply_analysis(chapter.id, 0, len(chapter.text), [AnalysisSpan(0, len(chapter.text), 'narrator', '')], [], {})
            span_id = project.spans(chapter.id)[0].id
            ids.append(span_id)
            project.save_generated(chapter.id, 'vi', {span_id: f'Dịch {chapter.id}'})
    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    window.translation_input.setPlainText('Bản sửa chương một.')
    window.chapters_list.setCurrentRow(1)
    window.translation_input.setPlainText('Bản sửa chương hai.')
    window.close()
    qt.processEvents()
    with Project(root) as reopened:
        assert [reopened.spans(cid, 'vi')[0].translation for cid in (1, 2)] == [
            'Bản sửa chương một.', 'Bản sửa chương hai.']


def test_invalid_draft_keeps_previous_translation_and_can_be_corrected(tmp_path, monkeypatch):
    _qt()
    project = _create_book(tmp_path / 'book', 'A book', [('One', 'A passage.')])
    with project.db:
        project.apply_analysis(1, 0, len('A passage.'), [AnalysisSpan(0, len('A passage.'), 'narrator', '')], [], {})
        span_id = project.spans(1)[0].id
        project.save_generated(1, 'vi', {span_id: 'Bản dịch trước.'})
    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    try:
        window.translation_input.setPlainText(' ')
        window.save_tr_btn.click()
        assert project.spans(1, 'vi')[0].translation == 'Bản dịch trước.'
        assert not window._prepare_project_change()
        assert window.translation_input.toPlainText() == ' '
        monkeypatch.setattr(ui.QInputDialog, 'getText', lambda *_args, **_kwargs: ('A book', True))
        root = project.root
        window._delete_project()
        assert window.project is project and root.is_dir()
        window.translation_input.setPlainText('Bản đã sửa.')
        window.translation_input.setFocus()
        window.activateWindow()
        _qt().processEvents()
        QTest.keyClick(window.translation_input, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        _qt().processEvents()
        assert project.spans(1, 'vi')[0].translation == 'Bản đã sửa.'
    finally:
        window.close()


def test_library_summary_tracks_active_version_without_mutating_project(tmp_path):
    project = _create_book(tmp_path / 'book', 'Library book', [('One', 'A passage.')])
    from story_audiobook import project_runs
    try:
        before = project.db.total_changes
        assert '1 tập · 1 chương' in progress_summary(project.root)
        assert project.db.total_changes == before
        project_runs.new_run(project)
        assert 'Phiên bản 2' in progress_summary(project.root)
    finally:
        project.close()


def test_jsonl_error_summary_uses_latest_record_and_keeps_full_details():
    _qt()
    text = '\n'.join([json.dumps({'reason': 'Failed to connect to chat server'}),
                      json.dumps({'reason': 'Chat server returned HTTP 401'})])
    dialog = ErrorDialog(text)
    try:
        assert 'quyền truy cập' in dialog.summary.text()
        assert dialog.details.toPlainText() == text
    finally:
        dialog.close()


@pytest.mark.parametrize('size', [(960, 600), (1380, 860)])
def test_native_workspace_keeps_navigation_and_transport_separate(tmp_path, monkeypatch, size):
    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    project = _create_book(tmp_path / 'book', 'A book', [('One', 'A passage.')])
    window._set_project(project)
    window.resize(*size)
    window.show()
    qt.processEvents()
    try:
        widgets = [window.sidebar_layout.itemAt(i).widget() for i in range(window.sidebar_layout.count())]
        visible = [widget for widget in widgets if widget is not None and widget.isVisible()]
        for before, after in zip(visible, visible[1:]):
            assert before.geometry().bottom() < after.geometry().top()
        assert window.workspace.mapTo(window, window.workspace.rect().bottomLeft()).y() < window.audio_player.mapTo(window, window.audio_player.rect().topLeft()).y()
        if size[1] < 740:
            assert window.section_picker.isVisible() and not window.section_nav.isVisible()
            window.section_picker.setCurrentIndex(2)
            assert window.tabs.currentWidget() is window.cast_tab
            qt.processEvents()
            for button in (window.propose_btn, window.propose_ai_btn, window.voice_whitelist_btn):
                assert button.width() >= button.fontMetrics().horizontalAdvance(button.text()) + 20
        else:
            assert window.section_nav.isVisible() and not window.section_picker.isVisible()
    finally:
        window.close()


def test_delete_project_allows_internal_runs_and_blocks_nested_projects(tmp_path, monkeypatch):
    from story_audiobook import project_runs

    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    warnings: list[str] = []
    monkeypatch.setattr(ui, '_warn', lambda _, text: warnings.append(text))
    monkeypatch.setattr(ui.QInputDialog, 'getText', lambda *_args, **_kwargs: ('Multi run book', True))
    root = tmp_path / 'book1'
    project = _create_book(root, 'Multi run book', [('One', 'A passage.')])
    project_runs.new_run(project)
    staging = root / '.project-runs' / f'.creating-{"a" * 32}'
    staging.mkdir()
    (staging / 'project.db').write_bytes(b'')
    nested = root / 'nested'
    nested.mkdir()
    nested_db = nested / 'project.db'
    nested_db.write_bytes(b'')
    other = root / '.project-runs' / 'run-000002' / 'other'
    other.mkdir()
    other_db = other / 'project.db'
    other_db.write_bytes(b'')
    window._set_project(project)
    try:
        window._delete_project()
        assert len(warnings) == 1 and 'Thư mục chứa dự án khác' in warnings[0]
        assert root.exists() and window.project is project

        nested_db.unlink()
        nested.rmdir()
        warnings.clear()
        window._delete_project()
        assert len(warnings) == 1 and 'Thư mục chứa dự án khác' in warnings[0]
        assert root.exists() and window.project is project

        other_db.unlink()
        other.rmdir()
        warnings.clear()
        window._delete_project()
        assert warnings == []
        assert window.project is None
        assert not root.exists()

        closed_root = tmp_path / 'book2'
        closed_project = _create_book(closed_root, 'Multi run book', [('One', 'A passage.')])
        try:
            project_runs.new_run(closed_project)
        finally:
            closed_project.close()
        window._refresh_recent_projects(closed_root)
        for index in range(window.recent_list.count()):
            item = window.recent_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == str(closed_root):
                window.recent_list.setCurrentRow(index)
                break
        assert window.recent_list.currentItem() is not None
        window._delete_project()
        assert warnings == []
        assert not closed_root.exists()
    finally:
        window.close()


def test_simplified_two_mode_ui_and_settings_sections(tmp_path, monkeypatch):
    from story_audiobook import settings_dialog as settings_ui

    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    project = _create_book(tmp_path / 'book', 'Two Modes', [('One', 'A passage.')])
    window._set_project(project)
    window.show()
    qt.processEvents()
    try:
        assert [window.library_mode.itemText(i) for i in range(window.library_mode.count())] == [
            'Nhanh · Tự động đến MP3',
            'Chuyên nghiệp · Duyệt giọng và bản dịch',
        ]
        assert [window.library_mode.itemData(i) for i in range(window.library_mode.count())] == ['quick', 'edit']
        assert [window.conversion_mode.itemText(i) for i in range(window.conversion_mode.count())] == [
            'Nhanh',
            'Chuyên nghiệp',
        ]
        assert [window.conversion_mode.itemData(i) for i in range(window.conversion_mode.count())] == ['quick', 'edit']
        for removed in (
            'manual_action',
            'manual_controls',
            'manual_address_action',
            'run_one_btn',
            'approve_btn',
            'run_all_btn',
            'retry_btn',
            'task_combo',
            'audio_ver',
        ):
            assert not hasattr(window, removed), f'Removed legacy attribute still present: {removed}'

        assert window.conversion_mode.currentData() == 'edit'
        assert window.retry_phase_btn.isVisible()
        assert not window.cast_table.isColumnHidden(1)
        assert not window.cast_table.isColumnHidden(3)
        assert not window.cast_table.isColumnHidden(4)

        window.conversion_mode.setCurrentIndex(window.conversion_mode.findData('quick'))
        qt.processEvents()
        assert project.setting('conversion_mode') == 'quick'
        assert not window.retry_phase_btn.isVisible()
        assert window.cast_table.isColumnHidden(1)
        assert window.cast_table.isColumnHidden(3)
        assert window.cast_table.isColumnHidden(4)

        window.conversion_mode.setCurrentIndex(window.conversion_mode.findData('edit'))
        qt.processEvents()
        assert project.setting('conversion_mode') == 'edit'
        assert window.retry_phase_btn.isVisible()
        assert not window.cast_table.isColumnHidden(1)

        dialog = settings_ui.SettingsDialog(
            project, window.machine, window,
            log_root=project.root, omni_voice_dir=window._omni_voice_dir(),
            voice_cache_path=window._voice_cache_path,
        )
        try:
            assert [dialog.section_nav.item(i).text() for i in range(dialog.section_nav.count())] == [
                'Kết nối AI', 'Giọng đọc offline', 'Ngôn ngữ', 'Chi phí',
            ]
            assert not hasattr(dialog, 'goal_mode')
            assert not hasattr(dialog, 'skip')
        finally:
            dialog.reject()
            dialog.deleteLater()
    finally:
        window.close()
