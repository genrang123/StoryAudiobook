import json
from datetime import datetime, timedelta
from time import monotonic

import pytest

from story_audiobook.pipeline.backend import Runner, UncertainError
from story_audiobook.chat.chat_client import ChatConfig, ChatError, ChatSchemaError, RequestCapture
from story_audiobook.chat.diagnostics import record_failure
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import Project


def test_transport_metadata_filters_untrusted_strings_and_invalid_numbers(tmp_path):
    capture = RequestCapture(transport={
        'phase': 'receive', 'http_status': 200, 'events': True, 'received_bytes': -1,
        'last_read_ms': float('nan'), 'last_event_ms': float('inf'),
        'server_response_id': 'private source with spaces', 'x-request-id': 'https://private/path',
        'x-correlation-id': 'x' * 129, 'cf-ray': 'abc-XYZ',
        'Authorization': 'private-key', 'started_utc': 'private-date',
    }, transport_error={
        'type': 'ConnectionResetError', 'errno': 10054, 'message': 'private exception text',
        'partial': b'private source', 'verify_code': True, 'reason': 'private exception text',
    })
    path = record_failure(tmp_path, ChatError('Connection interrupted while awaiting chat response', uncertain=True),
                          stage='script_translation', response=capture)
    row = json.loads(path.read_text(encoding='utf-8'))
    assert row['transport'] == {'phase': 'receive', 'http_status': 200, 'cf-ray': 'abc-XYZ',
                                'error': {'type': 'ConnectionResetError', 'errno': 10054}}
    assert 'private' not in path.read_text(encoding='utf-8')


class Endpoint:
    config = ChatConfig('http://127.0.0.1:8765/private-url-path', 'test-model')

    def __init__(self, reply, *, translate=None):
        self.reply = reply
        self.calls = []
        self.translate = translate

    def complete(self, instruction, payload, schema, *, kind):
        self.calls.append((kind, payload))
        if kind == 'script_translation':
            assert all('text_vi' not in row for row in payload['segments'])
            if self.translate:
                return self.translate(payload)
            return {'translations': [{'id': row['id'], 'text_vi': 'Bản dịch riêng tư.'}
                                     for row in payload['segments']]}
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
            'speaker_id': 'SYS_NARRATOR', 'emotion': 'neutral',
            'pov_type': 'third_person', 'pov_character_id': None,
            'addressee_kind': 'unknown', 'addressee_id': None,
        }],
        'temp_entities': [], 'facts': [], 'aliases': [], 'pauses': [],
    }


@pytest.mark.parametrize(('fault', 'detail'), [
    ('coverage', 'Phân đoạn phải phủ mọi câu nguồn đúng một lần, theo thứ tự.'),
    ('temp_identity', 'TEMP phải có ID duy nhất, mô tả và bằng chứng nguồn nhất quán.'),
    ('pov', 'Loại POV và ID người kể không hợp lệ hoặc không khớp POV đã xác nhận.'),
    ('addressee', 'Loại người nghe và ID người nghe phải khớp nhau.'),
])
def test_invalid_script_logs_unit_and_safe_location(tmp_path, fault, detail):
    secret = 'Private book contents.'
    text = 'Preface. ' + secret

    def reply(payload, kind):
        assert kind == 'script'
        if 'allowed_fields' in payload:
            assert set(payload['allowed_fields']) == ({'/segments/0/speaker_id'} if fault == 'temp_identity'
                else {'/segments/0/addressee_kind', '/segments/0/addressee_id'})
            return {'patches': []}
        result = _script(payload)
        if fault == 'coverage':
            result['segments'][0]['first'] = 2
        elif fault == 'temp_identity':
            result['segments'][0]['speaker_id'] = 'TEMP_PRIVATE_CHARACTER'
        elif fault == 'pov':
            result['pov_character_id'] = 'TEMP_PRIVATE_CHARACTER'
            result['temp_entities'] = [{'temp_id': 'TEMP_PRIVATE_CHARACTER', 'description': 'Private',
                                       'sample_context': secret, 'gender': 'unknown', 'canonical_name': ''}]
        else:
            result['segments'][0]['addressee_kind'] = 'character'
        return result

    endpoint = Endpoint(reply)
    with Project(tmp_path / 'book', create=True) as project:
        _import(project, text)
        with pytest.raises((ChatError, ValueError)) as failure:
            Runner(project).run('analyze', '', 1, chat=endpoint)
        record_failure(project.root, failure.value, stage='prepare')
        records = [row for row in _records(project.root) if row['stage'] == 'script']
        expected = [1, 2, 3, 4] if fault in {'temp_identity', 'addressee'} else [1]
        assert [r['attempt'] for r in records] == expected
        assert all(row['reason'] == 'Invalid script output' for row in records)
        assert all(row['validation_code'] == fault and row['detail'] == detail for row in records)
        assert [kind for kind, _ in endpoint.calls] == ['script'] * len(expected)
        row = records[-1]
        assert (row['stage'], row['chapter'], row['unit'], row['offset']) == ('script', 1, 0, 0)
        assert row['elapsed_ms'] >= 0
        assert datetime.fromisoformat(row['time_utc']).utcoffset() == timedelta(0)
        assert any(frame['file'] == 'script_pipeline.py' and frame['line'] > 0 for frame in row['traceback'])
        assert all(set(frame) == {'file', 'line', 'function'} for frame in row['traceback'])
        assert row['host'] == '127.0.0.1:8765' and row['model'] == 'test-model' and row['mode'] == 'prompt'
        assert row['reasoning_effort'] == 'medium'
        assert all(value not in str(records) for value in (
            secret, 'private-url-path', 'Private chapter title', 'TEMP_PRIVATE_CHARACTER',
        ))


