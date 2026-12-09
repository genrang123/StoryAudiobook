"""Validation, serialization, bundle detection, and local probe helpers for web settings."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import math
from pathlib import Path
import shutil
import tempfile
from typing import Any
from urllib.parse import urlsplit

from ..chat.chat_client import (
    ChatConfig,
    ChatError,
    VALID_MODES,
    VALID_REASONING_EFFORTS,
    get_secret,
    normalize_base_url,
)
from ..json_types import is_dict
from ..pipeline.readiness import (
    ReadinessReport,
    detect_voice_bundle,
)
from ..speech.local_tts import TtsConfig, TtsSession, save_cached_voices
from .config import (
    MachineDefaults,
    MachineSettings,
    SettingsReader,
    TTS_DEVICES,
    TTS_ENGINES,
    TTS_PROFILE_FIELDS,
    resolve_web_effective_tts,
)
from .i18n import (
    localize_bundle_missing_part,
    localize_known_core_error,
    localize_readiness_detail,
    readiness_state_label,
    t,
)

FFMPEG_INSTALL_COMMAND = "winget install Gyan.FFmpeg"
AI_PROBE_TIMEOUT_SECONDS = 30.0
TTS_PROBE_TIMEOUT_SECONDS = 60.0
FFMPEG_PROBE_TIMEOUT_SECONDS = 10.0
_MAX_API_KEY_UTF16_BYTES = 2560
_SAMPLE_TEXT_VI = "Xin chào, đây là câu mẫu để kiểm tra giọng đọc."
_SAMPLE_TEXT_EN = "Hello, this is a sample sentence for the voice."

TTS_ENGINE_GUIDANCE: dict[str, str] = {
    "vieneu": (
        "Chuẩn bị môi trường Python đã cài vieneu, thư mục snapshot VieNeu "
        "và bộ nhớ đệm Hugging Face chứa snapshot đó."
    ),
    "omnivoice": (
        "Chuẩn bị môi trường Python đã cài omnivoice và PyTorch; thư mục mô hình "
        "OmniVoice phải có audio_tokenizer. Không cần bộ nhớ đệm VieNeu."
    ),
    "kokoro": (
        "Chuẩn bị môi trường Python đã cài sherpa-onnx và bộ mô hình Kokoro ONNX "
        "có dữ liệu phát âm cho ngôn ngữ cần đọc."
    ),
    "espeak": (
        "Chuẩn bị thư mục eSpeak NG chứa tệp espeak-ng và dữ liệu espeak-ng-data "
        "(chạy CPU ngoại tuyến cho tiếng Anh và tiếng Trung; không cần bộ nhớ đệm VieNeu)."
    ),
    "supertonic": (
        "Chuẩn bị môi trường Python đã cài supertonic (onnxruntime) và thư mục mô hình "
        "Supertonic 3 ONNX kèm 10 giọng preset gốc F1–F5, M1–M5 (chạy CPU ngoại tuyến cho tiếng Anh; "
        "Open RAIL-M yêu cầu công bố nội dung do máy tạo và không có bảo đảm pháp lý từ bên thứ ba)."
    ),
}


class SettingsValidationError(ValueError):
    """Validation error carrying an optional field name and machine-readable code."""

    def __init__(self, message: str, *, field: str = "", code: str = "invalid_settings") -> None:
        super().__init__(message)
        self.message = message
        self.field = field
        self.code = code


class EffectiveProjectSettings:
    """Resolve project AI settings with explicit fallback to global defaults only when unset."""

    def __init__(self, project: SettingsReader, defaults: MachineDefaults) -> None:
        self._project = project
        self._defaults = defaults
        self.has_project_ai = bool(
            project.setting("base_url").strip() or project.setting("model").strip()
        )
        self.has_default_ai = bool(
            defaults.setting("base_url").strip() or defaults.setting("model").strip()
        )

    @property
    def ai_source(self) -> str:
        if self.has_project_ai:
            return "project"
        if self.has_default_ai:
            return "global_default"
        return "none"

    def setting(self, name: str, default: str = "") -> str:
        if self.has_project_ai:
            return self._project.setting(name, default)
        if name in {
            "base_url",
            "model",
            "mode",
            "streaming",
            "reasoning_effort",
            "chapter_concurrency",
            "input_rate",
            "output_rate",
        }:
            raw = self._project.setting(name, "")
            if raw:
                return raw
            return self._defaults.setting(name, default)
        return self._project.setting(name, default)


@dataclass(frozen=True)
class ValidatedAiSettings:
    base_url: str
    model: str
    mode: str
    streaming: bool
    reasoning_effort: str
    chapter_concurrency: int
    input_rate: float
    output_rate: float
    api_key: str
    clear_api_key: bool

    def to_settings_dict(self) -> dict[str, str]:
        return {
            "base_url": self.base_url,
            "model": self.model,
            "mode": self.mode,
            "streaming": "1" if self.streaming else "0",
            "reasoning_effort": self.reasoning_effort,
            "chapter_concurrency": str(self.chapter_concurrency),
            "input_rate": str(self.input_rate),
            "output_rate": str(self.output_rate),
        }

    def chat_config(self) -> ChatConfig | None:
        if not self.base_url or not self.model:
            return None
        return ChatConfig(
            self.base_url,
            self.model,
            self.mode,
            streaming=self.streaming,
            reasoning_effort=self.reasoning_effort,
        )


@dataclass(frozen=True)
class ValidatedTtsSettings:
    engine: str
    profiles: dict[str, dict[str, str]]

    def to_machine_updates(self) -> dict[str, str]:
        updates: dict[str, str] = {"tts/engine": self.engine}
        for eng, profile in self.profiles.items():
            for field in TTS_PROFILE_FIELDS:
                updates[f"tts/profiles/{eng}/{field}"] = profile[field]
        active = self.profiles[self.engine]
        for field in TTS_PROFILE_FIELDS:
            updates[f"tts/{field}"] = active[field]
        return updates


def _clean_text(raw: object, *, field: str, label: str, allow_empty: bool = True) -> str:
    if raw is None:
        return ""
    loc_label = t(label)
    if not isinstance(raw, str):
        raise SettingsValidationError(t("{label} phải là chuỗi ký tự.", label=loc_label), field=field)
    cleaned = raw.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise SettingsValidationError(
            t("{label} không được chứa ký tự điều khiển hoặc xuống dòng.", label=loc_label),
            field=field,
        )
    if not allow_empty and not cleaned:
        raise SettingsValidationError(t("{label} không được để trống.", label=loc_label), field=field)
    return cleaned


def _parse_bool(raw: object, *, default: bool, field: str, label: str) -> bool:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        lowered = raw.strip().lower()
        if lowered in {"1", "true", "yes"}:
            return True
        if lowered in {"0", "false", "no"}:
            return False
    raise SettingsValidationError(
        t("{label} phải là giá trị bật/tắt hợp lệ.", label=t(label)),
        field=field,
    )


def _parse_concurrency(raw: object) -> int:
    if raw is None or raw == "":
        return 3
    if isinstance(raw, bool):
        raise SettingsValidationError(
            t("Số chương dịch đồng thời phải là số nguyên từ 1 đến 8."),
            field="chapter_concurrency",
        )
    try:
        value = int(raw) if isinstance(raw, int) else int(str(raw).strip())
    except ValueError as exc:
        raise SettingsValidationError(
            t("Số chương dịch đồng thời phải là số nguyên từ 1 đến 8."),
            field="chapter_concurrency",
        ) from exc
    if value < 1 or value > 8:
        raise SettingsValidationError(
            t("Số chương dịch đồng thời phải nằm trong khoảng 1..8."),
            field="chapter_concurrency",
        )
    return value


def _parse_rate(raw: object, *, field: str, label: str) -> float:
    if raw is None or raw == "":
        return 0.0
    loc_label = t(label)
    if isinstance(raw, bool):
        raise SettingsValidationError(t("{label} phải là số không âm.", label=loc_label), field=field)
    try:
        value = float(raw) if isinstance(raw, (int, float)) else float(str(raw).strip())
    except ValueError as exc:
        raise SettingsValidationError(t("{label} phải là số hợp lệ.", label=loc_label), field=field) from exc
    if not math.isfinite(value) or value < 0.0 or value > 1000.0:
        raise SettingsValidationError(t("{label} phải nằm trong khoảng 0..1000.", label=loc_label), field=field)
    return round(value, 4)


def _translate_chat_config_error(exc: ValueError) -> str:
    msg = str(exc)
    if "Model must be a non-empty string" in msg:
        return t("Cần nhập tên mô hình AI khi đã điền địa chỉ máy chủ.")
    if "Base URL must be a non-empty" in msg or "Base URL is invalid" in msg:
        return t(
            "Địa chỉ máy chủ AI không hợp lệ (ví dụ: https://api.example.com/v1 hoặc http://127.0.0.1:8080/v1)."
        )
    if "must not contain a query or fragment" in msg:
        return t("Địa chỉ máy chủ AI không được chứa tham số truy vấn (?) hoặc neo (#).")
    if "must not contain credentials" in msg:
        return t("Địa chỉ máy chủ AI không được chứa tên đăng nhập hoặc mật khẩu trong URL.")
    if "scheme must be http or https" in msg:
        return t(
            "Địa chỉ máy chủ AI phải bắt đầu bằng https:// (hoặc http:// cho địa chỉ cục bộ 127.0.0.1 / localhost)."
        )
    if "HTTP is only allowed for loopback" in msg:
        return t(
            "Chỉ cho phép http:// với địa chỉ cục bộ (127.0.0.1 / localhost); máy chủ từ xa bắt buộc dùng https://."
        )
    if "resolve exclusively to loopback" in msg:
        return t("Địa chỉ http://localhost phải phân giải hoàn toàn về máy cục bộ.")
    return t("Cấu hình máy chủ AI không hợp lệ: {detail}", detail=msg)


def validate_ai_payload(
    payload: Mapping[str, Any],
    *,
    require_configured: bool = False,
) -> ValidatedAiSettings:
    raw_url = _clean_text(payload.get("base_url"), field="base_url", label="Địa chỉ máy chủ AI")
    raw_model = _clean_text(payload.get("model"), field="model", label="Tên mô hình AI")
    mode = _clean_text(payload.get("mode") or "prompt", field="mode", label="Định dạng phản hồi") or "prompt"
    if mode not in VALID_MODES:
        raise SettingsValidationError(
            t("Định dạng phản hồi chỉ chấp nhận 'prompt' hoặc 'json_schema'."),
            field="mode",
        )
    reasoning = (
        _clean_text(
            payload.get("reasoning_effort") or "medium",
            field="reasoning_effort",
            label="Mức suy luận",
        )
        or "medium"
    )
    if reasoning not in VALID_REASONING_EFFORTS:
        raise SettingsValidationError(
            t("Mức suy luận chỉ chấp nhận 'low', 'medium' hoặc 'high'."),
            field="reasoning_effort",
        )

    default_streaming = False
    if raw_url:
        try:
            default_streaming = urlsplit(raw_url).hostname == "9router.sondoan.dev"
        except ValueError:
            default_streaming = False
    streaming = _parse_bool(
        payload.get("streaming"),
        default=default_streaming,
        field="streaming",
        label="Nhận phản hồi từng phần (streaming)",
    )
    concurrency = _parse_concurrency(payload.get("chapter_concurrency"))
    input_rate = _parse_rate(payload.get("input_rate"), field="input_rate", label="Đơn giá vào / 1K token")
    output_rate = _parse_rate(payload.get("output_rate"), field="output_rate", label="Đơn giá ra / 1K token")

    api_key = _clean_text(payload.get("api_key"), field="api_key", label="Khóa API")
    clear_api_key = _parse_bool(
        payload.get("clear_api_key"),
        default=False,
        field="clear_api_key",
        label="Xóa khóa API đã lưu",
    )
    if clear_api_key and api_key:
        raise SettingsValidationError(
            t("Không thể vừa nhập khóa API mới vừa chọn xóa khóa đã lưu."),
            field="api_key",
        )
    if api_key and len(api_key.encode("utf-16-le")) > _MAX_API_KEY_UTF16_BYTES:
        raise SettingsValidationError(
            t("Khóa API vượt quá dung lượng tối đa của Windows Credential Manager."),
            field="api_key",
        )

    normalized_url = ""
    cleaned_model = ""
    if require_configured and (not raw_url or not raw_model):
        raise SettingsValidationError(
            t("Cần nhập đầy đủ địa chỉ máy chủ AI và tên mô hình trước khi kiểm tra."),
            field="base_url" if not raw_url else "model",
        )
    if raw_url or raw_model:
        try:
            cfg = ChatConfig(
                raw_url,
                raw_model,
                mode,
                streaming=streaming,
                reasoning_effort=reasoning,
            )
        except ValueError as exc:
            field_name = "model" if (raw_url and not raw_model) else "base_url"
            raise SettingsValidationError(_translate_chat_config_error(exc), field=field_name) from exc
        normalized_url = cfg.base_url
        cleaned_model = cfg.model
    elif api_key or clear_api_key:
        raise SettingsValidationError(
            t("Cần nhập địa chỉ máy chủ AI hợp lệ để lưu hoặc xóa khóa API."),
            field="base_url",
        )

    return ValidatedAiSettings(
        base_url=normalized_url,
        model=cleaned_model,
        mode=mode,
        streaming=streaming,
        reasoning_effort=reasoning,
        chapter_concurrency=concurrency,
        input_rate=input_rate,
        output_rate=output_rate,
        api_key=api_key,
        clear_api_key=clear_api_key,
    )


def serialize_ai_settings(
    reader: SettingsReader,
    *,
    get_secret_fn: Callable[[str], str] = get_secret,
) -> dict[str, Any]:
    raw_url = reader.setting("base_url").strip()
    model = reader.setting("model").strip()
    mode = reader.setting("mode", "prompt").strip() or "prompt"
    if mode not in VALID_MODES:
        mode = "prompt"
    reasoning = reader.setting("reasoning_effort", "medium").strip() or "medium"
    if reasoning not in VALID_REASONING_EFFORTS:
        reasoning = "medium"

    default_streaming = False
    normalized_url = raw_url
    if raw_url:
        try:
            normalized_url = normalize_base_url(raw_url)
            default_streaming = urlsplit(normalized_url).hostname == "9router.sondoan.dev"
        except ValueError:
            normalized_url = raw_url
    streaming_raw = reader.setting("streaming").strip()
    if streaming_raw in {"1", "0"}:
        streaming = streaming_raw == "1"
    else:
        streaming = default_streaming

    try:
        concurrency = max(1, min(8, int(reader.setting("chapter_concurrency", "3") or "3")))
    except ValueError:
        concurrency = 3

    def _safe_float(name: str) -> float:
        try:
            val = float(reader.setting(name, "0") or "0")
            return round(val, 4) if math.isfinite(val) and 0.0 <= val <= 1000.0 else 0.0
        except ValueError:
            return 0.0

    has_api_key = False
    if normalized_url:
        try:
            has_api_key = bool(get_secret_fn(normalize_base_url(normalized_url)))
        except (ValueError, ChatError, OSError):
            has_api_key = False

    return {
        "base_url": normalized_url,
        "model": model,
        "mode": mode,
        "streaming": streaming,
        "reasoning_effort": reasoning,
        "chapter_concurrency": concurrency,
        "input_rate": _safe_float("input_rate"),
        "output_rate": _safe_float("output_rate"),
        "has_api_key": has_api_key,
    }


def read_tts_profiles(
    machine: MachineSettings,
    installed_tts_fn: Callable[[str], dict[str, str]],
    *,
    omni_voice_dir: Path | None = None,
) -> tuple[str, dict[str, dict[str, str]], dict[str, dict[str, str]], bool]:
    """Return (active_engine, editable_profiles, installed_defaults, auto_detected)."""
    active_engine, effective_profile, auto_detected = resolve_web_effective_tts(
        machine,
        installed_tts_fn,
        omni_voice_dir=omni_voice_dir,
    )

    installed_map: dict[str, dict[str, str]] = {}
    profiles: dict[str, dict[str, str]] = {}
    for engine in TTS_ENGINES:
        normalized_detected = _normalize_detected_tts_profile(engine, installed_tts_fn(engine))
        installed_map[engine] = normalized_detected
        if engine == active_engine and not auto_detected:
            profiles[engine] = {
                "python": effective_profile.get("python", "").strip(),
                "model": effective_profile.get("model", "").strip(),
                "device": effective_profile.get("device", "cpu").strip() or "cpu",
                "hf_cache": effective_profile.get("hf_cache", "").strip() if engine == "vieneu" else "",
            }
            continue
        profiles[engine] = resolve_engine_tts_profile(machine, installed_tts_fn, engine)

    return active_engine, profiles, installed_map, auto_detected


def _normalize_detected_tts_profile(engine: str, raw: Mapping[str, Any] | None) -> dict[str, str]:
    detected = dict(raw or {})
    raw_device = str(detected.get("device", "cpu") or "cpu").strip()
    return {
        "python": str(detected.get("python", "") or "").strip(),
        "model": str(detected.get("model", "") or "").strip(),
        "device": raw_device if raw_device in TTS_DEVICES else "cpu",
        "hf_cache": str(detected.get("hf_cache", "") or "").strip() if engine == "vieneu" else "",
    }


def resolve_engine_tts_profile(
    machine: MachineSettings,
    installed_tts_fn: Callable[[str], dict[str, str]],
    engine: str,
) -> dict[str, str]:
    """Merge installed defaults and saved machine settings for a single TTS engine."""
    if engine not in TTS_ENGINES:
        raise SettingsValidationError(
            t("Bộ đọc TTS chỉ chấp nhận 'vieneu', 'omnivoice', 'kokoro', 'espeak' hoặc 'supertonic'."),
            field="tts.engine",
            code="invalid_engine",
        )
    profile = _normalize_detected_tts_profile(engine, installed_tts_fn(engine))
    saved_engine = str(machine.value("tts/engine", "vieneu") or "vieneu").strip()
    if saved_engine not in TTS_ENGINES:
        saved_engine = "vieneu"

    for field in TTS_PROFILE_FIELDS:
        prof_key = f"tts/profiles/{engine}/{field}"
        saved_val = ""
        if machine.contains(prof_key):
            raw = machine.value(prof_key, "")
            saved_val = str(raw if raw is not None else "").strip()
        if engine == saved_engine and machine.contains(f"tts/{field}"):
            raw_top = machine.value(f"tts/{field}", "")
            top_val = str(raw_top if raw_top is not None else "").strip()
            if top_val:
                saved_val = top_val
        if field == "device":
            if saved_val in TTS_DEVICES:
                profile["device"] = saved_val
        elif field == "hf_cache":
            if engine == "vieneu" and saved_val:
                profile["hf_cache"] = saved_val
        elif saved_val:
            profile[field] = saved_val

    if engine != "vieneu":
        profile["hf_cache"] = ""
    if profile["device"] not in TTS_DEVICES:
        profile["device"] = "cpu"
    return profile


def validate_installed_tts_profile(
    engine: str,
    raw_profile: Mapping[str, Any],
    *,
    fallback_device: str = "cpu",
    omni_voice_dir: Path | None = None,
) -> dict[str, str]:
    """Validate and normalize the profile dictionary returned by install_tts_engine."""
    if engine not in TTS_ENGINES:
        raise SettingsValidationError(
            t("Bộ đọc TTS chỉ chấp nhận 'vieneu', 'omnivoice', 'kokoro', 'espeak' hoặc 'supertonic'."),
            field="tts.engine",
            code="invalid_engine",
        )
    safe_fallback_device = fallback_device if fallback_device in TTS_DEVICES else "cpu"
    candidate: dict[str, Any] = {
        "python": raw_profile.get("python", ""),
        "model": raw_profile.get("model", ""),
        "device": raw_profile.get("device") or safe_fallback_device,
        "hf_cache": raw_profile.get("hf_cache", "") if engine == "vieneu" else "",
    }
    profile = _validate_single_tts_profile(
        engine,
        candidate,
        strict_existing_paths=True,
        omni_voice_dir=omni_voice_dir,
    )
    if not profile["python"]:
        raise SettingsValidationError(
            t("Trình cài đặt không trả về đường dẫn Python hợp lệ."),
            field="tts.python",
        )
    if not profile["model"]:
        raise SettingsValidationError(
            t("Trình cài đặt không trả về thư mục mô hình hợp lệ."),
            field="tts.model",
        )
    if engine == "vieneu" and not profile["hf_cache"]:
        raise SettingsValidationError(
            t("Trình cài đặt VieNeu không trả về thư mục bộ nhớ đệm (HF cache)."),
            field="tts.hf_cache",
        )
    try:
        cfg = TtsConfig(
            engine=engine,
            python=Path(profile["python"]),
            model=Path(profile["model"]),
            device=profile["device"],
            hf_cache=Path(profile["hf_cache"]) if engine == "vieneu" and profile["hf_cache"] else None,
            voice_dir=omni_voice_dir if engine == "omnivoice" else None,
        )
    except ValueError as exc:
        raise SettingsValidationError(localize_known_core_error(str(exc)), field="tts") from exc
    return {
        "python": str(cfg.python),
        "model": str(cfg.model),
        "device": cfg.device,
        "hf_cache": str(cfg.hf_cache) if engine == "vieneu" and cfg.hf_cache is not None else "",
    }


def _validate_single_tts_profile(
    engine: str,
    raw_profile: Mapping[str, Any],
    *,
    strict_existing_paths: bool,
    omni_voice_dir: Path | None,
) -> dict[str, str]:
    python_str = _clean_text(raw_profile.get("python"), field="tts.python", label="Đường dẫn Python bộ đọc")
    model_str = _clean_text(raw_profile.get("model"), field="tts.model", label="Thư mục mô hình TTS")
    device = (
        _clean_text(raw_profile.get("device") or "cpu", field="tts.device", label="Thiết bị xử lý")
        or "cpu"
    )
    if device not in TTS_DEVICES:
        raise SettingsValidationError(
            t("Thiết bị xử lý chỉ chấp nhận 'cpu' hoặc 'cuda'."),
            field="tts.device",
        )
    hf_cache_str = (
        _clean_text(raw_profile.get("hf_cache"), field="tts.hf_cache", label="Bộ nhớ đệm VieNeu")
        if engine == "vieneu"
        else ""
    )

    if strict_existing_paths:
        if python_str:
            py_path = Path(python_str).expanduser()
            if not py_path.is_file():
                raise SettingsValidationError(
                    t("Không tìm thấy tệp Python của bộ đọc ({engine}): {path}", engine=engine, path=python_str),
                    field="tts.python",
                )
        if model_str:
            model_path = Path(model_str).expanduser()
            if not model_path.is_dir():
                raise SettingsValidationError(
                    t("Không tìm thấy thư mục mô hình ({engine}): {path}", engine=engine, path=model_str),
                    field="tts.model",
                )
        if engine == "vieneu" and hf_cache_str:
            cache_path = Path(hf_cache_str).expanduser()
            if not cache_path.is_dir():
                raise SettingsValidationError(
                    t("Không tìm thấy thư mục bộ nhớ đệm VieNeu: {path}", path=hf_cache_str),
                    field="tts.hf_cache",
                )
        if engine == "omnivoice" and python_str and model_str:
            try:
                TtsConfig(
                    engine="omnivoice",
                    python=Path(python_str),
                    model=Path(model_str),
                    device=device,
                    hf_cache=None,
                    voice_dir=omni_voice_dir,
                )
            except ValueError as exc:
                raise SettingsValidationError(localize_known_core_error(str(exc)), field="tts.model") from exc

    return {
        "python": python_str,
        "model": model_str,
        "device": device,
        "hf_cache": hf_cache_str,
    }


def validate_tts_payload(
    payload: Mapping[str, Any],
    *,
    machine: MachineSettings,
    installed_tts_fn: Callable[[str], dict[str, str]],
    omni_voice_dir: Path | None,
) -> ValidatedTtsSettings:
    current_engine, existing_profiles, _, _ = read_tts_profiles(
        machine, installed_tts_fn, omni_voice_dir=omni_voice_dir
    )
    engine = _clean_text(
        payload.get("engine") or current_engine,
        field="tts.engine",
        label="Bộ đọc TTS",
        allow_empty=False,
    )
    if engine not in TTS_ENGINES:
        raise SettingsValidationError(
            t("Bộ đọc TTS chỉ chấp nhận 'vieneu', 'omnivoice', 'kokoro', 'espeak' hoặc 'supertonic'."),
            field="tts.engine",
        )

    merged_profiles: dict[str, dict[str, str]] = {
        eng: dict(prof) for eng, prof in existing_profiles.items()
    }
    raw_profiles = payload.get("profiles")
    if raw_profiles is not None:
        if not is_dict(raw_profiles):
            raise SettingsValidationError(t("Dữ liệu profiles TTS không hợp lệ."), field="tts.profiles")
        for eng_key, raw_prof in raw_profiles.items():
            if not isinstance(eng_key, str) or eng_key not in TTS_ENGINES:
                continue
            if not is_dict(raw_prof):
                raise SettingsValidationError(
                    t("Hồ sơ bộ đọc {engine} không hợp lệ.", engine=eng_key),
                    field="tts.profiles",
                )
            merged_profiles[eng_key] = _validate_single_tts_profile(
                eng_key,
                raw_prof,
                strict_existing_paths=(eng_key == engine),
                omni_voice_dir=omni_voice_dir,
            )

    if any(k in payload for k in TTS_PROFILE_FIELDS):
        direct_profile: dict[str, Any] = dict(merged_profiles[engine])
        for field in TTS_PROFILE_FIELDS:
            if field in payload:
                direct_profile[field] = payload[field]
        merged_profiles[engine] = _validate_single_tts_profile(
            engine,
            direct_profile,
            strict_existing_paths=True,
            omni_voice_dir=omni_voice_dir,
        )
    else:
        # Always validate active engine paths on save.
        merged_profiles[engine] = _validate_single_tts_profile(
            engine,
            merged_profiles[engine],
            strict_existing_paths=True,
            omni_voice_dir=omni_voice_dir,
        )

    return ValidatedTtsSettings(engine=engine, profiles=merged_profiles)


def validate_tts_probe_payload(
    payload: Mapping[str, Any],
    *,
    omni_voice_dir: Path | None,
) -> TtsConfig:
    engine = _clean_text(payload.get("engine"), field="tts.engine", label="Bộ đọc TTS", allow_empty=False)
    if engine not in TTS_ENGINES:
        raise SettingsValidationError(
            t("Bộ đọc TTS chỉ chấp nhận 'vieneu', 'omnivoice', 'kokoro', 'espeak' hoặc 'supertonic'."),
            field="tts.engine",
        )
    profile = _validate_single_tts_profile(
        engine,
        payload,
        strict_existing_paths=True,
        omni_voice_dir=omni_voice_dir,
    )
    if not profile["python"]:
        raise SettingsValidationError(t("Chưa có đường dẫn tệp Python của bộ đọc."), field="tts.python")
    if not profile["model"]:
        raise SettingsValidationError(t("Chưa có đường dẫn thư mục mô hình."), field="tts.model")
    if engine == "vieneu" and not profile["hf_cache"]:
        raise SettingsValidationError(t("VieNeu cần đường dẫn thư mục bộ nhớ đệm (HF cache)."), field="tts.hf_cache")
    try:
        return TtsConfig(
            engine=engine,
            python=Path(profile["python"]),
            model=Path(profile["model"]),
            device=profile["device"],
            hf_cache=Path(profile["hf_cache"]) if engine == "vieneu" and profile["hf_cache"] else None,
            voice_dir=omni_voice_dir if engine == "omnivoice" else None,
        )
    except ValueError as exc:
        raise SettingsValidationError(localize_known_core_error(str(exc)), field="tts") from exc


def detect_voice_bundle_payload(folder: str, *, preferred_engine: str = "") -> dict[str, Any]:
    cleaned_folder = _clean_text(folder, field="folder", label="Thư mục bộ giọng", allow_empty=False)
    path = Path(cleaned_folder).expanduser()
    if not path.is_dir():
        raise SettingsValidationError(
            t("Thư mục không tồn tại trên máy: {folder}", folder=cleaned_folder),
            field="folder",
            code="folder_not_found",
        )
    pref = preferred_engine.strip() if preferred_engine.strip() in TTS_ENGINES else ""
    bundle = detect_voice_bundle(path, preferred_engine=pref)
    if bundle is None:
        return {
            "found": False,
            "complete": False,
            "engine": pref or "vieneu",
            "python": "",
            "model": "",
            "hf_cache": "",
            "device": "cpu",
            "missing_parts": [],
            "message": t(
                "Không tìm thấy bộ giọng tương thích trong thư mục đã chọn. "
                "Thư mục cần chứa môi trường Python bộ đọc (ví dụ runtime/venv hoặc runtime/omnivoice) "
                "và thư mục mô hình."
            ),
        }
    localized_missing = [localize_bundle_missing_part(part) for part in bundle.missing_parts]
    if bundle.complete:
        message = t(
            "Đã nhận diện đầy đủ bộ giọng {engine}. Bấm Kiểm tra bộ đọc để xác nhận hoạt động, rồi bấm Lưu cài đặt.",
            engine=bundle.engine,
        )
    else:
        message = t(
            "Đã nhận diện một phần bộ giọng {engine}; vẫn còn thiếu: {missing}. Mở phần đường dẫn để bổ sung.",
            engine=bundle.engine,
            missing=", ".join(localized_missing),
        )
    return {
        "found": True,
        "complete": bundle.complete,
        "engine": bundle.engine,
        "python": bundle.python,
        "model": bundle.model,
        "hf_cache": bundle.hf_cache,
        "device": bundle.device,
        "missing_parts": localized_missing,
        "message": message,
    }


def probe_tts_local(
    config: TtsConfig,
    *,
    voice_cache_path: Path | None = None,
    timeout: float = TTS_PROBE_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run a bounded local TTS worker probe, synthesize one short sample, and close immediately."""
    with TtsSession(config, timeout=timeout) as session:
        all_voices = session.voices()
        vi_voices = session.voices("vi")
        if vi_voices and voice_cache_path is not None:
            try:
                save_cached_voices(voice_cache_path, config, "vi", vi_voices)
            except OSError:
                pass
        usable_all = [v for v in all_voices if not v.base_voice_id and not v.emotion]
        usable_vi = [v for v in vi_voices if not v.base_voice_id and not v.emotion]
        candidates = usable_vi or usable_all
        if not candidates:
            if config.engine == "omnivoice":
                return {
                    "ok": True,
                    "verified": False,
                    "voice_count": len(usable_all),
                    "sample_voice_label": "",
                    "message": t(
                        "Đã nạp mô hình OmniVoice nhưng chưa có giọng tiếng Việt nào trong thư mục giọng."
                    ),
                }
            raise ValueError(t("Mô hình TTS không trả về giọng đọc phù hợp."))
        voice = candidates[0]
        base_lang = voice.language.strip().lower().replace("_", "-").split("-")[0]
        sample = _SAMPLE_TEXT_VI if base_lang == "vi" else _SAMPLE_TEXT_EN
        with tempfile.TemporaryDirectory(prefix="story-web-tts-probe-") as tmp_dir:
            output = Path(tmp_dir) / "probe.wav"
            session.synthesize(sample, voice.id, voice.language, output)
            if not output.is_file() or output.stat().st_size <= 44:
                raise RuntimeError(t("Bộ đọc không tạo được dữ liệu âm thanh mẫu hợp lệ."))
        sample_label = f"{voice.label} ({voice.language})"
        return {
            "ok": True,
            "verified": True,
            "voice_count": len(usable_all),
            "sample_voice_label": sample_label,
            "message": t(
                "Bộ đọc {engine} hoạt động tốt ({count} giọng). Mẫu thử: {sample_label}.",
                engine=config.engine,
                count=len(usable_all),
                sample_label=sample_label,
            ),
        }


def serialize_ffmpeg_status(
    report: ReadinessReport,
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> dict[str, Any]:
    found = bool(which_fn("ffmpeg"))
    return {
        "found": found,
        "state": report.ffmpeg.state,
        "state_label": readiness_state_label(report.ffmpeg.state),
        "detail": localize_readiness_detail(report.ffmpeg.detail),
        "action_hint": localize_readiness_detail(report.ffmpeg.action_hint),
        "install_command": FFMPEG_INSTALL_COMMAND,
    }
