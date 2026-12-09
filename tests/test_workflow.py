from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from story_audiobook.chat.chat_client import ChatConfig, ChatError, ChatSchemaError
from story_audiobook.pipeline import backend, workflow
from story_audiobook.pipeline.backend import Runner, UncertainError
from story_audiobook.pipeline.script_pipeline import (
    DialogueNarratorSpeakerError,
    repair_chapter_speakers,
    validate_chapter,
)
from story_audiobook.pipeline.workflow import (
    EXPORT_NAME,
    PHASE_IDS,
    PHASE_LABELS,
    PausedError,
    analyze_book,
    assign_book_voices,
    merge_export,
    review_count,
    synthesize_chapters,
    translate_book,
    voice_roles,
)
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import internal_id, register_character, resolve_id, voice_role
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech import local_tts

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
        self.kinds: list[str] = []

    def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
        self.calls += 1
        self.kinds.append(kind)
        if kind == 'voice':
            return {
                'assignments': [
                    {'role': role, 'voice': voice}
                    for role, voice in zip(payload['roles'], payload['voices'], strict=False)
                ]
            }
        if kind == 'prescan':
            return {
                'new_or_updated_characters': [],
                'chapter_povs': [
                    {'chapter': chapter['id'], 'pov_type': 'third_person', 'pov_character_id': None}
                    for chapter in payload['chapters']
                ],
            }
        if kind == 'reconcile':
            return {'mappings': []}
        if kind == 'script_translation':
            assert all('text_vi' not in row for row in payload['segments'])
            return {
                'translations': [
                    {
                        'id': row['id'],
                        'text_vi': ''.join(
                            sentence['text']
                            for sentence in payload['sentences']
                            if row['first'] <= sentence['id'] <= row['last']
                        ),
                    }
                    for row in payload['segments']
                ]
            }
        assert kind == 'script'
        sentences = payload['sentences']
        return _script([_segment(sentences, s['id'], s['id']) for s in sentences])


def _segment(sentences, first, last, speaker='SYS_NARRATOR', kind='narration'):
    return {
        'first': first,
        'last': last,
        'type': kind,
        'speaker_id': speaker,
        'emotion': 'neutral',
        'pov_type': 'third_person',
        'pov_character_id': None,
        'addressee_kind': 'unknown',
        'addressee_id': None,
    }


def _script(segments):
    return {
        'pov_type': 'third_person',
        'pov_character_id': None,
        'segments': segments,
        'temp_entities': [],
        'facts': [],
        'aliases': [],
        'pauses': [],
    }


class _ReviewEndpoint(_Endpoint):
    def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
        if kind == 'reconcile':
            self.calls += 1
            self.kinds.append(kind)
            return {
                'mappings': [
                    {
                        'temp_id': 'TEMP_A',
                        'action': 'fallback',
                        'speaker_id': 'm',
                        'canonical_name': None,
                        'gender': 'unknown',
                        'aliases': [],
                        'evidence': [],
                    }
                ]
            }
        if kind != 'script':
            return super().complete(instruction, payload, schema, kind=kind)
        self.calls += 1
        self.kinds.append(kind)
        sentences = payload['sentences']
        split = next(s['id'] for s in sentences if 'B đáp' in s['text'])
        return {
            **_script(
                [
                    _segment(sentences, 1, split - 1, 'TEMP_A', 'dialogue'),
                    _segment(sentences, split, len(sentences)),
                ]
            ),
            'temp_entities': [
                {
                    'temp_id': 'TEMP_A',
                    'description': 'A',
                    'sample_context': sentences[0]['text'],
                    'gender': 'unknown',
                    'canonical_name': '',
                }
            ],
        }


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
    monkeypatch.setattr(
        workflow,
        'merge_chapters',
        lambda chapters, output: output.write_bytes(b''.join(path.read_bytes() for path in chapters)),
    )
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


def test_phase_constants_match_five_phase_spec() -> None:
    assert PHASE_IDS == ('analyze', 'translate', 'assign_voices', 'synthesize_audio', 'merge_export')
    assert [PHASE_LABELS[pid] for pid in PHASE_IDS] == [
        '1. Phân tích',
        '2. Dịch',
        '3. Gán giọng',
        '4. Tạo audio',
        '5. Ghép audio',
    ]


@pytest.mark.parametrize(
    'text,expected',
    [
        ('★”', []),
        ('…?!\n\n***', []),
        ('Xin chào. ★”', ['Xin chào. ']),
        ('★\n\nXin chào.\n\n***\n\nTạm biệt!', ['Xin chào.\n\n', 'Tạm biệt!']),
        ('“Xin chào ★”', ['“Xin chào ★”']),
        ('123. 中文。こんにちは。', ['123. ', '中文。', 'こんにちは。']),
        ('a' * 280 + '★”', ['a' * 280]),
    ],
)
def test_speech_parts_only_synthesize_fragments_with_words_or_numbers(text, expected):
    from story_audiobook.speech.reading import reading_breaks

    parts = list(backend._speech_parts(text, reading_breaks(text)))
    assert [part for _, _, part in parts] == expected
    assert all(text[lo:end] == part.rstrip() for lo, end, part in parts)


