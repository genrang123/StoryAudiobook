"""Per-edition sentence editing, commercial voice filtering, and single-voice helpers for Web Studio."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import hashlib
import json
from typing import Any, Literal

from ..json_types import is_dict
from ..pipeline.voice_policy import voice_policy
from ..pipeline.workflow import TARGET, voice_roles
from ..projects import edition_exports, editions as project_editions
from ..projects.store import (
    Chapter,
    Project,
    Span,
    is_legacy_schema,
    language_code,
    table_columns,
    table_exists,
)
from ..speech import commercial_voices
from ..speech.local_tts import TtsConfig, Voice, discover_config_voices, load_cached_voices
from .config import TTS_ENGINES, resolve_tts_config
from .i18n import t
from .service import WebService, WebServiceError

__all__ = [
    "ALLOWED_ROLE_SYSTEM",
    "CommercialVoiceCheck",
    "EditionContext",
    "archive_chapter_exports_best_effort",
    "chapter_source_language",
    "chapter_spans_cover_text",
    "check_voice_commercial_eligibility",
    "clear_single_voice_setting",
    "collect_all_book_voice_roles",
    "compute_edition_voice_revision",
    "compute_sentence_edit_revision",
    "filter_voices_for_edition",
    "is_chapter_original_edition",
    "language_matches_voice",
    "normalize_edition_language",
    "read_chapter_translation_rows",
    "read_edition_purpose",
    "read_single_voice_setting",
    "resolve_edition_context",
    "resolve_edition_tts_config",
    "write_single_voice_setting",
]

ALLOWED_ROLE_SYSTEM: frozenset[str] = frozenset(
    {"narrator", "unknown", "crowd", "extra_male", "extra_female"}
)


def _canonical_if_supported(code: str) -> str:
    primary = project_editions.primary_language_code(code)
    if primary in project_editions.CANONICAL_EDITION_LANGUAGES:
        return primary
    return code


@dataclass(frozen=True)
class EditionContext:
    """Validated per-edition language and usage-purpose context."""

    version: str
    reading_language: str
    purpose: Literal["personal", "commercial"]
    is_original: bool
    registered_editions: tuple[str, ...]


@dataclass(frozen=True)
class CommercialVoiceCheck:
    """Normalized commercial-rights eligibility result for a single catalog voice."""

    eligible: bool
    reason: str = ""
    license_status: str = "personal"
    details: dict[str, Any] | None = None


def language_matches_voice(voice_lang: str, requested_lang: str) -> bool:
    """Return True when a voice's language tag is compatible with the requested reading language."""
    v_norm = _canonical_if_supported(voice_lang.strip().replace("_", "-").lower())
    r_norm = _canonical_if_supported(requested_lang.strip().replace("_", "-").lower())
    v_parts = v_norm.split("-")
    r_parts = r_norm.split("-")
    if not v_parts[0] or not r_parts[0] or v_parts[0] != r_parts[0]:
        return False
    if len(v_parts) == 1 or len(r_parts) == 1:
        return True
    return v_parts[1:] == r_parts[1:]


def _raw_clean_language(raw: object) -> str:
    if not isinstance(raw, str):
        raise WebServiceError(t("Mã ngôn ngữ không hợp lệ."), status=400, code="invalid_language")
    cleaned = raw.strip().lower().replace("_", "-")
    if not cleaned or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise WebServiceError(t("Mã ngôn ngữ không hợp lệ."), status=400, code="invalid_language")
    return cleaned


def normalize_edition_language(
    raw: object,
    *,
    allow_original: bool = True,
    allow_none: bool = False,
) -> str | None:
    """Validate and canonicalize an edition/language identifier."""
    if raw is None:
        if allow_none:
            return None
        raise WebServiceError(t("Thiếu mã ngôn ngữ của bản sách (language)."), status=400, code="invalid_language")
    cleaned = _raw_clean_language(raw)
    if cleaned == "original":
        if not allow_original:
            raise WebServiceError(
                t("Không thể chỉnh sửa trực tiếp văn bản nguyên tác; chỉ có thể sửa câu trong bản dịch."),
                status=400,
                code="original_not_editable",
            )
        return "original"
    try:
        validated = language_code(cleaned)
    except ValueError as exc:
        raise WebServiceError(
            t("Mã ngôn ngữ không hợp lệ: {language}", language=cleaned),
            status=400,
            code="invalid_language",
        ) from exc
    return _canonical_if_supported(validated)


