from __future__ import annotations

import sys
from pathlib import Path

import pytest

from story_audiobook import backend, local_tts, workflow
from story_audiobook.backend import Runner, UncertainError
from story_audiobook.chat_client import ChatConfig, ChatError, ChatSchemaError
from story_audiobook.importers import DraftChapter
from story_audiobook.store import AnalysisSpan, Project
from story_audiobook.workflow import (
    EXPORT_NAME, TARGET, PausedError, approve_phase, invalidate_phases, phase_state,
    prepare_book, render_book, review_count, translate_book, voice_roles,
)

BOOK = 'Người kể mở đầu. A nói: «Chào». Một giọng khác đáp: «Ừ».'
_VI_VOICES = [
    {'id': 'vi_an', 'label': 'An', 'language': 'vi-VN'},
    {'id': 'vi_binh', 'label': 'Bình', 'language': 'vi-VN'},
    {'id': 'vi_chi', 'label': 'Chi', 'language': 'vi-VN'},
]


class _Endpoint:
    def __init__(self) -> None:
        self.config = ChatConfig('http://127.0.0.1:8765/v1', 'fixture')
        self.calls = 0

    def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
        self.calls += 1
        if kind == 'voice':
            return {'assignments': [{'role': role, 'voice': voice} for role, voice in
                                    zip(payload['roles'], payload['voices'], strict=False)]}
        if kind == 'prescan':
            return {'new_or_updated_characters': [], 'chapter_povs': [
                {'chapter': chapter['id'], 'pov_type': 'third_person', 'pov_character_id': None}
                for chapter in payload['chapters']
            ]}
        if kind == 'reconcile':
            return {'mappings': []}
        if kind == 'script_translation':
            assert all('text_vi' not in row for row in payload['segments'])
            return {'translations': [{'id': row['id'], 'text_vi': ''.join(
                sentence['text'] for sentence in payload['sentences']
                if row['first'] <= sentence['id'] <= row['last'])} for row in payload['segments']]}
        assert kind == 'script'
        sentences = payload['sentences']
        return _script([_segment(sentences, s['id'], s['id']) for s in sentences])


def _segment(sentences, first, last, speaker='SYS_NARRATOR', kind='narration'):
    return {'first': first, 'last': last, 'type': kind, 'speaker_id': speaker, 'emotion': 'neutral',
            'pov_type': 'third_person', 'pov_character_id': None,
            'addressee_kind': 'unknown', 'addressee_id': None}


def _script(segments):
    return {'pov_type': 'third_person', 'pov_character_id': None, 'segments': segments,
            'temp_entities': [], 'facts': [], 'aliases': [], 'pauses': []}


class _ReviewEndpoint(_Endpoint):
    def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
        if kind == 'reconcile':
            self.calls += 1
            return {'mappings': [{'temp_id': 'TEMP_A', 'action': 'fallback', 'speaker_id': 'm',
                'canonical_name': None, 'gender': 'unknown', 'aliases': [], 'evidence': []}]}
        if kind != 'script':
            return super().complete(instruction, payload, schema, kind=kind)
        self.calls += 1
        sentences = payload['sentences']
        split = next(s['id'] for s in sentences if 'B đáp' in s['text'])
        return {**_script([_segment(sentences, 1, split - 1, 'TEMP_A', 'dialogue'),
                           _segment(sentences, split, len(sentences))]),
                'temp_entities': [{'temp_id': 'TEMP_A', 'description': 'A', 'sample_context': sentences[0]['text'],
                                   'gender': 'unknown', 'canonical_name': ''}]}


def _tts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> local_tts.TtsConfig:
    class Session:
        def __init__(self, config):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def voices(self, language):
            return [local_tts.Voice(v['id'], v['label'], language) for v in _VI_VOICES]

        def synthesize(self, text, voice, language, output):
            output.write_bytes(b'WAV')

    def encode(clips, output, *, pauses_ms):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b'MP3:' + b''.join(clip.read_bytes() for clip in clips))

    monkeypatch.setattr(workflow, 'TtsSession', Session)
    monkeypatch.setattr(backend, 'TtsSession', Session)
    monkeypatch.setattr(backend, 'encode_chapter', encode)
    monkeypatch.setattr(workflow, 'merge_chapters', lambda chapters, output:
                        output.write_bytes(b''.join(path.read_bytes() for path in chapters)))
    model = tmp_path / 'model'
    model.mkdir(exist_ok=True)
    (model / 'tokens.txt').write_text('a 1\n', encoding='utf-8')
    return local_tts.TtsConfig(engine='kokoro', python=Path(sys.executable), model=model)


def _project(tmp_path: Path, text: str = BOOK, *, analyzed: bool = False) -> Project:
    tmp_path.mkdir(exist_ok=True)
    source = tmp_path / 'source.txt'
    source.write_text(text, encoding='utf-8')
    project = Project(tmp_path / 'book', create=True)
    project.import_book(source, [DraftChapter('Chương 1', text)])
    if analyzed:
        with project.db:
            project.apply_analysis(1, 0, len(text), [AnalysisSpan(0, len(text), 'narrator', '')], [], {})
    return project


@pytest.mark.parametrize('text,expected', [
    ('★”', []), ('…?!\n\n***', []),
    ('Xin chào. ★”', ['Xin chào. ']),
    ('★\n\nXin chào.\n\n***\n\nTạm biệt!', ['Xin chào.\n\n', 'Tạm biệt!']),
    ('“Xin chào ★”', ['“Xin chào ★”']),
    ('123. 中文。こんにちは。', ['123. ', '中文。', 'こんにちは。']),
    ('a' * 280 + '★”', ['a' * 280]),
])
def test_speech_parts_only_synthesize_fragments_with_words_or_numbers(text, expected):
    from story_audiobook.reading import reading_breaks

    parts = list(backend._speech_parts(text, reading_breaks(text)))
    assert [part for _, _, part in parts] == expected
    assert all(text[lo:end] == part.rstrip() for lo, end, part in parts)


def test_render_skips_symbol_only_clips_preserves_text_order_and_reuses_cache(tmp_path, monkeypatch):
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    text = 'Xin chào. ★”\n\n***\n\nTạm biệt!'
    calls = []

    def synthesize(_self, value, _voice, _language, output):
        assert any(char.isalnum() for char in value)
        calls.append(value)
        output.write_bytes(value.encode('utf-8'))

    monkeypatch.setattr(workflow.TtsSession, 'synthesize', synthesize)
    with _project(tmp_path, text) as project:
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        approve_phase(project, 1, engine='kokoro')
        translate_book(project, endpoint, lambda _: None, lambda: False, engine='kokoro')
        approve_phase(project, 2, engine='kokoro')
        saved = project.spans(1, 'vi')
        render_book(project, tts, lambda _: None, lambda: False)
        assert [value.strip() for value in calls] == ['Xin chào.', 'Tạm biệt!']
        assert project.audio_playback_path(1, 'vi').read_bytes() == b'MP3:' + ''.join(calls).encode('utf-8')
        assert not project.audio_path(1, 'vi').exists()
        assert list((project.output_root / 'clips').iterdir()) == []
        assert project.spans(1, 'vi') == saved
        assert project.chapters()[0].text == text
        calls.clear()
        render_book(project, tts, lambda _: None, lambda: False)
        assert calls == []


