from __future__ import annotations

import http.server
import json
import sys
import threading
from contextlib import contextmanager

from pathlib import Path

import pytest

from story_audiobook.backend import Runner, UncertainError
from story_audiobook.chat_client import ChatClient, ChatConfig, ChatError, ChatSchemaError, MAX_SCHEMA_ATTEMPTS
from story_audiobook.importers import DraftChapter
from story_audiobook.local_tts import Voice
from story_audiobook.store import AnalysisSpan, Project
from story_audiobook.voice_selection import (
    design_omni_voices,
    has_uncertain_voice,
    propose_voices,
    representative_dialogue,
    voice_work_state,
)
from story_audiobook.workflow import voice_roles

_CATALOG = [
    Voice('vi_an', 'An (Nữ miền Bắc)', 'vi-VN'),
    Voice('vi_binh', 'Bình (Nam miền Bắc)', 'vi-VN'),
    Voice('vi_chi', 'Chi (Nữ miền Nam)', 'vi-VN'),
    Voice('vi_duc', 'Đức (Nam miền Nam)', 'vi-VN'),
]


class _FakeEndpoint:
    def __init__(self, handler) -> None:
        self.config = ChatConfig('http://127.0.0.1:8765/v1', 'fixture-voice')
        self.calls = 0
        self.payloads: list[dict] = []
        self.instructions: list[str] = []
        self._handler = handler

    def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
        assert kind == 'voice'
        self.calls += 1
        self.instructions.append(instruction)
        self.payloads.append(payload)
        return self._handler(self.calls, instruction, payload, schema)


@contextmanager
def _voice_server(handler):
    requests: list[dict] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:
            pass

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            requests.append(body)
            status, result = handler(len(requests), json.loads(body['messages'][1]['content']))
            encoded = json.dumps(result).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    with http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_address[1]}', requests
        finally:
            server.shutdown()
            thread.join(timeout=2)


def _setup_project(root: Path, *, goal: bool = False) -> Project:
    ch1_text = (
        'Người kể dẫn chuyện dài hơn mười hai ký tự. '
        'A: "Ừ." '
        'A: "Ta không bao giờ tha thứ cho kẻ phản bội đâu!" '
        'A: "Ngươi nghĩ mình đủ tư cách bước vào đại điện sao?" '
        'A: "Hãy nhớ lấy lời thề đêm nay dưới ánh trăng tàn." '
        'A: "Lời cuối cùng ta nói với ngươi là đừng quay lại nữa." '
        'B: "Xin bình tĩnh lại đi."'
    )
    ch2_text = 'C: "Chương bị loại không được gửi mẫu thoại."'
    source = root / 'book.txt'
    source.write_text(f'{ch1_text}\n{ch2_text}', encoding='utf-8')
    project = Project(root / 'project', create=True)
    if goal:
        project.set_setting('goal_mode', '1')
    project.import_book(source, [
        DraftChapter('Chương 1', ch1_text),
        DraftChapter('Chương 2', ch2_text),
    ])
    with project.db:
        # Locate offsets accurately inside ch1_text.
        p0 = 0
        p1 = ch1_text.index('A: "Ừ."')
        p2 = ch1_text.index('A: "Ta không')
        p3 = ch1_text.index('A: "Ngươi nghĩ')
        p4 = ch1_text.index('A: "Hãy nhớ')
        p5 = ch1_text.index('A: "Lời cuối')
        p6 = ch1_text.index('B: "Xin')
        project.apply_analysis(
            1, 0, len(ch1_text),
            [
                AnalysisSpan(p0, p1, 'narrator', ''),
                AnalysisSpan(p1, p2, 'character', 'Anh'),
                AnalysisSpan(p2, p3, 'character', 'Anh'),
                AnalysisSpan(p3, p4, 'character', 'Anh'),
                AnalysisSpan(p4, p5, 'character', 'Anh'),
                AnalysisSpan(p5, p6, 'character', 'Anh'),
                AnalysisSpan(p6, len(ch1_text), 'character', 'Bình'),
            ],
            [], {},
        )
        project.apply_analysis(
            2, 0, len(ch2_text),
            [AnalysisSpan(0, len(ch2_text), 'character', 'Cường')],
            [], {},
        )
        project.db.execute('UPDATE chapters SET included=0 WHERE id=2')
        project.save_generated(1, 'vi', {
            span.id: (
                'Bản dịch người kể dẫn chuyện rất rõ ràng.' if i == 0 else
                'Ừ.' if i == 1 else
                'Ta tuyệt đối không tha thứ cho kẻ phản bội!' if i == 2 else
                'Ngươi nghĩ mình có tư cách bước vào đại điện sao?' if i == 3 else
                'Hãy khắc ghi lời thề đêm nay dưới ánh trăng!' if i == 4 else
                'Lời cuối cùng là ngươi đừng bao giờ quay trở lại!' if i == 5 else
                'Xin hãy giữ bình tĩnh trước đã.'
            )
            for i, span in enumerate(project.spans(1))
        })
    return project


