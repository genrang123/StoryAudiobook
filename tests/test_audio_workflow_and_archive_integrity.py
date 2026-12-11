"""Focused tests for normal no-mode audio workflow, legacy settings tolerance, and archive integrity."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
from typing import Any, cast

import pytest

from story_audiobook.pipeline import backend, workflow
from story_audiobook.pipeline.backend import Runner, build_chapter_audio_recipe
from story_audiobook.projects import edition_exports, editions
from story_audiobook.projects.audio_integrity import (
    clear_digest_cache,
    hash_staged_file,
    parse_chapter_receipt,
)
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import register_character
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.audio import AudioCue, EncodedAudio, MergedAudio
from story_audiobook.speech.local_tts import TtsConfig, Voice, model_identity


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _seed_mixed_role_project(
    proj_dir: Path,
    *,
    num_chapters: int = 2,
    include_minor_role: bool = True,
) -> tuple[Project, str]:
    """Create a translated project with narrator, major character Alice, and optional minor extra_male role."""
    proj = Project(proj_dir, create=True)
    src = proj_dir / "source.txt"
    chapters_draft: list[DraftChapter] = []
    for idx in range(1, num_chapters + 1):
        if include_minor_role:
            txt = f'Opening {idx}. "Alice speaks {idx}." "Guard shouts {idx}."'
        else:
            txt = f'Opening {idx}. "Alice speaks {idx}."'
        chapters_draft.append(DraftChapter(f"Chương {idx}", txt))
    src.write_text("\n\n".join(c.text for c in chapters_draft), encoding="utf-8")
    proj.append_volume(src, chapters_draft)
    proj.set_setting("target_language", "vi")
    proj.set_setting("source_language", "en")

    with proj.script_transaction():
        alice_pub = register_character(proj, "Alice", gender="female")
        alice_cid = int(
            proj.db.execute("SELECT id FROM characters WHERE public_id=?", (alice_pub,)).fetchone()[0]
        )
        alice_role = f"character:{alice_cid}"
        for ch in proj.chapters():
            text = ch.text
            q1 = text.index('"Alice')
            if include_minor_role:
                q2 = text.index(' "Guard')
                spans_in = [
                    AnalysisSpan(0, q1, "narrator", "SYS_NARRATOR"),
                    AnalysisSpan(q1, q2, "character", "Alice"),
                    AnalysisSpan(q2, len(text), "extra_male", "SYS_EXTRA_MALE"),
                ]
                proj.apply_analysis(ch.id, 0, len(text), spans_in, [], {})
                spans = proj.spans(ch.id)
                proj.db.execute(
                    "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?",
                    (spans[0].id,),
                )
                proj.db.execute(
                    "UPDATE spans SET segment_type='dialogue', speaker_id=?, character=? WHERE id=?",
                    (alice_pub, alice_cid, spans[1].id),
                )
                proj.db.execute(
                    "UPDATE spans SET segment_type='dialogue', speaker_id='SYS_EXTRA_MALE', character=NULL WHERE id=?",
                    (spans[2].id,),
                )
                proj.save_generated(
                    ch.id,
                    "vi",
                    {
                        spans[0].id: f"Mở đầu {ch.id}.",
                        spans[1].id: f"Alice nói {ch.id}.",
                        spans[2].id: f"Lính gác hô {ch.id}.",
                    },
                )
            else:
                spans_in = [
                    AnalysisSpan(0, q1, "narrator", "SYS_NARRATOR"),
                    AnalysisSpan(q1, len(text), "character", "Alice"),
                ]
                proj.apply_analysis(ch.id, 0, len(text), spans_in, [], {})
                spans = proj.spans(ch.id)
                proj.db.execute(
                    "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?",
                    (spans[0].id,),
                )
                proj.db.execute(
                    "UPDATE spans SET segment_type='dialogue', speaker_id=?, character=? WHERE id=?",
                    (alice_pub, alice_cid, spans[1].id),
                )
                proj.save_generated(
                    ch.id,
                    "vi",
                    {
                        spans[0].id: f"Mở đầu {ch.id}.",
                        spans[1].id: f"Alice nói {ch.id}.",
                    },
                )
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'analyze','','done')", (ch.id,))
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'translate','vi','done')", (ch.id,))
    return proj, alice_role


class _FakeSession:
    def __init__(self, config: TtsConfig, voices: list[Voice]) -> None:
        self.config = config
        self._voices = voices
        self.calls: list[tuple[str, str]] = []

    def __enter__(self) -> _FakeSession:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def voices(self, _lang: str | None = None) -> list[Voice]:
        return list(self._voices)

    def synthesize(self, text: str, voice_id: str, _language: str, output: Path, **_kw: object) -> None:
        self.calls.append((voice_id, text))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(f"WAV:{voice_id}:{text}".encode("utf-8"))

    def synthesize_batch(self, clips: list[tuple[str, str, str, Path]], **_kw: object) -> None:
        for text, voice_id, lang, out in clips:
            self.synthesize(text, voice_id, lang, out)


def _install_fake_audio_codecs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace FFmpeg encode_chapter and merge_chapters with deterministic byte-producing codecs."""

    def _fake_encode(
        clips: list[Path],
        output: Path,
        *,
        pauses_ms: list[int] | None = None,
        clip_span_ids: list[int] | None = None,
        before_replace: Any = None,
        pause: Any = None,
    ) -> EncodedAudio:
        del pauses_ms, pause
        output.parent.mkdir(parents=True, exist_ok=True)
        if callable(before_replace):
            before_replace()
        payload = b"ID3-CH|" + b"|".join(p.read_bytes() for p in clips)
        output.write_bytes(payload)
        sha, st = hash_staged_file(output)
        cues = tuple(
            AudioCue(ordinal=i, span_id=sid, start_frame=i * 100, end_frame=(i + 1) * 100)
            for i, sid in enumerate(clip_span_ids or [1])
        )
        return EncodedAudio(
            sample_rate=24_000,
            frame_count=max(100, len(cues) * 100),
            peaks=b"\x10\x20",
            cues=cues,
            file_size=int(st.st_size),
            file_mtime_ns=int(st.st_mtime_ns),
            file_sha256=sha,
            file_ino=int(st.st_ino),
            file_dev=int(st.st_dev),
        )

    def _fake_merge(paths: list[Path], output: Path, **_kw: object) -> MergedAudio:
        output.parent.mkdir(parents=True, exist_ok=True)
        payload = b"ID3-MERGED|" + b"||".join(p.read_bytes() for p in paths)
        output.write_bytes(payload)
        sha, st = hash_staged_file(output)
        return MergedAudio(
            file_size=int(st.st_size),
            file_mtime_ns=int(st.st_mtime_ns),
            sha256=sha,
            file_ino=int(st.st_ino),
            file_dev=int(st.st_dev),
        )

    monkeypatch.setattr(backend, "encode_chapter", _fake_encode)
    monkeypatch.setattr(backend, "merge_chapters", _fake_merge)
    monkeypatch.setattr(workflow, "merge_chapters", _fake_merge)