def test_invalid_segment_type_attempts_each_log_once(tmp_path):
    text = 'Private book contents.'

    def reply(payload, kind):
        assert kind == 'script'
        if 'allowed_fields' in payload:
            assert payload['allowed_fields'] == {'/segments/0/type': 'Private character'}
            return {'patches': []}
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
        assert all('validation_code' not in row for row in rows)
        assert all(row['detail'] == (
            'at $.segments[0].type: value not in allowed enum (narration, inner_thought, dialogue)'
        ) for row in rows)
        assert 'Private character' not in str(rows) and text not in str(rows)


def test_reconcile_request_preserves_uncertain_receipt_and_hides_unknown_chat_message(tmp_path):
    text = 'An unknown voice called. Fine.'
    secret = 'Private response text and api-key-value'

    def disconnect(payload, kind):
        if kind == 'script':
            result = _script(payload)
            result['segments'][0].update(type='dialogue', speaker_id='TEMP_VOICE')
            result['temp_entities'] = [{'temp_id': 'TEMP_VOICE', 'description': 'unknown voice',
                'sample_context': text, 'gender': 'unknown', 'canonical_name': ''}]
            return result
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
        resumed = Endpoint(lambda payload, kind: {'mappings': [{
            'temp_id': 'TEMP_VOICE', 'action': 'fallback', 'speaker_id': 'SYS_EXTRA_MALE',
            'canonical_name': None, 'gender': 'unknown', 'aliases': [], 'evidence': [],
        }]} if kind == 'reconcile' else _script(payload))
        runner.run('analyze', '', 1, chat=resumed, retry_uncertain=True)
        assert [kind for kind, _ in resumed.calls] == ['reconcile']
        assert project.status(1, 'reconcile', 'vi') == 'done'
        runner.run('translate', 'vi', 1, chat=resumed)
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
    def reply(payload, kind):
        if 'allowed_fields' in payload:
            assert '/segments/0/type' in payload['allowed_fields']
            return {'patches': []}
        result = _script(payload)
        result['segments'][0]['type'] = 'Private character'
        return result
    endpoint = Endpoint(reply)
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
        assert all('validation_code' not in row for row in rows)


def test_schema_mismatch_followed_by_uncertain_error_stops_without_replay(tmp_path):
    text = 'Private book contents.'
    calls = 0

    def reply(payload, kind):
        nonlocal calls
        assert kind == 'script'
        calls += 1
        if calls == 1:
            result = _script(payload)
            del result['segments'][0]['emotion']
            result['segments'][0]['type'] = 'Private character'
            return result
        assert '/segments/0/type' in payload['allowed_fields']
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
        assert rows[0]['detail'] == 'at $.segments[0].type: value not in allowed enum (narration, inner_thought, dialogue)'
        assert 'Secret gateway failure' not in str(rows) and text not in str(rows)