def test_render_logs_exact_failed_clip_without_text_or_damaged_output(tmp_path, monkeypatch):
    import json
    from story_audiobook.diagnostics import record_failure

    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()

    def fail(_self, value, _voice, _language, output):
        output.write_bytes(b'partial')
        error = ValueError('Private exception text')
        error._tts_diagnostics = {'problem': 'nonfinite', 'shape': [2], 'samples': 2,
                                  'nan_samples': 1, 'inf_samples': 1, 'sample_rate': 24000,
                                  'private': value}
        raise error

    monkeypatch.setattr(workflow.TtsSession, 'synthesize', fail)
    with _project(tmp_path, 'Private source sentence.') as project:
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        approve_phase(project, 1, engine='kokoro')
        translate_book(project, endpoint, lambda _: None, lambda: False, engine='kokoro')
        approve_phase(project, 2, engine='kokoro')
        with pytest.raises(ValueError) as failure:
            render_book(project, tts, lambda _: None, lambda: False)
        record_failure(project.root, failure.value, stage='render')
        rows = [json.loads(line) for line in (project.root / 'chat-errors.jsonl').read_text().splitlines()]
        assert len(rows) == 1
        row = rows[0]
        assert (row['stage'], row['chapter'], row['unit']) == ('audio', 1, 1)
        assert row['audio']['problem'] == 'nonfinite'
        assert row['audio']['nan_samples'] == row['audio']['inf_samples'] == 1
        assert row['audio']['shape'] == [2]
        assert len(row['audio']['clip_key']) == 64
        assert row['audio']['engine'] == 'kokoro'
        assert 'Private' not in str(row)
        assert not list((project.output_root / 'clips').iterdir())
        assert not project.audio_current(1, 'vi')


@pytest.mark.parametrize('mode', ['normal', 'pause', 'failure', 'force'])
def test_audio_batch_eight_groups_lengths_preserves_cache_order_tail_and_pause(tmp_path, monkeypatch, mode):
    import json
    from types import SimpleNamespace
    from story_audiobook.audio import clip_key

    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    text = 'One. Two. Three. Four. Five. Six. Seven. Eight. Nine. Ten. Eleven. Twelve. One.'
    with _project(tmp_path, text) as project:
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        assignments = project.voice_assignments('vi', 'kokoro')
        identity = 'omnivoice:batch'
        monkeypatch.setattr(project, 'voice_assignments', lambda *_: {
            role: (identity, 'voice', False) for role in assignments})
        cache = project.output_root / 'clips'
        cache.mkdir(exist_ok=True)
        cached = cache / (clip_key('Two.', identity, 'voice', 'vi') + '.wav')
        cached.write_bytes(b'OLD')
        calls = []
        stopped = False
        unique = text.split()[:-1]
        expected_jobs = sorted([value for value in unique if mode == 'force' or value != 'Two.'], key=len)

        class Session:
            config = SimpleNamespace(device='cuda')

            def synthesize_batch(self, clips):
                nonlocal stopped
                calls.append([value.strip() for value, _, _, _ in clips])
                for n, (value, voice, language, output) in enumerate(clips):
                    assert (voice, language) == ('voice', 'vi')
                    output.write_bytes(value.encode())
                    if mode == 'failure' and n == 1:
                        error = ValueError('invalid audio')
                        error._tts_diagnostics = {'problem': 'empty', 'batch_index': 1}
                        raise error
                if mode == 'pause':
                    stopped = True

        runner = Runner(project)
        if mode == 'failure':
            with pytest.raises(ValueError):
                runner.audio_chapter(project.chapters()[0], 'vi', Session(), identity, 'vi', {'voice'}, lambda: stopped)
            row = json.loads((project.root / 'chat-errors.jsonl').read_text().splitlines()[-1])
            assert row['unit'] == unique.index(expected_jobs[1]) + 1
            assert row['audio']['batch_index'] == 1 and row['audio']['batch_size'] == 8
            assert list(cache.iterdir()) == [cached]
            return
        done = runner.audio_chapter(project.chapters()[0], 'vi', Session(), identity, 'vi', {'voice'},
                                     lambda: stopped, force=mode == 'force')
        assert calls[0] == expected_jobs[:8]
        if mode == 'pause':
            assert not done and len(calls) == 1
            assert not project.audio_path(1, 'vi').is_file()
            stopped = False
            assert runner.audio_chapter(project.chapters()[0], 'vi', Session(), identity, 'vi', {'voice'}, lambda: False)
            assert calls[1:] == [expected_jobs[8:]]
            assert project.audio_path(1, 'vi').read_bytes() == b'MP3:' + text.replace(' ', '').replace('Two.', 'OLD').encode()
            return
        assert done
        assert calls[1:] == [expected_jobs[8:]]
        expected = text.replace(' ', '').encode() if mode == 'force' else text.replace(' ', '').replace('Two.', 'OLD').encode()
        assert project.audio_path(1, 'vi').read_bytes() == b'MP3:' + expected
        calls.clear()
        assert runner.audio_chapter(project.chapters()[0], 'vi', Session(), identity, 'vi', {'voice'}, lambda: False)
        assert calls == []


def test_prepare_book_analyzes_and_assigns_voices_then_translate_book(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    with _project(tmp_path) as project:
        project.allow_endpoint(endpoint.config.base_url)
        messages: list[str] = []
        catalog = prepare_book(project, endpoint, tts, messages.append, lambda: False)

        assert [voice.id for voice in catalog] == [voice['id'] for voice in _VI_VOICES]
        chapter = project.chapters()[0]
        assert project.status(chapter.id, 'analyze', '') == 'done'
        assert project.status(chapter.id, 'translate', 'vi') == 'done'
        assert phase_state(project, 1, engine="kokoro") == 'done'
        assert phase_state(project, 2, engine="kokoro") == 'pending'
        assert project.setting('quick_voice_approved') == '0'
        assigned = {role: voice for role, (_, voice, _) in project.voice_assignments('vi', "kokoro").items()}
        assert assigned['narrator'] in {voice['id'] for voice in _VI_VOICES}

        with pytest.raises(ValueError, match='Duyệt phân vai'):
            translate_book(project, endpoint, messages.append, lambda: False, engine="kokoro")
        approve_phase(project, 1, engine="kokoro")
        assert phase_state(project, 1, engine="kokoro") == 'approved'
        assert project.setting('quick_voice_approved') == '1'

        translate_book(project, endpoint, messages.append, lambda: False, engine="kokoro")
        assert project.status(chapter.id, 'translate', 'vi') == 'done'
        assert phase_state(project, 2, engine="kokoro") == 'done'
        approve_phase(project, 2, engine="kokoro")
        assert phase_state(project, 2, engine="kokoro") == 'approved'


def test_prepare_book_processes_chapters_in_order_before_review(tmp_path, monkeypatch):
    texts = ['Mai mở cửa.\nMột.', 'Minh ra ngoài.\nHai.']
    seen = []

    class OrderedEndpoint(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            if kind == 'script':
                if seen:
                    assert project.status(1, 'analyze', '') == 'done'
                seen.append(''.join(s['text'] for s in payload['sentences']))
            return super().complete(instruction, payload, schema, kind=kind)

    endpoint = OrderedEndpoint()
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter(str(i), text) for i, text in enumerate(texts, 1)])
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, _tts(tmp_path, monkeypatch), lambda _: None, lambda: False)
        assert seen == texts
        assert all(project.status(c.id, 'translate', 'vi') == 'done' for c in project.chapters())
        assert phase_state(project, 2, engine='kokoro') == 'pending'
        approve_phase(project, 1, engine='kokoro')
        calls = endpoint.calls
        translate_book(project, endpoint, lambda _: None, lambda: False, engine='kokoro')
        assert endpoint.calls == calls

