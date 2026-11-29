from __future__ import annotations

import ctypes
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
import http.client
import http.server
import io
import json
import socket
import sys
import threading
import uuid
from typing import Any
from unittest.mock import Mock

import pytest

from story_audiobook.backend import Runner
from story_audiobook.chat_client import (
    ChatClient,
    ChatConfig,
    ChatError,
    ChatSchemaError,
    complete_unit,
    endpoint_url,
    get_secret,
    is_retryable_output,
    normalize_base_url,
    set_secret,
)
from story_audiobook.diagnostics import record_failure
from story_audiobook.importers import DraftChapter
from story_audiobook.store import Project


class _LoopbackServer:
    def __init__(self, handler_cls: type[http.server.BaseHTTPRequestHandler]) -> None:
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def url(self, path: str = "") -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def __enter__(self) -> _LoopbackServer:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


def _read_json_body(handler: http.server.BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0"))
    raw = handler.rfile.read(length)
    return json.loads(raw.decode("utf-8"))


def _write_json(handler: http.server.BaseHTTPRequestHandler, status: int, body: Any) -> None:
    encoded = json.dumps(body).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(encoded)))
    handler.end_headers()
    handler.wfile.write(encoded)


@pytest.fixture(autouse=True)
def _skip_connection_retry_delay(monkeypatch):
    monkeypatch.setattr('story_audiobook.chat_client._CONNECTION_RETRY_DELAY', 0.0)


@pytest.mark.parametrize('status', [504, 200])
def test_failed_unit_preserves_gateway_body_outside_metadata(tmp_path, status):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            _read_json_body(self)
            _write_json(self, status, {'error': 'private body with secret-token'})

    with _LoopbackServer(Handler) as srv:
        on_usage = Mock()
        client = ChatClient(ChatConfig(srv.url(), 'm'), 'secret-token', on_usage=on_usage)
        with pytest.raises(ChatError) as failure:
            complete_unit(client, 'Analyze', {'text': 'request only'}, {}, kind='analyze')
    on_usage.assert_called_once_with('analyze', None, None)
    assert failure.value.uncertain == (status == 504)
    log = record_failure(tmp_path, failure.value, stage='analyze', chapter=9, unit=24970, attempt=1)
    metadata = log.read_text(encoding='utf-8')
    row = json.loads(metadata)
    assert 'private body' not in metadata and not row['response_truncated']
    assert (tmp_path / row['response_file']).read_bytes() == b'{"error": "private body with [REDACTED]"}'


def test_normalize_base_url_valid_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    assert normalize_base_url("https://api.openai.com/v1/") == "https://api.openai.com/v1"
    assert normalize_base_url("  https://API.Example.COM:8443/custom/v2/// ") == (
        "https://api.example.com:8443/custom/v2"
    )
    assert normalize_base_url("https://api.openai.com/") == "https://api.openai.com"
    assert normalize_base_url("http://127.0.0.1:8080/v1/") == "http://127.0.0.1:8080/v1"
    assert normalize_base_url("http://127.0.1.5:11434") == "http://127.0.1.5:11434"
    assert normalize_base_url("http://[::1]:8080/v1/") == "http://[::1]:8080/v1"

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))],
    )
    assert normalize_base_url("http://localhost:11434/v1/") == "http://localhost:11434/v1"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "not-a-url",
        "ftp://example.com/v1",
        "http://example.com/v1",
        "http://192.168.1.25:8080/v1",
        "http://0.0.0.0:8080/v1",
        "https://api.openai.com/v1?foo=bar",
        "https://api.openai.com/v1?",
        "https://api.openai.com/v1#section",
        "https://api.openai.com/v1#",
        "https://user:secret-token@api.openai.com/v1",
        "https://user@api.openai.com/v1",
        "https://api.openai.com:0/v1",
        "https://api.openai.com:99999/v1",
        "https://api.openai.com/v1\nHeader: bad",
    ],
)
def test_normalize_base_url_rejects_invalid(raw: str) -> None:
    with pytest.raises(ValueError) as exc_info:
        normalize_base_url(raw)
    assert "secret-token" not in str(exc_info.value)


