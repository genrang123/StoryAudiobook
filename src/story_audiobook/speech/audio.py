from __future__ import annotations

from array import array
from collections.abc import Callable, Sequence
from dataclasses import dataclass
import hashlib
import inspect
import json
import os
from pathlib import Path
import signal
import subprocess
from sys import byteorder
import tempfile
from time import monotonic
from typing import Any
import wave

from ..errors import PausedError

__all__ = [
    "AudioCue",
    "EncodedAudio",
    "MAX_WAVEFORM_PEAKS",
    "TARGET_CHANNELS",
    "TARGET_SAMPLE_RATE",
    "TARGET_SAMPLE_WIDTH",
    "clip_key",
    "decode_waveform_peaks",
    "encode_chapter",
    "merge_chapters",
]

TARGET_CHANNELS = 1
TARGET_SAMPLE_RATE = 24_000
TARGET_SAMPLE_WIDTH = 2
MAX_WAVEFORM_PEAKS = 1024
_DECODE_PEAKS_SAMPLE_RATE = 8_000
_CHUNK_FRAMES = 65_536
_DEFAULT_FFMPEG_TIMEOUT = 300.0
_QUIET_STEP = TARGET_SAMPLE_RATE // 100
_QUIET_POWER = (32768 * 10 ** (-46 / 20)) ** 2


@dataclass(frozen=True)
class AudioCue:
    ordinal: int
    span_id: int
    start_frame: int
    end_frame: int


@dataclass(frozen=True)
class EncodedAudio:
    sample_rate: int
    frame_count: int
    peaks: bytes
    cues: tuple[AudioCue, ...]


