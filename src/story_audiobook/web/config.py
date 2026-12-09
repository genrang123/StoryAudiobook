"""Pure-Python server-side configuration, atomic web settings store, and Windows QSettings migration."""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from typing import Any, Protocol

from ..json_types import is_dict
from ..pipeline.readiness import (
    ReadinessReport,
    build_tts_config_from_profile,
    evaluate_readiness,
    resolve_effective_tts,
)
from ..speech.local_tts import TtsConfig
from .i18n import (
    localize_readiness_component,
    localize_readiness_summary,
    readiness_section_label,
    t,
)

WEB_SETTINGS_FILENAME = "web-settings.json"
TTS_RUNTIME_DIRNAME = ".tts-runtime"
LEGACY_QSETTINGS_SUBKEY = r"Software\StoryAudiobook\StoryAudiobook"
DISABLE_LEGACY_ENV = "STORY_AUDIOBOOK_DISABLE_LEGACY_MIGRATION"

TTS_ENGINES: tuple[str, ...] = ("vieneu", "omnivoice", "kokoro", "espeak", "supertonic")
TTS_DEVICES: tuple[str, ...] = ("cpu", "cuda")
TTS_PROFILE_FIELDS: tuple[str, ...] = ("python", "model", "device", "hf_cache")

QUICK_DEFAULTS: tuple[str, ...] = (
    "base_url",
    "model",
    "reasoning_effort",
    "mode",
    "streaming",
    "chapter_concurrency",
    "input_rate",
    "output_rate",
)

READINESS_KEYS: tuple[str, ...] = (
    "chat_verified",
    "tts_verified",
    "ffmpeg_verified",
    "ffmpeg_failed",
)

_ALLOWED_SUBKEY_VALUES: dict[tuple[str, ...], frozenset[str]] = {
    ("quick",): frozenset(QUICK_DEFAULTS),
    ("tts",): frozenset(("engine", *TTS_PROFILE_FIELDS)),
    ("readiness",): frozenset(READINESS_KEYS),
    **{
        ("tts", "profiles", engine): frozenset(TTS_PROFILE_FIELDS)
        for engine in TTS_ENGINES
    },
}

ALLOWED_MACHINE_KEYS: frozenset[str] = frozenset(
    "/".join((*subkey, name))
    for subkey, names in _ALLOWED_SUBKEY_VALUES.items()
    for name in names
)

_FORBIDDEN_KEY_TOKENS: tuple[str, ...] = (
    "api_key",
    "apikey",
    "secret",
    "password",
    "passwd",
    "credential",
    "authorization",
    "bearer",
)


class MachineSettings(Protocol):
    def value(self, key: str, defaultValue: Any = ..., /) -> Any: ...
    def contains(self, key: str, /) -> bool: ...


class WritableMachineSettings(MachineSettings, Protocol):
    def setValue(self, key: str, value: Any, /) -> None: ...


class SettingsReader(Protocol):
    def setting(self, name: str, default: str = "") -> str: ...


class SettingsWriter(SettingsReader, Protocol):
    def set_setting(self, name: str, value: str) -> None: ...


def _assert_safe_setting_key(key: str) -> str:
    cleaned = key.strip()
    if not cleaned or any(ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"Khóa cấu hình không hợp lệ: {key!r}")
    lowered = cleaned.lower()
    if any(token in lowered for token in _FORBIDDEN_KEY_TOKENS):
        raise ValueError(
            "Không được lưu khóa API hoặc thông tin bí mật vào tệp cấu hình JSON."
        )
    return cleaned


def _normalize_legacy_value(key: str, raw: object, reg_type: int, *, reg_sz: int, reg_expand_sz: int, reg_dword: int) -> str | None:
    if reg_type == reg_sz and isinstance(raw, str):
        text = raw
    elif reg_type == reg_expand_sz and isinstance(raw, str):
        text = os.path.expandvars(raw)
    elif reg_type == reg_dword and isinstance(raw, int) and not isinstance(raw, bool):
        text = str(raw)
    else:
        return None

    if any(ord(ch) < 32 for ch in text):
        return None
    cleaned = text.strip()
    if key == "quick/streaming":
        lowered = cleaned.lower()
        if lowered in {"1", "true", "yes"}:
            return "1"
        if lowered in {"0", "false", "no"}:
            return "0"
        return ""
    if key == "tts/engine" and cleaned not in TTS_ENGINES:
        return None
    if key.endswith("/device") and cleaned and cleaned not in TTS_DEVICES:
        return "cpu"
    return cleaned