def test_batched_voice_proposal_includes_bounded_translated_samples_and_only_relevant_new_roles(
    tmp_path: Path,
) -> None:
    with _setup_project(tmp_path) as project:
        roles = voice_roles(project)
        assert set(roles) == {'narrator', 'character:1', 'character:2'}

        # Locked narrator and valid unlocked character:2 must stay preserved and out of `missing`.
        project.set_voice('vi', 'narrator', 'vieneu:old-model', 'custom_locked', True)
        project.set_voice('vi', 'character:2', 'vieneu:default', 'vi_binh', False)

        endpoint = _FakeEndpoint(
            lambda _c, _i, payload, _s: {
                'assignments': [{'role': role, 'voice': 'vi_chi'} for role in payload['roles']],
            }
        )
        project.allow_endpoint(endpoint.config.base_url)

        propose_voices(
            project, 'vi', 'vieneu:default', _CATALOG, roles, chat=endpoint,
        )

        assert endpoint.calls == 1
        payload = endpoint.payloads[0]
        assert payload['language'] == 'vi'
        assert payload['roles'] == {'character:1': 'Anh'}
        assert payload['voices'] == {v.id: v.label for v in _CATALOG}
        assert payload['already_used'] == ['vi_binh']

        samples = payload['samples']['character:1']
        # Substantive translated lines preferred (skips 'Ừ.'), capped at 3 spread samples.
        assert len(samples) == 3
        assert 'Ừ.' not in samples
        assert 'Ta tuyệt đối không tha thứ cho kẻ phản bội!' == samples[0]
        assert samples[1] == 'Hãy khắc ghi lời thề đêm nay dưới ánh trăng!'
        assert 'Lời cuối cùng là ngươi đừng bao giờ quay trở lại!' == samples[2]

        assignments = project.voice_assignments('vi', 'vieneu')
        assert assignments['narrator'] == ('vieneu:old-model', 'custom_locked', True)
        assert assignments['character:2'] == ('vieneu:default', 'vi_binh', False)
        assert assignments['character:1'] == ('vieneu:default', 'vi_chi', False)
        assert voice_work_state(project, 'vi') == 'done'
        assert not has_uncertain_voice(project, 'vi')


