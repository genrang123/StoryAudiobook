"""Setup readiness, voice bundle detection, and FFmpeg MP3 probing."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Literal, Protocol

from ..chat.chat_client import ChatConfig
from ..speech.local_tts import TtsConfig

ReadinessState = Literal["missing", "configured", "verified"]

STATE_LABELS: dict[ReadinessState, str] = {
    "missing": "Còn thiếu",
    "configured": "Đã tìm thấy cấu hình",
    "verified": "Đã kiểm tra hoạt động",
}

_TTS_ENGINES = ("vieneu", "omnivoice", "kokoro", "espeak", "supertonic")
_VIETNAMESE_ENGINE_ORDER = ("vieneu", "omnivoice", "kokoro", "espeak", "supertonic")


class _SettingsLike(Protocol):
    def setting(self, name: str, default: str = "") -> str: ...


class _MachineLike(Protocol):
    def value(self, key: str, defaultValue: Any = ..., /) -> Any: ...
    def contains(self, key: str, /) -> bool: ...


@dataclass(frozen=True)
class ComponentStatus:
    key: str
    name: str
    state: ReadinessState
    detail: str
    action_hint: str
    settings_section: str

    @property
    def state_label(self) -> str:
        return STATE_LABELS[self.state]


@dataclass(frozen=True)
class ReadinessReport:
    ai: ComponentStatus
    tts: ComponentStatus
    ffmpeg: ComponentStatus
    effective_tts: dict[str, str]
    tts_engine: str
    auto_detected_tts: bool = False

    @property
    def components(self) -> tuple[ComponentStatus, ComponentStatus, ComponentStatus]:
        return (self.ai, self.tts, self.ffmpeg)

    @property
    def missing_items(self) -> tuple[ComponentStatus, ...]:
        return tuple(item for item in self.components if item.state == "missing")

    @property
    def all_configured(self) -> bool:
        return not self.missing_items

    @property
    def all_verified(self) -> bool:
        return all(item.state == "verified" for item in self.components)

    def primary_missing_section(self) -> str:
        if self.missing_items:
            return self.missing_items[0].settings_section
        return "Kết nối AI"

    def summary_text(self) -> str:
        def _phrase(item: ComponentStatus) -> str:
            return {
                "ai": "kết nối AI",
                "tts": "bộ giọng tiếng Việt",
                "ffmpeg": "FFmpeg (MP3)",
            }.get(item.key, item.name)

        if self.missing_items:
            names = ", ".join(_phrase(item) for item in self.missing_items)
            return f"Cần thiết lập: {names}."
        if self.all_verified:
            return "Đã kiểm tra hoạt động: kết nối AI, bộ giọng tiếng Việt và FFmpeg (MP3)."
        verified = [_phrase(item) for item in self.components if item.state == "verified"]
        configured = [_phrase(item) for item in self.components if item.state == "configured"]
        parts: list[str] = []
        if verified:
            parts.append("Đã kiểm tra hoạt động: " + ", ".join(verified))
        if configured:
            parts.append("Đã tìm thấy cấu hình: " + ", ".join(configured))
        return ". ".join(parts) + "."


@dataclass(frozen=True)
class DetectedBundle:
    engine: str
    python: str
    model: str
    hf_cache: str
    device: str = "cpu"
    missing_parts: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return not self.missing_parts


def chat_signature(
    base_url: str,
    model: str,
    mode: str = "prompt",
    streaming: bool | None = None,
    reasoning_effort: str = "medium",
) -> str:
    return "|".join((
        base_url.strip().rstrip("/"),
        model.strip(),
        mode.strip(),
        "" if streaming is None else ("1" if streaming else "0"),
        reasoning_effort.strip(),
    ))


def tts_signature(engine: str, python: str, model: str, device: str, hf_cache: str) -> str:
    def _norm(value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            return ""
        try:
            return str(Path(cleaned).expanduser().resolve())
        except OSError:
            return cleaned

    return "|".join((
        engine.strip(),
        _norm(python),
        _norm(model),
        device.strip() or "cpu",
        _norm(hf_cache) if engine.strip() != "omnivoice" else "",
    ))


def ffmpeg_signature(ffmpeg_path: str) -> str:
    cleaned = ffmpeg_path.strip()
    if not cleaned:
        return ""
    try:
        resolved = Path(cleaned).resolve()
        stat = resolved.stat()
        return f"{resolved}|{stat.st_size}|{stat.st_mtime_ns}"
    except OSError:
        return cleaned


def _creation_flags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def probe_ffmpeg_mp3(ffmpeg: str = "ffmpeg", *, timeout: float = 10.0) -> tuple[bool, str, str]:
    """Verify FFmpeg exists and supports libmp3lame outside the UI thread.

    Returns (ok, resolved_path, message).
    """
    resolved = shutil.which(ffmpeg) if Path(ffmpeg).name == ffmpeg else (
        str(Path(ffmpeg).resolve()) if Path(ffmpeg).is_file() else None
    )
    if not resolved:
        return (
            False,
            "",
            "Chưa tìm thấy FFmpeg trong PATH. Cài FFmpeg có libmp3lame (ví dụ: winget install Gyan.FFmpeg) rồi thử lại.",
        )
    try:
        result = subprocess.run(
            [resolved, "-hide_banner", "-encoders"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=timeout,
            creationflags=_creation_flags(),
        )
    except FileNotFoundError:
        return False, "", "Không chạy được FFmpeg. Kiểm tra đường dẫn FFmpeg trong PATH."
    except subprocess.TimeoutExpired:
        return False, resolved, "Kiểm tra FFmpeg vượt quá thời gian chờ."
    except OSError as exc:
        return False, resolved, f"Không chạy được FFmpeg: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return False, resolved, f"FFmpeg trả mã lỗi {result.returncode}" + (f": {detail}" if detail else ".")
    if "libmp3lame" not in (result.stdout or ""):
        return (
            False,
            resolved,
            "Tìm thấy FFmpeg nhưng không có bộ mã hóa MP3 (libmp3lame). Hãy cài bản FFmpeg đầy đủ có libmp3lame.",
        )
    return True, resolved, f"FFmpeg có bộ mã hóa MP3 (libmp3lame) hoạt động tốt ({resolved})."


def _find_vieneu_snapshot(models_dir: Path) -> Path | None:
    repo = models_dir / "models--pnnbao-ump--VieNeu-TTS-v3-Turbo"
    try:
        revision = (repo / "refs" / "main").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        revision = ""
    if len(revision) == 40 and all(c in "0123456789abcdef" for c in revision):
        snap = repo / "snapshots" / revision
        if snap.is_dir():
            return snap
    snaps = repo / "snapshots"
    if snaps.is_dir():
        for child in sorted(snaps.iterdir()):
            if child.is_dir():
                return child
    return None


def _python_in(base: Path, env_names: tuple[str, ...]) -> Path | None:
    candidates = [
        *(base / env / "Scripts" / "python.exe" for env in env_names),
        *(base / env / "bin" / "python" for env in env_names),
        base / "Scripts" / "python.exe",
        base / "bin" / "python",
        base / "python.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def detect_voice_bundle(folder: Path, *, preferred_engine: str = "") -> DetectedBundle | None:
    """Detect TTS engine, Python runtime, model snapshot, and HF cache from one user-selected folder."""
    root = Path(folder).expanduser()
    if not root.is_dir():
        return None
    bases = [root / "runtime", root] if (root / "runtime").is_dir() else [root]
    order: list[str] = []
    if preferred_engine in _TTS_ENGINES:
        order.append(preferred_engine)
    for eng in _VIETNAMESE_ENGINE_ORDER:
        if eng not in order:
            order.append(eng)

    partial: DetectedBundle | None = None
    for base in bases:
        models_dir = base / "models" if (base / "models").is_dir() else base
        for eng in order:
            if eng == "vieneu":
                py = _python_in(base, ("venv", "vieneu"))
                snap = _find_vieneu_snapshot(models_dir)
                hf_cache: Path | None = None
                if snap is not None:
                    hf_cache = models_dir
                elif (base / "refs" / "main").is_file() and (base / "snapshots").is_dir():
                    snap = _find_vieneu_snapshot(base.parent)
                    hf_cache = base.parent if snap is not None else None
                elif any(base.glob("VieNeu*")):
                    direct = next((p for p in sorted(base.glob("VieNeu*")) if p.is_dir()), None)
                    if direct is not None:
                        snap = direct
                        hf_cache = models_dir if models_dir.is_dir() else base
                if py is None and snap is None:
                    continue
                missing: list[str] = []
                if py is None:
                    missing.append("Python của bộ đọc (vieneu)")
                if snap is None:
                    missing.append("thư mục mô hình VieNeu")
                if hf_cache is None:
                    missing.append("bộ nhớ đệm VieNeu")
                bundle = DetectedBundle(
                    engine="vieneu",
                    python=str(py) if py else "",
                    model=str(snap) if snap else "",
                    hf_cache=str(hf_cache) if hf_cache else "",
                    missing_parts=tuple(missing),
                )
            elif eng == "omnivoice":
                py = _python_in(base, ("omnivoice", "venv"))
                model: Path | None = None
                for candidate in (models_dir / "OmniVoice", base / "OmniVoice", base):
                    if candidate.is_dir() and (
                        (candidate / "audio_tokenizer").is_dir()
                        or candidate.name.casefold() == "omnivoice"
                    ):
                        model = candidate
                        break
                if py is None and model is None:
                    continue
                missing = []
                if py is None:
                    missing.append("Python của bộ đọc (omnivoice)")
                if model is None:
                    missing.append("thư mục mô hình OmniVoice")
                bundle = DetectedBundle(
                    engine="omnivoice",
                    python=str(py) if py else "",
                    model=str(model) if model else "",
                    hf_cache="",
                    missing_parts=tuple(missing),
                )
            elif eng == "kokoro":
                py = _python_in(base, ("kokoro", "venv"))
                model = None
                for candidate in (models_dir / "Kokoro", base / "Kokoro", base):
                    if candidate.is_dir() and (
                        (candidate / "tokens.txt").is_file()
                        or candidate.name.casefold() == "kokoro"
                    ):
                        model = candidate
                        break
                if py is None and model is None:
                    continue
                missing = []
                if py is None:
                    missing.append("Python của bộ đọc (kokoro)")
                if model is None:
                    missing.append("thư mục mô hình Kokoro")
                bundle = DetectedBundle(
                    engine="kokoro",
                    python=str(py) if py else "",
                    model=str(model) if model else "",
                    hf_cache="",
                    missing_parts=tuple(missing),
                )
            elif eng == "supertonic":
                py = _python_in(base, ("supertonic", "venv"))
                model = None
                for candidate in (
                    models_dir / "Supertonic3",
                    base / "Supertonic3",
                    models_dir / "supertonic-3",
                    base / "supertonic-3",
                    base,
                ):
                    if not candidate.is_dir():
                        continue
                    has_onnx = (candidate / "onnx" / "tts.json").is_file() and (
                        candidate / "onnx" / "vocoder.onnx"
                    ).is_file()
                    has_styles = (candidate / "voice_styles").is_dir()
                    if (has_onnx and has_styles) or candidate.name.casefold() in (
                        "supertonic3",
                        "supertonic-3",
                        "supertonic",
                    ):
                        model = candidate
                        break
                if py is None and model is None:
                    continue
                missing = []
                if py is None:
                    missing.append("Python của bộ đọc (supertonic)")
                if model is None:
                    missing.append("thư mục mô hình Supertonic 3 (ONNX và voice_styles)")
                bundle = DetectedBundle(
                    engine="supertonic",
                    python=str(py) if py else "",
                    model=str(model) if model else "",
                    hf_cache="",
                    missing_parts=tuple(missing),
                )
            else:
                py = _python_in(base, ("espeak", "venv"))
                model = None
                for candidate in (
                    models_dir / "eSpeakNG",
                    base / "eSpeakNG",
                    models_dir / "eSpeak NG",
                    base / "eSpeak NG",
                    base,
                ):
                    if not candidate.is_dir():
                        continue
                    has_data = (candidate / "espeak-ng-data").is_dir() or (
                        candidate / "eSpeak NG" / "espeak-ng-data"
                    ).is_dir()
                    has_bin = any(
                        (sub / name).is_file()
                        for sub in (candidate, candidate / "bin", candidate / "eSpeak NG")
                        for name in ("espeak-ng.exe", "espeak-ng", "libespeak-ng.dll", "espeak-ng.dll")
                    )
                    if (has_data and has_bin) or candidate.name.casefold() in ("espeakng", "espeak ng"):
                        model = candidate
                        break
                if py is None and model is None:
                    continue
                if py is None and model is not None:
                    host_py = Path(sys.executable)
                    if host_py.is_file():
                        py = host_py
                missing = []
                if py is None:
                    missing.append("Python của bộ đọc (espeak)")
                if model is None:
                    missing.append("thư mục eSpeak NG (espeak-ng.exe và espeak-ng-data)")
                bundle = DetectedBundle(
                    engine="espeak",
                    python=str(py) if py else "",
                    model=str(model) if model else "",
                    hf_cache="",
                    missing_parts=tuple(missing),
                )
            if bundle.complete:
                return bundle
            if partial is None or len(bundle.missing_parts) < len(partial.missing_parts):
                partial = bundle
    return partial


def build_tts_config_from_profile(
    engine: str,
    profile: Mapping[str, str],
    *,
    omni_voice_dir: Path | None = None,
) -> TtsConfig:
    """Validate non-empty interpreter and model paths before building TtsConfig (never coerces blank to Path('.'))."""
    python_str = str(profile.get("python", "") or "").strip()
    model_str = str(profile.get("model", "") or "").strip()
    device = str(profile.get("device", "cpu") or "cpu").strip() or "cpu"
    hf_cache_str = str(profile.get("hf_cache", "") or "").strip()
    if not python_str:
        raise ValueError("Chưa cấu hình trình thông dịch Python cho bộ đọc cục bộ.")
    if not model_str:
        raise ValueError("Chưa cấu hình thư mục mô hình cho bộ đọc cục bộ.")
    if engine == "vieneu" and not hf_cache_str:
        raise ValueError("Chưa cấu hình thư mục bộ nhớ đệm (hf_cache) cho VieNeu.")
    return TtsConfig(
        engine=engine,
        python=Path(python_str),
        model=Path(model_str),
        device=device,
        hf_cache=Path(hf_cache_str) if engine != "omnivoice" and hf_cache_str else None,
        voice_dir=omni_voice_dir if engine == "omnivoice" else None,
    )


def _profile_valid(engine: str, profile: dict[str, str], omni_voice_dir: Path | None) -> bool:
    try:
        build_tts_config_from_profile(engine, profile, omni_voice_dir=omni_voice_dir)
    except ValueError:
        return False
    return True


def _saved_tts_profile(
    machine: _MachineLike,
    engine: str,
    *,
    include_top_level: bool,
) -> dict[str, str] | None:
    prefix = f"tts/profiles/{engine}/"
    has_top = include_top_level and (
        machine.contains("tts/python") or machine.contains("tts/model")
    )
    has_profile = machine.contains(f"{prefix}python") or machine.contains(f"{prefix}model")
    if not (has_top or has_profile):
        return None
    defaults = {"python": "", "model": "", "device": "cpu", "hf_cache": ""}
    profile: dict[str, str] = {}
    for name, default in defaults.items():
        if include_top_level and machine.contains(f"tts/{name}"):
            raw = machine.value(f"tts/{name}", default)
        elif machine.contains(f"{prefix}{name}"):
            raw = machine.value(f"{prefix}{name}", default)
        else:
            raw = default
        cleaned = str(raw if raw is not None else default).strip()
        profile[name] = cleaned or (default if name == "device" else "")
    return profile


def resolve_effective_tts(
    machine: _MachineLike,
    installed_tts: Callable[[str], dict[str, str]],
    *,
    omni_voice_dir: Path | None = None,
) -> tuple[str, dict[str, str], bool]:
    """Return (engine, profile, auto_detected) prioritizing saved user configuration."""
    has_explicit_engine = machine.contains("tts/engine")
    saved_engine = str(machine.value("tts/engine", "vieneu") or "vieneu")
    if saved_engine not in _TTS_ENGINES:
        saved_engine = "vieneu"

    direct_profile = _saved_tts_profile(machine, saved_engine, include_top_level=True)
    if direct_profile is not None:
        return saved_engine, direct_profile, False

    if not has_explicit_engine:
        for eng in _VIETNAMESE_ENGINE_ORDER:
            if eng == saved_engine:
                continue
            fallback_profile = _saved_tts_profile(machine, eng, include_top_level=False)
            if fallback_profile is not None:
                return eng, fallback_profile, False

    candidates = [saved_engine, *(e for e in _VIETNAMESE_ENGINE_ORDER if e != saved_engine)]
    first_profile: dict[str, str] | None = None
    for eng in candidates:
        detected = dict(installed_tts(eng))
        if first_profile is None:
            first_profile = detected
        if _profile_valid(eng, detected, omni_voice_dir):
            return eng, detected, True
    return saved_engine, first_profile or {"python": "", "model": "", "device": "cpu", "hf_cache": ""}, False


def evaluate_readiness(
    source: _SettingsLike,
    machine: _MachineLike,
    installed_tts: Callable[[str], dict[str, str]],
    *,
    omni_voice_dir: Path | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> ReadinessReport:
    """Compute 3-state readiness (missing / configured / verified) for AI, TTS, and FFmpeg."""
    base_url = source.setting("base_url").strip()
    model = source.setting("model").strip()
    mode = source.setting("mode", "prompt").strip() or "prompt"
    streaming_raw = source.setting("streaming")
    streaming = {"1": True, "0": False}.get(streaming_raw)
    reasoning = source.setting("reasoning_effort", "medium").strip() or "medium"

    try:
        cfg = ChatConfig(base_url, model, mode, streaming=streaming, reasoning_effort=reasoning)
    except ValueError:
        ai_status = ComponentStatus(
            key="ai",
            name="Kết nối AI",
            state="missing",
            detail="Chưa có địa chỉ máy chủ hoặc tên mô hình AI.",
            action_hint="Mở Cài đặt → Kết nối AI để nhập thông tin và bấm Thử kết nối.",
            settings_section="Kết nối AI",
        )
    else:
        sig = chat_signature(cfg.base_url, cfg.model, cfg.mode, cfg.streaming, cfg.reasoning_effort)
        verified_sig = str(machine.value("readiness/chat_verified", "") or "")
        if verified_sig and verified_sig == sig:
            ai_status = ComponentStatus(
                key="ai",
                name="Kết nối AI",
                state="verified",
                detail=f"Đã kiểm tra hoạt động ({cfg.model}).",
                action_hint="",
                settings_section="Kết nối AI",
            )
        else:
            ai_status = ComponentStatus(
                key="ai",
                name="Kết nối AI",
                state="configured",
                detail=f"Đã tìm thấy cấu hình ({cfg.model}); chưa kiểm tra kết nối.",
                action_hint="Mở Cài đặt → Kết nối AI → Thử kết nối để xác nhận.",
                settings_section="Kết nối AI",
            )

    engine, tts_profile, auto_detected = resolve_effective_tts(
        machine, installed_tts, omni_voice_dir=omni_voice_dir
    )
    tts_missing: list[str] = []
    python_str = tts_profile.get("python", "").strip()
    model_str = tts_profile.get("model", "").strip()
    hf_cache_str = tts_profile.get("hf_cache", "").strip()
    if not python_str or not Path(python_str).expanduser().is_file():
        tts_missing.append("Python của bộ đọc")
    if not model_str or not Path(model_str).expanduser().is_dir():
        tts_missing.append("thư mục mô hình")
    if engine == "vieneu" and (not hf_cache_str or not Path(hf_cache_str).expanduser().is_dir()):
        tts_missing.append("bộ nhớ đệm VieNeu")

    if tts_missing or not _profile_valid(engine, tts_profile, omni_voice_dir):
        detail = (
            "Chưa tìm thấy " + ", ".join(tts_missing) + "."
            if tts_missing
            else f"Cấu hình bộ giọng {engine} chưa hợp lệ."
        )
        tts_status = ComponentStatus(
            key="tts",
            name="Bộ giọng tiếng Việt",
            state="missing",
            detail=detail,
            action_hint="Mở Cài đặt → Giọng đọc offline để chọn thư mục bộ giọng đã chuẩn bị.",
            settings_section="Giọng đọc offline",
        )
    else:
        sig = tts_signature(engine, python_str, model_str, tts_profile.get("device", "cpu"), hf_cache_str)
        verified_sig = str(machine.value("readiness/tts_verified", "") or "")
        origin = "tự nhận diện trên máy" if auto_detected else "đã lưu"
        if verified_sig and verified_sig == sig:
            tts_status = ComponentStatus(
                key="tts",
                name="Bộ giọng tiếng Việt",
                state="verified",
                detail=f"Bộ giọng {engine} đã kiểm tra hoạt động.",
                action_hint="",
                settings_section="Giọng đọc offline",
            )
        else:
            tts_status = ComponentStatus(
                key="tts",
                name="Bộ giọng tiếng Việt",
                state="configured",
                detail=f"Đã tìm thấy cấu hình bộ giọng {engine} ({origin}); chưa thử đọc.",
                action_hint="Bấm Kiểm tra bộ đọc trong Cài đặt để thử đọc mẫu.",
                settings_section="Giọng đọc offline",
            )

    ffmpeg_path = which_fn("ffmpeg")
    if not ffmpeg_path:
        ffmpeg_status = ComponentStatus(
            key="ffmpeg",
            name="FFmpeg (MP3)",
            state="missing",
            detail="Chưa tìm thấy FFmpeg trong PATH để xuất tệp MP3.",
            action_hint="Cài FFmpeg có bộ mã hóa libmp3lame (ví dụ: winget install Gyan.FFmpeg) rồi kiểm tra lại.",
            settings_section="Giọng đọc offline",
        )
    else:
        sig = ffmpeg_signature(ffmpeg_path)
        verified_sig = str(machine.value("readiness/ffmpeg_verified", "") or "")
        failed_sig = str(machine.value("readiness/ffmpeg_failed", "") or "")
        if failed_sig and failed_sig == sig:
            ffmpeg_status = ComponentStatus(
                key="ffmpeg",
                name="FFmpeg (MP3)",
                state="missing",
                detail="Tìm thấy FFmpeg nhưng thiếu bộ mã hóa MP3 (libmp3lame).",
                action_hint="Cài bản FFmpeg đầy đủ có libmp3lame rồi bấm Kiểm tra FFmpeg.",
                settings_section="Giọng đọc offline",
            )
        elif verified_sig and verified_sig == sig:
            ffmpeg_status = ComponentStatus(
                key="ffmpeg",
                name="FFmpeg (MP3)",
                state="verified",
                detail="FFmpeg có bộ mã hóa MP3 (libmp3lame) đã kiểm tra hoạt động.",
                action_hint="",
                settings_section="Giọng đọc offline",
            )
        else:
            ffmpeg_status = ComponentStatus(
                key="ffmpeg",
                name="FFmpeg (MP3)",
                state="configured",
                detail="Đã tìm thấy FFmpeg trong PATH; chưa kiểm tra bộ mã hóa libmp3lame.",
                action_hint="Mở Cài đặt → Giọng đọc offline → Kiểm tra FFmpeg để xác nhận.",
                settings_section="Giọng đọc offline",
            )

    return ReadinessReport(
        ai=ai_status,
        tts=tts_status,
        ffmpeg=ffmpeg_status,
        effective_tts=tts_profile,
        tts_engine=engine,
        auto_detected_tts=auto_detected,
    )
