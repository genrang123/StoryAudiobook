"""Local offline TTS model and isolated worker runtime installer.

Provisions curated, pinned model snapshots (VieNeu v3 Turbo, Kokoro ONNX, OmniVoice)
and application-owned Python worker virtual environments under a caller-supplied
private writable root directory, then validates bundles offline via the existing
``TtsSession`` worker before publishing.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from typing import Any, IO
import urllib.error
import urllib.request
from uuid import uuid4

from ..errors import PausedError
from ..json_types import is_dict, is_list
from . import espeak_spec
from .local_tts import TtsConfig, TtsSession, base_voices, list_omnivoice_voices
from .supertonic_spec import (
    SUPERTONIC_REQUIRED_CORE_PATHS,
    SUPERTONIC_REQUIRED_JSON_PATHS,
    SUPERTONIC_STOCK_PRESETS,
    discover_supertonic_voices,
)
from .tts_manifests import (
    DownloadArtifact,
    ENGINE_SPECS,
    EngineDevicePlan,
    EngineSpec,
    HfRepoManifest,
    RuntimeRequirement,
    TTS_INSTALL_ENGINES,
    is_allowed_download_url,
)
from . import tts_worker

__all__ = [
    "TTS_INSTALL_ENGINES",
    "TtsInstallError",
    "TtsInstallCancelledError",
    "describe_tts_install",
    "install_tts_engine",
]

ProgressCallback = Callable[[str, int, int | None], None]
CancelCheck = Callable[[], bool]

_DOWNLOAD_CHUNK_BYTES = 256 * 1024
_DOWNLOAD_TIMEOUT_SECONDS = 60.0
_DOWNLOAD_MAX_ATTEMPTS = 4
_DOWNLOAD_RETRY_BASE_SECONDS = 1.0
_PROGRESS_INTERVAL_SECONDS = 0.15
_PROBE_TIMEOUT_SECONDS = 120.0
_WORKER_VALIDATE_TIMEOUT_SECONDS = 180.0
_MAX_ARCHIVE_MEMBERS = 2_000
_MAX_ARCHIVE_EXTRACTED_BYTES = 2 * 1024 * 1024 * 1024
_USER_AGENT = "StoryAudiobook-TTS-Installer/1.0"
_INCOMPLETE_MARKER = ".installer-incomplete"
_READY_MARKER = ".installer-ready.json"

_IN_PROCESS_LOCKS_GUARD = threading.Lock()
_IN_PROCESS_LOCKS: dict[tuple[str, str], threading.Lock] = {}

_OMNIVOICE_REQUIRED_FILES: tuple[str, ...] = (
    "config.json",
    "model.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "audio_tokenizer/config.json",
    "audio_tokenizer/model.safetensors",
    "audio_tokenizer/preprocessor_config.json",
)

_OMNIVOICE_JSON_CONFIG_FILES: tuple[str, ...] = (
    "config.json",
    "tokenizer_config.json",
    "audio_tokenizer/config.json",
    "audio_tokenizer/preprocessor_config.json",
)

_TORCH_CPU_ONLY_RE = re.compile(r"^\s*cuda\s*=\s*None\b", re.MULTILINE)

_VIENEU_ONNX_REQUIRED_FILES: tuple[str, ...] = (
    "config.json",
    "tokenizer.json",
    "vieneu_acoustic_cached.onnx",
    "vieneu_backbone_shared.data",
    "vieneu_decode_step.onnx",
    "vieneu_prefill.onnx",
    "vieneu_v3_heads.npz",
)

_VIENEU_CUDA_REQUIRED_FILES: tuple[str, ...] = (
    "speaker_encoder.onnx",
    "update/config.json",
    "update/model.safetensors",
    "update/tokenizer.json",
    "update/tokenizer_config.json",
)

_MOSS_ONNX_REQUIRED_FILES: tuple[str, ...] = (
    "moss_audio_tokenizer_decode_full.onnx",
    "moss_audio_tokenizer_decode_shared.data",
    "moss_audio_tokenizer_decode_step.onnx",
    "moss_audio_tokenizer_encode.data",
    "moss_audio_tokenizer_encode.onnx",
)

_MOSS_PYTORCH_REQUIRED_FILES: tuple[str, ...] = (
    "config.json",
    "configuration_moss_audio_tokenizer.py",
    "modeling_moss_audio_tokenizer.py",
    "model-00001-of-00001.safetensors",
)


class TtsInstallError(RuntimeError):
    """Actionable error raised when preparing or validating a local TTS engine fails."""


class TtsInstallCancelledError(TtsInstallError):
    """Raised when the user cancels an in-progress TTS installation."""


def _creation_flags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def _check_cancelled(cancelled: CancelCheck | None) -> None:
    if cancelled is not None and cancelled():
        raise TtsInstallCancelledError("Đã hủy quá trình cài đặt bộ đọc TTS.")


def _sleep_cancellable(seconds: float, cancelled: CancelCheck | None) -> None:
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        _check_cancelled(cancelled)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.1, remaining))


def _emit_progress(
    progress: ProgressCallback | None,
    phase: str,
    downloaded: int,
    total: int | None,
) -> None:
    if progress is None:
        return
    safe_downloaded = max(0, int(downloaded))
    if total is not None:
        safe_total = max(0, int(total))
        if safe_downloaded > safe_total:
            safe_downloaded = safe_total
        progress(phase, safe_downloaded, safe_total)
    else:
        progress(phase, safe_downloaded, None)


def _normalize_lang_parts(tag: str) -> list[str]:
    parts = tag.strip().replace("_", "-").lower().split("-")
    if parts and parts[0] == "cmn":
        return ["zh"]
    if len(parts) >= 2 and parts[0] == "zh" and parts[1] == "cmn":
        return ["zh"]
    return parts


def _language_matches(voice_lang: str, requested_lang: str) -> bool:
    v_parts = _normalize_lang_parts(voice_lang)
    r_parts = _normalize_lang_parts(requested_lang)
    if not v_parts[0] or not r_parts[0] or v_parts[0] != r_parts[0]:
        return False
    if len(v_parts) == 1 or len(r_parts) == 1:
        return True
    return v_parts[1:] == r_parts[1:]


def _venv_python_path(env_dir: Path) -> Path:
    if os.name == "nt":
        return env_dir / "Scripts" / "python.exe"
    return env_dir / "bin" / "python"


def _existing_venv_python(env_dir: Path) -> Path | None:
    for candidate in (
        env_dir / "Scripts" / "python.exe",
        env_dir / "bin" / "python",
        env_dir / "bin" / "python3",
    ):
        if candidate.is_file():
            return candidate
    return None


def _query_python_version_and_exe(
    command: list[str],
    *,
    cancelled: CancelCheck | None = None,
) -> tuple[tuple[int, int], Path] | None:
    """Ask an already-installed local Python command for its (major, minor) and base executable."""
    probe = (
        "import json, sys\n"
        "base = getattr(sys, '_base_executable', None) or sys.executable\n"
        "print(json.dumps({'major': sys.version_info.major, 'minor': sys.version_info.minor, 'exe': base}))\n"
    )
    try:
        rc, stdout, _ = _run_cancellable_command(
            [*command, "-P", "-s", "-c", probe],
            env=_clean_subprocess_env(),
            timeout=10.0,
            cancelled=cancelled,
        )
    except TtsInstallCancelledError:
        raise
    except (OSError, TtsInstallError):
        return None
    if rc != 0:
        return None
    last_line = next((line.strip() for line in reversed(stdout.splitlines()) if line.strip()), "")
    try:
        parsed: Any = json.loads(last_line)
    except ValueError:
        return None
    if not is_dict(parsed):
        return None
    major, minor, exe = parsed.get("major"), parsed.get("minor"), parsed.get("exe")
    if (
        type(major) is not int
        or type(minor) is not int
        or not isinstance(exe, str)
        or not exe.strip()
    ):
        return None
    exe_path = Path(exe).expanduser()
    if not exe_path.is_file():
        return None
    return (major, minor), exe_path.resolve()


def _find_compatible_installed_python(
    supported_versions: tuple[tuple[int, int], ...],
    *,
    cancelled: CancelCheck | None = None,
) -> Path | None:
    """Locate an already-installed local Python matching *supported_versions* (never downloads anything)."""
    seen_cmds: set[tuple[str, ...]] = set()
    py_launcher = shutil.which("py") if sys.platform == "win32" else None

    for target_ver in supported_versions:
        _check_cancelled(cancelled)
        major, minor = target_ver
        candidates: list[list[str]] = []
        if py_launcher:
            candidates.append([py_launcher, f"-{major}.{minor}"])
        which_py = shutil.which(f"python{major}.{minor}")
        if which_py:
            candidates.append([which_py])
        if sys.platform == "win32":
            tag = f"Python{major}{minor}"
            for base_env in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
                root_val = os.environ.get(base_env, "").strip()
                if not root_val:
                    continue
                if base_env == "LOCALAPPDATA":
                    exe = Path(root_val) / "Programs" / "Python" / tag / "python.exe"
                else:
                    exe = Path(root_val) / tag / "python.exe"
                if exe.is_file():
                    candidates.append([str(exe)])
            drive_exe = Path(f"C:\\{tag}\\python.exe")
            if drive_exe.is_file():
                candidates.append([str(drive_exe)])

        for cmd in candidates:
            key = tuple(c.lower() if sys.platform == "win32" else c for c in cmd)
            if key in seen_cmds:
                continue
            seen_cmds.add(key)
            found = _query_python_version_and_exe(cmd, cancelled=cancelled)
            if found is not None and found[0] == target_ver:
                return found[1]
    return None


def _resolve_base_python(
    supported_versions: tuple[tuple[int, int], ...] = (),
    *,
    label: str = "",
    cancelled: CancelCheck | None = None,
) -> Path:
    """Resolve the base Python interpreter for creating isolated virtual environments.

    When *supported_versions* is non-empty and the current host interpreter is outside
    that set (for example, running the web UI on Python 3.14 while pinned PyTorch 2.8.0
    wheels exist for 3.11–3.13), prefers an already-installed local compatible Python
    discovered via the ``py`` launcher or local paths without downloading anything.
    """
    host_ver = (sys.version_info.major, sys.version_info.minor)
    if supported_versions and host_ver not in supported_versions:
        compatible = _find_compatible_installed_python(supported_versions, cancelled=cancelled)
        if compatible is not None:
            return compatible
        versions_text = ", ".join(f"{maj}.{mn}" for maj, mn in supported_versions)
        target_name = label or "bộ đọc này"
        raise TtsInstallError(
            f"Gói thư viện PyTorch cố định cho {target_name} hiện chỉ có bánh xe cài đặt cho "
            f"Python {versions_text}, trong khi ứng dụng web đang chạy trên Python {host_ver[0]}.{host_ver[1]} "
            f"và chưa tìm thấy bản Python {versions_text} có sẵn trên máy. "
            f"Hãy cài thêm Python 3.12 (không cần đổi Python của ứng dụng web) hoặc chọn sẵn "
            f"đường dẫn trình thông dịch Python tương thích trong Cài đặt rồi thử lại."
        )

    candidates: list[Path] = []
    base_exec = getattr(sys, "_base_executable", None)
    if isinstance(base_exec, str) and base_exec.strip():
        candidates.append(Path(base_exec))
    base_prefix = Path(sys.base_prefix)
    if os.name == "nt":
        candidates.append(base_prefix / "python.exe")
    else:
        candidates.append(base_prefix / "bin" / f"python{sys.version_info.major}.{sys.version_info.minor}")
        candidates.append(base_prefix / "bin" / "python3")
        candidates.append(base_prefix / "bin" / "python")
    candidates.append(Path(sys.executable))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise TtsInstallError(
        "Không tìm thấy trình thông dịch Python nền trên máy để tạo môi trường bộ đọc riêng."
    )


def _site_packages_dirs(python_path: Path) -> list[Path]:
    """Return existing site-packages directories adjacent to a Python executable."""
    resolved = python_path.expanduser()
    candidates: list[Path] = []
    for base in (resolved.parent.parent, resolved.parent):
        win_sp = base / "Lib" / "site-packages"
        if win_sp.is_dir() and win_sp not in candidates:
            candidates.append(win_sp)
        posix_lib = base / "lib"
        if posix_lib.is_dir():
            for py_dir in sorted(posix_lib.glob("python*")):
                sp = py_dir / "site-packages"
                if sp.is_dir() and sp not in candidates:
                    candidates.append(sp)
    return candidates


def _package_present_in_site_packages(site_dirs: list[Path], package_name: str) -> bool:
    norm = package_name.strip().lower().replace("-", "_")
    alt = norm.replace("_", "-")
    for sp in site_dirs:
        if (sp / norm).is_dir() or (sp / f"{norm}.py").is_file():
            return True
        if (sp / alt).is_dir() or (sp / f"{alt}.py").is_file():
            return True
        try:
            for entry in sp.iterdir():
                name_low = entry.name.lower()
                if name_low.endswith(".dist-info"):
                    dist_base = name_low[: -len(".dist-info")].split("-", 1)[0].replace("-", "_")
                    if dist_base == norm:
                        return True
                elif name_low.startswith(f"{norm}.") and (
                    name_low.endswith(".pyd") or name_low.endswith(".so")
                ):
                    return True
                elif name_low.startswith(f"_{norm}.") and (
                    name_low.endswith(".pyd") or name_low.endswith(".so")
                ):
                    return True
        except OSError:
            continue
    return False


def _python_has_packages_fs(python_path: Path, required_packages: tuple[str, ...]) -> tuple[bool, list[str]]:
    """Cheap zero-subprocess filesystem check for required packages in a Python environment."""
    if not python_path.is_file():
        return False, ["Python của bộ đọc"]
    site_dirs = _site_packages_dirs(python_path)
    if not site_dirs:
        return False, ["môi trường thư viện Python (site-packages)"]
    missing = [pkg for pkg in required_packages if not _package_present_in_site_packages(site_dirs, pkg)]
    return (not missing), missing


def _venv_root_dir(python_path: Path) -> Path:
    expanded = python_path.expanduser()
    parent = expanded.parent
    if parent.name.lower() in ("scripts", "bin"):
        return parent.parent
    return parent


def _read_runtime_marker(python_path: Path) -> tuple[str, dict[str, Any] | None]:
    """Read managed venv marker state without spawning Python.

    Returns ``(state, data)`` where *state* is one of
    ``'incomplete'``, ``'corrupt'``, ``'ready'``, or ``'none'``.
    """
    env_dir = _venv_root_dir(python_path)
    if (env_dir / _INCOMPLETE_MARKER).is_file():
        return "incomplete", None
    ready_file = env_dir / _READY_MARKER
    if not ready_file.is_file():
        return "none", None
    try:
        raw_text = ready_file.read_text(encoding="utf-8")
        parsed: Any = json.loads(raw_text)
    except (OSError, UnicodeError, ValueError):
        return "corrupt", None
    if not is_dict(parsed):
        return "corrupt", None
    eng = parsed.get("engine")
    dev = parsed.get("device")
    if not isinstance(eng, str) or not eng.strip() or dev not in ("cpu", "cuda"):
        return "corrupt", None
    return "ready", parsed


def _site_has_sherpa_cuda(site_dirs: list[Path]) -> bool:
    """Return True iff sherpa_onnx bundles CUDA provider libs or relies on an installed onnxruntime package."""
    checked_bundled = False
    for sp in site_dirs:
        lib_dir = sp / "sherpa_onnx" / "lib"
        if not lib_dir.is_dir():
            continue
        try:
            entries = list(lib_dir.iterdir())
        except OSError:
            continue
        if any("providers_cuda" in entry.name.lower() and entry.is_file() for entry in entries):
            return True
        if any("onnxruntime" in entry.name.lower() and entry.is_file() for entry in entries):
            checked_bundled = True
    if checked_bundled:
        return False
    return _package_present_in_site_packages(site_dirs, "onnxruntime")


def _site_has_cpu_only_torch(site_dirs: list[Path]) -> bool:
    """Return True if an installed torch/version.py explicitly marks a CPU-only build (cuda = None)."""
    for sp in site_dirs:
        version_py = sp / "torch" / "version.py"
        if not version_py.is_file():
            continue
        try:
            text = version_py.read_text(encoding="utf-8", errors="replace")[:8192]
        except OSError:
            continue
        if _TORCH_CPU_ONLY_RE.search(text):
            return True
    return False


def _inspect_runtime_fs(
    python_str: str,
    spec: EngineSpec,
    device: str,
    plan: EngineDevicePlan,
    *,
    native_kokoro: bool,
) -> tuple[bool, str, list[str]]:
    """Cheap zero-subprocess runtime check for presence, marker integrity, and backend compatibility.

    Returns ``(runtime_ok, runtime_marker, missing_descriptions)``.
    """
    if not python_str:
        return False, "missing", [f"môi trường Python của bộ đọc ({spec.label})"]

    py_path = Path(python_str).expanduser()
    if not py_path.is_file():
        return False, "missing", [f"môi trường Python của bộ đọc ({spec.label})"]

    marker_state, marker_data = _read_runtime_marker(py_path)
    if marker_state == "incomplete":
        return False, "incomplete", [f"môi trường Python của {spec.label} chưa cài hoàn tất"]
    if marker_state == "corrupt":
        return False, "corrupt", [f"dấu hiệu môi trường Python của {spec.label} bị hỏng"]
    if marker_state == "ready" and marker_data is not None:
        marker_device = str(marker_data.get("device", "")).strip().lower()
        if device == "cuda" and marker_device == "cpu":
            return (
                False,
                "wrong_backend",
                [f"môi trường Python hiện tại của {spec.label} chỉ cài cho CPU, không hỗ trợ CUDA"],
            )

    packages = ("kokoro", "torch") if native_kokoro else plan.runtime.required_packages_fs
    if packages:
        py_ok, missing_pkgs = _python_has_packages_fs(py_path, packages)
        if not py_ok:
            return (
                False,
                "corrupt" if marker_state == "ready" else "missing",
                [f"thư viện Python cho {spec.label} ({', '.join(missing_pkgs[:3])})"],
            )

    site_dirs = _site_packages_dirs(py_path)
    require_cuda_torch = plan.runtime.require_cuda_torch or (native_kokoro and device == "cuda")
    if require_cuda_torch and _site_has_cpu_only_torch(site_dirs):
        return (
            False,
            "wrong_backend",
            [f"PyTorch hiện tại cho {spec.label} là bản CPU, không hỗ trợ CUDA"],
        )
    if not native_kokoro and plan.runtime.require_cuda_ort and not _site_has_sherpa_cuda(site_dirs):
        return (
            False,
            "wrong_backend",
            [f"môi trường sherpa-onnx hiện tại cho {spec.label} chỉ hỗ trợ CPU, thiếu nhà cung cấp CUDA"],
        )

    return True, ("ready" if marker_state == "ready" else "unmanaged"), []


def _json_dict_file_valid(path: Path, *, max_bytes: int = 1_048_576) -> bool:
    """Return True iff *path* is a small, readable UTF-8 JSON object file (never touches model weights)."""
    try:
        fs = _fs_path(path)
        if not fs.is_file():
            return False
        size = fs.stat().st_size
        if size <= 0 or size > max_bytes:
            return False
        parsed: Any = json.loads(fs.read_text(encoding="utf-8"))
        return is_dict(parsed)
    except (OSError, UnicodeError, ValueError):
        return False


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


def _mkdir_p(path: Path) -> None:
    _fs_path(path).mkdir(parents=True, exist_ok=True)


def _unlink_missing_ok(path: Path) -> None:
    _fs_path(path).unlink(missing_ok=True)


def _rmtree_ignore(path: Path) -> None:
    if os.name == "nt":
        resolved = os.path.abspath(str(path))
        if not resolved.startswith("\\\\?\\"):
            ext = "\\\\?\\UNC\\" + resolved[2:] if resolved.startswith("\\\\") else "\\\\?\\" + resolved
        else:
            ext = resolved
        target = Path(ext)
    else:
        target = path
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)


def _file_nonempty(path: Path) -> bool:
    try:
        fs = _fs_path(path)
        return fs.is_file() and fs.stat().st_size > 0
    except OSError:
        return False


def _sha256_file(path: Path, *, cancelled: CancelCheck | None = None) -> str:
    hasher = hashlib.sha256()
    with _fs_path(path).open("rb") as handle:
        while True:
            _check_cancelled(cancelled)
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def _artifact_matches_disk(path: Path, artifact: DownloadArtifact, *, cancelled: CancelCheck | None = None) -> bool:
    try:
        fs = _fs_path(path)
        if not fs.is_file() or fs.stat().st_size != artifact.size_bytes:
            return False
    except OSError:
        return False
    try:
        return _sha256_file(path, cancelled=cancelled) == artifact.sha256
    except OSError:
        return False


def _hf_repo_snapshot_dir(hf_cache: Path, repo_id: str) -> Path | None:
    org, name = repo_id.split("/", 1)
    repo_dir = hf_cache / f"models--{org}--{name}"
    ref_file = repo_dir / "refs" / "main"
    try:
        revision = ref_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        revision = ""
    if len(revision) == 40 and all(ch in "0123456789abcdef" for ch in revision):
        snap = repo_dir / "snapshots" / revision
        if snap.is_dir():
            return snap
    snaps = repo_dir / "snapshots"
    if snaps.is_dir():
        for child in sorted(snaps.iterdir()):
            if child.is_dir():
                return child
    return None


def _inspect_vieneu_model_fs(
    model_str: str,
    hf_cache_str: str,
    device: str,
    plan: EngineDevicePlan,
) -> tuple[bool, bool, list[str], int]:
    """Return (complete, partial_present, missing_descriptions, missing_bytes_estimate)."""
    model_dir = Path(model_str).expanduser() if model_str else None
    hf_cache = Path(hf_cache_str).expanduser() if hf_cache_str else None
    missing: list[str] = []
    has_any = False

    model_repo = plan.hf_repos[0]
    moss_repo = plan.hf_repos[1]

    model_ok = False
    missing_model_bytes = 0
    if model_dir is None or not model_dir.is_dir():
        missing.append("thư mục mô hình VieNeu v3 Turbo")
        missing_model_bytes += model_repo.total_bytes
    else:
        has_any = True
        if device == "cpu":
            onnx_subdir: Path | None = None
            if (model_dir / "onnx_update").is_dir():
                onnx_subdir = model_dir / "onnx_update"
            elif (model_dir / "onnx_int8").is_dir():
                onnx_subdir = model_dir / "onnx_int8"
            if onnx_subdir is None:
                missing.append("tệp ONNX CPU của VieNeu (onnx_update)")
                missing_model_bytes += model_repo.total_bytes
            else:
                missing_files = [
                    rel for rel in _VIENEU_ONNX_REQUIRED_FILES if not _file_nonempty(onnx_subdir / rel)
                ]
                if missing_files:
                    missing.append(f"tệp ONNX VieNeu bị thiếu ({', '.join(missing_files[:3])})")
                    if onnx_subdir.name == "onnx_update":
                        for item in model_repo.files:
                            if not _file_nonempty(model_dir / item.rel_path):
                                missing_model_bytes += item.size_bytes
                    else:
                        missing_model_bytes += model_repo.total_bytes
                else:
                    corrupt_configs: list[str] = []
                    if not _json_dict_file_valid(onnx_subdir / "config.json"):
                        corrupt_configs.append(f"{onnx_subdir.name}/config.json")
                    if (model_dir / "config.json").exists() and not _json_dict_file_valid(model_dir / "config.json"):
                        corrupt_configs.append("config.json")
                    if corrupt_configs:
                        missing.append(f"tệp cấu hình VieNeu bị hỏng ({', '.join(corrupt_configs[:3])})")
                        for item in model_repo.files:
                            if item.rel_path in corrupt_configs or not _file_nonempty(model_dir / item.rel_path):
                                missing_model_bytes += item.size_bytes
                    else:
                        model_ok = True
        else:
            missing_files = [
                rel for rel in _VIENEU_CUDA_REQUIRED_FILES if not _file_nonempty(model_dir / rel)
            ]
            if missing_files:
                missing.append(f"tệp PyTorch CUDA VieNeu bị thiếu ({', '.join(missing_files[:3])})")
                for item in model_repo.files:
                    if not _file_nonempty(model_dir / item.rel_path):
                        missing_model_bytes += item.size_bytes
            else:
                corrupt_configs = [
                    rel
                    for rel in ("update/config.json", "update/tokenizer_config.json")
                    if not _json_dict_file_valid(model_dir / rel)
                ]
                if (model_dir / "config.json").exists() and not _json_dict_file_valid(model_dir / "config.json"):
                    corrupt_configs.insert(0, "config.json")
                if corrupt_configs:
                    missing.append(f"tệp cấu hình PyTorch CUDA VieNeu bị hỏng ({', '.join(corrupt_configs[:3])})")
                    for item in model_repo.files:
                        if item.rel_path in corrupt_configs or not _file_nonempty(model_dir / item.rel_path):
                            missing_model_bytes += item.size_bytes
                else:
                    model_ok = True

    cache_ok = False
    if hf_cache is None or not hf_cache.is_dir():
        missing.append("bộ nhớ đệm Hugging Face (MOSS Audio Tokenizer)")
        missing_model_bytes += moss_repo.total_bytes
    else:
        has_any = True
        moss_snap = _hf_repo_snapshot_dir(hf_cache, moss_repo.repo_id)
        required_moss = _MOSS_ONNX_REQUIRED_FILES if device == "cpu" else _MOSS_PYTORCH_REQUIRED_FILES
        if moss_snap is None:
            missing.append(f"bộ mã hóa âm thanh {moss_repo.repo_id} trong HF cache")
            missing_model_bytes += moss_repo.total_bytes
        else:
            missing_moss = [rel for rel in required_moss if not _file_nonempty(moss_snap / rel)]
            if missing_moss:
                missing.append(f"tệp {moss_repo.repo_id} chưa đầy đủ")
                for item in moss_repo.files:
                    if not _file_nonempty(moss_snap / item.rel_path):
                        missing_model_bytes += item.size_bytes
            else:
                corrupt_moss = False
                if device == "cuda":
                    corrupt_moss = not _json_dict_file_valid(moss_snap / "config.json")
                elif (moss_snap / "codec_browser_onnx_meta.json").exists():
                    corrupt_moss = not _json_dict_file_valid(moss_snap / "codec_browser_onnx_meta.json")
                if corrupt_moss:
                    missing.append(f"tệp cấu hình {moss_repo.repo_id} bị hỏng")
                    for item in moss_repo.files:
                        if item.rel_path in ("config.json", "codec_browser_onnx_meta.json") or not _file_nonempty(
                            moss_snap / item.rel_path
                        ):
                            missing_model_bytes += item.size_bytes
                else:
                    cache_ok = True

    complete = model_ok and cache_ok
    if complete:
        missing_model_bytes = 0
    return complete, has_any, missing, missing_model_bytes


def _uses_native_kokoro(model_path: str) -> bool:
    if not model_path:
        return False
    model = Path(model_path).expanduser()
    if not (model / "config.json").is_file() or not (model / "voices").is_dir():
        return False
    # The worker prefers the ONNX backend when a directory includes both formats.
    has_onnx = (model / "model.onnx").is_file() or (model / "model.int8.onnx").is_file()
    if has_onnx and (model / "voices.bin").is_file() and (model / "tokens.txt").is_file():
        return False
    return any(model.glob("*.pth"))


def _inspect_kokoro_model_fs(
    model_str: str,
    plan: EngineDevicePlan,
) -> tuple[bool, bool, list[str], int, tuple[str, ...]]:
    """Return (complete, partial_present, missing_descriptions, missing_bytes, detected_languages)."""
    model_dir = Path(model_str).expanduser() if model_str else None
    if model_dir is None or not model_dir.is_dir():
        return False, False, ["thư mục mô hình Kokoro ONNX"], plan.estimated_bytes, ()

    onnx_file = model_dir / "model.onnx"
    if not onnx_file.is_file():
        onnx_file = model_dir / "model.int8.onnx"
    voices_bin = model_dir / "voices.bin"
    tokens_txt = model_dir / "tokens.txt"

    # Check sherpa-onnx layout first
    if _file_nonempty(onnx_file) and _file_nonempty(voices_bin) and _file_nonempty(tokens_txt):
        lexicons = [str(p) for p in sorted(model_dir.glob("lexicon*.txt")) if _file_nonempty(p)]
        has_espeak = (model_dir / "espeak-ng-data").is_dir()
        if not lexicons and not has_espeak:
            return (
                False,
                True,
                ["dữ liệu phát âm Kokoro (lexicon*.txt hoặc espeak-ng-data)"],
                plan.estimated_bytes,
                (),
            )
        try:
            voices, _ = tts_worker._discover_kokoro_onnx_voices(model_dir, onnx_file)  # pyright: ignore[reportPrivateUsage]
        except (OSError, ValueError):
            return (
                False,
                True,
                ["metadata danh mục giọng (speaker_names hoặc voices.json) trong gói Kokoro"],
                plan.estimated_bytes,
                (),
            )
        lex_langs = tts_worker._lexicon_languages(lexicons)  # pyright: ignore[reportPrivateUsage]
        if lex_langs:
            kept = [v for v in voices if any(_language_matches(v["language"], lang) for lang in lex_langs)]
            if not kept:
                return (
                    False,
                    True,
                    ["tệp lexicon không khớp ngôn ngữ giọng trong gói Kokoro"],
                    plan.estimated_bytes,
                    (),
                )
            langs = tuple(sorted({v["language"] for v in kept}))
        else:
            langs = tuple(sorted({v["language"] for v in voices}))
        return True, True, [], 0, langs

    # Check native PyTorch Kokoro layout (compatible with tts_worker._load_kokoro_native)
    config_json = model_dir / "config.json"
    voices_dir = model_dir / "voices"
    pth_files = [p for p in sorted(model_dir.glob("*.pth")) if _file_nonempty(p)]
    if _json_dict_file_valid(config_json) and voices_dir.is_dir() and pth_files:
        pt_files = [p for p in sorted(voices_dir.glob("*.pt")) if _file_nonempty(p)]
        if pt_files:
            detected: set[str] = set()
            for pt in pt_files:
                try:
                    entry = tts_worker._kokoro_voice_entry(pt.stem)  # pyright: ignore[reportPrivateUsage]
                    detected.add(entry["language"])
                except ValueError:
                    continue
            if detected:
                return True, True, [], 0, tuple(sorted(detected))

    has_any = any(model_dir.iterdir())
    return (
        False,
        has_any,
        ["gói mô hình Kokoro ONNX đầy đủ (model.onnx, voices.bin, tokens.txt, lexicon*.txt)"],
        plan.estimated_bytes,
        (),
    )


def _inspect_omnivoice_model_fs(
    model_str: str,
    plan: EngineDevicePlan,
) -> tuple[bool, bool, list[str], int]:
    """Return (complete, partial_present, missing_descriptions, missing_bytes)."""
    model_dir = Path(model_str).expanduser() if model_str else None
    if model_dir is None or not model_dir.is_dir():
        return False, False, ["thư mục mô hình OmniVoice (gồm audio_tokenizer/)"], plan.estimated_bytes

    missing_files = [rel for rel in _OMNIVOICE_REQUIRED_FILES if not _file_nonempty(model_dir / rel)]
    corrupt_configs = [
        rel
        for rel in _OMNIVOICE_JSON_CONFIG_FILES
        if rel not in missing_files and not _json_dict_file_valid(model_dir / rel)
    ]
    if not missing_files and not corrupt_configs:
        return True, True, [], 0

    bad_set = set(missing_files) | set(corrupt_configs)
    missing_bytes = 0
    for artifact in plan.direct_files:
        if artifact.rel_path in bad_set or not _file_nonempty(model_dir / artifact.rel_path):
            missing_bytes += artifact.size_bytes
    if missing_bytes == 0:
        missing_bytes = plan.estimated_bytes
    has_any = any(model_dir.iterdir())
    issues: list[str] = []
    if missing_files:
        issues.append(f"tệp mô hình OmniVoice bị thiếu ({', '.join(missing_files[:3])})")
    if corrupt_configs:
        issues.append(f"tệp cấu hình OmniVoice bị hỏng ({', '.join(corrupt_configs[:3])})")
    return False, has_any, issues, missing_bytes


def _find_espeak_spec_for_language(
    target_language: str,
    allowed_languages: tuple[str, ...],
) -> espeak_spec.EspeakLanguageSpec | None:
    if not any(_language_matches(lang, target_language) for lang in allowed_languages):
        return None
    for item in espeak_spec.ESPEAK_LANGUAGE_SPECS:
        if _language_matches(item.language, target_language):
            return item
    return None


def _inspect_espeak_model_fs(
    model_str: str,
    plan: EngineDevicePlan,
) -> tuple[bool, bool, list[str], int, tuple[str, ...]]:
    """Return (complete, partial_present, missing_descriptions, missing_bytes, detected_languages)."""
    model_dir = Path(model_str).expanduser() if model_str else None
    if model_dir is None or not model_dir.is_dir():
        return (
            False,
            False,
            ["thư mục eSpeak NG (espeak-ng.exe và espeak-ng-data)"],
            plan.estimated_bytes,
            (),
        )

    has_any = any(model_dir.iterdir())
    missing: list[str] = []
    if tts_worker.find_espeak_cli(model_dir) is None and tts_worker.find_espeak_library(model_dir) is None:
        missing.append("tệp thực thi espeak-ng.exe (hoặc thư viện libespeak-ng)")
    if tts_worker.find_espeak_data_dir(model_dir) is None:
        missing.append("dữ liệu phát âm espeak-ng-data (phondata, phontab, phonindex, intonations)")
    if missing:
        return False, has_any, missing, plan.estimated_bytes, ()

    try:
        voices = tts_worker.discover_espeak_voices(model_dir)
    except (OSError, ValueError):
        return (
            False,
            True,
            ["dữ liệu ngôn ngữ được hỗ trợ (tệp lang và *_dict) trong espeak-ng-data"],
            plan.estimated_bytes,
            (),
        )
    langs = tuple(dict.fromkeys(v["language"] for v in voices))
    return True, True, [], 0, langs


def _inspect_supertonic_model_fs(
    model_str: str,
    plan: EngineDevicePlan,
) -> tuple[bool, bool, list[str], int, tuple[str, ...]]:
    """Return (complete, partial_present, missing_descriptions, missing_bytes, detected_languages)."""
    model_dir = Path(model_str).expanduser() if model_str else None
    if model_dir is None or not model_dir.is_dir():
        return (
            False,
            False,
            ["thư mục mô hình Supertonic 3 (ONNX và voice_styles gốc)"],
            plan.estimated_bytes,
            (),
        )

    required_rels = (
        *SUPERTONIC_REQUIRED_CORE_PATHS,
        *(preset.rel_path for preset in SUPERTONIC_STOCK_PRESETS),
    )
    missing_files = [
        rel for rel in required_rels if not _file_nonempty(model_dir / Path(*rel.split("/")))
    ]
    corrupt_configs = [
        rel
        for rel in SUPERTONIC_REQUIRED_JSON_PATHS
        if rel not in missing_files and not _json_dict_file_valid(model_dir / Path(*rel.split("/")))
    ]
    if not missing_files and not corrupt_configs:
        try:
            voices = discover_supertonic_voices(model_dir)
        except (OSError, ValueError):
            voices = []
        if voices:
            langs = tuple(sorted({v["language"] for v in voices}))
            return True, True, [], 0, langs
        return (
            False,
            True,
            ["danh mục giọng gốc Supertonic 3 (voice_styles/F1..F5, M1..M5)"],
            plan.estimated_bytes,
            (),
        )

    bad_set = set(missing_files) | set(corrupt_configs)
    missing_bytes = 0
    for artifact in plan.direct_files:
        if artifact.rel_path in bad_set or not _file_nonempty(model_dir / Path(*artifact.rel_path.split("/"))):
            missing_bytes += artifact.size_bytes
    if missing_bytes == 0:
        missing_bytes = plan.estimated_bytes
    has_any = any(model_dir.iterdir())
    issues: list[str] = []
    if missing_files:
        issues.append(f"tệp mô hình Supertonic 3 bị thiếu ({', '.join(missing_files[:3])})")
    if corrupt_configs:
        issues.append(f"tệp cấu hình Supertonic 3 bị hỏng ({', '.join(corrupt_configs[:3])})")
    return False, has_any, issues, missing_bytes, ()


def describe_tts_install(
    engine: str,
    *,
    profile: Mapping[str, str] | None = None,
    device: str | None = None,
    voice_dir: Path | None = None,
    target_language: str | None = None,
    probe_runtime: bool = False,
) -> dict[str, Any]:
    """Cheap, zero-network status description of whether a TTS engine needs installation.

    Distinguishes missing/incomplete/corrupt model or wrong-backend runtime from an empty
    OmniVoice preset catalog or an unsupported target reading language. When *probe_runtime*
    is False (default for listing), never spawns Python or loads weights; distinguishes
    installer marker state from an explicit probe.
    """
    clean_engine = (engine or "").strip().lower()
    spec = ENGINE_SPECS.get(clean_engine)
    if spec is None:
        return {
            "available": False,
            "needed": False,
            "reason": f"Bộ đọc '{engine}' không nằm trong danh sách hỗ trợ cài đặt tự động.",
            "estimated_bytes": None,
            "status": "unsupported_engine",
            "missing_parts": [],
            "runtime_marker": "missing",
            "runtime_probed": False,
            "verified": False,
            "verification": "unverified",
        }

    prof = dict(profile) if profile is not None else {}
    raw_device = device if device is not None else prof.get("device", "cpu")
    clean_device = (str(raw_device or "cpu").strip().lower()) or "cpu"
    if clean_device not in ("cpu", "cuda"):
        return {
            "available": False,
            "needed": False,
            "reason": f"Thiết bị xử lý '{clean_device}' không hợp lệ; chỉ hỗ trợ 'cpu' hoặc 'cuda'.",
            "estimated_bytes": None,
            "status": "unsupported_device",
            "missing_parts": [],
            "runtime_marker": "missing",
            "runtime_probed": False,
            "verified": False,
            "verification": "unverified",
        }

    plan = spec.plans[clean_device]
    if clean_engine in ("espeak", "supertonic") and not plan.supported:
        return {
            "available": False,
            "needed": True,
            "reason": plan.unsupported_reason,
            "estimated_bytes": None,
            "status": "unsupported_device",
            "missing_parts": [],
            "runtime_marker": "wrong_backend",
            "runtime_probed": False,
            "verified": False,
            "verification": "unverified",
        }
    python_str = str(prof.get("python", "") or "").strip()
    model_str = str(prof.get("model", "") or "").strip()
    hf_cache_str = str(prof.get("hf_cache", "") or "").strip()
    native_kokoro = clean_engine == "kokoro" and _uses_native_kokoro(model_str)

    runtime_ok, runtime_marker, runtime_missing = _inspect_runtime_fs(
        python_str,
        spec,
        clean_device,
        plan,
        native_kokoro=native_kokoro,
    )
    runtime_probed = False
    if probe_runtime and runtime_ok and python_str:
        probe_req = (
            RuntimeRequirement(
                env_name=plan.runtime.env_name,
                required_imports=("kokoro", "torch"),
                required_packages_fs=("kokoro", "torch"),
                pip_steps=(),
                require_cuda_torch=(clean_device == "cuda"),
            )
            if native_kokoro
            else plan.runtime
        )
        ok, detail = _probe_python_runtime(
            Path(python_str).expanduser(),
            clean_engine,
            clean_device,
            probe_req,
            cancelled=None,
        )
        if ok:
            runtime_probed = True
        else:
            runtime_ok = False
            if detail == "CUDA_HARDWARE_UNAVAILABLE" or detail.startswith("CUDA_UNAVAILABLE:"):
                runtime_marker = "wrong_backend"
                runtime_missing.append(
                    f"môi trường Python hiện tại không hỗ trợ CUDA cho {spec.label} ({detail})"
                )
            else:
                runtime_marker = "corrupt"
                runtime_missing.append(f"kiểm tra thư viện Python cho {spec.label} thất bại ({detail})")

    detected_languages: tuple[str, ...] = spec.languages
    if clean_engine == "vieneu":
        model_ok, model_partial, model_missing, missing_model_bytes = _inspect_vieneu_model_fs(
            model_str, hf_cache_str, clean_device, plan
        )
    elif clean_engine == "kokoro":
        (
            model_ok,
            model_partial,
            model_missing,
            missing_model_bytes,
            kokoro_langs,
        ) = _inspect_kokoro_model_fs(model_str, plan)
        if kokoro_langs:
            detected_languages = kokoro_langs
    elif clean_engine == "espeak":
        (
            model_ok,
            model_partial,
            model_missing,
            missing_model_bytes,
            espeak_langs,
        ) = _inspect_espeak_model_fs(model_str, plan)
        if espeak_langs:
            detected_languages = espeak_langs
    elif clean_engine == "supertonic":
        (
            model_ok,
            model_partial,
            model_missing,
            missing_model_bytes,
            supertonic_langs,
        ) = _inspect_supertonic_model_fs(model_str, plan)
        if supertonic_langs:
            detected_languages = supertonic_langs
    else:
        model_ok, model_partial, model_missing, missing_model_bytes = _inspect_omnivoice_model_fs(
            model_str, plan
        )

    all_missing = [*runtime_missing, *model_missing]
    if not runtime_ok or not model_ok:
        if not plan.supported:
            reason = plan.unsupported_reason
            if not runtime_ok and runtime_marker == "wrong_backend" and runtime_missing:
                reason = f"{runtime_missing[0]}. {plan.unsupported_reason}"
            return {
                "available": False,
                "needed": True,
                "reason": reason,
                "estimated_bytes": None,
                "status": "unsupported_device",
                "missing_parts": all_missing,
                "runtime_marker": runtime_marker,
                "runtime_probed": False,
                "verified": False,
                "verification": "unverified",
            }
        if (
            clean_engine == "espeak"
            and not model_ok
            and plan.archive is not None
            and plan.archive.archive_format == "msi"
            and sys.platform != "win32"
        ):
            return {
                "available": False,
                "needed": True,
                "reason": (
                    "Gói cài tự động eSpeak NG (MSI) hiện chỉ hỗ trợ Windows x64. "
                    "Trên hệ điều hành khác, hãy chọn sẵn thư mục chứa espeak-ng và espeak-ng-data."
                ),
                "estimated_bytes": None,
                "status": "unsupported_platform",
                "missing_parts": all_missing,
                "runtime_marker": runtime_marker,
                "runtime_probed": False,
                "verified": False,
                "verification": "unverified",
            }
        if not runtime_ok and not model_ok:
            status = "missing_runtime_and_model"
            estimated_bytes: int | None = missing_model_bytes if missing_model_bytes > 0 else plan.estimated_bytes
            reason = (
                f"Cần cài đặt {spec.label} ({clean_device.upper()}): thiếu "
                + "; ".join(all_missing)
                + " (kèm tạo môi trường Python riêng cho bộ đọc)."
            )
        elif not runtime_ok:
            status = "missing_runtime"
            estimated_bytes = None
            reason = (
                f"Mô hình {spec.label} đã có trên máy, nhưng cần chuẩn bị lại môi trường Python: "
                + "; ".join(runtime_missing)
                + ". Hệ thống sẽ tạo môi trường Python riêng mà không thay đổi Python hệ thống."
            )
        else:
            status = "incomplete_model" if model_partial else "missing_model"
            estimated_bytes = missing_model_bytes if missing_model_bytes > 0 else plan.estimated_bytes
            prefix = "Bộ mô hình chưa đầy đủ hoặc bị hỏng" if model_partial else "Chưa có mô hình trên máy"
            reason = f"{prefix} cho {spec.label} ({clean_device.upper()}): " + "; ".join(model_missing) + "."
        return {
            "available": True,
            "needed": True,
            "reason": reason,
            "estimated_bytes": estimated_bytes,
            "status": status,
            "missing_parts": all_missing,
            "runtime_marker": runtime_marker,
            "runtime_probed": False,
            "verified": False,
            "verification": "unverified",
        }

    verification = (
        "runtime_probed"
        if runtime_probed
        else ("installed_marker" if runtime_marker == "ready" else "unverified_files")
    )

    # Both runtime and model are complete on disk; distinguish catalog/language issues from missing model.
    clean_lang = (target_language or "").strip()
    if clean_engine == "omnivoice" and voice_dir is not None:
        all_omni = base_voices(list_omnivoice_voices(voice_dir))
        if not all_omni:
            return {
                "available": True,
                "needed": False,
                "reason": (
                    "Mô hình và môi trường OmniVoice đã có trên máy, nhưng thư mục giọng preset "
                    "hiện chưa có giọng mẫu nào. Không cần tải lại mô hình; hãy thêm giọng mẫu vào omnivoice-voices/."
                ),
                "estimated_bytes": 0,
                "status": "empty_voice_catalog",
                "missing_parts": [],
                "runtime_marker": runtime_marker,
                "runtime_probed": runtime_probed,
                "verified": False,
                "verification": verification,
            }
        if clean_lang and not base_voices(list_omnivoice_voices(voice_dir, clean_lang)):
            return {
                "available": True,
                "needed": False,
                "reason": (
                    f"Mô hình OmniVoice đã có trên máy, nhưng thư mục giọng preset hiện chưa có giọng "
                    f"cho ngôn ngữ '{clean_lang}'. Không cần tải lại mô hình."
                ),
                "estimated_bytes": 0,
                "status": "unsupported_language",
                "missing_parts": [],
                "runtime_marker": runtime_marker,
                "runtime_probed": runtime_probed,
                "verified": False,
                "verification": verification,
            }

    if clean_lang and not spec.supports_any_language:
        if not any(_language_matches(lang, clean_lang) for lang in detected_languages):
            langs_display = ", ".join(detected_languages)
            if clean_engine == "espeak":
                missing_locale = _find_espeak_spec_for_language(clean_lang, spec.languages)
                if missing_locale is not None:
                    missing_desc = (
                        f"dữ liệu ngôn ngữ {missing_locale.language} "
                        f"({missing_locale.dict_name}, {'/'.join(missing_locale.lang_rel)}) trong espeak-ng-data"
                    )
                    if (
                        plan.archive is not None
                        and plan.archive.archive_format == "msi"
                        and sys.platform != "win32"
                    ):
                        return {
                            "available": False,
                            "needed": True,
                            "reason": (
                                f"Gói eSpeak NG hiện có trên máy ({langs_display}) thiếu {missing_desc}. "
                                "Gói cài tự động eSpeak NG (MSI) hiện chỉ hỗ trợ Windows x64; "
                                "hãy bổ sung tệp ngôn ngữ vào espeak-ng-data."
                            ),
                            "estimated_bytes": None,
                            "status": "unsupported_platform",
                            "missing_parts": [missing_desc],
                            "runtime_marker": runtime_marker,
                            "runtime_probed": runtime_probed,
                            "verified": False,
                            "verification": "unverified",
                        }
                    return {
                        "available": True,
                        "needed": True,
                        "reason": (
                            f"Bộ mô hình chưa đầy đủ hoặc bị hỏng cho {spec.label} ({clean_device.upper()}): "
                            f"thiếu {missing_desc} (hiện chỉ có: {langs_display})."
                        ),
                        "estimated_bytes": plan.estimated_bytes,
                        "status": "incomplete_model",
                        "missing_parts": [missing_desc],
                        "runtime_marker": runtime_marker,
                        "runtime_probed": runtime_probed,
                        "verified": False,
                        "verification": "unverified",
                    }
            return {
                "available": True,
                "needed": False,
                "reason": (
                    f"Bộ đọc {spec.label} đã có trên máy ({langs_display}), nhưng không hỗ trợ "
                    f"ngôn ngữ đích '{clean_lang}'. Không cần tải lại {spec.label}; hãy chọn bộ đọc phù hợp hơn."
                ),
                "estimated_bytes": 0,
                "status": "unsupported_language",
                "missing_parts": [],
                "runtime_marker": runtime_marker,
                "runtime_probed": runtime_probed,
                "verified": False,
                "verification": verification,
            }

    if verification == "runtime_probed":
        ready_reason = (
            f"Bộ đọc {spec.label} ({clean_device.upper()}) đã kiểm tra môi trường Python "
            "và đủ tệp mô hình trên máy (chưa nạp trọng số)."
        )
    elif verification == "installed_marker":
        ready_reason = (
            f"Bộ đọc {spec.label} ({clean_device.upper()}) có dấu hiệu cài đặt hoàn tất trên máy "
            "(chưa kiểm tra nạp trọng số trực tiếp)."
        )
    else:
        ready_reason = (
            f"Đã tìm thấy tệp mô hình và môi trường {spec.label} ({clean_device.upper()}) trên máy "
            "(chưa có dấu hiệu trình cài đặt và chưa kiểm tra nạp trực tiếp)."
        )

    return {
        "available": True,
        "needed": False,
        "reason": ready_reason,
        "estimated_bytes": 0,
        "status": "ready",
        "missing_parts": [],
        "runtime_marker": runtime_marker,
        "runtime_probed": runtime_probed,
        "verified": False,
        "verification": verification,
    }


# ---------------------------------------------------------------------------
# Concurrency lock (in-process + OS file lock)
# ---------------------------------------------------------------------------


def _get_in_process_lock(root: Path, engine: str) -> threading.Lock:
    key = (str(root.resolve()), engine)
    with _IN_PROCESS_LOCKS_GUARD:
        lock = _IN_PROCESS_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _IN_PROCESS_LOCKS[key] = lock
        return lock


@contextmanager
def _install_lock(root: Path, engine: str, label: str) -> Generator[None, None, None]:
    proc_lock = _get_in_process_lock(root, engine)
    if not proc_lock.acquire(blocking=False):
        raise TtsInstallError(
            f"Đang có tiến trình cài đặt khác cho bộ đọc {label}. Hãy đợi tiến trình hiện tại hoàn tất."
        )
    lock_dir = root / ".locks"
    lock_file = lock_dir / f"install-{engine}.lock"
    fh: IO[bytes] | None = None
    file_locked = False
    try:
        try:
            lock_dir.mkdir(parents=True, exist_ok=True)
            fh = lock_file.open("a+b")
            fh.seek(0)
            if fh.tell() == 0 and lock_file.stat().st_size == 0:
                fh.write(b"0")
                fh.flush()
            fh.seek(0)
        except OSError as exc:
            raise TtsInstallError(
                f"Không thể ghi vào thư mục cài đặt bộ đọc ({root}): {exc}"
            ) from exc

        try:
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            file_locked = True
        except OSError as exc:
            raise TtsInstallError(
                f"Đang có tiến trình khác cài đặt bộ đọc {label} trong thư mục này. Hãy đợi hoàn tất rồi thử lại."
            ) from exc

        yield
    finally:
        if fh is not None:
            try:
                if file_locked:
                    fh.seek(0)
                    if sys.platform == "win32":
                        import msvcrt

                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                fh.close()
            except OSError:
                pass
        proc_lock.release()


# ---------------------------------------------------------------------------
# Subprocess helpers (with cancellation & Windows tree termination)
# ---------------------------------------------------------------------------


def _terminate_process_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                creationflags=_creation_flags(),
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
    else:
        proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _run_cancellable_command(
    command: list[str],
    *,
    env: dict[str, str],
    timeout: float,
    cancelled: CancelCheck | None,
) -> tuple[int, str, str]:
    _check_cancelled(cancelled)
    proc = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        creationflags=_creation_flags(),
    )
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    def _drain(stream: IO[str] | None, sink: list[str]) -> None:
        if stream is None:
            return
        try:
            while chunk := stream.read(4096):
                sink.append(chunk)
        except (OSError, ValueError):
            pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
    t_out.start()
    t_err.start()

    deadline = time.monotonic() + timeout
    try:
        while proc.poll() is None:
            if cancelled is not None and cancelled():
                _terminate_process_tree(proc)
                raise TtsInstallCancelledError("Đã hủy quá trình cài đặt bộ đọc TTS.")
            if time.monotonic() > deadline:
                _terminate_process_tree(proc)
                raise TtsInstallError(
                    f"Lệnh chuẩn bị môi trường bộ đọc vượt quá thời gian chờ ({int(timeout)} giây)."
                )
            time.sleep(0.1)
    except BaseException:
        _terminate_process_tree(proc)
        raise
    finally:
        t_out.join(timeout=2)
        t_err.join(timeout=2)
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass

    return int(proc.returncode or 0), "".join(stdout_chunks), "".join(stderr_chunks)


def _clean_subprocess_env() -> dict[str, str]:
    """Return a copy of os.environ stripped of Python import-path overrides."""
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
        env.pop(key, None)
    env.update(
        PYTHONNOUSERSITE="1",
        PYTHONIOENCODING="utf-8",
        PYTHONUNBUFFERED="1",
    )
    return env


def _probe_python_runtime(
    python_path: Path,
    engine: str,
    device: str,
    requirement: RuntimeRequirement,
    *,
    cancelled: CancelCheck | None,
) -> tuple[bool, str]:
    """Verify an interpreter imports required engine dependencies and supports *device*."""
    if not python_path.is_file():
        return False, "Không tìm thấy tệp Python."
    probe_code = (
        "import importlib, importlib.util, json, pathlib, sys\n"
        f"mods = {list(requirement.required_imports)!r}\n"
        "missing = []\n"
        "for m in mods:\n"
        "    try:\n"
        "        importlib.import_module(m)\n"
        "    except Exception as exc:\n"
        "        missing.append(f'{m}: {exc}')\n"
        "cuda_ok = True\n"
        "cuda_detail = ''\n"
        f"if not missing and {requirement.require_cuda_torch!r}:\n"
        "    import torch\n"
        "    cuda_ok = bool(torch.cuda.is_available())\n"
        "    if not cuda_ok:\n"
        "        has_cuda_build = bool(getattr(getattr(torch, 'version', None), 'cuda', None))\n"
        "        cuda_detail = 'hardware' if has_cuda_build else 'cpu_wheel'\n"
        f"if not missing and {requirement.require_cuda_ort!r}:\n"
        "    cuda_ok = False\n"
        "    cuda_detail = 'ort_provider'\n"
        "    checked_bundled = False\n"
        "    sherpa = importlib.import_module('sherpa_onnx')\n"
        "    pkg_file = getattr(sherpa, '__file__', None)\n"
        "    if isinstance(pkg_file, str) and pkg_file:\n"
        "        lib_dir = pathlib.Path(pkg_file).resolve().parent / 'lib'\n"
        "        if lib_dir.is_dir():\n"
        "            entries = list(lib_dir.iterdir())\n"
        "            if any('providers_cuda' in c.name.lower() and c.is_file() for c in entries):\n"
        "                cuda_ok = True\n"
        "                cuda_detail = ''\n"
        "                checked_bundled = True\n"
        "            elif any('onnxruntime' in c.name.lower() and c.is_file() for c in entries):\n"
        "                checked_bundled = True\n"
        "    if not checked_bundled and importlib.util.find_spec('onnxruntime') is not None:\n"
        "        import onnxruntime as ort\n"
        "        if 'CUDAExecutionProvider' in ort.get_available_providers():\n"
        "            cuda_ok = True\n"
        "            cuda_detail = ''\n"
        "print(json.dumps({'ok': (not missing) and cuda_ok, 'missing': missing, 'cuda_detail': cuda_detail}))\n"
    )
    env = _clean_subprocess_env()
    env.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
    )
    try:
        rc, stdout, stderr = _run_cancellable_command(
            [str(python_path), "-P", "-s", "-c", probe_code],
            env=env,
            timeout=_PROBE_TIMEOUT_SECONDS,
            cancelled=cancelled,
        )
    except TtsInstallCancelledError:
        raise
    except (OSError, TtsInstallError) as exc:
        return False, str(exc)

    if rc != 0:
        tail = (stderr or stdout).strip()[-400:]
        return False, tail or f"Python trả mã lỗi {rc}."

    last_line = next((line.strip() for line in reversed(stdout.splitlines()) if line.strip()), "")
    try:
        parsed: Any = json.loads(last_line)
    except ValueError:
        return False, "Phản hồi kiểm tra môi trường Python không hợp lệ."
    if not is_dict(parsed):
        return False, "Phản hồi kiểm tra môi trường Python không hợp lệ."
    if bool(parsed.get("ok")):
        return True, ""
    cuda_detail = str(parsed.get("cuda_detail") or "").strip()
    if cuda_detail == "hardware":
        return False, "CUDA_HARDWARE_UNAVAILABLE"
    if cuda_detail:
        return False, f"CUDA_UNAVAILABLE:{cuda_detail}"
    missing_raw = parsed.get("missing")
    if is_list(missing_raw) and missing_raw:
        return False, "; ".join(str(item) for item in missing_raw[:3])
    return False, f"Môi trường Python chưa đủ thư viện cho {engine} ({device})."


def _select_managed_env_dir(root: Path, env_name: str, device: str) -> Path:
    """Choose a writable private venv path under *root* without damaging existing custom venvs."""
    primary = root / env_name
    if not primary.exists() or (primary / _INCOMPLETE_MARKER).is_file():
        return primary
    secondary = root / f"{env_name}-{device}"
    if (
        not secondary.exists()
        or (secondary / _INCOMPLETE_MARKER).is_file()
        or (secondary / _READY_MARKER).is_file()
    ):
        return secondary
    return root / f"{env_name}-{device}-managed"


def _provision_worker_runtime(
    root: Path,
    spec: EngineSpec,
    plan: EngineDevicePlan,
    *,
    progress: ProgressCallback | None,
    cancelled: CancelCheck | None,
) -> Path:
    """Create an isolated application-owned venv under *root* and install pinned dependencies."""
    if not plan.supported:
        raise TtsInstallError(
            plan.unsupported_reason
            or f"Không thể tự động tạo môi trường Python cho {spec.label} ({plan.device})."
        )

    _check_cancelled(cancelled)
    base_python = _resolve_base_python(
        plan.runtime.supported_python_versions,
        label=spec.label,
        cancelled=cancelled,
    )
    target_env = _select_managed_env_dir(root, plan.runtime.env_name, plan.device)
    _emit_progress(progress, "installing_runtime", 0, None)

    if target_env.exists():
        if (target_env / _INCOMPLETE_MARKER).is_file() or (target_env / _READY_MARKER).is_file():
            shutil.rmtree(target_env, ignore_errors=True)
        else:
            raise TtsInstallError(
                f"Thư mục môi trường {target_env} đã tồn tại và không thuộc quyền quản lý của trình cài đặt."
            )

    target_env.mkdir(parents=True, exist_ok=True)
    marker = target_env / _INCOMPLETE_MARKER
    marker.write_text(f"{spec.engine}:{plan.device}\n", encoding="utf-8")

    env = _clean_subprocess_env()
    env.update(
        PIP_DISABLE_PIP_VERSION_CHECK="1",
        PIP_NO_INPUT="1",
    )

    try:
        rc, stdout, stderr = _run_cancellable_command(
            [str(base_python), "-P", "-s", "-m", "venv", str(target_env)],
            env=env,
            timeout=180.0,
            cancelled=cancelled,
        )
        if rc != 0:
            detail = (stderr or stdout).strip()[-600:]
            raise TtsInstallError(
                f"Không tạo được môi trường Python riêng cho {spec.label}: {detail or f'mã lỗi {rc}'}"
            )

        venv_python = _venv_python_path(target_env)
        if not venv_python.is_file():
            found = _existing_venv_python(target_env)
            if found is None:
                raise TtsInstallError(
                    f"Đã tạo môi trường tại {target_env} nhưng không thấy tệp Python thực thi."
                )
            venv_python = found

        for step_args in plan.runtime.pip_steps:
            _check_cancelled(cancelled)
            _emit_progress(progress, "installing_runtime", 0, None)
            cmd = [
                str(venv_python),
                "-P",
                "-s",
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-input",
                "--prefer-binary",
                *step_args,
            ]
            rc, stdout, stderr = _run_cancellable_command(
                cmd,
                env=env,
                timeout=1800.0,
                cancelled=cancelled,
            )
            if rc != 0:
                detail = (stderr or stdout).strip()[-800:]
                if "long path" in detail.lower() or "enable-long-paths" in detail.lower():
                    raise TtsInstallError(
                        f"Cài đặt thư viện Python cho {spec.label} ({plan.device.upper()}) thất bại do "
                        f"đường dẫn thư mục cài đặt quá dài trên Windows ({target_env}). "
                        "Hãy chọn thư mục thư viện/cài đặt ngắn hơn hoặc bật Windows Long Paths rồi thử lại."
                    )
                raise TtsInstallError(
                    f"Cài đặt thư viện Python cho {spec.label} ({plan.device.upper()}) thất bại: "
                    f"{detail or f'pip trả mã lỗi {rc}'}. Kiểm tra kết nối mạng rồi thử lại."
                )

        ok, detail = _probe_python_runtime(
            venv_python, spec.engine, plan.device, plan.runtime, cancelled=cancelled
        )
        if not ok:
            if detail == "CUDA_HARDWARE_UNAVAILABLE" or detail.startswith("CUDA_UNAVAILABLE:"):
                raise TtsInstallError(
                    f"Môi trường {spec.label} đã cài xong nhưng máy hiện không hỗ trợ CUDA. "
                    "Hãy chuyển thiết bị sang CPU để cài đặt và sử dụng."
                )
            raise TtsInstallError(
                f"Môi trường Python mới tạo cho {spec.label} chưa vượt qua bước kiểm tra thư viện: {detail}"
            )

        marker.unlink(missing_ok=True)
        (target_env / _READY_MARKER).write_text(
            json.dumps(
                {
                    "engine": spec.engine,
                    "device": plan.device,
                    "pip_steps": [list(step) for step in plan.runtime.pip_steps],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return venv_python.absolute()
    except BaseException:
        shutil.rmtree(target_env, ignore_errors=True)
        raise


def _resolve_or_provision_python(
    root: Path,
    spec: EngineSpec,
    plan: EngineDevicePlan,
    existing: Mapping[str, str],
    *,
    progress: ProgressCallback | None,
    cancelled: CancelCheck | None,
) -> Path:
    """Prefer an existing compatible interpreter; provision an isolated app-owned venv only if needed."""
    _emit_progress(progress, "checking_runtime", 0, None)
    candidates: list[Path] = []
    seen: set[str] = set()

    def _add_candidate(path: Path | None) -> None:
        if path is None or not path.is_file():
            return
        try:
            # A POSIX venv selects its packages by the path used to launch Python.
            resolved = path.absolute()
        except OSError:
            return
        key = str(resolved).lower() if os.name == "nt" else str(resolved)
        if key not in seen:
            seen.add(key)
            candidates.append(resolved)

    existing_py = str(existing.get("python", "") or "").strip()
    if existing_py:
        _add_candidate(Path(existing_py).expanduser())
    _add_candidate(_existing_venv_python(root / plan.runtime.env_name))
    _add_candidate(_existing_venv_python(root / f"{plan.runtime.env_name}-{plan.device}"))
    _add_candidate(_existing_venv_python(root / f"{plan.runtime.env_name}-{plan.device}-managed"))
    if plan.supported and not plan.runtime.pip_steps:
        _add_candidate(Path(sys.executable))

    cuda_failure_seen = False
    cuda_hardware_unavailable = False
    for candidate in candidates:
        _check_cancelled(cancelled)
        ok, detail = _probe_python_runtime(
            candidate, spec.engine, plan.device, plan.runtime, cancelled=cancelled
        )
        if ok:
            return candidate
        if detail == "CUDA_HARDWARE_UNAVAILABLE":
            cuda_hardware_unavailable = True
            cuda_failure_seen = True
        elif detail.startswith("CUDA_UNAVAILABLE:"):
            cuda_failure_seen = True

    if cuda_hardware_unavailable and plan.device == "cuda":
        raise TtsInstallError(
            f"Máy hiện không sẵn sàng GPU CUDA cho {spec.label} (PyTorch CUDA báo không có thiết bị). "
            "Hãy chuyển thiết bị sang CPU hoặc kiểm tra driver NVIDIA."
        )

    if not plan.supported:
        if cuda_failure_seen:
            raise TtsInstallError(
                f"Môi trường Python hiện có không hỗ trợ CUDA cho {spec.label}. {plan.unsupported_reason}"
            )
        raise TtsInstallError(plan.unsupported_reason)

    return _provision_worker_runtime(
        root,
        spec,
        plan,
        progress=progress,
        cancelled=cancelled,
    )


# ---------------------------------------------------------------------------
# Controlled HTTPS downloads with redirect allowlist, retries, and SHA256
# ---------------------------------------------------------------------------


class _AllowlistedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        if not is_allowed_download_url(newurl, allow_redirect_hosts=True):
            raise TtsInstallError(
                f"Đã chặn chuyển hướng tải xuống tới máy chủ không thuộc danh sách tin cậy: {newurl}"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_url(url: str, *, timeout: float = _DOWNLOAD_TIMEOUT_SECONDS) -> Any:
    """Open a curated official HTTPS URL using strict redirect host validation."""
    if not is_allowed_download_url(url, allow_redirect_hosts=False):
        raise TtsInstallError(
            f"Từ chối nguồn tải không nằm trong danh sách máy chủ chính thức: {url}"
        )
    opener = urllib.request.build_opener(_AllowlistedRedirectHandler())
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    return opener.open(request, timeout=timeout)


def _is_retryable_http_error(exc: urllib.error.HTTPError) -> bool:
    return exc.code in (408, 425, 429, 500, 502, 503, 504)


def _download_artifact_verified(
    artifact: DownloadArtifact,
    dest_path: Path,
    *,
    base_downloaded: int,
    total_bytes: int,
    progress: ProgressCallback | None,
    cancelled: CancelCheck | None,
) -> None:
    """Download one curated artifact with retries, cancellation, size check, and SHA256 verification."""
    try:
        _mkdir_p(dest_path.parent)
    except OSError as exc:
        raise TtsInstallError(
            f"Không thể tạo thư mục lưu tệp '{artifact.rel_path}': {exc}"
        ) from exc
    part_path = dest_path.with_name(f".{uuid4().hex[:6]}.p")
    last_error: Exception | None = None

    for attempt in range(1, _DOWNLOAD_MAX_ATTEMPTS + 1):
        _check_cancelled(cancelled)
        _unlink_missing_ok(part_path)
        hasher = hashlib.sha256()
        file_bytes = 0
        last_report_time = time.monotonic()
        last_report_bytes = 0
        try:
            with _open_url(artifact.url, timeout=_DOWNLOAD_TIMEOUT_SECONDS) as resp:
                final_url = resp.geturl() if hasattr(resp, "geturl") else artifact.url
                if isinstance(final_url, str) and final_url and not is_allowed_download_url(
                    final_url, allow_redirect_hosts=True
                ):
                    raise TtsInstallError(
                        f"Phản hồi tải xuống đến từ địa chỉ không thuộc danh sách tin cậy: {final_url}"
                    )
                try:
                    out_fh = _fs_path(part_path).open("wb")
                except OSError as exc:
                    raise TtsInstallError(
                        f"Không thể ghi tệp tạm cho '{artifact.rel_path}' trên ổ đĩa: {exc}"
                    ) from exc
                with out_fh:
                    while True:
                        _check_cancelled(cancelled)
                        chunk = resp.read(_DOWNLOAD_CHUNK_BYTES)
                        if not chunk:
                            break
                        try:
                            out_fh.write(chunk)
                        except OSError as exc:
                            raise TtsInstallError(
                                f"Lỗi ghi dữ liệu xuống ổ đĩa khi tải '{artifact.rel_path}': {exc}"
                            ) from exc
                        hasher.update(chunk)
                        file_bytes += len(chunk)
                        if file_bytes > artifact.size_bytes:
                            raise TtsInstallError(
                                f"Tệp tải xuống '{artifact.rel_path}' vượt quá dung lượng dự kiến "
                                f"({file_bytes} > {artifact.size_bytes} byte)."
                            )
                        now = time.monotonic()
                        if (
                            file_bytes - last_report_bytes >= _DOWNLOAD_CHUNK_BYTES
                            or now - last_report_time >= _PROGRESS_INTERVAL_SECONDS
                        ):
                            _emit_progress(progress, "downloading", base_downloaded + file_bytes, total_bytes)
                            last_report_time = now
                            last_report_bytes = file_bytes

            if file_bytes != artifact.size_bytes:
                raise TtsInstallError(
                    f"Tệp '{artifact.rel_path}' tải chưa đủ dung lượng "
                    f"({file_bytes}/{artifact.size_bytes} byte)."
                )
            actual_sha256 = hasher.hexdigest()
            if actual_sha256 != artifact.sha256:
                raise TtsInstallError(
                    f"Mã kiểm tra SHA256 của tệp '{artifact.rel_path}' không khớp với bản phát hành chuẩn. "
                    "Tệp có thể bị lỗi truyền tải."
                )
            try:
                os.replace(_fs_path(part_path), _fs_path(dest_path))
            except OSError as exc:
                raise TtsInstallError(
                    f"Không thể lưu tệp đã tải '{artifact.rel_path}' vào thư mục tạm: {exc}"
                ) from exc
            _emit_progress(progress, "downloading", base_downloaded + artifact.size_bytes, total_bytes)
            return
        except TtsInstallCancelledError:
            _unlink_missing_ok(part_path)
            raise
        except urllib.error.HTTPError as exc:
            _unlink_missing_ok(part_path)
            last_error = exc
            if not _is_retryable_http_error(exc) or attempt >= _DOWNLOAD_MAX_ATTEMPTS:
                raise TtsInstallError(
                    f"Không tải được tệp '{artifact.rel_path}' từ nguồn chính thức (HTTP {exc.code}). "
                    "Hãy kiểm tra kết nối Internet rồi thử lại."
                ) from exc
        except (
            urllib.error.URLError,
            TimeoutError,
            http.client.IncompleteRead,
            http.client.HTTPException,
            ConnectionError,
            OSError,
        ) as exc:
            _unlink_missing_ok(part_path)
            last_error = exc
            if attempt >= _DOWNLOAD_MAX_ATTEMPTS:
                raise TtsInstallError(
                    f"Lỗi kết nối mạng khi tải tệp '{artifact.rel_path}': {exc}. "
                    "Hãy kiểm tra mạng rồi thử lại."
                ) from exc
        except TtsInstallError as exc:
            _unlink_missing_ok(part_path)
            last_error = exc
            msg = str(exc)
            non_retryable = ("danh sách", "ổ đĩa", "thư mục tạm")
            if attempt >= _DOWNLOAD_MAX_ATTEMPTS or any(tok in msg for tok in non_retryable):
                raise

        backoff = _DOWNLOAD_RETRY_BASE_SECONDS * (2 ** (attempt - 1))
        _sleep_cancellable(backoff, cancelled)

    raise TtsInstallError(
        f"Không thể tải tệp '{artifact.rel_path}' sau {_DOWNLOAD_MAX_ATTEMPTS} lần thử: {last_error}"
    )


# ---------------------------------------------------------------------------
# Safe archive extraction & atomic file staging/publishing
# ---------------------------------------------------------------------------


def _link_or_copy(src: Path, dst: Path) -> None:
    _mkdir_p(dst.parent)
    fs_src = _fs_path(src)
    fs_dst = _fs_path(dst)
    if fs_dst.exists():
        fs_dst.unlink()
    try:
        os.link(fs_src, fs_dst)
    except OSError:
        shutil.copy2(fs_src, fs_dst)


def _atomic_write_text(path: Path, text: str) -> None:
    _mkdir_p(path.parent)
    fs_parent = _fs_path(path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=".w", suffix=".tmp", dir=str(fs_parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
        os.replace(tmp_path, _fs_path(path))
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_publish_file(staged_file: Path, dest_file: Path) -> None:
    _mkdir_p(dest_file.parent)
    fs_staged = _fs_path(staged_file)
    fs_dest = _fs_path(dest_file)
    try:
        os.replace(fs_staged, fs_dest)
    except OSError:
        fd, tmp_name = tempfile.mkstemp(prefix=".p", suffix=".tmp", dir=str(_fs_path(dest_file.parent)))
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            shutil.copy2(fs_staged, tmp_path)
            os.replace(tmp_path, fs_dest)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise


def _safe_extract_tar_bz2(
    archive_path: Path,
    dest_dir: Path,
    *,
    cancelled: CancelCheck | None,
) -> None:
    """Safely extract a curated Kokoro .tar.bz2 archive, stripping a single common top folder."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    extracted_count = 0
    extracted_bytes = 0

    try:
        with tarfile.open(archive_path, mode="r:bz2") as tar:
            members = tar.getmembers()
            if not members:
                raise TtsInstallError("Gói nén mô hình Kokoro trống.")
            if len(members) > _MAX_ARCHIVE_MEMBERS:
                raise TtsInstallError("Gói nén mô hình Kokoro chứa quá nhiều tệp bất thường.")

            non_empty_parts: list[tuple[str, ...]] = []
            for member in members:
                raw_parts = tuple(p for p in member.name.replace("\\", "/").split("/") if p and p != ".")
                if raw_parts:
                    non_empty_parts.append(raw_parts)
            first_segments = {parts[0] for parts in non_empty_parts}
            strip_prefix = next(iter(first_segments)) if len(first_segments) == 1 else None

            for member in members:
                _check_cancelled(cancelled)
                if member.issym() or member.islnk():
                    raise TtsInstallError(
                        f"Từ chối giải nén liên kết không an toàn trong gói Kokoro: {member.name}"
                    )
                if not (member.isdir() or member.isreg()):
                    raise TtsInstallError(
                        f"Từ chối loại tệp đặc biệt không hợp lệ trong gói Kokoro: {member.name}"
                    )
                raw_name = member.name.replace("\\", "/")
                if raw_name.startswith("/") or (len(raw_name) >= 2 and raw_name[1] == ":"):
                    raise TtsInstallError(
                        f"Từ chối đường dẫn tuyệt đối trong gói Kokoro: {member.name}"
                    )
                parts = [p for p in raw_name.split("/") if p and p != "."]
                if any(p == ".." for p in parts):
                    raise TtsInstallError(
                        f"Từ chối đường dẫn vượt thư mục đích trong gói Kokoro: {member.name}"
                    )
                if strip_prefix is not None and parts and parts[0] == strip_prefix:
                    parts = parts[1:]
                if not parts:
                    continue

                target = (dest_resolved / Path(*parts)).resolve()
                if not target.is_relative_to(dest_resolved):
                    raise TtsInstallError(
                        f"Từ chối giải nén tệp ra ngoài thư mục đích: {member.name}"
                    )

                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue

                extracted_count += 1
                extracted_bytes += max(0, int(member.size))
                if extracted_count > _MAX_ARCHIVE_MEMBERS or extracted_bytes > _MAX_ARCHIVE_EXTRACTED_BYTES:
                    raise TtsInstallError("Dung lượng giải nén gói Kokoro vượt quá giới hạn an toàn.")

                target.parent.mkdir(parents=True, exist_ok=True)
                src_stream = tar.extractfile(member)
                if src_stream is None:
                    raise TtsInstallError(f"Không đọc được tệp '{member.name}' trong gói Kokoro.")
                with src_stream, target.open("wb") as out_fh:
                    while True:
                        _check_cancelled(cancelled)
                        chunk = src_stream.read(_DOWNLOAD_CHUNK_BYTES)
                        if not chunk:
                            break
                        out_fh.write(chunk)
    except TtsInstallError:
        raise
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise TtsInstallError(
            f"Giải nén gói mô hình Kokoro thất bại: {exc}. Hãy thử tải lại."
        ) from exc


