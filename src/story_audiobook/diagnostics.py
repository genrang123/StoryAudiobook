"""Write project-local failure metadata without formatting exceptions or their tracebacks."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from .chat_client import VALID_MODES, ChatConfig, ChatError, ChatSchemaError

_LOG_NAME = 'chat-errors.jsonl'
_PACKAGE_DIR = Path(__file__).parent.name
_LOCK = Lock()
_SCHEMA_DETAIL_RE = re.compile(r'at \$[A-Za-z0-9_.*\[\]-]{0,120}: [A-Za-z0-9_.,: ()\[\]-]{1,220}')
_VALIDATION_MESSAGES = frozenset({
    'Trích dẫn không khớp khoảng ký tự trong nguyên văn.', 'Trích dẫn không phủ nguyên văn đúng thứ tự.',
    'Phân tích không phủ toàn bộ đoạn nguồn.', 'Nhận định không có nội dung hoặc nhãn hợp lệ.',
    'Biệt danh không có bằng chứng nguyên văn.', 'Biệt danh đang trỏ đến nhiều nhân vật.',
    'Vai không hợp lệ: chỉ lời nhân vật mới được ghi tên người nói.', 'Máy chủ bỏ trống bản dịch của đoạn.',
})
_CHAT_REASONS = frozenset({
    'Chat request cancelled', 'Endpoint host is missing', 'Localhost did not resolve exclusively to loopback',
    'Failed to connect to chat server', 'Chat server gateway timed out (HTTP 504)',
    'Chat request timed out after sending', 'Connection interrupted while awaiting chat response', 'Disconnected',
    'Chat response exceeded maximum allowed size', 'Chat server response was not valid UTF-8 JSON',
    'Chat server response must be a JSON object', 'Chat server response missing choices',
    'Chat server response missing message', 'Chat server refused structured response',
    'Chat server response missing message content', 'Chat response content was not valid JSON',
    'Chat response JSON must be an object', 'Chat response JSON did not match schema',
    'Probe response did not confirm structured output',
    'Chat stream ended before completion', 'Chat stream returned an error',
    'Chat stream did not finish normally', 'Invalid chat stream event',
    'Chat response reached output token limit',
})


def _chat_reason(exc: ChatError) -> str:
    if len(exc.args) == 1 and type(exc.args[0]) is str:
        message = exc.args[0]
        if message in _CHAT_REASONS or re.fullmatch(
                r'Chat server returned HTTP [1-9][0-9]{2}|Redirects are not allowed \(HTTP 3[0-9]{2}\)', message):
            return message
    return 'Chat request failed'


def _chat_metadata(config: ChatConfig) -> dict[str, str]:
    fields = {}
    try:
        url = urlsplit(config.base_url)
        host, port = url.hostname, url.port
        if host and re.fullmatch(r'[a-z0-9.:_-]+', host):
            if ':' in host:
                host = f'[{host}]'
            fields['host'] = host if port is None else f'{host}:{port}'
    except ValueError:
        pass
    if config.mode in VALID_MODES:
        fields['mode'] = config.mode
    if len(config.model) <= 128 and re.fullmatch(r'[A-Za-z0-9_.+-]+(?:[/:@][A-Za-z0-9_.+-]+)*', config.model):
        fields['model'] = config.model
    return fields


def record_failure(root: Path, exc: Exception, *, stage: str, chapter: int | None = None,
                   unit: int | None = None, offset: int | None = None, started: float | None = None,
                   text_chars: int | None = None, chat: ChatConfig | None = None,
                   reason: str | None = None, attempt: int | None = None,
                   response: tuple[bytes, bool] | None = None) -> Path | None:
    """Best-effort append. Pass only application-defined stage and reason labels, never exception text."""
    try:
        log_path = root.resolve() / _LOG_NAME
        with _LOCK:
            seen: set[int] = set()
            cause: BaseException | None = exc
            while cause is not None and id(cause) not in seen:
                if getattr(cause, '_story_audiobook_failure_log', None) == log_path:
                    return log_path
                seen.add(id(cause))
                cause = cause.__cause__

            if log_path.is_symlink() or log_path.resolve() != log_path:
                return None
            frames = []
            trace = exc.__traceback__
            while trace is not None:
                code = trace.tb_frame.f_code
                source = Path(code.co_filename)
                module = trace.tb_frame.f_globals.get('__name__')
                if (trace.tb_frame.f_globals.get('__package__') == __package__
                        and isinstance(module, str) and source.parent.name == _PACKAGE_DIR
                        and source.stem == module.rsplit('.', 1)[-1]):
                    frames.append({'file': source.name, 'line': trace.tb_lineno, 'function': code.co_name})
                trace = trace.tb_next
            row = {
                'time_utc': datetime.now(UTC).isoformat(timespec='milliseconds'),
                'stage': stage, 'task': stage, 'chapter': chapter, 'unit': unit,
                'failure_type': type(exc).__name__, 'traceback': frames,
                'reason': reason or (_chat_reason(exc) if isinstance(exc, ChatError) else 'Operation failed'),
            }
            if (isinstance(exc, ValueError) and len(exc.args) == 1 and type(exc.args[0]) is str
                    and (exc.args[0] in _VALIDATION_MESSAGES or re.fullmatch(
                        r'Phân tích thiếu câu [0-9]+ đến [0-9]+\.|Dải câu không hợp lệ; cần bắt đầu ở câu [0-9]+ và không vượt quá câu [0-9]+\.',
                        exc.args[0]))):
                row['detail'] = exc.args[0]
            if isinstance(exc, ChatError):
                row['uncertain'] = exc.uncertain
                if (isinstance(exc, ChatSchemaError) and type(exc.schema_detail) is str
                        and _SCHEMA_DETAIL_RE.fullmatch(exc.schema_detail)):
                    row['detail'] = exc.schema_detail
            row.update({key: value for key, value in (
                ('offset', offset), ('text_chars', text_chars), ('attempt', attempt),
                ('elapsed_ms', round((monotonic() - started) * 1000) if started is not None else None),
            ) if value is not None})
            if chat is not None:
                row.update(_chat_metadata(chat))
            response = response or getattr(exc, '_unit_response', None)
            if response is not None and unit is not None and chapter is not None:
                directory = log_path.parent / 'error-responses'
                try:
                    directory.mkdir(mode=0o700, exist_ok=True)
                    if directory.resolve() != directory or directory.is_symlink():
                        raise OSError('Unsafe capture directory')
                    path = directory / f'ch{chapter}-unit{unit}-{uuid4().hex}.txt'
                    with path.open('xb') as body:
                        body.write(response[0])
                    row['response_file'] = path.relative_to(log_path.parent).as_posix()
                    row['response_truncated'] = response[1]
                except OSError:
                    row['response_save_failed'] = True
            with log_path.open('a', encoding='utf-8') as log:
                log.write(json.dumps(row, ensure_ascii=False) + '\n')
            setattr(exc, '_story_audiobook_failure_log', log_path)
            return log_path
    except Exception:  # noqa: BLE001 - diagnostics must not replace the original failure
        return None