def test_failed_first_chapter_does_not_translate_following_chapters(tmp_path, monkeypatch):
    seen = []

    class FailingEndpoint(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            if kind == 'script':
                seen.append(''.join(s['text'] for s in payload['sentences']))
                raise ValueError('request stopped')
            return super().complete(instruction, payload, schema, kind=kind)

    endpoint = FailingEndpoint()
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('One', 'First.'), DraftChapter('Two', 'Second.')])
        project.allow_endpoint(endpoint.config.base_url)
        tts = _tts(tmp_path, monkeypatch)

        def no_tts(_config):
            raise AssertionError('Không mở TTS trước khi kịch bản hợp lệ.')

        monkeypatch.setattr(workflow, 'TtsSession', no_tts)
        with pytest.raises(ValueError, match='request stopped'):
            prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        assert seen and set(seen) == {'First.'}
        assert project.status(2, 'translate', 'vi') == 'pending'


def test_ai_voice_proposals_are_classified(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tts = _tts(tmp_path, monkeypatch)

    class VoiceEndpoint(_Endpoint):
        def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
            assert kind == 'voice'
            self.calls += 1
            return {'assignments': [{'role': 'narrator', 'voice': 'vi_an'}]}

    endpoint = VoiceEndpoint()
    with _project(tmp_path, analyzed=True) as project:
        project.allow_endpoint(endpoint.config.base_url)
        Runner(project).propose_voices('vi', tts, 'vi-VN', chat=endpoint)
        assert endpoint.calls == 1
        assert project.voice_assignments('vi', "kokoro")['narrator'][1] == 'vi_an'


def test_prepare_book_is_resumable_without_recalling_the_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    with _project(tmp_path) as project:
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        calls = endpoint.calls
        prepare_book(project, None, tts, lambda _: None, lambda: False)
        assert endpoint.calls == calls
        approve_phase(project, 1, engine="kokoro")
        translate_book(project, endpoint, lambda _: None, lambda: False, engine="kokoro")
        t_calls = endpoint.calls
        translate_book(project, None, lambda _: None, lambda: False, engine="kokoro")
        assert endpoint.calls == t_calls

def test_prepare_book_marks_unidentified_dialogue_for_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _ReviewEndpoint()
    with _project(tmp_path, 'A nói: «Chào». B đáp: «Ừ».') as project:
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        roles = voice_roles(project)
        assert {'narrator', 'extra_male'} <= set(roles)
        assert review_count(project) == 1
        assert project.spans(project.chapters()[0].id)[0].speaker_id == 'SYS_EXTRA_MALE'
        assert 'extra_male' in project.voice_assignments('vi', 'kokoro')


def test_manual_address_review_blocks_initial_metadata_request(tmp_path, monkeypatch):
    endpoint = _Endpoint()
    with _project(tmp_path, 'One sentence.') as project:
        project.allow_endpoint(endpoint.config.base_url)
        project.set_setting('quick_manual_address', '1')
        with pytest.raises(workflow.AddressReviewRequired):
            prepare_book(project, endpoint, _tts(tmp_path, monkeypatch), lambda _: None, lambda: False)
        assert endpoint.calls == 0
        project.set_setting('quick_address_reviewed', '1')
        prepare_book(project, endpoint, _tts(tmp_path, monkeypatch), lambda _: None, lambda: False)
        assert project.status(1, 'translate', 'vi') == 'done'


def test_prepare_book_raises_on_pause_before_any_model_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    with _project(tmp_path) as project:
        project.allow_endpoint(endpoint.config.base_url)
        with pytest.raises(PausedError):
            prepare_book(project, endpoint, tts, lambda _: None, lambda: True)
        assert endpoint.calls == 0
        assert phase_state(project, 1, engine="kokoro") == 'pending'


def test_render_book_requires_approved_voices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts = _tts(tmp_path, monkeypatch)
    with _project(tmp_path) as project:
        with pytest.raises(ValueError, match='Duyệt phân vai'):
            render_book(project, tts, lambda _: None, lambda: False)


def test_render_book_keeps_manual_translation_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    with _project(tmp_path) as project:
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        approve_phase(project, 1, engine="kokoro")
        translate_book(project, endpoint, lambda _: None, lambda: False, engine="kokoro")
        approve_phase(project, 2, engine="kokoro")
        manual = project.root / EXPORT_NAME
        manual.write_text('bản dịch tự sửa', encoding='utf-8')

        def fake_audio(_self, chapter, *_args, **_kwargs) -> bool:
            output = project.audio_path(chapter.id, 'vi')
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b'MP3')
            with project.db:
                project.db.execute('INSERT OR REPLACE INTO audio VALUES (?,?,?,1)',
                                   (chapter.id, 'vi', 'stub'))
            return True

        monkeypatch.setattr(Runner, 'audio_chapter', fake_audio)
        messages: list[str] = []
        render_book(project, tts, messages.append, lambda: False)
        assert manual.read_text(encoding='utf-8') == 'bản dịch tự sửa'
        assert any('sửa tay' in message for message in messages)
        assert project.audio_current(project.chapters()[0].id, 'vi')
        assert phase_state(project, 3, engine="kokoro") == 'done'
        approve_phase(project, 3, engine="kokoro")
        assert phase_state(project, 3, engine="kokoro") == 'approved'


def test_propose_voices_retries_schema_mismatch_up_to_four_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    tts = _tts(tmp_path, monkeypatch)
    instructions: list[str] = []

    class VoiceRetryEndpoint(_Endpoint):
        def __init__(self, failures: int) -> None:
            super().__init__()
            self.failures = failures

        def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
            assert kind == 'voice'
            self.calls += 1
            instructions.append(instruction)
            if self.calls <= self.failures:
                raise ChatSchemaError('at $: missing required keys: assignments')
            return {'assignments': [{'role': 'narrator', 'voice': 'vi_an'}]}

    recover = VoiceRetryEndpoint(failures=2)
    with _project(tmp_path / 'ok', analyzed=True) as project:
        project.allow_endpoint(recover.config.base_url)
        Runner(project).propose_voices('vi', tts, 'vi-VN', chat=recover)
        assert recover.calls == 3
        assert 'at $: missing required keys: assignments' in instructions[1]
        assert project.voice_assignments('vi', "kokoro")['narrator'][1] == 'vi_an'

    exhaust = VoiceRetryEndpoint(failures=10)
    with _project(tmp_path / 'fail', analyzed=True) as project:
        project.allow_endpoint(exhaust.config.base_url)
        with pytest.raises(ChatSchemaError):
            Runner(project).propose_voices('vi', tts, 'vi-VN', chat=exhaust)
        assert exhaust.calls == 4


