from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path
from threading import Barrier, Event, Lock

import pytest

from story_audiobook import local_tts
from story_audiobook.backend import Runner, UncertainError
from story_audiobook.chat_client import ChatConfig, ChatError
from story_audiobook.importers import DraftChapter
from story_audiobook.registry import internal_id, registry, resolve_id
from story_audiobook.script_pipeline import validate_chapter, voice_role_for_span
from story_audiobook.store import Project


class Endpoint:
    config = ChatConfig('http://127.0.0.1:8765/v1', 'hybrid-fixture')

    def __init__(self, respond):
        self.respond = respond
        self.calls = []
        self.lock = Lock()
        self.translations = {}

    def complete(self, instruction, payload, schema, *, kind):
        with self.lock:
            self.calls.append((kind, payload))
        if kind == 'script_translation':
            assert all('text_vi' not in row for row in payload['segments'])
            return {'translations': [{'id': row['id'], 'text_vi': self.translations.get(
                (payload['chapter'], row['first'], row['last']), 'Bản dịch.')}
                for row in payload['segments']]}
        result = self.respond(kind, payload)
        if kind == 'script' and 'segments' in result:
            result = {**result, 'segments': [dict(row) for row in result['segments']]}
            with self.lock:
                for row in result['segments']:
                    self.translations[payload['chapter'], row['first'], row['last']] = row.pop('text_vi', 'Bản dịch.')
        return result


def _volume(project, tmp_path, texts, *, suffix='.epub', number=1):
    source = tmp_path / f'volume{number}{suffix}'
    source.write_text(f'Volume {number}\n' + '\n\n'.join(texts), encoding='utf-8')
    chapters = [DraftChapter(f'Volume {number} Chapter {i}', text) for i, text in enumerate(texts, 1)]
    if number == 1:
        project.import_book(source, chapters)
    else:
        project.append_volume(source, chapters)
    project.allow_endpoint(Endpoint.config.base_url)
    project.set_setting('goal_mode', '1')
    return project.chapters()


def _scan(payload, *, alice=False):
    rows = []
    if alice:
        rows = [{'id': 'char_scan_alice', 'canonical_name': 'Alice', 'aliases': [],
                 'gender': 'female', 'traits': 'Narrator',
                 'evidence': [{'chapter': payload['chapters'][0]['id'], 'quote': 'Alice waited.'}]}]
    return {'new_or_updated_characters': rows, 'chapter_povs': [
        {'chapter': row['id'], 'pov_type': 'first_person' if alice else 'third_person',
         'pov_character_id': 'char_scan_alice' if alice else None} for row in payload['chapters']]}


def _segment(first, last, *, kind='narration', speaker='SYS_NARRATOR', pov=None):
    return {'first': first, 'last': last, 'type': kind, 'speaker_id': speaker,
            'emotion': 'neutral', 'text_vi': 'Bản dịch.',
            'pov_type': 'first_person' if pov else 'third_person', 'pov_character_id': pov,
            'addressee_kind': 'unknown', 'addressee_id': None}


def _script(payload, *, temp=False):
    return {'pov_type': 'third_person', 'pov_character_id': None,
            'segments': [_segment(1, len(payload['sentences']), kind='dialogue' if temp else 'narration',
                                 speaker='TEMP_ALICE' if temp else 'SYS_NARRATOR')],
            'temp_entities': [{'temp_id': 'TEMP_ALICE', 'description': 'Alice',
                               'sample_context': 'Alice spoke.', 'gender': 'female',
                               'canonical_name': 'Alice'}] if temp else [],
            'facts': [], 'aliases': [], 'pauses': []}


