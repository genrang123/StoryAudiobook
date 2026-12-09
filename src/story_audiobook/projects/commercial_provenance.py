"""Project-level commercial usage mode, chapter voice provenance, and merged export manifests.

All check/assert functions are read-only safe (including on legacy SQLite schemas) and
fail closed on missing, malformed, stale, tampered, substituted, or unverified proofs.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
from typing import Any, BinaryIO

from ..json_types import is_dict, is_list
from ..speech.commercial_voices import (
    CommercialEngineAssessment,
    CommercialVoiceError,
    UNKNOWN_LICENSE_BASIS,
    USAGE_MODE_COMMERCIAL,
    USAGE_MODE_PERSONAL,
    UsageMode,
    assess_commercial_engine,
    assess_commercial_voice,
    normalize_usage_mode,
    verify_attestation_policy,
)
from .audio_integrity import (
    INVALID_AUDIO_DIGEST,
    hash_staged_file,
    is_valid_sha256,
    matches_audio_digest,
    open_regular_audio,
    parse_chapter_receipt,
    parse_receipt_digest_from_mapping,
)
from .store import (
    Chapter,
    Project,
    active_chapters_source,
    is_legacy_schema,
    language_code,
    table_columns,
    table_exists,
)

__all__ = [
    "CHAPTER_PROVENANCE_SCHEMA_VERSION",
    "CommercialCheckResult",
    "MERGED_MANIFEST_SCHEMA_VERSION",
    "USAGE_MODE_SETTING",
    "assert_chapter_commercial_eligible",
    "assert_merged_commercial_eligible",
    "assert_previous_export_commercial_eligible",
    "assert_voice_assignments_commercial_eligible",
    "build_chapter_voice_provenance",
    "chapter_provenance_key",
    "check_chapter_commercial_eligibility",
    "check_commercial_switch",
    "check_merged_commercial_eligibility",
    "check_previous_export_commercial_eligibility",
    "check_voice_assignments_commercial_eligibility",
    "is_commercial_project",
    "merged_manifest_key",
    "project_usage_mode",
    "read_chapter_voice_provenance",
    "read_merged_commercial_manifest",
    "record_merged_commercial_manifest",
    "save_chapter_voice_provenance",
    "set_project_usage_mode",
]

USAGE_MODE_SETTING = "usage_mode"
CHAPTER_PROVENANCE_SCHEMA_VERSION = 1
MERGED_MANIFEST_SCHEMA_VERSION = 1

_CHAPTER_PROVENANCE_KIND = "chapter_audio_provenance"
_MERGED_MANIFEST_KIND = "merged_audio_commercial_manifest"


def _empty_str_dict() -> dict[str, str]:
    return {}


def _empty_any_dict() -> dict[str, Any]:
    return {}


@dataclass(frozen=True)
class CommercialCheckResult:
    """Structured fail-closed outcome for chapter, merge, assignment, or mode-switch checks."""

    eligible: bool
    code: str
    reason: str
    used_voice_ids: tuple[str, ...] = ()
    ineligible_voices: Mapping[str, str] = field(default_factory=_empty_str_dict)
    blocked_chapters: tuple[int, ...] = ()
    blocked_roles: tuple[str, ...] = ()
    blocked_exports: tuple[str, ...] = ()
    details: Mapping[str, Any] = field(default_factory=_empty_any_dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "eligible": self.eligible,
            "code": self.code,
            "reason": self.reason,
            "used_voice_ids": list(self.used_voice_ids),
            "ineligible_voices": dict(self.ineligible_voices),
            "blocked_chapters": list(self.blocked_chapters),
            "blocked_roles": list(self.blocked_roles),
            "blocked_exports": list(self.blocked_exports),
            "details": dict(self.details),
        }


def _norm_version(version: str) -> str:
    clean = version.strip()
    if clean == "original":
        return "original"
    try:
        return language_code(clean)
    except ValueError as exc:
        raise CommercialVoiceError(
            f"Phiên bản ngôn ngữ không hợp lệ: {version!r}.",
            code="invalid_version",
            details={"version": version},
        ) from exc


def _norm_scope(scope: str) -> str:
    clean = scope.strip()
    if clean == "all":
        return "all"
    if clean.isdigit() and int(clean) > 0:
        return str(int(clean))
    raise CommercialVoiceError(
        f"Phạm vi xuất âm thanh không hợp lệ: {scope!r}.",
        code="invalid_scope",
        details={"scope": scope},
    )


def _canonical_digest(payload: Mapping[str, Any], *, exclude_key: str) -> str:
    body = {key: value for key, value in payload.items() if key != exclude_key}
    encoded = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def chapter_provenance_key(chapter_id: int, version: str) -> str:
    """Return the settings key storing chapter-level voice provenance attestation."""
    if type(chapter_id) is not int or chapter_id <= 0:
        raise CommercialVoiceError(
            f"Mã chương không hợp lệ: {chapter_id!r}.",
            code="invalid_chapter",
            details={"chapter_id": chapter_id},
        )
    return f"chapter_audio_provenance:{_norm_version(version)}:{chapter_id}"


def merged_manifest_key(version: str, scope: str) -> str:
    """Return the settings key storing merged-export commercial provenance manifest."""
    return f"audio_export_commercial:{_norm_version(version)}:{_norm_scope(scope)}"


def _default_merged_path(project: Project, version: str, scope: str) -> Path:
    norm_ver = _norm_version(version)
    norm_scope = _norm_scope(scope)
    audio_dir = project.audio_path(1, norm_ver).parent
    filename = "toan-bo.mp3" if norm_scope == "all" else f"tap-{int(norm_scope):04d}.mp3"
    return audio_dir / filename


def project_usage_mode(project: Project, version: str | None = None) -> UsageMode:
    """Return effective usage mode ('personal' or 'commercial') for *project* (and optional edition *version*).

    Checks per-edition ``edition_purpose:<lang>`` / ``edition:<lang>:purpose`` first when present,
    then project-level ``usage_mode`` / ``edition_purpose``, defaulting to ``'personal'``.
    Fails closed (raises :class:`CommercialVoiceError`) on malformed mode strings.
    """
    eff_ver = version if version is not None else (project.setting("target_language", "") or "")
    norm_lang = ""
    if eff_ver and eff_ver.strip().lower() != "original":
        try:
            norm_lang = language_code(eff_ver).split("-", 1)[0]
        except ValueError:
            norm_lang = ""

    if norm_lang:
        for key in (f"edition_purpose:{norm_lang}", f"edition:{norm_lang}:purpose"):
            raw_ed = project.setting(key, "")
            if raw_ed.strip():
                return normalize_usage_mode(raw_ed, default=USAGE_MODE_PERSONAL)

    for key in (USAGE_MODE_SETTING, "edition_purpose"):
        raw = project.setting(key, "")
        if raw.strip():
            return normalize_usage_mode(raw, default=USAGE_MODE_PERSONAL)
    return USAGE_MODE_PERSONAL


def is_commercial_project(project: Project, version: str | None = None) -> bool:
    """Return True iff the project (or edition *version*) is in commercial mode."""
    return project_usage_mode(project, version=version) == USAGE_MODE_COMMERCIAL


def _extract_string_list(value: object) -> list[str] | None:
    if not is_list(value):
        return None
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            return None
        out.append(item.strip())
    return out


def _extract_role_voices(value: object) -> dict[str, list[str]] | None:
    if value is None:
        return {}
    if not is_dict(value):
        return None
    out: dict[str, list[str]] = {}
    for role, raw_ids in value.items():
        if not isinstance(role, str) or not role.strip():
            return None
        vids = _extract_string_list(raw_ids)
        if vids is None:
            return None
        out[role.strip()] = sorted(set(vids))
    return out


def build_chapter_voice_provenance(
    *,
    chapter_id: int,
    version: str,
    audio_fingerprint: str,
    file_sha256: str,
    file_size: int,
    file_mtime_ns: int,
    used_voice_ids: Iterable[str],
    role_voices: Mapping[str, Iterable[str]] | None = None,
    clip_count: int = 0,
    assessment: CommercialEngineAssessment | None = None,
    engine: str = "",
    device: str = "",
    model_identity: str = "",
) -> dict[str, Any]:
    """Build a digest-bound chapter voice provenance attestation payload."""
    if type(chapter_id) is not int or chapter_id <= 0:
        raise ValueError(f"Invalid chapter_id: {chapter_id!r}")
    norm_ver = _norm_version(version)
    if not audio_fingerprint.strip():
        raise ValueError("audio_fingerprint must be non-empty")
    if not is_valid_sha256(file_sha256):
        raise ValueError("file_sha256 must be a valid lowercase 64-hex SHA-256 digest")

    eff_engine = (assessment.engine if assessment is not None else engine).strip().lower()
    eff_device = (assessment.device if assessment is not None else device).strip().lower()
    eff_identity = (assessment.model_identity if assessment is not None and assessment.model_identity else model_identity).strip()
    eff_asset_digest = assessment.asset_digest if assessment is not None else ""
    eff_license_basis = assessment.license_basis if assessment is not None else UNKNOWN_LICENSE_BASIS
    eff_overridden = sorted(assessment.overridden_voice_ids) if assessment is not None else []
    eff_evidence = dict(assessment.evidence) if assessment is not None else {}

    normalized_roles: dict[str, list[str]] = {}
    voice_set: set[str] = {
        vid.strip()
        for vid in used_voice_ids
        if vid.strip()
    }
    if role_voices is not None:
        for role, vids in sorted(role_voices.items()):
            clean_role = str(role).strip()
            clean_vids = sorted({v.strip() for v in vids if v.strip()})
            if clean_role and clean_vids:
                normalized_roles[clean_role] = clean_vids
                voice_set.update(clean_vids)
    sorted_voices = sorted(voice_set)

    policy_ok, policy_status, policy_reason, ineligible_voices = verify_attestation_policy(
        engine=eff_engine,
        device=eff_device,
        model_identity=eff_identity,
        asset_digest=eff_asset_digest,
        license_basis=eff_license_basis,
        used_voice_ids=sorted_voices,
        overridden_voice_ids=eff_overridden,
        evidence=eff_evidence,
    )
    if assessment is not None and not assessment.eligible:
        policy_ok = False
        policy_status = assessment.status
        policy_reason = assessment.reason

    payload: dict[str, Any] = {
        "schema_version": CHAPTER_PROVENANCE_SCHEMA_VERSION,
        "kind": _CHAPTER_PROVENANCE_KIND,
        "chapter_id": int(chapter_id),
        "version": norm_ver,
        "audio_fingerprint": audio_fingerprint.strip(),
        "file_sha256": file_sha256,
        "file_size": int(file_size),
        "file_mtime_ns": int(file_mtime_ns),
        "engine": eff_engine,
        "device": eff_device,
        "model_identity": eff_identity,
        "asset_digest": eff_asset_digest,
        "license_basis": eff_license_basis,
        "used_voice_ids": sorted_voices,
        "role_voices": normalized_roles,
        "overridden_voice_ids": eff_overridden,
        "clip_count": max(0, int(clip_count)),
        "eligible": bool(policy_ok),
        "status": policy_status if policy_ok else (policy_status or "unverified_assets"),
        "reason": policy_reason,
        "ineligible_voices": ineligible_voices,
        "evidence": eff_evidence,
    }
    payload["attestation_digest"] = _canonical_digest(payload, exclude_key="attestation_digest")
    return payload


def read_chapter_voice_provenance(project: Project, chapter_id: int, version: str) -> dict[str, Any] | None:
    """Read raw persisted chapter voice provenance dict, or None if absent/malformed."""
    try:
        key = chapter_provenance_key(chapter_id, version)
    except CommercialVoiceError:
        return None
    raw = project.setting(key, "")
    if not raw:
        return None
    try:
        parsed: Any = json.loads(raw)
    except ValueError:
        return None
    return parsed if is_dict(parsed) else None


def save_chapter_voice_provenance(
    project: Project,
    chapter_id: int,
    version: str,
    provenance: Mapping[str, Any] | None,
) -> None:
    """Persist or clear chapter voice provenance attestation in project settings."""
    key = chapter_provenance_key(chapter_id, version)
    with project.script_transaction():
        if provenance is None:
            project.db.execute("DELETE FROM settings WHERE name=?", (key,))
        else:
            encoded = json.dumps(dict(provenance), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            project.db.execute(
                "INSERT INTO settings(name,value) VALUES (?,?) "
                "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
                (key, encoded),
            )


def _validate_chapter_provenance_structure(
    raw_dict: dict[str, Any],
    *,
    chapter_id: int,
    version: str,
) -> tuple[bool, str, str, dict[str, Any]]:
    if raw_dict.get("schema_version") != CHAPTER_PROVENANCE_SCHEMA_VERSION or raw_dict.get("kind") != _CHAPTER_PROVENANCE_KIND:
        return False, "malformed_commercial_provenance", "Định dạng chứng nhận giọng đọc chương không hợp lệ.", {}
    recorded_digest = raw_dict.get("attestation_digest")
    if not is_valid_sha256(recorded_digest):
        return False, "malformed_commercial_provenance", "Thiếu mã băm toàn vẹn trong chứng nhận giọng đọc chương.", {}
    expected_digest = _canonical_digest(raw_dict, exclude_key="attestation_digest")
    if not hmac.compare_digest(recorded_digest, expected_digest):
        return (
            False,
            "tampered_commercial_provenance",
            "Chứng nhận giọng đọc chương không khớp mã băm toàn vẹn (nghi ngờ bị chỉnh sửa).",
            {},
        )
    if type(raw_dict.get("chapter_id")) is not int or raw_dict.get("chapter_id") != chapter_id:
        return (
            False,
            "provenance_scope_mismatch",
            "Chứng nhận giọng đọc không khớp mã chương được yêu cầu.",
            {},
        )
    if raw_dict.get("version") != version:
        return (
            False,
            "provenance_scope_mismatch",
            "Chứng nhận giọng đọc không khớp phiên bản ngôn ngữ được yêu cầu.",
            {},
        )
    fp = raw_dict.get("audio_fingerprint")
    file_sha = raw_dict.get("file_sha256")
    engine = raw_dict.get("engine")
    device = raw_dict.get("device")
    ident = raw_dict.get("model_identity")
    asset_digest = raw_dict.get("asset_digest")
    license_basis = raw_dict.get("license_basis")
    used_voices = _extract_string_list(raw_dict.get("used_voice_ids"))
    overridden_raw = raw_dict.get("overridden_voice_ids", [])
    overridden = _extract_string_list(overridden_raw) if overridden_raw != [] else []
    role_voices = _extract_role_voices(raw_dict.get("role_voices"))
    evidence = raw_dict.get("evidence", {})
    if (
        not isinstance(fp, str)
        or not fp.strip()
        or not is_valid_sha256(file_sha)
        or not isinstance(engine, str)
        or not isinstance(device, str)
        or not isinstance(ident, str)
        or not isinstance(asset_digest, str)
        or not isinstance(license_basis, str)
        or used_voices is None
        or overridden is None
        or role_voices is None
        or not is_dict(evidence)
    ):
        return False, "malformed_commercial_provenance", "Nội dung chứng nhận giọng đọc chương bị thiếu hoặc sai kiểu.", {}

    used_set = set(used_voices)
    for r_voices in role_voices.values():
        if any(vid not in used_set for vid in r_voices):
            return (
                False,
                "tampered_commercial_provenance",
                "Danh sách giọng theo vai trong chứng nhận không nhất quán với danh sách giọng đã dùng.",
                {},
            )

    return (
        True,
        "ok",
        "",
        {
            "audio_fingerprint": fp,
            "file_sha256": file_sha,
            "engine": engine,
            "device": device,
            "model_identity": ident,
            "asset_digest": asset_digest,
            "license_basis": license_basis,
            "used_voice_ids": sorted(used_set),
            "overridden_voice_ids": sorted(set(overridden)),
            "role_voices": role_voices,
            "evidence": evidence,
            "attestation_digest": recorded_digest,
        },
    )


def check_chapter_commercial_eligibility(
    project: Project,
    chapter_id: int,
    version: str,
    *,
    file_handle: BinaryIO | None = None,
    file_path: Path | None = None,
    expected_fingerprint: str | None = None,
    expected_sha256: str | None = None,
    expected_used_voice_ids: Iterable[str] | None = None,
    verify_file_digest: bool = True,
    require_current: bool = True,
) -> CommercialCheckResult:
    """Verify commercial eligibility and cryptographic provenance of one chapter's audio (read-only, fail-closed)."""
    try:
        key = chapter_provenance_key(chapter_id, version)
        norm_ver = _norm_version(version)
    except CommercialVoiceError as exc:
        return CommercialCheckResult(
            eligible=False,
            code=exc.code,
            reason=str(exc),
            blocked_chapters=(chapter_id,) if type(chapter_id) is int and chapter_id > 0 else (),
            details=exc.details,
        )

    raw_text = project.setting(key, "")
    if not raw_text:
        return CommercialCheckResult(
            eligible=False,
            code="missing_commercial_provenance",
            reason=(
                f"Chương {chapter_id} chưa có chứng nhận nguồn gốc giọng đọc thương mại "
                "(bản cũ hoặc chưa được tạo lại với xác minh)."
            ),
            blocked_chapters=(chapter_id,),
            details={"chapter_id": chapter_id, "version": norm_ver},
        )
    try:
        parsed_any: Any = json.loads(raw_text)
    except ValueError:
        return CommercialCheckResult(
            eligible=False,
            code="malformed_commercial_provenance",
            reason=f"Chứng nhận giọng đọc chương {chapter_id} bị hỏng JSON.",
            blocked_chapters=(chapter_id,),
        )
    if not is_dict(parsed_any):
        return CommercialCheckResult(
            eligible=False,
            code="malformed_commercial_provenance",
            reason=f"Chứng nhận giọng đọc chương {chapter_id} không phải đối tượng JSON.",
            blocked_chapters=(chapter_id,),
        )

    ok_struct, struct_code, struct_reason, clean = _validate_chapter_provenance_structure(
        parsed_any,
        chapter_id=chapter_id,
        version=norm_ver,
    )
    if not ok_struct:
        return CommercialCheckResult(
            eligible=False,
            code=struct_code,
            reason=f"Chương {chapter_id}: {struct_reason}",
            blocked_chapters=(chapter_id,),
            details={"chapter_id": chapter_id, "version": norm_ver},
        )

    prov_fp = str(clean["audio_fingerprint"])
    prov_sha = str(clean["file_sha256"])
    used_voices: list[str] = list(clean["used_voice_ids"])

    if expected_fingerprint is not None and prov_fp != expected_fingerprint:
        return CommercialCheckResult(
            eligible=False,
            code="provenance_fingerprint_mismatch",
            reason=f"Chương {chapter_id}: chứng nhận giọng đọc không khớp dấu vân tay công thức hiện hành.",
            used_voice_ids=tuple(used_voices),
            blocked_chapters=(chapter_id,),
            details={"expected_fingerprint": expected_fingerprint, "attested_fingerprint": prov_fp},
        )

    if table_exists(project.db, "audio"):
        row = project.db.execute(
            "SELECT fingerprint, current FROM audio WHERE chapter=? AND version=?",
            (chapter_id, norm_ver),
        ).fetchone()
        if row is not None:
            stored_fp = str(row[0] or "")
            is_current = bool(row[1])
            if stored_fp != prov_fp:
                return CommercialCheckResult(
                    eligible=False,
                    code="provenance_fingerprint_mismatch",
                    reason=f"Chương {chapter_id}: dấu vân tay audio trong CSDL không khớp chứng nhận giọng đọc.",
                    used_voice_ids=tuple(used_voices),
                    blocked_chapters=(chapter_id,),
                    details={"stored_fingerprint": stored_fp, "attested_fingerprint": prov_fp},
                )
            if require_current and not is_current:
                return CommercialCheckResult(
                    eligible=False,
                    code="stale_chapter_audio",
                    reason=f"Chương {chapter_id}: âm thanh hiện không ở trạng thái hiện hành.",
                    used_voice_ids=tuple(used_voices),
                    blocked_chapters=(chapter_id,),
                )
        elif require_current:
            return CommercialCheckResult(
                eligible=False,
                code="missing_audio_record",
                reason=f"Chương {chapter_id}: không tìm thấy bản ghi âm thanh hiện hành trong CSDL.",
                used_voice_ids=tuple(used_voices),
                blocked_chapters=(chapter_id,),
            )

    if expected_sha256 is not None:
        if not is_valid_sha256(expected_sha256) or not hmac.compare_digest(prov_sha, expected_sha256):
            return CommercialCheckResult(
                eligible=False,
                code="provenance_digest_mismatch",
                reason=f"Chương {chapter_id}: mã băm SHA-256 của tệp MP3 không khớp chứng nhận giọng đọc.",
                used_voice_ids=tuple(used_voices),
                blocked_chapters=(chapter_id,),
                details={"expected_sha256": expected_sha256, "attested_sha256": prov_sha},
            )

    raw_receipt = project.setting(f"chapter_audio_receipt:{norm_ver}:{chapter_id}", "")
    if raw_receipt:
        parsed_receipt = parse_chapter_receipt(raw_receipt)
        if (
            parsed_receipt is None
            or parsed_receipt.stale
            or parsed_receipt.fingerprint != prov_fp
            or not hmac.compare_digest(parsed_receipt.sha256, prov_sha)
        ):
            return CommercialCheckResult(
                eligible=False,
                code="receipt_provenance_mismatch",
                reason=f"Chương {chapter_id}: biên nhận tệp MP3 không khớp hoặc đã cũ so với chứng nhận giọng đọc.",
                used_voice_ids=tuple(used_voices),
                blocked_chapters=(chapter_id,),
            )

    if expected_used_voice_ids is not None:
        expected_set = {v.strip() for v in expected_used_voice_ids if v.strip()}
        if expected_set != set(used_voices):
            return CommercialCheckResult(
                eligible=False,
                code="provenance_voice_mismatch",
                reason=f"Chương {chapter_id}: tập giọng thực tế trong chứng nhận không khớp danh sách giọng dự kiến.",
                used_voice_ids=tuple(used_voices),
                blocked_chapters=(chapter_id,),
                details={"expected_voice_ids": sorted(expected_set), "attested_voice_ids": used_voices},
            )

    policy_ok, policy_status, policy_reason, ineligible_voices = verify_attestation_policy(
        engine=str(clean["engine"]),
        device=str(clean["device"]),
        model_identity=str(clean["model_identity"]),
        asset_digest=str(clean["asset_digest"]),
        license_basis=str(clean["license_basis"]),
        used_voice_ids=used_voices,
        overridden_voice_ids=list(clean["overridden_voice_ids"]),
        evidence=clean["evidence"],
    )
    if not policy_ok:
        blocked_roles = tuple(
            sorted(
                role
                for role, r_vids in clean["role_voices"].items()
                if any(v in ineligible_voices for v in r_vids)
            )
        )
        return CommercialCheckResult(
            eligible=False,
            code=policy_status,
            reason=f"Chương {chapter_id}: {policy_reason}",
            used_voice_ids=tuple(used_voices),
            ineligible_voices=ineligible_voices,
            blocked_chapters=(chapter_id,),
            blocked_roles=blocked_roles,
            details={
                "chapter_id": chapter_id,
                "engine": clean["engine"],
                "device": clean["device"],
                "model_identity": clean["model_identity"],
                "role_voices": clean["role_voices"],
            },
        )

    if verify_file_digest:
        if file_handle is not None:
            digest_ok = matches_audio_digest(file_handle, prov_sha)
        else:
            target = file_path if file_path is not None else project.audio_path(chapter_id, norm_ver)
            try:
                with open_regular_audio(target) as handle:
                    digest_ok = matches_audio_digest(handle, prov_sha)
            except OSError:
                digest_ok = False
        if not digest_ok:
            return CommercialCheckResult(
                eligible=False,
                code="audio_file_digest_mismatch",
                reason=(
                    f"Chương {chapter_id}: tệp MP3 trên đĩa bị thiếu, không hợp lệ hoặc đã bị thay đổi "
                    "so với mã băm SHA-256 trong chứng nhận thương mại."
                ),
                used_voice_ids=tuple(used_voices),
                blocked_chapters=(chapter_id,),
                details={"chapter_id": chapter_id, "attested_sha256": prov_sha},
            )

    return CommercialCheckResult(
        eligible=True,
        code="eligible",
        reason=f"Chương {chapter_id} đã được xác minh đủ điều kiện xuất thương mại.",
        used_voice_ids=tuple(used_voices),
        details={
            "chapter_id": chapter_id,
            "version": norm_ver,
            "audio_fingerprint": prov_fp,
            "file_sha256": prov_sha,
            "engine": clean["engine"],
            "device": clean["device"],
            "model_identity": clean["model_identity"],
            "asset_digest": clean["asset_digest"],
            "license_basis": clean["license_basis"],
            "attestation_digest": clean["attestation_digest"],
            "role_voices": clean["role_voices"],
        },
    )


