from __future__ import annotations

import copy
import hashlib
import http.client
import io
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

from story_audiobook.pipeline.backend import UncertainError
from story_audiobook.chat.chat_client import ChatClient, ChatConfig, ChatError, ChatSchemaError, MAX_SCHEMA_ATTEMPTS
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.legacy_runs import discover_legacy, import_legacy
from story_audiobook.projects.registry import internal_id, register_character, registry, resolve_id, voice_role
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.projects.volume_prescan import (
    chapter_pov, eligible, prescan_pending, prescan_volume, volume_characters,
)
from story_audiobook.projects.volume_runs import delete_run, list_runs, new_run, select_run


class Endpoint:
    config = ChatConfig('http://127.0.0.1:8765/v1', 'fixture', 'json_schema')

    def __init__(self, respond=None):
        self.respond = respond or _named_scan
        self.calls = []

    def complete(self, instruction, payload, schema, *, kind):
        self.calls.append((kind, copy.deepcopy(payload), instruction, copy.deepcopy(schema)))
        assert kind == 'prescan'
        return self.respond(payload)


def _append(project, texts, suffix='.epub', *, included=None, consent=True):
    number = len(project.volumes()) + 1
    source = project.root.parent / f'volume-{number}{suffix}'
    source.write_bytes((str(number) + '\n' + '\n'.join(texts)).encode('utf-8'))
    selected = included if included is not None else [True] * len(texts)
    volume = project.append_volume(source, [DraftChapter(f'Chapter {i}', text, use)
                                           for i, (text, use) in enumerate(zip(texts, selected, strict=True), 1)])
    if consent:
        project.allow_endpoint(Endpoint.config.base_url)
    return volume


def _row(identity, name, chapter, quote, *, aliases=(), gender='female', traits='quiet'):
    return {'id': identity, 'canonical_name': name, 'aliases': list(aliases), 'gender': gender,
            'traits': traits, 'evidence': [{'chapter': chapter, 'quote': quote}]}


def _povs(payload, identity=None):
    return [{'chapter': row['id'], 'pov_type': 'first_person' if identity else 'third_person',
             'pov_character_id': identity} for row in payload['chapters']]


def _records(root):
    return [json.loads(line) for line in (root / 'chat-errors.jsonl').read_text(encoding='utf-8').splitlines()]


def _named_scan(payload):
    existing = next((row['id'] for row in payload['registry'] if row['canonical_name'] == 'Alice'), None)
    identity = existing or 'char_model_proposal'
    named = next((row for row in payload['chapters'] if 'Alice' in row['text']), None)
    rows = []
    if named:
        aliases = ['the girl with the red ribbon'] if any(
            'the girl with the red ribbon' in row['text'] for row in payload['chapters']) else []
        rows = [_row(identity, 'Alice', named['id'], named['text'], aliases=aliases)]
        if aliases and aliases[0] not in named['text']:
            descriptor = next(row for row in payload['chapters'] if aliases[0] in row['text'])
            rows[0]['evidence'].append({'chapter': descriptor['id'], 'quote': descriptor['text']})
    return {'new_or_updated_characters': rows, 'chapter_povs': _povs(payload, identity if named or existing else None)}


def _repair_scan(payload):
    return {'patches': [{**{key: target[key] for key in
                           ('character_index', 'character_id', 'evidence_index')},
                         **target['source_excerpts'][0]}
                        for target in payload['evidence_repairs']]}


def test_whole_active_volume_resolves_early_descriptor_and_persists_povs_before_scripts(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['I saw the girl with the red ribbon.', 'We walked home.',
                                   'The girl with the red ribbon said, "I am Alice."', '   '],
                         included=[True, True, True, False])
        chat = Endpoint()
        assert eligible(project, volume) and prescan_pending(project, volume)
        assert prescan_volume(project, volume, chat)
        kind, payload, instruction, schema = chat.calls[0]
        assert kind == 'prescan'
        assert [row['id'] for row in payload['chapters']] == [1, 2, 3]
        assert set(payload) == {'volume_id', 'chapters', 'registry', 'system_roles'}
        assert 'target_language' not in payload
        assert 'voice_id' not in json.dumps(schema)
        assert schema['additionalProperties'] is False
        assert schema['properties']['chapter_povs']['type'] == 'array'
        alice = resolve_id(project, 'Alice')
        assert alice and alice.startswith('char_') and alice != 'char_model_proposal'
        assert resolve_id(project, 'the girl with the red ribbon') == alice
        assert volume_characters(project, volume) == [alice]
        assert not prescan_pending(project, volume)
        for chapter in (1, 2, 3):
            assert chapter_pov(project, chapter) == {'pov_type': 'first_person', 'pov_character_id': alice}
        assert chapter_pov(project, 4) is None
        assert project.status(1, 'prescan', '') == 'done'
        assert project.status(1, 'script', 'vi') == 'pending'
        assert all(project.spans(chapter) == [] for chapter in (1, 2, 3))
        assert len(chat.calls) == 1


def test_skipped_postscript_is_not_sent_or_assigned_pov_and_reselection_invalidates_cache(tmp_path):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['Alice waited.', 'I thank my publisher.'], included=[True, False])
        chat = Endpoint()
        assert prescan_volume(project, volume, chat)
        assert [row['text'] for row in chat.calls[0][1]['chapters']] == ['Alice waited.']
        assert chapter_pov(project, 2) is None
        assert not prescan_pending(project, volume)
        with project.script_transaction():
            project.db.execute('UPDATE chapters SET included=1 WHERE id=2')
        assert prescan_pending(project, volume)
        assert prescan_volume(project, volume, chat)
        assert [row['id'] for row in chat.calls[-1][1]['chapters']] == [1, 2]
        assert chapter_pov(project, 2) is not None
    with Project(root) as project:
        assert all(c.included for c in project.chapters())
        assert not prescan_pending(project, volume)


def test_third_person_volume_keeps_collectives_out_of_registry(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['The students cheered.', 'The crowd went home.'])
        chat = Endpoint(lambda payload: {'new_or_updated_characters': [], 'chapter_povs': _povs(payload)})
        assert prescan_volume(project, volume, chat)
        assert volume_characters(project, volume) == [] and registry(project) == []
        assert chapter_pov(project, 1) == {'pov_type': 'third_person', 'pov_character_id': None}
        assert chapter_pov(project, 2) == {'pov_type': 'third_person', 'pov_character_id': None}


def test_later_volume_reuses_alias_registry_locked_voice_and_manual_metadata_on_reopen(tmp_path):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        first = _append(project, ['the girl with the red ribbon called herself Alice.'])
        assert prescan_volume(project, first, Endpoint())
        alice = resolve_id(project, 'Alice')
        role = voice_role(project, alice)
        project.set_voice('vi', role, 'vieneu:local', 'paid preset', True)
        with project.script_transaction():
            project.db.execute('UPDATE characters SET gender=?,traits=? WHERE public_id=?',
                               ('other', 'manually confirmed traits', alice))
            project.apply_analysis(1, 0, len(project.chapters()[0].text),
                                   [AnalysisSpan(0, len(project.chapters()[0].text), 'character', alice)], [], {})
        span = project.spans(1)[0]
        project.set_speaker(span.id, 'character', span.character_id)
        project.set_translation(span.id, 'vi', 'Bản dịch thủ công')
        second = _append(project, ['the girl with the red ribbon returned.'], suffix='.pdf')
        chat = Endpoint(lambda payload: {'new_or_updated_characters': [], 'chapter_povs': _povs(payload, alice)})
        assert prescan_volume(project, second, chat)
        inherited = chat.calls[0][1]['registry']
        assert inherited == [{'id': alice, 'canonical_name': 'Alice', 'aliases': ['the girl with the red ribbon'],
                              'gender': 'other', 'traits': 'manually confirmed traits'}]
        assert volume_characters(project, second) == [alice]
    with Project(root) as project:
        unused = Endpoint(lambda _: pytest.fail('Cached scan must not send a second paid request'))
        assert prescan_volume(project, first, unused)
        assert prescan_volume(project, second, unused)
        assert resolve_id(project, 'the girl with the red ribbon') == alice
        assert len(registry(project)) == 1
        assert registry(project)[0]['traits'] == 'manually confirmed traits'
        assert project.voice_assignments('vi', 'vieneu') == {role: ('vieneu:local', 'paid preset', True)}
        preserved = project.spans(1, 'vi')[0]
        assert preserved.id == span.id and preserved.manual and preserved.translation == 'Bản dịch thủ công'
        assert chapter_pov(project, 2)['pov_character_id'] == alice
        assert not unused.calls