def _make_dummy_tts_config(tmp_path: Path, engine: str = "vieneu") -> TtsConfig:
    model_dir = tmp_path / f"{engine}-model"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "config.json").write_text(f'{{"engine":"{engine}"}}', encoding="utf-8")
    hf_cache: Path | None = None
    voice_dir: Path | None = None
    if engine == "vieneu":
        hf_cache = tmp_path / "hf-cache"
        hf_cache.mkdir(parents=True, exist_ok=True)
    if engine == "omnivoice":
        voice_dir = tmp_path / "omni-voices"
        voice_dir.mkdir(parents=True, exist_ok=True)
    return TtsConfig(
        engine=engine,
        python=Path(sys.executable),
        model=model_dir,
        device="cpu",
        hf_cache=hf_cache,
        voice_dir=voice_dir,
    )


def test_normal_workflow_ignores_legacy_purpose_and_usage_mode_settings_without_migration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Existing projects with legacy/corrupt purpose or usage_mode settings run normally without migration."""
    _install_fake_audio_codecs(monkeypatch)
    proj, alice_role = _seed_mixed_role_project(tmp_path / "legacy-modes-book", num_chapters=2, include_minor_role=True)
    try:
        # Simulate pre-existing legacy and corrupt purpose/mode/provenance metadata in SQLite settings.
        proj.set_setting("usage_mode", "commercial")
        proj.set_setting("edition_purpose", "for_sale")
        proj.set_setting("edition_purpose:vi", "commercial")
        proj.set_setting("edition_purpose:en", "corrupt_unknown_purpose")
        proj.set_setting("edition:vi:purpose", "???")
        proj.set_setting("chapter_audio_provenance:vi:1", "{corrupt-legacy-json")

        # Analyze & translate stay unaffected.
        workflow.analyze_book(proj, None, lambda _: None, lambda: False, version="vi")
        workflow.translate_book(proj, None, lambda _: None, lambda: False, version="vi")

        # OmniVoice voice assignment works normally without any commercial block.
        omni_cfg = _make_dummy_tts_config(tmp_path, engine="omnivoice")
        omni_voices = [
            Voice("custom_omni_1", "Custom Omni 1", "vi"),
            Voice("custom_omni_2", "Custom Omni 2", "vi"),
            Voice("custom_omni_3", "Custom Omni 3", "vi"),
        ]
        def _omni_catalog(*_a: object, **_kw: object) -> list[Voice]:
            return list(omni_voices)

        monkeypatch.setattr(workflow, "fast_voice_catalog", _omni_catalog)
        returned_omni = workflow.assign_book_voices(
            proj,
            omni_cfg,
            lambda _: None,
            lambda: False,
            voice_strategy="local",
            version="vi",
        )
        assert {v.id for v in returned_omni} == {"custom_omni_1", "custom_omni_2", "custom_omni_3"}

        # VieNeu with custom voice "Cường" is accepted normally for assignment, synthesis, and merge.
        vieneu_cfg = _make_dummy_tts_config(tmp_path, engine="vieneu")
        vieneu_identity = model_identity(vieneu_cfg)
        catalog_voices = [
            Voice("Hải Đăng", "Hải Đăng", "vi"),
            Voice("Trúc Ly", "Trúc Ly", "vi"),
            Voice("Cường", "Cường (custom)", "vi"),
        ]
        def _vieneu_catalog(*_a: object, **_kw: object) -> list[Voice]:
            return list(catalog_voices)

        monkeypatch.setattr(workflow, "fast_voice_catalog", _vieneu_catalog)
        returned_vieneu = workflow.assign_book_voices(
            proj,
            vieneu_cfg,
            lambda _: None,
            lambda: False,
            voice_strategy="local",
            version="vi",
        )
        assert "Cường" in {v.id for v in returned_vieneu}

        proj.set_voice("vi", "narrator", vieneu_identity, "Hải Đăng", True)
        proj.set_voice("vi", alice_role, vieneu_identity, "Trúc Ly", True)
        proj.set_voice("vi", "extra_male", vieneu_identity, "Cường", True)

        session = _FakeSession(vieneu_cfg, catalog_voices)
        runner = Runner(proj)
        voice_ids = {v.id for v in catalog_voices}
        for ch in proj.chapters():
            assert runner.audio_chapter(ch, "vi", cast(Any, session), vieneu_identity, "vi", voice_ids, lambda: False)
            assert proj.audio_current_path(ch.id, "vi", allow_export=False) == proj.audio_path(ch.id, "vi")

        merged = workflow.merge_export(proj, lambda _: None, lambda: False, version="vi", export_txt=False)
        assert merged.is_file()
        assert proj.scope_audio_export_path("vi", "all", current=True) == merged

        # Ordinary chapter receipts are written without commercial_attestation; no new commercial settings written.
        raw_ch1_receipt = proj.setting("chapter_audio_receipt:vi:1")
        parsed_ch1 = json.loads(raw_ch1_receipt)
        assert "sha256" in parsed_ch1 and "fingerprint" in parsed_ch1 and "file" in parsed_ch1
        assert "commercial_attestation" not in parsed_ch1
        assert proj.setting("chapter_audio_provenance:vi:2", "") == ""
        assert proj.setting("audio_export_commercial:vi:all", "") == ""

        # Prior legacy settings sit untouched (non-destructive).
        assert proj.setting("usage_mode", "") == "commercial"
        assert proj.setting("edition_purpose:vi", "") == "commercial"
        assert proj.setting("edition_purpose:en", "") == "corrupt_unknown_purpose"
        assert proj.setting("chapter_audio_provenance:vi:1", "") == "{corrupt-legacy-json"
    finally:
        proj.close()


def test_chapter_and_merged_audio_integrity_tamper_stale_and_previous_lifecycle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify ordinary byte/digest binding, stale invalidation, `.previous/` archival, and retirement."""
    _install_fake_audio_codecs(monkeypatch)
    cfg = _make_dummy_tts_config(tmp_path, engine="vieneu")
    identity = model_identity(cfg)
    catalog_voices = [Voice("Hải Đăng", "Hải Đăng", "vi"), Voice("Trúc Ly", "Trúc Ly", "vi")]
    voice_ids = {v.id for v in catalog_voices}

    proj, alice_role = _seed_mixed_role_project(tmp_path / "integrity-book", num_chapters=2, include_minor_role=False)
    try:
        proj.set_voice("vi", "narrator", identity, "Hải Đăng", True)
        proj.set_voice("vi", alice_role, identity, "Trúc Ly", True)
        session = _FakeSession(cfg, catalog_voices)
        runner = Runner(proj)
        ch1, ch2 = proj.chapters()

        for ch in (ch1, ch2):
            assert runner.audio_chapter(ch, "vi", cast(Any, session), identity, "vi", voice_ids, lambda: False)
        merged_v1 = workflow.merge_export(proj, lambda _: None, lambda: False, version="vi", export_txt=False)
        v1_bytes = merged_v1.read_bytes()
        v1_sha = _sha256_bytes(v1_bytes)
        assert proj.merged_export_digest("vi", "all") == v1_sha
        assert proj.scope_audio_export_path("vi", "all", current=True) == merged_v1

        # Tamper bytes of chapter 1 MP3 -> chapter and merged checks fail closed; restore bytes+mtime restores validity.
        ch1_path = proj.audio_path(1, "vi")
        orig_ch1 = ch1_path.read_bytes()
        orig_ch1_st = ch1_path.stat()
        ch1_path.write_bytes(b"ID3-TAMPERED-CH1")
        clear_digest_cache()
        assert proj.audio_current_path(1, "vi", allow_export=False) is None
        assert proj.scope_audio_export_path("vi", "all", current=True) is None
        ch1_path.write_bytes(orig_ch1)
        os.utime(ch1_path, ns=(orig_ch1_st.st_atime_ns, orig_ch1_st.st_mtime_ns))
        clear_digest_cache()
        assert proj.audio_current_path(1, "vi", allow_export=False) == ch1_path
        assert proj.scope_audio_export_path("vi", "all", current=True) == merged_v1

        # Tamper bytes of merged MP3 -> merged export check fails closed; restore bytes+mtime restores validity.
        orig_merged_st = merged_v1.stat()
        merged_v1.write_bytes(b"ID3-TAMPERED-MERGED")
        clear_digest_cache()
        assert proj.scope_audio_export_path("vi", "all", current=True) is None
        merged_v1.write_bytes(v1_bytes)
        os.utime(merged_v1, ns=(orig_merged_st.st_atime_ns, orig_merged_st.st_mtime_ns))
        clear_digest_cache()
        assert proj.scope_audio_export_path("vi", "all", current=True) == merged_v1

        # Editing Ch1 translation invalidates Ch1 audio, archives merged_v1 into `.previous/`, marks live stale.
        proj.set_translation(proj.spans(1)[0].id, "vi", "Mở đầu 1 bản mới.")
        proj.invalidate_audio_exports(1, "vi", reason="edited")
        assert proj.audio_current_path(1, "vi", allow_export=False) is None
        assert proj.scope_audio_export_path("vi", "all", current=True) is None

        resolved_prev = edition_exports.resolve_previous_export(proj, "vi", None)
        assert resolved_prev is not None
        assert resolved_prev.sha256 == v1_sha
        assert resolved_prev.file_size == len(v1_bytes)
        assert resolved_prev.path.read_bytes() == v1_bytes
        for removed_key in ("purpose", "chapter_provenance", "commercial_manifest"):
            assert removed_key not in resolved_prev.receipt.raw_receipt

        # Re-synthesizing Ch1 and re-merging publishes v2 and retires `.previous/` archive.
        session.calls.clear()
        assert runner.audio_chapter(ch1, "vi", cast(Any, session), identity, "vi", voice_ids, lambda: False)
        assert session.calls
        assert runner.audio_chapter(ch2, "vi", cast(Any, session), identity, "vi", voice_ids, lambda: False)
        merged_v2 = workflow.merge_export(proj, lambda _: None, lambda: False, version="vi", export_txt=False)
        assert _sha256_bytes(merged_v2.read_bytes()) != v1_sha
        assert proj.scope_audio_export_path("vi", "all", current=True) == merged_v2
        assert proj.setting(edition_exports.previous_setting_key("vi", "all"), "") == ""
        prev_dir = edition_exports.safe_previous_dir(proj, "vi")
        assert not list(prev_dir.glob("*.mp3"))
    finally:
        proj.close()


