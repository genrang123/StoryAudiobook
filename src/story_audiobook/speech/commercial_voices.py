"""Fail-closed, evidence-backed commercial voice eligibility and asset verification.

Policy summary (fail-closed for any unknown, unverified, custom, or tampered input):
- ``vieneu`` (VieNeu v3 Turbo): Author explicitly clears the 25 shipped presets when
  running on the exact pinned official model weights, pinned MOSS audio tokenizer,
  and unmodified built-in ``voices_v3_turbo.json`` preset manifest. Custom voices
  (including model-folder ``voices_v3_turbo.json`` additions or overrides) and any
  unverified/modified weights or assets are blocked.
- ``kokoro`` (pinned Kokoro v1.0 English/Mandarin): Weights are permissive, but
  individual voice/output commercial rights are unverified -> no unrestricted
  commercial export.
- ``omnivoice`` (pinned k2-fsa/OmniVoice): CC-BY-NC non-commercial model license
  -> blocked for commercial export (including user-uploaded presets).
- Other engines (including ``espeak`` formant synthesis until independently vetted
  and explicitly registered via :func:`register_commercial_engine`): fail closed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import stat
import threading
from typing import Any, Literal, Protocol
import unicodedata

from ..json_types import is_dict, is_list
from ..projects.audio_integrity import audio_content_digest, clear_digest_cache, open_regular_audio
from . import tts_manifests
from .local_tts import TtsConfig, Voice, model_identity as _compute_model_identity
from .supertonic_spec import (
    SUPERTONIC_ALLOWED_LANGUAGES,
    SUPERTONIC_DISCLOSURE_NOTICE,
    SUPERTONIC_ENGINE_ID,
    SUPERTONIC_LICENSE_BASIS,
    SUPERTONIC_LICENSE_SHA256,
    SUPERTONIC_REPO_ID,
    SUPERTONIC_REVISION,
    SUPERTONIC_STOCK_PRESETS,
    SUPERTONIC_STOCK_PRESET_IDS,
    supertonic_policy_summary,
)

__all__ = [
    "CommercialAttestationVerifier",
    "CommercialEngineAssessment",
    "CommercialEngineVerifier",
    "CommercialStatus",
    "CommercialVoiceAssessment",
    "CommercialVoiceError",
    "KOKORO_LICENSE_BASIS",
    "OMNIVOICE_LICENSE_BASIS",
    "SUPERTONIC_LICENSE_BASIS",
    "SUPERTONIC_STOCK_PRESET_IDS",
    "UNKNOWN_LICENSE_BASIS",
    "USAGE_MODE_COMMERCIAL",
    "USAGE_MODE_PERSONAL",
    "UsageMode",
    "VALID_USAGE_MODES",
    "VIENEU_LICENSE_BASIS",
    "VIENEU_V3_TURBO_PRESETS_SHA256",
    "VIENEU_V3_TURBO_PRESETS_SIZE",
    "VIENEU_V3_TURBO_SHIPPED_PRESET_IDS",
    "VoiceCommercialStatus",
    "assess_commercial_engine",
    "assess_commercial_voice",
    "assert_commercial_voices_eligible",
    "check_chapter_commercial_download",
    "check_merged_commercial_download",
    "check_previous_export_commercial_download",
    "clear_asset_digest_cache",
    "eligible_commercial_voice_ids",
    "engine_commercial_policy_summary",
    "filter_commercial_voices",
    "normalize_usage_mode",
    "pinned_supertonic_asset_digest",
    "pinned_vieneu_asset_digest",
    "register_commercial_engine",
    "registered_commercial_engines",
    "unregister_commercial_engine",
    "verify_attestation_policy",
]

UsageMode = Literal["personal", "commercial"]
CommercialStatus = Literal[
    "eligible",
    "blocked_non_commercial",
    "unverified_voice_rights",
    "unverified_assets",
    "unknown_engine",
]
VoiceCommercialStatus = Literal[
    "eligible",
    "custom_unverified",
    "overridden_preset",
    "blocked_non_commercial",
    "unverified_voice_rights",
    "unverified_assets",
    "unknown_engine",
    "unknown_voice",
]

USAGE_MODE_PERSONAL: UsageMode = "personal"
USAGE_MODE_COMMERCIAL: UsageMode = "commercial"
VALID_USAGE_MODES: frozenset[str] = frozenset({USAGE_MODE_PERSONAL, USAGE_MODE_COMMERCIAL})

VIENEU_LICENSE_BASIS = "vieneu_v3_turbo_author_cleared_presets"
KOKORO_LICENSE_BASIS = "kokoro_v1_0_unverified_voice_rights"
OMNIVOICE_LICENSE_BASIS = "omnivoice_cc_by_nc"
UNKNOWN_LICENSE_BASIS = "unverified"

# Pinned built-in voices_v3_turbo.json shipped with vieneu==3.8.4.
VIENEU_V3_TURBO_PRESETS_SHA256 = "e1f13cd2c2e0d29fdab5e15bfd7a30f3d7b768e6132bb43dd2b853f8efefdce9"
VIENEU_V3_TURBO_PRESETS_SIZE = 180_332

VIENEU_V3_TURBO_SHIPPED_PRESET_IDS: frozenset[str] = frozenset({
    "Adam bựa",
    "Trúc Ly",
    "Thiện Minh",
    "Mai Anh",
    "Hải Đăng",
    "Thùy Dung",
    "Thiền Tâm Đức",
    "Ngọc Huyền",
    "Quang Sơn",
    "Ngọc Trân",
    "Minh Đức",
    "Phạm Tuyên",
    "Thái Sơn",
    "Xuân Vĩnh",
    "Thanh Bình",
    "Ngọc Linh",
    "Đoan Trang",
    "Thục Đoan",
    "Minh Triết",
    "Mỹ Duyên",
    "Quỳnh Anh",
    "Đức Trí",
    "Kim Thanh",
    "Adam",
    "Quốc Tuấn",
})

_MAX_REPO_PRESETS_JSON_BYTES = 10 * 1024 * 1024
_LINK_REPARSE_TAGS = frozenset(
    tag
    for tag in (
        getattr(stat, "IO_REPARSE_TAG_SYMLINK", None),
        getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None),
    )
    if isinstance(tag, int)
)


class CommercialVoiceError(ValueError):
    """Fail-closed error raised when a commercial voice/export requirement is violated."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "commercial_voice_ineligible",
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details: dict[str, Any] = dict(details) if details is not None else {}


def _empty_any_dict() -> dict[str, Any]:
    return {}


@dataclass(frozen=True)
class CommercialEngineAssessment:
    """Authoritative commercial eligibility assessment for one local TTS engine installation."""

    engine: str
    status: CommercialStatus
    eligible: bool
    eligible_voice_ids: frozenset[str]
    overridden_voice_ids: frozenset[str] = frozenset()
    custom_voice_ids: frozenset[str] = frozenset()
    model_identity: str = ""
    asset_digest: str = ""
    license_basis: str = UNKNOWN_LICENSE_BASIS
    reason: str = ""
    device: str = ""
    evidence: Mapping[str, Any] = field(default_factory=_empty_any_dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "engine": self.engine,
            "device": self.device,
            "status": self.status,
            "eligible": self.eligible,
            "eligible_voice_ids": sorted(self.eligible_voice_ids),
            "overridden_voice_ids": sorted(self.overridden_voice_ids),
            "custom_voice_ids": sorted(self.custom_voice_ids),
            "model_identity": self.model_identity,
            "asset_digest": self.asset_digest,
            "license_basis": self.license_basis,
            "reason": self.reason,
            "evidence": dict(self.evidence),
        }


@dataclass(frozen=True)
class CommercialVoiceAssessment:
    """Authoritative commercial eligibility assessment for a single voice ID."""

    engine: str
    voice_id: str
    eligible: bool
    status: VoiceCommercialStatus
    license_basis: str
    reason: str
    model_identity: str = ""
    asset_digest: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "engine": self.engine,
            "voice_id": self.voice_id,
            "eligible": self.eligible,
            "status": self.status,
            "license_basis": self.license_basis,
            "reason": self.reason,
            "model_identity": self.model_identity,
            "asset_digest": self.asset_digest,
        }


class CommercialEngineVerifier(Protocol):
    """Pluggable verifier for live engine assets and voice catalog (e.g. future 'espeak' formant)."""

    def __call__(
        self,
        *,
        engine: str,
        config: Any | None,
        python: Path | None,
        model: Path | None,
        device: str,
        hf_cache: Path | None,
        voice_dir: Path | None,
        catalog: Sequence[Voice] | None,
    ) -> CommercialEngineAssessment: ...


