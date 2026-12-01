from __future__ import annotations

import sys
from pathlib import Path

import pytest

from story_audiobook import backend, local_tts
from story_audiobook.address_rules import seed_default_rules
from story_audiobook.backend import Runner
from story_audiobook.chat_client import ChatConfig
from story_audiobook.importers import DraftChapter
from story_audiobook.registry import register_character
from story_audiobook.script_pipeline import voice_role_for_span
from story_audiobook.store import AnalysisSpan, Project
from story_audiobook.voice_selection import design_omni_voices, propose_voices, representative_dialogue
from story_audiobook.workflow import voice_roles


class Endpoint:
    config = ChatConfig('http://127.0.0.1:8765/v1', 'fixture')

    def __init__(self, respond):
        self.respond = respond
        self.kinds = []
        self.translations = {}

    def complete(self, instruction, payload, schema, *, kind):
        self.kinds.append(kind)
        if kind == 'reconcile':
            return {'mappings': []}
        if kind == 'script_translation':
            assert all('text_vi' not in row for row in payload['segments'])
            return {'translations': [{'id': row['id'], 'text_vi': self.translations[
                row['first'], row['last']]} for row in payload['segments']]}
        result = self.respond(payload, kind)
        if kind == 'script':
            result = {**result, 'segments': [dict(row) for row in result['segments']]}
            self.translations = {(row['first'], row['last']): row.pop('text_vi')
                                 for row in result['segments']}
        return result


def _segment(sentence, speaker, kind, translated, *, pov=None):
    return {'first': sentence['id'], 'last': sentence['id'], 'type': kind,
            'speaker_id': speaker, 'emotion': 'neutral', 'text_vi': translated,
            'pov_type': 'first_person' if pov else 'third_person', 'pov_character_id': pov,
            'addressee_kind': 'unknown', 'addressee_id': None}


def _script(segments, pov=None):
    return {'pov_type': 'first_person' if pov else 'third_person', 'pov_character_id': pov,
            'segments': segments, 'temp_entities': [], 'facts': [], 'aliases': [], 'pauses': []}


@pytest.mark.parametrize('goal', [False, True])
def test_first_person_narration_thought_and_dialogue_use_one_synthesized_voice(tmp_path, monkeypatch, goal):
    text = 'My name is Alice. I must go. “I will go,” I said.'
    spoken = []
    model = tmp_path / 'model'
    model.mkdir()
    (model / 'config.json').write_text('{}', encoding='utf-8')
    tts = local_tts.TtsConfig(engine='omnivoice', python=Path(sys.executable), model=model,
                              voice_dir=tmp_path / 'voices')

    class Session:
        def __init__(self, config):
            assert config == tts

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def voices(self, language):
            return [local_tts.Voice('alice', 'Alice', language)]

        def synthesize_batch(self, clips):
            for value, voice, language, output in clips:
                spoken.append((value.strip(), voice, language))
                output.write_bytes(b'WAV')

    def encode(clips, output, *, pauses_ms):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b''.join(clip.read_bytes() for clip in clips))

    monkeypatch.setattr(backend, 'TtsSession', Session)
    monkeypatch.setattr(backend, 'encode_chapter', encode)
    root = tmp_path / 'project'
    with Project(root, create=True) as project:
        project.edit_chapters([DraftChapter('One', text)])
        with project.db:
            alice = register_character(project, 'Alice', gender='female')
        project.set_setting('goal_mode', '1' if goal else '0')
        seed_default_rules(project, 'vi', [(1, 'unknown', None, 'ta', '')])
        payloads = []

        def respond(payload, kind):
            assert kind == 'script'
            payloads.append(payload)
            rows = []
            for sentence in payload['sentences']:
                source = sentence['text'].strip()
                if source.startswith('My name'):
                    segment_type, vi = 'narration', 'Tôi tên Alice.'
                elif source.startswith('I must'):
                    segment_type, vi = 'inner_thought', 'Mình phải đi.'
                elif source.startswith('“'):
                    segment_type, vi = 'dialogue', '“Tôi sẽ đi,”'
                else:
                    segment_type, vi = 'narration', 'tôi nói.'
                speaker = alice if segment_type == 'dialogue' else 'SYS_NARRATOR'
                rows.append(_segment(sentence, speaker, segment_type, vi, pov=alice))
            return _script(rows, alice)

        endpoint = Endpoint(respond)
        project.allow_endpoint(endpoint.config.base_url)
        runner = Runner(project)
        runner.run('analyze', '', 1, chat=endpoint)
        spans = project.spans(1)
        assert {'narration', 'inner_thought', 'dialogue'} <= {s.segment_type for s in spans}
        assert {voice_role_for_span(project, s) for s in spans} == {'character:1'}
        assert voice_roles(project) == {'character:1': 'Alice'}
        assert representative_dialogue(project, 'vi', ['character:1'])['character:1']
        assert payloads[0]['address_preferences']
        before = list(endpoint.kinds)
        runner.run('translate', 'vi', 1, chat=endpoint)
        assert endpoint.kinds == before
        project.set_voice('vi', 'narrator', local_tts.model_identity(tts), 'unused-old-narrator', True)
        project.set_voice('vi', 'character:1', local_tts.model_identity(tts), 'alice', True)
        runner.run('audio', 'vi', 1, tts=tts)
        assert sorted(spoken) == sorted([('Tôi tên Alice.', 'alice', 'vi'), ('Mình phải đi.', 'alice', 'vi'),
                                        ('“Tôi sẽ đi,”', 'alice', 'vi'), ('tôi nói.', 'alice', 'vi')])
        assert runner.audio_collisions('vi', 'omnivoice') == []
    with Project(root) as project:
        assert {voice_role_for_span(project, s) for s in project.spans(1)} == {'character:1'}
        assert project.audio_current(1, 'vi')