def test_legacy_commercial_receipts_in_archive_and_previous_flow_with_safe_hash_size_validation(
    tmp_path: Path,
) -> None:
    """Independently valid old commercial receipts continue to work while hash/size/ownership checks stay strict."""
    # Verify commercial modules and rights gates are removed from the public API.
    assert importlib.util.find_spec("story_audiobook.projects.commercial_provenance") is None
    assert importlib.util.find_spec("story_audiobook.speech.commercial_voices") is None
    for removed in ("check_commercial_download_allowed", "CommercialDownloadDecision", "read_edition_purpose"):
        assert not hasattr(edition_exports, removed)

    cfg = _make_dummy_tts_config(tmp_path, engine="vieneu")
    identity = model_identity(cfg)
    voice_ids = {"Hải Đăng", "Trúc Ly"}
    proj, alice_role = _seed_mixed_role_project(tmp_path / "legacy-receipts", num_chapters=1, include_minor_role=False)
    try:
        proj.set_voice("vi", "narrator", identity, "Hải Đăng", True)
        proj.set_voice("vi", alice_role, identity, "Trúc Ly", True)
        ch1 = proj.chapters()[0]
        recipe = build_chapter_audio_recipe(proj, ch1, "vi", identity, "vi", voice_ids)
        assert recipe is not None

        # 1) Legacy chapter receipt containing embedded commercial_attestation remains valid.
        ch1_path = proj.audio_path(1, "vi")
        ch1_path.parent.mkdir(parents=True, exist_ok=True)
        ch1_bytes = b"ID3-LEGACY-CH1-COMMERCIAL-BYTES"
        ch1_path.write_bytes(ch1_bytes)
        ch1_sha, ch1_st = hash_staged_file(ch1_path)
        with proj.script_transaction():
            proj.db.execute(
                "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (1,'vi',?,1)",
                (recipe.fingerprint,),
            )
        legacy_ch_receipt = {
            "fingerprint": recipe.fingerprint,
            "file": [int(ch1_st.st_size), int(ch1_st.st_mtime_ns)],
            "sha256": ch1_sha,
            "commercial_attestation": {
                "schema_version": 1,
                "eligible": True,
                "engine": "vieneu",
            },
        }
        proj.set_setting("chapter_audio_receipt:vi:1", json.dumps(legacy_ch_receipt))
        parsed_ch = parse_chapter_receipt(proj.setting("chapter_audio_receipt:vi:1"))
        assert parsed_ch is not None and parsed_ch.sha256 == ch1_sha
        assert proj.audio_current_path(1, "vi", allow_export=False) == ch1_path
        assert proj.chapter_audio_digest(1, "vi") == ch1_sha

        # 2) Pre-existing independently valid `.previous/` archive with legacy commercial fields resolves cleanly.
        prev_dir = edition_exports.safe_previous_dir(proj, "vi")
        prev_dir.mkdir(parents=True, exist_ok=True)
        prev_bytes = b"ID3-OLD-COMMERCIAL-PREVIOUS-ARCHIVE"
        prev_sha = _sha256_bytes(prev_bytes)
        archive_name = f"toan-bo-{prev_sha[:16]}.mp3"
        archive_path = prev_dir / archive_name
        archive_path.write_bytes(prev_bytes)
        prev_st = archive_path.stat()
        old_commercial_prev_receipt = {
            "version": "vi",
            "scope": "all",
            "filename": "toan-bo.mp3",
            "archive_name": archive_name,
            "chapters": [[1, recipe.fingerprint]],
            "file": [int(prev_st.st_size), int(prev_st.st_mtime_ns)],
            "sha256": prev_sha,
            "archived_at": "2026-01-01T00:00:00+00:00",
            "reason": "edited",
            "purpose": "corrupt_old_commercial_value",
            "chapter_provenance": [{"chapter_id": 1, "fingerprint": recipe.fingerprint}],
            "commercial_manifest": {"file_sha256": prev_sha, "eligible": False},
        }
        prev_key = edition_exports.previous_setting_key("vi", "all")
        proj.set_setting(prev_key, json.dumps(old_commercial_prev_receipt))

        resolved = edition_exports.resolve_previous_export(proj, "vi", None)
        assert resolved is not None
        assert resolved.path == archive_path.resolve()
        assert resolved.sha256 == prev_sha
        assert resolved.file_size == len(prev_bytes)

        # 3) Safe hash / size / archive-name / chapter-ownership validation fails closed.
        archive_path.write_bytes(b"ID3-WRONG-BYTES-IN-PREVIOUS")
        clear_digest_cache()
        assert edition_exports.resolve_previous_export(proj, "vi", None) is None

        archive_path.write_bytes(b"")
        clear_digest_cache()
        assert edition_exports.resolve_previous_export(proj, "vi", None) is None

        archive_path.write_bytes(prev_bytes)
        # Update receipt with new mtime after rewrite and confirm resolution recovers.
        restored_st = archive_path.stat()
        old_commercial_prev_receipt["file"] = [int(restored_st.st_size), int(restored_st.st_mtime_ns)]
        proj.set_setting(prev_key, json.dumps(old_commercial_prev_receipt))
        clear_digest_cache()
        assert edition_exports.resolve_previous_export(proj, "vi", None) is not None

        # Mismatched archive_name prefix or malformed sha256 fails closed during parsing.
        bad_prefix = dict(old_commercial_prev_receipt, archive_name="toan-bo-0000000000000000.mp3")
        assert edition_exports.parse_previous_export_receipt(json.dumps(bad_prefix), version="vi", scope="all") is None
        bad_sha = dict(old_commercial_prev_receipt, sha256="not-a-sha256")
        assert edition_exports.parse_previous_export_receipt(json.dumps(bad_sha), version="vi", scope="all") is None

        # Excluded chapter fails ownership check in resolve_previous_export.
        with proj.script_transaction():
            proj.db.execute("UPDATE chapters SET included=0 WHERE id=1")
        assert edition_exports.resolve_previous_export(proj, "vi", None) is None
        with proj.script_transaction():
            proj.db.execute("UPDATE chapters SET included=1 WHERE id=1")

        # 4) Archiving a live export that carried old commercial keys strips them from the new archive receipt.
        merged_path = ch1_path.with_name("toan-bo.mp3")
        live_bytes = b"ID3-LIVE-MERGED-EXPORT-V2"
        merged_path.write_bytes(live_bytes)
        live_sha, live_st = hash_staged_file(merged_path)
        proj.set_setting(
            "audio_export:vi:all",
            json.dumps(
                {
                    "chapters": [[1, recipe.fingerprint]],
                    "file": [int(live_st.st_size), int(live_st.st_mtime_ns)],
                    "sha256": live_sha,
                    "purpose": "commercial",
                    "commercial_manifest": {"file_sha256": live_sha},
                }
            ),
        )
        archived = edition_exports.archive_current_export_as_previous(proj, "vi", "all", reason="before_merge")
        assert archived is not None
        assert archived.sha256 == live_sha
        for dropped in ("purpose", "chapter_provenance", "commercial_manifest"):
            assert dropped not in archived.raw_receipt

        # Idempotent re-archive returns the same verified snapshot.
        archived_again = edition_exports.archive_current_export_as_previous(proj, "vi", "all", reason="before_merge")
        assert archived_again is not None
        assert archived_again.sha256 == live_sha
        assert archived_again.archive_name == archived.archive_name
    finally:
        proj.close()