def test_normalize_base_url_rejects_non_loopback_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.20.30.40", port))],
    )
    with pytest.raises(ValueError):
        normalize_base_url("http://localhost:8080/v1")

    def _raise_gai(*_args: Any, **_kwargs: Any) -> list[Any]:
        raise socket.gaierror("name resolution failed")

    monkeypatch.setattr(socket, "getaddrinfo", _raise_gai)
    with pytest.raises(ValueError):
        normalize_base_url("http://localhost:8080/v1")


def test_endpoint_url_appends_chat_completions() -> None:
    assert endpoint_url("https://api.openai.com/v1/") == "https://api.openai.com/v1/chat/completions"
    assert endpoint_url("http://127.0.0.1:8080") == "http://127.0.0.1:8080/chat/completions"


def test_chat_config_is_frozen_and_validated() -> None:
    cfg = ChatConfig(base_url="http://127.0.0.1:8080/v1/", model="  qwen2.5  ")
    assert cfg.base_url == "http://127.0.0.1:8080/v1"
    assert cfg.model == "qwen2.5"
    assert cfg.mode == "prompt"

    with pytest.raises(FrozenInstanceError):
        cfg.model = "other"  # type: ignore[misc]

    with pytest.raises(ValueError):
        ChatConfig(base_url="http://example.com/v1", model="gpt-4o-mini")
    with pytest.raises(ValueError):
        ChatConfig(base_url="http://127.0.0.1:8080", model="   ")
    with pytest.raises(ValueError):
        ChatConfig(base_url="http://127.0.0.1:8080", model="model", mode="invalid")


def test_usage_survives_invalid_content_and_missing_counts() -> None:
    replies = iter([{"prompt_tokens": 35, "completion_tokens": 9, "total_tokens": 44},
                    {"prompt_tokens": 0, "completion_tokens": True}, None])
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            _read_json_body(self)
            _write_json(self, 200, {"usage": next(replies), "choices": []})

    with _LoopbackServer(Handler) as srv:
        client = ChatClient(ChatConfig(srv.url(), "m"), on_usage=lambda *usage: seen.append(usage))
        for _ in range(3):
            with pytest.raises(ChatError, match="missing choices"):
                client.complete("Translate", {}, kind="translate")
    assert seen == [("translate", 35, 9), ("translate", 0, None), ("translate", None, None)]


def test_shared_client_attributes_overlapping_analysis_and_probe() -> None:
    responses_ready = threading.Barrier(2, timeout=5)
    on_usage = Mock()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(_read_json_body(self)["messages"][1]["content"])
            tokens = 2 if payload == {"probe": "connectivity"} else 19
            responses_ready.wait()
            _write_json(self, 200, {"choices": [{"message": {"content": '{"ok": true}'}}],
                                    "usage": {"prompt_tokens": tokens, "completion_tokens": 1}})

    with _LoopbackServer(Handler) as srv, ThreadPoolExecutor(max_workers=2) as pool:
        client = ChatClient(ChatConfig(srv.url(), "m"), on_usage=on_usage)
        analysis = pool.submit(complete_unit, client, "Analyze", {"text": "Story"}, {}, kind="analyze")
        probe = pool.submit(client.probe)
        assert analysis.result()[0] == {"ok": True}
        assert probe.result() is None

    assert sorted(call.args for call in on_usage.call_args_list) == [("analyze", 19, 1), ("probe", 2, 1)]


