from __future__ import annotations

import ctypes
import errno
import http.client
import ipaddress
import json
import math
import select
import socket
import ssl
import sys
import time
from collections.abc import Callable
from contextvars import ContextVar
from ctypes import wintypes
from dataclasses import dataclass
from threading import Event, Lock
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "ChatClient",
    "ChatConfig",
    "ChatError",
    "ChatSchemaError",
    "endpoint_url",
    "get_secret",
    "normalize_base_url",
    "set_secret",
]

VALID_MODES = ("prompt", "json_schema")
_DEFAULT_TIMEOUT = 180.0
_MAX_CONNECTION_RETRIES = 3
_CONNECTION_RETRY_DELAY = 1.0
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_CAPTURE_LIMIT = 1024 * 1024
_capture: ContextVar[list[tuple[bytes, bool]] | None] = ContextVar('unit_response', default=None)
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_CRED_MAX_BLOB_BYTES = 2560
_ERROR_NOT_FOUND = 1168
_TARGET_PREFIX = "StoryAudiobook:"
MAX_SCHEMA_ATTEMPTS = 4
_PROBE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


class ChatError(RuntimeError):
    """Error raised for chat endpoint or credential failures without leaking secrets or payloads."""

    def __init__(self, message: str, *, uncertain: bool = False) -> None:
        super().__init__(message)
        self.uncertain = bool(uncertain)


class _ChatConnectionError(ChatError):
    pass


class ChatSchemaError(ChatError):
    """Deterministic schema mismatch error carrying safe schema-derived detail."""

    def __init__(self, detail: str | None = None) -> None:
        super().__init__("Chat response JSON did not match schema", uncertain=False)
        self.schema_detail = detail if isinstance(detail, str) and detail else None


def is_schema_mismatch(exc: BaseException | None) -> bool:
    return (
        isinstance(exc, ChatError)
        and not exc.uncertain
        and (isinstance(exc, ChatSchemaError) or exc.args == ("Chat response JSON did not match schema",))
    )


def is_retryable_output(exc: BaseException | None, goal: bool) -> bool:
    if is_schema_mismatch(exc):
        return True
    return (goal and isinstance(exc, ChatError) and not exc.uncertain and exc.args in (
        ('Chat response content was not valid JSON',), ('Chat response JSON must be an object',),
        ('Chat server response missing message content',), ('Chat response reached output token limit',),
    ))


def schema_guidance(schema: dict[str, Any] | None, exc: BaseException | None = None) -> str:
    parts = ["Previous response JSON did not match the required schema."]
    detail = getattr(exc, "schema_detail", None)
    if isinstance(detail, str) and detail:
        parts.append(f"Validation error: {detail}.")
    if isinstance(schema, dict):
        required = [k for k in schema.get("required", ()) if isinstance(k, str)] if isinstance(schema.get("required"), list) else []
        if required:
            parts.append(f"Required top-level keys: {', '.join(required)}.")
        props = schema.get("properties")
        if isinstance(props, dict) and schema.get("additionalProperties") is False:
            allowed = [k for k in props if isinstance(k, str)]
            if allowed and allowed != required:
                parts.append(f"Allowed top-level keys: {', '.join(allowed)}.")
    parts.append(
        "Return exactly one JSON object matching the required schema with all required fields, "
        "exact value types, allowed enum values, and no extra properties."
    )
    return " ".join(parts)


def _is_literal_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _resolve_verified_loopback_ips(host: str, port: int) -> tuple[str, ...]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return ()
    ips: list[str] = []
    for info in infos:
        addr = info[4][0]
        if not isinstance(addr, str) or "%" in addr:
            return ()
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return ()
        if not ip.is_loopback:
            return ()
        if addr not in ips:
            ips.append(addr)
    return tuple(ips)


