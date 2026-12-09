"""Canonical multilingual edition state, per-volume source language, and commercial policy helpers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from ..speech.commercial_voices import (
    CommercialVoiceError,
    assess_commercial_engine,
    assert_commercial_voices_eligible,
    engine_commercial_policy_summary,
)
from ..speech import tts_manifests
from .store import language_code

if TYPE_CHECKING:
    from .store import Project, Volume

__all__ = [
    "CANONICAL_EDITION_LANGUAGES",
    "DEFAULT_EDITION_LANGUAGE",
    "DEFAULT_PURPOSE",
    "EditionMode",
    "EditionPurpose",
    "ScopeSourceSummary",
    "SUPPORTED_PURPOSES",
    "SourceOrigin",
    "VolumeSourceInfo",
    "edition_purpose",
    "edition_tts_engine_override",
    "engine_supports_language",
    "evaluate_commercial_policy",
    "is_original_language",
    "is_supported_edition",
    "known_tts_engines",
    "normalize_edition_language",
    "normalize_purpose",
    "normalize_source_language",
    "preferred_engines_for_language",
    "primary_language_code",
    "record_volume_source_language",
    "reliable_epub_source_language",
    "scope_source_summary",
    "selected_edition_language",
    "set_edition_purpose",
    "set_edition_tts_engine_override",
    "set_selected_edition_language",
    "source_language_for_volume",
    "volume_source_info",
]

EditionPurpose = Literal["personal", "commercial"]
EditionMode = Literal["original", "translation"]
SourceOrigin = Literal["epub_metadata", "manual", "legacy", "unknown"]

CANONICAL_EDITION_LANGUAGES: tuple[str, ...] = ("vi", "en", "zh")
DEFAULT_EDITION_LANGUAGE = "vi"
SUPPORTED_PURPOSES: tuple[EditionPurpose, ...] = ("personal", "commercial")
DEFAULT_PURPOSE: EditionPurpose = "personal"

_EDITION_PURPOSE_PREFIX = "edition_purpose:"
_EDITION_TTS_ENGINE_PREFIX = "edition_tts_engine:"
_VOLUME_SOURCE_LANG_PREFIX = "volume_source_language:"
_VOLUME_SOURCE_ORIGIN_PREFIX = "volume_source_language_origin:"

_VALID_TTS_ENGINES: frozenset[str] = frozenset({"vieneu", "omnivoice", "kokoro", "espeak", "supertonic"})


def known_tts_engines() -> tuple[str, ...]:
    """Return known local TTS engine IDs, dynamically including any shipped `tts_manifests.ENGINE_SPECS`."""
    ordered: list[str] = ["vieneu", "omnivoice", "kokoro", "espeak", "supertonic"]
    for eng in tts_manifests.ENGINE_SPECS:
        cleaned = eng.strip().lower()
        if cleaned and cleaned not in ordered:
            ordered.append(cleaned)
    return tuple(ordered)

_CANONICAL_LANG_ALIASES: dict[str, str] = {
    "vi": "vi",
    "vi-vn": "vi",
    "vie": "vi",
    "en": "en",
    "en-us": "en",
    "en-gb": "en",
    "eng": "en",
    "zh": "zh",
    "zh-cn": "zh",
    "zh-hans": "zh",
    "zh-hant": "zh",
    "zh-sg": "zh",
    "zh-tw": "zh",
    "zh-hk": "zh",
    "cmn": "zh",
    "zho": "zh",
    "chi": "zh",
}

_IGNORED_SOURCE_LANGUAGES: frozenset[str] = frozenset(
    {
        "und",
        "zxx",
        "mul",
        "mis",
        "na",
        "nil",
        "xx",
        "xxx",
        "zz",
        "unknown",
        "none",
        "default",
        "original",
    }
)


@dataclass(frozen=True)
class VolumeSourceInfo:
    """Read-only resolved source language state for a single volume."""

    volume_id: int
    language: str
    confirmed: bool
    origin: SourceOrigin
    needs_confirmation: bool


@dataclass(frozen=True)
class ScopeSourceSummary:
    """Aggregated source language and mode summary for a selected volume or whole project."""

    source_language: str
    source_confirmed: bool
    source_confirmation_required: bool
    unconfirmed_volume_ids: tuple[int, ...]
    mixed_source_languages: bool
    mode: EditionMode
    per_volume: dict[int, VolumeSourceInfo]


def primary_language_code(value: str | None) -> str:
    """Return canonical primary subtag (mapping common vi/en/zh variants) or '' if blank/invalid."""
    if not isinstance(value, str):
        return ""
    cleaned = value.strip().lower().replace("_", "-")
    if not cleaned:
        return ""
    try:
        validated = language_code(cleaned)
    except ValueError:
        return ""
    if validated in _CANONICAL_LANG_ALIASES:
        return _CANONICAL_LANG_ALIASES[validated]
    primary = validated.split("-", 1)[0]
    return _CANONICAL_LANG_ALIASES.get(primary, primary)


def normalize_edition_language(raw: object) -> str:
    """Strictly normalize a canonical Web Studio edition language code ('vi', 'en', or 'zh')."""
    if not isinstance(raw, str):
        raise ValueError("Mã ngôn ngữ bản xuất bản phải là chuỗi ('vi', 'en' hoặc 'zh').")
    cleaned = raw.strip().lower().replace("_", "-")
    if not cleaned:
        raise ValueError("Thiếu mã ngôn ngữ bản xuất bản ('vi', 'en' hoặc 'zh').")
    canonical = _CANONICAL_LANG_ALIASES.get(cleaned, cleaned)
    if canonical not in CANONICAL_EDITION_LANGUAGES:
        raise ValueError(
            f"Ngôn ngữ bản xuất bản không được hỗ trợ: {raw!r} (chỉ hỗ trợ 'vi', 'en' hoặc 'zh')."
        )
    return canonical


def is_supported_edition(language: str | None) -> bool:
    """Return True iff *language* resolves to one of the supported canonical editions (vi, en, zh)."""
    if not isinstance(language, str):
        return False
    cleaned = language.strip().lower().replace("_", "-")
    if not cleaned:
        return False
    canonical = _CANONICAL_LANG_ALIASES.get(cleaned, cleaned)
    return canonical in CANONICAL_EDITION_LANGUAGES


def normalize_purpose(raw: object) -> EditionPurpose:
    """Strictly validate an edition purpose ('personal' or 'commercial')."""
    if not isinstance(raw, str):
        raise ValueError("Mục đích sử dụng phải là 'personal' hoặc 'commercial'.")
    cleaned = raw.strip().lower()
    if cleaned == "personal":
        return "personal"
    if cleaned == "commercial":
        return "commercial"
    raise ValueError(
        f"Mục đích sử dụng không hợp lệ: {raw!r} (chỉ chấp nhận 'personal' hoặc 'commercial')."
    )


def normalize_source_language(raw: object, *, allow_other: bool = False) -> str:
    """Validate and normalize a concrete volume source language code, rejecting unknown/ignored tags."""
    if not isinstance(raw, str):
        raise ValueError("Ngôn ngữ gốc của tập phải là chuỗi mã ngôn ngữ hợp lệ.")
    cleaned = raw.strip().lower().replace("_", "-")
    if not cleaned:
        raise ValueError("Ngôn ngữ gốc của tập không được để trống.")
    if cleaned == "other":
        if allow_other:
            return "other"
        raise ValueError("Ngôn ngữ gốc 'other' cần nhập mã ngôn ngữ cụ thể hợp lệ.")
    validated = language_code(cleaned)
    primary = validated.split("-", 1)[0]
    if (
        validated in _IGNORED_SOURCE_LANGUAGES
        or primary in _IGNORED_SOURCE_LANGUAGES
        or primary == "other"
    ):
        raise ValueError(f"Ngôn ngữ gốc không xác định hoặc không hợp lệ: {raw!r}")
    if validated in _CANONICAL_LANG_ALIASES:
        return _CANONICAL_LANG_ALIASES[validated]
    return _CANONICAL_LANG_ALIASES.get(primary, primary)


def reliable_epub_source_language(raw: str | None) -> str | None:
    """Return normalized source language when EPUB metadata is reliable, else None."""
    if not raw:
        return None
    try:
        return normalize_source_language(raw, allow_other=False)
    except ValueError:
        return None


def is_original_language(source: str | None, target: str | None) -> bool:
    """Return True iff *source* and *target* represent the same known primary language."""
    src_primary = primary_language_code(source)
    tgt_primary = primary_language_code(target)
    if not src_primary or not tgt_primary:
        return False
    if src_primary in _IGNORED_SOURCE_LANGUAGES or src_primary == "other":
        return False
    if tgt_primary in _IGNORED_SOURCE_LANGUAGES or tgt_primary == "other":
        return False
    return src_primary == tgt_primary


def selected_edition_language(project: Project) -> str:
    """Return the persisted selected edition language from `target_language` (default 'vi')."""
    raw = project.setting("target_language", "").strip()
    if not raw:
        return DEFAULT_EDITION_LANGUAGE
    cleaned = raw.lower().replace("_", "-")
    return _CANONICAL_LANG_ALIASES.get(cleaned, cleaned)


def set_selected_edition_language(project: Project, language: str) -> str:
    """Persist selected edition language into `target_language`."""
    canonical = normalize_edition_language(language)
    project.set_setting("target_language", canonical)
    return canonical


def edition_purpose(project: Project, language: str) -> EditionPurpose:
    """Return the persisted independent purpose ('personal' | 'commercial') for *language*."""
    cleaned = language.strip().lower().replace("_", "-")
    if not cleaned:
        norm_lang = DEFAULT_EDITION_LANGUAGE
    else:
        norm_lang = _CANONICAL_LANG_ALIASES.get(cleaned, cleaned)
    raw = project.setting(f"{_EDITION_PURPOSE_PREFIX}{norm_lang}", "").strip().lower()
    if raw == "commercial":
        return "commercial"
    return DEFAULT_PURPOSE


def set_edition_purpose(project: Project, language: str, purpose: str) -> EditionPurpose:
    """Persist independent purpose ('personal' | 'commercial') for one canonical edition."""
    canonical_lang = normalize_edition_language(language)
    canonical_purpose = normalize_purpose(purpose)
    project.set_setting(f"{_EDITION_PURPOSE_PREFIX}{canonical_lang}", canonical_purpose)
    return canonical_purpose


def edition_tts_engine_override(
    project: Project,
    language: str,
    *,
    require_language_support: bool = True,
) -> str:
    """Return an optional per-edition TTS engine override if valid (and compatible when required)."""
    norm_lang = primary_language_code(language) or DEFAULT_EDITION_LANGUAGE
    raw = project.setting(f"{_EDITION_TTS_ENGINE_PREFIX}{norm_lang}", "").strip().lower()
    if raw not in known_tts_engines():
        return ""
    if require_language_support and not engine_supports_language(raw, norm_lang):
        return ""
    return raw


def set_edition_tts_engine_override(
    project: Project,
    language: str,
    engine: str | None,
    *,
    allow_catalog_override: bool = False,
) -> str:
    """Persist or clear (`None`/`''`/`'auto'`) a per-edition TTS engine override."""
    canonical_lang = normalize_edition_language(language)
    if engine is None:
        project.set_setting(f"{_EDITION_TTS_ENGINE_PREFIX}{canonical_lang}", "")
        return ""
    cleaned = engine.strip().lower()
    if not cleaned or cleaned == "auto":
        project.set_setting(f"{_EDITION_TTS_ENGINE_PREFIX}{canonical_lang}", "")
        return ""
    known = known_tts_engines()
    if cleaned not in known:
        raise ValueError(
            f"Bộ đọc TTS không hợp lệ: {engine!r} (chỉ chấp nhận {', '.join(repr(e) for e in known)})."
        )
    if not engine_supports_language(cleaned, canonical_lang):
        if not (allow_catalog_override and cleaned != "vieneu"):
            raise ValueError(
                f"Bộ đọc '{cleaned}' không hỗ trợ ngôn ngữ '{canonical_lang}'."
            )
    project.set_setting(f"{_EDITION_TTS_ENGINE_PREFIX}{canonical_lang}", cleaned)
    return cleaned


def volume_source_info(project: Project, volume_id: int) -> VolumeSourceInfo:
    """Resolve one volume's source language and confirmation state strictly read-only."""
    raw_vol_lang = project.setting(f"{_VOLUME_SOURCE_LANG_PREFIX}{volume_id}", "").strip()
    raw_origin = project.setting(f"{_VOLUME_SOURCE_ORIGIN_PREFIX}{volume_id}", "").strip().lower()

    if raw_vol_lang:
        try:
            normalized = normalize_source_language(raw_vol_lang, allow_other=True)
        except ValueError:
            normalized = ""
        if normalized:
            origin: SourceOrigin = (
                raw_origin  # type: ignore[assignment]
                if raw_origin in {"epub_metadata", "manual", "legacy"}
                else "manual"
            )
            return VolumeSourceInfo(
                volume_id=volume_id,
                language=normalized,
                confirmed=True,
                origin=origin,
                needs_confirmation=False,
            )

    if raw_origin == "unknown":
        return VolumeSourceInfo(
            volume_id=volume_id,
            language="",
            confirmed=False,
            origin="unknown",
            needs_confirmation=True,
        )

    # Older libraries / legacy projects without per-volume source language keys:
    # read-only fallback to project-level `source_language` without blocking legacy work.
    raw_legacy = project.setting("source_language", "").strip()
    if raw_legacy:
        try:
            legacy_norm = normalize_source_language(raw_legacy, allow_other=True)
        except ValueError:
            legacy_norm = ""
        if legacy_norm:
            return VolumeSourceInfo(
                volume_id=volume_id,
                language=legacy_norm,
                confirmed=True,
                origin="legacy",
                needs_confirmation=False,
            )

    return VolumeSourceInfo(
        volume_id=volume_id,
        language="",
        confirmed=False,
        origin="legacy",
        needs_confirmation=False,
    )


