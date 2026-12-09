"""Edition-scoped merged export retention ('previous'), safe paths, and download provenance checks."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import TYPE_CHECKING, Any, BinaryIO

from ..json_types import is_dict, is_list
from .audio_integrity import (
    INVALID_AUDIO_DIGEST,
    audio_content_digest,
    is_valid_sha256,
    matches_audio_digest,
    open_regular_audio,
    parse_receipt_digest_from_mapping,
)

if TYPE_CHECKING:
    from .commercial_provenance import CommercialCheckResult
    from .store import Project

__all__ = [
    "CANONICAL_EDITION_LANGUAGES",
    "CommercialDownloadDecision",
    "PREVIOUS_DIR_NAME",
    "PREVIOUS_SETTING_PREFIX",
    "PreviousExportReceipt",
    "ResolvedPreviousExport",
    "archive_current_export_as_previous",
    "archive_exports_for_chapter",
    "canonical_scope",
    "check_commercial_download_allowed",
    "commit_published_export",
    "is_reparse_or_symlink",
    "merged_filename_for_scope",
    "normalize_media_language",
    "parse_previous_export_receipt",
    "previous_setting_key",
    "read_edition_purpose",
    "resolve_previous_export",
    "safe_edition_audio_dir",
    "safe_previous_dir",
]

CANONICAL_EDITION_LANGUAGES: tuple[str, ...] = ("vi", "en", "zh")
PREVIOUS_SETTING_PREFIX = "audio_export:__previous__:"
PREVIOUS_DIR_NAME = ".previous"

_LANGUAGE_CODE_RE = re.compile(r"^[a-z]{2,8}(?:-[a-z0-9]{1,8})*$")
_ARCHIVE_NAME_RE = re.compile(r"^(toan-bo|tap-\d{4})-([0-9a-f]{16})\.mp3$")
_REPARSE_POINT_ATTR = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
_COPY_CHUNK_BYTES = 64 * 1024

_CANONICAL_LANG_ALIASES: dict[str, str] = {
    "vi": "vi",
    "vi-vn": "vi",
    "en": "en",
    "en-us": "en",
    "en-gb": "en",
    "zh": "zh",
    "zh-cn": "zh",
    "zh-hans": "zh",
    "zh-sg": "zh",
    "cmn": "zh",
}


@dataclass(frozen=True)
class PreviousExportReceipt:
    """Parsed metadata for a retained previous merged export."""

    version: str
    scope: str
    filename: str
    archive_name: str
    chapters: tuple[tuple[int, str], ...]
    file_size: int
    file_mtime_ns: int
    sha256: str
    archived_at: str
    reason: str
    from_archive: bool
    raw_receipt: dict[str, Any]


@dataclass(frozen=True)
class ResolvedPreviousExport:
    """Verified, safe on-disk previous merged export ready to serve or advertise."""

    path: Path
    receipt: PreviousExportReceipt
    file_size: int
    file_mtime_ns: int
    sha256: str


@dataclass(frozen=True)
class CommercialDownloadDecision:
    """Server-side fail-closed decision for downloading an audio artifact."""

    allowed: bool
    purpose: str
    code: str = ""
    message: str = ""
    details: dict[str, Any] | None = None


def normalize_media_language(raw: str) -> str:
    """Normalize and validate an edition/media target language code strictly."""
    cleaned = raw.strip().lower().replace("_", "-")
    if not cleaned or cleaned == "original" or _LANGUAGE_CODE_RE.fullmatch(cleaned) is None:
        raise ValueError(f"Mã ngôn ngữ không hợp lệ: {raw!r}")
    return _CANONICAL_LANG_ALIASES.get(cleaned, cleaned)


def canonical_scope(scope: str | int | None) -> str:
    """Normalize a merged-export scope ('all' or positive volume_id string)."""
    if scope is None:
        return "all"
    if isinstance(scope, int) and not isinstance(scope, bool):
        if scope <= 0:
            raise ValueError(f"Phạm vi tập không hợp lệ: {scope!r}")
        return str(scope)
    if isinstance(scope, str):
        cleaned = scope.strip().lower()
        if cleaned == "all":
            return "all"
        if cleaned.isascii() and cleaned.isdigit() and int(cleaned) > 0:
            return str(int(cleaned))
    raise ValueError(f"Phạm vi xuất âm thanh không hợp lệ: {scope!r}")


def merged_filename_for_scope(scope: str) -> str:
    norm = canonical_scope(scope)
    if norm == "all":
        return "toan-bo.mp3"
    return f"tap-{int(norm):04d}.mp3"


def _scope_stem(scope: str) -> str:
    norm = canonical_scope(scope)
    if norm == "all":
        return "toan-bo"
    return f"tap-{int(norm):04d}"


def previous_setting_key(version: str, scope: str) -> str:
    norm_lang = normalize_media_language(version)
    norm_scope = canonical_scope(scope)
    return f"{PREVIOUS_SETTING_PREFIX}{norm_lang}:{norm_scope}"


def is_reparse_or_symlink(path: Path) -> bool:
    """Return True if path is a symlink or Windows reparse point (junction/mount)."""
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & _REPARSE_POINT_ATTR)


def _ensure_safe_descendant(base_dir: Path, target: Path) -> Path:
    """Verify every existing component from base_dir to target has no symlink/reparse point and stays within base_dir."""
    if is_reparse_or_symlink(base_dir):
        raise ValueError(f"Thư mục gốc không an toàn (symlink/reparse): {base_dir}")
    resolved_base = base_dir.resolve()
    try:
        rel = target.relative_to(base_dir)
    except ValueError:
        resolved_target = target.resolve()
        if not resolved_target.is_relative_to(resolved_base):
            raise ValueError(f"Đường dẫn nằm ngoài thư mục dự án: {target}")
        rel = resolved_target.relative_to(resolved_base)

    cur = resolved_base
    for part in rel.parts:
        if part in {"", ".", ".."}:
            raise ValueError(f"Thành phần đường dẫn không an toàn: {target}")
        cur = cur / part
        if is_reparse_or_symlink(cur):
            raise ValueError(f"Đường dẫn chứa liên kết không an toàn: {cur}")
    resolved_final = cur.resolve()
    if not resolved_final.is_relative_to(resolved_base):
        raise ValueError(f"Đường dẫn thoát khỏi thư mục dự án: {target}")
    return resolved_final


def safe_edition_audio_dir(project: Project, version: str) -> Path:
    """Return validated `<output_root>/audio/<version>` path inside project.output_root."""
    norm_lang = normalize_media_language(version)
    output_root = _ensure_safe_descendant(project.root, project.output_root)
    return _ensure_safe_descendant(output_root, output_root / "audio" / norm_lang)


def safe_previous_dir(project: Project, version: str) -> Path:
    """Return validated `<output_root>/audio/<version>/.previous` path inside project.output_root."""
    audio_dir = safe_edition_audio_dir(project, version)
    return _ensure_safe_descendant(audio_dir, audio_dir / PREVIOUS_DIR_NAME)


def _safe_archive_file_path(previous_dir: Path, scope: str, archive_name: str) -> Path | None:
    """Validate archive filename against strict pattern and scope prefix, returning safe Path or None."""
    if not archive_name:
        return None
    if "/" in archive_name or "\\" in archive_name or "\x00" in archive_name:
        return None
    match = _ARCHIVE_NAME_RE.fullmatch(archive_name)
    if match is None:
        return None
    expected_stem = _scope_stem(scope)
    if match.group(1) != expected_stem:
        return None
    try:
        candidate = _ensure_safe_descendant(previous_dir, previous_dir / archive_name)
    except ValueError:
        return None
    return candidate


def read_edition_purpose(project: Project, language: str) -> str:
    """Read persisted usage purpose ('personal' | 'commercial') for an edition, defaulting to 'personal'."""
    try:
        norm_lang = normalize_media_language(language)
    except ValueError:
        return "personal"

    from .editions import edition_purpose

    return edition_purpose(project, norm_lang)


def _parse_chapter_pairs(raw_chapters: object) -> tuple[tuple[int, str], ...] | None:
    if not is_list(raw_chapters) or not raw_chapters:
        return None
    pairs: list[tuple[int, str]] = []
    for row in raw_chapters:
        if not is_list(row) or len(row) != 2 or type(row[0]) is not int or not isinstance(row[1], str):
            return None
        if row[0] <= 0 or not row[1]:
            return None
        pairs.append((row[0], row[1]))
    return tuple(pairs)


def _parse_file_stamp(raw_file: object) -> tuple[int, int] | None:
    if (
        not is_list(raw_file)
        or len(raw_file) != 2
        or type(raw_file[0]) is not int
        or type(raw_file[1]) is not int
        or raw_file[0] <= 0
    ):
        return None
    return (raw_file[0], raw_file[1])


def parse_previous_export_receipt(
    raw: str,
    *,
    version: str,
    scope: str,
) -> PreviousExportReceipt | None:
    """Parse a persisted `audio_export:__previous__:<version>:<scope>` receipt fail-closed."""
    if not raw:
        return None
    try:
        norm_lang = normalize_media_language(version)
        norm_scope = canonical_scope(scope)
    except ValueError:
        return None
    try:
        saved: Any = json.loads(raw)
    except ValueError:
        return None
    if not is_dict(saved):
        return None
    chapters = _parse_chapter_pairs(saved.get("chapters"))
    if chapters is None:
        return None
    file_stamp = _parse_file_stamp(saved.get("file"))
    if file_stamp is None:
        return None
    raw_sha = saved.get("sha256")
    if not is_valid_sha256(raw_sha):
        return None
    archive_name = saved.get("archive_name")
    if not isinstance(archive_name, str) or not archive_name:
        return None
    match = _ARCHIVE_NAME_RE.fullmatch(archive_name)
    if match is None or match.group(1) != _scope_stem(norm_scope):
        return None
    if not raw_sha.startswith(match.group(2)):
        return None
    saved_version = saved.get("version")
    if saved_version is not None:
        try:
            if normalize_media_language(str(saved_version)) != norm_lang:
                return None
        except ValueError:
            return None
    saved_scope = saved.get("scope")
    if saved_scope is not None:
        try:
            if canonical_scope(str(saved_scope)) != norm_scope:
                return None
        except ValueError:
            return None
    logical_filename = merged_filename_for_scope(norm_scope)
    raw_filename = saved.get("filename")
    if isinstance(raw_filename, str) and raw_filename and raw_filename != logical_filename:
        return None
    archived_at = str(saved.get("archived_at") or "")
    reason = str(saved.get("reason") or "invalidated")
    return PreviousExportReceipt(
        version=norm_lang,
        scope=norm_scope,
        filename=logical_filename,
        archive_name=archive_name,
        chapters=chapters,
        file_size=file_stamp[0],
        file_mtime_ns=file_stamp[1],
        sha256=raw_sha,
        archived_at=archived_at,
        reason=reason,
        from_archive=True,
        raw_receipt=dict(saved),
    )


def _cleanup_old_archives(previous_dir: Path, scope: str, *, keep_name: str | None) -> None:
    stem = _scope_stem(scope)
    prefix = f"{stem}-"
    try:
        entries = list(previous_dir.iterdir())
    except OSError:
        return
    for entry in entries:
        if entry.name == keep_name:
            continue
        if not entry.name.startswith(prefix) or not entry.name.endswith(".mp3"):
            continue
        if _ARCHIVE_NAME_RE.fullmatch(entry.name) is None:
            continue
        if is_reparse_or_symlink(entry):
            continue
        try:
            entry.unlink(missing_ok=True)
        except OSError:
            # Windows may keep an old archived MP3 open while a client finishes streaming.
            pass


def _collect_chapter_provenance_snapshot(
    project: Project,
    version: str,
    chapters: tuple[tuple[int, str], ...],
) -> list[dict[str, Any]]:
    """Snapshot per-chapter receipt and commercial voice provenance metadata for archived previous exports."""
    from .commercial_provenance import read_chapter_voice_provenance

    items: list[dict[str, Any]] = []
    for cid, fp in chapters:
        entry: dict[str, Any] = {"chapter_id": cid, "fingerprint": fp}
        raw_ch_receipt = project.setting(f"chapter_audio_receipt:{version}:{cid}")
        if raw_ch_receipt:
            try:
                parsed = json.loads(raw_ch_receipt)
            except ValueError:
                parsed = None
            if is_dict(parsed) and parsed.get("fingerprint") == fp:
                for key in (
                    "sha256",
                    "engine",
                    "model_identity",
                    "purpose",
                    "used_voices",
                    "voices",
                    "voice_ids",
                    "provenance",
                    "attestation",
                    "commercial_attestation",
                ):
                    if key in parsed:
                        entry[key] = parsed[key]
        if "commercial_attestation" not in entry:
            att = read_chapter_voice_provenance(project, cid, version)
            if att is not None and att.get("audio_fingerprint") == fp:
                entry["commercial_attestation"] = dict(att)
        items.append(entry)
    return items


def archive_current_export_as_previous(
    project: Project,
    version: str,
    scope: str,
    *,
    reason: str = "invalidated",
) -> PreviousExportReceipt | None:
    """Atomically snapshot the verified live merged export into `.previous/` without clobbering on failure.

    Only archives when the live `audio_export:<version>:<scope>` receipt is non-stale and the on-disk
    regular MP3 matches its recorded stat and SHA-256 digest. If the live export is missing, stale,
    or tampered, any already-retained previous archive is left completely untouched.
    """
    try:
        norm_lang = normalize_media_language(version)
        norm_scope = canonical_scope(scope)
    except ValueError:
        return None

    raw_live = project.setting(f"audio_export:{norm_lang}:{norm_scope}")
    if not raw_live:
        return None
    try:
        saved: Any = json.loads(raw_live)
    except ValueError:
        return None
    if not is_dict(saved):
        return None
    if saved.get("stale") is True:
        return None
    chapters = _parse_chapter_pairs(saved.get("chapters"))
    if chapters is None:
        return None
    file_stamp = _parse_file_stamp(saved.get("file"))
    if file_stamp is None:
        return None
    expected_digest = parse_receipt_digest_from_mapping(saved)
    if expected_digest == INVALID_AUDIO_DIGEST:
        return None

    try:
        audio_dir = safe_edition_audio_dir(project, norm_lang)
        logical_filename = merged_filename_for_scope(norm_scope)
        live_path = _ensure_safe_descendant(audio_dir, audio_dir / logical_filename)
    except ValueError:
        return None

    if not live_path.is_file() or is_reparse_or_symlink(live_path):
        return None

    try:
        with open_regular_audio(live_path) as live_handle:
            live_st = os.fstat(live_handle.fileno())
            if live_st.st_size <= 0 or (live_st.st_size, live_st.st_mtime_ns) != file_stamp:
                return None
            if expected_digest is not None:
                if not matches_audio_digest(live_handle, expected_digest):
                    return None
                verified_sha = expected_digest
            else:
                verified_sha = audio_content_digest(live_handle)
                if not is_valid_sha256(verified_sha):
                    return None

            # Idempotent fast path: already archived with identical verified digest on disk.
            prev_key = previous_setting_key(norm_lang, norm_scope)
            existing_prev = parse_previous_export_receipt(
                project.setting(prev_key),
                version=norm_lang,
                scope=norm_scope,
            )
            previous_dir = safe_previous_dir(project, norm_lang)
            if existing_prev is not None and hmac.compare_digest(existing_prev.sha256, verified_sha):
                existing_path = _safe_archive_file_path(previous_dir, norm_scope, existing_prev.archive_name)
                if existing_path is not None and existing_path.is_file():
                    try:
                        with open_regular_audio(existing_path) as ex_h:
                            ex_st = os.fstat(ex_h.fileno())
                            if (
                                (ex_st.st_size, ex_st.st_mtime_ns)
                                == (existing_prev.file_size, existing_prev.file_mtime_ns)
                                and matches_audio_digest(ex_h, verified_sha)
                            ):
                                return existing_prev
                    except OSError:
                        pass

            previous_dir.mkdir(parents=True, exist_ok=True)
            previous_dir = safe_previous_dir(project, norm_lang)
            stem = _scope_stem(norm_scope)
            archive_name = f"{stem}-{verified_sha[:16]}.mp3"
            dest_path = _safe_archive_file_path(previous_dir, norm_scope, archive_name)
            if dest_path is None:
                return None

            # Stream directly from the already-opened verified live handle into a staged temp file.
            tmp_fd, tmp_name = tempfile.mkstemp(
                dir=previous_dir,
                prefix=f".{stem}-",
                suffix=".tmp",
            )
            tmp_path = Path(tmp_name)
            try:
                live_handle.seek(0)
                hasher = hashlib.sha256()
                copied_bytes = 0
                with os.fdopen(tmp_fd, "wb") as dst_handle:
                    while chunk := live_handle.read(_COPY_CHUNK_BYTES):
                        dst_handle.write(chunk)
                        hasher.update(chunk)
                        copied_bytes += len(chunk)
                    dst_handle.flush()
                    os.fsync(dst_handle.fileno())

                post_live_st = os.fstat(live_handle.fileno())
                if (
                    copied_bytes != live_st.st_size
                    or not hmac.compare_digest(hasher.hexdigest(), verified_sha)
                    or (post_live_st.st_size, post_live_st.st_mtime_ns) != file_stamp
                ):
                    tmp_path.unlink(missing_ok=True)
                    return None
                os.replace(tmp_path, dest_path)
            except BaseException:
                tmp_path.unlink(missing_ok=True)
                raise
    except (OSError, RuntimeError, ValueError):
        return None

    # Re-open archived file to verify final regular-file stat & SHA-256 before committing receipt.
    try:
        with open_regular_audio(dest_path) as dest_handle:
            dest_st = os.fstat(dest_handle.fileno())
            if dest_st.st_size != file_stamp[0] or not matches_audio_digest(dest_handle, verified_sha):
                dest_path.unlink(missing_ok=True)
                return None
    except OSError:
        return None

    prev_payload: dict[str, Any] = dict(saved)
    prev_payload.pop("stale", None)
    prev_payload["version"] = norm_lang
    prev_payload["scope"] = norm_scope
    prev_payload["filename"] = logical_filename
    prev_payload["archive_name"] = archive_name
    prev_payload["file"] = [int(dest_st.st_size), int(dest_st.st_mtime_ns)]
    prev_payload["sha256"] = verified_sha
    prev_payload["archived_at"] = datetime.now(timezone.utc).isoformat()
    prev_payload["reason"] = reason
    if "purpose" not in prev_payload:
        prev_payload["purpose"] = read_edition_purpose(project, norm_lang)
    if "chapter_provenance" not in prev_payload:
        prev_payload["chapter_provenance"] = _collect_chapter_provenance_snapshot(
            project, norm_lang, chapters
        )
    if "commercial_manifest" not in prev_payload:
        from .commercial_provenance import read_merged_commercial_manifest

        merged_manifest = read_merged_commercial_manifest(project, norm_lang, norm_scope)
        if (
            merged_manifest is not None
            and is_valid_sha256(merged_manifest.get("file_sha256"))
            and hmac.compare_digest(str(merged_manifest["file_sha256"]), verified_sha)
        ):
            prev_payload["commercial_manifest"] = dict(merged_manifest)

    prev_key = previous_setting_key(norm_lang, norm_scope)
    project.set_setting(prev_key, json.dumps(prev_payload))
    _cleanup_old_archives(previous_dir, norm_scope, keep_name=archive_name)
    return parse_previous_export_receipt(
        json.dumps(prev_payload),
        version=norm_lang,
        scope=norm_scope,
    )


def archive_exports_for_chapter(
    project: Project,
    chapter_id: int,
    version: str,
    *,
    reason: str = "chapter_invalidated",
) -> list[PreviousExportReceipt]:
    """Snapshot all non-stale live merged exports referencing chapter_id before invalidation."""
    try:
        norm_lang = normalize_media_language(version)
    except ValueError:
        return []
    prefix = f"audio_export:{norm_lang}:"
    rows = project.db.execute(
        "SELECT name, value FROM settings WHERE name LIKE ?",
        (prefix + "%",),
    ).fetchall()
    archived: list[PreviousExportReceipt] = []
    for name, raw in rows:
        parts = str(name).split(":")
        if len(parts) != 3 or parts[0] != "audio_export" or parts[1] != norm_lang:
            continue
        scope = parts[2]
        if not raw:
            continue
        try:
            saved: Any = json.loads(str(raw))
        except ValueError:
            continue
        if not is_dict(saved) or saved.get("stale") is True:
            continue
        raw_chapters = saved.get("chapters")
        if not is_list(raw_chapters):
            continue
        if any(is_list(item) and len(item) == 2 and item[0] == chapter_id for item in raw_chapters):
            snap = archive_current_export_as_previous(project, norm_lang, scope, reason=reason)
            if snap is not None:
                archived.append(snap)
    return archived


def commit_published_export(
    project: Project,
    version: str,
    scope: str,
    *,
    output_path: Path | None = None,
    retire_scopes: Sequence[str] = (),
) -> bool:
    """Verify a newly published merged export and retire any older `previous` archive for that scope.

    If verification fails for any reason, returns False and keeps the retained `previous` archive intact.
    """
    try:
        norm_lang = normalize_media_language(version)
        norm_scope = canonical_scope(scope)
    except ValueError:
        return False

    raw_live = project.setting(f"audio_export:{norm_lang}:{norm_scope}")
    if not raw_live:
        return False
    try:
        saved: Any = json.loads(raw_live)
    except ValueError:
        return False
    if not is_dict(saved) or saved.get("stale") is True:
        return False
    if _parse_chapter_pairs(saved.get("chapters")) is None:
        return False
    file_stamp = _parse_file_stamp(saved.get("file"))
    if file_stamp is None:
        return False
    expected_digest = parse_receipt_digest_from_mapping(saved)
    if expected_digest == INVALID_AUDIO_DIGEST:
        return False

    try:
        audio_dir = safe_edition_audio_dir(project, norm_lang)
        expected_path = _ensure_safe_descendant(audio_dir, audio_dir / merged_filename_for_scope(norm_scope))
    except ValueError:
        return False
    if output_path is not None and output_path.resolve() != expected_path:
        return False

    try:
        with open_regular_audio(expected_path) as handle:
            st = os.fstat(handle.fileno())
            if st.st_size <= 0 or (st.st_size, st.st_mtime_ns) != file_stamp:
                return False
            if expected_digest is not None and not matches_audio_digest(handle, expected_digest):
                return False
    except OSError:
        return False

    # Newly published merged export is verified on disk: retire previous archive(s) for this scope.
    scopes_to_retire: list[str] = [norm_scope]
    for extra in retire_scopes:
        try:
            norm_extra = canonical_scope(extra)
        except ValueError:
            continue
        if norm_extra not in scopes_to_retire:
            scopes_to_retire.append(norm_extra)

    keys_to_delete = [(previous_setting_key(norm_lang, s),) for s in scopes_to_retire]
    with project.script_transaction():
        project.db.executemany("DELETE FROM settings WHERE name=?", keys_to_delete)
    try:
        previous_dir = safe_previous_dir(project, norm_lang)
    except ValueError:
        return True
    if previous_dir.is_dir() and not is_reparse_or_symlink(previous_dir):
        for s in scopes_to_retire:
            _cleanup_old_archives(previous_dir, s, keep_name=None)
    return True


def _active_included_chapter_ids(project: Project, scope: str) -> set[int]:
    """Return active, included, non-empty chapter IDs for the given scope ('all' or volume_id)."""
    from .store import active_chapters_source, is_legacy_schema, table_columns

    src = active_chapters_source(project.db)
    has_volume_col = not (
        src == "chapters"
        and is_legacy_schema(project.db, 6)
        and "volume_id" not in table_columns(project.db, "chapters")
    )
    if scope == "all" or not has_volume_col:
        if not has_volume_col and scope != "all" and int(scope) != 1:
            return set()
        rows = project.db.execute(
            f"SELECT id FROM {src} WHERE included AND trim(text, char(9,10,13,32))<>''"
        ).fetchall()
    else:
        rows = project.db.execute(
            f"SELECT id FROM {src} WHERE volume_id=? AND included AND trim(text, char(9,10,13,32))<>''",
            (int(scope),),
        ).fetchall()
    return {int(row[0]) for row in rows}


def _resolve_previous_for_scope(
    project: Project,
    version: str,
    scope: str,
) -> ResolvedPreviousExport | None:
    """Resolve and verify a retained previous export for one exact (version, scope). Read-only safe."""
    try:
        norm_lang = normalize_media_language(version)
        norm_scope = canonical_scope(scope)
        audio_dir = safe_edition_audio_dir(project, norm_lang)
        previous_dir = safe_previous_dir(project, norm_lang)
    except ValueError:
        return None

    active_included = _active_included_chapter_ids(project, norm_scope)
    if not active_included:
        return None

    # 1) Prefer explicit `.previous/` archive snapshot if setting exists.
    prev_key = previous_setting_key(norm_lang, norm_scope)
    raw_prev = project.setting(prev_key)
    if raw_prev:
        parsed_prev = parse_previous_export_receipt(raw_prev, version=norm_lang, scope=norm_scope)
        if parsed_prev is None:
            return None
        if not all(cid in active_included for cid, _ in parsed_prev.chapters):
            return None
        archive_path = _safe_archive_file_path(previous_dir, norm_scope, parsed_prev.archive_name)
        if archive_path is None or not archive_path.is_file() or is_reparse_or_symlink(archive_path):
            return None
        try:
            with open_regular_audio(archive_path) as handle:
                st = os.fstat(handle.fileno())
                if st.st_size <= 0 or (st.st_size, st.st_mtime_ns) != (
                    parsed_prev.file_size,
                    parsed_prev.file_mtime_ns,
                ):
                    return None
                if not matches_audio_digest(handle, parsed_prev.sha256):
                    return None
        except OSError:
            return None
        return ResolvedPreviousExport(
            path=archive_path,
            receipt=parsed_prev,
            file_size=st.st_size,
            file_mtime_ns=st.st_mtime_ns,
            sha256=parsed_prev.sha256,
        )

    # 2) Read-only fallback when an edit invalidated audio.current=0 before regeneration archived live file.
    raw_live = project.setting(f"audio_export:{norm_lang}:{norm_scope}")
    if not raw_live:
        return None
    try:
        saved: Any = json.loads(raw_live)
    except ValueError:
        return None
    if not is_dict(saved):
        return None
    chapters = _parse_chapter_pairs(saved.get("chapters"))
    if chapters is None:
        return None
    if not all(cid in active_included for cid, _ in chapters):
        return None
    file_stamp = _parse_file_stamp(saved.get("file"))
    if file_stamp is None:
        return None
    expected_digest = parse_receipt_digest_from_mapping(saved)
    if expected_digest == INVALID_AUDIO_DIGEST:
        return None

    logical_filename = merged_filename_for_scope(norm_scope)
    try:
        live_path = _ensure_safe_descendant(audio_dir, audio_dir / logical_filename)
    except ValueError:
        return None
    if not live_path.is_file() or is_reparse_or_symlink(live_path):
        return None

    try:
        with open_regular_audio(live_path) as handle:
            st = os.fstat(handle.fileno())
            if st.st_size <= 0 or (st.st_size, st.st_mtime_ns) != file_stamp:
                return None
            if expected_digest is not None:
                if not matches_audio_digest(handle, expected_digest):
                    return None
                verified_sha = expected_digest
            else:
                verified_sha = audio_content_digest(handle)
                if not is_valid_sha256(verified_sha):
                    return None
    except (OSError, RuntimeError, ValueError):
        return None

    fallback_receipt = PreviousExportReceipt(
        version=norm_lang,
        scope=norm_scope,
        filename=logical_filename,
        archive_name="",
        chapters=chapters,
        file_size=st.st_size,
        file_mtime_ns=st.st_mtime_ns,
        sha256=verified_sha,
        archived_at="",
        reason="stale" if saved.get("stale") is True else "edited",
        from_archive=False,
        raw_receipt=dict(saved),
    )
    return ResolvedPreviousExport(
        path=live_path,
        receipt=fallback_receipt,
        file_size=st.st_size,
        file_mtime_ns=st.st_mtime_ns,
        sha256=verified_sha,
    )


def resolve_previous_export(
    project: Project,
    version: str,
    volume_id: int | None,
    *,
    volumes_count: int | None = None,
) -> ResolvedPreviousExport | None:
    """Resolve the verified retained previous merged export for (version, volume_id). Read-only safe."""
    try:
        norm_lang = normalize_media_language(version)
    except ValueError:
        return None

    volumes = project.volumes()
    eff_vol_count = len(volumes) if volumes_count is None else volumes_count
    candidate_scopes: list[str] = []
    if volume_id is None:
        candidate_scopes.append("all")
        if eff_vol_count == 1 and volumes:
            candidate_scopes.append(str(volumes[0].id))
    else:
        candidate_scopes.append(str(volume_id))
        if eff_vol_count == 1:
            candidate_scopes.append("all")

    for scope in candidate_scopes:
        resolved = _resolve_previous_for_scope(project, norm_lang, scope)
        if resolved is not None:
            return resolved
    return None


def _decision_from_check_result(
    result: CommercialCheckResult,
    *,
    purpose: str,
    language: str,
    artifact_kind: str,
    default_message: str,
) -> CommercialDownloadDecision:
    """Convert an authoritative `CommercialCheckResult` into a `CommercialDownloadDecision` (fail-closed)."""
    if result.eligible:
        return CommercialDownloadDecision(allowed=True, purpose=purpose)
    details: dict[str, Any] = dict(result.details)
    if result.used_voice_ids:
        details.setdefault("used_voice_ids", list(result.used_voice_ids))
    if result.ineligible_voices:
        details.setdefault("ineligible_voices", dict(result.ineligible_voices))
    if result.blocked_chapters:
        details.setdefault("blocked_chapters", list(result.blocked_chapters))
    if result.blocked_roles:
        details.setdefault("blocked_roles", list(result.blocked_roles))
    if result.blocked_exports:
        details.setdefault("blocked_exports", list(result.blocked_exports))
    details.setdefault("purpose", purpose)
    details.setdefault("language", language)
    details.setdefault("artifact_kind", artifact_kind)
    return CommercialDownloadDecision(
        allowed=False,
        purpose=purpose,
        code=result.code or "commercial_export_blocked",
        message=result.reason or default_message,
        details=details,
    )


def check_commercial_download_allowed(
    project: Project,
    *,
    language: str,
    artifact_kind: str,
    chapter_id: int | None = None,
    scope: str | None = None,
    file_sha256: str | None = None,
    receipt_payload: Mapping[str, Any] | None = None,
    file_handle: BinaryIO | None = None,
    file_path: Path | None = None,
) -> CommercialDownloadDecision:
    """Enforce fail-closed server-side commercial rights check for chapter/merged/previous downloads.

    Personal editions are always allowed. Commercial editions MUST pass actual recorded used-voice
    provenance verification bound to the exact open handle/digest and archived manifest via
    `projects.commercial_provenance`.
    """
    if artifact_kind not in {"chapter", "merged", "previous"}:
        return CommercialDownloadDecision(
            allowed=False,
            purpose="commercial",
            code="commercial_export_blocked",
            message="Loại tệp xuất âm thanh không hợp lệ.",
            details={"artifact_kind": artifact_kind},
        )
    try:
        norm_lang = normalize_media_language(language)
    except ValueError:
        return CommercialDownloadDecision(
            allowed=False,
            purpose="commercial",
            code="invalid_language",
            message="Mã ngôn ngữ không hợp lệ.",
            details={"language": language},
        )

    default_block_msg = (
        "Bản thu này không đủ bằng chứng quyền thương mại cho tất cả giọng đọc đã dùng "
        "(hoặc được tạo cho mục đích cá nhân nên không thể xuất thương mại)."
    )

    from ..speech.commercial_voices import CommercialVoiceError
    from .commercial_provenance import (
        check_chapter_commercial_eligibility,
        check_merged_commercial_eligibility,
        check_previous_export_commercial_eligibility,
        is_commercial_project,
    )

    try:
        is_commercial = (
            read_edition_purpose(project, norm_lang) == "commercial"
            or is_commercial_project(project, version=norm_lang)
        )
    except CommercialVoiceError as exc:
        details_err: dict[str, Any] = dict(exc.details)
        details_err.setdefault("language", norm_lang)
        details_err.setdefault("purpose", "commercial")
        details_err.setdefault("artifact_kind", artifact_kind)
        return CommercialDownloadDecision(
            allowed=False,
            purpose="commercial",
            code=exc.code or "commercial_export_blocked",
            message=str(exc) or default_block_msg,
            details=details_err,
        )

    if not is_commercial:
        return CommercialDownloadDecision(allowed=True, purpose="personal")

    try:
        if artifact_kind == "chapter":
            if type(chapter_id) is not int or chapter_id <= 0:
                return CommercialDownloadDecision(
                    allowed=False,
                    purpose="commercial",
                    code="invalid_chapter",
                    message="Thiếu mã chương hợp lệ để kiểm tra chứng nhận thương mại.",
                    details={"language": norm_lang, "purpose": "commercial", "artifact_kind": artifact_kind},
                )
            res = check_chapter_commercial_eligibility(
                project,
                chapter_id,
                norm_lang,
                file_handle=file_handle,
                file_path=file_path,
                expected_sha256=file_sha256,
                verify_file_digest=True,
                require_current=True,
            )
            return _decision_from_check_result(
                res,
                purpose="commercial",
                language=norm_lang,
                artifact_kind=artifact_kind,
                default_message=default_block_msg,
            )

        if scope is None:
            return CommercialDownloadDecision(
                allowed=False,
                purpose="commercial",
                code="invalid_scope",
                message="Thiếu phạm vi xuất âm thanh để kiểm tra chứng nhận thương mại.",
                details={"language": norm_lang, "purpose": "commercial", "artifact_kind": artifact_kind},
            )
        norm_scope = canonical_scope(scope)

        if artifact_kind == "previous":
            res = check_previous_export_commercial_eligibility(
                project,
                norm_lang,
                scope=norm_scope,
                file_handle=file_handle,
                file_path=file_path,
                expected_sha256=file_sha256,
                receipt=receipt_payload,
                verify_file_digest=True,
            )
            return _decision_from_check_result(
                res,
                purpose="commercial",
                language=norm_lang,
                artifact_kind=artifact_kind,
                default_message=default_block_msg,
            )

        res = check_merged_commercial_eligibility(
            project,
            norm_lang,
            norm_scope,
            file_handle=file_handle,
            file_path=file_path,
            expected_sha256=file_sha256,
            verify_file_digest=True,
            verify_constituent_chapters=True,
            require_current_receipt=True,
        )
        return _decision_from_check_result(
            res,
            purpose="commercial",
            language=norm_lang,
            artifact_kind=artifact_kind,
            default_message=default_block_msg,
        )
    except CommercialVoiceError as exc:
        details_dict: dict[str, Any] = dict(exc.details)
        details_dict.setdefault("language", norm_lang)
        details_dict.setdefault("purpose", "commercial")
        details_dict.setdefault("artifact_kind", artifact_kind)
        return CommercialDownloadDecision(
            allowed=False,
            purpose="commercial",
            code=exc.code or "commercial_export_blocked",
            message=str(exc) or default_block_msg,
            details=details_dict,
        )
    except (OSError, ValueError) as exc:
        return CommercialDownloadDecision(
            allowed=False,
            purpose="commercial",
            code="commercial_export_blocked",
            message=str(exc) or default_block_msg,
            details={"language": norm_lang, "purpose": "commercial", "artifact_kind": artifact_kind},
        )