def test_representative_dialogue_clips_long_lines_and_respects_total_budget(tmp_path: Path) -> None:
    long_line = ('Đây là một câu thoại rất dài để kiểm tra giới hạn ký tự. ' * 8).strip()
    chapters = [DraftChapter(f'Ch {i}', f'Nhân vật {i}: "{long_line}"') for i in range(1, 51)]
    source = tmp_path / 'big.txt'
    source.write_text('\n'.join(ch.text for ch in chapters), encoding='utf-8')
    with Project(tmp_path / 'project', create=True) as project:
        project.import_book(source, chapters)
        with project.db:
            for ch in project.chapters():
                project.apply_analysis(
                    ch.id, 0, len(ch.text),
                    [AnalysisSpan(0, len(ch.text), 'character', f'NV{ch.id}')],
                    [], {},
                )
        roles = [f'character:{i}' for i in range(1, 51)]
        samples = representative_dialogue(project, 'original', roles)
        assert set(samples) == set(roles)
        assert all(len(lines) == 1 for lines in samples.values())
        assert all(len(lines[0]) <= 180 and lines[0].endswith('…') for lines in samples.values())
        assert sum(len(line) for lines in samples.values() for line in lines) <= 6000


def test_local_only_path_preserves_locked_and_valid_bindings_without_consent(tmp_path: Path) -> None:
    with _setup_project(tmp_path) as project:
        roles = voice_roles(project)
        project.set_voice('vi', 'narrator', 'vieneu:default', 'vi_an', True)
        propose_voices(project, 'vi', 'vieneu:default', _CATALOG, roles, chat=None)
        assignments = project.voice_assignments('vi', 'vieneu')
        assert assignments['narrator'] == ('vieneu:default', 'vi_an', True)
        assert assignments['character:1'][1] != 'vi_an'
        assert assignments['character:2'][1] not in {'vi_an', assignments['character:1'][1]}
        assert assignments['character:1'][2] is False
        assert project.setting('quick_voice_approved') == ''


@pytest.mark.parametrize('series', [False, True])
def test_voice_proposal_ignores_other_engine_locks_and_preserves_each_engine(
    tmp_path: Path, series: bool,
) -> None:
    catalog = [
        Voice('omni-narrator', 'Người kể', 'vi'),
        Voice('omni-anh', 'Anh', 'vi'),
        Voice('omni-binh', 'Bình', 'vi'),
    ]
    with _setup_project(tmp_path) as project:
        roles = voice_roles(project)
        if series:
            source = tmp_path / 'volume-two.txt'
            source.write_text('The second volume.', encoding='utf-8')
            project.append_volume(source, [DraftChapter('Tập 2', 'The second volume.')])
        project.set_voice('vi', 'narrator', 'omnivoice:default', 'omni-narrator', True)
        for role, voice in zip(roles, _CATALOG):
            project.set_voice('vi', role, 'vieneu:default', voice.id, True)
        saved_vieneu = project.voice_assignments('vi', 'vieneu')
        endpoint = _FakeEndpoint(lambda *_: {'assignments': [
            {'role': 'character:1', 'voice': 'omni-anh'},
            {'role': 'character:2', 'voice': 'omni-binh'},
        ]})
        project.allow_endpoint(endpoint.config.base_url)

        propose_voices(project, 'vi', 'omnivoice:default', catalog, roles, chat=endpoint)

        assert endpoint.calls == 1
        assert endpoint.payloads[0]['roles'] == {'character:1': 'Anh', 'character:2': 'Bình'}
        assert endpoint.payloads[0]['already_used'] == ['omni-narrator']
        saved_omni = project.voice_assignments('vi', 'omnivoice')
        assert saved_omni == {
            'narrator': ('omnivoice:default', 'omni-narrator', True),
            'character:1': ('omnivoice:default', 'omni-anh', False),
            'character:2': ('omnivoice:default', 'omni-binh', False),
        }
        assert project.voice_assignments('vi', 'vieneu') == saved_vieneu

        propose_voices(project, 'vi', 'vieneu:default', _CATALOG, roles, chat=endpoint)
        assert endpoint.calls == 1
        assert project.voice_assignments('vi', 'vieneu') == saved_vieneu
        assert project.voice_assignments('vi', 'omnivoice') == saved_omni