def source_language_for_volume(project: Project, volume_id: int | None) -> str:
    """Return normalized source language code for *volume_id* (or common project source if None), '' if unknown/mixed."""
    if volume_id is not None:
        return volume_source_info(project, volume_id).language
    volumes = project.volumes()
    if not volumes:
        raw = project.setting("source_language", "").strip()
        if not raw:
            return ""
        try:
            return normalize_source_language(raw, allow_other=True)
        except ValueError:
            return ""
    infos = [volume_source_info(project, vol.id) for vol in volumes]
    if any(not info.language for info in infos):
        return ""
    distinct = {info.language for info in infos}
    if len(distinct) == 1:
        return next(iter(distinct))
    return ""


def record_volume_source_language(
    project: Project,
    volume_id: int,
    source_language: str | None,
    *,
    origin: SourceOrigin,
) -> VolumeSourceInfo:
    """Persist per-volume source language and origin, syncing legacy `source_language` when unambiguous."""
    old_language = volume_source_info(project, volume_id).language
    if origin == "unknown" or source_language is None or not str(source_language).strip():
        with project.script_transaction():
            project.set_setting(f"{_VOLUME_SOURCE_LANG_PREFIX}{volume_id}", "")
            project.set_setting(f"{_VOLUME_SOURCE_ORIGIN_PREFIX}{volume_id}", "unknown")
            if old_language:
                project.apply_volume_source_language_transition(volume_id, old_language, "")
        return VolumeSourceInfo(
            volume_id=volume_id,
            language="",
            confirmed=False,
            origin="unknown",
            needs_confirmation=True,
        )

    normalized = normalize_source_language(source_language)
    stored_origin: SourceOrigin = origin if origin in {"epub_metadata", "manual", "legacy"} else "manual"
    with project.script_transaction():
        project.set_setting(f"{_VOLUME_SOURCE_LANG_PREFIX}{volume_id}", normalized)
        project.set_setting(f"{_VOLUME_SOURCE_ORIGIN_PREFIX}{volume_id}", stored_origin)

        # Keep legacy project-level `source_language` consistent when single-volume or unanimous.
        volumes = project.volumes()
        if len(volumes) <= 1:
            project.set_setting("source_language", normalized)
        else:
            all_langs = [volume_source_info(project, v.id).language for v in volumes]
            if all(lang == normalized for lang in all_langs):
                project.set_setting("source_language", normalized)
            elif volume_id == 1 and not project.setting("source_language", "").strip():
                project.set_setting("source_language", normalized)

        if old_language != normalized:
            project.apply_volume_source_language_transition(volume_id, old_language, normalized)

    return VolumeSourceInfo(
        volume_id=volume_id,
        language=normalized,
        confirmed=True,
        origin=stored_origin,
        needs_confirmation=False,
    )


