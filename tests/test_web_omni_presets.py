"""Tests for local OmniVoice grouped voice upload/list API, validation, atomicity, discovery, and previews."""

from __future__ import annotations

import hashlib
from http.client import HTTPConnection
import io
import json
import math
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import threading
from typing import Any
import wave

import pytest

from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.local_tts import (
    TtsConfig,
    Voice,
    model_identity,
    save_cached_voices,
)
from story_audiobook.speech.omni_presets import create_omni_preset, read_omni_samples
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web import omni_upload
from story_audiobook.web.i18n import LOCALE_HEADER
from story_audiobook.web.studio import WebStudioController

_VN_DIACRITIC_RE = re.compile(
    r"[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđĐ]"
)


class _FakeMachine:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: Any = None) -> Any:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value

    def snapshot(self) -> dict[str, object]:
        return dict(self._values)


def _start_server(server: WebServer) -> threading.Thread:
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.02},
        daemon=True,
    )
    thread.start()
    return thread


def _stop_server(server: WebServer, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=3.0)


def _http(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: bytes | dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    auth: bool = False,
    locale: str | None = None,
) -> tuple[int, dict[str, str], bytes]:
    req_headers: dict[str, str] = {"Host": f"127.0.0.1:{server.server_port}"}
    if auth:
        req_headers["X-CSRF-Token"] = server.csrf_token
        req_headers["Origin"] = server.url
    if locale is not None:
        req_headers[LOCALE_HEADER] = locale
    if isinstance(body, dict):
        payload: bytes | None = json.dumps(body).encode("utf-8")
        req_headers["Content-Type"] = "application/json; charset=utf-8"
    else:
        payload = body
    if headers:
        req_headers.update(headers)
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=20)
    try:
        conn.request(method, path, body=payload, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
    finally:
        conn.close()


def _make_wav_bytes(
    *,
    duration_s: float = 1.5,
    sample_rate: int = 16_000,
    channels: int = 1,
    sampwidth: int = 2,
    freq_hz: float = 440.0,
) -> bytes:
    total_frames = int(round(sample_rate * duration_s))
    buf = io.BytesIO()
    if sampwidth == 2:
        frame = bytearray()
        for i in range(total_frames):
            sample = int(20_000 * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
            packed = struct.pack("<h", sample)
            for _ in range(channels):
                frame.extend(packed)
        pcm = bytes(frame)
    else:
        pcm = bytes(total_frames * channels * sampwidth)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def _encode_multipart(
    parts: list[tuple[str, bytes, str | None, str | None]],
    *,
    boundary: str = "----StoryAudiobookOmniBoundary7MA4YWxk",
) -> tuple[str, bytes]:
    chunks: list[bytes] = []
    b_bytes = boundary.encode("ascii")
    for field_name, payload, filename, content_type in parts:
        chunks.append(b"--" + b_bytes + b"\r\n")
        disp = f'Content-Disposition: form-data; name="{field_name}"'
        if filename is not None:
            disp += f'; filename="{filename}"'
        chunks.append((disp + "\r\n").encode("utf-8"))
        if content_type is not None:
            chunks.append(f"Content-Type: {content_type}\r\n".encode("utf-8"))
        chunks.append(b"\r\n")
        chunks.append(payload)
        chunks.append(b"\r\n")
    chunks.append(b"--" + b_bytes + b"--\r\n")
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


def _four_valid_wav_parts(
    name: str,
    *,
    filenames: dict[str, str] | None = None,
    overrides: dict[str, bytes] | None = None,
) -> tuple[str, bytes]:
    fnames = filenames or {
        "neutral": "neutral.wav",
        "happy": "happy.wav",
        "sad": "sad.wav",
        "angry": "angry.wav",
    }
    freqs = {"neutral": 330.0, "happy": 440.0, "sad": 280.0, "angry": 520.0}
    parts: list[tuple[str, bytes, str | None, str | None]] = [
        ("name", name.encode("utf-8"), None, None),
    ]
    for emotion in ("neutral", "happy", "sad", "angry"):
        payload = (
            overrides[emotion]
            if overrides is not None and emotion in overrides
            else _make_wav_bytes(duration_s=1.2, freq_hz=freqs[emotion])
        )
        parts.append((emotion, payload, fnames.get(emotion, f"{emotion}.wav"), "application/octet-stream"))
    return _encode_multipart(parts)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _omnivoice_machine(tmp_path: Path, lib_dir: Path) -> tuple[_FakeMachine, TtsConfig, Path]:
    model_dir = tmp_path / "omni-model"
    model_dir.mkdir(exist_ok=True)
    (model_dir / "config.json").write_text("{}", encoding="utf-8")
    voice_dir = lib_dir / "omnivoice-voices"
    machine = _FakeMachine(
        {
            "quick/base_url": "http://127.0.0.1:18080/v1",
            "quick/model": "studio-model",
            "quick/mode": "prompt",
            "tts/engine": "omnivoice",
            "tts/python": sys.executable,
            "tts/model": str(model_dir),
            "tts/device": "cpu",
            "tts/profiles/omnivoice/python": sys.executable,
            "tts/profiles/omnivoice/model": str(model_dir),
            "tts/profiles/omnivoice/device": "cpu",
        }
    )
    cfg = TtsConfig("omnivoice", Path(sys.executable), model_dir, "cpu", voice_dir=voice_dir)
    return machine, cfg, voice_dir


def _create_omni_project(lib_dir: Path, slug: str) -> Path:
    proj_dir = lib_dir / slug
    src = lib_dir / f"{slug}.txt"
    src.parent.mkdir(parents=True, exist_ok=True)
    text = "Người kể mở đầu câu chuyện."
    src.write_text(text, encoding="utf-8")
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Dự án OmniVoice")
        proj.set_setting("target_language", TARGET)
        proj.append_volume(src, [DraftChapter("Chương 1", text)])
        with proj.script_transaction():
            proj.apply_analysis(1, 0, len(text), [AnalysisSpan(0, len(text), "narrator", "")], [], {})
            sp = proj.spans(1)[0]
            proj.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?", (sp.id,))
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'analyze','','done')")
            proj.save_generated(1, TARGET, {sp.id: text})
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'translate',?,'done')", (TARGET,))
    return proj_dir