def test_append_reuses_returning_voice_after_reopen(tmp_path, monkeypatch):
    from story_audiobook.importers import load_epub
    from test_quick_identity import _build_epub

    tts = _tts(tmp_path, monkeypatch)
    books = [_build_epub(tmp_path / f'{i}.epub', ['en'], [('Arrival', body)])
             for i, body in enumerate(['Mai found the key.', 'Mai opens the gate. Linh calls out.'], 1)]
    root = tmp_path / 'series'
    asked = []

    class Endpoint(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            if kind == 'prescan':
                known = {row['canonical_name']: row['id'] for row in payload['registry']}
                return {'new_or_updated_characters': [
                    {'id': known.get(name, f'char_{name.lower()}'), 'canonical_name': name,
                     'gender': 'female', 'traits': 'calm', 'aliases': [], 'evidence': [
                         {'chapter': chapter['id'], 'quote': chapter['text']}
                         for chapter in payload['chapters'] if name in chapter['text']
                     ]}
                    for name in ('Mai', 'Linh') if any(name in c['text'] for c in payload['chapters'])
                ], 'chapter_povs': [
                    {'chapter': chapter['id'], 'pov_type': 'third_person', 'pov_character_id': None}
                    for chapter in payload['chapters']
                ]}
            if kind == 'voice':
                asked.append(list(payload['roles'].values()))
                assert all(row == {'gender': 'female', 'traits': 'calm'}
                           for row in payload['characters'].values())
                return {'assignments': [{'role': role, 'voice': {'Mai': 'vi_an', 'Linh': 'vi_chi'}.get(name, 'vi_binh')}
                                        for role, name in payload['roles'].items()]}
            if kind == 'script':
                registry = {r['canonical_name']: r['id'] for r in payload['registry']}
                assignments = project.voice_assignments('vi', 'kokoro')
                assert all(f'character:{cid}' in assignments for cid, name, _ in project.characters()
                           if name in ''.join(s['text'] for s in payload['sentences']))
                return _script([_segment(payload['sentences'], s['id'], s['id'],
                                         registry['Linh' if 'Linh' in s['text'] else 'Mai'], 'dialogue')
                                for s in payload['sentences']])
            return super().complete(instruction, payload, schema, kind=kind)

    endpoint = Endpoint()
    def run(project):
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        approve_phase(project, 1, engine="kokoro")
        translate_book(project, endpoint, lambda _: None, lambda: False, engine="kokoro")
        approve_phase(project, 2, engine="kokoro")
        render_book(project, tts, lambda _: None, lambda: False)
        approve_phase(project, 3, engine="kokoro")

    with Project(root, create=True) as project:
        project.import_book(books[0], load_epub(books[0])[0])
        project.allow_endpoint(endpoint.config.base_url)
        project.set_setting('goal_mode', '1')
        run(project)
        saved = project.voice_assignments('vi', "kokoro")
        first = project.audio_playback_path(1, 'vi')
        first_audio = first.read_bytes()
        export = (root / EXPORT_NAME).read_bytes()
    with Project(root) as project:
        project.append_volume(books[1], load_epub(books[1])[0])
        run(project)
        assert asked[-1] == ['Linh']
        assert saved.items() <= project.voice_assignments('vi', "kokoro").items()
        assert first.read_bytes().startswith(first_audio) and project.audio_current(1, 'vi')
        assert project.audio_current(2, 'vi')
        assert (root / EXPORT_NAME).read_bytes() == export
        assert 'Linh' in (root / 'ban-dich-bo.vi.txt').read_text(encoding='utf-8')
        from story_audiobook.voice_selection import propose_voices
        with pytest.raises(ValueError, match='Giọng đã lưu'):
            propose_voices(project, 'vi', 'kokoro:different-model', [local_tts.Voice('new', 'New', 'vi')],
                           voice_roles(project), chat=endpoint)
        assert saved.items() <= project.voice_assignments('vi', "kokoro").items()


def test_single_chapter_retry_and_phase_invalidation_preserve_other_chapters_and_manual_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts = _tts(tmp_path, monkeypatch)
    seen_analyze: list[str] = []

    class TrackingEndpoint(_Endpoint):
        def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
            if kind == 'script':
                seen_analyze.append(''.join(s['text'] for s in payload['sentences']))
                sentences = payload['sentences']
                return _script([_segment(sentences, s['id'], s['id']) for s in sentences])
            return super().complete(instruction, payload, schema, kind=kind)

    endpoint = TrackingEndpoint()
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([
            DraftChapter('Chương 1', 'Một câu đầu.\nMột câu sau.'),
            DraftChapter('Chương 2', 'Hai câu đầu.\nHai câu sau.'),
        ])
        project.allow_endpoint(endpoint.config.base_url)
        c1, c2 = project.chapters()

        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        approve_phase(project, 1, engine="kokoro")
        translate_book(project, endpoint, lambda _: None, lambda: False, engine="kokoro")
        approve_phase(project, 2, engine="kokoro")
        invalidate_phases(project, 4, [c1])
        assert phase_state(project, 2, engine="kokoro") == 'approved'

        span1, _ = project.spans(c1.id)
        project.set_translation(span1.id, 'vi', 'Bản dịch tự sửa')
        assert project.spans(c1.id, 'vi')[0].translation == 'Bản dịch tự sửa'

        # Stale translation on chapter 2 while marker was approved forces phase_state(2)='pending'
        # and downgrades chapter 2 marker to 'done' once translated.
        with project.db:
            project.db.execute(
                'UPDATE translations SET stale=1 WHERE span IN (SELECT id FROM spans WHERE chapter=?)',
                (c2.id,),
            )
        assert phase_state(project, 1, engine="kokoro") == 'approved'
        assert phase_state(project, 2, engine="kokoro") == 'pending'
        translate_book(project, endpoint, lambda _: None, lambda: False, chapter_id=c2.id, engine="kokoro")
        assert phase_state(project, 2, engine="kokoro") == 'done'
        approve_phase(project, 2, engine="kokoro")

        # Retry phase 2 on chapter 1 only: preserves manual edit on span1 and approved marker on chapter 2.
        seen_analyze.clear()
        translate_book(project, endpoint, lambda _: None, lambda: False, chapter_id=c1.id, restart=True, engine="kokoro")
        assert seen_analyze == [c1.text]
        assert project.spans(c1.id, 'vi')[0].translation == 'Bản dịch tự sửa'
        assert phase_state(project, 2, engine="kokoro") == 'done'
        approve_phase(project, 2, engine="kokoro")

        # Retry phase 1 on chapter 1 only: sends only chapter 1, preserves chapter 2, blocks phase 2 until re-approved.
        seen_analyze.clear()
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False, chapter_id=c1.id, restart=True)
        assert seen_analyze == ['Một câu đầu.\nMột câu sau.']
        assert phase_state(project, 1, engine="kokoro") == 'done'
        assert phase_state(project, 2, engine="kokoro") == 'pending'
        with pytest.raises(ValueError, match='Duyệt phân vai'):
            translate_book(project, endpoint, lambda _: None, lambda: False, engine="kokoro")
        assert project.status(c2.id, 'translate', 'vi') == 'done'