@pytest.mark.parametrize('disconnects', [0, 1])
def test_script_retries_record_each_attempt_and_save_once(tmp_path, disconnects) -> None:
    text = "A short story."
    source = tmp_path / "source.txt"
    source.write_text(text, encoding="utf-8")
    translations = iter(["", "Một câu chuyện ngắn."])
    on_usage = Mock()
    remaining_disconnects = disconnects

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            nonlocal remaining_disconnects
            payload = json.loads(_read_json_body(self)["messages"][1]["content"])
            if remaining_disconnects:
                remaining_disconnects -= 1
                self.close_connection = True
                return
            if 'sentences' not in payload:
                _write_json(self, 200, {"choices": [{"message": {"content": '{"mappings": []}'}}],
                                        "usage": {"prompt_tokens": 13, "completion_tokens": 2}})
                return
            translation = next(translations)
            result = {
                "pov_type": "third_person", "pov_character_id": None,
                "segments": [{"first": 1, "last": len(payload["sentences"]),
                              "type": "narration", "speaker_id": "SYS_NARRATOR", "emotion": "neutral",
                              "text_vi": translation, "pov_type": "third_person", "pov_character_id": None,
                              "addressee_kind": "unknown", "addressee_id": None}],
                "temp_entities": [], "facts": [], "aliases": [], "pauses": [],
            }
            _write_json(self, 200, {"choices": [{"message": {"content": json.dumps(result)}}],
                                    "usage": {"prompt_tokens": 31 if not translation else 55, "completion_tokens": 7}})

    with _LoopbackServer(Handler) as srv, Project(tmp_path / "book", create=True) as project:
        client = ChatClient(ChatConfig(srv.url(), "m"), on_usage=on_usage)
        project.import_book(source, [DraftChapter("Chapter 1", text)])
        project.allow_endpoint(client.config.base_url)
        runner = Runner(project)
        if disconnects:
            from story_audiobook.backend import UncertainError
            with pytest.raises(UncertainError):
                runner.run("analyze", "", 1, chat=client)
            assert on_usage.call_count == 1
            runner.run("analyze", "", 1, chat=client, retry_uncertain=True)
        else:
            runner.run("analyze", "", 1, chat=client)
        assert project.status(1, "analyze", "") == "done"
        assert project.spans(1, "vi")[0].translation == "Một câu chuyện ngắn."

    assert [call.args for call in on_usage.call_args_list] == (
        [("script", None, None)] * disconnects
        + [("script", 31, 7), ("script", 55, 7), ("reconcile", 13, 2)]
    )


def test_chat_client_prompt_and_json_schema_modes() -> None:
    captured: list[tuple[str, str | None, dict[str, Any]]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            body = _read_json_body(self)
            captured.append((self.path, self.headers.get("Authorization"), body))
            payload = json.loads(body["messages"][1]["content"])
            result = {"ok": True} if "probe" in payload else {"ok": True, "speaker": "narrator"}
            content = json.dumps(result)
            if "response_format" not in body:
                content = f"```json\n{content}\n```"
            _write_json(self, 200, {"choices": [{"message": {"content": content}}]})

    schema = {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "speaker": {"type": "string"}},
        "required": ["ok", "speaker"],
        "additionalProperties": False,
    }

    with _LoopbackServer(Handler) as srv:
        prompt_client = ChatClient(
            ChatConfig(base_url=srv.url("/custom/v1/"), model="local-model", mode="prompt"),
            api_key="",
        )
        prompt_out = prompt_client.complete("Classify speaker", {"text": "Hello"}, schema=schema, kind="analyze")
        assert prompt_out == {"ok": True, "speaker": "narrator"}
        prompt_client.probe()

        schema_client = ChatClient(
            ChatConfig(base_url=srv.url("/custom/v1"), model="strict-model", mode="json_schema"),
            api_key="sk-test-secret",
        )
        assert "sk-test-secret" not in repr(schema_client)
        schema_out = schema_client.complete("Classify speaker", {"text": "Hello"}, schema=schema, kind="analyze")
        assert schema_out == {"ok": True, "speaker": "narrator"}
        schema_client.probe()

    assert captured[0][0] == "/custom/v1/chat/completions"
    assert captured[0][1] is None
    assert "response_format" not in captured[0][2]
    assert "tools" not in captured[0][2]

    assert captured[2][0] == "/custom/v1/chat/completions"
    assert captured[2][1] == "Bearer sk-test-secret"
    assert captured[2][2]["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "response", "strict": True, "schema": schema},
    }