def test_existing_character_updates_only_fill_empty_metadata_and_keep_manual_name_and_voice(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Alice, also called Alicia, waited.'])
        with project.script_transaction():
            alice = register_character(project, 'Alice', gender='other', traits='manual traits')
        role = voice_role(project, alice)
        project.set_voice('vi', role, 'vieneu:local', 'locked', True)
        chat = Endpoint(lambda payload: {'new_or_updated_characters': [
            _row(alice, 'Alicia', 1, payload['chapters'][0]['text'], aliases=['Alice'])],
            'chapter_povs': _povs(payload, alice)})
        assert prescan_volume(project, volume, chat)
        row, = registry(project)
        assert row['id'] == alice and row['canonical_name'] == 'Alice'
        assert row['gender'] == 'other' and row['traits'] == 'manual traits'
        assert resolve_id(project, 'Alicia') == alice
        assert project.voice_assignments('vi', 'vieneu')[role] == ('vieneu:local', 'locked', True)


@pytest.mark.parametrize(('failure', 'validation_code'), [
    ('schema', None), ('voice', None), ('invalid_pov_type', None),
    ('invalid_id', 'identity'), ('duplicate_id', 'identity'), ('blank_name', 'identity'),
    ('untrimmed_name', 'identity'), ('group', 'identity'), ('system_name', 'identity'),
    ('reserved_name', 'identity'), ('generic_name', 'identity'),
    ('missing_evidence', 'evidence'), ('quote', 'evidence'), ('blank_quote', 'evidence'),
    ('unknown_evidence_chapter', 'evidence'), ('alias', 'alias'), ('name_evidence', 'alias'),
    ('conflicting_alias', 'alias'), ('existing_alias_conflict', 'alias'), ('multiple_alias_owners', 'alias'),
    ('unknown_pov', 'pov'), ('third_person_identity', 'pov'),
    ('missing_pov', 'pov'), ('duplicate_pov', 'pov'), ('outside_pov', 'pov'),
])
def test_invalid_prescan_retries_are_atomic_and_never_create_partial_registry(tmp_path, failure, validation_code):
    text = 'Alice stood with the students, the girl, Bob and Carol.'
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, [text])
        with project.script_transaction():
            bob = register_character(project, 'Bob', traits='manual')
            register_character(project, 'Carol', traits='manual')
        calls = 0

        def respond(payload):
            nonlocal calls
            calls += 1
            assert [row['canonical_name'] for row in registry(project)] == ['Bob', 'Carol']
            assert chapter_pov(project, 1) is None
            if 'evidence_repairs' in payload:
                return _repair_scan(payload)
            result = _named_scan(payload)
            if calls == 1:
                if failure == 'schema':
                    return {'new_or_updated_characters': []}
                character = result['new_or_updated_characters'][0]
                if failure == 'voice':
                    character['voice_id'] = 'forbidden'
                elif failure == 'invalid_pov_type':
                    result['chapter_povs'][0]['pov_type'] = 'Private POV'
                elif failure == 'invalid_id':
                    character['id'] = 'Private identity'
                elif failure == 'duplicate_id':
                    result['new_or_updated_characters'].append(copy.deepcopy(character))
                elif failure == 'blank_name':
                    character['canonical_name'] = ' '
                elif failure == 'untrimmed_name':
                    character['canonical_name'] = ' Alice '
                elif failure == 'group':
                    result['new_or_updated_characters'].append(_row('char_crowd', 'students', 1, text))
                elif failure == 'system_name':
                    character['canonical_name'] = 'narrator'
                elif failure == 'reserved_name':
                    character['canonical_name'] = 'char_private'
                elif failure == 'generic_name':
                    character['canonical_name'] = 'the girl'
                elif failure == 'missing_evidence':
                    character['evidence'] = []
                elif failure == 'quote':
                    character['evidence'][0]['quote'] = 'invented quote'
                elif failure == 'blank_quote':
                    character['evidence'][0]['quote'] = ' '
                elif failure == 'unknown_evidence_chapter':
                    character['evidence'][0]['chapter'] = 999
                elif failure == 'alias':
                    character['aliases'] = ['invented alias']
                elif failure == 'name_evidence':
                    character['canonical_name'] = 'Private name'
                elif failure == 'conflicting_alias':
                    character['aliases'] = ['Bob']
                    result['new_or_updated_characters'].append(_row(bob, 'Bob', 1, text))
                elif failure == 'existing_alias_conflict':
                    character['id'] = bob
                    character['aliases'] = ['Carol']
                elif failure == 'multiple_alias_owners':
                    character['aliases'] = ['Bob', 'Carol']
                elif failure == 'unknown_pov':
                    result['chapter_povs'][0]['pov_character_id'] = 'char_missing'
                elif failure == 'third_person_identity':
                    result['chapter_povs'][0]['pov_type'] = 'third_person'
                elif failure == 'missing_pov':
                    result['chapter_povs'] = []
                elif failure == 'duplicate_pov':
                    result['chapter_povs'] *= 2
                elif failure == 'outside_pov':
                    result['chapter_povs'][0]['chapter'] = 999
            return result

        chat = Endpoint(respond)
        if failure in {'alias', 'name_evidence', 'conflicting_alias', 'existing_alias_conflict',
                       'multiple_alias_owners'}:
            with pytest.raises(ValueError):
                prescan_volume(project, volume, chat)
            assert len(chat.calls) == 1
            assert {row['canonical_name'] for row in registry(project)} == {'Bob', 'Carol'}
            assert chapter_pov(project, 1) is None
            assert project.status(1, 'prescan', '') == 'failed'
            records = _records(project.root)
            assert len(records) == 1 and records[0]['validation_code'] == 'alias'
            assert records[0]['detail'] == 'Bí danh phải có bằng chứng nguyên văn và trỏ tới một nhân vật hợp lệ.'
            assert all(value not in str(records) for value in (
                text, 'Alice', 'Bob', 'Carol', 'invented alias', 'Private name'))
            return
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 2
        if validation_code == 'evidence':
            repair = chat.calls[1][1]
            assert set(repair) == {'evidence_repairs', 'registry'}
            assert len(repair['evidence_repairs']) == 1
            target = repair['evidence_repairs'][0]
            assert (target['character_index'], target['character_id'], target['evidence_index']) == (
                0, 'char_model_proposal', 0)
            assert target['problem'] and target['canonical_name'] == 'Alice'
        else:
            assert 'chapters' in chat.calls[1][1]
        assert {row['canonical_name'] for row in registry(project)} == {'Alice', 'Bob', 'Carol'}
        assert resolve_id(project, 'students') is None
        assert project.status(1, 'prescan', '') == 'done'
        assert chapter_pov(project, 1)['pov_character_id'] == resolve_id(project, 'Alice')
        records = _records(project.root)
        assert len(records) == 1
        record = records[0]
        assert (record['stage'], record['chapter'], record['unit'], record['offset'], record['attempt']) == (
            'prescan', 1, 0, 0, 1)
        if validation_code is None:
            assert 'validation_code' not in record
            assert record['failure_type'] == 'ChatSchemaError'
            assert record['reason'] == 'Chat response JSON did not match schema'
            assert record['detail'] == {
                'schema': 'at $: missing required keys: chapter_povs',
                'voice': 'at $.new_or_updated_characters[0]: unexpected property',
                'invalid_pov_type': 'at $.chapter_povs[0].pov_type: value not in allowed enum (first_person, third_person)',
            }[failure]
        else:
            assert record['validation_code'] == validation_code
            assert record['reason'] == 'Invalid volume prescan output'
            assert record['detail'] == {
                'identity': 'ID nhân vật hoặc vai hệ thống không hợp lệ.',
                'evidence': 'Bằng chứng phải khớp nguyên văn và vị trí câu nguồn.',
                'alias': 'Bí danh phải có bằng chứng nguyên văn và trỏ tới một nhân vật hợp lệ.',
                'pov': 'Loại POV và ID người kể không hợp lệ hoặc không khớp POV đã xác nhận.',
            }[validation_code]
        assert all(value not in str(records) for value in (
            text, 'Alice', 'Bob', 'Carol', 'students', 'the girl', 'char_private', 'char_missing',
            'char_model_proposal', 'invented quote', 'invented alias', 'Private identity', 'Private name',
            'Private POV', 'forbidden',
        ))


@pytest.mark.parametrize('schema_error', [False, True])
def test_prescan_validation_has_four_total_sends_and_leaves_retryable_failure_state(tmp_path, schema_error):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Alice waited.'])

        def respond(payload):
            if schema_error:
                raise ChatSchemaError('at $: missing required keys: chapter_povs')
            if 'evidence_repairs' in payload:
                result = _repair_scan(payload)
                result['patches'][0]['quote'] = 'not source'
                return result
            result = _named_scan(payload)
            result['new_or_updated_characters'][0]['evidence'][0]['quote'] = 'not source'
            return result

        chat = Endpoint(respond)
        with pytest.raises((ValueError, ChatSchemaError)):
            prescan_volume(project, volume, chat)
        assert len(chat.calls) == MAX_SCHEMA_ATTEMPTS == 4
        assert project.status(1, 'prescan', '') == 'failed'
        assert registry(project) == [] and chapter_pov(project, 1) is None
        assert prescan_pending(project, volume)
        records = _records(project.root)
        assert [row['attempt'] for row in records] == [1, 2, 3, 4]
        if schema_error:
            assert all('validation_code' not in row for row in records)
            assert all(row['detail'] == 'at $: missing required keys: chapter_povs' for row in records)
            assert [row['reason'] for row in records] == ['Chat response JSON did not match schema'] * 3 + [
                'Schema retries exhausted']
        else:
            assert all(row['validation_code'] == 'evidence' for row in records)
            assert all(row['detail'] == 'Bằng chứng phải khớp nguyên văn và vị trí câu nguồn.' for row in records)
            assert all(row['reason'] == 'Invalid volume prescan output' for row in records)
        assert 'Alice' not in str(records) and 'not source' not in str(records)
        retry = Endpoint() if schema_error else Endpoint(_repair_scan)
        assert prescan_volume(project, volume, retry)
        assert ('chapters' in retry.calls[0][1]) is schema_error