def _discover_known_editions(project: Project) -> set[str]:
    known: set[str] = set()

    def _add(raw_val: object) -> None:
        if not isinstance(raw_val, str):
            return
        cleaned = raw_val.strip().lower().replace("_", "-")
        if not cleaned:
            return
        if cleaned == "original":
            known.add("original")
            return
        try:
            validated = language_code(cleaned)
        except ValueError:
            return
        known.add(validated)
        canonical = _canonical_if_supported(validated)
        if canonical:
            known.add(canonical)

    _add(project_editions.selected_edition_language(project))
    _add(project.setting("target_language", TARGET) or TARGET)

    if table_exists(project.db, "translations"):
        for (lang,) in project.db.execute("SELECT DISTINCT language FROM translations"):
            _add(lang)
    if table_exists(project.db, "voices"):
        for (ver,) in project.db.execute("SELECT DISTINCT version FROM voices"):
            _add(ver)
    if table_exists(project.db, "audio"):
        for (ver,) in project.db.execute("SELECT DISTINCT version FROM audio"):
            _add(ver)
    if table_exists(project.db, "chapter_runs"):
        for (ver,) in project.db.execute(
            "SELECT DISTINCT version FROM chapter_runs WHERE version <> ''"
        ):
            _add(ver)
    if table_exists(project.db, "settings"):
        for (name,) in project.db.execute(
            "SELECT name FROM settings "
            "WHERE name LIKE 'edition_purpose:%' "
            "OR name LIKE 'edition_tts_engine:%' "
            "OR name LIKE 'single_voice:%'"
        ):
            key = str(name)
            if key.startswith("edition_purpose:"):
                _add(key.split(":", 1)[1])
            elif key.startswith("edition_tts_engine:"):
                _add(key.split(":", 1)[1])
            elif key.startswith("single_voice:"):
                parts = key.split(":")
                if len(parts) >= 2:
                    _add(parts[1])
    return known


def read_edition_purpose(project: Project, version: str) -> Literal["personal", "commercial"]:
    """Read persisted usage purpose ('personal' | 'commercial') via `projects.editions.edition_purpose`."""
    cleaned = version.strip().lower().replace("_", "-")
    if not cleaned or cleaned == "original":
        target = (
            project_editions.source_language_for_volume(project, None)
            or project_editions.selected_edition_language(project)
        )
    else:
        target = _canonical_if_supported(cleaned)
    purpose = project_editions.edition_purpose(project, target)
    if purpose not in project_editions.SUPPORTED_PURPOSES:
        raise ValueError(f"Mục đích sử dụng bản sách không hợp lệ: {purpose!r}")
    return purpose


def chapter_source_language(project: Project, chapter: Chapter) -> str:
    """Resolve the normalized per-volume source language for *chapter* (read-only)."""
    info = project_editions.volume_source_info(project, chapter.volume_id)
    if info.language:
        return info.language
    if info.needs_confirmation or info.origin == "unknown":
        return ""
    raw_legacy = project.setting("source_language", "").strip()
    if not raw_legacy:
        return ""
    try:
        return project_editions.normalize_source_language(raw_legacy, allow_other=True)
    except ValueError:
        return ""


def is_chapter_original_edition(
    project: Project,
    chapter: Chapter,
    target_version: str,
) -> bool:
    """Return True iff *target_version* represents the immutable original source of *chapter*'s volume."""
    cleaned = target_version.strip().lower().replace("_", "-")
    if not cleaned:
        return False
    if cleaned == "original":
        return True
    src_lang = chapter_source_language(project, chapter)
    if not src_lang:
        return False
    return project_editions.is_original_language(src_lang, cleaned)