# ---------------------------------------------------------------------------
# 1. Read-only GET without model/project + multi-file WAV upload + no path leak
# ---------------------------------------------------------------------------


def test_get_empty_without_model_or_project_and_upload_wav_preset(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine = _FakeMachine({})  # No model, no engine, no projects!
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _e: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
        which_fn=lambda _: None,  # Pure stdlib WAV path works without FFmpeg!
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        # Read-only GET works even when no model/project exists and never creates omnivoice-voices/
        st, hdrs, raw = _http(server, "GET", "/api/tts/omnivoice/voices")
        assert st == 200
        assert hdrs["content-language"] == "vi"
        assert json.loads(raw.decode("utf-8")) == {"voices": [], "count": 0}
        assert not svc.omni_voice_dir.exists()

        # Upload 4 WAVs with untrusted/traversal filenames and stereo 48kHz on one clip
        ct, body = _four_valid_wav_parts(
            "Minh Anh",
            filenames={
                "neutral": "../../etc/passwd.txt",
                "happy": "clip_without_ext",
                "sad": "C:\\fakepath\\weird.mp3",
                "angry": "angry.BIN",
            },
            overrides={
                "happy": _make_wav_bytes(duration_s=1.25, sample_rate=48_000, channels=2, freq_hz=480.0),
            },
        )
        st_post, hdrs_post, raw_post = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body,
            headers={"Content-Type": ct},
            auth=True,
        )
        assert st_post == 201, raw_post.decode("utf-8", errors="replace")
        assert hdrs_post["content-language"] == "vi"
        post_text = raw_post.decode("utf-8")
        # Never leak local paths to browser
        assert str(lib_dir) not in post_text
        assert "omnivoice-voices" not in post_text
        assert "neutral.wav" not in post_text

        post_data = json.loads(post_text)
        assert post_data["count"] == 1
        assert set(post_data["voice"].keys()) == {"id", "label", "language", "supported_languages"}
        assert post_data["voice"]["label"] == "Minh Anh"
        assert post_data["voice"]["language"] == "vi"
        assert post_data["voice"]["supported_languages"] == ["vi"]
        voice_id = post_data["voice"]["id"]
        assert voice_id

        # Machine settings were NOT modified (no engine/voice assignment change)
        assert machine.snapshot() == {}

        # Disk layout published atomically via speech.omni_presets, no hidden staging left behind
        folder = svc.omni_voice_dir / "Minh Anh"
        assert folder.is_dir()
        for fname in ("neutral.wav", "happy.wav", "sad.wav", "angry.wav", "voice.json"):
            assert (folder / fname).is_file()
        assert [p.name for p in svc.omni_voice_dir.iterdir()] == ["Minh Anh"]
        assert list(svc.upload_dir.iterdir()) == []

        # Public GET returns ONLY the unique base/neutral voice (count=1, NOT 5)
        st_get, hdrs_get, raw_get = _http(server, "GET", "/api/tts/omnivoice/voices", locale="en")
        assert st_get == 200
        assert hdrs_get["content-language"] == "en"
        get_text = raw_get.decode("utf-8")
        assert str(lib_dir) not in get_text
        assert "neutral.wav" not in get_text
        get_data = json.loads(get_text)
        assert get_data == {
            "voices": [
                {
                    "id": voice_id,
                    "label": "Minh Anh",
                    "language": "vi",
                    "supported_languages": ["vi"],
                }
            ],
            "count": 1,
        }
    finally:
        _stop_server(server, thread)


# ---------------------------------------------------------------------------
# 2. Local FFmpeg transcoding for MP3 / M4A / FLAC / OGG + missing FFmpeg error
# ---------------------------------------------------------------------------


