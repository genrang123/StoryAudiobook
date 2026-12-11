"""Multilingual translation and narration across target editions and original-language volumes."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from story_audiobook.chat.chat_client import ChatClient, ChatConfig, ChatError
from story_audiobook.pipeline import backend, script_pipeline, sentences, workflow
from story_audiobook.pipeline.backend import (
    Runner,
    UncertainError,
    build_chapter_audio_recipe,
    expected_chapter_audio_fingerprint,
)
from story_audiobook.pipeline.script_pipeline import (
    _SCRIPT_WIRE_INSTRUCTION,  # pyright: ignore[reportPrivateUsage]
    _TRANSLATION_INSTRUCTION,  # pyright: ignore[reportPrivateUsage]
    _script_wire_instruction,  # pyright: ignore[reportPrivateUsage]
    _translated_result,  # pyright: ignore[reportPrivateUsage]
    _translation_instruction,  # pyright: ignore[reportPrivateUsage]
    analyze_chapter,
    prepare_chapter,
    translate_chapter,
    validate_chapter,
)
from story_audiobook.pipeline.workflow import (
    EXPORT_NAME,
    analyze_book,
    assign_book_voices,
    chapter_has_complete_translation,
    merge_export,
    quick_export_name,
    requeue_stale_translations,
    synthesize_chapters,
    translate_book,
    uncertain_work,
)
from story_audiobook.projects import edition_exports, volume_delete, volume_state
from story_audiobook.projects.editions import (
    CANONICAL_EDITION_LANGUAGES,
    edition_tts_engine_override,
    engine_supports_language,
    is_original_language,
    is_supported_edition,
    normalize_edition_language,
    normalize_source_language,
    preferred_engines_for_language,
    primary_language_code,
    record_volume_source_language,
    selected_edition_language,
    set_edition_tts_engine_override,
    set_selected_edition_language,
)
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech import espeak_spec, local_tts, tts_manifests


class _FakeChat(ChatClient):
    def __init__(self, *, fail_kind: str | None = None, fail_uncertain: bool = False) -> None:
        super().__init__(ChatConfig('http://127.0.0.1:8765/v1', 'multi-fixture'))
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.fail_kind = fail_kind
        self.fail_uncertain = fail_uncertain
        self.tag = 'T1'

    def complete(
        self,
        instruction: str,
        payload: dict[str, Any],
        schema: dict[str, Any] | None = None,
        *,
        kind: str,
    ) -> dict[str, Any]:
        del schema
        self.calls.append((kind, instruction, payload))
        if self.fail_kind == kind:
            raise ChatError(f'Injected {kind} error', uncertain=self.fail_uncertain)
        if kind == 'prescan':
            return {
                'new_or_updated_characters': [],
                'chapter_povs': [
                    {'chapter': row['id'], 'pov_type': 'third_person', 'pov_character_id': None}
                    for row in payload['chapters']
                ],
            }
        if kind == 'reconcile':
            return {'mappings': []}
        if kind == 'script_translation':
            target = str(payload.get('target_language', 'vi'))
            prefix = {'vi': 'VI', 'en': 'EN-US', 'zh': 'ZH-HANS'}.get(target, target.upper())
            return {
                'translations': [
                    {
                        'id': row['id'],
                        'text_vi': f'{prefix}[{self.tag}]: '
                        + ''.join(
                            s['text']
                            for s in payload['sentences']
                            if row['first'] <= s['id'] <= row['last']
                        ).strip(),
                    }
                    for row in payload['segments']
                ]
            }
        assert kind == 'script'
        sentences = payload['sentences']
        segments = [
            {
                'first': s['id'],
                'last': s['id'],
                'type': 'narration',
                'speaker_id': 'n',
                'emotion': 'neutral',
                **(
                    {}
                    if 'pov_type' in payload
                    else {'pov_type': 'third_person', 'pov_character_id': None}
                ),
            }
            for s in sentences
        ]
        out: dict[str, Any] = {
            'segments': segments,
            'temp_entities': [],
            'facts': [],
            'aliases': [],
            'pauses': [],
        }
        if 'pov_type' not in payload:
            out['pov_type'] = 'third_person'
            out['pov_character_id'] = None
        return out


def _install_tts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[local_tts.TtsConfig, list[tuple[str, str, str]]]:
    synth_calls: list[tuple[str, str, str]] = []

    class _Session:
        def __init__(self, config: local_tts.TtsConfig) -> None:
            self.config = config

        def __enter__(self) -> _Session:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def voices(self, language: str) -> list[local_tts.Voice]:
            return [
                local_tts.Voice(f'{language}_v1', f'{language.upper()} One', language),
                local_tts.Voice(f'{language}_v2', f'{language.upper()} Two', language),
            ]

        def synthesize(self, text: str, voice: str, language: str, output: Path) -> None:
            synth_calls.append((language, voice, text))
            output.write_bytes(f'{language}:{voice}:{text}'.encode('utf-8'))

    def _encode(clips: list[Path], output: Path, *, pauses_ms: list[int]) -> None:
        del pauses_ms
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b'MP3|' + b'|'.join(clip.read_bytes() for clip in clips))

    def _merge(paths: list[Path], output: Path) -> None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b'MERGED|' + b'||'.join(p.read_bytes() for p in paths))

    monkeypatch.setattr(workflow, 'TtsSession', _Session)
    monkeypatch.setattr(backend, 'TtsSession', _Session)
    monkeypatch.setattr(backend, 'encode_chapter', _encode)
    monkeypatch.setattr(workflow, 'merge_chapters', _merge)
    monkeypatch.setattr(backend, 'merge_chapters', _merge)

    model_dir = tmp_path / 'kokoro-model'
    model_dir.mkdir(exist_ok=True)
    (model_dir / 'tokens.txt').write_text('a 1\n', encoding='utf-8')
    return local_tts.TtsConfig(engine='kokoro', python=Path(sys.executable), model=model_dir), synth_calls


def _new_project(tmp_path: Path, chapters: list[tuple[str, str]], *, name: str = 'book') -> Project:
    src = tmp_path / f'{name}-v1.txt'
    src.write_text('\n\n'.join(text for _, text in chapters), encoding='utf-8')
    project = Project(tmp_path / name, create=True)
    project.import_book(src, [DraftChapter(title, text) for title, text in chapters])
    return project


def test_en_us_and_zh_hans_prompts_and_vi_legacy_prompt_preserved(tmp_path: Path) -> None:
    chat = _FakeChat()
    with _new_project(tmp_path, [('Ch 1', '雨が降っていた。')]) as project:
        record_volume_source_language(project, 1, 'ja', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        analyze_book(project, chat, lambda _: None, lambda: False, version='vi')
        translate_book(project, chat, lambda _: None, lambda: False, version='vi')
        translate_book(project, chat, lambda _: None, lambda: False, version='en')
        translate_book(project, chat, lambda _: None, lambda: False, version='zh')

        trans_calls = {
            payload['target_language']: (instruction, payload)
            for kind, instruction, payload in chat.calls
            if kind == 'script_translation'
        }
        assert set(trans_calls) == {'vi', 'en', 'zh'}

        vi_instr, vi_payload = trans_calls['vi']
        assert vi_instr == _TRANSLATION_INSTRUCTION
        assert 'target_locale' not in vi_payload

        en_instr, en_payload = trans_calls['en']
        assert 'en-US' in en_instr
        assert 'American English' in en_instr
        assert 'faithful, complete, unabridged' in en_instr
        assert en_payload['target_language'] == 'en'
        assert en_payload['target_locale'] == 'en-US'

        zh_instr, zh_payload = trans_calls['zh']
        assert 'zh-Hans' in zh_instr
        assert '简体中文' in zh_instr
        assert 'Mandarin Chinese' in zh_instr
        assert 'faithful, complete, unabridged' in zh_instr
        assert zh_payload['target_language'] == 'zh'
        assert zh_payload['target_locale'] == 'zh-Hans'

    # CJK sentence join does not inject spurious ASCII spaces between Chinese sentences.
    merged = _translated_result(
        {'translations': [{'id': 1, 'text_vi': '第一句。'}, {'id': 2, 'text_vi': '第二句！'}]},
        {'segments': [{'first': 1, 'last': 2}]},
    )
    assert merged['segments'][0]['text_vi'] == '第一句。第二句！'


def test_original_language_local_materialization_preserves_spelling_punctuation_and_zero_ai(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts, synth_calls = _install_tts(tmp_path, monkeypatch)
    chat = _FakeChat()
    gb_text = "‘Colour,’ Eleanor whispered — without a second thought.\nThe theatre was quiet."
    with _new_project(tmp_path, [('Ch 1', gb_text)], name='gb-book') as project:
        record_volume_source_language(project, 1, 'en-GB', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        analyze_book(project, chat, lambda _: None, lambda: False, version='en')
        assert [k for k, _, _ in chat.calls] == ['script']

        # Remove consent and pass chat=None: original-language materialization requires 0 AI / 0 consent.
        with project.db:
            project.db.execute('DELETE FROM consent')
        translate_book(project, None, lambda _: None, lambda: False, version='en')
        assert [k for k, _, _ in chat.calls] == ['script']

        ch = project.chapters()[0]
        assert chapter_has_complete_translation(project, ch, 'en')
        assert project.status(ch.id, 'translate', 'en') == 'done'
        validate_chapter(project, ch.id, 'en')
        spans_en = project.spans(ch.id, 'en')
        assert ''.join(s.translation or '' for s in spans_en) == gb_text
        assert all(not s.stale for s in spans_en)

        # Readers/audio consume materialized original under actual target 'en'.
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version='en')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='en')
        merged = merge_export(project, lambda _: None, lambda: False, version='en')
        assert merged.is_file()
        assert project.audio_current(ch.id, 'en')
        en_txt = project.output_root / 'ban-dich.en.txt'
        assert en_txt.is_file()
        assert gb_text in en_txt.read_text(encoding='utf-8')
        assert any('Colour' in text for _, _, text in synth_calls)

        # Idempotent second run does not invalidate current 'en' audio or re-synthesize.
        synth_calls.clear()
        translate_book(project, None, lambda _: None, lambda: False, version='en')
        assert project.audio_current(ch.id, 'en')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='en')
        assert synth_calls == []

    # Traditional Chinese (zh-Hant) under target 'zh' also materializes locally without AI.
    hant_text = '「這本書的標點與繁體字必須原封不動保留。」'
    with _new_project(tmp_path, [('第一章', hant_text)], name='hant-book') as project:
        record_volume_source_language(project, 1, 'zh-Hant', origin='manual')
        with project.db:
            project.apply_analysis(1, 0, len(hant_text), [AnalysisSpan(0, len(hant_text), 'narrator', '')], [], {})
        translate_book(project, None, lambda _: None, lambda: False, version='zh')
        assert project.spans(1, 'zh')[0].translation == hant_text


def test_mixed_volumes_original_and_translated_in_same_project(tmp_path: Path) -> None:
    chat = _FakeChat()
    with _new_project(tmp_path, [('Vol 1 Ch 1', 'The autumn wind blew across London.')], name='mixed') as project:
        src2 = tmp_path / 'mixed-v2.txt'
        src2.write_text('Cơn gió mùa thu thổi qua Hà Nội.', encoding='utf-8')
        project.append_volume(src2, [DraftChapter('Vol 2 Ch 1', 'Cơn gió mùa thu thổi qua Hà Nội.')])
        record_volume_source_language(project, 1, 'en', origin='manual')
        record_volume_source_language(project, 2, 'vi', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        analyze_book(project, chat, lambda _: None, lambda: False, version='en')
        chat.calls.clear()

        # Target 'en': Vol 1 is original (0 AI calls), Vol 2 is translated (1 AI call with Vol 1 sample).
        translate_book(project, chat, lambda _: None, lambda: False, version='en')
        trans_calls = [(k, p) for k, _, p in chat.calls if k == 'script_translation']
        assert len(trans_calls) == 1
        assert trans_calls[0][1]['chapter'] == 'Vol 2 Ch 1'
        assert 'London' in trans_calls[0][1].get('previous_translation_sample', '')

        ch1, ch2 = project.chapters()
        assert project.spans(ch1.id, 'en')[0].translation == ch1.text
        assert (project.spans(ch2.id, 'en')[0].translation or '').startswith('EN-US[T1]:')

        # Target 'vi': Vol 1 is translated (1 AI call), Vol 2 is original (0 AI calls); 'en' untouched!
        chat.calls.clear()
        translate_book(project, chat, lambda _: None, lambda: False, version='vi')
        vi_calls = [(k, p) for k, _, p in chat.calls if k == 'script_translation']
        assert len(vi_calls) == 1
        assert vi_calls[0][1]['chapter'] == 'Vol 1 Ch 1'
        assert (project.spans(ch1.id, 'vi')[0].translation or '').startswith('VI[T1]:')
        assert project.spans(ch2.id, 'vi')[0].translation == ch2.text
        # English edition remains untouched.
        assert project.spans(ch1.id, 'en')[0].translation == ch1.text
        assert (project.spans(ch2.id, 'en')[0].translation or '').startswith('EN-US[T1]:')


def test_source_analysis_and_prescan_shared_across_editions_without_duplicate_calls(tmp_path: Path) -> None:
    chat = _FakeChat()
    src = tmp_path / 'series-v1.epub'
    src.write_bytes(b'fake-epub')
    with Project(tmp_path / 'shared-analysis', create=True) as project:
        project.import_book(
            src,
            [
                DraftChapter('Ch 1', 'First chapter line.'),
                DraftChapter('Ch 2', 'Second chapter line.'),
            ],
        )
        record_volume_source_language(project, 1, 'ja', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        # Phase 1 under 'vi': 1 prescan + 2 script calls.
        analyze_book(project, chat, lambda _: None, lambda: False, version='vi')
        assert [k for k, _, _ in chat.calls] == ['prescan', 'script', 'script']
        chat.calls.clear()

        # Switching to 'en' and 'zh' reuses both prescan and chapter analysis (0 AI calls).
        analyze_book(project, None, lambda _: None, lambda: False, version='en')
        analyze_book(project, chat, lambda _: None, lambda: False, version='zh')
        Runner(project).analyze_chapters(project.chapters(), chat, version='en')
        assert chat.calls == []

        # Translating 'en' and 'zh' validates cleanly against shared 'vi' reconcile sentinel.
        translate_book(project, chat, lambda _: None, lambda: False, version='en')
        assert [k for k, _, _ in chat.calls] == ['script_translation', 'script_translation']
        chat.calls.clear()
        assert prepare_chapter(project, project.chapters()[0], chat, version='zh')
        assert [k for k, _, _ in chat.calls] == ['script_translation']
        for ch in project.chapters():
            validate_chapter(project, ch.id, 'en')
        validate_chapter(project, project.chapters()[0].id, 'zh')


def test_cross_target_uncertain_guards_block_duplicate_calls_and_settle_on_confirmed_retry(tmp_path: Path) -> None:
    failing = _FakeChat(fail_kind='script', fail_uncertain=True)
    with _new_project(tmp_path, [('Ch 1', 'A single source line.')], name='uncertain-book') as project:
        record_volume_source_language(project, 1, 'ja', origin='manual')
        project.allow_endpoint(failing.config.base_url)

        with pytest.raises(UncertainError):
            analyze_book(project, failing, lambda _: None, lambda: False, version='vi')
        ch = project.chapters()[0]

        # Even after switching target_language to 'en'/'zh', Phase-1 uncertainty blocks every edition.
        project.set_setting('target_language', 'en')
        assert project.status(ch.id, 'analyze', '') == 'uncertain'
        assert (ch.id, 'script', 'vi', 0) in uncertain_work(project, [ch], version='en')

        clean = _FakeChat()
        with pytest.raises(UncertainError):
            analyze_book(project, clean, lambda _: None, lambda: False, version='en')
        with pytest.raises(UncertainError):
            analyze_chapter(project, ch, clean, version='zh')
        assert clean.calls == []

        # Confirmed retry under 'en' settles superseded 'vi' uncertain receipt cleanly.
        analyze_book(
            project,
            clean,
            lambda _: None,
            lambda: False,
            retry_uncertain={(ch.id, 'script', 'vi', 0)},
            version='en',
        )
        assert [k for k, _, _ in clean.calls] == ['script']
        assert project.status(ch.id, 'analyze', '') == 'done'
        assert not uncertain_work(project, [ch], version='vi')
        validate_chapter(project, ch.id, 'original')

        # Phase-2 uncertainty is strictly isolated per target language.
        failing_zh = _FakeChat(fail_kind='script_translation', fail_uncertain=True)
        with pytest.raises(UncertainError):
            translate_book(project, failing_zh, lambda _: None, lambda: False, version='zh')
        assert project.status(ch.id, 'translate', 'zh') == 'uncertain'
        assert project.status(ch.id, 'translate', 'en') != 'uncertain'

        # 'en' translates freely despite 'zh' being uncertain; 'zh' remains blocked without confirmation.
        clean.calls.clear()
        translate_book(project, clean, lambda _: None, lambda: False, version='en')
        assert [k for k, _, _ in clean.calls] == ['script_translation']
        clean.calls.clear()
        with pytest.raises(UncertainError):
            translate_book(project, clean, lambda _: None, lambda: False, version='zh')
        assert clean.calls == []


def test_manual_edits_and_stale_review_semantics_preserved_across_rerun_and_restart(tmp_path: Path) -> None:
    chat = _FakeChat()
    with _new_project(tmp_path, [('Ch 1', 'First sentence. Second sentence.')], name='edits') as project:
        record_volume_source_language(project, 1, 'en', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        analyze_book(project, chat, lambda _: None, lambda: False, version='en')
        translate_book(project, None, lambda _: None, lambda: False, version='en')
        translate_book(project, chat, lambda _: None, lambda: False, version='zh')

        ch = project.chapters()[0]
        spans_en = project.spans(ch.id, 'en')
        spans_zh = project.spans(ch.id, 'zh')
        assert len(spans_en) == 2

        # Manual edits in both original ('en') and translated ('zh').
        project.set_translation(spans_en[0].id, 'en', 'Manual English Edit.')
        project.set_translation(spans_zh[0].id, 'zh', '手动中文修改。')

        # Rerun and restart on 'zh' keep manual 'zh' edit and never touch 'en'.
        chat.tag = 'T2'
        translate_book(project, chat, lambda _: None, lambda: False, version='zh', rerun=True)
        assert project.spans(ch.id, 'zh')[0].translation == '手动中文修改。'
        assert 'T2' in (project.spans(ch.id, 'zh')[1].translation or '')
        assert project.spans(ch.id, 'en')[0].translation == 'Manual English Edit.'

        # Restart on original 'en' preserves manual 'en' edit and refreshes non-edited span with 0 AI.
        chat.calls.clear()
        translate_book(project, None, lambda _: None, lambda: False, version='en', restart=True)
        assert chat.calls == []
        assert project.spans(ch.id, 'en')[0].translation == 'Manual English Edit.'
        assert project.spans(ch.id, 'en')[1].translation == spans_en[1].text
        assert project.spans(ch.id, 'zh')[0].translation == '手动中文修改。'

        # Stale review semantics on translated 'zh': manually edited span marked stale=1 MUST NOT
        # be silently cleared, while requeue_stale_translations scopes strictly to the requested target.
        with project.db:
            project.db.execute(
                'UPDATE translations SET stale=1 WHERE span=? AND language=?',
                (spans_en[0].id, 'en'),
            )
            project.db.execute(
                'UPDATE translations SET stale=1 WHERE span=? AND language=?',
                (spans_zh[0].id, 'zh'),
            )
            project.db.execute(
                'UPDATE translations SET stale=1 WHERE span=? AND language=?',
                (spans_zh[1].id, 'zh'),
            )
        requeue_stale_translations(project, version='zh')
        assert project.db.execute(
            "SELECT state FROM chapter_runs WHERE chapter=? AND kind='translate' AND version='zh'",
            (ch.id,),
        ).fetchone() == ('pending',)
        assert project.db.execute(
            "SELECT state FROM chapter_runs WHERE chapter=? AND kind='translate' AND version='en'",
            (ch.id,),
        ).fetchone() == ('done',)

        # Canonical-original 'en' retains the stored manual row without losing it, while validating
        # canonical original span text cleanly.
        translate_book(project, None, lambda _: None, lambda: False, version='en')
        validate_chapter(project, ch.id, 'en')
        assert project.spans(ch.id, 'en')[0].translation == 'Manual English Edit.'
        assert project.spans(ch.id, 'en')[0].stale is True

        # Translated 'zh' enforces stale review semantics on manually edited span 0 until confirmed.
        with pytest.raises(ValueError):
            translate_book(project, chat, lambda _: None, lambda: False, version='zh')
        assert project.spans(ch.id, 'zh')[0].translation == '手动中文修改。'
        assert project.spans(ch.id, 'zh')[0].stale is True

        # Confirming the stale manual edit clears review requirement for 'zh'.
        project.confirm_translation(spans_zh[0].id, 'zh')
        translate_book(project, chat, lambda _: None, lambda: False, version='zh')
        validate_chapter(project, ch.id, 'zh')
        assert project.spans(ch.id, 'zh')[0].translation == '手动中文修改。'


def test_edition_isolation_zh_edit_and_audio_regen_leaves_en_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts, synth_calls = _install_tts(tmp_path, monkeypatch)
    chat = _FakeChat()
    with _new_project(tmp_path, [('Ch 1', 'The rain fell softly.')], name='isolation') as project:
        record_volume_source_language(project, 1, 'en', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        # Build complete 'en' (original) and 'zh' (translated) editions.
        analyze_book(project, chat, lambda _: None, lambda: False, version='en')
        translate_book(project, None, lambda _: None, lambda: False, version='en')
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version='en')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='en')
        en_merged = merge_export(project, lambda _: None, lambda: False, version='en')

        translate_book(project, chat, lambda _: None, lambda: False, version='zh')
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version='zh')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='zh')
        zh_merged = merge_export(project, lambda _: None, lambda: False, version='zh')

        ch = project.chapters()[0]
        en_ch_mp3 = project.audio_path(ch.id, 'en')
        en_ch_bytes = en_ch_mp3.read_bytes()
        en_merged_bytes = en_merged.read_bytes()
        en_txt = project.output_root / 'ban-dich.en.txt'
        zh_txt = project.output_root / 'ban-dich.zh.txt'
        en_txt_before = en_txt.read_text(encoding='utf-8')
        ai_calls_before = len(chat.calls)

        # Edit one Mandarin ('zh') sentence and regenerate ONLY 'zh' audio + export.
        span_id = project.spans(ch.id, 'zh')[0].id
        project.set_translation(span_id, 'zh', '雨轻轻地落了下来。')
        assert project.audio_current(ch.id, 'en')
        assert not project.audio_current(ch.id, 'zh')

        synth_calls.clear()
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='zh')
        merge_export(project, lambda _: None, lambda: False, version='zh')

        assert all(lang == 'zh' for lang, _, _ in synth_calls)
        assert '雨轻轻地落了下来。'.encode('utf-8') in zh_merged.read_bytes()
        assert '雨轻轻地落了下来。' in zh_txt.read_text(encoding='utf-8')

        # English MP3s, export text, and AI call counts are 100% untouched!
        assert en_ch_mp3.read_bytes() == en_ch_bytes
        assert en_merged.read_bytes() == en_merged_bytes
        assert en_txt.read_text(encoding='utf-8') == en_txt_before
        assert len(chat.calls) == ai_calls_before

        # Re-checking English phases triggers 0 AI and 0 TTS calls.
        synth_calls.clear()
        analyze_book(project, chat, lambda _: None, lambda: False, version='en')
        translate_book(project, chat, lambda _: None, lambda: False, version='en')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='en')
        merge_export(project, lambda _: None, lambda: False, version='en')
        assert len(chat.calls) == ai_calls_before
        assert synth_calls == []


def test_distinct_text_exports_and_volume_delete_collect_exports_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts, _ = _install_tts(tmp_path, monkeypatch)
    chat = _FakeChat()
    with _new_project(tmp_path, [('Ch 1', 'Hello world.')], name='exports') as project:
        record_volume_source_language(project, 1, 'ja', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        assert quick_export_name(project) == EXPORT_NAME == 'ban-dich.vi.txt'
        assert quick_export_name(project, 'en') == 'ban-dich.en.txt'
        assert quick_export_name(project, 'zh') == 'ban-dich.zh.txt'

        analyze_book(project, chat, lambda _: None, lambda: False, version='vi')
        for lang in ('vi', 'en', 'zh'):
            translate_book(project, chat, lambda _: None, lambda: False, version=lang)
            assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version=lang)
            synthesize_chapters(project, tts, lambda _: None, lambda: False, version=lang)
            merge_export(project, lambda _: None, lambda: False, version=lang)

        vi_txt = project.output_root / 'ban-dich.vi.txt'
        en_txt = project.output_root / 'ban-dich.en.txt'
        zh_txt = project.output_root / 'ban-dich.zh.txt'
        assert vi_txt.is_file() and en_txt.is_file() and zh_txt.is_file()
        assert 'VI[T1]:' in vi_txt.read_text(encoding='utf-8')
        assert 'EN-US[T1]:' in en_txt.read_text(encoding='utf-8')
        assert 'ZH-HANS[T1]:' in zh_txt.read_text(encoding='utf-8')
        assert project.setting('quick_export_sha256')
        assert project.setting('quick_export_sha256:en')
        assert project.setting('quick_export_sha256:zh')

        # User hand-edits ban-dich.en.txt; re-exporting 'en' must keep manual edits.
        en_txt.write_text('USER CUSTOM ENGLISH EXPORT\n', encoding='utf-8')
        merge_export(project, lambda _: None, lambda: False, version='en', rerun=True)
        assert en_txt.read_text(encoding='utf-8') == 'USER CUSTOM ENGLISH EXPORT\n'

        # Resetting volume 1 removes unmodified vi & zh TXT exports and clears their receipts,
        # while keeping the user-edited en TXT export intact!
        volume_state.reset_volume(project, 1)
        assert not vi_txt.exists()
        assert not zh_txt.exists()
        assert en_txt.read_text(encoding='utf-8') == 'USER CUSTOM ENGLISH EXPORT\n'
        assert project.setting('quick_export_sha256') == ''
        assert project.setting('quick_export_sha256:zh') == ''

        # Series naming check with a second volume + collect_exports series cleanup.
        src2 = tmp_path / 'exports-v2.txt'
        src2.write_text('Volume 2 line.', encoding='utf-8')
        project.append_volume(src2, [DraftChapter('Vol 2 Ch 1', 'Volume 2 line.')])
        assert quick_export_name(project) == 'ban-dich-bo.vi.txt'
        assert quick_export_name(project, 'en') == 'ban-dich-bo.en.txt'
        assert quick_export_name(project, 'zh') == 'ban-dich-bo.zh.txt'

        zh_series = project.output_root / 'ban-dich-bo.zh.txt'
        zh_series.write_text('series zh', encoding='utf-8')
        import hashlib
        digest = hashlib.sha256(zh_series.read_bytes()).hexdigest()
        project.set_setting('series_export_sha256:zh', digest)
        queued: dict[Path, str | None] = {}
        with project.db:
            volume_delete.collect_exports(project, include_single=False, files=queued)
        assert zh_series in queued and queued[zh_series] == digest
        assert project.setting('series_export_sha256:zh') == ''


def test_legacy_vietnamese_no_blind_retry_after_adding_second_edition(tmp_path: Path) -> None:
    chat = _FakeChat()
    with _new_project(tmp_path, [('Chương 1', 'Legacy sentence.')], name='legacy') as project:
        record_volume_source_language(project, 1, 'ja', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        # Simulate pre-script_chunks legacy analyzed + Vietnamese translated chapter.
        ch = project.chapters()[0]
        with project.db:
            project.apply_analysis(ch.id, 0, len(ch.text), [AnalysisSpan(0, len(ch.text), 'narrator', '')], [], {})
            span_id = project.spans(ch.id)[0].id
            project.save_generated(ch.id, 'vi', {span_id: 'Câu dịch cũ.'})
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'analyze','','done')", (ch.id,))
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'scene','','done')", (ch.id,))
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'translate','vi','done')", (ch.id,))

        # Add English edition (writes script_chunks unit=0 for 'en', no unit<0).
        translate_book(project, chat, lambda _: None, lambda: False, version='en')
        assert [k for k, _, _ in chat.calls] == ['script_translation']
        chat.calls.clear()

        # Re-running analyze or translate for legacy 'vi' MUST NOT blindly retry!
        analyze_book(project, chat, lambda _: None, lambda: False, version='vi')
        assert analyze_chapter(project, ch, chat, version='vi')
        translate_book(project, chat, lambda _: None, lambda: False, version='vi')
        assert translate_chapter(project, ch, chat, version='vi')
        assert chat.calls == []
        assert project.spans(ch.id, 'vi')[0].translation == 'Câu dịch cũ.'
        assert (project.spans(ch.id, 'en')[0].translation or '').startswith('EN-US[T1]:')
        assert script_pipeline.is_original_chapter(project, ch, 'vi') is False


def test_source_language_correction_en_to_zh_repro_preserves_data_archives_previous_and_isolates_unaffected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reproduces the exact EN-original + manual Mandarin MP3 -> source_language='zh' correction bug."""
    tts, synth_calls = _install_tts(tmp_path, monkeypatch)
    identity = local_tts.model_identity(tts)
    chat = _FakeChat()
    source_text = 'Exact canonical source sentence. Second canonical line.'
    with _new_project(tmp_path, [('Ch 1', source_text)], name='repro-en-to-zh') as project:
        record_volume_source_language(project, 1, 'en', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        # Build personal EN original, manually edited Mandarin ('zh'), and unaffected Vietnamese ('vi').
        analyze_book(project, chat, lambda _: None, lambda: False, version='en')
        translate_book(project, None, lambda _: None, lambda: False, version='en')
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version='en')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='en')
        en_merged = merge_export(project, lambda _: None, lambda: False, version='en')

        translate_book(project, chat, lambda _: None, lambda: False, version='zh')
        ch = project.chapters()[0]
        zh_spans = project.spans(ch.id, 'zh')
        assert len(zh_spans) == 2
        project.set_translation(zh_spans[0].id, 'zh', '旧的手动普通话编辑。')
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version='zh')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='zh')
        zh_merged = merge_export(project, lambda _: None, lambda: False, version='zh')

        translate_book(project, chat, lambda _: None, lambda: False, version='vi')
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version='vi')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='vi')
        vi_merged = merge_export(project, lambda _: None, lambda: False, version='vi')

        en_merged_bytes_before = en_merged.read_bytes()
        zh_merged_bytes_before = zh_merged.read_bytes()
        vi_ch_bytes_before = project.audio_path(ch.id, 'vi').read_bytes()
        vi_merged_bytes_before = vi_merged.read_bytes()
        zh_work_before = project.db.execute(
            "SELECT chapter,kind,version,unit,fingerprint,state FROM work WHERE chapter=? AND version='zh' ORDER BY kind,unit",
            (ch.id,),
        ).fetchall()
        assert zh_work_before
        assert all(s.source_copy for s in project.spans(ch.id, 'en'))

        # User corrects Volume 1 source language from 'en' -> 'zh': 0 AI/TTS calls.
        ai_before = len(chat.calls)
        synth_calls.clear()
        record_volume_source_language(project, 1, 'zh', origin='manual')
        assert len(chat.calls) == ai_before
        assert synth_calls == []

        # 1) 'zh' is now canonical original: recipe, expected fingerprint, validation, and export MUST use exact
        # original span text irrespective of the retained old manual Mandarin edit.
        validate_chapter(project, ch.id, 'zh')
        assert chapter_has_complete_translation(project, ch, 'zh')
        zh_recipe = build_chapter_audio_recipe(project, ch, 'zh', identity, 'zh', {'zh_v1', 'zh_v2'})
        assert zh_recipe is not None
        recipe_texts = [part.strip() for _, part, _, _ in zh_recipe.recipes]
        assert recipe_texts == ['Exact canonical source sentence.', 'Second canonical line.']
        assert all('旧的手动普通话编辑' not in part for part in recipe_texts)

        # Old Mandarin-translation audio is stale & fingerprint no longer matches -> audio_ready MUST be False.
        zh_expected_fp = expected_chapter_audio_fingerprint(project, ch, 'zh', identity, 'zh', {'zh_v1', 'zh_v2'})
        assert zh_expected_fp == zh_recipe.fingerprint
        assert not project.audio_current(ch.id, 'zh', expected_fingerprint=zh_expected_fp)
        assert project.audio_current_path(ch.id, 'zh', allow_export=False, expected_fingerprint=zh_expected_fp) is None

        # Old Mandarin merged MP3 is archived as 'previous' without losing client data.
        prev_zh = edition_exports.resolve_previous_export(project, 'zh', None)
        assert prev_zh is not None
        assert prev_zh.receipt.reason == 'source_language_changed'
        assert prev_zh.path.read_bytes() == zh_merged_bytes_before

        # Old manual Mandarin row, paid generated rows, and preexisting work receipts are retained in DB.
        retained_zh = project.db.execute(
            'SELECT generated, edited, stale FROM translations WHERE span=? AND language=?',
            (zh_spans[0].id, 'zh'),
        ).fetchone()
        assert retained_zh is not None
        assert retained_zh[1] == '旧的手动普通话编辑。'
        assert bool(retained_zh[2]) is True
        assert project.db.execute(
            "SELECT chapter,kind,version,unit,fingerprint,state FROM work WHERE chapter=? AND version='zh' ORDER BY kind,unit",
            (ch.id,),
        ).fetchall() == zh_work_before

        # Export & re-synthesis for 'zh' use exact original text (NOT old manual Mandarin translation).
        zh_export_txt = tmp_path / 'zh-out.txt'
        Runner(project).export_translation('zh', zh_export_txt)
        assert source_text in zh_export_txt.read_text(encoding='utf-8')
        assert '旧的手动普通话编辑' not in zh_export_txt.read_text(encoding='utf-8')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='zh')
        assert [t.strip() for _, _, t in synth_calls] == ['Exact canonical source sentence.', 'Second canonical line.']
        assert project.audio_current(ch.id, 'zh', expected_fingerprint=zh_expected_fp)

        # 2) 'en' transitioned from original -> translation: local source-copy rows are purged,
        # audio is invalidated, old EN merged MP3 is archived as 'previous', and EN cannot masquerade as translated.
        assert all(s.translation is None for s in project.spans(ch.id, 'en'))
        assert not chapter_has_complete_translation(project, ch, 'en')
        assert project.status(ch.id, 'translate', 'en') == 'pending'
        with pytest.raises(ValueError):
            validate_chapter(project, ch.id, 'en')
        assert expected_chapter_audio_fingerprint(project, ch, 'en', identity, 'en', {'en_v1', 'en_v2'}) is None
        assert not project.audio_current(ch.id, 'en')
        prev_en = edition_exports.resolve_previous_export(project, 'en', None)
        assert prev_en is not None
        assert prev_en.receipt.reason == 'source_language_changed'
        assert prev_en.path.read_bytes() == en_merged_bytes_before

        # 3) Unaffected Vietnamese ('vi') edition stays 100% ready and untouched!
        assert chapter_has_complete_translation(project, ch, 'vi')
        assert project.status(ch.id, 'translate', 'vi') == 'done'
        assert project.audio_current(ch.id, 'vi')
        assert project.audio_path(ch.id, 'vi').read_bytes() == vi_ch_bytes_before
        assert vi_merged.read_bytes() == vi_merged_bytes_before
        assert project.scope_audio_export_path('vi', 'all', current=True) == vi_merged