def read_legacy_qsettings(
    *,
    winreg_mod: Any | None = None,
    root_subkey: str = LEGACY_QSETTINGS_SUBKEY,
) -> dict[str, str]:
    """Read allowlisted legacy Windows QSettings values via winreg without mutating the registry."""
    reg = winreg_mod
    if reg is None:
        if sys.platform != "win32":
            return {}
        try:
            import winreg as _winreg
        except ImportError:
            return {}
        reg = _winreg

    hkey_current_user = getattr(reg, "HKEY_CURRENT_USER", None)
    key_read = getattr(reg, "KEY_READ", 0x20019)
    reg_sz = getattr(reg, "REG_SZ", 1)
    reg_expand_sz = getattr(reg, "REG_EXPAND_SZ", 2)
    reg_dword = getattr(reg, "REG_DWORD", 4)
    if hkey_current_user is None:
        return {}

    migrated: dict[str, str] = {}
    for subkey_parts, allowed_names in _ALLOWED_SUBKEY_VALUES.items():
        full_subkey = "\\".join((root_subkey, *subkey_parts))
        try:
            handle = reg.OpenKey(hkey_current_user, full_subkey, 0, key_read)
        except OSError:
            continue
        try:
            with handle:
                index = 0
                while True:
                    try:
                        raw_name, raw_val, raw_type = reg.EnumValue(handle, index)
                    except OSError:
                        break
                    index += 1
                    if not isinstance(raw_name, str) or raw_name not in allowed_names:
                        continue
                    logical_key = "/".join((*subkey_parts, raw_name))
                    normalized = _normalize_legacy_value(
                        logical_key,
                        raw_val,
                        int(raw_type),
                        reg_sz=reg_sz,
                        reg_expand_sz=reg_expand_sz,
                        reg_dword=reg_dword,
                    )
                    if normalized is not None:
                        migrated[logical_key] = normalized
        except OSError:
            continue
    return migrated


_SETTINGS_LOCK_TIMEOUT_S = 10.0


@contextmanager
def _settings_file_lock(settings_path: Path) -> Generator[None, None, None]:
    """Serialize mutations to *settings_path* across handles and processes."""
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = settings_path.parent / f".{settings_path.name}.lock"
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    locked = False
    try:
        if sys.platform == "win32":
            import msvcrt

            deadline = time.monotonic() + _SETTINGS_LOCK_TIMEOUT_S
            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError as exc:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            f"Hết thời gian chờ khóa tệp cấu hình web: {settings_path}"
                        ) from exc
                    time.sleep(0.01)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
            locked = True
        yield
    finally:
        if locked:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def _replace_file(src: Path, dst: Path) -> None:
    if sys.platform != "win32":
        os.replace(src, dst)
        return
    for attempt in range(8):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32) or attempt == 7:
                raise
            time.sleep(0.01)