def _safe_extract_espeak_msi(
    msi_path: Path,
    dest_dir: Path,
    *,
    cancelled: CancelCheck | None,
) -> None:
    """Administratively extract an official Windows eSpeak NG MSI into *dest_dir* without global install."""
    if sys.platform != "win32":
        raise TtsInstallError(
            "Gói cài tự động eSpeak NG (MSI) chỉ hỗ trợ trên Windows x64."
        )
    msiexec = shutil.which("msiexec") or shutil.which("msiexec.exe")
    if not msiexec:
        raise TtsInstallError("Không tìm thấy msiexec.exe trên Windows để giải nén gói eSpeak NG.")

    raw_extract = dest_dir.parent / f".msi-raw-{uuid4().hex[:6]}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    try:
        rc, stdout, stderr = _run_cancellable_command(
            [msiexec, "/a", str(msi_path.resolve()), "/qn", f"TARGETDIR={raw_extract.resolve()}"],
            env=_clean_subprocess_env(),
            timeout=120.0,
            cancelled=cancelled,
        )
        if rc != 0:
            detail = (stderr or stdout).strip()[-400:]
            raise TtsInstallError(
                f"Giải nén gói MSI eSpeak NG thất bại (mã lỗi {rc})"
                + (f": {detail}" if detail else ".")
            )

        source_root: Path | None = None
        for candidate in (raw_extract / "eSpeak NG", raw_extract):
            if candidate.is_dir() and (candidate / "espeak-ng-data").is_dir():
                source_root = candidate
                break
        if source_root is None:
            raise TtsInstallError("Gói MSI eSpeak NG sau khi giải nén không chứa thư mục espeak-ng-data.")

        source_resolved = source_root.resolve()
        extracted_count = 0
        extracted_bytes = 0
        for root_str, dirnames, filenames in os.walk(source_resolved, followlinks=False):
            _check_cancelled(cancelled)
            current_root = Path(root_str)
            safe_dirs: list[str] = []
            for dname in sorted(dirnames):
                child_dir = current_root / dname
                if child_dir.is_symlink():
                    raise TtsInstallError(f"Từ chối liên kết không an toàn trong gói eSpeak NG: {dname}")
                safe_dirs.append(dname)
            dirnames[:] = safe_dirs

            rel_dir = current_root.relative_to(source_resolved)
            for fname in sorted(filenames):
                _check_cancelled(cancelled)
                if fname.lower().endswith(".msi"):
                    continue
                src_file = current_root / fname
                if src_file.is_symlink() or not src_file.is_file():
                    raise TtsInstallError(f"Từ chối tệp không hợp lệ trong gói eSpeak NG: {fname}")
                target = (dest_resolved / rel_dir / fname).resolve()
                if not target.is_relative_to(dest_resolved):
                    raise TtsInstallError(f"Từ chối đường dẫn vượt thư mục đích trong gói eSpeak NG: {fname}")
                file_size = src_file.stat().st_size
                extracted_count += 1
                extracted_bytes += max(0, int(file_size))
                if extracted_count > _MAX_ARCHIVE_MEMBERS or extracted_bytes > _MAX_ARCHIVE_EXTRACTED_BYTES:
                    raise TtsInstallError("Dung lượng giải nén gói eSpeak NG vượt quá giới hạn an toàn.")
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, target)
    except TtsInstallError:
        raise
    except OSError as exc:
        raise TtsInstallError(f"Lỗi khi giải nén gói MSI eSpeak NG: {exc}") from exc
    finally:
        _rmtree_ignore(raw_extract)