def resolve_edition_context(
    project: Project,
    requested_language: str | None,
    *,
    require_existing: bool = False,
    allow_original: bool = True,
    chapter: Chapter | None = None,
    volume_id: int | None = None,
) -> EditionContext:
    """Resolve and validate the target edition version, spoken reading language, and purpose."""
    known = _discover_known_editions(project)

    if requested_language is None:
        raw_default = (project.setting("target_language", TARGET) or TARGET).strip().lower().replace("_", "-")
        if raw_default == "original":
            if not allow_original:
                raise WebServiceError(
                    t("Không thể chỉnh sửa trực tiếp văn bản nguyên tác; chỉ có thể sửa câu trong bản dịch."),
                    status=400,
                    code="original_not_editable",
                )
            version = "original"
        else:
            version = raw_default if raw_default in known else (normalize_edition_language(raw_default) or TARGET)
    else:
        raw_clean = _raw_clean_language(requested_language)
        canonical = normalize_edition_language(raw_clean, allow_original=allow_original)
        assert canonical is not None
        if raw_clean != "original" and raw_clean in known and canonical not in known:
            version = raw_clean
        else:
            version = canonical

    if version == "original":
        is_original = True
    elif chapter is not None:
        is_original = is_chapter_original_edition(project, chapter, version)
    elif volume_id is not None:
        vol_src = project_editions.volume_source_info(project, volume_id).language
        is_original = project_editions.is_original_language(vol_src, version)
    else:
        proj_src = project_editions.source_language_for_volume(project, None)
        is_original = project_editions.is_original_language(proj_src, version)

    if is_original and not allow_original:
        raise WebServiceError(
            t("Không thể chỉnh sửa trực tiếp văn bản nguyên tác; chỉ có thể sửa câu trong bản dịch."),
            status=400,
            code="original_not_editable",
            details={
                "language": version,
                "chapter_id": chapter.id if chapter is not None else None,
                "volume_id": chapter.volume_id if chapter is not None else volume_id,
            },
        )

    if require_existing and version not in known:
        raise WebServiceError(
            t("Phiên bản ngôn ngữ '{language}' chưa tồn tại trong dự án này.", language=version),
            status=404,
            code="edition_not_found",
            details={
                "language": version,
                "available_editions": sorted(known),
            },
        )

    if version == "original":
        if chapter is not None:
            raw_src = chapter_source_language(project, chapter)
        elif volume_id is not None:
            raw_src = project_editions.volume_source_info(project, volume_id).language
        else:
            raw_src = project_editions.source_language_for_volume(project, None) or (
                project.setting("source_language", "").strip().lower().replace("_", "-")
            )
        if not raw_src or raw_src == "other":
            raise WebServiceError(
                t("Chưa xác định ngôn ngữ gốc của sách để đọc bản nguyên tác."),
                status=422,
                code="missing_source_language",
            )
        try:
            validated_src = language_code(raw_src)
        except ValueError as exc:
            raise WebServiceError(
                t("Ngôn ngữ gốc đã lưu không hợp lệ: {language}", language=raw_src),
                status=422,
                code="invalid_source_language",
            ) from exc
        reading_language = _canonical_if_supported(validated_src)
    else:
        reading_language = _canonical_if_supported(version)

    purpose = read_edition_purpose(project, reading_language if version == "original" else version)
    return EditionContext(
        version=version,
        reading_language=reading_language,
        purpose=purpose,
        is_original=is_original,
        registered_editions=tuple(sorted(known)),
    )


def _read_edition_engine_preference(project: Project, version: str) -> str | None:
    cleaned = version.strip().lower().replace("_", "-")
    if not cleaned or cleaned == "original":
        return None
    override = project_editions.edition_tts_engine_override(project, cleaned)
    if override and override in TTS_ENGINES:
        return override
    return None


def _has_catalog_voices(cfg: TtsConfig, language: str, *, cache_path: Any) -> bool:
    try:
        discovered = discover_config_voices(cfg, language)
    except (OSError, ValueError):
        discovered = None
    if discovered:
        return True
    try:
        cached = load_cached_voices(cache_path, cfg, language)
    except (OSError, ValueError):
        cached = None
    return bool(cached)