def test_five_phases_are_strictly_isolated_and_preserve_span_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    with _project(tmp_path) as project:
        project.allow_endpoint(endpoint.config.base_url)

        # Phase 1: Analyze only -> 0 translation, 0 voice, 0 TTS
        monkeypatch.setattr(workflow, 'TtsSession', lambda _cfg: pytest.fail('Phase 1 must not open TTS'))
        analyze_book(project, endpoint, lambda _: None, lambda: False)
        assert endpoint.kinds == ['script']
        chapter = project.chapters()[0]
        assert project.status(chapter.id, 'analyze', '') == 'done'
        assert project.status(chapter.id, 'translate', 'vi') != 'done'
        spans_after_p1 = [(s.id, s.start, s.end) for s in project.spans(chapter.id, 'vi')]
        assert spans_after_p1
        assert all(s.translation is None for s in project.spans(chapter.id, 'vi'))

        # Phase 2: Translate only -> preserves span_id and bounds; 0 script/voice calls
        endpoint.kinds.clear()
        translate_book(project, endpoint, lambda _: None, lambda: False)
        assert endpoint.kinds == ['script_translation']
        spans_after_p2 = project.spans(chapter.id, 'vi')
        assert [(s.id, s.start, s.end) for s in spans_after_p2] == spans_after_p1
        assert all(s.translation and not s.stale for s in spans_after_p2)

        # Phase 3 (local strategy): 0 AI calls
        tts = _tts(tmp_path, monkeypatch)
        endpoint.kinds.clear()
        catalog = assign_book_voices(
            project, tts, lambda _: None, lambda: False, chat=endpoint, voice_strategy='local'
        )
        assert [v.id for v in catalog] == [v['id'] for v in _VI_VOICES]
        assert endpoint.kinds == []
        assigned = project.voice_assignments('vi', 'kokoro')
        assert assigned['narrator'][1] in {v['id'] for v in _VI_VOICES}

        # Phase 4: Synthesize Audio -> 0 AI calls, keeps per-chapter MP3
        endpoint.kinds.clear()
        completed = synthesize_chapters(project, tts, lambda _: None, lambda: False)
        assert completed == [chapter.id]
        assert endpoint.kinds == []
        assert project.audio_path(chapter.id, 'vi').is_file()
        assert project.audio_current(chapter.id, 'vi')

        # Phase 5: Merge & Export -> 0 AI calls, 0 TTS calls, keeps per-chapter MP3
        monkeypatch.setattr(workflow, 'TtsSession', lambda _cfg: pytest.fail('Phase 5 must not open TTS'))
        out = merge_export(project, lambda _: None, lambda: False)
        assert out.is_file()
        assert project.audio_path(chapter.id, 'vi').is_file()
        assert (project.output_root / EXPORT_NAME).is_file()
        assert endpoint.kinds == []


def test_synthesize_skips_symbol_only_clips_preserves_text_order_and_reuses_cache(tmp_path, monkeypatch):
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    text = 'Xin chào. ★”\n\n***\n\nTạm biệt!'
    calls: list[str] = []

    def synthesize(_self, value, _voice, _language, output):
        assert any(char.isalnum() for char in value)
        calls.append(value)
        output.write_bytes(value.encode('utf-8'))

    monkeypatch.setattr(workflow.TtsSession, 'synthesize', synthesize)
    with _project(tmp_path, text) as project:
        project.allow_endpoint(endpoint.config.base_url)
        analyze_book(project, endpoint, lambda _: None, lambda: False)
        translate_book(project, endpoint, lambda _: None, lambda: False)
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local')
        saved = project.spans(1, 'vi')
        synthesize_chapters(project, tts, lambda _: None, lambda: False)
        assert [value.strip() for value in calls] == ['Xin chào.', 'Tạm biệt!']
        assert project.audio_path(1, 'vi').read_bytes() == b'MP3:' + ''.join(calls).encode('utf-8')
        assert list((project.output_root / 'clips').iterdir()) == []
        assert project.spans(1, 'vi') == saved
        assert project.chapters()[0].text == text
        calls.clear()
        synthesize_chapters(project, tts, lambda _: None, lambda: False)
        assert calls == []
        merged = merge_export(project, lambda _: None, lambda: False)
        assert merged.read_bytes() == project.audio_path(1, 'vi').read_bytes()
        assert project.audio_path(1, 'vi').is_file()


def test_synthesize_logs_exact_failed_clip_without_text_or_damaged_output(tmp_path, monkeypatch):
    from story_audiobook.chat.diagnostics import record_failure

    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()

    def fail(_self, value, _voice, _language, output):
        output.write_bytes(b'partial')
        error = ValueError('Private exception text')
        error._tts_diagnostics = {
            'problem': 'nonfinite',
            'shape': [2],
            'samples': 2,
            'nan_samples': 1,
            'inf_samples': 1,
            'sample_rate': 24000,
            'private': value,
        }
        raise error

    monkeypatch.setattr(workflow.TtsSession, 'synthesize', fail)
    with _project(tmp_path, 'Private source sentence.') as project:
        project.allow_endpoint(endpoint.config.base_url)
        analyze_book(project, endpoint, lambda _: None, lambda: False)
        translate_book(project, endpoint, lambda _: None, lambda: False)
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local')
        with pytest.raises(ValueError) as failure:
            synthesize_chapters(project, tts, lambda _: None, lambda: False)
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
    from types import SimpleNamespace
    from story_audiobook.speech.audio import clip_key

    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    text = 'One. Two. Three. Four. Five. Six. Seven. Eight. Nine. Ten. Eleven. Twelve. One.'
    with _project(tmp_path, text) as project:
        project.allow_endpoint(endpoint.config.base_url)
        analyze_book(project, endpoint, lambda _: None, lambda: False)
        translate_book(project, endpoint, lambda _: None, lambda: False)
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local')
        assignments = project.voice_assignments('vi', 'kokoro')
        identity = 'omnivoice:batch'
        monkeypatch.setattr(
            project,
            'voice_assignments',
            lambda *_: {role: (identity, 'voice', False) for role in assignments},
        )
        cache = project.output_root / 'clips'
        cache.mkdir(exist_ok=True)
        cached = cache / (clip_key('Two.', identity, 'voice', 'vi') + '.wav')
        cached.write_bytes(b'OLD')
        calls: list[list[str]] = []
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
        done = runner.audio_chapter(
            project.chapters()[0], 'vi', Session(), identity, 'vi', {'voice'}, lambda: stopped, force=mode == 'force'
        )
        assert calls[0] == expected_jobs[:8]
        if mode == 'pause':
            assert not done and len(calls) == 1
            assert not project.audio_path(1, 'vi').is_file()
            stopped = False
            assert runner.audio_chapter(project.chapters()[0], 'vi', Session(), identity, 'vi', {'voice'}, lambda: False)
            assert calls[1:] == [expected_jobs[8:]]
            assert (
                project.audio_path(1, 'vi').read_bytes()
                == b'MP3:' + text.replace(' ', '').replace('Two.', 'OLD').encode()
            )
            return
        assert done
        assert calls[1:] == [expected_jobs[8:]]
        expected = (
            text.replace(' ', '').encode()
            if mode == 'force'
            else text.replace(' ', '').replace('Two.', 'OLD').encode()
        )
        assert project.audio_path(1, 'vi').read_bytes() == b'MP3:' + expected
        calls.clear()
        assert runner.audio_chapter(project.chapters()[0], 'vi', Session(), identity, 'vi', {'voice'}, lambda: False)
        assert calls == []