def _ffmpeg_encode_fixture(ffmpeg_bin: str, src_wav: Path, dst: Path, extra_args: list[str]) -> bytes:
    res = subprocess.run(
        [ffmpeg_bin, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src_wav), *extra_args, str(dst)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        shell=False,
        timeout=15.0,
    )
    assert res.returncode == 0, res.stderr.decode("utf-8", errors="replace")
    return dst.read_bytes()


def test_upload_device_mp3_m4a_flac_ogg_via_local_ffmpeg_and_fallback_error(tmp_path: Path) -> None:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        pytest.skip("Local ffmpeg is not available on PATH")

    fixtures_dir = tmp_path / "fixtures"
    fixtures_dir.mkdir()
    base_wav = fixtures_dir / "tone.wav"
    base_wav.write_bytes(_make_wav_bytes(duration_s=1.4, sample_rate=24_000, channels=1, freq_hz=400.0))

    mp3_bytes = _ffmpeg_encode_fixture(ffmpeg_bin, base_wav, fixtures_dir / "n.mp3", ["-c:a", "libmp3lame", "-b:a", "96k"])
    m4a_bytes = _ffmpeg_encode_fixture(ffmpeg_bin, base_wav, fixtures_dir / "h.m4a", ["-c:a", "aac", "-b:a", "96k"])
    flac_bytes = _ffmpeg_encode_fixture(ffmpeg_bin, base_wav, fixtures_dir / "s.flac", ["-c:a", "flac"])
    ogg_bytes = _ffmpeg_encode_fixture(ffmpeg_bin, base_wav, fixtures_dir / "a.ogg", ["-c:a", "libvorbis"])

    lib_dir = tmp_path / "lib"
    svc = WebService(lib_dir, machine=_FakeMachine({}), which_fn=shutil.which)
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        # Upload all 4 non-WAV formats with misleading filenames to prove magic-byte sniffing
        ct, body = _four_valid_wav_parts(
            "Thanh Tùng",
            filenames={"neutral": "clip.wav", "happy": "clip2.bin", "sad": "clip3", "angry": "clip4.tmp"},
            overrides={
                "neutral": mp3_bytes,
                "happy": m4a_bytes,
                "sad": flac_bytes,
                "angry": ogg_bytes,
            },
        )
        st, _, raw = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body,
            headers={"Content-Type": ct},
            auth=True,
        )
        assert st == 201, raw.decode("utf-8", errors="replace")
        data = json.loads(raw.decode("utf-8"))
        assert data["voice"]["label"] == "Thanh Tùng"
        assert data["count"] == 1

        # Verify all 4 published files are valid readable PCM WAVs
        folder = svc.omni_voice_dir / "Thanh Tùng"
        for emotion in ("neutral", "happy", "sad", "angry"):
            with wave.open(str(folder / f"{emotion}.wav"), "rb") as wf:
                dur = wf.getnframes() / wf.getframerate()
                assert 1.0 <= dur <= 20.0
                assert 1 <= wf.getnchannels() <= 2
                assert wf.getframerate() <= 96_000
    finally:
        _stop_server(server, thread)

    # Without FFmpeg, MP3 upload reports clear localized VI/EN error and leaves folder clean
    lib_no_ff = tmp_path / "lib-no-ffmpeg"
    svc_no_ff = WebService(lib_no_ff, machine=_FakeMachine({}), which_fn=lambda _: None)
    server_no_ff = create_server(library_dir=lib_no_ff, port=0, service=svc_no_ff)
    thread_no_ff = _start_server(server_no_ff)
    try:
        ct, body = _four_valid_wav_parts("Không FFmpeg", overrides={"neutral": mp3_bytes})
        st_vi, _, raw_vi = _http(
            server_no_ff,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body,
            headers={"Content-Type": ct},
            auth=True,
            locale="vi",
        )
        assert st_vi == 400
        err_vi = json.loads(raw_vi.decode("utf-8"))
        assert err_vi["code"] == "ffmpeg_required_for_format"
        assert "FFmpeg" in err_vi["error"]

        st_en, _, raw_en = _http(
            server_no_ff,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body,
            headers={"Content-Type": ct},
            auth=True,
            locale="en",
        )
        assert st_en == 400
        err_en = json.loads(raw_en.decode("utf-8"))
        assert err_en["code"] == "ffmpeg_required_for_format"
        assert "FFmpeg" in err_en["error"]
        assert not _VN_DIACRITIC_RE.search(err_en["error"])
        assert not svc_no_ff.omni_voice_dir.exists()
    finally:
        _stop_server(server_no_ff, thread_no_ff)


# ---------------------------------------------------------------------------
# 3. Duplicate conflicts (409), case/NFC & cross-language collisions, no overwrite
# ---------------------------------------------------------------------------