def test_source_language_correction_legacy_pre_source_copy_rows_and_stray_source_copy_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Already-built EN original projects without source_copy=1 still purge source copies on transition,
    and stray source_copy=1 rows can never masquerade as paid translations."""
    tts, _ = _install_tts(tmp_path, monkeypatch)
    identity = local_tts.model_identity(tts)
    chat = _FakeChat()
    with _new_project(tmp_path, [('Ch 1', 'Legacy English original line.')], name='legacy-sc') as project:
        record_volume_source_language(project, 1, 'en', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        analyze_book(project, chat, lambda _: None, lambda: False, version='en')
        translate_book(project, None, lambda _: None, lambda: False, version='en')
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version='en')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='en')
        merge_export(project, lambda _: None, lambda: False, version='en')

        ch = project.chapters()[0]
        # Simulate pre-fix DB on disk where translation_origins has no row on materialized EN rows (no AI receipts).
        with project.db:
            project.db.execute("DELETE FROM translation_origins WHERE language='en'")

        record_volume_source_language(project, 1, 'zh', origin='manual')
        assert all(s.translation is None for s in project.spans(ch.id, 'en'))
        assert not chapter_has_complete_translation(project, ch, 'en')
        assert not project.audio_current(ch.id, 'en')
        assert edition_exports.resolve_previous_export(project, 'en', None) is not None

        # Even if a stray source_copy row is injected directly into a non-original edition without the hook,
        # core read/validation/recipe/export/translate routines refuse to accept it as paid translation.
        span_id = project.spans(ch.id)[0].id
        with project.db:
            project.db.execute(
                "INSERT INTO translations VALUES (?,'en',?,NULL,0)",
                (span_id, ch.text),
            )
            project.db.execute(
                "INSERT OR REPLACE INTO translation_origins(span,language,origin) VALUES (?,'en','source_copy')",
                (span_id,),
            )
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'translate','en','done')", (ch.id,))
        assert project.spans(ch.id, 'en')[0].source_copy is True
        assert project.status(ch.id, 'translate', 'en') == 'pending'
        assert not chapter_has_complete_translation(project, ch, 'en')
        with pytest.raises(ValueError):
            validate_chapter(project, ch.id, 'en')
        assert expected_chapter_audio_fingerprint(project, ch, 'en', identity, 'en', {'en_v1', 'en_v2'}) is None
        with pytest.raises(ValueError):
            Runner(project).export_translation('en', tmp_path / 'should-fail.txt')

        # Running translate_book for 'en' replaces the stray source_copy row with real paid translation (source_copy=False).
        chat.calls.clear()
        translate_book(project, chat, lambda _: None, lambda: False, version='en')
        assert [k for k, _, _ in chat.calls] == ['script_translation']
        refreshed = project.spans(ch.id, 'en')[0]
        assert refreshed.source_copy is False
        assert (refreshed.translation or '').startswith('EN-US[T1]:')
        validate_chapter(project, ch.id, 'en')

        # Older read-only schemas without `translation_origins` and 5-column `translations` remain fully supported.
        cols = [row[1] for row in project.db.execute('PRAGMA table_info(translations)')]
        assert cols == ['span', 'language', 'generated', 'edited', 'stale']
        with project.db:
            project.db.execute('DROP TABLE translation_origins')
        with project.open_read_only() as ro:
            ro_spans = ro.spans(ch.id, 'en')
            assert len(ro_spans) == 1
            assert ro_spans[0].source_copy is False
            assert (ro_spans[0].translation or '').startswith('EN-US[T1]:')


def test_source_language_correction_round_trip_zh_back_to_en_retains_manual_and_uncertain_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round-trip EN -> ZH -> EN retains old manual Mandarin edits (marked stale for review) and preexisting
    uncertain receipts without losing client data or allowing blind retries."""
    tts, _ = _install_tts(tmp_path, monkeypatch)
    chat = _FakeChat()
    with _new_project(tmp_path, [('Ch 1', 'First line. Second line.')], name='roundtrip') as project:
        record_volume_source_language(project, 1, 'en', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        analyze_book(project, chat, lambda _: None, lambda: False, version='en')
        translate_book(project, chat, lambda _: None, lambda: False, version='zh')
        ch = project.chapters()[0]
        zh_spans = project.spans(ch.id, 'zh')
        project.set_translation(zh_spans[0].id, 'zh', '保留的手动编辑。')

        # Record a preexisting uncertain receipt on 'zh' translation before source correction.
        with project.db:
            project.db.execute(
                "INSERT OR REPLACE INTO work VALUES (?,'script_translation','zh',0,'paid-zh-fp','uncertain')",
                (ch.id,),
            )

        # Transition EN -> ZH: 'zh' enters original mode; preexisting uncertain receipt is NOT deleted,
        # yet canonical-original 'zh' still validates, materializes missing spans only, and synthesizes audio!
        record_volume_source_language(project, 1, 'zh', origin='manual')
        assert project.db.execute(
            "SELECT state FROM work WHERE chapter=? AND kind='script_translation' AND version='zh' AND unit=0",
            (ch.id,),
        ).fetchone() == ('uncertain',)
        translate_book(project, None, lambda _: None, lambda: False, version='zh')
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version='zh')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='zh')
        zh_orig_merged = merge_export(project, lambda _: None, lambda: False, version='zh')
        zh_orig_bytes = zh_orig_merged.read_bytes()

        # Transition BACK ZH -> EN:
        # - 'zh' original MP3 is archived as 'previous' and invalidated.
        # - Retained manual Mandarin edit AND paid generated span 2 survive and are marked stale=1 for review.
        # - Preexisting uncertain receipt on 'zh' is still intact and blocks blind retry!
        record_volume_source_language(project, 1, 'en', origin='manual')
        assert not project.audio_current(ch.id, 'zh')
        prev_zh = edition_exports.resolve_previous_export(project, 'zh', None)
        assert prev_zh is not None
        assert prev_zh.path.read_bytes() == zh_orig_bytes

        zh_after = project.spans(ch.id, 'zh')
        assert zh_after[0].translation == '保留的手动编辑。'
        assert zh_after[0].stale is True
        assert (zh_after[1].translation or '').startswith('ZH-HANS[T1]:')
        assert zh_after[1].stale is True
        assert project.status(ch.id, 'translate', 'zh') == 'uncertain'
        with pytest.raises(UncertainError):
            translate_book(project, chat, lambda _: None, lambda: False, version='zh')