@pytest.mark.parametrize('suffix', ['.epub', '.pdf'])
def test_full_prepare_retry_rescans_selected_volumes_but_chapter_retry_keeps_cache(tmp_path, monkeypatch, suffix):
    from story_audiobook.registry import register_character, resolve_id, voice_role

    tts = _tts(tmp_path, monkeypatch)
    calls = []
    fail_scan = False

    class Endpoint(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            if kind in {'prescan', 'script', 'script_translation'}:
                calls.append((kind, payload))
            if kind == 'prescan' and fail_scan:
                raise ChatError('Disconnected after send', uncertain=True)
            return super().complete(instruction, payload, schema, kind=kind)

    endpoint = Endpoint()
    with Project(tmp_path / 'book', create=True) as project:
        volumes = []
        for number in (1, 2):
            texts = [f'Alice arrives in volume {number}.', f'A second scene in volume {number}.',
                     f'Alice is mentioned later in volume {number}.']
            source = tmp_path / f'volume-{number}{suffix}'
            source.write_text('\n'.join(texts), encoding='utf-8')
            volumes.append(project.append_volume(source, [
                DraftChapter('One', texts[0]), DraftChapter('Two', texts[1]), DraftChapter('Skipped', texts[2], False),
            ]))
        project.allow_endpoint(endpoint.config.base_url)
        project.set_setting('chapter_concurrency', '1')
        alice = register_character(project, 'Alice', aliases=['Al'], gender='female', traits='calm')
        project.set_voice('vi', voice_role(project, alice), local_tts.model_identity(tts), 'vi_chi', True)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        saved_voices = project.voice_assignments('vi', 'kokoro')
        first, second = volumes
        chapters = project.chapters()
        chapter = next(c for c in chapters if c.volume_id == first)
        project.set_translation(project.spans(chapter.id)[0].id, 'vi', 'Bản dịch tự sửa')
        other_spans = {c.id: project.spans(c.id, 'vi') for c in chapters if c.volume_id == second}

        calls.clear()
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False,
                     volume_id=first, chapter_id=chapter.id, restart=True)
        assert [kind for kind, _ in calls] == ['script', 'script_translation']
        assert calls[0][1]['chapter'] == chapter.title

        calls.clear()
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False, volume_id=first, restart=True)
        assert [kind for kind, _ in calls] == ['prescan', 'script', 'script_translation', 'script', 'script_translation']
        assert calls[0][1]['volume_id'] == first
        assert [row['text'] for row in calls[0][1]['chapters']] == [c.text for c in chapters
                                                                 if c.volume_id == first and c.included]
        assert {c.id: project.spans(c.id, 'vi') for c in chapters if c.volume_id == second} == other_spans
        assert project.spans(chapter.id, 'vi')[0].translation != 'Bản dịch tự sửa'
        assert resolve_id(project, 'Al') == alice
        assert project.voice_assignments('vi', 'kokoro') == saved_voices

        calls.clear()
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False, restart=True)
        assert [kind for kind, _ in calls] == ['prescan', 'script', 'script_translation', 'script', 'script_translation'] * 2
        assert [payload['volume_id'] for kind, payload in calls if kind == 'prescan'] == volumes
        assert project.spans(chapter.id, 'vi')[0].translation != 'Bản dịch tự sửa'
        assert resolve_id(project, 'Al') == alice
        assert project.voice_assignments('vi', 'kokoro') == saved_voices

        calls.clear()
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        assert calls == []

        fail_scan = True
        with pytest.raises(UncertainError):
            prepare_book(project, endpoint, tts, lambda _: None, lambda: False, volume_id=first, restart=True)
        assert [kind for kind, _ in calls] == ['prescan']
        fail_scan = False
        with pytest.raises(UncertainError):
            prepare_book(project, endpoint, tts, lambda _: None, lambda: False, volume_id=first, restart=True)
        assert [kind for kind, _ in calls] == ['prescan']
        calls.clear()
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False, volume_id=first, retry_uncertain=True)
        assert [kind for kind, _ in calls] == ['prescan', 'script', 'script_translation', 'script', 'script_translation']
        assert project.spans(chapter.id, 'vi')[0].translation != 'Bản dịch tự sửa'
        assert project.voice_assignments('vi', 'kokoro') == saved_voices


def test_prepare_resumes_with_new_model_without_resending_scan_or_completed_chapters(tmp_path, monkeypatch):
    tts = _tts(tmp_path, monkeypatch)
    sent = []

    class Interrupted(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            if kind == 'script' and payload['chapter'] == 'Two':
                raise ChatError('Chat server returned HTTP 503')
            return super().complete(instruction, payload, schema, kind=kind)

    class Replacement(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            assert kind != 'prescan', 'Resume with another model must reuse the paid scan'
            if kind == 'script':
                sent.append((payload['chapter'], self.config.model))
            return super().complete(instruction, payload, schema, kind=kind)

    with Project(tmp_path / 'book', create=True) as project:
        source = tmp_path / 'volume.epub'
        source.write_text('First.\nSecond.\nThird.', encoding='utf-8')
        project.append_volume(source, [DraftChapter('One', 'First.'), DraftChapter('Two', 'Second.'),
                                       DraftChapter('Three', 'Third.')])
        project.set_setting('chapter_concurrency', '1')
        original = Interrupted()
        project.allow_endpoint(original.config.base_url)
        with pytest.raises(ChatError, match='503'):
            prepare_book(project, original, tts, lambda _: None, lambda: False)
        assert project.status(1, 'analyze', '') == 'done'
        first_spans = project.spans(1, TARGET)
        replacement = Replacement()
        replacement.config = ChatConfig(original.config.base_url, 'replacement-model', 'json_schema')
        prepare_book(project, replacement, tts, lambda _: None, lambda: False)
        assert sent == [('Two', 'replacement-model'), ('Three', 'replacement-model')]
        assert project.spans(1, TARGET) == first_spans
        assert all(project.status(chapter.id, 'translate', TARGET) == 'done' for chapter in project.chapters())


@pytest.mark.parametrize('uncertain', [False, True])
def test_full_prepare_restart_discards_paused_quote_repair(tmp_path, monkeypatch, uncertain):
    from story_audiobook.volume_prescan import prescan_volume

    tts = _tts(tmp_path, monkeypatch)
    paused = False
    calls = []

    class InvalidScan(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            nonlocal paused
            assert kind == 'prescan'
            if 'chapters' not in payload:
                raise ChatError('Disconnected after send', uncertain=True)
            paused = not uncertain
            return {'new_or_updated_characters': [
                {'id': 'char_alice', 'canonical_name': 'Alice', 'aliases': [],
                 'gender': 'female', 'traits': 'quiet',
                 'evidence': [{'chapter': payload['chapters'][0]['id'], 'quote': 'not source'}]}],
                'chapter_povs': [{'chapter': row['id'], 'pov_type': 'third_person', 'pov_character_id': None}
                                 for row in payload['chapters']]}

    class Endpoint(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            calls.append((kind, payload))
            return super().complete(instruction, payload, schema, kind=kind)

    with Project(tmp_path / 'book', create=True) as project:
        text = 'Alice waited.'
        source = tmp_path / 'volume.epub'
        source.write_text(text, encoding='utf-8')
        volume = project.append_volume(source, [DraftChapter('One', text)])
        invalid = InvalidScan()
        project.allow_endpoint(invalid.config.base_url)
        if uncertain:
            with pytest.raises(UncertainError):
                prescan_volume(project, volume, invalid)
        else:
            assert not prescan_volume(project, volume, invalid, pause=lambda: paused)
        assert project.status(1, 'prescan', '') == ('uncertain' if uncertain else 'pending')
        assert not project.spans(1)

        if uncertain:
            with pytest.raises(UncertainError):
                prepare_book(project, Endpoint(), tts, lambda _: None, lambda: False, volume_id=volume, restart=True)
            assert calls == []
        prepare_book(project, Endpoint(), tts, lambda _: None, lambda: False,
                     volume_id=volume, restart=True, retry_uncertain=uncertain)
        assert [kind for kind, _ in calls] == ['prescan', 'script', 'script_translation', 'voice']
        assert calls[0][1]['chapters'] == [{'id': 1, 'title': 'One', 'text': text}]
        assert project.status(1, 'prescan', '') == 'done'
        assert project.status(1, 'translate', 'vi') == 'done'


def test_full_phase_retries_refresh_outputs_without_losing_audio_on_failure(tmp_path, monkeypatch):
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    calls: list[str] = []
    fail = False

    class Session:
        def __init__(self, _config):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def voices(self, _language):
            return [local_tts.Voice('vi_an', 'An', 'vi')]

        def synthesize(self, text, _voice, _language, output):
            calls.append(text)
            output.write_bytes(b'WAV')
            if fail:
                raise RuntimeError('TTS stopped')

    def encode(clips, output, *, pauses_ms):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b'MP3:' + b''.join(clip.read_bytes() for clip in clips))

    monkeypatch.setattr(workflow, 'TtsSession', Session)
    monkeypatch.setattr(backend, 'TtsSession', Session)
    monkeypatch.setattr(backend, 'encode_chapter', encode)
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('One', 'First.'), DraftChapter('Two', 'Second.')])
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        approve_phase(project, 1, engine="kokoro")
        translate_book(project, endpoint, lambda _: None, lambda: False, engine="kokoro")
        approve_phase(project, 2, engine="kokoro")
        render_book(project, tts, lambda _: None, lambda: False)
        approve_phase(project, 3, engine="kokoro")
        assert calls == ['First.', 'Second.']

        calls.clear()
        render_book(project, tts, lambda _: None, lambda: False)
        assert calls == []
        render_book(project, tts, lambda _: None, lambda: False, restart=True)
        assert calls == ['First.', 'Second.']
        assert phase_state(project, 3, engine="kokoro") == 'done'
        approve_phase(project, 3, engine="kokoro")
        saved = {c.id: project.audio_playback_path(c.id, 'vi').read_bytes() for c in project.chapters()}
        clips = {p.name: p.read_bytes() for p in (project.root / 'clips').glob('*.wav')}
        fail = True
        with pytest.raises(RuntimeError, match='TTS stopped'):
            render_book(project, tts, lambda _: None, lambda: False, restart=True)
        assert {c.id: project.audio_playback_path(c.id, 'vi').read_bytes() for c in project.chapters()} == saved
        assert {p.name: p.read_bytes() for p in (project.root / 'clips').glob('*.wav')} == clips

        before = endpoint.calls
        translate_book(project, endpoint, lambda _: None, lambda: False, restart=True, engine="kokoro")
        assert endpoint.calls == before + 4
        assert phase_state(project, 2, engine="kokoro") == 'done'
        assert phase_state(project, 3, engine="kokoro") == 'pending'
        before = endpoint.calls
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False, restart=True)
        assert endpoint.calls == before + 4
        assert phase_state(project, 1, engine="kokoro") == 'done'
        assert phase_state(project, 2, engine="kokoro") == 'pending'