def clip_key(
    text: str,
    model_identity: str,
    voice_id: str,
    language: str,
    *,
    voice_revision: str = "",
) -> str:
    # Earlier OmniVoice conditioning must not reuse audio from the previous synthesis settings.
    cache_identity = model_identity + ':natural-clone-v2' if model_identity.startswith('omnivoice:') else model_identity
    parts = [text, cache_identity, voice_id, language]
    if voice_revision:
        parts.append(voice_revision)
    payload = json.dumps(
        parts,
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _creation_flags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def _accepts_kwarg(fn: Callable[..., Any], name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if name in params:
        return params[name].kind in {
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        }
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def _terminate_subprocess(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            res = subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                creationflags=_creation_flags(),
                timeout=5,
            )
            if res.returncode != 0 and proc.poll() is None:
                proc.kill()
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
    else:
        killpg = getattr(os, "killpg", None)
        sigkill = getattr(signal, "SIGKILL", None)
        if killpg is not None and sigkill is not None:
            try:
                killpg(proc.pid, sigkill)
            except (ProcessLookupError, OSError):
                proc.kill()
        else:
            proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass


def _run_ffmpeg(
    args: list[str],
    *,
    timeout: float,
    pause: Callable[[], bool] | None = None,
) -> None:
    if pause is None:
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
        return

    if pause():
        raise PausedError("Đã tạm dừng xử lý FFmpeg.")

    with tempfile.TemporaryFile() as stderr_file:
        try:
            proc = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=stderr_file,
                shell=False,
                start_new_session=(os.name == "posix"),
                creationflags=_creation_flags(),
            )
        except FileNotFoundError as exc:
            raise FileNotFoundError(f"Không tìm thấy công cụ FFmpeg: {args[0]}") from exc

        deadline = monotonic() + timeout
        try:
            while True:
                if pause():
                    _terminate_subprocess(proc)
                    raise PausedError("Đã tạm dừng xử lý FFmpeg.")
                remaining = deadline - monotonic()
                if remaining <= 0:
                    _terminate_subprocess(proc)
                    raise TimeoutError(f"FFmpeg vượt quá thời gian chờ ({timeout:g} giây).")
                try:
                    returncode = proc.wait(timeout=min(0.05, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            _terminate_subprocess(proc)
            raise

        if returncode != 0:
            stderr_file.seek(0)
            detail = stderr_file.read(65_536).decode("utf-8", errors="replace").strip()
            msg = f"FFmpeg lỗi (mã {returncode})"
            if detail:
                msg = f"{msg}: {detail}"
            raise RuntimeError(msg)


def _call_run_ffmpeg(
    args: list[str],
    *,
    timeout: float,
    pause: Callable[[], bool] | None = None,
) -> None:
    if pause is None:
        _run_ffmpeg(args, timeout=timeout)
        return
    if pause():
        raise PausedError("Đã tạm dừng xử lý FFmpeg.")
    if _accepts_kwarg(_run_ffmpeg, "pause"):
        _run_ffmpeg(args, timeout=timeout, pause=pause)
    else:
        _run_ffmpeg(args, timeout=timeout)
        if pause():
            raise PausedError("Đã tạm dừng xử lý FFmpeg.")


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
                          needed: int, next_target: int) -> tuple[int, int, int] | None:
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
            inserted_silence = max(0, needed - head)
            if inserted_silence > 0:
                dest_wav.writeframesraw(bytes(inserted_silence * TARGET_SAMPLE_WIDTH))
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
            return inserted_silence, total_frames, tail
    except (wave.Error, EOFError):
        return None


def _peak_byte_from_pcm_chunk(raw_bytes: bytes) -> int:
    if not raw_bytes:
        return 0
    samples = array("h")
    samples.frombytes(raw_bytes)
    if byteorder == "big":
        samples.byteswap()
    if not samples:
        return 0
    lo = min(samples)
    hi = max(samples)
    peak_abs = hi if hi >= -lo else -lo
    return min(255, (peak_abs * 255 + 16_384) // 32_768)


def _compute_wav_peaks(
    wav_path: Path,
    total_frames: int,
    *,
    max_bins: int = MAX_WAVEFORM_PEAKS,
    pause: Callable[[], bool] | None = None,
) -> bytes:
    if total_frames <= 0 or max_bins <= 0:
        return b""
    bin_count = min(max_bins, total_frames)
    peaks = bytearray(bin_count)
    with wave.open(os.fspath(wav_path), "rb") as wf:
        for bin_idx in range(bin_count):
            if pause is not None and (bin_idx & 31) == 0 and pause():
                raise PausedError("Đã tạm dừng khi tạo sóng âm chương.")
            lo = (bin_idx * total_frames) // bin_count
            hi = ((bin_idx + 1) * total_frames) // bin_count
            remaining = hi - lo
            bin_peak = 0
            while remaining > 0:
                take = min(_CHUNK_FRAMES, remaining)
                raw = wf.readframes(take)
                if not raw:
                    break
                chunk_peak = _peak_byte_from_pcm_chunk(raw)
                if chunk_peak > bin_peak:
                    bin_peak = chunk_peak
                remaining -= len(raw) // TARGET_SAMPLE_WIDTH
            peaks[bin_idx] = bin_peak
    return bytes(peaks)


def _downsample_peak_blocks(blocks: bytearray, max_bins: int) -> bytes:
    if not blocks or max_bins <= 0:
        return b""
    count = len(blocks)
    if count <= max_bins:
        return bytes(blocks)
    out = bytearray(max_bins)
    for idx in range(max_bins):
        lo = (idx * count) // max_bins
        hi = ((idx + 1) * count) // max_bins
        if hi <= lo:
            hi = min(count, lo + 1)
        out[idx] = max(blocks[lo:hi])
    return bytes(out)


def decode_waveform_peaks(
    mp3_path: Path,
    *,
    ffmpeg: str = "ffmpeg",
    max_bins: int = MAX_WAVEFORM_PEAKS,
    timeout: float = 30.0,
) -> tuple[int, int, bytes]:
    """Decode an existing MP3 via streaming FFmpeg into (sample_rate, frame_count, peaks) with bounded memory."""
    if not ffmpeg or not ffmpeg.strip():
        raise ValueError("Đường dẫn FFmpeg không hợp lệ.")
    if timeout <= 0:
        raise ValueError("Thời gian chờ FFmpeg phải lớn hơn 0.")
    target = Path(mp3_path).resolve()
    if not target.is_file() or target.stat().st_size == 0:
        raise FileNotFoundError(f"Không tìm thấy tệp MP3 hợp lệ: {mp3_path}")

    args = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        os.fspath(target),
        "-vn",
        "-ac",
        str(TARGET_CHANNELS),
        "-ar",
        str(_DECODE_PEAKS_SAMPLE_RATE),
        "-f",
        "s16le",
        "pipe:1",
    ]
    try:
        proc = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            creationflags=_creation_flags(),
        )
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Không tìm thấy công cụ FFmpeg: {args[0]}") from exc

    assert proc.stdout is not None and proc.stderr is not None
    deadline = monotonic() + timeout
    blocks = bytearray()
    block_frames = 20  # 2.5 ms at 8 kHz; coalesced dynamically to cap RAM <= 16 KiB
    max_buffer_blocks = max(4096, max_bins * 8)
    total_frames = 0
    pending_byte = b""
    cur_block_frames = 0
    cur_block_peak = 0

    try:
        while True:
            if monotonic() > deadline:
                proc.kill()
                proc.wait()
                raise TimeoutError(f"FFmpeg giải mã waveform vượt quá thời gian chờ ({timeout:g} giây).")
            chunk = proc.stdout.read(32_768)
            if not chunk:
                break
            if pending_byte:
                chunk = pending_byte + chunk
                pending_byte = b""
            if len(chunk) % TARGET_SAMPLE_WIDTH != 0:
                pending_byte = chunk[-1:]
                chunk = chunk[:-1]
            if not chunk:
                continue
            chunk_frames = len(chunk) // TARGET_SAMPLE_WIDTH
            total_frames += chunk_frames
            pos = 0
            while pos < len(chunk):
                need = block_frames - cur_block_frames
                byte_step = min(len(chunk) - pos, need * TARGET_SAMPLE_WIDTH)
                peak = _peak_byte_from_pcm_chunk(chunk[pos : pos + byte_step])
                if peak > cur_block_peak:
                    cur_block_peak = peak
                cur_block_frames += byte_step // TARGET_SAMPLE_WIDTH
                pos += byte_step
                if cur_block_frames >= block_frames:
                    blocks.append(cur_block_peak)
                    cur_block_frames = 0
                    cur_block_peak = 0
                    if len(blocks) >= max_buffer_blocks:
                        coalesced = bytearray()
                        for idx in range(0, len(blocks) - 1, 2):
                            a, b = blocks[idx], blocks[idx + 1]
                            coalesced.append(a if a >= b else b)
                        if len(blocks) % 2 == 1:
                            coalesced.append(blocks[-1])
                        blocks = coalesced
                        block_frames *= 2
        if cur_block_frames > 0:
            blocks.append(cur_block_peak)
        remaining = max(0.5, deadline - monotonic())
        stderr_data = proc.stderr.read()
        ret = proc.wait(timeout=remaining)
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        proc.wait()
        raise TimeoutError(f"FFmpeg giải mã waveform vượt quá thời gian chờ ({timeout:g} giây).") from exc
    finally:
        proc.stdout.close()
        proc.stderr.close()

    if ret != 0:
        detail = stderr_data.decode("utf-8", errors="replace").strip()
        msg = f"FFmpeg lỗi (mã {ret})"
        if detail:
            msg = f"{msg}: {detail}"
        raise RuntimeError(msg)
    if total_frames <= 0:
        raise RuntimeError("Tệp MP3 giải mã không có khung âm thanh nào.")

    return _DECODE_PEAKS_SAMPLE_RATE, total_frames, _downsample_peak_blocks(blocks, max_bins)


def _validate_decoded_mp3(
    ffmpeg: str,
    mp3_path: Path,
    verify_wav: Path,
    *,
    timeout: float,
    pause: Callable[[], bool] | None = None,
) -> None:
    if pause is not None and pause():
        raise PausedError("Đã tạm dừng trước khi kiểm tra tệp MP3.")
    if not mp3_path.is_file() or mp3_path.stat().st_size == 0:
        raise RuntimeError("Tệp MP3 đầu ra rỗng sau khi mã hóa.")
    verify_wav.unlink(missing_ok=True)
    _call_run_ffmpeg(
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
        pause=pause,
    )
    try:
        if pause is not None and pause():
            raise PausedError("Đã tạm dừng khi kiểm tra tệp MP3.")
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
    clip_span_ids: Sequence[int] | None = None,
    before_replace: Callable[[], None] | None = None,
    timeout: float = _DEFAULT_FFMPEG_TIMEOUT,
    pause: Callable[[], bool] | None = None,
) -> EncodedAudio:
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
    if clip_span_ids is not None:
        if len(clip_span_ids) != len(clip_list) or any(type(sid) is not int or sid <= 0 for sid in clip_span_ids):
            raise ValueError("Danh sách span_id tương ứng clip không hợp lệ.")
    for clip in clip_list:
        if not clip.is_file():
            raise FileNotFoundError(f"Không tìm thấy tệp đoạn audio: {clip}")
    if pause is not None and pause():
        raise PausedError("Đã tạm dừng trước khi mã hóa MP3 chương.")

    target = Path(output).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    # Giữ toàn bộ tệp tạm trong cùng thư mục đích để os.replace nguyên tử và không đụng file cũ khi lỗi.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".encode_chapter_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        combined_wav = tmp_path / "combined.wav"
        norm_wav = tmp_path / "norm.wav"
        temp_mp3 = tmp_path / "chapter.mp3"
        verify_wav = tmp_path / "verify.wav"

        cursor_frames = 0
        tail = 0
        next_target = 0
        span_bounds: list[list[int]] = []
        with wave.open(os.fspath(combined_wav), "wb") as combined:
            combined.setnchannels(TARGET_CHANNELS)
            combined.setsampwidth(TARGET_SAMPLE_WIDTH)
            combined.setframerate(TARGET_SAMPLE_RATE)
            for index, clip in enumerate(clip_list):
                if pause is not None and pause():
                    raise PausedError("Đã tạm dừng khi ghép các đoạn audio của chương.")
                needed = max(0, next_target - tail)
                next_target = (pauses_ms[index] * TARGET_SAMPLE_RATE // 1000
                               if pauses_ms and index < len(pauses_ms) else 0)
                appended = _append_if_target_wav(clip, combined, needed, next_target)
                if appended is None:
                    norm_wav.unlink(missing_ok=True)
                    _call_run_ffmpeg(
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
                        pause=pause,
                    )
                    appended = _append_if_target_wav(norm_wav, combined, needed, next_target)
                    norm_wav.unlink(missing_ok=True)
                    if appended is None:
                        raise RuntimeError(
                            f"Không thể chuẩn hóa đoạn audio sang PCM 24kHz mono: {clip}"
                        )
                inserted_silence, frames, tail = appended
                clip_start = cursor_frames + inserted_silence
                clip_end = clip_start + frames
                cursor_frames = clip_end
                if clip_span_ids is not None:
                    sid = clip_span_ids[index]
                    if span_bounds and span_bounds[-1][0] == sid:
                        span_bounds[-1][2] = clip_end
                    else:
                        span_bounds.append([sid, clip_start, clip_end])

        if cursor_frames <= 0:
            raise ValueError("Tổng thời lượng audio của chương bằng 0.")
        if pause is not None and pause():
            raise PausedError("Đã tạm dừng trước khi mã hóa MP3 chương.")

        peaks = _compute_wav_peaks(combined_wav, cursor_frames, pause=pause)

        _call_run_ffmpeg(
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
            pause=pause,
        )
        combined_wav.unlink(missing_ok=True)

        _validate_decoded_mp3(ffmpeg, temp_mp3, verify_wav, timeout=timeout, pause=pause)
        if pause is not None and pause():
            raise PausedError("Đã tạm dừng trước khi cập nhật tệp MP3 chương.")
        if before_replace is not None:
            before_replace()
        os.replace(temp_mp3, target)

        cues = tuple(
            AudioCue(ordinal=ordinal, span_id=item[0], start_frame=item[1], end_frame=item[2])
            for ordinal, item in enumerate(span_bounds)
        )
        return EncodedAudio(
            sample_rate=TARGET_SAMPLE_RATE,
            frame_count=cursor_frames,
            peaks=peaks,
            cues=cues,
        )


