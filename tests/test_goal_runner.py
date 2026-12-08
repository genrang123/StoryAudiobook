from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from story_audiobook.speech import local_tts
from story_audiobook.pipeline.backend import Runner, UncertainError
from story_audiobook.chat.chat_client import ChatConfig, ChatError, ChatSchemaError
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.address_rules import set_listener
from story_audiobook.projects.registry import internal_id, register_character
from story_audiobook.projects.store import Project


class _Endpoint:
    config = ChatConfig('http://127.0.0.1:8765/v1', 'fixture')

    def __init__(self, respond: Callable[[str, dict, dict, str], dict], *, max_calls: int = 20,
                 translate=None):
        self.respond = respond
        self.max_calls = max_calls
        self.calls: list[tuple[str, dict, dict, str]] = []
        self.translations = {}
        self.translate = translate

    def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
        if len(self.calls) >= self.max_calls:
            raise AssertionError(f'Fake endpoint exceeded max_calls={self.max_calls}')
        self.calls.append((instruction, payload, schema, kind))
        if kind == 'script_translation':
            assert all('text_vi' not in row for row in payload['segments'])
            if self.translate:
                return self.translate(payload)
            return {'translations': [{'id': row['id'], 'text_vi': self.translations.get(
                (row['first'], row['last']), 'Xin chào thế giới.')} for row in payload['segments']]}
        result = self.respond(instruction, payload, schema, kind)
        if kind == 'script' and 'segments' in result:
            result = {**result, 'segments': [dict(row) for row in result['segments']]}
            self.translations = {(row['first'], row['last']): row.pop('text_vi', 'Xin chào thế giới.')
                                 for row in result['segments']}
        return result


def _create_project(tmp_path: Path, text: str, *, goal: bool = True) -> Project:
    source = tmp_path / 'book.txt'
    source.write_text(text, encoding='utf-8')
    project = Project(tmp_path / 'project', create=True)
    if goal:
        project.set_setting('goal_mode', '1')
    project.import_book(source, [DraftChapter('Chương 1', text)])
    project.allow_endpoint(_Endpoint.config.base_url)
    return project


def _tts_config(tmp_path: Path) -> local_tts.TtsConfig:
    model = tmp_path / 'tts-model'
    model.mkdir(exist_ok=True)
    (model / 'tokens.txt').write_text('a 1\n', encoding='utf-8')
    return local_tts.TtsConfig(engine='kokoro', python=Path(sys.executable), model=model)

class _DummyTtsSession:
    def __init__(self, config: local_tts.TtsConfig) -> None:
        self.config = config

    def __enter__(self) -> '_DummyTtsSession':
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def voices(self, language: str | None = None) -> list[local_tts.Voice]:
        lang = language or 'en'
        return [
            local_tts.Voice('v1', 'Voice 1', lang),
            local_tts.Voice('v2', 'Voice 2', lang),
            local_tts.Voice('v3', 'Voice 3', lang),
        ]


def _segment(first: int, last: int, kind: str, speaker_id: str, text_vi: str) -> dict:
    return {
        'first': first, 'last': last, 'type': kind, 'speaker_id': speaker_id,
        'emotion': 'neutral', 'text_vi': text_vi,
        'pov_type': 'third_person', 'pov_character_id': None,
        'addressee_kind': 'unknown', 'addressee_id': None,
    }


def _script(payload: dict, *segments: dict) -> dict:
    return {
        'pov_type': 'third_person', 'pov_character_id': None,
        'segments': list(segments) or [
            _segment(1, len(payload['sentences']), 'narration', 'SYS_NARRATOR', 'Xin chào thế giới.')
        ],
        'temp_entities': [], 'facts': [], 'aliases': [], 'pauses': [],
    }