def _mock_chat_reply(monkeypatch: pytest.MonkeyPatch, content_type: str, body: bytes) -> Mock:
    def getresponse() -> http.client.HTTPResponse:
        wire = (
            f"HTTP/1.1 200 OK\r\nContent-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n\r\n"
        ).encode("ascii") + body
        response = http.client.HTTPResponse(Mock(makefile=Mock(return_value=io.BytesIO(wire))))
        response.begin()
        return response

    conn = Mock(spec=http.client.HTTPConnection)
    conn.getresponse.side_effect = getresponse
    monkeypatch.setattr(ChatClient, "_open_connection", lambda self: (conn, "/v1/chat/completions"))
    return conn


@pytest.mark.parametrize(('finish_reason', 'terminator', 'accepted'), [
    ('stop', b'data: [DONE]\n\n', True), ('stop', b'', True),
    (None, b'', False), ('length', b'', False),
])
def test_9router_stream_completion(
    monkeypatch: pytest.MonkeyPatch, finish_reason: str | None, terminator: bytes, accepted: bool,
) -> None:
    body = (
        b': keep-alive\n\n'
        b'data: {"choices":[{"index":0,"delta":{"role":"assistant"}}],"usage":null}\n\n'
        b'data: {"choices":[{"index":0,"delta":{"reasoning_content":"not output"}}]}\n\n'
        b'data: {"choices":[{"index":0,"delta":{"content":"```json\\n{\\"ok\\":"}}]}\n\n'
        b': keep-alive between fragments\n\n'
        b'data: {"choices":[{"index":0,"delta":{"content":"true}\\n```"}}]}\n\n'
        + b'data: ' + json.dumps({'choices': [{'index': 0, 'delta': {}, 'finish_reason': finish_reason}]}).encode()
        + b'\n\n'
        b'data: {"choices":[],"usage":{"prompt_tokens":35,"completion_tokens":9,"total_tokens":44}}\n\n'
    ) + terminator
    conn = _mock_chat_reply(monkeypatch, "text/event-stream", body)
    on_usage = Mock()
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    client = ChatClient(
        ChatConfig("https://9router.sondoan.dev/v1", "m", mode="json_schema"),
        on_usage=on_usage,
    )

    if accepted:
        assert client.complete("Classify", {"text": "Hello"}, schema=schema, kind="scene") == {"ok": True}
        on_usage.assert_called_once_with("scene", 35, 9)
    else:
        with pytest.raises(ChatError) as failure:
            client.complete("Classify", {"text": "Hello"}, schema=schema, kind="scene")
        assert failure.value.uncertain is (finish_reason is None)
        if finish_reason == 'length':
            assert str(failure.value) == 'Chat response reached output token limit'
            on_usage.assert_called_once_with('scene', 35, 9)
        else:
            on_usage.assert_called_once_with('scene', None, None)

    conn.request.assert_called_once()
    request = json.loads(conn.request.call_args.kwargs["body"])
    assert request["stream"] is True
    assert request["stream_options"] == {"include_usage": True}
    assert json.dumps(schema) in request['messages'][0]['content']
    assert request["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "response", "strict": True, "schema": schema},
    }


def test_explicit_stream_retry_discards_partial_response(monkeypatch) -> None:
    partial = _mock_chat_reply(
        monkeypatch, 'text/event-stream',
        b'data: {"choices":[{"delta":{"content":"incomplete"}}]}\n\n',
    )
    body = (
        b'data: {"choices":[{"delta":{"content":"{\\"ok\\":true}"},"finish_reason":"stop"}]}\n\n'
        b'data: [DONE]\n\n'
    )
    finished = _mock_chat_reply(monkeypatch, 'text/event-stream', body)
    connections = iter([partial, finished])
    monkeypatch.setattr(ChatClient, '_open_connection', lambda self: (next(connections), '/v1/chat/completions'))
    on_usage = Mock()
    client = ChatClient(ChatConfig('https://9router.sondoan.dev/v1', 'm'), on_usage=on_usage)

    with pytest.raises(ChatError) as failure:
        complete_unit(client, 'Analyze', {}, {}, kind='analyze')
    assert failure.value.uncertain
    assert b'incomplete' in failure.value._unit_response[0]
    assert finished.request.call_count == 0

    result, response = complete_unit(client, 'Analyze', {}, {}, kind='analyze')

    assert result == {'ok': True}
    assert response is not None and b'[DONE]' in response[0]
    assert b'incomplete' not in response[0]
    assert [call.args for call in on_usage.call_args_list] == [('analyze', None, None)] * 2


