from __future__ import annotations

import sys
from pathlib import Path

import pytest

from story_audiobook import backend, local_tts, workflow
from story_audiobook.backend import Runner, UncertainError
from story_audiobook.chat_client import ChatConfig, ChatSchemaError
from story_audiobook.importers import DraftChapter
from story_audiobook.store import AnalysisSpan, Project
from story_audiobook.workflow import (
    EXPORT_NAME, PausedError, approve_phase, invalidate_phases, phase_state,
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
        if kind == 'reconcile':
            return {'mappings': []}
        assert kind == 'script'
        sentences = payload['sentences']
        return _script([_segment(sentences, s['id'], s['id']) for s in sentences])


def _segment(sentences, first, last, speaker='SYS_NARRATOR', kind='narration'):
    return {'first': first, 'last': last, 'type': kind, 'speaker_id': speaker, 'emotion': 'neutral',
            'text_vi': ''.join(s['text'] for s in sentences if first <= s['id'] <= last),
            'pov_type': 'third_person', 'pov_character_id': None,
            'addressee_kind': 'unknown', 'addressee_id': None}


def _script(segments):
    return {'pov_type': 'third_person', 'pov_character_id': None, 'segments': segments,
            'temp_entities': [], 'facts': [], 'aliases': [], 'pauses': []}


class _ReviewEndpoint(_Endpoint):
    def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
        if kind != 'script':
            return super().complete(instruction, payload, schema, kind=kind)
        self.calls += 1
        sentences = payload['sentences']
        split = next(s['id'] for s in sentences if 'B đáp' in s['text'])
        return _script([_segment(sentences, 1, split - 1, 'char_missing', 'dialogue'),
                        _segment(sentences, split, len(sentences))])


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


def test_manual_address_review_blocks_initial_combined_request(tmp_path, monkeypatch):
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

        monkeypatch.setattr(Runner, '_audio_chapter', fake_audio)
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
            if kind == 'voice':
                asked.append(list(payload['roles'].values()))
                return {'assignments': [{'role': role, 'voice': {'Mai': 'vi_an', 'Linh': 'vi_chi'}.get(name, 'vi_binh')}
                                        for role, name in payload['roles'].items()]}
            if kind == 'script':
                registry = {r['canonical_name']: r['id'] for r in payload['registry']}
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
        from story_audiobook.registry import register_character
        register_character(project, 'Mai', gender='female')
        register_character(project, 'Linh', gender='female')
        project.set_setting('goal_mode', '1')
        run(project)
        saved = project.voice_assignments('vi', "kokoro")
        first = project.audio_path(1, 'vi')
        stamp = first.stat().st_mtime_ns
        export = (root / EXPORT_NAME).read_bytes()
    with Project(root) as project:
        project.append_volume(books[1], load_epub(books[1])[0])
        run(project)
        assert asked[-1] == ['Linh']
        assert saved.items() <= project.voice_assignments('vi', "kokoro").items()
        assert first.stat().st_mtime_ns == stamp and project.audio_current(1, 'vi')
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
        saved = {c.id: project.audio_path(c.id, 'vi').read_bytes() for c in project.chapters()}
        clips = {p.name: p.read_bytes() for p in (project.root / 'clips').glob('*.wav')}
        fail = True
        with pytest.raises(RuntimeError, match='TTS stopped'):
            render_book(project, tts, lambda _: None, lambda: False, restart=True)
        assert {c.id: project.audio_path(c.id, 'vi').read_bytes() for c in project.chapters()} == saved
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