def merge_chapters(
    chapters: Sequence[Path],
    output: Path,
    *,
    ffmpeg: str = 'ffmpeg',
    timeout: float = _DEFAULT_FFMPEG_TIMEOUT,
    pause: Callable[[], bool] | None = None,
) -> None:
    if not chapters:
        raise ValueError('Chưa có MP3 chương để ghép.')
    if not ffmpeg.strip() or timeout <= 0:
        raise ValueError('Công cụ FFmpeg hoặc thời gian chờ không hợp lệ.')
    for chapter in chapters:
        if not chapter.is_file():
            raise FileNotFoundError(f'Không tìm thấy MP3 chương: {chapter}')
    if pause is not None and pause():
        raise PausedError('Đã tạm dừng trước khi ghép MP3.')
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
        _call_run_ffmpeg([ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror', '-y',
                          '-f', 'concat', '-safe', '0', '-i', str(manifest),
                          '-map', '0:a:0', '-c:a', 'copy', str(temporary)], timeout=timeout, pause=pause)
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError('MP3 ghép rỗng sau khi xuất.')
        _call_run_ffmpeg([ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror',
                          '-i', str(temporary), '-map', '0:a:0', '-f', 'null', '-'], timeout=timeout, pause=pause)
        if pause is not None and pause():
            raise PausedError('Đã tạm dừng trước khi cập nhật tệp MP3 ghép.')
        os.replace(temporary, target)
