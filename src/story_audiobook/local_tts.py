"""Local offline TTS subprocess client."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from typing import Any

from .json_types import is_dict, is_list

_ENGINES = ("vieneu", "kokoro", "omnivoice")
_DEVICES = ("cpu", "cuda")
_SMALL_FILE_LIMIT = 1_048_576
_SAMPLE_WINDOW = 65_536
_IGNORED_DIRS = {"__pycache__", ".git"}


def _language_matches(voice_lang: str, requested_lang: str) -> bool:
    v_parts = voice_lang.strip().replace("_", "-").lower().split("-")
    r_parts = requested_lang.strip().replace("_", "-").lower().split("-")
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
        python_path = Path(self.python).expanduser().resolve()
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


def worker_path(path: Path | str | None = None) -> Path:
    """Resolve tts_worker.py via explicit path, __file__ sibling, or PyInstaller sys._MEIPASS."""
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

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        base = Path(meipass)
        for candidate in (base / "story_audiobook" / "tts_worker.py", base / "tts_worker.py"):
            if candidate.is_file():
                return candidate.resolve()

    raise FileNotFoundError(f"tts_worker.py not found next to {__file__} or in sys._MEIPASS")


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


class TtsSession:
    """Persistent offline TTS worker session."""

    def __init__(self, config: object, *, timeout: float = 300.0) -> None:
        if not isinstance(config, TtsConfig):
            raise ValueError("config must be a TtsConfig")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.config = config
        self.timeout = float(timeout)
        self._process: subprocess.Popen[str] | None = None
        self._responses: queue.Queue[str | None] = queue.Queue()
        self._errors: deque[str] = deque(maxlen=40)
        self._threads: list[threading.Thread] = []
        self._voices: list[Voice] = []
        self._voice_map: dict[str, Voice] = {}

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
            raw_voices = loaded.get("voices") if is_dict(loaded) else None
            if not is_list(raw_voices) or (not raw_voices and config.engine != "omnivoice"):
                raise RuntimeError("TTS worker returned an empty or invalid voice catalog")
            parsed = [self._parse_voice(item) for item in raw_voices]
            self._voices = parsed
            self._voice_map = {voice.id: voice for voice in parsed}
        except BaseException:
            self._terminate_process()
            raise

    @staticmethod
    def _parse_voice(item: Any) -> Voice:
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
        return Voice(id=vid.strip(), label=label.strip(), language=lang.strip(),
                     description=description.strip(), sample_text=sample_text.strip(),
                     preview=Path(preview) if preview.strip() else None,
                     base_voice_id=base_voice_id, emotion=emotion)

    def _start_readers(self) -> None:
        proc = self._process
        assert proc is not None and proc.stdout is not None and proc.stderr is not None

        def read_stdout() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    self._responses.put(line)
            finally:
                self._responses.put(None)

        def read_stderr() -> None:
            assert proc.stderr is not None
            while chunk := proc.stderr.read(4096):
                self._errors.append(chunk)

        for target in (read_stdout, read_stderr):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self._threads.append(thread)

    def _request(self, command: str, **args: Any) -> Any:
        proc = self._process
        if proc is None or proc.poll() is not None or proc.stdin is None:
            raise RuntimeError("TTS worker process is not running")
        payload = json.dumps({"command": command, **args}, ensure_ascii=False) + "\n"
        try:
            proc.stdin.write(payload)
            proc.stdin.flush()
        except OSError as exc:
            self._terminate_process()
            raise RuntimeError("Failed to write to TTS worker") from exc

        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._terminate_process()
                raise TimeoutError(f"TTS worker timed out after {self.timeout:.1f}s")
            try:
                line = self._responses.get(timeout=min(0.1, remaining))
                break
            except queue.Empty:
                continue

        if line is None:
            stderr_tail = "".join(self._errors)[-4000:].strip()
            self._terminate_process()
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

    def voices(self, language: str | None = None) -> list[Voice]:
        if self._process is None or self._process.poll() is not None:
            raise RuntimeError("TTS session is closed")
        if language is not None:
            return [voice for voice in self._voices if _language_matches(voice.language, language)]
        return list(self._voices)

    def create_voice(self, label: str, language: str, text: str, *, instruct: str = "",
                     reference: str = "", base_voice_id: str = "", emotion: str = "") -> tuple[Voice, Path]:
        variant = ({"base_voice_id": base_voice_id, "emotion": emotion}
                   if base_voice_id != "" or emotion != "" else {})
        result = self._request("create_voice", label=label, language=language, text=text,
                               instruct=instruct, reference=reference, **variant)
        voice = self._parse_voice(result["voice"])
        preview = Path(result["preview"])
        if not preview.is_file():
            raise RuntimeError("OmniVoice không tạo được tệp WAV mẫu.")
        self._voices.append(voice)
        self._voice_map[voice.id] = voice
        return voice, preview

    def _speech_request(self, text: object, voice_id: object, language: object, output: Path) -> dict[str, str]:
        if self._process is None or self._process.poll() is not None:
            raise RuntimeError("TTS session is closed")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string")
        if not isinstance(voice_id, str) or not voice_id.strip():
            raise ValueError("voice_id must be a non-empty string")
        clean_id = voice_id.strip()
        voice = self._voice_map.get(clean_id)
        if voice is None:
            raise ValueError(f"Unknown voice_id {clean_id!r} for loaded {self.config.engine} model")
        if not isinstance(language, str) or not language.strip():
            raise ValueError("language must be a non-empty string")
        if not _language_matches(voice.language, language):
            raise ValueError(
                f"Voice {clean_id!r} supports {voice.language!r}, incompatible with {language!r}"
            )
        if not output:
            raise ValueError("output must be a valid WAV path")
        output_path = Path(output).expanduser().resolve()
        if output_path.exists() and output_path.is_dir():
            raise ValueError(f"output must not be a directory: {output_path}")

        return dict(text=text, voice_id=clean_id, language=language.strip(), output_path=str(output_path))

    def synthesize(self, text: str, voice_id: str, language: str, output: Path) -> None:
        request = self._speech_request(text, voice_id, language, output)
        self._request('synthesize', **request)
        output_path = Path(request['output_path'])
        if not output_path.is_file() or output_path.stat().st_size == 0:
            raise RuntimeError(f"TTS worker did not produce WAV output at {output_path}")

    def synthesize_batch(self, clips: list[tuple[str, str, str, Path]]) -> None:
        if self.config.engine != 'omnivoice' or not 1 <= len(clips) <= 8:
            raise ValueError('OmniVoice batch must contain 1 to 8 clips')
        requests = [self._speech_request(*clip) for clip in clips]
        if len({item['output_path'] for item in requests}) != len(requests):
            raise ValueError('Batch output paths must be distinct')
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
                    subprocess.run(
                        ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                else:
                    proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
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
            if proc.poll() is None and proc.stdin is not None:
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
