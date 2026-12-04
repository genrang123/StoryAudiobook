from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Any, TypeVar

from PySide6.QtCore import QObject, QThread, Signal, Slot

from .backend import UncertainError
from .chat_client import ChatClient
from .diagnostics import record_failure
from .workflow import PausedError


_Progress = Callable[[str], None]
_Result = TypeVar('_Result')


class Worker(QThread):
    """One background operation; reports through queued signals."""

    progress = Signal(str)
    finished_ok = Signal(object)
    failed = Signal(str, bool)

    def __init__(self, job: Callable[[_Progress], object], parent: QObject, *, log_root: Path, stage: str) -> None:
        super().__init__(parent)
        self._job = job
        self._log_root = log_root
        self._stage = stage

    def run(self) -> None:
        started = monotonic()
        try:
            self.finished_ok.emit(self._job(self.progress.emit))
        except PausedError as exc:
            self.finished_ok.emit(exc)
        except UncertainError as exc:
            self.failed.emit(str(exc), True)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user as a dialog
            path = record_failure(self._log_root, exc, stage=self._stage, started=started)
            message = str(exc) or exc.__class__.__name__
            if path is None:
                message += "\nKhông ghi được tệp log lỗi."
            elif str(path) not in message:
                message += f"\nLog: {path}"
            self.failed.emit(message, False)


@dataclass(frozen=True)
class TaskOutcome:
    stage: str
    result: object
    error: tuple[str, bool] | None
    done: Callable[[], None] | None
    retry: Callable[[str], None] | None


class TaskController(QObject):
    """Own one task until its thread and queued result have both finished."""

    progress = Signal(str)
    finished = Signal(object)

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._worker: Worker | None = None
        self._pause = Event()
        self._result: object = None
        self._error: tuple[str, bool] | None = None
        self._done_cb: Callable[[Any], None] | None = None
        self._retry: Callable[[str], None] | None = None
        self.stage = ""
        self.chat: ChatClient | None = None

    @property
    def busy(self) -> bool:
        return self._worker is not None

    def is_paused(self) -> bool:
        return self._pause.is_set()

    def request_pause(self) -> None:
        self._pause.set()

    def cancel(self) -> None:
        self.request_pause()
        if self.chat is not None:
            self.chat.cancel()

    def start(self, job: Callable[[_Progress], _Result], done: Callable[[_Result], None], *,
              log_root: Path, stage: str = "manual", chat: ChatClient | None = None,
              retry: Callable[[str], None] | None = None) -> None:
        assert not self.busy
        self._pause.clear()
        self._done_cb = done
        self._result = None
        self._error = None
        self._retry = retry
        self.stage = stage
        self.chat = chat

        worker = Worker(job, self, log_root=log_root, stage=stage)
        self._worker = worker
        worker.progress.connect(self.progress)
        worker.finished_ok.connect(self._store_result)
        worker.failed.connect(self._store_error)
        worker.finished.connect(self._finish)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    @Slot(object)
    def _store_result(self, result: object) -> None:
        self._result = result

    @Slot(str, bool)
    def _store_error(self, message: str, uncertain: bool) -> None:
        self._error = (message, uncertain)

    @Slot()
    def _finish(self) -> None:
        done_cb = self._done_cb
        result = self._result
        done = (lambda: done_cb(result)) if self._error is None and done_cb is not None else None
        outcome = TaskOutcome(self.stage, result, self._error, done, self._retry)
        self._worker = None
        self._result = self._error = self._done_cb = self._retry = None
        self.stage = ""
        self.chat = None
        self.finished.emit(outcome)
