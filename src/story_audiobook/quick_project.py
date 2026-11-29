from __future__ import annotations

import hashlib
import shutil
import sqlite3
import tempfile
from pathlib import Path

from .importers import load_epub
from .store import Project, language_code

__all__ = ["open_epub"]

_HASH_CHUNK_BYTES = 65536
_BOOK_KEY_HEX_LEN = 24


def open_epub(path: Path, library: Path, *, restart: bool = False) -> Project:
    """Resume the latest published run for these bytes, or import a separate fresh run."""
    epub_path = Path(path)
    if not epub_path.is_file():
        raise ValueError(f"EPUB file not found: {epub_path}")
    if epub_path.suffix.lower() != ".epub":
        raise ValueError(f"Expected an .epub file: {epub_path}")

    library_root = Path(library).resolve()
    if library_root.exists() and not library_root.is_dir():
        raise ValueError(f"Library path is not a directory: {library_root}")

    digest = _sha256_file(epub_path)
    book_key = digest[:_BOOK_KEY_HEX_LEN]
    target_dir = library_root / book_key
    prefix = f"{book_key}-run-"
    latest = max((int(suffix) for entry in library_root.glob(prefix + "*")
                  if (suffix := entry.name[len(prefix):]).isascii() and suffix.isdecimal()), default=1)
    if restart or latest > 1:
        target_dir = library_root / f"{prefix}{latest + int(restart)}"

    if not restart and target_dir.exists():
        return _open_existing(target_dir, digest)

    chapters, raw_source_language = load_epub(epub_path)
    source_language = _safe_language_code(raw_source_language)

    library_root.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(tempfile.mkdtemp(prefix=f".staging-{book_key}-", dir=library_root))
    try:
        project = Project(staging_dir, create=True)
        try:
            project.import_book(epub_path, chapters)
            project.set_setting("target_language", "vi")
            if source_language is not None:
                project.set_setting("source_language", source_language)
            project.set_setting("source_sha256", digest)
            project.set_setting("quick_import_state", "ready")
        finally:
            project.close()

        staged_copy = staging_dir / "source" / "original.epub"
        if not staged_copy.is_file() or _sha256_file(staged_copy) != digest:
            raise ValueError(f"EPUB bytes changed during import: {epub_path}")

        try:
            staging_dir.rename(target_dir)
        except OSError:
            if not restart and target_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
                return _open_existing(target_dir, digest)
            raise
    except BaseException:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    return _open_existing(target_dir, digest)


def _open_existing(target_dir: Path, digest: str) -> Project:
    if not target_dir.is_dir():
        raise ValueError(f"Library entry is not a directory: {target_dir}")
    if not (target_dir / "project.db").is_file():
        raise ValueError(f"Incomplete project directory (missing project.db): {target_dir}")

    try:
        project = Project(target_dir, create=False)
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"Corrupt project database: {target_dir}") from exc

    try:
        if project.setting("quick_import_state") != "ready":
            raise ValueError(f"Project import is incomplete: {target_dir}")
        chapters = project.chapters()
        if not chapters or not any(c.included and c.text.strip() for c in chapters):
            raise ValueError(f"Incomplete project (no imported chapters): {target_dir}")
        recorded_sha = project.setting("source_sha256")
        if recorded_sha and recorded_sha != digest:
            raise ValueError(f"Project source digest mismatch: {target_dir}")
        original_copy = project.root / "source" / "original.epub"
        if not original_copy.is_file() or _sha256_file(original_copy) != digest:
            raise ValueError(f"Incomplete or mismatched EPUB source copy: {target_dir}")
        if not project.setting("target_language"):
            project.set_setting("target_language", "vi")
    except BaseException:
        project.close()
        raise

    return project


def _safe_language_code(raw: str | None) -> str | None:
    if not raw:
        return None
    try:
        return language_code(raw)
    except ValueError:
        return None


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_BYTES):
            hasher.update(chunk)
    return hasher.hexdigest()