def test_multiple_points_of_view_and_third_person_keep_distinct_voices(tmp_path):
    text = 'I am Alice. “Go.” I am Bob. “Stay.” Alice and Bob waited.'
    with Project(tmp_path / 'project', create=True) as project:
        project.edit_chapters([DraftChapter('One', text)])
        alice = register_character(project, 'Alice')
        bob = register_character(project, 'Bob')

        def respond(payload, kind):
            assert kind == 'script'
            rows = []
            for sentence in payload['sentences']:
                source = sentence['text'].strip()
                pov = alice if 'Alice.' in source or 'Go.' in source else bob
                if 'Alice and Bob' in source:
                    pov = None
                dialogue = source.startswith('“')
                rows.append(_segment(sentence, pov if dialogue else 'SYS_NARRATOR',
                                     'dialogue' if dialogue else 'narration', source, pov=pov))
            return _script(rows, alice)

        endpoint = Endpoint(respond)
        project.allow_endpoint(endpoint.config.base_url)
        Runner(project).run('analyze', '', 1, chat=endpoint)
        assert [voice_role_for_span(project, s) for s in project.spans(1)] == [
            'character:1', 'character:1', 'character:2', 'character:2', 'narrator',
        ]
        assert set(voice_roles(project)) == {'narrator', 'character:1', 'character:2'}
        propose_voices(project, 'vi', 'kokoro:fixture',
                       [local_tts.Voice(f'v{i}', str(i), 'vi') for i in range(3)], voice_roles(project))
        assert len({value[1] for value in project.voice_assignments('vi', 'kokoro').values()}) == 3


def test_omnivoice_design_creates_one_voice_for_character_narration_and_dialogue(tmp_path):
    created = []

    class Session:
        def voices(self, language):
            return created

        def create_voice(self, label, language, sample, *, instruct):
            voice = local_tts.Voice('one-voice', label, language)
            created.append(voice)
            return voice, tmp_path / 'reference.wav'

    payloads = []

    def respond(payload, kind):
        assert kind == 'voice_design'
        payloads.append(payload)
        return {'designs': [{'role': role, 'gender': '', 'age': '', 'pitch': 'moderate pitch',
                             'sample': 'Tôi nhớ ngày đầu tiên. Hôm ấy trời đẹp.'} for role in payload['roles']]}

    with Project(tmp_path / 'project', create=True) as project:
        text = 'I waited. “Hello.”'
        project.edit_chapters([DraftChapter('One', text)])
        with project.db:
            project.apply_analysis(1, 0, len(text), [AnalysisSpan(0, 10, 'narrator', 'Alice'),
                                                    AnalysisSpan(10, len(text), 'character', 'Alice')], [], {})
        endpoint = Endpoint(respond)
        project.allow_endpoint(endpoint.config.base_url)
        design_omni_voices(project, 'vi', 'vi', 'omnivoice:fixture', Session(), voice_roles(project), chat=endpoint,
                           retry_uncertain=False, pause=lambda: False, progress=lambda _: None, volume_id=None)
        assert payloads[0]['roles'] == {'character:1': 'Alice'}
        assert project.voice_assignments('vi', 'omnivoice') == {'character:1': ('omnivoice:fixture', 'one-voice', False)}
        assert [v.id for v in created] == ['one-voice']


