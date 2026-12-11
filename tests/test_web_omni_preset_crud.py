"""Focused backend tests for OmniVoice preset CRUD (POST multi-neutral/optional, GET detail, PATCH, DELETE)."""

from __future__ import annotations

import hashlib
from http.client import HTTPConnection
import io
import json
import math
from pathlib import Path
import re
import sqlite3
import struct
import sys
import threading
from typing import Any
from urllib.parse import quote
import wave

import pytest

from story_audiobook.pipeline.voice_policy import save_voice_policy
from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects import project_runs
from story_audiobook.projects.editions import record_volume_source_language, set_selected_edition_language
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.local_tts import TtsConfig, Voice, model_identity
from story_audiobook.speech.omni_presets import read_omni_samples
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web import omni_upload
from story_audiobook.web.i18n import LOCALE_HEADER
from story_audiobook.web.service import WebServiceError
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
    duration_s: float = 1.2,
    sample_rate: int = 16_000,
    channels: int = 1,
    freq_hz: float = 440.0,
) -> bytes:
    total_frames = int(round(sample_rate * duration_s))
    buf = io.BytesIO()
    frame = bytearray()
    for i in range(total_frames):
        sample = int(20_000 * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
        packed = struct.pack("<h", sample)
        for _ in range(channels):
            frame.extend(packed)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frame))
    return buf.getvalue()


def _encode_multipart(
    parts: list[tuple[str, bytes, str | None, str | None]],
    *,
    boundary: str = "----StoryAudiobookOmniCrudBoundary",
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


def _create_project(lib_dir: Path, slug: str, *, title: str = "Truyện Kiểm Thử", volumes: int = 1) -> Path:
    proj_dir = lib_dir / slug
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", title)
        proj.set_setting("target_language", TARGET)
        for v_idx in range(1, volumes + 1):
            src = lib_dir / f"{slug}-v{v_idx}.txt"
            text = f"Lời mở đầu tập {v_idx}. Nhân vật nói chuyện."
            src.write_text(text, encoding="utf-8")
            proj.append_volume(src, [DraftChapter(f"Chương {v_idx}", text)])
            ch = proj.chapters()[-1]
            with proj.script_transaction():
                proj.apply_analysis(
                    ch.id,
                    0,
                    len(text),
                    [AnalysisSpan(0, len(text), "character", f"Nhân Vật {v_idx}")],
                    [],
                    {},
                )
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'analyze','','done')", (ch.id,))
                sp = proj.spans(ch.id)[0]
                proj.save_generated(ch.id, TARGET, {sp.id: text})
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'translate',?,'done')", (ch.id, TARGET))
    return proj_dir


def _forbidden_catalog(*_args: Any) -> list[Voice]:
    raise AssertionError("Worker catalog load must NOT be called")


def _forbidden_synth(*_args: Any) -> tuple[bytes, str]:
    raise AssertionError("TTS preview synthesis must NOT be called")


# ---------------------------------------------------------------------------
# 1. Create (neutral-only + multi-neutral + optional emotions), GET detail, PATCH, preview cache
# ---------------------------------------------------------------------------