def test_chapter_retry_keeps_manual_scene_evidence_and_uncertain_receipts(tmp_path, monkeypatch):
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    with _project(tmp_path, 'First. Second.') as project:
        project.allow_endpoint(endpoint.config.base_url)
        chapter = project.chapters()[0]
        with project.db:
            project.apply_analysis(chapter.id, 0, len(chapter.text), [
                AnalysisSpan(0, 7, 'narrator', ''), AnalysisSpan(7, len(chapter.text), 'narrator', ''),
            ], [], {})
            project.db.execute('INSERT OR REPLACE INTO chapter_runs VALUES (?, ?, ?, ?)',
                               (chapter.id, 'analyze', '', 'done'))
        first = project.spans(chapter.id)[0]
        project.set_translation(first.id, 'vi', 'Tự sửa')
        with project.db:
            project.db.execute('INSERT INTO scene_results VALUES (?,0,6)', (first.id,))
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False, chapter_id=chapter.id, restart=True)
        assert project.db.execute('SELECT evidence_start,evidence_end FROM scene_results WHERE span=?',
                                  (first.id,)).fetchone() == (0, 6)
        assert project.spans(chapter.id, 'vi')[0].translation == 'Tự sửa'
        approve_phase(project, 1, engine="kokoro")
        translate_book(project, endpoint, lambda _: None, lambda: False, engine="kokoro")
        approve_phase(project, 2, engine="kokoro")
        with project.db:
            project.db.execute("INSERT INTO work VALUES (?, 'address', 'vi', 0, 'old-request', 'uncertain')",
                               (chapter.id,))
        before = endpoint.calls
        with pytest.raises(UncertainError):
            translate_book(project, endpoint, lambda _: None, lambda: False,
                           chapter_id=chapter.id, restart=True, engine="kokoro")
        assert endpoint.calls == before
        assert project.db.execute("SELECT fingerprint,state FROM work WHERE kind='address'").fetchone() == (
            'old-request', 'uncertain')


def test_phase_approval_requires_voices_from_selected_engine(tmp_path, monkeypatch):
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    with _project(tmp_path, 'One sentence.') as project:
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        approve_phase(project, 1, engine=tts.engine)
        saved = project.voice_assignments('vi', tts.engine)
        assert phase_state(project, 1, engine='omnivoice') == 'pending'
        with pytest.raises(ValueError, match='Còn vai chưa có giọng'):
            approve_phase(project, 1, engine='omnivoice')
        with pytest.raises(ValueError, match='Duyệt phân vai'):
            translate_book(project, endpoint, lambda _: None, lambda: False, engine='omnivoice')
        assert phase_state(project, 1, engine=tts.engine) == 'approved'
        assert project.voice_assignments('vi', tts.engine) == saved


def test_single_chapter_prescan_uncertainty_is_anchored_to_the_whole_volume(tmp_path, monkeypatch):
    from story_audiobook.importers import load_epub
    from test_goal_ui import _build_epub

    epub = _build_epub(tmp_path / 'book.epub', ['en'], [('One', 'First.'), ('Two', 'Second.')])
    calls = []
    fail = True

    class Endpoint(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            calls.append((kind, payload))
            if kind == 'prescan' and fail:
                raise ChatError('Disconnected after send', uncertain=True)
            return super().complete(instruction, payload, schema, kind=kind)

    endpoint = Endpoint()
    tts = _tts(tmp_path, monkeypatch)
    root = tmp_path / 'series'
    with Project(root, create=True) as project:
        project.import_book(epub, load_epub(epub)[0])
        project.allow_endpoint(endpoint.config.base_url)
        with pytest.raises(UncertainError):
            prepare_book(project, endpoint, tts, lambda _: None, lambda: False, chapter_id=2)
        assert [kind for kind, _ in calls] == ['prescan']
        assert [chapter['id'] for chapter in calls[0][1]['chapters']] == [1, 2]
        assert workflow.uncertain_work(project, [project.chapters()[1]]) == {(1, 'prescan', '', 0)}
    fail = False
    with Project(root) as project:
        with pytest.raises(UncertainError):
            prepare_book(project, endpoint, tts, lambda _: None, lambda: False, chapter_id=2)
        assert [kind for kind, _ in calls] == ['prescan']
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False, chapter_id=2, retry_uncertain=True)
        assert [kind for kind, _ in calls].count('prescan') == 2
        scripts = [payload for kind, payload in calls if kind == 'script']
        assert len(scripts) == 1 and scripts[0]['chapter'] == 'Two'
        assert project.spans(1) == [] and project.status(2, 'translate', TARGET) == 'done'
        assert not workflow.uncertain_work(project, project.chapters())