def test_voice_change_invalidates_narration_and_manual_identity_survives_reanalysis(tmp_path):
    text = 'I waited.'
    with Project(tmp_path / 'project', create=True) as project:
        project.edit_chapters([DraftChapter('One', text)])
        with project.db:
            project.apply_analysis(1, 0, len(text), [AnalysisSpan(0, len(text), 'narrator', 'Alice')], [], {})
        span = project.spans(1)[0]
        project.set_speaker(span.id, 'narrator', span.character_id)
        project.set_voice('vi', 'character:1', 'kokoro:fixture', 'old', True)
        path = project.audio_path(1, 'vi')
        path.parent.mkdir(parents=True)
        path.write_bytes(b'old-mp3')
        with project.db:
            project.save_generated(1, 'vi', {span.id: 'Tôi đợi.'})
            project.db.execute("INSERT INTO audio VALUES (1,'vi','old',1)")
        assert project.audio_current(1, 'vi')
        project.set_voice('vi', 'character:1', 'kokoro:fixture', 'new', True)
        assert not project.audio_current(1, 'vi') and path.read_bytes() == b'old-mp3'
        with project.db:
            project.apply_analysis(1, 0, len(text), [AnalysisSpan(0, len(text), 'narrator', '')], [], {})
        current = project.spans(1, 'vi')[0]
        assert (current.role, current.character_id, current.translation, current.stale) == ('narrator', 1, 'Tôi đợi.', False)
        with pytest.raises(ValueError, match='không còn tồn tại'):
            project.set_speaker(span.id, 'narrator', 999)


def test_later_first_person_passage_reuses_registry_id_after_reopen(tmp_path):
    root = tmp_path / 'project'
    first, later = 'My name is Alice.', 'I waited by the door.'
    with Project(root, create=True) as project:
        project.edit_chapters([DraftChapter('One', first), DraftChapter('Two', later)])
        with project.db:
            alice = register_character(project, 'Alice', aliases=['Al'])
        project.set_voice('vi', 'character:1', 'kokoro:fixture', 'saved', True)
    with Project(root) as project:
        received = []

        def respond(payload, kind):
            assert kind == 'script'
            received.append(payload)
            return _script([_segment(s, 'SYS_NARRATOR', 'narration', 'Tôi đợi bên cửa.', pov=alice)
                            for s in payload['sentences']], alice)

        endpoint = Endpoint(respond)
        project.allow_endpoint(endpoint.config.base_url)
        Runner(project).run('analyze', '', 2, chat=endpoint)
        assert received[0]['registry'][0]['id'] == 'c1'
        assert received[0]['registry'][0]['aliases'] == ['Al']
        assert voice_role_for_span(project, project.spans(2)[0]) == 'character:1'
        assert project.voice_assignments('vi', 'kokoro')['character:1'] == ('kokoro:fixture', 'saved', True)


def test_manual_thought_reassignment_updates_pov_without_changing_segment_type(tmp_path):
    with Project(tmp_path / 'project', create=True) as project:
        project.edit_chapters([DraftChapter('One', 'I waited.')])
        alice = register_character(project, 'Alice')
        bob = register_character(project, 'Bob')

        def respond(payload, kind):
            assert kind == 'script'
            return _script([_segment(s, alice, 'inner_thought', 'Mình đợi.', pov=alice)
                            for s in payload['sentences']], alice)

        endpoint = Endpoint(respond)
        project.allow_endpoint(endpoint.config.base_url)
        Runner(project).run('analyze', '', 1, chat=endpoint)
        span = project.spans(1)[0]
        project.set_speaker(span.id, 'character', 2)
        changed = project.spans(1)[0]
        assert (changed.segment_type, changed.speaker_id, changed.pov_character_id) == ('inner_thought', bob, bob)
        assert voice_role_for_span(project, changed) == 'character:2'
        project.set_speaker(span.id, 'narrator', None)
        independent = project.spans(1)[0]
        assert independent.segment_type == 'inner_thought'
        assert independent.pov_type == 'third_person' and independent.pov_character_id is None
        assert voice_role_for_span(project, independent) == 'narrator'