@pytest.mark.parametrize(('code', 'detail'), [
    ('coverage', 'Phân đoạn phải phủ mọi câu nguồn đúng một lần, theo thứ tự.'),
    ('protected_boundary', 'Phân đoạn không được đi qua ranh giới dữ liệu đã sửa tay.'),
    ('translation', 'Bản dịch, ID người nói và cảm xúc không được để trống.'),
    ('temp_identity', 'TEMP phải có ID duy nhất, mô tả và bằng chứng nguồn nhất quán.'),
    ('evidence', 'Bằng chứng phải khớp nguyên văn và vị trí câu nguồn.'),
    ('alias', 'Bí danh phải có bằng chứng nguyên văn và trỏ tới một nhân vật hợp lệ.'),
    ('pov', 'Loại POV và ID người kể không hợp lệ hoặc không khớp POV đã xác nhận.'),
    ('addressee', 'Loại người nghe và ID người nghe phải khớp nhau.'),
    ('identity', 'ID nhân vật hoặc vai hệ thống không hợp lệ.'),
    ('identity_map', 'Bảng mã ID nhân vật phải hợp lệ, duy nhất và không xung đột danh tính.'),
    ('persistence', 'Kịch bản lưu phải khớp các phân đoạn nguồn.'),
])
def test_validation_code_records_static_detail_without_exception_text(tmp_path, code, detail):
    secrets = ('Private source contents', 'Private character identity', 'Private prompt', 'api-key-value')
    original = ValueError(' '.join(secrets))
    response = ('Raw response: ' + ' '.join(secrets)).encode('utf-8')
    log = record_failure(tmp_path, original, stage='script', chapter=1, unit=2,
                         reason='Invalid script output', validation_code=code,
                         response=RequestCapture(body=response, truncated=True))
    assert log is not None
    row, = _records(tmp_path)
    assert row['reason'] == 'Invalid script output'
    assert row['validation_code'] == code and row['detail'] == detail
    assert not any(secret in str(row) for secret in secrets)
    assert (tmp_path / row['response_file']).read_bytes() == response
    assert row['response_truncated'] is True
    wrapper = RuntimeError('Private wrapper message')
    wrapper.__cause__ = original
    assert record_failure(tmp_path, wrapper, stage='prepare') == log
    assert _records(tmp_path) == [row]


@pytest.mark.parametrize('code', [
    None, 'unknown', 'coverage: Private source contents', 'temp_identity:TEMP_PRIVATE_CHARACTER',
    'pov\nPrivate prompt', 'addressee:api-key-value', ['coverage'],
])
def test_unknown_validation_code_is_ignored_without_losing_failure_record(tmp_path, code):
    original = ValueError('Private source contents Private character identity Private prompt api-key-value')
    assert record_failure(tmp_path, original, stage='script', validation_code=code) is not None
    row, = _records(tmp_path)
    assert row['reason'] == 'Operation failed'
    assert 'validation_code' not in row and 'detail' not in row
    assert not any(secret in str(row) for secret in (
        'unknown', 'Private source contents', 'TEMP_PRIVATE_CHARACTER', 'Private character identity',
        'Private prompt', 'api-key-value',
    ))


def test_schema_detail_with_private_content_is_omitted(tmp_path):
    original = ChatSchemaError('at $.segments[0].type: invalid value "Private source contents api-key-value"')
    assert record_failure(tmp_path, original, stage='script') is not None
    row, = _records(tmp_path)
    assert row['reason'] == 'Chat response JSON did not match schema'
    assert row['uncertain'] is False
    assert 'validation_code' not in row and 'detail' not in row
    assert 'Private source contents' not in str(row) and 'api-key-value' not in str(row)