def test_propose_voices_enforces_host_consent_before_any_receipt_or_call(tmp_path: Path) -> None:
    with _setup_project(tmp_path) as project:
        endpoint = _FakeEndpoint(lambda *_a: {'assignments': []})
        with pytest.raises(ValueError, match='Cần cấp quyền'):
            propose_voices(project, 'vi', 'vieneu:default', _CATALOG, voice_roles(project), chat=endpoint)
        assert endpoint.calls == 0
        assert voice_work_state(project, 'vi') == 'pending'
        assert not has_uncertain_voice(project, 'vi')


@pytest.mark.parametrize('goal', [False, True])
def test_uncertain_voice_call_persists_across_restart_and_blocks_silent_retry(
    tmp_path: Path, goal: bool,
) -> None:
    def fail_uncertain(*_a):
        raise ChatError('Chat request timed out after sending', uncertain=True)

    with _setup_project(tmp_path, goal=goal) as project:
        roles = voice_roles(project)
        endpoint1 = _FakeEndpoint(fail_uncertain)
        project.allow_endpoint(endpoint1.config.base_url)

        with pytest.raises(UncertainError, match='Xác nhận trước khi gửi lại'):
            propose_voices(project, 'vi', 'vieneu:default', _CATALOG, roles, chat=endpoint1)

        assert endpoint1.calls == 1
        assert has_uncertain_voice(project, 'vi')
        assert voice_work_state(project, 'vi') == 'uncertain'
        assert project.voice_assignments('vi', 'vieneu') == {}

    # Reopen project to simulate restart: silent retry must still be blocked.
    with Project(tmp_path / 'project') as reopened:
        assert has_uncertain_voice(reopened, 'vi')
        roles = voice_roles(reopened)
        endpoint2 = _FakeEndpoint(
            lambda _c, _i, payload, _s: {
                'assignments': [{'role': r, 'voice': _CATALOG[idx % len(_CATALOG)].id}
                                for idx, r in enumerate(payload['roles'])],
            }
        )
        with pytest.raises(UncertainError, match='Xác nhận trước khi gửi lại'):
            propose_voices(
                reopened, 'vi', 'vieneu:default', _CATALOG, roles,
                chat=endpoint2, retry_uncertain=False,
            )
        assert endpoint2.calls == 0

        # Explicit retry executes once and clears the uncertain receipt.
        propose_voices(
            reopened, 'vi', 'vieneu:default', _CATALOG, roles,
            chat=endpoint2, retry_uncertain=True,
        )
        assert endpoint2.calls == 1
        assert not has_uncertain_voice(reopened, 'vi')
        assert voice_work_state(reopened, 'vi') == 'done'
        assert set(reopened.voice_assignments('vi', 'vieneu')) == set(roles)
        assert all(not locked for _, _, locked in reopened.voice_assignments('vi', 'vieneu').values())
        assert reopened.setting('quick_voice_approved') == ''


@pytest.mark.parametrize('fault', ['schema', 'json', 'empty', 'length', 'missing', 'duplicate', 'voice'])
def test_goal_voice_proposal_obeys_retry_limit_for_invalid_responses(tmp_path: Path, fault: str) -> None:
    def invalid(attempt, _instruction, payload, _schema):
        assert attempt <= 4, 'Voice proposal sent a fifth request.'
        if fault == 'schema':
            raise ChatSchemaError('at $: missing required keys: assignments')
        if fault in {'json', 'empty', 'length'}:
            raise ChatError({
                'json': 'Chat response content was not valid JSON',
                'empty': 'Chat server response missing message content',
                'length': 'Chat response reached output token limit',
            }[fault])
        rows = [{'role': role, 'voice': 'vi_an'} for role in payload['roles']]
        if fault == 'missing':
            rows.pop()
        elif fault == 'duplicate':
            rows.append(dict(rows[0]))
        else:
            rows[0]['voice'] = 'not-in-catalog'
        return {'assignments': rows}

    with _setup_project(tmp_path, goal=True) as project:
        project.set_voice('vi', 'narrator', 'vieneu:default', 'vi_binh', True)
        saved = project.voice_assignments('vi', 'vieneu')
        endpoint = _FakeEndpoint(invalid)
        project.allow_endpoint(endpoint.config.base_url)
        with pytest.raises((ChatError, ValueError)):
            propose_voices(project, 'vi', 'vieneu:default', _CATALOG, voice_roles(project), chat=endpoint)
        assert endpoint.calls == (1 if fault == 'length' else MAX_SCHEMA_ATTEMPTS)
        rows = [json.loads(line) for line in (project.root / 'chat-errors.jsonl').read_text(encoding='utf-8').splitlines()]
        assert len(rows) == endpoint.calls
        assert [row['attempt'] for row in rows] == list(range(1, endpoint.calls + 1))
        assert voice_work_state(project, 'vi') == 'failed'
        assert not has_uncertain_voice(project, 'vi')
        assert project.voice_assignments('vi', 'vieneu') == saved


