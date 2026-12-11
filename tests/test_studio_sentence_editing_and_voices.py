"""Backend contract tests for per-edition sentence editing, spoken sentence preview, single-voice & legacy settings."""

from __future__ import annotations

from http.client import HTTPConnection
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import sys
import threading
from types import SimpleNamespace
from typing import Any
import wave

import pytest

from story_audiobook.pipeline.voice_policy import voice_policy
from story_audiobook.pipeline.voice_selection import propose_voices
from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects import edition_exports, editions
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import register_character, voice_role
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.audio import (
    TARGET_CHANNELS,
    TARGET_SAMPLE_RATE,
    TARGET_SAMPLE_WIDTH,
)
from story_audiobook.speech.local_tts import (
    TtsConfig,
    Voice,
    model_identity,
    save_cached_voices,
)
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web.studio import (
    VOICE_PREVIEW_SAMPLE_TEXT,
    WebStudioController,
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


def _kokoro_machine(tmp_path: Path, *, omni_dir: Path | None = None) -> tuple[_FakeMachine, TtsConfig]:
    model_dir = tmp_path / "kokoro-model"
    model_dir.mkdir(exist_ok=True)
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    values: dict[str, object] = {
        "quick/base_url": "http://127.0.0.1:18080/v1",
        "quick/model": "studio-model",
        "quick/mode": "prompt",
        "tts/engine": "kokoro",
        "tts/python": sys.executable,
        "tts/model": str(model_dir),
        "tts/device": "cpu",
        "tts/profiles/kokoro/python": sys.executable,
        "tts/profiles/kokoro/model": str(model_dir),
        "tts/profiles/kokoro/device": "cpu",
    }
    if omni_dir is not None:
        omni_model = tmp_path / "omni-model"
        omni_model.mkdir(exist_ok=True)
        (omni_model / "config.json").write_text("{}", encoding="utf-8")
        values.update(
            {
                "tts/profiles/omnivoice/python": sys.executable,
                "tts/profiles/omnivoice/model": str(omni_model),
                "tts/profiles/omnivoice/device": "cpu",
            }
        )
    machine = _FakeMachine(values)
    cfg = TtsConfig("kokoro", Path(sys.executable), model_dir, "cpu")
    return machine, cfg


def _tone_wav_bytes(freq_hz: float = 440.0, *, duration_s: float = 0.12) -> bytes:
    total = int(TARGET_SAMPLE_RATE * duration_s)
    samples = bytearray()
    for i in range(total):
        val = int(32767 * 0.35 * math.sin(2.0 * math.pi * freq_hz * i / TARGET_SAMPLE_RATE))
        samples.extend(struct.pack("<h", val))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(TARGET_CHANNELS)
        wf.setsampwidth(TARGET_SAMPLE_WIDTH)
        wf.setframerate(TARGET_SAMPLE_RATE)
        wf.writeframes(bytes(samples))
    return buf.getvalue()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _merged_mp3_path(proj: Project, lang: str) -> Path:
    return proj.root / "audio" / lang / edition_exports.merged_filename_for_scope("all")


def _seed_fake_audio(proj: Project, chapter_id: int, lang: str, fp: str, mp3_bytes: bytes) -> None:
    ch_mp3 = proj.audio_path(chapter_id, lang)
    ch_mp3.parent.mkdir(parents=True, exist_ok=True)
    ch_mp3.write_bytes(mp3_bytes)
    with proj.script_transaction():
        proj.db.execute(
            "INSERT OR REPLACE INTO audio VALUES (?,?,?,1)",
            (chapter_id, lang, fp),
        )

    merged = _merged_mp3_path(proj, lang)
    merged.parent.mkdir(parents=True, exist_ok=True)
    merged_bytes = b"ID3-MERGED-" + lang.encode("ascii") + b"-" + mp3_bytes
    merged.write_bytes(merged_bytes)
    st = merged.stat()
    merged_sha = hashlib.sha256(merged_bytes).hexdigest()
    proj.set_setting(
        f"audio_export:{lang}:all",
        json.dumps(
            {
                "filename": merged.name,
                "chapters": [[chapter_id, fp]],
                "file": [st.st_size, st.st_mtime_ns],
                "sha256": merged_sha,
            }
        ),
    )


def _start_server(server: WebServer) -> threading.Thread:
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.02},
        daemon=True,
    )
    thread.start()
    return thread


def _http(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    auth: bool = False,
    origin: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    host, port = str(server.server_address[0]), int(server.server_address[1])
    headers: dict[str, str] = {}
    payload: bytes | None = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if auth:
        headers["X-CSRF-Token"] = server.csrf_token
        headers["Origin"] = origin if origin is not None else server.url
        headers["Sec-Fetch-Site"] = "same-origin"
    elif origin is not None:
        headers["Origin"] = origin
    if extra_headers:
        headers.update(extra_headers)
    conn = HTTPConnection(host, port, timeout=10)
    try:
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
    finally:
        conn.close()


def _seed_multilingual_project(
    tmp_path: Path,
    lib_dir: Path,
    *,
    project_name: str = "multi-edit-book",
    tts_cfg: TtsConfig,
) -> tuple[Path, str, list[int], list[int]]:
    """Create a 2-chapter project with 'en' & 'zh' editions, Alice & narrator, and chapter/merged MP3s."""
    proj_dir = lib_dir / project_name
    ch1_p1 = "The wind swept across the valley.\n"
    ch1_p2 = "“Hold the lantern high!”"
    ch1_text = ch1_p1 + ch1_p2

    ch2_p1 = "Only first line translated.\n"
    ch2_p2 = "Second line not translated yet."
    ch2_text = ch2_p1 + ch2_p2

    src = tmp_path / f"{project_name}.txt"
    src.write_text(ch1_text + "\n" + ch2_text, encoding="utf-8")
    identity = model_identity(tts_cfg)

    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Multilingual Studio Book")
        proj.set_setting("source_language", "ja")
        proj.set_setting("target_language", "en")
        proj.append_volume(
            src,
            [
                DraftChapter("Chapter 1", ch1_text, included=True),
                DraftChapter("Chapter 2", ch2_text, included=True),
            ],
        )

        with proj.script_transaction():
            alice_pub = register_character(proj, "Alice", gender="female", traits="bright, steady")
            alice_role = voice_role(proj, alice_pub)

            proj.apply_analysis(
                1,
                0,
                len(ch1_text),
                [
                    AnalysisSpan(0, len(ch1_p1), "narrator", "SYS_NARRATOR"),
                    AnalysisSpan(len(ch1_p1), len(ch1_text), "character", "Alice"),
                ],
                [],
                {},
            )
            ch1_spans = proj.spans(1)
            proj.db.execute(
                "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?",
                (ch1_spans[0].id,),
            )
            proj.db.execute(
                "UPDATE spans SET segment_type='dialogue', speaker_id=?, emotion='angry' WHERE id=?",
                (alice_pub, ch1_spans[1].id),
            )
            proj.save_generated(
                1,
                "en",
                {
                    ch1_spans[0].id: "The wind swept across the valley.",
                    ch1_spans[1].id: "Hold the lantern high!",
                },
            )
            proj.save_generated(
                1,
                "zh",
                {
                    ch1_spans[0].id: "寒风掠过山谷。",
                    ch1_spans[1].id: "把灯笼举高！",
                },
            )

            proj.apply_analysis(
                2,
                0,
                len(ch2_text),
                [
                    AnalysisSpan(0, len(ch2_p1), "narrator", "SYS_NARRATOR"),
                    AnalysisSpan(len(ch2_p1), len(ch2_text), "narrator", "SYS_NARRATOR"),
                ],
                [],
                {},
            )
            ch2_spans = proj.spans(2)
            for s in ch2_spans:
                proj.db.execute(
                    "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?",
                    (s.id,),
                )
            proj.save_generated(2, "en", {ch2_spans[0].id: "Only first line translated."})

            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'analyze','','done')")
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (2,'analyze','','done')")
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'translate','en','done')")
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'translate','zh','done')")

        proj.set_voice("en", "narrator", identity, "en_narrator", False)
        proj.set_voice("en", alice_role, identity, "en_alice", False)
        proj.set_voice("zh", "narrator", identity, "zh_narrator", False)
        proj.set_voice("zh", alice_role, identity, "zh_alice", False)

        _seed_fake_audio(proj, 1, "en", "fp-en-ch1", b"ID3-EN-CH1-AUDIO")
        _seed_fake_audio(proj, 1, "zh", "fp-zh-ch1", b"ID3-ZH-CH1-AUDIO")

        return proj_dir, alice_role, [s.id for s in ch1_spans], [s.id for s in ch2_spans]


