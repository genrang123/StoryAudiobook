from __future__ import annotations

import http.server

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import QDialog

from story_audiobook import settings_dialog as settings_ui
from story_audiobook.store import Project
from test_chat_client import _LoopbackServer, _read_json_body, _write_json
from test_goal_ui import _isolated_window, _qt, _wait_until


@pytest.mark.parametrize('effort', ['low', 'medium', 'high'])
@pytest.mark.parametrize(('url', 'legacy_streaming'), [
    ('https://9router.sondoan.dev/v1', True), ('https://api.example.test/v1', False),
])
def test_streaming_setting_persists_for_project_and_new_project_defaults(tmp_path, monkeypatch, url, legacy_streaming, effort):
    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    project = Project(tmp_path / 'book', create=True)
    project.set_setting('base_url', url)
    project.set_setting('model', 'fixture')
    window._set_project(project)
    window.show()
    checked_before = []

    def save_choice():
        dialog = next(w for w in qt.topLevelWidgets() if isinstance(w, settings_ui.SettingsDialog) and w.isVisible())
        checked_before.append(dialog.streaming.isChecked())
        dialog.streaming.click()
        assert dialog.reasoning_effort.currentText() == 'medium'
        dialog.reasoning_effort.setCurrentText(effort)
        dialog.accept()

    try:
        assert window._chat_client().config.streaming is legacy_streaming
        assert window._chat_client().config.reasoning_effort == 'medium'
        QTimer.singleShot(0, save_choice)
        window._open_settings()
        assert checked_before == [legacy_streaming]
        expected = '0' if legacy_streaming else '1'
        assert project.setting('streaming') == expected
        assert window.machine.value('quick/streaming') == expected
        assert window._chat_client().config.streaming is not legacy_streaming
        assert project.setting('reasoning_effort') == effort
        assert window.machine.value('quick/reasoning_effort') == effort
        assert window._chat_client().config.reasoning_effort == effort
        reopened = settings_ui.SettingsDialog(project, window.machine, window, log_root=project.root)
        try:
            assert reopened.streaming.isChecked() is not legacy_streaming
            reopened.streaming.click()
            assert reopened.reasoning_effort.currentText() == effort
            reopened.reasoning_effort.setCurrentText('low' if effort != 'low' else 'high')
            reopened.reject()
            assert project.setting('streaming') == expected
            assert project.setting('reasoning_effort') == effort
        finally:
            reopened.deleteLater()
        defaults = settings_ui.SettingsDialog(window._MachineDefaults(window.machine), window.machine, window, log_root=tmp_path)
        try:
            assert defaults.streaming.isChecked() is not legacy_streaming
            assert defaults.reasoning_effort.currentText() == effort
        finally:
            defaults.reject()
            defaults.deleteLater()
        assert not window._busy()
    finally:
        window.close()
        project.close()
        window.deleteLater()
        qt.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    with Project(tmp_path / 'book') as reopened_project:
        assert reopened_project.setting('streaming') == expected
        assert reopened_project.setting('reasoning_effort') == effort