def test_analyze_and_translate_are_resumable_without_recalling_model(tmp_path: Path) -> None:
    endpoint = _Endpoint()
    with _project(tmp_path) as project:
        project.allow_endpoint(endpoint.config.base_url)
        analyze_book(project, endpoint, lambda _: None, lambda: False)
        calls = endpoint.calls
        analyze_book(project, None, lambda _: None, lambda: False)
        assert endpoint.calls == calls
        translate_book(project, endpoint, lambda _: None, lambda: False)
        t_calls = endpoint.calls
        translate_book(project, None, lambda _: None, lambda: False)
        assert endpoint.calls == t_calls


def test_analyze_marks_unidentified_dialogue_for_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _ReviewEndpoint()
    with _project(tmp_path, 'A nói: «Chào». B đáp: «Ừ».') as project:
        project.allow_endpoint(endpoint.config.base_url)
        analyze_book(project, endpoint, lambda _: None, lambda: False)
        roles = voice_roles(project)
        assert {'narrator', 'extra_male'} <= set(roles)
        assert review_count(project) == 1
        assert project.spans(project.chapters()[0].id)[0].speaker_id == 'SYS_EXTRA_MALE'
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local')
        assert 'extra_male' in project.voice_assignments('vi', 'kokoro')


def test_analyze_raises_on_pause_before_any_model_call(tmp_path: Path) -> None:
    endpoint = _Endpoint()
    with _project(tmp_path) as project:
        project.allow_endpoint(endpoint.config.base_url)
        with pytest.raises(PausedError):
            analyze_book(project, endpoint, lambda _: None, lambda: True)
        assert endpoint.calls == 0


def test_merge_export_keeps_manual_translation_txt_edits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    with _project(tmp_path) as project:
        project.allow_endpoint(endpoint.config.base_url)
        analyze_book(project, endpoint, lambda _: None, lambda: False)
        translate_book(project, endpoint, lambda _: None, lambda: False)
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local')
        synthesize_chapters(project, tts, lambda _: None, lambda: False)
        manual = project.output_root / EXPORT_NAME
        manual.write_text('bản dịch tự sửa', encoding='utf-8')
        messages: list[str] = []
        merge_export(project, messages.append, lambda: False)
        assert manual.read_text(encoding='utf-8') == 'bản dịch tự sửa'
        assert any('sửa tay' in message for message in messages)


def test_propose_voices_retries_schema_mismatch_up_to_four_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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
        assert project.voice_assignments('vi', 'kokoro')['narrator'][1] == 'vi_an'

    exhaust = VoiceRetryEndpoint(failures=10)
    with _project(tmp_path / 'fail', analyzed=True) as project:
        project.allow_endpoint(exhaust.config.base_url)
        with pytest.raises(ChatSchemaError):
            Runner(project).propose_voices('vi', tts, 'vi-VN', chat=exhaust)
        assert exhaust.calls == 4