def test_evidence_repairs_preserve_good_evidence_metadata_and_povs_with_bounded_source(tmp_path):
    texts = ['START PRIVATE ' + 'rain ' * 2000 + 'Alice waited.' + 'wind ' * 2000 + ' END PRIVATE',
             'START SECRET ' + 'snow ' * 2000 + 'the girl waved.' + 'mist ' * 2000 + ' END SECRET',
             'Carol arrived. ' + 'trees ' * 2000 + 'Bob smiled. ' + 'grass ' * 2000]
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, texts)
        with project.script_transaction():
            alice = register_character(project, 'Alice', gender='other', traits='manual traits')
        role = voice_role(project, alice)
        project.set_voice('vi', role, 'vieneu:local', 'locked', True)
        rows = [_row(alice, 'Alice', 1, 'Alice waited.', aliases=['the girl'], traits='scan traits'),
                _row('char_bob', 'Bob', 3, 'Bob smiled.'),
                _row('char_carol', 'Carol', 3, 'Carol arrived.')]
        rows[0]['evidence'] += [{'chapter': 1, 'quote': 'invented private quote'},
                                {'chapter': 999, 'quote': 'the girl waved.'}]
        rows[2]['evidence'] = []
        original = {'new_or_updated_characters': rows,
                    'chapter_povs': [{'chapter': chapter, 'pov_type': 'first_person',
                                      'pov_character_id': alice} for chapter in (1, 2, 3)]}

        def respond(payload):
            if 'chapters' in payload:
                return copy.deepcopy(original)
            assert len(registry(project)) == 1 and chapter_pov(project, 1) is None
            assert set(payload) == {'evidence_repairs', 'registry'}
            targets = payload['evidence_repairs']
            assert [(row['character_index'], row['evidence_index']) for row in targets] == [(0, 1), (0, 2), (2, 0)]
            encoded = json.dumps(payload, ensure_ascii=False)
            assert all(text not in encoded for text in texts)
            assert all(secret not in encoded for secret in ('START PRIVATE', 'END PRIVATE', 'START SECRET',
                                                           'END SECRET', 'scan traits'))
            assert payload['registry'] == [{'id': alice, 'canonical_name': 'Alice', 'aliases': [],
                                           'gender': 'other', 'traits': 'manual traits'}]
            assert all(key not in encoded for key in ('chapter_povs', 'voice_id'))
            excerpts = [excerpt for target in targets for excerpt in target['source_excerpts']]
            assert excerpts and sum(len(row['quote']) for row in excerpts) <= 6400
            assert all(len(row['quote']) <= 320 and row['quote'] in texts[row['chapter'] - 1] for row in excerpts)
            reply = _repair_scan(payload)
            for patch, chapter, quote in zip(reply['patches'], (1, 2, 3),
                                             ('Alice waited.', 'the girl waved.', 'Carol arrived.'), strict=True):
                patch.update(chapter=chapter, quote=quote)
            return reply

        chat = Endpoint(respond)
        assert prescan_volume(project, volume, chat) and len(chat.calls) == 2
        saved = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        by_name = {row['canonical_name']: row for row in saved['new_or_updated_characters']}
        assert by_name['Alice'] == {**rows[0], 'evidence': [rows[0]['evidence'][0],
            {'chapter': 1, 'quote': 'Alice waited.'}, {'chapter': 2, 'quote': 'the girl waved.'}]}
        assert by_name['Bob']['evidence'] == rows[1]['evidence']
        assert by_name['Carol']['evidence'] == [{'chapter': 3, 'quote': 'Carol arrived.'}]
        assert saved['chapter_povs'] == original['chapter_povs']
        assert registry(project)[0]['traits'] == 'manual traits' and registry(project)[0]['gender'] == 'other'
        assert project.voice_assignments('vi', 'vieneu')[role] == ('vieneu:local', 'locked', True)
        assert all(chapter_pov(project, chapter)['pov_character_id'] == alice for chapter in (1, 2, 3))


def test_evidence_repairs_share_source_context_across_many_invalid_entries(tmp_path):
    names = [f'Alice{index:02}' for index in range(24)]
    texts = ['before ' * 200 + name + ' waited.' + ' after' * 200 for name in names]
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, texts)

        def respond(payload):
            if 'chapters' in payload:
                return {'new_or_updated_characters': [
                    _row(f'char_{index}', name, chapter['id'], 'wrong proof')
                    for index, (name, chapter) in enumerate(zip(names, payload['chapters'], strict=True))],
                    'chapter_povs': _povs(payload)}
            targets = payload['evidence_repairs']
            assert len(targets) == len(names)
            assert all(target['source_excerpts'] for target in targets)
            assert sum(len(excerpt['quote']) for target in targets
                       for excerpt in target['source_excerpts']) <= 6400
            return _repair_scan(payload)

        chat = Endpoint(respond)
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 2
        assert {row['canonical_name'] for row in registry(project)} == set(names)


@pytest.mark.parametrize('failure', ['schema', 'duplicate', 'foreign', 'unknown_position', 'missing',
                                     'nonexact', 'unknown_chapter', 'blank'])
def test_invalid_evidence_patches_retry_only_requested_items_atomically(tmp_path, failure):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Alice waited. Bob smiled.'])
        calls = 0

        def respond(payload):
            nonlocal calls
            calls += 1
            assert registry(project) == [] and chapter_pov(project, 1) is None
            if 'chapters' in payload:
                return {'new_or_updated_characters': [_row('char_alice', 'Alice', 1, 'PRIVATE bad Alice'),
                                                       _row('char_bob', 'Bob', 1, 'PRIVATE bad Bob')],
                        'chapter_povs': _povs(payload, 'char_alice')}
            reply = _repair_scan(payload)
            if calls == 2:
                patch = reply['patches'][0]
                if failure == 'schema':
                    patch['traits'] = 'PRIVATE metadata'
                elif failure == 'duplicate':
                    reply['patches'].append(copy.deepcopy(patch))
                elif failure == 'foreign':
                    patch['character_id'] = 'char_foreign'
                elif failure == 'unknown_position':
                    patch['evidence_index'] = 99
                elif failure == 'missing':
                    reply['patches'].pop()
                elif failure == 'nonexact':
                    patch['quote'] = 'PRIVATE invented repair'
                elif failure == 'unknown_chapter':
                    patch['chapter'] = 999
                elif failure == 'blank':
                    patch['quote'] = ' '
            return reply

        chat = Endpoint(respond)
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 3 and chat.calls[1][1] == chat.calls[2][1]
        assert {row['canonical_name'] for row in registry(project)} == {'Alice', 'Bob'}
        assert chapter_pov(project, 1)['pov_character_id'] == resolve_id(project, 'Alice')
        records = _records(project.root)
        assert [row['attempt'] for row in records] == [1, 2]
        assert 'PRIVATE' not in str(records) and 'char_foreign' not in str(records)


def test_exact_evidence_repair_still_requires_literal_name_and_alias_proof(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['A bell rang. Alice waited.'])
        calls = 0

        def respond(payload):
            nonlocal calls
            calls += 1
            if 'chapters' in payload:
                result = _named_scan(payload)
                result['new_or_updated_characters'][0]['evidence'][0]['quote'] = 'not source'
                return result
            assert registry(project) == [] and chapter_pov(project, 1) is None
            reply = _repair_scan(payload)
            reply['patches'][0]['quote'] = 'A bell rang.' if calls == 2 else 'Alice waited.'
            return reply

        chat = Endpoint(respond)
        assert prescan_volume(project, volume, chat) and len(chat.calls) == 3
        assert chat.calls[1][1]['evidence_repairs'][0]['evidence_index'] == 0
        assert chat.calls[2][1]['evidence_repairs'][0]['evidence_index'] == 1
        saved = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        assert saved['new_or_updated_characters'][0]['evidence'] == [
            {'chapter': 1, 'quote': 'A bell rang.'}, {'chapter': 1, 'quote': 'Alice waited.'}]
        assert [row['validation_code'] for row in _records(project.root)] == ['evidence', 'alias']

@pytest.mark.parametrize('separator', ['…', '...', ' … ', ' ... '])
def test_name_parts_separated_by_hesitation_keep_exact_evidence_and_reuse_saved_scan(tmp_path, separator):
    quote = f'My name is Inogashira{separator}Kokoro.'
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, [quote])
        character = _row('char_inogashira', 'Inogashira Kokoro', 1, quote, aliases=['Inogashira'])

        def respond(payload):
            assert 'chapters' in payload, 'Intact name parts need no paid evidence repair'
            return {'new_or_updated_characters': [character], 'chapter_povs': _povs(payload)}

        assert prescan_volume(project, volume, Endpoint(respond))
        identity = resolve_id(project, 'Inogashira Kokoro')
        assert identity and resolve_id(project, 'Inogashira') == identity
        saved = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        assert saved['new_or_updated_characters'][0]['evidence'] == character['evidence']
        assert prescan_volume(project, volume, Endpoint(lambda _: pytest.fail('Must reuse paid scan')))


@pytest.mark.parametrize('quote', ['Inogashira Ko-Ko…', 'Inogashira. Kokoro arrived.',
                                   'Inogashira\nKokoro', 'Inogashira…Ko…koro', 'Inogashira…Suzune'])
def test_hesitation_matching_never_completes_partial_names_or_joins_sentences(tmp_path, quote):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, [quote])
        chat = Endpoint(lambda payload: {'new_or_updated_characters': [
            _row('char_inogashira', 'Inogashira Kokoro', 1, quote)], 'chapter_povs': _povs(payload)})
        with pytest.raises(ValueError, match='cannot repair this label'):
            prescan_volume(project, volume, chat)
        assert len(chat.calls) == 1 and registry(project) == []


