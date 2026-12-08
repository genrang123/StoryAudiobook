"""CLI entry point for `python -m story_audiobook.web`."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .config import default_library_dir
from .http_server import create_server


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m story_audiobook.web",
        description="Chạy giao diện web cục bộ cho StoryAudiobook (chỉ lắng nghe trên 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Cổng HTTP cục bộ trên 127.0.0.1 (mặc định: 8765; nhập 0 để tự chọn cổng trống).",
    )
    parser.add_argument(
        "--library",
        type=Path,
        default=None,
        help="Thư mục thư viện dự án StoryAudiobook (mặc định: Documents/StoryAudiobook).",
    )
    parser.add_argument(
        "--max-upload-mb",
        type=int,
        default=100,
        help="Giới hạn dung lượng tệp EPUB/PDF tải lên tính bằng MB (mặc định: 100).",
    )
    return parser


def _configure_stdio_utf8() -> None:
    """Use UTF-8 on redirected/non-UTF-8 text streams without disturbing StringIO/test captures."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        encoding = str(getattr(stream, "encoding", "") or "").lower()
        if encoding in {"utf-8", "utf8", "utf-8-sig"}:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError, AttributeError):
            pass


def main(argv: list[str] | None = None) -> int:
    _configure_stdio_utf8()
    parser = _build_parser()
    args = parser.parse_args(argv)

    port = int(args.port)
    if port < 0 or port > 65535:
        parser.error("--port phải nằm trong khoảng 0..65535.")
    max_upload_mb = int(args.max_upload_mb)
    if max_upload_mb < 1 or max_upload_mb > 512:
        parser.error("--max-upload-mb phải nằm trong khoảng 1..512.")

    library_dir = (args.library if args.library is not None else default_library_dir()).expanduser().resolve()
    try:
        server = create_server(
            library_dir=library_dir,
            port=port,
            max_upload_bytes=max_upload_mb * 1024 * 1024,
        )
    except OSError as exc:
        print(f"Không mở được máy chủ web cục bộ trên 127.0.0.1:{port}: {exc}", file=sys.stderr)
        return 1

    print("StoryAudiobook — Giao diện web cục bộ (Nhanh & Chuyên nghiệp)", flush=True)
    print(f"Địa chỉ truy cập: {server.url}", flush=True)
    print(f"Thư viện cục bộ: {library_dir}", flush=True)
    print("Chỉ lắng nghe trên máy hiện tại (127.0.0.1). Nhấn Ctrl+C để dừng.", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nĐang dừng máy chủ web cục bộ…", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