@pytest.mark.parametrize('scope', [None, 1])
def test_render_merges_only_included_chapters_in_scope_and_retries_merge(tmp_path, monkeypatch, scope):
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    with Project(tmp_path / 'book', create=True) as project:
        for number in (1, 2):
            source = tmp_path / f'volume-{number}.txt'
            source.write_text(f'Source volume {number}.', encoding='utf-8')
            project.append_volume(source, [DraftChapter('First', f'First volume {number}.'),
                                           DraftChapter('Skipped', 'Skip.', False),
                                           DraftChapter('Last', f'Last volume {number}.')])
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        approve_phase(project, 1, engine='kokoro')
        translate_book(project, endpoint, lambda _: None, lambda: False, engine='kokoro')
        approve_phase(project, 2, engine='kokoro')
        selected = workflow.included_chapters(project.chapters(), scope)
        output = project.audio_path(selected[0].id, 'vi').with_name(
            'toan-bo.mp3' if scope is None else 'tap-0001.mp3')
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b'OLD')
        calls = []

        def fail_merge(chapters, destination):
            calls.append((chapters, destination))
            raise RuntimeError('Merge failed')

        monkeypatch.setattr(workflow, 'merge_chapters', fail_merge)
        with pytest.raises(RuntimeError, match='Merge failed'):
            render_book(project, tts, lambda _: None, lambda: False, volume_id=scope)
        assert calls == [([project.audio_path(c.id, 'vi') for c in selected], output)]
        assert all(project.audio_current(c.id, 'vi') for c in selected)
        assert phase_state(project, 3, scope, engine='kokoro') == 'pending'
        assert output.read_bytes() == b'OLD'
        monkeypatch.setattr(workflow, 'merge_chapters', lambda chapters, destination:
                            destination.write_bytes(b''.join(p.read_bytes() for p in chapters)))
        monkeypatch.setattr(workflow.TtsSession, 'synthesize', lambda *_: pytest.fail('Must reuse chapter audio'))
        expected = b''.join(project.audio_path(c.id, 'vi').read_bytes() for c in selected)
        render_book(project, tts, lambda _: None, lambda: False, volume_id=scope)
        assert output.read_bytes() == expected
        assert list(output.parent.glob('*.mp3')) == [output]
        assert not list((project.output_root / 'clips').glob('*.wav'))
        assert all(project.audio_current(c.id, 'vi') for c in selected)
        assert all(project.audio_playback_path(c.id, 'vi') == output for c in selected)
        assert phase_state(project, 3, scope, engine='kokoro') == 'done'
        approve_phase(project, 3, scope, engine='kokoro')
        render_book(project, tts, lambda _: None, lambda: False, volume_id=scope)
        assert phase_state(project, 3, scope, engine='kokoro') == 'approved'
        before = output.read_bytes()
        with pytest.raises(workflow.PausedError):
            render_book(project, tts, lambda _: None, lambda: True, volume_id=scope)
        assert output.read_bytes() == before


def test_single_output_reopens_then_voice_change_regenerates(tmp_path, monkeypatch):
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    root = tmp_path / 'book'
    with _project(tmp_path, 'First. Second.') as project:
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        approve_phase(project, 1, engine='kokoro')
        translate_book(project, endpoint, lambda _: None, lambda: False, engine='kokoro')
        approve_phase(project, 2, engine='kokoro')
        render_book(project, tts, lambda _: None, lambda: False)
        approve_phase(project, 3, engine='kokoro')
        output = project.audio_playback_path(1, TARGET)
        old = output.read_bytes()
    with Project(root) as project:
        assert project.audio_current(1, TARGET)
        assert phase_state(project, 3, engine='kokoro') == 'approved'
        model, voice, locked = project.voice_assignments(TARGET, 'kokoro')['narrator']
        project.set_voice(TARGET, 'narrator', model, 'vi_chi' if voice != 'vi_chi' else 'vi_an', locked)
        assert not project.audio_current(1, TARGET)
        assert output.read_bytes() == old
        calls = []

        def synthesize(_self, text, voice, _language, path):
            calls.append(text)
            path.write_bytes(voice.encode())

        monkeypatch.setattr(workflow.TtsSession, 'synthesize', synthesize)
        render_book(project, tts, lambda _: None, lambda: False)
        assert calls == ['First.', 'Second.']
        assert project.audio_current(1, TARGET)
        assert output.read_bytes() != old
        assert list(output.parent.glob('*.mp3')) == [output]
        output.unlink()
        assert not project.audio_current(1, TARGET)