def build_chapter_two_epub(tmp_path: Path) -> Path:
    from test_quick_project import build_epub

    chapter_two_body = '</p><p>'.join([
        '“My name’s Hirata Yousuke.”',
        'The helper, a girl wearing my high school’s uniform, gave her brave and frank opinion to the boy.',
        '“My name is Kushida Kikyou.”',
        '“Um… My name is Inogashira…Kokoro.”',
    ])
    return build_epub(
        tmp_path / 'sample_volume.epub',
        ['en'],
        [
            ('Chapter 1: Morning', 'The bus rolled quietly toward the school gate.'),
            ('Chapter 2: Introductions', chapter_two_body),
            ('Chapter 3: After School', 'Students left the homeroom in small groups.'),
        ],
    )


def test_example_chapter_two_accepts_full_name_with_spoken_hesitation(tmp_path: Path) -> None:
    from story_audiobook.projects.importers import load_epub

    source = build_chapter_two_epub(tmp_path)
    chapters, _ = load_epub(source)
    chapter = next(row for row in chapters if row.title.startswith('Chapter 2:'))
    quote = next(line for line in chapter.text.splitlines() if 'My name is Inogashira…Kokoro.' in line)
    with Project(tmp_path / 'book', create=True) as project:
        volume = project.append_volume(source, [chapter])
        project.allow_endpoint(Endpoint.config.base_url)
        chat = Endpoint(lambda payload: {'new_or_updated_characters': [
            _row('char_inogashira', 'Inogashira Kokoro', project.chapters()[0].id, quote,
                 aliases=['Inogashira'])], 'chapter_povs': _povs(payload)})
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 1 and resolve_id(project, 'Inogashira Kokoro')

@pytest.mark.parametrize('alias', ['the helper, a girl wearing my high school’s uniform',
                                 'The Helper, A Girl Wearing My High School’s Uniform'])
def test_example_chapter_two_alias_case_keeps_exact_quotes_and_saved_scan(tmp_path: Path, alias) -> None:
    from story_audiobook.projects.importers import load_epub

    source = build_chapter_two_epub(tmp_path)
    chapters, _ = load_epub(source)
    chapter = next(row for row in chapters if row.title.startswith('Chapter 2:'))
    quote = 'The helper, a girl wearing my high school’s uniform, gave her brave and frank opinion to the boy.'
    assert quote in chapter.text
    with Project(tmp_path / 'book', create=True) as project:
        volume = project.append_volume(source, [chapter])
        project.allow_endpoint(Endpoint.config.base_url)
        cid = project.chapters()[0].id
        character = _row('char_kushida', 'Kushida Kikyou', cid, quote, aliases=[alias])
        character['evidence'].append({'chapter': cid, 'quote': 'My name is Kushida Kikyou.'})
        chat = Endpoint(lambda payload: {'new_or_updated_characters': [character], 'chapter_povs': _povs(payload)})
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 1
        identity = resolve_id(project, 'Kushida Kikyou')
        assert identity and resolve_id(project, alias) == identity
        saved = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        assert saved['new_or_updated_characters'][0]['evidence'] == character['evidence']
        assert prescan_volume(project, volume, Endpoint(lambda _: pytest.fail('Must reuse paid scan')))


def test_case_insensitive_label_never_accepts_a_case_changed_source_quote(tmp_path):
    from story_audiobook.projects.volume_prescan import _validate

    with Project(tmp_path / 'book', create=True) as project:
        _append(project, ['Alice greeted the helper.'])
        raw = {'new_or_updated_characters': [_row('char_alice', 'alice', 1, 'alice greeted the helper.')],
               'chapter_povs': [{'chapter': 1, 'pov_type': 'third_person', 'pov_character_id': None}]}
        with pytest.raises(ValueError) as error:
            _validate(project, raw, [{'id': 1, 'text': 'Alice greeted the helper.'}])
        assert error.value.code == 'evidence'




@pytest.mark.parametrize('missing_label', ['Alice', 'Sudou-kun'])
def test_evidence_repair_without_matching_label_stops_without_dropping_or_inventing_it(tmp_path, missing_label):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Only wind moved through an empty field. Sudou waited.'])
        character = (_row('char_alice', 'Alice', 1, 'Alice waited.') if missing_label == 'Alice' else
                     _row('char_sudou', 'Sudou', 1, 'Sudou waited.', aliases=['Sudou-kun']))

        def respond(payload):
            assert 'chapters' in payload, 'An absent label cannot be repaired with source evidence'
            return {'new_or_updated_characters': [copy.deepcopy(character)], 'chapter_povs': _povs(payload)}

        chat = Endpoint(respond)
        with pytest.raises(ValueError, match=rf'new_or_updated_characters\[0\].*{missing_label}') as error:
            prescan_volume(project, volume, chat)
        assert error.value.path == '/new_or_updated_characters/0/' + (
            'canonical_name' if missing_label == 'Alice' else 'aliases')
        assert len(chat.calls) == 1 and project.status(1, 'prescan', '') == 'failed'
        assert registry(project) == [] and chapter_pov(project, 1) is None
        saved = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        assert saved['new_or_updated_characters'] == [character]
        retry = Endpoint(lambda _: pytest.fail('Saved absent labels must fail locally'))
        with pytest.raises(ValueError, match=missing_label):
            prescan_volume(project, volume, retry)
        assert not retry.calls
        assert missing_label not in str(_records(project.root))


@pytest.mark.parametrize('conflict', ['registry_owner', 'proposed_owner'])
def test_invalid_quotes_do_not_hide_alias_identity_conflicts(tmp_path, conflict):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Alice waited. Bob smiled.'])
        with project.script_transaction():
            bob = register_character(project, 'Bob')
        first = _row('char_alice', 'Alice', 1, 'invented quote', aliases=['Bob'])
        second = _row(bob, 'Bob', 1, 'Bob smiled.')
        if conflict == 'registry_owner':
            first['id'] = bob
            first['aliases'] = ['Alice']
            with project.script_transaction():
                register_character(project, 'Alice')
            rows = [first]
        else:
            rows = [first, second]
        chat = Endpoint(lambda payload: {'new_or_updated_characters': rows, 'chapter_povs': _povs(payload)})
        with pytest.raises(ValueError) as error:
            prescan_volume(project, volume, chat)
        assert error.value.code == 'alias'
        assert len(chat.calls) == 1 and chapter_pov(project, 1) is None
        assert project.status(1, 'prescan', '') == 'failed'


@pytest.mark.parametrize('resume', [False, True])
def test_repaired_sudou_quote_is_kept_when_alias_needs_another_target(tmp_path, resume):
    root = tmp_path / 'book'
    text = 'Sudou arrived. ' + 'rain ' * 2000 + 'Sudou waited. ' + 'wind ' * 2000 + 'Sudou-kun waved.'
    original = _row('char_sudou', 'Sudou', 1, 'Sudou arrived.', aliases=['Sudou-kun'])
    original['evidence'].append({'chapter': 1, 'quote': 'Sudou-kun invented this quote.'})
    paused = False

    def respond(payload):
        nonlocal paused
        if 'chapters' in payload:
            return {'new_or_updated_characters': [copy.deepcopy(original)], 'chapter_povs': _povs(payload)}
        target, = payload['evidence_repairs']
        assert target['character_id'] == 'char_sudou'
        assert sum(len(excerpt['quote']) for excerpt in target['source_excerpts']) <= 6400
        assert text not in json.dumps(payload)
        reply = _repair_scan(payload)
        if target['evidence_index'] == 1:
            reply['patches'][0].update(chapter=1, quote='Sudou waited.')
            paused = resume
        else:
            assert target['evidence_index'] == 2
            assert target['missing_labels'] == ['Sudou-kun']
            assert target['evidence'] is None
            reply['patches'][0].update(chapter=1, quote='Sudou-kun waved.')
        return reply

    with Project(root, create=True) as project:
        volume = _append(project, [text])
        chat = Endpoint(respond)
        assert prescan_volume(project, volume, chat, pause=lambda: paused) is (not resume)
        assert len(chat.calls) == (2 if resume else 3)
    with Project(root) as project:
        if resume:
            retry = Endpoint(respond)
            assert prescan_volume(project, volume, retry)
            assert len(retry.calls) == 1 and 'evidence_repairs' in retry.calls[0][1]
        saved = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        assert saved['new_or_updated_characters'][0]['evidence'] == [
            {'chapter': 1, 'quote': 'Sudou arrived.'}, {'chapter': 1, 'quote': 'Sudou waited.'},
            {'chapter': 1, 'quote': 'Sudou-kun waved.'}]
        assert resolve_id(project, 'Sudou-kun') == resolve_id(project, 'Sudou')