@pytest.mark.parametrize('request_id', ['a' * 32, None, 'private-source-and-api-key'])
def test_bookwide_voice_response_is_saved_without_leaking_invalid_request_id(tmp_path, request_id):
    response = RequestCapture(request_id=request_id, unit=0, body=b'Private voice response')
    log = record_failure(tmp_path, ValueError('Private voice response'), stage='voice',
                         reason='Invalid voice proposal', response=response, attempt=1)
    assert log is not None
    row, = _records(tmp_path)
    assert row['chapter'] is None and row['unit'] == 0
    assert (tmp_path / row['response_file']).read_bytes() == b'Private voice response'
    if request_id == 'a' * 32:
        assert row['request_id'] == request_id
    else:
        assert 'request_id' not in row
    assert 'Private voice response' not in str(row)
    assert 'private-source-and-api-key' not in str(row)


def test_invalid_translation_logs_separate_stage_without_leaking_paid_text(tmp_path):
    secret = 'Private source contents.'
    def translate(payload):
        assert all('text_vi' not in row for row in payload['segments'])
        return {'translations': [{'id': 1, 'text_vi': ' '}]}
    endpoint = Endpoint(lambda payload, kind: _script(payload), translate=translate)
    with Project(tmp_path / 'book', create=True) as project:
        _import(project, secret)
        Runner(project).run('analyze', '', 1, chat=endpoint)
        with pytest.raises((ChatError, ValueError)) as failure:
            Runner(project).run('translate', 'vi', 1, chat=endpoint)
        record_failure(project.root, failure.value, stage='prepare')
        rows = [row for row in _records(project.root) if row['stage'] == 'script_translation']
        assert len(rows) == 1
        assert rows[0]['validation_code'] == 'translation'
        assert (rows[0]['chapter'], rows[0]['unit'], rows[0]['offset']) == (1, 0, 0)
        assert secret not in str(rows) and 'private-url-path' not in str(rows)
        assert [kind for kind, _ in endpoint.calls] == ['script', 'script_translation']
        assert project.status(1, 'translate', 'vi') != 'done'


@pytest.mark.parametrize('raw', [b'', b'data: reasoning prefix cut mid-event'])
def test_complete_output_retained_separately_from_truncated_transport(tmp_path, raw):
    content = json.dumps({'segments': [{'speaker_id': 'private-character', 'text_vi': 'Bản dịch.\n' * 400}]}, ensure_ascii=False)
    capture = RequestCapture(body=raw, truncated=bool(raw), content=content)
    assert record_failure(tmp_path, ValueError('private failure'), stage='script', response=capture)
    row, = _records(tmp_path)
    assert (tmp_path / row['response_content_file']).read_text(encoding='utf-8') == content
    if raw:
        assert (tmp_path / row['response_file']).read_bytes() == raw
        assert row['response_truncated'] is True
    assert 'private-character' not in str(row) and 'Bản dịch' not in str(row)


@pytest.mark.parametrize('path,accepted', [
    ('/temp_entities/2/sample_context', True), ('/facts/10/sentence', True),
    ('/new_or_updated_characters/9/evidence/1/quote', True),
    ('/chapter_povs/0/pov_character_id', True), ('/chapter_povs/12/evidence/1/quote', True),
    ('/chapter_povs/private-name/pov_character_id', False),
    ('/segments/0/private-source', False), ('/private-character/0/quote', False),
    ('/facts/0/quote\napi-key-value', False), (['/facts/0/quote'], False),
])
def test_only_known_schema_paths_are_logged(tmp_path, path, accepted):
    error = ValueError('Private source')
    error.path = path
    assert record_failure(tmp_path, error, stage='script', validation_code='evidence')
    row, = _records(tmp_path)
    assert row.get('validation_path') == (path if accepted else None)
    assert 'private-character' not in str(row) and 'api-key-value' not in str(row)


def test_retained_output_uses_redacted_capture_without_changing_recovery_candidate(tmp_path):
    capture = RequestCapture(content='{"text":"secret-token"}',
                             diagnostic_content='{"text":"[REDACTED]"}')
    assert record_failure(tmp_path, ValueError('Invalid output'), stage='script', response=capture)
    row, = _records(tmp_path)
    assert (tmp_path / row['response_content_file']).read_text(encoding='utf-8') == '{"text":"[REDACTED]"}'
    assert capture.content == '{"text":"secret-token"}'