@pytest.mark.parametrize('effort', ['low', 'medium', 'high'])
@pytest.mark.parametrize('streaming', [False, True])
def test_probe_uses_unsaved_streaming_choice_without_saving_or_sending_extra_request(tmp_path, monkeypatch, streaming, effort):
    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    requests = []
    errors = []
    monkeypatch.setattr(settings_ui, '_warn', lambda _parent, message: errors.append(message))
    monkeypatch.setattr(settings_ui, '_info', lambda *_: None)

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
        dialog = settings_ui.SettingsDialog(defaults, window.machine, window, log_root=tmp_path)
        dialog.show()
        qt.processEvents()
        try:
            dialog.url.setText(server.url('/v1'))
            dialog.model.setText('fixture')
            dialog.streaming.setChecked(streaming)
            dialog.reasoning_effort.setCurrentText(effort)
            dialog.test_btn.click()
            _wait_until(qt, window, lambda: not dialog._workers)
            assert errors == []
            request, accept = requests[0]
            assert len(requests) == 1
            assert request['stream'] is streaming
            assert request['reasoning_effort'] == effort
            assert accept == ('text/event-stream' if streaming else 'application/json')
            assert defaults.setting('streaming') == ''
            assert defaults.setting('reasoning_effort') == ''
            dialog.reject()
            assert dialog.result() == QDialog.DialogCode.Rejected
        finally:
            dialog.close()
            dialog.deleteLater()
            window.close()
            window.deleteLater()
            qt.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_advanced_chat_options_expand_without_saving_drafts(tmp_path, monkeypatch):
    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    defaults = window._MachineDefaults(window.machine)
    dialog = settings_ui.SettingsDialog(defaults, window.machine, window, log_root=tmp_path)
    dialog.show()
    qt.processEvents()
    try:
        assert dialog.url.isVisible() and dialog.model.isVisible() and dialog.test_btn.isVisible()
        assert not dialog.reasoning_effort.isVisible()
        assert not dialog.streaming.isVisible()
        dialog.chat_advanced.click()
        assert dialog.reasoning_effort.isVisible() and dialog.chapter_concurrency.isVisible()
        dialog.reasoning_effort.setCurrentText('high')
        dialog.chapter_concurrency.setValue(7)
        dialog.chat_advanced.click()
        assert not dialog.reasoning_effort.isVisible()
        dialog.reject()
        assert defaults.setting('reasoning_effort') == ''
        assert defaults.setting('chapter_concurrency') == ''
        assert dialog._workers == []
    finally:
        dialog.close()
        window.close()


def test_target_language_choices_keep_codes_and_custom_input(tmp_path, monkeypatch):
    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    project = Project(tmp_path / 'languages', create=True)
    dialog = settings_ui.SettingsDialog(project, window.machine, window, log_root=tmp_path)
    changed = []
    dialog.target.textChanged.connect(changed.append)
    try:
        assert dialog.target.currentText() == 'Tiếng Việt'
        assert dialog.target.text() == 'vi'
        dialog.target.setCurrentIndex(dialog.target.findData('en'))
        assert changed[-1] == 'en'
        assert dialog._voice_catalog_scope == (dialog.engine.currentText(), 'en')
        dialog.target.setText('ja')
        assert dialog.target.text() == 'ja'
        assert changed[-1] == 'ja'
        dialog.accept()
        assert project.setting('target_language') == 'ja'
        assert dialog._workers == []
    finally:
        dialog.close()
        project.close()
        window.close()


@pytest.mark.parametrize('text, expected, settings', [
    ('Chat server returned HTTP 401', 'quyền truy cập', True),
    ('{"reason":"Failed to connect to chat server","traceback":["full detail"]}', 'Không kết nối', True),
    ('{"reason":"Chat server returned HTTP 401","uncertain":true}', 'Chưa xác định', False),
    ('Chat request timed out after sending\nLog: errors.jsonl', 'Chưa xác định', False),
    ('{"reason": invalid}\nTraceback (most recent call last):\nunknown', 'Không thể hoàn tất', False),
    ('{"unexpected": "HTTP 401 is merely quoted text"}', 'Không thể hoàn tất', False),
    ('', 'Không thể hoàn tất', False),
])
def test_error_dialog_keeps_full_details_and_does_not_guess_causes(text, expected, settings):
    from story_audiobook.error_dialog import ErrorDialog

    qt = _qt()
    dialog = ErrorDialog(text)
    dialog.show()
    qt.processEvents()
    try:
        assert expected in dialog.summary.text()
        assert dialog.details.toPlainText() == text
        assert not dialog.details.isVisible()
        assert dialog.settings_button.isVisible() is settings
        dialog.details_toggle.click()
        assert dialog.details.isVisible()
        assert dialog.details.isReadOnly()
        if not settings:
            assert 'trước khi' in dialog.guidance.text()
    finally:
        dialog.close()


