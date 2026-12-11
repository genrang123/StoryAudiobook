"""Local OmniVoice grouped voice preset upload, audio validation, and live catalog helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from email.parser import BytesParser
from email.policy import default as email_default_policy
import io
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from typing import Any, cast
import unicodedata
from uuid import uuid4
import wave

from ..speech import omni_presets
from ..speech.local_tts import (
    TtsConfig,
    Voice,
    base_voices,
    fast_voice_catalog,
    list_omnivoice_voices,
)
from ..speech.omni_presets import (
    OmniPresetConflictError,
    create_omni_preset,
    delete_omni_preset,
    get_omni_preset,
    update_omni_preset,
)
from .i18n import t

__all__ = [
    "CREATE_UPLOAD_FIELDS",
    "FFMPEG_DECODE_TIMEOUT_SECONDS",
    "MAX_AUDIO_CHANNELS",
    "MAX_AUDIO_PART_BYTES",
    "MAX_AUDIO_SAMPLE_RATE",
    "MAX_AUDIO_SECONDS",
    "MAX_MULTIPART_PARTS",
    "MAX_MULTIPART_REQUEST_BYTES",
    "MAX_NEUTRAL_SAMPLES",
    "MAX_TEXT_FIELD_BYTES",
    "MAX_VOICE_NAME_BYTES",
    "MAX_VOICE_NAME_CHARS",
    "OMNI_EMOTIONS",
    "OPTIONAL_OMNI_EMOTIONS",
    "PATCH_UPLOAD_FIELDS",
    "OmniCreatePayload",
    "OmniPatchPayload",
    "OmniUploadError",
    "create_omni_voice_preset",
    "delete_omni_voice_preset",
    "effective_omni_supported_languages",
    "get_omni_voice_preset_detail",
    "list_public_omni_voices",
    "parse_omni_create_multipart",
    "parse_omni_patch_multipart",
    "parse_omni_upload_multipart",
    "read_omni_voice_catalog",
    "resolve_fast_voice_catalog",
    "stage_validated_omni_samples",
    "update_omni_voice_preset",
    "validate_omni_voice_id",
    "validate_omni_voice_name",
]

OMNI_EMOTIONS: tuple[str, ...] = ("neutral", "happy", "sad", "angry")
OPTIONAL_OMNI_EMOTIONS: tuple[str, ...] = ("happy", "sad", "angry")
CREATE_UPLOAD_FIELDS: frozenset[str] = frozenset({"name", "supported_languages", *OMNI_EMOTIONS})
PATCH_UPLOAD_FIELDS: frozenset[str] = frozenset(
    {"revision", "name", "supported_languages", *OMNI_EMOTIONS, "remove", "primary_neutral"}
)

MAX_VOICE_NAME_CHARS = 80
MAX_VOICE_NAME_BYTES = 1024
MAX_TEXT_FIELD_BYTES = 1024
MAX_AUDIO_PART_BYTES = 16 * 1024 * 1024
MAX_MULTIPART_REQUEST_BYTES = 4 * MAX_AUDIO_PART_BYTES + 1024 * 1024
MAX_NEUTRAL_SAMPLES = 8
MAX_MULTIPART_PARTS = 16

MAX_AUDIO_SECONDS = 20.0
MAX_AUDIO_CHANNELS = 2
MAX_AUDIO_SAMPLE_RATE = 96_000

FFMPEG_DECODE_TIMEOUT_SECONDS = 15.0
FFMPEG_MAX_DECODE_SECONDS = "21"
FFMPEG_MAX_OUTPUT_BYTES = 18 * 1024 * 1024
_WAV_CHUNK_FRAMES = 65_536
_MAX_RIFF_CHUNKS = 128

_WINDOWS_FORBIDDEN_CHARS: frozenset[str] = frozenset('<>:"/\\|?*')
_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
        "COM\u00b9",
        "COM\u00b2",
        "COM\u00b3",
        "LPT\u00b9",
        "LPT\u00b2",
        "LPT\u00b3",
    }
)

_DEMUXER_BY_FORMAT: dict[str, str] = {
    "mp3": "mp3",
    "m4a": "mov",
    "flac": "flac",
    "ogg": "ogg",
    "wav": "wav",
}

_EMOTION_LABELS_VI: dict[str, str] = {
    "neutral": "Bình thường (neutral)",
    "happy": "Vui vẻ (happy)",
    "sad": "Buồn bã (sad)",
    "angry": "Tức giận (angry)",
}

_DUPLICATE_HINTS: tuple[str, ...] = (
    "already exists",
    "duplicate",
    "exists",
    "collision",
    "tồn tại",
    "đã có",
    "trùng",
)

_REVISION_HINTS: tuple[str, ...] = (
    "revision",
    "stale",
    "phiên bản",
    "changed",
    "thay đổi",
    "mismatch",
)


def _empty_samples_dict() -> dict[str, bytes | list[bytes]]:
    return {}


@dataclass(frozen=True)
class OmniCreatePayload:
    """Validated multipart POST payload for creating a grouped OmniVoice preset."""

    name: str
    samples: dict[str, bytes | list[bytes]] = field(default_factory=_empty_samples_dict)
    supported_languages: tuple[str, ...] | None = None


@dataclass(frozen=True)
class OmniPatchPayload:
    """Validated multipart PATCH payload for editing an existing OmniVoice preset."""

    revision: str
    name: str | None = None
    samples: dict[str, bytes | list[bytes]] = field(default_factory=_empty_samples_dict)
    remove: tuple[str, ...] = ()
    primary_neutral: int | None = None
    supported_languages: tuple[str, ...] | None = None


class OmniUploadError(Exception):
    """Structured domain error for OmniVoice upload/validation (mapped to WebServiceError)."""

    def __init__(
        self,
        message: str,
        *,
        status: int = 400,
        code: str = "invalid_omni_upload",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.details = details or {}


def _name_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).strip().casefold()


def _has_control_chars(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if code < 32 or code == 127:
            return True
        if unicodedata.category(ch) in ("Cc", "Cf"):
            return True
    return False


def _is_windows_reserved_name(name: str) -> bool:
    stem = name.split(".", 1)[0].rstrip(" ").upper()
    return stem in _WINDOWS_RESERVED_NAMES


def _emotion_display(emotion: str) -> str:
    return t(_EMOTION_LABELS_VI.get(emotion, emotion))


def _creation_flags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


# ---------------------------------------------------------------------------
# Live read-only catalog helpers (never mutates filesystem or exposes paths)
# ---------------------------------------------------------------------------


def read_omni_voice_catalog(
    voice_dir: Path | None,
    language: str | None = None,
) -> list[Voice]:
    """Read live OmniVoice presets and legacy samples from disk without spawning a worker."""
    if voice_dir is None or not voice_dir.is_dir():
        return []
    try:
        return list_omnivoice_voices(voice_dir, language=language)
    except (OSError, ValueError):
        return []


def effective_omni_supported_languages(
    raw_supported: object = None,
    *,
    fallback_language: str = "",
) -> list[str]:
    """Return the effective public supported_languages list for an OmniVoice preset or Voice."""
    if isinstance(raw_supported, (list, tuple)):
        items = [str(item).strip() for item in cast(Sequence[object], raw_supported) if isinstance(item, str) and item.strip()]
        if items:
            return items
    cleaned = fallback_language.strip()
    return [cleaned] if cleaned else []


def list_public_omni_voices(
    voice_dir: Path | None,
    *,
    language: str | None = None,
) -> list[dict[str, Any]]:
    """Return unique public neutral/base OmniVoice voices ({id, label, language, supported_languages}) with zero local paths."""
    catalog = base_voices(read_omni_voice_catalog(voice_dir, language=language))
    public: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for voice in catalog:
        if voice.id in seen_ids:
            continue
        seen_ids.add(voice.id)
        public.append(
            {
                "id": voice.id,
                "label": voice.label,
                "language": voice.language,
                "supported_languages": effective_omni_supported_languages(
                    voice.supported_languages,
                    fallback_language=voice.language,
                ),
            }
        )
    return public


def resolve_fast_voice_catalog(
    tts_cfg: TtsConfig,
    language: str | None = None,
    *,
    cache_path: Path | None = None,
) -> list[Voice] | None:
    """Resolve fast voice catalog across all engines without spawning a worker or duplicating disk scans."""
    return fast_voice_catalog(tts_cfg, language, cache_path=cache_path)


# ---------------------------------------------------------------------------
# Strict multipart parsing & voice name validation
# ---------------------------------------------------------------------------


def validate_omni_voice_name(raw_name: object) -> str:
    """Validate and NFC-normalize a Windows-safe display name for a grouped OmniVoice preset."""
    if not isinstance(raw_name, str):
        raise OmniUploadError(
            t("Tên giọng OmniVoice không được để trống."),
            status=400,
            code="invalid_voice_name",
        )
    cleaned = unicodedata.normalize("NFC", raw_name).strip()
    if not cleaned:
        raise OmniUploadError(
            t("Tên giọng OmniVoice không được để trống."),
            status=400,
            code="invalid_voice_name",
        )
    if len(cleaned) > MAX_VOICE_NAME_CHARS:
        raise OmniUploadError(
            t("Tên giọng OmniVoice phải có từ 1 đến 80 ký tự."),
            status=400,
            code="invalid_voice_name",
        )
    if _has_control_chars(cleaned):
        raise OmniUploadError(
            t("Tên giọng OmniVoice không được chứa ký tự điều khiển hoặc xuống dòng."),
            status=400,
            code="invalid_voice_name",
        )
    if cleaned.startswith(".") or cleaned.endswith("."):
        raise OmniUploadError(
            t("Tên giọng OmniVoice không được bắt đầu hoặc kết thúc bằng dấu chấm."),
            status=400,
            code="invalid_voice_name",
        )
    if any(ch in _WINDOWS_FORBIDDEN_CHARS for ch in cleaned):
        raise OmniUploadError(
            t('Tên giọng OmniVoice không được chứa ký tự đường dẫn hoặc ký tự cấm (<>:"/\\|?*).'),
            status=400,
            code="invalid_voice_name",
        )
    if _is_windows_reserved_name(cleaned):
        raise OmniUploadError(
            t("Tên giọng OmniVoice '{name}' trùng với tên hệ thống dành riêng của Windows.", name=cleaned),
            status=400,
            code="invalid_voice_name",
        )
    if Path(cleaned).name != cleaned or Path(cleaned).is_absolute():
        raise OmniUploadError(
            t("Tên giọng OmniVoice không hợp lệ."),
            status=400,
            code="invalid_voice_name",
        )
    return cleaned


def validate_omni_voice_id(raw_id: object) -> str:
    """Validate an OmniVoice preset identifier without probing or trusting filesystem paths."""
    if not isinstance(raw_id, str):
        raise OmniUploadError(
            t("Không tìm thấy giọng OmniVoice trong thư viện."),
            status=404,
            code="voice_not_found",
        )
    cleaned = raw_id.strip()
    if (
        not cleaned
        or len(cleaned) > 128
        or cleaned in {".", ".."}
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or _has_control_chars(cleaned)
    ):
        raise OmniUploadError(
            t("Không tìm thấy giọng OmniVoice trong thư viện."),
            status=404,
            code="voice_not_found",
        )
    return cleaned


def _validate_revision_token(raw_revision: object) -> str:
    if not isinstance(raw_revision, str) or not raw_revision.strip():
        raise OmniUploadError(
            t("Thiếu mã phiên bản giọng OmniVoice (revision). Hãy tải lại rồi thử lại."),
            status=400,
            code="invalid_revision",
        )
    cleaned = raw_revision.strip()
    if len(cleaned) > 256 or _has_control_chars(cleaned):
        raise OmniUploadError(
            t("Mã phiên bản giọng OmniVoice (revision) không hợp lệ."),
            status=400,
            code="invalid_revision",
        )
    return cleaned


def _parse_multipart_envelope(content_type: str, raw_body: bytes) -> Any:
    cleaned_ct = content_type.strip()
    if (
        not cleaned_ct
        or "\r" in cleaned_ct
        or "\n" in cleaned_ct
        or not cleaned_ct.lower().startswith("multipart/form-data")
    ):
        raise OmniUploadError(
            t("Yêu cầu tải giọng OmniVoice phải dùng định dạng multipart/form-data."),
            status=400,
            code="invalid_multipart",
        )
    if len(raw_body) > MAX_MULTIPART_REQUEST_BYTES:
        limit_mb = f"{MAX_MULTIPART_REQUEST_BYTES / (1024 * 1024):.0f}"
        raise OmniUploadError(
            t("Kích thước dữ liệu vượt quá giới hạn cho phép ({limit_mb} MB).", limit_mb=limit_mb),
            status=413,
            code="payload_too_large",
        )
    header_prefix = f"Content-Type: {cleaned_ct}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
    message = BytesParser(policy=email_default_policy).parsebytes(header_prefix + raw_body)
    if (
        message.get_content_type() != "multipart/form-data"
        or not message.is_multipart()
        or not message.get_boundary()
    ):
        raise OmniUploadError(
            t("Dữ liệu multipart không hợp lệ."),
            status=400,
            code="invalid_multipart",
        )
    return message


def _read_text_part(part: Any, payload: bytes, field_name: str, *, max_bytes: int = MAX_TEXT_FIELD_BYTES) -> str:
    if field_name == "name":
        if part.get_filename() is not None:
            raise OmniUploadError(
                t("Trường tên giọng (name) phải là văn bản, không phải tệp."),
                status=400,
                code="invalid_voice_name",
            )
        if len(payload) > MAX_VOICE_NAME_BYTES:
            raise OmniUploadError(
                t("Tên giọng OmniVoice phải có từ 1 đến 80 ký tự."),
                status=400,
                code="invalid_voice_name",
            )
        try:
            return payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise OmniUploadError(
                t("Tên giọng OmniVoice không phải văn bản UTF-8 hợp lệ."),
                status=400,
                code="invalid_voice_name",
            ) from exc

    if part.get_filename() is not None:
        raise OmniUploadError(
            t("Trường '{field}' phải là văn bản, không phải tệp.", field=field_name),
            status=400,
            code=f"invalid_{field_name}",
            details={"field": field_name},
        )
    if len(payload) > max_bytes:
        raise OmniUploadError(
            t("Trường '{field}' vượt quá độ dài cho phép.", field=field_name),
            status=400,
            code=f"invalid_{field_name}",
            details={"field": field_name},
        )
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise OmniUploadError(
            t("Trường '{field}' không phải văn bản UTF-8 hợp lệ.", field=field_name),
            status=400,
            code=f"invalid_{field_name}",
            details={"field": field_name},
        ) from exc


def _validate_audio_part_bytes(field_name: str, payload: bytes) -> bytes:
    if len(payload) > MAX_AUDIO_PART_BYTES:
        limit_mb = f"{MAX_AUDIO_PART_BYTES // (1024 * 1024)}"
        raise OmniUploadError(
            t(
                "Mẫu cảm xúc {emotion} vượt quá giới hạn {limit_mb} MB cho mỗi tệp.",
                emotion=_emotion_display(field_name),
                limit_mb=limit_mb,
            ),
            status=413,
            code="payload_too_large",
            details={"field": field_name},
        )
    if not payload:
        raise OmniUploadError(
            t("Tệp âm thanh mẫu cho cảm xúc {emotion} bị rỗng.", emotion=_emotion_display(field_name)),
            status=400,
            code="empty_audio_sample",
            details={"field": field_name},
        )
    return payload


def _parse_remove_emotions(raw_remove: str) -> tuple[str, ...]:
    cleaned = raw_remove.strip()
    if not cleaned:
        return ()
    result: list[str] = []
    seen: set[str] = set()
    for part in cleaned.split(","):
        token = part.strip().lower()
        if not token:
            raise OmniUploadError(
                t("Trường xóa cảm xúc (remove) không hợp lệ."),
                status=400,
                code="invalid_remove_emotion",
            )
        if token == "neutral":
            raise OmniUploadError(
                t("Không thể xóa mẫu cảm xúc Bình thường (neutral) bắt buộc."),
                status=400,
                code="cannot_remove_neutral",
                details={"field": "remove", "emotion": "neutral"},
            )
        if token not in OPTIONAL_OMNI_EMOTIONS:
            raise OmniUploadError(
                t("Trường xóa cảm xúc (remove) không hợp lệ."),
                status=400,
                code="invalid_remove_emotion",
                details={"field": "remove", "emotion": token},
            )
        if token not in seen:
            seen.add(token)
            result.append(token)
    return tuple(result)


def _parse_primary_neutral(raw_primary: str) -> int | None:
    cleaned = raw_primary.strip()
    if not cleaned:
        return None
    if not cleaned.isascii() or not cleaned.isdigit():
        raise OmniUploadError(
            t("Trường chọn mẫu chuẩn chính (primary_neutral) phải là số nguyên dương (tính từ 1)."),
            status=400,
            code="invalid_primary_neutral",
            details={"field": "primary_neutral"},
        )
    value = int(cleaned)
    if value < 1:
        raise OmniUploadError(
            t("Trường chọn mẫu chuẩn chính (primary_neutral) phải là số nguyên dương (tính từ 1)."),
            status=400,
            code="invalid_primary_neutral",
            details={"field": "primary_neutral"},
        )
    return value


def _normalize_supported_languages_input(raw: object) -> tuple[str, ...]:
    try:
        normalized = omni_presets.normalize_supported_languages(raw)
    except ValueError as exc:
        raise OmniUploadError(
            t(
                "Danh sách ngôn ngữ hỗ trợ (supported_languages) không hợp lệ: "
                "phải là mảng JSON không rỗng gồm các mã ngôn ngữ được hỗ trợ."
            ),
            status=400,
            code="invalid_supported_languages",
            details={"field": "supported_languages"},
        ) from exc
    if not normalized:
        raise OmniUploadError(
            t(
                "Danh sách ngôn ngữ hỗ trợ (supported_languages) không hợp lệ: "
                "phải là mảng JSON không rỗng gồm các mã ngôn ngữ được hỗ trợ."
            ),
            status=400,
            code="invalid_supported_languages",
            details={"field": "supported_languages"},
        )
    return normalized


def parse_omni_create_multipart(
    content_type: str,
    raw_body: bytes,
) -> OmniCreatePayload:
    """Parse multipart/form-data for creation: name + >=1 neutral + optional emotions + optional supported_languages."""
    message = _parse_multipart_envelope(content_type, raw_body)

    seen_single_fields: set[str] = set()
    raw_name: str | None = None
    raw_supported_languages: str | None = None
    neutral_samples: list[bytes] = []
    optional_samples: dict[str, bytes] = {}
    part_count = 0

    for part in message.iter_parts():
        part_count += 1
        if part_count > MAX_MULTIPART_PARTS:
            raise OmniUploadError(
                t("Yêu cầu chứa quá nhiều trường tải lên."),
                status=400,
                code="unexpected_field",
            )
        if part.get_content_disposition() != "form-data":
            raise OmniUploadError(
                t("Dữ liệu multipart không hợp lệ."),
                status=400,
                code="invalid_multipart",
            )
        field_name = part.get_param("name", header="content-disposition")
        if not isinstance(field_name, str) or not field_name:
            raise OmniUploadError(
                t("Thiếu tên trường trong dữ liệu multipart."),
                status=400,
                code="invalid_multipart",
            )
        if field_name not in CREATE_UPLOAD_FIELDS:
            raise OmniUploadError(
                t("Trường tải lên không được hỗ trợ: '{field}'.", field=field_name),
                status=400,
                code="unexpected_field",
                details={"field": field_name},
            )
        if field_name != "neutral":
            if field_name in seen_single_fields:
                raise OmniUploadError(
                    t("Trường '{field}' bị gửi trùng lặp.", field=field_name),
                    status=400,
                    code="duplicate_field",
                    details={"field": field_name},
                )
            seen_single_fields.add(field_name)

        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            raise OmniUploadError(
                t("Không đọc được nội dung trường '{field}'.", field=field_name),
                status=400,
                code="invalid_multipart",
                details={"field": field_name},
            )

        if field_name == "name":
            raw_name = _read_text_part(part, payload, "name")
            continue
        if field_name == "supported_languages":
            raw_supported_languages = _read_text_part(part, payload, "supported_languages")
            continue

        validated_bytes = _validate_audio_part_bytes(field_name, payload)
        if field_name == "neutral":
            if len(neutral_samples) >= MAX_NEUTRAL_SAMPLES:
                raise OmniUploadError(
                    t(
                        "Số tệp mẫu cảm xúc {emotion} vượt quá giới hạn tối đa ({max_count} tệp).",
                        emotion=_emotion_display("neutral"),
                        max_count=MAX_NEUTRAL_SAMPLES,
                    ),
                    status=400,
                    code="too_many_neutral_samples",
                    details={"field": "neutral", "max_count": MAX_NEUTRAL_SAMPLES},
                )
            neutral_samples.append(validated_bytes)
        else:
            optional_samples[field_name] = validated_bytes

    if part_count == 0:
        raise OmniUploadError(
            t("Dữ liệu multipart không hợp lệ."),
            status=400,
            code="invalid_multipart",
        )

    clean_name = validate_omni_voice_name(raw_name)
    supported_languages = (
        _normalize_supported_languages_input(raw_supported_languages)
        if raw_supported_languages is not None
        else None
    )
    if not neutral_samples:
        raise OmniUploadError(
            t("Thiếu tệp âm thanh mẫu bắt buộc cho cảm xúc {emotion}.", emotion=_emotion_display("neutral")),
            status=400,
            code="missing_emotion_sample",
            details={"missing_fields": ["neutral"]},
        )

    samples: dict[str, bytes | list[bytes]] = {"neutral": neutral_samples}
    for emotion in OPTIONAL_OMNI_EMOTIONS:
        if emotion in optional_samples:
            samples[emotion] = optional_samples[emotion]
    return OmniCreatePayload(
        name=clean_name,
        samples=samples,
        supported_languages=supported_languages,
    )


def parse_omni_upload_multipart(
    content_type: str,
    raw_body: bytes,
) -> tuple[str, dict[str, bytes | list[bytes]]]:
    """Parse multipart/form-data for creation and return (name, samples) for legacy callers."""
    parsed = parse_omni_create_multipart(content_type, raw_body)
    return parsed.name, parsed.samples


def parse_omni_patch_multipart(
    content_type: str,
    raw_body: bytes,
) -> OmniPatchPayload:
    """Parse multipart/form-data for editing an existing OmniVoice preset."""
    message = _parse_multipart_envelope(content_type, raw_body)

    seen_single_fields: set[str] = set()
    raw_revision: str | None = None
    raw_name: str | None = None
    raw_remove: str | None = None
    raw_primary_neutral: str | None = None
    raw_supported_languages: str | None = None
    neutral_samples: list[bytes] = []
    optional_samples: dict[str, bytes] = {}
    part_count = 0

    for part in message.iter_parts():
        part_count += 1
        if part_count > MAX_MULTIPART_PARTS:
            raise OmniUploadError(
                t("Yêu cầu chứa quá nhiều trường tải lên."),
                status=400,
                code="unexpected_field",
            )
        if part.get_content_disposition() != "form-data":
            raise OmniUploadError(
                t("Dữ liệu multipart không hợp lệ."),
                status=400,
                code="invalid_multipart",
            )
        field_name = part.get_param("name", header="content-disposition")
        if not isinstance(field_name, str) or not field_name:
            raise OmniUploadError(
                t("Thiếu tên trường trong dữ liệu multipart."),
                status=400,
                code="invalid_multipart",
            )
        if field_name not in PATCH_UPLOAD_FIELDS:
            raise OmniUploadError(
                t("Trường tải lên không được hỗ trợ: '{field}'.", field=field_name),
                status=400,
                code="unexpected_field",
                details={"field": field_name},
            )
        if field_name != "neutral":
            if field_name in seen_single_fields:
                raise OmniUploadError(
                    t("Trường '{field}' bị gửi trùng lặp.", field=field_name),
                    status=400,
                    code="duplicate_field",
                    details={"field": field_name},
                )
            seen_single_fields.add(field_name)

        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            raise OmniUploadError(
                t("Không đọc được nội dung trường '{field}'.", field=field_name),
                status=400,
                code="invalid_multipart",
                details={"field": field_name},
            )

        if field_name == "revision":
            raw_revision = _read_text_part(part, payload, "revision")
            continue
        if field_name == "name":
            raw_name = _read_text_part(part, payload, "name")
            continue
        if field_name == "remove":
            raw_remove = _read_text_part(part, payload, "remove")
            continue
        if field_name == "primary_neutral":
            raw_primary_neutral = _read_text_part(part, payload, "primary_neutral")
            continue
        if field_name == "supported_languages":
            raw_supported_languages = _read_text_part(part, payload, "supported_languages")
            continue

        validated_bytes = _validate_audio_part_bytes(field_name, payload)
        if field_name == "neutral":
            if len(neutral_samples) >= MAX_NEUTRAL_SAMPLES:
                raise OmniUploadError(
                    t(
                        "Số tệp mẫu cảm xúc {emotion} vượt quá giới hạn tối đa ({max_count} tệp).",
                        emotion=_emotion_display("neutral"),
                        max_count=MAX_NEUTRAL_SAMPLES,
                    ),
                    status=400,
                    code="too_many_neutral_samples",
                    details={"field": "neutral", "max_count": MAX_NEUTRAL_SAMPLES},
                )
            neutral_samples.append(validated_bytes)
        else:
            optional_samples[field_name] = validated_bytes

    if part_count == 0:
        raise OmniUploadError(
            t("Dữ liệu multipart không hợp lệ."),
            status=400,
            code="invalid_multipart",
        )

    revision = _validate_revision_token(raw_revision)
    clean_name = validate_omni_voice_name(raw_name) if raw_name is not None else None
    supported_languages = (
        _normalize_supported_languages_input(raw_supported_languages)
        if raw_supported_languages is not None
        else None
    )
    remove_emotions = _parse_remove_emotions(raw_remove) if raw_remove is not None else ()
    primary_neutral = _parse_primary_neutral(raw_primary_neutral) if raw_primary_neutral is not None else None

    for emotion in remove_emotions:
        if emotion in optional_samples:
            raise OmniUploadError(
                t("Không thể vừa tải lên vừa xóa cùng một cảm xúc ({emotion}).", emotion=_emotion_display(emotion)),
                status=400,
                code="conflicting_emotion_update",
                details={"field": emotion},
            )

    if neutral_samples and primary_neutral is not None:
        raise OmniUploadError(
            t("Không thể dùng primary_neutral khi đang thay thế danh sách mẫu Bình thường (neutral)."),
            status=400,
            code="invalid_primary_neutral",
            details={"field": "primary_neutral"},
        )

    samples: dict[str, bytes | list[bytes]] = {}
    if neutral_samples:
        samples["neutral"] = neutral_samples
    for emotion in OPTIONAL_OMNI_EMOTIONS:
        if emotion in optional_samples:
            samples[emotion] = optional_samples[emotion]

    return OmniPatchPayload(
        revision=revision,
        name=clean_name,
        samples=samples,
        remove=remove_emotions,
        primary_neutral=primary_neutral,
        supported_languages=supported_languages,
    )


# ---------------------------------------------------------------------------
# Magic-byte sniffing, strict WAV validation, and safe local FFmpeg decode
# ---------------------------------------------------------------------------


def _is_mp3_frame_sync(data: bytes) -> bool:
    if len(data) < 4:
        return False
    b0, b1, b2 = data[0], data[1], data[2]
    if b0 != 0xFF or (b1 & 0xE0) != 0xE0:
        return False
    if (b1 & 0x18) == 0x08:  # reserved MPEG version
        return False
    if (b1 & 0x06) == 0x00:  # reserved layer
        return False
    if (b2 & 0xF0) == 0xF0:  # invalid bitrate index
        return False
    if (b2 & 0x0C) == 0x0C:  # reserved sample rate index
        return False
    return True


def _sniff_audio_format(data: bytes) -> str | None:
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if len(data) >= 4 and data[:4] == b"fLaC":
        return "flac"
    if len(data) >= 4 and data[:4] == b"OggS":
        return "ogg"
    if len(data) >= 3 and data[:3] == b"ID3":
        return "mp3"
    if _is_mp3_frame_sync(data):
        return "mp3"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return "m4a"
    return None


def _inspect_wav_chunks(data: bytes) -> tuple[int | None, int | None, int | None, bool]:
    """Inspect top-level RIFF/WAVE chunks.

    Returns (fmt_tag, data_offset, data_size, truncated).
    """
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None, None, None, True
    riff_declared = struct.unpack_from("<I", data, 4)[0]
    if riff_declared < 4:
        return None, None, None, True

    fmt_tag: int | None = None
    data_offset: int | None = None
    data_size: int | None = None
    pos = 12
    total = len(data)
    chunks_seen = 0
    while pos + 8 <= total and chunks_seen < _MAX_RIFF_CHUNKS:
        chunks_seen += 1
        chunk_id = data[pos : pos + 4]
        chunk_size = struct.unpack_from("<I", data, pos + 4)[0]
        payload_start = pos + 8
        payload_end = payload_start + chunk_size
        if chunk_id == b"fmt ":
            if chunk_size < 16 or payload_end > total:
                return None, None, None, True
            fmt_tag = struct.unpack_from("<H", data, payload_start)[0]
        elif chunk_id == b"data":
            if payload_end > total:
                return fmt_tag, payload_start, chunk_size, True
            data_offset = payload_start
            data_size = chunk_size
            if fmt_tag is not None:
                break
        if payload_end > total:
            return fmt_tag, data_offset, data_size, True
        pos = payload_end + (chunk_size & 1)

    truncated = data_offset is None or data_size is None
    return fmt_tag, data_offset, data_size, truncated


def _validate_and_write_pcm_wav(
    raw_bytes: bytes,
    dest_wav: Path,
    *,
    emotion: str,
) -> None:
    """Strictly validate a PCM WAV payload (header vs decoded frames/duration) and emit a clean WAV."""
    emo_label = _emotion_display(emotion)
    try:
        with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
            if wf.getcomptype() != "NONE":
                raise OmniUploadError(
                    t("Tệp WAV cho cảm xúc {emotion} bị nén hoặc không hợp lệ.", emotion=emo_label),
                    status=400,
                    code="invalid_audio",
                    details={"field": emotion},
                )
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sample_rate = wf.getframerate()
            declared_frames = wf.getnframes()

            if channels < 1 or channels > MAX_AUDIO_CHANNELS:
                raise OmniUploadError(
                    t(
                        "Mẫu cảm xúc {emotion} phải là âm thanh mono hoặc stereo (tối đa 2 kênh).",
                        emotion=emo_label,
                    ),
                    status=400,
                    code="invalid_audio_channels",
                    details={"field": emotion, "channels": channels},
                )
            if sampwidth not in {1, 2, 3, 4}:
                raise OmniUploadError(
                    t("Tệp âm thanh cho cảm xúc {emotion} có độ sâu bit PCM không được hỗ trợ.", emotion=emo_label),
                    status=400,
                    code="invalid_audio",
                    details={"field": emotion},
                )
            if sample_rate <= 0 or sample_rate > MAX_AUDIO_SAMPLE_RATE:
                raise OmniUploadError(
                    t(
                        "Mẫu cảm xúc {emotion} phải có tần số lấy mẫu không vượt quá 96 kHz.",
                        emotion=emo_label,
                    ),
                    status=400,
                    code="invalid_audio_sample_rate",
                    details={"field": emotion, "sample_rate": sample_rate},
                )

            frame_bytes = channels * sampwidth
            if declared_frames <= 0 or declared_frames * frame_bytes > len(raw_bytes):
                raise OmniUploadError(
                    t(
                        "Tệp âm thanh cho cảm xúc {emotion} bị hỏng hoặc bị cắt cụt dữ liệu.",
                        emotion=emo_label,
                    ),
                    status=400,
                    code="invalid_audio",
                    details={"field": emotion},
                )
            if declared_frames < sample_rate or declared_frames > int(MAX_AUDIO_SECONDS) * sample_rate:
                raise OmniUploadError(
                    t(
                        "Mẫu cảm xúc {emotion} phải có thời lượng từ 1 đến 20 giây.",
                        emotion=emo_label,
                    ),
                    status=400,
                    code="invalid_audio_duration",
                    details={"field": emotion},
                )

            actual_frames = 0
            try:
                with wave.open(os.fspath(dest_wav), "wb") as out_wf:
                    out_wf.setnchannels(channels)
                    out_wf.setsampwidth(sampwidth)
                    out_wf.setframerate(sample_rate)
                    while True:
                        chunk = wf.readframes(_WAV_CHUNK_FRAMES)
                        if not chunk:
                            break
                        if len(chunk) % frame_bytes != 0:
                            raise OmniUploadError(
                                t(
                                    "Tệp âm thanh cho cảm xúc {emotion} bị hỏng hoặc bị cắt cụt dữ liệu.",
                                    emotion=emo_label,
                                ),
                                status=400,
                                code="invalid_audio",
                                details={"field": emotion},
                            )
                        out_wf.writeframesraw(chunk)
                        actual_frames += len(chunk) // frame_bytes
            except BaseException:
                dest_wav.unlink(missing_ok=True)
                raise

            if actual_frames != declared_frames:
                dest_wav.unlink(missing_ok=True)
                raise OmniUploadError(
                    t(
                        "Tệp âm thanh cho cảm xúc {emotion} bị hỏng hoặc không khớp thông số header.",
                        emotion=emo_label,
                    ),
                    status=400,
                    code="invalid_audio",
                    details={"field": emotion},
                )
            if actual_frames < sample_rate or actual_frames > int(MAX_AUDIO_SECONDS) * sample_rate:
                dest_wav.unlink(missing_ok=True)
                raise OmniUploadError(
                    t(
                        "Mẫu cảm xúc {emotion} phải có thời lượng từ 1 đến 20 giây.",
                        emotion=emo_label,
                    ),
                    status=400,
                    code="invalid_audio_duration",
                    details={"field": emotion},
                )
    except OmniUploadError:
        dest_wav.unlink(missing_ok=True)
        raise
    except (wave.Error, EOFError, OSError, struct.error) as exc:
        dest_wav.unlink(missing_ok=True)
        raise OmniUploadError(
            t("Không giải mã được tệp âm thanh WAV cho cảm xúc {emotion}.", emotion=emo_label),
            status=400,
            code="invalid_audio",
            details={"field": emotion},
        ) from exc


def _transcode_to_wav_with_ffmpeg(
    raw_bytes: bytes,
    fmt: str,
    staging_dir: Path,
    dest_wav: Path,
    *,
    emotion: str,
    which_fn: Callable[[str], str | None],
) -> None:
    """Safely decode local MP3/M4A/FLAC/OGG (or float/extensible WAV) to PCM WAV via local FFmpeg."""
    emo_label = _emotion_display(emotion)
    ffmpeg_bin = which_fn("ffmpeg")
    if not ffmpeg_bin:
        raise OmniUploadError(
            t(
                "Cần cài FFmpeg trên máy để nhập tệp {fmt} cho cảm xúc {emotion}, hoặc hãy tải tệp WAV chuẩn.",
                fmt=fmt.upper(),
                emotion=emo_label,
            ),
            status=400,
            code="ffmpeg_required_for_format",
            details={"field": emotion, "format": fmt},
        )

    demuxer = _DEMUXER_BY_FORMAT.get(fmt)
    if demuxer is None:
        raise OmniUploadError(
            t(
                "Định dạng âm thanh cho cảm xúc {emotion} không được hỗ trợ. Hãy dùng WAV, MP3, M4A, FLAC hoặc OGG.",
                emotion=emo_label,
            ),
            status=400,
            code="unsupported_audio_format",
            details={"field": emotion},
        )

    token = uuid4().hex[:12]
    staged_input = staging_dir / f"in_{emotion}_{token}.bin"
    decoded_wav = staging_dir / f"dec_{emotion}_{token}.wav"
    try:
        staged_input.write_bytes(raw_bytes)
        args = [
            ffmpeg_bin,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-xerror",
            "-y",
            "-protocol_whitelist",
            "file",
            "-probesize",
            "1000000",
            "-analyzeduration",
            "2000000",
            "-f",
            demuxer,
            "-i",
            os.fspath(staged_input),
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
            "-map_metadata",
            "-1",
            "-t",
            FFMPEG_MAX_DECODE_SECONDS,
            "-max_muxing_queue_size",
            "256",
            "-fs",
            str(FFMPEG_MAX_OUTPUT_BYTES),
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            os.fspath(decoded_wav),
        ]
        try:
            res = subprocess.run(
                args,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                shell=False,
                timeout=FFMPEG_DECODE_TIMEOUT_SECONDS,
                creationflags=_creation_flags(),
            )
        except FileNotFoundError as exc:
            raise OmniUploadError(
                t(
                    "Cần cài FFmpeg trên máy để nhập tệp {fmt} cho cảm xúc {emotion}, hoặc hãy tải tệp WAV chuẩn.",
                    fmt=fmt.upper(),
                    emotion=emo_label,
                ),
                status=400,
                code="ffmpeg_required_for_format",
                details={"field": emotion, "format": fmt},
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise OmniUploadError(
                t(
                    "Giải mã tệp âm thanh cho cảm xúc {emotion} vượt quá thời gian cho phép.",
                    emotion=emo_label,
                ),
                status=400,
                code="audio_decode_timeout",
                details={"field": emotion},
            ) from exc
        except OSError as exc:
            raise OmniUploadError(
                t("Không thể giải mã tệp âm thanh cho cảm xúc {emotion}.", emotion=emo_label),
                status=400,
                code="invalid_audio",
                details={"field": emotion},
            ) from exc

        if res.returncode != 0 or not decoded_wav.is_file():
            raise OmniUploadError(
                t(
                    "Tệp âm thanh cho cảm xúc {emotion} bị hỏng hoặc không giải mã được.",
                    emotion=emo_label,
                ),
                status=400,
                code="invalid_audio",
                details={"field": emotion},
            )
        decoded_size = decoded_wav.stat().st_size
        if decoded_size <= 0 or decoded_size >= FFMPEG_MAX_OUTPUT_BYTES - 512 * 1024:
            raise OmniUploadError(
                t(
                    "Tệp âm thanh cho cảm xúc {emotion} vượt quá giới hạn giải mã hoặc thông số không hợp lệ.",
                    emotion=emo_label,
                ),
                status=400,
                code="invalid_audio",
                details={"field": emotion},
            )
        decoded_bytes = decoded_wav.read_bytes()
        _validate_and_write_pcm_wav(decoded_bytes, dest_wav, emotion=emotion)
    finally:
        staged_input.unlink(missing_ok=True)
        decoded_wav.unlink(missing_ok=True)


def _stage_single_audio_sample(
    raw_bytes: bytes,
    staging_dir: Path,
    dest_wav: Path,
    *,
    emotion: str,
    which_fn: Callable[[str], str | None],
) -> Path:
    if not raw_bytes:
        raise OmniUploadError(
            t("Tệp âm thanh mẫu cho cảm xúc {emotion} bị rỗng.", emotion=_emotion_display(emotion)),
            status=400,
            code="empty_audio_sample",
            details={"field": emotion},
        )
    fmt = _sniff_audio_format(raw_bytes)
    if fmt is None:
        raise OmniUploadError(
            t(
                "Định dạng âm thanh cho cảm xúc {emotion} không được hỗ trợ. Hãy dùng WAV, MP3, M4A, FLAC hoặc OGG.",
                emotion=_emotion_display(emotion),
            ),
            status=400,
            code="unsupported_audio_format",
            details={"field": emotion},
        )

    if fmt == "wav":
        fmt_tag, _data_offset, _data_size, truncated = _inspect_wav_chunks(raw_bytes)
        if truncated or fmt_tag is None:
            raise OmniUploadError(
                t(
                    "Tệp âm thanh cho cảm xúc {emotion} bị hỏng hoặc bị cắt cụt dữ liệu.",
                    emotion=_emotion_display(emotion),
                ),
                status=400,
                code="invalid_audio",
                details={"field": emotion},
            )
        if fmt_tag == 1:
            _validate_and_write_pcm_wav(raw_bytes, dest_wav, emotion=emotion)
        elif fmt_tag in {3, 0xFFFE}:
            _transcode_to_wav_with_ffmpeg(
                raw_bytes,
                "wav",
                staging_dir,
                dest_wav,
                emotion=emotion,
                which_fn=which_fn,
            )
        else:
            raise OmniUploadError(
                t(
                    "Tệp WAV cho cảm xúc {emotion} bị nén hoặc không hợp lệ.",
                    emotion=_emotion_display(emotion),
                ),
                status=400,
                code="invalid_audio",
                details={"field": emotion},
            )
    else:
        _transcode_to_wav_with_ffmpeg(
            raw_bytes,
            fmt,
            staging_dir,
            dest_wav,
            emotion=emotion,
            which_fn=which_fn,
        )
    return dest_wav


def stage_validated_omni_samples(
    raw_samples: Mapping[str, bytes | Sequence[bytes]],
    staging_dir: Path,
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
    require_neutral: bool = True,
) -> dict[str, Path | list[Path]]:
    """Validate and stage uploaded emotion samples into clean PCM WAV files inside staging_dir."""
    staged: dict[str, Path | list[Path]] = {}

    if "neutral" in raw_samples:
        raw_neutral = raw_samples["neutral"]
        if isinstance(raw_neutral, bytes):
            neutral_items = [raw_neutral]
        else:
            neutral_items = list(raw_neutral)
        if not neutral_items:
            raise OmniUploadError(
                t("Tệp âm thanh mẫu cho cảm xúc {emotion} bị rỗng.", emotion=_emotion_display("neutral")),
                status=400,
                code="empty_audio_sample",
                details={"field": "neutral"},
            )
        if len(neutral_items) > MAX_NEUTRAL_SAMPLES:
            raise OmniUploadError(
                t(
                    "Số tệp mẫu cảm xúc {emotion} vượt quá giới hạn tối đa ({max_count} tệp).",
                    emotion=_emotion_display("neutral"),
                    max_count=MAX_NEUTRAL_SAMPLES,
                ),
                status=400,
                code="too_many_neutral_samples",
                details={"field": "neutral", "max_count": MAX_NEUTRAL_SAMPLES},
            )
        neutral_paths: list[Path] = []
        for idx, item_bytes in enumerate(neutral_items, start=1):
            filename = "neutral.wav" if len(neutral_items) == 1 else f"neutral_{idx}.wav"
            neutral_paths.append(
                _stage_single_audio_sample(
                    item_bytes,
                    staging_dir,
                    staging_dir / filename,
                    emotion="neutral",
                    which_fn=which_fn,
                )
            )
        staged["neutral"] = neutral_paths[0] if len(neutral_paths) == 1 else neutral_paths
    elif require_neutral:
        raise OmniUploadError(
            t("Thiếu tệp âm thanh mẫu bắt buộc cho cảm xúc {emotion}.", emotion=_emotion_display("neutral")),
            status=400,
            code="missing_emotion_sample",
            details={"missing_fields": ["neutral"]},
        )

    for emotion in OPTIONAL_OMNI_EMOTIONS:
        if emotion not in raw_samples:
            continue
        raw_val = raw_samples[emotion]
        if not isinstance(raw_val, bytes):
            raise OmniUploadError(
                t("Trường '{field}' bị gửi trùng lặp.", field=emotion),
                status=400,
                code="duplicate_field",
                details={"field": emotion},
            )
        staged[emotion] = _stage_single_audio_sample(
            raw_val,
            staging_dir,
            staging_dir / f"{emotion}.wav",
            emotion=emotion,
            which_fn=which_fn,
        )
    return staged


# ---------------------------------------------------------------------------
# Preset CRUD orchestration (atomic staging + duplicate/revision/conflict mapping)
# ---------------------------------------------------------------------------


def _looks_like_duplicate_error(message: str) -> bool:
    lowered = message.casefold()
    return any(hint in lowered for hint in _DUPLICATE_HINTS)


def _looks_like_revision_error(message: str) -> bool:
    lowered = message.casefold()
    return any(hint in lowered for hint in _REVISION_HINTS)


def _sanitize_preset_detail(raw: Mapping[str, Any]) -> dict[str, Any]:
    raw_samples_obj: object = raw.get("samples")
    raw_samples: Mapping[str, object] = (
        cast(Mapping[str, object], raw_samples_obj) if isinstance(raw_samples_obj, Mapping) else {}
    )
    sample_counts: dict[str, int] = {}
    for emotion in OMNI_EMOTIONS:
        val: object = raw_samples.get(emotion, 0)
        sample_counts[emotion] = int(val) if isinstance(val, int) and not isinstance(val, bool) and val >= 0 else 0
    language = str(raw.get("language", "")).strip()
    return {
        "id": str(raw.get("id", "")).strip(),
        "label": str(raw.get("label", "")).strip(),
        "language": language,
        "supported_languages": effective_omni_supported_languages(
            raw.get("supported_languages"),
            fallback_language=language,
        ),
        "revision": str(raw.get("revision", "")).strip(),
        "samples": sample_counts,
    }


def _map_conflict_error(
    exc: Exception,
    *,
    name: str | None = None,
    expected_revision: str | None = None,
) -> OmniUploadError:
    raw_code = str(getattr(exc, "code", "") or getattr(exc, "reason", "") or getattr(exc, "kind", "")).lower()
    msg = str(exc)
    current_rev = getattr(exc, "current_revision", None)
    is_revision = (
        "revision" in raw_code
        or "stale" in raw_code
        or _looks_like_revision_error(msg)
    )
    is_duplicate = (
        isinstance(exc, FileExistsError)
        or "duplicate" in raw_code
        or "exists" in raw_code
        or "name" in raw_code
        or _looks_like_duplicate_error(msg)
    )
    if is_revision and not is_duplicate:
        details: dict[str, Any] = {"resource": "omni_voice"}
        if expected_revision:
            details["expected_revision"] = expected_revision
        if isinstance(current_rev, str) and current_rev.strip():
            details["current_revision"] = current_rev.strip()
        return OmniUploadError(
            t("Giọng OmniVoice đã thay đổi ở thao tác khác. Hãy tải lại trước khi lưu hoặc xóa."),
            status=409,
            code="stale_revision",
            details=details,
        )
    if is_duplicate:
        clean_name = name or ""
        return OmniUploadError(
            t("Giọng OmniVoice '{name}' đã tồn tại trong thư viện. Hãy đặt tên khác.", name=clean_name),
            status=409,
            code="duplicate_voice",
            details={"name": clean_name} if clean_name else {},
        )
    if expected_revision is not None:
        details = {"resource": "omni_voice", "expected_revision": expected_revision}
        if isinstance(current_rev, str) and current_rev.strip():
            details["current_revision"] = current_rev.strip()
        return OmniUploadError(
            t("Giọng OmniVoice đã thay đổi ở thao tác khác. Hãy tải lại trước khi lưu hoặc xóa."),
            status=409,
            code="stale_revision",
            details=details,
        )
    return OmniUploadError(
        t("Giọng OmniVoice đã thay đổi ở thao tác khác. Hãy tải lại trước khi lưu hoặc xóa."),
        status=409,
        code="stale_revision",
        details={"resource": "omni_voice"},
    )


def _has_duplicate_voice_name(
    voice_dir: Path,
    clean_name: str,
    *,
    exclude_id: str | None = None,
    exclude_label: str | None = None,
) -> bool:
    target = _name_key(clean_name)
    excluded_key = _name_key(exclude_label) if exclude_label is not None else None
    if exclude_id is not None and excluded_key is not None and target == excluded_key:
        return False
    for voice in list_public_omni_voices(voice_dir, language=None):
        if exclude_id is not None and voice["id"] == exclude_id:
            continue
        if _name_key(voice["label"]) == target or _name_key(voice["id"]) == target:
            return True
    if voice_dir.is_dir():
        try:
            for entry in voice_dir.iterdir():
                if entry.name.startswith("."):
                    continue
                entry_key = _name_key(entry.name)
                if excluded_key is not None and entry_key == excluded_key:
                    continue
                if entry_key == target:
                    return True
        except OSError:
            pass
    return False


def get_omni_voice_preset_detail(
    omni_voice_dir: Path,
    voice_id: str,
) -> dict[str, Any]:
    """Read-only inspection of one OmniVoice preset detail without model work or disk mutation."""
    clean_id = validate_omni_voice_id(voice_id)
    if not omni_voice_dir.is_dir():
        raise OmniUploadError(
            t("Không tìm thấy giọng OmniVoice trong thư viện."),
            status=404,
            code="voice_not_found",
        )
    try:
        raw_detail = get_omni_preset(omni_voice_dir, clean_id)
    except (FileNotFoundError, KeyError, LookupError) as exc:
        raise OmniUploadError(
            t("Không tìm thấy giọng OmniVoice trong thư viện."),
            status=404,
            code="voice_not_found",
        ) from exc
    except ValueError as exc:
        raise OmniUploadError(
            t("Không tìm thấy giọng OmniVoice trong thư viện."),
            status=404,
            code="voice_not_found",
        ) from exc
    except OSError as exc:
        raise OmniUploadError(
            t("Không thể đọc thông tin giọng OmniVoice từ thư viện cục bộ."),
            status=500,
            code="omni_preset_read_failed",
        ) from exc
    return _sanitize_preset_detail(raw_detail)


def create_omni_voice_preset(
    omni_voice_dir: Path,
    upload_dir: Path,
    name: str,
    raw_samples: Mapping[str, bytes | Sequence[bytes]],
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
    lock: Any | None = None,
    language: str | None = None,
    supported_languages: Sequence[str] | str | None = None,
) -> tuple[dict[str, Any], int]:
    """Validate uploaded emotion clips in isolated staging and publish via speech.omni_presets."""
    clean_name = validate_omni_voice_name(name)
    norm_supported = (
        _normalize_supported_languages_input(supported_languages)
        if supported_languages is not None
        else None
    )
    effective_language = (
        language
        if language is not None
        else (norm_supported[0] if norm_supported is not None else "vi")
    )

    # Fast pre-check before audio decoding/transcoding.
    if _has_duplicate_voice_name(omni_voice_dir, clean_name):
        raise OmniUploadError(
            t("Giọng OmniVoice '{name}' đã tồn tại trong thư viện. Hãy đặt tên khác.", name=clean_name),
            status=409,
            code="duplicate_voice",
            details={"name": clean_name},
        )

    upload_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="omni-upload-", dir=upload_dir) as tmp_dir:
        staging_dir = Path(tmp_dir)
        validated_wavs = stage_validated_omni_samples(
            raw_samples,
            staging_dir,
            which_fn=which_fn,
            require_neutral=True,
        )

        def _publish() -> tuple[dict[str, Any], int]:
            if _has_duplicate_voice_name(omni_voice_dir, clean_name):
                raise OmniUploadError(
                    t("Giọng OmniVoice '{name}' đã tồn tại trong thư viện. Hãy đặt tên khác.", name=clean_name),
                    status=409,
                    code="duplicate_voice",
                    details={"name": clean_name},
                )
            try:
                created_id = create_omni_preset(
                    omni_voice_dir,
                    clean_name,
                    validated_wavs,
                    language=effective_language,
                    supported_languages=norm_supported,
                )
            except OmniPresetConflictError as exc:
                raise _map_conflict_error(exc, name=clean_name) from exc
            except FileExistsError as exc:
                raise OmniUploadError(
                    t("Giọng OmniVoice '{name}' đã tồn tại trong thư viện. Hãy đặt tên khác.", name=clean_name),
                    status=409,
                    code="duplicate_voice",
                    details={"name": clean_name},
                ) from exc
            except TimeoutError as exc:
                raise OmniUploadError(
                    t("Thư mục giọng OmniVoice đang bận xử lý yêu cầu khác. Hãy thử lại sau giây lát."),
                    status=409,
                    code="omni_preset_busy",
                ) from exc
            except ValueError as exc:
                msg = str(exc)
                if _looks_like_duplicate_error(msg):
                    raise OmniUploadError(
                        t("Giọng OmniVoice '{name}' đã tồn tại trong thư viện. Hãy đặt tên khác.", name=clean_name),
                        status=409,
                        code="duplicate_voice",
                        details={"name": clean_name},
                    ) from exc
                raise OmniUploadError(
                    t("Dữ liệu giọng OmniVoice không hợp lệ."),
                    status=400,
                    code="invalid_omni_preset",
                ) from exc
            except OSError as exc:
                raise OmniUploadError(
                    t("Không thể lưu bộ giọng OmniVoice vào thư viện cục bộ."),
                    status=500,
                    code="omni_preset_write_failed",
                ) from exc

            public_voices = list_public_omni_voices(omni_voice_dir, language=None)
            clean_id = str(created_id).strip()
            matched = next((v for v in public_voices if v["id"] == clean_id), None)
            if matched is None:
                matched = {
                    "id": clean_id,
                    "label": clean_name,
                    "language": effective_language,
                    "supported_languages": effective_omni_supported_languages(
                        norm_supported,
                        fallback_language=effective_language,
                    ),
                }
            return matched, len(public_voices)

        if lock is not None:
            with lock:
                return _publish()
        return _publish()


def update_omni_voice_preset(
    omni_voice_dir: Path,
    upload_dir: Path,
    voice_id: str,
    patch: OmniPatchPayload,
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
    lock: Any | None = None,
    before_commit: Callable[[str], None] | None = None,
) -> tuple[dict[str, Any], int]:
    """Validate optional audio replacements in isolated staging and update one OmniVoice preset."""
    clean_id = validate_omni_voice_id(voice_id)
    expected_revision = _validate_revision_token(patch.revision)
    clean_name = validate_omni_voice_name(patch.name) if patch.name is not None else None
    norm_supported = (
        _normalize_supported_languages_input(patch.supported_languages)
        if patch.supported_languages is not None
        else None
    )

    # Fast read-only pre-check before audio decoding/transcoding.
    current = get_omni_voice_preset_detail(omni_voice_dir, clean_id)
    if current["revision"] != expected_revision:
        raise OmniUploadError(
            t("Giọng OmniVoice đã thay đổi ở thao tác khác. Hãy tải lại trước khi lưu hoặc xóa."),
            status=409,
            code="stale_revision",
            details={
                "resource": "omni_voice",
                "expected_revision": expected_revision,
                "current_revision": current["revision"],
            },
        )
    if clean_name is not None and _has_duplicate_voice_name(
        omni_voice_dir,
        clean_name,
        exclude_id=clean_id,
        exclude_label=current["label"],
    ):
        raise OmniUploadError(
            t("Giọng OmniVoice '{name}' đã tồn tại trong thư viện. Hãy đặt tên khác.", name=clean_name),
            status=409,
            code="duplicate_voice",
            details={"name": clean_name},
        )
    if patch.primary_neutral is not None and "neutral" not in patch.samples:
        neutral_count = int(current["samples"]["neutral"])
        if patch.primary_neutral > neutral_count:
            raise OmniUploadError(
                t("Chỉ số mẫu chuẩn chính (primary_neutral) vượt quá số lượng mẫu hiện có."),
                status=400,
                code="invalid_primary_neutral",
                details={"field": "primary_neutral", "max_count": neutral_count},
            )

    def _commit(validated_wavs: dict[str, Path | list[Path]] | None) -> tuple[dict[str, Any], int]:
        if before_commit is not None:
            before_commit(clean_id)
        latest = get_omni_voice_preset_detail(omni_voice_dir, clean_id)
        if latest["revision"] != expected_revision:
            raise OmniUploadError(
                t("Giọng OmniVoice đã thay đổi ở thao tác khác. Hãy tải lại trước khi lưu hoặc xóa."),
                status=409,
                code="stale_revision",
                details={
                    "resource": "omni_voice",
                    "expected_revision": expected_revision,
                    "current_revision": latest["revision"],
                },
            )
        if clean_name is not None and _has_duplicate_voice_name(
            omni_voice_dir,
            clean_name,
            exclude_id=clean_id,
            exclude_label=latest["label"],
        ):
            raise OmniUploadError(
                t("Giọng OmniVoice '{name}' đã tồn tại trong thư viện. Hãy đặt tên khác.", name=clean_name),
                status=409,
                code="duplicate_voice",
                details={"name": clean_name},
            )
        if patch.primary_neutral is not None and not (validated_wavs and "neutral" in validated_wavs):
            neutral_count = int(latest["samples"]["neutral"])
            if patch.primary_neutral > neutral_count:
                raise OmniUploadError(
                    t("Chỉ số mẫu chuẩn chính (primary_neutral) vượt quá số lượng mẫu hiện có."),
                    status=400,
                    code="invalid_primary_neutral",
                    details={"field": "primary_neutral", "max_count": neutral_count},
                )
        try:
            updated_raw = update_omni_preset(
                omni_voice_dir,
                clean_id,
                name=clean_name,
                samples=validated_wavs if validated_wavs else None,
                remove=patch.remove,
                primary_neutral=patch.primary_neutral,
                supported_languages=norm_supported,
                expected_revision=expected_revision,
            )
        except (FileNotFoundError, KeyError, LookupError) as exc:
            raise OmniUploadError(
                t("Không tìm thấy giọng OmniVoice trong thư viện."),
                status=404,
                code="voice_not_found",
            ) from exc
        except OmniPresetConflictError as exc:
            raise _map_conflict_error(exc, name=clean_name, expected_revision=expected_revision) from exc
        except FileExistsError as exc:
            raise OmniUploadError(
                t(
                    "Giọng OmniVoice '{name}' đã tồn tại trong thư viện. Hãy đặt tên khác.",
                    name=clean_name or latest["label"],
                ),
                status=409,
                code="duplicate_voice",
                details={"name": clean_name or latest["label"]},
            ) from exc
        except TimeoutError as exc:
            raise OmniUploadError(
                t("Thư mục giọng OmniVoice đang bận xử lý yêu cầu khác. Hãy thử lại sau giây lát."),
                status=409,
                code="omni_preset_busy",
            ) from exc
        except ValueError as exc:
            msg = str(exc)
            if _looks_like_duplicate_error(msg):
                raise OmniUploadError(
                    t(
                        "Giọng OmniVoice '{name}' đã tồn tại trong thư viện. Hãy đặt tên khác.",
                        name=clean_name or latest["label"],
                    ),
                    status=409,
                    code="duplicate_voice",
                    details={"name": clean_name or latest["label"]},
                ) from exc
            if "primary_neutral" in msg.lower():
                raise OmniUploadError(
                    t("Chỉ số mẫu chuẩn chính (primary_neutral) vượt quá số lượng mẫu hiện có."),
                    status=400,
                    code="invalid_primary_neutral",
                ) from exc
            raise OmniUploadError(
                t("Dữ liệu giọng OmniVoice không hợp lệ."),
                status=400,
                code="invalid_omni_preset",
            ) from exc
        except OSError as exc:
            raise OmniUploadError(
                t("Không thể lưu bộ giọng OmniVoice vào thư viện cục bộ."),
                status=500,
                code="omni_preset_write_failed",
            ) from exc

        detail = _sanitize_preset_detail(updated_raw)
        public_voices = list_public_omni_voices(omni_voice_dir, language=None)
        return detail, len(public_voices)

    if patch.samples:
        upload_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="omni-patch-", dir=upload_dir) as tmp_dir:
            staging_dir = Path(tmp_dir)
            validated_wavs = stage_validated_omni_samples(
                patch.samples,
                staging_dir,
                which_fn=which_fn,
                require_neutral=False,
            )
            if lock is not None:
                with lock:
                    return _commit(validated_wavs)
            return _commit(validated_wavs)

    if lock is not None:
        with lock:
            return _commit(None)
    return _commit(None)


def delete_omni_voice_preset(
    omni_voice_dir: Path,
    voice_id: str,
    *,
    expected_revision: str,
    lock: Any | None = None,
    before_delete: Callable[[str, set[str]], None] | None = None,
) -> tuple[str, int]:
    """Delete one OmniVoice preset safely under lock after revision and in-use checks."""
    clean_id = validate_omni_voice_id(voice_id)
    clean_revision = _validate_revision_token(expected_revision)

    def _delete() -> tuple[str, int]:
        current = get_omni_voice_preset_detail(omni_voice_dir, clean_id)
        if current["revision"] != clean_revision:
            raise OmniUploadError(
                t("Giọng OmniVoice đã thay đổi ở thao tác khác. Hãy tải lại trước khi lưu hoặc xóa."),
                status=409,
                code="stale_revision",
                details={
                    "resource": "omni_voice",
                    "expected_revision": clean_revision,
                    "current_revision": current["revision"],
                },
            )
        related_ids: set[str] = {clean_id}
        for sample in read_omni_voice_catalog(omni_voice_dir, language=None):
            if sample.id == clean_id or sample.base_voice_id == clean_id:
                related_ids.add(sample.id)
        if before_delete is not None:
            before_delete(clean_id, related_ids)
        try:
            delete_omni_preset(
                omni_voice_dir,
                clean_id,
                expected_revision=clean_revision,
            )
        except (FileNotFoundError, KeyError, LookupError) as exc:
            raise OmniUploadError(
                t("Không tìm thấy giọng OmniVoice trong thư viện."),
                status=404,
                code="voice_not_found",
            ) from exc
        except OmniPresetConflictError as exc:
            raise _map_conflict_error(exc, expected_revision=clean_revision) from exc
        except TimeoutError as exc:
            raise OmniUploadError(
                t("Thư mục giọng OmniVoice đang bận xử lý yêu cầu khác. Hãy thử lại sau giây lát."),
                status=409,
                code="omni_preset_busy",
            ) from exc
        except ValueError as exc:
            raise OmniUploadError(
                t("Dữ liệu giọng OmniVoice không hợp lệ."),
                status=400,
                code="invalid_omni_preset",
            ) from exc
        except OSError as exc:
            raise OmniUploadError(
                t("Không thể xóa bộ giọng OmniVoice khỏi thư viện cục bộ."),
                status=500,
                code="omni_preset_delete_failed",
            ) from exc

        public_voices = list_public_omni_voices(omni_voice_dir, language=None)
        return clean_id, len(public_voices)

    if lock is not None:
        with lock:
            return _delete()
    return _delete()