@pytest.mark.parametrize('goal', [False, True])
@pytest.mark.parametrize('volume_scoped', [False, True])
def test_pause_during_voice_request_saves_valid_result_and_resumes_without_resend(
    tmp_path: Path, goal: bool, volume_scoped: bool,
) -> None:
    paused = False

    def respond(_attempt, _instruction, payload, _schema):
        nonlocal paused
        paused = True
        return {'assignments': [{'role': role, 'voice': 'vi_chi'} for role in payload['roles']]}

    endpoint = _FakeEndpoint(respond)
    scope = 1 if volume_scoped else None
    with _setup_project(tmp_path, goal=goal) as project:
        project.set_voice('vi', 'narrator', 'vieneu:default', 'vi_binh', True)
        roles = voice_roles(project)
        project.allow_endpoint(endpoint.config.base_url)
        propose_voices(project, 'vi', 'vieneu:default', _CATALOG, roles, chat=endpoint,
                       pause=lambda: paused, volume_id=scope)
        saved = project.voice_assignments('vi', 'vieneu')
        assert saved == {
            'narrator': ('vieneu:default', 'vi_binh', True),
            'character:1': ('vieneu:default', 'vi_chi', False),
            'character:2': ('vieneu:default', 'vi_chi', False),
        }
        assert not has_uncertain_voice(project, 'vi', scope)
    with Project(tmp_path / 'project') as reopened:
        propose_voices(reopened, 'vi', 'vieneu:default', _CATALOG, voice_roles(reopened),
                       chat=endpoint, volume_id=scope)
        assert endpoint.calls == 1
        assert reopened.voice_assignments('vi', 'vieneu') == saved
        assert not has_uncertain_voice(reopened, 'vi', scope)


