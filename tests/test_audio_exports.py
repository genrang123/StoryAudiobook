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
            _write_wav(out_path, [1])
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
            _write_wav(out, [1])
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