def test_repair_chapter_speakers_preserves_span_ids_and_fresh_translations_locally_and_via_ai(
    tmp_path: Path,
) -> None:
    text = 'Alice bước vào.\n“Đừng đi!”\n“Tôi ở đây.”'
    with _project(tmp_path / 'local', text) as project:
        with project.db:
            alice = register_character(project, 'Alice', gender='female')
            bob = register_character(project, 'Bob', gender='male')
            project.apply_analysis(
                1,
                0,
                len(text),
                [
                    AnalysisSpan(0, len('Alice bước vào.\n'), 'narrator', 'SYS_NARRATOR'),
                    AnalysisSpan(
                        len('Alice bước vào.\n'),
                        len('Alice bước vào.\n“Đừng đi!”\n'),
                        'narrator',
                        'SYS_NARRATOR',
                    ),
                    AnalysisSpan(
                        len('Alice bước vào.\n“Đừng đi!”\n'),
                        len(text),
                        'character',
                        bob,
                    ),
                ],
                [],
                {},
            )
            spans_before = project.spans(1, 'vi')
            project.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?", (spans_before[0].id,))
            project.db.execute("UPDATE spans SET segment_type='dialogue', speaker_id='SYS_NARRATOR' WHERE id=?", (spans_before[1].id,))
            project.db.execute("UPDATE spans SET segment_type='dialogue', speaker_id=? WHERE id=?", (bob, spans_before[2].id))
            project.save_generated(
                1,
                'vi',
                {
                    spans_before[0].id: 'Alice bước vào.',
                    spans_before[1].id: '“Đừng đi!” (bản dịch trả phí)',
                    spans_before[2].id: '“Tôi ở đây.”',
                },
            )
            project.db.execute("INSERT INTO audio VALUES (1,'vi','fp',1)")
            # Seed a clean metadata receipt showing segment 2 speaker was Alice -> local zero-cost recovery.
            receipt = {
                'segments': [
                    {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'SYS_NARRATOR'},
                    {'first': 2, 'last': 2, 'type': 'dialogue', 'speaker_id': alice},
                    {'first': 3, 'last': 3, 'type': 'dialogue', 'speaker_id': bob},
                ]
            }
            project.db.execute(
                "INSERT INTO script_chunks VALUES (1,'vi',-2,?,'fp','done',?)",
                (len(text), json.dumps(receipt, ensure_ascii=False)),
            )

        chapter = project.chapters()[0]
        before_ids = [(s.id, s.start, s.end) for s in spans_before]
        result = repair_chapter_speakers(project, chapter, chat=None)
        assert result['repaired'] == 1 and result['used_ai'] is False
        spans_after = project.spans(1, 'vi')
        assert [(s.id, s.start, s.end) for s in spans_after] == before_ids
        assert spans_after[1].speaker_id == alice
        assert spans_after[1].translation == '“Đừng đi!” (bản dịch trả phí)'
        assert spans_after[1].stale is False
        assert not project.audio_current(1, 'vi')

    # Now verify AI speaker repair when no local receipt exists (still preserves span_id, bounds & fresh translation!)
    with _project(tmp_path / 'ai', text) as project:
        with project.db:
            alice = register_character(project, 'Alice', gender='female')
            project.apply_analysis(
                1,
                0,
                len(text),
                [
                    AnalysisSpan(0, len('Alice bước vào.\n'), 'narrator', 'SYS_NARRATOR'),
                    AnalysisSpan(
                        len('Alice bước vào.\n'),
                        len('Alice bước vào.\n“Đừng đi!”\n'),
                        'narrator',
                        'SYS_NARRATOR',
                    ),
                    AnalysisSpan(
                        len('Alice bước vào.\n“Đừng đi!”\n'),
                        len(text),
                        'character',
                        alice,
                    ),
                ],
                [],
                {},
            )
            spans_before = project.spans(1, 'vi')
            project.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?", (spans_before[0].id,))
            project.db.execute("UPDATE spans SET segment_type='dialogue', speaker_id='SYS_NARRATOR' WHERE id=?", (spans_before[1].id,))
            project.db.execute("UPDATE spans SET segment_type='dialogue', speaker_id=? WHERE id=?", (alice, spans_before[2].id))
            project.save_generated(
                1,
                'vi',
                {
                    spans_before[0].id: 'Alice bước vào.',
                    spans_before[1].id: '“Đừng đi!” (trả phí AI)',
                    spans_before[2].id: '“Tôi ở đây.”',
                },
            )
            project.db.execute("INSERT INTO audio VALUES (1,'vi','fp',1)")

        class RepairEndpoint(_Endpoint):
            def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
                assert kind == 'speaker_repair'
                self.calls += 1
                self.kinds.append(kind)
                assert 'SYS_NARRATOR' not in payload['system_roles']
                return {'repairs': [{'span_id': spans_before[1].id, 'speaker_id': alice}]}

        ep = RepairEndpoint()
        project.allow_endpoint(ep.config.base_url)
        chapter = project.chapters()[0]
        # Without repair_speakers=True, analyze_book blocks cleanly.
        with pytest.raises(DialogueNarratorSpeakerError):
            analyze_book(project, ep, lambda _: None, lambda: False)
        assert ep.calls == 0

        # With repair_speakers=True, repairs only the dialogue speaker, preserves translation & span_id!
        analyze_book(project, ep, lambda _: None, lambda: False, repair_speakers=True)
        assert ep.kinds == ['speaker_repair']
        spans_after = project.spans(1, 'vi')
        assert [(s.id, s.start, s.end) for s in spans_after] == [(s.id, s.start, s.end) for s in spans_before]
        assert spans_after[1].speaker_id == alice
        assert spans_after[1].translation == '“Đừng đi!” (trả phí AI)'
        assert spans_after[1].stale is False
        assert not project.audio_current(1, 'vi')
        validate_chapter(project, 1, 'vi')