def resolve_edition_tts_config(
    service: WebService,
    project: Project,
    ctx: EditionContext,
    *,
    installed_tts_fn: Callable[[str], dict[str, str]],
) -> TtsConfig:
    """Resolve the effective TtsConfig for one edition without mutating global machine settings."""
    engine_pref_lang = ctx.reading_language if ctx.version == "original" else ctx.version
    preferred_engine = _read_edition_engine_preference(project, engine_pref_lang)
    if preferred_engine is not None:
        return service.resolve_engine_tts_config(preferred_engine)

    active_cfg: TtsConfig | None = None
    active_error: Exception | None = None
    try:
        active_cfg = resolve_tts_config(
            service.machine,
            installed_tts_fn,
            omni_voice_dir=service.omni_voice_dir,
        )
    except (ValueError, OSError) as exc:
        active_error = exc

    base_lang = ctx.reading_language.split("-", 1)[0]
    if active_cfg is not None:
        if active_cfg.engine != "vieneu" or base_lang == "vi":
            return active_cfg
        if _has_catalog_voices(active_cfg, ctx.reading_language, cache_path=service.voice_cache_path):
            return active_cfg

    # Active engine is unavailable or Vietnamese-only for a non-Vietnamese edition:
    # check engines already assigned on this edition, then preferred configured engines.
    assigned_engines: list[str] = []
    if table_exists(project.db, "voices") and "engine" in table_columns(project.db, "voices"):
        for (raw_eng,) in project.db.execute(
            "SELECT DISTINCT engine FROM voices WHERE version=? ORDER BY engine",
            (ctx.version,),
        ):
            eng = str(raw_eng or "").strip().lower()
            if eng in TTS_ENGINES and eng not in assigned_engines:
                assigned_engines.append(eng)

    preferred_order = project_editions.preferred_engines_for_language(
        ctx.reading_language, purpose=ctx.purpose
    )
    candidate_order: list[str] = [*assigned_engines]
    for eng in (*preferred_order, *TTS_ENGINES):
        if eng in TTS_ENGINES and eng not in candidate_order and (active_cfg is None or eng != active_cfg.engine):
            candidate_order.append(eng)

    for eng in candidate_order:
        try:
            cand_cfg = service.resolve_engine_tts_config(eng)
        except (WebServiceError, ValueError, OSError):
            continue
        if eng in assigned_engines or _has_catalog_voices(
            cand_cfg, ctx.reading_language, cache_path=service.voice_cache_path
        ):
            return cand_cfg

    if active_cfg is not None:
        return active_cfg
    assert active_error is not None
    raise active_error


# ----------------------------------------------------------------------
# Commercial voice rights helper bridge (`speech.commercial_voices`)
# ----------------------------------------------------------------------


def check_voice_commercial_eligibility(
    engine: str,
    voice: Voice,
    language: str,
    *,
    purpose: str,
    tts_cfg: TtsConfig | None = None,
    catalog: Sequence[Voice] | None = None,
    engine_assessment: commercial_voices.CommercialEngineAssessment | None = None,
    model_identity: str = "",
) -> CommercialVoiceCheck:
    """Validate whether a catalog voice is eligible for the edition's purpose via `speech.commercial_voices`."""
    del language, model_identity
    if purpose != "commercial":
        return CommercialVoiceCheck(eligible=True, reason="", license_status="personal")

    assessment = commercial_voices.assess_commercial_voice(
        voice.id,
        engine=engine,
        config=tts_cfg,
        assessment=engine_assessment,
        catalog=catalog if catalog is not None else [voice],
    )
    return CommercialVoiceCheck(
        eligible=bool(assessment.eligible),
        reason="" if assessment.eligible else (assessment.reason or t(
            "Giọng '{voice_id}' ({engine}) chưa được xác minh quyền sử dụng thương mại cho bản dùng để bán.",
            voice_id=voice.id,
            engine=engine,
        )),
        license_status=str(assessment.status),
        details=assessment.to_dict(),
    )