def scope_source_summary(
    project: Project,
    volumes: Sequence[Volume],
    selected_volume: int | None,
    target_lang: str,
) -> ScopeSourceSummary:
    """Compute read-only source language, confirmation, mixed-volume flag, and mode for the active scope."""
    scoped_vols = (
        [vol for vol in volumes if vol.id == selected_volume]
        if selected_volume is not None
        else list(volumes)
    )
    per_volume: dict[int, VolumeSourceInfo] = {
        vol.id: volume_source_info(project, vol.id) for vol in volumes
    }
    scoped_infos = [per_volume[vol.id] for vol in scoped_vols]

    if not scoped_infos:
        legacy_lang = source_language_for_volume(project, None)
        mode: EditionMode = "original" if is_original_language(legacy_lang, target_lang) else "translation"
        return ScopeSourceSummary(
            source_language=legacy_lang,
            source_confirmed=bool(legacy_lang),
            source_confirmation_required=False,
            unconfirmed_volume_ids=(),
            mixed_source_languages=False,
            mode=mode,
            per_volume=per_volume,
        )

    unconfirmed = tuple(info.volume_id for info in scoped_infos if info.needs_confirmation)
    non_empty_langs = {info.language for info in scoped_infos if info.language}
    has_missing = any(not info.language for info in scoped_infos)
    mixed = len(non_empty_langs) > 1 or (bool(non_empty_langs) and has_missing)
    common_lang = next(iter(non_empty_langs)) if len(non_empty_langs) == 1 and not has_missing else ""
    all_confirmed = all(info.confirmed for info in scoped_infos)
    all_original = all(is_original_language(info.language, target_lang) for info in scoped_infos)
    mode = "original" if all_original else "translation"

    return ScopeSourceSummary(
        source_language=common_lang,
        source_confirmed=all_confirmed,
        source_confirmation_required=bool(unconfirmed),
        unconfirmed_volume_ids=unconfirmed,
        mixed_source_languages=mixed,
        mode=mode,
        per_volume=per_volume,
    )