@pytest.mark.parametrize('volume_scoped', [False, True])
def test_quick_voice_schema_retry_preserves_failure_and_saves_next_proposal(
    tmp_path: Path, volume_scoped: bool,
) -> None:
    def respond(attempt, payload):
        result = {'unexpected': 'PRIVATE RESPONSE voice-secret'} if attempt == 1 else {
            'assignments': [{'role': role, 'voice': 'vi_chi'} for role in payload['roles']],
        }
        return 200, {'choices': [{'message': {'content': json.dumps(result)}}],
                     'usage': {'prompt_tokens': 10, 'completion_tokens': 4}}

    usage: list[tuple[str, dict]] = []
    with _setup_project(tmp_path) as project, _voice_server(respond) as (url, requests):
        endpoint = ChatClient(ChatConfig(url, 'fixture-voice'), 'voice-secret', on_usage=(
            lambda kind, _incoming, _outgoing, context: usage.append((kind, context))
        ))
        project.allow_endpoint(url)
        roles = {role: 'PRIVATE ROLE LABEL' for role in voice_roles(project)}
        propose_voices(project, 'vi', 'vieneu:default', _CATALOG, roles,
                       chat=endpoint, volume_id=1 if volume_scoped else None)

        assert len(requests) == 2
        assert project.voice_assignments('vi', 'vieneu') == {
            role: ('vieneu:default', 'vi_chi', False) for role in roles
        }
        assert not has_uncertain_voice(project, 'vi')
        metadata = (project.root / 'chat-errors.jsonl').read_text(encoding='utf-8')
        rows = [json.loads(line) for line in metadata.splitlines()]
        assert len(rows) == 1
        row = rows[0]
        assert row['stage'] == 'voice' and row['attempt'] == 1
        assert row['reason'] == 'Chat response JSON did not match schema'
        assert row['detail'] == 'at $: missing required keys: assignments'
        assert row['chapter'] == (1 if volume_scoped else None) and row['unit'] == 0
        assert row['request_id'] == usage[0][1]['request_id']
        assert [kind for kind, _context in usage] == ['voice', 'voice']
        assert all(context['chapter'] == row['chapter'] and context['unit'] == 0 for _kind, context in usage)
        assert usage[0][1]['request_id'] != usage[1][1]['request_id']
        response = (project.root / row['response_file']).read_text(encoding='utf-8')
        assert 'PRIVATE RESPONSE [REDACTED]' in response and 'voice-secret' not in response
        assert not row['response_truncated']
        assert all(value not in metadata for value in (
            'voice-secret', 'PRIVATE RESPONSE', 'PRIVATE ROLE LABEL', 'Match one listed voice ID',
        ))


@pytest.mark.parametrize('goal', [False, True])
def test_voice_semantic_failure_preserves_safe_response_and_attempt(
    tmp_path: Path, goal: bool,
) -> None:
    def respond(attempt, payload):
        voice = 'PRIVATE VOICE voice-secret' if attempt == 1 else 'vi_an'
        result = {'assignments': [{'role': role, 'voice': voice} for role in payload['roles']]}
        return 200, {'choices': [{'message': {'content': json.dumps(result)}}]}

    usage: list[dict] = []
    with _setup_project(tmp_path, goal=goal) as project, _voice_server(respond) as (url, requests):
        endpoint = ChatClient(ChatConfig(url, 'fixture-voice'), 'voice-secret', on_usage=(
            lambda _kind, _incoming, _outgoing, context: usage.append(context)
        ))
        project.allow_endpoint(url)
        roles = voice_roles(project)
        if goal:
            propose_voices(project, 'vi', 'vieneu:default', _CATALOG, roles, chat=endpoint)
            assert set(project.voice_assignments('vi', 'vieneu')) == set(roles)
        else:
            with pytest.raises(ValueError, match='AI đề xuất vai hoặc giọng'):
                propose_voices(project, 'vi', 'vieneu:default', _CATALOG, roles, chat=endpoint)
            assert project.voice_assignments('vi', 'vieneu') == {}
        assert len(requests) == (2 if goal else 1)
        metadata = (project.root / 'chat-errors.jsonl').read_text(encoding='utf-8')
        rows = [json.loads(line) for line in metadata.splitlines()]
        assert len(rows) == 1
        row = rows[0]
        assert row['stage'] == 'voice' and row['attempt'] == 1
        assert row['reason'] == 'Invalid voice proposal'
        assert row['chapter'] is None and row['unit'] == 0
        assert row['request_id'] == usage[0]['request_id']
        response = (project.root / row['response_file']).read_text(encoding='utf-8')
        assert 'PRIVATE VOICE [REDACTED]' in response and 'voice-secret' not in response
        assert all(value not in metadata for value in ('PRIVATE VOICE', 'voice-secret', 'Match one listed voice ID'))


