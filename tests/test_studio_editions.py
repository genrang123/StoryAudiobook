"""Focused tests for Web Studio multilingual editions, source language tracking, and run orchestration."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import http.client
import io
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any
from urllib.parse import quote
import zipfile

import pytest

from story_audiobook.chat.chat_client import ChatClient
from story_audiobook.pipeline.backend import UncertainError
from story_audiobook.pipeline.script_pipeline import validate_chapter
from story_audiobook.pipeline.workflow import TARGET, included_chapters, voice_roles
from story_audiobook.projects.editions import (
    CANONICAL_EDITION_LANGUAGES,
    edition_purpose,
    edition_tts_engine_override,
    engine_supports_language,
    evaluate_commercial_policy,
    is_original_language,
    normalize_source_language,
    preferred_engines_for_language,
    record_volume_source_language,
    set_edition_purpose,
    source_language_for_volume,
    volume_source_info,
)
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import register_character
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.projects import editions as editions_mod
from story_audiobook.speech import commercial_voices, local_tts
from story_audiobook.speech.local_tts import TtsConfig, Voice, model_identity, save_cached_voices
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web import service as web_service_mod
from story_audiobook.web.i18n import t, tts_engine_guidance
from story_audiobook.web.settings import TTS_ENGINE_GUIDANCE


class _FakeMachine:
    """In-memory QSettings stand-in for deterministic tests."""

    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: Any = None) -> Any:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value


def _build_epub_bytes(
    title: str,
    chapters: list[tuple[str, str]],
    *,
    lang: str | None = "en",
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
        manifest_items: list[str] = []
        spine_items: list[str] = []
        for idx, (ch_title, ch_body) in enumerate(chapters, 1):
            href = f"ch{idx}.xhtml"
            manifest_items.append(
                f'<item id="ch{idx}" href="{href}" media-type="application/xhtml+xml"/>'
            )
            spine_items.append(f'<itemref idref="ch{idx}"/>')
            zf.writestr(
                f"OEBPS/{href}",
                f'<?xml version="1.0" encoding="utf-8"?>'
                f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>{ch_title}</title></head>'
                f"<body><h1>{ch_title}</h1><p>{ch_body}</p></body></html>",
            )
        lang_tag = f"<dc:language>{lang}</dc:language>" if lang is not None else ""
        opf = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:title>{title}</dc:title>{lang_tag}</metadata>"
            f"<manifest>{''.join(manifest_items)}</manifest>"
            f"<spine>{''.join(spine_items)}</spine></package>"
        )
        zf.writestr("OEBPS/content.opf", opf)
    return buf.getvalue()


def _build_minimal_pdf_bytes(text: str) -> bytes:
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        b"5 0 obj\n<< /Length "
        + str(len(stream)).encode("ascii")
        + b" >>\nstream\n"
        + stream
        + b"\nendstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _start_server(server: WebServer) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def _http_json(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    raw_body: bytes | None = None,
    headers: dict[str, str] | None = None,
    auth: bool = False,
) -> tuple[int, dict[str, Any]]:
    req_headers: dict[str, str] = dict(headers or {})
    if auth:
        req_headers.setdefault("X-CSRF-Token", server.csrf_token)
        req_headers.setdefault("Origin", server.url)
    payload: bytes | None = raw_body
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    try:
        conn.request(method, path, body=payload, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        data: dict[str, Any] = json.loads(raw.decode("utf-8")) if raw else {}
        return resp.status, data
    finally:
        conn.close()


def _wait_for(predicate: Callable[[], bool], timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for background job state")


def _make_vieneu_plus_kokoro_machine(
    tmp_path: Path,
    *,
    kokoro_installed_only: bool = True,
) -> tuple[_FakeMachine, Callable[[str], dict[str, str]]]:
    """Global engine is VieNeu (Vietnamese-only); Kokoro is locally installed (not globally selected)."""
    vieneu_model = tmp_path / "vieneu-model"
    vieneu_model.mkdir(exist_ok=True)
    (vieneu_model / "config.json").write_text("{}", encoding="utf-8")
    vieneu_cache = tmp_path / "vieneu-cache"
    vieneu_cache.mkdir(exist_ok=True)

    kokoro_model = tmp_path / "kokoro-model"
    kokoro_model.mkdir(exist_ok=True)
    (kokoro_model / "tokens.txt").write_text("a 1\n", encoding="utf-8")

    values: dict[str, object] = {
        "quick/base_url": "http://127.0.0.1:18080/v1",
        "quick/model": "fixture-model",
        "quick/mode": "prompt",
        "tts/engine": "vieneu",
        "tts/python": sys.executable,
        "tts/model": str(vieneu_model),
        "tts/device": "cpu",
        "tts/hf_cache": str(vieneu_cache),
        "tts/profiles/vieneu/python": sys.executable,
        "tts/profiles/vieneu/model": str(vieneu_model),
        "tts/profiles/vieneu/device": "cpu",
        "tts/profiles/vieneu/hf_cache": str(vieneu_cache),
    }
    if not kokoro_installed_only:
        values["tts/profiles/kokoro/python"] = sys.executable
        values["tts/profiles/kokoro/model"] = str(kokoro_model)
        values["tts/profiles/kokoro/device"] = "cpu"

    def _installed(engine: str) -> dict[str, str]:
        if engine == "kokoro":
            return {
                "python": sys.executable,
                "model": str(kokoro_model),
                "device": "cpu",
                "hf_cache": "",
            }
        if engine == "vieneu":
            return {
                "python": sys.executable,
                "model": str(vieneu_model),
                "device": "cpu",
                "hf_cache": str(vieneu_cache),
            }
        return {"python": "", "model": "", "device": "cpu", "hf_cache": ""}

    return _FakeMachine(values), _installed


def _make_multilingual_fake_pipeline(
    calls: list[dict[str, Any]],
    *,
    raise_uncertain_on_analyze: bool = False,
) -> dict[str, Any]:
    uncertain_state = {"raised": False}

    def fake_analyze(
        project: Project,
        chat: Any,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        retry_uncertain: Any = False,
        *,
        version: str = TARGET,
        volume_id: int | None = None,
        chapter_id: int | None = None,
        restart: bool = False,
        repair_speakers: bool = False,
    ) -> None:
        del chat, pause, restart, repair_speakers
        calls.append(
            {
                "phase": "analyze",
                "version": version,
                "volume_id": volume_id,
                "chapter_id": chapter_id,
                "retry": bool(retry_uncertain),
            }
        )
        progress(f"Analyzing ({version})…")
        chapters = [
            c
            for c in included_chapters(project.chapters(), volume_id)
            if chapter_id is None or c.id == chapter_id
        ]
        if raise_uncertain_on_analyze and not uncertain_state["raised"] and not retry_uncertain:
            uncertain_state["raised"] = True
            with project.script_transaction():
                project.db.execute(
                    "INSERT OR REPLACE INTO work VALUES (?,?,?,?,?,?)",
                    (chapters[0].id, "analyze", "", 0, "", "uncertain"),
                )
            raise UncertainError("Uncertain AI request during analyze")
        with project.script_transaction():
            alice_pub = register_character(project, "Alice")
            bob_pub = register_character(project, "Bob")
            for ch in chapters:
                project.db.execute("DELETE FROM work WHERE chapter=? AND state='uncertain'", (ch.id,))
                mid = max(1, len(ch.text) // 2)
                project.apply_analysis(
                    ch.id,
                    0,
                    len(ch.text),
                    [
                        AnalysisSpan(0, mid, "Alice", ""),
                        AnalysisSpan(mid, len(ch.text), "Bob", ""),
                    ],
                    [],
                    {},
                )
                ch_spans = project.spans(ch.id)
                if len(ch_spans) >= 2:
                    project.db.execute(
                        "UPDATE spans SET segment_type='dialogue', speaker_id=?, emotion='neutral' WHERE id=?",
                        (alice_pub, ch_spans[0].id),
                    )
                    project.db.execute(
                        "UPDATE spans SET segment_type='dialogue', speaker_id=?, emotion='neutral' WHERE id=?",
                        (bob_pub, ch_spans[1].id),
                    )
                else:
                    for sp in ch_spans:
                        project.db.execute(
                            "UPDATE spans SET segment_type='dialogue', speaker_id=?, emotion='neutral' WHERE id=?",
                            (alice_pub, sp.id),
                        )
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "analyze", "", "done"),
                )

    def fake_translate(
        project: Project,
        chat: Any,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        retry_uncertain: Any = False,
        *,
        version: str = TARGET,
        volume_id: int | None = None,
        chapter_id: int | None = None,
        restart: bool = False,
    ) -> None:
        del chat, pause, retry_uncertain
        calls.append(
            {
                "phase": "translate",
                "version": version,
                "volume_id": volume_id,
                "chapter_id": chapter_id,
                "restart": restart,
            }
        )
        progress(f"Translating to {version}…")
        chapters = [
            c
            for c in included_chapters(project.chapters(), volume_id)
            if chapter_id is None or c.id == chapter_id
        ]
        with project.script_transaction():
            for ch in chapters:
                spans = project.spans(ch.id)
                project.save_generated(
                    ch.id,
                    version,
                    {s.id: f"[{version}] {s.text}" for s in spans},
                )
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "translate", version, "done"),
                )

    def fake_assign_voices(
        project: Project,
        tts: TtsConfig | None,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        *,
        chat: Any = None,
        voice_strategy: str = "ai",
        retry_uncertain: bool = False,
        version: str = TARGET,
        volume_id: int | None = None,
        chapter_id: int | None = None,
        voice_cache_path: Path | None = None,
    ) -> list[Voice]:
        del chat, pause, voice_strategy, retry_uncertain, chapter_id, voice_cache_path
        assert tts is not None
        calls.append(
            {
                "phase": "assign_voices",
                "version": version,
                "volume_id": volume_id,
                "engine": tts.engine,
            }
        )
        progress(f"Assigning voices ({version}/{tts.engine})…")
        identity = model_identity(tts)
        voice_id = f"{tts.engine}_{version}_voice"
        roles = list(voice_roles(project, volume_id).keys()) or ["narrator"]
        with project.script_transaction():
            for role in roles:
                project.set_voice(version, role, identity, voice_id, False)
        return [Voice(id=voice_id, label=f"{tts.engine} {version}", language=version)]

    def fake_synthesize(
        project: Project,
        tts: TtsConfig | None,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        *,
        version: str = TARGET,
        volume_id: int | None = None,
        chapter_id: int | None = None,
        restart: bool = False,
        on_chapter_done: Callable[[int], None] | None = None,
    ) -> list[int]:
        del pause, restart
        assert tts is not None
        calls.append(
            {
                "phase": "synthesize_audio",
                "version": version,
                "volume_id": volume_id,
                "chapter_id": chapter_id,
                "engine": tts.engine,
            }
        )
        progress(f"Synthesizing ({version}/{tts.engine})…")
        chapters = [
            c
            for c in included_chapters(project.chapters(), volume_id)
            if chapter_id is None or c.id == chapter_id
        ]
        done_ids: list[int] = []
        for ch in chapters:
            mp3_path = project.audio_path(ch.id, version)
            mp3_path.parent.mkdir(parents=True, exist_ok=True)
            mp3_path.write_bytes(f"ID3-{version}-{tts.engine}-CH{ch.id}".encode("ascii"))
            with project.script_transaction():
                project.db.execute(
                    "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (?,?,?,1)",
                    (ch.id, version, f"fp-{version}-{ch.id}"),
                )
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "audio", version, "done"),
                )
            done_ids.append(ch.id)
            if on_chapter_done is not None:
                on_chapter_done(ch.id)
        return done_ids

    def fake_merge(
        project: Project,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        *,
        version: str = TARGET,
        volume_id: int | None = None,
        restart: bool = False,
        export_txt: bool = True,
    ) -> Path:
        del pause, restart, export_txt
        calls.append(
            {
                "phase": "merge_export",
                "version": version,
                "volume_id": volume_id,
            }
        )
        progress(f"Merging ({version})…")
        chapters = included_chapters(project.chapters(), volume_id)
        name = "toan-bo.mp3" if volume_id is None else f"tap-{volume_id:04d}.mp3"
        merged = project.audio_path(chapters[0].id, version).with_name(name)
        merged.parent.mkdir(parents=True, exist_ok=True)
        merged.write_bytes(f"ID3-MERGED-{version}".encode("ascii"))
        st = merged.stat()
        scope = "all" if volume_id is None else str(volume_id)
        receipt = json.dumps(
            {
                "chapters": [[c.id, f"fp-{version}-{c.id}"] for c in chapters],
                "file": [st.st_size, st.st_mtime_ns],
            },
            separators=(",", ":"),
        )
        project.set_setting(f"audio_export:{version}:{scope}", receipt)
        return merged

    return {
        "analyze_fn": fake_analyze,
        "translate_fn": fake_translate,
        "assign_voices_fn": fake_assign_voices,
        "synthesize_fn": fake_synthesize,
        "merge_fn": fake_merge,
    }


# ---------------------------------------------------------------------------
# 1. Public projects.editions helpers & read-only legacy compatibility
# ---------------------------------------------------------------------------


def test_editions_public_helpers_and_legacy_fallback(tmp_path: Path) -> None:
    assert CANONICAL_EDITION_LANGUAGES == ("vi", "en", "zh")
    assert is_original_language("en-US", "en") is True
    assert is_original_language("zh-Hans", "zh") is True
    assert is_original_language("en", "vi") is False
    assert is_original_language("other", "en") is False
    assert is_original_language("", "vi") is False

    proj_dir = tmp_path / "legacy-book"
    src = tmp_path / "legacy.txt"
    src.write_text("Legacy chapter text.", encoding="utf-8")
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("source_language", "en-GB")
        v1 = proj.append_volume(src, [DraftChapter("Ch 1", "Legacy chapter text.")])

        # Legacy fallback reads project-level source_language without mutating DB
        assert source_language_for_volume(proj, v1) == "en"
        info = volume_source_info(proj, v1)
        assert info.language == "en"
        assert info.confirmed is True
        assert info.needs_confirmation is False

        # Independent purposes per edition default to personal
        assert edition_purpose(proj, "vi") == "personal"
        assert edition_purpose(proj, "en") == "personal"
        assert edition_purpose(proj, "zh") == "personal"
        set_edition_purpose(proj, "vi", "commercial")
        assert edition_purpose(proj, "vi") == "commercial"
        assert edition_purpose(proj, "en") == "personal"
        assert edition_purpose(proj, "zh") == "personal"

        # Per-volume override does not affect other volumes
        src2 = tmp_path / "legacy-v2.txt"
        src2.write_text("Volume two distinct source text.", encoding="utf-8")
        v2 = proj.append_volume(src2, [DraftChapter("Ch 2", "Volume two.")])
        record_volume_source_language(proj, v2, "zh-CN", origin="manual")
        assert source_language_for_volume(proj, v1) == "en"
        assert source_language_for_volume(proj, v2) == "zh"


# ---------------------------------------------------------------------------
# 2. Full integration smoke: English EPUB + VieNeu global + installed Kokoro
#    PATCH vi -> en (original, 0 translate) -> en -> zh (reuses analysis) -> rerun -> vi
# ---------------------------------------------------------------------------


def test_smoke_english_epub_kokoro_original_to_zh_translation_and_rerun(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []
    fakes = _make_multilingual_fake_pipeline(calls)
    lib_dir = tmp_path / "lib"
    machine, installed_fn = _make_vieneu_plus_kokoro_machine(tmp_path, kokoro_installed_only=True)

    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=installed_fn,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
        chat_factory=lambda cfg, secret, on_usage: ChatClient(cfg, secret, on_usage=on_usage),
        **fakes,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        epub = _build_epub_bytes(
            "Two Heroes",
            [("Chapter 1", '"Hello Bob," said Alice. "Ready to go?" Bob smiled.')],
            lang="en-US",
        )
        st_imp, detail_vi = _http_json(
            server,
            "POST",
            "/api/projects/import",
            raw_body=epub,
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote("Two Heroes.epub"),
            },
            auth=True,
        )
        assert st_imp == 201
        proj_id = detail_vi["id"]
        # Browse & import perform 0 paid AI calls
        assert calls == []
        assert detail_vi["target_language"] == "vi"
        assert detail_vi["edition"]["language"] == "vi"
        assert detail_vi["edition"]["purpose"] == "personal"
        assert detail_vi["edition"]["source_language"] == "en"
        assert detail_vi["edition"]["source_confirmed"] is True
        assert detail_vi["edition"]["mode"] == "translation"
        assert detail_vi["edition"]["available_languages"] == ["vi", "en", "zh"]
        assert detail_vi["edition"]["tts_engine"] == "vieneu"
        assert detail_vi["readiness"]["tts_engine"] == "vieneu"
        rev_vi = detail_vi["scope_revision"]

        # Grant consent for endpoint
        st_c, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/consent",
            body={
                "endpoint": "http://127.0.0.1:18080/v1",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_c == 200

        # PATCH vi -> en: selects local installed Kokoro without mutating global tts/engine
        st_en, detail_en = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_en == 200
        assert calls == []
        assert machine.value("tts/engine") == "vieneu"  # global setting untouched!
        assert detail_en["target_language"] == "en"
        assert detail_en["edition"]["language"] == "en"
        assert detail_en["edition"]["mode"] == "original"
        assert detail_en["edition"]["tts_engine"] == "kokoro"
        assert detail_en["readiness"]["tts_engine"] == "kokoro"
        assert any(
            c["key"] == "tts" and c["state"] == "configured"
            for c in detail_en["readiness"]["components"]
        )
        assert detail_en["scope_revision"] != rev_vi
        # Phase 2 (translate) is skipped with 0 charge in original mode
        phase_translate_en = detail_en["phases"][1]
        assert phase_translate_en["id"] == "translate"
        assert phase_translate_en["state"] == "done"
        assert phase_translate_en["skipped"] is True
        assert phase_translate_en["done_units"] == 0
        assert phase_translate_en["total_units"] == 0
        assert phase_translate_en["can_run"] is False
        assert phase_translate_en["may_incur_ai_cost"] is False

        # Re-browsing detail makes 0 AI calls
        st_get, browsed_en = _http_json(server, "GET", f"/api/projects/{proj_id}")
        assert st_get == 200
        assert browsed_en["edition"]["language"] == "en"
        assert calls == []

        # Run original English edition -> skips translate, passes version="en" and Kokoro TTS
        st_run_en, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={
                "mode": "continue",
                "expected_run_number": 1,
                "expected_language": "en",
                "expected_scope_revision": detail_en["scope_revision"],
            },
            auth=True,
        )
        assert st_run_en == 202
        _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")

        en_phases_run = [c["phase"] for c in calls]
        assert en_phases_run == ["analyze", "assign_voices", "synthesize_audio", "merge_export"]
        assert all(c["version"] == "en" for c in calls)
        assert [c["engine"] for c in calls if "engine" in c] == ["kokoro", "kokoro"]

        # Verify frozen intent persisted in studio_job includes edition/purpose/source/engine
        with Project(lib_dir / proj_id, create=False) as check_proj:
            raw_job = check_proj.get_studio_job()
            assert raw_job is not None
            intent = raw_job.get("intent", {})
            assert isinstance(intent, dict)
            assert intent["target_language"] == "en"
            assert intent["version"] == "en"
            assert intent["purpose"] == "personal"
            assert intent["source_language"] == "en"
            assert intent["edition_mode"] == "original"
            assert intent["tts_engine"] == "kokoro"

        # Single-phase rerun of translate on original en edition is rejected with 0 paid calls
        calls_before_orig_rerun = len(calls)
        st_orig_rerun, err_orig_rerun = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={
                "mode": "single",
                "phase": "translate",
                "rerun": True,
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_orig_rerun == 409
        assert err_orig_rerun["code"] == "original_language_no_translation"
        assert len(calls) == calls_before_orig_rerun

        # PATCH en -> zh: paid analysis is REUSED, switches to translation mode on Kokoro
        st_zh, detail_zh = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "zh",
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_zh == 200
        assert detail_zh["edition"]["language"] == "zh"
        assert detail_zh["edition"]["mode"] == "translation"
        assert detail_zh["edition"]["tts_engine"] == "kokoro"
        assert detail_zh["phases"][0]["state"] == "done"  # Paid analysis reused!
        assert detail_zh["phases"][1]["state"] == "pending"
        assert detail_zh["phases"][1]["skipped"] is False

        calls.clear()
        st_run_zh, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={
                "mode": "continue",
                "expected_run_number": 1,
                "expected_language": "zh",
            },
            auth=True,
        )
        assert st_run_zh == 202
        _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")

        # Analyze was NOT re-run; translate/assign_voices/synthesize_audio/merge_export ran for zh!
        assert [c["phase"] for c in calls] == [
            "translate",
            "assign_voices",
            "synthesize_audio",
            "merge_export",
        ]
        assert all(c["version"] == "zh" for c in calls)
        assert [c["engine"] for c in calls if "engine" in c] == ["kokoro", "kokoro"]

        # Correction/rerun of translate on zh passes version="zh" and restart=True
        calls.clear()
        st_rerun_zh, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={
                "mode": "single",
                "phase": "translate",
                "rerun": True,
                "expected_run_number": 1,
                "expected_language": "zh",
            },
            auth=True,
        )
        assert st_rerun_zh == 202
        _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")
        assert calls == [
            {
                "phase": "translate",
                "version": "zh",
                "volume_id": None,
                "chapter_id": None,
                "restart": True,
            }
        ]

        # Switch back to vi -> VieNeu runtime preserved, en & zh artifacts intact on disk/DB
        st_back_vi, detail_back_vi = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "vi",
                "expected_run_number": 1,
                "expected_language": "zh",
            },
            auth=True,
        )
        assert st_back_vi == 200
        assert detail_back_vi["edition"]["tts_engine"] == "vieneu"
        assert detail_back_vi["phases"][0]["state"] == "done"
        assert detail_back_vi["phases"][1]["state"] == "pending"
        with Project(lib_dir / proj_id, create=False) as check_proj:
            ch1 = check_proj.chapters()[0]
            assert check_proj.audio_path(ch1.id, "en").is_file()
            assert check_proj.audio_path(ch1.id, "zh").is_file()
            zh_tr = check_proj.spans(ch1.id, "zh")[0].translation or ""
            assert zh_tr.startswith("[zh]")
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 3. Unknown PDF on volume 1 + manual override + mixed-volume foreign-only translate
# ---------------------------------------------------------------------------


def test_unknown_pdf_prompts_before_costly_work_and_mixed_volume_translate(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []
    fakes = _make_multilingual_fake_pipeline(calls)
    lib_dir = tmp_path / "lib"
    machine, installed_fn = _make_vieneu_plus_kokoro_machine(tmp_path, kokoro_installed_only=False)

    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=installed_fn,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
        chat_factory=lambda cfg, secret, on_usage: ChatClient(cfg, secret, on_usage=on_usage),
        **fakes,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        pdf_bytes = _build_minimal_pdf_bytes("Chapter 1: Unknown language PDF opening text.")
        st_imp, detail_pdf = _http_json(
            server,
            "POST",
            "/api/projects/import",
            raw_body=pdf_bytes,
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote("Mystery.pdf"),
            },
            auth=True,
        )
        assert st_imp == 201
        proj_id = detail_pdf["id"]
        assert detail_pdf["edition"]["source_language"] == ""
        assert detail_pdf["edition"]["source_confirmed"] is False
        assert detail_pdf["edition"]["source_confirmation_required"] is True
        assert detail_pdf["edition"]["unconfirmed_volume_ids"] == [1]
        assert any(b["code"] == "source_language_required" for b in detail_pdf["phases"][0]["blockers"])

        # Attempting to run before confirming source language is rejected with 0 AI calls
        st_blk, err_blk = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={"mode": "continue", "expected_run_number": 1, "expected_language": "vi"},
            auth=True,
        )
        assert st_blk == 409
        assert err_blk["code"] == "source_language_required"
        assert calls == []

        # PATCH /edition without volume_id on single-volume PDF confirms volume 1 & switches to en
        st_fix, detail_en = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "source_language": "en",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_fix == 200
        assert detail_en["edition"]["source_language"] == "en"
        assert detail_en["edition"]["source_confirmed"] is True
        assert detail_en["edition"]["mode"] == "original"
        assert detail_en["volumes"][0]["source_language"] == "en"
        assert detail_en["volumes"][0]["source_confirmed"] is True

        # Append volume 2 as Chinese EPUB -> mixed-volume project (vol 1 = en, vol 2 = zh)
        zh_epub = _build_epub_bytes("Second Vol", [("Ch 2", "Second volume Chinese text.")], lang="zh-CN")
        st_v2, detail_v2 = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/volumes?expected_run_number=1&expected_language=en",
            raw_body=zh_epub,
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote("Second.epub"),
            },
            auth=True,
        )
        assert st_v2 == 201
        # Whole-book scope (volume_id=all) exposes mixed source languages across vol 1 (en) & vol 2 (zh)
        st_all, detail_all = _http_json(server, "GET", f"/api/projects/{proj_id}?volume_id=all")
        assert st_all == 200
        assert detail_all["edition"]["mixed_source_languages"] is True
        assert detail_all["edition"]["mode"] == "translation"
        vol_modes = {v["id"]: (v["source_language"], v["mode"]) for v in detail_all["volumes"]}
        assert vol_modes == {1: ("en", "original"), 2: ("zh", "translation")}
        assert detail_v2["edition"]["source_language"] == "zh"

        # Multi-volume PATCH source_language without volume_id is rejected; with volume_id succeeds
        st_no_vid, err_no_vid = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "source_language": "ja",
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_no_vid == 400
        assert err_no_vid["code"] == "invalid_volume"

        st_v2_override, detail_override = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "source_language": "ja",
                "volume_id": 2,
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_v2_override == 200
        assert {v["id"]: v["source_language"] for v in detail_override["volumes"]} == {1: "en", 2: "ja"}

        # Consent and run full-book (all volumes) on en edition -> translates ONLY foreign volume 2!
        st_c, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/consent",
            body={
                "endpoint": "http://127.0.0.1:18080/v1",
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_c == 200
        st_run, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={
                "mode": "continue",
                "volume_id": "all",
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_run == 202
        _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")

        translate_calls = [c for c in calls if c["phase"] == "translate"]
        assert len(translate_calls) == 1
        assert translate_calls[0]["volume_id"] == 2
        assert translate_calls[0]["version"] == "en"
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 4. Stale scope guards (language, purpose, run, retry_token) & commercial policy
# ---------------------------------------------------------------------------


def test_stale_edition_guards_retry_token_and_commercial_policy_independence(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []
    fakes = _make_multilingual_fake_pipeline(calls, raise_uncertain_on_analyze=True)
    lib_dir = tmp_path / "lib"
    machine, installed_fn = _make_vieneu_plus_kokoro_machine(tmp_path, kokoro_installed_only=False)

    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=installed_fn,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
        chat_factory=lambda cfg, secret, on_usage: ChatClient(cfg, secret, on_usage=on_usage),
        **fakes,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        epub = _build_epub_bytes("Policy Book", [("Ch 1", "Hello from Alice and Bob.")], lang="en")
        st_imp, detail = _http_json(
            server,
            "POST",
            "/api/projects/import",
            raw_body=epub,
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote("Policy.epub"),
            },
            auth=True,
        )
        assert st_imp == 201
        proj_id = detail["id"]

        # Stale expected_language rejected on PATCH /edition, POST /consent, POST /run, POST /volumes
        st_bad_patch, err_bad_patch = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={"language": "zh", "expected_run_number": 1, "expected_language": "en"},
            auth=True,
        )
        assert st_bad_patch == 409
        assert err_bad_patch["code"] == "stale_edition"

        st_bad_consent, err_bad_consent = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/consent",
            body={
                "endpoint": "http://127.0.0.1:18080/v1",
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_bad_consent == 409
        assert err_bad_consent["code"] == "stale_edition"

        st_bad_run, err_bad_run = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={"mode": "continue", "expected_run_number": 1, "expected_language": "en"},
            auth=True,
        )
        assert st_bad_run == 409
        assert err_bad_run["code"] == "stale_edition"

        st_bad_vol, err_bad_vol = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/volumes?expected_run_number=1&expected_language=en",
            raw_body=epub,
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote("Extra.epub"),
            },
            auth=True,
        )
        assert st_bad_vol == 409
        assert err_bad_vol["code"] == "stale_edition"

        # Grant consent on vi, trigger uncertain analyze, get retry_token bound to vi
        st_c, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/consent",
            body={
                "endpoint": "http://127.0.0.1:18080/v1",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_c == 200
        st_r1, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={"mode": "single", "phase": "analyze", "expected_run_number": 1, "expected_language": "vi"},
            auth=True,
        )
        assert st_r1 == 202
        _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "uncertain")

        st_u, err_u = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={"mode": "single", "phase": "analyze", "expected_run_number": 1, "expected_language": "vi"},
            auth=True,
        )
        assert st_u == 409
        assert err_u["code"] == "uncertain_confirmation_required"
        vi_retry_token = err_u["details"]["retry_token"]
        assert vi_retry_token

        # Switch to zh with commercial purpose (independent of vi!) -> invalidates vi retry token
        st_zh_comm, detail_zh_comm = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "zh",
                "purpose": "commercial",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_zh_comm == 200
        assert detail_zh_comm["edition"]["purpose"] == "commercial"
        assert detail_zh_comm["edition"]["purposes"] == {
            "vi": "personal",
            "en": "personal",
            "zh": "commercial",
        }
        # Kokoro is not commercially eligible -> blocks voice/audio/export, NOT analyze/translate!
        assert detail_zh_comm["edition"]["tts_engine"] == "kokoro"
        assert detail_zh_comm["edition"]["commercial_eligible"] is False
        phase_by_id = {p["id"]: p for p in detail_zh_comm["phases"]}
        assert not any(b.get("purpose") == "commercial" for b in phase_by_id["analyze"]["blockers"])
        assert not any(b.get("purpose") == "commercial" for b in phase_by_id["translate"]["blockers"])
        assert any(
            b.get("purpose") == "commercial" and b["code"] == "unverified_voice_rights"
            for b in phase_by_id["assign_voices"]["blockers"]
        )
        assert any(
            b.get("purpose") == "commercial" and b["code"] == "unverified_voice_rights"
            for b in phase_by_id["synthesize_audio"]["blockers"]
        )
        assert any(
            b.get("purpose") == "commercial" and b["code"] == "unverified_voice_rights"
            for b in phase_by_id["merge_export"]["blockers"]
        )

        # Old vi retry_token is rejected on zh edition
        st_old_tok, err_old_tok = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={
                "mode": "single",
                "phase": "analyze",
                "retry_token": vi_retry_token,
                "expected_run_number": 1,
                "expected_language": "zh",
            },
            auth=True,
        )
        assert st_old_tok == 409
        assert err_old_tok["code"] == "invalid_retry_token"

        # Request a fresh retry_token for zh and confirm -> analyze & translate succeed under commercial!
        st_u_zh, err_u_zh = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={
                "mode": "single",
                "phase": "analyze",
                "expected_run_number": 1,
                "expected_language": "zh",
                "expected_purpose": "commercial",
            },
            auth=True,
        )
        assert st_u_zh == 409
        assert err_u_zh["code"] == "uncertain_confirmation_required"
        zh_retry_token = err_u_zh["details"]["retry_token"]
        assert zh_retry_token
        st_r_an, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={
                "mode": "single",
                "phase": "analyze",
                "retry_token": zh_retry_token,
                "expected_run_number": 1,
                "expected_language": "zh",
                "expected_purpose": "commercial",
            },
            auth=True,
        )
        assert st_r_an == 202
        _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")

        st_r_tr, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={
                "mode": "single",
                "phase": "translate",
                "expected_run_number": 1,
                "expected_language": "zh",
                "expected_purpose": "commercial",
            },
            auth=True,
        )
        assert st_r_tr == 202
        _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")

        # Stale expected_purpose rejected
        st_bad_purp, err_bad_purp = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={
                "mode": "single",
                "phase": "assign_voices",
                "expected_run_number": 1,
                "expected_language": "zh",
                "expected_purpose": "personal",
            },
            auth=True,
        )
        assert st_bad_purp == 409
        assert err_bad_purp["code"] == "stale_edition"

        # Commercial policy blocks assign_voices on Kokoro
        st_comm_blk, err_comm_blk = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={
                "mode": "single",
                "phase": "assign_voices",
                "expected_run_number": 1,
                "expected_language": "zh",
                "expected_purpose": "commercial",
            },
            auth=True,
        )
        assert st_comm_blk == 409
        assert err_comm_blk["code"] == "unverified_voice_rights"
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 5. Compatibility with legacy injected phase callables (without `version` kwarg)
# ---------------------------------------------------------------------------


def test_injected_phase_callables_without_version_kwarg_still_work(tmp_path: Path) -> None:
    invoked: list[str] = []

    def legacy_analyze(
        project: Project,
        chat: Any,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        retry_uncertain: Any = False,
        *,
        volume_id: int | None = None,
        chapter_id: int | None = None,
        restart: bool = False,
        repair_speakers: bool = False,
    ) -> None:
        del chat, progress, pause, retry_uncertain, volume_id, chapter_id, restart, repair_speakers
        invoked.append("legacy_analyze")
        with project.script_transaction():
            for ch in project.chapters():
                project.apply_analysis(
                    ch.id,
                    0,
                    len(ch.text),
                    [AnalysisSpan(0, len(ch.text), "narrator", "")],
                    [],
                    {},
                )
                project.db.execute(
                    "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE chapter=?",
                    (ch.id,),
                )
                project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'analyze','','done')", (ch.id,))

    lib_dir = tmp_path / "lib"
    machine, installed_fn = _make_vieneu_plus_kokoro_machine(tmp_path, kokoro_installed_only=False)
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=installed_fn,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
        chat_factory=lambda cfg, secret, on_usage: ChatClient(cfg, secret, on_usage=on_usage),
        analyze_fn=legacy_analyze,
    )
    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(_build_epub_bytes("Legacy Callable", [("Ch 1", "Hello world.")], lang="en"))
    detail = svc.create_project_from_upload("book.epub", epub_path)
    proj_id = detail["id"]
    svc.grant_consent(proj_id, "http://127.0.0.1:18080/v1", expected_run_number=1, expected_language="vi")
    status_code, _ = svc.start_run(
        proj_id,
        mode="single",
        phase="analyze",
        expected_run_number=1,
        expected_language="vi",
    )
    assert status_code == 202
    _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")
    assert invoked == ["legacy_analyze"]


# ---------------------------------------------------------------------------
# 6. Original-language materialization (single synth, switch, mixed-volume)
# ---------------------------------------------------------------------------


def test_original_materialization_for_single_synth_edition_switch_and_mixed_scope(
    tmp_path: Path,
) -> None:
    """Original EN chapters materialize translations before single synth, on switch, and in mixed scopes (0 AI)."""
    calls: list[dict[str, Any]] = []
    fakes = _make_multilingual_fake_pipeline(calls)
    base_synth = fakes["synthesize_fn"]

    def validating_synth(
        project: Project,
        tts: TtsConfig | None,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        *,
        version: str = TARGET,
        volume_id: int | None = None,
        chapter_id: int | None = None,
        restart: bool = False,
        on_chapter_done: Callable[[int], None] | None = None,
    ) -> list[int]:
        scoped = included_chapters(project.chapters(), volume_id)
        targets = [c for c in scoped if c.id == chapter_id] if chapter_id is not None else scoped
        for ch in targets:
            # Exercises the exact core production guard that previously failed when original rows were missing
            validate_chapter(project, ch.id, version)
        return base_synth(
            project,
            tts,
            progress,
            pause,
            version=version,
            volume_id=volume_id,
            chapter_id=chapter_id,
            restart=restart,
            on_chapter_done=on_chapter_done,
        )

    fakes["synthesize_fn"] = validating_synth
    lib_dir = tmp_path / "lib"
    machine, installed_fn = _make_vieneu_plus_kokoro_machine(tmp_path, kokoro_installed_only=False)
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=installed_fn,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
        chat_factory=lambda cfg, secret, on_usage: ChatClient(cfg, secret, on_usage=on_usage),
        **fakes,
    )

    # A) Analyze under vi, then switch to original en via PATCH /edition -> materializes en rows immediately (0 AI)
    en_epub = tmp_path / "en_v1.epub"
    en_epub.write_bytes(
        _build_epub_bytes("Orig Book", [("Chapter 1", "Alice greeted Bob in English.")], lang="en")
    )
    detail_vi = svc.create_project_from_upload("en_v1.epub", en_epub)
    proj_id = detail_vi["id"]
    svc.grant_consent(proj_id, "http://127.0.0.1:18080/v1", expected_run_number=1, expected_language="vi")
    st_an, _ = svc.start_run(
        proj_id,
        mode="single",
        phase="analyze",
        expected_run_number=1,
        expected_language="vi",
    )
    assert st_an == 202
    _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")

    # No en rows yet while on vi
    with Project(lib_dir / proj_id, create=False) as proj:
        ch1_id = proj.chapters()[0].id
        assert all(s.translation is None for s in proj.spans(ch1_id, "en"))

    calls.clear()
    svc.update_project_edition(
        proj_id,
        language="en",
        expected_run_number=1,
        expected_language="vi",
    )
    assert calls == []
    with Project(lib_dir / proj_id, create=False) as proj:
        validate_chapter(proj, ch1_id, "en")
        assert all(s.translation == s.text for s in proj.spans(ch1_id, "en"))

    # B) Even if en translation rows are cleared manually, single-phase synthesize_audio re-materializes before core synth
    with Project(lib_dir / proj_id, create=False) as proj:
        with proj.script_transaction():
            proj.db.execute("DELETE FROM translations WHERE language='en'")
    st_vo, _ = svc.start_run(
        proj_id,
        mode="single",
        phase="assign_voices",
        voice_strategy="local",
        expected_run_number=1,
        expected_language="en",
    )
    assert st_vo == 202
    _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")

    calls.clear()
    st_syn, _ = svc.start_run(
        proj_id,
        mode="single",
        phase="synthesize_audio",
        expected_run_number=1,
        expected_language="en",
    )
    assert st_syn == 202
    _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")
    assert [c["phase"] for c in calls] == ["synthesize_audio"]
    with Project(lib_dir / proj_id, create=False) as proj:
        validate_chapter(proj, ch1_id, "en")

    # C) Mixed-volume scope (vol 1 = en original, vol 2 = zh foreign) on target=en:
    #    translates ONLY vol 2 (0 translate calls for vol 1), materializes vol 1, and passes validate_chapter for both!
    zh_epub = tmp_path / "zh_v2.epub"
    zh_epub.write_bytes(
        _build_epub_bytes("Vol 2", [("Chapter 2", "第二卷中文内容。")], lang="zh-CN")
    )
    svc.append_volume_from_upload(
        proj_id,
        "zh_v2.epub",
        zh_epub,
        expected_run_number=1,
        expected_language="en",
    )
    with Project(lib_dir / proj_id, create=False) as proj:
        with proj.script_transaction():
            proj.db.execute("DELETE FROM translations WHERE language='en'")
            proj.db.execute("DELETE FROM audio WHERE version='en'")
    calls.clear()
    st_mix, _ = svc.start_run(
        proj_id,
        mode="continue",
        volume_id=None,
        expected_run_number=1,
        expected_language="en",
    )
    assert st_mix == 202
    _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")
    translate_calls = [c for c in calls if c["phase"] == "translate"]
    assert len(translate_calls) == 1
    assert translate_calls[0]["volume_id"] == 2
    with Project(lib_dir / proj_id, create=False) as proj:
        for ch in proj.chapters():
            validate_chapter(proj, ch.id, "en")


# ---------------------------------------------------------------------------
# 7. eSpeak NG engine integration in editions & edition TTS resolution
# ---------------------------------------------------------------------------


def test_espeak_engine_edition_support_and_resolution(tmp_path: Path) -> None:
    assert engine_supports_language("espeak", "en") is True
    assert engine_supports_language("espeak", "en-US") is True
    assert engine_supports_language("espeak", "zh") is True
    assert engine_supports_language("espeak", "vi") is False
    assert "espeak" in preferred_engines_for_language("en")
    assert "espeak" in preferred_engines_for_language("zh")
    assert "espeak" not in preferred_engines_for_language("vi")

    vieneu_model = tmp_path / "vieneu-model"
    vieneu_model.mkdir()
    vieneu_cache = tmp_path / "vieneu-cache"
    vieneu_cache.mkdir()
    espeak_model = tmp_path / "eSpeakNG"
    espeak_model.mkdir()
    (espeak_model / "phondata").write_bytes(b"espeak-data")

    # Global VieNeu + locally installed eSpeak (no Kokoro) -> EN/ZH resolves espeak without changing global VieNeu
    machine = _FakeMachine(
        {
            "quick/base_url": "http://127.0.0.1:18080/v1",
            "quick/model": "fixture-model",
            "tts/engine": "vieneu",
            "tts/python": sys.executable,
            "tts/model": str(vieneu_model),
            "tts/device": "cpu",
            "tts/hf_cache": str(vieneu_cache),
            "tts/profiles/vieneu/python": sys.executable,
            "tts/profiles/vieneu/model": str(vieneu_model),
            "tts/profiles/vieneu/device": "cpu",
            "tts/profiles/vieneu/hf_cache": str(vieneu_cache),
        }
    )

    def _installed_espeak_and_vieneu(eng: str) -> dict[str, str]:
        if eng == "espeak":
            return {"python": sys.executable, "model": str(espeak_model), "device": "cpu", "hf_cache": ""}
        if eng == "vieneu":
            return {
                "python": sys.executable,
                "model": str(vieneu_model),
                "device": "cpu",
                "hf_cache": str(vieneu_cache),
            }
        return {"python": "", "model": "", "device": "cpu", "hf_cache": ""}

    lib_dir = tmp_path / "lib"
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=_installed_espeak_and_vieneu,
        which_fn=lambda _: "ffmpeg",
    )
    eng_vi, _, _ = svc.resolve_edition_tts("vi")
    eng_en, _, _ = svc.resolve_edition_tts("en")
    eng_zh, _, _ = svc.resolve_edition_tts("zh")
    assert eng_vi == "vieneu"
    assert eng_en == "espeak"
    assert eng_zh == "espeak"
    assert machine.value("tts/engine") == "vieneu"

    # Per-edition override accepts 'espeak' for en/zh and rejects it for vi
    proj_dir = lib_dir / "espeak-override"
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("edition_tts_engine:en", "espeak")
        proj.set_setting("edition_tts_engine:vi", "espeak")
        assert edition_tts_engine_override(proj, "en") == "espeak"
        assert edition_tts_engine_override(proj, "vi") == ""

    # Global eSpeak + installed VieNeu -> VI resolves vieneu, EN/ZH stays espeak
    machine.setValue("tts/engine", "espeak")
    machine.setValue("tts/python", sys.executable)
    machine.setValue("tts/model", str(espeak_model))
    machine.setValue("tts/profiles/espeak/python", sys.executable)
    machine.setValue("tts/profiles/espeak/model", str(espeak_model))
    machine.setValue("tts/profiles/espeak/device", "cpu")
    assert svc.resolve_edition_tts("en")[0] == "espeak"
    assert svc.resolve_edition_tts("zh")[0] == "espeak"
    assert svc.resolve_edition_tts("vi")[0] == "vieneu"

    # Settings guidance and validation messages cover both added offline engines.
    assert "eSpeak NG" in TTS_ENGINE_GUIDANCE["espeak"]
    assert "Supertonic 3" in TTS_ENGINE_GUIDANCE["supertonic"]
    vi_guide = tts_engine_guidance(locale="vi")
    en_guide = tts_engine_guidance(locale="en")
    assert "eSpeak NG" in vi_guide["espeak"]
    assert "eSpeak NG" in en_guide["espeak"]
    assert "Supertonic 3" in vi_guide["supertonic"]
    assert "Supertonic 3" in en_guide["supertonic"]
    assert t(
        "Bộ đọc TTS chỉ chấp nhận 'vieneu', 'omnivoice', 'kokoro', 'espeak' hoặc 'supertonic'.",
        locale="en",
    ) == "TTS engine must be 'vieneu', 'omnivoice', 'kokoro', 'espeak', or 'supertonic'."
    assert t(
        "Bộ đọc TTS không hợp lệ (chỉ chấp nhận 'vieneu', 'omnivoice', 'kokoro', 'espeak' hoặc 'supertonic').",
        locale="en",
    ) == "Invalid TTS engine (must be 'vieneu', 'omnivoice', 'kokoro', 'espeak', or 'supertonic')."

    # eSpeak commercial policy fails closed via direct speech.commercial_voices API
    with Project(proj_dir, create=False) as proj:
        espeak_policy = evaluate_commercial_policy(
            proj,
            language="en",
            purpose="commercial",
            engine="espeak",
        )
        assert espeak_policy["eligible"] is False
        assert espeak_policy["status"] == "unknown_engine"


def test_normalize_source_language_full_validation_and_other_rejection(tmp_path: Path) -> None:
    """Full BCP-47 input must validate before matching prefix; manual Other must supply concrete code."""
    assert normalize_source_language("en-US") == "en"
    assert normalize_source_language("zh_Hans") == "zh"
    assert normalize_source_language("fr-FR") == "fr"
    assert normalize_source_language("ko") == "ko"

    for bad in ("en-###", "zh_bad!", "vi-??", "en--us", "other", "other-fr", "und", "unknown", "original"):
        with pytest.raises(ValueError):
            normalize_source_language(bad)

    assert is_original_language("en-###", "en") is False

    # Legacy DB storing literal 'other' stays read-only functional without crashing
    proj_dir = tmp_path / "legacy-other"
    src = tmp_path / "legacy.txt"
    src.write_text("Legacy text.", encoding="utf-8")
    with Project(proj_dir, create=True) as proj:
        v1 = proj.append_volume(src, [DraftChapter("Ch 1", "Legacy text.")])
        proj.set_setting("source_language", "other")
        info = volume_source_info(proj, v1)
        assert info.language == "other"
        assert info.needs_confirmation is False
        assert is_original_language(info.language, "en") is False

    # HTTP PATCH /edition rejects malformed prefix and bare 'other' with 400 invalid_source_language
    lib_dir = tmp_path / "lib"
    machine, installed_fn = _make_vieneu_plus_kokoro_machine(tmp_path, kokoro_installed_only=False)
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=installed_fn,
        which_fn=lambda _: "ffmpeg",
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        pdf_bytes = _build_minimal_pdf_bytes("Chapter 1: PDF text.")
        st_imp, detail_pdf = _http_json(
            server,
            "POST",
            "/api/projects/import",
            raw_body=pdf_bytes,
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote("OtherCheck.pdf"),
            },
            auth=True,
        )
        assert st_imp == 201
        proj_id = detail_pdf["id"]

        for bad_src in ("en-###", "other"):
            st_bad, err_bad = _http_json(
                server,
                "PATCH",
                f"/api/projects/{proj_id}/edition",
                body={
                    "language": "vi",
                    "source_language": bad_src,
                    "expected_run_number": 1,
                    "expected_language": "vi",
                },
                auth=True,
            )
            assert st_bad == 400
            assert err_bad["code"] == "invalid_source_language"

        # Supplying concrete valid code (e.g. 'fr' from manual Other input) succeeds
        st_ok, detail_ok = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "vi",
                "source_language": "fr",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_ok == 200
        assert detail_ok["edition"]["source_language"] == "fr"
        assert detail_ok["edition"]["source_confirmed"] is True
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 8. HTTP PATCH /edition per-edition tts_engine override, choices, & stale guards
# ---------------------------------------------------------------------------


def test_patch_edition_tts_engine_override_choices_isolation_and_same_edition_stale_guards(
    tmp_path: Path,
) -> None:
    """Assign independent TTS engines per edition via HTTP PATCH while keeping global engine and other pins intact."""
    vieneu_model = tmp_path / "vieneu-model"
    vieneu_model.mkdir()
    (vieneu_model / "config.json").write_text("{}", encoding="utf-8")
    vieneu_cache = tmp_path / "vieneu-cache"
    vieneu_cache.mkdir()
    kokoro_model = tmp_path / "kokoro-model"
    kokoro_model.mkdir()
    (kokoro_model / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    espeak_model = tmp_path / "eSpeakNG"
    espeak_model.mkdir()
    (espeak_model / "phondata").write_bytes(b"espeak-data")

    machine = _FakeMachine(
        {
            "quick/base_url": "http://127.0.0.1:18080/v1",
            "quick/model": "fixture-model",
            "quick/mode": "prompt",
            "tts/engine": "vieneu",
            "tts/python": sys.executable,
            "tts/model": str(vieneu_model),
            "tts/device": "cpu",
            "tts/hf_cache": str(vieneu_cache),
            "tts/profiles/vieneu/python": sys.executable,
            "tts/profiles/vieneu/model": str(vieneu_model),
            "tts/profiles/vieneu/device": "cpu",
            "tts/profiles/vieneu/hf_cache": str(vieneu_cache),
            "tts/profiles/kokoro/python": sys.executable,
            "tts/profiles/kokoro/model": str(kokoro_model),
            "tts/profiles/kokoro/device": "cpu",
            "tts/profiles/espeak/python": sys.executable,
            "tts/profiles/espeak/model": str(espeak_model),
            "tts/profiles/espeak/device": "cpu",
        }
    )

    def _installed(engine: str) -> dict[str, str]:
        if engine == "vieneu":
            return {
                "python": sys.executable,
                "model": str(vieneu_model),
                "device": "cpu",
                "hf_cache": str(vieneu_cache),
            }
        if engine == "kokoro":
            return {"python": sys.executable, "model": str(kokoro_model), "device": "cpu", "hf_cache": ""}
        if engine == "espeak":
            return {"python": sys.executable, "model": str(espeak_model), "device": "cpu", "hf_cache": ""}
        return {"python": "", "model": "", "device": "cpu", "hf_cache": ""}

    calls: list[dict[str, Any]] = []
    fakes = _make_multilingual_fake_pipeline(calls)
    lib_dir = tmp_path / "lib"
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=_installed,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
        chat_factory=lambda cfg, secret, on_usage: ChatClient(cfg, secret, on_usage=on_usage),
        **fakes,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        epub = _build_epub_bytes(
            "Dual Engine Book",
            [("Chapter 1", '"Hello Bob," said Alice. "Hi Alice," replied Bob.')],
            lang="en",
        )
        st_imp, detail_vi = _http_json(
            server,
            "POST",
            "/api/projects/import",
            raw_body=epub,
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote("DualEngine.epub"),
            },
            auth=True,
        )
        assert st_imp == 201
        proj_id = detail_vi["id"]
        assert detail_vi["edition"]["tts_engine"] == "vieneu"
        assert detail_vi["edition"]["tts_engine_override"] == ""
        vi_choice_ids = [c["id"] for c in detail_vi["edition"]["tts_engine_choices"]]
        assert "vieneu" in vi_choice_ids
        assert "espeak" not in vi_choice_ids
        assert "kokoro" not in vi_choice_ids

        # Reject invalid engine ID and incompatible engine pairings
        st_inv, err_inv = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "tts_engine": "nonexistent_tts",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_inv == 400
        assert err_inv["code"] == "invalid_engine"

        st_inc1, err_inc1 = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "tts_engine": "vieneu",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_inc1 == 400
        assert err_inc1["code"] == "incompatible_tts_engine"

        st_inc2, err_inc2 = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "vi",
                "tts_engine": "espeak",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_inc2 == 400
        assert err_inc2["code"] == "incompatible_tts_engine"

        # Assign eSpeak specifically to EN edition
        st_en, detail_en = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "tts_engine": "espeak",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_en == 200
        assert detail_en["edition"]["tts_engine"] == "espeak"
        assert detail_en["edition"]["tts_engine_override"] == "espeak"
        en_choices = {c["id"]: c for c in detail_en["edition"]["tts_engine_choices"]}
        assert {"kokoro", "espeak", "omnivoice"}.issubset(en_choices.keys())
        assert en_choices["espeak"]["selected"] is True
        assert en_choices["espeak"]["is_override"] is True
        assert en_choices["kokoro"]["configured"] is True
        assert machine.value("tts/engine") == "vieneu"

        # Omitting tts_engine on same-edition PATCH keeps existing 'espeak' override intact
        st_keep, detail_keep = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "purpose": "commercial",
                "expected_run_number": 1,
                "expected_language": "en",
                "expected_purpose": "personal",
                "expected_source_language": "en",
                "expected_tts_engine": "espeak",
            },
            auth=True,
        )
        assert st_keep == 200
        assert detail_keep["edition"]["purpose"] == "commercial"
        assert detail_keep["edition"]["tts_engine_override"] == "espeak"

        # Same-edition stale guards reject stale expected_purpose, expected_source_language, expected_tts_engine
        st_sp, err_sp = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "tts_engine": "kokoro",
                "expected_run_number": 1,
                "expected_language": "en",
                "expected_purpose": "personal",
            },
            auth=True,
        )
        assert st_sp == 409
        assert err_sp["code"] == "stale_edition"

        st_ss, err_ss = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "tts_engine": "kokoro",
                "expected_run_number": 1,
                "expected_language": "en",
                "expected_source_language": "ja",
            },
            auth=True,
        )
        assert st_ss == 409
        assert err_ss["code"] == "stale_edition"

        st_st, err_st = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "purpose": "personal",
                "expected_run_number": 1,
                "expected_language": "en",
                "expected_tts_engine": "kokoro",
            },
            auth=True,
        )
        assert st_st == 409
        assert err_st["code"] == "stale_edition"

        # Restore personal on EN (keeping espeak), grant consent, and run EN -> uses espeak!
        st_en_pers, _ = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "purpose": "personal",
                "expected_run_number": 1,
                "expected_language": "en",
                "expected_purpose": "commercial",
            },
            auth=True,
        )
        assert st_en_pers == 200
        st_c, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/consent",
            body={
                "endpoint": "http://127.0.0.1:18080/v1",
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_c == 200
        st_r_en, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={"mode": "continue", "expected_run_number": 1, "expected_language": "en"},
            auth=True,
        )
        assert st_r_en == 202
        _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")
        assert [c["engine"] for c in calls if "engine" in c] == ["espeak", "espeak"]
        en_after_run = svc.get_project_detail(proj_id)
        en_merged_url = en_after_run["merged_audio"]["stream_url"]
        assert en_merged_url

        # Assign Kokoro independently to ZH edition and run ZH -> uses kokoro, EN override & pin untouched!
        calls.clear()
        st_zh, detail_zh = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "zh",
                "tts_engine": "kokoro",
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_zh == 200
        assert detail_zh["edition"]["tts_engine"] == "kokoro"
        assert detail_zh["edition"]["tts_engine_override"] == "kokoro"
        st_r_zh, _ = _http_json(
            server,
            "POST",
            f"/api/projects/{proj_id}/run",
            body={"mode": "continue", "expected_run_number": 1, "expected_language": "zh"},
            auth=True,
        )
        assert st_r_zh == 202
        _wait_for(lambda: svc.get_project_detail(proj_id)["job"]["status"] == "completed")
        assert [c["engine"] for c in calls if "engine" in c] == ["kokoro", "kokoro"]

        # Switch back to EN -> EN still pinned to espeak and its merged audio URL is intact
        st_back_en, detail_back_en = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "expected_run_number": 1,
                "expected_language": "zh",
            },
            auth=True,
        )
        assert st_back_en == 200
        assert detail_back_en["edition"]["tts_engine"] == "espeak"
        assert detail_back_en["edition"]["tts_engine_override"] == "espeak"
        assert detail_back_en["merged_audio"]["stream_url"] == en_merged_url

        # Clearing EN override via tts_engine="auto" clears override while preserving already-cast espeak voices/audio;
        # explicitly switching EN to kokoro overrides it cleanly while global stays vieneu
        st_auto, detail_auto = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "tts_engine": "auto",
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_auto == 200
        assert detail_auto["edition"]["tts_engine_override"] == ""
        assert detail_auto["edition"]["tts_engine"] == "espeak"
        assert detail_auto["merged_audio"]["stream_url"] == en_merged_url
        assert machine.value("tts/engine") == "vieneu"

        st_en_kk, detail_en_kk = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "en",
                "tts_engine": "kokoro",
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_en_kk == 200
        assert detail_en_kk["edition"]["tts_engine_override"] == "kokoro"
        assert detail_en_kk["edition"]["tts_engine"] == "kokoro"
        assert machine.value("tts/engine") == "vieneu"

        # Custom Kokoro bundle with actual 'vi' catalog evidence becomes selectable for VI edition,
        # and tts_engine="auto" returns VI back to global default 'vieneu'
        kokoro_cfg = TtsConfig("kokoro", Path(sys.executable), kokoro_model, "cpu")
        save_cached_voices(
            svc.voice_cache_path,
            kokoro_cfg,
            "vi",
            [Voice("vi_custom_kokoro", "Custom VI Kokoro", "vi")],
        )
        st_custom_vi, detail_custom_vi = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "vi",
                "tts_engine": "kokoro",
                "expected_run_number": 1,
                "expected_language": "en",
            },
            auth=True,
        )
        assert st_custom_vi == 200
        assert detail_custom_vi["edition"]["tts_engine"] == "kokoro"
        assert detail_custom_vi["edition"]["tts_engine_override"] == "kokoro"
        assert detail_custom_vi["edition"]["tts_compatible"] is True
        vi_custom_choices = {c["id"]: c for c in detail_custom_vi["edition"]["tts_engine_choices"]}
        assert "kokoro" in vi_custom_choices
        assert vi_custom_choices["kokoro"]["has_catalog_voices"] is True

        st_vi_auto, detail_vi_auto = _http_json(
            server,
            "PATCH",
            f"/api/projects/{proj_id}/edition",
            body={
                "language": "vi",
                "tts_engine": "auto",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_vi_auto == 200
        assert detail_vi_auto["edition"]["tts_engine_override"] == ""
        assert detail_vi_auto["edition"]["tts_engine"] == "vieneu"
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 9. Dynamic shipped spec & commercial-EN preference for registered `supertonic`
# ---------------------------------------------------------------------------


def test_registered_supertonic_commercial_en_preference_stock_only_and_zh_unaffected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shipped `supertonic` (EN-only, stock-preset commercial verifier) is preferred for commercial EN only."""
    vieneu_model = tmp_path / "vieneu-model"
    vieneu_model.mkdir()
    vieneu_cache = tmp_path / "vieneu-cache"
    vieneu_cache.mkdir()
    kokoro_model = tmp_path / "kokoro-model"
    kokoro_model.mkdir()
    (kokoro_model / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    supertonic_model = tmp_path / "supertonic-model"
    supertonic_model.mkdir()
    (supertonic_model / "model.onnx").write_bytes(b"supertonic-stock")

    assert engine_supports_language("supertonic", "en") is True
    assert engine_supports_language("supertonic", "zh") is False
    assert engine_supports_language("supertonic", "vi") is False

    # Personal EN keeps kokoro/espeak/omnivoice first while still offering supertonic;
    # Commercial EN puts supertonic first; ZH is completely unaffected!
    personal_en = preferred_engines_for_language("en", purpose="personal")
    commercial_en = preferred_engines_for_language("en", purpose="commercial")
    personal_zh = preferred_engines_for_language("zh", purpose="personal")
    commercial_zh = preferred_engines_for_language("zh", purpose="commercial")
    assert personal_en[0] == "kokoro"
    assert "supertonic" in personal_en
    assert commercial_en[0] == "supertonic"
    assert {"kokoro", "espeak", "omnivoice"}.issubset(commercial_en)
    assert "supertonic" not in personal_zh
    assert "supertonic" not in commercial_zh

    stock_presets = frozenset({"F1", "M1"})
    real_assess = commercial_voices.assess_commercial_engine

    def _patched_assess(
        engine: str | None = None,
        *,
        config: Any | None = None,
        python: Path | None = None,
        model: Path | None = None,
        device: str | None = None,
        hf_cache: Path | None = None,
        voice_dir: Path | None = None,
        catalog: Sequence[Voice] | None = None,
    ) -> commercial_voices.CommercialEngineAssessment:
        clean = (engine or (config.engine if config is not None else "")).strip().lower()
        if clean == "supertonic":
            m_dir = config.model if config is not None else model
            ok = m_dir is not None and (Path(m_dir) / "model.onnx").is_file()
            return commercial_voices.CommercialEngineAssessment(
                engine="supertonic",
                eligible=ok,
                status="eligible" if ok else "unverified_assets",
                reason="" if ok else "Missing stock supertonic weights",
                license_basis="supertonic_3_openrail_m_stock_en_presets",
                eligible_voice_ids=stock_presets if ok else frozenset(),
            )
        return real_assess(
            engine,
            config=config,
            python=python,
            model=model,
            device=device,
            hf_cache=hf_cache,
            voice_dir=voice_dir,
            catalog=catalog,
        )

    monkeypatch.setattr(commercial_voices, "assess_commercial_engine", _patched_assess)
    monkeypatch.setattr(editions_mod, "assess_commercial_engine", _patched_assess)
    monkeypatch.setattr(web_service_mod, "assess_commercial_engine", _patched_assess)

    machine = _FakeMachine(
        {
            "quick/base_url": "http://127.0.0.1:18080/v1",
            "quick/model": "fixture-model",
            "tts/engine": "vieneu",
            "tts/python": sys.executable,
            "tts/model": str(vieneu_model),
            "tts/device": "cpu",
            "tts/hf_cache": str(vieneu_cache),
            "tts/profiles/vieneu/python": sys.executable,
            "tts/profiles/vieneu/model": str(vieneu_model),
            "tts/profiles/vieneu/device": "cpu",
            "tts/profiles/vieneu/hf_cache": str(vieneu_cache),
            "tts/profiles/kokoro/python": sys.executable,
            "tts/profiles/kokoro/model": str(kokoro_model),
            "tts/profiles/kokoro/device": "cpu",
        }
    )

    def _installed(eng: str) -> dict[str, str]:
        if eng == "vieneu":
            return {
                "python": sys.executable,
                "model": str(vieneu_model),
                "device": "cpu",
                "hf_cache": str(vieneu_cache),
            }
        if eng == "kokoro":
            return {"python": sys.executable, "model": str(kokoro_model), "device": "cpu", "hf_cache": ""}
        if eng == "supertonic":
            return {"python": sys.executable, "model": str(supertonic_model), "device": "cpu", "hf_cache": ""}
        return {"python": "", "model": "", "device": "cpu", "hf_cache": ""}

    lib_dir = tmp_path / "lib"
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=_installed,
        which_fn=lambda _: "ffmpeg",
    )
    # Personal EN selects kokoro; commercial EN automatically selects verified supertonic; personal ZH stays kokoro!
    assert svc.resolve_edition_tts("en", purpose="personal")[0] == "kokoro"
    assert svc.resolve_edition_tts("en", purpose="commercial")[0] == "supertonic"
    assert svc.resolve_edition_tts("zh", purpose="personal")[0] == "kokoro"
    assert svc.resolve_edition_tts("zh", purpose="commercial")[0] == "kokoro"
    assert machine.value("tts/engine") == "vieneu"

    # Never assume commercial rights for custom styles on supertonic
    proj_dir = lib_dir / "supertonic-rights"
    with Project(proj_dir, create=True) as proj:
        st_cfg = TtsConfig("supertonic", Path(sys.executable), supertonic_model, "cpu")
        stock_pol = evaluate_commercial_policy(
            proj,
            language="en",
            purpose="commercial",
            engine="supertonic",
            tts_config=st_cfg,
            voice_ids=["F1"],
        )
        assert stock_pol["eligible"] is True
        custom_pol = evaluate_commercial_policy(
            proj,
            language="en",
            purpose="commercial",
            engine="supertonic",
            tts_config=st_cfg,
            voice_ids=["custom_cloned_style_99"],
        )
        assert custom_pol["eligible"] is False
        assert custom_pol["audio_allowed"] is False

    # HTTP PATCH rejects supertonic on ZH (400 incompatible_tts_engine), allows on EN!
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        epub = _build_epub_bytes("Supertonic Check", [("Ch 1", "English text.")], lang="en")
        st_imp, detail_vi = _http_json(
            server,
            "POST",
            "/api/projects/import",
            raw_body=epub,
            headers={
                "Content-Type": "application/octet-stream",
                "X-File-Name": quote("Supertonic.epub"),
            },
            auth=True,
        )
        assert st_imp == 201
        pid = detail_vi["id"]

        st_zh_bad, err_zh_bad = _http_json(
            server,
            "PATCH",
            f"/api/projects/{pid}/edition",
            body={
                "language": "zh",
                "tts_engine": "supertonic",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_zh_bad == 400
        assert err_zh_bad["code"] == "incompatible_tts_engine"

        st_en_comm, detail_en_comm = _http_json(
            server,
            "PATCH",
            f"/api/projects/{pid}/edition",
            body={
                "language": "en",
                "purpose": "commercial",
                "expected_run_number": 1,
                "expected_language": "vi",
            },
            auth=True,
        )
        assert st_en_comm == 200
        assert detail_en_comm["edition"]["tts_engine"] == "supertonic"
        assert detail_en_comm["edition"]["commercial_eligible"] is True
        choice_ids = [c["id"] for c in detail_en_comm["edition"]["tts_engine_choices"]]
        assert choice_ids[0] == "supertonic"
        assert "kokoro" in choice_ids and "espeak" in choice_ids
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 10. Engine-chooser repeated-poll caching & lazy commercial verification
# ---------------------------------------------------------------------------


def test_engine_chooser_repeated_polls_avoid_unrelated_hashing_and_preserve_custom_kokoro_vi(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Repeated get_project_detail polls must not rehash weights, probe unrelated engines, or run commercial verifier in personal mode."""
    vieneu_model = tmp_path / "vieneu-model"
    vieneu_model.mkdir()
    (vieneu_model / "weights.bin").write_bytes(b"VIENEU-V1")
    vieneu_cache = tmp_path / "vieneu-cache"
    vieneu_cache.mkdir()
    kokoro_model = tmp_path / "kokoro-model"
    kokoro_model.mkdir()
    kokoro_weights = kokoro_model / "model.onnx"
    kokoro_weights.write_bytes(b"KOKORO-V1")
    espeak_model = tmp_path / "eSpeakNG"
    espeak_model.mkdir()
    (espeak_model / "phondata").write_bytes(b"ESPEAK-V1")
    supertonic_model = tmp_path / "supertonic-model"
    supertonic_model.mkdir()
    (supertonic_model / "model.onnx").write_bytes(b"SUPERTONIC-V1")

    machine = _FakeMachine(
        {
            "quick/base_url": "http://127.0.0.1:18080/v1",
            "quick/model": "fixture-model",
            "tts/engine": "kokoro",
            "tts/python": sys.executable,
            "tts/model": str(kokoro_model),
            "tts/device": "cpu",
            "tts/profiles/vieneu/python": sys.executable,
            "tts/profiles/vieneu/model": str(vieneu_model),
            "tts/profiles/vieneu/device": "cpu",
            "tts/profiles/vieneu/hf_cache": str(vieneu_cache),
            "tts/profiles/kokoro/python": sys.executable,
            "tts/profiles/kokoro/model": str(kokoro_model),
            "tts/profiles/kokoro/device": "cpu",
            "tts/profiles/espeak/python": sys.executable,
            "tts/profiles/espeak/model": str(espeak_model),
            "tts/profiles/espeak/device": "cpu",
            "tts/profiles/supertonic/python": sys.executable,
            "tts/profiles/supertonic/model": str(supertonic_model),
            "tts/profiles/supertonic/device": "cpu",
        }
    )

    lib_dir = tmp_path / "lib"
    proj_dir = lib_dir / "chooser-poll-book"
    src = tmp_path / "book.txt"
    src.write_text("Hello world.", encoding="utf-8")
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("target_language", "vi")
        proj.append_volume(src, [DraftChapter("Ch 1", "Hello world.")])

    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _: {},
        which_fn=lambda _: "ffmpeg",
    )
    kokoro_cfg = TtsConfig("kokoro", Path(sys.executable), kokoro_model, "cpu")
    save_cached_voices(svc.voice_cache_path, kokoro_cfg, "vi", [Voice("vi_custom", "Custom VI", "vi")])

    hashed_engines: list[str] = []
    real_identity: Callable[[Any], str] = web_service_mod.model_identity

    def _counted_identity(cfg: Any) -> str:
        hashed_engines.append(str(cfg.engine))
        return real_identity(cfg)

    assess_calls: list[str] = []
    real_assess = web_service_mod.assess_commercial_engine

    def _counted_assess(engine: str | None = None, **kwargs: Any) -> commercial_voices.CommercialEngineAssessment:
        assess_calls.append(str(engine or ""))
        return real_assess(engine, **kwargs)

    monkeypatch.setattr(web_service_mod, "model_identity", _counted_identity)
    monkeypatch.setattr(local_tts, "model_identity", _counted_identity)
    monkeypatch.setattr(web_service_mod, "assess_commercial_engine", _counted_assess)

    try:
        # 1) 10 personal polls on custom Kokoro VI:
        #    - <= 2 identity calls total (0 on polls 2..10!)
        #    - NEVER hashes unrelated engines (vieneu/espeak/supertonic)!
        #    - 0 assess_commercial_engine calls in personal mode!
        #    - custom Kokoro VI remains accurately detected in choices!
        last_detail: dict[str, Any] = {}
        for _ in range(10):
            last_detail = svc.get_project_detail("chooser-poll-book")
        assert len(hashed_engines) <= 2
        assert set(hashed_engines) <= {"kokoro"}
        assert assess_calls == []
        choices_by_id = {c["id"]: c for c in last_detail["edition"]["tts_engine_choices"]}
        assert "kokoro" in choices_by_id
        assert choices_by_id["kokoro"]["has_catalog_voices"] is True
        assert last_detail["edition"]["tts_compatible"] is True

        # 2) Replacing Kokoro weights invalidates cache immediately on next poll
        before_replace = len(hashed_engines)
        kokoro_weights.write_bytes(b"KOKORO-V2-UPDATED")
        svc.get_project_detail("chooser-poll-book")
        assert len(hashed_engines) > before_replace
    finally:
        svc.close()