def engine_supports_language(engine: str, language: str) -> bool:
    """Return True iff local TTS *engine* can synthesize speech for *language* (backed by shipped engine specs)."""
    eng = engine.strip().lower()
    primary = primary_language_code(language)
    if not primary:
        return False
    if eng == "omnivoice":
        return True
    spec = tts_manifests.ENGINE_SPECS.get(eng)
    if spec is not None:
        if spec.supports_any_language:
            return True
        return any(primary_language_code(lang) == primary for lang in spec.languages)
    if eng == "vieneu":
        return primary == "vi"
    if eng in {"kokoro", "espeak"}:
        return primary in {"en", "zh"}
    return False


def preferred_engines_for_language(
    language: str,
    *,
    purpose: str = DEFAULT_PURPOSE,
) -> tuple[str, ...]:
    """Return deterministic TTS engine preference order for *language* and *purpose* using shipped specs."""
    primary = primary_language_code(language)
    if primary == "vi":
        ordered: list[str] = ["vieneu", "omnivoice"]
    elif primary in {"en", "zh"}:
        ordered = ["kokoro", "espeak", "omnivoice"]
    else:
        ordered = ["omnivoice"]

    for eng in tts_manifests.ENGINE_SPECS:
        cleaned = eng.strip().lower()
        if cleaned and cleaned not in ordered and engine_supports_language(cleaned, primary):
            ordered.append(cleaned)

    if purpose == "commercial":
        commercial_capable = [
            eng
            for eng in ordered
            if engine_commercial_policy_summary(eng).get("supports_commercial") is True
        ]
        other = [eng for eng in ordered if eng not in commercial_capable]
        return tuple([*commercial_capable, *other])
    return tuple(ordered)