def test_single_chapter_prescan_uncertainty_is_anchored_to_the_whole_volume(tmp_path: Path) -> None:
    from story_audiobook.projects.importers import load_epub
    from test_quick_project import build_epub

    epub = build_epub(tmp_path / 'book.epub', ['en'], [('One', 'First.'), ('Two', 'Second.')])
    calls: list[tuple[str, dict]] = []
    fail = True

    class Endpoint(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            calls.append((kind, payload))
            if kind == 'prescan' and fail:
                raise ChatError('Disconnected after send', uncertain=True)
            return super().complete(instruction, payload, schema, kind=kind)

    endpoint = Endpoint()
    root = tmp_path / 'series'
    with Project(root, create=True) as project:
        project.import_book(epub, load_epub(epub)[0])
        project.allow_endpoint(endpoint.config.base_url)
        with pytest.raises(UncertainError):
            analyze_book(project, endpoint, lambda _: None, lambda: False, chapter_id=2)
        assert [kind for kind, _ in calls] == ['prescan']
        assert [chapter['id'] for chapter in calls[0][1]['chapters']] == [1, 2]
        assert workflow.uncertain_work(project, [project.chapters()[1]]) == {(1, 'prescan', '', 0)}
    fail = False
    with Project(root) as project:
        with pytest.raises(UncertainError):
            analyze_book(project, endpoint, lambda _: None, lambda: False, chapter_id=2)
        assert [kind for kind, _ in calls] == ['prescan']
        analyze_book(project, endpoint, lambda _: None, lambda: False, chapter_id=2, retry_uncertain=True)
        assert [kind for kind, _ in calls].count('prescan') == 2
        scripts = [payload for kind, payload in calls if kind == 'script']
        assert len(scripts) == 1 and scripts[0]['chapter'] == 'Two'
        assert project.spans(1) == [] and project.status(2, 'analyze', '') == 'done'
        assert not workflow.uncertain_work(project, project.chapters())


@pytest.mark.parametrize('scope', [None, 1])
def test_merge_export_merges_only_included_chapters_in_scope_and_keeps_chapter_files(tmp_path, monkeypatch, scope):
    tts = _tts(tmp_path, monkeypatch)
    endpoint = _Endpoint()
    with Project(tmp_path / 'book', create=True) as project:
        for number in (1, 2):
            source = tmp_path / f'volume-{number}.txt'
            source.write_text(f'Source volume {number}.', encoding='utf-8')
            project.append_volume(
                source,
                [
                    DraftChapter('First', f'First volume {number}.'),
                    DraftChapter('Skipped', 'Skip.', False),
                    DraftChapter('Last', f'Last volume {number}.'),
                ],
            )
        project.allow_endpoint(endpoint.config.base_url)
        analyze_book(project, endpoint, lambda _: None, lambda: False)
        translate_book(project, endpoint, lambda _: None, lambda: False)
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, volume_id=scope)

        selected = workflow.included_chapters(project.chapters(), scope)
        output = project.audio_path(selected[0].id, 'vi').with_name('toan-bo.mp3' if scope is None else 'tap-0001.mp3')
        calls: list[tuple[list[Path], Path]] = []

        def fail_merge(chapters, destination):
            calls.append((chapters, destination))
            raise RuntimeError('Merge failed')

        monkeypatch.setattr(workflow, 'merge_chapters', fail_merge)
        with pytest.raises(RuntimeError, match='Merge failed'):
            merge_export(project, lambda _: None, lambda: False, volume_id=scope)
        assert calls == [([project.audio_path(c.id, 'vi') for c in selected], output)]
        assert all(project.audio_current(c.id, 'vi') for c in selected)

        monkeypatch.setattr(
            workflow,
            'merge_chapters',
            lambda chapters, destination: destination.write_bytes(b''.join(p.read_bytes() for p in chapters)),
        )
        expected = b''.join(project.audio_path(c.id, 'vi').read_bytes() for c in selected)
        out = merge_export(project, lambda _: None, lambda: False, volume_id=scope)
        assert out == output
        assert output.read_bytes() == expected
        # Phase 5 MUST keep per-chapter MP3 files!
        assert all(project.audio_path(c.id, 'vi').is_file() for c in selected)
        assert all(project.audio_current(c.id, 'vi') for c in selected)


