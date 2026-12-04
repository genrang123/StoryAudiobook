import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from story_audiobook import project_runs
from story_audiobook.store import Project
from test_goal_ui import _isolated_window, _qt
from test_run_ui import _answer, _picker, _series


def _confirm(button):
    button.click()
    box = QApplication.activeModalWidget()
    assert isinstance(box, QMessageBox)
    assert box.defaultButton() == box.button(QMessageBox.StandardButton.No)
    return box


def test_versions_switch_all_volumes_without_starting_processing(tmp_path, monkeypatch):
    _qt()
    window, project = _series(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(window, '_start_epub_prepare', lambda **kwargs: calls.append(kwargs))
    original_db = project.database_path
    original_chapters = [(c.volume_id, c.title, c.text) for c in project.chapters()]
    with project.db:
        project.db.executemany("INSERT INTO chapter_runs VALUES (?,'analyze','','done')",
                              [(c.id,) for c in project.chapters()])
    try:
        dialog = _picker(window)
        assert 'Phiên bản dự án' in dialog.windowTitle()
        assert 'Tập 2' in dialog.selection_hint.text()
        assert window.restart_btn.text() == 'Phiên bản 1 · Bản chính'
        _answer(dialog.new, False)
        assert project.database_path == original_db and dialog.isVisible()
        window._voices_cache['vi'] = ['old voice']
        window._output_available['old output'] = True
        _answer(dialog.new)
        assert project.database_path != original_db
        fresh_db = project.database_path
        assert [(c.volume_id, c.title, c.text) for c in project.chapters()] == original_chapters
        assert project.db.execute('SELECT * FROM chapter_runs').fetchall() == []
        assert window._current_chapter().volume_id == 2
        assert window._current_chapter().title == 'Chapter 2'
        assert window._voices_cache.get('vi') != ['old voice'] and 'old output' not in window._output_available
        assert not window._busy() and not calls and window._reader is None
        assert window.restart_btn.text() == 'Phiên bản 2 · Bản thử'

        dialog = _picker(window)
        dialog.rows.setCurrentRow(0)
        assert not dialog.resume.isEnabled() and not dialog.restart.isEnabled()
        _answer(dialog.switch)
        assert project.database_path == original_db
        assert len(project.db.execute('SELECT * FROM chapter_runs').fetchall()) == 3
        assert window._current_chapter().volume_id == 2
        assert window._current_chapter().title == 'Chapter 2'

        dialog = _picker(window)
        dialog.rows.setCurrentRow(1)
        _answer(dialog.promote)
        assert [(r.active, r.main) for r in project_runs.list_runs(project)] == [(True, False), (False, True)]
        dialog = _picker(window)
        dialog.rows.setCurrentRow(1)
        assert not dialog.remove.isEnabled()
        dialog.rows.setCurrentRow(0)
        box = _confirm(dialog.remove)
        assert 'toàn dự án' in box.text()
        assert 'Cơ sở dữ liệu, nguồn và tệp xuất cũ vẫn được giữ' in box.text()
        box.button(QMessageBox.StandardButton.No).click()
        assert project.database_path == original_db
        _answer(dialog.remove)
        assert project.database_path == fresh_db
        assert [(r.number, r.active, r.main) for r in project_runs.list_runs(project)] == [(2, True, True)]
        assert not calls and window.restart_btn.text() == 'Phiên bản 2 · Bản chính'
    finally:
        window.close()


@pytest.mark.parametrize('mode', ['quick', 'edit'])
def test_resume_keeps_results_and_scopes_only_current_volume(tmp_path, monkeypatch, mode):
    _qt()
    window, project = _series(tmp_path, monkeypatch)
    calls = []
    project.set_setting('conversion_mode', mode)
    monkeypatch.setattr(window, '_advance_epub', lambda: calls.append((mode, window._run_volume)))
    with project.db:
        project.db.execute("INSERT INTO chapter_runs VALUES (1,'analyze','','done')")
    try:
        _answer(_picker(window).resume)
        assert calls == [(mode, 2)]
        assert project.setting('quick_run_volume') == '2'
        assert project.db.execute('SELECT * FROM chapter_runs').fetchall() == [(1, 'analyze', '', 'done')]
        assert len(project_runs.list_runs(project)) == 1
    finally:
        window.close()


def test_restart_requires_destructive_confirmation_and_routes_selected_epub(tmp_path, monkeypatch):
    _qt()
    window, project = _series(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(window, '_start_epub_prepare',
                        lambda **kwargs: calls.append((window._run_volume, kwargs)))
    try:
        dialog = _picker(window)
        box = _confirm(dialog.restart)
        assert 'Tập 2' in box.text() and 'phiên bản 1' in box.text()
        assert 'sửa tay' in box.text() and 'registry' in box.text()
        assert 'các tập khác' in box.text() and 'tính phí' in box.text()
        box.button(QMessageBox.StandardButton.No).click()
        assert not calls and project.setting('quick_run_volume') == ''
        _answer(dialog.restart)
        assert calls == [(2, {'retry_uncertain': True, 'restart': True})]
        assert project.setting('quick_run_volume') == '2'
        assert len(project_runs.list_runs(project)) == 1
    finally:
        window.close()


def test_empty_project_can_manage_versions_without_a_selected_epub(tmp_path, monkeypatch):
    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    project = Project(tmp_path / 'empty', create=True)
    window._set_project(project)
    window.show()
    try:
        assert window.restart_btn.isEnabled()
        dialog = _picker(window)
        assert dialog.resume.isHidden() and dialog.restart.isHidden()
        _answer(dialog.new)
        assert len(project_runs.list_runs(project)) == 2
        assert not window._chapters and window._current_chapter() is None
    finally:
        window.close()


def test_phase_one_restart_warning_distinguishes_volume_from_chapter(tmp_path, monkeypatch):
    from story_audiobook import app as ui

    _qt()
    window, project = _series(tmp_path, monkeypatch)
    prompts = []
    monkeypatch.setattr(ui, '_ask', lambda _, text: prompts.append(text) or False)
    try:
        window._run_volume = 2
        window.phase_nav.setCurrentIndex(0)
        window._restart_phase()
        assert 'toàn tập 2' in prompts[-1] and 'Xóa toàn bộ' in prompts[-1]
        assert 'sửa tay' in prompts[-1] and 'Các tập ngoài phạm vi' in prompts[-1]
        window._restart_phase(chapter_only=True)
        assert 'Chapter 2' in prompts[-1] and 'Giữ sửa tay' in prompts[-1]
        assert project.setting('quick_run_volume') == ''
    finally:
        window.close()


def test_failed_delete_run_cleanup_resyncs_ui_when_db_switched(tmp_path, monkeypatch):
    _qt()
    window, project = _series(tmp_path, monkeypatch)
    original_db = project.database_path
    try:
        dialog = _picker(window)
        _answer(dialog.new)
        new_db = project.database_path
        assert new_db != original_db

        def fail_remove(_root, _folder):
            raise OSError('locked dir')

        monkeypatch.setattr(project_runs, '_remove_directory', fail_remove)
        dialog = _picker(window)
        dialog.rows.setCurrentRow(1)
        _answer(dialog.remove)
        assert project.database_path == original_db
        assert window.restart_btn.text() == 'Phiên bản 1 · Bản chính'
    finally:
        window.close()