def assert_chapter_commercial_eligible(
    project: Project,
    chapter_id: int,
    version: str,
    *,
    file_handle: BinaryIO | None = None,
    file_path: Path | None = None,
    expected_fingerprint: str | None = None,
    expected_sha256: str | None = None,
    expected_used_voice_ids: Iterable[str] | None = None,
    verify_file_digest: bool = True,
    require_current: bool = True,
    only_if_commercial: bool = False,
) -> CommercialCheckResult:
    """Assert chapter audio is commercially eligible; raise :class:`CommercialVoiceError` otherwise."""
    if only_if_commercial and not is_commercial_project(project, version=version):
        return CommercialCheckResult(
            eligible=True,
            code="personal_mode",
            reason="Dự án đang ở chế độ cá nhân.",
        )
    result = check_chapter_commercial_eligibility(
        project,
        chapter_id,
        version,
        file_handle=file_handle,
        file_path=file_path,
        expected_fingerprint=expected_fingerprint,
        expected_sha256=expected_sha256,
        expected_used_voice_ids=expected_used_voice_ids,
        verify_file_digest=verify_file_digest,
        require_current=require_current,
    )
    if not result.eligible:
        raise CommercialVoiceError(result.reason, code=result.code, details=result.to_dict())
    return result


def record_merged_commercial_manifest(
    project: Project,
    chapters: Sequence[Chapter],
    version: str,
    volume_id: int | None,
    *,
    file_path: Path | None = None,
    file_sha256: str | None = None,
    file_size: int | None = None,
    file_mtime_ns: int | None = None,
    verify_chapter_files: bool = True,
) -> dict[str, Any]:
    """Build and persist a digest-bound merged commercial provenance manifest for a merged export."""
    norm_ver = _norm_version(version)
    scope = "all" if volume_id is None else str(int(volume_id))
    norm_scope = _norm_scope(scope)
    target = file_path if file_path is not None else _default_merged_path(project, norm_ver, norm_scope)

    receipt_raw = project.setting(f"audio_export:{norm_ver}:{norm_scope}", "")
    receipt_dict: dict[str, Any] = {}
    if receipt_raw:
        try:
            parsed: Any = json.loads(receipt_raw)
            if is_dict(parsed):
                receipt_dict = parsed
        except ValueError:
            receipt_dict = {}

    eff_sha = file_sha256
    eff_size = file_size
    eff_mtime = file_mtime_ns
    if eff_sha is None:
        raw_sha = receipt_dict.get("sha256")
        if is_valid_sha256(raw_sha):
            eff_sha = raw_sha
    raw_file = receipt_dict.get("file")
    if (eff_size is None or eff_mtime is None) and is_list(raw_file) and len(raw_file) == 2:
        if type(raw_file[0]) is int and type(raw_file[1]) is int:
            eff_size = int(raw_file[0])
            eff_mtime = int(raw_file[1])
    if eff_sha is None or eff_size is None or eff_mtime is None:
        digest, st = hash_staged_file(target)
        eff_sha = digest
        eff_size = int(st.st_size)
        eff_mtime = int(st.st_mtime_ns)

    receipt_fp_by_chapter: dict[int, str] = {}
    raw_receipt_chapters = receipt_dict.get("chapters")
    if is_list(raw_receipt_chapters):
        for row in raw_receipt_chapters:
            if is_list(row) and len(row) == 2 and type(row[0]) is int and isinstance(row[1], str):
                receipt_fp_by_chapter[row[0]] = row[1]

    chapter_ids = [ch.id for ch in chapters]
    db_fp_by_chapter: dict[int, str] = {}
    if chapter_ids and table_exists(project.db, "audio"):
        for offset in range(0, len(chapter_ids), 900):
            chunk = chapter_ids[offset : offset + 900]
            placeholders = ",".join("?" * len(chunk))
            for cid, fp in project.db.execute(
                f"SELECT chapter, fingerprint FROM audio WHERE version=? AND chapter IN ({placeholders})",
                (norm_ver, *chunk),
            ):
                db_fp_by_chapter[int(cid)] = str(fp)

    chapter_entries: list[dict[str, Any]] = []
    all_voices: set[str] = set()
    all_engines: set[str] = set()
    all_eligible = bool(chapters)
    first_ineligible_code = ""
    first_ineligible_reason = ""

    for ch in chapters:
        fp = receipt_fp_by_chapter.get(ch.id) or db_fp_by_chapter.get(ch.id, "")
        ch_check = check_chapter_commercial_eligibility(
            project,
            ch.id,
            norm_ver,
            expected_fingerprint=fp or None,
            verify_file_digest=verify_chapter_files,
            require_current=False,
        )
        raw_prov = read_chapter_voice_provenance(project, ch.id, norm_ver) or {}
        used_ids = sorted(set(ch_check.used_voice_ids))
        all_voices.update(used_ids)
        eng = str(raw_prov.get("engine", "") or "").strip().lower()
        if eng:
            all_engines.add(eng)
        if not ch_check.eligible:
            all_eligible = False
            if not first_ineligible_code:
                first_ineligible_code = ch_check.code
                first_ineligible_reason = ch_check.reason
        overridden_raw = raw_prov.get("overridden_voice_ids", [])
        overridden_list = _extract_string_list(overridden_raw) or []
        chapter_entries.append({
            "chapter_id": int(ch.id),
            "audio_fingerprint": fp,
            "file_sha256": str(raw_prov.get("file_sha256", "") or ""),
            "engine": eng,
            "device": str(raw_prov.get("device", "") or "").strip().lower(),
            "model_identity": str(raw_prov.get("model_identity", "") or "").strip(),
            "asset_digest": str(raw_prov.get("asset_digest", "") or "").strip(),
            "license_basis": str(raw_prov.get("license_basis", UNKNOWN_LICENSE_BASIS) or UNKNOWN_LICENSE_BASIS),
            "used_voice_ids": used_ids,
            "overridden_voice_ids": sorted(set(overridden_list)),
            "attestation_digest": str(raw_prov.get("attestation_digest", "") or ""),
            "eligible": bool(ch_check.eligible),
            "status": ch_check.code,
            "reason": ch_check.reason,
        })

    manifest: dict[str, Any] = {
        "schema_version": MERGED_MANIFEST_SCHEMA_VERSION,
        "kind": _MERGED_MANIFEST_KIND,
        "scope": norm_scope,
        "version": norm_ver,
        "file_sha256": eff_sha,
        "file_size": int(eff_size),
        "file_mtime_ns": int(eff_mtime),
        "chapters": chapter_entries,
        "used_voice_ids": sorted(all_voices),
        "engines": sorted(all_engines),
        "eligible": bool(all_eligible),
        "status": "eligible" if all_eligible else (first_ineligible_code or "missing_commercial_provenance"),
        "reason": (
            f"Tệp MP3 ghép ({len(chapter_entries)} chương) đã được xác minh đủ điều kiện xuất thương mại."
            if all_eligible
            else (first_ineligible_reason or "Tệp MP3 ghép có chương chưa được xác minh thương mại.")
        ),
    }
    manifest["manifest_digest"] = _canonical_digest(manifest, exclude_key="manifest_digest")
    key = merged_manifest_key(norm_ver, norm_scope)
    project.set_setting(key, json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return manifest


def read_merged_commercial_manifest(project: Project, version: str, scope: str) -> dict[str, Any] | None:
    """Read raw persisted merged commercial manifest dict, or None if absent/malformed."""
    try:
        key = merged_manifest_key(version, scope)
    except CommercialVoiceError:
        return None
    raw = project.setting(key, "")
    if not raw:
        return None
    try:
        parsed: Any = json.loads(raw)
    except ValueError:
        return None
    return parsed if is_dict(parsed) else None


def check_merged_commercial_eligibility(
    project: Project,
    version: str,
    scope: str,
    *,
    file_handle: BinaryIO | None = None,
    file_path: Path | None = None,
    expected_sha256: str | None = None,
    expected_chapters: Sequence[int] | None = None,
    expected_fingerprints: Mapping[int, str | None] | None = None,
    verify_file_digest: bool = True,
    verify_constituent_chapters: bool = True,
    require_current_receipt: bool = True,
) -> CommercialCheckResult:
    """Verify commercial eligibility and cryptographic manifest of a merged export (read-only, fail-closed)."""
    try:
        norm_ver = _norm_version(version)
        norm_scope = _norm_scope(scope)
        key = merged_manifest_key(norm_ver, norm_scope)
    except CommercialVoiceError as exc:
        return CommercialCheckResult(
            eligible=False,
            code=exc.code,
            reason=str(exc),
            blocked_exports=(str(scope),),
            details=exc.details,
        )

    raw_text = project.setting(key, "")
    if not raw_text:
        return CommercialCheckResult(
            eligible=False,
            code="missing_commercial_manifest",
            reason=(
                f"Bản xuất ghép ({norm_scope}) chưa có bản kê khai nguồn gốc giọng đọc thương mại "
                "(bản cũ hoặc chưa ghép lại với xác minh)."
            ),
            blocked_exports=(norm_scope,),
            details={"scope": norm_scope, "version": norm_ver},
        )
    try:
        manifest: Any = json.loads(raw_text)
    except ValueError:
        return CommercialCheckResult(
            eligible=False,
            code="malformed_commercial_manifest",
            reason=f"Bản kê khai thương mại của bản xuất ghép ({norm_scope}) bị hỏng JSON.",
            blocked_exports=(norm_scope,),
        )
    if (
        not is_dict(manifest)
        or manifest.get("schema_version") != MERGED_MANIFEST_SCHEMA_VERSION
        or manifest.get("kind") != _MERGED_MANIFEST_KIND
    ):
        return CommercialCheckResult(
            eligible=False,
            code="malformed_commercial_manifest",
            reason=f"Định dạng bản kê khai thương mại của bản xuất ghép ({norm_scope}) không hợp lệ.",
            blocked_exports=(norm_scope,),
        )

    recorded_digest = manifest.get("manifest_digest")
    if not is_valid_sha256(recorded_digest):
        return CommercialCheckResult(
            eligible=False,
            code="malformed_commercial_manifest",
            reason=f"Bản kê khai thương mại ({norm_scope}) thiếu mã băm toàn vẹn.",
            blocked_exports=(norm_scope,),
        )
    if not hmac.compare_digest(recorded_digest, _canonical_digest(manifest, exclude_key="manifest_digest")):
        return CommercialCheckResult(
            eligible=False,
            code="tampered_commercial_manifest",
            reason=f"Bản kê khai thương mại ({norm_scope}) không khớp mã băm toàn vẹn (nghi ngờ bị chỉnh sửa).",
            blocked_exports=(norm_scope,),
        )
    if manifest.get("scope") != norm_scope or manifest.get("version") != norm_ver:
        return CommercialCheckResult(
            eligible=False,
            code="manifest_scope_mismatch",
            reason=f"Bản kê khai thương mại không khớp phạm vi ({norm_scope}) hoặc ngôn ngữ ({norm_ver}).",
            blocked_exports=(norm_scope,),
        )

    manifest_sha = manifest.get("file_sha256")
    if not is_valid_sha256(manifest_sha):
        return CommercialCheckResult(
            eligible=False,
            code="malformed_commercial_manifest",
            reason=f"Bản kê khai thương mại ({norm_scope}) thiếu mã băm SHA-256 hợp lệ của tệp MP3 ghép.",
            blocked_exports=(norm_scope,),
        )
    if expected_sha256 is not None:
        if not is_valid_sha256(expected_sha256) or not hmac.compare_digest(manifest_sha, expected_sha256):
            return CommercialCheckResult(
                eligible=False,
                code="manifest_digest_mismatch",
                reason=f"Mã băm SHA-256 của bản xuất ghép ({norm_scope}) không khớp bản kê khai thương mại.",
                blocked_exports=(norm_scope,),
            )

    raw_chapters = manifest.get("chapters")
    declared_used_voices = _extract_string_list(manifest.get("used_voice_ids"))
    if not is_list(raw_chapters) or not raw_chapters or declared_used_voices is None:
        return CommercialCheckResult(
            eligible=False,
            code="malformed_commercial_manifest",
            reason=f"Bản kê khai thương mại ({norm_scope}) thiếu danh sách chương hoặc danh sách giọng đọc.",
            blocked_exports=(norm_scope,),
        )

    # Cross-check against persisted audio_export receipt.
    receipt_raw = project.setting(f"audio_export:{norm_ver}:{norm_scope}", "")
    if not receipt_raw:
        return CommercialCheckResult(
            eligible=False,
            code="missing_merged_receipt",
            reason=f"Không tìm thấy biên nhận xuất ghép ({norm_scope}) để đối chiếu bản kê khai thương mại.",
            blocked_exports=(norm_scope,),
        )
    try:
        receipt_dict: Any = json.loads(receipt_raw)
    except ValueError:
        return CommercialCheckResult(
            eligible=False,
            code="malformed_merged_receipt",
            reason=f"Biên nhận xuất ghép ({norm_scope}) bị hỏng JSON.",
            blocked_exports=(norm_scope,),
        )
    if not is_dict(receipt_dict):
        return CommercialCheckResult(
            eligible=False,
            code="malformed_merged_receipt",
            reason=f"Biên nhận xuất ghép ({norm_scope}) không hợp lệ.",
            blocked_exports=(norm_scope,),
        )
    if require_current_receipt and receipt_dict.get("stale") is True:
        return CommercialCheckResult(
            eligible=False,
            code="stale_merged_export",
            reason=f"Bản xuất ghép ({norm_scope}) đã cũ hoặc bị đánh dấu không còn hiệu lực.",
            blocked_exports=(norm_scope,),
        )
    receipt_digest = parse_receipt_digest_from_mapping(receipt_dict)
    if receipt_digest is None or receipt_digest == INVALID_AUDIO_DIGEST:
        return CommercialCheckResult(
            eligible=False,
            code="missing_merged_digest",
            reason=f"Biên nhận xuất ghép ({norm_scope}) là bản cũ không có mã băm SHA-256 nên không được xác minh thương mại.",
            blocked_exports=(norm_scope,),
        )
    if not hmac.compare_digest(receipt_digest, manifest_sha):
        return CommercialCheckResult(
            eligible=False,
            code="manifest_digest_mismatch",
            reason=f"Biên nhận xuất ghép ({norm_scope}) không khớp mã băm SHA-256 trong bản kê khai thương mại.",
            blocked_exports=(norm_scope,),
        )

    receipt_chapters_raw = receipt_dict.get("chapters")
    if not is_list(receipt_chapters_raw) or not receipt_chapters_raw:
        return CommercialCheckResult(
            eligible=False,
            code="malformed_merged_receipt",
            reason=f"Biên nhận xuất ghép ({norm_scope}) không có danh sách chương hợp lệ.",
            blocked_exports=(norm_scope,),
        )
    receipt_pairs: list[tuple[int, str]] = []
    for row in receipt_chapters_raw:
        if not is_list(row) or len(row) != 2 or type(row[0]) is not int or not isinstance(row[1], str):
            return CommercialCheckResult(
                eligible=False,
                code="malformed_merged_receipt",
                reason=f"Biên nhận xuất ghép ({norm_scope}) có mục chương sai định dạng.",
                blocked_exports=(norm_scope,),
            )
        receipt_pairs.append((row[0], row[1]))

    if expected_chapters is not None and [cid for cid, _ in receipt_pairs] != list(expected_chapters):
        return CommercialCheckResult(
            eligible=False,
            code="manifest_chapters_mismatch",
            reason=f"Danh sách chương trong bản xuất ghép ({norm_scope}) không khớp phạm vi hiện tại.",
            blocked_exports=(norm_scope,),
        )

    manifest_pairs: list[tuple[int, str]] = []
    chapter_entries: list[dict[str, Any]] = []
    for item in raw_chapters:
        if not is_dict(item):
            return CommercialCheckResult(
                eligible=False,
                code="malformed_commercial_manifest",
                reason=f"Bản kê khai thương mại ({norm_scope}) chứa mục chương không hợp lệ.",
                blocked_exports=(norm_scope,),
            )
        cid = item.get("chapter_id")
        fp = item.get("audio_fingerprint")
        if type(cid) is not int or cid <= 0 or not isinstance(fp, str) or not fp.strip():
            return CommercialCheckResult(
                eligible=False,
                code="malformed_commercial_manifest",
                reason=f"Bản kê khai thương mại ({norm_scope}) chứa mã chương hoặc dấu vân tay không hợp lệ.",
                blocked_exports=(norm_scope,),
            )
        manifest_pairs.append((cid, fp))
        chapter_entries.append(item)

    if manifest_pairs != receipt_pairs:
        return CommercialCheckResult(
            eligible=False,
            code="manifest_chapters_mismatch",
            reason=f"Danh sách chương/vân tay trong bản kê khai thương mại ({norm_scope}) không khớp biên nhận xuất ghép.",
            blocked_exports=(norm_scope,),
        )

    # Batch-fetch audio rows and chapter provenances to avoid N+1 queries.
    cids = [cid for cid, _ in manifest_pairs]
    audio_rows: dict[int, tuple[str, int]] = {}
    if table_exists(project.db, "audio"):
        for offset in range(0, len(cids), 900):
            chunk = cids[offset : offset + 900]
            placeholders = ",".join("?" * len(chunk))
            for cid_raw, fp_raw, cur_raw in project.db.execute(
                f"SELECT chapter, fingerprint, current FROM audio WHERE version=? AND chapter IN ({placeholders})",
                (norm_ver, *chunk),
            ):
                audio_rows[int(cid_raw)] = (str(fp_raw or ""), int(cur_raw))

    chapter_provs: dict[int, str] = {}
    if verify_constituent_chapters:
        prov_prefix = f"chapter_audio_provenance:{norm_ver}:"
        for s_name, s_val in project.db.execute(
            "SELECT name, value FROM settings WHERE name LIKE ?",
            (prov_prefix + "%",),
        ):
            suffix = str(s_name)[len(prov_prefix) :]
            if suffix.isdigit():
                chapter_provs[int(suffix)] = str(s_val)

    union_voices: set[str] = set()
    blocked_chapters: list[int] = []
    ineligible_voices: dict[str, str] = {}
    first_error_code = ""
    first_error_reason = ""

    for entry in chapter_entries:
        cid = int(entry["chapter_id"])
        fp = str(entry["audio_fingerprint"])
        ch_sha = entry.get("file_sha256")
        engine = entry.get("engine")
        device = entry.get("device")
        ident = entry.get("model_identity")
        asset_digest = entry.get("asset_digest")
        license_basis = entry.get("license_basis")
        used_ids = _extract_string_list(entry.get("used_voice_ids"))
        overridden_raw = entry.get("overridden_voice_ids", [])
        overridden = _extract_string_list(overridden_raw) if overridden_raw != [] else []
        att_digest = entry.get("attestation_digest")

        if (
            not is_valid_sha256(ch_sha)
            or not isinstance(engine, str)
            or not isinstance(device, str)
            or not isinstance(ident, str)
            or not isinstance(asset_digest, str)
            or not isinstance(license_basis, str)
            or used_ids is None
            or overridden is None
            or not is_valid_sha256(att_digest)
        ):
            blocked_chapters.append(cid)
            if not first_error_code:
                first_error_code = "missing_commercial_provenance"
                first_error_reason = f"Chương {cid} trong bản xuất ghép ({norm_scope}) thiếu chứng nhận thương mại đầy đủ."
            continue

        union_voices.update(used_ids)
        if expected_fingerprints is not None and cid in expected_fingerprints:
            exp_fp = expected_fingerprints[cid]
            if exp_fp is None or fp != exp_fp:
                blocked_chapters.append(cid)
                if not first_error_code:
                    first_error_code = "provenance_fingerprint_mismatch"
                    first_error_reason = f"Chương {cid} trong bản xuất ghép ({norm_scope}) không khớp công thức hiện hành."
                continue

        if require_current_receipt and cid in audio_rows:
            stored_fp, is_cur = audio_rows[cid]
            if stored_fp != fp or not is_cur:
                blocked_chapters.append(cid)
                if not first_error_code:
                    first_error_code = "stale_merged_export"
                    first_error_reason = f"Chương {cid} trong bản xuất ghép ({norm_scope}) đã thay đổi so với lần ghép."
                continue

        policy_ok, policy_status, policy_reason, bad_voices = verify_attestation_policy(
            engine=engine,
            device=device,
            model_identity=ident,
            asset_digest=asset_digest,
            license_basis=license_basis,
            used_voice_ids=used_ids,
            overridden_voice_ids=overridden,
        )
        if not policy_ok:
            blocked_chapters.append(cid)
            ineligible_voices.update(bad_voices)
            if not first_error_code:
                first_error_code = policy_status
                first_error_reason = f"Chương {cid}: {policy_reason}"
            continue

        if verify_constituent_chapters:
            raw_ch_prov = chapter_provs.get(cid, "")
            if raw_ch_prov:
                try:
                    parsed_prov: Any = json.loads(raw_ch_prov)
                except ValueError:
                    parsed_prov = None
                if not is_dict(parsed_prov):
                    blocked_chapters.append(cid)
                    if not first_error_code:
                        first_error_code = "malformed_commercial_provenance"
                        first_error_reason = f"Chứng nhận chương {cid} bị hỏng."
                    continue
                ok_p, p_code, p_reason, clean_p = _validate_chapter_provenance_structure(
                    parsed_prov,
                    chapter_id=cid,
                    version=norm_ver,
                )
                if not ok_p:
                    blocked_chapters.append(cid)
                    if not first_error_code:
                        first_error_code = p_code
                        first_error_reason = f"Chương {cid}: {p_reason}"
                    continue
                if clean_p["audio_fingerprint"] == fp:
                    if (
                        not hmac.compare_digest(str(clean_p["file_sha256"]), ch_sha)
                        or not hmac.compare_digest(str(clean_p["attestation_digest"]), att_digest)
                    ):
                        blocked_chapters.append(cid)
                        if not first_error_code:
                            first_error_code = "tampered_commercial_manifest"
                            first_error_reason = (
                                f"Bản kê khai ghép ({norm_scope}) không khớp chứng nhận hiện tại của chương {cid}."
                            )
                        continue
            # If the chapter's own MP3 still exists on disk and shares the same fingerprint, verify it wasn't tampered.
            own_path = project.audio_path(cid, norm_ver)
            try:
                own_exists = own_path.exists()
            except OSError:
                own_exists = False
            if verify_file_digest and own_exists and (cid not in audio_rows or audio_rows[cid][0] == fp):
                try:
                    with open_regular_audio(own_path) as own_handle:
                        own_ok = matches_audio_digest(own_handle, ch_sha)
                except OSError:
                    own_ok = False
                if not own_ok:
                    blocked_chapters.append(cid)
                    if not first_error_code:
                        first_error_code = "audio_file_digest_mismatch"
                        first_error_reason = f"Tệp MP3 gốc của chương {cid} không còn khớp chứng nhận thương mại."
                    continue

    if blocked_chapters:
        return CommercialCheckResult(
            eligible=False,
            code=first_error_code or "commercial_voice_ineligible",
            reason=first_error_reason or f"Bản xuất ghép ({norm_scope}) có chương không đủ điều kiện thương mại.",
            used_voice_ids=tuple(sorted(union_voices)),
            ineligible_voices=ineligible_voices,
            blocked_chapters=tuple(blocked_chapters),
            blocked_exports=(norm_scope,),
        )

    if union_voices != set(declared_used_voices):
        return CommercialCheckResult(
            eligible=False,
            code="tampered_commercial_manifest",
            reason=f"Danh sách giọng tổng hợp trong bản kê khai ({norm_scope}) không khớp tập giọng của các chương.",
            used_voice_ids=tuple(sorted(union_voices)),
            blocked_exports=(norm_scope,),
        )

    if verify_file_digest:
        if file_handle is not None:
            merged_ok = matches_audio_digest(file_handle, manifest_sha)
        else:
            target = file_path if file_path is not None else _default_merged_path(project, norm_ver, norm_scope)
            try:
                with open_regular_audio(target) as handle:
                    merged_ok = matches_audio_digest(handle, manifest_sha)
            except OSError:
                merged_ok = False
        if not merged_ok:
            return CommercialCheckResult(
                eligible=False,
                code="audio_file_digest_mismatch",
                reason=(
                    f"Tệp MP3 ghép ({norm_scope}) trên đĩa bị thiếu, không hợp lệ hoặc đã bị thay đổi "
                    "so với mã băm SHA-256 trong bản kê khai thương mại."
                ),
                used_voice_ids=tuple(sorted(union_voices)),
                blocked_exports=(norm_scope,),
            )

    return CommercialCheckResult(
        eligible=True,
        code="eligible",
        reason=f"Bản xuất ghép ({norm_scope}) đã được xác minh đủ điều kiện xuất thương mại.",
        used_voice_ids=tuple(sorted(union_voices)),
        details={
            "scope": norm_scope,
            "version": norm_ver,
            "file_sha256": manifest_sha,
            "chapter_ids": cids,
            "manifest_digest": recorded_digest,
        },
    )


def assert_merged_commercial_eligible(
    project: Project,
    version: str,
    scope: str,
    *,
    file_handle: BinaryIO | None = None,
    file_path: Path | None = None,
    expected_sha256: str | None = None,
    expected_chapters: Sequence[int] | None = None,
    expected_fingerprints: Mapping[int, str | None] | None = None,
    verify_file_digest: bool = True,
    verify_constituent_chapters: bool = True,
    require_current_receipt: bool = True,
    only_if_commercial: bool = False,
) -> CommercialCheckResult:
    """Assert merged export is commercially eligible; raise :class:`CommercialVoiceError` otherwise."""
    if only_if_commercial and not is_commercial_project(project, version=version):
        return CommercialCheckResult(
            eligible=True,
            code="personal_mode",
            reason="Dự án đang ở chế độ cá nhân.",
        )
    result = check_merged_commercial_eligibility(
        project,
        version,
        scope,
        file_handle=file_handle,
        file_path=file_path,
        expected_sha256=expected_sha256,
        expected_chapters=expected_chapters,
        expected_fingerprints=expected_fingerprints,
        verify_file_digest=verify_file_digest,
        verify_constituent_chapters=verify_constituent_chapters,
        require_current_receipt=require_current_receipt,
    )
    if not result.eligible:
        raise CommercialVoiceError(result.reason, code=result.code, details=result.to_dict())
    return result


def _verify_previous_receipt_attestations(
    project: Project,
    norm_ver: str,
    norm_scope: str,
    receipt: Mapping[str, Any],
    *,
    file_handle: BinaryIO | None = None,
    file_path: Path | None = None,
    expected_sha256: str | None = None,
    verify_file_digest: bool = True,
) -> CommercialCheckResult:
    """Verify an archived `.previous/` merged export receipt using its embedded chapter attestations."""
    raw_sha = receipt.get("sha256")
    if not is_valid_sha256(raw_sha):
        return CommercialCheckResult(
            eligible=False,
            code="missing_merged_digest",
            reason=f"Bản xuất trước đó ({norm_scope}) thiếu mã băm SHA-256 hợp lệ.",
            blocked_exports=(norm_scope,),
        )
    if expected_sha256 is not None:
        if not is_valid_sha256(expected_sha256) or not hmac.compare_digest(raw_sha, expected_sha256):
            return CommercialCheckResult(
                eligible=False,
                code="manifest_digest_mismatch",
                reason=f"Mã băm SHA-256 của bản xuất trước đó ({norm_scope}) không khớp biên nhận lưu trữ.",
                blocked_exports=(norm_scope,),
            )

    raw_chapters = receipt.get("chapters")
    if not is_list(raw_chapters) or not raw_chapters:
        return CommercialCheckResult(
            eligible=False,
            code="malformed_merged_receipt",
            reason=f"Biên nhận bản xuất trước đó ({norm_scope}) thiếu danh sách chương.",
            blocked_exports=(norm_scope,),
        )
    chapter_pairs: list[tuple[int, str]] = []
    for row in raw_chapters:
        if not is_list(row) or len(row) != 2 or type(row[0]) is not int or not isinstance(row[1], str) or not row[1]:
            return CommercialCheckResult(
                eligible=False,
                code="malformed_merged_receipt",
                reason=f"Biên nhận bản xuất trước đó ({norm_scope}) có mục chương không hợp lệ.",
                blocked_exports=(norm_scope,),
            )
        chapter_pairs.append((row[0], row[1]))

    resolved_target: Path | None = file_path
    if resolved_target is None and file_handle is None:
        archive_name = receipt.get("archive_name")
        if (
            isinstance(archive_name, str)
            and archive_name
            and "/" not in archive_name
            and "\\" not in archive_name
            and archive_name not in (".", "..")
        ):
            resolved_target = project.audio_path(1, norm_ver).parent / ".previous" / archive_name
        else:
            resolved_target = _default_merged_path(project, norm_ver, norm_scope)

    # 1) If a merged manifest exists with matching SHA-256, verify it directly against the actual target file.
    stored_manifest = read_merged_commercial_manifest(project, norm_ver, norm_scope)
    if (
        stored_manifest is not None
        and is_valid_sha256(stored_manifest.get("file_sha256"))
        and hmac.compare_digest(str(stored_manifest["file_sha256"]), raw_sha)
    ):
        return check_merged_commercial_eligibility(
            project,
            norm_ver,
            norm_scope,
            file_handle=file_handle,
            file_path=resolved_target,
            expected_sha256=raw_sha,
            verify_file_digest=verify_file_digest,
            verify_constituent_chapters=False,
            require_current_receipt=False,
        )

    # 2) Otherwise verify embedded per-chapter cryptographic commercial attestations captured at archive time.
    raw_prov_list = receipt.get("chapter_provenance")
    if not is_list(raw_prov_list) or not raw_prov_list:
        return CommercialCheckResult(
            eligible=False,
            code="missing_commercial_manifest",
            reason=(
                f"Bản xuất trước đó ({norm_scope}) không có chứng nhận nguồn gốc giọng đọc thương mại "
                "(bản cũ hoặc chưa có chứng nhận theo chương)."
            ),
            blocked_exports=(norm_scope,),
        )
    prov_by_key: dict[tuple[int, str], dict[str, Any]] = {}
    for item in raw_prov_list:
        if not is_dict(item):
            continue
        cid = item.get("chapter_id")
        fp = item.get("fingerprint")
        att = item.get("commercial_attestation")
        if type(cid) is int and isinstance(fp, str) and is_dict(att):
            prov_by_key[(cid, fp)] = att

    all_voices: set[str] = set()
    ineligible_voices: dict[str, str] = {}
    blocked_chapters: list[int] = []
    first_code = ""
    first_reason = ""

    for cid, fp in chapter_pairs:
        att = prov_by_key.get((cid, fp))
        if att is None:
            blocked_chapters.append(cid)
            if not first_code:
                first_code = "missing_commercial_provenance"
                first_reason = f"Chương {cid} trong bản xuất trước đó ({norm_scope}) thiếu chứng nhận thương mại."
            continue
        ok_s, s_code, s_reason, clean = _validate_chapter_provenance_structure(
            att,
            chapter_id=cid,
            version=norm_ver,
        )
        if not ok_s:
            blocked_chapters.append(cid)
            if not first_code:
                first_code = s_code
                first_reason = f"Chương {cid}: {s_reason}"
            continue
        if str(clean["audio_fingerprint"]) != fp:
            blocked_chapters.append(cid)
            if not first_code:
                first_code = "provenance_fingerprint_mismatch"
                first_reason = f"Chương {cid} trong bản xuất trước đó không khớp dấu vân tay công thức."
            continue
        used_ids: list[str] = list(clean["used_voice_ids"])
        all_voices.update(used_ids)
        policy_ok, policy_status, policy_reason, bad_voices = verify_attestation_policy(
            engine=str(clean["engine"]),
            device=str(clean["device"]),
            model_identity=str(clean["model_identity"]),
            asset_digest=str(clean["asset_digest"]),
            license_basis=str(clean["license_basis"]),
            used_voice_ids=used_ids,
            overridden_voice_ids=list(clean["overridden_voice_ids"]),
            evidence=clean["evidence"],
        )
        if not policy_ok:
            blocked_chapters.append(cid)
            ineligible_voices.update(bad_voices)
            if not first_code:
                first_code = policy_status
                first_reason = f"Chương {cid}: {policy_reason}"

    if blocked_chapters:
        return CommercialCheckResult(
            eligible=False,
            code=first_code or "commercial_voice_ineligible",
            reason=first_reason or f"Bản xuất trước đó ({norm_scope}) có chương chưa đủ điều kiện thương mại.",
            used_voice_ids=tuple(sorted(all_voices)),
            ineligible_voices=ineligible_voices,
            blocked_chapters=tuple(blocked_chapters),
            blocked_exports=(norm_scope,),
        )

    if verify_file_digest:
        if file_handle is not None:
            digest_ok = matches_audio_digest(file_handle, raw_sha)
        elif file_path is not None:
            try:
                with open_regular_audio(file_path) as handle:
                    digest_ok = matches_audio_digest(handle, raw_sha)
            except OSError:
                digest_ok = False
        else:
            archive_name = receipt.get("archive_name")
            if isinstance(archive_name, str) and archive_name and "/" not in archive_name and "\\" not in archive_name:
                target = project.audio_path(1, norm_ver).parent / ".previous" / archive_name
            else:
                target = _default_merged_path(project, norm_ver, norm_scope)
            try:
                with open_regular_audio(target) as handle:
                    digest_ok = matches_audio_digest(handle, raw_sha)
            except OSError:
                digest_ok = False
        if not digest_ok:
            return CommercialCheckResult(
                eligible=False,
                code="audio_file_digest_mismatch",
                reason=f"Tệp bản xuất trước đó ({norm_scope}) không khớp mã băm SHA-256 đã chứng nhận.",
                used_voice_ids=tuple(sorted(all_voices)),
                blocked_exports=(norm_scope,),
            )

    return CommercialCheckResult(
        eligible=True,
        code="eligible",
        reason=f"Bản xuất trước đó ({norm_scope}) đã được xác minh đủ điều kiện xuất thương mại.",
        used_voice_ids=tuple(sorted(all_voices)),
        details={"scope": norm_scope, "version": norm_ver, "file_sha256": raw_sha},
    )


def check_previous_export_commercial_eligibility(
    project: Project,
    version: str,
    *,
    chapter_id: int | None = None,
    scope: str | None = None,
    file_handle: BinaryIO | None = None,
    file_path: Path | None = None,
    expected_fingerprint: str | None = None,
    expected_sha256: str | None = None,
    receipt: Mapping[str, Any] | None = None,
    verify_file_digest: bool = True,
) -> CommercialCheckResult:
    """Verify commercial eligibility of a previous/historical chapter or merged export (fail-closed)."""
    if (chapter_id is None) == (scope is None):
        return CommercialCheckResult(
            eligible=False,
            code="invalid_export_target",
            reason="Cần chỉ định đúng một mục tiêu: chapter_id hoặc scope để kiểm tra bản xuất trước đó.",
        )
    if chapter_id is not None:
        return check_chapter_commercial_eligibility(
            project,
            chapter_id,
            version,
            file_handle=file_handle,
            file_path=file_path,
            expected_fingerprint=expected_fingerprint,
            expected_sha256=expected_sha256,
            verify_file_digest=verify_file_digest,
            require_current=False,
        )
    assert scope is not None
    try:
        norm_ver = _norm_version(version)
        norm_scope = _norm_scope(scope)
    except CommercialVoiceError as exc:
        return CommercialCheckResult(
            eligible=False,
            code=exc.code,
            reason=str(exc),
            blocked_exports=(str(scope),),
            details=exc.details,
        )
    if receipt is not None:
        return _verify_previous_receipt_attestations(
            project,
            norm_ver,
            norm_scope,
            receipt,
            file_handle=file_handle,
            file_path=file_path,
            expected_sha256=expected_sha256,
            verify_file_digest=verify_file_digest,
        )
    # Also check archived `audio_export:__previous__:<version>:<scope>` if present.
    prev_raw = project.setting(f"audio_export:__previous__:{norm_ver}:{norm_scope}", "")
    if prev_raw:
        try:
            prev_parsed: Any = json.loads(prev_raw)
        except ValueError:
            prev_parsed = None
        if is_dict(prev_parsed):
            return _verify_previous_receipt_attestations(
                project,
                norm_ver,
                norm_scope,
                prev_parsed,
                file_handle=file_handle,
                file_path=file_path,
                expected_sha256=expected_sha256,
                verify_file_digest=verify_file_digest,
            )
    return check_merged_commercial_eligibility(
        project,
        norm_ver,
        norm_scope,
        file_handle=file_handle,
        file_path=file_path,
        expected_sha256=expected_sha256,
        verify_file_digest=verify_file_digest,
        verify_constituent_chapters=True,
        require_current_receipt=False,
    )


def assert_previous_export_commercial_eligible(
    project: Project,
    version: str,
    *,
    chapter_id: int | None = None,
    scope: str | None = None,
    file_handle: BinaryIO | None = None,
    file_path: Path | None = None,
    expected_fingerprint: str | None = None,
    expected_sha256: str | None = None,
    receipt: Mapping[str, Any] | None = None,
    verify_file_digest: bool = True,
    only_if_commercial: bool = False,
) -> CommercialCheckResult:
    """Assert a previous/historical export is commercially eligible; raise otherwise."""
    if only_if_commercial and not is_commercial_project(project, version=version):
        return CommercialCheckResult(
            eligible=True,
            code="personal_mode",
            reason="Dự án đang ở chế độ cá nhân.",
        )
    result = check_previous_export_commercial_eligibility(
        project,
        version,
        chapter_id=chapter_id,
        scope=scope,
        file_handle=file_handle,
        file_path=file_path,
        expected_fingerprint=expected_fingerprint,
        expected_sha256=expected_sha256,
        receipt=receipt,
        verify_file_digest=verify_file_digest,
    )
    if not result.eligible:
        raise CommercialVoiceError(result.reason, code=result.code, details=result.to_dict())
    return result


def _all_saved_voice_rows(project: Project, norm_ver: str) -> list[tuple[str, str, str, str, bool]]:
    """Return [(engine, role, model, voice, locked), ...] safely across legacy and current schemas."""
    if not table_exists(project.db, "voices"):
        return []
    if is_legacy_schema(project.db, 8) and "engine" not in table_columns(project.db, "voices"):
        rows = project.db.execute(
            "SELECT role, model, voice, locked FROM voices WHERE version=? ORDER BY role",
            (norm_ver,),
        ).fetchall()
        out: list[tuple[str, str, str, str, bool]] = []
        for role, model, voice, locked in rows:
            model_str = str(model or "")
            eng = model_str.partition(":")[0].strip().lower()
            out.append((eng, str(role), model_str, str(voice or ""), bool(locked)))
        return out
    rows = project.db.execute(
        "SELECT engine, role, model, voice, locked FROM voices WHERE version=? ORDER BY engine, role",
        (norm_ver,),
    ).fetchall()
    return [
        (str(eng or "").strip().lower(), str(role), str(model or ""), str(voice or ""), bool(locked))
        for eng, role, model, voice, locked in rows
    ]


def check_voice_assignments_commercial_eligibility(
    project: Project,
    version: str,
    *,
    roles: Mapping[str, str] | None = None,
    tts: Any | None = None,
    assessment: CommercialEngineAssessment | None = None,
    engine: str | None = None,
) -> CommercialCheckResult:
    """Verify every assigned voice role (including minor roles) is commercially eligible."""
    try:
        norm_ver = _norm_version(version)
    except CommercialVoiceError as exc:
        return CommercialCheckResult(eligible=False, code=exc.code, reason=str(exc), details=exc.details)

    eff_assessment: CommercialEngineAssessment | None = assessment
    if eff_assessment is None and tts is not None:
        eff_assessment = assess_commercial_engine(config=tts)
    elif eff_assessment is None and engine is not None:
        eff_assessment = assess_commercial_engine(engine)

    saved_rows = _all_saved_voice_rows(project, norm_ver)
    target_engine = (
        eff_assessment.engine
        if eff_assessment is not None
        else ((engine or "").strip().lower() or None)
    )
    if target_engine is not None:
        rows = [row for row in saved_rows if row[0] == target_engine]
    else:
        rows = saved_rows

    if roles is not None:
        role_filter = set(roles.keys())
        rows = [row for row in rows if row[1] in role_filter]

    if not rows:
        return CommercialCheckResult(
            eligible=True,
            code="eligible",
            reason="Chưa có gán giọng nào cần xác minh thương mại.",
        )

    used_voices: set[str] = set()
    blocked_roles: list[str] = []
    ineligible_voices: dict[str, str] = {}
    first_code = ""
    first_reason = ""
    role_issues: dict[str, dict[str, Any]] = {}

    for row_engine, role, model_id, voice_id, _locked in rows:
        used_voices.add(voice_id)
        if eff_assessment is not None and row_engine == eff_assessment.engine:
            row_assessment = eff_assessment
        else:
            row_assessment = assess_commercial_engine(row_engine)

        if not row_assessment.eligible:
            blocked_roles.append(role)
            ineligible_voices[voice_id] = row_assessment.status
            role_issues[role] = {
                "engine": row_engine,
                "model": model_id,
                "voice": voice_id,
                "status": row_assessment.status,
                "reason": row_assessment.reason,
            }
            if not first_code:
                first_code = row_assessment.status
                first_reason = row_assessment.reason
            continue

        if row_assessment.model_identity and model_id != row_assessment.model_identity:
            blocked_roles.append(role)
            ineligible_voices[voice_id] = "unverified_assets"
            reason = (
                f"Vai '{role}' đang trỏ tới định danh mô hình khác ({model_id}) so với mô hình đã xác minh "
                f"({row_assessment.model_identity})."
            )
            role_issues[role] = {
                "engine": row_engine,
                "model": model_id,
                "voice": voice_id,
                "status": "unverified_assets",
                "reason": reason,
            }
            if not first_code:
                first_code = "unverified_assets"
                first_reason = reason
            continue

        va = assess_commercial_voice(voice_id, assessment=row_assessment)
        if not va.eligible:
            blocked_roles.append(role)
            ineligible_voices[voice_id] = va.status
            role_issues[role] = {
                "engine": row_engine,
                "model": model_id,
                "voice": voice_id,
                "status": va.status,
                "reason": va.reason,
            }
            if not first_code:
                first_code = va.status
                first_reason = va.reason

    if blocked_roles:
        return CommercialCheckResult(
            eligible=False,
            code=first_code or "ineligible_voice_assignments",
            reason=(
                f"Có vai đọc chưa đủ điều kiện thương mại ({', '.join(blocked_roles[:6])}): "
                f"{first_reason}"
            ),
            used_voice_ids=tuple(sorted(used_voices)),
            ineligible_voices=ineligible_voices,
            blocked_roles=tuple(blocked_roles),
            details={"role_issues": role_issues},
        )

    return CommercialCheckResult(
        eligible=True,
        code="eligible",
        reason=f"Tất cả {len(rows)} vai đã gán đều dùng giọng đủ điều kiện thương mại.",
        used_voice_ids=tuple(sorted(used_voices)),
    )


def assert_voice_assignments_commercial_eligible(
    project: Project,
    version: str,
    *,
    roles: Mapping[str, str] | None = None,
    tts: Any | None = None,
    assessment: CommercialEngineAssessment | None = None,
    engine: str | None = None,
    only_if_commercial: bool = False,
) -> CommercialCheckResult:
    """Assert every assigned voice role is commercially eligible; raise otherwise."""
    if only_if_commercial and not is_commercial_project(project, version=version):
        return CommercialCheckResult(
            eligible=True,
            code="personal_mode",
            reason="Dự án đang ở chế độ cá nhân.",
        )
    result = check_voice_assignments_commercial_eligibility(
        project,
        version,
        roles=roles,
        tts=tts,
        assessment=assessment,
        engine=engine,
    )
    if not result.eligible:
        raise CommercialVoiceError(result.reason, code=result.code, details=result.to_dict())
    return result


def _active_chapter_ids_safe(project: Project) -> list[int]:
    try:
        src = active_chapters_source(project.db)
        rows = project.db.execute(f"SELECT id FROM {src} ORDER BY id").fetchall()
        return [int(row[0]) for row in rows]
    except sqlite3.Error:
        return []


def check_commercial_switch(
    project: Project,
    *,
    version: str | None = None,
    tts: Any | None = None,
    assessment: CommercialEngineAssessment | None = None,
    verify_file_digests: bool = True,
) -> CommercialCheckResult:
    """Audit a project before switching ``personal`` -> ``commercial``.

    - Allows drafting/translation-only projects (no voice assignments, no produced chapter
      audio, no merged exports) even when no eligible commercial voice is configured.
    - Verifies EVERY assigned voice role (including minor roles), EVERY produced chapter
      audio file/record, and EVERY existing merged export.
    - Fails closed on any legacy/unverified export, tampered file, or ineligible voice.
    """
    raw_version = version if version is not None else (project.setting("target_language", "vi") or "vi")
    try:
        norm_ver = _norm_version(raw_version)
    except CommercialVoiceError as exc:
        return CommercialCheckResult(eligible=False, code=exc.code, reason=str(exc), details=exc.details)

    eff_assessment: CommercialEngineAssessment | None = assessment
    if eff_assessment is None and tts is not None:
        eff_assessment = assess_commercial_engine(config=tts)

    used_voices: set[str] = set()
    ineligible_voices: dict[str, str] = {}
    blocked_chapters: list[int] = []
    blocked_roles: list[str] = []
    blocked_exports: list[str] = []
    issues: list[dict[str, Any]] = []
    first_code = ""
    first_reason = ""

    # 1) Check every assigned voice role (even minor roles).
    assign_result = check_voice_assignments_commercial_eligibility(
        project,
        norm_ver,
        tts=tts,
        assessment=eff_assessment,
    )
    used_voices.update(assign_result.used_voice_ids)
    if not assign_result.eligible:
        blocked_roles.extend(assign_result.blocked_roles)
        ineligible_voices.update(assign_result.ineligible_voices)
        issues.append({"kind": "voice_assignments", "result": assign_result.to_dict()})
        first_code = assign_result.code
        first_reason = assign_result.reason

    # 2) Check every active chapter that has an audio row or an existing chapter MP3 on disk.
    active_cids = _active_chapter_ids_safe(project)
    audio_cids: set[int] = set()
    if active_cids and table_exists(project.db, "audio"):
        for offset in range(0, len(active_cids), 900):
            chunk = active_cids[offset : offset + 900]
            placeholders = ",".join("?" * len(chunk))
            for (cid_raw,) in project.db.execute(
                f"SELECT chapter FROM audio WHERE version=? AND chapter IN ({placeholders})",
                (norm_ver, *chunk),
            ):
                audio_cids.add(int(cid_raw))

    chapters_to_check: list[int] = []
    for cid in active_cids:
        own_path = project.audio_path(cid, norm_ver)
        try:
            own_exists = own_path.exists()
        except OSError:
            own_exists = True
        if cid in audio_cids or own_exists:
            chapters_to_check.append(cid)

    for cid in chapters_to_check:
        own_path = project.audio_path(cid, norm_ver)
        try:
            own_exists = own_path.exists()
        except OSError:
            own_exists = False
        ch_result = check_chapter_commercial_eligibility(
            project,
            cid,
            norm_ver,
            verify_file_digest=verify_file_digests and own_exists,
            require_current=False,
        )
        used_voices.update(ch_result.used_voice_ids)
        if not ch_result.eligible:
            blocked_chapters.append(cid)
            ineligible_voices.update(ch_result.ineligible_voices)
            for role in ch_result.blocked_roles:
                if role not in blocked_roles:
                    blocked_roles.append(role)
            issues.append({"kind": "chapter_audio", "chapter_id": cid, "result": ch_result.to_dict()})
            if not first_code:
                first_code = ch_result.code
                first_reason = ch_result.reason

    # 3) Check every existing merged export receipt / merged MP3 on disk for this version.
    export_prefix = f"audio_export:{norm_ver}:"
    export_scopes: set[str] = set()
    for (s_name,) in project.db.execute(
        "SELECT name FROM settings WHERE name LIKE ?",
        (export_prefix + "%",),
    ):
        suffix = str(s_name)[len(export_prefix) :]
        if suffix == "all" or (suffix.isdigit() and int(suffix) > 0):
            export_scopes.add(suffix)

    # Also detect orphan merged MP3s on disk lacking a receipt (legacy/manual substitution).
    audio_dir = project.audio_path(1, norm_ver).parent
    if audio_dir.is_dir():
        try:
            for entry in sorted(audio_dir.iterdir(), key=lambda p: p.name):
                if entry.name == "toan-bo.mp3":
                    export_scopes.add("all")
                elif entry.name.startswith("tap-") and entry.name.endswith(".mp3"):
                    stem_num = entry.name[4:-4]
                    if stem_num.isdigit() and int(stem_num) > 0:
                        export_scopes.add(str(int(stem_num)))
        except OSError:
            pass

    for scope in sorted(export_scopes):
        merged_path = _default_merged_path(project, norm_ver, scope)
        try:
            merged_exists = merged_path.exists()
        except OSError:
            merged_exists = False
        if not merged_exists:
            continue
        m_result = check_merged_commercial_eligibility(
            project,
            norm_ver,
            scope,
            file_path=merged_path,
            verify_file_digest=verify_file_digests,
            verify_constituent_chapters=True,
            require_current_receipt=False,
        )
        used_voices.update(m_result.used_voice_ids)
        if not m_result.eligible:
            blocked_exports.append(scope)
            ineligible_voices.update(m_result.ineligible_voices)
            for cid in m_result.blocked_chapters:
                if cid not in blocked_chapters:
                    blocked_chapters.append(cid)
            issues.append({"kind": "merged_export", "scope": scope, "result": m_result.to_dict()})
            if not first_code:
                first_code = m_result.code
                first_reason = m_result.reason

    if blocked_roles or blocked_chapters or blocked_exports:
        return CommercialCheckResult(
            eligible=False,
            code=first_code or "commercial_switch_blocked",
            reason=(
                "Không thể chuyển sang chế độ thương mại vì còn vai đọc, chương audio hoặc tệp xuất "
                f"chưa được xác minh thương mại: {first_reason}"
            ),
            used_voice_ids=tuple(sorted(used_voices)),
            ineligible_voices=ineligible_voices,
            blocked_chapters=tuple(sorted(set(blocked_chapters))),
            blocked_roles=tuple(blocked_roles),
            blocked_exports=tuple(sorted(set(blocked_exports))),
            details={"version": norm_ver, "issues": issues},
        )

    return CommercialCheckResult(
        eligible=True,
        code="eligible",
        reason="Dự án đủ điều kiện sử dụng chế độ thương mại.",
        used_voice_ids=tuple(sorted(used_voices)),
        details={"version": norm_ver},
    )


def set_project_usage_mode(
    project: Project,
    mode: str,
    *,
    version: str | None = None,
    tts: Any | None = None,
    assessment: CommercialEngineAssessment | None = None,
    allow_unverified_existing: bool = False,
) -> CommercialCheckResult:
    """Switch project usage mode ('personal' <-> 'commercial').

    Switching to ``commercial`` audits EVERY assigned voice (including minor roles),
    produced chapter audio, and merged export. Drafting/translation-only projects with
    no assigned voices or audio always pass. Raises :class:`CommercialVoiceError` when
    unverified/ineligible artifacts exist unless ``allow_unverified_existing=True``.
    """
    if not mode.strip():
        raise CommercialVoiceError(
            "Chế độ sử dụng dự án không được để trống (chọn 'personal' hoặc 'commercial').",
            code="invalid_usage_mode",
        )
    target_mode = normalize_usage_mode(mode, default=USAGE_MODE_PERSONAL)
    if target_mode == USAGE_MODE_PERSONAL:
        if version is not None and version.strip().lower() != "original":
            norm_lang = _norm_version(version).split("-", 1)[0]
            project.set_setting(f"edition_purpose:{norm_lang}", USAGE_MODE_PERSONAL)
        else:
            project.set_setting(USAGE_MODE_SETTING, USAGE_MODE_PERSONAL)
        return CommercialCheckResult(
            eligible=True,
            code="personal_mode",
            reason="Đã chuyển dự án sang chế độ cá nhân.",
        )

    audit = check_commercial_switch(
        project,
        version=version,
        tts=tts,
        assessment=assessment,
        verify_file_digests=True,
    )
    if not audit.eligible and not allow_unverified_existing:
        raise CommercialVoiceError(audit.reason, code=audit.code, details=audit.to_dict())
    if version is not None and version.strip().lower() != "original":
        norm_lang = _norm_version(version).split("-", 1)[0]
        project.set_setting(f"edition_purpose:{norm_lang}", USAGE_MODE_COMMERCIAL)
    else:
        project.set_setting(USAGE_MODE_SETTING, USAGE_MODE_COMMERCIAL)
    return audit