def test_initial_alias_only_failure_appends_exact_targets_without_reproving_inherited_labels(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        text = 'Sudou arrived. ' + 'rain ' * 2000 + 'Sudou-kun waved. ' + 'wind ' * 2000 + 'Chief nodded.'
        volume = _append(project, [text])
        with project.script_transaction():
            sudou = register_character(project, 'Sudou', aliases=['Old name'])

        def respond(payload):
            if 'chapters' in payload:
                return {'new_or_updated_characters': [_row(sudou, 'Sudou', 1, 'Sudou arrived.',
                        aliases=['Old name', 'Sudou-kun', 'Chief'])], 'chapter_povs': _povs(payload)}
            targets = payload['evidence_repairs']
            assert [(target['evidence_index'], target['missing_labels']) for target in targets] == [
                (1, ['Sudou-kun']), (2, ['Chief'])]
            assert all(target['evidence'] is None for target in targets)
            assert sum(len(excerpt['quote']) for target in targets
                       for excerpt in target['source_excerpts']) <= 6400
            reply = _repair_scan(payload)
            for patch, quote in zip(reply['patches'], ('Sudou-kun waved.', 'Chief nodded.'), strict=True):
                patch.update(chapter=1, quote=quote)
            reply['patches'].reverse()
            return reply

        chat = Endpoint(respond)
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 2
        saved = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        assert saved['new_or_updated_characters'][0]['evidence'] == [
            {'chapter': 1, 'quote': 'Sudou arrived.'}, {'chapter': 1, 'quote': 'Sudou-kun waved.'},
            {'chapter': 1, 'quote': 'Chief nodded.'}]
        assert resolve_id(project, 'Old name') == resolve_id(project, 'Chief') == sudou


def test_failed_saved_draft_that_is_valid_now_merges_locally_without_another_send(tmp_path):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['Alice waited.'])
        paused = False

        def respond(payload):
            nonlocal paused
            paused = True
            result = _named_scan(payload)
            result['new_or_updated_characters'][0]['evidence'][0]['quote'] = 'wrong quote'
            return result

        assert not prescan_volume(project, volume, Endpoint(respond), pause=lambda: paused)
        saved = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        saved['new_or_updated_characters'][0]['evidence'][0]['quote'] = 'Alice waited.'
        saved['_repair_attempts'] = MAX_SCHEMA_ATTEMPTS
        with project.script_transaction():
            project.db.execute("UPDATE volume_prescans SET state='failed',result=?", (json.dumps(saved),))
            project.db.execute("UPDATE work SET state='failed' WHERE kind='prescan'")
            project.db.execute('DELETE FROM consent')
    with Project(root) as project:
        chat = Endpoint(lambda _: pytest.fail('A locally valid paid draft must not be sent again'))
        assert prescan_volume(project, volume, chat)
        assert not chat.calls and resolve_id(project, 'Alice') is not None
        assert chapter_pov(project, 1)['pov_character_id'] == resolve_id(project, 'Alice')


def test_paused_evidence_repair_reopens_with_original_draft_and_remaining_send_budget(tmp_path):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['Alice waited.'])
        paused = False

        def respond(payload):
            nonlocal paused
            paused = True
            result = _named_scan(payload)
            result['new_or_updated_characters'][0]['evidence'][0]['quote'] = 'not source'
            return result

        chat = Endpoint(respond)
        assert not prescan_volume(project, volume, chat, pause=lambda: paused)
        assert len(chat.calls) == 1 and project.status(1, 'prescan', '') == 'pending'
    with Project(root) as project:
        with project.script_transaction():
            project.db.execute('DELETE FROM consent')
        project.allow_endpoint(Endpoint.config.base_url)
        chat = Endpoint(lambda payload: {})
        chat.config = ChatConfig('http://127.0.0.1:9999/v1', 'replacement-model', 'prompt')
        with pytest.raises(ValueError, match='quyền'):
            prescan_volume(project, volume, chat)
        assert not chat.calls
        project.allow_endpoint(chat.config.base_url)
        with pytest.raises(ChatSchemaError):
            prescan_volume(project, volume, chat)
        assert len(chat.calls) == 3 and all(set(row[1]) == {'evidence_repairs', 'registry'} for row in chat.calls)
        assert [row['attempt'] for row in _records(root)] == [1, 2, 3, 4]
        assert project.status(1, 'prescan', '') == 'failed' and registry(project) == []
        retry = Endpoint(_repair_scan)
        assert prescan_volume(project, volume, retry)
        assert len(retry.calls) == 1 and set(retry.calls[0][1]) == {'evidence_repairs', 'registry'}


@pytest.mark.parametrize('uncertain_attempt', [2, 4])
def test_uncertain_evidence_repair_requires_approval_and_never_resends_source(tmp_path, uncertain_attempt):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['Alice waited.'])
        calls = 0

        def respond(payload):
            nonlocal calls
            calls += 1
            if calls == uncertain_attempt:
                raise ChatError('Connection interrupted', uncertain=True)
            if 'chapters' in payload:
                result = _named_scan(payload)
                result['new_or_updated_characters'][0]['evidence'][0]['quote'] = 'not source'
                return result
            return {}

        chat = Endpoint(respond)
        with pytest.raises(UncertainError):
            prescan_volume(project, volume, chat)
        assert len(chat.calls) == uncertain_attempt
        assert all(set(row[1]) == {'evidence_repairs', 'registry'} for row in chat.calls[1:])
        assert project.status(1, 'prescan', '') == 'uncertain' and registry(project) == []
    with Project(root) as project:
        chat = Endpoint(_repair_scan)
        chat.config = ChatConfig(chat.config.base_url, 'replacement-model', 'prompt')
        for approval in (False, {(2, 'prescan', '', 0)}, {(1, 'prescan', '', 1)}):
            with pytest.raises(UncertainError):
                prescan_volume(project, volume, chat, retry_uncertain=approval)
        assert not chat.calls
        assert prescan_volume(project, volume, chat, retry_uncertain={(1, 'prescan', '', 0)})
        assert len(chat.calls) == 1 and set(chat.calls[0][1]) == {'evidence_repairs', 'registry'}


def test_remapped_pending_evidence_draft_keeps_unknown_chapter_invalid():
    from story_audiobook.projects.volume_prescan import remap_result

    raw = {'new_or_updated_characters': [_row('char_alice', 'Alice', 2, 'Alice waited.')],
           'chapter_povs': [{'chapter': 1, 'pov_type': 'first_person', 'pov_character_id': 'char_alice'}],
           '_repair_attempts': 1}
    copied = json.loads(remap_result(json.dumps(raw), {'char_alice': 'char_new'}, {1: 2}))
    assert copied['new_or_updated_characters'][0]['evidence'][0]['chapter'] == 0
    assert copied['new_or_updated_characters'][0]['id'] == 'char_new'
    assert copied['chapter_povs'][0] == {'chapter': 2, 'pov_type': 'first_person', 'pov_character_id': 'char_new'}
    assert copied['_repair_attempts'] == 1


def test_prescan_output_token_limit_fails_after_one_send_without_committing_registry(tmp_path, monkeypatch):
    result = {'new_or_updated_characters': [_row('char_model_proposal', 'Alice', 1, 'Alice waited.')],
              'chapter_povs': [{'chapter': 1, 'pov_type': 'first_person', 'pov_character_id': 'char_model_proposal'}]}
    body = json.dumps({'choices': [{'finish_reason': 'length', 'message': {'content': json.dumps(result)}}],
                       'usage': {'prompt_tokens': 31, 'completion_tokens': 9}}).encode('utf-8')

    def getresponse():
        wire = (f'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n').encode() + body
        response = http.client.HTTPResponse(Mock(makefile=Mock(return_value=io.BytesIO(wire))))
        response.begin()
        return response

    connection = Mock(spec=http.client.HTTPConnection)
    connection.getresponse.side_effect = getresponse
    monkeypatch.setattr(ChatClient, '_open_connection', lambda self: (connection, '/v1/chat/completions'))
    usage = []
    chat = ChatClient(Endpoint.config, on_usage=lambda *attempt: usage.append(attempt))
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Alice waited.'])
        with pytest.raises(ChatError, match='Chat response reached output token limit'):
            prescan_volume(project, volume, chat)
        connection.request.assert_called_once()
        assert project.status(1, 'prescan', '') == 'failed'
        assert project.db.execute('SELECT state,result FROM volume_prescans WHERE volume_id=?', (volume,)).fetchone() == (
            'failed', '')
        assert registry(project) == [] and chapter_pov(project, 1) is None
        assert prescan_pending(project, volume)
        records = _records(project.root)
        assert len(records) == 1 and records[0]['attempt'] == 1
        assert records[0]['reason'] == 'Chat response reached output token limit'
        assert 'validation_code' not in records[0]
        assert len(usage) == 1 and usage[0][:3] == ('prescan', 31, 9)
        context = usage[0][3]
        assert (context['chapter'], context['unit']) == (1, 0)
        assert context['request_id'] and records[0]['request_id'] == context['request_id']
        assert (project.root / records[0]['response_file']).read_bytes() == body


def test_registry_merge_failure_logs_safe_alias_detail_and_rolls_back_without_resending_volume(tmp_path, monkeypatch):
    secret = 'Private registry conflict involving Alice and hidden credentials'

    def fail_after_write(*args, **kwargs):
        register_character(*args, **kwargs)
        raise ValueError(secret)

    monkeypatch.setattr('story_audiobook.projects.registry.register_character', fail_after_write)
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Alice waited.'])
        chat = Endpoint()
        with pytest.raises(ValueError, match=secret):
            prescan_volume(project, volume, chat)
        assert len(chat.calls) == 1
        assert registry(project) == [] and chapter_pov(project, 1) is None
        assert project.status(1, 'prescan', '') == 'failed'
        records = _records(project.root)
        assert [row['attempt'] for row in records] == [1]
        assert all(row['reason'] == 'Invalid volume prescan output' for row in records)
        assert all(row['validation_code'] == 'alias' for row in records)
        assert all(row['detail'] == 'Bí danh phải có bằng chứng nguyên văn và trỏ tới một nhân vật hợp lệ.' for row in records)
        assert secret not in str(records) and 'Alice' not in str(records)