def test_mixed_volume_source_language_correction_keeps_other_volume_ready_and_scopes_english_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Correcting Volume 1 from EN -> ZH in a 2-volume project invalidates ONLY Volume 1 (plus whole-book
    export) for EN/ZH while keeping Volume 2 ready and scoping the English translation plan to Volume 1."""
    tts, _ = _install_tts(tmp_path, monkeypatch)
    chat = _FakeChat()
    with _new_project(tmp_path, [('Vol 1 Ch 1', 'Volume one text.')], name='mixed-trans') as project:
        src2 = tmp_path / 'mixed-trans-v2.txt'
        src2.write_text('Volume two text.', encoding='utf-8')
        project.append_volume(src2, [DraftChapter('Vol 2 Ch 1', 'Volume two text.')])
        record_volume_source_language(project, 1, 'en', origin='manual')
        record_volume_source_language(project, 2, 'en', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        analyze_book(project, chat, lambda _: None, lambda: False, version='en')
        for lang in ('en', 'zh', 'vi'):
            translate_book(project, chat, lambda _: None, lambda: False, version=lang)
            assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version=lang)
            synthesize_chapters(project, tts, lambda _: None, lambda: False, version=lang)
            merge_export(project, lambda _: None, lambda: False, version=lang, volume_id=1)
            merge_export(project, lambda _: None, lambda: False, version=lang, volume_id=2)
            merge_export(project, lambda _: None, lambda: False, version=lang, volume_id=None)

        ch1, ch2 = project.chapters()
        v2_en_mp3_before = project.audio_path(ch2.id, 'en').read_bytes()
        v2_zh_mp3_before = project.audio_path(ch2.id, 'zh').read_bytes()
        v2_en_merged = project.audio_path(ch2.id, 'en').with_name('tap-0002.mp3')
        v2_zh_merged = project.audio_path(ch2.id, 'zh').with_name('tap-0002.mp3')

        # Correct ONLY Volume 1 from 'en' -> 'zh'.
        chat.calls.clear()
        record_volume_source_language(project, 1, 'zh', origin='manual')
        assert chat.calls == []

        # Volume 1 invalidated for EN & ZH; tap-0001 and toan-bo archived as 'previous'.
        assert not project.audio_current(ch1.id, 'en')
        assert not project.audio_current(ch1.id, 'zh')
        assert not chapter_has_complete_translation(project, ch1, 'en')
        assert edition_exports.resolve_previous_export(project, 'en', 1) is not None
        assert edition_exports.resolve_previous_export(project, 'en', None) is not None
        assert edition_exports.resolve_previous_export(project, 'zh', 1) is not None
        assert edition_exports.resolve_previous_export(project, 'zh', None) is not None

        # Volume 2 stays 100% ready for EN, ZH, and VI (including tap-0002.mp3)!
        assert project.audio_current(ch2.id, 'en')
        assert project.audio_current(ch2.id, 'zh')
        assert project.audio_current(ch2.id, 'vi')
        assert project.audio_path(ch2.id, 'en').read_bytes() == v2_en_mp3_before
        assert project.audio_path(ch2.id, 'zh').read_bytes() == v2_zh_mp3_before
        assert project.scope_audio_export_path('en', '2', current=True) == v2_en_merged
        assert project.scope_audio_export_path('zh', '2', current=True) == v2_zh_merged
        assert chapter_has_complete_translation(project, ch2, 'en')
        assert chapter_has_complete_translation(project, ch2, 'zh')

        # Volume 1 unaffected VI stays 100% ready!
        assert project.audio_current(ch1.id, 'vi')
        assert project.scope_audio_export_path('vi', 'all', current=True) is not None

        # Running whole-book English plan translates ONLY Volume 1 via AI (0 AI calls on Volume 2!).
        chat.calls.clear()
        translate_book(project, chat, lambda _: None, lambda: False, version='en')
        trans_chapters = [payload['chapter'] for kind, _, payload in chat.calls if kind == 'script_translation']
        assert trans_chapters == ['Vol 1 Ch 1']
        assert (project.spans(ch1.id, 'en')[0].translation or '').startswith('EN-US[T1]:')
        assert project.spans(ch2.id, 'en')[0].translation == ch2.text
        assert project.audio_current(ch2.id, 'en')


def test_source_language_correction_preserves_edited_original_as_stale_and_clears_local_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When leaving original mode on a chapter with a preexisting manual edit (even pre-source_copy),
    the manual edit survives marked stale=1 for review while the local source-copy generated text is cleared."""
    tts, _ = _install_tts(tmp_path, monkeypatch)
    chat = _FakeChat()
    with _new_project(
        tmp_path,
        [('Ch 1', 'First original line. Second original line.')],
        name='edited-origin-trans',
    ) as project:
        record_volume_source_language(project, 1, 'en', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        analyze_book(project, chat, lambda _: None, lambda: False, version='en')
        translate_book(project, None, lambda _: None, lambda: False, version='en')
        assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version='en')
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='en')
        merge_export(project, lambda _: None, lambda: False, version='en')

        ch = project.chapters()[0]
        en_spans = project.spans(ch.id, 'en')
        assert len(en_spans) == 2
        # Simulate a legacy manual edit on span 0 while EN was original (no translation_origins rows).
        with project.db:
            project.db.execute(
                "UPDATE translations SET edited=? WHERE span=? AND language='en'",
                ('Legacy manual EN note.', en_spans[0].id),
            )
            project.db.execute("DELETE FROM translation_origins WHERE language='en'")

        record_volume_source_language(project, 1, 'zh', origin='manual')

        row0 = project.db.execute(
            "SELECT generated, edited, stale FROM translations WHERE span=? AND language='en'",
            (en_spans[0].id,),
        ).fetchone()
        assert row0 == (None, 'Legacy manual EN note.', 1)
        origin0 = project.db.execute(
            "SELECT origin FROM translation_origins WHERE span=? AND language='en'",
            (en_spans[0].id,),
        ).fetchone()
        assert origin0 is None
        row1 = project.db.execute(
            "SELECT generated, edited, stale FROM translations WHERE span=? AND language='en'",
            (en_spans[1].id,),
        ).fetchone()
        assert row1 is None
        assert not chapter_has_complete_translation(project, ch, 'en')
        with pytest.raises(ValueError):
            project.accept_generated_translation(en_spans[0].id, 'en')
        assert edition_exports.resolve_previous_export(project, 'en', None) is not None


