import sys

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from story_audiobook import app as ui, volume_runs, workflow
from story_audiobook.importers import DraftChapter
from story_audiobook.run_ui import RunDialog
from story_audiobook.store import Project
from test_goal_ui import _build_epub, _install_fake_pipeline, _isolated_window, _qt, _wait_until


def _series(tmp_path, monkeypatch):
    window = _isolated_window(tmp_path, monkeypatch)
    project = Project(tmp_path / 'series', create=True)
    for n, texts in enumerate((['Other unfinished volume.'], ['First chapter.', 'Second chapter.']), 1):
        titles = [(f'Chapter {i}', text) for i, text in enumerate(texts, 1)]
        epub = _build_epub(tmp_path / f'volume-{n}.epub', ['en'], titles)
        project.append_volume(epub, [DraftChapter(title, text) for title, text in titles])
    project.set_setting('quick_import_state', 'ready')
    project.set_setting('source_language', 'en')
    project.set_setting('target_language', 'vi')
    window._set_project(project)
    window.show()
    window.volume_combo.setCurrentIndex(window.volume_combo.findData(2))
    window.chapters_list.setCurrentRow(1)
    return window, project


def _picker(window):
    window.restart_btn.click()
    picker = QApplication.activeModalWidget()
    assert isinstance(picker, RunDialog)
    return picker


def _answer(button, yes=True):
    button.click()
    box = QApplication.activeModalWidget()
    assert isinstance(box, QMessageBox)
    assert box.defaultButton() == box.button(QMessageBox.StandardButton.No)
    box.button(QMessageBox.StandardButton.Yes if yes else QMessageBox.StandardButton.No).click()


def test_new_switch_promote_and_cancel_never_run_the_pipeline(tmp_path, monkeypatch):
    qt = _qt()
    window, project = _series(tmp_path, monkeypatch)
    warnings, calls = [], []
    monkeypatch.setattr(ui, '_warn', lambda _, msg: warnings.append(msg))
    monkeypatch.setattr(window, '_start_epub_prepare', lambda *_, **__: calls.append('prepare'))
    monkeypatch.setattr(window, '_start_epub_translation', lambda *_, **__: calls.append('translation_review'))
    monkeypatch.setattr(window, '_start_epub_render', lambda *_, **__: calls.append('render'))
    first, second = volume_runs.list_runs(project, 1), volume_runs.list_runs(project, 2)
    original_ids = [c.id for c in project.chapters()]
    try:
        project.set_setting('goal_mode', '1')
        dialog = _picker(window)
        assert 'Tập 2' in dialog.windowTitle()
        assert window.restart_btn.text() == 'Lần 1 · Bản chính'
        assert dialog.rows.count() == 1
        row = dialog.rows.item(0).text()
        assert second[0].created in row and 'đang mở' in row and 'bản chính' in row
        assert not dialog.switch.isEnabled() and not dialog.promote.isEnabled()
        assert not dialog.remove.isEnabled()
        _answer(dialog.new, False)
        assert volume_runs.list_runs(project, 2) == second and dialog.isVisible()
        _answer(dialog.new)
        assert not window.restart_btn.isEnabled()
        _wait_until(qt, window, lambda: not window._busy())
        assert window._current_chapter().title == 'Chapter 2' and window._current_chapter().volume_id == 2
        fresh_ids = [c.id for c in project.chapters()]
        assert fresh_ids[0] == original_ids[0] and set(fresh_ids[1:]).isdisjoint(original_ids)
        assert 'tập 2' in window.resume_btn.text()
        assert window.restart_btn.text() == 'Lần 2 · Bản thử'

        dialog = _picker(window)
        assert dialog.rows.currentRow() == 1
        assert 'đang mở' in dialog.rows.item(1).text() and 'bản chính' not in dialog.rows.item(1).text()
        dialog.rows.setCurrentRow(0)
        assert volume_runs.list_runs(project, 2)[1].active and not dialog.resume.isEnabled()
        _answer(dialog.switch)
        _wait_until(qt, window, lambda: not window._busy())
        assert [c.id for c in project.chapters()] == original_ids
        dialog = _picker(window)
        dialog.rows.setCurrentRow(1)
        _answer(dialog.promote)
        _wait_until(qt, window, lambda: not window._busy())
        assert [(r.active, r.main) for r in volume_runs.list_runs(project, 2)] == [(True, False), (False, True)]
        dialog = _picker(window)
        dialog.rows.setCurrentRow(1)
        assert not dialog.remove.isEnabled()
        dialog.rows.setCurrentRow(0)
        _answer(dialog.remove, False)
        assert volume_runs.list_runs(project, 2)[0].active
        _answer(dialog.remove)
        _wait_until(qt, window, lambda: not window._busy())
        assert [(r.number, r.active, r.main) for r in volume_runs.list_runs(project, 2)] == [(2, True, True)]
        assert [c.id for c in project.chapters()] == fresh_ids
        assert window.restart_btn.text() == 'Lần 2 · Bản chính'
        assert volume_runs.list_runs(project, 1) == first
        assert not warnings and not calls
    finally:
        window.close()
    reopened = _isolated_window(tmp_path, monkeypatch)
    monkeypatch.setattr(reopened, '_start_epub_prepare', lambda *_, **__: calls.append('reopen'))
    try:
        reopened._set_project(Project(tmp_path / 'series'))
        assert reopened._current_chapter().volume_id == 2 and not calls
        assert 'tập 2' in reopened.resume_btn.text()
    finally:
        reopened.close()