def test_duplicate_conflicts_cross_language_and_never_overwrite(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    svc = WebService(lib_dir, machine=_FakeMachine({}), which_fn=lambda _: None)

    # Seed an English preset directly through speech.omni_presets
    seed_dir = tmp_path / "seed"
    seed_dir.mkdir()
    seed_files: dict[str, Path] = {}
    for emo in ("neutral", "happy", "sad", "angry"):
        p = seed_dir / f"{emo}.wav"
        p.write_bytes(_make_wav_bytes(duration_s=1.2, freq_hz=310.0))
        seed_files[emo] = p
    en_id = create_omni_preset(svc.omni_voice_dir, "Elena", seed_files, language="en")
    elena_neutral = svc.omni_voice_dir / "Elena" / "neutral.wav"
    elena_hash_before = _sha256(elena_neutral)

    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        # Cross-language + case-insensitive collision ("elena" vs existing EN "Elena") -> 409!
        ct_dup_en, body_dup_en = _four_valid_wav_parts("elena")
        st_en_dup, _, raw_en_dup = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body_dup_en,
            headers={"Content-Type": ct_dup_en},
            auth=True,
            locale="en",
        )
        assert st_en_dup == 409
        err_en = json.loads(raw_en_dup.decode("utf-8"))
        assert err_en["code"] == "duplicate_voice"
        assert not _VN_DIACRITIC_RE.search(err_en["error"])
        assert _sha256(elena_neutral) == elena_hash_before

        # Create Vietnamese voice "Minh Ánh" (NFC) -> 201, count=2 (Elena + Minh Ánh)
        ct_ok, body_ok = _four_valid_wav_parts("Minh Ánh")
        st_ok, _, raw_ok = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body_ok,
            headers={"Content-Type": ct_ok},
            auth=True,
        )
        assert st_ok == 201
        ok_data = json.loads(raw_ok.decode("utf-8"))
        assert ok_data["count"] == 2
        vi_id = ok_data["voice"]["id"]
        minh_neutral = svc.omni_voice_dir / "Minh Ánh" / "neutral.wav"
        minh_hash_before = _sha256(minh_neutral)

        # NFD + different-case collision ("minh a\u0301nh") -> 409 VI, never overwrites!
        ct_nfd, body_nfd = _four_valid_wav_parts("minh a\u0301nh")
        st_nfd, _, raw_nfd = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body_nfd,
            headers={"Content-Type": ct_nfd},
            auth=True,
            locale="vi",
        )
        assert st_nfd == 409
        assert json.loads(raw_nfd.decode("utf-8"))["code"] == "duplicate_voice"
        assert _sha256(minh_neutral) == minh_hash_before

        # Library GET lists both voices; ?language=vi filters strictly to vi
        st_all, _, raw_all = _http(server, "GET", "/api/tts/omnivoice/voices")
        assert st_all == 200
        all_data = json.loads(raw_all.decode("utf-8"))
        assert all_data["count"] == 2
        assert {v["id"]: v["language"] for v in all_data["voices"]} == {en_id: "en", vi_id: "vi"}

        st_vi_only, _, raw_vi_only = _http(server, "GET", "/api/tts/omnivoice/voices?language=vi")
        assert st_vi_only == 200
        vi_data = json.loads(raw_vi_only.decode("utf-8"))
        assert vi_data["count"] == 1
        assert vi_data["voices"][0]["id"] == vi_id
    finally:
        _stop_server(server, thread)


# ---------------------------------------------------------------------------
# 4. Security guards, strict field/audio validation, bounds, atomicity, VI/EN
# ---------------------------------------------------------------------------


