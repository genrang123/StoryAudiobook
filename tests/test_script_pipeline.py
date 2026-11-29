from __future__ import annotations

import json
from pathlib import Path

import pytest

from story_audiobook.backend import UncertainError
from story_audiobook.chat_client import ChatConfig, ChatError, ChatSchemaError, MAX_SCHEMA_ATTEMPTS
from story_audiobook.importers import DraftChapter
from story_audiobook.registry import internal_id, register_character, registry, resolve_id
from story_audiobook.script_pipeline import prepare_chapter, validate_chapter, voice_role_for_span
from story_audiobook.store import AnalysisSpan, Project


class Endpoint:
    config = ChatConfig('http://127.0.0.1:8765/v1', 'fixture')

    def __init__(self, respond=None):
        self.respond = respond
        self.calls = []

    def complete(self, instruction, payload, schema, *, kind):
        self.calls.append((kind, payload, instruction))
        if self.respond:
            return self.respond(kind, payload)
        return _script(payload) if kind == 'script' else {'mappings': []}


def _create(project: Project, *texts: str) -> None:
    source = project.root.parent / 'source.txt'
    source.write_text('\n\n'.join(texts), encoding='utf-8')
    project.import_book(source, [DraftChapter(f'Chapter {index}', text)
                                 for index, text in enumerate(texts, 1)])
    project.allow_endpoint(Endpoint.config.base_url)


def _segment(first=1, last=1, *, speaker='SYS_NARRATOR', kind='narration', pov=None,
             translation='Bản dịch.', listener=None):
    return {'first': first, 'last': last, 'type': kind, 'speaker_id': speaker,
            'emotion': 'neutral', 'text_vi': translation,
            'pov_type': 'first_person' if pov else 'third_person', 'pov_character_id': pov,
            'addressee_kind': 'character' if listener else 'unknown', 'addressee_id': listener}


def _script(payload, segments=None, temps=None):
    if segments is None:
        segments = [_segment(last=len(payload['sentences']))]
    return {'pov_type': 'third_person', 'pov_character_id': None,
            'segments': segments, 'temp_entities': temps or [], 'facts': [], 'aliases': [], 'pauses': []}


def _entity(temp, description, sample, *, gender='unknown', name=''):
    return {'temp_id': temp, 'description': description, 'sample_context': sample,
            'gender': gender, 'canonical_name': name}


def _mapping(temp, action, speaker=None, *, name=None, gender='unknown', evidence=(), aliases=()):
    return {'temp_id': temp, 'action': action, 'speaker_id': speaker, 'canonical_name': name,
            'gender': gender, 'aliases': list(aliases), 'evidence': [{'quote': quote} for quote in evidence]}