class CommercialAttestationVerifier(Protocol):
    """Pluggable policy re-verifier for persisted provenance attestations."""

    def __call__(
        self,
        *,
        engine: str,
        device: str,
        model_identity: str,
        asset_digest: str,
        license_basis: str,
        used_voice_ids: Sequence[str],
        overridden_voice_ids: Sequence[str],
        evidence: Mapping[str, Any] | None,
    ) -> tuple[bool, str, str, dict[str, str]]: ...


@dataclass(frozen=True)
class _RegisteredEngine:
    live_verifier: CommercialEngineVerifier
    attestation_verifier: CommercialAttestationVerifier
    policy_summary: Mapping[str, Any]


_REGISTRY_LOCK = threading.RLock()
_CUSTOM_ENGINES: dict[str, _RegisteredEngine] = {}


def normalize_usage_mode(raw: object, *, default: UsageMode = USAGE_MODE_PERSONAL) -> UsageMode:
    """Validate and normalize a project usage mode ('personal' or 'commercial'); fail closed on unknown."""
    if raw is None:
        return default
    if not isinstance(raw, str):
        raise CommercialVoiceError(
            "Chế độ sử dụng dự án không hợp lệ (chỉ hỗ trợ 'personal' hoặc 'commercial').",
            code="invalid_usage_mode",
            details={"value": repr(raw)},
        )
    cleaned = raw.strip().lower()
    if not cleaned:
        return default
    if cleaned == USAGE_MODE_PERSONAL:
        return USAGE_MODE_PERSONAL
    if cleaned == USAGE_MODE_COMMERCIAL:
        return USAGE_MODE_COMMERCIAL
    raise CommercialVoiceError(
        f"Chế độ sử dụng dự án không hợp lệ: {raw!r}. Chỉ hỗ trợ 'personal' hoặc 'commercial'.",
        code="invalid_usage_mode",
        details={"value": raw},
    )


def clear_asset_digest_cache() -> None:
    """Clear cached file digests used during asset integrity verification."""
    clear_digest_cache()


def _fs_path(path: Path) -> Path:
    """Return a Windows extended-length Path (\\\\?\\) when a path approaches MAX_PATH."""
    if os.name != "nt":
        return path
    raw = str(path)
    if raw.startswith("\\\\?\\") or len(raw) < 230:
        return path
    resolved = os.path.abspath(raw)
    if resolved.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + resolved[2:])
    return Path("\\\\?\\" + resolved)


def _is_reparse_or_symlink(path: Path) -> bool:
    fs = _fs_path(path)
    try:
        if fs.is_symlink():
            return True
        isjunction = getattr(os.path, "isjunction", None)
        if callable(isjunction) and bool(isjunction(fs)):
            return True
        st = os.lstat(fs)
        reparse_tag = getattr(st, "st_reparse_tag", 0)
        if isinstance(reparse_tag, int) and reparse_tag != 0:
            if not _LINK_REPARSE_TAGS or reparse_tag in _LINK_REPARSE_TAGS:
                return True
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return False


def _verify_pinned_file(
    candidate: Path,
    *,
    allowed_root: Path,
    expected_size: int,
    expected_sha256: str,
    allow_internal_symlink: bool = False,
) -> tuple[bool, str]:
    """Verify a single pinned asset file is regular, within *allowed_root*, and matches size+SHA256."""
    try:
        resolved_root = allowed_root.resolve()
        if not allow_internal_symlink and _is_reparse_or_symlink(candidate):
            return False, f"Tệp tài sản là liên kết không được phép: {candidate.name}"
        resolved = candidate.resolve()
        if not resolved.is_relative_to(resolved_root):
            return False, f"Tệp tài sản trỏ ra ngoài thư mục hợp lệ: {candidate.name}"
        if _is_reparse_or_symlink(resolved):
            return False, f"Tệp tài sản không phải tệp thường hợp lệ: {candidate.name}"
        with open_regular_audio(_fs_path(resolved)) as handle:
            st = os.fstat(handle.fileno())
            if st.st_size != expected_size:
                return (
                    False,
                    f"Kích thước tệp {candidate.name} không khớp bản ghim ({st.st_size} != {expected_size}).",
                )
            actual = audio_content_digest(handle)
            if actual != expected_sha256:
                return False, f"Mã băm SHA-256 của tệp {candidate.name} không khớp bản ghim chính thức."
    except (OSError, RuntimeError, ValueError) as exc:
        return False, f"Không thể xác minh tệp tài sản {candidate.name}: {exc}"
    return True, ""


def _vieneu_device_repos(device: str) -> tuple[tts_manifests.HfRepoManifest, tts_manifests.HfRepoManifest] | None:
    spec = tts_manifests.ENGINE_SPECS.get("vieneu")
    if spec is None:
        return None
    plan = spec.plans.get(device)
    if plan is None or not plan.supported or len(plan.hf_repos) < 2:
        return None
    return plan.hf_repos[0], plan.hf_repos[1]


