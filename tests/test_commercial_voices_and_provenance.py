"""Focused tests for fail-closed commercial voice eligibility, provenance, and tamper resistance."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
import unicodedata
from typing import Any, cast

import pytest

from story_audiobook.pipeline import backend, workflow
from story_audiobook.pipeline.backend import Runner, build_chapter_audio_recipe
from story_audiobook.projects import commercial_provenance as cp
from story_audiobook.projects import edition_exports
from story_audiobook.projects.audio_integrity import hash_staged_file
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import register_character
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech import commercial_voices as cv
from story_audiobook.speech import tts_manifests
from story_audiobook.speech.audio import AudioCue, EncodedAudio, MergedAudio
from story_audiobook.speech.local_tts import TtsConfig, Voice, model_identity


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _build_synthetic_vieneu_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    device: str = "cpu",
    repo_override_json: dict[str, Any] | None = None,
) -> tuple[TtsConfig, Path, Path, Path]:
    """Create a tiny synthetic pinned VieNeu v3 Turbo + MOSS + site-packages tree and patch manifest pins."""
    env_root = tmp_path / f"vieneu-env-{device}"
    scripts_dir = env_root / "Scripts"
    site_dir = env_root / "Lib" / "site-packages"
    assets_dir = site_dir / "vieneu" / "assets"
    scripts_dir.mkdir(parents=True)
    assets_dir.mkdir(parents=True)

    py_exe = scripts_dir / "python.exe"
    py_exe.write_bytes(b"fake-python")

    builtin_presets_obj = {
        "meta": {"count": len(cv.VIENEU_V3_TURBO_SHIPPED_PRESET_IDS)},
        "default_voice": "Hải Đăng",
        "presets": {
            name: {"description": "Shipped preset", "speaker_emb": [0.1, 0.2], "codes": [[1, 2]]}
            for name in sorted(cv.VIENEU_V3_TURBO_SHIPPED_PRESET_IDS)
        },
    }
    builtin_bytes = json.dumps(builtin_presets_obj, ensure_ascii=False, sort_keys=True).encode("utf-8")
    builtin_path = assets_dir / "voices_v3_turbo.json"
    builtin_path.write_bytes(builtin_bytes)

    model_dir = tmp_path / f"vieneu-model-{device}"
    model_dir.mkdir(parents=True)
    model_files_spec: list[tts_manifests.DownloadArtifact] = []
    rel_paths = (
        ("config.json", "onnx_update/config.json", "onnx_update/vieneu_backbone_shared.data")
        if device == "cpu"
        else ("config.json", "update/config.json", "update/model.safetensors")
    )
    for rel in rel_paths:
        target = model_dir / Path(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = f"pinned-vieneu-{device}-{rel}".encode("utf-8")
        target.write_bytes(payload)
        model_files_spec.append(
            tts_manifests.DownloadArtifact(
                rel_path=rel,
                url=f"https://huggingface.co/{tts_manifests.VIENEU_REPO_ID}/resolve/{tts_manifests.VIENEU_REVISION}/{rel}",
                size_bytes=len(payload),
                sha256=_sha256_bytes(payload),
            )
        )

    if repo_override_json is not None:
        (model_dir / "voices_v3_turbo.json").write_text(
            json.dumps(repo_override_json, ensure_ascii=False),
            encoding="utf-8",
        )

    hf_cache = tmp_path / "hf"
    moss_repo_id = (
        tts_manifests.MOSS_ONNX_REPO_ID if device == "cpu" else tts_manifests.MOSS_PYTORCH_REPO_ID
    )
    moss_rev = (
        tts_manifests.MOSS_ONNX_REVISION if device == "cpu" else tts_manifests.MOSS_PYTORCH_REVISION
    )
    moss_cache_name = f"models--{moss_repo_id.replace('/', '--')}"
    moss_repo_root = hf_cache / moss_cache_name
    moss_snap = moss_repo_root / "snapshots" / moss_rev
    cv._fs_path(moss_snap).mkdir(parents=True, exist_ok=True)  # pyright: ignore[reportPrivateUsage]
    cv._fs_path(moss_repo_root / "refs").mkdir(parents=True, exist_ok=True)  # pyright: ignore[reportPrivateUsage]
    cv._fs_path(moss_repo_root / "refs" / "main").write_text(moss_rev, encoding="utf-8")  # pyright: ignore[reportPrivateUsage]

    moss_rel = "moss.onnx" if device == "cpu" else "moss.safetensors"
    moss_bytes = f"pinned-moss-{device}-{moss_rel}".encode("utf-8")
    cv._fs_path(moss_snap / moss_rel).write_bytes(moss_bytes)  # pyright: ignore[reportPrivateUsage]
    moss_files_spec = (
        tts_manifests.DownloadArtifact(
            rel_path=moss_rel,
            url=f"https://huggingface.co/{moss_repo_id}/resolve/{moss_rev}/{moss_rel}",
            size_bytes=len(moss_bytes),
            sha256=_sha256_bytes(moss_bytes),
        ),
    )

    pinned_model_repo = tts_manifests.HfRepoManifest(
        repo_id=tts_manifests.VIENEU_REPO_ID,
        revision=tts_manifests.VIENEU_REVISION,
        files=tuple(model_files_spec),
    )
    pinned_moss_repo = tts_manifests.HfRepoManifest(
        repo_id=moss_repo_id,
        revision=moss_rev,
        files=moss_files_spec,
    )

    orig_spec = tts_manifests.ENGINE_SPECS["vieneu"]
    patched_plans = dict(orig_spec.plans)
    patched_plans[device] = replace(
        orig_spec.plans[device],
        hf_repos=(pinned_model_repo, pinned_moss_repo),
    )
    patched_engine_specs = dict(tts_manifests.ENGINE_SPECS)
    patched_engine_specs["vieneu"] = replace(orig_spec, plans=patched_plans)

    monkeypatch.setattr(tts_manifests, "ENGINE_SPECS", patched_engine_specs)
    monkeypatch.setattr(cv, "VIENEU_V3_TURBO_PRESETS_SHA256", _sha256_bytes(builtin_bytes))
    monkeypatch.setattr(cv, "VIENEU_V3_TURBO_PRESETS_SIZE", len(builtin_bytes))
    cv.clear_asset_digest_cache()

    cfg = TtsConfig(
        engine="vieneu",
        python=py_exe,
        model=model_dir,
        device=device,
        hf_cache=hf_cache,
    )
    return cfg, model_dir, hf_cache, builtin_path


def _seed_mixed_role_project(
    proj_dir: Path,
    *,
    num_chapters: int = 1,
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


# ---------------------------------------------------------------------------
# 1. Policy, Asset Verification, Tampering, and 'espeak' Extensibility
# ---------------------------------------------------------------------------


def test_engine_commercial_policies_kokoro_omnivoice_unknown_and_espeak_extensibility(
    tmp_path: Path,
) -> None:
    model_dir = tmp_path / "dummy-model"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("{}", encoding="utf-8")
    voice_dir = tmp_path / "omni-voices"
    voice_dir.mkdir()

    # OmniVoice CC-BY-NC -> blocked
    omni_cfg = TtsConfig("omnivoice", Path(sys.executable), model_dir, "cpu", voice_dir=voice_dir)
    omni_res = cv.assess_commercial_engine(config=omni_cfg)
    assert omni_res.eligible is False
    assert omni_res.status == "blocked_non_commercial"
    assert omni_res.license_basis == cv.OMNIVOICE_LICENSE_BASIS
    assert cv.eligible_commercial_voice_ids("omnivoice", config=omni_cfg) == frozenset()

    # Kokoro v1.0 permissive weights, individual/output rights unverified -> blocked
    kokoro_cfg = TtsConfig("kokoro", Path(sys.executable), model_dir, "cpu")
    kokoro_res = cv.assess_commercial_engine(config=kokoro_cfg)
    assert kokoro_res.eligible is False
    assert kokoro_res.status == "unverified_voice_rights"
    assert kokoro_res.license_basis == cv.KOKORO_LICENSE_BASIS
    assert kokoro_res.evidence.get("weights_permissive") is True
    assert kokoro_res.evidence.get("individual_voice_rights_verified") is False
    assert cv.eligible_commercial_voice_ids("kokoro", config=kokoro_cfg) == frozenset()

    # Unknown engine & unvetted 'espeak' -> fail closed
    assert cv.assess_commercial_engine("espeak").status == "unknown_engine"
    assert cv.eligible_commercial_voice_ids("espeak") == frozenset()
    assert cv.eligible_commercial_voice_ids("some-unknown-tts") == frozenset()

    # Built-in policies cannot be overridden
    def _dummy_live(**_kw: object) -> cv.CommercialEngineAssessment:
        return omni_res

    def _dummy_att(**_kw: object) -> tuple[bool, str, str, dict[str, str]]:
        return (True, "eligible", "ok", {})

    with pytest.raises(ValueError):
        cv.register_commercial_engine(
            "omnivoice",
            live_verifier=_dummy_live,
            attestation_verifier=_dummy_att,
        )

    # Extensibility: independently vetted 'espeak' formant verifier plugs in cleanly
    espeak_digest = _sha256_bytes(b"espeak-ng-formant-gpl3-vetted-v1")
    espeak_voices = frozenset({"en-us", "vi"})

    def _espeak_live(
        *,
        engine: str,
        config: Any | None,
        python: Path | None,
        model: Path | None,
        device: str,
        hf_cache: Path | None,
        voice_dir: Path | None,
        catalog: Any,
    ) -> cv.CommercialEngineAssessment:
        del config, python, hf_cache, voice_dir
        if model is None or not (model / "espeak-ng-data").is_dir():
            return cv.CommercialEngineAssessment(
                engine=engine,
                device=device,
                status="unverified_assets",
                eligible=False,
                eligible_voice_ids=frozenset(),
                reason="Missing espeak-ng-data.",
            )
        ids = espeak_voices
        if catalog is not None:
            ids = frozenset(ids & {v.id for v in catalog if not v.base_voice_id})
        return cv.CommercialEngineAssessment(
            engine=engine,
            device=device,
            status="eligible",
            eligible=bool(ids),
            eligible_voice_ids=ids,
            model_identity=f"espeak:{espeak_digest[:24]}",
            asset_digest=espeak_digest,
            license_basis="espeak_ng_formant_vetted",
            reason="Vetted espeak formant.",
        )

    def _espeak_att(
        *,
        engine: str,
        device: str,
        model_identity: str,
        asset_digest: str,
        license_basis: str,
        used_voice_ids: Any,
        overridden_voice_ids: Any,
        evidence: Any,
    ) -> tuple[bool, str, str, dict[str, str]]:
        del engine, device, overridden_voice_ids, evidence
        if asset_digest != espeak_digest or license_basis != "espeak_ng_formant_vetted":
            return False, "unverified_assets", "Bad espeak digest", {}
        if not model_identity.startswith("espeak:"):
            return False, "unverified_assets", "Bad espeak identity", {}
        bad = {v: "custom_unverified" for v in used_voice_ids if v not in espeak_voices}
        if bad:
            return False, "commercial_voice_ineligible", "Unknown espeak voice", bad
        return True, "eligible", "OK", {}

    espeak_dir = tmp_path / "espeak-model"
    (espeak_dir / "espeak-ng-data").mkdir(parents=True)
    cv.register_commercial_engine("espeak", live_verifier=_espeak_live, attestation_verifier=_espeak_att)
    try:
        assert "espeak" in cv.registered_commercial_engines()
        assert cv.eligible_commercial_voice_ids("espeak", model=espeak_dir) == espeak_voices
        assert cv.eligible_commercial_voice_ids("espeak", model=tmp_path) == frozenset()
        ok_att, status_att, _, _ = cv.verify_attestation_policy(
            engine="espeak",
            device="cpu",
            model_identity=f"espeak:{espeak_digest[:24]}",
            asset_digest=espeak_digest,
            license_basis="espeak_ng_formant_vetted",
            used_voice_ids=["vi"],
        )
        assert ok_att is True and status_att == "eligible"
    finally:
        cv.unregister_commercial_engine("espeak")
    assert cv.eligible_commercial_voice_ids("espeak", model=espeak_dir) == frozenset()


def test_vieneu_exact_asset_verification_and_tampering_defenses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg, model_dir, hf_cache, builtin_presets = _build_synthetic_vieneu_env(tmp_path, monkeypatch, device="cpu")

    # 1) Clean pinned VieNeu CPU -> all 25 shipped presets eligible
    assessment = cv.assess_commercial_engine(config=cfg)
    assert assessment.eligible is True
    assert assessment.status == "eligible"
    assert assessment.eligible_voice_ids == cv.VIENEU_V3_TURBO_SHIPPED_PRESET_IDS
    assert assessment.asset_digest == cv.pinned_vieneu_asset_digest("cpu")
    assert cv.eligible_commercial_voice_ids("vieneu", config=cfg) == cv.VIENEU_V3_TURBO_SHIPPED_PRESET_IDS

    # 2) Tamper 1 byte in model weight -> fail closed (0 eligible)
    weight_file = model_dir / "onnx_update" / "vieneu_backbone_shared.data"
    orig_weight = weight_file.read_bytes()
    weight_file.write_bytes(orig_weight[:-1] + b"X")
    cv.clear_asset_digest_cache()
    tampered_w = cv.assess_commercial_engine(config=cfg)
    assert tampered_w.eligible is False
    assert tampered_w.status == "unverified_assets"
    assert tampered_w.eligible_voice_ids == frozenset()
    weight_file.write_bytes(orig_weight)
    cv.clear_asset_digest_cache()
    assert cv.assess_commercial_engine(config=cfg).eligible is True

    # 3) Tamper MOSS tokenizer or refs/main -> fail closed
    refs_main = hf_cache / f"models--{tts_manifests.MOSS_ONNX_REPO_ID.replace('/', '--')}" / "refs" / "main"
    orig_rev = refs_main.read_text(encoding="utf-8")
    refs_main.write_text("0" * 40, encoding="utf-8")
    assert cv.assess_commercial_engine(config=cfg).eligible is False
    refs_main.write_text(orig_rev, encoding="utf-8")
    assert cv.assess_commercial_engine(config=cfg).eligible is True

    # 4) Tamper built-in site-packages voices_v3_turbo.json -> fail closed
    orig_builtin = builtin_presets.read_bytes()
    builtin_presets.write_bytes(orig_builtin + b" ")
    cv.clear_asset_digest_cache()
    assert cv.assess_commercial_engine(config=cfg).eligible is False
    builtin_presets.write_bytes(orig_builtin)
    cv.clear_asset_digest_cache()
    assert cv.assess_commercial_engine(config=cfg).eligible is True

    # 5) Repo-local voices_v3_turbo.json adding custom voice "Cường" AND overriding shipped "Hải Đăng" (even NFD!)
    nfd_hai_dang = unicodedata.normalize("NFD", "Hải Đăng")
    (model_dir / "voices_v3_turbo.json").write_text(
        json.dumps(
            {
                "presets": {
                    "Cường": {"description": "Custom", "speaker_emb": [1.0], "codes": [[1]]},
                    nfd_hai_dang: {"description": "Spoofed!", "speaker_emb": [9.0], "codes": [[9]]},
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    mixed = cv.assess_commercial_engine(config=cfg)
    assert mixed.eligible is True
    assert "Cường" not in mixed.eligible_voice_ids
    assert "Hải Đăng" not in mixed.eligible_voice_ids
    assert "Hải Đăng" in mixed.overridden_voice_ids
    assert "Cường" in mixed.custom_voice_ids
    assert "Trúc Ly" in mixed.eligible_voice_ids
    assert cv.assess_commercial_voice("Cường", assessment=mixed).status == "custom_unverified"
    assert cv.assess_commercial_voice("Hải Đăng", assessment=mixed).status == "overridden_preset"
    assert cv.assess_commercial_voice("Trúc Ly", assessment=mixed).eligible is True

    # 6) Corrupt repo-local voices_v3_turbo.json -> fail closed for ALL presets
    (model_dir / "voices_v3_turbo.json").write_text("{not valid json", encoding="utf-8")
    corrupt = cv.assess_commercial_engine(config=cfg)
    assert corrupt.eligible is False
    assert corrupt.eligible_voice_ids == frozenset()


# ---------------------------------------------------------------------------
# 2. Drafting/Translation Allowed & Assignment Filtering in Commercial Mode
# ---------------------------------------------------------------------------


def test_drafting_translation_allowed_without_eligible_voice_and_assign_filters_custom_voices(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Project with 0 voice assignments & 0 audio can switch to commercial even with no eligible voice
    proj, _alice_role = _seed_mixed_role_project(tmp_path / "draft-book", num_chapters=1, include_minor_role=True)
    try:
        res = cp.set_project_usage_mode(proj, "commercial", version="vi", tts=None)
        assert res.eligible is True
        assert cp.is_commercial_project(proj, version="vi") is True

        # translate_book & analyze_book (already done) still succeed without needing any TTS voice
        workflow.analyze_book(proj, None, lambda _: None, lambda: False, version="vi")
        workflow.translate_book(proj, None, lambda _: None, lambda: False, version="vi")

        # assign_book_voices with OmniVoice in commercial mode MUST fail closed
        omni_model = tmp_path / "omni-model"
        omni_model.mkdir()
        (omni_model / "config.json").write_text("{}", encoding="utf-8")
        omni_voices = tmp_path / "omni-v"
        omni_voices.mkdir()
        omni_cfg = TtsConfig("omnivoice", Path(sys.executable), omni_model, "cpu", voice_dir=omni_voices)
        def _omni_catalog(*_a: object, **_kw: object) -> list[Voice]:
            return [Voice("custom_v1", "Custom 1", "vi")]

        monkeypatch.setattr(workflow, "fast_voice_catalog", _omni_catalog)
        with pytest.raises(cv.CommercialVoiceError) as exc_omni:
            workflow.assign_book_voices(
                proj,
                omni_cfg,
                lambda _: None,
                lambda: False,
                voice_strategy="local",
                version="vi",
            )
        assert exc_omni.value.code == "blocked_non_commercial"

        # assign_book_voices with VieNeu + custom "Cường" + overridden "Hải Đăng" MUST exclude both
        cfg, _, _, _ = _build_synthetic_vieneu_env(
            tmp_path,
            monkeypatch,
            device="cpu",
            repo_override_json={
                "presets": {
                    "Cường": {"description": "Custom", "speaker_emb": [1.0], "codes": [[1]]},
                    "Hải Đăng": {"description": "Overridden", "speaker_emb": [2.0], "codes": [[2]]},
                }
            },
        )
        full_catalog = [
            Voice("Cường", "Cường (custom)", "vi"),
            Voice("Hải Đăng", "Hải Đăng (overridden)", "vi"),
            Voice("Trúc Ly", "Trúc Ly", "vi"),
            Voice("Thiện Minh", "Thiện Minh", "vi"),
            Voice("Mai Anh", "Mai Anh", "vi"),
        ]
        def _vieneu_catalog(*_a: object, **_kw: object) -> list[Voice]:
            return list(full_catalog)

        monkeypatch.setattr(workflow, "fast_voice_catalog", _vieneu_catalog)
        returned = workflow.assign_book_voices(
            proj,
            cfg,
            lambda _: None,
            lambda: False,
            voice_strategy="local",
            version="vi",
        )
        returned_ids = {v.id for v in returned}
        assert "Cường" not in returned_ids
        assert "Hải Đăng" not in returned_ids
        assert returned_ids == {"Trúc Ly", "Thiện Minh", "Mai Anh"}

        assigned = proj.voice_assignments("vi", "vieneu")
        assert assigned
        for _role, (_model, vid, _locked) in assigned.items():
            assert vid in {"Trúc Ly", "Thiện Minh", "Mai Anh"}

        # Locked role pinned to custom voice "Cường" MUST raise CommercialVoiceError
        proj.set_voice("vi", "extra_male", model_identity(cfg), "Cường", True)
        with pytest.raises(cv.CommercialVoiceError) as exc_locked:
            workflow.assign_book_voices(
                proj,
                cfg,
                lambda _: None,
                lambda: False,
                voice_strategy="local",
                version="vi",
            )
        assert exc_locked.value.code == "ineligible_locked_voices"
    finally:
        proj.close()


# ---------------------------------------------------------------------------
# 3. Selective Mixed-Role Provenance, Personal->Commercial Switch, & Downloads
# ---------------------------------------------------------------------------


def test_mixed_role_minor_speaker_provenance_and_personal_to_commercial_switch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_audio_codecs(monkeypatch)
    cfg, _, _, _ = _build_synthetic_vieneu_env(
        tmp_path,
        monkeypatch,
        device="cpu",
        repo_override_json={
            "presets": {
                "Cường": {"description": "Custom", "speaker_emb": [1.0], "codes": [[1]]},
            }
        },
    )
    identity = model_identity(cfg)
    catalog_voices = [
        Voice("Hải Đăng", "Hải Đăng", "vi"),
        Voice("Trúc Ly", "Trúc Ly", "vi"),
        Voice("Thiện Minh", "Thiện Minh", "vi"),
        Voice("Cường", "Cường (custom)", "vi"),
    ]
    voice_ids_set = {v.id for v in catalog_voices}

    proj, alice_role = _seed_mixed_role_project(tmp_path / "mixed-roles", num_chapters=2, include_minor_role=True)
    try:
        # Personal mode: Ch1 & Ch2 have eligible narrator + Alice, but MINOR role extra_male uses custom "Cường"
        proj.set_voice("vi", "narrator", identity, "Hải Đăng", True)
        proj.set_voice("vi", alice_role, identity, "Trúc Ly", True)
        proj.set_voice("vi", "extra_male", identity, "Cường", True)

        session = _FakeSession(cfg, catalog_voices)
        runner = Runner(proj)
        for ch in proj.chapters():
            assert runner.audio_chapter(ch, "vi", cast(Any, session), identity, "vi", voice_ids_set, lambda: False)

        # Verify actual speaker IDs (including minor role) were recorded in chapter provenance
        prov1 = cp.read_chapter_voice_provenance(proj, 1, "vi")
        assert prov1 is not None
        assert prov1["used_voice_ids"] == ["Cường", "Hải Đăng", "Trúc Ly"]
        assert prov1["role_voices"]["extra_male"] == ["Cường"]
        assert prov1["eligible"] is False

        # Chapter commercial check FAILS CLOSED because of minor role "Cường"
        ch1_check = cp.check_chapter_commercial_eligibility(proj, 1, "vi")
        assert ch1_check.eligible is False
        assert "Cường" in ch1_check.ineligible_voices
        assert "extra_male" in ch1_check.blocked_roles

        # Personal mode merge succeeds and records an ineligible merged manifest
        merged_personal = workflow.merge_export(proj, lambda _: None, lambda: False, version="vi", export_txt=False)
        assert merged_personal.is_file()
        merged_check = cp.check_merged_commercial_eligibility(proj, "vi", "all")
        assert merged_check.eligible is False
        assert "Cường" in merged_check.ineligible_voices

        # Personal -> Commercial switch FAILS CLOSED (catches minor role in assignments, chapters, and merge!)
        with pytest.raises(cv.CommercialVoiceError):
            cp.set_project_usage_mode(proj, "commercial", version="vi", tts=cfg)

        # Reassigning minor role to eligible "Thiện Minh" WITHOUT re-synthesizing STILL blocks switch!
        proj.set_voice("vi", "extra_male", identity, "Thiện Minh", True)
        switch_before_regen = cp.check_commercial_switch(proj, version="vi", tts=cfg)
        assert switch_before_regen.eligible is False
        assert 1 in switch_before_regen.blocked_chapters
        assert 2 in switch_before_regen.blocked_chapters
        assert "all" in switch_before_regen.blocked_exports

        # Re-synthesize BOTH chapters with all-eligible shipped presets (still in personal mode)
        for ch in proj.chapters():
            assert runner.audio_chapter(ch, "vi", cast(Any, session), identity, "vi", voice_ids_set, lambda: False)

        # Re-merge (archives old personal merge into .previous/ and publishes new verified merge!)
        merged_clean = workflow.merge_export(proj, lambda _: None, lambda: False, version="vi", export_txt=False)
        assert merged_clean.is_file()

        # NOW Personal -> Commercial switch SUCCEEDS cleanly!
        switch_ok = cp.set_project_usage_mode(proj, "commercial", version="vi", tts=cfg)
        assert switch_ok.eligible is True
        assert cp.is_commercial_project(proj, version="vi") is True

        # Verify chapter download check with open handle preserves cursor and passes!
        ch1_path = proj.audio_path(1, "vi")
        with ch1_path.open("rb") as fh:
            fh.seek(5)
            ch_res = cp.assert_chapter_commercial_eligible(proj, 1, "vi", file_handle=fh)
            assert ch_res.eligible is True
            assert fh.tell() == 5

        # Verify merged download check via edition_exports.check_commercial_download_allowed PASSES!
        merged_sha = _sha256_bytes(merged_clean.read_bytes())
        dl_ch = edition_exports.check_commercial_download_allowed(
            proj,
            language="vi",
            artifact_kind="chapter",
            chapter_id=1,
            file_sha256=_sha256_bytes(ch1_path.read_bytes()),
        )
        assert dl_ch.allowed is True
        dl_merged = edition_exports.check_commercial_download_allowed(
            proj,
            language="vi",
            artifact_kind="merged",
            scope="all",
            file_sha256=merged_sha,
        )
        assert dl_merged.allowed is True

        # In commercial mode, attempting to synthesize a chapter after switching minor role back to "Cường" is BLOCKED
        proj.set_voice("vi", "extra_male", identity, "Cường", True)
        with pytest.raises(cv.CommercialVoiceError) as exc_synth:
            runner.audio_chapter(
                proj.chapters()[0],
                "vi",
                cast(Any, session),
                identity,
                "vi",
                voice_ids_set,
                lambda: False,
            )
        assert exc_synth.value.code == "custom_unverified"
    finally:
        proj.close()


# ---------------------------------------------------------------------------
# 4. Tampering, Substitution, Legacy Exports, and Retained .previous/ Exports
# ---------------------------------------------------------------------------


def test_tampering_and_substitution_defenses_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_audio_codecs(monkeypatch)
    cfg, _, _, _ = _build_synthetic_vieneu_env(tmp_path, monkeypatch, device="cpu")
    identity = model_identity(cfg)
    catalog_voices = [Voice("Hải Đăng", "Hải Đăng", "vi"), Voice("Trúc Ly", "Trúc Ly", "vi")]
    voice_ids_set = {v.id for v in catalog_voices}

    proj, alice_role = _seed_mixed_role_project(tmp_path / "tamper-book", num_chapters=2, include_minor_role=False)
    try:
        proj.set_voice("vi", "narrator", identity, "Hải Đăng", True)
        proj.set_voice("vi", alice_role, identity, "Trúc Ly", True)
        session = _FakeSession(cfg, catalog_voices)
        runner = Runner(proj)
        for ch in proj.chapters():
            assert runner.audio_chapter(ch, "vi", cast(Any, session), identity, "vi", voice_ids_set, lambda: False)
        merged = workflow.merge_export(proj, lambda _: None, lambda: False, version="vi", export_txt=False)
        cp.set_project_usage_mode(proj, "commercial", version="vi", tts=cfg)

        # Attack A: Swap bytes of 0001.mp3 on disk -> both chapter AND merged checks fail closed
        ch1_path = proj.audio_path(1, "vi")
        orig_ch1_bytes = ch1_path.read_bytes()
        ch1_path.write_bytes(b"ID3-SUBSTITUTED-OMNIVOICE-AUDIO")
        cv.clear_asset_digest_cache()
        assert cp.check_chapter_commercial_eligibility(proj, 1, "vi").code == "audio_file_digest_mismatch"
        assert cp.check_merged_commercial_eligibility(proj, "vi", "all").code == "audio_file_digest_mismatch"
        ch1_path.write_bytes(orig_ch1_bytes)
        cv.clear_asset_digest_cache()
        assert cp.check_chapter_commercial_eligibility(proj, 1, "vi").eligible is True

        # Attack B: Swap bytes of merged MP3 on disk -> merged check fails closed
        orig_merged_bytes = merged.read_bytes()
        merged.write_bytes(b"ID3-FAKE-MERGED-AUDIO")
        cv.clear_asset_digest_cache()
        assert cp.check_merged_commercial_eligibility(proj, "vi", "all").code == "audio_file_digest_mismatch"
        merged.write_bytes(orig_merged_bytes)
        cv.clear_asset_digest_cache()
        assert cp.check_merged_commercial_eligibility(proj, "vi", "all").eligible is True

        # Attack C: Copy Chapter 1 valid attestation onto Chapter 2 -> provenance_scope_mismatch
        ch1_raw_prov = proj.setting(cp.chapter_provenance_key(1, "vi"))
        ch2_raw_prov = proj.setting(cp.chapter_provenance_key(2, "vi"))
        proj.set_setting(cp.chapter_provenance_key(2, "vi"), ch1_raw_prov)
        assert cp.check_chapter_commercial_eligibility(proj, 2, "vi").code == "provenance_scope_mismatch"
        proj.set_setting(cp.chapter_provenance_key(2, "vi"), ch2_raw_prov)

        # Attack D: Forge OmniVoice provenance with eligible=True AND recomputed attestation_digest -> STILL blocked!
        forged = json.loads(ch1_raw_prov)
        forged["engine"] = "omnivoice"
        forged["eligible"] = True
        forged["status"] = "eligible"
        forged["attestation_digest"] = hashlib.sha256(
            json.dumps(
                {k: v for k, v in forged.items() if k != "attestation_digest"},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        proj.set_setting(cp.chapter_provenance_key(1, "vi"), json.dumps(forged))
        forged_res = cp.check_chapter_commercial_eligibility(proj, 1, "vi")
        assert forged_res.eligible is False
        assert forged_res.code == "blocked_non_commercial"

        # Attack E: Tamper provenance without recomputing attestation_digest -> tampered_commercial_provenance
        tampered = json.loads(ch1_raw_prov)
        tampered["used_voice_ids"] = ["Hải Đăng"]
        proj.set_setting(cp.chapter_provenance_key(1, "vi"), json.dumps(tampered))
        assert cp.check_chapter_commercial_eligibility(proj, 1, "vi").code == "tampered_commercial_provenance"

        # Attack F: Re-sign provenance after stripping a role's voice from used_voice_ids -> caught by role_voices check!
        stripped = json.loads(ch1_raw_prov)
        stripped["used_voice_ids"] = ["Hải Đăng"]  # Trúc Ly still in role_voices!
        stripped["attestation_digest"] = hashlib.sha256(
            json.dumps(
                {k: v for k, v in stripped.items() if k != "attestation_digest"},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        proj.set_setting(cp.chapter_provenance_key(1, "vi"), json.dumps(stripped))
        assert cp.check_chapter_commercial_eligibility(proj, 1, "vi").code == "tampered_commercial_provenance"

        # Restore Ch1 provenance, then tamper merged manifest by stripping a voice from top-level used_voice_ids
        proj.set_setting(cp.chapter_provenance_key(1, "vi"), ch1_raw_prov)
        raw_manifest = proj.setting(cp.merged_manifest_key("vi", "all"))
        m_obj = json.loads(raw_manifest)
        m_obj["used_voice_ids"] = ["Hải Đăng"]
        m_obj["manifest_digest"] = hashlib.sha256(
            json.dumps(
                {k: v for k, v in m_obj.items() if k != "manifest_digest"},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        proj.set_setting(cp.merged_manifest_key("vi", "all"), json.dumps(m_obj))
        assert cp.check_merged_commercial_eligibility(proj, "vi", "all").code == "tampered_commercial_manifest"
    finally:
        proj.close()


def test_legacy_exports_lacking_proofs_and_previous_archive_verification(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_audio_codecs(monkeypatch)
    cfg, _, _, _ = _build_synthetic_vieneu_env(tmp_path, monkeypatch, device="cpu")
    identity = model_identity(cfg)
    catalog_voices = [Voice("Hải Đăng", "Hải Đăng", "vi"), Voice("Trúc Ly", "Trúc Ly", "vi")]
    voice_ids_set = {v.id for v in catalog_voices}

    # 1) Legacy export lacking chapter provenance & merged manifest
    legacy_proj, alice_role = _seed_mixed_role_project(tmp_path / "legacy-book", num_chapters=1, include_minor_role=False)
    try:
        legacy_proj.set_voice("vi", "narrator", identity, "Hải Đăng", True)
        legacy_proj.set_voice("vi", alice_role, identity, "Trúc Ly", True)
        ch1 = legacy_proj.chapters()[0]
        recipe = build_chapter_audio_recipe(legacy_proj, ch1, "vi", identity, "vi", voice_ids_set)
        assert recipe is not None
        out_ch1 = legacy_proj.audio_path(1, "vi")
        out_ch1.parent.mkdir(parents=True, exist_ok=True)
        out_ch1.write_bytes(b"ID3-LEGACY-MP3")
        with legacy_proj.db:
            legacy_proj.db.execute(
                "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (?,?,?,1)",
                (1, "vi", recipe.fingerprint),
            )
        out_merged = out_ch1.with_name("toan-bo.mp3")
        out_merged.write_bytes(b"ID3-LEGACY-MERGED")
        st_m = out_merged.stat()
        legacy_proj.set_setting(
            "audio_export:vi:all",
            json.dumps({"chapters": [[1, recipe.fingerprint]], "file": [st_m.st_size, st_m.st_mtime_ns]}),
        )

        # Legacy export MUST fail closed for commercial chapter, merge, previous, and mode switch
        assert cp.check_chapter_commercial_eligibility(legacy_proj, 1, "vi").code == "missing_commercial_provenance"
        assert cp.check_merged_commercial_eligibility(legacy_proj, "vi", "all").code == "missing_commercial_manifest"
        assert cp.check_previous_export_commercial_eligibility(legacy_proj, "vi", scope="all").eligible is False
        assert cp.check_commercial_switch(legacy_proj, version="vi", tts=cfg).eligible is False

        # Even if switched with allow_unverified_existing=True, commercial merge_export MUST refuse legacy unattested export!
        cp.set_project_usage_mode(legacy_proj, "commercial", version="vi", tts=cfg, allow_unverified_existing=True)
        with pytest.raises(cv.CommercialVoiceError) as exc_legacy_merge:
            workflow.merge_export(legacy_proj, lambda _: None, lambda: False, version="vi", export_txt=False)
        assert exc_legacy_merge.value.code == "missing_commercial_provenance"

        # Re-running Runner.audio_chapter in commercial mode does NOT skip legacy unattested MP3; it rebuilds & attests it!
        session = _FakeSession(cfg, catalog_voices)
        assert Runner(legacy_proj).audio_chapter(
            ch1, "vi", cast(Any, session), identity, "vi", voice_ids_set, lambda: False, force=False
        )
        assert session.calls  # proved it did not skip re-encoding!
        assert cp.check_chapter_commercial_eligibility(legacy_proj, 1, "vi").eligible is True

        # Now merge_export succeeds and records verified manifest
        merged_v1 = workflow.merge_export(legacy_proj, lambda _: None, lambda: False, version="vi", export_txt=False)
        assert merged_v1.is_file()
        assert cp.check_merged_commercial_eligibility(legacy_proj, "vi", "all").eligible is True

        # Archive verified merged_v1 as `.previous/` (simulating a subsequent edit) -> retained previous download ALLOWED!
        archived = edition_exports.archive_current_export_as_previous(legacy_proj, "vi", "all", reason="edited")
        assert archived is not None
        prev_resolved = edition_exports.resolve_previous_export(legacy_proj, "vi", None)
        assert prev_resolved is not None
        prev_decision = edition_exports.check_commercial_download_allowed(
            legacy_proj,
            language="vi",
            artifact_kind="previous",
            scope=prev_resolved.receipt.scope,
            file_sha256=prev_resolved.sha256,
            receipt_payload=prev_resolved.receipt.raw_receipt,
        )
        assert prev_decision.allowed is True

        # Tampering with archived `.previous/` MP3 file -> previous commercial download BLOCKED!
        prev_resolved.path.write_bytes(b"ID3-TAMPERED-PREVIOUS")
        cv.clear_asset_digest_cache()
        tampered_prev = edition_exports.check_commercial_download_allowed(
            legacy_proj,
            language="vi",
            artifact_kind="previous",
            scope=prev_resolved.receipt.scope,
            file_sha256=prev_resolved.sha256,
            receipt_payload=prev_resolved.receipt.raw_receipt,
        )
        assert tampered_prev.allowed is False
    finally:
        legacy_proj.close()


def test_legacy_v7_schema_safety(tmp_path: Path) -> None:
    """Commercial provenance helpers must never crash on legacy SQLite schemas lacking newer tables/columns."""
    proj_dir = tmp_path / "legacy-v7"
    proj = Project(proj_dir, create=True)
    try:
        # Downgrade DB to legacy v7-like layout (voices without engine column, no chapter_audio_index)
        with proj.db:
            proj.db.execute("DROP TABLE IF EXISTS chapter_audio_cues")
            proj.db.execute("DROP TABLE IF EXISTS chapter_audio_index")
            proj.db.execute("DROP TABLE voices")
            proj.db.execute(
                "CREATE TABLE voices (version TEXT NOT NULL, role TEXT NOT NULL, "
                "model TEXT NOT NULL, voice TEXT NOT NULL, locked INTEGER NOT NULL, PRIMARY KEY(version,role))"
            )
            proj.db.execute(
                "INSERT INTO voices VALUES ('vi', 'narrator', 'omnivoice:abc123', 'v1', 1)"
            )
            proj.db.execute("PRAGMA user_version = 7")
        # Read-only checks must not raise sqlite3.OperationalError and must fail closed
        sw = cp.check_commercial_switch(proj, version="vi")
        assert sw.eligible is False
        assert "narrator" in sw.blocked_roles
        assert cp.check_chapter_commercial_eligibility(proj, 1, "vi").code == "missing_commercial_provenance"
    finally:
        proj.close()


def test_real_runtime_vieneu_cuong_folder_if_present() -> None:
    """If the local runtime VieNeu-v3-Turbo-Cuong bundle exists, verify shipped presets pass and custom 'Cường' is blocked."""
    repo_root = Path(__file__).resolve().parents[1]
    py = repo_root / "runtime" / "venv" / "Scripts" / "python.exe"
    model = repo_root / "runtime" / "models" / "VieNeu-v3-Turbo-Cuong"
    hf_cache = repo_root / "runtime" / "models"
    if not (py.is_file() and model.is_dir() and hf_cache.is_dir()):
        pytest.skip("Local runtime VieNeu-v3-Turbo-Cuong bundle not present")

    cfg = TtsConfig("vieneu", py, model, "cpu", hf_cache=hf_cache)
    assessment = cv.assess_commercial_engine(config=cfg)
    assert assessment.eligible is True
    assert assessment.eligible_voice_ids == cv.VIENEU_V3_TURBO_SHIPPED_PRESET_IDS
    assert "Cường" not in assessment.eligible_voice_ids
    assert "Cường" in assessment.custom_voice_ids
    assert cv.assess_commercial_voice("Hải Đăng", assessment=assessment).eligible is True
    assert cv.assess_commercial_voice("Cường", assessment=assessment).status == "custom_unverified"


def test_selective_mixed_chapter_merge_blocked_and_diverged_previous_archive_verified(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify commercial merge blocks if even one chapter is ineligible, and archived .previous/
    remains verifiable via embedded per-chapter attestations even after a newer merge replaces live manifest."""
    _install_fake_audio_codecs(monkeypatch)
    cfg, _, _, _ = _build_synthetic_vieneu_env(
        tmp_path,
        monkeypatch,
        device="cpu",
        repo_override_json={
            "presets": {
                "Cường": {"description": "Custom", "speaker_emb": [1.0], "codes": [[1]]},
            }
        },
    )
    identity = model_identity(cfg)
    catalog_voices = [
        Voice("Hải Đăng", "Hải Đăng", "vi"),
        Voice("Trúc Ly", "Trúc Ly", "vi"),
        Voice("Thiện Minh", "Thiện Minh", "vi"),
        Voice("Cường", "Cường (custom)", "vi"),
    ]
    voice_ids_set = {v.id for v in catalog_voices}

    proj, alice_role = _seed_mixed_role_project(tmp_path / "selective-mix", num_chapters=2, include_minor_role=True)
    try:
        session = _FakeSession(cfg, catalog_voices)
        runner = Runner(proj)
        ch1, ch2 = proj.chapters()

        # Chapter 1 synthesized in personal mode with all verified shipped presets
        proj.set_voice("vi", "narrator", identity, "Hải Đăng", True)
        proj.set_voice("vi", alice_role, identity, "Trúc Ly", True)
        proj.set_voice("vi", "extra_male", identity, "Thiện Minh", True)
        assert runner.audio_chapter(ch1, "vi", cast(Any, session), identity, "vi", voice_ids_set, lambda: False)
        assert cp.check_chapter_commercial_eligibility(proj, 1, "vi").eligible is True

        # Chapter 2 synthesized in personal mode with minor role extra_male = custom "Cường"
        proj.set_voice("vi", "extra_male", identity, "Cường", True)
        assert runner.audio_chapter(ch2, "vi", cast(Any, session), identity, "vi", voice_ids_set, lambda: False)
        assert cp.check_chapter_commercial_eligibility(proj, 2, "vi").eligible is False
        # Restore Ch1 current=1 as if only Ch2 had custom minor role
        with proj.db:
            proj.db.execute("UPDATE audio SET current=1 WHERE chapter=1 AND version='vi'")

        # Force commercial mode and attempt merge -> MUST fail closed on Ch2 before producing merged MP3
        cp.set_project_usage_mode(proj, "commercial", version="vi", tts=cfg, allow_unverified_existing=True)
        with pytest.raises(cv.CommercialVoiceError) as exc_mix:
            workflow.merge_export(proj, lambda _: None, lambda: False, version="vi", export_txt=False)
        assert exc_mix.value.code == "commercial_voice_ineligible"
        assert not (proj.audio_path(1, "vi").with_name("toan-bo.mp3")).exists()

        # Fix extra_male back to verified shipped preset, refresh Ch1 (reuses verified MP3!) & rebuild Ch2
        proj.set_voice("vi", "extra_male", identity, "Thiện Minh", True)
        session.calls.clear()
        assert runner.audio_chapter(ch1, "vi", cast(Any, session), identity, "vi", voice_ids_set, lambda: False)
        assert not session.calls  # Ch1 already had verified MP3 & commercial provenance!
        assert runner.audio_chapter(ch2, "vi", cast(Any, session), identity, "vi", voice_ids_set, lambda: False)
        assert session.calls  # Ch2 had to be rebuilt with verified shipped preset!
        merged_v1 = workflow.merge_export(proj, lambda _: None, lambda: False, version="vi", export_txt=False)
        v1_bytes = merged_v1.read_bytes()
        sha_v1 = _sha256_bytes(v1_bytes)
        archived_v1 = edition_exports.archive_current_export_as_previous(proj, "vi", "all", reason="before_edit")
        assert archived_v1 is not None and archived_v1.sha256 == sha_v1
        prev_v1_setting = proj.setting(edition_exports.previous_setting_key("vi", "all"))

        # Live manifest moves on to a different v2 SHA-256 (after edit + new synthesis + new merge)
        proj.set_translation(proj.spans(1)[0].id, "vi", "Mở đầu 1 bản mới.")
        assert runner.audio_chapter(ch1, "vi", cast(Any, session), identity, "vi", voice_ids_set, lambda: False)
        merged_v2 = workflow.merge_export(proj, lambda _: None, lambda: False, version="vi", export_txt=False, rerun=True)
        sha_v2 = _sha256_bytes(merged_v2.read_bytes())
        assert sha_v2 != sha_v1

        # Verify branch-2 embedded chapter_provenance verification (live manifest SHA != archived v1 SHA):
        prev_file = proj.audio_path(1, "vi").parent / ".previous" / archived_v1.archive_name
        prev_file.parent.mkdir(parents=True, exist_ok=True)
        prev_v1_obj = json.loads(prev_v1_setting)

        # Bad bytes -> audio_file_digest_mismatch
        prev_file.write_bytes(b"ID3-WRONG-BYTES")
        cv.clear_asset_digest_cache()
        prev_check_bad_bytes = cp.check_previous_export_commercial_eligibility(
            proj,
            "vi",
            scope="all",
            expected_sha256=sha_v1,
            receipt=prev_v1_obj,
            verify_file_digest=True,
        )
        assert prev_check_bad_bytes.code == "audio_file_digest_mismatch"

        # Genuine archived v1 bytes -> passes full digest + embedded attestation verification!
        prev_file.write_bytes(v1_bytes)
        cv.clear_asset_digest_cache()
        prev_check_ok = cp.check_previous_export_commercial_eligibility(
            proj,
            "vi",
            scope="all",
            expected_sha256=sha_v1,
            receipt=prev_v1_obj,
            verify_file_digest=True,
        )
        assert prev_check_ok.eligible is True
        assert set(prev_check_ok.used_voice_ids) == {"Hải Đăng", "Trúc Ly", "Thiện Minh"}
    finally:
        proj.close()