@pytest.mark.parametrize(('reason', 'content', 'can_retry'), [
    ('length', '{"ok":true}', True), ('stop', '{"ok":', True), ('stop', '', True),
    ('content_filter', '', False),
])
def test_goal_retries_only_correctable_completion(monkeypatch, reason, content, can_retry):
    envelope = {'choices': [{'finish_reason': reason, 'message': {'content': content}}]}
    _mock_chat_reply(monkeypatch, 'application/json', json.dumps(envelope).encode())
    client = ChatClient(ChatConfig('http://localhost/v1', 'm'))
    with pytest.raises(ChatError) as failure:
        client.complete('Analyze', {'text': 'Hello.'}, kind='analyze')
    assert is_retryable_output(failure.value, True) is can_retry
    assert not is_retryable_output(failure.value, False)


@pytest.mark.parametrize("hostname", ["sub.9router.sondoan.dev", "9router.sondoan.dev.example.com"])
def test_similar_hostname_keeps_non_streaming_completion(
    monkeypatch: pytest.MonkeyPatch, hostname: str,
) -> None:
    conn = _mock_chat_reply(
        monkeypatch,
        "application/json",
        b'{"choices":[{"message":{"content":"{\\"ok\\":true}"}}],'
        b'"usage":{"prompt_tokens":4,"completion_tokens":2}}',
    )
    on_usage = Mock()
    client = ChatClient(ChatConfig(f"https://{hostname}/v1", "m"), on_usage=on_usage)

    assert client.complete("Classify", {"text": "Hello"}, kind="scene") == {"ok": True}
    on_usage.assert_called_once_with("scene", 4, 2)
    assert conn.request.call_count == 1
    request = json.loads(conn.request.call_args.kwargs["body"])
    assert request["stream"] is False
    assert "kind" not in request
    assert "stream_options" not in request


def test_chat_client_rejects_redirects_without_following() -> None:
    target_hits: list[str] = []

    class TargetHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            target_hits.append(self.path)
            _write_json(self, 200, {"choices": [{"message": {"content": '{"ok": true}'}}]})

    with _LoopbackServer(TargetHandler) as target_srv:
        class RedirectHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                _ = _read_json_body(self)
                self.send_response(302)
                self.send_header("Location", target_srv.url("/chat/completions"))
                self.send_header("Content-Length", "0")
                self.end_headers()

        with _LoopbackServer(RedirectHandler) as redirect_srv:
            on_usage = Mock()
            client = ChatClient(ChatConfig(base_url=redirect_srv.url(), model="m"), on_usage=on_usage)
            with pytest.raises(ChatError) as exc_info:
                client.probe()
            assert exc_info.value.uncertain is False
            on_usage.assert_called_once_with("probe", None, None)

    assert target_hits == []


def test_chat_client_ignores_local_proxy_and_verifies_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            _ = _read_json_body(self)
            _write_json(self, 200, {"choices": [{"message": {"content": '{"ok": true}'}}]})

    getaddrinfo = socket.getaddrinfo

    def resolve(host: str, port: int, *args: Any, **kwargs: Any) -> Any:
        return getaddrinfo("127.0.0.1" if host == "localhost" else host, port, *args, **kwargs)

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        resolve,
    )

    with _LoopbackServer(Handler) as srv:
        client = ChatClient(ChatConfig(base_url=f"http://localhost:{srv.port}/v1", model="local"))
        client.probe()

        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.10", port))],
        )
        with pytest.raises(ChatError) as exc_info:
            client.probe()
        assert exc_info.value.uncertain is False