def filter_voices_for_edition(
    engine: str,
    voices: Sequence[Voice],
    language: str,
    *,
    purpose: str,
    tts_cfg: TtsConfig | None = None,
    model_identity: str = "",
) -> tuple[list[Voice], dict[str, CommercialVoiceCheck]]:
    """Return (eligible_voices, checks_by_voice_id) for the requested edition purpose."""
    del model_identity
    if purpose != "commercial":
        return list(voices), {
            v.id: CommercialVoiceCheck(eligible=True, reason="", license_status="personal")
            for v in voices
        }

    filtered_voices, engine_assessment = commercial_voices.filter_commercial_voices(
        list(voices),
        engine=engine,
        config=tts_cfg,
    )
    eligible_ids = {v.id for v in filtered_voices}
    checks: dict[str, CommercialVoiceCheck] = {}
    for voice in voices:
        check = check_voice_commercial_eligibility(
            engine,
            voice,
            language,
            purpose=purpose,
            tts_cfg=tts_cfg,
            catalog=voices,
            engine_assessment=engine_assessment,
        )
        if check.eligible and voice.id not in eligible_ids:
            check = CommercialVoiceCheck(
                eligible=False,
                reason=engine_assessment.reason
                or t(
                    "Giọng '{voice_id}' ({engine}) không nằm trong danh sách giọng thương mại được phép.",
                    voice_id=voice.id,
                    engine=engine,
                ),
                license_status=str(engine_assessment.status),
                details=engine_assessment.to_dict(),
            )
        checks[voice.id] = check
    eligible_list = [v for v in voices if checks[v.id].eligible]
    return eligible_list, checks


# ----------------------------------------------------------------------
# Sentence translation inspection & optimistic edit revision
# ----------------------------------------------------------------------


def chapter_spans_cover_text(chapter: Chapter, spans: Sequence[Span]) -> bool:
    """Return True when spans cover chapter.text contiguously with at least one non-empty span."""
    if not spans:
        return False
    cursor = 0
    non_empty = 0
    for span in spans:
        if span.start != cursor or span.end <= span.start or span.end > len(chapter.text):
            return False
        cursor = span.end
        if span.text.strip():
            non_empty += 1
    return cursor == len(chapter.text) and non_empty > 0


def read_chapter_translation_rows(
    project: Project,
    chapter_id: int,
    language: str,
) -> dict[int, tuple[str | None, str | None, bool]]:
    """Return {span_id: (generated, edited, stale)} for one chapter and target language (read-only)."""
    if language == "original" or not table_exists(project.db, "translations"):
        return {}
    rows = project.db.execute(
        """SELECT t.span, t.generated, t.edited, t.stale
           FROM translations t
           JOIN spans s ON s.id = t.span
           WHERE s.chapter = ? AND t.language = ?""",
        (chapter_id, language),
    ).fetchall()
    return {
        int(span_id): (
            str(generated) if generated is not None else None,
            str(edited) if edited is not None else None,
            bool(stale),
        )
        for span_id, generated, edited, stale in rows
    }