def _publish_directory_swap(staged_dir: Path, target_dir: Path) -> None:
    """Atomically swap *staged_dir* into *target_dir* with rollback if the move fails."""
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    backup_dir: Path | None = None
    if target_dir.exists():
        backup_dir = target_dir.parent / f".{target_dir.name}-backup-{uuid4().hex[:8]}"
        os.replace(target_dir, backup_dir)
    try:
        os.replace(staged_dir, target_dir)
    except BaseException:
        if backup_dir is not None and backup_dir.exists() and not target_dir.exists():
            try:
                os.replace(backup_dir, target_dir)
            except OSError:
                pass
        raise
    if backup_dir is not None and backup_dir.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Offline validation via existing TtsSession worker
# ---------------------------------------------------------------------------


def _validate_with_worker(
    *,
    engine: str,
    python_path: Path,
    model_path: Path,
    device: str,
    hf_cache: Path | None,
    voice_dir: Path | None,
    cancelled: CancelCheck | None,
) -> list[Any]:
    """Validate a staged or existing bundle offline via TtsSession (loads model + lists voices)."""
    _check_cancelled(cancelled)
    try:
        config = TtsConfig(
            engine=engine,
            python=python_path,
            model=model_path,
            device=device,
            hf_cache=hf_cache if engine == "vieneu" else None,
            voice_dir=voice_dir if engine == "omnivoice" else None,
        )
    except ValueError as exc:
        raise TtsInstallError(f"Cấu hình bộ đọc {engine} không hợp lệ: {exc}") from exc

    try:
        with TtsSession(
            config,
            timeout=_WORKER_VALIDATE_TIMEOUT_SECONDS,
            pause=cancelled,
        ) as session:
            voices = session.voices()
    except PausedError as exc:
        raise TtsInstallCancelledError("Đã hủy quá trình cài đặt bộ đọc TTS.") from exc
    except TimeoutError as exc:
        raise TtsInstallError(
            f"Kiểm tra nạp mô hình {engine} ngoại tuyến vượt quá thời gian chờ."
        ) from exc
    except (RuntimeError, ValueError, OSError) as exc:
        raise TtsInstallError(
            f"Kiểm tra nạp bộ đọc {engine} ngoại tuyến thất bại: {exc}"
        ) from exc

    if engine == "vieneu":
        if not voices or not any(_language_matches(v.language, "vi") for v in voices):
            raise TtsInstallError(
                "Bộ đọc VieNeu đã nạp nhưng không trả về danh sách giọng tiếng Việt hợp lệ."
            )
    elif engine == "kokoro":
        if not voices:
            raise TtsInstallError(
                "Gói Kokoro đã nạp nhưng không trả về danh sách giọng đọc nào."
            )
    elif engine == "espeak":
        if not voices:
            raise TtsInstallError(
                "Gói eSpeak NG đã nạp nhưng không trả về danh sách giọng đọc hợp lệ nào."
            )
    elif engine == "supertonic":
        if not voices or not any(_language_matches(v.language, "en") for v in voices):
            raise TtsInstallError(
                "Gói Supertonic 3 đã nạp nhưng không trả về danh sách giọng preset tiếng Anh hợp lệ."
            )
    # OmniVoice is explicitly permitted to have 0 saved presets in voice_dir during model validation.
    return voices