def test_create_get_patch_multi_neutral_optional_emotions_and_preview_cache(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, _, _ = _omnivoice_machine(tmp_path, lib_dir)
    machine_before = machine.snapshot()
    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: None)
    controller = WebStudioController(
        svc,
        load_catalog_fn=_forbidden_catalog,
        synthesize_preview_fn=_forbidden_synth,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        # Unknown ID before folder exists -> 404 and never creates omnivoice-voices/
        st_404, _, raw_404 = _http(server, "GET", "/api/tts/omnivoice/voices/nonexistent", locale="en")
        assert st_404 == 404
        err_404 = json.loads(raw_404.decode("utf-8"))
        assert err_404["code"] == "voice_not_found"
        assert not _VN_DIACRITIC_RE.search(err_404["error"])
        assert not svc.omni_voice_dir.exists()

        # POST 1: Neutral-only voice (no happy/sad/angry) -> 201 {voice:{id,label,language}, count}
        wav_a = _make_wav_bytes(freq_hz=300.0)
        ct_a, body_a = _encode_multipart(
            [
                ("name", "An Nhiên".encode("utf-8"), None, None),
                ("neutral", wav_a, "n1.wav", "audio/wav"),
            ]
        )
        st_a, _, raw_a = _http(server, "POST", "/api/tts/omnivoice/voices", body=body_a, headers={"Content-Type": ct_a}, auth=True)
        assert st_a == 201, raw_a.decode("utf-8", errors="replace")
        data_a = json.loads(raw_a.decode("utf-8"))
        assert data_a["count"] == 1
        assert set(data_a["voice"].keys()) == {"id", "label", "language", "supported_languages"}
        assert data_a["voice"]["supported_languages"] == ["vi"]
        id_a = data_a["voice"]["id"]

        # GET detail for voice A
        st_ga, _, raw_ga = _http(server, "GET", f"/api/tts/omnivoice/voices/{quote(id_a, safe='')}")
        assert st_ga == 200
        ga_text = raw_ga.decode("utf-8")
        assert str(lib_dir) not in ga_text
        assert "omnivoice-voices" not in ga_text
        ga = json.loads(ga_text)["voice"]
        assert ga["id"] == id_a
        assert ga["label"] == "An Nhiên"
        assert ga["language"] == "vi"
        assert ga["supported_languages"] == ["vi"]
        assert ga["revision"]
        assert ga["samples"] == {"neutral": 1, "happy": 0, "sad": 0, "angry": 0}

        # POST 2: Repeated neutral (3 clips) + optional happy -> 201
        wav_b1 = _make_wav_bytes(freq_hz=350.0)
        wav_b2 = _make_wav_bytes(freq_hz=420.0)
        wav_b3 = _make_wav_bytes(freq_hz=510.0)
        wav_bh = _make_wav_bytes(freq_hz=600.0)
        ct_b, body_b = _encode_multipart(
            [
                ("name", "Bảo Châu".encode("utf-8"), None, None),
                ("neutral", wav_b1, "n1.wav", "audio/wav"),
                ("neutral", wav_b2, "n2.wav", "audio/wav"),
                ("neutral", wav_b3, "n3.wav", "audio/wav"),
                ("happy", wav_bh, "h.wav", "audio/wav"),
            ]
        )
        st_b, _, raw_b = _http(server, "POST", "/api/tts/omnivoice/voices", body=body_b, headers={"Content-Type": ct_b}, auth=True)
        assert st_b == 201, raw_b.decode("utf-8", errors="replace")
        data_b = json.loads(raw_b.decode("utf-8"))
        assert data_b["count"] == 2
        id_b = data_b["voice"]["id"]

        st_gb, _, raw_gb = _http(server, "GET", f"/api/tts/omnivoice/voices/{quote(id_b, safe='')}")
        assert st_gb == 200
        gb = json.loads(raw_gb.decode("utf-8"))["voice"]
        assert gb["samples"] == {"neutral": 3, "happy": 1, "sad": 0, "angry": 0}
        rev_b1 = gb["revision"]

        # Prepare global previews for BOTH A and B before editing B
        st_pa, _, raw_pa = _http(
            server, "POST", "/api/tts/voices/preview", body={"engine": "omnivoice", "voice_id": id_a}, auth=True
        )
        assert st_pa == 200
        url_pa = json.loads(raw_pa.decode("utf-8"))["audio_url"]

        st_pb1, _, raw_pb1 = _http(
            server, "POST", "/api/tts/voices/preview", body={"engine": "omnivoice", "voice_id": id_b}, auth=True
        )
        assert st_pb1 == 200
        url_pb1 = json.loads(raw_pb1.decode("utf-8"))["audio_url"]
        st_sb1, _, bytes_pb1 = _http(server, "GET", url_pb1)
        assert st_sb1 == 200
        assert bytes_pb1 == wav_b1  # first neutral is primary!

        # PATCH B: rename + add sad + select primary_neutral=2 (keeping existing neutrals & happy!)
        wav_bs = _make_wav_bytes(freq_hz=260.0)
        ct_p1, body_p1 = _encode_multipart(
            [
                ("revision", rev_b1.encode("utf-8"), None, None),
                ("name", "Bảo Châu Mới".encode("utf-8"), None, None),
                ("sad", wav_bs, "sad.wav", "audio/wav"),
                ("primary_neutral", b"2", None, None),
            ]
        )
        st_p1, _, raw_p1 = _http(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{quote(id_b, safe='')}",
            body=body_p1,
            headers={"Content-Type": ct_p1},
            auth=True,
        )
        assert st_p1 == 200, raw_p1.decode("utf-8", errors="replace")
        p1_text = raw_p1.decode("utf-8")
        assert str(lib_dir) not in p1_text
        p1_data = json.loads(p1_text)
        assert p1_data["count"] == 2
        v_p1 = p1_data["voice"]
        assert v_p1["id"] == id_b
        assert v_p1["label"] == "Bảo Châu Mới"
        assert v_p1["samples"] == {"neutral": 3, "happy": 1, "sad": 1, "angry": 0}
        rev_b2 = v_p1["revision"]
        assert rev_b2 != rev_b1

        # Preview cache check: old token for B was invalidated, unrelated token for A is STILL REUSED!
        st_old_b, _, _ = _http(server, "GET", url_pb1)
        assert st_old_b == 404
        st_keep_a, _, bytes_keep_a = _http(server, "GET", url_pa)
        assert st_keep_a == 200
        assert bytes_keep_a == wav_a

        # Fresh preview for B now streams wav_b2 (the 2nd neutral promoted by primary_neutral=2)!
        st_pb2, _, raw_pb2 = _http(
            server, "POST", "/api/tts/voices/preview", body={"engine": "omnivoice", "voice_id": id_b}, auth=True
        )
        assert st_pb2 == 200
        st_sb2, _, bytes_pb2 = _http(server, "GET", json.loads(raw_pb2.decode("utf-8"))["audio_url"])
        assert st_sb2 == 200
        assert bytes_pb2 == wav_b2

        # PATCH B again: replace whole neutral set with 2 new files + remove happy,sad
        wav_new1 = _make_wav_bytes(freq_hz=710.0)
        wav_new2 = _make_wav_bytes(freq_hz=770.0)
        ct_p2, body_p2 = _encode_multipart(
            [
                ("revision", rev_b2.encode("utf-8"), None, None),
                ("neutral", wav_new1, "new1.wav", "audio/wav"),
                ("neutral", wav_new2, "new2.wav", "audio/wav"),
                ("remove", b"happy, sad", None, None),
            ]
        )
        st_p2, _, raw_p2 = _http(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{quote(id_b, safe='')}",
            body=body_p2,
            headers={"Content-Type": ct_p2},
            auth=True,
        )
        assert st_p2 == 200, raw_p2.decode("utf-8", errors="replace")
        v_p2 = json.loads(raw_p2.decode("utf-8"))["voice"]
        assert v_p2["label"] == "Bảo Châu Mới"  # omitted name preserved
        assert v_p2["samples"] == {"neutral": 2, "happy": 0, "sad": 0, "angry": 0}
        rev_b3 = v_p2["revision"]
        assert rev_b3 != rev_b2

        # Fresh preview for B streams first new neutral clip (wav_new1)
        st_pb3, _, raw_pb3 = _http(
            server, "POST", "/api/tts/voices/preview", body={"engine": "omnivoice", "voice_id": id_b}, auth=True
        )
        assert st_pb3 == 200
        st_sb3, _, bytes_pb3 = _http(server, "GET", json.loads(raw_pb3.decode("utf-8"))["audio_url"])
        assert st_sb3 == 200
        assert bytes_pb3 == wav_new1

        # Case-only rename on Windows ("Bảo Châu Mới" -> "bảo châu mới") succeeds without duplicate conflict
        ct_case, body_case = _encode_multipart(
            [
                ("revision", rev_b3.encode("utf-8"), None, None),
                ("name", "bảo châu mới".encode("utf-8"), None, None),
            ]
        )
        st_case, _, raw_case = _http(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{quote(id_b, safe='')}",
            body=body_case,
            headers={"Content-Type": ct_case},
            auth=True,
        )
        assert st_case == 200, raw_case.decode("utf-8", errors="replace")
        assert json.loads(raw_case.decode("utf-8"))["voice"]["label"] == "bảo châu mới"

        # Machine settings were completely untouched!
        assert machine.snapshot() == machine_before
        assert list(svc.upload_dir.iterdir()) == []
    finally:
        _stop_server(server, thread)


# ---------------------------------------------------------------------------
# 2. Guards, validation, duplicate rename, stale revision, bounds, VI/EN i18n
# ---------------------------------------------------------------------------


def test_crud_guards_validation_stale_duplicate_and_bounds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_dir = tmp_path / "lib"
    svc = WebService(lib_dir, machine=_FakeMachine({}), which_fn=lambda _: None)
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        wav_ok = _make_wav_bytes(duration_s=1.2)
        # Create two voices
        ct1, b1 = _encode_multipart([("name", b"Voice One", None, None), ("neutral", wav_ok, "n.wav", "audio/wav")])
        st1, _, r1 = _http(server, "POST", "/api/tts/omnivoice/voices", body=b1, headers={"Content-Type": ct1}, auth=True)
        assert st1 == 201
        id1 = json.loads(r1.decode("utf-8"))["voice"]["id"]

        ct2, b2 = _encode_multipart([("name", b"Voice Two", None, None), ("neutral", wav_ok, "n.wav", "audio/wav")])
        st2, _, r2 = _http(server, "POST", "/api/tts/omnivoice/voices", body=b2, headers={"Content-Type": ct2}, auth=True)
        assert st2 == 201
        id2 = json.loads(r2.decode("utf-8"))["voice"]["id"]

        st_d1, _, raw_d1 = _http(server, "GET", f"/api/tts/omnivoice/voices/{id1}")
        assert st_d1 == 200
        rev1 = json.loads(raw_d1.decode("utf-8"))["voice"]["revision"]

        # Security guards on GET detail, PATCH, DELETE
        st_gh, _, raw_gh = _http(server, "GET", f"/api/tts/omnivoice/voices/{id1}", headers={"Host": "evil.example:8765"})
        assert st_gh == 403
        assert json.loads(raw_gh.decode("utf-8"))["code"] == "forbidden_host"

        ct_rename, body_rename = _encode_multipart(
            [("revision", rev1.encode("utf-8"), None, None), ("name", b"Renamed", None, None)]
        )
        for method, req_body, extra_hdrs in (
            ("PATCH", body_rename, {"Content-Type": ct_rename}),
            ("DELETE", json.dumps({"revision": rev1}).encode("utf-8"), {"Content-Type": "application/json"}),
        ):
            # Missing CSRF -> 403
            st_c, _, raw_c = _http(server, method, f"/api/tts/omnivoice/voices/{id1}", body=req_body, headers=extra_hdrs)
            assert st_c == 403
            assert json.loads(raw_c.decode("utf-8"))["code"] == "invalid_csrf_token"

            # Bad Origin -> 403
            st_o, _, raw_o = _http(
                server,
                method,
                f"/api/tts/omnivoice/voices/{id1}",
                body=req_body,
                headers={**extra_hdrs, "X-CSRF-Token": server.csrf_token, "Origin": "http://evil.example"},
            )
            assert st_o == 403
            assert json.loads(raw_o.decode("utf-8"))["code"] == "forbidden_origin"

            # Cross-site Sec-Fetch-Site -> 403
            st_s, _, raw_s = _http(
                server,
                method,
                f"/api/tts/omnivoice/voices/{id1}",
                body=req_body,
                headers={**extra_hdrs, "X-CSRF-Token": server.csrf_token, "Sec-Fetch-Site": "cross-site"},
            )
            assert st_s == 403
            assert json.loads(raw_s.decode("utf-8"))["code"] == "forbidden_fetch_site"

        # Repeated optional emotion on POST rejected
        ct_dup_opt, body_dup_opt = _encode_multipart(
            [
                ("name", b"DupHappy", None, None),
                ("neutral", wav_ok, "n.wav", "audio/wav"),
                ("happy", wav_ok, "h1.wav", "audio/wav"),
                ("happy", wav_ok, "h2.wav", "audio/wav"),
            ]
        )
        st_do, _, raw_do = _http(
            server, "POST", "/api/tts/omnivoice/voices", body=body_dup_opt, headers={"Content-Type": ct_dup_opt}, auth=True, locale="en"
        )
        assert st_do == 400
        assert json.loads(raw_do.decode("utf-8"))["code"] == "duplicate_field"

        # PATCH validation failures (localized VI & EN)
        patch_bad_cases: list[tuple[list[tuple[str, bytes, str | None, str | None]], int, str]] = [
            ([("name", b"NoRev", None, None)], 400, "invalid_revision"),
            ([("revision", b"stale-rev-xyz", None, None), ("name", b"NewName", None, None)], 409, "stale_revision"),
            ([("revision", rev1.encode("utf-8"), None, None), ("name", b"voice two", None, None)], 409, "duplicate_voice"),
            ([("revision", rev1.encode("utf-8"), None, None), ("remove", b"neutral", None, None)], 400, "cannot_remove_neutral"),
            ([("revision", rev1.encode("utf-8"), None, None), ("remove", b"excited", None, None)], 400, "invalid_remove_emotion"),
            (
                [
                    ("revision", rev1.encode("utf-8"), None, None),
                    ("happy", wav_ok, "h.wav", "audio/wav"),
                    ("remove", b"happy", None, None),
                ],
                400,
                "conflicting_emotion_update",
            ),
            ([("revision", rev1.encode("utf-8"), None, None), ("primary_neutral", b"0", None, None)], 400, "invalid_primary_neutral"),
            ([("revision", rev1.encode("utf-8"), None, None), ("primary_neutral", b"2", None, None)], 400, "invalid_primary_neutral"),
            (
                [
                    ("revision", rev1.encode("utf-8"), None, None),
                    ("neutral", wav_ok, "n.wav", "audio/wav"),
                    ("primary_neutral", b"1", None, None),
                ],
                400,
                "invalid_primary_neutral",
            ),
        ]
        for parts, exp_status, exp_code in patch_bad_cases:
            ct_bad, body_bad = _encode_multipart(parts)
            for loc in ("vi", "en"):
                st_b, _, raw_b = _http(
                    server,
                    "PATCH",
                    f"/api/tts/omnivoice/voices/{id1}",
                    body=body_bad,
                    headers={"Content-Type": ct_bad},
                    auth=True,
                    locale=loc,
                )
                assert st_b == exp_status, f"Expected {exp_status} for {exp_code}, got {st_b}: {raw_b!r}"
                err_b = json.loads(raw_b.decode("utf-8"))
                assert err_b["code"] == exp_code
                if loc == "en":
                    assert not _VN_DIACRITIC_RE.search(err_b["error"]), err_b["error"]

        # DELETE missing revision -> 400, stale revision -> 409, unknown ID -> 404
        st_dm, _, raw_dm = _http(server, "DELETE", f"/api/tts/omnivoice/voices/{id1}", body={}, auth=True, locale="en")
        assert st_dm == 400
        assert json.loads(raw_dm.decode("utf-8"))["code"] == "invalid_revision"

        st_ds, _, raw_ds = _http(
            server, "DELETE", f"/api/tts/omnivoice/voices/{id1}", body={"revision": "wrong-rev"}, auth=True, locale="en"
        )
        assert st_ds == 409
        err_ds = json.loads(raw_ds.decode("utf-8"))
        assert err_ds["code"] == "stale_revision"
        assert not _VN_DIACRITIC_RE.search(err_ds["error"])

        st_du, _, raw_du = _http(
            server, "DELETE", "/api/tts/omnivoice/voices/unknown-id", body={"revision": rev1}, auth=True, locale="en"
        )
        assert st_du == 404
        assert json.loads(raw_du.decode("utf-8"))["code"] == "voice_not_found"

        # Overall multipart bound enforced on PATCH (413)
        monkeypatch.setattr(omni_upload, "MAX_AUDIO_PART_BYTES", 4096)
        ct_big, body_big = _encode_multipart(
            [("revision", rev1.encode("utf-8"), None, None), ("happy", wav_ok, "h.wav", "audio/wav")]
        )
        st_big, _, raw_big = _http(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{id1}",
            body=body_big,
            headers={"Content-Type": ct_big},
            auth=True,
            locale="en",
        )
        assert st_big == 413
        assert json.loads(raw_big.decode("utf-8"))["code"] == "payload_too_large"

        # Both voices remain intact
        st_list, _, raw_list = _http(server, "GET", "/api/tts/omnivoice/voices")
        assert st_list == 200
        assert {v["id"] for v in json.loads(raw_list.decode("utf-8"))["voices"]} == {id1, id2}
    finally:
        _stop_server(server, thread)


# ---------------------------------------------------------------------------
# 3. Safe deletion (voice_in_use across role/lock/series/whitelist/saved run/legacy/unreadable) + scoping
# ---------------------------------------------------------------------------


def test_project_delete_rollback_keeps_assigned_voice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lib = tmp_path / "library"
    machine, config, _ = _omnivoice_machine(tmp_path, lib)
    svc = WebService(lib, machine=machine, which_fn=lambda _: None)
    project_dir = _create_project(lib, "book")
    voice_id = svc.upload_omnivoice_voice(name="Mai", raw_samples={"neutral": _make_wav_bytes(duration_s=1.2)})["voice"]["id"]
    revision = svc.get_omnivoice_voice(voice_id)["voice"]["revision"]
    with Project(project_dir, create=False) as project:
        project.set_voice(TARGET, "narrator", model_identity(config), voice_id, True)

    def interrupted_detach(_source: Path, _target: Path) -> None:
        with pytest.raises(WebServiceError) as concurrent:
            svc.delete_omnivoice_voice(voice_id, expected_revision=revision)
        assert concurrent.value.code == "voice_in_use"
        raise PermissionError("Project is open")

    monkeypatch.setattr(svc, "_detach_project_dir", interrupted_detach)
    with pytest.raises(WebServiceError) as deletion:
        svc.delete_project(project_dir.name)
    assert deletion.value.code == "project_locked"
    assert (project_dir / "project.db").is_file()
    assert svc.get_omnivoice_voice(voice_id)["voice"]["revision"] == revision


def test_delete_voice_in_use_protection_scoping_and_untouched_project_audio(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, tts_cfg, _ = _omnivoice_machine(tmp_path, lib_dir)
    identity = model_identity(tts_cfg)
    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: None)
    controller = WebStudioController(
        svc,
        load_catalog_fn=_forbidden_catalog,
        synthesize_preview_fn=_forbidden_synth,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        wav_ok = _make_wav_bytes(duration_s=1.2)
        created_ids: dict[str, str] = {}
        for key in ("assigned", "locked_series", "whitelisted", "saved_run", "legacy_v8", "other_engine"):
            ct, body = _encode_multipart(
                [("name", f"Voice {key}".encode("utf-8"), None, None), ("neutral", wav_ok, "n.wav", "audio/wav")]
            )
            st, _, raw = _http(server, "POST", "/api/tts/omnivoice/voices", body=body, headers={"Content-Type": ct}, auth=True)
            assert st == 201
            created_ids[key] = json.loads(raw.decode("utf-8"))["voice"]["id"]

        def _rev(vid: str) -> str:
            st, _, raw = _http(server, "GET", f"/api/tts/omnivoice/voices/{vid}")
            assert st == 200
            return str(json.loads(raw.decode("utf-8"))["voice"]["revision"])

        # Project 1: active assigned narrator + fake chapter MP3 file (must stay untouched!)
        p1_dir = _create_project(lib_dir, "proj-assigned", title="Truyện Đang Dùng")
        mp3_file = p1_dir / "audio" / "ch01.mp3"
        mp3_file.parent.mkdir(parents=True, exist_ok=True)
        mp3_file.write_bytes(b"ID3-fake-mp3-audio-bytes-must-not-change")
        mp3_hash_before = _sha256(mp3_file)
        with Project(p1_dir, create=False) as proj:
            proj.set_voice(TARGET, "narrator", identity, created_ids["assigned"], False)

        # Project 2: multi-volume series with locked character role on volume 2
        p2_dir = _create_project(lib_dir, "proj-series", title="Bộ Nhiều Tập", volumes=2)
        with Project(p2_dir, create=False) as proj:
            chars = proj.db.execute("SELECT id FROM characters ORDER BY id").fetchall()
            vol2_char_id = int(chars[-1][0])
            proj.set_voice(TARGET, f"character:{vol2_char_id}", identity, created_ids["locked_series"], True)

        # Project 3: referenced ONLY in OmniVoice whitelist
        p3_dir = _create_project(lib_dir, "proj-whitelist", title="Truyện Whitelist")
        with Project(p3_dir, create=False) as proj:
            save_voice_policy(proj, "omnivoice", TARGET, [created_ids["whitelisted"]], False)

        # Project 4: referenced ONLY in an INACTIVE saved run (run 1 has assignment, run 2 is active & clean)
        p4_dir = _create_project(lib_dir, "proj-runs", title="Truyện Nhiều Lượt")
        with Project(p4_dir, create=False) as proj:
            proj.set_voice(TARGET, "narrator", identity, created_ids["saved_run"], True)
            project_runs.new_run(proj)
            # Active run 2 has NO voice assignments!
            assert proj.voice_assignments(TARGET, "omnivoice") == {}

        # Project 5: legacy v8 schema (voices table has NO engine column, model='omnivoice:legacy')
        p5_dir = lib_dir / "proj-legacy-v8"
        p5_dir.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(p5_dir / "project.db") as legacy_db:
            legacy_db.executescript(
                """
                PRAGMA user_version = 8;
                CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE voices (version TEXT NOT NULL, role TEXT NOT NULL, model TEXT NOT NULL, voice TEXT NOT NULL, locked INTEGER NOT NULL);
                INSERT INTO settings VALUES ('project_title', 'Dự Án Cũ v8');
                """
            )
            legacy_db.execute(
                "INSERT INTO voices VALUES ('vi', 'narrator', 'omnivoice:legacy-hash', ?, 1)",
                (created_ids["legacy_v8"],),
            )
            legacy_db.commit()

        # Project 6: SAME voice ID string used ONLY by VieNeu (not OmniVoice!) -> must NOT block OmniVoice delete!
        p6_dir = _create_project(lib_dir, "proj-vieneu", title="Truyện VieNeu")
        with Project(p6_dir, create=False) as proj:
            proj.set_voice(TARGET, "narrator", "vieneu:fake-model-id", created_ids["other_engine"], True)
            save_voice_policy(proj, "vieneu", TARGET, [created_ids["other_engine"]], False)

        # Every OmniVoice-referenced voice MUST fail DELETE with 409 voice_in_use (VI & EN, no path leak)
        for key in ("assigned", "locked_series", "whitelisted", "saved_run", "legacy_v8"):
            vid = created_ids[key]
            rev = _rev(vid)
            for loc in ("vi", "en"):
                st_del, _, raw_del = _http(
                    server,
                    "DELETE",
                    f"/api/tts/omnivoice/voices/{vid}",
                    body={"revision": rev},
                    auth=True,
                    locale=loc,
                )
                assert st_del == 409, f"Expected 409 voice_in_use for {key}, got {st_del}: {raw_del!r}"
                text_del = raw_del.decode("utf-8")
                assert str(lib_dir) not in text_del
                err_del = json.loads(text_del)
                assert err_del["code"] == "voice_in_use"
                if loc == "en":
                    assert "Cannot delete this OmniVoice voice" in err_del["error"]
                    msg_without_titles = err_del["error"]
                    for proj_info in err_del.get("details", {}).get("projects", []):
                        msg_without_titles = msg_without_titles.replace(str(proj_info.get("title", "")), "")
                    assert not _VN_DIACRITIC_RE.search(msg_without_titles), err_del["error"]

        # Editing an assigned voice (PATCH rename) STILL SUCCEEDS while idle, keeping project audio untouched!
        assigned_id = created_ids["assigned"]
        ct_ed, body_ed = _encode_multipart(
            [("revision", _rev(assigned_id).encode("utf-8"), None, None), ("name", b"Assigned Renamed", None, None)]
        )
        st_ed, _, raw_ed = _http(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{assigned_id}",
            body=body_ed,
            headers={"Content-Type": ct_ed},
            auth=True,
        )
        assert st_ed == 200, raw_ed.decode("utf-8", errors="replace")
        assert _sha256(mp3_file) == mp3_hash_before

        # Deleting voice referenced ONLY by VieNeu SUCCEEDS (scoped by OmniVoice) & evicts its preview token!
        other_id = created_ids["other_engine"]
        st_prev_other, _, raw_prev_other = _http(
            server, "POST", "/api/tts/voices/preview", body={"engine": "omnivoice", "voice_id": other_id}, auth=True
        )
        assert st_prev_other == 200
        other_preview_url = json.loads(raw_prev_other.decode("utf-8"))["audio_url"]

        st_ok_del, _, raw_ok_del = _http(
            server,
            "DELETE",
            f"/api/tts/omnivoice/voices/{other_id}",
            body={"revision": _rev(other_id)},
            auth=True,
        )
        assert st_ok_del == 200, raw_ok_del.decode("utf-8", errors="replace")
        del_payload = json.loads(raw_ok_del.decode("utf-8"))
        assert del_payload == {"id": other_id, "count": 5}
        st_gone, _, _ = _http(server, "GET", f"/api/tts/omnivoice/voices/{other_id}")
        assert st_gone == 404
        st_prev_gone, _, _ = _http(server, "GET", other_preview_url)
        assert st_prev_gone == 404

        # Fail-safe check: corrupt/unreadable real project.db blocks deleting an otherwise unused voice -> 409!
        ct_unused, body_unused = _encode_multipart(
            [("name", b"Unused Safe", None, None), ("neutral", wav_ok, "n.wav", "audio/wav")]
        )
        st_u, _, raw_u = _http(
            server, "POST", "/api/tts/omnivoice/voices", body=body_unused, headers={"Content-Type": ct_unused}, auth=True
        )
        assert st_u == 201
        unused_id = json.loads(raw_u.decode("utf-8"))["voice"]["id"]

        corrupt_proj = lib_dir / "proj-corrupt"
        corrupt_proj.mkdir(parents=True, exist_ok=True)
        (corrupt_proj / "project.db").write_bytes(b"not a valid sqlite database file at all")

        st_fs, _, raw_fs = _http(
            server,
            "DELETE",
            f"/api/tts/omnivoice/voices/{unused_id}",
            body={"revision": _rev(unused_id)},
            auth=True,
            locale="en",
        )
        assert st_fs == 409
        err_fs = json.loads(raw_fs.decode("utf-8"))
        assert err_fs["code"] == "voice_in_use"
        assert not _VN_DIACRITIC_RE.search(err_fs["error"])
        assert _sha256(mp3_file) == mp3_hash_before
    finally:
        _stop_server(server, thread)


# ---------------------------------------------------------------------------
# 4. Concurrency coordination: active OmniVoice job & concurrent manual assign vs DELETE
# ---------------------------------------------------------------------------


def test_active_omni_job_blocks_patch_and_delete_while_non_omni_allows(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, _, _ = _omnivoice_machine(tmp_path, lib_dir)
    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: None)
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        wav_ok = _make_wav_bytes(duration_s=1.2)
        ct, body = _encode_multipart([("name", b"Job Guard", None, None), ("neutral", wav_ok, "n.wav", "audio/wav")])
        st, _, raw = _http(server, "POST", "/api/tts/omnivoice/voices", body=body, headers={"Content-Type": ct}, auth=True)
        assert st == 201
        vid = json.loads(raw.decode("utf-8"))["voice"]["id"]
        st_g, _, raw_g = _http(server, "GET", f"/api/tts/omnivoice/voices/{vid}")
        assert st_g == 200
        rev = json.loads(raw_g.decode("utf-8"))["voice"]["revision"]

        # Simulate an active OmniVoice synthesis job on a project
        from story_audiobook.web.service import _ProjectJob  # pyright: ignore[reportPrivateUsage]

        omni_job = _ProjectJob(
            project_id="proj-running",
            status="running",
            mode="single",
            phase="synthesize_audio",
            tts_engine="omnivoice",
        )
        with svc._lock:  # pyright: ignore[reportPrivateUsage]
            svc._jobs["proj-running"] = omni_job  # pyright: ignore[reportPrivateUsage]

        # Both PATCH and DELETE blocked with 409 voice_in_use while OmniVoice job is active
        ct_p, body_p = _encode_multipart(
            [("revision", rev.encode("utf-8"), None, None), ("name", b"Blocked Rename", None, None)]
        )
        for loc in ("vi", "en"):
            st_p, _, raw_p = _http(
                server, "PATCH", f"/api/tts/omnivoice/voices/{vid}", body=body_p, headers={"Content-Type": ct_p}, auth=True, locale=loc
            )
            assert st_p == 409
            err_p = json.loads(raw_p.decode("utf-8"))
            assert err_p["code"] == "voice_in_use"
            if loc == "en":
                assert not _VN_DIACRITIC_RE.search(err_p["error"])

            st_d, _, raw_d = _http(
                server, "DELETE", f"/api/tts/omnivoice/voices/{vid}", body={"revision": rev}, auth=True, locale=loc
            )
            assert st_d == 409
            err_d = json.loads(raw_d.decode("utf-8"))
            assert err_d["code"] == "voice_in_use"
            if loc == "en":
                assert not _VN_DIACRITIC_RE.search(err_d["error"])

        # Switch active job to VieNeu (or analyze-only) -> DELETE of unused OmniVoice voice succeeds!
        omni_job.tts_engine = "vieneu"
        st_ok, _, raw_ok = _http(
            server, "DELETE", f"/api/tts/omnivoice/voices/{vid}", body={"revision": rev}, auth=True
        )
        assert st_ok == 200, raw_ok.decode("utf-8", errors="replace")
        assert json.loads(raw_ok.decode("utf-8")) == {"id": vid, "count": 0}
    finally:
        with svc._lock:  # pyright: ignore[reportPrivateUsage]
            svc._jobs.clear()  # pyright: ignore[reportPrivateUsage]
        _stop_server(server, thread)


def test_concurrent_manual_assign_and_delete_is_linearizable(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, _, _ = _omnivoice_machine(tmp_path, lib_dir)
    _create_project(lib_dir, "race-proj", title="Dự Án Tranh Chấp")

    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: None)
    controller = WebStudioController(
        svc,
        load_catalog_fn=_forbidden_catalog,
        synthesize_preview_fn=_forbidden_synth,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        wav_ok = _make_wav_bytes(duration_s=1.2)
        for trial in range(5):
            ct, body = _encode_multipart(
                [("name", f"RaceVoice {trial}".encode("utf-8"), None, None), ("neutral", wav_ok, "n.wav", "audio/wav")]
            )
            st, _, raw = _http(server, "POST", "/api/tts/omnivoice/voices", body=body, headers={"Content-Type": ct}, auth=True)
            assert st == 201
            vid = json.loads(raw.decode("utf-8"))["voice"]["id"]
            st_g, _, raw_g = _http(server, "GET", f"/api/tts/omnivoice/voices/{vid}")
            assert st_g == 200
            rev = json.loads(raw_g.decode("utf-8"))["voice"]["revision"]

            barrier = threading.Barrier(2)
            results: dict[str, tuple[int, dict[str, Any]]] = {}

            def _do_assign(target_vid: str = vid) -> None:
                barrier.wait()
                s, _, r = _http(
                    server,
                    "POST",
                    "/api/projects/race-proj/voices/assign",
                    body={
                        "expected_run_number": 1,
                        "role": "narrator",
                        "voice_id": target_vid,
                        "locked": True,
                    },
                    auth=True,
                )
                results["assign"] = (s, json.loads(r.decode("utf-8")))

            def _do_delete(target_vid: str = vid, target_rev: str = rev) -> None:
                barrier.wait()
                s, _, r = _http(
                    server,
                    "DELETE",
                    f"/api/tts/omnivoice/voices/{target_vid}",
                    body={"revision": target_rev},
                    auth=True,
                )
                results["delete"] = (s, json.loads(r.decode("utf-8")))

            t1 = threading.Thread(target=_do_assign)
            t2 = threading.Thread(target=_do_delete)
            t1.start()
            t2.start()
            t1.join(timeout=10.0)
            t2.join(timeout=10.0)

            assign_status, assign_body = results["assign"]
            delete_status, delete_body = results["delete"]

            # Never both succeed! Either assign wins & delete gets 409 voice_in_use,
            # or delete wins & assign gets 400 voice_not_in_catalog.
            assert not (assign_status == 200 and delete_status == 200), (
                f"Race broken on trial {trial}: both assign and delete succeeded!"
            )
            if assign_status == 200:
                assert delete_status == 409
                assert delete_body["code"] == "voice_in_use"
            else:
                assert delete_status == 200
                assert assign_status == 400
                assert assign_body["code"] == "voice_not_in_catalog"
    finally:
        _stop_server(server, thread)


# ---------------------------------------------------------------------------
# 6. Tag-only PATCH, omitted retention, active job protection, & primary removal
# ---------------------------------------------------------------------------


def test_tag_only_patch_retains_audio_protects_active_jobs_and_removes_primary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_dir = tmp_path / "lib"
    machine, _, _ = _omnivoice_machine(tmp_path, lib_dir)
    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: None)

    stage_calls: list[int] = []
    real_stage = omni_upload.stage_validated_omni_samples

    def _spied_stage(*args: Any, **kwargs: Any) -> Any:
        stage_calls.append(1)
        return real_stage(*args, **kwargs)

    monkeypatch.setattr(omni_upload, "stage_validated_omni_samples", _spied_stage)

    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        wav_n = _make_wav_bytes(duration_s=1.2, freq_hz=350.0)
        wav_h = _make_wav_bytes(duration_s=1.2, freq_hz=550.0)
        ct_c, body_c = _encode_multipart(
            [
                ("name", "Hải Yến".encode("utf-8"), None, None),
                ("supported_languages", b'["vi", "en"]', None, None),
                ("neutral", wav_n, "n.wav", "audio/wav"),
                ("happy", wav_h, "h.wav", "audio/wav"),
            ]
        )
        st_c, _, raw_c = _http(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=body_c,
            headers={"Content-Type": ct_c},
            auth=True,
        )
        assert st_c == 201
        vid = json.loads(raw_c.decode("utf-8"))["voice"]["id"]
        assert len(stage_calls) == 1

        det1 = json.loads(_http(server, "GET", f"/api/tts/omnivoice/voices/{vid}")[2].decode("utf-8"))["voice"]
        rev1 = det1["revision"]
        assert det1["language"] == "vi"
        assert det1["supported_languages"] == ["vi", "en"]

        folder = svc.omni_voice_dir / "Hải Yến"
        n_sha = _sha256(folder / "neutral.wav")
        h_sha = _sha256(folder / "happy.wav")
        initial_audio_rev = {
            s.id: s.audio_revision for s in read_omni_samples(svc.omni_voice_dir)
        }

        # 1) Omitting supported_languages on PATCH retains ['vi', 'en']
        ct_ren, body_ren = _encode_multipart(
            [
                ("revision", rev1.encode("utf-8"), None, None),
                ("name", "Hải Yến Mới".encode("utf-8"), None, None),
            ]
        )
        st_ren, _, raw_ren = _http(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{vid}",
            body=body_ren,
            headers={"Content-Type": ct_ren},
            auth=True,
        )
        assert st_ren == 200
        ren_voice = json.loads(raw_ren.decode("utf-8"))["voice"]
        assert ren_voice["label"] == "Hải Yến Mới"
        assert ren_voice["supported_languages"] == ["vi", "en"]
        rev2 = ren_voice["revision"]
        assert len(stage_calls) == 1  # no audio staging!

        folder = svc.omni_voice_dir / "Hải Yến Mới"
        assert _sha256(folder / "neutral.wav") == n_sha
        assert _sha256(folder / "happy.wav") == h_sha

        # 2) Invalid supported_languages on PATCH rejected BEFORE transcode/writes (even with audio)
        for bad_tags in (b"[]", b'["xx"]', b"bad-json", b'{"en":1}'):
            ct_bad, body_bad = _encode_multipart(
                [
                    ("revision", rev2.encode("utf-8"), None, None),
                    ("supported_languages", bad_tags, None, None),
                    ("sad", wav_h, "s.wav", "audio/wav"),
                ]
            )
            st_bad, _, raw_bad = _http(
                server,
                "PATCH",
                f"/api/tts/omnivoice/voices/{vid}",
                body=body_bad,
                headers={"Content-Type": ct_bad},
                auth=True,
                locale="en",
            )
            assert st_bad == 400
            err_bad = json.loads(raw_bad.decode("utf-8"))
            assert err_bad["code"] == "invalid_supported_languages"
            assert not _VN_DIACRITIC_RE.search(err_bad["error"])
        assert len(stage_calls) == 1
        assert not (folder / "sad.wav").exists()

        # 3) Stale revision on tag-only PATCH -> 409 stale_revision
        ct_stale, body_stale = _encode_multipart(
            [
                ("revision", rev1.encode("utf-8"), None, None),
                ("supported_languages", b'["en", "ja"]', None, None),
            ]
        )
        st_stale, _, raw_stale = _http(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{vid}",
            body=body_stale,
            headers={"Content-Type": ct_stale},
            auth=True,
        )
        assert st_stale == 409
        assert json.loads(raw_stale.decode("utf-8"))["code"] == "stale_revision"

        # 4) Active OmniVoice job blocks tag-only PATCH -> 409 voice_in_use
        from story_audiobook.web.service import _ProjectJob  # pyright: ignore[reportPrivateUsage]

        omni_job = _ProjectJob(
            project_id="dummy",
            status="running",
            mode="single",
            phase="synthesize_audio",
            tts_engine="omnivoice",
        )
        with svc._lock:  # pyright: ignore[reportPrivateUsage]
            svc._jobs["dummy"] = omni_job  # pyright: ignore[reportPrivateUsage]
        try:
            ct_busy, body_busy = _encode_multipart(
                [
                    ("revision", rev2.encode("utf-8"), None, None),
                    ("supported_languages", b'["en", "ja"]', None, None),
                ]
            )
            st_busy, _, raw_busy = _http(
                server,
                "PATCH",
                f"/api/tts/omnivoice/voices/{vid}",
                body=body_busy,
                headers={"Content-Type": ct_busy},
                auth=True,
                locale="en",
            )
            assert st_busy == 409
            busy_err = json.loads(raw_busy.decode("utf-8"))
            assert busy_err["code"] == "voice_in_use"
            assert not _VN_DIACRITIC_RE.search(busy_err["error"])
        finally:
            with svc._lock:  # pyright: ignore[reportPrivateUsage]
                svc._jobs.clear()  # pyright: ignore[reportPrivateUsage]

        # 5) Tag-only PATCH removing primary ('vi') -> ['en', 'ja']:
        #    audio bytes & audio_revision untouched, reference language stays 'vi', ineligible for 'vi'!
        ct_tag, body_tag = _encode_multipart(
            [
                ("revision", rev2.encode("utf-8"), None, None),
                ("supported_languages", b'["en", "ja"]', None, None),
            ]
        )
        st_tag, _, raw_tag = _http(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{vid}",
            body=body_tag,
            headers={"Content-Type": ct_tag},
            auth=True,
        )
        assert st_tag == 200, raw_tag.decode("utf-8", errors="replace")
        tag_voice = json.loads(raw_tag.decode("utf-8"))["voice"]
        assert tag_voice["language"] == "vi"
        assert tag_voice["supported_languages"] == ["en", "ja"]
        assert tag_voice["revision"] != rev2
        assert len(stage_calls) == 1
        assert _sha256(folder / "neutral.wav") == n_sha
        assert _sha256(folder / "happy.wav") == h_sha
        assert {
            s.id: s.audio_revision for s in read_omni_samples(svc.omni_voice_dir)
        } == initial_audio_rev

        # Ineligible for removed primary 'vi', eligible for 'en' & 'ja', global list still sees it
        assert json.loads(_http(server, "GET", "/api/tts/omnivoice/voices?language=vi")[2].decode("utf-8"))["count"] == 0
        assert json.loads(_http(server, "GET", "/api/tts/omnivoice/voices?language=en")[2].decode("utf-8"))["voices"][0]["id"] == vid
        assert json.loads(_http(server, "GET", "/api/tts/omnivoice/voices?language=ja")[2].decode("utf-8"))["voices"][0]["id"] == vid
        assert json.loads(_http(server, "GET", "/api/tts/omnivoice/voices")[2].decode("utf-8"))["voices"][0]["supported_languages"] == ["en", "ja"]
    finally:
        _stop_server(server, thread)


# ---------------------------------------------------------------------------
# 7. Multi-target shared ID, emotion variants, mismatch & fallback after retag
# ---------------------------------------------------------------------------


def _make_en_espeak_bundle(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "espeak-ng.exe").write_bytes(b"MZ-fake-espeak")
    data = root / "espeak-ng-data"
    (data / "voices" / "!v").mkdir(parents=True, exist_ok=True)
    (data / "lang" / "gmw").mkdir(parents=True, exist_ok=True)
    for core in ("phondata", "phontab", "phonindex", "intonations"):
        (data / core).write_bytes(b"espeak-core")
    (data / "voices" / "!v" / "m1").write_text("name m1\n", encoding="utf-8")
    (data / "en_dict").write_bytes(b"espeak-en")
    (data / "lang" / "gmw" / "en-US").write_text("name English (America)\nlanguage en-us\n", encoding="utf-8")
    return root


def test_multi_target_shared_id_emotion_variants_mismatch_and_fallback_after_retag(
    tmp_path: Path,
) -> None:
    lib_dir = tmp_path / "lib"
    machine, omni_cfg, _ = _omnivoice_machine(tmp_path, lib_dir)
    espeak_dir = _make_en_espeak_bundle(tmp_path / "espeak-ng")
    machine.setValue("tts/profiles/espeak/python", sys.executable)
    machine.setValue("tts/profiles/espeak/model", str(espeak_dir))
    machine.setValue("tts/profiles/espeak/device", "cpu")

    synth_calls: list[tuple[str, str, str, str]] = []
    synth_wav = _make_wav_bytes(duration_s=1.1, freq_hz=480.0)

    def _fake_synth(cfg: TtsConfig, voice_id: str, lang: str, text: str) -> tuple[bytes, str]:
        synth_calls.append((cfg.engine, voice_id, lang, text))
        return synth_wav, "audio/wav"

    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    controller = WebStudioController(
        svc,
        load_catalog_fn=_forbidden_catalog,
        synthesize_preview_fn=_fake_synth,
    )

    # Create a project with source_language='ja' and target editions 'vi' & 'en'
    # to prove eligibility matches TARGET edition (not source sample 'ja').
    proj_dir = lib_dir / "multi-lang-book"
    src_file = tmp_path / "ja_src.txt"
    ja_text = "こんにちは。嬉しい朝だ。"
    src_file.write_text(ja_text, encoding="utf-8")
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Multi Target Book")
        proj.append_volume(src_file, [DraftChapter("Ch 1", ja_text)])
        vol_id = proj.volumes()[0].id
        ch = proj.chapters()[0]
        record_volume_source_language(proj, vol_id, "ja", origin="manual")
        split_at = len("こんにちは。")
        with proj.script_transaction():
            proj.apply_analysis(
                ch.id,
                0,
                len(ja_text),
                [
                    AnalysisSpan(0, split_at, "narrator", ""),
                    AnalysisSpan(split_at, len(ja_text), "character", "Hero"),
                ],
                [],
                {},
            )
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'analyze','','done')", (ch.id,))
            sp_narr, sp_hero = proj.spans(ch.id)
            proj.db.execute(
                "UPDATE spans SET segment_type='dialogue', emotion='happy' WHERE id=?",
                (sp_hero.id,),
            )
            proj.save_generated(ch.id, "vi", {sp_narr.id: "Xin chào.", sp_hero.id: "Buổi sáng thật vui."})
            proj.save_generated(ch.id, "en", {sp_narr.id: "Hello.", sp_hero.id: "What a happy morning."})
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'translate','vi','done')", (ch.id,))
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'translate','en','done')", (ch.id,))
        # Explicitly pin OmniVoice on 'vi', leave 'en' unpinned (global is OmniVoice)
        proj.set_setting("edition_tts_engine:vi", "omnivoice")
        set_selected_edition_language(proj, "vi")
        # Seed an existing synthesized MP3 on disk for 'vi' so we verify existing audio stays untouched
        vi_mp3 = proj.audio_path(ch.id, "vi")
        vi_mp3.parent.mkdir(parents=True, exist_ok=True)
        vi_mp3.write_bytes(b"ID3-EXISTING-VI-AUDIO")
        vi_mp3_sha = _sha256(vi_mp3)

    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        wav_n = _make_wav_bytes(duration_s=1.2, freq_hz=330.0)
        wav_h = _make_wav_bytes(duration_s=1.2, freq_hz=590.0)
        ct_up, body_up = _encode_multipart(
            [
                ("name", "Linh Đa Ngữ".encode("utf-8"), None, None),
                ("supported_languages", b'["vi", "en"]', None, None),
                ("neutral", wav_n, "n.wav", "audio/wav"),
                ("happy", wav_h, "h.wav", "audio/wav"),
            ]
        )
        st_up, _, raw_up = _http(
            server, "POST", "/api/tts/omnivoice/voices", body=body_up, headers={"Content-Type": ct_up}, auth=True
        )
        assert st_up == 201
        speaker_id = json.loads(raw_up.decode("utf-8"))["voice"]["id"]
        happy_variant = next(
            s for s in read_omni_samples(omni_cfg.voice_dir)
            if s.base_voice_id == speaker_id and s.emotion == "happy"
        )

        # 1) Both 'vi' (first tag) and 'en' (second tag) see the same shared speaker ID & supported_languages,
        #    even though volume source_language is 'ja'!
        for target_ed in ("vi", "en"):
            st_v, _, raw_v = _http(server, "GET", f"/api/projects/multi-lang-book/voices?language={target_ed}")
            assert st_v == 200
            v_data = json.loads(raw_v.decode("utf-8"))
            assert v_data["engine"] == "omnivoice"
            assert [v["id"] for v in v_data["catalog_voices"]] == [speaker_id]
            assert v_data["catalog_voices"][0]["supported_languages"] == ["vi", "en"]

            # Manual role assign succeeds for both target editions
            st_as, _, raw_as = _http(
                server,
                "POST",
                "/api/projects/multi-lang-book/voices/assign",
                body={
                    "expected_run_number": 1,
                    "language": target_ed,
                    "role": "narrator",
                    "voice_id": speaker_id,
                    "locked": True,
                },
                auth=True,
            )
            assert st_as == 200, raw_as.decode("utf-8", errors="replace")

            # Apply-single succeeds for both target editions using the same stable ID
            st_sg, _, raw_sg = _http(
                server,
                "POST",
                "/api/projects/multi-lang-book/voices/single",
                body={
                    "expected_run_number": 1,
                    "language": target_ed,
                    "voice_id": speaker_id,
                    "confirm": True,
                },
                auth=True,
            )
            assert st_sg == 200, raw_sg.decode("utf-8", errors="replace")
            assert json.loads(raw_sg.decode("utf-8"))["voice_id"] == speaker_id

            # Role preview uses catalog sample
            st_pr, _, raw_pr = _http(
                server,
                "POST",
                "/api/projects/multi-lang-book/voices/preview",
                body={"expected_run_number": 1, "language": target_ed, "role": "narrator"},
                auth=True,
            )
            assert st_pr == 200
            assert json.loads(raw_pr.decode("utf-8"))["voice_id"] == speaker_id

        # Dialogue sentence preview on 'en' resolves the happy variant of the shared speaker!
        with Project(proj_dir) as proj:
            ch_id = proj.chapters()[0].id
            hero_span = proj.spans(ch_id)[1]
        st_sp, _, raw_sp = _http(
            server,
            "POST",
            f"/api/projects/multi-lang-book/chapters/{ch_id}/sentences/{hero_span.id}/preview",
            body={
                "expected_run_number": 1,
                "language": "en",
            },
            auth=True,
        )
        assert st_sp == 200, raw_sp.decode("utf-8", errors="replace")
        sp_data = json.loads(raw_sp.decode("utf-8"))
        assert sp_data["base_voice_id"] == speaker_id
        assert sp_data["voice_id"] == happy_variant.id
        assert synth_calls[-1] == ("omnivoice", happy_variant.id, "en", "What a happy morning.")

        # Source language ('ja') edition is NOT eligible for speaker tagged ['vi', 'en']
        st_ja_assign, _, raw_ja_assign = _http(
            server,
            "POST",
            "/api/projects/multi-lang-book/voices/assign",
            body={
                "expected_run_number": 1,
                "language": "ja",
                "role": "narrator",
                "voice_id": speaker_id,
                "locked": False,
            },
            auth=True,
        )
        assert st_ja_assign == 400
        assert json.loads(raw_ja_assign.decode("utf-8"))["code"] == "voice_language_mismatch"

        # 2) Tag-only PATCH retagging speaker to ['ja'] (removing BOTH 'vi' and 'en'):
        #    - existing 'vi' MP3 untouched
        #    - pinned 'vi' reports mismatch + meaningful localized actionable outcome (VI & EN)
        #    - unpinned 'en' falls back immediately to 'espeak' without mutating global settings
        rev = json.loads(_http(server, "GET", f"/api/tts/omnivoice/voices/{speaker_id}")[2].decode("utf-8"))["voice"]["revision"]
        ct_retag, body_retag = _encode_multipart(
            [
                ("revision", rev.encode("utf-8"), None, None),
                ("supported_languages", b'["ja"]', None, None),
            ]
        )
        st_rt, _, raw_rt = _http(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{speaker_id}",
            body=body_retag,
            headers={"Content-Type": ct_retag},
            auth=True,
        )
        assert st_rt == 200
        rev_ja = json.loads(raw_rt.decode("utf-8"))["voice"]["revision"]

        # Existing audio on disk is untouched
        assert _sha256(vi_mp3) == vi_mp3_sha

        # Pinned 'vi': catalog empty, previously assigned roles marked invalid, preview/assign/single reject mismatch
        st_vi_panel, _, raw_vi_panel = _http(server, "GET", "/api/projects/multi-lang-book/voices?language=vi", locale="en")
        assert st_vi_panel == 200
        vi_panel = json.loads(raw_vi_panel.decode("utf-8"))
        assert vi_panel["engine"] == "omnivoice"
        assert vi_panel["catalog_voices"] == []
        narr_vi = next(r for r in vi_panel["roles"] if r["role"] == "narrator")
        assert narr_vi["valid_in_catalog"] is False
        assert narr_vi["preview_mode"] == "unavailable"
        assert narr_vi["preview_reason"]
        assert not _VN_DIACRITIC_RE.search(narr_vi["preview_reason"])

        for bad_path, bad_body, expected_status in (
            (
                "/api/projects/multi-lang-book/voices/assign",
                {"expected_run_number": 1, "language": "vi", "role": "narrator", "voice_id": speaker_id, "locked": True},
                400,
            ),
            (
                "/api/projects/multi-lang-book/voices/single",
                {"expected_run_number": 1, "language": "vi", "voice_id": speaker_id, "confirm": True},
                400,
            ),
            (
                "/api/projects/multi-lang-book/voices/preview",
                {"expected_run_number": 1, "language": "vi", "role": "narrator"},
                409,
            ),
        ):
            st_mm, _, raw_mm = _http(server, "POST", bad_path, body=bad_body, auth=True, locale="en")
            assert st_mm == expected_status
            err_mm = json.loads(raw_mm.decode("utf-8"))
            assert err_mm["code"] == "voice_language_mismatch"
            assert not _VN_DIACRITIC_RE.search(err_mm["error"])

        # Pinned 'vi' project detail & run start give meaningful localized actionable outcome
        for loc in ("vi", "en"):
            st_det, _, raw_det = _http(server, "GET", "/api/projects/multi-lang-book", locale=loc)
            assert st_det == 200
            det = json.loads(raw_det.decode("utf-8"))
            tts_comp = next(c for c in det["readiness"]["components"] if c["key"] == "tts")
            assert tts_comp["state"] == "missing"
            assert "OmniVoice" in tts_comp["detail"]
            assert tts_comp["action_hint"]
            if loc == "en":
                assert not _VN_DIACRITIC_RE.search(tts_comp["detail"])
                assert not _VN_DIACRITIC_RE.search(tts_comp["action_hint"])

            st_run, _, raw_run = _http(
                server,
                "POST",
                "/api/projects/multi-lang-book/run",
                body={
                    "mode": "single",
                    "phase": "assign_voices",
                    "voice_strategy": "local",
                    "expected_run_number": 1,
                    "expected_language": "vi",
                },
                auth=True,
                locale=loc,
            )
            assert st_run == 422
            run_err = json.loads(raw_run.decode("utf-8"))
            assert run_err["code"] == "missing_tts_config"
            assert "OmniVoice" in run_err["error"]
            assert run_err["details"]["settings_tab"] == "tts"
            if loc == "en":
                assert not _VN_DIACRITIC_RE.search(run_err["error"])

        # Unpinned 'en': immediately falls back to 'espeak' while global tts/engine stays 'omnivoice'!
        st_en_fb, _, raw_en_fb = _http(server, "GET", "/api/projects/multi-lang-book/voices?language=en")
        assert st_en_fb == 200
        en_fb = json.loads(raw_en_fb.decode("utf-8"))
        assert en_fb["engine"] == "espeak"
        assert any(v["id"].startswith("espeak_en_us_") for v in en_fb["catalog_voices"])
        assert machine.value("tts/engine") == "omnivoice"

        # 3) Retagging back to ['vi', 'en'] immediately restores OmniVoice on BOTH 'vi' and 'en'
        ct_restore, body_restore = _encode_multipart(
            [
                ("revision", rev_ja.encode("utf-8"), None, None),
                ("supported_languages", b'["vi", "en"]', None, None),
            ]
        )
        st_rs, _, _ = _http(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{speaker_id}",
            body=body_restore,
            headers={"Content-Type": ct_restore},
            auth=True,
        )
        assert st_rs == 200
        st_vi_ok, _, raw_vi_ok = _http(server, "GET", "/api/projects/multi-lang-book/voices?language=vi")
        assert st_vi_ok == 200
        assert [v["id"] for v in json.loads(raw_vi_ok.decode("utf-8"))["catalog_voices"]] == [speaker_id]
        st_en_ok, _, raw_en_ok = _http(server, "GET", "/api/projects/multi-lang-book/voices?language=en")
        assert st_en_ok == 200
        en_ok = json.loads(raw_en_ok.decode("utf-8"))
        assert en_ok["engine"] == "omnivoice"
        assert [v["id"] for v in en_ok["catalog_voices"]] == [speaker_id]
    finally:
        _stop_server(server, thread)