def normalize_base_url(raw: str) -> str:
    if not isinstance(raw, str):
        raise ValueError("Base URL must be a string")
    cleaned = raw.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError("Base URL must be a non-empty URL without whitespace or control characters")
    if "?" in cleaned or "#" in cleaned:
        raise ValueError("Base URL must not contain a query or fragment")

    try:
        parsed = urlsplit(cleaned)
        port = parsed.port
    except ValueError:
        raise ValueError("Base URL is invalid") from None

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("Base URL must not contain credentials")

    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("Base URL scheme must be http or https")

    host = parsed.hostname
    if not host:
        raise ValueError("Base URL must include a host")
    host_lower = host.lower()

    if port is not None and port <= 0:
        raise ValueError("Base URL port must be positive")

    if scheme == "http" and not _is_literal_loopback(host_lower):
        if host_lower == "localhost":
            check_port = port if port is not None else 80
            if not _resolve_verified_loopback_ips(host_lower, check_port):
                raise ValueError("HTTP localhost URL must resolve exclusively to loopback addresses")
        else:
            raise ValueError("HTTP is only allowed for loopback addresses; use HTTPS")

    path = parsed.path.rstrip("/")
    netloc_host = f"[{host_lower}]" if ":" in host_lower else host_lower
    netloc = f"{netloc_host}:{port}" if port is not None else netloc_host
    return f"{scheme}://{netloc}{path}"


def endpoint_url(base: str) -> str:
    return f"{normalize_base_url(base)}/chat/completions"


@dataclass(frozen=True)
class ChatConfig:
    base_url: str
    model: str
    mode: str = "prompt"

    def __post_init__(self) -> None:
        normalized_url = normalize_base_url(self.base_url)
        if not isinstance(self.model, str) or not self.model.strip():
            raise ValueError("Model must be a non-empty string")
        cleaned_model = self.model.strip()
        if any(ord(ch) < 32 for ch in cleaned_model):
            raise ValueError("Model must not contain control characters")
        if self.mode not in VALID_MODES:
            raise ValueError(f"Mode must be one of {VALID_MODES}")
        object.__setattr__(self, "base_url", normalized_url)
        object.__setattr__(self, "model", cleaned_model)


def _strip_markdown_fence(text: str) -> str:
    stripped = text.strip()
    if not (stripped.startswith("```") and stripped.endswith("```")):
        return stripped
    first_newline = stripped.find("\n")
    if first_newline == -1:
        return stripped
    inner = stripped[first_newline + 1 : -3].strip()
    return inner


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if expected == "null":
        return value is None
    return True


def _same_json_value(left: Any, right: Any) -> bool:
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return left == right


def _json_type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _schema_mismatch(value: Any, schema: dict[str, Any], path: str = "$") -> str | None:
    expected_type = schema.get("type")
    if isinstance(expected_type, str):
        if not _matches_type(value, expected_type):
            return f"at {path}: expected {expected_type}, got {_json_type_name(value)}"
    elif isinstance(expected_type, list):
        allowed_types = [t for t in expected_type if isinstance(t, str)]
        if not any(_matches_type(value, t) for t in allowed_types):
            return f"at {path}: expected {' or '.join(allowed_types)}, got {_json_type_name(value)}"

    if "const" in schema and not _same_json_value(value, schema["const"]):
        return f"at {path}: value did not match constant"
    if "enum" in schema and isinstance(schema["enum"], list):
        if not any(_same_json_value(value, option) for option in schema["enum"]):
            options = [str(opt) for opt in schema["enum"] if isinstance(opt, (str, int, float)) and not isinstance(opt, bool)]
            if options and len(options) <= 8:
                return f"at {path}: value not in allowed enum ({', '.join(options)})"
            return f"at {path}: value not in allowed enum"

    if isinstance(value, str):
        min_len = schema.get("minLength")
        if isinstance(min_len, int) and len(value) < min_len:
            return f"at {path}: string shorter than minLength {min_len}"
    elif isinstance(value, list):
        min_items = schema.get("minItems")
        if isinstance(min_items, int) and len(value) < min_items:
            return f"at {path}: array shorter than minItems {min_items}"
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                mismatch = _schema_mismatch(item, item_schema, f"{path}[{idx}]")
                if mismatch is not None:
                    return mismatch
    elif isinstance(value, dict):
        required = schema.get("required")
        if isinstance(required, list):
            missing = [k for k in required if k not in value]
            if missing:
                names = [k for k in missing if isinstance(k, str)][:8]
                if names:
                    return f"at {path}: missing required keys: {', '.join(names)}"
                return f"at {path}: missing required keys"
        properties = schema.get("properties")
        prop_map = properties if isinstance(properties, dict) else {}
        additional = schema.get("additionalProperties", True)
        for key, item_val in value.items():
            if key in prop_map and isinstance(prop_map[key], dict):
                mismatch = _schema_mismatch(item_val, prop_map[key], f"{path}.{key}")
                if mismatch is not None:
                    return mismatch
            elif additional is False:
                return f"at {path}: unexpected property"
            elif isinstance(additional, dict):
                mismatch = _schema_mismatch(item_val, additional, f"{path}.*")
                if mismatch is not None:
                    return mismatch
    return None