@pytest.mark.parametrize('goal', [False, True])
def test_deterministic_schema_failure_marks_failed_not_uncertain(tmp_path: Path, goal: bool) -> None:
    def bad_schema(*_a):
        raise ChatSchemaError('at $: missing required keys: assignments')

    with _setup_project(tmp_path, goal=goal) as project:
        endpoint = _FakeEndpoint(bad_schema)
        project.allow_endpoint(endpoint.config.base_url)
        with pytest.raises(ChatSchemaError):
            propose_voices(
                project, 'vi', 'vieneu:default', _CATALOG, voice_roles(project), chat=endpoint,
            )
        assert endpoint.calls == 4
        assert voice_work_state(project, 'vi') == 'failed'
        assert not has_uncertain_voice(project, 'vi')
        rows = [json.loads(line) for line in (project.root / 'chat-errors.jsonl').read_text(encoding='utf-8').splitlines()]
        assert len(rows) == 4
        assert [row['attempt'] for row in rows] == [1, 2, 3, 4]
        assert all(row['detail'] == 'at $: missing required keys: assignments' for row in rows)
        assert rows[-1]['reason'] == 'Schema retries exhausted'


@pytest.mark.parametrize('uncertain', [False, True])
@pytest.mark.parametrize('volume_scoped', [False, True])
def test_omnivoice_design_failure_logs_stage_scope_and_safe_response(
    tmp_path: Path, uncertain: bool, volume_scoped: bool,
) -> None:
    class Session:
        def voices(self, _language):
            return []

    def respond(_attempt, payload):
        if uncertain:
            return 504, {'error': 'PRIVATE DESIGN voice-secret'}
        designs = [
            {'role': role, 'gender': '', 'age': '', 'pitch': 'moderate pitch',
             'sample': 'PRIVATE DESIGN voice-secret'}
            for role in payload['roles']
        ]
        designs.append(dict(designs[0]))
        return 200, {'choices': [{'message': {'content': json.dumps({'designs': designs})}}]}

    usage: list[tuple[str, dict]] = []
    with _setup_project(tmp_path) as project, _voice_server(respond) as (url, requests):
        endpoint = ChatClient(ChatConfig(url, 'fixture-voice'), 'voice-secret', on_usage=(
            lambda kind, _incoming, _outgoing, context: usage.append((kind, context))
        ))
        project.allow_endpoint(url)
        with pytest.raises(UncertainError if uncertain else ValueError):
            design_omni_voices(project, 'vi', 'vi', 'omnivoice:default', Session(), voice_roles(project),
                               chat=endpoint, retry_uncertain=False, pause=lambda: False, progress=lambda _: None,
                               volume_id=1 if volume_scoped else None)
        assert len(requests) == 1
        assert project.voice_assignments('vi', 'omnivoice') == {}
        assert has_uncertain_voice(project, 'vi') == uncertain
        metadata = (project.root / 'chat-errors.jsonl').read_text(encoding='utf-8')
        rows = [json.loads(line) for line in metadata.splitlines()]
        assert len(rows) == 1
        row = rows[0]
        assert row['stage'] == row['task'] == 'voice_design'
        assert row['attempt'] == 1
        assert row['chapter'] == (1 if volume_scoped else None) and row['unit'] == 0
        assert row['reason'] == ('Chat server gateway timed out (HTTP 504)' if uncertain else 'Invalid voice proposal')
        assert usage == [('voice_design', {'request_id': row['request_id'], 'chapter': row['chapter'], 'unit': 0})]
        response = (project.root / row['response_file']).read_text(encoding='utf-8')
        assert 'PRIVATE DESIGN [REDACTED]' in response and 'voice-secret' not in response
        assert not row['response_truncated']
        assert all(value not in metadata for value in ('PRIVATE DESIGN', 'voice-secret', 'Design a distinct synthetic'))