def test_error_settings_recovery_closes_before_requesting_settings():
    from story_audiobook.error_dialog import ErrorDialog

    _qt()
    dialog = ErrorDialog('model directory does not exist: C:/missing')
    observed = []
    dialog.requested_settings.connect(lambda: observed.append((dialog.isVisible(), dialog.result())))
    dialog.show()
    try:
        dialog.settings_button.click()
        assert observed == [(False, QDialog.DialogCode.Accepted)]
    finally:
        dialog.close()


@pytest.mark.parametrize('yes', [False, True])
def test_shared_question_localizes_buttons_and_defaults_to_no(monkeypatch, yes):
    from PySide6.QtWidgets import QMessageBox
    from story_audiobook.ui_common import _ask

    _qt()
    parent = QDialog()
    seen = []

    def choose(box):
        assert box.button(QMessageBox.StandardButton.Yes).text() == 'Có'
        assert box.button(QMessageBox.StandardButton.No).text() == 'Không'
        assert box.defaultButton() == box.button(QMessageBox.StandardButton.No)
        assert box.escapeButton() == box.button(QMessageBox.StandardButton.No)
        seen.append(box.text())
        return QMessageBox.StandardButton.Yes if yes else QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, 'exec', choose)
    try:
        assert _ask(parent, 'Gửi lại yêu cầu có thể tính phí?') is yes
        assert seen == ['Gửi lại yêu cầu có thể tính phí?']
    finally:
        parent.close()


@pytest.mark.parametrize('function', ['_info', '_warn'])
def test_shared_notices_localize_close_action(monkeypatch, function):
    from PySide6.QtWidgets import QMessageBox
    from story_audiobook import ui_common

    _qt()
    parent = QDialog()
    seen = []

    def close(box):
        seen.append(box.button(QMessageBox.StandardButton.Ok).text())
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, 'exec', close)
    try:
        getattr(ui_common, function)(parent, 'Thông báo')
        assert seen == ['Đóng']
    finally:
        parent.close()


def test_settings_api_key_sanitization_clear_key_and_worker_cancel(tmp_path, monkeypatch):
    import threading

    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    project = Project(tmp_path / 'book', create=True)
    project.set_setting('base_url', 'https://example.invalid/v1')
    project.set_setting('model', 'm')
    window._set_project(project)
    saved_secrets: list[tuple[str, str]] = []
    warnings: list[str] = []
    monkeypatch.setattr(settings_ui, '_warn', lambda _parent, text: warnings.append(text))
    monkeypatch.setattr(settings_ui, 'get_secret', lambda _url: 'stored-secret')
    monkeypatch.setattr(settings_ui, 'set_secret', lambda base, val: saved_secrets.append((base, val)))

    dialog = settings_ui.SettingsDialog(project, window.machine, window, log_root=tmp_path)
    dialog.show()
    try:
        # Control characters in API key are rejected on save without touching Credential Manager.
        dialog.key.setText('bad\nkey')
        dialog.accept()
        assert any('điều khiển' in w for w in warnings)
        assert saved_secrets == []

        # clear_key disables key input and prevents sending stored secret on probe.
        probed_keys: list[str] = []

        class FakeClient:
            def __init__(self, _cfg, key, **_kwargs):
                probed_keys.append(key)
                self.started = threading.Event()
                self.cancelled = threading.Event()

            def probe(self):
                self.started.set()
                assert self.cancelled.wait(3)
                raise settings_ui.ChatError('Cancelled')

            def cancel(self):
                self.cancelled.set()

        monkeypatch.setattr(settings_ui, 'ChatClient', FakeClient)
        dialog.key.setText('  clean-key  ')
        dialog.clear_key.setChecked(True)
        assert not dialog.key.isEnabled()
        dialog._probe_chat()
        assert probed_keys == ['']
        # Second concurrent worker attempt is ignored while busy.
        dialog._probe_tts()
        assert len(dialog._workers) == 1
        # Cancelling dialog closes it cleanly once worker aborts without blocking or warning popup.
        warnings.clear()
        dialog.reject()
        deadline = threading.Event()
        while dialog.isVisible() and not deadline.is_set():
            qt.processEvents()
            if not dialog._workers:
                break
        assert not dialog.isVisible()
        assert warnings == []
    finally:
        dialog.close()
        window.close()
