import json
from datetime import datetime, timedelta
from time import monotonic

import pytest

from story_audiobook.backend import Runner, UncertainError
from story_audiobook.chat_client import ChatConfig, ChatError, ChatSchemaError
from story_audiobook.diagnostics import record_failure
from story_audiobook.importers import DraftChapter
from story_audiobook.store import Project


class Endpoint:
    config = ChatConfig('http://127.0.0.1:8765/private-url-path', 'test-model')

    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def complete(self, instruction, payload, schema, *, kind):
        self.calls.append((kind, payload))
        return self.reply(payload, kind)


def _import(project, text):
    source = project.root.parent / 'source.txt'
    source.write_text(text, encoding='utf-8')
    project.import_book(source, [DraftChapter('Private chapter title', text)])
    project.allow_endpoint(Endpoint.config.base_url)


def _records(root):
    return [json.loads(line) for line in (root / 'chat-errors.jsonl').read_text(encoding='utf-8').splitlines()]


def _script(payload):
    return {
        'pov_type': 'third_person', 'pov_character_id': None,
        'segments': [{
            'first': 1, 'last': len(payload['sentences']), 'type': 'narration',
            'speaker_id': 'SYS_NARRATOR', 'emotion': 'neutral', 'text_vi': 'Bản dịch riêng tư.',
            'pov_type': 'third_person', 'pov_character_id': None,
            'addressee_kind': 'unknown', 'addressee_id': None,
        }],
        'temp_entities': [], 'facts': [], 'aliases': [], 'pauses': [],
    }


@pytest.mark.parametrize('fault', ['coverage', 'translation'])
def test_invalid_script_logs_unit_and_safe_location(tmp_path, fault):
    secret = 'Private book contents.'
    text = 'Preface. ' + secret

    def reply(payload, kind):
        assert kind == 'script'
        result = _script(payload)
        if fault == 'coverage':
            result['segments'][0]['first'] = 2
        else:
            result['segments'][0]['text_vi'] = ' '
        return result

    endpoint = Endpoint(reply)
    with Project(tmp_path / 'book', create=True) as project:
        _import(project, text)
        with pytest.raises((ChatError, ValueError)) as failure:
            Runner(project).run('analyze', '', 1, chat=endpoint)
        record_failure(project.root, failure.value, stage='prepare')
        records = [row for row in _records(project.root) if row['stage'] == 'script']
        assert [r['attempt'] for r in records] == [1, 2, 3, 4]
        assert all(row['reason'] == 'Invalid script output' for row in records)
        assert [kind for kind, _ in endpoint.calls] == ['script'] * 4
        row = records[-1]
        assert (row['stage'], row['chapter'], row['unit'], row['offset']) == ('script', 1, 0, 0)
        assert row['elapsed_ms'] >= 0
        assert datetime.fromisoformat(row['time_utc']).utcoffset() == timedelta(0)
        assert any(frame['file'] == 'script_pipeline.py' and frame['line'] > 0 for frame in row['traceback'])
        assert all(set(frame) == {'file', 'line', 'function'} for frame in row['traceback'])
        assert row['host'] == '127.0.0.1:8765' and row['model'] == 'test-model' and row['mode'] == 'prompt'
        assert all(value not in str(records) for value in (secret, 'private-url-path', 'Private chapter title'))


def test_invalid_segment_type_attempts_each_log_once(tmp_path):
    text = 'Private book contents.'

    def reply(payload, kind):
        assert kind == 'script'
        result = _script(payload)
        result['segments'][0]['type'] = 'Private character'
        return result

    endpoint = Endpoint(reply)
    with Project(tmp_path / 'book', create=True) as project:
        _import(project, text)
        with pytest.raises((ChatError, ValueError)) as failure:
            Runner(project).run('analyze', '', 1, chat=endpoint)
        record_failure(project.root, failure.value, stage='prepare')
        rows = [row for row in _records(project.root) if row['stage'] == 'script']
        assert [row['attempt'] for row in rows] == [1, 2, 3, 4]
        assert all(row['stage'] == 'script' for row in rows)
        assert 'Private character' not in str(rows) and text not in str(rows)