# ---------------------------------------------------------------------------
# Engine staging helpers
# ---------------------------------------------------------------------------


def _stage_hf_repos(
    repos: tuple[HfRepoManifest, ...],
    *,
    target_hf_cache: Path,
    staging_hf_cache: Path,
    total_bytes: int,
    progress: ProgressCallback | None,
    cancelled: CancelCheck | None,
) -> list[tuple[Path, Path]]:
    """Stage all files for pinned HF repos, reusing verified files already on disk.

    Returns a list of ``(staged_file, final_file)`` pairs for newly downloaded files
    that need publishing after offline worker validation succeeds.
    """
    downloaded_so_far = 0
    to_publish: list[tuple[Path, Path]] = []
    _emit_progress(progress, "downloading", 0, total_bytes)

    for repo in repos:
        _check_cancelled(cancelled)
        staged_repo_root = staging_hf_cache / repo.cache_dir_name
        staged_snap = staged_repo_root / "snapshots" / repo.revision
        _mkdir_p(staged_snap)
        _atomic_write_text(staged_repo_root / "refs" / "main", repo.revision)

        final_snap = target_hf_cache / repo.cache_dir_name / "snapshots" / repo.revision

        for artifact in repo.files:
            _check_cancelled(cancelled)
            final_file = final_snap / Path(artifact.rel_path)
            staged_file = staged_snap / Path(artifact.rel_path)

            if _artifact_matches_disk(final_file, artifact, cancelled=cancelled):
                _link_or_copy(final_file, staged_file)
                downloaded_so_far += artifact.size_bytes
                _emit_progress(progress, "downloading", downloaded_so_far, total_bytes)
                continue

            _download_artifact_verified(
                artifact,
                staged_file,
                base_downloaded=downloaded_so_far,
                total_bytes=total_bytes,
                progress=progress,
                cancelled=cancelled,
            )
            downloaded_so_far += artifact.size_bytes
            to_publish.append((staged_file, final_file))

    return to_publish


