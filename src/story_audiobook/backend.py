from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from .audio import clip_key, encode_chapter
from .chat_client import ChatClient
from .diagnostics import record_failure
from .exports import format_profile, write_text
from .local_tts import TtsConfig, TtsSession, model_identity
from .reading import has_paragraph_break, pause_target, reading_breaks
from .script_pipeline import prepare_chapter, validate_chapter, voice_role_for_span
from .store import Chapter, Project, language_code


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
            if part.strip():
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

    def _chapter_state(self, chapter: int, kind: str, version: str, state: str) -> None:
        with self.project.db:
            self.project.db.execute('INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)',
                                    (chapter, kind, version, state))



    def _audio_chapter(self, chapter: Chapter, version: str, session: TtsSession, identity: str,
                       language: str, voices: set[str], pause: Callable[[], bool], *,
                       progress: Callable[[str], None] | None = None,
                       force: bool = False) -> bool:
        validate_chapter(self.project, chapter.id, version)
        spans = self.project.spans(chapter.id, '' if version == 'original' else version)
        assignments = self.project.voice_assignments(version, identity.partition(':')[0])
        hints = self.project.reading_pauses(chapter.id, version)
        original_hints = {unit + offset: level for (unit, offset), level in hints.items()} if version == 'original' else {}
        recipes: list[tuple[str, str, str]] = []
        pauses: list[int] = []
        previous: tuple[int, int, str, int, str, str, bool, str | None] | None = None
        for span in spans:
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
        fingerprint = _digest('mp3-mono-24k-128k-pause-v1', [key for key, _, _ in recipes], pauses)
        record = self.project.db.execute('SELECT fingerprint FROM audio WHERE chapter=? AND version=?',
                                         (chapter.id, version)).fetchone()
        output = self.project.audio_path(chapter.id, version)
        if force or record != (fingerprint,) or not output.is_file():
            cache = self.project.root / 'clips'
            if cache.resolve().parent != self.project.root:
                raise ValueError('Thư mục WAV trỏ ra ngoài dự án.')
            cache.mkdir(exist_ok=True)
            clips = []
            last_report = float('-inf')
            for index, (key, text, voice) in enumerate(recipes, 1):
                if pause():
                    return False
                clip = cache / f'{key}.wav'
                if force or not clip.is_file():
                    temporary = cache / f'{uuid4().hex}.wav'
                    try:
                        session.synthesize(text, voice, language, temporary)
                        os.replace(temporary, clip)
                    finally:
                        temporary.unlink(missing_ok=True)
                    if progress is not None and (monotonic() - last_report >= 5 or index == len(recipes)):
                        last_report = monotonic()
                        progress(f'{chapter.title} · clip {index}/{len(recipes)}')
                clips.append(clip)
            if pause():
                return False
            if progress is not None:
                progress(f'{chapter.title} · ghép {len(recipes)} clip thành MP3')
            encode_chapter(clips, output, pauses_ms=pauses)
        with self.project.db:
            self.project.db.execute('INSERT OR REPLACE INTO audio VALUES (?,?,?,1)',
                                    (chapter.id, version, fingerprint))
        return True

    def analyze_chapters(
        self,
        chapters: list[Chapter],
        chat: ChatClient,
        retry_uncertain: bool | set[tuple[int, str, str, int]] = False,
        pause: Callable[[], bool] = lambda: False,
        progress: Callable[[str], None] = lambda _: None,
    ) -> None:
        selected = sorted((c for c in chapters if c.included and c.text.strip()), key=lambda c: (c.volume_id, c.id))
        active = {cid for cid, in self.project.db.execute('SELECT id FROM active_chapters')}
        if any(c.id not in active for c in selected):
            raise ValueError('Chương không thuộc lượt chạy đang chọn.')
        if not self.project.has_consent(chat.config.base_url):
            raise ValueError('Cần cấp quyền gửi nội dung đến đúng địa chỉ máy chủ trước.')
        self._run_chapters(
            selected, 'analyze', '', pause, progress,
            lambda c: prepare_chapter(self.project, c, chat, version=self.project.setting('target_language', 'vi'),
                                      retry_uncertain=retry_uncertain, pause=pause, progress=progress),
        )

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
            reading_language = _language_for_role(version, language or self.project.setting('source_language', 'en'))
            identity = model_identity(tts)
            with TtsSession(tts) as session:
                catalog = {v.id for v in session.voices(reading_language)}
                if not catalog:
                    raise ValueError('Model này không có giọng đã khai báo cho ngôn ngữ đọc.')

                def process_audio(c: Chapter) -> bool:
                    return self._audio_chapter(c, version, session, identity, reading_language, catalog, pause,
                                               progress=progress)

                self._run_chapters(chapters, kind, version, pause, progress, process_audio)
            return
        if chat is None or not self.project.has_consent(chat.config.base_url):
            raise ValueError('Cần cấp quyền gửi nội dung đến đúng địa chỉ máy chủ trước.')
        if kind == 'analyze':
            self.analyze_chapters(chapters, chat, retry_uncertain, pause, progress)
            return
        client = chat

        def process(c: Chapter) -> bool:
            return prepare_chapter(self.project, c, client, version=version or 'vi',
                                   retry_uncertain=retry_uncertain, pause=pause, progress=progress)

        self._run_chapters(chapters, kind, version, pause, progress, process)

    def _run_chapters(self, chapters: list[Chapter], kind: str, version: str,
                      pause: Callable[[], bool], progress: Callable[[str], None],
                      process: Callable[[Chapter], bool]) -> None:
        failures: list[tuple[str, Exception]] = []
        for index, chapter in enumerate(chapters, 1):
            if pause():
                return
            progress(f'{index}/{len(chapters)} · {chapter.title}')
            self._chapter_state(chapter.id, kind, version, 'running')
            started = monotonic()
            try:
                done = process(chapter)
                self._chapter_state(chapter.id, kind, version, 'done' if done else 'pending')
                if not done:
                    return
            except UncertainError:
                self._chapter_state(chapter.id, kind, version, 'pending')
                raise
            except Exception as exc:
                record_failure(self.project.root, exc, stage=kind, chapter=chapter.id, started=started)
                if not isinstance(exc, (OSError, RuntimeError, ValueError)):
                    raise
                self._chapter_state(chapter.id, kind, version, 'failed')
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
                       progress: Callable[[str], None] = lambda _: None) -> None:
        from .voice_selection import propose_voices as _propose_voices

        reading_language = _language_for_role(version, language)
        identity = model_identity(tts)
        with TtsSession(tts) as session:
            catalog = session.voices(reading_language)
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
        chunks = []
        missing = []
        for chapter in self.project.chapters():
            if not chapter.included:
                continue
            cursor = 0
            incomplete = False
            text = []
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
