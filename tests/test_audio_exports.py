from __future__ import annotations

import os
import hashlib
import json
import struct
import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from story_audiobook.speech import audio
from story_audiobook.projects import exports


def _write_wav(path: Path, samples: list[int], *, rate: int = 24_000, channels: int = 1) -> None:
    raw = struct.pack(f"<{len(samples)}h", *samples)
    with wave.open(os.fspath(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(raw)


def _read_wav_samples(path: Path) -> list[int]:
    with wave.open(os.fspath(path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    count = len(raw) // 2
    return list(struct.unpack(f"<{count}h", raw))


def test_write_text_atomic_preserves_previous_on_failure(tmp_path: Path) -> None:
    target = tmp_path / "out.txt"
    exports.write_text(target, "Bản cũ 😀")
    assert target.read_text(encoding="utf-8") == "Bản cũ 😀"

    with pytest.raises(UnicodeEncodeError):
        exports.write_text(target, "\ud800")

    assert target.read_text(encoding="utf-8") == "Bản cũ 😀"
    assert [p.name for p in tmp_path.iterdir()] == ["out.txt"]


def test_format_profile_escapes_markdown_injection() -> None:
    md = exports.format_profile(
        facts=[
            (
                "Chương 1\n# Tiêu đề giả",
                "quan hệ",
                "A gặp B [bấm](https://evil.example)",
                "<script>alert(1)</script>\n# Đột nhập\n1. mục giả",
                "inferred",
            ),
            (
                "Chương 1",
                "bối cảnh",
                "Trời mưa",
                "Mưa rơi.",
                "explicit",
            ),
        ],
        characters=[("Lan <img src=x>", "**nhân vật** `chính`")],
    )
    assert "<script>" not in md
    assert "<img" not in md
    assert "[bấm](https://evil.example)" not in md
    assert "\n# Tiêu đề giả" not in md
    assert "\n# Đột nhập" not in md
    assert "AI suy ra (inferred)" in md
    assert "Nguyên văn nêu (explicit)" in md

    with pytest.raises(ValueError, match="Nguồn gốc"):
        exports.format_profile([("C1", "k", "c", "e", "guess")], [])


def test_clip_key_no_boundary_collision() -> None:
    assert audio.clip_key("ab", "c", "v", "vi") != audio.clip_key("a", "bc", "v", "vi")
    assert audio.clip_key("xin chào", "m1", "v1", "vi") == audio.clip_key(
        "xin chào", "m1", "v1", "vi"
    )


def test_omnivoice_cache_does_not_reuse_potentially_clipped_audio():
    def previous_key(engine):
        return hashlib.sha256(json.dumps(['Xin chào.', engine, 'voice', 'vi'],
                                         ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()

    assert audio.clip_key('Xin chào.', 'omnivoice:model', 'voice', 'vi') != previous_key('omnivoice:model')
    assert audio.clip_key('Xin chào.', 'omnivoice:model', 'voice', 'vi') != previous_key('omnivoice:model:preserve-edges-v1')
    assert audio.clip_key('Xin chào.', 'kokoro:model', 'voice', 'vi') == previous_key('kokoro:model')
    assert audio.clip_key('Xin chào.', 'vieneu:model', 'voice', 'vi') == previous_key('vieneu:model')


def test_encode_chapter_ordering_normalization_and_old_output_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clip1 = tmp_path / "01.wav"
    clip2 = tmp_path / "02_stereo.wav"
    clip3 = tmp_path / "03.wav"
    _write_wav(clip1, [101, 102])
    _write_wav(clip2, [201, 202, 203, 204], rate=48_000, channels=2)
    _write_wav(clip3, [301, 302])

    output = tmp_path / "chapter_01.mp3"
    output.write_bytes(b"OLD_MP3")

    encoded_samples: list[int] = []
    calls: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: object) -> SimpleNamespace:
        assert kwargs.get("shell") is False
        if os.name == "nt":
            assert kwargs.get("creationflags") == subprocess.CREATE_NO_WINDOW
        calls.append(list(args))
        out_path = Path(args[-1])
        in_path = Path(args[args.index("-i") + 1])
        if out_path.name == "norm.wav":
            _write_wav(out_path, [210, 220])
        elif out_path.suffix == ".mp3":
            encoded_samples.extend(_read_wav_samples(in_path))
            out_path.write_bytes(b"NEW_MP3")
        elif out_path.name == "verify.wav":
            _write_wav(out_path, [1000])
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(audio.subprocess, "run", fake_run)
    audio.encode_chapter([clip1, clip2, clip3], output)

    assert encoded_samples == [101, 102, 210, 220, 301, 302]
    assert output.read_bytes() == b"NEW_MP3"
    assert len(calls) == 3

    def failing_decode(args: list[str], **kwargs: object) -> SimpleNamespace:
        out_path = Path(args[-1])
        if out_path.name == "norm.wav":
            _write_wav(out_path, [210, 220])
        elif out_path.suffix == ".mp3":
            out_path.write_bytes(b"BROKEN_MP3")
        elif out_path.name == "verify.wav":
            return SimpleNamespace(returncode=1, stderr=b"invalid data")
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(audio.subprocess, "run", failing_decode)
    with pytest.raises(RuntimeError, match="FFmpeg lỗi"):
        audio.encode_chapter([clip1, clip2, clip3], output)
    assert output.read_bytes() == b"NEW_MP3"

    def timing_out(args: list[str], **kwargs: object) -> SimpleNamespace:
        raise subprocess.TimeoutExpired(args, timeout=1.0)

    monkeypatch.setattr(audio.subprocess, "run", timing_out)
    with pytest.raises(TimeoutError, match="vượt quá thời gian chờ"):
        audio.encode_chapter([clip1, clip3], output, timeout=1.0)
    assert output.read_bytes() == b"NEW_MP3"


def test_encode_chapter_only_fills_missing_quiet_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first, second, third = (tmp_path / f'{index}.wav' for index in range(3))
    _write_wav(first, [1000] * 240 + [0] * 480)
    _write_wav(second, [0] * 240 + [2000] * 240 + [0] * 480)
    _write_wav(third, [0] * 480 + [3000] * 240)
    encoded_samples: list[int] = []

    def capture(args: list[str], **kwargs: object) -> SimpleNamespace:
        output = Path(args[-1])
        if output.suffix == '.mp3':
            encoded_samples.extend(_read_wav_samples(Path(args[args.index('-i') + 1])))
            output.write_bytes(b'encoded')
        else:
            _write_wav(output, [1000])
        return SimpleNamespace(returncode=0, stderr=b'')

    monkeypatch.setattr(audio.subprocess, 'run', capture)
    audio.encode_chapter([first, second, third], tmp_path / 'chapter.mp3', pauses_ms=[50, 30])

    # First join gains 20 ms; the second already has 40 ms and is not shortened.
    assert encoded_samples == [1000] * 240 + [0] * 1200 + [2000] * 240 + [0] * 960 + [3000] * 240


@pytest.mark.parametrize('failure', [None, 'merge', 'decode', 'empty', 'missing'])
def test_merge_chapters_preserves_order_and_previous_output(tmp_path, monkeypatch, failure):
    chapters = [tmp_path / "chương 'hai'.mp3", tmp_path / 'chương một.mp3']
    for n, chapter in enumerate(chapters):
        chapter.write_bytes(str(n).encode())
    output = tmp_path / 'full.mp3'
    output.write_bytes(b'OLD')
    calls = []

    def run(args, *, timeout):
        calls.append(args)
        if '-c:a' in args:
            manifest = Path(args[args.index('-i') + 1]).read_text(encoding='utf-8')
            expected = ''.join("file '" + p.resolve().as_posix().replace("'", "'\\''") + "'\n" for p in chapters)
            assert manifest == expected
            assert args[args.index('-c:a') + 1] == 'copy'
            Path(args[-1]).write_bytes(b'' if failure == 'empty' else b'MERGED')
            if failure == 'merge':
                raise RuntimeError('merge error')
        elif failure == 'decode':
            raise RuntimeError('decode error')

    monkeypatch.setattr(audio, '_run_ffmpeg', run)
    if failure == 'missing':
        chapters[1].unlink()
    if failure:
        with pytest.raises((RuntimeError, FileNotFoundError)):
            audio.merge_chapters(chapters, output)
        assert output.read_bytes() == b'OLD'
    else:
        audio.merge_chapters(chapters, output)
        assert output.read_bytes() == b'MERGED'
        assert len(calls) == 2
    assert not list(tmp_path.glob('.merge_chapters_*'))
    assert chapters[0].read_bytes() == b'0'


def test_encode_and_merge_resolve_relative_dash_output_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clip = tmp_path / "clip.wav"
    _write_wav(clip, [100, 200])
    ch = tmp_path / "ch1.mp3"
    ch.write_bytes(b"mp3")
    seen_args: list[list[str]] = []

    def fake_run(args: list[str], *, timeout: float) -> None:
        seen_args.append(list(args))
        out = Path(args[-1])
        if out.name == "chapter.mp3":
            out.write_bytes(b"MP3")
        elif out.name == "verify.wav":
            _write_wav(out, [1000])
        elif out.name == "merged.mp3":
            out.write_bytes(b"MERGED")

    monkeypatch.setattr(audio, "_run_ffmpeg", fake_run)
    monkeypatch.chdir(tmp_path)
    audio.encode_chapter([clip], Path("-dash/out.mp3"))
    audio.merge_chapters([ch], Path("-dash/full.mp3"))
    assert seen_args
    for args in seen_args:
        assert not any(arg.startswith("-dash") for arg in args)
        if args[-1] != "-":
            assert Path(args[-1]).is_absolute()
    assert (tmp_path / "-dash" / "out.mp3").read_bytes() == b"MP3"
    assert (tmp_path / "-dash" / "full.mp3").read_bytes() == b"MERGED"


def _tone_samples(frames: int, amplitude: int, *, rate: int = 24_000, freq_hz: float = 440.0) -> list[int]:
    import math

    return [int(amplitude * math.sin(2.0 * math.pi * freq_hz * idx / rate)) for idx in range(frames)]


def test_encode_chapter_rejects_silent_and_near_silent_clips_with_real_ffmpeg(tmp_path: Path) -> None:
    import shutil

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("ffmpeg is required for real audio quality gate verification")

    zero_wav = tmp_path / "zero.wav"
    near_silent_wav = tmp_path / "near_silent.wav"
    quiet_wav = tmp_path / "quiet.wav"
    normal_wav = tmp_path / "normal.wav"
    _write_wav(zero_wav, [0] * 24_000)
    # Matches the observed dead-codec OmniVoice failure (peak 4/32768, ~-78 dBFS)
    _write_wav(near_silent_wav, [4, -4, 2, -2] + [0] * 23_996)
    # Legitimate soft whisper (~-45 dBFS peak)
    _write_wav(quiet_wav, _tone_samples(12_000, 180))
    # Normal spoken level (~-10 dBFS peak)
    _write_wav(normal_wav, _tone_samples(12_000, 10_000))

    assert audio.wav_has_audible_signal(zero_wav) is False
    assert audio.wav_has_audible_signal(near_silent_wav) is False
    assert audio.wav_has_audible_signal(quiet_wav) is True
    assert audio.wav_has_audible_signal(normal_wav) is True

    # Seed an existing valid legacy chapter MP3 and verify failed silent encode never publishes or replaces it.
    output = tmp_path / "chapter.mp3"
    legacy_meta = audio.encode_chapter([normal_wav], output, ffmpeg=ffmpeg, clip_span_ids=[1])
    assert legacy_meta.frame_count == 12_000
    assert max(legacy_meta.peaks) > 0
    original_bytes = output.read_bytes()

    replaced = False

    def _mark_replace() -> None:
        nonlocal replaced
        replaced = True

    with pytest.raises(ValueError, match="im lặng") as zero_err:
        audio.encode_chapter([zero_wav], output, ffmpeg=ffmpeg, clip_span_ids=[11], before_replace=_mark_replace)
    assert getattr(zero_err.value, "_tts_diagnostics", {}).get("problem") == "silent"
    assert getattr(zero_err.value, "_tts_diagnostics", {}).get("span_id") == 11
    assert not replaced
    assert output.read_bytes() == original_bytes

    # Mixed chapter containing 1 normal clip + 1 near-silent clip must still reject before publishing
    with pytest.raises(ValueError, match="Đoạn audio #2") as mixed_bad:
        audio.encode_chapter(
            [normal_wav, near_silent_wav],
            output,
            ffmpeg=ffmpeg,
            clip_span_ids=[1, 2],
            before_replace=_mark_replace,
        )
    assert getattr(mixed_bad.value, "_tts_diagnostics", {}).get("clip_index") == 2
    assert getattr(mixed_bad.value, "_tts_diagnostics", {}).get("span_id") == 2
    assert not replaced
    assert output.read_bytes() == original_bytes

    # Legitimate quiet + normal mixed chapter must succeed cleanly
    mixed_out = tmp_path / "mixed_ok.mp3"
    mixed_meta = audio.encode_chapter(
        [quiet_wav, normal_wav],
        mixed_out,
        ffmpeg=ffmpeg,
        pauses_ms=[100],
        clip_span_ids=[1, 2],
    )
    assert mixed_out.is_file() and mixed_out.stat().st_size > 0
    assert mixed_meta.frame_count >= 24_000
    assert max(mixed_meta.peaks) > 0


def test_decode_waveform_peaks_real_ffmpeg_and_legacy_silent_mp3(tmp_path: Path) -> None:
    import shutil

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("ffmpeg is required for real waveform decoding verification")

    # 1. Valid audible MP3
    wav = tmp_path / "tone.wav"
    _write_wav(wav, _tone_samples(24_000, 12_000))
    mp3 = tmp_path / "tone.mp3"
    audio.encode_chapter([wav], mp3, ffmpeg=ffmpeg)
    sr, frames, peaks = audio.decode_waveform_peaks(mp3, ffmpeg=ffmpeg, timeout=15.0)
    assert sr == 8_000
    assert frames > 0
    assert len(peaks) > 0 and max(peaks) > 0

    # 2. Valid legacy silent MP3 (already on disk) still decodes without crashing playback
    silent_wav = tmp_path / "legacy_silent.wav"
    _write_wav(silent_wav, [0] * 8_000, rate=8_000)
    legacy_mp3 = tmp_path / "legacy_silent.mp3"
    subprocess.run(
        [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(silent_wav), "-c:a", "libmp3lame", str(legacy_mp3)],
        check=True,
        capture_output=True,
    )
    sr2, frames2, peaks2 = audio.decode_waveform_peaks(legacy_mp3, ffmpeg=ffmpeg, timeout=15.0)
    assert sr2 == 8_000 and frames2 > 0 and len(peaks2) > 0


def test_decode_waveform_peaks_interrupts_blocking_stdout_and_drains_large_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys
    import time

    fake_mp3 = tmp_path / "dummy.mp3"
    fake_mp3.write_bytes(b"ID3dummy")
    orig_popen = audio.subprocess.Popen
    spawned: list[subprocess.Popen[bytes]] = []

    # 1. Blocking subprocess writing nothing to stdout must be interrupted promptly at timeout and cleaned up
    def blocking_popen(args: list[str], **kwargs: object) -> subprocess.Popen[bytes]:
        if args and Path(args[0]).stem.lower() != "ffmpeg":
            return orig_popen(args, **kwargs)  # type: ignore[arg-type]
        proc = orig_popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )
        spawned.append(proc)
        return proc

    monkeypatch.setattr(audio.subprocess, "Popen", blocking_popen)
    t0 = time.monotonic()
    with pytest.raises(TimeoutError, match="vượt quá thời gian chờ"):
        audio.decode_waveform_peaks(fake_mp3, timeout=0.35)
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0, f"Deadline did not interrupt blocking stdout.read promptly ({elapsed:.2f}s)"
    assert spawned and spawned[-1].poll() is not None

    # 2. Subprocess emitting >256 KiB to stderr while streaming PCM to stdout must NOT deadlock or blow stderr cap
    pcm_script = (
        "import sys, struct\n"
        "sys.stderr.buffer.write(b'WARN: noisy ffmpeg diagnostic line\\n' * 12000)\n"
        "sys.stderr.buffer.flush()\n"
        "sys.stdout.buffer.write(struct.pack('<4000h', *([4000] * 4000)))\n"
        "sys.stdout.buffer.flush()\n"
    )

    def noisy_popen(args: list[str], **kwargs: object) -> subprocess.Popen[bytes]:
        if args and Path(args[0]).stem.lower() != "ffmpeg":
            return orig_popen(args, **kwargs)  # type: ignore[arg-type]
        return orig_popen(
            [sys.executable, "-c", pcm_script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )

    monkeypatch.setattr(audio.subprocess, "Popen", noisy_popen)
    sr, frames, peaks = audio.decode_waveform_peaks(fake_mp3, timeout=5.0)
    assert sr == 8_000
    assert frames == 4_000
    assert max(peaks) > 0

    # 3. Noisy failing subprocess caps stderr detail without deadlocking
    fail_script = (
        "import sys\n"
        "sys.stderr.buffer.write(b'ERR!' * 40000)\n"
        "sys.stderr.buffer.flush()\n"
        "sys.exit(1)\n"
    )

    def noisy_fail_popen(args: list[str], **kwargs: object) -> subprocess.Popen[bytes]:
        if args and Path(args[0]).stem.lower() != "ffmpeg":
            return orig_popen(args, **kwargs)  # type: ignore[arg-type]
        return orig_popen(
            [sys.executable, "-c", fail_script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
        )

    monkeypatch.setattr(audio.subprocess, "Popen", noisy_fail_popen)
    with pytest.raises(RuntimeError, match="cắt bớt nhật ký lỗi dài"):
        audio.decode_waveform_peaks(fake_mp3, timeout=5.0)


def test_decode_waveform_peaks_sampled_large_file_and_partial_timeout_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil
    import sys

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("ffmpeg is required for sampled waveform decoding verification")

    # Build a valid multi-second real MP3 (~4s tone)
    wav = tmp_path / "long_tone.wav"
    _write_wav(wav, _tone_samples(24_000 * 4, 14_000))
    mp3 = tmp_path / "long_tone.mp3"
    audio.encode_chapter([wav], mp3, ffmpeg=ffmpeg)

    sr_full, frames_full, peaks_full = audio.decode_waveform_peaks(mp3, ffmpeg=ffmpeg, timeout=15.0)
    assert sr_full == 8_000
    assert frames_full > 28_000
    assert max(peaks_full) > 0

    # 1. Force sampled path via threshold monkeypatch -> positive duration and consistent peak level
    monkeypatch.setattr(audio, "_SAMPLED_WAVEFORM_MIN_BYTES", 1)
    sr_s, frames_s, peaks_s = audio.decode_waveform_peaks(mp3, ffmpeg=ffmpeg, max_bins=64, timeout=15.0)
    assert sr_s == 8_000
    assert abs(frames_s - frames_full) < 8_000
    assert 1 <= len(peaks_s) <= 64
    assert max(peaks_s) > 0
    assert abs(max(peaks_s) - max(peaks_full)) <= 20

    # 2. Corrupt file above threshold does not fake success; falls through to FFmpeg error
    corrupt = tmp_path / "corrupt.mp3"
    corrupt.write_bytes(b"NOT_AN_MP3" * 2048)
    with pytest.raises(RuntimeError):
        audio.decode_waveform_peaks(corrupt, ffmpeg=ffmpeg, timeout=10.0)

    # 3. Streaming timeout AFTER producing real PCM frames falls back cleanly to duration + peaks
    monkeypatch.setattr(audio, "_SAMPLED_WAVEFORM_MIN_BYTES", 256 * 1024 * 1024)
    orig_popen = audio.subprocess.Popen
    partial_script = (
        "import sys, struct, time\n"
        "sys.stdout.buffer.write(struct.pack('<2000h', *([12000] * 2000)))\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(30)\n"
    )
    streaming_calls = 0

    def partial_timeout_popen(args: list[str], **kwargs: object) -> subprocess.Popen[bytes]:
        nonlocal streaming_calls
        if "-f" in args and "mp3" in args:
            return orig_popen(args, **kwargs)  # type: ignore[arg-type]
        if args and Path(args[0]).stem.lower().startswith("ffmpeg"):
            streaming_calls += 1
            return orig_popen(
                [sys.executable, "-c", partial_script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
            )
        return orig_popen(args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(audio.subprocess, "Popen", partial_timeout_popen)
    sr_fb, frames_fb, peaks_fb = audio.decode_waveform_peaks(mp3, ffmpeg=ffmpeg, timeout=0.4)
    assert streaming_calls == 1
    assert sr_fb == 8_000
    assert frames_fb >= 28_000
    assert len(peaks_fb) > 0 and max(peaks_fb) > 0
