from __future__ import annotations

import http.server

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog

from story_audiobook import app as ui
from story_audiobook.store import Project
from test_chat_client import _LoopbackServer, _read_json_body, _write_json
from test_goal_ui import _isolated_window, _qt, _wait_until


@pytest.mark.parametrize(('url', 'legacy_streaming'), [
    ('https://9router.sondoan.dev/v1', True), ('https://api.example.test/v1', False),
])
def test_streaming_setting_persists_for_project_and_new_project_defaults(tmp_path, monkeypatch, url, legacy_streaming):
    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    project = Project(tmp_path / 'book', create=True)
    project.set_setting('base_url', url)
    project.set_setting('model', 'fixture')
    window._set_project(project)
    window.show()
    checked_before = []

    def save_choice():
        dialog = next(w for w in qt.topLevelWidgets() if isinstance(w, ui.SettingsDialog) and w.isVisible())
        checked_before.append(dialog.streaming.isChecked())
        dialog.streaming.click()
        dialog.accept()

    try:
        assert window._chat_client().config.streaming is legacy_streaming
        QTimer.singleShot(0, save_choice)
        window._open_settings()
        assert checked_before == [legacy_streaming]
        expected = '0' if legacy_streaming else '1'
        assert project.setting('streaming') == expected
        assert window.machine.value('quick/streaming') == expected
        assert window._chat_client().config.streaming is not legacy_streaming
        reopened = ui.SettingsDialog(project, window.machine, window, log_root=project.root)
        try:
            assert reopened.streaming.isChecked() is not legacy_streaming
            reopened.streaming.click()
            reopened.reject()
            assert project.setting('streaming') == expected
        finally:
            reopened.deleteLater()
        defaults = ui.SettingsDialog(window._MachineDefaults(window.machine), window.machine, window, log_root=tmp_path)
        try:
            assert defaults.streaming.isChecked() is not legacy_streaming
        finally:
            defaults.reject()
            defaults.deleteLater()
        assert not window._busy()
    finally:
        window.close()
        project.close()
        window.deleteLater()
        qt.processEvents()
    with Project(tmp_path / 'book') as reopened_project:
        assert reopened_project.setting('streaming') == expected


@pytest.mark.parametrize('streaming', [False, True])
def test_probe_uses_unsaved_streaming_choice_without_saving_or_sending_extra_request(tmp_path, monkeypatch, streaming):
    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    requests = []
    errors = []
    monkeypatch.setattr(ui, '_warn', lambda _parent, message: errors.append(message))
    monkeypatch.setattr(ui, '_info', lambda *_: None)

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            requests.append((_read_json_body(self), self.headers.get('Accept')))
            if not streaming:
                _write_json(self, 200, {'choices': [{'message': {'content': '{"ok":true}'}}]})
                return
            body = b'data: {"choices":[{"delta":{"content":"{\\"ok\\":true}"},"finish_reason":"stop"}]}\n\n'
            body += b'data: [DONE]\n\n'
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with _LoopbackServer(Handler) as server:
        defaults = window._MachineDefaults(window.machine)
        dialog = ui.SettingsDialog(defaults, window.machine, window, log_root=tmp_path)
        dialog.show()
        qt.processEvents()
        try:
            dialog.url.setText(server.url('/v1'))
            dialog.model.setText('fixture')
            dialog.streaming.setChecked(streaming)
            dialog.test_btn.click()
            _wait_until(qt, window, lambda: not dialog._workers)
            assert errors == []
            request, accept = requests[0]
            assert len(requests) == 1
            assert request['stream'] is streaming
            assert accept == ('text/event-stream' if streaming else 'application/json')
            assert defaults.setting('streaming') == ''
            dialog.reject()
            assert dialog.result() == QDialog.DialogCode.Rejected
        finally:
            dialog.close()
            dialog.deleteLater()
            window.close()
            window.deleteLater()
            qt.processEvents()
