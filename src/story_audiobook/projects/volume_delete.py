"""Remove one volume's rows and files under the project's exclusive writer lock."""
from __future__ import annotations

import hashlib
import re
import stat
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .store import Project

__all__ = ['check_interrupted', 'collect_audio_exports', 'collect_exports', 'file_transaction', 'delete_chapters',
           'delete', '_owned_files']

_STAGE = '.volume-delete'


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
            if not re.fullmatch(r'[a-z]{2,8}(?:-[a-z0-9]{1,8})*', folder.name):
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
    exports = [('ban-dich-bo.vi.txt', 'series_export_sha256')]
    if include_single:
        exports.append(('ban-dich.vi.txt', 'quick_export_sha256'))
    for name, key in exports:
        path = project.output_root / name
        digest = project.setting(key)
        if digest and not path.is_symlink() and stat.S_ISREG(_mode(path)):
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() == digest:
                    files[path] = digest
                    project.db.execute('DELETE FROM settings WHERE name=?', (key,))


def collect_audio_exports(project: Project, volume: int, files: dict[Path, str | None]) -> None:
    project.db.execute(
        "DELETE FROM settings WHERE name LIKE ? OR name LIKE ?",
        (f'audio_export:%:{volume}', 'audio_export:%:all'),
    )
    files.update(dict.fromkeys(_owned_files(
        project.output_root, volume, None, {f'tap-{volume:04d}.mp3', 'toan-bo.mp3'}
    )))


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


def delete_chapters(project: Project, volume: int, files: dict[Path, str | None], *,
                    run: int | None = None, source: str | None = None) -> None:
    db = project.db
    scope = 'volume_id=?' if run is None else 'volume_id=? AND run_number=?'
    params = (volume,) if run is None else (volume, run)
    chapters = f'SELECT id FROM chapters WHERE {scope}'
    chapter_ids = [cid for cid, in db.execute(chapters, params)]
    names = {f'{cid:04d}.mp3' for cid in chapter_ids}
    files.update(dict.fromkeys(_owned_files(project.output_root, volume, None, names)))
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