def test_chat_client_connection_retry_limit_uncertainty_and_redaction() -> None:
    secret_key = "sk-do-not-leak-98765"
    secret_story = "CONFIDENTIAL_STORY_TEXT_XYZ"
    secret_instruction = "SECRET_PROMPT_INSTRUCTION_ABC"
    server_secret_body = "SERVER_INTERNAL_ECHO_LEAK"
    attempts = 0

    class ErrorHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            nonlocal attempts
            attempts += 1
            _ = _read_json_body(self)
            _write_json(self, 500, {"error": server_secret_body})

    with _LoopbackServer(ErrorHandler) as srv:
        client = ChatClient(ChatConfig(base_url=srv.url(), model="m"), api_key=secret_key)
        with pytest.raises(ChatError) as exc_info:
            client.complete(secret_instruction, {"text": secret_story}, kind="analyze")
        msg = str(exc_info.value)
        assert exc_info.value.uncertain is False
        assert attempts == 1
        assert secret_key not in msg
        assert secret_story not in msg
        assert secret_instruction not in msg
        assert server_secret_body not in msg

    # Connection refused -> uncertain=False
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    closed_port = sock.getsockname()[1]
    sock.close()
    refused_usage = Mock()
    refused_client = ChatClient(
        ChatConfig(base_url=f"http://127.0.0.1:{closed_port}", model="m"),
        api_key=secret_key,
        timeout=0.5,
        on_usage=refused_usage,
    )
    with pytest.raises(ChatError) as refused_exc:
        refused_client.complete(secret_instruction, {"text": secret_story}, kind="analyze")
    assert refused_exc.value.uncertain is False
    refused_usage.assert_not_called()
    assert secret_key not in str(refused_exc.value)
    assert secret_story not in str(refused_exc.value)

    # A sent request can be charged; never retry a read timeout automatically.
    stop_event = threading.Event()
    slow_attempts = 0

    class SlowHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            nonlocal slow_attempts
            slow_attempts += 1
            _ = _read_json_body(self)
            stop_event.wait(timeout=3.0)

    try:
        with _LoopbackServer(SlowHandler) as slow_srv:
            timeout_usage = Mock()
            slow_client = ChatClient(
                ChatConfig(base_url=slow_srv.url(), model="m"),
                api_key=secret_key,
                timeout=0.15,
                on_usage=timeout_usage,
            )
            with pytest.raises(ChatError) as timeout_exc:
                slow_client.complete(secret_instruction, {"text": secret_story}, kind="analyze")
            assert timeout_exc.value.uncertain is True
            assert slow_attempts == 1
            assert [call.args for call in timeout_usage.call_args_list] == [("analyze", None, None)]
            assert secret_key not in str(timeout_exc.value)
            assert secret_story not in str(timeout_exc.value)
    finally:
        stop_event.set()

    # Remote disconnect after request sent -> uncertain=True
    class DropHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            _ = _read_json_body(self)
            self.close_connection = True
            self.connection.close()

        def finish(self) -> None:
            return

    with _LoopbackServer(DropHandler) as drop_srv:
        drop_client = ChatClient(ChatConfig(base_url=drop_srv.url(), model="m"), timeout=1.0)
        with pytest.raises(ChatError) as drop_exc:
            drop_client.probe()
        assert drop_exc.value.uncertain is True


@pytest.mark.parametrize('error', [ConnectionRefusedError, socket.gaierror, TimeoutError])
def test_chat_client_retries_connect_failures_and_recovers(monkeypatch, error) -> None:
    connect = ChatClient._connect
    attempts = 0
    requests = []
    on_usage = Mock()

    def flaky_connect(self, conn, hosts):
        nonlocal attempts
        attempts += 1
        if attempts <= 3:
            raise error('private connection detail')
        return connect(self, conn, hosts)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(_read_json_body(self))
            _write_json(self, 200, {'choices': [{'message': {'content': '{"ok":true}'}}]})

    monkeypatch.setattr(ChatClient, '_connect', flaky_connect)
    with _LoopbackServer(Handler) as srv:
        client = ChatClient(ChatConfig(srv.url(), 'm'), on_usage=on_usage)
        assert client.complete('Analyze', {'text': 'story'}, kind='analyze') == {'ok': True}

    assert attempts == 4
    assert len(requests) == 1
    on_usage.assert_called_once_with('analyze', None, None)