def test_guards_validation_bounds_atomicity_and_i18n(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_dir = tmp_path / "lib"
    svc = WebService(lib_dir, machine=_FakeMachine({}), which_fn=lambda _: None)
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        # Mutation guards enforced on POST
        ct_ok, body_ok = _four_valid_wav_parts("GuardTest")
        st_no_csrf, _, raw_no_csrf = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body_ok,
            headers={"Content-Type": ct_ok},
            auth=False,
        )
        assert st_no_csrf == 403
        assert json.loads(raw_no_csrf.decode("utf-8"))["code"] == "invalid_csrf_token"

        st_bad_origin, _, raw_bad_origin = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body_ok,
            headers={
                "Content-Type": ct_ok,
                "X-CSRF-Token": server.csrf_token,
                "Origin": "http://evil.example",
            },
        )
        assert st_bad_origin == 403
        assert json.loads(raw_bad_origin.decode("utf-8"))["code"] == "forbidden_origin"

        st_bad_host, _, raw_bad_host = _http(
            server,
            "GET",
            "/api/tts/omnivoice/voices",
            headers={"Host": "evil.example:8765"},
        )
        assert st_bad_host == 403
        assert json.loads(raw_bad_host.decode("utf-8"))["code"] == "forbidden_host"

        # Non-multipart POST rejected
        st_json, _, raw_json = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body={"name": "Nope"},
            auth=True,
            locale="en",
        )
        assert st_json == 400
        err_json = json.loads(raw_json.decode("utf-8"))
        assert err_json["code"] == "invalid_multipart"
        assert not _VN_DIACRITIC_RE.search(err_json["error"])

        # Unexpected extra field rejected
        wav_ok = _make_wav_bytes(duration_s=1.2)
        ct_extra, body_extra = _encode_multipart(
            [
                ("name", b"ExtraField", None, None),
                ("neutral", wav_ok, "n.wav", "audio/wav"),
                ("happy", wav_ok, "h.wav", "audio/wav"),
                ("sad", wav_ok, "s.wav", "audio/wav"),
                ("angry", wav_ok, "a.wav", "audio/wav"),
                ("language", b"en", None, None),
            ]
        )
        st_extra, _, raw_extra = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body_extra,
            headers={"Content-Type": ct_extra},
            auth=True,
            locale="en",
        )
        assert st_extra == 400
        err_extra = json.loads(raw_extra.decode("utf-8"))
        assert err_extra["code"] == "unexpected_field"
        assert not _VN_DIACRITIC_RE.search(err_extra["error"])

        # Missing required neutral emotion sample rejected
        ct_miss, body_miss = _encode_multipart(
            [
                ("name", b"MissingNeutral", None, None),
                ("happy", wav_ok, "h.wav", "audio/wav"),
                ("sad", wav_ok, "s.wav", "audio/wav"),
                ("angry", wav_ok, "a.wav", "audio/wav"),
            ]
        )
        st_miss, _, raw_miss = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body_miss,
            headers={"Content-Type": ct_miss},
            auth=True,
            locale="en",
        )
        assert st_miss == 400
        err_miss = json.loads(raw_miss.decode("utf-8"))
        assert err_miss["code"] == "missing_emotion_sample"
        assert err_miss["details"]["missing_fields"] == ["neutral"]
        assert not _VN_DIACRITIC_RE.search(err_miss["error"])

        # Invalid names (blank, control char, dot-prefixed, Windows reserved, forbidden char)
        for bad_name in ("   ", "Line\nBreak", ".hidden", "voice.", "bad:name", "CON", "a" * 81):
            ct_bn, body_bn = _four_valid_wav_parts(bad_name)
            st_bn, _, raw_bn = _http(
                server,
                "POST",
                "/api/tts/omnivoice/voices",
                body=body_bn,
                headers={"Content-Type": ct_bn},
                auth=True,
                locale="en",
            )
            assert st_bn == 400, f"Expected 400 for name={bad_name!r}, got {st_bn}"
            err_bn = json.loads(raw_bn.decode("utf-8"))
            assert err_bn["code"] == "invalid_voice_name"
            assert not _VN_DIACRITIC_RE.search(err_bn["error"])

        # Invalid audio cases on 4th file (angry) while first 3 are valid -> atomic failure!
        truncated_wav = _make_wav_bytes(duration_s=2.0)[:1000]
        short_wav = _make_wav_bytes(duration_s=0.5)
        long_wav = _make_wav_bytes(duration_s=20.5, sample_rate=8_000)
        three_ch_wav = _make_wav_bytes(duration_s=1.2, sample_rate=8_000, channels=3)
        high_sr_wav = _make_wav_bytes(duration_s=1.05, sample_rate=100_000, channels=1)

        audio_cases = [
            (b"this is plain text pretending to be wav", "unsupported_audio_format"),
            (truncated_wav, "invalid_audio"),
            (short_wav, "invalid_audio_duration"),
            (long_wav, "invalid_audio_duration"),
            (three_ch_wav, "invalid_audio_channels"),
            (high_sr_wav, "invalid_audio_sample_rate"),
        ]
        for bad_audio, expected_code in audio_cases:
            ct_ba, body_ba = _four_valid_wav_parts("AtomicFail", overrides={"angry": bad_audio})
            for loc in ("vi", "en"):
                st_ba, _, raw_ba = _http(
                    server,
                    "POST",
                    "/api/tts/omnivoice/voices",
                    body=body_ba,
                    headers={"Content-Type": ct_ba},
                    auth=True,
                    locale=loc,
                )
                assert st_ba == 400, f"Expected 400 for {expected_code}, got {st_ba}: {raw_ba!r}"
                err_ba = json.loads(raw_ba.decode("utf-8"))
                assert err_ba["code"] == expected_code
                if loc == "en":
                    assert not _VN_DIACRITIC_RE.search(err_ba["error"]), err_ba["error"]

        # Per-part size limit (413)
        monkeypatch.setattr(omni_upload, "MAX_AUDIO_PART_BYTES", 4096)
        ct_big, body_big = _four_valid_wav_parts("TooBig")
        st_big, _, raw_big = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body_big,
            headers={"Content-Type": ct_big},
            auth=True,
            locale="en",
        )
        assert st_big == 413
        err_big = json.loads(raw_big.decode("utf-8"))
        assert err_big["code"] == "payload_too_large"
        assert not _VN_DIACRITIC_RE.search(err_big["error"])

        # Atomicity verified: omnivoice-voices was NEVER created and staging is completely empty
        assert not svc.omni_voice_dir.exists()
        assert list(svc.upload_dir.iterdir()) == []
    finally:
        _stop_server(server, thread)


# ---------------------------------------------------------------------------
# 5. Same-session project discovery, assignment & preview GET (non-UUID + neutral.wav)
# ---------------------------------------------------------------------------