class JsonMachineSettings:
    """Durable, thread-safe, cross-process atomic JSON machine settings store compatible with QSettings protocols."""

    def __init__(
        self,
        path: Path,
        *,
        legacy_reader: Callable[[], Mapping[str, str]] | None = None,
    ) -> None:
        self.path = Path(path).expanduser().resolve()
        self._lock = threading.RLock()
        self._values: dict[str, str] = {}
        self._has_disk_file: bool = False
        self.migrated_from_legacy: bool = False
        self._load(legacy_reader)

    def _read_disk_settings(self) -> dict[str, str]:
        raw_text = ""
        attempts = 5 if sys.platform == "win32" else 1
        for attempt in range(attempts):
            try:
                raw_text = self.path.read_text(encoding="utf-8")
                break
            except PermissionError as exc:
                if (
                    exc.errno != 13 and getattr(exc, "winerror", None) not in (5, 32)
                ) or attempt == attempts - 1:
                    raise
                time.sleep(0.005)
        parsed: object = json.loads(raw_text)
        if not is_dict(parsed):
            raise ValueError(f"Tệp cấu hình web không hợp lệ: {self.path}")
        settings_obj = parsed.get("settings")
        if not is_dict(settings_obj):
            raise ValueError(f"Tệp cấu hình web thiếu mục 'settings': {self.path}")
        loaded: dict[str, str] = {}
        raw_items: list[tuple[object, object]] = list(settings_obj.items())
        for key, val in raw_items:
            if not isinstance(key, str) or not isinstance(val, str):
                continue
            try:
                safe_key = _assert_safe_setting_key(key)
            except ValueError:
                continue
            loaded[safe_key] = val
        return loaded

    def _load(self, legacy_reader: Callable[[], Mapping[str, str]] | None) -> None:
        if self.path.is_file():
            self._values = self._read_disk_settings()
            self._has_disk_file = True
            return

        if legacy_reader is not None:
            try:
                legacy_items: Mapping[str, str] = legacy_reader()
            except OSError:
                legacy_items = {}
            imported: dict[str, str] = {}
            for key, val in legacy_items.items():
                if key in ALLOWED_MACHINE_KEYS:
                    imported[key] = str(val)
            if imported:
                self._values = imported
                self.migrated_from_legacy = True

    def _persist_values_locked(self, values: Mapping[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "settings": dict(sorted(values.items())),
        }
        encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent),
            prefix=f".{self.path.name}.",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        fd_handed_off = False
        try:
            with os.fdopen(fd, "wb") as handle:
                fd_handed_off = True
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            _replace_file(tmp_path, self.path)
        except BaseException:
            if not fd_handed_off:
                try:
                    os.close(fd)
                except OSError:
                    pass
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def _apply_mutation(
        self,
        updates: Mapping[str, str],
        removals: tuple[str, ...],
        *,
        skip_if_unchanged: bool = False,
    ) -> None:
        with self._lock:
            if skip_if_unchanged and not self.path.is_file():
                if self._has_disk_file:
                    self._values = {}
                    return
                if not any(key in self._values for key in removals) and not updates:
                    return
            with _settings_file_lock(self.path):
                if self.path.is_file():
                    base_values = self._read_disk_settings()
                    file_present = True
                elif self._has_disk_file:
                    base_values = {}
                    file_present = False
                else:
                    base_values = dict(self._values)
                    file_present = False

                candidate = dict(base_values)
                for key in removals:
                    candidate.pop(key, None)
                candidate.update(updates)

                if skip_if_unchanged and candidate == base_values:
                    self._values = base_values
                    if file_present:
                        self._has_disk_file = True
                    return

                self._persist_values_locked(candidate)
                self._values = candidate
                self._has_disk_file = True

    def value(self, key: str, defaultValue: Any = None, /) -> Any:
        with self._lock:
            return self._values.get(key, defaultValue)

    def contains(self, key: str, /) -> bool:
        with self._lock:
            return key in self._values

    def setValue(self, key: str, value: Any, /) -> None:
        safe_key = _assert_safe_setting_key(key)
        text = "" if value is None else str(value)
        self._apply_mutation({safe_key: text}, ())

    def remove(self, key: str, /) -> None:
        self._apply_mutation({}, (key,), skip_if_unchanged=True)

    def set_many(
        self,
        updates: Mapping[str, Any],
        *,
        removals: Iterable[str] = (),
    ) -> None:
        cleaned_updates = {
            _assert_safe_setting_key(k): ("" if v is None else str(v))
            for k, v in updates.items()
        }
        removal_keys = tuple(removals)
        self._apply_mutation(cleaned_updates, removal_keys)

    def snapshot(self) -> dict[str, str]:
        with self._lock:
            return dict(self._values)


def update_machine_settings(
    machine: MachineSettings,
    updates: Mapping[str, str],
    *,
    removals: Iterable[str] = (),
) -> None:
    """Persist multiple keys atomically when backed by JsonMachineSettings, else via setValue."""
    for key in updates:
        _assert_safe_setting_key(key)
    set_many = getattr(machine, "set_many", None)
    if callable(set_many):
        set_many(updates, removals=removals)
        return
    set_value = getattr(machine, "setValue", None)
    if not callable(set_value):
        raise TypeError("Đối tượng cấu hình máy hiện tại không hỗ trợ lưu thay đổi.")
    remove_fn = getattr(machine, "remove", None)
    for key in removals:
        if callable(remove_fn):
            remove_fn(key)
    for key, val in updates.items():
        set_value(key, val)


class MachineDefaults:
    """Read and write Quick global defaults (`quick/*`) from MachineSettings."""

    def __init__(self, machine: MachineSettings) -> None:
        self._machine = machine

    def setting(self, name: str, default: str = "") -> str:
        raw = self._machine.value(f"quick/{name}", default)
        return str(raw) if raw is not None else default

    def set_setting(self, name: str, value: str) -> None:
        update_machine_settings(self._machine, {f"quick/{name}": value})

    def quick_initial_settings(self) -> dict[str, str]:
        return {key: self.setting(key) for key in QUICK_DEFAULTS}