def test_prescan_callback_gates_bounded_workers_and_whole_chapter_requests(tmp_path):
    text = ' '.join(f'word{i}.' for i in range(2600))
    first_wave = Barrier(2, timeout=3)
    mutex = Lock()
    active = peak = 0
    entered = set()
    ready = False
    scanned = False
    calls_by_chapter = Counter()
    payloads = {}
    with Project(tmp_path / 'book', create=True) as project:
        chapters = _volume(project, tmp_path, [text] * 4)
        project.set_setting('chapter_concurrency', '2')
        def respond(kind, payload):
            nonlocal active, peak, scanned
            if kind == 'prescan':
                assert not ready and not entered
                assert len(payload['chapters']) == 4
                scanned = True
                return _scan(payload)
            assert kind == 'script' and scanned and ready
            name = payload['chapter']
            with mutex:
                assert name not in entered
                entered.add(name)
                active += 1
                peak = max(peak, active)
                calls_by_chapter[name] += 1
                count = calls_by_chapter[name]
                payloads.setdefault(name, []).append(payload)
            if name in {chapters[0].title, chapters[1].title} and count == 1:
                first_wave.wait()
            result = _script(payload)
            sentence = payload['sentences'][0]
            result['facts'] = [{'sentence': sentence['id'], 'quote': sentence['text'],
                               'kind': 'diễn biến', 'claim': 'A saved chapter fact.', 'provenance': 'stated'}]
            with mutex:
                entered.remove(name)
                active -= 1
            return result
        endpoint = Endpoint(respond)
        def before_translate(volume_id):
            nonlocal ready
            assert volume_id == 1 and scanned
            assert not any(kind == 'script' for kind, _ in endpoint.calls)
            ready = True
        Runner(project).analyze_chapters(list(reversed(chapters)), endpoint, before_translate=before_translate)
        assert peak == 2 and not entered and active == 0
        assert set(calls_by_chapter.values()) == {1}
        for rows in payloads.values():
            assert ''.join(row['text'] for row in rows[0]['sentences']) == text
            assert rows[0]['facts'] == []
        assert [kind for kind, _ in endpoint.calls].count('prescan') == 1
        assert 'reconcile' not in [kind for kind, _ in endpoint.calls]
        assert all(project.status(c.id, 'translate', 'vi') == 'done' for c in chapters)
        resume_callbacks = []
        Runner(project).analyze_chapters(chapters, endpoint, before_translate=resume_callbacks.append)
        assert resume_callbacks == [1]
        assert len(endpoint.calls) == 9


@pytest.mark.parametrize('gate', ['prescan', 'callback'])
def test_failed_gate_never_sends_a_script(tmp_path, gate):
    with Project(tmp_path / 'book', create=True) as project:
        chapters = _volume(project, tmp_path, ['The door opened.'] * 2)
        def respond(kind, payload):
            assert kind == 'prescan'
            if gate == 'prescan':
                raise ChatError('Prescan refused')
            return _scan(payload)
        endpoint = Endpoint(respond)
        def before_translate(_volume):
            raise ValueError('Voice approval failed')
        with pytest.raises((ChatError, ValueError)):
            Runner(project).analyze_chapters(chapters, endpoint, before_translate=before_translate)
        assert all(kind == 'prescan' for kind, _ in endpoint.calls)
        assert all(project.spans(c.id) == [] for c in chapters)