def evaluate_commercial_policy(
    project: Project,
    *,
    language: str,
    purpose: EditionPurpose,
    engine: str,
    tts_config: Any = None,
    volume_id: int | None = None,
    voice_ids: Sequence[str] | None = None,
    omni_voice_dir: Any = None,
) -> dict[str, Any]:
    """Coordinate commercial eligibility with `speech.commercial_voices` (analysis/translation stay independent)."""
    _ = (project, volume_id)
    if purpose != "commercial":
        return {
            "purpose": "personal",
            "status": "personal",
            "eligible": True,
            "commercial_ready": False,
            "audio_allowed": True,
            "export_allowed": True,
            "engine_eligible": True,
            "license_basis": "",
            "code": "",
            "message": "",
        }

    norm_lang = primary_language_code(language) or DEFAULT_EDITION_LANGUAGE
    norm_engine = engine.strip().lower()
    default_msg = (
        "Bản Để bán yêu cầu bộ đọc và tất cả giọng trong MP3 đã được xác minh quyền thương mại. "
        "Bạn vẫn có thể Phân tích và Dịch trước."
    )

    if tts_config is not None:
        assessment = assess_commercial_engine(
            norm_engine or None,
            config=tts_config,
            voice_dir=omni_voice_dir if norm_engine == "omnivoice" else None,
        )
        engine_eligible = assessment.eligible
        status: str = assessment.status or ("eligible" if engine_eligible else "unverified_assets")
        reason: str = assessment.reason
        license_basis: str = assessment.license_basis
        voices_ok = engine_eligible
        code: str = "" if engine_eligible else status
        if engine_eligible and voice_ids:
            try:
                assert_commercial_voices_eligible(voice_ids, norm_engine, assessment=assessment)
            except CommercialVoiceError as exc:
                voices_ok = False
                code = exc.code or "commercial_voice_ineligible"
                reason = str(exc) or default_msg
                status = code
        return {
            "purpose": "commercial",
            "language": norm_lang,
            "engine": norm_engine,
            "status": "verified" if voices_ok else status,
            "eligible": voices_ok,
            "commercial_ready": voices_ok,
            "audio_allowed": voices_ok,
            "export_allowed": voices_ok,
            "engine_eligible": engine_eligible,
            "license_basis": license_basis,
            "code": "" if voices_ok else (code or "commercial_voice_ineligible"),
            "message": "" if voices_ok else (reason or default_msg),
        }

    if norm_engine:
        summary = engine_commercial_policy_summary(norm_engine)
        supports_comm = summary.get("supports_commercial") is True
        status = str(summary.get("status") or ("unverified_assets" if supports_comm else "blocked"))
        reason = str(summary.get("reason") or default_msg)
        license_basis = str(summary.get("license_basis") or "")
        # Without live asset verification (tts_config is None), commercial audio/export stays fail-closed.
        return {
            "purpose": "commercial",
            "language": norm_lang,
            "engine": norm_engine,
            "status": "unverified" if supports_comm else status,
            "eligible": False,
            "commercial_ready": False,
            "audio_allowed": False,
            "export_allowed": False,
            "engine_eligible": supports_comm,
            "license_basis": license_basis,
            "code": "unverified_assets" if supports_comm else status,
            "message": reason,
        }

    return {
        "purpose": "commercial",
        "language": norm_lang,
        "engine": norm_engine,
        "status": "unverified",
        "eligible": False,
        "commercial_ready": False,
        "audio_allowed": False,
        "export_allowed": False,
        "engine_eligible": False,
        "license_basis": "",
        "code": "commercial_rights_unverified",
        "message": default_msg,
    }