# ---------------------------------------------------------------------------
# Windows Documents folder resolution (pure Python + ctypes/winreg, no Qt)
# ---------------------------------------------------------------------------


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


# FOLDERID_Documents = {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
_FOLDERID_DOCUMENTS = _GUID(
    0xFDD39AD0,
    0x238F,
    0x46AF,
    (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7),
)


def _known_folder_documents_win32() -> Path | None:
    if sys.platform != "win32":
        return None
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        sh_get = shell32.SHGetKnownFolderPath
        sh_get.argtypes = [
            ctypes.POINTER(_GUID),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        sh_get.restype = ctypes.c_long
        co_free = ole32.CoTaskMemFree
        co_free.argtypes = [ctypes.c_void_p]
        co_free.restype = None

        path_ptr = ctypes.c_wchar_p()
        hr = sh_get(ctypes.byref(_FOLDERID_DOCUMENTS), 0, None, ctypes.byref(path_ptr))
        try:
            if hr == 0 and path_ptr.value:
                cleaned = path_ptr.value.strip()
                if cleaned:
                    return Path(cleaned)
        finally:
            if path_ptr.value is not None:
                co_free(path_ptr)
    except OSError:
        return None
    return None


def _registry_documents_win32(*, winreg_mod: Any | None = None) -> Path | None:
    reg = winreg_mod
    if reg is None:
        if sys.platform != "win32":
            return None
        try:
            import winreg as _winreg
        except ImportError:
            return None
        reg = _winreg

    hkey_current_user = getattr(reg, "HKEY_CURRENT_USER", None)
    key_read = getattr(reg, "KEY_READ", 0x20019)
    if hkey_current_user is None:
        return None

    for subkey in (
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
    ):
        try:
            with reg.OpenKey(hkey_current_user, subkey, 0, key_read) as handle:
                raw_val, _ = reg.QueryValueEx(handle, "Personal")
        except OSError:
            continue
        if isinstance(raw_val, str) and raw_val.strip():
            expanded = os.path.expandvars(raw_val.strip())
            if expanded:
                return Path(expanded)
    return None


def resolve_documents_dir(
    *,
    platform: str | None = None,
    known_folder_fn: Callable[[], Path | None] = _known_folder_documents_win32,
    registry_fn: Callable[[], Path | None] = _registry_documents_win32,
    home_fn: Callable[[], Path] = Path.home,
) -> Path:
    """Resolve user Documents directory, preserving Windows OneDrive/folder redirection without Qt."""
    effective_platform = sys.platform if platform is None else platform
    if effective_platform == "win32":
        known = known_folder_fn()
        if known is not None:
            return known
        from_reg = registry_fn()
        if from_reg is not None:
            return from_reg
    return home_fn() / "Documents"


def default_library_dir() -> Path:
    """Resolve the default StoryAudiobook library directory (`Documents/StoryAudiobook`)."""
    return resolve_documents_dir() / "StoryAudiobook"


def default_machine_settings(
    library_dir: Path | None = None,
    *,
    migrate_legacy: bool | None = None,
    legacy_reader: Callable[[], Mapping[str, str]] | None = None,
) -> JsonMachineSettings:
    """Open the durable web machine settings file (`<library>/web-settings.json`).

    When `--library` points to a custom isolated folder (different from `default_library_dir()`),
    automatic real-registry legacy migration stays disabled by default so isolated test/dev
    libraries never inherit host Windows QSettings unless `migrate_legacy=True` or `legacy_reader`
    is explicitly provided.
    """
    resolved_lib = (
        Path(library_dir).expanduser().resolve()
        if library_dir is not None
        else default_library_dir().expanduser().resolve()
    )
    settings_path = resolved_lib / WEB_SETTINGS_FILENAME

    if legacy_reader is not None:
        effective_reader: Callable[[], Mapping[str, str]] | None = legacy_reader
    else:
        env_disabled = os.environ.get(DISABLE_LEGACY_ENV, "").strip().lower() in {"1", "true", "yes"}
        if env_disabled:
            should_migrate = False
        elif migrate_legacy is not None:
            should_migrate = migrate_legacy
        else:
            should_migrate = resolved_lib == default_library_dir().expanduser().resolve()
        effective_reader = read_legacy_qsettings if should_migrate else None

    return JsonMachineSettings(settings_path, legacy_reader=effective_reader)


def _find_runtime_root(runtime_root: Path | None = None) -> Path:
    if runtime_root is not None:
        candidate = Path(runtime_root).expanduser().resolve()
        return candidate / "runtime" if (candidate / "runtime").is_dir() else candidate

    source_root = Path(__file__).resolve().parents[3]
    if (source_root / "runtime").is_dir():
        return source_root / "runtime"

    cwd_runtime = Path.cwd() / "runtime"
    if cwd_runtime.is_dir():
        return cwd_runtime

    return source_root / "runtime"


def installed_tts(engine: str, *, runtime_root: Path | None = None) -> dict[str, str]:
    """Detect local TTS runtime layout in repo or cwd `runtime/` without Qt."""
    runtime = _find_runtime_root(runtime_root)
    environment = "venv" if engine == "vieneu" else engine
    python_candidates = (
        runtime / environment / "Scripts" / "python.exe",
        runtime / environment / "bin" / "python",
    )
    python = next((p for p in python_candidates if p.is_file()), python_candidates[0])
    models = runtime / "models"
    if engine == "omnivoice":
        model: Path | None = models / "OmniVoice"
    elif engine == "espeak":
        espeak_primary = models / "eSpeakNG"
        espeak_alt = models / "eSpeak NG"
        model = espeak_primary if espeak_primary.is_dir() else (espeak_alt if espeak_alt.is_dir() else espeak_primary)
    elif engine == "supertonic":
        st_primary = models / "Supertonic3"
        st_alt = models / "supertonic-3"
        model = st_primary if st_primary.is_dir() else (st_alt if st_alt.is_dir() else st_primary)
    elif engine == "vieneu":
        repository = models / "models--pnnbao-ump--VieNeu-TTS-v3-Turbo"
        try:
            revision = (repository / "refs" / "main").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            revision = ""
        model = None
        if len(revision) == 40 and all(ch in "0123456789abcdef" for ch in revision):
            model = repository / "snapshots" / revision
    else:
        model = models / "Kokoro"
    model_exists = model is not None and model.is_dir()
    if engine == "espeak" and not python.is_file() and model_exists:
        host_python = Path(sys.executable)
        if host_python.is_file():
            python = host_python
    return {
        "python": str(python) if python.is_file() else "",
        "model": str(model) if model_exists and model is not None else "",
        "device": "cpu",
        "hf_cache": str(models) if engine == "vieneu" and models.is_dir() else "",
    }


class _EffectiveTtsMachineView:
    """Read-only MachineSettings adapter filling blank saved TTS fields from detected defaults."""

    def __init__(
        self,
        machine: MachineSettings,
        installed_tts_fn: Callable[[str], dict[str, str]],
    ) -> None:
        self._machine = machine
        self._installed_tts_fn = installed_tts_fn
        self._detected_cache: dict[str, dict[str, str]] = {}

    def _saved_engine(self) -> str:
        raw = str(self._machine.value("tts/engine", "vieneu") or "vieneu").strip()
        return raw if raw in TTS_ENGINES else "vieneu"

    def _detected(self, engine: str) -> dict[str, str]:
        cached = self._detected_cache.get(engine)
        if cached is not None:
            return cached
        raw = dict(self._installed_tts_fn(engine) or {})
        raw_device = str(raw.get("device", "cpu") or "cpu").strip()
        normalized = {
            "python": str(raw.get("python", "") or "").strip(),
            "model": str(raw.get("model", "") or "").strip(),
            "device": raw_device if raw_device in TTS_DEVICES else "cpu",
            "hf_cache": str(raw.get("hf_cache", "") or "").strip() if engine == "vieneu" else "",
        }
        self._detected_cache[engine] = normalized
        return normalized

    def _has_saved_profile_keys(self, engine: str) -> bool:
        prefix = f"tts/profiles/{engine}/"
        if self._machine.contains(f"{prefix}python") or self._machine.contains(f"{prefix}model"):
            return True
        if engine == self._saved_engine():
            if self._machine.contains("tts/python") or self._machine.contains("tts/model"):
                return True
        return False

    def _merged_field(self, engine: str, field: str, *, include_top_level: bool) -> str:
        saved_val = ""
        prof_key = f"tts/profiles/{engine}/{field}"
        if self._machine.contains(prof_key):
            raw = self._machine.value(prof_key, "")
            saved_val = str(raw if raw is not None else "").strip()
        if include_top_level and self._machine.contains(f"tts/{field}"):
            raw_top = self._machine.value(f"tts/{field}", "")
            top_val = str(raw_top if raw_top is not None else "").strip()
            if top_val:
                saved_val = top_val

        detected = self._detected(engine)
        if field == "device":
            if saved_val in TTS_DEVICES:
                return saved_val
            return detected["device"]
        if field == "hf_cache":
            if engine != "vieneu":
                return ""
            return saved_val or detected["hf_cache"]
        return saved_val or detected[field]

    def _parse_tts_field_key(self, key: str) -> tuple[str, str, bool] | None:
        parts = key.split("/")
        if len(parts) == 2 and parts[0] == "tts" and parts[1] in TTS_PROFILE_FIELDS:
            return self._saved_engine(), parts[1], True
        if (
            len(parts) == 4
            and parts[0] == "tts"
            and parts[1] == "profiles"
            and parts[2] in TTS_ENGINES
            and parts[3] in TTS_PROFILE_FIELDS
        ):
            eng = parts[2]
            return eng, parts[3], (eng == self._saved_engine())
        return None

    def contains(self, key: str, /) -> bool:
        if self._machine.contains(key):
            return True
        parsed = self._parse_tts_field_key(key)
        if parsed is None:
            return False
        engine, field, include_top = parsed
        if not self._has_saved_profile_keys(engine):
            return False
        return bool(self._merged_field(engine, field, include_top_level=include_top))

    def value(self, key: str, defaultValue: Any = None, /) -> Any:
        parsed = self._parse_tts_field_key(key)
        if parsed is None:
            return self._machine.value(key, defaultValue)
        engine, field, include_top = parsed
        if not self._has_saved_profile_keys(engine):
            return self._machine.value(key, defaultValue)
        merged = self._merged_field(engine, field, include_top_level=include_top)
        if merged:
            return merged
        if self._machine.contains(key):
            return self._machine.value(key, defaultValue)
        return defaultValue


def resolve_web_effective_tts(
    machine: MachineSettings,
    installed_tts_fn: Callable[[str], dict[str, str]] = installed_tts,
    *,
    omni_voice_dir: Path | None = None,
) -> tuple[str, dict[str, str], bool]:
    """Resolve effective TTS engine and profile, filling blank saved paths from detected defaults."""
    view = _EffectiveTtsMachineView(machine, installed_tts_fn)
    return resolve_effective_tts(
        view,
        installed_tts_fn,
        omni_voice_dir=omni_voice_dir,
    )


def resolve_tts_config(
    machine: MachineSettings,
    installed_tts_fn: Callable[[str], dict[str, str]] = installed_tts,
    *,
    omni_voice_dir: Path | None = None,
) -> TtsConfig:
    """Build TtsConfig using the effective saved or auto-detected TTS profile."""
    engine, profile, _ = resolve_web_effective_tts(
        machine,
        installed_tts_fn,
        omni_voice_dir=omni_voice_dir,
    )
    return build_tts_config_from_profile(
        engine,
        profile,
        omni_voice_dir=omni_voice_dir,
    )


def evaluate_web_readiness(
    source: SettingsReader,
    machine: MachineSettings,
    installed_tts_fn: Callable[[str], dict[str, str]] = installed_tts,
    *,
    omni_voice_dir: Path | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> ReadinessReport:
    view = _EffectiveTtsMachineView(machine, installed_tts_fn)
    return evaluate_readiness(
        source,
        view,
        installed_tts_fn,
        omni_voice_dir=omni_voice_dir,
        which_fn=which_fn,
    )


def serialize_readiness(report: ReadinessReport) -> dict[str, Any]:
    """Serialize readiness without exposing local paths or secrets to the browser."""
    components: list[dict[str, str]] = [
        localize_readiness_component(item) for item in report.components
    ]
    return {
        "all_configured": report.all_configured,
        "all_verified": report.all_verified,
        "summary": localize_readiness_summary(report),
        "tts_engine": report.tts_engine,
        "auto_detected_tts": report.auto_detected_tts,
        "primary_missing_section": readiness_section_label(report.primary_missing_section()),
        "components": components,
        "setup_note": t(
            "Mở mục Cài đặt trên giao diện web này để thiết lập kết nối AI, khóa API, "
            "thư mục bộ giọng đọc offline và kiểm tra FFmpeg."
        ),
    }