def _validate_against_schema(value: Any, schema: dict[str, Any]) -> bool:
    return _schema_mismatch(value, schema) is None


class _InterruptibleRead:
    # Winsock shutdown does not wake Python's timed recv when the peer stays silent.
    def recv_into(self, *args, **kwargs):
        timeout = self.gettimeout()
        deadline = time.monotonic() + timeout
        try:
            while True:
                if self.cancelled.is_set():
                    raise ChatError("Chat request cancelled", uncertain=True)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Chat response timed out")
                self.settimeout(min(0.25, remaining))
                try:
                    return super().recv_into(*args, **kwargs)
                except TimeoutError:
                    continue
        finally:
            self.settimeout(timeout)


class _ChatSocket(_InterruptibleRead, socket.socket):
    pass


class _ChatTLSSocket(_InterruptibleRead, ssl.SSLSocket):
    pass


def _stream_envelope(response: http.client.HTTPResponse, prefix: bytearray | None) -> dict[str, Any]:
    parts: list[str] = []
    usage = None
    finish_reason = None
    remaining = _MAX_RESPONSE_BYTES
    while True:
        line = response.readline(remaining + 1)
        if not line:
            if finish_reason in ('stop', 'length'):
                break
            raise _ChatConnectionError('Chat stream ended before completion', uncertain=True)
        if prefix is not None and len(prefix) <= _CAPTURE_LIMIT:
            prefix.extend(line[:_CAPTURE_LIMIT + 1 - len(prefix)])
        remaining -= len(line)
        if remaining < 0:
            raise ChatError('Chat response exceeded maximum allowed size')
        if not line.startswith(b'data:'):
            continue
        data = line[5:].strip()
        if data == b'[DONE]':
            break
        try:
            chunk = json.loads(data.decode('utf-8'))
            if not isinstance(chunk, dict) or chunk.get('error'):
                raise ChatError('Chat stream returned an error', uncertain=True)
            if chunk.get('usage') is not None:
                usage = chunk['usage']
            for choice in chunk['choices']:
                if choice.get('index', 0) != 0:
                    continue
                delta = choice.get('delta', {})
                reason = choice.get('finish_reason')
                if delta.get('refusal') or reason not in (None, 'stop', 'length'):
                    raise ChatError('Chat stream did not finish normally')
                if reason is not None:
                    finish_reason = reason
                content = delta.get('content')
                if content is not None:
                    if not isinstance(content, str):
                        raise TypeError
                    parts.append(content)
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ChatError('Invalid chat stream event', uncertain=True) from None
    return {'choices': [{'message': {'content': ''.join(parts)}, 'finish_reason': finish_reason}], 'usage': usage}


def complete_unit(chat: ChatClient, instruction: str, payload: dict, schema: dict, *, kind: str):
    captured: list[tuple[bytes, bool]] = []
    token = _capture.set(captured)
    try:
        result = chat.complete(instruction, payload, schema, kind=kind)
        return result, captured[0] if captured else None
    except Exception as exc:
        if captured:
            setattr(exc, '_unit_response', captured[0])
        raise
    finally:
        _capture.reset(token)


