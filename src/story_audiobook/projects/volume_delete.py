"""Remove one volume's rows and files under the project's exclusive writer lock."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..json_types import is_dict, is_list
from . import edition_exports
from .audio_integrity import (
    audio_content_digest,
    is_valid_sha256,
    matches_audio_digest,
    open_regular_audio,
)

if TYPE_CHECKING:
    from .store import Project

__all__ = ['check_interrupted', 'collect_audio_exports', 'collect_chapter_audio_files',
           'collect_exports', 'file_transaction', 'delete_chapters', 'delete', '_owned_files']

_STAGE = '.volume-delete'
_VERSION_RE = re.compile(r'[a-z]{2,8}(?:-[a-z0-9]{1,8})*')
_SHA256_RE = re.compile(r'[0-9a-f]{64}')


def check_interrupted(root: Path) -> None:
    stage = root / _STAGE
    if stage.exists() or stage.is_symlink():
        raise ValueError(f'Thay đổi tập trước bị gián đoạn. Kiểm tra thư mục {stage} trước khi mở dự án.')


def _mode(path: Path) -> int:
    if path.resolve() != path or path.is_symlink():
        raise ValueError(f'Đường dẫn không an toàn khi xóa tập: {path}')
    try:
        return path.lstat().st_mode
    except FileNotFoundError:
        return 0


def _owned_files(root: Path, volume: int, source: str | None, chapters: set[str]) -> list[Path]:
    paths: list[Path] = []
    if source is not None:
        path = root / source
        stem = 'original' if volume == 1 else f'volume-{volume:04d}'
        if (source != f'source/{path.name}' or path.stem != stem or ':' in path.name
                or path.name.endswith((' ', '.'))):
            raise ValueError('Đường dẫn tệp nguồn không thuộc tập đã chọn.')
        _mode(root / 'source')
        paths.append(path)
    audio = root / 'audio'
    if _mode(audio):
        for folder in audio.iterdir():
            if not _VERSION_RE.fullmatch(folder.name):
                continue
            if stat.S_ISDIR(_mode(folder)):
                paths.extend(p for p in folder.iterdir() if p.name in chapters)
    files: list[Path] = []
    for path in paths:
        mode = _mode(path)
        if stat.S_ISREG(mode):
            files.append(path)
        elif mode:
            raise ValueError(f'Không phải tệp thường: {path}')
    return files


def collect_exports(project: Project, include_single: bool, files: dict[Path, str | None]) -> None:
    exports: list[tuple[str, str]] = [('ban-dich-bo.vi.txt', 'series_export_sha256')]
    for (key,) in project.db.execute(
        "SELECT name FROM settings WHERE name LIKE 'series_export_sha256:%' ORDER BY name"
    ).fetchall():
        lang = str(key).removeprefix('series_export_sha256:')
        if _VERSION_RE.fullmatch(lang) and lang != 'original':
            exports.append((f'ban-dich-bo.{lang}.txt', str(key)))
    if include_single:
        exports.append(('ban-dich.vi.txt', 'quick_export_sha256'))
        for (key,) in project.db.execute(
            "SELECT name FROM settings WHERE name LIKE 'quick_export_sha256:%' ORDER BY name"
        ).fetchall():
            lang = str(key).removeprefix('quick_export_sha256:')
            if _VERSION_RE.fullmatch(lang) and lang != 'original':
                exports.append((f'ban-dich.{lang}.txt', str(key)))
    for name, key in exports:
        path = project.output_root / name
        digest = project.setting(key)
        if digest and not path.is_symlink() and stat.S_ISREG(_mode(path)):
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() == digest:
                    files[path] = digest
                    project.db.execute('DELETE FROM settings WHERE name=?', (key,))


@dataclass(frozen=True)
class _AudioExportReceipt:
    chapter_ids: list[int]
    file_stat: tuple[int, int]
    sha256: str | None


def _parse_audio_export_receipt(raw: str) -> _AudioExportReceipt | None:
    if not raw:
        return None
    try:
        saved = json.loads(raw)
    except ValueError:
        return None
    if not is_dict(saved):
        return None
    raw_chapters = saved.get('chapters')
    if not is_list(raw_chapters) or not raw_chapters:
        return None
    chapter_ids: list[int] = []
    for row in raw_chapters:
        if not is_list(row) or len(row) != 2 or type(row[0]) is not int or not isinstance(row[1], str):
            return None
        chapter_ids.append(row[0])
    raw_file = saved.get('file')
    if (
        not is_list(raw_file)
        or len(raw_file) != 2
        or type(raw_file[0]) is not int
        or type(raw_file[1]) is not int
        or raw_file[0] < 0
    ):
        return None
    sha256: str | None = None
    if 'sha256' in saved:
        raw_sha256 = saved.get('sha256')
        if isinstance(raw_sha256, str) and _SHA256_RE.fullmatch(raw_sha256):
            sha256 = raw_sha256
    return _AudioExportReceipt(chapter_ids, (raw_file[0], raw_file[1]), sha256)


def _audio_export_file(project: Project, version: str, filename: str) -> Path | None:
    audio = project.output_root / 'audio'
    if not stat.S_ISDIR(_mode(audio)):
        return None
    folder = audio / version
    if not stat.S_ISDIR(_mode(folder)):
        return None
    return folder / filename


def _previous_audio_export_file(project: Project, version: str, archive_name: str) -> Path | None:
    if not archive_name or '/' in archive_name or '\\' in archive_name or '\x00' in archive_name:
        return None
    audio = project.output_root / 'audio'
    if not stat.S_ISDIR(_mode(audio)):
        return None
    folder = audio / version
    if not stat.S_ISDIR(_mode(folder)):
        return None
    prev_dir = folder / edition_exports.PREVIOUS_DIR_NAME
    if edition_exports.is_reparse_or_symlink(prev_dir):
        raise ValueError(f'Đường dẫn không an toàn khi xóa tập: {prev_dir}')
    if not stat.S_ISDIR(_mode(prev_dir)):
        return None
    candidate = prev_dir / archive_name
    if candidate.parent != prev_dir or edition_exports.is_reparse_or_symlink(candidate):
        raise ValueError(f'Đường dẫn không an toàn khi xóa tập: {candidate}')
    return candidate


def _matching_audio_digest(path: Path, expected_sha256: str) -> str | None:
    if path.is_symlink():
        return None
    if not stat.S_ISREG(_mode(path)):
        return None
    try:
        with open_regular_audio(path) as stream:
            if matches_audio_digest(stream, expected_sha256):
                return expected_sha256
    except FileNotFoundError:
        return None
    except PermissionError:
        raise
    except OSError:
        return None
    return None


def _matching_index_digest(path: Path, file_size: int, file_mtime_ns: int) -> str | None:
    if path.is_symlink():
        return None
    if not stat.S_ISREG(_mode(path)):
        return None
    try:
        before = path.lstat()
        if (before.st_size, before.st_mtime_ns) != (file_size, file_mtime_ns):
            return None
        with open_regular_audio(path) as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or (opened.st_size, opened.st_mtime_ns) != (file_size, file_mtime_ns):
                return None
            digest = audio_content_digest(stream)
            after = os.fstat(stream.fileno())
            if not stat.S_ISREG(after.st_mode) or (after.st_size, after.st_mtime_ns) != (file_size, file_mtime_ns):
                return None
    except FileNotFoundError:
        return None
    except PermissionError:
        raise
    except OSError:
        return None
    return digest


def collect_audio_exports(project: Project, volume: int, files: dict[Path, str | None]) -> None:
    volume_key = str(volume)
    rows: list[tuple[str, str]] = project.db.execute(
        'SELECT name, value FROM settings WHERE name LIKE ? OR name LIKE ?',
        (f'audio_export:%:{volume_key}', 'audio_export:%:all'),
    ).fetchall()
    if not rows:
        return
    other_chapters = {
        cid for cid, in project.db.execute('SELECT id FROM chapters WHERE volume_id<>?', (volume,))
    }
    revoked: list[tuple[str]] = []
    for name, raw in rows:
        parts = name.split(':')
        if len(parts) == 4 and parts[0] == 'audio_export' and parts[1] == '__previous__':
            _, _, version, scope = parts
            if scope not in {volume_key, 'all'} or not _VERSION_RE.fullmatch(version):
                continue
            parsed_prev = edition_exports.parse_previous_export_receipt(
                raw, version=version, scope=scope
            )
            prev_cids: list[int] | None
            if parsed_prev is not None:
                prev_cids = [cid for cid, _ in parsed_prev.chapters]
            else:
                fallback_parsed = _parse_audio_export_receipt(raw)
                prev_cids = fallback_parsed.chapter_ids if fallback_parsed is not None else None
            if scope == 'all' and prev_cids is not None and all(cid in other_chapters for cid in prev_cids):
                continue
            revoked.append((name,))
            if parsed_prev is None:
                continue
            if scope == volume_key and any(cid in other_chapters for cid in prev_cids or ()):
                continue
            prev_path = _previous_audio_export_file(project, version, parsed_prev.archive_name)
            if prev_path is None:
                continue
            digest = _matching_audio_digest(prev_path, parsed_prev.sha256)
            if digest is not None:
                files[prev_path] = digest
            continue
        if len(parts) != 3 or parts[0] != 'audio_export':
            continue
        _, version, scope = parts
        if scope not in {volume_key, 'all'} or not _VERSION_RE.fullmatch(version):
            continue
        parsed = _parse_audio_export_receipt(raw)
        if scope == 'all' and parsed is not None and all(cid in other_chapters for cid in parsed.chapter_ids):
            continue
        revoked.append((name,))
        if parsed is None or parsed.sha256 is None:
            continue
        if scope == volume_key and any(cid in other_chapters for cid in parsed.chapter_ids):
            continue
        filename = 'toan-bo.mp3' if scope == 'all' else f'tap-{volume:04d}.mp3'
        path = _audio_export_file(project, version, filename)
        if path is None:
            continue
        digest = _matching_audio_digest(path, parsed.sha256)
        if digest is not None:
            files[path] = digest
    if revoked:
        project.db.executemany('DELETE FROM settings WHERE name=?', revoked)


@contextmanager
def file_transaction(project: Project, volume: int) -> Generator[dict[Path, str | None], None, None]:
    with project.script_lock:
        db, root = project.db, project.root
        if db.in_transaction:
            raise ValueError('Không thể thay đổi tập khi còn thay đổi chưa lưu.')
        stage = root / _STAGE
        check_interrupted(root)
        moved: list[tuple[Path, Path]] = []
        directories: set[Path] = set()
        try:
            with db:
                db.execute('BEGIN IMMEDIATE')
                files: dict[Path, str | None] = {}
                yield files
                if files:
                    stage.mkdir(mode=0o700)
                    directories.add(stage)
                for path, digest in files.items():
                    backup = stage / str(volume) / path.relative_to(root)
                    directories.update(p for p in backup.parents if p.is_relative_to(stage))
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    path.rename(backup)
                    moved.append((path, backup))
                    if digest is not None:
                        if backup.is_symlink():
                            raise ValueError(f'Bản xuất vừa được sửa: {path}')
                        with backup.open('rb') as stream:
                            if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                                raise ValueError(f'Bản xuất vừa được sửa: {path}')
        except BaseException as exc:
            restore_errors: list[str] = []
            for path, backup in reversed(moved):
                if _mode(path):
                    restore_errors.append(f'Không thể khôi phục {path}; bản sao còn ở {backup}.')
                    continue
                try:
                    backup.rename(path)
                except OSError as restore_exc:
                    restore_errors.append(f'Không thể khôi phục {path} ({restore_exc}); bản sao còn ở {backup}.')
            for folder in sorted(directories, key=lambda p: len(p.parts), reverse=True):
                if folder.exists():
                    try:
                        folder.rmdir()
                    except OSError as cleanup_exc:
                        if not restore_errors:
                            restore_errors.append(f'Không thể dọn thư mục tạm {folder}: {cleanup_exc}')
            if restore_errors:
                raise OSError('; '.join(restore_errors)) from exc
            raise
        try:
            for _, backup in moved:
                backup.unlink()
            for folder in sorted(directories, key=lambda p: len(p.parts), reverse=True):
                folder.rmdir()
        except OSError as exc:
            raise OSError(f'Đã cập nhật tập {volume}; chưa dọn hết tệp trong {stage}: {exc}') from exc


def collect_chapter_audio_files(
    project: Project,
    volume: int,
    chapter_ids: Sequence[int],
    files: dict[Path, str | None],
) -> None:
    """Queue unmodified generated chapter MP3s for deletion and revoke chapter audio receipts.

    Chapters with a persisted chapter_audio_receipt are deleted ONLY when on-disk bytes match
    the authoritative generated sha256 (preserving user-substituted chapter backups). Legacy
    pre-digest chapters without a receipt keep historical deletion semantics unless an
    authoritative chapter_audio_index proves the file on disk was modified.
    """
    ids = [int(cid) for cid in chapter_ids]
    if not ids:
        return
    names = {f'{cid:04d}.mp3' for cid in ids}
    for path in _owned_files(project.output_root, volume, None, names):
        version = path.parent.name
        stem = path.stem
        if not stem.isdigit():
            continue
        cid = int(stem)
        expected = project.chapter_audio_digest(cid, version)
        if expected is None:
            index_row = project.get_chapter_audio_index(cid, version)
            if index_row is None:
                files[path] = None
            else:
                digest = _matching_index_digest(
                    path, int(index_row['file_size']), int(index_row['file_mtime_ns'])
                )
                if digest is not None:
                    files[path] = digest
            continue
        if not is_valid_sha256(expected):
            continue
        digest = _matching_audio_digest(path, expected)
        if digest is not None:
            files[path] = digest
    for cid in ids:
        project.db.execute('DELETE FROM settings WHERE name LIKE ?', (f'chapter_audio_receipt:%:{cid}',))


def delete_chapters(project: Project, volume: int, files: dict[Path, str | None], *,
                    run: int | None = None, source: str | None = None) -> None:
    db = project.db
    scope = 'volume_id=?' if run is None else 'volume_id=? AND run_number=?'
    params = (volume,) if run is None else (volume, run)
    chapters = f'SELECT id FROM chapters WHERE {scope}'
    chapter_ids = [cid for cid, in db.execute(chapters, params)]
    collect_chapter_audio_files(project, volume, chapter_ids, files)
    if source is not None:
        source_path = project.root / source
        try:
            local_source = source_path.relative_to(project.output_root).as_posix()
        except ValueError as exc:
            raise ValueError('Tệp nguồn không thuộc phiên bản dự án đang mở.') from exc
        files.update(dict.fromkeys(_owned_files(project.output_root, volume, local_source, set())))
    for prefix in ('analysis_background:', 'quick_voice_approved:'):
        db.execute(f'DELETE FROM settings WHERE name IN (SELECT ? || id FROM chapters WHERE {scope})',
                   (prefix, *params))
    for cid in chapter_ids:
        db.execute("DELETE FROM settings WHERE name LIKE ?", (f'omni_voice_design:%:{cid}',))
    db.execute(f'DELETE FROM volume_prescans WHERE {scope}', params)
    for table in (
        'chapter_audio_cues', 'chapter_audio_index', 'facts', 'spans',
        'chapter_runs', 'work', 'audio', 'script_chunks', 'script_warnings', 'chapter_povs',
    ):
        db.execute(f'DELETE FROM {table} WHERE chapter IN ({chapters})', params)
    db.execute(f'DELETE FROM chapters WHERE {scope}', params)


def delete(project: Project, volume: int) -> None:
    db = project.db
    with file_transaction(project, volume) as files:
        row = db.execute('SELECT source_path FROM volumes WHERE id=?', (volume,)).fetchone()
        if row is None:
            raise ValueError('Tập không tồn tại.')
        last = not db.execute('SELECT 1 FROM volumes WHERE id<>? LIMIT 1', (volume,)).fetchone()
        delete_chapters(project, volume, files, source=row[0])
        collect_exports(project, volume == 1 or last, files)
        collect_audio_exports(project, volume, files)
        keys = [f'volume_summary:{volume}']
        if volume == 1 or last:
            keys.append('source_sha256')
        if last:
            keys.append('quick_import_state')
        db.executemany('DELETE FROM settings WHERE name=?', ((key,) for key in keys))
        db.execute("DELETE FROM settings WHERE name='quick_run_volume' AND value=?", (str(volume),))
        db.execute('DELETE FROM volumes WHERE id=?', (volume,))