def test_failed_quote_repairs_never_translate_or_resend_whole_volume(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        chapters = _volume(project, tmp_path, ['Alice waited.', 'The door opened.'])
        requests = 0

        def respond(kind, payload):
            nonlocal requests
            requests += 1
            assert kind == 'prescan'
            if requests == 1:
                result = _scan(payload, alice=True)
                result['new_or_updated_characters'][0]['evidence'][0]['quote'] = 'Invented source.'
                return result
            assert 'chapters' not in payload and 'chapter_povs' not in payload
            return {}

        endpoint = Endpoint(respond)
        with pytest.raises((ChatError, ValueError)):
            Runner(project).analyze_chapters(chapters, endpoint,
                before_translate=lambda _: pytest.fail('Invalid evidence must block casting and translation'))
        assert requests == 4
        assert registry(project) == []
        assert all(project.spans(c.id) == [] for c in chapters)
        assert project.db.execute('SELECT * FROM chapter_povs').fetchall() == []
        assert project.status(chapters[0].id, 'prescan', '') == 'failed'


def test_volumes_remain_source_ordered_and_translate_run_uses_hybrid_queue(tmp_path):
    wave = Barrier(2, timeout=3)
    finished = set()
    scans = []
    with Project(tmp_path / 'book', create=True) as project:
        _volume(project, tmp_path, ['First.'] * 2)
        chapters = _volume(project, tmp_path, ['Second.'] * 2, number=2)
        project.set_setting('chapter_concurrency', '2')
        def respond(kind, payload):
            if kind == 'prescan':
                scans.append(payload['volume_id'])
                if payload['volume_id'] == 2:
                    assert finished == {c.title for c in chapters[:2]}
                return _scan(payload)
            assert kind == 'script' and payload['target_language'] == 'en'
            wave.wait()
            finished.add(payload['chapter'])
            return _script(payload)
        endpoint = Endpoint(respond)
        Runner(project).run('translate', 'en', None, chat=endpoint)
        assert scans == [1, 2]
        assert all(project.status(c.id, 'translate', 'en') == 'done' for c in chapters)
        assert len(finished) == 4


def test_concurrent_same_temp_promotion_deduplicates_and_keeps_manual_metadata(tmp_path):
    wave = Barrier(2, timeout=3)
    with Project(tmp_path / 'book', create=True) as project:
        chapters = _volume(project, tmp_path, ['Alice spoke.\nAlice smiled.'] * 2)
        project.set_setting('chapter_concurrency', '2')
        def respond(kind, payload):
            if kind == 'prescan':
                return _scan(payload)
            if kind == 'script':
                return _script(payload, temp=True)
            assert kind == 'reconcile'
            wave.wait()
            return {'mappings': [{'temp_id': 'TEMP_ALICE', 'action': 'promote', 'speaker_id': None,
                'canonical_name': 'Alice', 'gender': 'female', 'aliases': [],
                'evidence': [{'quote': 'Alice spoke.'}, {'quote': 'Alice smiled.'}]}]}
        endpoint = Endpoint(respond)
        Runner(project).analyze_chapters(chapters, endpoint)
        alice = resolve_id(project, 'Alice')
        assert alice is not None and len(registry(project)) == 1
        assert {project.spans(c.id, 'vi')[0].speaker_id for c in chapters} == {alice}
        with project.db:
            project.db.execute("UPDATE characters SET traits='Manual traits' WHERE public_id=?", (alice,))
        project.set_voice('vi', f'character:{internal_id(project, alice)}', 'fixture:model', 'locked', True)
        before = len(endpoint.calls)
        Runner(project).analyze_chapters(chapters, endpoint)
        assert len(endpoint.calls) == before
        assert registry(project)[0]['traits'] == 'Manual traits'
        assert project.voice_assignments('vi', 'fixture')[f'character:{internal_id(project, alice)}'] == (
            'fixture:model', 'locked', True)


@pytest.mark.parametrize('fault', ['failed', 'uncertain'])
def test_failure_drains_inflight_stops_dequeue_and_resume_reuses_successes(tmp_path, fault):
    wave = Barrier(2, timeout=3)
    second_returned = Event()
    with Project(tmp_path / 'book', create=True) as project:
        chapters = _volume(project, tmp_path, ['First.', 'Second.', 'Third.'])
        project.set_setting('chapter_concurrency', '2')
        first, second, third = chapters
        def respond(kind, payload):
            if kind == 'prescan':
                return _scan(payload)
            assert kind == 'script' and payload['chapter'] != third.title
            wave.wait()
            if payload['chapter'] == first.title:
                raise ChatError('Interrupted' if fault == 'uncertain' else 'Refused', uncertain=fault == 'uncertain')
            second_returned.set()
            return _script(payload)
        endpoint = Endpoint(respond)
        with pytest.raises(UncertainError if fault == 'uncertain' else ChatError):
            Runner(project).analyze_chapters(chapters, endpoint)
        assert second_returned.is_set()
        assert project.status(second.id, 'translate', 'vi') == 'done'
        assert not project.spans(third.id)
        keys = {tuple(row) for row in project.db.execute(
            "SELECT chapter,kind,version,unit FROM work WHERE state='uncertain'")}
        resumed = Endpoint(lambda kind, payload: _scan(payload) if kind == 'prescan' else _script(payload))
        if fault == 'uncertain':
            assert keys == {(first.id, 'script', 'vi', 0)}
            with pytest.raises(UncertainError):
                Runner(project).analyze_chapters([first], resumed)
            assert not resumed.calls
        Runner(project).analyze_chapters(chapters, resumed, retry_uncertain=keys)
        assert Counter(payload['chapter'] for kind, payload in resumed.calls if kind == 'script') == {
            first.title: 1, third.title: 1}
        assert all(project.status(c.id, 'translate', 'vi') == 'done' for c in chapters)


def test_pause_drains_current_chapters_and_resume_does_not_resend_them(tmp_path):
    text = ' '.join(f'word{i}.' for i in range(2600))
    wave = Barrier(2, timeout=3)
    paused = Event()
    with Project(tmp_path / 'book', create=True) as project:
        chapters = _volume(project, tmp_path, [text] * 3)
        project.set_setting('chapter_concurrency', '2')
        def respond(kind, payload):
            if kind == 'prescan':
                return _scan(payload)
            assert kind == 'script'
            wave.wait()
            paused.set()
            return _script(payload)
        endpoint = Endpoint(respond)
        Runner(project).analyze_chapters(chapters, endpoint, pause=paused.is_set)
        assert len(endpoint.calls) == 3
        assert all(project.status(c.id, 'translate', 'vi') != 'done' for c in chapters)
        assert all(project.db.execute("SELECT state FROM script_chunks WHERE chapter=? AND unit=-2",
                                     (c.id,)).fetchone() == ('done',) for c in chapters[:2])
        resumed = Endpoint(lambda kind, payload: _script(payload))
        Runner(project).analyze_chapters(chapters, resumed)
        scripts = [payload for kind, payload in resumed.calls if kind == 'script']
        assert Counter(row['chapter'] for row in scripts) == {chapters[2].title: 1}
        assert ''.join(row['text'] for row in scripts[0]['sentences']) == text
        assert all(project.status(c.id, 'translate', 'vi') == 'done' for c in chapters)


def test_txt_stays_sequential_and_carries_confirmed_alias_forward(tmp_path):
    active = False
    with Project(tmp_path / 'book', create=True) as project:
        chapters = _volume(project, tmp_path, ['Alice spoke.\nAlice smiled.', 'Alice returned.'], suffix='.txt')
        project.set_setting('chapter_concurrency', '8')
        def respond(kind, payload):
            nonlocal active
            assert kind != 'prescan' and not active
            active = True
            try:
                if kind == 'reconcile':
                    return {'mappings': [{'temp_id': 'TEMP_ALICE', 'action': 'promote', 'speaker_id': None,
                        'canonical_name': 'Alice', 'gender': 'female', 'aliases': [],
                        'evidence': [{'quote': 'Alice spoke.'}, {'quote': 'Alice smiled.'}]}]}
                if payload['chapter'] == chapters[0].title:
                    return _script(payload, temp=True)
                alice = next(row['id'] for row in payload['registry'] if row['canonical_name'] == 'Alice')
                result = _script(payload)
                result['segments'][0].update(type='dialogue', speaker_id=alice)
                return result
            finally:
                active = False
        endpoint = Endpoint(respond)
        Runner(project).analyze_chapters(chapters, endpoint,
            before_translate=lambda _volume: pytest.fail('TXT must not run pre-scan voice setup.'))
        assert [kind for kind, _ in endpoint.calls] == [
            'script', 'script_translation', 'reconcile', 'script', 'script_translation']
        assert project.spans(chapters[0].id)[0].speaker_id == project.spans(chapters[1].id)[0].speaker_id


def test_prescanned_pov_uses_one_voice_for_narration_thought_and_dialogue(tmp_path, monkeypatch):
    text = 'Alice waited.\nI remembered.\nI spoke.'
    voices = []
    model = tmp_path / 'tts'
    model.mkdir()
    (model / 'tokens.txt').write_text('a 1\n', encoding='utf-8')
    tts = local_tts.TtsConfig(engine='kokoro', python=Path(sys.executable), model=model)
    identity = local_tts.model_identity(tts)
    class Session:
        def __init__(self, _config):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            pass
        def voices(self, _language):
            return [local_tts.Voice('alice-voice', 'Alice', 'vi')]
        def synthesize(self, _text, voice, _language, output):
            voices.append(voice)
            output.write_bytes(b'WAV')
    def encode(clips, output, **_kwargs):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b'MP3')
    monkeypatch.setattr('story_audiobook.backend.TtsSession', Session)
    monkeypatch.setattr('story_audiobook.backend.encode_chapter', encode)
    with Project(tmp_path / 'book', create=True) as project:
        chapters = _volume(project, tmp_path, [text])
        def respond(kind, payload):
            if kind == 'prescan':
                return _scan(payload, alice=True)
            assert kind == 'script'
            codes = {row['canonical_name']: row['id'] for row in payload['registry']}
            assert payload['pov_type'] == 'first_person' and payload['pov_character_id'] == codes['Alice']
            return {'segments': [
                {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'n', 'text_vi': 'Alice đợi.'},
                {'first': 2, 'last': 2, 'type': 'inner_thought', 'speaker_id': 'n', 'text_vi': 'Tôi nhớ lại.'},
                {'first': 3, 'last': 3, 'type': 'dialogue', 'speaker_id': codes['Alice'], 'text_vi': 'Tôi nói.'}],
                'temp_entities': []}
        def before_translate(_volume):
            alice = resolve_id(project, 'Alice')
            project.set_voice('vi', f'character:{internal_id(project, alice)}', identity, 'alice-voice', True)
        Runner(project).analyze_chapters(chapters, Endpoint(respond), before_translate=before_translate)
        spans = project.spans(chapters[0].id, 'vi')
        assert len({voice_role_for_span(project, span) for span in spans}) == 1
        assert {span.pov_type for span in spans} == {'first_person'}
        validate_chapter(project, chapters[0].id)
        Runner(project).run('audio', 'vi', chapters[0].id, tts=tts)
        assert voices and set(voices) == {'alice-voice'}