def test_extended_canonical_editions_normalization_validation_and_engine_preferences(
    tmp_path: Path,
) -> None:
    expected = (
        'vi', 'en', 'zh',
        'ja', 'ko', 'fr', 'de', 'es', 'it', 'pt', 'ru', 'hi', 'th', 'id',
    )
    assert CANONICAL_EDITION_LANGUAGES == expected
    # Non-vi canonical editions are derived from the authoritative eSpeak NG spec.
    espeak_primaries = tuple(primary_language_code(tag) for tag in espeak_spec.ESPEAK_SUPPORTED_LANGUAGES)
    assert CANONICAL_EDITION_LANGUAGES == ('vi', *espeak_primaries)

    # Primary codes, existing aliases, and validated region/script variants normalize cleanly.
    valid_cases: dict[str, str] = {
        'vi': 'vi', 'vi-VN': 'vi', 'vi_VN': 'vi', 'vie': 'vi',
        'en': 'en', 'en-US': 'en', 'en-GB': 'en', 'en-AU': 'en', 'en_CA': 'en', 'eng': 'en',
        'zh': 'zh', 'zh-CN': 'zh', 'zh-Hans': 'zh', 'zh-Hant': 'zh', 'zh-Hant-TW': 'zh',
        'zh-SG': 'zh', 'zh-TW': 'zh', 'zh-HK': 'zh', 'cmn': 'zh', 'zho': 'zh', 'chi': 'zh',
        'ja': 'ja', 'ja-JP': 'ja', 'ja_JP': 'ja', 'ja-Jpan': 'ja', 'ja-Jpan-JP': 'ja', 'jpn': 'ja',
        'ko': 'ko', 'ko-KR': 'ko', 'ko-Kore': 'ko', 'ko-Kore-KR': 'ko', 'kor': 'ko',
        'fr': 'fr', 'fr-FR': 'fr', 'fr_CA': 'fr', 'fr-BE': 'fr', 'fr-CH': 'fr', 'fra': 'fr', 'fre': 'fr',
        'de': 'de', 'de-DE': 'de', 'de-AT': 'de', 'de-CH': 'de', 'deu': 'de', 'ger': 'de',
        'es': 'es', 'es-ES': 'es', 'es-419': 'es', 'es-MX': 'es', 'es-AR': 'es', 'spa': 'es',
        'it': 'it', 'it-IT': 'it', 'it-CH': 'it', 'ita': 'it',
        'pt': 'pt', 'pt-PT': 'pt', 'pt-BR': 'pt', 'pt_BR': 'pt', 'por': 'pt',
        'ru': 'ru', 'ru-RU': 'ru', 'ru-Cyrl': 'ru', 'ru-Cyrl-RU': 'ru', 'rus': 'ru',
        'hi': 'hi', 'hi-IN': 'hi', 'hi-Deva': 'hi', 'hi-Deva-IN': 'hi', 'hin': 'hi',
        'th': 'th', 'th-TH': 'th', 'th-Thai': 'th', 'th-Thai-TH': 'th', 'tha': 'th',
        'id': 'id', 'id-ID': 'id', 'ind': 'id',
    }
    for raw, want in valid_cases.items():
        assert normalize_edition_language(raw) == want
        assert is_supported_edition(raw) is True
        assert primary_language_code(raw) == want
        assert normalize_source_language(raw) == want
        assert is_original_language(raw, want) is True

    # Malformed, path-traversal, control-char, unknown, and invalid-subtag inputs are rejected.
    invalid_cases: list[object] = [
        None, 123, '', '   ', 'original', 'other', 'und', 'unknown',
        'nl', 'ar', 'pl', 'sv', 'xx', 'zz', 'in', 'jp',
        '../vi', '../ja', 'ja/../en', 'fr/FR', 'fr\\FR', '/etc/passwd',
        'fr--FR', '-fr', 'fr-', 'fr-###', 'ja_bad!', 'vi\x00', 'fr\n', 'fr\r\n', '\tja',
        'fr-bogus', 'ja-999', 'en-foo', 'pt-zz', 'hi-extra-subtag',
    ]
    for bad in invalid_cases:
        with pytest.raises(ValueError):
            normalize_edition_language(bad)
        assert is_supported_edition(bad if isinstance(bad, str) else None) is False

    # Valid non-canonical source languages remain accepted by normalize_source_language.
    assert normalize_source_language('nl-NL') == 'nl'
    assert normalize_source_language('ar-SA') == 'ar'

    # Existing vi/en/zh engine preferences stay preserved; new 11 targets prefer eSpeak then OmniVoice
    # backed directly by tts_manifests.ENGINE_SPECS['espeak'].
    assert preferred_engines_for_language('vi') == ('vieneu', 'omnivoice')
    assert preferred_engines_for_language('en') == ('kokoro', 'espeak', 'omnivoice', 'supertonic')
    assert preferred_engines_for_language('zh') == ('kokoro', 'espeak', 'omnivoice')
    assert preferred_engines_for_language('nl') == ('omnivoice',)

    new_eleven = ('ja', 'ko', 'fr', 'de', 'es', 'it', 'pt', 'ru', 'hi', 'th', 'id')
    espeak_manifest_primaries = {
        primary_language_code(tag) for tag in tts_manifests.ENGINE_SPECS['espeak'].languages
    }
    assert set(new_eleven) <= espeak_manifest_primaries
    for lang in new_eleven:
        assert preferred_engines_for_language(lang) == ('espeak', 'omnivoice')
        assert engine_supports_language('espeak', lang) is True
        assert engine_supports_language('omnivoice', lang) is True
        assert engine_supports_language('vieneu', lang) is False
        assert engine_supports_language('kokoro', lang) is False
        assert engine_supports_language('supertonic', lang) is False
    assert preferred_engines_for_language('fr-FR') == ('espeak', 'omnivoice')
    assert preferred_engines_for_language('pt-BR') == ('espeak', 'omnivoice')
    assert engine_supports_language('espeak', 'vi') is False
    assert engine_supports_language('espeak', '../ja') is False

    with _new_project(tmp_path, [('Ch 1', 'Hello world.')], name='ed-prefs') as project:
        assert selected_edition_language(project) == 'vi'
        assert set_selected_edition_language(project, 'fr-FR') == 'fr'
        assert selected_edition_language(project) == 'fr'
        assert set_edition_tts_engine_override(project, 'fr-FR', 'espeak') == 'espeak'
        assert edition_tts_engine_override(project, 'fr') == 'espeak'
        assert edition_tts_engine_override(project, 'fr-FR') == 'espeak'
        assert set_edition_tts_engine_override(project, 'ja-JP', 'omnivoice') == 'omnivoice'
        assert edition_tts_engine_override(project, 'ja') == 'omnivoice'
        for bad_engine in ('vieneu', 'kokoro', 'supertonic'):
            with pytest.raises(ValueError):
                set_edition_tts_engine_override(project, 'ja', bad_engine)
        with pytest.raises(ValueError):
            set_selected_edition_language(project, '../ja')


