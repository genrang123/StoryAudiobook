import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PySide6.QtCore import QThread

from PySide6.QtWidgets import QApplication

from story_audiobook import app as ui
from story_audiobook.importers import DraftChapter
from story_audiobook.store import Project
from test_goal_ui import _isolated_window, _wait_until


def test_close_after_pause_releases_project_without_waiting_for_server(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    received = threading.Event()
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            received.set()
            release.wait(10)

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = tmp_path / 'book'
    project = Project(root, create=True)
    project.edit_chapters([DraftChapter('One', 'A short story.')])
    model = tmp_path / 'model'
    model.mkdir()
    (model / 'tokens.txt').write_text('a 1\n', encoding='utf-8')
    base = f'http://127.0.0.1:{server.server_port}/v1'
    for key, value in [('base_url', base), ('model', 'test'), ('skip_estimate', '1'),
                       ('source_language', 'en'), ('target_language', 'vi'), ('quick_import_state', 'ready')]:
        project.set_setting(key, value)
    project.allow_endpoint(base)
    window = _isolated_window(tmp_path, monkeypatch)
    window.machine.setValue('tts/engine', 'kokoro')
    window.machine.setValue('tts/python', sys.executable)
    window.machine.setValue('tts/model', str(model))
    window._set_project(project)
    window.show()
    monkeypatch.setattr(ui, '_ask', lambda *_: True)
    try:
        window.resume_btn.click()
        assert received.wait(4)
        window.pause_btn.click()
        window.close()
        deadline = time.monotonic() + 3
        while window.isVisible() and time.monotonic() < deadline:
            qt.processEvents()
            time.sleep(.01)
        assert not window.isVisible(), 'Close waited for the server after pause'
        with Project(root) as reopened:
            assert reopened.status(1, 'analyze', '') == 'uncertain'
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        deadline = time.monotonic() + 5
        while window._busy() and time.monotonic() < deadline:
            qt.processEvents()
            time.sleep(.01)
        window.close()


def test_close_when_paused_worker_finishes_in_confirmation(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    root = tmp_path / 'book'
    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(Project(root, create=True))
    window.show()
    release = threading.Event()

    def confirm(*_):
        release.set()
        deadline = time.monotonic() + 3
        while window._busy() and time.monotonic() < deadline:
            qt.processEvents()
            time.sleep(.01)
        return True

    monkeypatch.setattr(ui, '_ask', confirm)
    window._start_worker(lambda _: release.wait(4), lambda _: None)
    window.pause_btn.click()
    window.close()
    assert not window.isVisible()
    with Project(root) as reopened:
        assert reopened.chapters() == []


@pytest.mark.parametrize('result', [None, object()])
def test_worker_completion_preserves_result_after_thread_finishes(tmp_path, monkeypatch, result):
    qt = QApplication.instance() or QApplication([])
    window = _isolated_window(tmp_path, monkeypatch)
    received = []

    def completed(value):
        received.append((value, window._busy(), QThread.currentThread() == window.thread()))

    try:
        window._start_worker(lambda _progress: result, completed, stage='preview')
        _wait_until(qt, window, lambda: len(received) == 1)
        value, busy, gui_thread = received[0]
        assert value is result and not busy and gui_thread
    finally:
        window.close()


def test_close_pauses_auto_running_during_prompt_and_can_discard_invalid_draft(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    project = Project(tmp_path / 'book', create=True)
    project.edit_chapters([DraftChapter('One', 'First sentence.')])
    with project.db:
        from story_audiobook.store import AnalysisSpan

        project.apply_analysis(1, 0, len('First sentence.'), [AnalysisSpan(0, len('First sentence.'), 'narrator', '')], [], {})
    span = project.spans(1)[0]

    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    release = threading.Event()
    saw_auto_during_ask = []

    def ask_while_busy(*_):
        saw_auto_during_ask.append(window._auto_running)
        return False

    monkeypatch.setattr(ui, '_ask', ask_while_busy)
    window._auto_running = True
    window._start_worker(lambda _: release.wait(4), lambda _: None)
    try:
        window.close()
        assert saw_auto_during_ask == [False]
        assert window._auto_running is True
        assert window.isVisible()
    finally:
        release.set()
        _wait_until(qt, window, lambda: not window._busy())

    # Invalid empty draft blocks _prepare_project_change: declining keeps window open & _closing False; accepting discards & closes.
    window._translation_drafts[span.id] = ''
    monkeypatch.setattr(ui, '_ask', lambda *_: False)
    window.close()
    assert window.isVisible() and window._closing is False
    monkeypatch.setattr(ui, '_ask', lambda *_: True)
    window.close()
    assert not window.isVisible()
    assert window._translation_drafts == {}


def test_task_controller_error_does_not_invoke_done(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    window = _isolated_window(tmp_path, monkeypatch)
    warnings = []
    monkeypatch.setattr(ui, '_warn', lambda _parent, text: warnings.append(text))
    called = []
    try:
        def boom(_progress):
            raise RuntimeError('worker failed')

        window._start_worker(boom, lambda _res: called.append(True), stage='preview')
        _wait_until(qt, window, lambda: not window._busy())
        assert called == []
        assert any('worker failed' in text for text in warnings)
    finally:
        window.close()