def _stage_direct_files(
    artifacts: tuple[DownloadArtifact, ...],
    *,
    target_model_dir: Path,
    staging_model_dir: Path,
    total_bytes: int,
    progress: ProgressCallback | None,
    cancelled: CancelCheck | None,
) -> list[tuple[Path, Path]]:
    """Stage direct model files (OmniVoice), reusing verified files already on disk."""
    downloaded_so_far = 0
    to_publish: list[tuple[Path, Path]] = []
    staging_model_dir.mkdir(parents=True, exist_ok=True)
    _emit_progress(progress, "downloading", 0, total_bytes)

    for artifact in artifacts:
        _check_cancelled(cancelled)
        final_file = target_model_dir / Path(artifact.rel_path)
        staged_file = staging_model_dir / Path(artifact.rel_path)

        if _artifact_matches_disk(final_file, artifact, cancelled=cancelled):
            _link_or_copy(final_file, staged_file)
            downloaded_so_far += artifact.size_bytes
            _emit_progress(progress, "downloading", downloaded_so_far, total_bytes)
            continue

        _download_artifact_verified(
            artifact,
            staged_file,
            base_downloaded=downloaded_so_far,
            total_bytes=total_bytes,
            progress=progress,
            cancelled=cancelled,
        )
        downloaded_so_far += artifact.size_bytes
        to_publish.append((staged_file, final_file))

    return to_publish


