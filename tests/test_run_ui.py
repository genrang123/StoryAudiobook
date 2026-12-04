import sys

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from story_audiobook import app as ui, workflow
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
    if button.text().startswith('Mở phiên bản'):
        assert not isinstance(box, QMessageBox)
        return
    assert isinstance(box, QMessageBox)
    assert box.defaultButton() == box.button(QMessageBox.StandardButton.No)
    box.button(QMessageBox.StandardButton.Yes if yes else QMessageBox.StandardButton.No).click()


def test_header_uses_selected_volume_without_resuming_on_browse(tmp_path, monkeypatch):
    _qt()
    window, project = _series(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(window, '_start_epub_prepare', lambda: calls.append(window._run_volume))
    with project.db:
        project.db.execute("INSERT INTO work VALUES (1,'script','vi',0,'earlier-call','uncertain')")
    try:
        window.volume_combo.setCurrentIndex(0)
        assert 'gửi lại' in window.resume_btn.text().lower()
        window.volume_combo.setCurrentIndex(1)
        assert 'tập 2' in window.resume_btn.text()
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
        _wait_until(qt, window, lambda: window._quick_action == 'review' and window.resume_btn.isVisible())
        assert calls.count('prescan') == 1 and calls.count('script') == 2 and 'reconcile' not in calls
        assert all(project.status(c.id, 'translate', 'vi') == 'done' for c in chapters[1:])
        assert workflow.phase_state(project, 2, 2, engine='kokoro') == 'pending'
        prepared_calls = list(calls)
        window.resume_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == 'translation_review')
        assert calls == prepared_calls
        window.resume_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == 'audio_review')
        window.resume_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == 'finished')
        assert calls.count('prescan') == 1 and calls.count('script') == 2 and 'reconcile' not in calls
        assert not project.spans(chapters[0].id) and not project.audio_current(chapters[0].id, 'vi')
        assert all(project.audio_current(c.id, 'vi') for c in chapters[1:])
        assert project.db.execute("SELECT state FROM work WHERE chapter=1 AND kind='script'").fetchone() is None
        assert not (project.root / 'ban-dich-bo.vi.txt').exists() and not warnings
        dialog = _picker(window)
        dialog.rows.setCurrentRow(0)
        _answer(dialog.switch)
        _wait_until(qt, window, lambda: not window._busy())
        assert all(not project.spans(c.id) for c in project.chapters())
    finally:
        window.close()


def test_pdf_import_scans_full_volume_and_waits_for_phase_review(tmp_path, monkeypatch):
    from test_goal_ui import _append_epub, _pick_project
    from test_importers import _pdf_bytes
    from test_quick_identity import _configure_quick_machine

    qt = _qt()
    calls = _install_fake_pipeline(monkeypatch)
    monkeypatch.setattr(ui, '_ask', lambda *_: True)
    warnings = []
    monkeypatch.setattr(ui, '_warn', lambda _, message: warnings.append(message))
    pdf = tmp_path / 'novel.pdf'
    pdf.write_bytes(_pdf_bytes([
        ['Chapter 1: Dawn', 'The rain stopped.'],
        ['Chapter 2: Dusk', 'A voice called.'],
    ]))
    window = _isolated_window(tmp_path, monkeypatch)
    _configure_quick_machine(window, tmp_path)
    try:
        project = _pick_project(window, monkeypatch, tmp_path / 'series', create=True)
        _append_epub(window, monkeypatch, pdf)
        _wait_until(qt, window, lambda: len(project.chapters()) == 2)
        assert calls == []
        window.resume_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == 'review')
        assert [chapter.title for chapter in project.chapters()] == ['Chapter 1: Dawn', 'Chapter 2: Dusk']
        assert calls[0] == 'prescan' and calls.count('prescan') == 1
        assert calls.count('script') == 2 and 'reconcile' not in calls
        assert all(project.status(chapter.id, 'translate', 'vi') == 'done' for chapter in project.chapters())
        assert workflow.phase_state(project, 1, engine='kokoro') == 'done'
        assert workflow.phase_state(project, 2, engine='kokoro') == 'pending'
        assert all(not project.audio_current(chapter.id, 'vi') for chapter in project.chapters())
        assert not warnings
    finally:
        window.close()