def test_header_uses_selected_volume_without_resuming_on_browse(tmp_path, monkeypatch):
    _qt()
    window, project = _series(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(window, '_start_epub_prepare', lambda: calls.append(window._run_volume))
    with project.db:
        project.db.execute("INSERT INTO work VALUES (1,'script','vi',0,'earlier-call','uncertain')")
    try:
        window.volume_combo.setCurrentIndex(0)
        assert 'Gửi lại' in window.resume_btn.text()
        window.volume_combo.setCurrentIndex(1)
        assert 'Tiếp tục' in window.resume_btn.text() and 'tập 2' in window.resume_btn.text()
        assert project.setting('quick_run_volume') == '' and not calls
        window.resume_btn.click()
        assert project.setting('quick_run_volume') == '2' and calls == [2]
    finally:
        window.close()


@pytest.mark.parametrize('goal', [False, True])
def test_continue_processes_only_selected_run_and_does_not_export_incomplete_series(tmp_path, monkeypatch, goal):
    qt = _qt()
    window, project = _series(tmp_path, monkeypatch)
    model = tmp_path / 'model'
    model.mkdir()
    (model / 'tokens.txt').write_text('a 1\n', encoding='utf-8')
    window.machine.setValue('tts/engine', 'kokoro')
    window.machine.setValue('tts/python', sys.executable)
    window.machine.setValue('tts/model', str(model))
    endpoint = 'http://127.0.0.1:8080/v1'
    project.set_setting('base_url', endpoint)
    project.set_setting('model', 'fixture')
    project.allow_endpoint(endpoint)
    project.set_setting('goal_mode', '1' if goal else '0')
    with project.db:
        project.db.execute("INSERT INTO work VALUES (1,'script','vi',0,'earlier-call','uncertain')")
    calls = _install_fake_pipeline(monkeypatch)
    warnings = []
    monkeypatch.setattr(ui, '_warn', lambda _, msg: warnings.append(msg))
    try:
        _answer(_picker(window).new)
        _wait_until(qt, window, lambda: not window._busy())
        assert not calls
        chapters = project.chapters()
        assert [c.volume_id for c in chapters] == [1, 2, 2]
        if goal:
            window.resume_btn.click()
        else:
            _answer(_picker(window).resume)
        _wait_until(qt, window, lambda: window._quick_action == 'review' and window.approve_render_btn.isVisible())
        assert calls.count('script') == 2 and calls.count('reconcile') == 2
        assert all(project.status(c.id, 'translate', 'vi') == 'done' for c in chapters[1:])
        assert workflow.phase_state(project, 2, 2, engine='kokoro') == 'pending'
        prepared_calls = list(calls)
        window.approve_render_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == 'translation_review')
        assert calls == prepared_calls
        window.approve_phase_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == 'audio_review')
        window.approve_phase_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == 'finished')
        assert calls.count('script') == 2 and calls.count('reconcile') == 2
        assert not project.spans(chapters[0].id) and not project.audio_current(chapters[0].id, 'vi')
        assert all(project.audio_current(c.id, 'vi') for c in chapters[1:])
        assert project.db.execute("SELECT state FROM work WHERE chapter=1 AND kind='script'").fetchone() == ('uncertain',)
        assert not (project.root / 'ban-dich-bo.vi.txt').exists() and not warnings
        dialog = _picker(window)
        dialog.rows.setCurrentRow(0)
        _answer(dialog.switch)
        _wait_until(qt, window, lambda: not window._busy())
        assert all(not project.spans(c.id) for c in project.chapters())
    finally:
        window.close()
