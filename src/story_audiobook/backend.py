from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from itertools import groupby
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Any
from uuid import uuid4

from .audio import clip_key, encode_chapter, merge_chapters
from .chat_client import ChatClient
from .diagnostics import record_failure
from .exports import format_profile, write_text
from .json_types import is_dict
from .local_tts import (
    TtsConfig, TtsSession, Voice, fast_voice_catalog, model_identity, save_cached_voices,
)
from .reading import has_paragraph_break, pause_target, reading_breaks
from .script_pipeline import prepare_chapter, previous_translation_sample, validate_chapter, voice_role_for_span
from .store import Chapter, Project, language_code

__all__ = ['Runner', 'UncertainError', '_array', '_object', '_digest', '_STR', '_INT', '_VOICE_SCHEMA']


class UncertainError(ValueError):
    pass

_SPEECH_CHUNK = 280




def _object(**properties: dict[str, Any]) -> dict[str, Any]:
    return {'type': 'object', 'properties': properties, 'required': list(properties),
            'additionalProperties': False}


def _array(items: dict[str, Any]) -> dict[str, Any]:
    return {'type': 'array', 'items': items}


_STR = {'type': 'string'}
_INT = {'type': 'integer'}
_VOICE_SCHEMA = _object(assignments=_array(_object(role=_STR, voice=_STR)))


def _chunks(text: str, limit: int) -> Iterator[tuple[int, str]]:
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            middle = start + limit // 2
            for boundary in ('\n', '。', '！', '？', '. ', ' '):
                cut = text.rfind(boundary, middle, end)
                if cut != -1:
                    end = cut + len(boundary)
                    break
        yield start, text[start:end]
        start = end


def _speech_parts(text: str, breaks: set[int]) -> Iterator[tuple[int, int, str]]:
    start = 0
    last_word_end = len(text.rstrip())
    for end in sorted({end for end in breaks if end < last_word_end} | {len(text)}):
        while end < len(text) and text[end].isspace():
            end += 1
        for offset, part in _chunks(text[start:end], _SPEECH_CHUNK):
            if any(char.isalnum() for char in part):
                lo = start + offset
                yield lo, lo + len(part.rstrip()), part
        start = end


def _digest(*values: object) -> str:
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()




def _language_for_role(version: str, original_language: str) -> str:
    return language_code(original_language) if version == 'original' else language_code(version)