def pinned_vieneu_asset_digest(device: str) -> str:
    """Return the canonical SHA-256 digest of the pinned VieNeu v3 Turbo commercial asset set."""
    clean_device = device.strip().lower()
    repos = _vieneu_device_repos(clean_device)
    if repos is None:
        return ""
    model_repo, moss_repo = repos
    payload: dict[str, Any] = {
        "schema": "vieneu-commercial-assets-v1",
        "engine": "vieneu",
        "device": clean_device,
        "model_repo": {
            "repo_id": model_repo.repo_id,
            "revision": model_repo.revision,
            "files": [
                [item.rel_path, item.size_bytes, item.sha256]
                for item in model_repo.files
            ],
        },
        "moss_repo": {
            "repo_id": moss_repo.repo_id,
            "revision": moss_repo.revision,
            "files": [
                [item.rel_path, item.size_bytes, item.sha256]
                for item in moss_repo.files
            ],
        },
        "builtin_presets": {
            "rel_path": "vieneu/assets/voices_v3_turbo.json",
            "size_bytes": VIENEU_V3_TURBO_PRESETS_SIZE,
            "sha256": VIENEU_V3_TURBO_PRESETS_SHA256,
            "preset_ids": sorted(VIENEU_V3_TURBO_SHIPPED_PRESET_IDS),
        },
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _supertonic_device_plan(device: str) -> tts_manifests.EngineDevicePlan | None:
    clean_device = device.strip().lower()
    if clean_device != "cpu":
        return None
    spec = tts_manifests.ENGINE_SPECS.get(SUPERTONIC_ENGINE_ID)
    if spec is None or tuple(spec.languages) != SUPERTONIC_ALLOWED_LANGUAGES:
        return None
    plan = spec.plans.get(clean_device)
    if plan is None or not plan.supported or not plan.direct_files:
        return None
    return plan


def pinned_supertonic_asset_digest(device: str = "cpu") -> str:
    """Return the canonical SHA-256 digest of the pinned Supertonic 3 EN commercial asset + style set."""
    clean_device = device.strip().lower()
    plan = _supertonic_device_plan(clean_device)
    if plan is None:
        return ""
    payload: dict[str, Any] = {
        "schema": "supertonic-3-commercial-assets-v1",
        "engine": SUPERTONIC_ENGINE_ID,
        "device": clean_device,
        "allowed_languages": list(SUPERTONIC_ALLOWED_LANGUAGES),
        "repo_id": SUPERTONIC_REPO_ID,
        "revision": SUPERTONIC_REVISION,
        "files": [
            [item.rel_path, item.size_bytes, item.sha256]
            for item in plan.direct_files
        ],
        "stock_preset_ids": sorted(SUPERTONIC_STOCK_PRESET_IDS),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _site_packages_dirs(python_path: Path | None) -> list[Path]:
    if python_path is None:
        return []
    candidates: list[Path] = []
    seen: set[str] = set()

    def _add(path: Path) -> None:
        try:
            if not path.is_dir():
                return
            key = os.path.normcase(str(path.resolve()))
        except OSError:
            return
        if key not in seen:
            seen.add(key)
            candidates.append(path)

    raw_paths: list[Path] = []
    expanded = python_path.expanduser()
    try:
        raw_paths.append(expanded.absolute())
    except OSError:
        pass
    try:
        resolved = expanded.resolve()
        if resolved not in raw_paths:
            raw_paths.append(resolved)
    except OSError:
        pass

    for py_exe in raw_paths:
        for base in (py_exe.parent.parent, py_exe.parent):
            _add(base / "Lib" / "site-packages")
            posix_lib = base / "lib"
            try:
                if posix_lib.is_dir():
                    for py_dir in sorted(posix_lib.glob("python*")):
                        _add(py_dir / "site-packages")
            except OSError:
                continue
    return candidates


def _verify_vieneu_builtin_presets(python_path: Path | None) -> tuple[bool, Path | None, str]:
    """Verify the built-in ``vieneu/assets/voices_v3_turbo.json`` file matches exact pinned bytes."""
    if python_path is None:
        return False, None, "Thiếu đường dẫn trình thông dịch Python của VieNeu để xác minh danh mục giọng gốc."
    site_dirs = _site_packages_dirs(python_path)
    if not site_dirs:
        return False, None, "Không tìm thấy thư mục site-packages của môi trường VieNeu."
    for site_dir in site_dirs:
        candidate = site_dir / "vieneu" / "assets" / "voices_v3_turbo.json"
        if not candidate.exists() and not _is_reparse_or_symlink(candidate):
            continue
        ok, err = _verify_pinned_file(
            candidate,
            allowed_root=site_dir,
            expected_size=VIENEU_V3_TURBO_PRESETS_SIZE,
            expected_sha256=VIENEU_V3_TURBO_PRESETS_SHA256,
            allow_internal_symlink=False,
        )
        if not ok:
            return False, candidate, f"Tệp giọng gốc VieNeu (voices_v3_turbo.json) không khớp bản chính thức: {err}"
        return True, candidate, ""
    return False, None, "Không tìm thấy tệp giọng gốc vieneu/assets/voices_v3_turbo.json trong môi trường Python."


def _verify_hf_repo_dir(
    snapshot_dir: Path,
    repo: tts_manifests.HfRepoManifest,
    *,
    allowed_root: Path,
    allow_internal_symlink: bool,
) -> tuple[bool, str]:
    if not _fs_path(snapshot_dir).is_dir():
        return False, f"Không tìm thấy thư mục snapshot cho {repo.repo_id}."
    for artifact in repo.files:
        candidate = snapshot_dir / Path(*artifact.rel_path.split("/"))
        ok, err = _verify_pinned_file(
            candidate,
            allowed_root=allowed_root,
            expected_size=artifact.size_bytes,
            expected_sha256=artifact.sha256,
            allow_internal_symlink=allow_internal_symlink,
        )
        if not ok:
            return False, f"{repo.repo_id} ({artifact.rel_path}): {err}"
    return True, ""


def _resolve_verified_moss_snapshot(
    hf_cache: Path | None,
    repo: tts_manifests.HfRepoManifest,
) -> tuple[bool, Path | None, str]:
    if hf_cache is None or not _fs_path(hf_cache).is_dir():
        return False, None, f"Thiếu thư mục bộ nhớ đệm HF cache cho {repo.repo_id}."
    repo_root = hf_cache / repo.cache_dir_name
    if not _fs_path(repo_root).is_dir():
        return False, None, f"Không tìm thấy kho {repo.repo_id} trong HF cache."
    ref_file = repo_root / "refs" / "main"
    ref_fs = _fs_path(ref_file)
    if ref_fs.exists() or _is_reparse_or_symlink(ref_file):
        if _is_reparse_or_symlink(ref_file) or not ref_fs.is_file():
            return False, None, f"Tệp refs/main của {repo.repo_id} không hợp lệ."
        try:
            active_rev = ref_fs.read_text(encoding="utf-8").strip().lower()
        except (OSError, UnicodeError):
            return False, None, f"Không đọc được refs/main của {repo.repo_id}."
        if active_rev != repo.revision:
            return (
                False,
                None,
                f"Phiên bản hoạt động của {repo.repo_id} ({active_rev!r}) không khớp bản ghim ({repo.revision}).",
            )
    else:
        # Without refs/main, ensure there are no alternative unpinned snapshots that huggingface_hub could pick.
        snaps_dir = _fs_path(repo_root / "snapshots")
        if not snaps_dir.is_dir():
            return False, None, f"Thiếu thư mục snapshots cho {repo.repo_id}."
        try:
            snap_names = [child.name for child in snaps_dir.iterdir() if child.is_dir()]
        except OSError:
            return False, None, f"Không thể liệt kê snapshots của {repo.repo_id}."
        if snap_names != [repo.revision]:
            return False, None, f"Snapshots của {repo.repo_id} không khớp duy nhất bản ghim {repo.revision}."

    snapshot_dir = repo_root / "snapshots" / repo.revision
    ok, err = _verify_hf_repo_dir(
        snapshot_dir,
        repo,
        allowed_root=repo_root,
        allow_internal_symlink=True,
    )
    if not ok:
        return False, snapshot_dir, err
    return True, snapshot_dir, ""


def _inspect_vieneu_repo_voice_overrides(
    model_dir: Path,
) -> tuple[bool, frozenset[str], frozenset[str], str]:
    """Inspect optional ``<model_dir>/voices_v3_turbo.json`` for custom voices or preset overrides.

    Returns ``(ok, overridden_shipped_ids, custom_voice_ids, error_reason)``.
    Any unreadable, malformed, symlinked, or suspicious file fails closed (``ok=False``).
    """
    override_file = model_dir / "voices_v3_turbo.json"
    if not override_file.exists() and not _is_reparse_or_symlink(override_file):
        return True, frozenset(), frozenset(), ""
    if _is_reparse_or_symlink(override_file) or not override_file.is_file():
        return False, frozenset(), frozenset(), "Tệp voices_v3_turbo.json trong thư mục mô hình không phải tệp thường."
    try:
        resolved = override_file.resolve()
        if not resolved.is_relative_to(model_dir.resolve()):
            return False, frozenset(), frozenset(), "Tệp voices_v3_turbo.json trong thư mục mô hình trỏ ra ngoài."
        size = resolved.stat().st_size
        if size <= 0 or size > _MAX_REPO_PRESETS_JSON_BYTES:
            return False, frozenset(), frozenset(), "Tệp voices_v3_turbo.json trong thư mục mô hình có kích thước bất thường."
        raw: Any = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        return False, frozenset(), frozenset(), f"Không thể đọc voices_v3_turbo.json trong thư mục mô hình: {exc}"

    if not is_dict(raw):
        return False, frozenset(), frozenset(), "Cấu trúc voices_v3_turbo.json trong thư mục mô hình không hợp lệ."
    presets = raw.get("presets")
    if not is_dict(presets):
        return False, frozenset(), frozenset(), "Thiếu mục 'presets' hợp lệ trong voices_v3_turbo.json của thư mục mô hình."

    shipped_by_nfc: dict[str, str] = {
        unicodedata.normalize("NFC", name).strip(): name
        for name in VIENEU_V3_TURBO_SHIPPED_PRESET_IDS
    }
    overridden: set[str] = set()
    custom: set[str] = set()
    for raw_name, entry in presets.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            return False, frozenset(), frozenset(), "Tên giọng trong voices_v3_turbo.json của thư mục mô hình không hợp lệ."
        clean = raw_name.strip()
        norm = unicodedata.normalize("NFC", clean)
        if clean in VIENEU_V3_TURBO_SHIPPED_PRESET_IDS:
            overridden.add(clean)
        elif norm in shipped_by_nfc:
            overridden.add(shipped_by_nfc[norm])
        else:
            custom.add(clean)
        if is_dict(entry):
            aliases = entry.get("aliases")
            if is_list(aliases):
                for alias in aliases:
                    if isinstance(alias, str) and alias.strip():
                        a_norm = unicodedata.normalize("NFC", alias.strip())
                        if a_norm in shipped_by_nfc:
                            overridden.add(shipped_by_nfc[a_norm])
    return True, frozenset(overridden), frozenset(custom), ""


def _safe_model_identity(engine: str, config: Any | None, model: Path | None) -> str:
    if isinstance(config, TtsConfig):
        try:
            return _compute_model_identity(config)
        except (OSError, ValueError):
            return ""
    if model is not None and model.is_dir():
        # Match local_tts.model_identity format when evaluating without a full TtsConfig.
        ignored_dirs = {"__pycache__", ".git"}
        small_limit = 1_048_576
        sample_window = 65_536
        files: list[tuple[str, Path]] = []
        try:
            for root, dirnames, filenames in os.walk(model):
                dirnames[:] = sorted(
                    d
                    for d in dirnames
                    if d not in ignored_dirs and not (engine == "omnivoice" and d == ".cache")
                )
                root_path = Path(root)
                for name in sorted(filenames):
                    if name.endswith(".tmp"):
                        continue
                    full = root_path / name
                    if full.is_file():
                        files.append((full.relative_to(model).as_posix(), full))
            if not files:
                return ""
            files.sort(key=lambda item: item[0])
            hasher = hashlib.sha256()
            hasher.update(engine.encode("utf-8"))
            hasher.update(b"\0")
            for rel, full in files:
                size = full.stat().st_size
                hasher.update(f"{rel}\0{size}\0".encode("utf-8"))
                with full.open("rb") as fh:
                    if size <= small_limit:
                        while chunk := fh.read(sample_window):
                            hasher.update(chunk)
                    else:
                        hasher.update(fh.read(sample_window))
                        mid = max(0, (size // 2) - (sample_window // 2))
                        fh.seek(mid)
                        hasher.update(fh.read(sample_window))
                        fh.seek(max(0, size - sample_window))
                        hasher.update(fh.read(sample_window))
            return f"{engine}:{hasher.hexdigest()[:24]}"
        except OSError:
            return ""
    return ""


def _assess_vieneu_commercial(
    *,
    engine: str,
    config: Any | None,
    python: Path | None,
    model: Path | None,
    device: str,
    hf_cache: Path | None,
    voice_dir: Path | None,
    catalog: Sequence[Voice] | None,
) -> CommercialEngineAssessment:
    del engine, voice_dir
    clean_device = (device or "cpu").strip().lower()
    ident = _safe_model_identity("vieneu", config, model)
    repos = _vieneu_device_repos(clean_device)
    if repos is None:
        return CommercialEngineAssessment(
            engine="vieneu",
            device=clean_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            model_identity=ident,
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason=f"Thiết bị VieNeu không được xác minh thương mại: {clean_device!r}.",
        )
    if model is None or not model.is_dir():
        return CommercialEngineAssessment(
            engine="vieneu",
            device=clean_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            model_identity=ident,
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason="Thiếu thư mục mô hình VieNeu v3 Turbo để xác minh quyền thương mại.",
        )

    model_repo, moss_repo = repos
    # Allow Hugging Face snapshot-internal symlinks into sibling blobs/ only when inside models--... repo root.
    resolved_model = model.resolve()
    if resolved_model.parent.name == "snapshots" and resolved_model.parent.parent.name == model_repo.cache_dir_name:
        model_allowed_root = resolved_model.parent.parent
        allow_model_symlink = True
    else:
        model_allowed_root = resolved_model
        allow_model_symlink = False

    model_ok, model_err = _verify_hf_repo_dir(
        resolved_model,
        model_repo,
        allowed_root=model_allowed_root,
        allow_internal_symlink=allow_model_symlink,
    )
    if not model_ok:
        return CommercialEngineAssessment(
            engine="vieneu",
            device=clean_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            model_identity=ident,
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason=f"Trọng số VieNeu v3 Turbo không khớp bản ghim chính thức: {model_err}",
        )

    moss_ok, _, moss_err = _resolve_verified_moss_snapshot(hf_cache, moss_repo)
    if not moss_ok:
        return CommercialEngineAssessment(
            engine="vieneu",
            device=clean_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            model_identity=ident,
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason=f"Bộ mã hóa âm thanh MOSS cho VieNeu không khớp bản ghim chính thức: {moss_err}",
        )

    presets_ok, _, presets_err = _verify_vieneu_builtin_presets(python)
    if not presets_ok:
        return CommercialEngineAssessment(
            engine="vieneu",
            device=clean_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            model_identity=ident,
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason=presets_err,
        )

    override_ok, overridden, custom, override_err = _inspect_vieneu_repo_voice_overrides(resolved_model)
    if not override_ok:
        return CommercialEngineAssessment(
            engine="vieneu",
            device=clean_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            model_identity=ident,
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason=override_err,
        )

    eligible_ids: frozenset[str] = VIENEU_V3_TURBO_SHIPPED_PRESET_IDS - overridden
    if catalog is not None:
        catalog_base_ids = {v.id for v in catalog if not v.base_voice_id and not v.emotion}
        extra_custom = catalog_base_ids - VIENEU_V3_TURBO_SHIPPED_PRESET_IDS
        if extra_custom:
            custom = custom | frozenset(extra_custom)
        eligible_ids = frozenset(eligible_ids & catalog_base_ids)

    digest = pinned_vieneu_asset_digest(clean_device)
    if not eligible_ids:
        return CommercialEngineAssessment(
            engine="vieneu",
            device=clean_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            overridden_voice_ids=overridden,
            custom_voice_ids=custom,
            model_identity=ident,
            asset_digest="",
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason="Không còn giọng preset gốc VieNeu v3 Turbo nào chưa bị ghi đè để dùng thương mại.",
        )

    return CommercialEngineAssessment(
        engine="vieneu",
        device=clean_device,
        status="eligible",
        eligible=True,
        eligible_voice_ids=eligible_ids,
        overridden_voice_ids=overridden,
        custom_voice_ids=custom,
        model_identity=ident,
        asset_digest=digest,
        license_basis=VIENEU_LICENSE_BASIS,
        reason=(
            f"Đã xác minh bộ trọng số VieNeu v3 Turbo ({clean_device.upper()}), MOSS Tokenizer "
            f"và {len(eligible_ids)} giọng preset gốc được tác giả cho phép dùng thương mại."
        ),
        evidence={
            "model_repo_id": model_repo.repo_id,
            "model_revision": model_repo.revision,
            "moss_repo_id": moss_repo.repo_id,
            "moss_revision": moss_repo.revision,
            "builtin_presets_sha256": VIENEU_V3_TURBO_PRESETS_SHA256,
            "overridden_presets": sorted(overridden),
            "custom_voices_excluded": sorted(custom),
        },
    )


def _verify_vieneu_attestation(
    *,
    engine: str,
    device: str,
    model_identity: str,
    asset_digest: str,
    license_basis: str,
    used_voice_ids: Sequence[str],
    overridden_voice_ids: Sequence[str],
    evidence: Mapping[str, Any] | None,
) -> tuple[bool, str, str, dict[str, str]]:
    del engine, evidence
    clean_device = device.strip().lower()
    expected_digest = pinned_vieneu_asset_digest(clean_device)
    if not expected_digest:
        return False, "unverified_assets", f"Thiết bị VieNeu không hợp lệ trong chứng nhận: {device!r}.", {}
    if not model_identity.startswith("vieneu:") or len(model_identity) <= len("vieneu:"):
        return False, "unverified_assets", "Định danh mô hình VieNeu trong chứng nhận không hợp lệ.", {}
    if license_basis != VIENEU_LICENSE_BASIS:
        return False, "unverified_assets", "Cơ sở bản quyền VieNeu trong chứng nhận không khớp bản đã xác minh.", {}
    if asset_digest != expected_digest:
        return (
            False,
            "unverified_assets",
            "Mã xác minh tài sản VieNeu v3 Turbo không khớp bản ghim chính thức.",
            {},
        )
    if not used_voice_ids:
        return False, "unverified_assets", "Chứng nhận không ghi nhận danh sách giọng thực tế đã dùng.", {}

    overridden_set = set(overridden_voice_ids)
    ineligible: dict[str, str] = {}
    for vid in used_voice_ids:
        if not vid.strip():
            ineligible[vid] = "unknown_voice"
        elif vid in overridden_set:
            ineligible[vid] = "overridden_preset"
        elif vid not in VIENEU_V3_TURBO_SHIPPED_PRESET_IDS:
            ineligible[vid] = "custom_unverified"
    if ineligible:
        names = ", ".join(sorted(ineligible)[:6])
        return (
            False,
            "commercial_voice_ineligible",
            f"Có giọng VieNeu tùy chỉnh hoặc bị ghi đè chưa được xác minh thương mại: {names}.",
            ineligible,
        )
    return True, "eligible", "Tất cả giọng VieNeu v3 Turbo đều thuộc danh mục preset gốc đã xác minh thương mại.", {}


def _assess_kokoro_commercial(
    *,
    engine: str,
    config: Any | None,
    python: Path | None,
    model: Path | None,
    device: str,
    hf_cache: Path | None,
    voice_dir: Path | None,
    catalog: Sequence[Voice] | None,
) -> CommercialEngineAssessment:
    del engine, python, hf_cache, voice_dir, catalog
    ident = _safe_model_identity("kokoro", config, model)
    return CommercialEngineAssessment(
        engine="kokoro",
        device=(device or "cpu").strip().lower(),
        status="unverified_voice_rights",
        eligible=False,
        eligible_voice_ids=frozenset(),
        model_identity=ident,
        asset_digest="",
        license_basis=KOKORO_LICENSE_BASIS,
        reason=(
            "Kokoro v1.0 (tiếng Anh/tiếng Trung) có trọng số mở, nhưng quyền thương mại của từng giọng "
            "và đầu ra âm thanh chưa được xác minh nên không cho phép xuất thương mại không giới hạn."
        ),
        evidence={
            "archive_sha256": tts_manifests.KOKORO_ARCHIVE_SHA256,
            "weights_permissive": True,
            "individual_voice_rights_verified": False,
        },
    )


def _verify_kokoro_attestation(
    *,
    engine: str,
    device: str,
    model_identity: str,
    asset_digest: str,
    license_basis: str,
    used_voice_ids: Sequence[str],
    overridden_voice_ids: Sequence[str],
    evidence: Mapping[str, Any] | None,
) -> tuple[bool, str, str, dict[str, str]]:
    del engine, device, model_identity, asset_digest, license_basis, overridden_voice_ids, evidence
    ineligible = {str(v): "unverified_voice_rights" for v in used_voice_ids}
    return (
        False,
        "unverified_voice_rights",
        "Kokoro v1.0 chưa xác minh quyền thương mại cho từng giọng/đầu ra nên không được xuất thương mại.",
        ineligible,
    )


def _assess_omnivoice_commercial(
    *,
    engine: str,
    config: Any | None,
    python: Path | None,
    model: Path | None,
    device: str,
    hf_cache: Path | None,
    voice_dir: Path | None,
    catalog: Sequence[Voice] | None,
) -> CommercialEngineAssessment:
    del engine, python, hf_cache, voice_dir, catalog
    ident = _safe_model_identity("omnivoice", config, model)
    return CommercialEngineAssessment(
        engine="omnivoice",
        device=(device or "cpu").strip().lower(),
        status="blocked_non_commercial",
        eligible=False,
        eligible_voice_ids=frozenset(),
        model_identity=ident,
        asset_digest="",
        license_basis=OMNIVOICE_LICENSE_BASIS,
        reason=(
            "Mô hình OmniVoice (k2-fsa/OmniVoice) phát hành theo giấy phép CC-BY-NC (phi thương mại), "
            "bị chặn hoàn toàn trong chế độ thương mại."
        ),
        evidence={
            "repo_id": tts_manifests.OMNIVOICE_REPO_ID,
            "revision": tts_manifests.OMNIVOICE_REVISION,
            "license": "CC-BY-NC",
        },
    )


def _verify_omnivoice_attestation(
    *,
    engine: str,
    device: str,
    model_identity: str,
    asset_digest: str,
    license_basis: str,
    used_voice_ids: Sequence[str],
    overridden_voice_ids: Sequence[str],
    evidence: Mapping[str, Any] | None,
) -> tuple[bool, str, str, dict[str, str]]:
    del engine, device, model_identity, asset_digest, license_basis, overridden_voice_ids, evidence
    ineligible = {str(v): "blocked_non_commercial" for v in used_voice_ids}
    return (
        False,
        "blocked_non_commercial",
        "OmniVoice sử dụng giấy phép phi thương mại (CC-BY-NC) nên bị chặn xuất thương mại.",
        ineligible,
    )


def _assess_supertonic_commercial(
    *,
    engine: str,
    config: Any | None,
    python: Path | None,
    model: Path | None,
    device: str,
    hf_cache: Path | None,
    voice_dir: Path | None,
    catalog: Sequence[Voice] | None,
) -> CommercialEngineAssessment:
    del engine, python, hf_cache, voice_dir
    clean_device = (device or "cpu").strip().lower()
    ident = _safe_model_identity(SUPERTONIC_ENGINE_ID, config, model)
    plan = _supertonic_device_plan(clean_device)
    if plan is None:
        return CommercialEngineAssessment(
            engine=SUPERTONIC_ENGINE_ID,
            device=clean_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            model_identity=ident,
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason=f"Thiết bị Supertonic 3 không được xác minh thương mại: {clean_device!r} (chỉ hỗ trợ CPU).",
        )
    if model is None or not model.is_dir():
        return CommercialEngineAssessment(
            engine=SUPERTONIC_ENGINE_ID,
            device=clean_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            model_identity=ident,
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason="Thiếu thư mục mô hình Supertonic 3 (ONNX) để xác minh quyền thương mại.",
        )

    resolved_model = model.resolve()
    style_rel_to_id: dict[str, str] = {p.rel_path: p.voice_id for p in SUPERTONIC_STOCK_PRESETS}
    expected_style_names: set[str] = {f"{p.style_name}.json" for p in SUPERTONIC_STOCK_PRESETS}

    onnx_hashes: dict[str, str] = {}
    style_hashes: dict[str, str] = {}
    overridden: set[str] = set()
    first_style_error = ""

    for artifact in plan.direct_files:
        candidate = resolved_model / Path(*artifact.rel_path.split("/"))
        ok, err = _verify_pinned_file(
            candidate,
            allowed_root=resolved_model,
            expected_size=artifact.size_bytes,
            expected_sha256=artifact.sha256,
            allow_internal_symlink=False,
        )
        stock_vid = style_rel_to_id.get(artifact.rel_path)
        if not ok:
            if stock_vid is not None:
                overridden.add(stock_vid)
                if not first_style_error:
                    first_style_error = f"{artifact.rel_path}: {err}"
                continue
            return CommercialEngineAssessment(
                engine=SUPERTONIC_ENGINE_ID,
                device=clean_device,
                status="unverified_assets",
                eligible=False,
                eligible_voice_ids=frozenset(),
                model_identity=ident,
                license_basis=UNKNOWN_LICENSE_BASIS,
                reason=f"Tài sản Supertonic 3 (ONNX/cấu hình/giấy phép) không khớp bản ghim chính thức: {artifact.rel_path}: {err}",
            )
        if stock_vid is not None:
            style_hashes[stock_vid] = artifact.sha256
        elif artifact.rel_path.endswith(".onnx"):
            onnx_hashes[artifact.rel_path] = artifact.sha256

    if overridden:
        return CommercialEngineAssessment(
            engine=SUPERTONIC_ENGINE_ID,
            device=clean_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            overridden_voice_ids=frozenset(overridden),
            model_identity=ident,
            asset_digest="",
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason=(
                "Tệp giọng preset gốc Supertonic 3 bị thiếu hoặc đã bị thay đổi so với mã băm chính thức "
                f"({first_style_error})."
            ),
        )

    # Detect and exclude any extra custom, cloned, or mixed style files placed in voice_styles/.
    custom: set[str] = set()
    styles_dir = resolved_model / "voice_styles"
    if styles_dir.is_dir():
        try:
            for entry in sorted(styles_dir.iterdir(), key=lambda p: p.name):
                if entry.name in expected_style_names:
                    continue
                if entry.suffix.lower() == ".json":
                    custom.add(entry.stem)
        except OSError:
            return CommercialEngineAssessment(
                engine=SUPERTONIC_ENGINE_ID,
                device=clean_device,
                status="unverified_assets",
                eligible=False,
                eligible_voice_ids=frozenset(),
                model_identity=ident,
                asset_digest="",
                license_basis=UNKNOWN_LICENSE_BASIS,
                reason="Không thể kiểm tra thư mục voice_styles của Supertonic 3.",
            )

    eligible_ids: frozenset[str] = SUPERTONIC_STOCK_PRESET_IDS
    if catalog is not None:
        valid_catalog_ids: set[str] = set()
        for voice in catalog:
            lang_primary = voice.language.strip().lower().replace("_", "-").split("-", 1)[0]
            if (
                not voice.base_voice_id
                and not voice.emotion
                and lang_primary in SUPERTONIC_ALLOWED_LANGUAGES
                and voice.id in SUPERTONIC_STOCK_PRESET_IDS
            ):
                valid_catalog_ids.add(voice.id)
            else:
                custom.add(voice.id)
        eligible_ids = frozenset(eligible_ids & valid_catalog_ids)

    digest = pinned_supertonic_asset_digest(clean_device)
    if not eligible_ids or not digest:
        return CommercialEngineAssessment(
            engine=SUPERTONIC_ENGINE_ID,
            device=clean_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            custom_voice_ids=frozenset(custom),
            model_identity=ident,
            asset_digest="",
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason="Không còn giọng preset tiếng Anh gốc Supertonic 3 nào hợp lệ cho xuất thương mại.",
        )

    return CommercialEngineAssessment(
        engine=SUPERTONIC_ENGINE_ID,
        device=clean_device,
        status="eligible",
        eligible=True,
        eligible_voice_ids=eligible_ids,
        overridden_voice_ids=frozenset(),
        custom_voice_ids=frozenset(custom),
        model_identity=ident,
        asset_digest=digest,
        license_basis=SUPERTONIC_LICENSE_BASIS,
        reason=(
            f"Đã xác minh bộ trọng số Supertonic 3 ONNX ({clean_device.upper()}), giấy phép BigScience Open RAIL-M "
            f"và {len(eligible_ids)} giọng preset tiếng Anh gốc (F1–F5, M1–M5). {SUPERTONIC_DISCLOSURE_NOTICE}"
        ),
        evidence={
            "repo_id": SUPERTONIC_REPO_ID,
            "revision": SUPERTONIC_REVISION,
            "license": "BigScience Open RAIL-M (August 18, 2022)",
            "license_sha256": SUPERTONIC_LICENSE_SHA256,
            "allowed_languages": list(SUPERTONIC_ALLOWED_LANGUAGES),
            "stock_presets": sorted(eligible_ids),
            "onnx_hashes": onnx_hashes,
            "style_hashes": style_hashes,
            "custom_voices_excluded": sorted(custom),
            "user_obligations": {
                "machine_generated_disclosure_required": True,
                "no_impersonation_or_cloning": True,
                "third_party_legal_guarantee": False,
                "use_restrictions_ref": "BigScience Open RAIL-M Attachment A (a)-(m)",
            },
        },
    )


def _verify_supertonic_attestation(
    *,
    engine: str,
    device: str,
    model_identity: str,
    asset_digest: str,
    license_basis: str,
    used_voice_ids: Sequence[str],
    overridden_voice_ids: Sequence[str],
    evidence: Mapping[str, Any] | None,
) -> tuple[bool, str, str, dict[str, str]]:
    del engine
    clean_device = device.strip().lower()
    expected_digest = pinned_supertonic_asset_digest(clean_device)
    if not expected_digest:
        return (
            False,
            "unverified_assets",
            f"Thiết bị Supertonic 3 không hợp lệ trong chứng nhận: {device!r} (chỉ hỗ trợ CPU).",
            {},
        )
    if not model_identity.startswith(f"{SUPERTONIC_ENGINE_ID}:") or len(model_identity) <= len(f"{SUPERTONIC_ENGINE_ID}:"):
        return False, "unverified_assets", "Định danh mô hình Supertonic 3 trong chứng nhận không hợp lệ.", {}
    if license_basis != SUPERTONIC_LICENSE_BASIS:
        return (
            False,
            "unverified_assets",
            "Cơ sở bản quyền Supertonic 3 trong chứng nhận không khớp bản đã xác minh.",
            {},
        )
    if asset_digest != expected_digest:
        return (
            False,
            "unverified_assets",
            "Mã xác minh tài sản Supertonic 3 (ONNX + style gốc) không khớp bản ghim chính thức.",
            {},
        )
    if evidence is not None:
        ev_langs = evidence.get("allowed_languages")
        if ev_langs is not None and (not is_list(ev_langs) or list(ev_langs) != list(SUPERTONIC_ALLOWED_LANGUAGES)):
            return (
                False,
                "unverified_assets",
                "Phạm vi ngôn ngữ trong chứng nhận Supertonic 3 không khớp danh sách cho phép (chỉ 'en').",
                {},
            )
        ev_repo = evidence.get("repo_id")
        if ev_repo is not None and ev_repo != SUPERTONIC_REPO_ID:
            return False, "unverified_assets", "Kho mô hình Supertonic 3 trong chứng nhận không khớp bản chính thức.", {}
        ev_rev = evidence.get("revision")
        if ev_rev is not None and ev_rev != SUPERTONIC_REVISION:
            return False, "unverified_assets", "Phiên bản snapshot Supertonic 3 trong chứng nhận không khớp bản ghim.", {}
    if not used_voice_ids:
        return False, "unverified_assets", "Chứng nhận không ghi nhận danh sách giọng thực tế đã dùng.", {}

    overridden_set = set(overridden_voice_ids)
    ineligible: dict[str, str] = {}
    for vid in used_voice_ids:
        if not vid.strip():
            ineligible[vid] = "unknown_voice"
        elif vid in overridden_set:
            ineligible[vid] = "overridden_preset"
        elif vid not in SUPERTONIC_STOCK_PRESET_IDS:
            ineligible[vid] = "custom_unverified"
    if ineligible:
        names = ", ".join(sorted(ineligible)[:6])
        return (
            False,
            "commercial_voice_ineligible",
            f"Có giọng Supertonic 3 tùy chỉnh/nhái/trộn hoặc bị ghi đè chưa được xác minh thương mại: {names}.",
            ineligible,
        )
    return (
        True,
        "eligible",
        "Tất cả giọng Supertonic 3 đều thuộc danh mục preset tiếng Anh gốc đã xác minh (Open RAIL-M).",
        {},
    )


def _assess_unknown_engine(
    *,
    engine: str,
    config: Any | None,
    model: Path | None,
    device: str,
) -> CommercialEngineAssessment:
    clean_engine = engine.strip().lower()
    ident = _safe_model_identity(clean_engine, config, model) if clean_engine else ""
    return CommercialEngineAssessment(
        engine=clean_engine,
        device=(device or "").strip().lower(),
        status="unknown_engine",
        eligible=False,
        eligible_voice_ids=frozenset(),
        model_identity=ident,
        asset_digest="",
        license_basis=UNKNOWN_LICENSE_BASIS,
        reason=(
            f"Bộ đọc '{clean_engine or '(không rõ)'}' chưa được thẩm định độc lập cho xuất thương mại "
            "(mặc định chặn để đảm bảo an toàn pháp lý)."
        ),
    )


_BUILTIN_ENGINES: dict[str, _RegisteredEngine] = {
    "vieneu": _RegisteredEngine(
        live_verifier=_assess_vieneu_commercial,
        attestation_verifier=_verify_vieneu_attestation,
        policy_summary={
            "engine": "vieneu",
            "status": "conditional_shipped_presets",
            "supports_commercial": True,
            "license_basis": VIENEU_LICENSE_BASIS,
            "shipped_preset_count": len(VIENEU_V3_TURBO_SHIPPED_PRESET_IDS),
            "reason": (
                "VieNeu v3 Turbo: tác giả cho phép dùng thương mại 25 giọng preset gốc khi chạy trên "
                "đúng bản mô hình/MOSS đã ghim; giọng tùy chỉnh hoặc ghi đè không đủ điều kiện."
            ),
        },
    ),
    "kokoro": _RegisteredEngine(
        live_verifier=_assess_kokoro_commercial,
        attestation_verifier=_verify_kokoro_attestation,
        policy_summary={
            "engine": "kokoro",
            "status": "unverified_voice_rights",
            "supports_commercial": False,
            "license_basis": KOKORO_LICENSE_BASIS,
            "shipped_preset_count": 0,
            "reason": (
                "Kokoro v1.0 (Anh/Trung): trọng số mở nhưng quyền thương mại của từng giọng/đầu ra "
                "chưa được xác minh nên không hỗ trợ xuất thương mại không giới hạn."
            ),
        },
    ),
    "omnivoice": _RegisteredEngine(
        live_verifier=_assess_omnivoice_commercial,
        attestation_verifier=_verify_omnivoice_attestation,
        policy_summary={
            "engine": "omnivoice",
            "status": "blocked_non_commercial",
            "supports_commercial": False,
            "license_basis": OMNIVOICE_LICENSE_BASIS,
            "shipped_preset_count": 0,
            "reason": "OmniVoice (k2-fsa/OmniVoice): giấy phép CC-BY-NC phi thương mại, bị chặn xuất thương mại.",
        },
    ),
    SUPERTONIC_ENGINE_ID: _RegisteredEngine(
        live_verifier=_assess_supertonic_commercial,
        attestation_verifier=_verify_supertonic_attestation,
        policy_summary=supertonic_policy_summary(),
    ),
}


def register_commercial_engine(
    engine: str,
    *,
    live_verifier: CommercialEngineVerifier,
    attestation_verifier: CommercialAttestationVerifier,
    policy_summary: Mapping[str, Any] | None = None,
) -> None:
    """Register an independently vetted commercial engine verifier (e.g. ``espeak`` formant).

    Built-in engine policies (``vieneu``, ``kokoro``, ``omnivoice``, ``supertonic``) cannot be overridden here.
    """
    clean = engine.strip().lower()
    if not clean:
        raise ValueError("Tên bộ đọc không được để trống.")
    if clean in _BUILTIN_ENGINES:
        raise ValueError(f"Không được ghi đè chính sách thương mại tích hợp sẵn của '{clean}'.")
    summary: dict[str, Any] = {
        "engine": clean,
        "status": "conditional_vetted_engine",
        "supports_commercial": True,
        "license_basis": UNKNOWN_LICENSE_BASIS,
        "reason": f"Bộ đọc '{clean}' đã đăng ký bộ xác minh thương mại độc lập.",
    }
    if policy_summary is not None:
        summary.update(dict(policy_summary))
        summary["engine"] = clean
    with _REGISTRY_LOCK:
        _CUSTOM_ENGINES[clean] = _RegisteredEngine(
            live_verifier=live_verifier,
            attestation_verifier=attestation_verifier,
            policy_summary=summary,
        )


def unregister_commercial_engine(engine: str) -> None:
    """Remove a previously registered custom commercial engine verifier."""
    clean = engine.strip().lower()
    with _REGISTRY_LOCK:
        _CUSTOM_ENGINES.pop(clean, None)


def registered_commercial_engines() -> frozenset[str]:
    """Return all built-in and dynamically registered commercial engine keys."""
    with _REGISTRY_LOCK:
        return frozenset(_BUILTIN_ENGINES.keys() | _CUSTOM_ENGINES.keys())


def _lookup_engine(engine: str) -> _RegisteredEngine | None:
    clean = engine.strip().lower()
    if clean in _BUILTIN_ENGINES:
        return _BUILTIN_ENGINES[clean]
    with _REGISTRY_LOCK:
        return _CUSTOM_ENGINES.get(clean)


def engine_commercial_policy_summary(engine: str) -> dict[str, Any]:
    """Return a zero-disk policy summary for UI/settings; unknown engines fail closed."""
    clean = (engine or "").strip().lower()
    entry = _lookup_engine(clean)
    if entry is not None:
        return dict(entry.policy_summary)
    return {
        "engine": clean,
        "status": "unknown_engine",
        "supports_commercial": False,
        "license_basis": UNKNOWN_LICENSE_BASIS,
        "shipped_preset_count": 0,
        "reason": (
            f"Bộ đọc '{clean or '(không rõ)'}' chưa được thẩm định độc lập cho xuất thương mại."
        ),
    }


def _extract_engine_inputs(
    engine: str | None,
    config: Any | None,
    python: Path | None,
    model: Path | None,
    device: str | None,
    hf_cache: Path | None,
    voice_dir: Path | None,
) -> tuple[bool, str, Path | None, Path | None, str, Path | None, Path | None, str]:
    cfg_engine = getattr(config, "engine", None) if config is not None else None
    clean_engine = (engine or "").strip().lower()
    clean_cfg_engine = str(cfg_engine).strip().lower() if isinstance(cfg_engine, str) and cfg_engine.strip() else ""
    if clean_engine and clean_cfg_engine and clean_engine != clean_cfg_engine:
        return (
            False,
            clean_engine,
            None,
            None,
            "",
            None,
            None,
            f"Tên bộ đọc không khớp cấu hình ({clean_engine!r} != {clean_cfg_engine!r}).",
        )
    resolved_engine = clean_engine or clean_cfg_engine
    eff_python = python if python is not None else getattr(config, "python", None)
    eff_model = model if model is not None else getattr(config, "model", None)
    eff_device = (
        device.strip().lower()
        if isinstance(device, str) and device.strip()
        else str(getattr(config, "device", "cpu") or "cpu").strip().lower()
    )
    eff_hf_cache = hf_cache if hf_cache is not None else getattr(config, "hf_cache", None)
    eff_voice_dir = voice_dir if voice_dir is not None else getattr(config, "voice_dir", None)
    return (
        True,
        resolved_engine,
        Path(eff_python) if isinstance(eff_python, (str, Path)) and str(eff_python) else None,
        Path(eff_model) if isinstance(eff_model, (str, Path)) and str(eff_model) else None,
        eff_device,
        Path(eff_hf_cache) if isinstance(eff_hf_cache, (str, Path)) and str(eff_hf_cache) else None,
        Path(eff_voice_dir) if isinstance(eff_voice_dir, (str, Path)) and str(eff_voice_dir) else None,
        "",
    )


def assess_commercial_engine(
    engine: str | None = None,
    *,
    config: Any | None = None,
    python: Path | None = None,
    model: Path | None = None,
    device: str | None = None,
    hf_cache: Path | None = None,
    voice_dir: Path | None = None,
    catalog: Sequence[Voice] | None = None,
) -> CommercialEngineAssessment:
    """Assess commercial eligibility of one engine installation using exact asset verification."""
    ok, resolved_engine, eff_python, eff_model, eff_device, eff_hf_cache, eff_voice_dir, err = (
        _extract_engine_inputs(engine, config, python, model, device, hf_cache, voice_dir)
    )
    if not ok:
        return CommercialEngineAssessment(
            engine=resolved_engine,
            device=eff_device,
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason=err,
        )
    entry = _lookup_engine(resolved_engine)
    if entry is None:
        return _assess_unknown_engine(
            engine=resolved_engine,
            config=config,
            model=eff_model,
            device=eff_device,
        )
    return entry.live_verifier(
        engine=resolved_engine,
        config=config,
        python=eff_python,
        model=eff_model,
        device=eff_device,
        hf_cache=eff_hf_cache,
        voice_dir=eff_voice_dir,
        catalog=catalog,
    )


def eligible_commercial_voice_ids(
    engine: str,
    *,
    config: Any | None = None,
    python: Path | None = None,
    model: Path | None = None,
    device: str | None = None,
    hf_cache: Path | None = None,
    voice_dir: Path | None = None,
    catalog: Sequence[Voice] | None = None,
) -> frozenset[str]:
    """Return the exact set of commercially eligible voice IDs for *engine* (empty on any failure)."""
    assessment = assess_commercial_engine(
        engine,
        config=config,
        python=python,
        model=model,
        device=device,
        hf_cache=hf_cache,
        voice_dir=voice_dir,
        catalog=catalog,
    )
    if not assessment.eligible:
        return frozenset()
    return assessment.eligible_voice_ids


def filter_commercial_voices(
    catalog: Sequence[Voice],
    engine: str | None = None,
    *,
    config: Any | None = None,
    python: Path | None = None,
    model: Path | None = None,
    device: str | None = None,
    hf_cache: Path | None = None,
    voice_dir: Path | None = None,
) -> tuple[list[Voice], CommercialEngineAssessment]:
    """Filter *catalog* down to commercially eligible voices and return ``(filtered, assessment)``."""
    assessment = assess_commercial_engine(
        engine,
        config=config,
        python=python,
        model=model,
        device=device,
        hf_cache=hf_cache,
        voice_dir=voice_dir,
        catalog=catalog,
    )
    if not assessment.eligible:
        return [], assessment
    filtered = [
        voice
        for voice in catalog
        if not voice.base_voice_id and not voice.emotion and voice.id in assessment.eligible_voice_ids
    ]
    return filtered, assessment


def assess_commercial_voice(
    voice_id: str,
    engine: str | None = None,
    *,
    config: Any | None = None,
    assessment: CommercialEngineAssessment | None = None,
    python: Path | None = None,
    model: Path | None = None,
    device: str | None = None,
    hf_cache: Path | None = None,
    voice_dir: Path | None = None,
    catalog: Sequence[Voice] | None = None,
) -> CommercialVoiceAssessment:
    """Evaluate commercial eligibility for a single *voice_id* (fail-closed)."""
    eff_assessment = (
        assessment
        if assessment is not None
        else assess_commercial_engine(
            engine,
            config=config,
            python=python,
            model=model,
            device=device,
            hf_cache=hf_cache,
            voice_dir=voice_dir,
            catalog=catalog,
        )
    )
    clean_vid = voice_id.strip()
    if not clean_vid:
        return CommercialVoiceAssessment(
            engine=eff_assessment.engine,
            voice_id="",
            eligible=False,
            status="unknown_voice",
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason="Mã giọng đọc trống hoặc không hợp lệ.",
            model_identity=eff_assessment.model_identity,
            asset_digest=eff_assessment.asset_digest,
        )
    if not eff_assessment.eligible:
        return CommercialVoiceAssessment(
            engine=eff_assessment.engine,
            voice_id=clean_vid,
            eligible=False,
            status=eff_assessment.status,
            license_basis=eff_assessment.license_basis,
            reason=eff_assessment.reason,
            model_identity=eff_assessment.model_identity,
            asset_digest=eff_assessment.asset_digest,
        )
    if clean_vid in eff_assessment.overridden_voice_ids:
        return CommercialVoiceAssessment(
            engine=eff_assessment.engine,
            voice_id=clean_vid,
            eligible=False,
            status="overridden_preset",
            license_basis=UNKNOWN_LICENSE_BASIS,
            reason=(
                f"Giọng '{clean_vid}' đã bị ghi đè trong tệp voices_v3_turbo.json của thư mục mô hình "
                "nên không còn đảm bảo là preset gốc được phép dùng thương mại."
            ),
            model_identity=eff_assessment.model_identity,
            asset_digest="",
        )
    if clean_vid in eff_assessment.eligible_voice_ids:
        return CommercialVoiceAssessment(
            engine=eff_assessment.engine,
            voice_id=clean_vid,
            eligible=True,
            status="eligible",
            license_basis=eff_assessment.license_basis,
            reason=f"Giọng '{clean_vid}' đủ điều kiện xuất thương mại.",
            model_identity=eff_assessment.model_identity,
            asset_digest=eff_assessment.asset_digest,
        )
    return CommercialVoiceAssessment(
        engine=eff_assessment.engine,
        voice_id=clean_vid,
        eligible=False,
        status="custom_unverified",
        license_basis=UNKNOWN_LICENSE_BASIS,
        reason=(
            f"Giọng '{clean_vid}' là giọng tùy chỉnh hoặc không thuộc danh mục preset gốc đã xác minh thương mại."
        ),
        model_identity=eff_assessment.model_identity,
        asset_digest="",
    )


def assert_commercial_voices_eligible(
    voice_ids: Iterable[str],
    engine: str | None = None,
    *,
    config: Any | None = None,
    assessment: CommercialEngineAssessment | None = None,
    python: Path | None = None,
    model: Path | None = None,
    device: str | None = None,
    hf_cache: Path | None = None,
    voice_dir: Path | None = None,
    catalog: Sequence[Voice] | None = None,
) -> CommercialEngineAssessment:
    """Assert that *voice_ids* is non-empty and every voice ID is commercially eligible."""
    eff_assessment = (
        assessment
        if assessment is not None
        else assess_commercial_engine(
            engine,
            config=config,
            python=python,
            model=model,
            device=device,
            hf_cache=hf_cache,
            voice_dir=voice_dir,
            catalog=catalog,
        )
    )
    ordered = sorted({vid for vid in voice_ids})
    if not eff_assessment.eligible:
        raise CommercialVoiceError(
            eff_assessment.reason,
            code=eff_assessment.status,
            details={
                "engine": eff_assessment.engine,
                "status": eff_assessment.status,
                "voice_ids": ordered,
                "assessment": eff_assessment.to_dict(),
            },
        )
    if not ordered:
        raise CommercialVoiceError(
            "Không xác định được giọng đọc nào để chứng minh điều kiện thương mại.",
            code="missing_used_voices",
            details={"engine": eff_assessment.engine},
        )
    ineligible: dict[str, dict[str, Any]] = {}
    for vid in ordered:
        va = assess_commercial_voice(vid, assessment=eff_assessment)
        if not va.eligible:
            ineligible[vid] = va.to_dict()
    if ineligible:
        names = ", ".join(sorted(ineligible)[:6])
        first_status = next(iter(ineligible.values()))["status"]
        raise CommercialVoiceError(
            f"Không thể dùng trong chế độ thương mại vì có giọng chưa được xác minh: {names}.",
            code=str(first_status),
            details={
                "engine": eff_assessment.engine,
                "ineligible_voices": ineligible,
                "voice_ids": ordered,
            },
        )
    return eff_assessment


def verify_attestation_policy(
    *,
    engine: str,
    device: str,
    model_identity: str,
    asset_digest: str,
    license_basis: str,
    used_voice_ids: Sequence[str],
    overridden_voice_ids: Sequence[str] = (),
    evidence: Mapping[str, Any] | None = None,
) -> tuple[bool, str, str, dict[str, str]]:
    """Re-verify persisted attestation claims against authoritative commercial policy (fail-closed)."""
    clean_engine = (engine or "").strip().lower()
    entry = _lookup_engine(clean_engine)
    if entry is None:
        ineligible = {str(v): "unknown_engine" for v in used_voice_ids}
        return (
            False,
            "unknown_engine",
            f"Bộ đọc '{clean_engine or '(không rõ)'}' chưa được thẩm định độc lập cho xuất thương mại.",
            ineligible,
        )
    return entry.attestation_verifier(
        engine=clean_engine,
        device=(device or "").strip().lower(),
        model_identity=model_identity,
        asset_digest=asset_digest,
        license_basis=license_basis,
        used_voice_ids=used_voice_ids,
        overridden_voice_ids=overridden_voice_ids,
        evidence=evidence,
    )


def check_chapter_commercial_download(
    project: Any,
    version: str,
    chapter_id: int | None,
    *,
    file_sha256: str | None = None,
    file_handle: Any = None,
    file_path: Path | None = None,
    expected_fingerprint: str | None = None,
    receipt: Mapping[str, Any] | None = None,
    verify_file_digest: bool = True,
) -> Any:
    """Verify commercial eligibility and digest/fingerprint provenance for a chapter MP3 download."""
    from ..projects.commercial_provenance import CommercialCheckResult, check_chapter_commercial_eligibility

    del receipt
    if type(chapter_id) is not int or chapter_id <= 0:
        return CommercialCheckResult(
            eligible=False,
            code="invalid_chapter",
            reason="Thiếu hoặc sai mã chương để xác minh quyền thương mại.",
        )
    return check_chapter_commercial_eligibility(
        project,
        chapter_id,
        version,
        file_handle=file_handle,
        file_path=file_path,
        expected_fingerprint=expected_fingerprint,
        expected_sha256=file_sha256,
        verify_file_digest=verify_file_digest,
        require_current=True,
    )


def check_merged_commercial_download(
    project: Any,
    version: str,
    scope: str | None,
    *,
    file_sha256: str | None = None,
    file_handle: Any = None,
    file_path: Path | None = None,
    expected_chapters: Sequence[int] | None = None,
    expected_fingerprints: Mapping[int, str | None] | None = None,
    receipt: Mapping[str, Any] | None = None,
    verify_file_digest: bool = True,
) -> Any:
    """Verify commercial eligibility and digest/manifest provenance for a merged MP3 download."""
    from ..projects.commercial_provenance import CommercialCheckResult, check_merged_commercial_eligibility

    del receipt
    if not isinstance(scope, str) or not scope.strip():
        return CommercialCheckResult(
            eligible=False,
            code="invalid_scope",
            reason="Thiếu hoặc sai phạm vi bản xuất ghép để xác minh quyền thương mại.",
        )
    return check_merged_commercial_eligibility(
        project,
        version,
        scope,
        file_handle=file_handle,
        file_path=file_path,
        expected_sha256=file_sha256,
        expected_chapters=expected_chapters,
        expected_fingerprints=expected_fingerprints,
        verify_file_digest=verify_file_digest,
        verify_constituent_chapters=True,
        require_current_receipt=True,
    )


def check_previous_export_commercial_download(
    project: Any,
    version: str,
    *,
    chapter_id: int | None = None,
    scope: str | None = None,
    file_sha256: str | None = None,
    file_handle: Any = None,
    file_path: Path | None = None,
    expected_fingerprint: str | None = None,
    receipt: Mapping[str, Any] | None = None,
    verify_file_digest: bool = True,
) -> Any:
    """Verify commercial eligibility and digest/attestation provenance for a retained previous export."""
    from ..projects.commercial_provenance import check_previous_export_commercial_eligibility

    return check_previous_export_commercial_eligibility(
        project,
        version,
        chapter_id=chapter_id,
        scope=scope,
        file_handle=file_handle,
        file_path=file_path,
        expected_fingerprint=expected_fingerprint,
        expected_sha256=file_sha256,
        receipt=receipt,
        verify_file_digest=verify_file_digest,
    )