def _try_validate_existing_model(
    *,
    engine: str,
    device: str,
    plan: EngineDevicePlan,
    python_path: Path,
    existing: Mapping[str, str],
    voice_dir: Path | None,
    progress: ProgressCallback | None,
    cancelled: CancelCheck | None,
) -> dict[str, str] | None:
    """If the caller's existing model directory is already complete and passes worker validation, reuse it."""
    model_str = str(existing.get("model", "") or "").strip()
    hf_cache_str = str(existing.get("hf_cache", "") or "").strip()
    if not model_str:
        return None

    if engine == "vieneu":
        complete, _, _, _ = _inspect_vieneu_model_fs(model_str, hf_cache_str, device, plan)
    elif engine == "kokoro":
        complete, _, _, _, _ = _inspect_kokoro_model_fs(model_str, plan)
    elif engine == "espeak":
        complete, _, _, _, _ = _inspect_espeak_model_fs(model_str, plan)
    elif engine == "supertonic":
        complete, _, _, _, _ = _inspect_supertonic_model_fs(model_str, plan)
    else:
        complete, _, _, _ = _inspect_omnivoice_model_fs(model_str, plan)

    if not complete:
        return None

    model_path = Path(model_str).expanduser().resolve()
    hf_cache_path = Path(hf_cache_str).expanduser().resolve() if (engine == "vieneu" and hf_cache_str) else None

    if engine == "omnivoice" and voice_dir is not None:
        resolved_voice = voice_dir.expanduser().resolve()
        if resolved_voice.is_relative_to(model_path):
            return None

    _emit_progress(progress, "validating", 0, None)
    try:
        _validate_with_worker(
            engine=engine,
            python_path=python_path,
            model_path=model_path,
            device=device,
            hf_cache=hf_cache_path,
            voice_dir=voice_dir,
            cancelled=cancelled,
        )
    except TtsInstallCancelledError:
        raise
    except TtsInstallError:
        # Existing directory failed live worker validation; do not mutate it — proceed to install clean copy under root.
        return None

    _emit_progress(progress, "complete", 0, 0)
    return {
        "python": str(python_path.absolute()),
        "model": str(model_path),
        "hf_cache": str(hf_cache_path) if (engine == "vieneu" and hf_cache_path is not None) else "",
        "device": device,
    }