def test_pov_binds_narration_thought_and_dialogue_to_one_voice_without_crowd_character(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        _create(project, 'Alice waited.\nA thought returned.\nShe spoke.\nThe crowd roared.')
        with project.db:
            alice = register_character(project, 'Alice', gender='female')
            register_character(project, 'Bob', gender='male')

        def respond(kind, payload):
            assert all('voice_id' not in item and 'novel_id' not in item for item in payload['registry'])
            if kind == 'reconcile':
                return {'mappings': []}
            segments = []
            for sentence in payload['sentences']:
                sid, text = sentence['id'], sentence['text']
                if 'crowd' in text:
                    row = _segment(sid, sid, speaker='SYS_CROWD', kind='dialogue')
                elif 'thought' in text:
                    row = _segment(sid, sid, speaker='SYS_NARRATOR', kind='inner_thought', pov=alice)
                elif 'spoke' in text:
                    row = _segment(sid, sid, speaker=alice, kind='dialogue')
                else:
                    row = _segment(sid, sid, pov=alice)
                segments.append(row)
            return _script(payload, segments)

        chat = Endpoint(respond)
        assert prepare_chapter(project, project.chapters()[0], chat)
        spans = project.spans(1, 'vi')
        roles = [voice_role_for_span(project, span) for span in spans]
        assert roles[:3] == [f'character:{internal_id(project, alice)}'] * 3
        assert roles[-1] == 'crowd'
        assert spans[0].role == 'narrator' and spans[0].character_id == internal_id(project, alice)
        assert len(registry(project)) == 2
        assert [kind for kind, _, _ in chat.calls] == ['script', 'reconcile']
        assert prepare_chapter(project, project.chapters()[0], chat)
        assert len(chat.calls) == 2


def test_segment_pov_changes_and_external_narration_do_not_pick_protagonist(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        _create(project, 'Alice waited.\nBob remembered.\nThe sun rose.')
        with project.db:
            alice = register_character(project, 'Alice')
            bob = register_character(project, 'Bob')
        chat = Endpoint(lambda kind, payload: {'mappings': []} if kind == 'reconcile' else _script(payload, [
            _segment(1, 1, pov=alice), _segment(2, 2, kind='inner_thought', pov=bob), _segment(3, 3)]))
        assert prepare_chapter(project, project.chapters()[0], chat)
        assert [voice_role_for_span(project, span) for span in project.spans(1, 'vi')] == [
            f'character:{internal_id(project, alice)}', f'character:{internal_id(project, bob)}', 'narrator']


def test_confirmed_descriptor_alias_survives_reopen_and_next_chapter(tmp_path):
    root = tmp_path / 'book'
    evidence = 'The red-haired boy was Sudou.'
    with Project(root, create=True) as project:
        _create(project, evidence, 'The red-haired boy spoke again.')
        with project.db:
            sudou = register_character(project, 'Sudou', gender='male')

        def respond(kind, payload):
            if kind == 'reconcile':
                return {'mappings': [_mapping('TEMP_RED_HAIR_BOY', 'merge', sudou, gender='male',
                                             evidence=[evidence])]}
            return _script(payload, [_segment(last=len(payload['sentences']), kind='dialogue',
                speaker='TEMP_RED_HAIR_BOY')], [_entity('TEMP_RED_HAIR_BOY', 'red-haired boy', evidence,
                                                       gender='male')])

        assert prepare_chapter(project, project.chapters()[0], Endpoint(respond))
        assert resolve_id(project, 'red-haired boy') == sudou
    with Project(root) as project:
        def next_chapter(kind, payload):
            if kind == 'reconcile':
                assert not payload['temp_entities']
                return {'mappings': []}
            entry = next(row for row in payload['registry'] if row['id'] == sudou)
            assert 'red-haired boy' in entry['aliases']
            return _script(payload, [_segment(last=len(payload['sentences']), speaker=sudou, kind='dialogue')])

        assert prepare_chapter(project, project.chapters()[1], Endpoint(next_chapter))
        assert len(registry(project)) == 1
        assert voice_role_for_span(project, project.spans(2, 'vi')[0]) == f'character:{internal_id(project, sudou)}'


def test_temp_promotion_and_gendered_fallback_never_create_descriptor_rows(tmp_path):
    text = 'Alice spoke.\nAlice smiled.\nA quiet girl passed.\nAn uncertain voice called.\nThe students cheered.'
    with Project(tmp_path / 'book', create=True) as project:
        _create(project, text)
        entities = [_entity('TEMP_ALICE', 'Alice', 'Alice spoke.', gender='female', name='Alice'),
                    _entity('TEMP_GIRL', 'quiet girl', 'A quiet girl passed.', gender='female'),
                    _entity('TEMP_UNKNOWN', 'uncertain voice', 'An uncertain voice called.'),
                    _entity('TEMP_CROWD', 'students', 'The students cheered.')]

        def respond(kind, payload):
            if kind == 'reconcile':
                return {'mappings': [
                    _mapping('TEMP_ALICE', 'promote', name='Alice', gender='female',
                             evidence=['Alice spoke.', 'Alice smiled.']),
                    _mapping('TEMP_GIRL', 'fallback', 'SYS_EXTRA_FEMALE', gender='female'),
                    _mapping('TEMP_UNKNOWN', 'fallback', 'SYS_EXTRA_MALE'),
                    _mapping('TEMP_CROWD', 'promote', name='students', evidence=['The students cheered.'])]}
            rows = [_segment(sentence['id'], sentence['id'], speaker=(
                'TEMP_ALICE' if 'Alice' in sentence['text'] else
                'TEMP_GIRL' if 'girl' in sentence['text'] else
                'TEMP_CROWD' if 'students' in sentence['text'] else 'TEMP_UNKNOWN'), kind='dialogue')
                    for sentence in payload['sentences']]
            return _script(payload, rows, entities)

        assert prepare_chapter(project, project.chapters()[0], Endpoint(respond))
        roster = registry(project)
        assert len(roster) == 1 and roster[0]['canonical_name'] == 'Alice'
        assert roster[0]['traits'] == 'Alice'
        spans = project.spans(1, 'vi')
        assert [span.speaker_id for span in spans][2:] == ['SYS_EXTRA_FEMALE', 'SYS_EXTRA_MALE', 'SYS_CROWD']
        assert project.db.execute("SELECT count(*) FROM script_warnings WHERE code='unresolved_temp'").fetchone()[0] == 2
        assert not any(span.speaker_id.startswith('TEMP_') for span in spans)


@pytest.mark.parametrize('bad', ['json', 'shape', 'coverage', 'evidence', 'gender', 'undeclared'])
def test_invalid_outputs_retry_only_to_bounded_limit(tmp_path, bad):
    with Project(tmp_path / bad / 'book', create=True) as project:
        _create(project, 'A boy spoke.')

        def respond(kind, payload):
            assert kind == 'script'
            if bad == 'json':
                raise ChatError('Chat response content was not valid JSON')
            if bad == 'shape':
                return {'segments': []}
            result = _script(payload)
            if bad == 'coverage':
                result['segments'][0]['first'] = 2
            elif bad == 'undeclared':
                result['segments'][0]['speaker_id'] = 'TEMP_MISSING'
            else:
                result['temp_entities'] = [_entity('TEMP_BOY', 'boy', 'A boy spoke.')]
                if bad == 'evidence':
                    result['temp_entities'][0]['sample_context'] = 'invented'
                else:
                    result['temp_entities'][0]['gender'] = 'invented'
            return result

        chat = Endpoint(respond)
        with pytest.raises((ChatError, ValueError)):
            prepare_chapter(project, project.chapters()[0], chat)
        assert len(chat.calls) == MAX_SCHEMA_ATTEMPTS
        assert project.status(1, 'translate', 'vi') != 'done'
        assert project.db.execute("SELECT state FROM work WHERE kind='script'").fetchone() == ('failed',)
        with pytest.raises(ValueError):
            validate_chapter(project, 1)


def test_invalid_json_can_recover_before_exhaustion(tmp_path):
    attempts = 0
    with Project(tmp_path / 'book', create=True) as project:
        _create(project, 'The door opened.')

        def respond(kind, payload):
            nonlocal attempts
            if kind == 'reconcile':
                return {'mappings': []}
            attempts += 1
            if attempts == 1:
                raise ChatError('Chat response content was not valid JSON')
            if attempts == 2:
                raise ChatSchemaError('at $: missing required keys: segments')
            return _script(payload)

        chat = Endpoint(respond)
        assert prepare_chapter(project, project.chapters()[0], chat)
        assert attempts == 3
        assert 'Previous response JSON did not match the required schema.' in chat.calls[2][2]


@pytest.mark.parametrize('uncertain_kind', ['script', 'reconcile'])
def test_uncertain_receipts_require_exact_approval_and_resume_completed_work(tmp_path, uncertain_kind):
    root = tmp_path / uncertain_kind / 'book'
    with Project(root, create=True) as project:
        _create(project, 'The door opened.')

        def disconnect(kind, payload):
            if kind == uncertain_kind:
                raise ChatError('Connection interrupted', uncertain=True)
            return _script(payload)

        chat = Endpoint(disconnect)
        with pytest.raises(UncertainError):
            prepare_chapter(project, project.chapters()[0], chat)
        key = tuple(project.db.execute("SELECT chapter,kind,version,unit FROM work WHERE state='uncertain'").fetchone())
        before = len(chat.calls)
        with pytest.raises(UncertainError):
            prepare_chapter(project, project.chapters()[0], chat)
        assert len(chat.calls) == before
    with Project(root) as project:
        chat = Endpoint()
        with pytest.raises(UncertainError):
            prepare_chapter(project, project.chapters()[0], chat, retry_uncertain={(1, 'translate', 'vi', 0)})
        assert not chat.calls
        assert prepare_chapter(project, project.chapters()[0], chat, retry_uncertain={key})
        assert [kind for kind, _, _ in chat.calls] == (
            ['script', 'reconcile'] if uncertain_kind == 'script' else ['reconcile'])


def test_pause_resume_uses_1000_to_1500_words_and_previous_250_words(tmp_path):
    text = ' '.join(f'word{index}.' for index in range(2600))
    paused = False
    with Project(tmp_path / 'book', create=True) as project:
        _create(project, text)

        def pause_after_reply(kind, payload):
            nonlocal paused
            paused = True
            return _script(payload)

        first = Endpoint(pause_after_reply)
        assert not prepare_chapter(project, project.chapters()[0], first, pause=lambda: paused)
        assert len(first.calls) == 1
        with pytest.raises(ValueError):
            validate_chapter(project, 1)
        resumed = Endpoint()
        assert prepare_chapter(project, project.chapters()[0], resumed)
        script_calls = [payload for kind, payload, _ in first.calls + resumed.calls if kind == 'script']
        assert len(script_calls) == 2
        sources = [''.join(sentence['text'] for sentence in payload['sentences']) for payload in script_calls]
        assert ''.join(sources) == text
        assert all(1000 <= len(source.split()) <= 1500 for source in sources)
        assert script_calls[1]['previous_context'].split() == sources[0].split()[-250:]
        assert script_calls[0]['previous_context'] == ''


def test_manual_speaker_listener_translation_and_valid_metadata_survive_force(tmp_path):
    first = 'Keep this.\n'
    text = first + 'Replace this.'
    with Project(tmp_path / 'book', create=True) as project:
        _create(project, text)
        with project.db:
            alice = register_character(project, 'Alice')
            bob = register_character(project, 'Bob')
            project.apply_analysis(1, 0, len(text), [
                AnalysisSpan(0, len(first), 'character', alice, 'character', bob),
                AnalysisSpan(len(first), len(text), 'narrator', 'SYS_NARRATOR')], [], {})
            span = project.spans(1)[0]
            project.db.execute('''UPDATE spans SET manual=1,addressee_manual=1,segment_type='inner_thought',
                speaker_id=?,emotion='calm',pov_type='first_person',pov_character_id=? WHERE id=?''',
                               (alice, alice, span.id))
        project.set_translation(span.id, 'vi', 'Bản sửa tay nguyên vẹn.')

        def respond(kind, payload):
            if kind == 'reconcile':
                return {'mappings': []}
            assert payload['manual_context'][0]['speaker_id'] == alice
            return _script(payload, [_segment(sentence['id'], sentence['id'], speaker=bob, kind='dialogue',
                                              listener=alice) for sentence in payload['sentences']])

        assert prepare_chapter(project, project.chapters()[0], Endpoint(respond), force=True)
        kept = project.spans(1, 'vi')[0]
        assert kept.id == span.id and kept.manual and kept.addressee_manual
        assert kept.character_id == internal_id(project, alice)
        assert kept.addressee_id == internal_id(project, bob)
        assert kept.translation == 'Bản sửa tay nguyên vẹn.'
        assert (kept.segment_type, kept.speaker_id, kept.emotion, kept.pov_character_id) == (
            'inner_thought', alice, 'calm', alice)


def test_unknown_ids_warn_locally_and_incomplete_or_missing_translation_never_render(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        _create(project, 'An unknown voice called.')
        chat = Endpoint(lambda kind, payload: {'mappings': []} if kind == 'reconcile' else _script(
            payload, [_segment(last=len(payload['sentences']), speaker='char_missing', kind='dialogue')]))
        assert prepare_chapter(project, project.chapters()[0], chat)
        span = project.spans(1, 'vi')[0]
        assert span.speaker_id == 'SYS_EXTRA_MALE'
        assert voice_role_for_span(project, span) == 'extra_male'
        assert project.db.execute("SELECT code FROM script_warnings WHERE chapter=1").fetchone() == ('invalid_speaker_id',)
        with project.db:
            project.db.execute('DELETE FROM translations')
        validate_chapter(project, 1, 'original')
        with pytest.raises(ValueError):
            validate_chapter(project, 1, 'vi')
        with project.db:
            project.save_generated(1, 'vi', {span.id: 'Tiếng gọi.'})
            project.db.execute("DELETE FROM script_chunks WHERE unit=-1")
        with pytest.raises(ValueError):
            validate_chapter(project, 1, 'original')
        assert len(chat.calls) == 2


def test_endpoint_consent_is_required_before_any_receipt_or_request(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        _create(project, 'The door opened.')
        with project.db:
            project.db.execute('DELETE FROM consent')
        chat = Endpoint()
        with pytest.raises(ValueError, match='quyền'):
            prepare_chapter(project, project.chapters()[0], chat)
        assert not chat.calls
        assert not project.db.execute("SELECT 1 FROM work WHERE state='uncertain'").fetchone()