def test_reconcile_request_preserves_uncertain_receipt_and_hides_unknown_chat_message(tmp_path):
    text = 'Wait. Fine.'
    secret = 'Private response text and api-key-value'

    def disconnect(payload, kind):
        if kind == 'script':
            return _script(payload)
        assert kind == 'reconcile'
        raise ChatError(secret, uncertain=True)

    endpoint = Endpoint(disconnect)
    with Project(tmp_path / 'book', create=True) as project:
        _import(project, text)
        runner = Runner(project)
        with pytest.raises(UncertainError) as failure:
            runner.run('analyze', '', 1, chat=endpoint)
        record_failure(project.root, failure.value, stage='prepare')
        with pytest.raises(UncertainError):
            runner.run('analyze', '', 1, chat=endpoint)
        assert [kind for kind, _ in endpoint.calls] == ['script', 'reconcile']
        row, = [row for row in _records(project.root) if row['stage'] == 'reconcile']
        assert (row['stage'], row['chapter'], row['unit'], row['offset']) == ('reconcile', 1, 0, 0)
        assert row['uncertain'] is True and row['reason'] == 'Chat request failed'
        assert secret not in str(row) and text not in str(row)
        assert project.status(1, 'reconcile', 'vi') == 'uncertain'
        assert project.status(1, 'translate', 'vi') != 'done'
        resumed = Endpoint(lambda payload, kind: {'mappings': []} if kind == 'reconcile' else _script(payload))
        runner.run('analyze', '', 1, chat=resumed, retry_uncertain=True)
        assert [kind for kind, _ in resumed.calls] == ['reconcile']
        assert project.status(1, 'reconcile', 'vi') == 'done'
        assert project.status(1, 'translate', 'vi') == 'done'


def test_log_io_failure_does_not_mask_original_worker_error(tmp_path):
    (tmp_path / 'chat-errors.jsonl').mkdir()
    original = ValueError('private input')
    with pytest.raises(ValueError) as failure:
        try:
            raise original
        except Exception as exc:
            assert record_failure(tmp_path, exc, stage='render', started=monotonic()) is None
            raise
    assert failure.value is original


def test_worker_log_omits_messages_and_credential_bearing_model_values(tmp_path):
    config = ChatConfig('https://example.test/private-endpoint', 'https://user:private-password@other.test/model')
    original = RuntimeError('private exception text')
    try:
        raise original
    except RuntimeError as exc:
        assert record_failure(tmp_path, exc, stage='render', chat=config) is not None
    row, = _records(tmp_path)
    assert row['failure_type'] == 'RuntimeError' and row['reason'] == 'Operation failed'
    assert row['host'] == 'example.test' and 'model' not in row
    assert not any(secret in str(row) for secret in ('private-endpoint', 'private-password', 'private exception text'))


def test_schema_mismatch_exhaustion_logs_safe_detail_and_attempts(tmp_path):
    secret = 'Private book contents.'
    text = 'Preface. ' + secret
    detail = 'at $.segments[0].type: value not in allowed enum (narration, inner_thought, dialogue)'
    endpoint = Endpoint(lambda _, kind: (_ for _ in ()).throw(ChatSchemaError(detail)))
    with Project(tmp_path / 'book', create=True) as project:
        _import(project, text)
        with pytest.raises(ChatError) as failure:
            Runner(project).run('analyze', '', 1, chat=endpoint)
        assert failure.value.schema_detail == detail
        rows = [row for row in _records(project.root) if row['stage'] == 'script']
        assert [row['attempt'] for row in rows] == [1, 2, 3, 4]
        assert [row['reason'] for row in rows] == [
            'Chat response JSON did not match schema',
            'Chat response JSON did not match schema',
            'Chat response JSON did not match schema',
            'Schema retries exhausted',
        ]
        assert all(row['detail'] == detail and row['uncertain'] is False for row in rows)
        assert secret not in str(rows)


def test_schema_mismatch_followed_by_uncertain_error_stops_without_replay(tmp_path):
    text = 'Private book contents.'
    calls = 0

    def reply(_, kind):
        nonlocal calls
        assert kind == 'script'
        calls += 1
        if calls == 1:
            raise ChatSchemaError('at $: missing required keys: segments')
        raise ChatError('Secret gateway failure', uncertain=True)

    with Project(tmp_path / 'book', create=True) as project:
        _import(project, text)
        runner = Runner(project)
        with pytest.raises(UncertainError):
            runner.run('analyze', '', 1, chat=Endpoint(reply))
        assert calls == 2
        with pytest.raises(UncertainError):
            runner.run('analyze', '', 1, chat=Endpoint(reply))
        assert calls == 2
        rows = [row for row in _records(project.root) if row['stage'] == 'script']
        assert [row['attempt'] for row in rows] == [1, 2]
        assert [row['uncertain'] for row in rows] == [False, True]
        assert rows[0]['detail'] == 'at $: missing required keys: segments'
        assert 'Secret gateway failure' not in str(rows) and text not in str(rows)
