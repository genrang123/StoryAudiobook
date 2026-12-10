"""Loopback-only Uvicorn server lifecycle owning WebServer and create_server."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import secrets
import socket
import threading

from fastapi import FastAPI
import uvicorn

from .app import create_app
from .service import WebService
from .studio import WebStudioController

__all__ = ["WebServer", "create_app", "create_server"]


class _ManagedUvicornServer(uvicorn.Server):
    """Uvicorn server subclass with immediate cross-thread shutdown wakeup."""

    def __init__(self, config: uvicorn.Config) -> None:
        super().__init__(config)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake_event: asyncio.Event | None = None

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake_event = asyncio.Event()
        await super().startup(sockets=sockets)

    async def main_loop(self) -> None:
        counter = 0
        should_exit = await self.on_tick(counter)
        wake = self._wake_event
        while not should_exit:
            counter = (counter + 1) % 864000
            if wake is not None:
                try:
                    await asyncio.wait_for(wake.wait(), timeout=0.1)
                except TimeoutError:
                    pass
                wake.clear()
            else:
                await asyncio.sleep(0.1)
            should_exit = await self.on_tick(counter)

    def request_exit(self) -> None:
        self.should_exit = True
        loop = self._loop
        wake = self._wake_event
        if loop is not None and wake is not None:
            try:
                loop.call_soon_threadsafe(wake.set)
            except RuntimeError:
                pass


class WebServer:
    """Loopback-bound FastAPI/Uvicorn HTTP server owning one WebService instance."""

    allow_reuse_address = True
    request_queue_size = min(socket.SOMAXCONN, 128)

    def __init__(
        self,
        service: WebService,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        csrf_token: str | None = None,
        studio_controller: WebStudioController | None = None,
    ) -> None:
        if host != "127.0.0.1":
            raise ValueError("Bản web cục bộ chỉ cho phép lắng nghe trên 127.0.0.1.")
        if port < 0 or port > 65535:
            raise ValueError("Cổng HTTP phải nằm trong khoảng 0..65535.")

        self.service = service
        self.studio_controller = (
            studio_controller if studio_controller is not None else WebStudioController(service)
        )
        self.csrf_token = csrf_token or secrets.token_hex(32)

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt" and self.allow_reuse_address:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
            sock.listen(self.request_queue_size)
        except BaseException:
            sock.close()
            raise

        bound_host, bound_port = sock.getsockname()
        self._socket: socket.socket | None = sock
        self.server_address: tuple[str, int] = (str(bound_host), int(bound_port))
        self.server_port: int = int(bound_port)

        self._state_lock = threading.Lock()
        self._shutdown_requested = False
        self._closed = False
        self._serve_thread_id: int | None = None
        self._stopped = threading.Event()
        self._stopped.set()
        self._uvicorn_server: _ManagedUvicornServer | None = None

        self.app: FastAPI = create_app(
            service=self.service,
            studio_controller=self.studio_controller,
            csrf_token=self.csrf_token,
            get_server_port=lambda: self.server_port,
        )

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"

    def serve_forever(self, poll_interval: float = 0.5) -> None:
        del poll_interval  # Preserved for lifecycle signature compatibility.
        with self._state_lock:
            if self._shutdown_requested or self._closed or self._socket is None:
                return
            sock = self._socket
            config = uvicorn.Config(
                app=self.app,
                host=self.server_address[0],
                port=self.server_port,
                loop="asyncio",
                http="h11",
                ws="none",
                log_config=None,
                access_log=False,
                log_level="critical",
                proxy_headers=False,
                server_header=False,
                backlog=self.request_queue_size,
                timeout_graceful_shutdown=5,
            )
            uv_server = _ManagedUvicornServer(config)
            self._uvicorn_server = uv_server
            self._serve_thread_id = threading.get_ident()
            self._stopped.clear()

        try:
            uv_server.run(sockets=[sock])
        finally:
            with self._state_lock:
                self._uvicorn_server = None
                self._serve_thread_id = None
                self._stopped.set()

    def shutdown(self) -> None:
        with self._state_lock:
            self._shutdown_requested = True
            uv_server = self._uvicorn_server
            same_thread = self._serve_thread_id == threading.get_ident()
        if uv_server is not None:
            uv_server.request_exit()
        if not same_thread:
            self._stopped.wait(timeout=15.0)

    def server_close(self) -> None:
        try:
            self.shutdown()
            with self._state_lock:
                self._closed = True
                sock = self._socket
                self._socket = None
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        finally:
            self.service.close()

    def __enter__(self) -> WebServer:
        return self

    def __exit__(self, *_args: object) -> None:
        self.server_close()


def create_server(
    *,
    library_dir: Path,
    port: int = 8765,
    service: WebService | None = None,
    studio_controller: WebStudioController | None = None,
    max_upload_bytes: int | None = None,
) -> WebServer:
    """Create a loopback-bound WebServer ready to serve or run in tests."""
    svc = service
    if svc is None:
        if max_upload_bytes is not None:
            svc = WebService(library_dir, max_upload_bytes=max_upload_bytes)
        else:
            svc = WebService(library_dir)
    return WebServer(
        svc,
        host="127.0.0.1",
        port=port,
        studio_controller=studio_controller,
    )