def test_legacy_v7_schema_safety_for_audio_editions_and_exports(tmp_path: Path) -> None:
    """Edition and archive helpers stay read-only safe on legacy v7 SQLite schemas with old mode settings."""
    proj_dir = tmp_path / "legacy-v7"
    proj = Project(proj_dir, create=True)
    try:
        proj.set_setting("usage_mode", "commercial")
        proj.set_setting("edition_purpose:vi", "corrupt_mode")
        with proj.db:
            proj.db.execute("DROP TABLE IF EXISTS chapter_audio_cues")
            proj.db.execute("DROP TABLE IF EXISTS chapter_audio_index")
            proj.db.execute("DROP TABLE voices")
            proj.db.execute(
                "CREATE TABLE voices (version TEXT NOT NULL, role TEXT NOT NULL, "
                "model TEXT NOT NULL, voice TEXT NOT NULL, locked INTEGER NOT NULL, PRIMARY KEY(version,role))"
            )
            proj.db.execute("INSERT INTO voices VALUES ('vi', 'narrator', 'omnivoice:abc123', 'v1', 1)")
            proj.db.execute("PRAGMA user_version = 7")

        assert editions.selected_edition_language(proj) == "vi"
        assert editions.preferred_engines_for_language("vi") == ("vieneu", "omnivoice")
        assert edition_exports.resolve_previous_export(proj, "vi", None) is None
        assert proj.chapter_audio_digest(1, "vi") is None
        assert proj.audio_current_path(1, "vi") is None
    finally:
        proj.close()