def test_chat_client_never_reconnects_after_an_uncertain_send(monkeypatch) -> None:
    connect = ChatClient._connect
    attempts = 0
    on_usage = Mock()

    def failing_reconnect(self, conn, hosts):
        nonlocal attempts
        attempts += 1
        if attempts > 1:
            raise ConnectionRefusedError
        return connect(self, conn, hosts)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            _read_json_body(self)
            self.close_connection = True

    monkeypatch.setattr(ChatClient, '_connect', failing_reconnect)
    with _LoopbackServer(Handler) as srv:
        client = ChatClient(ChatConfig(srv.url(), 'm'), on_usage=on_usage)
        with pytest.raises(ChatError, match='Connection interrupted while awaiting chat response') as failure:
            client.complete('Analyze', {}, kind='analyze')

    assert failure.value.uncertain is True
    assert attempts == 1
    on_usage.assert_called_once_with('analyze', None, None)


def test_chat_client_cancellation_keeps_sent_request_uncertain(monkeypatch) -> None:
    conn = _mock_chat_reply(monkeypatch, 'application/json', b'')
    on_usage = Mock()
    client = ChatClient(ChatConfig('http://127.0.0.1:8080', 'm'), on_usage=on_usage)

    def cancel_during_response():
        client.cancel()
        raise http.client.RemoteDisconnected('private connection detail')

    conn.getresponse.side_effect = cancel_during_response
    with pytest.raises(ChatError, match='Chat request cancelled') as failure:
        client.complete('Analyze', {}, kind='analyze')

    assert failure.value.uncertain is True
    conn.request.assert_called_once()
    on_usage.assert_called_once_with('analyze', None, None)


def test_chat_client_rejects_malformed_json_and_schema_mismatch() -> None:
    responses: list[Any] = [
        {"choices": [{"message": {"content": "not json at all"}}]},
        {"choices": [{"message": {"content": "[1, 2, 3]"}}]},
        {"choices": [{"message": {"content": '{"wrong": true}'}}]},
        {"choices": [{"message": {"content": '{"wrong": true}'}}]},
        {"choices": [{"message": {"content": '{"wrong": true}'}}]},
        {"choices": [{"message": {"content": '{"wrong": true}'}}]},
    ]
    seen_requests: list[dict[str, Any]] = []
    usage_calls: list[tuple[str, int | None, int | None]] = []

    class BadPayloadHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            seen_requests.append(_read_json_body(self))
            _write_json(self, 200, responses.pop(0))

    with _LoopbackServer(BadPayloadHandler) as srv:
        client = ChatClient(
            ChatConfig(base_url=srv.url(), model="m", mode="json_schema"),
            on_usage=lambda *args: usage_calls.append(args),
        )
        for _ in range(2):
            with pytest.raises(ChatError) as exc_info:
                client.probe()
            assert exc_info.value.uncertain is False
            assert not isinstance(exc_info.value, ChatSchemaError)
        with pytest.raises(ChatSchemaError) as exc_info:
            client.probe()
        assert exc_info.value.uncertain is False
        assert 'missing required keys: ok' in exc_info.value.schema_detail

    assert len(seen_requests) == 6
    assert not responses
    assert usage_calls == [("probe", None, None)] * 6
    assert "Required top-level keys: ok." in seen_requests[3]["messages"][0]["content"]