def test_parallel_scripts_share_resolved_context_without_merging_unknown_narrators(tmp_path):
    root = tmp_path / 'book'
    text = ['I kept the red notebook.',
            'My name is Alice. I kept the red notebook.',
            'I watched the sea alone.']
    wave = Barrier(2, timeout=3)
    with Project(root, create=True) as project:
        chapters = _volume(project, tmp_path, text)
        project.set_setting('chapter_concurrency', '2')
        with project.db:
            project.db.execute("INSERT INTO glossary VALUES ('vi','notebook','sổ tay')")

        def respond(kind, payload):
            if kind == 'prescan':
                if 'pov_repairs' in payload:
                    assert 'chapters' not in payload
                    assert [row['chapter'] for row in payload['pov_repairs']] == [chapters[0].id, chapters[2].id]
                    assert sum(len(row['quote']) for row in payload['source_excerpts']) <= 6400
                    return {'patches': [
                        {'chapter': chapters[0].id, 'pov_character_id': 'char_alice',
                         'target_quote': text[0], 'support': [{'chapter': chapters[1].id, 'quote': text[1]}]},
                        {'chapter': chapters[2].id, 'pov_character_id': None, 'target_quote': '', 'support': []}]}
                return {'new_or_updated_characters': [{
                    'id': 'char_alice', 'canonical_name': 'Alice', 'aliases': [],
                    'gender': 'unknown', 'traits': '',
                    'evidence': [{'chapter': chapters[1].id, 'quote': text[1]}]}],
                    'chapter_povs': [{'chapter': row.id, 'pov_type': 'first_person',
                        'pov_character_id': 'char_alice' if row.id == chapters[1].id else None} for row in chapters]}
            assert kind == 'script'
            assert payload['glossary'] == {'notebook': 'sổ tay'}
            alice_code = next(row['id'] for row in payload['registry'] if row['canonical_name'] == 'Alice')
            assert payload['pov_type'] == 'first_person'
            assert payload['pov_character_id'] == (None if payload['chapter'] == chapters[2].title else alice_code)
            if payload['chapter'] in {chapters[0].title, chapters[1].title}:
                wave.wait()
            result = _script(payload)
            result.pop('pov_type')
            result.pop('pov_character_id')
            for row in result['segments']:
                row.pop('pov_type')
                row.pop('pov_character_id')
            return result

        endpoint = Endpoint(respond)
        Runner(project).analyze_chapters(chapters, endpoint)
        alice = resolve_id(project, 'Alice')
        assert alice is not None
        for chapter in chapters:
            validate_chapter(project, chapter.id)
        spans = [project.spans(chapter.id, 'vi')[0] for chapter in chapters]
        assert [(span.pov_type, span.pov_character_id) for span in spans] == [
            ('first_person', alice), ('first_person', alice), ('first_person', None)]
        assert [voice_role_for_span(project, span) for span in spans] == [
            f'character:{internal_id(project, alice)}', f'character:{internal_id(project, alice)}', 'narrator']
        assert len(registry(project)) == 1
        assert project.db.execute('SELECT message FROM script_warnings WHERE chapter=?', (chapters[2].id,)).fetchone()
        assert Counter(kind for kind, _ in endpoint.calls) == {'prescan': 2, 'script': 3, 'script_translation': 3}
        ids = [chapter.id for chapter in chapters]
    with Project(root) as project:
        endpoint = Endpoint(lambda *_: pytest.fail('Paid results must remain reusable after reopen'))
        Runner(project).analyze_chapters(project.chapters(), endpoint)
        assert not endpoint.calls
        assert [(project.spans(cid, 'vi')[0].pov_type, project.spans(cid, 'vi')[0].pov_character_id)
                for cid in ids] == [('first_person', alice), ('first_person', alice), ('first_person', None)]