def install_tts_engine(
    engine: str,
    *,
    root: Path,
    existing: Mapping[str, str] | None = None,
    device: str = "cpu",
    voice_dir: Path | None = None,
    progress: ProgressCallback | None = None,
    cancelled: CancelCheck | None = None,
) -> dict[str, str]:
    """Install/repair a local offline TTS engine under *root* and validate it offline.

    Returns a profile dictionary with keys ``python``, ``model``, ``hf_cache``, and ``device``.
    """
    clean_engine = (engine or "").strip().lower()
    spec = ENGINE_SPECS.get(clean_engine)
    if spec is None:
        raise TtsInstallError(
            f"Bộ đọc '{engine}' không được hỗ trợ cài đặt tự động. "
            f"Các bộ đọc hợp lệ: {', '.join(sorted(ENGINE_SPECS))}."
        )

    clean_device = (device or "cpu").strip().lower() or "cpu"
    if clean_device not in ("cpu", "cuda"):
        raise TtsInstallError(
            f"Thiết bị xử lý '{device}' không hợp lệ; chỉ hỗ trợ 'cpu' hoặc 'cuda'."
        )

    plan = spec.plans[clean_device]
    root_path = Path(root).expanduser().resolve()
    if root_path.exists() and not root_path.is_dir():
        raise TtsInstallError(f"Đường dẫn thư mục cài đặt không phải thư mục hợp lệ: {root_path}")
    try:
        root_path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise TtsInstallError(
            f"Không tạo được thư mục cài đặt bộ đọc tại {root_path}: {exc}"
        ) from exc

    resolved_voice_dir: Path | None = None
    if clean_engine == "omnivoice":
        if voice_dir is None:
            raise TtsInstallError(
                "OmniVoice cần thư mục lưu giọng preset (voice_dir) nằm ngoài thư mục mô hình."
            )
        resolved_voice_dir = Path(voice_dir).expanduser().resolve()
        if resolved_voice_dir.exists() and not resolved_voice_dir.is_dir():
            raise TtsInstallError(
                f"Đường dẫn thư mục giọng OmniVoice không phải thư mục hợp lệ: {resolved_voice_dir}"
            )
        planned_omni_model = (root_path / "models" / plan.model_subdir).resolve()
        if resolved_voice_dir.is_relative_to(planned_omni_model):
            raise TtsInstallError(
                "Thư mục lưu giọng OmniVoice (voice_dir) phải nằm ngoài thư mục mô hình OmniVoice."
            )
    elif voice_dir is not None:
        resolved_voice_dir = Path(voice_dir).expanduser().resolve()

    existing_map: dict[str, str] = dict(existing) if existing is not None else {}
    _check_cancelled(cancelled)

    with _install_lock(root_path, clean_engine, spec.label):
        staging_root = root_path / ".stg"
        staging_dir = staging_root / uuid4().hex[:6]
        try:
            if clean_engine == "kokoro" and _uses_native_kokoro(existing_map.get("model", "")):
                native_python = Path(existing_map.get("python", "")).expanduser()
                if native_python.is_file():
                    native_profile = _try_validate_existing_model(
                        engine=clean_engine, device=clean_device, plan=plan, python_path=native_python,
                        existing=existing_map, voice_dir=resolved_voice_dir, progress=progress, cancelled=cancelled,
                    )
                    if native_profile is not None:
                        return native_profile
            python_path = _resolve_or_provision_python(
                root_path,
                spec,
                plan,
                existing_map,
                progress=progress,
                cancelled=cancelled,
            )

            reused = _try_validate_existing_model(
                engine=clean_engine,
                device=clean_device,
                plan=plan,
                python_path=python_path,
                existing=existing_map,
                voice_dir=resolved_voice_dir,
                progress=progress,
                cancelled=cancelled,
            )
            if reused is not None:
                return reused

            if not plan.supported:
                raise TtsInstallError(plan.unsupported_reason)

            models_root = root_path / "models"
            models_root.mkdir(parents=True, exist_ok=True)
            staging_dir.mkdir(parents=True, exist_ok=True)
            total_bytes = plan.estimated_bytes

            if clean_engine == "vieneu":
                main_repo = plan.hf_repos[0]
                target_hf_cache = models_root
                target_model = (
                    target_hf_cache / main_repo.cache_dir_name / "snapshots" / main_repo.revision
                )
                staged_hf_cache = staging_dir
                staged_model = (
                    staged_hf_cache / main_repo.cache_dir_name / "snapshots" / main_repo.revision
                )

                to_publish = _stage_hf_repos(
                    plan.hf_repos,
                    target_hf_cache=target_hf_cache,
                    staging_hf_cache=staged_hf_cache,
                    total_bytes=total_bytes,
                    progress=progress,
                    cancelled=cancelled,
                )

                _emit_progress(progress, "validating", total_bytes, total_bytes)
                _validate_with_worker(
                    engine="vieneu",
                    python_path=python_path,
                    model_path=staged_model,
                    device=clean_device,
                    hf_cache=staged_hf_cache,
                    voice_dir=None,
                    cancelled=cancelled,
                )

                _check_cancelled(cancelled)
                _emit_progress(progress, "publishing", total_bytes, total_bytes)
                for staged_file, final_file in to_publish:
                    _atomic_publish_file(staged_file, final_file)
                for repo in plan.hf_repos:
                    _atomic_write_text(
                        target_hf_cache / repo.cache_dir_name / "refs" / "main",
                        repo.revision,
                    )

                _emit_progress(progress, "complete", total_bytes, total_bytes)
                return {
                    "python": str(python_path.absolute()),
                    "model": str(target_model.resolve()),
                    "hf_cache": str(target_hf_cache.resolve()),
                    "device": clean_device,
                }

            if clean_engine == "kokoro":
                assert plan.archive is not None
                target_model = models_root / plan.model_subdir

                # Idempotence: if target_model under root already holds a complete valid bundle, validate & reuse.
                already_ok, _, _, _, _ = _inspect_kokoro_model_fs(str(target_model), plan)
                if already_ok:
                    _emit_progress(progress, "validating", total_bytes, total_bytes)
                    try:
                        _validate_with_worker(
                            engine="kokoro",
                            python_path=python_path,
                            model_path=target_model,
                            device=clean_device,
                            hf_cache=None,
                            voice_dir=None,
                            cancelled=cancelled,
                        )
                        _emit_progress(progress, "complete", total_bytes, total_bytes)
                        return {
                            "python": str(python_path.absolute()),
                            "model": str(target_model.resolve()),
                            "hf_cache": "",
                            "device": clean_device,
                        }
                    except TtsInstallCancelledError:
                        raise
                    except TtsInstallError:
                        pass

                archive_path = staging_dir / "downloads" / plan.archive.rel_path
                _emit_progress(progress, "downloading", 0, total_bytes)
                _download_artifact_verified(
                    plan.archive,
                    archive_path,
                    base_downloaded=0,
                    total_bytes=total_bytes,
                    progress=progress,
                    cancelled=cancelled,
                )

                _emit_progress(progress, "extracting", total_bytes, total_bytes)
                staged_model = staging_dir / plan.model_subdir
                _safe_extract_tar_bz2(archive_path, staged_model, cancelled=cancelled)

                extracted_ok, _, missing_desc, _, _ = _inspect_kokoro_model_fs(str(staged_model), plan)
                if not extracted_ok:
                    raise TtsInstallError(
                        "Gói Kokoro sau khi giải nén không hợp lệ: thiếu " + ", ".join(missing_desc) + "."
                    )

                _emit_progress(progress, "validating", total_bytes, total_bytes)
                _validate_with_worker(
                    engine="kokoro",
                    python_path=python_path,
                    model_path=staged_model,
                    device=clean_device,
                    hf_cache=None,
                    voice_dir=None,
                    cancelled=cancelled,
                )

                _check_cancelled(cancelled)
                _emit_progress(progress, "publishing", total_bytes, total_bytes)
                _publish_directory_swap(staged_model, target_model)

                _emit_progress(progress, "complete", total_bytes, total_bytes)
                return {
                    "python": str(python_path.absolute()),
                    "model": str(target_model.resolve()),
                    "hf_cache": "",
                    "device": clean_device,
                }

            if clean_engine == "espeak":
                assert plan.archive is not None
                target_model = models_root / plan.model_subdir

                already_ok, _, _, _, _ = _inspect_espeak_model_fs(str(target_model), plan)
                if already_ok:
                    _emit_progress(progress, "validating", total_bytes, total_bytes)
                    try:
                        _validate_with_worker(
                            engine="espeak",
                            python_path=python_path,
                            model_path=target_model,
                            device=clean_device,
                            hf_cache=None,
                            voice_dir=None,
                            cancelled=cancelled,
                        )
                        _emit_progress(progress, "complete", total_bytes, total_bytes)
                        return {
                            "python": str(python_path.absolute()),
                            "model": str(target_model.resolve()),
                            "hf_cache": "",
                            "device": clean_device,
                        }
                    except TtsInstallCancelledError:
                        raise
                    except TtsInstallError:
                        pass

                if plan.archive.archive_format == "msi" and sys.platform != "win32":
                    raise TtsInstallError(
                        "Gói cài tự động eSpeak NG (MSI) chỉ hỗ trợ trên Windows x64."
                    )

                archive_path = staging_dir / "downloads" / plan.archive.rel_path
                _emit_progress(progress, "downloading", 0, total_bytes)
                _download_artifact_verified(
                    plan.archive,
                    archive_path,
                    base_downloaded=0,
                    total_bytes=total_bytes,
                    progress=progress,
                    cancelled=cancelled,
                )

                _emit_progress(progress, "extracting", total_bytes, total_bytes)
                staged_model = staging_dir / plan.model_subdir
                _safe_extract_espeak_msi(archive_path, staged_model, cancelled=cancelled)

                extracted_ok, _, missing_desc, _, _ = _inspect_espeak_model_fs(str(staged_model), plan)
                if not extracted_ok:
                    raise TtsInstallError(
                        "Gói eSpeak NG sau khi giải nén không hợp lệ: thiếu " + ", ".join(missing_desc) + "."
                    )

                _emit_progress(progress, "validating", total_bytes, total_bytes)
                _validate_with_worker(
                    engine="espeak",
                    python_path=python_path,
                    model_path=staged_model,
                    device=clean_device,
                    hf_cache=None,
                    voice_dir=None,
                    cancelled=cancelled,
                )

                _check_cancelled(cancelled)
                _emit_progress(progress, "publishing", total_bytes, total_bytes)
                _publish_directory_swap(staged_model, target_model)

                _emit_progress(progress, "complete", total_bytes, total_bytes)
                return {
                    "python": str(python_path.absolute()),
                    "model": str(target_model.resolve()),
                    "hf_cache": "",
                    "device": clean_device,
                }

            if clean_engine == "supertonic":
                target_model = models_root / plan.model_subdir
                staged_model = staging_dir / plan.model_subdir
                to_publish = _stage_direct_files(
                    plan.direct_files,
                    target_model_dir=target_model,
                    staging_model_dir=staged_model,
                    total_bytes=total_bytes,
                    progress=progress,
                    cancelled=cancelled,
                )

                _emit_progress(progress, "validating", total_bytes, total_bytes)
                _validate_with_worker(
                    engine="supertonic",
                    python_path=python_path,
                    model_path=staged_model,
                    device=clean_device,
                    hf_cache=None,
                    voice_dir=None,
                    cancelled=cancelled,
                )

                _check_cancelled(cancelled)
                _emit_progress(progress, "publishing", total_bytes, total_bytes)
                for staged_file, final_file in to_publish:
                    _atomic_publish_file(staged_file, final_file)

                _emit_progress(progress, "complete", total_bytes, total_bytes)
                return {
                    "python": str(python_path.absolute()),
                    "model": str(target_model.resolve()),
                    "hf_cache": "",
                    "device": clean_device,
                }

            # OmniVoice
            target_model = models_root / plan.model_subdir
            staged_model = staging_dir / plan.model_subdir
            to_publish = _stage_direct_files(
                plan.direct_files,
                target_model_dir=target_model,
                staging_model_dir=staged_model,
                total_bytes=total_bytes,
                progress=progress,
                cancelled=cancelled,
            )

            _emit_progress(progress, "validating", total_bytes, total_bytes)
            _validate_with_worker(
                engine="omnivoice",
                python_path=python_path,
                model_path=staged_model,
                device=clean_device,
                hf_cache=None,
                voice_dir=resolved_voice_dir,
                cancelled=cancelled,
            )

            _check_cancelled(cancelled)
            _emit_progress(progress, "publishing", total_bytes, total_bytes)
            for staged_file, final_file in to_publish:
                _atomic_publish_file(staged_file, final_file)

            _emit_progress(progress, "complete", total_bytes, total_bytes)
            return {
                "python": str(python_path.absolute()),
                "model": str(target_model.resolve()),
                "hf_cache": "",
                "device": clean_device,
            }
        except OSError as exc:
            if getattr(exc, "winerror", None) == 206:
                raise TtsInstallError(
                    f"Đường dẫn thư mục cài đặt quá dài trên Windows ({root_path}). "
                    "Hãy chọn thư mục gốc ngắn hơn (ví dụ C:\\StoryAudiobook\\runtime) rồi thử lại."
                ) from exc
            raise
        finally:
            _rmtree_ignore(staging_dir)
            if staging_root.is_dir():
                try:
                    if not any(staging_root.iterdir()):
                        staging_root.rmdir()
                except OSError:
                    pass