def test_probe_recovers_schema_but_requires_explicit_retry_after_connection_loss() -> None:
    secret_value = "SECRET_MODEL_TEXT"
    responses: list[Any] = [
        (200, {"choices": [{"message": {"content": json.dumps({"ok": secret_value})}}],
               "usage": {"prompt_tokens": 10, "completion_tokens": 2}}),
        (200, {"choices": [{"message": {"content": json.dumps({"extra": 1})}}],
               "usage": {"prompt_tokens": 14, "completion_tokens": 3}}),
        (200, {"choices": [{"message": {"content": json.dumps({"ok": True})}}],
               "usage": {"prompt_tokens": 16, "completion_tokens": 4}}),
    ]
    seen_requests: list[dict[str, Any]] = []
    usage_calls: list[tuple[str, int | None, int | None]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            seen_requests.append(_read_json_body(self))
            item = responses.pop(0)
            if item == "drop":
                self.close_connection = True
                self.connection.close()
                return
            status, body = item
            _write_json(self, status, body)

    with _LoopbackServer(Handler) as srv:
        client = ChatClient(
            ChatConfig(base_url=srv.url(), model="m", mode="prompt"),
            on_usage=lambda *args: usage_calls.append(args),
        )
        client.probe()
        assert len(seen_requests) == 3
        assert usage_calls == [("probe", 10, 2), ("probe", 14, 3), ("probe", 16, 4)]
        retry_prompt = seen_requests[1]["messages"][0]["content"]
        assert "at $.ok: expected boolean, got string" in retry_prompt
        assert secret_value not in retry_prompt
        assert "at $: missing required keys: ok" in seen_requests[2]["messages"][0]["content"]

        seen_requests.clear()
        responses.extend([
            (200, {"choices": [{"message": {"content": '{"wrong": true}'}}]}),
            "drop",
            (200, {"choices": [{"message": {"content": '{"ok": true}'}}]}),
        ])
        with pytest.raises(ChatError) as failure:
            client.probe()
        assert failure.value.uncertain
        assert len(seen_requests) == 2 and len(responses) == 1
        client.probe()
        assert len(seen_requests) == 3 and not responses
        assert usage_calls[-3:] == [("probe", None, None)] * 3


def test_chat_client_input_validation() -> None:
    cfg = ChatConfig(base_url="http://127.0.0.1:8080", model="m")
    with pytest.raises(ValueError):
        ChatClient(cfg, api_key="bad\nkey")
    with pytest.raises(ValueError):
        ChatClient(cfg, timeout=0)

    client = ChatClient(cfg)
    with pytest.raises(ValueError):
        client.complete("   ", {"a": 1}, kind="analyze")
    with pytest.raises(ValueError):
        client.complete("ok", {"bad": {1, 2}}, kind="analyze")


def test_secret_validation_and_win32_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError):
        get_secret("")
    with pytest.raises(ValueError):
        get_secret("bad\x00acct")
    with pytest.raises(ValueError):
        set_secret("   ", "val")
    with pytest.raises(ValueError):
        set_secret("acct", "bad\x00key")
    with pytest.raises(ValueError):
        set_secret("acct", "x" * 2000)

    class _FakeAdvapi:
        def CredReadW(self, *_args: Any) -> int:
            ctypes.set_last_error(5)
            return 0

        def CredWriteW(self, *_args: Any) -> int:
            ctypes.set_last_error(5)
            return 0

        def CredDeleteW(self, *_args: Any) -> int:
            ctypes.set_last_error(5)
            return 0

    monkeypatch.setattr("story_audiobook.chat_client._get_advapi32", lambda: _FakeAdvapi())
    with pytest.raises(ChatError):
        get_secret("acct")
    with pytest.raises(ChatError):
        set_secret("acct", "secret-val")
    with pytest.raises(ChatError):
        set_secret("acct", "")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager requires Windows")
def test_windows_credential_roundtrip() -> None:
    account = f"test-account-{uuid.uuid4().hex}"
    try:
        assert get_secret(account) == ""
        set_secret(account, "first-secret-key")
        assert get_secret(account) == "first-secret-key"
        set_secret(account, "updated-secret-key-日本語")
        assert get_secret(account) == "updated-secret-key-日本語"
        set_secret(account, "")
        assert get_secret(account) == ""
        set_secret(account, "")  # idempotent delete when absent
    finally:
        set_secret(account, "")