class Runner:
    def __init__(self, project: Project):
        self.project = project

    def chapter_state(self, chapter: int, kind: str, version: str, state: str) -> None:
        with self.project.script_transaction():
            self.project.db.execute('INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)',
                                    (chapter, kind, version, state))



    @staticmethod
    def emotion_voices(catalog: list[Voice]) -> dict[tuple[str, str], str]:
        return {(voice.base_voice_id, voice.emotion): voice.id for voice in catalog if voice.base_voice_id}

    def audio_chapter(self, chapter: Chapter, version: str, session: TtsSession, identity: str,
                       language: str, voices: set[str], pause: Callable[[], bool], *,
                       progress: Callable[[str], None] | None = None,
                       force: bool = False,
                       emotion_voices: dict[tuple[str, str], str] | None = None) -> bool:
        validate_chapter(self.project, chapter.id, version)
        spans = self.project.spans(chapter.id, '' if version == 'original' else version)
        assignments = self.project.voice_assignments(version, identity.partition(':')[0])
        hints = self.project.reading_pauses(chapter.id, version)
        original_hints = {unit + offset: level for (unit, offset), level in hints.items()} if version == 'original' else {}
        recipes: list[tuple[str, str, str]] = []
        pauses: list[int] = []
        previous: tuple[int, int, str, int, str, str, bool, str | None] | None = None
        missing_emotions: set[tuple[str, str]] = set()
        emotion_task = identity.startswith('omnivoice:') and emotion_voices is not None
        matched_emotions = neutral_fallbacks = base_fallbacks = 0
        if emotion_task and progress is not None:
            progress(f'{chapter.title} · Cảm xúc: đang tự chọn mẫu cho hội thoại…')
        for span in spans:
            if pause():
                return False
            if not span.text.strip():
                continue
            if version == 'original':
                text = span.text
            elif span.translation is None or span.stale:
                raise ValueError(f'{chapter.title}: bản dịch còn thiếu hoặc cần xem lại.')
            else:
                text = span.translation
            role = voice_role_for_span(self.project, span)
            pause_role = 'narrator' if span.role == 'narrator' else role
            assignment = assignments.get(role)
            if assignment is None or assignment[0] != identity or assignment[1] not in voices:
                raise ValueError(f'{chapter.title}: còn vai chưa có giọng hợp lệ cho model và ngôn ngữ này.')
            voice = assignment[1]
            if span.segment_type == 'dialogue' and emotion_task and emotion_voices is not None:
                emotion = (span.emotion or 'neutral').strip().lower()
                selected = emotion_voices.get((voice, emotion))
                neutral = emotion_voices.get((voice, 'neutral'))
                if selected is not None:
                    matched_emotions += 1
                elif neutral is not None:
                    neutral_fallbacks += 1
                else:
                    base_fallbacks += 1
                if selected is None and emotion != 'neutral' and (voice, emotion) not in missing_emotions:
                    missing_emotions.add((voice, emotion))
                    if progress is not None:
                        fallback = 'mẫu neutral' if neutral is not None else 'giọng gốc'
                        progress(f'{chapter.title} · Chưa có mẫu {emotion} cho giọng {voice}; dùng {fallback}.')
                voice = selected or neutral or voice
            breaks = reading_breaks(text)
            source_end = span.start + len(span.text.rstrip())
            for lo, end, part in _speech_parts(text, breaks):
                if previous is not None:
                    prev_span, prev_source_end, prev_text, prev_end, prev_part, prev_role, sentence, level = previous
                    head = lo + len(part) - len(part.lstrip())
                    if prev_span == span.id:
                        paragraph = has_paragraph_break(text[prev_end:head])
                    else:
                        source_start = span.start + len(span.text) - len(span.text.lstrip())
                        paragraph = (has_paragraph_break(chapter.text[prev_source_end:source_start])
                                     or has_paragraph_break(prev_text[prev_end:] + text[:head]))
                    pauses.append(pause_target(prev_part, part, paragraph, prev_role, pause_role, level, sentence=sentence))
                level = (original_hints.get(span.start + end) if version == 'original' else hints.get((span.id, end)))
                previous = (span.id, source_end, text, end, part, pause_role, end in breaks, level)
                recipes.append((clip_key(part, identity, voice, language), part, voice))
        if emotion_task and progress is not None:
            progress(f'{chapter.title} · Cảm xúc: {matched_emotions} đoạn khớp mẫu, '
                     f'{neutral_fallbacks} đoạn dùng neutral, {base_fallbacks} đoạn dùng giọng gốc. '
                     'Giữ nguyên giọng kể và độc thoại nội tâm.')
        fingerprint = _digest('mp3-mono-24k-128k-pause-v1', [key for key, _, _ in recipes], pauses)
        record = self.project.db.execute('SELECT fingerprint FROM audio WHERE chapter=? AND version=?',
                                         (chapter.id, version)).fetchone()
        output = self.project.audio_path(chapter.id, version)
        if force or record != (fingerprint,) or not output.is_file():
            cache = self.project.output_root / 'clips'
            if cache.resolve().parent != self.project.output_root:
                raise ValueError('Thư mục WAV trỏ ra ngoài dự án.')
            cache.mkdir(exist_ok=True)
            clips = [cache / f'{key}.wav' for key, _, _ in recipes]
            batch_size = 8 if identity.partition(':')[0] == 'omnivoice' else 1
            jobs: list[tuple[int, str, str, str, Path]] = []
            seen: set[str] = set()
            for index, ((key, text, voice), clip) in enumerate(zip(recipes, clips), 1):
                if pause():
                    return False
                if (force or not clip.is_file()) and key not in seen:
                    jobs.append((index, key, text, voice, clip))
                    seen.add(key)
            if batch_size > 1:
                jobs.sort(key=lambda item: len(item[2]))

            def flush() -> None:
                temporary = [cache / f'{uuid4().hex}.wav' for _ in pending]
                try:
                    if batch_size > 1:
                        session.synthesize_batch([(text, voice, language, path)
                                                  for (_, _, text, voice, _), path in zip(pending, temporary)])
                    else:
                        _, _, text, voice, _ = pending[0]
                        session.synthesize(text, voice, language, temporary[0])
                    for (_, key, _, _, clip), path in zip(pending, temporary):
                        os.replace(path, clip)
                except Exception as exc:
                    details = getattr(exc, '_tts_diagnostics', {})
                    failed = details.get('batch_index') if is_dict(details) else None
                    position = failed if type(failed) is int and 0 <= failed < len(pending) else 0
                    index, key, text, voice, _ = pending[position]
                    setattr(exc, '_tts_context', {
                        'clip_key': key, 'clip_index': index, 'batch_size': len(pending),
                        'engine': identity.partition(':')[0], 'voice_id': voice,
                        'device': getattr(getattr(session, 'config', None), 'device', None),
                    })
                    record_failure(self.project.root, exc, stage='audio', chapter=chapter.id,
                                   unit=index, text_chars=len(text), reason='TTS clip generation failed')
                    raise
                finally:
                    for path in temporary:
                        path.unlink(missing_ok=True)
            for start in range(0, len(jobs), batch_size):
                if pause():
                    return False
                pending = jobs[start:start + batch_size]
                if progress is not None:
                    progress(f'{chapter.title} · clip {start}/{len(jobs)} cần tạo · batch {len(pending)}')
                flush()
                if progress is not None:
                    progress(f'{chapter.title} · clip {start + len(pending)}/{len(jobs)} cần tạo')
            if pause():
                return False
            if progress is not None:
                progress(f'{chapter.title} · ghép {len(recipes)} clip thành MP3')
            encode_chapter(clips, output, pauses_ms=pauses)
        with self.project.script_transaction():
            self.project.db.execute('INSERT OR REPLACE INTO audio VALUES (?,?,?,1)',
                                    (chapter.id, version, fingerprint))
        cache = self.project.output_root / 'clips'
        if cache.resolve().parent != self.project.output_root:
            raise ValueError('Thư mục WAV trỏ ra ngoài dự án.')
        for key, _, _ in recipes:
            (cache / f'{key}.wav').unlink(missing_ok=True)
        return True

    def merge_audio(self, chapters: list[Chapter], version: str, volume_id: int | None,
                    progress: Callable[[str], None], *, merge: Callable[[list[Path], Path], None] = merge_chapters) -> Path:
        output = self.project.audio_path(chapters[0].id, version).with_name(
            'toan-bo.mp3' if volume_id is None else f'tap-{volume_id:04d}.mp3')
        paths = [self.project.audio_path(c.id, version) for c in chapters]
        progress(f'Đang ghép {len(chapters)} chương thành {output.name}…')
        merge(paths, output)
        stat = output.stat()
        self.project.set_setting(f'audio_export:{version}:{volume_id if volume_id is not None else "all"}',
            json.dumps({'chapters': [[c.id, self.project.db.execute(
                'SELECT fingerprint FROM audio WHERE chapter=? AND version=?', (c.id, version)).fetchone()[0]]
                for c in chapters], 'file': [stat.st_size, stat.st_mtime_ns]}))
        for path in paths:
            path.unlink(missing_ok=True)
        progress(f'Đã xuất MP3: {output}')
        return output

    def analyze_chapters(
        self,
        chapters: list[Chapter],
        chat: ChatClient,
        retry_uncertain: bool | set[tuple[int, str, str, int]] = False,
        pause: Callable[[], bool] = lambda: False,
        progress: Callable[[str], None] = lambda _: None,
        *,
        version: str | None = None,
        before_translate: Callable[[int], None] | None = None,
        run_kind: str = 'analyze',
        run_version: str = '',
    ) -> None:
        from . import registry, volume_prescan
        from .series_context import earlier_background

        selected = sorted((c for c in chapters if c.included and c.text.strip()), key=lambda c: (c.volume_id, c.id))
        active = {cid for cid, in self.project.db.execute('SELECT id FROM active_chapters')}
        if any(c.id not in active for c in selected):
            raise ValueError('Chương không thuộc lượt chạy đang chọn.')
        if not self.project.has_consent(chat.config.base_url):
            raise ValueError('Cần cấp quyền gửi nội dung đến đúng địa chỉ máy chủ trước.')
        target = language_code(version if version is not None else self.project.setting('target_language', 'vi'))
        for volume_id, grouped in groupby(selected, key=lambda c: c.volume_id):
            if pause():
                return
            jobs = list(grouped)
            if not volume_prescan.eligible(self.project, volume_id):
                self._run_chapters(
                    jobs, run_kind, run_version, pause, progress,
                    lambda c: prepare_chapter(self.project, c, chat, version=target,
                        retry_uncertain=retry_uncertain, pause=pause, progress=progress),
                )
                if pause() or any(self.project.status(c.id, run_kind, run_version) != 'done' for c in jobs):
                    return
                continue
            if not volume_prescan.prescan_volume(self.project, volume_id, chat,
                    retry_uncertain=retry_uncertain, pause=pause, progress=progress) or pause():
                return
            if before_translate is not None:
                before_translate(volume_id)
            if pause():
                return
            try:
                concurrency = max(1, min(8, int(self.project.setting('chapter_concurrency', '3'))))
            except ValueError as exc:
                raise ValueError('Số chương chạy đồng thời phải là số nguyên từ 1 đến 8.') from exc
            with self.project.script_transaction():
                earlier = {cid for cid, in self.project.db.execute(
                    'SELECT id FROM active_chapters WHERE volume_id<?', (volume_id,))}
                povs = {cid: volume_prescan.chapter_pov(self.project, cid)
                        for cid, in self.project.db.execute(
                            'SELECT id FROM active_chapters WHERE volume_id=?', (volume_id,))}
                context: dict[str, Any] = {
                    'registry': [{key: row[key] for key in ('id', 'canonical_name', 'aliases', 'gender', 'traits')}
                                 for row in registry.registry(self.project, target)],
                    'background': earlier_background(self.project, volume_id),
                    'facts': [{'chapter': cid, 'title': title, 'kind': kind, 'claim': claim,
                               'quote': quote, 'provenance': provenance}
                              for cid, title, _, kind, claim, quote, provenance in self.project.fact_rows()
                              if cid in earlier],
                    'chapter_povs': povs,
                    'glossary': self.project.glossary(target),
                    'style_guide': self.project.setting('translation_style').strip(),
                    'previous_translation_sample': previous_translation_sample(
                        self.project, target, volume_id=volume_id),
                    'prior_pov_character_ids': sorted({row[0] for row in self.project.db.execute('''
                        SELECT DISTINCT s.pov_character_id FROM spans s JOIN active_chapters c ON c.id=s.chapter
                        WHERE c.volume_id<? AND s.pov_type='first_person' AND s.pov_character_id IS NOT NULL''',
                        (volume_id,))} | {pov['pov_character_id'] for pov in povs.values()
                                         if pov and pov['pov_character_id'] is not None}),
                }
            if not self._run_parallel_chapters(jobs, chat, target, concurrency, context,
                                               retry_uncertain, pause, progress,
                                               run_kind=run_kind, run_version=run_version):
                return

    def _run_parallel_chapters(
        self, chapters: list[Chapter], chat: ChatClient, version: str, concurrency: int, context: dict[str, Any],
        retry_uncertain: bool | set[tuple[int, str, str, int]], pause: Callable[[], bool],
        progress: Callable[[str], None], *, run_kind: str = 'analyze', run_version: str = '',
    ) -> bool:
        stopped = Event()

        def stop_check() -> bool:
            return stopped.is_set() or pause()

        def process(chapter: Chapter) -> bool:
            try:
                with self.project.open_worker() as worker:
                    runner = Runner(worker)
                    if stop_check():
                        stopped.set()
                        return False
                    runner.chapter_state(chapter.id, run_kind, run_version, 'running')
                    started = monotonic()
                    try:
                        done = prepare_chapter(worker, chapter, chat, version=version, context=context,
                            retry_uncertain=retry_uncertain, pause=pause, progress=progress)
                    except UncertainError:
                        stopped.set()
                        runner.chapter_state(chapter.id, run_kind, run_version, 'pending')
                        raise
                    except Exception as exc:
                        stopped.set()
                        record_failure(worker.root, exc, stage=run_kind, chapter=chapter.id, started=started)
                        runner.chapter_state(chapter.id, run_kind, run_version, 'failed')
                        raise
                    runner.chapter_state(chapter.id, run_kind, run_version, 'done' if done else 'pending')
                    if not done:
                        stopped.set()
                    return done
            except BaseException:
                stopped.set()
                raise

        pending = iter(enumerate(chapters, 1))
        first_error: BaseException | None = None
        with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix='chapter') as executor:
            active: set[Future[bool]] = set()

            def enqueue() -> bool:
                if stopped.is_set() or pause():
                    stopped.set()
                    return False
                job = next(pending, None)
                if job is None:
                    return False
                index, chapter = job
                progress(f'{index}/{len(chapters)} · {chapter.title}')
                active.add(executor.submit(process, chapter))
                return True

            for _ in range(concurrency):
                if not enqueue():
                    break
            while active:
                finished, active = wait(active, return_when=FIRST_COMPLETED)
                for future in finished:
                    try:
                        if not future.result():
                            stopped.set()
                    except BaseException as exc:
                        stopped.set()
                        if first_error is None:
                            first_error = exc
                while len(active) < concurrency and enqueue():
                    pass
        if first_error is not None:
            raise first_error
        return not stopped.is_set() and not pause()

    def run(self, kind: str, version: str, chapter: int | None, *, chat: ChatClient | None = None,
            tts: TtsConfig | None = None, language: str = '',
            retry_uncertain: bool | set[tuple[int, str, str, int]] = False,
            pause: Callable[[], bool] = lambda: False, progress: Callable[[str], None] = lambda _: None) -> None:
        if kind not in {'analyze', 'translate', 'audio'}:
            raise ValueError('Tác vụ không hợp lệ.')
        if kind == 'analyze':
            version = ''
        elif kind != 'audio' or version != 'original':
            version = language_code(version)
        if chapter is None and self.project.setting('goal_mode') != '1' and not self.project.approved(kind, version):
            raise ValueError('Duyệt chương mẫu của tác vụ này trước khi chạy hàng loạt.')
        chapters = [c for c in self.project.chapters() if c.included and c.text.strip()
                    and (chapter is None or c.id == chapter)]
        if not chapters:
            raise ValueError('Không có chương được chọn để chạy.')
        if kind == 'audio':
            if tts is None:
                raise ValueError('Chọn model và runtime TTS trước.')
            for c in chapters:
                validate_chapter(self.project, c.id, version)
            output = self.project.audio_path(chapters[0].id, version).with_name('toan-bo.mp3')
            reading_language = _language_for_role(version, language or self.project.setting('source_language', 'en'))
            identity = model_identity(tts)
            with TtsSession(tts) as session:
                entries = session.voices(reading_language)
                catalog = {v.id for v in entries}
                emotions = self.emotion_voices(entries) if tts.engine == 'omnivoice' else {}
                if not catalog:
                    raise ValueError('Model này không có giọng đã khai báo cho ngôn ngữ đọc.')
                assignments = self.project.voice_assignments(version, tts.engine)
                if (chapter is None and all(model == identity and voice in catalog
                                            for model, voice, _ in assignments.values())
                        and all(self.project.audio_export_path(c.id, version, current=True) == output for c in chapters)):
                    progress(f'MP3 đã có: {output}')
                    return

                def process_audio(c: Chapter) -> bool:
                    return self.audio_chapter(c, version, session, identity, reading_language, catalog, pause,
                                               progress=progress, emotion_voices=emotions)

                self._run_chapters(chapters, kind, version, pause, progress, process_audio)
                if chapter is None and not pause():
                    self.merge_audio(chapters, version, None, progress)
            return
        if chat is None or not self.project.has_consent(chat.config.base_url):
            raise ValueError('Cần cấp quyền gửi nội dung đến đúng địa chỉ máy chủ trước.')
        self.analyze_chapters(chapters, chat, retry_uncertain, pause, progress,
                              version=None if kind == 'analyze' else version)

    def _run_chapters(self, chapters: list[Chapter], kind: str, version: str,
                      pause: Callable[[], bool], progress: Callable[[str], None],
                      process: Callable[[Chapter], bool]) -> None:
        failures: list[tuple[str, Exception]] = []
        for index, chapter in enumerate(chapters, 1):
            if pause():
                return
            progress(f'{index}/{len(chapters)} · {chapter.title}')
            self.chapter_state(chapter.id, kind, version, 'running')
            started = monotonic()
            try:
                done = process(chapter)
                self.chapter_state(chapter.id, kind, version, 'done' if done else 'pending')
                if not done:
                    return
            except UncertainError:
                self.chapter_state(chapter.id, kind, version, 'pending')
                raise
            except Exception as exc:
                record_failure(self.project.root, exc, stage=kind, chapter=chapter.id, started=started)
                if not isinstance(exc, (OSError, RuntimeError, ValueError)):
                    raise
                self.chapter_state(chapter.id, kind, version, 'failed')
                if kind != 'audio' or len(chapters) == 1:
                    raise
                failures.append((f'{chapter.title}: {exc}', exc))
        if failures:
            details = '\n'.join(detail for detail, _ in failures[:8])
            raise ValueError(f'{len(failures)} chương chưa hoàn tất.\n{details}') from failures[0][1]

    def _used_roles(self) -> dict[str, str]:
        from .workflow import voice_roles

        return voice_roles(self.project)

    def propose_voices(self, version: str, tts: TtsConfig, language: str, *,
                       chat: ChatClient | None = None,
                       retry_uncertain: bool = False,
                       pause: Callable[[], bool] = lambda: False,
                       progress: Callable[[str], None] = lambda _: None,
                       voice_cache_path: Path | None = None) -> list[Voice]:
        from .voice_selection import propose_voices as _propose_voices

        reading_language = _language_for_role(version, language)
        identity = model_identity(tts)
        catalog = fast_voice_catalog(tts, reading_language, cache_path=voice_cache_path)
        if catalog is None:
            with TtsSession(tts) as session:
                catalog = session.voices(reading_language)
            save_cached_voices(voice_cache_path, tts, reading_language, catalog)
        _propose_voices(
            self.project,
            version,
            identity,
            catalog,
            self._used_roles(),
            language=reading_language,
            chat=chat,
            retry_uncertain=retry_uncertain,
            pause=pause,
            progress=progress,
        )
        return catalog

    def audio_collisions(self, version: str, engine: str) -> list[str]:
        groups: dict[tuple[str, str], list[str]] = {}
        role_names = self._used_roles()
        used = {voice_role_for_span(self.project, s) for chapter in self.project.chapters() if chapter.included
                for s in self.project.spans(chapter.id) if s.text.strip()}
        for role, (model, voice, _) in self.project.voice_assignments(version, engine).items():
            if role in used and role in role_names:
                groups.setdefault((model, voice), []).append(role_names[role])
        return [', '.join(names) for names in groups.values() if len(names) > 1]

    def export_profile(self, path: Path) -> None:
        write_text(path, format_profile(self.project.facts(), [(name, aliases) for _, name, aliases
                                                               in self.project.characters()]))

    def export_translation(self, version: str, path: Path, allow_partial: bool = False) -> None:
        version = language_code(version)
        chunks: list[str] = []
        missing: list[str] = []
        for chapter in self.project.chapters():
            if not chapter.included:
                continue
            cursor = 0
            incomplete = False
            text: list[str] = []
            for span in self.project.spans(chapter.id, version):
                if span.start != cursor:
                    text.append('[Thiếu đoạn]\n')
                    incomplete = True
                cursor = span.end
                if not span.text.strip():
                    text.append(span.text)
                elif span.translation is None or span.stale:
                    text.append('[Còn thiếu hoặc cần xem lại]\n')
                    incomplete = True
                else:
                    prefix = re.match(r'^\s*', span.text)
                    suffix = re.search(r'\s*$', span.text)
                    assert prefix is not None and suffix is not None
                    text.append(prefix[0] + span.translation.strip() + suffix[0])
            if cursor != len(chapter.text):
                text.append('[Thiếu đoạn]\n')
                incomplete = True
            if incomplete:
                missing.append(chapter.title)
            chunks.append(chapter.title + '\n\n' + ''.join(text))
        if not chunks:
            raise ValueError('Chưa nhập chương nào để xuất.')
        if missing and not allow_partial:
            raise ValueError('Bản dịch còn thiếu hoặc cần xem lại: ' + ', '.join(missing))
        header = 'BẢN DỊCH CHƯA HOÀN TẤT\n\n' if missing else ''
        write_text(path, header + '\n\n'.join(chunks) + '\n')