def test_paused_valid_paid_receipt_resumes_from_cache_without_a_second_send(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Alice waited.'])
        paused = False

        def respond(payload):
            nonlocal paused
            paused = True
            return _named_scan(payload)

        chat = Endpoint(respond)
        assert not prescan_volume(project, volume, chat, pause=lambda: paused)
        assert project.status(1, 'prescan', '') == 'done'
        alice = resolve_id(project, 'Alice')
        paused = False
        assert prescan_volume(project, volume, chat, pause=lambda: paused)
        assert len(chat.calls) == 1 and resolve_id(project, 'Alice') == alice
        assert not prescan_volume(project, volume, chat, pause=lambda: True)
        assert len(chat.calls) == 1


def test_pause_between_invalid_attempts_keeps_registry_empty_and_resumes_safely(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Alice waited.'])
        paused = False

        def respond(payload):
            nonlocal paused
            paused = True
            return {'new_or_updated_characters': [], 'chapter_povs': []}

        chat = Endpoint(respond)
        assert not prescan_volume(project, volume, chat, pause=lambda: paused)
        assert len(chat.calls) == 1 and registry(project) == []
        assert project.status(1, 'prescan', '') == 'pending'
        assert prescan_volume(project, volume, Endpoint())


def test_uncertain_prescan_requires_exact_anchor_approval_even_after_reopen_and_source_change(tmp_path):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['  ', 'Alice waited.', 'Alice returned.'], included=[False, True, True])

        def interrupted(_):
            raise ChatError('Connection interrupted', uncertain=True)

        chat = Endpoint(interrupted)
        with pytest.raises(UncertainError):
            prescan_volume(project, volume, chat)
        assert len(chat.calls) == 1
        assert project.status(2, 'prescan', '') == 'uncertain'
        assert chapter_pov(project, 2) is None and registry(project) == []
    with Project(root) as project:
        chat = Endpoint()
        with project.script_transaction():
            project.db.execute("UPDATE chapters SET text='Alice waited again.' WHERE id=2")
        for approval in (False, {(3, 'prescan', '', 0)}, {(2, 'script', 'vi', 0)}, {(2, 'prescan', '', 1)}):
            with pytest.raises(UncertainError):
                prescan_volume(project, volume, chat, retry_uncertain=approval)
        assert not chat.calls
        assert prescan_volume(project, volume, chat, retry_uncertain={(2, 'prescan', '', 0)})
        assert len(chat.calls) == 1 and project.status(2, 'prescan', '') == 'done'


def test_prescan_requires_exact_endpoint_consent_but_model_changes_keep_cache(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Alice waited.'], consent=False)
        chat = Endpoint()
        with pytest.raises(ValueError, match='quyền'):
            prescan_volume(project, volume, chat)
        assert not chat.calls and registry(project) == []
        assert project.status(1, 'prescan', '') == 'pending'
        project.allow_endpoint('http://127.0.0.1:9999/v1')
        with pytest.raises(ValueError, match='quyền'):
            prescan_volume(project, volume, chat)
        project.allow_endpoint(chat.config.base_url)
        assert prescan_volume(project, volume, chat)
        assert prescan_volume(project, volume, chat) and len(chat.calls) == 1
        chat.config = ChatConfig(chat.config.base_url, 'different-model', 'json_schema')
        assert prescan_volume(project, volume, chat) and len(chat.calls) == 1
        with project.script_transaction():
            project.db.execute("UPDATE chapters SET text='Alice waited again.' WHERE id=1")
        assert prescan_pending(project, volume)
        assert prescan_volume(project, volume, chat) and len(chat.calls) == 2
        assert len(registry(project)) == 1


@pytest.mark.parametrize('config', [
    ChatConfig(Endpoint.config.base_url, 'replacement-model', Endpoint.config.mode),
    ChatConfig('http://127.0.0.1:9999/v1', Endpoint.config.model, Endpoint.config.mode),
    ChatConfig(Endpoint.config.base_url, Endpoint.config.model, 'prompt'),
    ChatConfig(Endpoint.config.base_url, Endpoint.config.model, Endpoint.config.mode, streaming=True),
])
def test_saved_prescan_survives_provider_changes_after_reopen(tmp_path, config):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['Alice waited.'])
        assert prescan_volume(project, volume, Endpoint())
        alice = resolve_id(project, 'Alice')
        project.set_voice('vi', voice_role(project, alice), 'vieneu:local', 'locked', True)
        saved = project.db.execute('SELECT fingerprint,result FROM volume_prescans').fetchone()
        with project.script_transaction():
            project.db.execute('DELETE FROM chapter_povs')
    with Project(root) as project:
        chat = Endpoint(lambda _: pytest.fail('Changing provider must not resend a paid scan'))
        chat.config = config
        assert not prescan_pending(project, volume)
        assert prescan_volume(project, volume, chat) and not chat.calls
        assert chapter_pov(project, 1) == {'pov_type': 'first_person', 'pov_character_id': alice}
        assert project.db.execute('SELECT fingerprint,result FROM volume_prescans').fetchone() == saved
        assert project.voice_assignments('vi', 'vieneu')[voice_role(project, alice)] == ('vieneu:local', 'locked', True)


@pytest.mark.parametrize('change', ['instruction', 'schema', 'source_hash'])
def test_provider_independent_scan_still_rejects_changed_source_or_contract(tmp_path, monkeypatch, change):
    from story_audiobook.projects import volume_prescan

    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Alice waited.'])
        assert prescan_volume(project, volume, Endpoint())
        if change == 'instruction':
            monkeypatch.setattr(volume_prescan, '_INSTRUCTION', volume_prescan._INSTRUCTION + '\nRevised rules.')
        elif change == 'schema':
            monkeypatch.setattr(volume_prescan, '_SCHEMA', {**volume_prescan._SCHEMA, 'description': 'Revised schema.'})
        else:
            with project.script_transaction():
                project.db.execute("UPDATE volumes SET source_sha256='changed-source' WHERE id=?", (volume,))
        chat = Endpoint()
        chat.config = ChatConfig(chat.config.base_url, 'replacement-model', 'prompt')
        assert prescan_pending(project, volume)
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 1 and 'chapters' in chat.calls[0][1]


@pytest.mark.parametrize('suffix', ['.txt', '.html'])
def test_sequential_sources_never_send_prescan(tmp_path, suffix):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['Alice waited.'], suffix=suffix)
        chat = Endpoint(lambda _: pytest.fail('TXT/web must remain sequential'))
        assert not eligible(project, volume) and not prescan_pending(project, volume)
        assert prescan_volume(project, volume, chat)
        assert not chat.calls and volume_characters(project, volume) == []
        assert chapter_pov(project, 1) is None


def test_character_merge_remaps_prescan_povs_cached_ids_and_never_replays_on_reopen(tmp_path):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['Alice met Alicia.'])
        assert prescan_volume(project, volume, Endpoint())
        alice = resolve_id(project, 'Alice')
        with project.script_transaction():
            alicia = register_character(project, 'Alicia')
        project.merge_characters(internal_id(project, alice), internal_id(project, alicia))
        assert chapter_pov(project, 1)['pov_character_id'] == alicia
        assert volume_characters(project, volume) == [alicia]
        assert not prescan_pending(project, volume)
    with Project(root) as project:
        chat = Endpoint(lambda _: pytest.fail('Manual merge must not invalidate a paid scan'))
        assert prescan_volume(project, volume, chat)
        assert volume_characters(project, volume) == [alicia]
        assert chapter_pov(project, 1)['pov_character_id'] == alicia
        assert resolve_id(project, 'Alice') == alicia