def _valid_reply(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
    if kind == 'reconcile':
        return {'mappings': [
            {'temp_id': entity['temp_id'], 'action': 'fallback', 'speaker_id': 'SYS_EXTRA_MALE',
             'canonical_name': None, 'gender': 'unknown', 'aliases': [], 'evidence': []}
            for entity in payload['temp_entities']
        ]}
    assert kind == 'script'
    return _script(payload)


@pytest.mark.parametrize('goal', [False, True])
def test_script_accepts_last_bounded_retry_and_finishes_all_text_passes(tmp_path: Path, goal: bool) -> None:
    with _create_project(tmp_path, 'Hello world.', goal=goal) as project:
        chapter = project.chapters()[0]
        attempts = 0

        def respond(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            nonlocal attempts
            if kind == 'reconcile':
                return {'mappings': []}
            assert kind == 'script'
            attempts += 1
            if 'allowed_fields' in payload:
                return {'patches': [{'path': '/segments/0/type',
                                    'value': 'narration' if attempts == 4 else 'invalid'}]}
            result = _script(payload)
            result['segments'][0]['type'] = 'invalid'
            return result

        endpoint = _Endpoint(respond, max_calls=5)
        runner = Runner(project)
        runner.analyze_chapters([chapter], endpoint)
        assert attempts == 4
        assert [kind for _, _, _, kind in endpoint.calls] == ['script'] * 4
        assert project.status(chapter.id, 'analyze', '') == 'done'
        assert project.status(chapter.id, 'scene', '') == 'done'
        assert project.status(chapter.id, 'translate', 'vi') != 'done'
        runner.run('translate', 'vi', chapter.id, chat=endpoint)
        assert [kind for _, _, _, kind in endpoint.calls] == ['script'] * 4 + ['script_translation']
        assert project.status(chapter.id, 'translate', 'vi') == 'done'
        assert project.spans(chapter.id, 'vi')[0].translation == 'Xin chào thế giới.'
        runner.run('translate', 'vi', chapter.id, chat=endpoint)
        assert len(endpoint.calls) == 5


@pytest.mark.parametrize('goal', [False, True])
@pytest.mark.parametrize('fault', ['schema', 'json', 'coverage', 'citation'])
def test_invalid_metadata_never_sends_translation(tmp_path: Path, goal: bool, fault: str) -> None:
    text = 'One. Two.'
    with _create_project(tmp_path, text, goal=goal) as project:
        def respond(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            assert kind == 'script'
            if fault == 'schema':
                if 'allowed_fields' in payload:
                    return {'patches': []}
                result = _script(payload)
                result['segments'][0]['type'] = 'invalid'
                return result
            if fault == 'json':
                raise ChatError('Chat response content was not valid JSON')
            result = _script(payload)
            if fault == 'coverage':
                result['segments'][0]['last'] = len(payload['sentences']) + 1
            else:
                result['facts'] = [{
                    'sentence': 1, 'quote': 'Not in the source.', 'kind': 'nhân vật',
                    'claim': 'A private claim.', 'provenance': 'stated',
                }]
            return result

        endpoint = _Endpoint(respond, max_calls=4)
        with pytest.raises((ChatError, ValueError)):
            Runner(project).run('analyze', '', 1, chat=endpoint)
        assert len(endpoint.calls) == (4 if fault in {'schema', 'citation'} else 1)
        assert all(kind == 'script' for _, _, _, kind in endpoint.calls)
        assert project.status(1, 'analyze', '') == 'failed'
        assert project.status(1, 'translate', 'vi') != 'done'
        assert project.spans(1, 'vi') == []


@pytest.mark.parametrize('goal', [False, True])
@pytest.mark.parametrize('stage', ['script', 'reconcile'])
def test_output_token_limit_stops_without_resending_payload(tmp_path, goal, stage):
    with _create_project(tmp_path, 'An unknown voice called.', goal=goal) as project:
        def respond(instruction, payload, schema, kind):
            if kind == stage:
                raise ChatError('Chat response reached output token limit')
            result = _script(payload, _segment(1, len(payload['sentences']), 'dialogue',
                                               'TEMP_VOICE', 'Xin chào.'))
            result['temp_entities'] = [{'temp_id': 'TEMP_VOICE', 'description': 'voice',
                'sample_context': 'An unknown voice called.', 'gender': 'unknown', 'canonical_name': ''}]
            return result

        endpoint = _Endpoint(respond)
        with pytest.raises(ValueError, match='giới hạn đầu ra'):
            Runner(project).run('analyze', '', 1, chat=endpoint)
        assert [kind for _, _, _, kind in endpoint.calls] == (
            ['script'] if stage == 'script' else ['script', 'reconcile'])
        assert project.status(1, stage, 'vi') == 'failed'
        assert project.status(1, 'translate', 'vi') != 'done'


def test_script_requires_exact_endpoint_consent_before_sending(tmp_path: Path) -> None:
    with _create_project(tmp_path, 'Hello world.') as project:
        endpoint = _Endpoint(_valid_reply)
        endpoint.config = ChatConfig('http://127.0.0.1:9876/v1', 'fixture')
        with pytest.raises(ValueError, match='Cần cấp quyền'):
            Runner(project).run('analyze', '', 1, chat=endpoint)
        assert endpoint.calls == []
        assert project.spans(1, 'vi') == []


@pytest.mark.parametrize('goal', [False, True])
def test_reconcile_failure_is_bounded_and_resume_does_not_repay_script(tmp_path: Path, goal: bool) -> None:
    with _create_project(tmp_path, 'An unknown voice called.', goal=goal) as project:
        def respond(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            if kind == 'script':
                result = _script(payload, _segment(1, len(payload['sentences']), 'dialogue',
                                                   'TEMP_VOICE', 'Xin chào thế giới.'))
                result['temp_entities'] = [{'temp_id': 'TEMP_VOICE', 'description': 'voice',
                    'sample_context': 'An unknown voice called.', 'gender': 'unknown', 'canonical_name': ''}]
                return result
            assert kind == 'reconcile'
            raise ChatSchemaError('at $: missing required keys: mappings')

        endpoint = _Endpoint(respond, max_calls=6)
        runner = Runner(project)
        with pytest.raises(ChatError):
            runner.run('analyze', '', 1, chat=endpoint)
        assert [kind for _, _, _, kind in endpoint.calls] == ['script', 'reconcile']
        assert project.status(1, 'translate', 'vi') != 'done'
        resumed = _Endpoint(_valid_reply, max_calls=2)
        runner.run('analyze', '', 1, chat=resumed)
        assert [kind for _, _, _, kind in resumed.calls] == ['reconcile']
        runner.run('translate', 'vi', 1, chat=resumed)
        assert [kind for _, _, _, kind in resumed.calls] == ['reconcile', 'script_translation']
        assert project.status(1, 'translate', 'vi') == 'done'


def test_script_restart_preserves_manual_speaker_listener_translation_and_saved_voice(tmp_path: Path) -> None:
    text = 'Hello Alice and Bob. Wait here. Go now.'
    with _create_project(tmp_path, text) as project:
        with project.db:
            register_character(project, 'Alice')
            bob = register_character(project, 'Bob')
            carol = register_character(project, 'Carol')
        bob_id, carol_id = internal_id(project, bob), internal_id(project, carol)
        assert bob_id is not None and carol_id is not None

        def respond(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            if kind == 'reconcile':
                return {'mappings': []}
            assert kind == 'script'
            codes = {row['canonical_name']: row['id'] for row in payload['registry']}
            return _script(
                payload,
                _segment(1, 1, 'narration', 'SYS_NARRATOR', 'Xin chào.'),
                _segment(2, 2, 'dialogue', codes['Alice'], 'Đợi ở đây.'),
                _segment(3, 3, 'dialogue', codes['Bob'], 'Đi đi.'),
            )

        runner = Runner(project)
        endpoint = _Endpoint(respond)
        runner.run('analyze', '', 1, chat=endpoint)
        protected = project.spans(1, 'vi')[1]
        project.set_speaker(protected.id, 'character', bob_id)
        set_listener(project, protected.id, 'character', carol_id)
        project.set_translation(protected.id, 'vi', 'Đợi ngay tại đây!')
        project.set_voice('vi', f'character:{bob_id}', 'kokoro:fixture', 'saved-voice', True)
        voices = project.voice_assignments('vi', 'kokoro')
        with project.db:
            project.db.execute("UPDATE chapter_runs SET state='pending' WHERE chapter=1")
            project.db.execute("UPDATE work SET state='pending',fingerprint='' WHERE chapter=1")
            project.db.execute('DELETE FROM script_chunks WHERE chapter=1')
        runner.run('analyze', '', 1, chat=endpoint)
        runner.run('translate', 'vi', 1, chat=endpoint)
        saved = project.spans(1, 'vi')[1]
        assert saved.id == protected.id and saved.manual is True
        assert saved.character_id == bob_id and saved.speaker_id == bob
        assert (saved.addressee_kind, saved.addressee_id, saved.addressee_manual) == ('character', carol_id, True)
        assert saved.translation == 'Đợi ngay tại đây!' and saved.stale is False
        assert project.voice_assignments('vi', 'kokoro') == voices
        assert [kind for _, _, _, kind in endpoint.calls] == ['script', 'script', 'script_translation']


def test_script_refusal_uncertain_receipt_and_pause(tmp_path: Path) -> None:
    with _create_project(tmp_path, 'Line one. Line two.') as project:
        runner = Runner(project)

        def refuse(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            raise ChatError('Refused')

        refused = _Endpoint(refuse)
        with pytest.raises(ChatError):
            runner.run('analyze', '', 1, chat=refused)
        assert len(refused.calls) == 1

        def disconnect(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            raise ChatError('Timed out', uncertain=True)

        uncertain = _Endpoint(disconnect)
        with pytest.raises(UncertainError):
            runner.run('analyze', '', 1, chat=uncertain)
        assert project.status(1, 'script', 'vi') == 'uncertain'
        with pytest.raises(UncertainError):
            runner.run('analyze', '', 1, chat=uncertain)
        assert len(uncertain.calls) == 1

        paused = False
        attempts = 0

        def pause_after_retry(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            nonlocal paused, attempts
            attempts += 1
            paused = attempts == 2
            if 'allowed_fields' in payload:
                return {'patches': []}
            result = _script(payload)
            result['segments'][0]['type'] = 'invalid'
            return result

        runner.run('analyze', '', 1, chat=_Endpoint(pause_after_retry), retry_uncertain=True,
                   pause=lambda: paused)
        assert attempts == 2
        assert project.status(1, 'analyze', '') == 'pending'
        assert project.spans(1, 'vi') == []


@pytest.mark.parametrize('goal', [False, True])
def test_script_saves_source_anchored_citation_without_resubmitting(tmp_path: Path, goal: bool) -> None:
    quote = 'I don’t need to introduce myself.'
    text = f'Intro. {quote}'
    with _create_project(tmp_path, text, goal=goal) as project:
        def respond(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            if kind == 'reconcile':
                return {'mappings': []}
            assert kind == 'script'
            result = _script(payload)
            sentence = next(row['id'] for row in payload['sentences'] if quote in row['text'])
            result['facts'] = [{
                'sentence': sentence, 'quote': quote, 'kind': 'nhân vật',
                'claim': 'Người nói từ chối giới thiệu.', 'provenance': 'stated',
            }]
            return result

        endpoint = _Endpoint(respond, max_calls=2)
        runner = Runner(project)
        runner.run('analyze', '', 1, chat=endpoint)
        assert [evidence for _, _, _, evidence, _ in project.facts()] == [quote]
        assert project.fact_locations() == [(1, text.index(quote))]
        runner.run('translate', 'vi', 1, chat=endpoint)
        assert [kind for _, _, _, kind in endpoint.calls] == ['script', 'script_translation']


def test_goal_propose_voices_retries_used_roles_and_supports_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _create_project(tmp_path, 'Hi. Hello.') as project:
        with project.db:
            alice = register_character(project, 'Alice')
        alice_id = internal_id(project, alice)
        assert alice_id is not None
        role = f'character:{alice_id}'

        def prepare(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            if kind == 'reconcile':
                return {'mappings': []}
            assert kind == 'script'
            return _script(payload, _segment(1, 1, 'narration', 'SYS_NARRATOR', 'Chào.'),
                           _segment(2, 2, 'dialogue', alice, 'Xin chào.'))

        Runner(project).run('analyze', '', 1, chat=_Endpoint(prepare))
        tts = _tts_config(tmp_path)
        monkeypatch.setattr('story_audiobook.pipeline.backend.TtsSession', _DummyTtsSession)
        attempts = 0

        def respond(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            nonlocal attempts
            assert kind == 'voice' and set(payload['roles']) == {'narrator', role}
            attempts += 1
            if attempts == 1:
                return {'assignments': [{'role': 'narrator', 'voice': 'v1'}]}
            if attempts == 2:
                return {'assignments': [{'role': 'narrator', 'voice': 'v1'},
                                        {'role': 'narrator', 'voice': 'v2'}]}
            if attempts == 3:
                return {'assignments': [{'role': 'narrator', 'voice': 'v1'}, {'role': role, 'voice': 'bad-voice'}]}
            return {'assignments': [{'role': 'narrator', 'voice': 'v1'}, {'role': role, 'voice': 'v2'}]}

        Runner(project).propose_voices('original', tts, 'en', chat=_Endpoint(respond))
        assert attempts == 4
        assignments = project.voice_assignments('original', 'kokoro')
        assert set(assignments) == {'narrator', role}
        assert assignments['narrator'][1] == 'v1' and assignments[role][1] == 'v2'
        with project.db:
            project.db.execute('DELETE FROM voices')
        cancelled = False
        cancel_attempts = 0

        def cancel_on_second(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            nonlocal cancelled, cancel_attempts
            cancel_attempts += 1
            cancelled = cancel_attempts == 2
            return {'assignments': [{'role': 'narrator', 'voice': 'v1'}]}

        Runner(project).propose_voices('original', tts, 'en', chat=_Endpoint(cancel_on_second),
                                       pause=lambda: cancelled)
        assert cancel_attempts == 2
        assert project.voice_assignments('original', 'kokoro') == {}


def test_audio_repairs_invalid_id_locally_with_fixed_role_and_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _create_project(tmp_path, 'Open up!') as project:
        with project.db:
            alice = register_character(project, 'Alice')

        def prepare(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            if kind == 'reconcile':
                return {'mappings': []}
            assert kind == 'script'
            return _script(payload, _segment(1, 1, 'dialogue', alice, 'Mở cửa!'))

        Runner(project).run('analyze', '', 1, chat=_Endpoint(prepare))
        with project.db:
            project.db.execute("UPDATE spans SET speaker_id='char_missing' WHERE chapter=1")
        tts = _tts_config(tmp_path)
        project.set_voice('original', 'extra_male', local_tts.model_identity(tts), 'v2', True)
        synthesized = []

        def synthesize(self, text, voice, language, output):
            synthesized.append(voice)
            assert project.spans(1)[0].speaker_id == 'SYS_EXTRA_MALE'
            output.write_bytes(b'wav')

        def encode(clips, output, **kwargs):
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b'mp3')

        def no_chat(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            raise AssertionError('Rendering must not repair scripts over the network')

        monkeypatch.setattr(_DummyTtsSession, 'synthesize', synthesize, raising=False)
        monkeypatch.setattr('story_audiobook.pipeline.backend.TtsSession', _DummyTtsSession)
        monkeypatch.setattr('story_audiobook.pipeline.backend.encode_chapter', encode)
        endpoint = _Endpoint(no_chat)
        Runner(project).run('audio', 'original', 1, chat=endpoint, tts=tts, language='en')
        assert endpoint.calls == [] and synthesized == ['v2']
        assert project.db.execute('SELECT code FROM script_warnings WHERE chapter=1').fetchall() == [('invalid_speaker_id',)]
        assert project.audio_path(1, 'original').is_file()


@pytest.mark.parametrize('fault', ['segment_type', 'coverage', 'translation', 'unfinished'])
def test_malformed_or_incomplete_script_blocks_before_tts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str,
) -> None:
    with _create_project(tmp_path, 'Hello world.') as project:
        Runner(project).run('analyze', '', 1, chat=_Endpoint(_valid_reply))
        with project.db:
            if fault == 'segment_type':
                project.db.execute("UPDATE spans SET segment_type='invalid' WHERE chapter=1")
            elif fault == 'coverage':
                project.db.execute('UPDATE spans SET start=1 WHERE chapter=1')
            elif fault == 'translation':
                project.db.execute('DELETE FROM translations')
            else:
                project.db.execute("UPDATE work SET state='uncertain' WHERE chapter=1 AND kind='reconcile'")

        def no_tts(config):
            raise AssertionError('Invalid scripts must be rejected before opening TTS')

        def no_chat(instruction: str, payload: dict, schema: dict, kind: str) -> dict:
            raise AssertionError('Rendering must not repair scripts over the network')

        monkeypatch.setattr('story_audiobook.pipeline.backend.TtsSession', no_tts)
        endpoint = _Endpoint(no_chat)
        with pytest.raises(ValueError):
            Runner(project).run('audio', 'vi', 1, chat=endpoint, tts=_tts_config(tmp_path), language='vi')
        assert endpoint.calls == []
        assert not project.audio_path(1, 'vi').exists()


def test_goal_bulk_run_skips_sample_approval_without_persisting(tmp_path: Path) -> None:
    with _create_project(tmp_path, 'Hello world.') as project:
        endpoint = _Endpoint(_valid_reply, max_calls=2)
        runner = Runner(project)
        runner.run('analyze', '', None, chat=endpoint)
        runner.run('translate', 'vi', None, chat=endpoint)
        assert [kind for _, _, _, kind in endpoint.calls] == ['script', 'script_translation']
        assert not project.approved('analyze', '')
        assert not project.approved('translate', 'vi')
        assert project.spans(1, 'vi')[0].translation == 'Xin chào thế giới.'
        # Sample approval gate was removed in 5-phase Studio; re-running is a zero-call no-op.
        project.set_setting('goal_mode', '0')
        runner.run('translate', 'vi', None, chat=endpoint)
        assert len(endpoint.calls) == 2