def compute_sentence_edit_revision(
    active_run_number: int,
    chapter_id: int,
    span: Span,
    language: str,
    *,
    generated: str | None,
    edited: str | None,
    stale: bool,
) -> str:
    """Compute a deterministic optimistic concurrency token for one sentence in one edition & run."""
    source_digest = hashlib.sha256(span.text.encode("utf-8")).hexdigest()[:16]
    canonical = json.dumps(
        {
            "run": active_run_number,
            "chapter": chapter_id,
            "span": span.id,
            "lang": language,
            "start": span.start,
            "end": span.end,
            "src": source_digest,
            "role": span.role,
            "character": span.character_id,
            "speaker_id": span.speaker_id,
            "segment_type": span.segment_type,
            "pov_type": span.pov_type,
            "pov_character_id": span.pov_character_id,
            "generated": generated,
            "edited": edited,
            "stale": bool(stale),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


# ----------------------------------------------------------------------
# Single-voice persistence & per-edition voice revision
# ----------------------------------------------------------------------


def _single_voice_setting_key(version: str, engine: str) -> str:
    return f"single_voice:{version}:{engine}"


def read_single_voice_setting(project: Project, version: str, engine: str) -> dict[str, Any]:
    """Read single-voice mode metadata for one (edition, engine), defaulting to disabled."""
    raw = project.setting(_single_voice_setting_key(version, engine), "").strip()
    if raw.startswith("{"):
        try:
            parsed: Any = json.loads(raw)
        except ValueError:
            parsed = None
        if is_dict(parsed) and parsed.get("enabled") is True:
            voice_id = str(parsed.get("voice_id") or "").strip()
            model = str(parsed.get("model") or "").strip()
            if voice_id:
                return {
                    "enabled": True,
                    "voice_id": voice_id,
                    "model": model,
                }
    return {
        "enabled": False,
        "voice_id": "",
        "model": "",
    }


def write_single_voice_setting(
    project: Project,
    version: str,
    engine: str,
    *,
    enabled: bool,
    voice_id: str = "",
    model: str = "",
    reading_language: str = "",
) -> None:
    """Persist per-edition single-voice metadata inside the active or new script transaction."""
    payload: dict[str, Any] = {
        "enabled": bool(enabled),
        "voice_id": voice_id if enabled else "",
        "model": model if enabled else "",
        "language": version,
        "reading_language": reading_language,
        "engine": engine,
    }
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with project.script_transaction():
        project.db.executemany(
            "INSERT INTO settings(name,value) VALUES (?,?) "
            "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
            [
                (_single_voice_setting_key(version, engine), encoded),
                (f"single_voice:{version}", encoded),
            ],
        )


def clear_single_voice_setting(project: Project, version: str, engine: str) -> None:
    """Disable single-voice mode flag for one (edition, engine) if currently enabled."""
    current = read_single_voice_setting(project, version, engine)
    if not current["enabled"]:
        return
    write_single_voice_setting(project, version, engine, enabled=False)


def compute_edition_voice_revision(
    project: Project,
    active_run_number: int,
    version: str,
    engine: str,
    *,
    reading_language: str,
    purpose: str,
) -> str:
    """Compute a per-edition voice revision token covering assignments, locks, policy, purpose & single-voice."""
    assignments = project.voice_assignments(version, engine)
    try:
        allowed, share = voice_policy(project, engine, reading_language)
    except ValueError:
        allowed, share = None, False
    single = read_single_voice_setting(project, version, engine)
    canonical = json.dumps(
        {
            "run": active_run_number,
            "lang": version,
            "reading_lang": reading_language,
            "engine": engine,
            "purpose": purpose,
            "single_voice": single if single["enabled"] else None,
            "assignments": sorted(
                (role, model, voice, locked)
                for role, (model, voice, locked) in assignments.items()
            ),
            "whitelist": sorted(allowed) if allowed is not None else None,
            "share": bool(share),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def collect_all_book_voice_roles(project: Project, version: str, engine: str) -> list[str]:
    """Collect every valid system, character, prescan, and assigned role across the entire book."""
    roles: set[str] = set(ALLOWED_ROLE_SYSTEM)

    valid_char_ids: set[int] = set()
    if table_exists(project.db, "characters"):
        for (cid,) in project.db.execute("SELECT id FROM characters ORDER BY id"):
            valid_char_ids.add(int(cid))
            roles.add(f"character:{int(cid)}")

    for role_key in voice_roles(project, None):
        if role_key in ALLOWED_ROLE_SYSTEM:
            roles.add(role_key)
        elif role_key.startswith("character:") and role_key[10:].isdigit():
            if int(role_key[10:]) in valid_char_ids:
                roles.add(role_key)

    for role_key in project.voice_assignments(version, engine):
        if role_key in ALLOWED_ROLE_SYSTEM:
            roles.add(role_key)
        elif role_key.startswith("character:") and role_key[10:].isdigit():
            if int(role_key[10:]) in valid_char_ids:
                roles.add(role_key)

    if not is_legacy_schema(project.db, 9) and table_exists(project.db, "spans"):
        for (cid,) in project.db.execute(
            "SELECT DISTINCT character FROM spans WHERE character IS NOT NULL"
        ):
            if int(cid) in valid_char_ids:
                roles.add(f"character:{int(cid)}")

    return sorted(roles)


def archive_chapter_exports_best_effort(
    project: Project,
    chapter_id: int,
    version: str,
    *,
    reason: str = "sentence_edited",
) -> None:
    """Preserve any non-stale merged export referencing chapter_id as 'previous' before invalidation."""
    if version == "original":
        return
    edition_exports.archive_exports_for_chapter(
        project,
        chapter_id,
        version,
        reason=reason,
    )