@pytest.mark.parametrize('version', ['original', 'vi'])
def test_dialogue_selects_emotional_reference_without_changing_narration(tmp_path, monkeypatch, version):
    tts = _tts(tmp_path, monkeypatch)

    class Endpoint(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            if kind == 'script':
                return _script([_segment(payload['sentences'], s['id'], s['id'],
                                         'SYS_NARRATOR' if i == 0 else 'SYS_EXTRA_MALE',
                                         'narration' if i == 0 else 'dialogue')
                                for i, s in enumerate(payload['sentences'])])
            return super().complete(instruction, payload, schema, kind=kind)

    endpoint = Endpoint()
    with _project(tmp_path, 'Narration. Angry. Sad. Happy. Neutral. Unknown.') as project:
        project.allow_endpoint(endpoint.config.base_url)
        prepare_book(project, endpoint, tts, lambda _: None, lambda: False)
        tts = local_tts.TtsConfig(engine='omnivoice', python=tts.python, model=tts.model,
                                  voice_dir=tmp_path / 'voices')
        with project.db:
            for span, emotion in zip(project.spans(1), ['angry', 'angry', 'sad', 'happy', 'neutral', 'confused']):
                project.db.execute('UPDATE spans SET emotion=? WHERE id=?', (emotion, span.id))
        identity = local_tts.model_identity(tts)
        monkeypatch.setattr(project, 'voice_assignments', lambda *_: {
            'narrator': (identity, 'base', True), 'extra_male': (identity, 'base', True)})
        entries = [local_tts.Voice('base', 'Base', 'vi')] + [
            local_tts.Voice(e, e, 'vi', base_voice_id='base', emotion=e)
            for e in ('neutral', 'angry', 'sad', 'happy')]
        mapping = Runner.emotion_voices(entries)
        calls = []

        class Session:
            def __init__(self, _config=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def voices(self, _language):
                return entries

            def synthesize_batch(self, clips):
                for value, voice, language, output in clips:
                    calls.append((value, voice))
                    output.write_bytes(f'{voice}:{value}'.encode())

        messages = []
        runner = Runner(project)
        voices = {v.id for v in entries}
        monkeypatch.setattr(backend, 'TtsSession', Session)
        runner.run('audio', version, 1, tts=tts, language='vi', progress=messages.append)
        expected = [('Narration.', 'base'), ('Angry.', 'angry'), ('Sad.', 'sad'),
                    ('Happy.', 'happy'), ('Neutral.', 'neutral'), ('Unknown.', 'neutral')]
        if version == 'original':
            expected = [(text + (' ' if i < len(expected) - 1 else ''), voice)
                        for i, (text, voice) in enumerate(expected)]
        assert sorted(calls) == sorted(expected)
        assert project.audio_path(1, version).read_bytes() == b'MP3:' + b''.join(
            f'{voice}:{text}'.encode() for text, voice in expected)
        assert any('confused' in message for message in messages)
        assert any('Cảm xúc: đang tự chọn mẫu' in message for message in messages)
        assert any('4 đoạn khớp mẫu, 1 đoạn dùng neutral, 0 đoạn dùng giọng gốc' in message
                   for message in messages)
        assert any('confused' in message and 'dùng mẫu neutral.' in message for message in messages)
        calls.clear()
        assert runner.audio_chapter(project.chapters()[0], version, Session(), identity, 'vi', voices,
                                     lambda: False, emotion_voices=mapping)
        assert calls == []
        mapping[('base', 'angry')] = 'angry-new'
        assert runner.audio_chapter(project.chapters()[0], version, Session(), identity, 'vi', voices | {'angry-new'},
                                     lambda: False, emotion_voices=mapping)
        assert sorted(calls) == sorted([(text, 'angry-new' if voice == 'angry' else voice) for text, voice in expected])
        calls.clear()
        messages.clear()
        # Removing emotion mappings returns dialogue to the original assigned sample, never another speaker.
        assert runner.audio_chapter(project.chapters()[0], version, Session(), identity, 'vi', voices,
                                     lambda: False, progress=messages.append, emotion_voices={})
        assert {voice for _, voice in calls} == {'base'}
        assert any('0 đoạn khớp mẫu, 0 đoạn dùng neutral, 5 đoạn dùng giọng gốc' in message
                   for message in messages)
        calls.clear()
        assert not runner.audio_chapter(project.chapters()[0], version, Session(), identity, 'vi', voices,
                                         lambda: True, emotion_voices=mapping)
        assert calls == []


def test_voice_proposal_excludes_emotion_samples_from_default_assignment(tmp_path):
    from story_audiobook.voice_selection import propose_voices

    with _project(tmp_path, 'Hello.') as project:
        catalog = [local_tts.Voice('base', 'Base', 'vi'),
                   local_tts.Voice('angry', 'Base angry', 'vi', base_voice_id='base', emotion='angry')]
        propose_voices(project, 'vi', 'omnivoice:model', catalog, {'narrator': 'Narrator'}, chat=None)
        assert project.voice_assignments('vi', 'omnivoice') == {'narrator': ('omnivoice:model', 'base', False)}


def test_translate_book_failure_or_pause_keeps_phase_one_approved(tmp_path, monkeypatch):
    with _project(tmp_path, BOOK) as project:
        chapter = project.chapters()[0]
        project.apply_analysis(
            chapter.id, 0, len(BOOK), [AnalysisSpan(0, len(BOOK), 'narrator', '')], [], {},
        )
        with project.db:
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?, 'analyze', '', 'done')", (chapter.id,))
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?, 'phase', '1', 'done')", (chapter.id,))
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?, 'translate', 'vi', 'pending')", (chapter.id,))
        project.set_voice(TARGET, 'narrator', 'vieneu:m', 'vi_an', True)
        approve_phase(project, 1, engine='vieneu')
        assert phase_state(project, 1, engine='vieneu') == 'approved'

        def fail_prepare(*_args, **_kwargs):
            raise ChatError('Simulated failure')

        monkeypatch.setattr(backend, 'prepare_chapter', fail_prepare)
        endpoint = _Endpoint()
        project.allow_endpoint(endpoint.config.base_url)
        with pytest.raises(ChatError):
            translate_book(project, endpoint, lambda _: None, lambda: False, engine='vieneu')

        assert project.status(chapter.id, 'analyze', '') == 'done'
        assert project.status(chapter.id, 'translate', TARGET) == 'failed'
        assert phase_state(project, 1, engine='vieneu') == 'approved'

        monkeypatch.setattr(backend, 'prepare_chapter', lambda *_args, **_kwargs: False)
        with pytest.raises(PausedError):
            translate_book(project, endpoint, lambda _: None, lambda: False, engine='vieneu')

        assert project.status(chapter.id, 'analyze', '') == 'done'
        assert project.status(chapter.id, 'translate', TARGET) == 'pending'
        assert phase_state(project, 1, engine='vieneu') == 'approved'


def test_restart_validates_consent_and_tts_before_wiping_state(tmp_path):
    with _project(tmp_path, BOOK) as project:
        chapter = project.chapters()[0]
        project.apply_analysis(
            chapter.id, 0, len(BOOK), [AnalysisSpan(0, len(BOOK), 'narrator', '')], [], {},
        )
        span = project.spans(chapter.id)[0]
        with project.db:
            project.db.execute("INSERT INTO translations(span,language,generated,stale) VALUES (?,?,?,0)", (span.id, TARGET, 'Bản dịch cũ'))
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?, 'analyze', '', 'done')", (chapter.id,))
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?, 'phase', '1', 'done')", (chapter.id,))
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?, 'translate', 'vi', 'done')", (chapter.id,))
        project.set_voice(TARGET, 'narrator', 'vieneu:m', 'vi_an', True)
        approve_phase(project, 1, engine='vieneu')

        unconsented = _Endpoint()
        hf_cache = tmp_path / 'hf-cache'
        hf_cache.mkdir()
        empty_model = tmp_path / 'empty-model'
        empty_model.mkdir()
        bad_tts = local_tts.TtsConfig('vieneu', Path(sys.executable), empty_model, hf_cache=hf_cache)
        with pytest.raises(ValueError):
            prepare_book(project, unconsented, bad_tts, lambda _: None, lambda: False, restart=True)
        assert len(project.spans(chapter.id)) == 1
        assert project.status(chapter.id, 'analyze', '') == 'done'

        good_model = tmp_path / 'model'
        good_model.mkdir()
        (good_model / 'weights.bin').write_bytes(b'ok')
        good_tts = local_tts.TtsConfig('vieneu', Path(sys.executable), good_model, hf_cache=hf_cache)
        with pytest.raises(ValueError, match='quyền'):
            prepare_book(project, unconsented, good_tts, lambda _: None, lambda: False, restart=True)
        assert len(project.spans(chapter.id)) == 1
        assert project.status(chapter.id, 'analyze', '') == 'done'

        with pytest.raises(ValueError, match='quyền'):
            translate_book(project, unconsented, lambda _: None, lambda: False, engine='vieneu', restart=True)
        assert project.spans(chapter.id, TARGET)[0].stale is False
        assert project.status(chapter.id, 'translate', TARGET) == 'done'


def test_review_count_and_identity_context_queries_match_scope(tmp_path):
    from story_audiobook.identity_review import _character_context_lines

    with _project(tmp_path, 'Line one.\nLine two.\nLine three.') as project:
        chapter = project.chapters()[0]
        project.apply_analysis(
            chapter.id,
            0,
            len(chapter.text),
            [
                AnalysisSpan(0, 9, 'character', 'Alice'),
                AnalysisSpan(9, 19, 'review', ''),
                AnalysisSpan(19, len(chapter.text), 'narrator', ''),
            ],
            [],
            {},
        )
        alice_id = project.characters()[0][0]
        with project.db:
            project.db.execute("INSERT INTO script_warnings VALUES (?, 19, 25, 'warn', 'Check')", (chapter.id,))
        assert review_count(project) == 2
        assert review_count(project, volume_id=1) == 2
        assert review_count(project, volume_id=99) == 0

        total, lines = _character_context_lines(project, alice_id, limit=1)
        assert total == 1
        assert len(lines) == 1 and 'Line one.' in lines[0]
