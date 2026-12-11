"""Local offline TTS subprocess client."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import tempfile
import threading
import time
from typing import Any, cast

from ..errors import PausedError
from ..json_types import is_dict, is_list
from . import espeak_japanese, omni_presets, supertonic_spec, tts_worker

_ENGINES = ("vieneu", "kokoro", "omnivoice", "espeak", "supertonic")
_DEVICES = ("cpu", "cuda")
_OMNI_MAX_BATCH_CLIPS = 8
_SMALL_FILE_LIMIT = 1_048_576
_SAMPLE_WINDOW = 65_536
_IGNORED_DIRS = {"__pycache__", ".git"}
_LANG_TAG_RE = re.compile(r"[a-z]{2,8}(?:-[a-z0-9]{1,8})*")


def _parse_cached_supported_languages(raw: object) -> tuple[str, ...]:
    """Validate and deduplicate explicit BCP-47-like tags in worker or cache metadata."""
    if not isinstance(raw, (list, tuple)):
        raise ValueError("supported_languages must be a list or tuple of language codes")
    items = cast(Sequence[object], raw)
    cleaned: list[str] = []
    seen: set[str] = set()
    for entry in items:
        if not isinstance(entry, str) or any(ord(ch) < 32 or ord(ch) == 127 for ch in entry):
            raise ValueError("Each supported_languages entry must be a valid language string")
        norm = entry.strip().replace("_", "-").lower()
        if not norm or not _LANG_TAG_RE.fullmatch(norm):
            raise ValueError(f"Invalid language code in supported_languages: {entry!r}")
        if norm not in seen:
            seen.add(norm)
            cleaned.append(norm)
    if not cleaned:
        raise ValueError("supported_languages must be a non-empty list of language codes")
    return tuple(cleaned)


def _sample_supported_languages(sample: Any) -> tuple[str, ...]:
    """Return effective supported language tags from an OmniSample (or legacy language fallback)."""
    raw = getattr(sample, "supported_languages", ())
    if raw:
        return tuple(raw)
    lang = getattr(sample, "language", "")
    return (lang,) if isinstance(lang, str) and lang else ()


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


@dataclass(frozen=True)
class TtsConfig:
    """Validated offline TTS engine configuration."""

    engine: str
    python: Path
    model: Path
    device: str = "cpu"
    hf_cache: Path | None = None
    voice_dir: Path | None = None

    def __post_init__(self) -> None:
        if self.engine not in _ENGINES:
            raise ValueError(f"Unsupported TTS engine {self.engine!r}; expected one of {_ENGINES}")
        if self.device not in _DEVICES:
            raise ValueError(f"Unsupported TTS device {self.device!r}; expected one of {_DEVICES}")
        if not self.python:
            raise ValueError("python must be an existing interpreter file")
        # A venv interpreter can be a symlink to the base Python on Unix.
        python_path = Path(self.python).expanduser().absolute()
        if not python_path.is_file():
            raise ValueError(f"python interpreter does not exist: {python_path}")
        if not self.model:
            raise ValueError("model must be an existing local directory")
        model_path = Path(self.model).expanduser().resolve()
        if not model_path.is_dir():
            raise ValueError(f"model directory does not exist: {model_path}")

        cache_path: Path | None = None
        if self.hf_cache is not None:
            cache_path = Path(self.hf_cache).expanduser().resolve()
            if not cache_path.is_dir():
                raise ValueError(f"hf_cache directory does not exist: {cache_path}")
        elif self.engine == "vieneu":
            raise ValueError("hf_cache is required for VieNeu")
        if self.engine == "omnivoice":
            if self.voice_dir is None:
                raise ValueError("OmniVoice cần thư mục lưu giọng.")
            voice_dir = self.voice_dir.expanduser().resolve()
            if voice_dir.is_relative_to(model_path) or (voice_dir.exists() and not voice_dir.is_dir()):
                raise ValueError("Chọn thư mục lưu giọng OmniVoice nằm ngoài snapshot model.")
            object.__setattr__(self, "voice_dir", voice_dir)

        object.__setattr__(self, "python", python_path)
        object.__setattr__(self, "model", model_path)
        object.__setattr__(self, "hf_cache", cache_path)


@dataclass(frozen=True)
class Voice:
    """Authoritative voice catalog entry exposed by a loaded local model."""

    id: str
    label: str
    language: str
    description: str = ""
    sample_text: str = ""
    preview: Path | None = None
    base_voice_id: str = ""
    emotion: str = ""
    audio_revision: str = ""
    supported_languages: tuple[str, ...] = ()

    def supports_language(self, language: str) -> bool:
        """Return True when this voice is eligible for *language*."""
        if not language or not language.strip():
            return False
        if self.supported_languages:
            return any(_language_matches(tag, language) for tag in self.supported_languages)
        return _language_matches(self.language, language)


def is_base_voice(voice: Voice) -> bool:
    """Return True for selectable neutral/base voices (excluding internal emotion variants)."""
    return not voice.base_voice_id and not voice.emotion


def base_voices(voices: Sequence[Voice]) -> list[Voice]:
    """Filter a catalog down to selectable neutral/base voices."""
    return [voice for voice in voices if is_base_voice(voice)]


def worker_path(path: Path | str | None = None) -> Path:
    """Resolve tts_worker.py via explicit file/directory path or __file__ sibling."""
    if path is not None:
        candidate = Path(path).expanduser()
        if candidate.is_dir():
            candidate = candidate / "tts_worker.py"
        if candidate.is_file():
            return candidate.resolve()
        raise ValueError(f"TTS worker script not found: {candidate}")

    sibling = Path(__file__).resolve().with_name("tts_worker.py")
    if sibling.is_file():
        return sibling

    raise FileNotFoundError(f"tts_worker.py not found next to {__file__}")


def model_identity(config: object) -> str:
    """Return a durable catalog/weights identity without hashing multi-gigabyte weight files in full."""
    if not isinstance(config, TtsConfig):
        raise ValueError("config must be a TtsConfig")
    files: list[tuple[str, Path]] = []
    for root, dirnames, filenames in os.walk(config.model):
        dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS
                             and not (config.engine == "omnivoice" and d == ".cache"))
        root_path = Path(root)
        for name in sorted(filenames):
            if name.endswith(".tmp"):
                continue
            full = root_path / name
            if full.is_file():
                files.append((full.relative_to(config.model).as_posix(), full))
    if not files:
        raise ValueError(f"Model directory contains no files: {config.model}")
    files.sort(key=lambda item: item[0])

    hasher = hashlib.sha256()
    hasher.update(config.engine.encode("utf-8"))
    hasher.update(b"\0")
    for rel, full in files:
        size = full.stat().st_size
        hasher.update(f"{rel}\0{size}\0".encode("utf-8"))
        with full.open("rb") as fh:
            if size <= _SMALL_FILE_LIMIT:
                while chunk := fh.read(_SAMPLE_WINDOW):
                    hasher.update(chunk)
            else:
                hasher.update(fh.read(_SAMPLE_WINDOW))
                mid = max(0, (size // 2) - (_SAMPLE_WINDOW // 2))
                fh.seek(mid)
                hasher.update(fh.read(_SAMPLE_WINDOW))
                fh.seek(max(0, size - _SAMPLE_WINDOW))
                hasher.update(fh.read(_SAMPLE_WINDOW))
    return f"{config.engine}:{hasher.hexdigest()[:24]}"


def parse_voice_metadata(item: Any) -> Voice:
    """Validate and construct a Voice entry from worker or cache metadata."""
    if not is_dict(item):
        raise RuntimeError("TTS worker returned malformed voice metadata")
    vid, label, lang = (item.get(key) for key in ("id", "label", "language"))
    if (not isinstance(vid, str) or not vid.strip() or not isinstance(label, str) or not label.strip()
            or not isinstance(lang, str) or not lang.strip()):
        raise RuntimeError("TTS worker returned incomplete voice metadata")
    description, sample_text, preview = (item.get(key, "") for key in ("description", "sample_text", "preview"))
    if not all(isinstance(value, str) for value in (description, sample_text, preview)):
        raise RuntimeError("TTS worker returned malformed voice sample metadata")
    base_voice_id, emotion = (item.get(key, "") for key in ("base_voice_id", "emotion"))
    if (not isinstance(base_voice_id, str) or not isinstance(emotion, str)
            or base_voice_id != base_voice_id.strip()
            or bool(base_voice_id) != bool(emotion)
            or (emotion and emotion not in ("neutral", "angry", "sad", "happy"))
            or (base_voice_id and base_voice_id == vid.strip())):
        raise RuntimeError("TTS worker returned malformed voice emotion metadata")
    audio_revision = item.get("audio_revision", "")
    if (not isinstance(audio_revision, str)
            or audio_revision != audio_revision.strip()
            or len(audio_revision) > 64):
        raise RuntimeError("TTS worker returned malformed voice revision metadata")
    if "supported_languages" in item:
        try:
            supported_languages = _parse_cached_supported_languages(item["supported_languages"])
        except ValueError as exc:
            raise RuntimeError("TTS worker returned malformed voice language metadata") from exc
    else:
        supported_languages = ()
    return Voice(
        id=vid.strip(),
        label=label.strip(),
        language=lang.strip(),
        description=description.strip(),
        sample_text=sample_text.strip(),
        preview=Path(preview) if preview.strip() else None,
        base_voice_id=base_voice_id,
        emotion=emotion,
        audio_revision=audio_revision,
        supported_languages=supported_languages,
    )


class TtsSession:
    """Persistent offline TTS worker session."""

    def __init__(
        self,
        config: object,
        *,
        timeout: float = 300.0,
        pause: Callable[[], bool] | None = None,
    ) -> None:
        if not isinstance(config, TtsConfig):
            raise ValueError("config must be a TtsConfig")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.config = config
        self.timeout = float(timeout)
        self._pause = pause
        self._process: subprocess.Popen[str] | None = None
        self._responses: queue.Queue[str | None] = queue.Queue()
        self._errors: deque[str] = deque(maxlen=40)
        self._threads: list[threading.Thread] = []
        self._voices: list[Voice] = []
        self._voice_map: dict[str, Voice] = {}
        self._supports_voices_refresh: bool = False

        if self._is_paused(None):
            raise PausedError("Đã tạm dừng bộ đọc cục bộ.")

        script = worker_path()
        env = os.environ.copy()
        env.update(
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            HF_DATASETS_OFFLINE="1",
            PYTHONIOENCODING="utf-8",
            PYTHONUNBUFFERED="1",
        )
        if config.hf_cache is not None:
            env["HF_HUB_CACHE"] = str(config.hf_cache)

        command = [str(config.python), "-u", str(script)]
        self._process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
            start_new_session=(os.name == "posix"),
            creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
        )
        self._start_readers()
        try:
            loaded = self._request(
                "load",
                engine=config.engine,
                model_path=str(config.model),
                device=config.device,
                hf_cache=str(config.hf_cache) if config.hf_cache is not None else None,
                **({"voice_dir": str(config.voice_dir)} if config.engine == "omnivoice" else {}),
            )
            if self._is_paused(None):
                raise PausedError("Đã tạm dừng bộ đọc cục bộ.")
            raw_voices = loaded.get("voices") if is_dict(loaded) else None
            if not is_list(raw_voices) or (not raw_voices and config.engine != "omnivoice"):
                raise RuntimeError("TTS worker returned an empty or invalid voice catalog")
            parsed = [self._parse_voice(item) for item in raw_voices]
            self._voices = parsed
            self._voice_map = {voice.id: voice for voice in parsed}
            self._supports_voices_refresh = bool(
                is_dict(loaded) and loaded.get("supports_voices_refresh") is True
            )
        except BaseException:
            self._terminate_process()
            raise

    @staticmethod
    def _parse_voice(item: Any) -> Voice:
        return parse_voice_metadata(item)

    def _start_readers(self) -> None:
        proc = self._process
        assert proc is not None and proc.stdout is not None and proc.stderr is not None

        def read_stdout() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    self._responses.put(line)
            except (OSError, ValueError):
                pass
            finally:
                self._responses.put(None)

        def read_stderr() -> None:
            assert proc.stderr is not None
            try:
                while chunk := proc.stderr.read(4096):
                    self._errors.append(chunk)
            except (OSError, ValueError):
                pass

        for target in (read_stdout, read_stderr):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self._threads.append(thread)

    def _is_paused(self, pause: Callable[[], bool] | None) -> bool:
        active = pause if pause is not None else getattr(self, "_pause", None)
        return bool(active is not None and active())

    def _command_timeout(self, command: str, args: dict[str, Any]) -> float:
        base = self.timeout
        if (
            command == "synthesize_batch"
            and self.config.engine == "omnivoice"
            and self.config.device == "cpu"
        ):
            clips = args.get("clips")
            if is_list(clips) and len(clips) > 1:
                return base * min(len(clips), _OMNI_MAX_BATCH_CLIPS)
        return base

    def _request(self, command: str, **args: Any) -> Any:
        return self._send_request(command, args, pause=None)

    def _send_request(
        self,
        command: str,
        args: dict[str, Any],
        *,
        pause: Callable[[], bool] | None,
    ) -> Any:
        proc = self._process
        if proc is None or proc.poll() is not None or proc.stdin is None:
            raise RuntimeError("TTS worker process is not running")
        if self._is_paused(pause):
            self._terminate_process()
            raise PausedError("Đã tạm dừng bộ đọc cục bộ.")
        payload = json.dumps({"command": command, **args}, ensure_ascii=False) + "\n"
        try:
            proc.stdin.write(payload)
            proc.stdin.flush()
        except OSError as exc:
            self._terminate_process()
            if self._is_paused(pause):
                raise PausedError("Đã tạm dừng bộ đọc cục bộ.") from exc
            raise RuntimeError("Failed to write to TTS worker") from exc

        command_timeout = self._command_timeout(command, args)
        deadline = time.monotonic() + command_timeout
        while True:
            if self._is_paused(pause):
                self._terminate_process()
                raise PausedError("Đã tạm dừng bộ đọc cục bộ.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._terminate_process()
                raise TimeoutError(f"TTS worker timed out after {command_timeout:.1f}s")
            try:
                line = self._responses.get(timeout=min(0.05, remaining))
                break
            except queue.Empty:
                continue

        if line is None:
            self._terminate_process()
            if self._is_paused(pause):
                raise PausedError("Đã tạm dừng bộ đọc cục bộ.")
            stderr_tail = "".join(self._errors)[-4000:].strip()
            detail = f": {stderr_tail}" if stderr_tail else ""
            raise RuntimeError(f"TTS worker exited unexpectedly{detail}")

        try:
            response: Any = json.loads(line)
        except (TypeError, ValueError) as exc:
            self._terminate_process()
            raise RuntimeError("TTS worker returned invalid JSON") from exc

        if not is_dict(response) or not isinstance(response.get("ok"), bool):
            self._terminate_process()
            raise RuntimeError("TTS worker returned malformed reply")

        if not response["ok"]:
            message = response.get("error")
            text = message if isinstance(message, str) and message else "TTS worker request failed"
            error = ValueError(text) if response.get("error_type") == "ValueError" else RuntimeError(text)
            if is_dict(response.get('audio_diagnostics')):
                setattr(error, '_tts_diagnostics', response['audio_diagnostics'])
            raise error
        return response.get("result")

    def _refresh_omni_voices(self) -> None:
        raw_voices = self._request("voices")
        if not is_list(raw_voices):
            raise RuntimeError("TTS worker returned an empty or invalid voice catalog")
        parsed = [self._parse_voice(item) for item in raw_voices]
        self._voices = parsed
        self._voice_map = {voice.id: voice for voice in parsed}

    def voices(self, language: str | None = None) -> list[Voice]:
        if self._process is None or self._process.poll() is not None:
            raise RuntimeError("TTS session is closed")
        if self.config.engine == "omnivoice" and getattr(self, "_supports_voices_refresh", False):
            self._refresh_omni_voices()
        if language is not None:
            return [voice for voice in self._voices if voice.supports_language(language)]
        return list(self._voices)

    def create_voice(self, label: str, language: str, text: str, *, instruct: str = "",
                     reference: str = "", base_voice_id: str = "", emotion: str = "",
                     supported_languages: Sequence[str] | None = None) -> tuple[Voice, Path]:
        extra: dict[str, Any] = (
            {"base_voice_id": base_voice_id, "emotion": emotion}
            if base_voice_id != "" or emotion != ""
            else {}
        )
        if supported_languages is not None:
            extra["supported_languages"] = list(omni_presets.normalize_supported_languages(supported_languages))
        result = self._request("create_voice", label=label, language=language, text=text,
                               instruct=instruct, reference=reference, **extra)
        voice = self._parse_voice(result["voice"])
        preview = Path(result["preview"])
        if not preview.is_file():
            raise RuntimeError("OmniVoice không tạo được tệp WAV mẫu.")
        self._voices.append(voice)
        self._voice_map[voice.id] = voice
        return voice, preview

    def _speech_request(
        self,
        text: object,
        voice_id: object,
        language: object,
        output: Path,
        *,
        _refreshed: bool = False,
    ) -> dict[str, str]:
        if self._process is None or self._process.poll() is not None:
            raise RuntimeError("TTS session is closed")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string")
        if not isinstance(voice_id, str) or not voice_id.strip():
            raise ValueError("voice_id must be a non-empty string")
        if not isinstance(language, str) or not language.strip():
            raise ValueError("language must be a non-empty string")
        clean_id = voice_id.strip()
        voice = self._voice_map.get(clean_id)
        if (
            self.config.engine == "omnivoice"
            and getattr(self, "_supports_voices_refresh", False)
            and not _refreshed
            and (voice is None or not voice.supports_language(language))
        ):
            self._refresh_omni_voices()
            voice = self._voice_map.get(clean_id)
        if voice is None:
            raise ValueError(f"Unknown voice_id {clean_id!r} for loaded {self.config.engine} model")
        if not voice.supports_language(language):
            supported_desc = voice.supported_languages or voice.language
            raise ValueError(
                f"Voice {clean_id!r} supports {supported_desc!r}, incompatible with {language!r}"
            )
        if not output:
            raise ValueError("output must be a valid WAV path")
        output_path = Path(output).expanduser().resolve()
        if output_path.exists() and output_path.is_dir():
            raise ValueError(f"output must not be a directory: {output_path}")

        clean_language = language.strip()
        prepared_text = text
        if self.config.engine == "espeak" and voice.supports_language("ja"):
            prepared_text = espeak_japanese.prepare_espeak_japanese_text(text)

        return dict(text=prepared_text, voice_id=clean_id, language=clean_language, output_path=str(output_path))

    def synthesize(
        self,
        text: str,
        voice_id: str,
        language: str,
        output: Path,
        *,
        pause: Callable[[], bool] | None = None,
    ) -> None:
        request = self._speech_request(text, voice_id, language, output)
        if pause is not None:
            self._send_request('synthesize', request, pause=pause)
        else:
            self._request('synthesize', **request)
        output_path = Path(request['output_path'])
        if not output_path.is_file() or output_path.stat().st_size == 0:
            raise RuntimeError(f"TTS worker did not produce WAV output at {output_path}")

    def synthesize_batch(
        self,
        clips: list[tuple[str, str, str, Path]],
        *,
        pause: Callable[[], bool] | None = None,
    ) -> None:
        if self.config.engine != 'omnivoice' or not 1 <= len(clips) <= _OMNI_MAX_BATCH_CLIPS:
            raise ValueError('OmniVoice batch must contain 1 to 8 clips')
        refreshed = False
        if getattr(self, "_supports_voices_refresh", False):
            for _, vid, lang, _ in clips:
                cached_voice = self._voice_map.get(vid.strip()) if vid else None
                if cached_voice is None or not cached_voice.supports_language(lang):
                    self._refresh_omni_voices()
                    refreshed = True
                    break
        requests = [self._speech_request(*clip, _refreshed=refreshed) for clip in clips]
        if len({item['output_path'] for item in requests}) != len(requests):
            raise ValueError('Batch output paths must be distinct')
        if pause is not None:
            self._send_request('synthesize_batch', {'clips': requests}, pause=pause)
        else:
            self._request('synthesize_batch', clips=requests)
        for item in requests:
            output = Path(item['output_path'])
            if not output.is_file() or output.stat().st_size == 0:
                raise RuntimeError('TTS worker did not produce a batch WAV output')

    def _terminate_process(self) -> None:
        proc = self._process
        if proc is None:
            return
        try:
            if proc.poll() is None:
                if os.name == "nt":
                    try:
                        res = subprocess.run(
                            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                            capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                            timeout=5,
                        )
                        if res.returncode != 0 and proc.poll() is None:
                            proc.kill()
                    except (OSError, subprocess.TimeoutExpired):
                        proc.kill()
                else:
                    killpg = getattr(os, "killpg", None)
                    sigkill = getattr(signal, "SIGKILL", None)
                    if killpg is not None and sigkill is not None:
                        try:
                            killpg(proc.pid, sigkill)
                        except (ProcessLookupError, OSError):
                            proc.kill()
                    else:
                        proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
        finally:
            for thread in self._threads:
                thread.join(timeout=2)
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass
            self._threads.clear()
            self._process = None

    def close(self) -> None:
        proc = self._process
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None and not self._is_paused(None):
                try:
                    proc.stdin.write('{"command":"close"}\n')
                    proc.stdin.flush()
                    proc.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        finally:
            self._terminate_process()

    def __enter__(self) -> TtsSession:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


_CACHE_VERSION = 1
_CACHE_LIMIT = 20
_CACHE_LOCK = threading.Lock()
_DIGEST_WAV_SAMPLE_BYTES = 4096


def _site_packages_dirs(python_path: Path | None) -> list[Path]:
    """Return existing site-packages directories adjacent to a Python executable without spawning it."""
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


def _vieneu_featured_rank(entry: dict[str, Any]) -> int | None:
    raw = entry.get("featured")
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        rank = int(raw)
    except (TypeError, ValueError):
        return None
    return rank if rank > 0 else None


def _read_vieneu_presets_manifest(manifest_path: Path, target: dict[str, tuple[str, int | None]]) -> bool:
    if not manifest_path.is_file():
        return False
    try:
        raw: Any = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not is_dict(raw):
        return False
    presets = raw.get("presets")
    if not is_dict(presets):
        return False
    loaded_any = False
    for raw_name, entry in presets.items():
        if not isinstance(raw_name, str) or not raw_name.strip() or not is_dict(entry):
            continue
        clean_id = raw_name.strip()
        raw_desc = entry.get("description", "")
        desc = raw_desc.strip() if isinstance(raw_desc, str) else ""
        featured = _vieneu_featured_rank(entry)
        target[clean_id] = (desc, featured)
        loaded_any = True
    return loaded_any


def list_vieneu_voices(
    python: Path | None,
    model: Path | None,
    language: str | None = None,
) -> list[Voice] | None:
    """Discover VieNeu v3 Turbo preset voices from local manifests without loading models or spawning Python."""
    merged: dict[str, tuple[str, int | None]] = {}
    found_manifest = False

    if python is not None:
        for site_dir in _site_packages_dirs(python):
            builtin_manifest = site_dir / "vieneu" / "assets" / "voices_v3_turbo.json"
            if _read_vieneu_presets_manifest(builtin_manifest, merged):
                found_manifest = True
                break

    if model is not None:
        try:
            model_dir = model.expanduser()
            if model_dir.is_dir():
                if _read_vieneu_presets_manifest(model_dir / "voices_v3_turbo.json", merged):
                    found_manifest = True
        except OSError:
            pass

    if not found_manifest or not merged:
        return None

    ordered = sorted(
        merged.items(),
        key=lambda kv: (kv[1][1] is None, kv[1][1] or 0),
    )
    voices: list[Voice] = []
    for voice_id, (desc, featured) in ordered:
        base_label = f"{voice_id} — {desc}" if desc else voice_id
        label = f"⭐ {base_label}" if featured is not None else base_label
        voices.append(
            Voice(
                id=voice_id,
                label=label,
                language="vi",
                description=desc,
            )
        )
    if language is not None:
        return [voice for voice in voices if voice.supports_language(language)]
    return voices


def list_kokoro_voices(model: Path | None, language: str | None = None) -> list[Voice] | None:
    """Discover Kokoro voices from ONNX metadata/voices.json or native voices/*.pt without loading models."""
    if model is None:
        return None
    try:
        model_dir = model.expanduser()
        if not model_dir.is_dir():
            return None
        raw_voices = tts_worker.discover_kokoro_voices(model_dir)
    except (OSError, ValueError):
        return None
    parsed: list[Voice] = []
    for item in raw_voices:
        try:
            parsed.append(parse_voice_metadata(item))
        except (RuntimeError, ValueError):
            return None
    if language is not None:
        return [voice for voice in parsed if voice.supports_language(language)]
    return parsed


def list_omnivoice_voices(voice_dir: Path | None, language: str | None = None) -> list[Voice]:
    """Read saved OmniVoice base voices and emotion samples from disk without loading the model."""
    resolved = voice_dir.expanduser().resolve() if voice_dir is not None else None
    samples = omni_presets.read_omni_samples(resolved)
    base_supported: dict[str, tuple[str, ...]] = {}
    for sample in samples:
        if not sample.base_voice_id and not sample.emotion:
            sup = _sample_supported_languages(sample)
            if sup:
                base_supported[sample.id] = sup
    registered: list[Voice] = []
    for sample in samples:
        sup = _sample_supported_languages(sample)
        if not sup and sample.base_voice_id:
            sup = base_supported.get(sample.base_voice_id, ())
        registered.append(
            Voice(
                id=sample.id,
                label=sample.label,
                language=sample.language,
                description=sample.description,
                sample_text=sample.sample_text,
                preview=sample.preview,
                base_voice_id=sample.base_voice_id,
                emotion=sample.emotion,
                audio_revision=sample.audio_revision,
                supported_languages=sup,
            )
        )
    if language is not None:
        return [voice for voice in registered if voice.supports_language(language)]
    return registered


def list_espeak_voices(model: Path | None, language: str | None = None) -> list[Voice] | None:
    """Discover built-in eSpeak NG formant voices backed by actual locale/dict files without spawning a worker."""
    if model is None:
        return None
    try:
        model_dir = model.expanduser()
        if not model_dir.is_dir():
            return None
        raw_voices = tts_worker.discover_espeak_voices(model_dir)
    except (OSError, ValueError):
        return None
    parsed: list[Voice] = []
    for item in raw_voices:
        try:
            parsed.append(parse_voice_metadata(item))
        except (RuntimeError, ValueError):
            return None
    if language is not None:
        return [voice for voice in parsed if voice.supports_language(language)]
    return parsed


def list_supertonic_voices(model: Path | None, language: str | None = None) -> list[Voice] | None:
    """Discover official stock English presets for Supertonic 3 ONNX without loading weights."""
    if model is None:
        return None
    try:
        model_dir = model.expanduser()
        if not model_dir.is_dir():
            return None
        raw_voices = supertonic_spec.discover_supertonic_voices(model_dir)
    except (OSError, ValueError):
        return None
    parsed: list[Voice] = []
    for item in raw_voices:
        try:
            parsed.append(parse_voice_metadata(item))
        except (RuntimeError, ValueError):
            return None
    if language is not None:
        return [voice for voice in parsed if voice.supports_language(language)]
    return parsed


def discover_voice_catalog(
    engine: str,
    *,
    python: Path | None = None,
    model: Path | None = None,
    voice_dir: Path | None = None,
    language: str | None = None,
) -> list[Voice] | None:
    """Lightweight, zero-subprocess voice metadata discovery for all supported TTS engines."""
    if engine == "omnivoice":
        return list_omnivoice_voices(voice_dir, language)
    if engine == "vieneu":
        return list_vieneu_voices(python, model, language)
    if engine == "kokoro":
        return list_kokoro_voices(model, language)
    if engine == "espeak":
        return list_espeak_voices(model, language)
    if engine == "supertonic":
        return list_supertonic_voices(model, language)
    raise ValueError(f"Unsupported TTS engine {engine!r}; expected one of {_ENGINES}")


def discover_config_voices(config: TtsConfig, language: str | None = None) -> list[Voice] | None:
    """Discover voice metadata for a validated TtsConfig without spawning a worker or loading weights."""
    return discover_voice_catalog(
        config.engine,
        python=config.python,
        model=config.model,
        voice_dir=config.voice_dir,
        language=language,
    )


def fast_voice_catalog(
    config: TtsConfig,
    language: str | None = None,
    *,
    cache_path: Path | None = None,
) -> list[Voice] | None:
    """Return voices via lightweight disk metadata discovery or disk catalog cache without spawning a worker."""
    discovered = discover_config_voices(config, language)
    if discovered is not None:
        return discovered
    return load_cached_voices(cache_path, config, language)


def _normalized_language(language: str) -> str:
    return language.strip().replace("_", "-").lower()


def _hash_sample_wav_edges(hasher: Any, label: str, path: Path) -> None:
    stat = path.stat()
    size = stat.st_size
    hasher.update(f"{label}\0{size}\0{stat.st_mtime_ns}\0".encode("utf-8"))
    with path.open("rb") as fh:
        if size <= _DIGEST_WAV_SAMPLE_BYTES * 2:
            while chunk := fh.read(_DIGEST_WAV_SAMPLE_BYTES):
                hasher.update(chunk)
        else:
            hasher.update(fh.read(_DIGEST_WAV_SAMPLE_BYTES))
            fh.seek(max(0, size - _DIGEST_WAV_SAMPLE_BYTES))
            hasher.update(fh.read(_DIGEST_WAV_SAMPLE_BYTES))


def _omni_voice_dir_digest(voice_dir: Path | None) -> str:
    if voice_dir is None or not voice_dir.is_dir():
        return "missing"
    resolved_root = voice_dir.expanduser().resolve()
    fs_digest = omni_presets.omni_voice_dir_digest(resolved_root)
    if fs_digest in ("missing", "unreadable"):
        return fs_digest
    hasher = hashlib.sha256()
    hasher.update(f"omni-digest-v2\0{fs_digest}\0".encode("utf-8"))
    try:
        samples = omni_presets.read_omni_samples(resolved_root)
    except OSError:
        return "unreadable"
    sampled_files: set[Path] = set()
    for sample in samples:
        preview = Path(sample.preview)
        try:
            resolved_preview = preview.resolve()
            rel_preview = resolved_preview.relative_to(resolved_root).as_posix()
        except (OSError, ValueError):
            resolved_preview = preview
            rel_preview = str(preview)
        sup_langs = ",".join(_sample_supported_languages(sample))
        hasher.update(
            (
                f"sample\0{sample.id}\0{sample.label}\0{sample.language}\0{sup_langs}\0"
                f"{sample.description}\0{sample.sample_text}\0"
                f"{sample.base_voice_id}\0{sample.emotion}\0{sample.audio_revision}\0{rel_preview}\0"
            ).encode("utf-8")
        )
        if resolved_preview not in sampled_files:
            sampled_files.add(resolved_preview)
            try:
                if resolved_preview.is_file():
                    _hash_sample_wav_edges(hasher, rel_preview, resolved_preview)
                else:
                    hasher.update(b"missing-preview\0")
            except OSError:
                hasher.update(b"unreadable-preview\0")
    return hasher.hexdigest()[:24]


def catalog_cache_key(config: TtsConfig) -> str:
    """Return a durable cache key incorporating model weights and OmniVoice custom voice files."""
    identity = model_identity(config)
    if config.engine == "omnivoice":
        return f"{identity}:voices={_omni_voice_dir_digest(config.voice_dir)}"
    return identity


def _serialize_voice(voice: Voice) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": voice.id,
        "label": voice.label,
        "language": voice.language,
        "description": voice.description,
        "sample_text": voice.sample_text,
        "preview": str(voice.preview) if voice.preview is not None else "",
        "base_voice_id": voice.base_voice_id,
        "emotion": voice.emotion,
    }
    if voice.audio_revision:
        payload["audio_revision"] = voice.audio_revision
    if voice.supported_languages:
        payload["supported_languages"] = list(voice.supported_languages)
    return payload


def _read_cache_entries(cache_path: Path) -> dict[str, dict[str, list[dict[str, Any]]]]:
    if not cache_path.is_file():
        return {}
    try:
        raw: Any = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not is_dict(raw) or raw.get("version") != _CACHE_VERSION:
        return {}
    entries_raw = raw.get("entries")
    if not is_dict(entries_raw):
        return {}
    clean: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for key, bucket in entries_raw.items():
        if not isinstance(key, str) or not is_dict(bucket):
            continue
        langs: dict[str, list[dict[str, Any]]] = {}
        for lang, items in bucket.items():
            if isinstance(lang, str) and is_list(items):
                langs[lang] = [item for item in items if is_dict(item)]
        if langs:
            clean[key] = langs
    return clean


def load_cached_voices(
    cache_path: Path | None,
    config: TtsConfig,
    language: str | None = None,
) -> list[Voice] | None:
    """Return cached Voice objects for (config, language) or all languages when language is None."""
    if cache_path is None:
        return None
    norm = _normalized_language(language) if language is not None else ""
    if language is not None and not norm:
        return None
    try:
        key = catalog_cache_key(config)
    except (OSError, ValueError):
        return None
    with _CACHE_LOCK:
        entries = _read_cache_entries(cache_path)
        bucket = entries.get(key)
        if not bucket:
            return None
        if language is not None:
            if norm not in bucket:
                return None
            raw_items = list(bucket[norm])
        else:
            raw_items = [item for items in bucket.values() for item in items]
    parsed: list[Voice] = []
    seen_ids: set[str] = set()
    for item in raw_items:
        try:
            voice = parse_voice_metadata(item)
        except (RuntimeError, ValueError):
            return None
        if config.engine == "omnivoice" and voice.preview is not None and not voice.preview.is_file():
            return None
        if language is not None and not voice.supports_language(language):
            continue
        if voice.id in seen_ids:
            continue
        seen_ids.add(voice.id)
        parsed.append(voice)
    if not parsed and config.engine != "omnivoice":
        return None
    return parsed


def save_cached_voices(
    cache_path: Path | None, config: TtsConfig, language: str, voices: Sequence[Voice],
) -> None:
    """Persist a validated voice catalog atomically per (catalog_cache_key, language)."""
    if cache_path is None:
        return
    norm = _normalized_language(language)
    if not norm:
        return
    try:
        key = catalog_cache_key(config)
    except (OSError, ValueError):
        return
    serialized = [_serialize_voice(voice) for voice in voices if voice.supports_language(language)]
    with _CACHE_LOCK:
        entries = _read_cache_entries(cache_path)
        bucket = dict(entries.pop(key, {}))
        bucket[norm] = serialized
        entries[key] = bucket
        while len(entries) > _CACHE_LIMIT:
            oldest = next(iter(entries))
            del entries[oldest]
        payload = json.dumps({"version": _CACHE_VERSION, "entries": entries}, ensure_ascii=False)
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".voice-cache-", suffix=".tmp", dir=str(cache_path.parent))
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                os.replace(tmp_path, cache_path)
            except BaseException:
                tmp_path.unlink(missing_ok=True)
                raise
        except OSError:
            pass