@pytest.mark.parametrize('kind', ['narration', 'inner_thought'])
def test_unresolved_first_person_voice_lookup_keeps_pov_and_neutral_role_after_reopen(tmp_path, kind):
    root = tmp_path / 'project'
    with Project(root, create=True) as project:
        source = tmp_path / 'source.txt'
        source.write_text('I waited.', encoding='utf-8')
        project.import_book(source, [DraftChapter('Opening', 'I waited.')])
        with project.db:
            project.apply_analysis(1, 0, len('I waited.'), [
                AnalysisSpan(0, len('I waited.'), 'narrator', 'SYS_NARRATOR')], [], {})
            project.db.execute('''UPDATE spans SET segment_type=?,pov_type='first_person',
                pov_character_id=NULL,speaker_id='SYS_NARRATOR' WHERE chapter=1''', (kind,))
        assert voice_role_for_span(project, project.spans(1)[0]) == 'narrator'
    with Project(root) as project:
        span, = project.spans(1)
        assert (span.segment_type, span.pov_type, span.pov_character_id, span.speaker_id) == (
            kind, 'first_person', None, 'SYS_NARRATOR')
        assert voice_role_for_span(project, span) == 'narrator'
        assert project.db.execute('SELECT DISTINCT code FROM script_warnings').fetchall() == [('unresolved_pov',)]
        assert project.characters() == []


def test_unresolved_narration_and_thought_synthesize_neutrally_without_changing_dialogue(tmp_path, monkeypatch):
    from story_audiobook.script_pipeline import prepare_chapter

    text = 'I waited.\nI must go.\nAlice called.'
    spoken = []
    model = tmp_path / 'model'
    model.mkdir()
    (model / 'config.json').write_text('{}', encoding='utf-8')
    tts = local_tts.TtsConfig(engine='omnivoice', python=Path(sys.executable), model=model,
                            voice_dir=tmp_path / 'voices')

    class Session:
        def __init__(self, config):
            assert config == tts

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def voices(self, language):
            return [local_tts.Voice('neutral', 'Narrator', language), local_tts.Voice('alice', 'Alice', language)]

        def synthesize_batch(self, clips):
            for value, voice, language, output in clips:
                spoken.append((value.strip(), voice, language))
                output.write_bytes(b'WAV')

    def encode(clips, output, *, pauses_ms):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b''.join(clip.read_bytes() for clip in clips))

    monkeypatch.setattr(backend, 'TtsSession', Session)
    monkeypatch.setattr(backend, 'encode_chapter', encode)
    with Project(tmp_path / 'project', create=True) as project:
        project.edit_chapters([DraftChapter('Opening', text)])
        with project.db:
            alice = register_character(project, 'Alice', gender='female')
        pov = {'pov_type': 'first_person', 'pov_character_id': None}
        def respond(payload, kind):
            assert kind == 'script'
            rows = [dict(_segment(sentence, alice, segment_type, translated), **pov)
                    for sentence, segment_type, translated in zip(payload['sentences'],
                        ['narration', 'inner_thought', 'dialogue'], ['Tôi đợi.', 'Mình phải đi.', 'Alice gọi.'])]
            return {**_script(rows), **pov}
        endpoint = Endpoint(respond)
        project.allow_endpoint(endpoint.config.base_url)
        assert prepare_chapter(project, project.chapters()[0], endpoint)
        project.set_voice('vi', 'narrator', local_tts.model_identity(tts), 'neutral', True)
        project.set_voice('vi', 'character:1', local_tts.model_identity(tts), 'alice', True)
        Runner(project).run('audio', 'vi', 1, tts=tts)
        assert sorted(spoken) == sorted([('Tôi đợi.', 'neutral', 'vi'), ('Mình phải đi.', 'neutral', 'vi'),
                                        ('Alice gọi.', 'alice', 'vi')])
        assert [(span.pov_type, span.pov_character_id) for span in project.spans(1)] == [('first_person', None)] * 3
        assert project.voice_assignments('vi', 'omnivoice')['character:1'][2] is True
        assert endpoint.kinds == ['script', 'script_translation']