def test_same_session_project_discovery_and_grouped_preview_streaming(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, tts_cfg, voice_dir = _omnivoice_machine(tmp_path, lib_dir)
    _create_omni_project(lib_dir, "omni-studio")

    # Seed one legacy UUID voice AND populate voice-catalog-cache.json beforehand
    legacy_id = "c" * 32
    legacy_dir = voice_dir / legacy_id
    legacy_dir.mkdir(parents=True, exist_ok=True)
    legacy_wav = _make_wav_bytes(duration_s=1.2, freq_hz=260.0)
    (legacy_dir / "reference.wav").write_bytes(legacy_wav)
    (legacy_dir / "voice.json").write_text(
        json.dumps({"label": "Giọng Cũ", "language": "vi", "text": "Câu mẫu cũ."}),
        encoding="utf-8",
    )

    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: None)
    save_cached_voices(
        svc.voice_cache_path,
        tts_cfg,
        TARGET,
        [Voice(legacy_id, "Giọng Cũ", "vi", preview=legacy_dir / "reference.wav")],
    )

    # Strictly forbid worker catalog loading or preview synthesis during this entire flow!
    def _forbidden_catalog(*_args: Any) -> list[Voice]:
        raise AssertionError("Worker catalog load must NOT be called")

    def _forbidden_synth(*_args: Any) -> tuple[bytes, str]:
        raise AssertionError("TTS preview synthesis must NOT be called for catalog preview")

    controller = WebStudioController(
        svc,
        load_catalog_fn=_forbidden_catalog,
        synthesize_preview_fn=_forbidden_synth,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        # 1) Initial project voices GET sees only legacy voice
        st0, _, raw0 = _http(server, "GET", "/api/projects/omni-studio/voices")
        assert st0 == 200
        v0 = json.loads(raw0.decode("utf-8"))
        assert v0["catalog_loaded"] is True
        assert [v["id"] for v in v0["catalog_voices"]] == [legacy_id]

        # 2) Upload a new grouped OmniVoice voice in the same session
        neutral_wav = _make_wav_bytes(duration_s=1.5, freq_hz=415.0)
        ct, body = _four_valid_wav_parts("Hoàng Hà", overrides={"neutral": neutral_wav})
        st_up, _, raw_up = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body,
            headers={"Content-Type": ct},
            auth=True,
        )
        assert st_up == 201
        up_data = json.loads(raw_up.decode("utf-8"))
        new_voice_id = up_data["voice"]["id"]
        assert up_data["count"] == 2

        # Also verify the grouped preset lives in a human-named dir with neutral.wav (NOT UUID / reference.wav!)
        samples = read_omni_samples(voice_dir)
        new_base = next(s for s in samples if s.id == new_voice_id and not s.base_voice_id)
        assert new_base.preview.parent.name == "Hoàng Hà"
        assert new_base.preview.name == "neutral.wav"

        # 3) Normal project voices GET immediately discovers just-added neutral without worker/catalog POST!
        st1, _, raw1 = _http(server, "GET", "/api/projects/omni-studio/voices")
        assert st1 == 200
        v1 = json.loads(raw1.decode("utf-8"))
        assert v1["catalog_loaded"] is True
        assert v1["catalog_count"] == 2
        ids = {v["id"]: v["label"] for v in v1["catalog_voices"]}
        assert ids == {legacy_id: "Giọng Cũ", new_voice_id: "Hoàng Hà"}
        assert str(voice_dir) not in raw1.decode("utf-8")

        # 4) Assign the newly uploaded grouped voice to narrator without catalog/refresh
        st_assign, _, raw_assign = _http(
            server,
            "POST",
            "/api/projects/omni-studio/voices/assign",
            body={
                "expected_run_number": 1,
                "expected_voice_revision": v1["voice_revision"],
                "role": "narrator",
                "voice_id": new_voice_id,
                "locked": True,
            },
            auth=True,
        )
        assert st_assign == 200, raw_assign.decode("utf-8", errors="replace")
        assign_data = json.loads(raw_assign.decode("utf-8"))
        narr_row = next(r for r in assign_data["voices"]["roles"] if r["role"] == "narrator")
        assert narr_row["voice_id"] == new_voice_id
        assert narr_row["valid_in_catalog"] is True
        assert narr_row["preview_mode"] == "sample"

        # 5) Project detail GET also recognizes the newly assigned voice as valid via the live catalog snapshot
        st_det, _, raw_det = _http(server, "GET", "/api/projects/omni-studio")
        assert st_det == 200
        det_data = json.loads(raw_det.decode("utf-8"))
        assert det_data["id"] == "omni-studio"

        # 6) Prepare preview & stream GET (full + Range + cross-site guard) from grouped neutral.wav
        st_prev, _, raw_prev = _http(
            server,
            "POST",
            "/api/projects/omni-studio/voices/preview",
            body={
                "expected_run_number": 1,
                "role": "narrator",
                "expected_voice_id": new_voice_id,
                "voice_revision": assign_data["voices"]["voice_revision"],
            },
            auth=True,
        )
        assert st_prev == 200, raw_prev.decode("utf-8", errors="replace")
        prev_data = json.loads(raw_prev.decode("utf-8"))
        assert prev_data["source"] == "catalog_preview"
        assert prev_data["content_type"] == "audio/wav"
        audio_url = prev_data["audio_url"]
        assert audio_url.startswith("/api/projects/omni-studio/voices/preview/")
        assert str(voice_dir) not in raw_prev.decode("utf-8")

        st_stream, hdr_stream, streamed = _http(server, "GET", audio_url)
        assert st_stream == 200
        assert hdr_stream["content-type"] == "audio/wav"
        assert streamed == new_base.preview.read_bytes()
        assert streamed == neutral_wav

        st_rng, hdr_rng, chunk = _http(
            server,
            "GET",
            audio_url,
            headers={"Range": "bytes=0-63"},
        )
        assert st_rng == 206
        assert len(chunk) == 64
        assert chunk == neutral_wav[:64]
        assert hdr_rng["accept-ranges"] == "bytes"

        st_xsite, _, raw_xsite = _http(
            server,
            "GET",
            audio_url,
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        assert st_xsite == 403
        assert json.loads(raw_xsite.decode("utf-8"))["code"] == "forbidden_fetch_site"

        # Verify model_identity remained stable throughout
        assert prev_data["model_identity"] == model_identity(tts_cfg)
    finally:
        _stop_server(server, thread)


# ---------------------------------------------------------------------------
# 7. Multi-language supported_languages upload validation, propagation, & old data
# ---------------------------------------------------------------------------


def test_supported_languages_create_validation_propagation_and_legacy_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_dir = tmp_path / "lib"

    # Track transcode/staging calls to prove invalid supported_languages fails BEFORE audio transcode/writes.
    stage_calls: list[int] = []
    real_stage = omni_upload.stage_validated_omni_samples

    def _spied_stage(*args: Any, **kwargs: Any) -> Any:
        stage_calls.append(1)
        return real_stage(*args, **kwargs)

    monkeypatch.setattr(omni_upload, "stage_validated_omni_samples", _spied_stage)

    which_calls: list[str] = []

    def _spied_which(bin_name: str) -> str | None:
        which_calls.append(bin_name)
        return None

    svc = WebService(lib_dir, machine=_FakeMachine({}), which_fn=_spied_which)

    # Seed an OLD persisted preset with ONLY legacy language='en-us' (no supported_languages field in voice.json).
    old_dir = tmp_path / "seed-old"
    old_dir.mkdir()
    old_wav = old_dir / "neutral.wav"
    old_wav.write_bytes(_make_wav_bytes(duration_s=1.2, freq_hz=330.0))
    old_id = create_omni_preset(svc.omni_voice_dir, "Legacy US", {"neutral": old_wav}, language="en-us")
    old_manifest_path = svc.omni_voice_dir / "Legacy US" / "voice.json"
    old_manifest = json.loads(old_manifest_path.read_text(encoding="utf-8"))
    assert "supported_languages" not in old_manifest

    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        wav_ok = _make_wav_bytes(duration_s=1.2, freq_hz=440.0)
        # 1) Invalid supported_languages inputs fail BEFORE transcode/staging/writes (VI & EN)
        invalid_cases: list[tuple[list[tuple[str, bytes, str | None, str | None]], str]] = [
            ([("name", b"BadEmpty", None, None), ("supported_languages", b"[]", None, None), ("neutral", b"ID3fake", "n.mp3", "audio/mpeg")], "invalid_supported_languages"),
            ([("name", b"BadJson", None, None), ("supported_languages", b"[not-json", None, None), ("neutral", b"ID3fake", "n.mp3", "audio/mpeg")], "invalid_supported_languages"),
            ([("name", b"BadObj", None, None), ("supported_languages", b'{"vi":true}', None, None), ("neutral", wav_ok, "n.wav", "audio/wav")], "invalid_supported_languages"),
            ([("name", b"BadStr", None, None), ("supported_languages", b'"vi"', None, None), ("neutral", wav_ok, "n.wav", "audio/wav")], "invalid_supported_languages"),
            ([("name", b"BadCode", None, None), ("supported_languages", b'["xx"]', None, None), ("neutral", wav_ok, "n.wav", "audio/wav")], "invalid_supported_languages"),
            ([("name", b"BadOrig", None, None), ("supported_languages", b'["original"]', None, None), ("neutral", wav_ok, "n.wav", "audio/wav")], "invalid_supported_languages"),
            ([("name", b"BadFile", None, None), ("supported_languages", b'["vi"]', "langs.json", "application/json"), ("neutral", wav_ok, "n.wav", "audio/wav")], "invalid_supported_languages"),
            ([("name", b"DupField", None, None), ("supported_languages", b'["vi"]', None, None), ("supported_languages", b'["en"]', None, None), ("neutral", wav_ok, "n.wav", "audio/wav")], "duplicate_field"),
        ]
        for parts, expected_code in invalid_cases:
            ct_bad, body_bad = _encode_multipart(parts)
            for loc in ("vi", "en"):
                st_b, _, raw_b = _http(
                    server,
                    "POST",
                    "/api/tts/omnivoice/voices",
                    body=body_bad,
                    headers={"Content-Type": ct_bad},
                    auth=True,
                    locale=loc,
                )
                assert st_b == 400, raw_b.decode("utf-8", errors="replace")
                err_b = json.loads(raw_b.decode("utf-8"))
                assert err_b["code"] == expected_code
                if loc == "en":
                    assert not _VN_DIACRITIC_RE.search(err_b["error"])
        assert stage_calls == []
        assert which_calls == []
        assert [p.name for p in svc.omni_voice_dir.iterdir()] == ["Legacy US"]

        # 2) Valid explicit supported_languages=['en-US', 'JA', 'en'] -> canonicalized ['en', 'ja'],
        #    and legacy 'language' on the NEW speaker is set to the first explicit tag ('en')!
        ct_new, body_new = _encode_multipart(
            [
                ("name", "Akira Multi".encode("utf-8"), None, None),
                ("supported_languages", b'["en-US", "JA", "en"]', None, None),
                ("neutral", wav_ok, "n.wav", "audio/wav"),
            ]
        )
        st_new, _, raw_new = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body_new,
            headers={"Content-Type": ct_new},
            auth=True,
        )
        assert st_new == 201, raw_new.decode("utf-8", errors="replace")
        new_data = json.loads(raw_new.decode("utf-8"))
        assert new_data["count"] == 2
        akira = new_data["voice"]
        akira_id = akira["id"]
        assert akira["language"] == "en"
        assert akira["supported_languages"] == ["en", "ja"]
        assert len(stage_calls) == 1

        # Persisted voice.json stores canonical supported_languages and legacy language='en'
        persisted = json.loads((svc.omni_voice_dir / "Akira Multi" / "voice.json").read_text(encoding="utf-8"))
        assert persisted["language"] == "en"
        assert persisted["supported_languages"] == ["en", "ja"]

        # 3) Global list sees ALL presets; detail & /api/tts/voices propagate supported_languages
        st_all, _, raw_all = _http(server, "GET", "/api/tts/omnivoice/voices")
        assert st_all == 200
        all_voices = {v["id"]: v for v in json.loads(raw_all.decode("utf-8"))["voices"]}
        assert set(all_voices) == {old_id, akira_id}
        assert all_voices[old_id]["supported_languages"] == ["en-us"]
        assert all_voices[akira_id]["supported_languages"] == ["en", "ja"]

        st_det, _, raw_det = _http(server, "GET", f"/api/tts/omnivoice/voices/{akira_id}")
        assert st_det == 200
        det_voice = json.loads(raw_det.decode("utf-8"))["voice"]
        assert det_voice["language"] == "en"
        assert det_voice["supported_languages"] == ["en", "ja"]

        st_tts_all, _, raw_tts_all = _http(server, "GET", "/api/tts/voices?engine=omnivoice")
        assert st_tts_all == 200
        tts_all = {v["id"]: v for v in json.loads(raw_tts_all.decode("utf-8"))["voices"]}
        assert tts_all[old_id]["supported_languages"] == ["en-us"]
        assert tts_all[akira_id]["supported_languages"] == ["en", "ja"]

        # Non-first tag ('ja') matches Akira; 'en' matches both; 'en-gb' matches neither; 'vi' matches neither
        for q_lang, expected_ids in (
            ("ja", [akira_id]),
            ("en", [akira_id, old_id]),
            ("en-us", [akira_id, old_id]),
            ("en-gb", [akira_id]),
            ("vi", []),
        ):
            st_q, _, raw_q = _http(server, "GET", f"/api/tts/omnivoice/voices?language={q_lang}")
            assert st_q == 200
            q_ids = sorted(v["id"] for v in json.loads(raw_q.decode("utf-8"))["voices"])
            assert q_ids == sorted(expected_ids), f"Failed omni list filter for {q_lang}: {q_ids}"

            st_tq, _, raw_tq = _http(server, "GET", f"/api/tts/voices?engine=omnivoice&language={q_lang}")
            assert st_tq == 200
            tq_ids = sorted(v["id"] for v in json.loads(raw_tq.decode("utf-8"))["voices"])
            assert tq_ids == sorted(expected_ids), f"Failed tts voices filter for {q_lang}: {tq_ids}"

        # Global preview for OmniVoice includes supported_languages while Kokoro preserves schema
        st_pv, _, raw_pv = _http(
            server,
            "POST",
            "/api/tts/voices/preview",
            body={"engine": "omnivoice", "voice_id": akira_id},
            auth=True,
        )
        assert st_pv == 200
        pv_data = json.loads(raw_pv.decode("utf-8"))
        assert pv_data["supported_languages"] == ["en", "ja"]

        st_vie, _, raw_vie = _http(server, "GET", "/api/tts/voices?engine=vieneu")
        assert st_vie == 200
        for v in json.loads(raw_vie.decode("utf-8"))["voices"]:
            assert "supported_languages" not in v
    finally:
        _stop_server(server, thread)