# ---------------------------------------------------------------------------
# 1. Targeted Project store methods: keep_edited_translation & accept_generated_translation
# ---------------------------------------------------------------------------


def test_store_keep_edited_and_accept_generated_edition_isolation(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    _, tts_cfg = _kokoro_machine(tmp_path)
    proj_dir, _alice_role, ch1_spans, _ = _seed_multilingual_project(
        tmp_path, lib_dir, project_name="store-methods-book", tts_cfg=tts_cfg
    )
    span_id = ch1_spans[0]

    with Project(proj_dir, create=False) as proj:
        zh_mp3_before = _sha256_file(proj.audio_path(1, "zh"))
        zh_merged_before = _sha256_file(_merged_mp3_path(proj, "zh"))

        # Without manual edit, keep_edited_translation raises ValueError
        with pytest.raises(ValueError):
            proj.keep_edited_translation(span_id, "en")

        # Save manual edit on 'en', record a reading pause, then simulate stale re-translation
        proj.set_translation(span_id, "en", "My custom English line.")
        proj.replace_reading_pauses(1, "en", span_id, {5: "longer"})
        with proj.script_transaction():
            proj.db.execute(
                "UPDATE translations SET generated=?, stale=1 WHERE span=? AND language=?",
                ("Fresh machine English line.", span_id, "en"),
            )

        # Keep manual edit -> clears stale=0, preserves edited text, invalidates 'en' audio/exports only
        assert proj.keep_edited_translation(span_id, "en") is True
        row = proj.db.execute(
            "SELECT generated, edited, stale FROM translations WHERE span=? AND language=?",
            (span_id, "en"),
        ).fetchone()
        assert row == ("Fresh machine English line.", "My custom English line.", 0)
        assert proj.audio_current_path(1, "en", allow_export=False) is None
        assert proj.reading_pauses(1, "en") == {(span_id, 5): "longer"}

        # Idempotent second keep returns False
        assert proj.keep_edited_translation(span_id, "en") is False

        # Restore fake 'en' audio, then accept_generated_translation -> clears edited & reading_pauses
        _seed_fake_audio(proj, 1, "en", "fp-en-ch1-v2", b"ID3-EN-CH1-REBUILT")

        assert proj.accept_generated_translation(span_id, "en") is True
        row2 = proj.db.execute(
            "SELECT generated, edited, stale FROM translations WHERE span=? AND language=?",
            (span_id, "en"),
        ).fetchone()
        assert row2 == ("Fresh machine English line.", None, 0)
        assert proj.reading_pauses(1, "en") == {}
        assert proj.audio_current_path(1, "en", allow_export=False) is None

        # Non-target edition ('zh') remained completely untouched
        zh_row = proj.db.execute(
            "SELECT generated, edited, stale FROM translations WHERE span=? AND language=?",
            (span_id, "zh"),
        ).fetchone()
        assert zh_row == ("寒风掠过山谷。", None, 0)
        assert proj.audio_current_path(1, "zh", allow_export=False) is not None
        assert _sha256_file(proj.audio_path(1, "zh")) == zh_mp3_before
        assert _sha256_file(_merged_mp3_path(proj, "zh")) == zh_merged_before
        zh_export = json.loads(proj.setting("audio_export:zh:all"))
        assert zh_export.get("stale") is not True

        # accept_generated_translation raises ValueError if generated text is missing
        with proj.script_transaction():
            proj.db.execute(
                "UPDATE translations SET generated='' WHERE span=? AND language=?",
                (span_id, "en"),
            )
        with pytest.raises(ValueError):
            proj.accept_generated_translation(span_id, "en")


# ---------------------------------------------------------------------------
# 2. PATCH /sentences/{span}: save, keep, generated, stale manual access, edition isolation
# ---------------------------------------------------------------------------


def test_sentence_patch_save_keep_generated_and_edition_isolation(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, tts_cfg = _kokoro_machine(tmp_path)
    proj_dir, _alice_role, ch1_spans, ch2_spans = _seed_multilingual_project(
        tmp_path, lib_dir, project_name="patch-book", tts_cfg=tts_cfg
    )

    with Project(proj_dir, create=False) as proj:
        zh_mp3_sha = _sha256_file(proj.audio_path(1, "zh"))
        zh_merged_sha = _sha256_file(_merged_mp3_path(proj, "zh"))

    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    controller = WebStudioController(
        svc,
        load_catalog_fn=lambda _c, _lang: [
            Voice("en_narrator", "EN Narrator", "en"),
            Voice("en_alice", "EN Alice", "en"),
            Voice("zh_narrator", "ZH Narrator", "zh"),
            Voice("zh_alice", "ZH Alice", "zh"),
        ],
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    _start_server(server)
    try:
        # 1) Reader & Compare for 'en' return target-scoped editing fields
        st_r, _, raw_r = _http(server, "GET", "/api/projects/patch-book/chapters/1/reader?language=en")
        assert st_r == 200
        reader_en = json.loads(raw_r.decode("utf-8"))
        assert reader_en["language"] == "en"
        assert "purpose" not in reader_en
        assert reader_en["translation_state"] == "complete"
        assert len(reader_en["cards"]) == 2
        card0 = reader_en["cards"][0]
        assert card0["span_id"] == ch1_spans[0]
        assert card0["edited"] is False
        assert card0["stale"] is False
        assert card0["needs_review"] is False
        assert card0["generated_text"] == "The wind swept across the valley."
        assert isinstance(card0["edit_revision"], str) and card0["edit_revision"]
        assert "source_text" not in card0

        # Compare for 'zh' is independently scoped
        st_c, _, raw_c = _http(
            server, "GET", "/api/projects/patch-book/chapters/1/translation-compare?language=zh"
        )
        assert st_c == 200
        cmp_zh = json.loads(raw_c.decode("utf-8"))
        assert cmp_zh["language"] == "zh"
        assert "purpose" not in cmp_zh
        assert cmp_zh["rows"][0]["span_id"] == ch1_spans[0]
        assert cmp_zh["rows"][0]["translated_text"] == "寒风掠过山谷。"
        assert cmp_zh["rows"][0]["generated_text"] == "寒风掠过山谷。"
        assert cmp_zh["rows"][0]["edit_revision"] != card0["edit_revision"]

        # Partial chapter 2 with NO stale manual edits still hides cards on /reader
        st_p, _, raw_p = _http(server, "GET", "/api/projects/patch-book/chapters/2/reader?language=en")
        assert st_p == 200
        reader_ch2 = json.loads(raw_p.decode("utf-8"))
        assert reader_ch2["translation_state"] == "partial"
        assert reader_ch2["cards"] == []

        # 2) PATCH action="save" on ch1 span 0 for 'en'
        st_save, _, raw_save = _http(
            server,
            "PATCH",
            f"/api/projects/patch-book/chapters/1/sentences/{ch1_spans[0]}",
            body={
                "language": "en",
                "action": "save",
                "text": "The cold wind swept across the valley.",
                "expected_revision": card0["edit_revision"],
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_save == 200
        saved = json.loads(raw_save.decode("utf-8"))
        assert saved["changed"] is True
        assert saved["edited"] is True
        assert saved["stale"] is False
        assert saved["needs_review"] is False
        assert saved["text"] == "The cold wind swept across the valley."
        assert saved["generated_text"] == "The wind swept across the valley."
        assert saved["edit_revision"] != card0["edit_revision"]
        assert saved["reader_revision"] != reader_en["reader_revision"]
        assert saved["audio_ready"] is False
        assert saved["audio_stale"] is True
        assert saved["sentence"]["span_id"] == ch1_spans[0]

        # Verify 'en' merged export was archived & invalidated while 'zh' remained untouched
        with Project(proj_dir, create=False) as proj:
            en_export = json.loads(proj.setting("audio_export:en:all"))
            assert en_export.get("stale") is True
            assert edition_exports.resolve_previous_export(proj, "en", None, volumes_count=1) is not None
            zh_export = json.loads(proj.setting("audio_export:zh:all"))
            assert zh_export.get("stale") is not True
            assert _sha256_file(proj.audio_path(1, "zh")) == zh_mp3_sha
            assert _sha256_file(_merged_mp3_path(proj, "zh")) == zh_merged_sha

        # Verify UI-style PATCH using chapter reader_revision also succeeds on span 1
        st_save2, _, raw_save2 = _http(
            server,
            "PATCH",
            f"/api/projects/patch-book/chapters/1/sentences/{ch1_spans[1]}",
            body={
                "language": "en",
                "action": "save",
                "text": "Raise the lantern high!",
                "expected_revision": saved["reader_revision"],
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_save2 == 200
        saved2 = json.loads(raw_save2.decode("utf-8"))
        assert saved2["edited"] is True
        assert saved2["text"] == "Raise the lantern high!"

        # 3) Mark span 0 stale (with fresh generated candidate) & span 1 unedited+stale so chapter is NOT fresh!
        with Project(proj_dir, create=False) as proj:
            with proj.script_transaction():
                proj.db.execute(
                    "UPDATE translations SET generated=?, stale=1 WHERE span=? AND language='en'",
                    ("A fresh wind blew through the valley.", ch1_spans[0]),
                )
                proj.db.execute(
                    "UPDATE translations SET edited=NULL, stale=1 WHERE span=? AND language='en'",
                    (ch1_spans[1],),
                )
                proj.db.execute(
                    "DELETE FROM chapter_runs WHERE chapter=1 AND kind='translate' AND version='en'"
                )

        # /reader MUST still expose stale manually edited line even when chapter is partial/not fresh!
        st_r_stale, _, raw_r_stale = _http(
            server, "GET", "/api/projects/patch-book/chapters/1/reader?language=en"
        )
        assert st_r_stale == 200
        stale_reader = json.loads(raw_r_stale.decode("utf-8"))
        assert stale_reader["translation_state"] == "partial"
        assert stale_reader["stale_edited_count"] == 1
        assert len(stale_reader["cards"]) == 2
        stale_card0 = stale_reader["cards"][0]
        stale_card1 = stale_reader["cards"][1]
        assert stale_card0["edited"] is True
        assert stale_card0["stale"] is True
        assert stale_card0["needs_review"] is True
        assert stale_card0["text"] == "The cold wind swept across the valley."
        assert stale_card0["generated_text"] == "A fresh wind blew through the valley."
        # Unedited stale line does NOT leak stale unedited text
        assert stale_card1["edited"] is False
        assert stale_card1["stale"] is True
        assert stale_card1["text"] == ""

        # /translation-compare also keeps stale manually edited line visible while masking unedited stale line
        st_c_stale, _, raw_c_stale = _http(
            server, "GET", "/api/projects/patch-book/chapters/1/translation-compare?language=en"
        )
        assert st_c_stale == 200
        stale_cmp = json.loads(raw_c_stale.decode("utf-8"))
        assert stale_cmp["rows"][0]["translated_text"] == "The cold wind swept across the valley."
        assert stale_cmp["rows"][0]["needs_review"] is True
        assert stale_cmp["rows"][0]["generated_text"] == "A fresh wind blew through the valley."
        assert stale_cmp["rows"][1]["translated_text"] is None

        # 4) PATCH action="keep" resolves stale manual edit on span 0
        st_keep, _, raw_keep = _http(
            server,
            "PATCH",
            f"/api/projects/patch-book/chapters/1/sentences/{ch1_spans[0]}",
            body={
                "language": "en",
                "action": "keep",
                "expected_revision": stale_card0["edit_revision"],
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_keep == 200
        kept = json.loads(raw_keep.decode("utf-8"))
        assert kept["changed"] is True
        assert kept["edited"] is True
        assert kept["stale"] is False
        assert kept["needs_review"] is False
        assert kept["text"] == "The cold wind swept across the valley."

        # action="keep" on unedited span 1 fails with 409 no_manual_edit
        st_keep_err, _, raw_keep_err = _http(
            server,
            "PATCH",
            f"/api/projects/patch-book/chapters/1/sentences/{ch1_spans[1]}",
            body={
                "language": "en",
                "action": "keep",
                "expected_revision": stale_card1["edit_revision"],
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_keep_err == 409
        assert json.loads(raw_keep_err.decode("utf-8"))["code"] == "no_manual_edit"

        # 5) PATCH action="generated" on span 0 restores generated text & on span 1 resolves stale -> chapter complete!
        st_gen0, _, raw_gen0 = _http(
            server,
            "PATCH",
            f"/api/projects/patch-book/chapters/1/sentences/{ch1_spans[0]}",
            body={
                "language": "en",
                "action": "generated",
                "expected_revision": kept["edit_revision"],
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_gen0 == 200
        gen0 = json.loads(raw_gen0.decode("utf-8"))
        assert gen0["changed"] is True
        assert gen0["edited"] is False
        assert gen0["stale"] is False
        assert gen0["text"] == "A fresh wind blew through the valley."

        st_gen1, _, raw_gen1 = _http(
            server,
            "PATCH",
            f"/api/projects/patch-book/chapters/1/sentences/{ch1_spans[1]}",
            body={
                "language": "en",
                "action": "generated",
                "expected_revision": stale_card1["edit_revision"],
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_gen1 == 200
        gen1 = json.loads(raw_gen1.decode("utf-8"))
        assert gen1["translation_state"] == "complete"
        assert gen1["stale_count"] == 0

        # action="generated" on untranslated ch2 span 1 -> 409 no_generated_translation
        st_c2, _, raw_c2 = _http(
            server, "GET", "/api/projects/patch-book/chapters/2/translation-compare?language=en"
        )
        assert st_c2 == 200
        ch2_row1 = json.loads(raw_c2.decode("utf-8"))["rows"][1]
        assert ch2_row1["span_id"] == ch2_spans[1]
        st_no_gen, _, raw_no_gen = _http(
            server,
            "PATCH",
            f"/api/projects/patch-book/chapters/2/sentences/{ch2_spans[1]}",
            body={
                "language": "en",
                "action": "generated",
                "expected_revision": ch2_row1["edit_revision"],
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_no_gen == 409
        assert json.loads(raw_no_gen.decode("utf-8"))["code"] == "no_generated_translation"
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 3. PATCH guards: CSRF, unknown edition, original, stale run/rev, cross-edition, busy
# ---------------------------------------------------------------------------


def test_sentence_patch_guards_run_revision_edition_busy_and_csrf(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, tts_cfg = _kokoro_machine(tmp_path)
    _proj_dir, _alice_role, ch1_spans, _ = _seed_multilingual_project(
        tmp_path, lib_dir, project_name="guard-book", tts_cfg=tts_cfg
    )
    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    controller = WebStudioController(svc)
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    _start_server(server)
    try:
        st_r, _, raw_r = _http(server, "GET", "/api/projects/guard-book/chapters/1/reader?language=en")
        assert st_r == 200
        en_rev = json.loads(raw_r.decode("utf-8"))["cards"][0]["edit_revision"]

        path = f"/api/projects/guard-book/chapters/1/sentences/{ch1_spans[0]}"

        # Missing same-origin headers -> 403 CSRF rejected
        st_csrf, _, _ = _http(
            server,
            "PATCH",
            path,
            body={
                "language": "en",
                "action": "save",
                "text": "Blocked.",
                "expected_revision": en_rev,
                "expected_run_number": 1,
            },
            auth=False,
        )
        assert st_csrf == 403

        # Unknown edition -> 404 edition_not_found
        st_ed, _, raw_ed = _http(
            server,
            "PATCH",
            path,
            body={
                "language": "fr",
                "action": "save",
                "text": "Bonjour.",
                "expected_revision": en_rev,
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_ed == 404
        assert json.loads(raw_ed.decode("utf-8"))["code"] == "edition_not_found"

        # Original edition not editable -> 400 original_not_editable
        st_orig, _, raw_orig = _http(
            server,
            "PATCH",
            path,
            body={
                "language": "original",
                "action": "save",
                "text": "Nope.",
                "expected_revision": en_rev,
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_orig == 400
        assert json.loads(raw_orig.decode("utf-8"))["code"] == "original_not_editable"

        # Empty text -> 400 empty_text
        st_empty, _, raw_empty = _http(
            server,
            "PATCH",
            path,
            body={
                "language": "en",
                "action": "save",
                "text": "   ",
                "expected_revision": en_rev,
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_empty == 400
        assert json.loads(raw_empty.decode("utf-8"))["code"] == "empty_text"

        # Stale run number -> 409 stale_run
        st_run, _, raw_run = _http(
            server,
            "PATCH",
            path,
            body={
                "language": "en",
                "action": "save",
                "text": "Updated.",
                "expected_revision": en_rev,
                "expected_run_number": 99,
            },
            auth=True,
        )
        assert st_run == 409
        assert json.loads(raw_run.decode("utf-8"))["code"] == "stale_run"

        # Cross-edition revision replay (en revision used on zh) -> 409 stale_revision
        st_cross, _, raw_cross = _http(
            server,
            "PATCH",
            path,
            body={
                "language": "zh",
                "action": "save",
                "text": "改写。",
                "expected_revision": en_rev,
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_cross == 409
        assert json.loads(raw_cross.decode("utf-8"))["code"] == "stale_revision"

        # Wrong span id -> 404 span_not_found
        st_span, _, raw_span = _http(
            server,
            "PATCH",
            "/api/projects/guard-book/chapters/1/sentences/99999",
            body={
                "language": "en",
                "action": "save",
                "text": "Updated.",
                "expected_revision": en_rev,
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_span == 404
        assert json.loads(raw_span.decode("utf-8"))["code"] == "span_not_found"

        # Active background job on project -> 409 project_busy
        svc_any: Any = svc
        with svc_any._lock:
            svc_any._jobs["guard-book"] = SimpleNamespace(active=True, phase="translate", thread=None)
        try:
            st_busy, _, raw_busy = _http(
                server,
                "PATCH",
                path,
                body={
                    "language": "en",
                    "action": "save",
                    "text": "Blocked by job.",
                    "expected_revision": en_rev,
                    "expected_run_number": 1,
                },
                auth=True,
            )
            assert st_busy == 409
            assert json.loads(raw_busy.decode("utf-8"))["code"] == "project_busy"
        finally:
            with svc_any._lock:
                svc_any._jobs.pop("guard-book", None)
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 4. POST /sentences/{span}/preview: real spoken synthesis, effective speaker,
#    OmniVoice emotion variant, cache identity, streaming & busy guards
# ---------------------------------------------------------------------------


def test_sentence_preview_effective_speaker_draft_text_stream_and_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib_dir = tmp_path / "lib"
    omni_dir = lib_dir / "omnivoice-voices"
    omni_dir.mkdir(parents=True, exist_ok=True)
    machine, kokoro_cfg = _kokoro_machine(tmp_path, omni_dir=omni_dir)
    proj_dir, alice_role, ch1_spans, _ = _seed_multilingual_project(
        tmp_path, lib_dir, project_name="preview-book", tts_cfg=kokoro_cfg
    )

    omni_model = tmp_path / "omni-model"
    omni_cfg = TtsConfig("omnivoice", Path(sys.executable), omni_model, "cpu", voice_dir=omni_dir)
    omni_identity = model_identity(omni_cfg)

    with Project(proj_dir, create=False) as proj:
        proj.set_setting("edition_tts_engine:zh", "omnivoice")
        proj.set_voice("zh", alice_role, omni_identity, "omni_alice", True)

    synth_calls: list[tuple[str, str, str, str]] = []
    omni_rev_state = {"rev": "rev-v1"}

    def _fake_synth(cfg: TtsConfig, voice_id: str, lang: str, text: str) -> tuple[bytes, str]:
        synth_calls.append((cfg.engine, voice_id, lang, text))
        freq = 320.0 + 40.0 * len(synth_calls)
        return _tone_wav_bytes(freq_hz=freq), "audio/wav"

    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    save_cached_voices(
        svc.voice_cache_path,
        kokoro_cfg,
        "en",
        [
            Voice("en_narrator", "EN Narrator", "en"),
            Voice("en_alice", "EN Alice", "en"),
        ],
    )

    from story_audiobook.web import studio as studio_mod

    orig_fast = studio_mod.resolve_fast_voice_catalog

    def _fast_catalog(cfg: TtsConfig, lang: str, *, cache_path: Path | None = None) -> list[Voice] | None:
        if cfg.engine == "omnivoice":
            rev_tag = omni_rev_state["rev"]
            return [
                Voice("omni_alice", "Omni Alice", lang, audio_revision=rev_tag),
                Voice(
                    "omni_alice:angry",
                    "Omni Alice (Angry)",
                    lang,
                    base_voice_id="omni_alice",
                    emotion="angry",
                    audio_revision=f"{rev_tag}-angry",
                ),
            ]
        return orig_fast(cfg, lang, cache_path=cache_path)

    monkeypatch.setattr(studio_mod, "resolve_fast_voice_catalog", _fast_catalog)
    controller = WebStudioController(svc, synthesize_preview_fn=_fake_synth)
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    _start_server(server)
    try:
        # 1) Preview narrator span with persisted text (text omitted)
        st1, _, raw1 = _http(
            server,
            "POST",
            f"/api/projects/preview-book/chapters/1/sentences/{ch1_spans[0]}/preview",
            body={"language": "en", "expected_run_number": 1},
            auth=True,
        )
        assert st1 == 200
        p1 = json.loads(raw1.decode("utf-8"))
        assert p1["role"] == "narrator"
        assert p1["voice_id"] == "en_narrator"
        assert p1["engine"] == "kokoro"
        assert p1["text"] == "The wind swept across the valley."
        assert p1["is_draft_preview"] is False
        assert p1["cached"] is False
        assert p1["audio_url"].startswith("/api/projects/preview-book/voices/preview/")
        assert synth_calls[-1] == ("kokoro", "en_narrator", "en", "The wind swept across the valley.")

        # Stream returned tokenized media URL + Range 206 support
        st_get, hdr_get, audio_raw = _http(server, "GET", p1["audio_url"])
        assert st_get == 200
        assert hdr_get["content-type"] == "audio/wav"
        assert audio_raw.startswith(b"RIFF")

        st_rng, hdr_rng, rng_raw = _http(
            server, "GET", p1["audio_url"], extra_headers={"Range": "bytes=0-31"}
        )
        assert st_rng == 206
        assert len(rng_raw) == 32
        assert hdr_rng["content-range"].startswith("bytes 0-31/")

        # 2) Identical request hits synth cache (cached=True, no extra synth call)
        calls_before = len(synth_calls)
        st1b, _, raw1b = _http(
            server,
            "POST",
            f"/api/projects/preview-book/chapters/1/sentences/{ch1_spans[0]}/preview",
            body={"language": "en", "expected_run_number": 1},
            auth=True,
        )
        assert st1b == 200
        assert json.loads(raw1b.decode("utf-8"))["cached"] is True
        assert len(synth_calls) == calls_before

        # 3) Preview dialogue span with DRAFT text -> uses Alice's voice, does NOT mutate DB!
        st2, _, raw2 = _http(
            server,
            "POST",
            f"/api/projects/preview-book/chapters/1/sentences/{ch1_spans[1]}/preview",
            body={
                "language": "en",
                "text": "Lift the lantern higher now!",
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st2 == 200
        p2 = json.loads(raw2.decode("utf-8"))
        assert p2["role"] == alice_role
        assert p2["speaker_label"] == "Alice"
        assert p2["voice_id"] == "en_alice"
        assert p2["is_draft_preview"] is True
        assert synth_calls[-1] == ("kokoro", "en_alice", "en", "Lift the lantern higher now!")
        with Project(proj_dir, create=False) as proj:
            row = proj.db.execute(
                "SELECT edited FROM translations WHERE span=? AND language='en'",
                (ch1_spans[1],),
            ).fetchone()
            assert row == (None,)

        # 4) OmniVoice 'zh' dialogue span with emotion='angry' selects variant 'omni_alice:angry'
        #    and honors voice audio_revision in cache identity + invalidation!
        st3, _, raw3 = _http(
            server,
            "POST",
            f"/api/projects/preview-book/chapters/1/sentences/{ch1_spans[1]}/preview",
            body={"language": "zh", "expected_run_number": 1},
            auth=True,
        )
        assert st3 == 200
        p3 = json.loads(raw3.decode("utf-8"))
        assert p3["engine"] == "omnivoice"
        assert p3["base_voice_id"] == "omni_alice"
        assert p3["voice_id"] == "omni_alice:angry"
        assert p3["cached"] is False
        assert synth_calls[-1] == ("omnivoice", "omni_alice:angry", "zh", "把灯笼举高！")

        # Bumping preset audio_revision busts cache key without colliding with rev-v1
        omni_rev_state["rev"] = "rev-v2"
        st3b, _, raw3b = _http(
            server,
            "POST",
            f"/api/projects/preview-book/chapters/1/sentences/{ch1_spans[1]}/preview",
            body={"language": "zh", "expected_run_number": 1},
            auth=True,
        )
        assert st3b == 200
        p3b = json.loads(raw3b.decode("utf-8"))
        assert p3b["cached"] is False

        # invalidate_omni_voice_previews('omni_alice') evicts variant tokens & synth cache
        controller.invalidate_omni_voice_previews("omni_alice")
        st_evicted, _, _ = _http(server, "GET", p3b["audio_url"])
        assert st_evicted == 404

        # 5) Guards: active project job -> 409 preview_busy; stale run -> 409 stale_run
        svc_any: Any = svc
        with svc_any._lock:
            svc_any._jobs["preview-book"] = SimpleNamespace(active=True, phase="synthesize_audio", thread=None)
        try:
            st_busy, _, raw_busy = _http(
                server,
                "POST",
                f"/api/projects/preview-book/chapters/1/sentences/{ch1_spans[0]}/preview",
                body={"language": "en", "expected_run_number": 1},
                auth=True,
            )
            assert st_busy == 409
            assert json.loads(raw_busy.decode("utf-8"))["code"] == "preview_busy"
        finally:
            with svc_any._lock:
                svc_any._jobs.pop("preview-book", None)

        st_stale_run, _, raw_stale_run = _http(
            server,
            "POST",
            f"/api/projects/preview-book/chapters/1/sentences/{ch1_spans[0]}/preview",
            body={"language": "en", "expected_run_number": 5},
            auth=True,
        )
        assert st_stale_run == 409
        assert json.loads(raw_stale_run.decode("utf-8"))["code"] == "stale_run"

        # 6) Unassigned voice -> 409 voice_unassigned
        with Project(proj_dir, create=False) as proj:
            with proj.script_transaction():
                proj.db.execute("DELETE FROM voices WHERE version='en' AND role='narrator'")
        st_unassigned, _, raw_unassigned = _http(
            server,
            "POST",
            f"/api/projects/preview-book/chapters/1/sentences/{ch1_spans[0]}/preview",
            body={"language": "en", "expected_run_number": 1},
            auth=True,
        )
        assert st_unassigned == 409
        assert json.loads(raw_unassigned.decode("utf-8"))["code"] == "voice_unassigned"
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 5. POST /voices/single: explicit confirm, all book roles, future chapters, isolation
# ---------------------------------------------------------------------------


def test_single_voice_confirmation_future_chapters_and_edition_isolation(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, tts_cfg = _kokoro_machine(tmp_path)
    proj_dir, alice_role, _ch1_spans, _ = _seed_multilingual_project(
        tmp_path, lib_dir, project_name="single-voice-book", tts_cfg=tts_cfg
    )
    identity = model_identity(tts_cfg)

    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    en_voices = [
        Voice("en_narrator", "EN Narrator", "en"),
        Voice("en_alice", "EN Alice", "en"),
        Voice("en_solo", "EN Solo Voice", "en"),
    ]
    zh_voices = [
        Voice("zh_narrator", "ZH Narrator", "zh"),
        Voice("zh_alice", "ZH Alice", "zh"),
    ]
    save_cached_voices(svc.voice_cache_path, tts_cfg, "en", en_voices)
    save_cached_voices(svc.voice_cache_path, tts_cfg, "zh", zh_voices)

    controller = WebStudioController(
        svc,
        load_catalog_fn=lambda _c, lang: en_voices if lang == "en" else zh_voices,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    _start_server(server)
    try:
        # Read current voice_revision for 'en'
        st_v, _, raw_v = _http(server, "GET", "/api/projects/single-voice-book/voices?language=en")
        assert st_v == 200
        voices_en = json.loads(raw_v.decode("utf-8"))
        assert voices_en["single_voice_supported"] is True
        assert "purpose" not in voices_en
        assert "commercial_ready" not in voices_en
        assert "commercial_filtered_count" not in voices_en
        rev_en = voices_en["voice_revision"]

        # 1) confirm=False when existing assignments exist -> 409 confirmation_required, 0 writes!
        st_nc, _, raw_nc = _http(
            server,
            "POST",
            "/api/projects/single-voice-book/voices/single",
            body={
                "language": "en",
                "voice_id": "en_solo",
                "confirm": False,
                "expected_run_number": 1,
                "expected_revision": rev_en,
            },
            auth=True,
        )
        assert st_nc == 409
        nc_err = json.loads(raw_nc.decode("utf-8"))
        assert nc_err["code"] == "confirmation_required"
        assert len(nc_err["details"]["overwritten_roles"]) == 2
        with Project(proj_dir, create=False) as proj:
            assert proj.voice_assignments("en", "kokoro")["narrator"][1] == "en_narrator"

        # 2) Stale revision -> 409 stale_revision
        st_sr, _, raw_sr = _http(
            server,
            "POST",
            "/api/projects/single-voice-book/voices/single",
            body={
                "language": "en",
                "voice_id": "en_solo",
                "confirm": True,
                "expected_run_number": 1,
                "expected_revision": "bad-rev",
            },
            auth=True,
        )
        assert st_sr == 409
        assert json.loads(raw_sr.decode("utf-8"))["code"] == "stale_revision"

        # 3) confirm=True applies 'en_solo' to ALL book roles (system + characters) + future chapters!
        st_ok, _, raw_ok = _http(
            server,
            "POST",
            "/api/projects/single-voice-book/voices/single",
            body={
                "language": "en",
                "voice_id": "en_solo",
                "confirm": True,
                "expected_run_number": 1,
                "expected_revision": rev_en,
            },
            auth=True,
        )
        assert st_ok == 200
        ok_body = json.loads(raw_ok.decode("utf-8"))
        assert ok_body["language"] == "en"
        assert "purpose" not in ok_body
        assert ok_body["voice_id"] == "en_solo"
        assert ok_body["single_voice"] is True
        assert ok_body["voices"]["single_voice"]["voice_id"] == "en_solo"
        assert ok_body["voices"]["whitelist"] == ["en_solo"]
        assert ok_body["voices"]["share_voices"] is True

        with Project(proj_dir, create=False) as proj:
            en_assignments = proj.voice_assignments("en", "kokoro")
            for role in ("narrator", "unknown", "crowd", "extra_male", "extra_female", alice_role):
                assert en_assignments[role] == (identity, "en_solo", True)

            # Policy restricts whitelist to ['en_solo'] with share=True
            allowed, share = voice_policy(proj, "kokoro", "en")
            assert allowed == {"en_solo"}
            assert share is True

            # Future chapter introduces a brand new character 'Bob' -> propose_voices assigns 'en_solo' automatically!
            with proj.script_transaction():
                bob_pub = register_character(proj, "Bob", gender="male", traits="gruff")
            bob_role = voice_role(proj, bob_pub)
            propose_voices(
                proj,
                "en",
                identity,
                en_voices,
                {bob_role: "Bob", "narrator": "Narrator"},
                language="en",
            )
            assert proj.voice_assignments("en", "kokoro")[bob_role][1] == "en_solo"

            # Non-target edition ('zh') remained completely unchanged!
            zh_assignments = proj.voice_assignments("zh", "kokoro")
            assert zh_assignments["narrator"] == (identity, "zh_narrator", False)
            assert zh_assignments[alice_role] == (identity, "zh_alice", False)
            zh_allowed, zh_share = voice_policy(proj, "kokoro", "zh")
            assert zh_allowed is None
            assert zh_share is False
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 6. Legacy purpose settings ignored (assign, policy, single-voice, edit, preview),
#    per-edition locks, normal catalog guards, and en/zh/vi preview fallbacks
# ---------------------------------------------------------------------------


def test_legacy_purpose_settings_ignored_per_edition_locks_and_preview_fallbacks(
    tmp_path: Path,
) -> None:
    lib_dir = tmp_path / "lib"
    machine, tts_cfg = _kokoro_machine(tmp_path)
    proj_dir, alice_role, ch1_spans, _ = _seed_multilingual_project(
        tmp_path, lib_dir, project_name="legacy-purpose-book", tts_cfg=tts_cfg
    )
    identity = model_identity(tts_cfg)

    # Seed legacy commercial/personal/corrupt purpose keys directly in SQLite (no destructive migration).
    with Project(proj_dir, create=False) as proj:
        proj.set_setting("edition_purpose:en", "commercial")
        proj.set_setting("edition_purpose:zh", "personal")
        proj.set_setting(f"edition_purpose:{TARGET}", "corrupt_unknown_mode")
        proj.set_setting("usage_mode", "commercial")
        proj.set_voice(TARGET, "narrator", identity, "vi_an", False)

    en_voices = [
        Voice("en_free_ok", "EN Voice A", "en"),
        Voice("en_personal_only", "EN Voice B", "en"),
        Voice("en_narrator", "EN Narrator", "en"),
        Voice("en_alice", "EN Alice", "en"),
    ]
    zh_voices = [
        Voice("zh_narrator", "ZH Narrator", "zh"),
        Voice("zh_alice", "ZH Alice", "zh"),
    ]
    vi_voices = [Voice("vi_an", "VI An", TARGET)]

    synth_calls: list[tuple[str, str, str, str]] = []

    def _fake_synth(cfg: TtsConfig, voice_id: str, lang: str, text: str) -> tuple[bytes, str]:
        synth_calls.append((cfg.engine, voice_id, lang, text))
        return _tone_wav_bytes(440.0), "audio/wav"

    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    save_cached_voices(svc.voice_cache_path, tts_cfg, "en", en_voices)
    save_cached_voices(svc.voice_cache_path, tts_cfg, "zh", zh_voices)
    save_cached_voices(svc.voice_cache_path, tts_cfg, TARGET, vi_voices)

    controller = WebStudioController(
        svc,
        load_catalog_fn=lambda _c, lang: (
            en_voices if lang == "en" else (zh_voices if lang == "zh" else vi_voices)
        ),
        synthesize_preview_fn=_fake_synth,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    _start_server(server)
    try:
        # 1) Legacy edition_purpose:en=commercial & usage_mode=commercial are ignored:
        #    all catalog voices are available with no sale/purpose fields on panel, catalog, or roles.
        st_en_get, _, raw_en_get = _http(
            server, "GET", "/api/projects/legacy-purpose-book/voices?language=en"
        )
        assert st_en_get == 200
        v_en = json.loads(raw_en_get.decode("utf-8"))
        for removed_key in ("purpose", "commercial_ready", "commercial_filtered_count", "all_catalog_count"):
            assert removed_key not in v_en
        assert v_en["catalog_count"] == len(en_voices)
        assert [v["id"] for v in v_en["catalog_voices"]] == [
            "en_free_ok",
            "en_personal_only",
            "en_narrator",
            "en_alice",
        ]
        for voice_item in v_en["catalog_voices"]:
            assert "commercial_eligible" not in voice_item
            assert "license_status" not in voice_item
        for role_item in v_en["roles"]:
            assert "commercial_eligible" not in role_item
            assert "commercial_reason" not in role_item

        # Corrupt legacy edition_purpose:vi also opens normally.
        st_vi_get, _, raw_vi_get = _http(
            server, "GET", f"/api/projects/legacy-purpose-book/voices?language={TARGET}"
        )
        assert st_vi_get == 200
        v_vi = json.loads(raw_vi_get.decode("utf-8"))
        assert "purpose" not in v_vi
        assert [v["id"] for v in v_vi["catalog_voices"]] == ["vi_an"]

        # 2) Reader, sentence editing, and sentence preview work normally under legacy settings
        #    and tolerate unused legacy `purpose` fields from older HTTP clients.
        st_rdr, _, raw_rdr = _http(
            server, "GET", "/api/projects/legacy-purpose-book/chapters/1/reader?language=en"
        )
        assert st_rdr == 200
        rdr = json.loads(raw_rdr.decode("utf-8"))
        assert "purpose" not in rdr
        edit_rev = rdr["cards"][0]["edit_revision"]

        st_edit, _, raw_edit = _http(
            server,
            "PATCH",
            f"/api/projects/legacy-purpose-book/chapters/1/sentences/{ch1_spans[0]}",
            body={
                "language": "en",
                "purpose": "commercial",
                "action": "save",
                "text": "The cool wind swept across the valley.",
                "expected_revision": edit_rev,
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_edit == 200
        edited = json.loads(raw_edit.decode("utf-8"))
        assert edited["edited"] is True
        assert edited["text"] == "The cool wind swept across the valley."

        st_sprev, _, raw_sprev = _http(
            server,
            "POST",
            f"/api/projects/legacy-purpose-book/chapters/1/sentences/{ch1_spans[0]}/preview",
            body={
                "language": "en",
                "purpose": "commercial",
                "expected_revision": edited["edit_revision"],
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_sprev == 200
        sprev = json.loads(raw_sprev.decode("utf-8"))
        assert sprev["text"] == "The cool wind swept across the valley."
        assert sprev["audio_url"].startswith("/api/projects/legacy-purpose-book/voices/preview/")
        st_wav, hdr_wav, wav_bytes = _http(server, "GET", sprev["audio_url"])
        assert st_wav == 200
        assert hdr_wav["content-type"] == "audio/wav"
        assert wav_bytes.startswith(b"RIFF")

        # 3) Assign & lock voice on 'en' (ignoring legacy commercial setting & unused purpose field) ->
        #    per-edition lock does NOT affect 'zh'!
        st_assign, _, raw_assign = _http(
            server,
            "POST",
            "/api/projects/legacy-purpose-book/voices/assign",
            body={
                "language": "en",
                "purpose": "commercial",
                "role": alice_role,
                "voice_id": "en_free_ok",
                "locked": True,
                "expected_run_number": 1,
                "expected_voice_revision": v_en["voice_revision"],
            },
            auth=True,
        )
        assert st_assign == 200
        assign_body = json.loads(raw_assign.decode("utf-8"))
        assert "purpose" not in assign_body["voices"]
        with Project(proj_dir, create=False) as proj:
            assert proj.voice_assignments("en", "kokoro")[alice_role] == (
                identity,
                "en_free_ok",
                True,
            )
            # 'zh' Alice remains unlocked with 'zh_alice'
            assert proj.voice_assignments("zh", "kokoro")[alice_role] == (
                identity,
                "zh_alice",
                False,
            )

        # Policy and single-voice also succeed normally under legacy commercial settings
        st_pol, _, raw_pol = _http(
            server,
            "POST",
            "/api/projects/legacy-purpose-book/voices/policy",
            body={
                "language": "en",
                "purpose": "commercial",
                "allow_all": False,
                "voice_ids": ["en_personal_only", "en_free_ok"],
                "share": True,
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_pol == 200
        pol_body = json.loads(raw_pol.decode("utf-8"))
        assert pol_body["whitelist"] == ["en_free_ok", "en_personal_only"]

        st_single, _, raw_single = _http(
            server,
            "POST",
            "/api/projects/legacy-purpose-book/voices/single",
            body={
                "language": "en",
                "purpose": "commercial",
                "voice_id": "en_personal_only",
                "confirm": True,
                "expected_run_number": 1,
                "expected_revision": pol_body["voice_revision"],
            },
            auth=True,
        )
        assert st_single == 200
        single_body = json.loads(raw_single.decode("utf-8"))
        assert "purpose" not in single_body
        assert single_body["voice_id"] == "en_personal_only"

        # Normal catalog/language restrictions remain enforced!
        st_unknown, _, raw_unknown = _http(
            server,
            "POST",
            "/api/projects/legacy-purpose-book/voices/assign",
            body={
                "language": "en",
                "role": "narrator",
                "voice_id": "nonexistent_voice",
                "locked": False,
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_unknown == 400
        assert json.loads(raw_unknown.decode("utf-8"))["code"] == "voice_not_in_catalog"

        # Legacy settings remain intact on disk (non-destructive)
        with Project(proj_dir, create=False) as proj:
            assert proj.setting("edition_purpose:en") == "commercial"
            assert proj.setting("usage_mode") == "commercial"
            assert proj.setting(f"edition_purpose:{TARGET}") == "corrupt_unknown_mode"

        # 4) Project voice-preview fallback sentences for en, zh, and vi
        st_pen, _, raw_pen = _http(
            server,
            "POST",
            "/api/projects/legacy-purpose-book/voices/preview",
            body={"language": "en", "purpose": "commercial", "role": "narrator", "expected_run_number": 1},
            auth=True,
        )
        assert st_pen == 200
        pen = json.loads(raw_pen.decode("utf-8"))
        assert pen["language"] == "en"
        assert pen["sample_text"] != VOICE_PREVIEW_SAMPLE_TEXT
        assert "sample" in pen["sample_text"].lower() or "preview" in pen["sample_text"].lower()

        st_pzh, _, raw_pzh = _http(
            server,
            "POST",
            "/api/projects/legacy-purpose-book/voices/preview",
            body={"language": "zh", "role": "narrator", "expected_run_number": 1},
            auth=True,
        )
        assert st_pzh == 200
        pzh = json.loads(raw_pzh.decode("utf-8"))
        assert pzh["language"] == "zh"
        assert pzh["sample_text"] != VOICE_PREVIEW_SAMPLE_TEXT
        assert any("\u4e00" <= ch <= "\u9fff" for ch in pzh["sample_text"])

        st_pvi, _, raw_pvi = _http(
            server,
            "POST",
            "/api/projects/legacy-purpose-book/voices/preview",
            body={"language": TARGET, "role": "narrator", "expected_run_number": 1},
            auth=True,
        )
        assert st_pvi == 200
        pvi = json.loads(raw_pvi.decode("utf-8"))
        assert pvi["language"] == TARGET
        assert pvi["sample_text"] == VOICE_PREVIEW_SAMPLE_TEXT
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 7. Per-volume original immutability (en on en, zh on zh-Hant, mixed books)
#    and compatibility with original materialization + original sentence preview
# ---------------------------------------------------------------------------


def test_original_source_immutability_per_volume_mixed_books_and_preview(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, tts_cfg = _kokoro_machine(tmp_path)
    identity = model_identity(tts_cfg)
    proj_dir = lib_dir / "mixed-origin-book"

    v1_line = "The harbor bell rang at midnight."
    v2_line = "燈塔的光芒照亮了平靜的海面。"

    src1 = tmp_path / "vol1-en.txt"
    src1.write_text(v1_line, encoding="utf-8")
    src2 = tmp_path / "vol2-zh-hant.txt"
    src2.write_text(v2_line, encoding="utf-8")

    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Mixed Origin Book")
        proj.set_setting("target_language", "en")
        proj.append_volume(src1, [DraftChapter("Vol 1 Ch 1 (EN)", v1_line, included=True)])
        proj.append_volume(src2, [DraftChapter("Vol 2 Ch 1 (ZH-Hant)", v2_line, included=True)])

        # Per-volume source languages: Vol 1 = en, Vol 2 = zh-Hant (raw tag preserved/normalized)
        editions.record_volume_source_language(proj, 1, "en", origin="epub_metadata")
        proj.set_setting("volume_source_language:2", "zh-Hant")
        proj.set_setting("volume_source_language_origin:2", "epub_metadata")

        with proj.script_transaction():
            proj.apply_analysis(
                1,
                0,
                len(v1_line),
                [AnalysisSpan(0, len(v1_line), "narrator", "SYS_NARRATOR")],
                [],
                {},
            )
            proj.apply_analysis(
                2,
                0,
                len(v2_line),
                [AnalysisSpan(0, len(v2_line), "narrator", "SYS_NARRATOR")],
                [],
                {},
            )
            ch1_span_id = proj.spans(1)[0].id
            ch2_span_id = proj.spans(2)[0].id
            proj.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR'")

            # Translations across editions:
            # - Vol 1 (EN source) translated to 'zh'
            # - Vol 2 (ZH-Hant source) translated to 'en'
            proj.save_generated(1, "zh", {ch1_span_id: "午夜时分，港口钟声响起。"})
            proj.save_generated(2, "en", {ch2_span_id: "The lighthouse beam lit the calm sea."})
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'analyze','','done')")
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (2,'analyze','','done')")
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'translate','zh','done')")
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (2,'translate','en','done')")

        proj.set_voice("en", "narrator", identity, "en_narrator", False)
        proj.set_voice("zh", "narrator", identity, "zh_narrator", False)
        _seed_fake_audio(proj, 1, "en", "fp-en-ch1", b"ID3-EN-ORIGINAL-CH1")
        _seed_fake_audio(proj, 2, "zh", "fp-zh-ch2", b"ID3-ZH-ORIGINAL-CH2")
        en_ch1_sha = _sha256_file(proj.audio_path(1, "en"))
        zh_ch2_sha = _sha256_file(proj.audio_path(2, "zh"))

    synth_calls: list[tuple[str, str, str, str]] = []

    def _fake_synth(cfg: TtsConfig, voice_id: str, lang: str, text: str) -> tuple[bytes, str]:
        synth_calls.append((cfg.engine, voice_id, lang, text))
        return _tone_wav_bytes(440.0), "audio/wav"

    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    save_cached_voices(svc.voice_cache_path, tts_cfg, "en", [Voice("en_narrator", "EN Narrator", "en")])
    save_cached_voices(svc.voice_cache_path, tts_cfg, "zh", [Voice("zh_narrator", "ZH Narrator", "zh")])
    controller = WebStudioController(svc, synthesize_preview_fn=_fake_synth)
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    _start_server(server)
    try:
        # 1) Vol 1 (EN source) viewed with canonical language=en is ORIGINAL & NOT EDITABLE
        st_r1, _, raw_r1 = _http(server, "GET", "/api/projects/mixed-origin-book/chapters/1/reader?language=en")
        assert st_r1 == 200
        r1 = json.loads(raw_r1.decode("utf-8"))
        assert r1["mode"] == "original"
        assert r1["is_original"] is True
        assert r1["editable"] is False
        assert r1["source_language"] == "en"
        assert r1["translation_state"] == "complete"
        assert len(r1["cards"]) == 1
        assert r1["cards"][0]["text"] == v1_line
        assert r1["cards"][0]["editable"] is False
        assert r1["cards"][0]["edited"] is False
        assert r1["cards"][0]["stale"] is False
        assert r1["cards"][0]["generated_text"] is None
        rev_before_mat = r1["reader_revision"]
        edit_rev_before_mat = r1["cards"][0]["edit_revision"]

        # Compare for Vol 1 with language=en also marks immutable original
        st_c1, _, raw_c1 = _http(
            server, "GET", "/api/projects/mixed-origin-book/chapters/1/translation-compare?language=en"
        )
        assert st_c1 == 200
        c1 = json.loads(raw_c1.decode("utf-8"))
        assert c1["mode"] == "original"
        assert c1["is_original"] is True
        assert c1["editable"] is False
        assert c1["source_language"] == "en"
        assert c1["rows"][0]["editable"] is False
        assert c1["rows"][0]["translated_text"] == v1_line
        assert c1["rows"][0]["generated_text"] is None

        # Simulate web/service original materialization writing a mirrored row into translations(span,'en'):
        # reader/compare/revisions MUST stay stable and ignore translations rows for original chapters!
        with Project(proj_dir, create=False) as proj:
            with proj.script_transaction():
                proj.save_generated(1, "en", {ch1_span_id: v1_line})
        st_r1m, _, raw_r1m = _http(server, "GET", "/api/projects/mixed-origin-book/chapters/1/reader?language=en")
        assert st_r1m == 200
        r1m = json.loads(raw_r1m.decode("utf-8"))
        assert r1m["editable"] is False
        assert r1m["reader_revision"] == rev_before_mat
        assert r1m["cards"][0]["edit_revision"] == edit_rev_before_mat
        assert r1m["cards"][0]["generated_text"] is None

        # 2) PATCH save / keep / generated on Vol 1 (EN source) with language=en OR language=original MUST fail 400!
        for req_lang in ("en", "original"):
            for action in ("save", "keep", "generated"):
                body: dict[str, Any] = {
                    "language": req_lang,
                    "action": action,
                    "expected_revision": edit_rev_before_mat,
                    "expected_run_number": 1,
                }
                if action == "save":
                    body["text"] = "Tampered English source."
                st_rej, _, raw_rej = _http(
                    server,
                    "PATCH",
                    f"/api/projects/mixed-origin-book/chapters/1/sentences/{ch1_span_id}",
                    body=body,
                    auth=True,
                )
                assert st_rej == 400, f"Expected 400 for {req_lang}/{action}, got {st_rej}: {raw_rej!r}"
                assert json.loads(raw_rej.decode("utf-8"))["code"] == "original_not_editable"

        # 3) Preview of original Vol 1 (EN) is STILL ALLOWED with omitted text OR exact source text,
        #    for both language=en and language=original, while tampered draft text is rejected (400)!
        st_prev1, _, raw_prev1 = _http(
            server,
            "POST",
            f"/api/projects/mixed-origin-book/chapters/1/sentences/{ch1_span_id}/preview",
            body={
                "language": "en",
                "expected_revision": edit_rev_before_mat,
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_prev1 == 200
        prev1 = json.loads(raw_prev1.decode("utf-8"))
        assert prev1["is_original"] is True
        assert prev1["editable"] is False
        assert prev1["is_draft_preview"] is False
        assert prev1["text"] == v1_line
        assert prev1["audio_url"].startswith("/api/projects/mixed-origin-book/voices/preview/")
        assert synth_calls[-1] == ("kokoro", "en_narrator", "en", v1_line)

        st_prev_orig_exact, _, raw_prev_orig_exact = _http(
            server,
            "POST",
            f"/api/projects/mixed-origin-book/chapters/1/sentences/{ch1_span_id}/preview",
            body={
                "language": "original",
                "text": v1_line,
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_prev_orig_exact == 200
        assert json.loads(raw_prev_orig_exact.decode("utf-8"))["text"] == v1_line

        st_prev_tamper, _, raw_prev_tamper = _http(
            server,
            "POST",
            f"/api/projects/mixed-origin-book/chapters/1/sentences/{ch1_span_id}/preview",
            body={
                "language": "en",
                "text": "Tampered draft preview on original source.",
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_prev_tamper == 400
        assert json.loads(raw_prev_tamper.decode("utf-8"))["code"] == "original_not_editable"

        # 4) Vol 2 (zh-Hant source) viewed with canonical language=zh is ORIGINAL & IMMUTABLE!
        st_r2z, _, raw_r2z = _http(server, "GET", "/api/projects/mixed-origin-book/chapters/2/reader?language=zh")
        assert st_r2z == 200
        r2z = json.loads(raw_r2z.decode("utf-8"))
        assert r2z["mode"] == "original"
        assert r2z["is_original"] is True
        assert r2z["editable"] is False
        assert r2z["source_language"] == "zh"
        assert r2z["cards"][0]["text"] == v2_line
        assert r2z["cards"][0]["editable"] is False

        st_patch_z, _, raw_patch_z = _http(
            server,
            "PATCH",
            f"/api/projects/mixed-origin-book/chapters/2/sentences/{ch2_span_id}",
            body={
                "language": "zh",
                "action": "save",
                "text": "被篡改的繁体原文。",
                "expected_revision": r2z["cards"][0]["edit_revision"],
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_patch_z == 400
        assert json.loads(raw_patch_z.decode("utf-8"))["code"] == "original_not_editable"

        st_prev_z, _, raw_prev_z = _http(
            server,
            "POST",
            f"/api/projects/mixed-origin-book/chapters/2/sentences/{ch2_span_id}/preview",
            body={"language": "zh", "expected_run_number": 1},
            auth=True,
        )
        assert st_prev_z == 200
        assert json.loads(raw_prev_z.decode("utf-8"))["text"] == v2_line
        assert synth_calls[-1] == ("kokoro", "zh_narrator", "zh", v2_line)

        # 5) Cross-volume editing STILL WORKS in the SAME mixed book:
        #    - Vol 2 (zh-Hant source) under language=en IS translated & editable!
        #    - Vol 1 (EN source) under language=zh IS translated & editable!
        st_r2e, _, raw_r2e = _http(server, "GET", "/api/projects/mixed-origin-book/chapters/2/reader?language=en")
        assert st_r2e == 200
        r2e = json.loads(raw_r2e.decode("utf-8"))
        assert r2e["mode"] == "translation"
        assert r2e["is_original"] is False
        assert r2e["editable"] is True
        assert r2e["cards"][0]["editable"] is True

        st_save_v2e, _, raw_save_v2e = _http(
            server,
            "PATCH",
            f"/api/projects/mixed-origin-book/chapters/2/sentences/{ch2_span_id}",
            body={
                "language": "en",
                "action": "save",
                "text": "The lighthouse beam illuminated the calm sea.",
                "expected_revision": r2e["cards"][0]["edit_revision"],
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_save_v2e == 200
        assert json.loads(raw_save_v2e.decode("utf-8"))["edited"] is True

        st_r1z, _, raw_r1z = _http(server, "GET", "/api/projects/mixed-origin-book/chapters/1/reader?language=zh")
        assert st_r1z == 200
        r1z = json.loads(raw_r1z.decode("utf-8"))
        assert r1z["mode"] == "translation"
        assert r1z["editable"] is True

        st_save_v1z, _, raw_save_v1z = _http(
            server,
            "PATCH",
            f"/api/projects/mixed-origin-book/chapters/1/sentences/{ch1_span_id}",
            body={
                "language": "zh",
                "action": "save",
                "text": "午夜时分，港口的钟声回荡。",
                "expected_revision": r1z["cards"][0]["edit_revision"],
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_save_v1z == 200
        assert json.loads(raw_save_v1z.decode("utf-8"))["edited"] is True

        # Original audio files on both original volumes remained byte-for-byte untouched
        with Project(proj_dir, create=False) as proj:
            assert _sha256_file(proj.audio_path(1, "en")) == en_ch1_sha
            assert _sha256_file(proj.audio_path(2, "zh")) == zh_ch2_sha
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 8. Direct studio_editing APIs: legacy/known edition discovery via actual data,
#    no purpose field on EditionContext or voice revision, legacy keys ignored
# ---------------------------------------------------------------------------


def test_studio_editing_direct_editions_discovery_and_legacy_purpose_ignored(
    tmp_path: Path,
) -> None:
    from story_audiobook.web import studio_editing
    from story_audiobook.web.service import WebServiceError

    lib_dir = tmp_path / "lib"
    _, tts_cfg = _kokoro_machine(tmp_path)
    proj_dir, _alice_role, ch1_spans, _ = _seed_multilingual_project(
        tmp_path, lib_dir, project_name="direct-api-book", tts_cfg=tts_cfg
    )

    with Project(proj_dir, create=False) as proj:
        # 1) Legacy subtag edition in translations ('en-gb') & export-only edition ('fr')
        #    are discovered from actual edition data, while stale edition_purpose:de is ignored.
        with proj.script_transaction():
            proj.db.execute(
                "INSERT INTO translations(span, language, generated, edited, stale) VALUES (?, 'en-gb', ?, NULL, 0)",
                (ch1_spans[0], "Colourful autumn leaves."),
            )
        proj.set_setting("audio_export:fr:all", json.dumps({"filename": "fr.mp3", "chapters": []}))
        proj.set_setting("edition_purpose:de", "commercial")
        proj.set_setting("edition_purpose:en", "corrupt_legacy_value")
        proj.set_setting("usage_mode", "commercial")

        ctx_en = studio_editing.resolve_edition_context(proj, "en", require_existing=True)
        assert ctx_en.version == "en"
        assert not hasattr(ctx_en, "purpose")
        assert "en-gb" in ctx_en.registered_editions
        assert "fr" in ctx_en.registered_editions
        assert "de" not in ctx_en.registered_editions

        # Edition with only a stale edition_purpose:de setting and no actual data is rejected with 404
        with pytest.raises(WebServiceError) as err_info:
            studio_editing.resolve_edition_context(proj, "de", require_existing=True)
        assert err_info.value.status == 404
        assert err_info.value.code == "edition_not_found"

        # 2) Voice revision token is deterministic and independent of legacy purpose settings
        rev_commercial = studio_editing.compute_edition_voice_revision(
            proj, 1, "en", "kokoro", reading_language="en"
        )
        proj.set_setting("edition_purpose:en", "personal")
        proj.set_setting("usage_mode", "personal")
        rev_personal = studio_editing.compute_edition_voice_revision(
            proj, 1, "en", "kokoro", reading_language="en"
        )
        proj.set_setting("edition_purpose:en", "")
        proj.set_setting("usage_mode", "")
        rev_empty = studio_editing.compute_edition_voice_revision(
            proj, 1, "en", "kokoro", reading_language="en"
        )
        assert rev_commercial == rev_personal == rev_empty