def test_runner_propose_voices_reuses_voice_selection_with_retry_uncertain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from story_audiobook.local_tts import TtsConfig

    class _DummySession:
        def __init__(self, _config: TtsConfig) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def voices(self, _language: str) -> list[Voice]:
            return _CATALOG

    monkeypatch.setattr('story_audiobook.backend.TtsSession', _DummySession)
    model_dir = tmp_path / 'tts'
    model_dir.mkdir()
    (model_dir / 'tokens.txt').write_text('a 1\n', encoding='utf-8')
    tts = TtsConfig(engine='kokoro', python=Path(sys.executable), model=model_dir)

    with _setup_project(tmp_path) as project:
        endpoint = _FakeEndpoint(lambda *_a: (_ for _ in ()).throw(
            ChatError('Disconnected', uncertain=True)
        ))
        project.allow_endpoint(endpoint.config.base_url)
        with pytest.raises(UncertainError):
            Runner(project).propose_voices('vi', tts, 'vi-VN', chat=endpoint)
        assert has_uncertain_voice(project, 'vi')

        ok = _FakeEndpoint(
            lambda _c, _i, payload, _s: {
                'assignments': [{'role': r, 'voice': _CATALOG[idx % len(_CATALOG)].id}
                                for idx, r in enumerate(payload['roles'])],
            }
        )
        with pytest.raises(UncertainError):
            Runner(project).propose_voices('vi', tts, 'vi-VN', chat=ok)
        assert ok.calls == 0

        Runner(project).propose_voices('vi', tts, 'vi-VN', chat=ok, retry_uncertain=True)
        assert ok.calls == 1
        assert not has_uncertain_voice(project, 'vi')


def test_omnivoice_design_resumes_without_resending_chat_or_replacing_saved_voices(tmp_path: Path) -> None:
    created: list[Voice] = []

    class Session:
        def voices(self, language):
            return [voice for voice in created if voice.language == language]

        def create_voice(self, label, language, text, *, instruct):
            voice = Voice(f'voice-{len(created) + 1}', label, language)
            created.append(voice)
            return voice, tmp_path / 'reference.wav'

    class Endpoint(_FakeEndpoint):
        def complete(self, instruction, payload, schema, *, kind):
            self.calls += 1
            assert set(payload['roles']) == {'character:1', 'character:2'}
            return {'designs': [
                {'role': role, 'gender': '', 'age': '', 'pitch': 'high pitch', 'sample': 'Một đoạn mẫu dài.'}
                for role in payload['roles']
            ]}

    endpoint = Endpoint(None)
    opts = dict(retry_uncertain=False, progress=lambda _: None, volume_id=None)
    with _setup_project(tmp_path) as project:
        roles = voice_roles(project)
        project.set_voice('vi', 'narrator', 'omnivoice:earlier-model', 'locked-ref', True)
        for role, voice in zip(roles, _CATALOG):
            project.set_voice('vi', role, 'vieneu:default', voice.id, True)
        saved_vieneu = project.voice_assignments('vi', 'vieneu')
        session = Session()
        with pytest.raises(ValueError, match='Cần cấp quyền'):
            design_omni_voices(project, 'vi', 'vi', 'omnivoice:default', session, roles,
                               chat=endpoint, pause=lambda: False, **opts)
        assert endpoint.calls == 0
        project.allow_endpoint(endpoint.config.base_url)
        design_omni_voices(project, 'vi', 'vi', 'omnivoice:default', session, roles,
                           chat=endpoint, pause=lambda: bool(created), **opts)
        assert len(created) == 1 and not has_uncertain_voice(project, 'vi')
    with Project(tmp_path / 'project') as reopened:
        design_omni_voices(reopened, 'vi', 'vi', 'omnivoice:default', Session(), voice_roles(reopened),
                           chat=None, pause=lambda: False, **opts)
        assert endpoint.calls == 1
        assert reopened.voice_assignments('vi', 'omnivoice') == {
            'narrator': ('omnivoice:earlier-model', 'locked-ref', True),
            'character:1': ('omnivoice:default', 'voice-1', False),
            'character:2': ('omnivoice:default', 'voice-2', False),
        }
        assert reopened.voice_assignments('vi', 'vieneu') == saved_vieneu
