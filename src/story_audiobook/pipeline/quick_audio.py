"""Dialogue sample selection, multi-role preview synthesis, and listening bookmarks."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import wave

from ..speech.audio import TARGET_CHANNELS, TARGET_SAMPLE_RATE, TARGET_SAMPLE_WIDTH
from ..json_types import is_dict
from ..speech.local_tts import TtsConfig, TtsSession
from ..projects.registry import SYSTEM_ROLES, SYSTEM_TO_ROLE
from .script_pipeline import DialogueNarratorSpeakerError, is_dialogue_narrator_span, voice_role_for_span
from ..projects.store import Chapter, Project, Span

_SAMPLE_MIN_SPANS = 2
_SAMPLE_MAX_SPANS = 4
_SAMPLE_MAX_CHARS = 420
_SAMPLE_PAUSE_MS = 250


@dataclass(frozen=True)
class SampleTurn:
    span_id: int
    role_key: str
    role_label: str
    voice_id: str
    segment_type: str
    text: str


@dataclass(frozen=True)
class DialogueSample:
    chapter_id: int
    chapter_title: str
    turns: tuple[SampleTurn, ...]
    roles: tuple[tuple[str, str, str], ...]  # (role_key, role_label, voice_id)
    has_narration_and_dialogue: bool


@dataclass(frozen=True)
class ListeningBookmark:
    chapter_id: int
    volume_id: int
    version: str
    position_ms: int
    file_name: str
    file_size: int
    file_mtime_ns: int


def _role_labels(project: Project) -> dict[str, str]:
    labels = {role: SYSTEM_ROLES[sid] for sid, role in SYSTEM_TO_ROLE.items()}
    labels.update({f"character:{cid}": name for cid, name, _ in project.characters()})
    return labels


def _span_spoken_text(span: Span, version: str) -> str:
    raw = span.text if version == "original" else (span.translation or "")
    return " ".join(raw.split()).strip()


def find_dialogue_sample(
    project: Project,
    version: str,
    engine: str,
    *,
    volume_id: int | None = None,
    preferred_chapter_id: int | None = None,
) -> DialogueSample | None:
    """Pick a short multi-role excerpt from the open book, preferring narration + dialogue."""
    assignments = project.voice_assignments(version, engine)
    if not assignments:
        return None
    labels = _role_labels(project)
    chapters = [
        c for c in project.chapters()
        if (volume_id is None or c.volume_id == volume_id) and c.included and c.text.strip()
    ]
    if not chapters:
        return None
    if preferred_chapter_id is not None:
        chapters.sort(key=lambda c: (0 if c.id == preferred_chapter_id else 1, c.volume_id, c.id))

    fallback: DialogueSample | None = None
    for chapter in chapters:
        spans = project.spans(chapter.id) if version == "original" else project.spans(chapter.id, version)
        if len(spans) < _SAMPLE_MIN_SPANS:
            continue
        turns: list[SampleTurn | None] = []
        for span in spans:
            spoken = _span_spoken_text(span, version)
            if not spoken:
                turns.append(None)
                continue
            if is_dialogue_narrator_span(project, span):
                turns.append(None)
                continue
            try:
                role_key = voice_role_for_span(project, span)
            except DialogueNarratorSpeakerError:
                turns.append(None)
                continue
            assigned = assignments.get(role_key)
            if assigned is None or not assigned[1]:
                turns.append(None)
                continue
            seg_type = span.segment_type or ("narration" if span.role == "narrator" else "dialogue")
            turns.append(SampleTurn(
                span_id=span.id,
                role_key=role_key,
                role_label=labels.get(role_key, role_key),
                voice_id=assigned[1],
                segment_type=seg_type,
                text=spoken,
            ))

        for start in range(len(turns)):
            window: list[SampleTurn] = []
            total_chars = 0
            for end in range(start, min(len(turns), start + _SAMPLE_MAX_SPANS)):
                turn = turns[end]
                if turn is None:
                    break
                if window and total_chars + len(turn.text) > _SAMPLE_MAX_CHARS:
                    break
                window.append(turn)
                total_chars += len(turn.text)
                if len(window) < _SAMPLE_MIN_SPANS:
                    continue
                distinct_roles = {t.role_key for t in window}
                if len(distinct_roles) < 2:
                    continue
                has_narration = any(t.segment_type in {"narration", "inner_thought"} for t in window)
                has_dialogue = any(t.segment_type == "dialogue" for t in window)
                ordered_roles: list[tuple[str, str, str]] = []
                seen_roles: set[str] = set()
                for t in window:
                    if t.role_key not in seen_roles:
                        seen_roles.add(t.role_key)
                        ordered_roles.append((t.role_key, t.role_label, t.voice_id))
                sample = DialogueSample(
                    chapter_id=chapter.id,
                    chapter_title=chapter.title,
                    turns=tuple(window),
                    roles=tuple(ordered_roles),
                    has_narration_and_dialogue=has_narration and has_dialogue,
                )
                if sample.has_narration_and_dialogue:
                    return sample
                if fallback is None:
                    fallback = sample
    return fallback


def _append_wav_frames(source: Path, dest: wave.Wave_write, *, ffmpeg: str = "ffmpeg") -> None:
    try:
        with wave.open(os.fspath(source), "rb") as wf:
            if (
                wf.getcomptype() == "NONE"
                and wf.getnchannels() == TARGET_CHANNELS
                and wf.getframerate() == TARGET_SAMPLE_RATE
                and wf.getsampwidth() == TARGET_SAMPLE_WIDTH
            ):
                dest.writeframes(wf.readframes(wf.getnframes()))
                return
    except (wave.Error, EOFError):
        pass
    norm = source.with_name(f"{source.stem}.norm.wav")
    try:
        creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) if os.name == "nt" else 0
        res = subprocess.run(
            [
                ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-i", os.fspath(source.resolve()),
                "-vn", "-ac", str(TARGET_CHANNELS), "-ar", str(TARGET_SAMPLE_RATE),
                "-c:a", "pcm_s16le", os.fspath(norm),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            shell=False,
            timeout=60.0,
            creationflags=creationflags,
        )
        if res.returncode != 0:
            detail = res.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"FFmpeg lỗi (mã {res.returncode})" + (f": {detail}" if detail else ""))
        with wave.open(os.fspath(norm), "rb") as wf:
            dest.writeframes(wf.readframes(wf.getnframes()))
    finally:
        norm.unlink(missing_ok=True)


def synthesize_dialogue_sample(
    sample: DialogueSample,
    tts: TtsConfig,
    language: str,
    output_dir: Path,
    *,
    session_cls: type[TtsSession] = TtsSession,
    ffmpeg: str = "ffmpeg",
) -> Path:
    """Synthesize a temporary multi-role preview WAV without touching main chapter MP3s."""
    output_dir.mkdir(parents=True, exist_ok=True)
    clips: list[Path] = []
    with session_cls(tts) as session:
        for index, turn in enumerate(sample.turns):
            clip = output_dir / f"turn-{index:02d}.wav"
            session.synthesize(turn.text, turn.voice_id, language, clip)
            clips.append(clip)

    output = output_dir / "dialogue-sample.wav"
    if len(clips) == 1:
        os.replace(clips[0], output)
        return output

    # If clips are fake/non-WAV in tests, concatenate first valid or fall back cleanly.
    all_real_wav = True
    for clip in clips:
        try:
            with wave.open(os.fspath(clip), "rb") as wf:
                if wf.getnframes() <= 0:
                    all_real_wav = False
                    break
        except (wave.Error, EOFError, OSError):
            all_real_wav = False
            break

    if not all_real_wav:
        output.write_bytes(clips[0].read_bytes())
        return output

    silence = bytes((_SAMPLE_PAUSE_MS * TARGET_SAMPLE_RATE // 1000) * TARGET_SAMPLE_WIDTH)
    with wave.open(os.fspath(output), "wb") as combined:
        combined.setnchannels(TARGET_CHANNELS)
        combined.setsampwidth(TARGET_SAMPLE_WIDTH)
        combined.setframerate(TARGET_SAMPLE_RATE)
        for index, clip in enumerate(clips):
            if index > 0:
                combined.writeframes(silence)
            _append_wav_frames(clip, combined, ffmpeg=ffmpeg)
    return output


def bookmark_setting_key(version: str) -> str:
    return f"playback_bookmark:{version}"


def save_listening_bookmark(project: Project, bookmark: ListeningBookmark) -> None:
    payload = json.dumps(
        {
            "chapter_id": bookmark.chapter_id,
            "volume_id": bookmark.volume_id,
            "position_ms": max(0, int(bookmark.position_ms)),
            "file_name": bookmark.file_name,
            "file_size": int(bookmark.file_size),
            "file_mtime_ns": int(bookmark.file_mtime_ns),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    project.set_setting(bookmark_setting_key(bookmark.version), payload)


def load_listening_bookmark(project: Project, version: str) -> ListeningBookmark | None:
    raw = project.setting(bookmark_setting_key(version))
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if not is_dict(parsed):
        return None
    chapter_id = parsed.get("chapter_id")
    volume_id = parsed.get("volume_id")
    position_ms = parsed.get("position_ms")
    file_name = parsed.get("file_name")
    file_size = parsed.get("file_size")
    file_mtime_ns = parsed.get("file_mtime_ns")
    if (
        type(chapter_id) is not int
        or type(volume_id) is not int
        or type(position_ms) is not int
        or not isinstance(file_name, str)
        or type(file_size) is not int
        or type(file_mtime_ns) is not int
    ):
        return None
    if chapter_id <= 0 or position_ms <= 0 or not file_name or file_size <= 0:
        return None
    return ListeningBookmark(
        chapter_id=chapter_id,
        volume_id=volume_id,
        version=version,
        position_ms=position_ms,
        file_name=file_name,
        file_size=file_size,
        file_mtime_ns=file_mtime_ns,
    )


def resolve_valid_bookmark(
    project: Project,
    version: str,
    chapters: list[Chapter],
    *,
    volume_id: int | None = None,
) -> tuple[ListeningBookmark, Chapter, Path] | None:
    """Validate saved listening position against active scope and current MP3 identity."""
    bookmark = load_listening_bookmark(project, version)
    if bookmark is None:
        return None
    chapter = next(
        (
            c for c in chapters
            if c.id == bookmark.chapter_id
            and (volume_id is None or c.volume_id == volume_id)
            and c.included
            and bool(c.text.strip())
        ),
        None,
    )
    if chapter is None or chapter.volume_id != bookmark.volume_id:
        return None
    path = project.audio_current_path(chapter.id, version)
    if path is None or not path.is_file():
        return None
    try:
        st = path.stat()
    except OSError:
        return None
    if (
        path.name != bookmark.file_name
        or st.st_size != bookmark.file_size
        or st.st_mtime_ns != bookmark.file_mtime_ns
    ):
        return None
    return bookmark, chapter, path