def test_both_ai_translation_paths_direct_latin_and_non_latin_targets_and_keep_vi_specifics_scoped(
    tmp_path: Path,
) -> None:
    expected_markers: dict[str, tuple[str, ...]] = {
        'ja': ('Japanese', '日本語', '(ja)', 'text_vi'),
        'ko': ('Korean', '한국어', '(ko)', 'text_vi'),
        'fr': ('French', 'français', '(fr)', 'text_vi'),
        'de': ('German', 'Deutsch', '(de)', 'text_vi'),
        'es': ('Spanish', 'español', '(es)', 'text_vi'),
        'it': ('Italian', 'italiano', '(it)', 'text_vi'),
        'pt': ('Portuguese', 'português', '(pt)', 'text_vi'),
        'ru': ('Russian', 'русский', '(ru)', 'text_vi'),
        'hi': ('Hindi', 'हिन्दी', '(hi)', 'text_vi'),
        'th': ('Thai', 'ภาษาไทย', '(th)', 'text_vi'),
        'id': ('Indonesian', 'Bahasa Indonesia', '(id)', 'text_vi'),
    }

    # Check both prompt builders directly across all 14 canonical editions.
    assert _translation_instruction('vi') == _TRANSLATION_INSTRUCTION
    assert _script_wire_instruction('vi') == _SCRIPT_WIRE_INSTRUCTION
    assert 'When translating to Vietnamese (vi):' in _translation_instruction('vi')
    assert 'Vietnamese xưng hô' in _script_wire_instruction('vi')

    for lang in ('en', 'zh', *expected_markers):
        trans_instr = _translation_instruction(lang)
        script_instr = _script_wire_instruction(lang)
        for instr in (trans_instr, script_instr):
            assert 'When translating to Vietnamese' not in instr
            assert 'anh ấy' not in instr
            assert 'không khỏi' not in instr
            assert 'Vietnamese xưng hô' not in instr
            assert 'text_vi' in instr
        if lang in expected_markers:
            for marker in expected_markers[lang]:
                assert marker in trans_instr
                assert marker in script_instr

    # End-to-end Path 1 (Phase-2 script_translation) for Latin ('fr', 'pt') and non-Latin ('ja', 'hi', 'th').
    chat = _FakeChat()
    with _new_project(tmp_path, [('Ch 1', 'The rain fell quietly over the harbor.')], name='prompts-p1') as project:
        record_volume_source_language(project, 1, 'en', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        analyze_book(project, chat, lambda _: None, lambda: False, version='en')
        for target in ('vi', 'en', 'zh', 'fr', 'pt', 'ja', 'hi', 'th'):
            if target == 'en':
                continue
            translate_book(project, chat, lambda _: None, lambda: False, version=target)

        trans_calls = {
            payload['target_language']: (instruction, payload)
            for kind, instruction, payload in chat.calls
            if kind == 'script_translation'
        }
        assert set(trans_calls) == {'vi', 'zh', 'fr', 'pt', 'ja', 'hi', 'th'}
        assert trans_calls['vi'][0] == _TRANSLATION_INSTRUCTION
        assert trans_calls['vi'][1]['source_language'] == 'en'
        assert 'target_locale' not in trans_calls['vi'][1]
        assert trans_calls['zh'][1]['target_locale'] == 'zh-Hans'
        assert trans_calls['zh'][1]['source_language'] == 'en'
        for target in ('fr', 'pt', 'ja', 'hi', 'th'):
            instr, payload = trans_calls[target]
            assert payload['target_language'] == target
            assert payload['source_language'] == 'en'
            assert 'target_locale' not in payload
            assert 'When translating to Vietnamese' not in instr
            assert 'pivoting through English' in instr
            for marker in expected_markers[target]:
                assert marker in instr

    # Japanese sentence join omits spurious ASCII spaces; Latin/Korean/Hindi/Thai join with a space.
    ja_merged = _translated_result(
        {'translations': [{'id': 1, 'text_vi': '雨が降っていた'}, {'id': 2, 'text_vi': 'のです。'}]},
        {'segments': [{'first': 1, 'last': 2}]},
    )
    assert ja_merged['segments'][0]['text_vi'] == '雨が降っていたのです。'

    fr_merged = _translated_result(
        {'translations': [{'id': 1, 'text_vi': 'Il pleuvait.'}, {'id': 2, 'text_vi': 'Doucement.'}]},
        {'segments': [{'first': 1, 'last': 2}]},
    )
    assert fr_merged['segments'][0]['text_vi'] == 'Il pleuvait. Doucement.'

    hi_merged = _translated_result(
        {'translations': [{'id': 1, 'text_vi': 'बारिश हो रही थी।'}, {'id': 2, 'text_vi': 'हवा शांत थी।'}]},
        {'segments': [{'first': 1, 'last': 2}]},
    )
    assert hi_merged['segments'][0]['text_vi'] == 'बारिश हो रही थी। हवा शांत थी।'


def test_combined_script_request_path_captures_target_instruction_and_locale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify Path 2 (combined script request in analyze_chapter) passes target-specific instruction and locale."""
    import json

    captured: list[tuple[str, dict[str, Any]]] = []

    def fake_request(
        _project: Any,
        _chapter: Any,
        _chat: Any,
        kind: str,
        _version: str,
        _unit: int,
        _end: int,
        _fp: str,
        payload: dict[str, Any],
        _schema: dict[str, Any],
        instruction: str,
        _parse: Any,
        *_args: Any,
        **_kwargs: Any,
    ) -> dict[str, Any]:
        if kind == 'script':
            captured.append((instruction, payload))
            return {
                'pov_type': 'third_person',
                'pov_character_id': None,
                'segments': [
                    {
                        'first': 1,
                        'last': 1,
                        'type': 'narration',
                        'speaker_id': 'SYS_NARRATOR',
                        'emotion': 'neutral',
                        'text_vi': 'Translated combined line.',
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
        return {'mappings': []}

    monkeypatch.setattr(script_pipeline, '_request', fake_request)

    for target, expected_name, expected_locale in (
        ('fr', 'French', None),
        ('ja', 'Japanese', None),
        ('hi', 'Hindi', None),
        ('en', 'American English', 'en-US'),
        ('zh', 'Mandarin Chinese', 'zh-Hans'),
        ('vi', 'Vietnamese', None),
    ):
        captured.clear()
        chat = _FakeChat()
        with _new_project(tmp_path, [('Ch 1', 'Eine ursprüngliche Zeile.')], name=f'comb-{target}') as project:
            record_volume_source_language(project, 1, 'de', origin='manual')
            project.allow_endpoint(chat.config.base_url)
            ch = project.chapters()[0]
            with project.db:
                project.db.execute(
                    "INSERT OR REPLACE INTO script_chunks(chapter,version,unit,end_offset,fingerprint,state,result) "
                    "VALUES (?,?,?,?,?,'pending',?)",
                    (
                        ch.id,
                        target,
                        0,
                        len(ch.text),
                        'any-fp',
                        json.dumps({'_repair_candidate': {'segments': [{'text_vi': 'draft'}]}, '_repair_attempt': 0}),
                    ),
                )
            assert analyze_chapter(project, ch, chat, version=target) is True
            assert len(captured) == 1
            instr, payload = captured[0]
            assert payload['target_language'] == target
            assert payload['source_language'] == 'de'
            if expected_locale is None:
                assert 'target_locale' not in payload
            else:
                assert payload['target_locale'] == expected_locale
            assert expected_name in instr
            assert 'text_vi' in instr
            if target != 'en':
                assert 'pivoting through English' in instr
            if target == 'vi':
                assert 'Vietnamese xưng hô' in instr
            else:
                assert 'Vietnamese xưng hô' not in instr


def test_new_editions_original_source_copy_zero_ai_and_version_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts, synth_calls = _install_tts(tmp_path, monkeypatch)
    chat = _FakeChat()
    ja_source = '「雨が降っていた。」静かな夜だった。'
    with _new_project(tmp_path, [('第一章', ja_source)], name='ja-orig-iso') as project:
        record_volume_source_language(project, 1, 'ja-JP', origin='manual')
        project.allow_endpoint(chat.config.base_url)

        analyze_book(project, chat, lambda _: None, lambda: False, version='ja')
        assert [k for k, _, _ in chat.calls] == ['script']

        # Original 'ja' materializes locally with zero AI and zero consent.
        with project.db:
            project.db.execute('DELETE FROM consent')
        translate_book(project, None, lambda _: None, lambda: False, version='ja')
        assert [k for k, _, _ in chat.calls] == ['script']

        ch = project.chapters()[0]
        assert ''.join(s.translation or '' for s in project.spans(ch.id, 'ja')) == ja_source
        assert all(s.source_copy for s in project.spans(ch.id, 'ja'))
        validate_chapter(project, ch.id, 'ja')

        # Build isolated 'ja' (original), 'fr' (Latin translation), 'hi' (non-Latin translation), and 'vi' editions.
        project.allow_endpoint(chat.config.base_url)
        for lang in ('ja', 'fr', 'hi', 'vi'):
            translate_book(project, None if lang == 'ja' else chat, lambda _: None, lambda: False, version=lang)
            assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version=lang)
            synthesize_chapters(project, tts, lambda _: None, lambda: False, version=lang)
            merge_export(project, lambda _: None, lambda: False, version=lang)

        assert quick_export_name(project, 'ja') == 'ban-dich.ja.txt'
        assert quick_export_name(project, 'fr') == 'ban-dich.fr.txt'
        assert quick_export_name(project, 'hi') == 'ban-dich.hi.txt'
        assert (project.output_root / 'ban-dich.ja.txt').is_file()
        assert (project.output_root / 'ban-dich.fr.txt').is_file()
        assert (project.output_root / 'ban-dich.hi.txt').is_file()
        assert (project.output_root / 'ban-dich.vi.txt').is_file()

        fr_mp3_before = project.audio_path(ch.id, 'fr').read_bytes()
        hi_mp3_before = project.audio_path(ch.id, 'hi').read_bytes()
        vi_mp3_before = project.audio_path(ch.id, 'vi').read_bytes()
        fr_txt_before = (project.output_root / 'ban-dich.fr.txt').read_text(encoding='utf-8')
        hi_txt_before = (project.output_root / 'ban-dich.hi.txt').read_text(encoding='utf-8')

        # Edit one 'hi' span and regenerate ONLY 'hi': 'ja', 'fr', and 'vi' stay completely untouched.
        hi_span_id = project.spans(ch.id, 'hi')[0].id
        project.set_translation(hi_span_id, 'hi', 'बाहर हल्की बारिश हो रही थी।')
        assert project.audio_current(ch.id, 'ja')
        assert project.audio_current(ch.id, 'fr')
        assert project.audio_current(ch.id, 'vi')
        assert not project.audio_current(ch.id, 'hi')

        synth_calls.clear()
        synthesize_chapters(project, tts, lambda _: None, lambda: False, version='hi')
        hi_merged = merge_export(project, lambda _: None, lambda: False, version='hi')
        assert all(lang == 'hi' for lang, _, _ in synth_calls)
        assert 'बाहर हल्की बारिश हो रही थी।'.encode('utf-8') in hi_merged.read_bytes()
        assert project.audio_path(ch.id, 'fr').read_bytes() == fr_mp3_before
        assert project.audio_path(ch.id, 'vi').read_bytes() == vi_mp3_before
        assert (project.output_root / 'ban-dich.fr.txt').read_text(encoding='utf-8') == fr_txt_before
        assert project.audio_path(ch.id, 'hi').read_bytes() != hi_mp3_before
        assert (project.output_root / 'ban-dich.hi.txt').read_text(encoding='utf-8') != hi_txt_before

        # Source-language correction from 'ja' -> 'fr' purges 'ja' local source copies, archives 'ja' & 'fr'
        # exports as previous, transitions 'fr' to canonical original, and leaves 'vi' & 'hi' untouched.
        record_volume_source_language(project, 1, 'fr-FR', origin='manual')
        assert all(s.translation is None for s in project.spans(ch.id, 'ja'))
        assert not chapter_has_complete_translation(project, ch, 'ja')
        assert not project.audio_current(ch.id, 'ja')
        assert not project.audio_current(ch.id, 'fr')
        assert edition_exports.resolve_previous_export(project, 'ja', None) is not None
        assert edition_exports.resolve_previous_export(project, 'fr', None) is not None
        assert project.audio_current(ch.id, 'vi')
        assert project.audio_current(ch.id, 'hi')

        # Invalid/traversal language codes are rejected across pipeline entrypoints.
        for bad_ver in ('../ja', 'fr/FR', 'hi\\IN', 'ja--jp', ''):
            with pytest.raises(ValueError):
                translate_book(project, chat, lambda _: None, lambda: False, version=bad_ver)
            with pytest.raises(ValueError):
                validate_chapter(project, ch.id, bad_ver)
            with pytest.raises(ValueError):
                quick_export_name(project, bad_ver)


def test_empty_voice_catalog_for_new_language_refuses_cross_language_substitution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tts, _ = _install_tts(tmp_path, monkeypatch)

    class _NoThaiSession:
        def __init__(self, config: local_tts.TtsConfig) -> None:
            self.config = config

        def __enter__(self) -> _NoThaiSession:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def voices(self, language: str) -> list[local_tts.Voice]:
            if language == 'th':
                return []
            return [local_tts.Voice(f'{language}_v1', f'{language.upper()} One', language)]

    monkeypatch.setattr(workflow, 'TtsSession', _NoThaiSession)
    monkeypatch.setattr(backend, 'TtsSession', _NoThaiSession)

    chat = _FakeChat()
    with _new_project(tmp_path, [('Ch 1', 'ฝนตกเบาๆ ในยามค่ำคืน')], name='no-sub-th') as project:
        record_volume_source_language(project, 1, 'th-TH', origin='manual')
        project.allow_endpoint(chat.config.base_url)
        analyze_book(project, chat, lambda _: None, lambda: False, version='th')
        translate_book(project, None, lambda _: None, lambda: False, version='th')

        with pytest.raises(ValueError):
            assign_book_voices(project, tts, lambda _: None, lambda: False, voice_strategy='local', version='th')
        with pytest.raises(ValueError):
            synthesize_chapters(project, tts, lambda _: None, lambda: False, version='th')


def test_direct_non_english_source_to_target_translations_preserve_originals_and_custom_bcp47(
    tmp_path: Path,
) -> None:
    """Books in JA, FR, TH, and custom BCP-47 sources (AR, PL, UK) translate directly into any
    supported output without pivoting through English, carrying confirmed per-volume source_language."""
    pairs = (
        ('ja-fr', 'ja', 'fr', '雨が降っていた。「待って！」彼は叫んだ。静かな夜だった。', 'French'),
        ('fr-ko', 'fr', 'ko', '« Il pleut ! » dit-elle. La nuit était calme.', 'Korean'),
        ('th-id', 'th', 'id', 'ฝนตกเบาๆ ในยามค่ำคืน ถนนทั้งสายเงียบสงบ', 'Indonesian'),
        ('ar-vi', 'ar', 'vi', 'هل تمطر السماء؟ كانت الليلة هادئة.', 'Vietnamese'),
        ('pl-de', 'pl', 'de', 'Deszcz padał cicho. Noc była spokojna.', 'German'),
        ('uk-ja', 'uk', 'ja', 'Тихо йшов дощ. Ніч була спокійною.', 'Japanese'),
    )
    for name, src_lang, tgt_lang, original_text, expected_target_name in pairs:
        chat = _FakeChat()
        with _new_project(tmp_path, [('Ch 1', original_text)], name=name) as project:
            record_volume_source_language(project, 1, src_lang, origin='manual')
            project.allow_endpoint(chat.config.base_url)

            analyze_book(project, chat, lambda _: None, lambda: False, version=tgt_lang)
            translate_book(project, chat, lambda _: None, lambda: False, version=tgt_lang)

            script_calls = [(instr, payload) for kind, instr, payload in chat.calls if kind == 'script']
            trans_calls = [(instr, payload) for kind, instr, payload in chat.calls if kind == 'script_translation']
            assert len(script_calls) == 1
            assert len(trans_calls) == 1

            _script_instr, script_payload = script_calls[0]
            assert script_payload['source_language'] == src_lang
            assert ''.join(s['text'] for s in script_payload['sentences']) == original_text

            trans_instr, trans_payload = trans_calls[0]
            assert trans_payload['source_language'] == src_lang
            assert trans_payload['target_language'] == tgt_lang
            assert ''.join(s['text'] for s in trans_payload['sentences']) == original_text
            assert 'pivoting through English' in trans_instr
            assert expected_target_name in trans_instr

            # Rerunning analyze & translate reuses receipts with 0 extra AI calls.
            calls_before = len(chat.calls)
            analyze_book(project, chat, lambda _: None, lambda: False, version=tgt_lang)
            translate_book(project, chat, lambda _: None, lambda: False, version=tgt_lang)
            assert len(chat.calls) == calls_before


def test_mixed_source_volumes_and_unknown_source_never_invent_english_or_break_receipts(
    tmp_path: Path,
) -> None:
    """Each volume's payload carries its own confirmed source (or omits it when unknown),
    same source==target uses 0 AI calls, and historical paid/manual receipts stay valid."""
    chat = _FakeChat()
    with _new_project(tmp_path, [('Vol 1 Ch 1', '雨が降っていた。')], name='mixed-multi-src') as project:
        for idx, (title, text) in enumerate(
            (
                ('Vol 2 Ch 1', 'هل تمطر السماء؟ كانت الليلة هادئة.'),
                ('Vol 3 Ch 1', 'Il pleuvait doucement sur le port.'),
                ('Vol 4 Ch 1', 'Unlabeled volume text.'),
            ),
            start=2,
        ):
            src = tmp_path / f'mixed-multi-v{idx}.txt'
            src.write_text(text, encoding='utf-8')
            project.append_volume(src, [DraftChapter(title, text)])

        record_volume_source_language(project, 1, 'ja', origin='manual')
        record_volume_source_language(project, 2, 'ar', origin='manual')
        record_volume_source_language(project, 3, 'fr', origin='manual')
        record_volume_source_language(project, 4, None, origin='unknown')
        project.allow_endpoint(chat.config.base_url)

        analyze_book(project, chat, lambda _: None, lambda: False, version='fr')
        script_by_ch = {
            payload['chapter']: payload
            for kind, _, payload in chat.calls
            if kind == 'script'
        }
        assert script_by_ch['Vol 1 Ch 1']['source_language'] == 'ja'
        assert script_by_ch['Vol 2 Ch 1']['source_language'] == 'ar'
        assert script_by_ch['Vol 3 Ch 1']['source_language'] == 'fr'
        assert 'source_language' not in script_by_ch['Vol 4 Ch 1']

        chat.calls.clear()
        translate_book(project, chat, lambda _: None, lambda: False, version='fr')
        trans_by_ch = {
            payload['chapter']: payload
            for kind, _, payload in chat.calls
            if kind == 'script_translation'
        }
        # Vol 3 is fr->fr so 0 AI translation calls; Vol 1, 2, 4 translate via AI with exact per-volume source.
        assert set(trans_by_ch) == {'Vol 1 Ch 1', 'Vol 2 Ch 1', 'Vol 4 Ch 1'}
        assert trans_by_ch['Vol 1 Ch 1']['source_language'] == 'ja'
        assert trans_by_ch['Vol 2 Ch 1']['source_language'] == 'ar'
        assert 'source_language' not in trans_by_ch['Vol 4 Ch 1']

        # Vol 3 materialized exact original French text; Vol 1 & 2 translated cleanly.
        ch1, ch2, ch3, ch4 = project.chapters()
        assert project.spans(ch3.id, 'fr')[0].translation == ch3.text
        assert project.spans(ch3.id, 'fr')[0].source_copy is True
        assert (project.spans(ch1.id, 'fr')[0].translation or '').startswith('FR[T1]:')
        assert (project.spans(ch2.id, 'fr')[0].translation or '').startswith('FR[T1]:')

        # Manual edit + historical paid receipts on Vol 4 survive even after later confirming Vol 4 source='pl'.
        span4_id = project.spans(ch4.id, 'fr')[0].id
        project.set_translation(span4_id, 'fr', 'Édition manuelle conservée.')
        record_volume_source_language(project, 4, 'pl', origin='manual')
        chat.calls.clear()
        translate_book(project, chat, lambda _: None, lambda: False, version='fr')
        assert chat.calls == []
        assert project.spans(ch4.id, 'fr')[0].translation == 'Édition manuelle conservée.'

        # Without endpoint consent, foreign translation fails cleanly while same-language source-copy still works.
        with project.db:
            project.db.execute('DELETE FROM consent')
        with pytest.raises(ValueError):
            translate_book(project, chat, lambda _: None, lambda: False, version='ko')
        translate_book(project, None, lambda _: None, lambda: False, version='fr', volume_id=3)


def test_unicode_sentence_segmentation_and_combining_mark_chunking() -> None:
    """No-space Japanese, Arabic/Hindi Unicode punctuation, German quotes, and Thai combining marks."""
    ja = '雨が降っていた。「待って！」彼は叫んだ。静かな夜だった。'
    ja_sents = [row['text'] for row in sentences.numbered_sentences(ja)]
    assert ''.join(ja_sents) == ja
    assert ja_sents == ['雨が降っていた。', '「待って！」', '彼は叫んだ。', '静かな夜だった。']

    ar = 'هل تمطر السماء؟ كانت الليلة هادئة.'
    ar_sents = [row['text'] for row in sentences.numbered_sentences(ar)]
    assert ''.join(ar_sents) == ar
    assert len(ar_sents) == 2
    assert ar_sents[0].rstrip().endswith('؟')

    hi = 'बारिश हो रही थी। हवा शांत थी।'
    hi_sents = [row['text'] for row in sentences.numbered_sentences(hi)]
    assert ''.join(hi_sents) == hi
    assert len(hi_sents) == 2
    assert hi_sents[0].rstrip().endswith('।')

    de = '„Guten Tag!“ sagte er. Es regnete.'
    de_sents = [row['text'] for row in sentences.numbered_sentences(de)]
    assert ''.join(de_sents) == de
    assert any(s.startswith('„Guten Tag!“') for s in de_sents)

    th = 'ฝนตกเบาๆ ในยามค่ำคืน\n\n"สวัสดีครับ" เขาพูดเบาๆ'
    th_sents = [row['text'] for row in sentences.numbered_sentences(th)]
    assert ''.join(th_sents) == th
    assert len(th_sents) >= 3

    # Long unspaced Thai string with combining marks is never split between a base char and combining mark.
    import unicodedata
    long_thai = 'กั่' * 150
    chunks = [part for _, part in backend._chunks(long_thai, 280)]  # pyright: ignore[reportPrivateUsage]
    assert ''.join(chunks) == long_thai
    assert len(chunks) > 1
    assert all(not unicodedata.category(chunk[0]).startswith('M') for chunk in chunks)