def complete_with_schema_retries(
    chat: ChatClient,
    instruction: str,
    payload: dict[str, Any],
    schema: dict[str, Any],
    *,
    kind: str,
) -> dict[str, Any]:
    base_instruction = instruction.strip()
    current_instruction = base_instruction
    for attempt in range(1, MAX_SCHEMA_ATTEMPTS + 1):
        try:
            return chat.complete(current_instruction, payload, schema, kind=kind)
        except ChatError as exc:
            if not is_schema_mismatch(exc) or attempt >= MAX_SCHEMA_ATTEMPTS:
                raise
            current_instruction = f"{base_instruction}\n\n{schema_guidance(schema, exc)}"
    raise AssertionError("unreachable")


class ChatClient:
    """Chat completions client with bounded connection retries and no redirects."""

    def __init__(self, config: ChatConfig, api_key: str = "", timeout: float = _DEFAULT_TIMEOUT, *,
                 on_usage: Callable[[str, int | None, int | None], None] | None = None) -> None:
        if not isinstance(config, ChatConfig):
            raise ValueError("config must be a ChatConfig instance")
        if not isinstance(api_key, str) or any(ch in api_key for ch in ("\r", "\n", "\x00")):
            raise ValueError("api_key must be a string without CR, LF, or NUL")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be a finite positive number")
        self.config = config
        self._on_usage = on_usage
        self._api_key = api_key
        self._timeout = float(timeout)
        self._cancelled = Event()
        self._socket_lock = Lock()
        self._active_sockets: dict[http.client.HTTPConnection, socket.socket] = {}

    def __repr__(self) -> str:
        return (
            f"ChatClient(base_url={self.config.base_url!r}, "
            f"model={self.config.model!r}, mode={self.config.mode!r})"
        )

    def cancel(self) -> None:
        """Permanently cancel this client and interrupt active sockets, but not DNS lookup."""
        with self._socket_lock:
            if self._cancelled.is_set():
                return
            self._cancelled.set()
            for sock in self._active_sockets.values():
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def _check_cancelled(self, *, uncertain: bool = False) -> None:
        if self._cancelled.is_set():
            raise ChatError("Chat request cancelled", uncertain=uncertain) from None

    def _close_connection(self, conn: http.client.HTTPConnection) -> None:
        with self._socket_lock:
            cancel_sock = self._active_sockets.pop(conn, None)
            if cancel_sock is not None:
                cancel_sock.close()
        conn.close()

    def _connect(self, conn: http.client.HTTPConnection, hosts: tuple[str, ...]) -> socket.socket:
        last_err: OSError | None = None
        for host in hosts:
            self._check_cancelled()
            try:
                infos = socket.getaddrinfo(host, conn.port, type=socket.SOCK_STREAM)
            except OSError as exc:
                last_err = exc
                continue
            for family, kind, proto, _, address in infos:
                try:
                    with self._socket_lock:
                        self._check_cancelled()
                        sock = _ChatSocket(family, kind, proto)
                        sock.cancelled = self._cancelled
                        conn.sock = sock
                        # The response may outlive the connection's ownership of its socket.
                        self._active_sockets[conn] = sock.dup()
                    sock.setblocking(False)
                    try:
                        sock.connect(address)
                    except (BlockingIOError, InterruptedError):
                        # Shutdown need not interrupt an unconnected socket on Windows.
                        deadline = time.monotonic() + self._timeout
                        while True:
                            self._check_cancelled()
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                raise TimeoutError("Chat connection timed out")
                            _, writable, failed = select.select((), (sock,), (sock,), min(remaining, 0.1))
                            if writable or failed:
                                error = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                                if error:
                                    raise OSError(error, "Chat connection failed")
                                break
                    with self._socket_lock:
                        self._check_cancelled()
                        sock.settimeout(self._timeout)
                    return sock
                except OSError as exc:
                    last_err = exc
                    self._close_connection(conn)
        if last_err is None:
            raise OSError("No chat server address available")
        raise last_err

    def _open_connection(self) -> tuple[http.client.HTTPConnection, str]:
        self._check_cancelled()
        parsed = urlsplit(self.config.base_url + "/chat/completions")
        scheme = parsed.scheme.lower()
        host = parsed.hostname
        if not host:
            raise ChatError("Endpoint host is missing", uncertain=False)
        port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
        request_path = parsed.path or "/chat/completions"

        hosts = (host,)
        context = None
        if scheme == "https":
            context = ssl.create_default_context()
            context.sslsocket_class = _ChatTLSSocket
            conn = http.client.HTTPSConnection(host, port=port, timeout=self._timeout, context=context)
        else:
            host = host.lower()
            conn = http.client.HTTPConnection(host, port=port, timeout=self._timeout)
            if host == "localhost":
                hosts = _resolve_verified_loopback_ips(host, port)
                self._check_cancelled()
                if not hosts:
                    raise ChatError("Localhost did not resolve exclusively to loopback", uncertain=False)

        connected = False
        try:
            sock = self._connect(conn, hosts)
            if scheme == "https" or host != "localhost":
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError as exc:
                    if exc.errno != errno.ENOPROTOOPT:
                        raise
            if context is not None:
                self._check_cancelled()
                tls_sock = context.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False)
                tls_sock.cancelled = self._cancelled
                conn.sock = tls_sock
                self._check_cancelled()
                tls_sock.do_handshake()
            connected = True
            return conn, request_path
        except (OSError, http.client.HTTPException):
            self._check_cancelled()
            raise _ChatConnectionError("Failed to connect to chat server", uncertain=False) from None
        finally:
            if not connected:
                self._close_connection(conn)

    def complete(
        self,
        instruction: str,
        payload: dict[str, Any],
        schema: dict[str, Any] | None = None,
        *,
        kind: str,
    ) -> dict[str, Any]:
        """Request structured JSON. The kind labels local usage and is not sent to the provider."""
        for attempt in range(_MAX_CONNECTION_RETRIES + 1):
            self._check_cancelled()
            captured = _capture.get()
            if captured is not None:
                captured.clear()
            try:
                return self._complete_once(instruction, payload, schema, kind=kind)
            except _ChatConnectionError as exc:
                if exc.uncertain or attempt == _MAX_CONNECTION_RETRIES:
                    raise
                self._cancelled.wait(_CONNECTION_RETRY_DELAY)
        raise AssertionError("unreachable")

    def _complete_once(
        self,
        instruction: str,
        payload: dict[str, Any],
        schema: dict[str, Any] | None = None,
        *,
        kind: str,
    ) -> dict[str, Any]:
        if not isinstance(instruction, str) or not instruction.strip():
            raise ValueError("instruction must be a non-empty string")
        if not isinstance(payload, dict):
            raise ValueError("payload must be a dict")
        if schema is not None and not isinstance(schema, dict):
            raise ValueError("schema must be a dict or None")
        self._check_cancelled()

        try:
            payload_json = json.dumps(payload, ensure_ascii=False, allow_nan=False)
            schema_json = json.dumps(schema, ensure_ascii=False, allow_nan=False) if schema is not None else None
        except (TypeError, ValueError):
            raise ValueError("payload and schema must be JSON-serializable without NaN/Infinity") from None

        streaming = urlsplit(self.config.base_url).hostname == '9router.sondoan.dev'
        prompt_schema = self.config.mode == 'prompt' or streaming
        if prompt_schema:
            system_content = (
                f"{instruction.strip()}\n\n"
                "Return exactly one valid JSON object with no markdown or extra text."
            )
            if schema_json is not None:
                system_content += f"\nRequired JSON schema:\n{schema_json}"
        else:
            system_content = instruction.strip()

        request_obj: dict[str, Any] = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system_content},
                {"role": "user", "content": payload_json},
            ],
            "stream": streaming,
        }
        if streaming:
            request_obj['stream_options'] = {'include_usage': True}
        if self.config.mode == "json_schema" and schema is not None:
            request_obj["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "response",
                    "strict": True,
                    "schema": schema,
                },
            }

        body_bytes = json.dumps(request_obj, ensure_ascii=False, allow_nan=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if streaming else "application/json",
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        conn, request_path = self._open_connection()
        attempted = False
        raw_response = None
        envelope = None
        try:
            try:
                self._check_cancelled()
                attempted = True
                conn.request("POST", request_path, body=body_bytes, headers=headers)
                self._check_cancelled(uncertain=True)
                with conn.getresponse() as response:
                    self._check_cancelled(uncertain=True)
                    status = response.status
                    capture = _capture.get()
                    def remember(data: bytes) -> None:
                        if capture is not None and data:
                            # A gateway can echo the Authorization value in its error body.
                            if self._api_key:
                                data = data.replace(self._api_key.encode(), b'[REDACTED]')
                            capture.append((data[:_CAPTURE_LIMIT], len(data) > _CAPTURE_LIMIT))
                    if capture is not None and not 200 <= status < 300:
                        try:
                            remember(response.read(_CAPTURE_LIMIT + 1))
                        except (OSError, http.client.HTTPException):
                            pass  # Keep the HTTP status even if its body cannot be read.
                    if 300 <= status <= 399:
                        raise ChatError(f"Redirects are not allowed (HTTP {status})", uncertain=False)
                    if status == 504:
                        raise ChatError("Chat server gateway timed out (HTTP 504)", uncertain=True)
                    if status < 200 or status >= 300:
                        raise ChatError(f"Chat server returned HTTP {status}", uncertain=False)
                    if streaming and response.headers.get_content_type() == 'text/event-stream':
                        prefix = bytearray() if capture is not None else None
                        try:
                            envelope = _stream_envelope(response, prefix)
                        finally:
                            if prefix:
                                remember(bytes(prefix))
                    else:
                        raw_response = response.read(_MAX_RESPONSE_BYTES + 1)
                        remember(raw_response)
            except (TimeoutError, socket.timeout):
                self._check_cancelled(uncertain=True)
                raise _ChatConnectionError("Chat request timed out after sending", uncertain=True) from None
            except (OSError, ssl.SSLError, http.client.HTTPException):
                self._check_cancelled(uncertain=True)
                raise _ChatConnectionError("Connection interrupted while awaiting chat response", uncertain=True) from None

            try:
                if raw_response is not None:
                    if len(raw_response) > _MAX_RESPONSE_BYTES:
                        raise ChatError("Chat response exceeded maximum allowed size", uncertain=False)
                    envelope = json.loads(raw_response.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise ChatError("Chat server response was not valid UTF-8 JSON", uncertain=False) from None
        finally:
            try:
                self._close_connection(conn)
            finally:
                if attempted and self._on_usage is not None:
                    usage = envelope.get("usage") if isinstance(envelope, dict) else None

                    def count(key: str) -> int | None:
                        n = usage.get(key) if isinstance(usage, dict) else None
                        return n if type(n) is int and 0 <= n < 2**53 else None

                    self._on_usage(kind, count("prompt_tokens"), count("completion_tokens"))
        self._check_cancelled(uncertain=True)

        if not isinstance(envelope, dict):
            raise ChatError("Chat server response must be a JSON object", uncertain=False)

        choices = envelope.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ChatError("Chat server response missing choices", uncertain=False)
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise ChatError("Chat server response missing message", uncertain=False)
        if message.get("refusal"):
            raise ChatError("Chat server refused structured response", uncertain=False)
        finish = choices[0].get('finish_reason')
        if finish == 'length':
            raise ChatError('Chat response reached output token limit')
        if finish not in (None, 'stop'):
            raise ChatError('Chat stream did not finish normally')
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ChatError("Chat server response missing message content", uncertain=False)

        content_text = _strip_markdown_fence(content) if prompt_schema else content.strip()
        try:
            parsed = json.loads(content_text)
        except ValueError:
            raise ChatError("Chat response content was not valid JSON", uncertain=False) from None

        if not isinstance(parsed, dict):
            raise ChatError("Chat response JSON must be an object", uncertain=False)
        if schema is not None:
            mismatch = _schema_mismatch(parsed, schema)
            if mismatch is not None:
                raise ChatSchemaError(mismatch)
        return parsed

    def probe(self) -> None:
        result = complete_with_schema_retries(
            self,
            instruction="Respond with a JSON object setting ok to true.",
            payload={"probe": "connectivity"},
            schema=_PROBE_SCHEMA,
            kind="probe",
        )
        if result.get("ok") is not True:
            raise ChatError("Probe response did not confirm structured output", uncertain=False)


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


_ADVAPI32_CACHE: Any = None


def _get_advapi32() -> Any:
    global _ADVAPI32_CACHE
    if _ADVAPI32_CACHE is not None:
        return _ADVAPI32_CACHE
    if sys.platform != "win32":
        raise ChatError("Windows Credential Manager is only available on Windows", uncertain=False)
    dll = ctypes.WinDLL("advapi32", use_last_error=True)
    dll.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
    ]
    dll.CredReadW.restype = wintypes.BOOL
    dll.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
    dll.CredWriteW.restype = wintypes.BOOL
    dll.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    dll.CredDeleteW.restype = wintypes.BOOL
    dll.CredFree.argtypes = [ctypes.c_void_p]
    dll.CredFree.restype = None
    _ADVAPI32_CACHE = dll
    return dll


def _validate_account(account: str) -> str:
    if not isinstance(account, str) or not account.strip() or "\x00" in account:
        raise ValueError("account must be a non-empty string without NUL")
    return account.strip()


def _target_name(account: str) -> str:
    return f"{_TARGET_PREFIX}{_validate_account(account)}"


def get_secret(account: str) -> str:
    target = _target_name(account)
    advapi32 = _get_advapi32()
    pcred = ctypes.POINTER(_CREDENTIALW)()
    if not advapi32.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
        err = ctypes.get_last_error()
        if err == _ERROR_NOT_FOUND:
            return ""
        raise ChatError(f"Failed to read Windows credential (error {err})", uncertain=False)
    try:
        cred = pcred.contents
        size = cred.CredentialBlobSize
        if size == 0 or not cred.CredentialBlob:
            return ""
        raw_bytes = ctypes.string_at(cred.CredentialBlob, size)
        try:
            return raw_bytes.decode("utf-16-le")
        except UnicodeDecodeError:
            raise ChatError("Stored Windows credential has invalid encoding", uncertain=False) from None
    finally:
        advapi32.CredFree(pcred)


def set_secret(account: str, key: str) -> None:
    cleaned_account = _validate_account(account)
    target = f"{_TARGET_PREFIX}{cleaned_account}"
    if not isinstance(key, str) or "\x00" in key:
        raise ValueError("key must be a string without NUL")

    advapi32 = _get_advapi32()
    if key == "":
        if not advapi32.CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
            err = ctypes.get_last_error()
            if err != _ERROR_NOT_FOUND:
                raise ChatError(f"Failed to delete Windows credential (error {err})", uncertain=False)
        return

    raw_bytes = key.encode("utf-16-le")
    if len(raw_bytes) > _CRED_MAX_BLOB_BYTES:
        raise ValueError("key exceeds Windows Credential Manager maximum size")

    buf = (ctypes.c_ubyte * len(raw_bytes)).from_buffer_copy(raw_bytes)
    cred = _CREDENTIALW(
        Flags=0,
        Type=_CRED_TYPE_GENERIC,
        TargetName=target,
        Comment=None,
        LastWritten=wintypes.FILETIME(),
        CredentialBlobSize=len(raw_bytes),
        CredentialBlob=buf,
        Persist=_CRED_PERSIST_LOCAL_MACHINE,
        AttributeCount=0,
        Attributes=None,
        TargetAlias=None,
        UserName=cleaned_account,
    )
    if not advapi32.CredWriteW(ctypes.byref(cred), 0):
        err = ctypes.get_last_error()
        raise ChatError(f"Failed to write Windows credential (error {err})", uncertain=False)
