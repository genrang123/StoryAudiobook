"""Shared audio export SHA-256 verification and bounded digest cache."""

from __future__ import annotations

from collections import OrderedDict
import ctypes
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import sys
import threading
from typing import Any, BinaryIO, TypeGuard, cast

from ..json_types import is_dict, is_list

__all__ = [
    "ChapterAudioReceipt",
    "INVALID_AUDIO_DIGEST",
    "audio_content_digest",
    "clear_digest_cache",
    "file_sha256",
    "hash_staged_file",
    "is_valid_sha256",
    "matches_audio_digest",
    "open_regular_audio",
    "parse_chapter_receipt",
    "parse_receipt_digest",
    "parse_receipt_digest_from_mapping",
]

INVALID_AUDIO_DIGEST = "invalid"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MAX_DIGEST_CACHE_ENTRIES = 256

_CACHE_LOCK = threading.Lock()
_DIGEST_CACHE: OrderedDict[tuple[int, ...], str] = OrderedDict()

if sys.platform == "win32":
    from ctypes import wintypes
    import msvcrt

    class _FileBasicInfo(ctypes.Structure):
        _fields_ = [
            ("CreationTime", ctypes.c_int64),
            ("LastAccessTime", ctypes.c_int64),
            ("LastWriteTime", ctypes.c_int64),
            ("ChangeTime", ctypes.c_int64),
            ("FileAttributes", wintypes.DWORD),
        ]

    _FILE_BASIC_INFO_CLASS = 0
    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _GET_FILE_INFO_BY_HANDLE_EX = _KERNEL32.GetFileInformationByHandleEx
    _GET_FILE_INFO_BY_HANDLE_EX.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _GET_FILE_INFO_BY_HANDLE_EX.restype = wintypes.BOOL

    def _win_file_basic_info(fd: int) -> tuple[int, int, int, int] | None:
        try:
            osf_handle = msvcrt.get_osfhandle(fd)
        except OSError:
            return None
        info = _FileBasicInfo()
        ok = _GET_FILE_INFO_BY_HANDLE_EX(
            wintypes.HANDLE(osf_handle),
            _FILE_BASIC_INFO_CLASS,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            return None
        return (
            int(info.ChangeTime),
            int(info.LastWriteTime),
            int(info.CreationTime),
            int(info.FileAttributes),
        )
else:
    def _win_file_basic_info(_fd: int) -> tuple[int, int, int, int] | None:
        return None


def is_valid_sha256(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(_SHA256_RE.fullmatch(value))


def clear_digest_cache() -> None:
    with _CACHE_LOCK:
        _DIGEST_CACHE.clear()


def _cache_get(key: tuple[int, ...]) -> str | None:
    with _CACHE_LOCK:
        digest = _DIGEST_CACHE.get(key)
        if digest is not None:
            _DIGEST_CACHE.move_to_end(key)
        return digest


def _cache_put(key: tuple[int, ...], digest: str) -> None:
    with _CACHE_LOCK:
        _DIGEST_CACHE[key] = digest
        _DIGEST_CACHE.move_to_end(key)
        while len(_DIGEST_CACHE) > _MAX_DIGEST_CACHE_ENTRIES:
            _DIGEST_CACHE.popitem(last=False)


def _fd_identity(fd: int) -> tuple[tuple[int, ...] | None, tuple[int, ...] | None]:
    """Return (stability_tuple, cache_stamp_or_None) for an open regular file descriptor.

    Returns (None, None) if fd is not a regular file.
    Returns cache_stamp=None when reliable OS change identity is unavailable, forcing a direct hash.
    """
    try:
        st = os.fstat(fd)
    except OSError:
        return (None, None)
    if not stat.S_ISREG(st.st_mode):
        return (None, None)

    base = (
        int(st.st_dev),
        int(st.st_ino),
        int(st.st_size),
        int(st.st_mtime_ns),
        int(st.st_ctime_ns),
    )
    if sys.platform == "win32":
        win_info = _win_file_basic_info(fd)
        if win_info is None:
            return (base, None)
        full = (*base, *win_info)
        # Require non-zero device, file ID (FRN), and NTFS/ReFS ChangeTime for safe caching.
        if st.st_dev != 0 and st.st_ino != 0 and win_info[0] > 0:
            stamp = (
                int(st.st_dev),
                int(st.st_ino),
                int(st.st_size),
                int(st.st_mtime_ns),
                win_info[0],
                win_info[1],
                win_info[2],
                win_info[3],
            )
            return (full, stamp)
        return (full, None)

    if st.st_dev != 0 and st.st_ino != 0 and st.st_ctime_ns > 0:
        return (base, base)
    return (base, None)


def open_regular_audio(path: Path) -> BinaryIO:
    """Open a non-symlink regular audio file read-only in binary mode."""
    lstat = os.lstat(path)
    if not stat.S_ISREG(lstat.st_mode):
        raise OSError(f"Not a regular audio file: {path}")
    flags = os.O_RDONLY
    flags |= getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"Not a regular audio file: {path}")
        if (
            st.st_dev != 0
            and lstat.st_dev != 0
            and (st.st_dev != lstat.st_dev or st.st_ino != lstat.st_ino)
        ):
            raise OSError(f"Audio path changed during open: {path}")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _hash_binary_io(handle: BinaryIO) -> str:
    if hasattr(handle, "readinto"):
        return hashlib.file_digest(cast(Any, handle), "sha256").hexdigest()
    hasher = hashlib.sha256()
    while chunk := handle.read(65_536):
        hasher.update(chunk)
    return hasher.hexdigest()


def file_sha256(path: Path) -> str:
    """Compute lowercase hex SHA-256 of a file using chunked hashlib.file_digest."""
    with open_regular_audio(path) as stream:
        return _hash_binary_io(stream)


def hash_staged_file(path: Path) -> tuple[str, os.stat_result]:
    """Compute SHA-256 and verified fstat for an app-owned staged file before publication."""
    with open_regular_audio(path) as stream:
        fd = stream.fileno()
        before_stat, before_stamp = _fd_identity(fd)
        if before_stat is None:
            raise RuntimeError("MP3 tạm không hợp lệ.")
        st_before = os.fstat(fd)
        if st_before.st_size <= 0:
            raise RuntimeError("MP3 ghép rỗng sau khi xuất.")
        digest = _hash_binary_io(stream)
        after_stat, after_stamp = _fd_identity(fd)
        if after_stat is None or after_stat != before_stat or after_stamp != before_stamp:
            raise RuntimeError("Tệp MP3 tạm đã thay đổi trong lúc băm kiểm tra.")
        st_after = os.fstat(fd)
    return digest, st_after


def audio_content_digest(handle: BinaryIO) -> str:
    """Return the lowercase hex SHA-256 of an open regular binary file handle.

    Preserves the handle's cursor position before returning, caches by reliable OS
    change identity (including Windows FileBasicInfo.ChangeTime) so repeated polls,
    seeks, and range requests avoid re-reading long audiobooks, and raises on
    non-regular, non-seekable, or unstable files (fail closed).
    """
    fd = handle.fileno()
    saved_pos = handle.tell()
    did_seek = False
    try:
        before_stat, before_stamp = _fd_identity(fd)
        if before_stat is None:
            raise OSError("Audio handle is not a regular file.")
        if before_stamp is not None:
            cached = _cache_get(before_stamp)
            if cached is not None:
                return cached

        did_seek = True
        handle.seek(0)
        digest = _hash_binary_io(handle)
        after_stat, after_stamp = _fd_identity(fd)
        if after_stat is None or after_stat != before_stat or after_stamp != before_stamp:
            raise RuntimeError("Audio file changed while hashing.")
        if after_stamp is not None:
            _cache_put(after_stamp, digest)
        return digest
    finally:
        if did_seek:
            try:
                handle.seek(saved_pos)
            except (OSError, ValueError):
                pass


def matches_audio_digest(handle: BinaryIO, expected_sha256: str) -> bool:
    """Verify an open binary file handle against an expected lowercase hex SHA-256 digest.

    Restores the handle's cursor before returning, fails closed on malformed digests
    or unstable/non-regular files, and caches digests by reliable OS change identity
    so repeated polls, seeks, and range requests avoid re-reading long audiobooks.
    """
    if not is_valid_sha256(expected_sha256):
        return False
    try:
        actual = audio_content_digest(handle)
    except (AttributeError, OSError, RuntimeError, ValueError):
        return False
    return hmac.compare_digest(actual, expected_sha256)


@dataclass(frozen=True)
class ChapterAudioReceipt:
    fingerprint: str
    file_size: int
    file_mtime_ns: int
    sha256: str
    stale: bool = False


def parse_chapter_receipt(raw: str) -> ChapterAudioReceipt | None:
    """Parse a persisted chapter_audio_receipt JSON string; return None if malformed."""
    if not raw:
        return None
    try:
        saved: Any = json.loads(raw)
    except ValueError:
        return None
    if not is_dict(saved):
        return None
    fingerprint = saved.get("fingerprint")
    if not isinstance(fingerprint, str) or not fingerprint:
        return None
    raw_file = saved.get("file")
    if (
        not is_list(raw_file)
        or len(raw_file) != 2
        or type(raw_file[0]) is not int
        or type(raw_file[1]) is not int
        or raw_file[0] <= 0
    ):
        return None
    raw_sha = saved.get("sha256")
    if not is_valid_sha256(raw_sha):
        return None
    stale_raw = saved.get("stale", False)
    if type(stale_raw) is not bool:
        return None
    return ChapterAudioReceipt(
        fingerprint=fingerprint,
        file_size=raw_file[0],
        file_mtime_ns=raw_file[1],
        sha256=raw_sha,
        stale=stale_raw,
    )


def parse_receipt_digest_from_mapping(saved: dict[str, Any]) -> str | None:
    """Extract digest from a parsed audio_export receipt dict.

    Returns:
      - lowercase 64-hex str if a valid sha256 is present,
      - None if the receipt is a valid legacy receipt omitting the 'sha256' key,
      - INVALID_AUDIO_DIGEST (fail closed) if 'sha256' is present but malformed,
        or if the receipt structure is invalid.
    """
    raw_chapters = saved.get("chapters")
    if not is_list(raw_chapters) or not raw_chapters:
        return INVALID_AUDIO_DIGEST
    for row in raw_chapters:
        if not is_list(row) or len(row) != 2 or type(row[0]) is not int or not isinstance(row[1], str):
            return INVALID_AUDIO_DIGEST
    if "sha256" not in saved:
        return None
    raw_sha = saved["sha256"]
    if is_valid_sha256(raw_sha):
        return raw_sha
    return INVALID_AUDIO_DIGEST


def parse_receipt_digest(raw: str) -> str | None:
    """Parse raw JSON receipt text for merged_export_digest (fail closed on malformed JSON/digest)."""
    if not raw:
        return INVALID_AUDIO_DIGEST
    try:
        saved: Any = json.loads(raw)
    except ValueError:
        return INVALID_AUDIO_DIGEST
    if not is_dict(saved):
        return INVALID_AUDIO_DIGEST
    return parse_receipt_digest_from_mapping(saved)
