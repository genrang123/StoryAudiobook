from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import wave
from array import array
from collections.abc import Sequence
from pathlib import Path
from sys import byteorder

__all__ = ["clip_key", "encode_chapter", "merge_chapters"]

TARGET_CHANNELS = 1
TARGET_SAMPLE_RATE = 24_000
TARGET_SAMPLE_WIDTH = 2
_CHUNK_FRAMES = 65_536
_DEFAULT_FFMPEG_TIMEOUT = 300.0
_QUIET_STEP = TARGET_SAMPLE_RATE // 100
_QUIET_POWER = (32768 * 10 ** (-46 / 20)) ** 2


def clip_key(text: str, model_identity: str, voice_id: str, language: str) -> str:
    # Earlier OmniVoice conditioning must not reuse audio from the previous synthesis settings.
    cache_identity = model_identity + ':natural-clone-v2' if model_identity.startswith('omnivoice:') else model_identity
    payload = json.dumps(
        [text, cache_identity, voice_id, language],
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _creation_flags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def _run_ffmpeg(args: list[str], *, timeout: float) -> None:
    try:
        result = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            shell=False,
            timeout=timeout,
            creationflags=_creation_flags(),
        )
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Không tìm thấy công cụ FFmpeg: {args[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"FFmpeg vượt quá thời gian chờ ({timeout:g} giây).") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        msg = f"FFmpeg lỗi (mã {result.returncode})"
        if detail:
            msg = f"{msg}: {detail}"
        raise RuntimeError(msg)


def _quiet_edge(wf: wave.Wave_read, limit: int, *, tail: bool = False) -> int:
    frames = wf.getnframes()
    quiet = 0
    while quiet < min(limit, frames):
        count = min(_QUIET_STEP, frames - quiet)
        wf.setpos(frames - quiet - count if tail else quiet)
        samples = array('h', wf.readframes(count))
        if byteorder == 'big':
            samples.byteswap()
        if len(samples) != count:
            raise ValueError("Dữ liệu PCM trong tệp WAV bị cắt cụt.")
        if sum(sample * sample for sample in samples) >= count * _QUIET_POWER:
            break
        quiet += count
    return quiet


def _append_if_target_wav(source: Path, dest_wav: wave.Wave_write,
                          needed: int, next_target: int) -> tuple[int, int] | None:
    try:
        with wave.open(os.fspath(source), "rb") as wf:
            if (
                wf.getcomptype() != "NONE"
                or wf.getnchannels() != TARGET_CHANNELS
                or wf.getframerate() != TARGET_SAMPLE_RATE
                or wf.getsampwidth() != TARGET_SAMPLE_WIDTH
            ):
                return None
            head = _quiet_edge(wf, needed)
            tail = _quiet_edge(wf, next_target, tail=True)
            wf.rewind()
            if needed > head:
                dest_wav.writeframesraw(bytes((needed - head) * TARGET_SAMPLE_WIDTH))
            total_frames = 0
            while True:
                frames = wf.readframes(_CHUNK_FRAMES)
                if not frames:
                    break
                if len(frames) % TARGET_SAMPLE_WIDTH != 0:
                    raise ValueError(f"Dữ liệu PCM trong tệp WAV bị cắt cụt: {source}")
                dest_wav.writeframesraw(frames)
                total_frames += len(frames) // TARGET_SAMPLE_WIDTH
            if total_frames == 0:
                raise ValueError(f"Đoạn audio WAV không có dữ liệu âm thanh: {source}")
            return total_frames, tail
    except (wave.Error, EOFError):
        return None


def _validate_decoded_mp3(
    ffmpeg: str, mp3_path: Path, verify_wav: Path, *, timeout: float
) -> None:
    if not mp3_path.is_file() or mp3_path.stat().st_size == 0:
        raise RuntimeError("Tệp MP3 đầu ra rỗng sau khi mã hóa.")
    verify_wav.unlink(missing_ok=True)
    _run_ffmpeg(
        [
            ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            os.fspath(mp3_path),
            "-vn",
            "-ac",
            str(TARGET_CHANNELS),
            "-ar",
            str(TARGET_SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            os.fspath(verify_wav),
        ],
        timeout=timeout,
    )
    try:
        with wave.open(os.fspath(verify_wav), "rb") as wf:
            if wf.getnframes() <= 0:
                raise RuntimeError("Tệp MP3 giải mã không có khung âm thanh nào.")
    except (wave.Error, EOFError) as exc:
        raise RuntimeError("Tệp MP3 đầu ra không giải mã được thành âm thanh hợp lệ.") from exc
    finally:
        verify_wav.unlink(missing_ok=True)


def encode_chapter(
    clips: Sequence[Path],
    output: Path,
    ffmpeg: str = "ffmpeg",
    *,
    pauses_ms: Sequence[int] | None = None,
    timeout: float = _DEFAULT_FFMPEG_TIMEOUT,
) -> None:
    if not ffmpeg or not ffmpeg.strip():
        raise ValueError("Đường dẫn FFmpeg không hợp lệ.")
    if timeout <= 0:
        raise ValueError("Thời gian chờ FFmpeg phải lớn hơn 0.")
    clip_list = [Path(clip) for clip in clips]
    if not clip_list:
        raise ValueError("Danh sách đoạn audio trống, không thể xuất chương.")
    if pauses_ms is not None and (len(pauses_ms) != len(clip_list) - 1 or any(
        type(ms) is not int or not 0 <= ms <= 1000 for ms in pauses_ms
    )):
        raise ValueError("Khoảng nghỉ giữa các đoạn audio không hợp lệ.")
    for clip in clip_list:
        if not clip.is_file():
            raise FileNotFoundError(f"Không tìm thấy tệp đoạn audio: {clip}")

    target = Path(output).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    # Giữ toàn bộ tệp tạm trong cùng thư mục đích để os.replace nguyên tử và không đụng file cũ khi lỗi.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".encode_chapter_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        combined_wav = tmp_path / "combined.wav"
        norm_wav = tmp_path / "norm.wav"
        temp_mp3 = tmp_path / "chapter.mp3"
        verify_wav = tmp_path / "verify.wav"

        total_frames = 0
        tail = 0
        next_target = 0
        with wave.open(os.fspath(combined_wav), "wb") as combined:
            combined.setnchannels(TARGET_CHANNELS)
            combined.setsampwidth(TARGET_SAMPLE_WIDTH)
            combined.setframerate(TARGET_SAMPLE_RATE)
            for index, clip in enumerate(clip_list):
                needed = max(0, next_target - tail)
                next_target = (pauses_ms[index] * TARGET_SAMPLE_RATE // 1000
                               if pauses_ms and index < len(pauses_ms) else 0)
                appended = _append_if_target_wav(clip, combined, needed, next_target)
                if appended is None:
                    norm_wav.unlink(missing_ok=True)
                    _run_ffmpeg(
                        [
                            ffmpeg,
                            "-nostdin",
                            "-hide_banner",
                            "-loglevel",
                            "error",
                            "-y",
                            "-i",
                            os.fspath(clip.resolve()),
                            "-vn",
                            "-ac",
                            str(TARGET_CHANNELS),
                            "-ar",
                            str(TARGET_SAMPLE_RATE),
                            "-c:a",
                            "pcm_s16le",
                            os.fspath(norm_wav),
                        ],
                        timeout=timeout,
                    )
                    appended = _append_if_target_wav(norm_wav, combined, needed, next_target)
                    norm_wav.unlink(missing_ok=True)
                    if appended is None:
                        raise RuntimeError(
                            f"Không thể chuẩn hóa đoạn audio sang PCM 24kHz mono: {clip}"
                        )
                frames, tail = appended
                total_frames += frames

        if total_frames <= 0:
            raise ValueError("Tổng thời lượng audio của chương bằng 0.")

        _run_ffmpeg(
            [
                ffmpeg,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                os.fspath(combined_wav),
                "-vn",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                os.fspath(temp_mp3),
            ],
            timeout=timeout,
        )
        combined_wav.unlink(missing_ok=True)

        _validate_decoded_mp3(ffmpeg, temp_mp3, verify_wav, timeout=timeout)
        os.replace(temp_mp3, target)


def merge_chapters(chapters: Sequence[Path], output: Path, *,
                   ffmpeg: str = 'ffmpeg', timeout: float = _DEFAULT_FFMPEG_TIMEOUT) -> None:
    if not chapters:
        raise ValueError('Chưa có MP3 chương để ghép.')
    if not ffmpeg.strip() or timeout <= 0:
        raise ValueError('Công cụ FFmpeg hoặc thời gian chờ không hợp lệ.')
    for chapter in chapters:
        if not chapter.is_file():
            raise FileNotFoundError(f'Không tìm thấy MP3 chương: {chapter}')
    target = Path(output).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix='.merge_chapters_') as folder:
        manifest = Path(folder) / 'chapters.txt'
        lines: list[str] = []
        for chapter in chapters:
            path = chapter.resolve().as_posix()
            if '\n' in path or '\r' in path:
                raise ValueError('Đường dẫn MP3 chương chứa ký tự xuống dòng.')
            lines.append("file '" + path.replace("'", "'\\''") + "'\n")
        manifest.write_text(''.join(lines), encoding='utf-8')
        temporary = Path(folder) / 'merged.mp3'
        _run_ffmpeg([ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror', '-y',
                     '-f', 'concat', '-safe', '0', '-i', str(manifest),
                     '-map', '0:a:0', '-c:a', 'copy', str(temporary)], timeout=timeout)
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError('MP3 ghép rỗng sau khi xuất.')
        _run_ffmpeg([ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror',
                     '-i', str(temporary), '-map', '0:a:0', '-f', 'null', '-'], timeout=timeout)
        os.replace(temporary, target)