@pytest.mark.parametrize('version', ['original', 'vi'])
def test_dialogue_selects_emotional_reference_without_changing_narration(tmp_path, monkeypatch, version):
    tts = _tts(tmp_path, monkeypatch)

    class Endpoint(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            if kind == 'script':
                return _script(
                    [
                        _segment(
                            payload['sentences'],
                            s['id'],
                            s['id'],
                            'SYS_NARRATOR' if i == 0 else 'SYS_EXTRA_MALE',
                            'narration' if i == 0 else 'dialogue',
                        )
                        for i, s in enumerate(payload['sentences'])
                    ]
                )
            return super().complete(instruction, payload, schema, kind=kind)

    endpoint = Endpoint()
    with _project(tmp_path, 'Narration. Angry. Sad. Happy. Neutral. Unknown.') as project:
        project.allow_endpoint(endpoint.config.base_url)
        analyze_book(project, endpoint, lambda _: None, lambda: False)
        translate_book(project, endpoint, lambda _: None, lambda: False)
        tts = local_tts.TtsConfig(
            engine='omnivoice', python=tts.python, model=tts.model, voice_dir=tmp_path / 'voices'
        )
        with project.db:
            for span, emotion in zip(project.spans(1), ['angry', 'angry', 'sad', 'happy', 'neutral', 'confused']):
                project.db.execute('UPDATE spans SET emotion=? WHERE id=?', (emotion, span.id))
        identity = local_tts.model_identity(tts)
        monkeypatch.setattr(
            project,
            'voice_assignments',
            lambda *_: {'narrator': (identity, 'base', True), 'extra_male': (identity, 'base', True)},
        )
        entries = [local_tts.Voice('base', 'Base', 'vi')] + [
            local_tts.Voice(e, e, 'vi', base_voice_id='base', emotion=e) for e in ('neutral', 'angry', 'sad', 'happy')
        ]
        mapping = Runner.emotion_voices(entries)
        calls: list[tuple[str, str]] = []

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

        messages: list[str] = []
        runner = Runner(project)
        voices = {v.id for v in entries}
        monkeypatch.setattr(backend, 'TtsSession', Session)
        runner.run('audio', version, 1, tts=tts, language='vi', progress=messages.append)
        expected = [
            ('Narration.', 'base'),
            ('Angry.', 'angry'),
            ('Sad.', 'sad'),
            ('Happy.', 'happy'),
            ('Neutral.', 'neutral'),
            ('Unknown.', 'neutral'),
        ]
        if version == 'original':
            expected = [
                (text + (' ' if i < len(expected) - 1 else ''), voice)
                for i, (text, voice) in enumerate(expected)
            ]
        assert sorted(calls) == sorted(expected)
        assert project.audio_path(1, version).read_bytes() == b'MP3:' + b''.join(
            f'{voice}:{text}'.encode() for text, voice in expected
        )
        calls.clear()
        assert runner.audio_chapter(
            project.chapters()[0], version, Session(), identity, 'vi', voices, lambda: False, emotion_voices=mapping
        )
        assert calls == []


def test_voice_proposal_excludes_emotion_samples_from_default_assignment(tmp_path):
    from story_audiobook.pipeline.voice_selection import propose_voices

    with _project(tmp_path, 'Hello.') as project:
        catalog = [
            local_tts.Voice('base', 'Base', 'vi'),
            local_tts.Voice('angry', 'Base angry', 'vi', base_voice_id='base', emotion='angry'),
        ]
        propose_voices(project, 'vi', 'omnivoice:model', catalog, {'narrator': 'Narrator'}, chat=None)
        assert project.voice_assignments('vi', 'omnivoice') == {'narrator': ('omnivoice:model', 'base', False)}


def test_review_count_and_identity_context_queries_match_scope(tmp_path):
    from story_audiobook.pipeline.workflow import character_context_lines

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

        total, lines = character_context_lines(project, alice_id, limit=1)
        assert total == 1
        assert len(lines) == 1 and 'Line one.' in lines[0]


def test_assign_voices_respects_locks_and_reuses_returning_character_voices(tmp_path, monkeypatch):
    tts = _tts(tmp_path, monkeypatch)
    with _project(tmp_path, 'Alice spoke. Bob replied.') as project:
        with project.db:
            alice = register_character(project, 'Alice', gender='female')
            bob = register_character(project, 'Bob', gender='male')
            project.apply_analysis(
                1,
                0,
                len('Alice spoke. Bob replied.'),
                [
                    AnalysisSpan(0, 13, 'character', alice),
                    AnalysisSpan(13, 25, 'character', bob),
                ],
                [],
                {},
            )
            for sp, sid in zip(project.spans(1), (alice, bob)):
                project.db.execute("UPDATE spans SET segment_type='dialogue', speaker_id=? WHERE id=?", (sid, sp.id))
        identity = local_tts.model_identity(tts)
        alice_role = voice_role(project, alice)
        project.set_voice('vi', alice_role, identity, 'vi_chi', locked=True)
        asked: list[list[str]] = []

        class VoiceEndpoint(_Endpoint):
            def complete(self, instruction, payload, schema, *, kind):
                assert kind == 'voice'
                asked.append(list(payload['roles'].keys()))
                return {'assignments': [{'role': r, 'voice': 'vi_binh'} for r in payload['roles']]}

        ep = VoiceEndpoint()
        project.allow_endpoint(ep.config.base_url)
        assign_book_voices(project, tts, lambda _: None, lambda: False, chat=ep, voice_strategy='ai')
        # Alice was locked -> AI was only asked for Bob!
        assert asked == [[voice_role(project, bob)]]
        assert project.voice_assignments('vi', 'kokoro')[alice_role] == (identity, 'vi_chi', True)
        assert project.voice_assignments('vi', 'kokoro')[voice_role(project, bob)][1] == 'vi_binh'
        # Second call with all valid -> 0 AI calls!
        assign_book_voices(project, tts, lambda _: None, lambda: False, chat=ep, voice_strategy='ai')
        assert len(asked) == 1
        assert resolve_id(project, 'Alice') == alice
        assert internal_id(project, bob) is not None


def test_analyze_book_restart_preflight_and_inactive_run_preservation(tmp_path):
    from story_audiobook.projects import volume_runs

    with _project(tmp_path, 'Hello.') as project:
        # Build Run 1 (inactive) and Run 2 (active) with distinct manual edits, audio, and Run 1 uncertain receipt.
        run_cids: list[int] = []
        run_mp3s: list[Path] = []
        for idx in (1, 2):
            if idx == 2:
                volume_runs.new_run(project, 1)
            cid = project.chapters()[0].id
            run_cids.append(cid)
            with project.script_transaction():
                project.apply_analysis(cid, 0, 6, [AnalysisSpan(0, 6, 'narrator', '')], [], {})
            project.set_translation(project.spans(cid)[0].id, 'vi', f'User edit {idx}')
            mp3 = project.audio_path(cid, 'vi')
            mp3.parent.mkdir(parents=True, exist_ok=True)
            mp3.write_bytes(f'mp3-{idx}'.encode())
            run_mp3s.append(mp3)
            with project.script_transaction():
                project.db.execute("INSERT INTO audio VALUES (?,'vi',?,1)", (cid, f'fp-{idx}'))
                project.db.execute("INSERT INTO chapter_runs VALUES (?,'analyze','','done')", (cid,))
            if idx == 1:
                with project.script_transaction():
                    project.db.execute("INSERT INTO work VALUES (?,'script','vi',0,'f','uncertain')", (cid,))

        before_edits = list(project.db.execute('SELECT edited FROM translations ORDER BY span'))
        assert before_edits == [('User edit 1',), ('User edit 2',)]

        # 1) Missing AI config rejects restart before deleting either run's edits, files, or uncertain receipt.
        with pytest.raises(ValueError, match='máy chủ AI'):
            analyze_book(project, None, lambda _: None, lambda: False, volume_id=1, restart=True)
        assert list(project.db.execute('SELECT edited FROM translations ORDER BY span')) == before_edits
        assert project.db.execute("SELECT count(*) FROM work WHERE state='uncertain'").fetchone() == (1,)
        assert all(p.exists() for p in run_mp3s)

        # 2) Missing endpoint consent rejects restart before deleting anything.
        endpoint = _Endpoint()
        with pytest.raises(ValueError, match='cấp quyền'):
            analyze_book(project, endpoint, lambda _: None, lambda: False, volume_id=1, restart=True)
        assert endpoint.calls == 0
        assert list(project.db.execute('SELECT edited FROM translations ORDER BY span')) == before_edits
        assert project.db.execute("SELECT count(*) FROM work WHERE state='uncertain'").fetchone() == (1,)
        assert all(p.exists() for p in run_mp3s)

        # 3) Single-chapter restart with missing AI also preserves chapter_runs and edits.
        with pytest.raises(ValueError, match='máy chủ AI'):
            analyze_book(project, None, lambda _: None, lambda: False, volume_id=1, chapter_id=run_cids[1], restart=True)
        assert project.status(run_cids[1], 'analyze', '') == 'done'
        assert list(project.db.execute('SELECT edited FROM translations ORDER BY span')) == before_edits

        # 4) Active-run uncertain translation receipt blocks full-volume restart before resetting anything.
        project.allow_endpoint(endpoint.config.base_url)
        with project.script_transaction():
            project.db.execute("INSERT INTO work VALUES (?,'translate','vi',1,'f-tr','uncertain')", (run_cids[1],))
        with pytest.raises(UncertainError):
            analyze_book(project, endpoint, lambda _: None, lambda: False, volume_id=1, restart=True)
        assert endpoint.calls == 0
        assert list(project.db.execute('SELECT edited FROM translations ORDER BY span')) == before_edits
        assert project.db.execute("SELECT count(*) FROM work WHERE state='uncertain'").fetchone() == (2,)
        assert all(p.exists() for p in run_mp3s)

        # Clear only active-run uncertain receipt; keep inactive Run 1's uncertain receipt intact.
        with project.script_transaction():
            project.db.execute("DELETE FROM work WHERE chapter=? AND kind='translate'", (run_cids[1],))

        # 5) Valid restart resets ONLY active Run 2 while keeping inactive Run 1's edit, MP3, and uncertain receipt!
        analyze_book(project, endpoint, lambda _: None, lambda: False, volume_id=1, restart=True)
        assert endpoint.calls > 0
        assert not run_mp3s[1].exists()
        assert run_mp3s[0].read_bytes() == b'mp3-1'
        assert project.spans(run_cids[0], 'vi')[0].translation == 'User edit 1'
        assert project.db.execute(
            "SELECT chapter, kind, state FROM work WHERE state='uncertain'"
        ).fetchall() == [(run_cids[0], 'script', 'uncertain')]
        assert len(volume_runs.list_runs(project, 1)) == 2


def test_orphan_uncertain_prescan_and_chunks_block_restart_and_allow_explicit_retry(tmp_path: Path) -> None:
    from story_audiobook.projects.importers import load_epub
    from test_quick_project import build_epub

    epub = build_epub(tmp_path / 'book.epub', ['en'], [('Ch 1', 'A single sentence.')])
    endpoint = _Endpoint()
    with Project(tmp_path / 'proj', create=True) as project:
        project.import_book(epub, load_epub(epub)[0])
        project.allow_endpoint(endpoint.config.base_url)
        ch = project.chapters()[0]
        with project.script_transaction():
            project.db.execute(
                "INSERT INTO volume_prescans(volume_id,run_number,fingerprint,state,result) "
                "VALUES (1,1,'legacy-fp','uncertain','')"
            )

        with pytest.raises(UncertainError):
            analyze_book(project, endpoint, lambda _: None, lambda: False, volume_id=1)
        assert endpoint.calls == 0

        # Restart must NOT wipe durable uncertain volume_prescans without explicit confirmation.
        with pytest.raises(UncertainError):
            analyze_book(project, endpoint, lambda _: None, lambda: False, volume_id=1, restart=True)
        assert endpoint.calls == 0
        assert project.db.execute('SELECT state FROM volume_prescans WHERE volume_id=1').fetchone() == ('uncertain',)

        # Explicit retry_uncertain=True succeeds and clears durable uncertain receipt.
        analyze_book(project, endpoint, lambda _: None, lambda: False, volume_id=1, retry_uncertain=True)
        assert endpoint.kinds == ['prescan', 'script']
        assert project.db.execute('SELECT state FROM volume_prescans WHERE volume_id=1').fetchone() == ('done',)

        # Orphan Phase-2 script_chunks uncertain receipt blocks translate restart until explicit retry.
        endpoint.kinds.clear()
        with project.script_transaction():
            project.db.execute(
                "INSERT INTO script_chunks(chapter,version,unit,end_offset,fingerprint,state,result) "
                "VALUES (?,'vi',0,?,'fp-tr','uncertain','{}')",
                (ch.id, len(ch.text)),
            )
        with pytest.raises(UncertainError):
            translate_book(project, endpoint, lambda _: None, lambda: False, volume_id=1, restart=True)
        assert endpoint.kinds == []
        assert project.db.execute(
            "SELECT state FROM script_chunks WHERE chapter=? AND version='vi' AND unit=0", (ch.id,)
        ).fetchone() == ('uncertain',)

        translate_book(project, endpoint, lambda _: None, lambda: False, volume_id=1, retry_uncertain=True)
        assert endpoint.kinds == ['script_translation']
        assert project.db.execute(
            "SELECT state FROM script_chunks WHERE chapter=? AND version='vi' AND unit=0", (ch.id,)
        ).fetchone() == ('done',)


def test_web_service_blocks_second_continue_after_truncated_http_and_orphan_prescan_until_retry_token(
    tmp_path: Path,
) -> None:
    import http.server
    import shutil
    import threading
    from time import monotonic, sleep
    from story_audiobook.web import WebService
    from story_audiobook.web.service import WebServiceError
    from test_web_studio import _RecordingChat, _ready_machine

    posts = 0

    class _TruncatedThenOkHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            nonlocal posts
            posts += 1
            length = int(self.headers.get('Content-Length', '0'))
            body = json.loads(self.rfile.read(length).decode('utf-8'))
            if posts == 1:
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', '2000')
                self.send_header('Connection', 'close')
                self.end_headers()
                self.wfile.write(b'{"choices":[')
                self.close_connection = True
                return
            payload = json.loads(body['messages'][1]['content'])
            sentences = payload['sentences']
            reply = {
                'pov_type': 'third_person',
                'pov_character_id': None,
                'segments': [
                    {
                        'first': 1,
                        'last': len(sentences),
                        'type': 'narration',
                        'speaker_id': 'n',
                        'emotion': 'neutral',
                        'pov_type': 'third_person',
                        'pov_character_id': None,
                        'addressee_kind': 'unknown',
                        'addressee_id': None,
                    }
                ],
                'temp_entities': [],
                'facts': [],
                'aliases': [],
                'pauses': [],
            }
            encoded = json.dumps({'choices': [{'message': {'content': json.dumps(reply)}}]}).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _TruncatedThenOkHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f'http://127.0.0.1:{server.server_port}/v1'
        lib = tmp_path / 'lib1'
        book = lib / 'book'
        lib.mkdir()
        src = lib / 'book.txt'
        src.write_text('Hello.', encoding='utf-8')
        with Project(book, create=True) as p:
            p.import_book(src, [DraftChapter('Ch 1', 'Hello.')])
            for key, value in [('base_url', url), ('model', 'synthetic'), ('streaming', '0'), ('mode', 'prompt')]:
                p.set_setting(key, value)
            p.allow_endpoint(url)

        m1 = tmp_path / 'm1'
        m1.mkdir()
        service = WebService(
            lib,
            machine=_ready_machine(m1, endpoint=url, model='synthetic'),
            get_secret_fn=lambda _: '',
            installed_tts_fn=lambda _: {},
            which_fn=shutil.which,
        )
        rc, _ = service.start_run('book', mode='single', phase='analyze', expected_run_number=1)
        assert rc == 202
        deadline = monotonic() + 10
        job = service.get_project_job('book')['job']
        while job['active'] and monotonic() < deadline:
            sleep(0.02)
            job = service.get_project_job('book')['job']
        assert job['status'] == 'uncertain' and job['uncertain'] is True
        assert posts == 1

        # Second ordinary Continue without retry_token must be blocked (409) without resending.
        with pytest.raises(WebServiceError) as blocked:
            service.start_run('book', mode='continue', expected_run_number=1)
        assert blocked.value.status == 409
        assert blocked.value.code == 'uncertain_confirmation_required'
        retry_token = str(blocked.value.details['retry_token'])
        assert retry_token and posts == 1

        # Explicit retry with retry_token succeeds.
        rc2, _ = service.start_run('book', mode='single', phase='analyze', expected_run_number=1, retry_token=retry_token)
        assert rc2 == 202
        deadline = monotonic() + 10
        job = service.get_project_job('book')['job']
        while job['active'] and monotonic() < deadline:
            sleep(0.02)
            job = service.get_project_job('book')['job']
        assert job['status'] == 'completed'
        assert posts == 2
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    # Part B: Durable uncertain volume_prescans without matching work row blocks until retry_token, then succeeds.
    lib2 = tmp_path / 'lib2'
    book2 = lib2 / 'epub-book'
    lib2.mkdir()
    epub_src = lib2 / 'book.epub'
    epub_src.write_bytes(b'epub fixture')
    fake_url = 'http://127.0.0.1:19876/v1'
    with Project(book2, create=True) as p:
        p.append_volume(epub_src, [DraftChapter('Ch 1', 'A single sentence.')])
        p.set_setting('source_language', 'en')
        p.allow_endpoint(fake_url)
        with p.script_transaction():
            p.db.execute(
                "INSERT INTO volume_prescans(volume_id,run_number,fingerprint,state,result) "
                "VALUES (1,1,'legacy-fp','uncertain','')"
            )
    calls: list[tuple[str, dict[str, object]]] = []
    m2 = tmp_path / 'm2'
    m2.mkdir()
    service2 = WebService(
        lib2,
        machine=_ready_machine(m2, endpoint=fake_url, model='synthetic'),
        get_secret_fn=lambda _: '',
        installed_tts_fn=lambda _: {},
        which_fn=shutil.which,
        chat_factory=lambda cfg, *_args: _RecordingChat(cfg, calls),  # type: ignore[arg-type]
    )
    with pytest.raises(WebServiceError) as blocked_vp:
        service2.start_run('epub-book', mode='single', phase='analyze', volume_id=1, expected_run_number=1)
    assert blocked_vp.value.status == 409
    assert blocked_vp.value.code == 'uncertain_confirmation_required'
    vp_token = str(blocked_vp.value.details['retry_token'])
    assert vp_token and calls == []

    rc3, _ = service2.start_run(
        'epub-book',
        mode='single',
        phase='analyze',
        volume_id=1,
        expected_run_number=1,
        retry_token=vp_token,
    )
    assert rc3 == 202
    deadline = monotonic() + 10
    job2 = service2.get_project_job('epub-book')['job']
    while job2['active'] and monotonic() < deadline:
        sleep(0.02)
        job2 = service2.get_project_job('epub-book')['job']
    assert job2['status'] == 'completed'
    assert [c[0] for c in calls] == ['prescan', 'script']
    with Project(book2) as p:
        assert p.db.execute('SELECT state FROM volume_prescans WHERE volume_id=1').fetchone() == ('done',)