def test_run_switching_and_deletion_scope_scan_cache_without_deleting_shared_registry_or_voices(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        first = _append(project, ['Alice waited.'])
        chat = Endpoint()
        assert prescan_volume(project, first, chat)
        alice = resolve_id(project, 'Alice')
        role = voice_role(project, alice)
        project.set_voice('vi', role, 'vieneu:local', 'locked', True)
        new_run(project, first)
        second_run = next(run.number for run in list_runs(project, first) if run.active)
        new_chapter = project.chapters()[0].id
        assert chapter_pov(project, new_chapter) is None and prescan_pending(project, first)
        assert prescan_volume(project, first, chat) and len(chat.calls) == 2
        select_run(project, first, 1)
        assert prescan_volume(project, first, chat) and len(chat.calls) == 2
        delete_run(project, first, second_run)
        assert chapter_pov(project, new_chapter) is None
        assert not prescan_pending(project, first)
        second = _append(project, ['Alice returned.'])
        assert prescan_volume(project, second, chat)
        second_chapter = next(c.id for c in project.chapters() if c.volume_id == second)
        project.delete_volume(first)
        assert chapter_pov(project, 1) is None and not eligible(project, first)
        assert volume_characters(project, second) == [alice]
        assert chapter_pov(project, second_chapter)['pov_character_id'] == alice
        assert project.voice_assignments('vi', 'vieneu')[role] == ('vieneu:local', 'locked', True)


def test_worker_connections_rollback_independently_share_lock_and_keep_main_writer_lock(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        _append(project, ['Alice waited.'])
        holding, attempted, release, acquired = Event(), Event(), Event(), Event()

        def rollback():
            with project.open_worker() as worker:
                assert worker.db is not project.db and worker.script_lock is project.script_lock
                assert worker._lock is None
                assert worker.db.execute('PRAGMA foreign_keys').fetchone() == (1,)
                try:
                    with worker.script_transaction():
                        worker.set_setting('rolled_back', 'never saved')
                        holding.set()
                        assert release.wait(3)
                        raise ValueError('Abort only this worker')
                except ValueError:
                    pass
                assert worker.setting('rolled_back') == ''

        def commit():
            assert holding.wait(3)
            with project.open_worker() as worker:
                attempted.set()
                with worker.script_transaction():
                    acquired.set()
                    worker.set_setting('committed', 'saved')

        with ThreadPoolExecutor(max_workers=2) as pool:
            failed = pool.submit(rollback)
            succeeded = pool.submit(commit)
            try:
                assert attempted.wait(3)
                assert not acquired.wait(0.05)
            finally:
                release.set()
            failed.result(timeout=3)
            succeeded.result(timeout=3)
        assert acquired.is_set()
        assert project.setting('rolled_back') == '' and project.setting('committed') == 'saved'
        with pytest.raises(ValueError, match='cửa sổ'):
            Project(project.root)
        worker = project.open_worker()
        with worker:
            with pytest.raises(sqlite3.IntegrityError):
                with worker.script_transaction():
                    worker.db.execute("INSERT INTO chapter_povs VALUES (999,'third_person',NULL)")
        project.set_setting('still_open', 'yes')
        assert project.setting('still_open') == 'yes'


def test_legacy_copy_remaps_scan_character_chapter_ids_and_reuses_paid_cache(tmp_path):
    source = tmp_path / 'book.epub'
    content = b'fixture epub scan cache'
    source.write_bytes(content)
    prefix = hashlib.sha256(content).hexdigest()[:24]
    first, second = tmp_path / prefix, tmp_path / (prefix + '-run-2')
    with Project(first, create=True) as project:
        project.import_book(source, [DraftChapter('One', 'Alice waited.')])
        project.set_setting('quick_import_state', 'ready')
        project.allow_endpoint(Endpoint.config.base_url)
        assert prescan_volume(project, 1, Endpoint())
        alice = resolve_id(project, 'Alice')
        project.set_voice('vi', voice_role(project, alice), 'vieneu:local', 'locked', True)
    second.mkdir()
    with closing(sqlite3.connect(first / 'project.db')) as original, closing(sqlite3.connect(second / 'project.db')) as copied:
        original.backup(copied)
    (second / 'source').mkdir()
    (second / 'source' / 'original.epub').write_bytes(content)
    (second / '.project.lock').write_bytes((first / '.project.lock').read_bytes())
    before = [(root / 'project.db').read_bytes() for root in (first, second)]
    group, = discover_legacy([first, second])
    destination = tmp_path / 'adopted'
    import_legacy(group, first, destination, 'My book')
    assert [(root / 'project.db').read_bytes() for root in (first, second)] == before
    with Project(destination) as project:
        chat = Endpoint(lambda _: pytest.fail('Copied completed scan must not be resent'))
        found = []
        for run in list_runs(project, 1):
            select_run(project, 1, run.number)
            assert not prescan_pending(project, 1)
            assert prescan_volume(project, 1, chat)
            chapter, = project.chapters()
            identity = chapter_pov(project, chapter.id)['pov_character_id']
            assert volume_characters(project, 1) == [identity]
            assert project.voice_assignments('vi', 'vieneu')[voice_role(project, identity)] == ('vieneu:local', 'locked', True)
            found.append(identity)
        assert len(set(found)) == 2 and not chat.calls


def _unresolved_scan(payload):
    result = _named_scan(payload)
    result['chapter_povs'][0].update(pov_type='first_person', pov_character_id=None)
    return result


def _null_pov_patches(payload):
    return {'patches': [{'chapter': row['chapter'], 'pov_character_id': None,
                         'target_quote': '', 'support': []} for row in payload['pov_repairs']]}


def test_later_reveal_resolves_only_unknown_pov_and_retains_exact_evidence(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['I kept the red notebook.', 'My name is Alice. I kept the red notebook.'])

        def respond(payload):
            if 'chapters' in payload:
                return _unresolved_scan(payload)
            assert payload['pov_repairs'] == [{'chapter': 1}]
            assert len(payload['chapter_povs']) == 2
            assert payload['chapter_povs'][1]['pov_character_id'] == 'char_model_proposal'
            assert payload['registry'][0]['canonical_name'] == 'Alice'
            return {'patches': [{'chapter': 1, 'pov_character_id': 'char_model_proposal',
                                'target_quote': 'I kept the red notebook.',
                                'support': [{'chapter': 2, 'quote': 'My name is Alice. I kept the red notebook.'}]}]}

        chat = Endpoint(respond)
        assert prescan_volume(project, volume, chat)
        alice = resolve_id(project, 'Alice')
        assert chapter_pov(project, 1) == chapter_pov(project, 2) == {
            'pov_type': 'first_person', 'pov_character_id': alice}
        result = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        assert result['_pov_resolution_evidence'][0]['pov_character_id'] == alice
        assert result['_pov_resolution_evidence'][0]['support'][0]['chapter'] == 2
        assert len(chat.calls) == 2


def test_distinct_narrators_resolve_independently_without_overwriting_known_pov(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        texts = ['I carried the red book.', 'I carried the blue book.',
                 'I am Alice, keeper of the red book.', 'I am Bob, keeper of the blue book.']
        volume = _append(project, texts)

        def respond(payload):
            if 'chapters' in payload:
                return {'new_or_updated_characters': [_row('char_a', 'Alice', 3, texts[2]),
                                                     _row('char_b', 'Bob', 4, texts[3])],
                        'chapter_povs': [{'chapter': index, 'pov_type': 'first_person',
                                          'pov_character_id': None if index < 3 else
                                          'char_a' if index == 3 else 'char_b'} for index in range(1, 5)]}
            return {'patches': [{'chapter': index, 'pov_character_id': identity,
                                'target_quote': texts[index - 1],
                                'support': [{'chapter': index + 2, 'quote': texts[index + 1]}]}
                               for index, identity in ((1, 'char_a'), (2, 'char_b'))]}

        assert prescan_volume(project, volume, Endpoint(respond))
        assert chapter_pov(project, 1) == chapter_pov(project, 3)
        assert chapter_pov(project, 2) == chapter_pov(project, 4)
        assert chapter_pov(project, 1) != chapter_pov(project, 2)


def test_genuinely_unknown_first_person_is_accepted_and_cached_without_fabrication(tmp_path):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['I walked away.'])
        chat = Endpoint(lambda payload: _unresolved_scan(payload) if 'chapters' in payload
                        else _null_pov_patches(payload))
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 2 and registry(project) == []
        assert chapter_pov(project, 1) == {'pov_type': 'first_person', 'pov_character_id': None}
    with Project(root) as project:
        chat = Endpoint(lambda _: pytest.fail('A final unresolved decision must not be retried'))
        assert not prescan_pending(project, volume)
        assert prescan_volume(project, volume, chat)


@pytest.mark.parametrize('fault', ['duplicate', 'extra', 'skipped', 'missing', 'unknown', 'blank_id',
                                    'quote', 'support', 'unknown_chapter', 'wrong_label', 'nonnull_null', 'metadata'])
def test_invalid_pov_patch_never_partially_merges_or_resends_volume(tmp_path, fault):
    with Project(tmp_path / 'book', create=True) as project:
        texts = ['I kept the notebook.', 'My name is Alice. I kept the notebook.', 'Bob watched.']
        volume = _append(project, texts, included=[True, True, False])
        attempts = 0

        def respond(payload):
            nonlocal attempts
            if 'chapters' in payload:
                return _unresolved_scan(payload)
            assert registry(project) == [] and chapter_pov(project, 1) is None
            assert 'chapters' not in payload
            assert sum(len(row['quote']) for row in payload['source_excerpts']) <= 6400
            attempts += 1
            patch = {'chapter': 1, 'pov_character_id': 'char_model_proposal',
                     'target_quote': texts[0], 'support': [{'chapter': 2, 'quote': texts[1]}]}
            result = {'patches': [patch]}
            if attempts == 1:
                if fault == 'duplicate':
                    result['patches'] *= 2
                elif fault == 'missing':
                    result['patches'] = []
                elif fault in {'extra', 'skipped'}:
                    patch['chapter'] = 2 if fault == 'extra' else 3
                elif fault in {'unknown', 'blank_id'}:
                    patch['pov_character_id'] = 'SYS_NARRATOR' if fault == 'unknown' else ''
                elif fault == 'quote':
                    patch['target_quote'] = 'invented'
                elif fault == 'support':
                    patch['support'] = [{'chapter': 1, 'quote': texts[0]}]
                elif fault == 'unknown_chapter':
                    patch['support'] = [{'chapter': 999, 'quote': texts[1]}]
                elif fault == 'wrong_label':
                    patch['support'] = [{'chapter': 2, 'quote': 'I kept the notebook.'}]
                elif fault == 'nonnull_null':
                    patch['pov_character_id'] = None
                else:
                    patch['canonical_name'] = 'Changed'
            return result

        chat = Endpoint(respond)
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 3
        assert chapter_pov(project, 1)['pov_character_id'] == resolve_id(project, 'Alice')
        assert chapter_pov(project, 3) is None


@pytest.mark.parametrize('pause_after', [1, 2])
def test_evidence_then_pov_repair_preserves_latest_paid_draft_across_reopen(tmp_path, pause_after):
    root = tmp_path / 'book'
    paused = False
    sends = 0

    def respond(payload):
        nonlocal paused, sends
        sends += 1
        paused = sends == pause_after
        if 'chapters' in payload:
            result = _unresolved_scan(payload)
            result['new_or_updated_characters'][0]['evidence'][0]['quote'] = 'not source'
            return result
        if 'evidence_repairs' in payload:
            return _repair_scan(payload)
        return _null_pov_patches(payload)

    with Project(root, create=True) as project:
        volume = _append(project, ['I walked away.', 'Alice waited.'])
        assert not prescan_volume(project, volume, Endpoint(respond), pause=lambda: paused)
        assert registry(project) == []
    with Project(root) as project:
        paused = False
        retry = Endpoint(respond)
        assert prescan_volume(project, volume, retry)
        assert all('chapters' not in call[1] for call in retry.calls)
        assert sends == 3 and resolve_id(project, 'Alice') is not None
        saved = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        assert saved['new_or_updated_characters'][0]['evidence'][0]['quote'] == 'Alice waited.'
        assert chapter_pov(project, 1) == {'pov_type': 'first_person', 'pov_character_id': None}


def test_finished_old_unknown_cache_and_old_failed_draft_use_targeted_resolution(tmp_path):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['I walked away.', 'Alice waited.'])
        assert prescan_volume(project, volume, Endpoint(lambda payload:
            _unresolved_scan(payload) if 'chapters' in payload else _null_pov_patches(payload)))
        saved = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        del saved['_pov_resolution_done']
        del saved['_pov_resolution_evidence']
        with project.script_transaction():
            project.db.execute('UPDATE volume_prescans SET result=?', (json.dumps(saved),))
    with Project(root) as project:
        chat = Endpoint(_null_pov_patches)
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 1 and 'pov_repairs' in chat.calls[0][1]
        assert resolve_id(project, 'Alice') is not None


def test_legacy_pov_check_migration_preserves_rows_and_accepts_unknown_on_reopen(tmp_path):
    from story_audiobook.projects.volume_prescan import migrate

    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['Alice waited.', 'The rain fell.'])
        assert prescan_volume(project, volume, Endpoint())
        before = project.db.execute('SELECT * FROM chapter_povs').fetchall()
        with project.script_transaction():
            project.db.execute('DROP TABLE chapter_povs')
            project.db.execute('''CREATE TABLE chapter_povs (
                chapter INTEGER PRIMARY KEY REFERENCES chapters(id) ON DELETE CASCADE,
                pov_type TEXT NOT NULL CHECK(pov_type IN ('first_person','third_person')),
                pov_character_id TEXT,
                CHECK((pov_type='first_person') = (pov_character_id IS NOT NULL)))''')
            project.db.executemany('INSERT INTO chapter_povs VALUES (?,?,?)', before)
            project.db.execute('PRAGMA user_version=10')
    with Project(root) as project:
        assert project.db.execute('SELECT * FROM chapter_povs').fetchall() == before
        with project.script_transaction():
            migrate(project.db)
            project.db.execute("UPDATE chapter_povs SET pov_character_id=NULL WHERE chapter=1")
        with pytest.raises(sqlite3.IntegrityError):
            with project.script_transaction():
                project.db.execute("UPDATE chapter_povs SET pov_type='third_person' WHERE chapter=2")
    with Project(root) as project:
        assert project.db.execute('PRAGMA user_version').fetchone() == (12,)
        assert chapter_pov(project, 1) == {'pov_type': 'first_person', 'pov_character_id': None}


def test_uncertain_pov_patch_requires_exact_approval_and_reuses_stable_snapshot(tmp_path):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['I walked away.', 'Alice waited.'])

        def respond(payload):
            if 'chapters' in payload:
                return _unresolved_scan(payload)
            raise ChatError('Connection interrupted', uncertain=True)

        chat = Endpoint(respond)
        with pytest.raises(UncertainError):
            prescan_volume(project, volume, chat)
        snapshot = chat.calls[1][1]
        assert registry(project) == [] and chapter_pov(project, 1) is None
    with Project(root) as project:
        chat = Endpoint(_null_pov_patches)
        with pytest.raises(UncertainError):
            prescan_volume(project, volume, chat)
        assert not chat.calls
        assert prescan_volume(project, volume, chat, retry_uncertain={(1, 'prescan', '', 0)})
        assert len(chat.calls) == 1 and chat.calls[0][1] == snapshot
        assert chapter_pov(project, 1)['pov_character_id'] is None


def test_fourth_send_evidence_repair_finalizes_unknown_without_fifth_send(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        volume = _append(project, ['I walked away.', 'Alice waited.'])
        sends = 0

        def respond(payload):
            nonlocal sends
            sends += 1
            if 'chapters' in payload:
                raw = _unresolved_scan(payload)
                raw['new_or_updated_characters'][0]['evidence'][0]['quote'] = 'wrong quote'
                return raw
            assert 'evidence_repairs' in payload
            result = _repair_scan(payload)
            if sends < 4:
                result['patches'][0]['quote'] = 'wrong quote'
            return result

        chat = Endpoint(respond)
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 4
        assert resolve_id(project, 'Alice') is not None
        assert chapter_pov(project, 1) == {'pov_type': 'first_person', 'pov_character_id': None}
        assert prescan_volume(project, volume, Endpoint(lambda _: pytest.fail('No fifth send')))


def test_pov_provenance_and_pending_registry_remap_with_copied_chapters():
    from story_audiobook.projects.volume_prescan import remap_result

    value = {'new_or_updated_characters': [], 'chapter_povs': [], '_pov_resolution_done': True,
             '_registry': [{'id': 'char_old', 'canonical_name': 'Alice', 'aliases': []}],
             '_pov_resolution_evidence': [{'chapter': 1, 'pov_character_id': 'char_old',
                 'target_quote': 'I kept the book.', 'support': [{'chapter': 2, 'quote': 'I am Alice.'}]}]}
    remapped = json.loads(remap_result(json.dumps(value), {'char_old': 'char_new'}, {1: 3, 2: 4}))
    assert remapped['_pov_resolution_done'] is True
    assert remapped['_registry'][0]['id'] == 'char_new'
    assert remapped['_pov_resolution_evidence'] == [{'chapter': 3, 'pov_character_id': 'char_new',
        'target_quote': 'I kept the book.', 'support': [{'chapter': 4, 'quote': 'I am Alice.'}]}]


def test_old_failed_unknown_draft_resumes_with_bounded_resolution_not_volume_scan(tmp_path):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        volume = _append(project, ['I walked away. ' + 'rain ' * 3000,
                                   'Alice waited. ' + 'wind ' * 3000])
        assert prescan_volume(project, volume, Endpoint(lambda payload:
            _unresolved_scan(payload) if 'chapters' in payload else _null_pov_patches(payload)))
        saved = json.loads(project.db.execute('SELECT result FROM volume_prescans').fetchone()[0])
        saved.pop('_pov_resolution_done')
        saved.pop('_pov_resolution_evidence')
        saved['_repair_attempts'] = 1
        with project.script_transaction():
            project.db.execute("UPDATE volume_prescans SET state='failed',result=?", (json.dumps(saved),))
            project.db.execute("UPDATE work SET state='failed' WHERE kind='prescan'")
    with Project(root) as project:
        chat = Endpoint(_null_pov_patches)
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 1
        payload = chat.calls[0][1]
        assert 'chapters' not in payload
        assert sum(len(row['quote']) for row in payload['source_excerpts']) <= 6400
        assert all(len(row['quote']) <= 320 for row in payload['source_excerpts'])
        assert resolve_id(project, 'Alice') is not None
        assert chapter_pov(project, 1)['pov_character_id'] is None


def test_uncertain_volume_prescans_receipt_without_work_blocks_until_explicit_retry(tmp_path):
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        vol1 = _append(project, ['Alice waited.'])
        vol2 = _append(project, ['Bob ran.'])
        ch1_id = project.chapters()[0].id
        ch2_id = project.chapters()[1].id
        with project.script_transaction():
            project.db.execute(
                "INSERT INTO volume_prescans(volume_id,run_number,fingerprint,state,result) "
                "VALUES (?,1,'legacy-fp','uncertain','')",
                (vol1,),
            )

        def _scan(payload):
            return {
                'new_or_updated_characters': [],
                'chapter_povs': [
                    {'chapter': row['id'], 'pov_type': 'third_person', 'pov_character_id': None}
                    for row in payload['chapters']
                ],
            }

        chat = Endpoint(_scan)
        for bad_retry in (False, set(), {(ch1_id, 'script', 'vi', 0)}, {(ch2_id, 'prescan', '', 0)}):
            with pytest.raises(UncertainError):
                prescan_volume(project, vol1, chat, retry_uncertain=bad_retry)
            assert not chat.calls
            assert project.db.execute(
                'SELECT state FROM volume_prescans WHERE volume_id=?', (vol1,)
            ).fetchone() == ('uncertain',)

        assert prescan_volume(project, vol1, chat, retry_uncertain={(ch1_id, 'prescan', '', 0)})
        assert len(chat.calls) == 1
        assert project.db.execute(
            'SELECT state FROM volume_prescans WHERE volume_id=?', (vol1,)
        ).fetchone() == ('done',)
        assert project.db.execute(
            "SELECT state FROM work WHERE chapter=? AND kind='prescan'", (ch1_id,)
        ).fetchone() == ('done',)
        assert vol2 == 2
