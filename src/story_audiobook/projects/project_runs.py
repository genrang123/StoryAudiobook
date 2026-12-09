"""Independent project databases. Stop workers and readers before changing versions."""
from __future__ import annotations

import hashlib
import re
import shutil
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .store import Project

__all__ = ['Run', 'list_runs', 'select_run', 'set_main', 'new_run', 'delete_run',
           'is_internal_run_dir', 'safe_database_path', 'run_paths',
           'read_project_metadata', 'set_project_metadata',
           '_open_catalog', '_active_paths', '_paths']

_STAGING_DIR_RE = re.compile(r'^\.creating-[0-9a-f]{32}$')


@dataclass(frozen=True)
class Run:
    number: int
    created: str
    active: bool
    main: bool


def _safe(root: Path, path: Path) -> Path:
    if not path.is_relative_to(root):
        raise ValueError('Đường dẫn lượt chạy nằm ngoài dự án.')
    for part in (path, *path.parents):
        if part == root:
            break
        if part.is_symlink() or part.resolve() != part:
            raise ValueError(f'Đường dẫn lượt chạy không an toàn: {part}')
    return path


def _database(root: Path, path: Path) -> Path:
    _safe(root, path)
    for suffix in ('-wal', '-shm', '-journal'):
        _safe(root, path.with_name(path.name + suffix))
    return path


def safe_database_path(root: Path, path: Path) -> Path:
    """Validate that a SQLite database file and its journal sidecars have no symlinks outside root."""
    return _database(root, path)


def _paths(root: Path, number: int) -> tuple[Path, Path]:
    if type(number) is not int or number < 1:
        raise ValueError('Số lượt chạy không hợp lệ.')
    output = root if number == 1 else root / '.project-runs' / f'run-{number:06d}'
    return _database(root, output / 'project.db'), _safe(root, output)


def run_paths(root: Path, number: int) -> tuple[Path, Path]:
    """Return validated (database_path, output_dir) for a run number."""
    return _paths(root, number)


def is_internal_run_dir(root: Path, folder: Path) -> bool:
    """Return True if folder is a project run or interrupted-creation directory managed by .project-runs."""
    runs_dir = root / '.project-runs'
    if folder.parent != runs_dir or not (runs_dir / 'catalog.sqlite3').is_file():
        return False
    name = folder.name
    if name.startswith('run-'):
        suffix = name[4:]
        return len(suffix) >= 6 and suffix.isascii() and suffix.isdigit() and int(suffix) >= 2
    return _STAGING_DIR_RE.fullmatch(name) is not None


def _open_catalog(root: Path) -> sqlite3.Connection:
    folder = _safe(root, root / '.project-runs')
    folder.mkdir(exist_ok=True)
    filename = _database(root, folder / 'catalog.sqlite3')
    db = sqlite3.connect(filename, timeout=30, check_same_thread=False)
    try:
        with db:
            db.executescript('''BEGIN;
                CREATE TABLE IF NOT EXISTS runs (
                    number INTEGER PRIMARY KEY CHECK(number>0),
                    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    active INTEGER NOT NULL CHECK(active IN (0,1)),
                    main INTEGER NOT NULL CHECK(main IN (0,1)));
                CREATE UNIQUE INDEX IF NOT EXISTS active_project_run ON runs(active) WHERE active=1;
                CREATE UNIQUE INDEX IF NOT EXISTS main_project_run ON runs(main) WHERE main=1;
                CREATE TABLE IF NOT EXISTS allocation (id INTEGER PRIMARY KEY CHECK(id=1), highest INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS metadata (
                    name TEXT PRIMARY KEY,
                    value TEXT NOT NULL);
                INSERT OR IGNORE INTO allocation VALUES (1,1);
                INSERT INTO runs(number,active,main) SELECT 1,1,1 WHERE NOT EXISTS (SELECT 1 FROM runs);
                COMMIT;''')
        if db.execute('SELECT sum(active),sum(main) FROM runs').fetchone() != (1, 1):
            raise ValueError('Danh mục lượt chạy không hợp lệ.')
        return db
    except BaseException:
        db.close()
        raise


def _active_paths(project: Project) -> tuple[Path, Path]:
    number, = project.run_catalog.execute('SELECT number FROM runs WHERE active=1').fetchone()
    return _paths(project.root, number)


def read_project_metadata(root: Path, name: str) -> str | None:
    """Read one project-wide metadata value from catalog.sqlite3 without mutating disk."""
    resolved_root = root.resolve()
    catalog = safe_database_path(
        resolved_root,
        resolved_root / '.project-runs' / 'catalog.sqlite3',
    )
    if not catalog.is_file():
        return None
    with closing(sqlite3.connect(catalog.as_uri() + '?mode=ro', uri=True, timeout=0.2)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata'"
        ).fetchone():
            return None
        row = db.execute('SELECT value FROM metadata WHERE name=?', (name,)).fetchone()
    return str(row[0]) if row and row[0] else None


def set_project_metadata(project: Project, name: str, value: str) -> None:
    """Atomically store one project-wide metadata value in catalog.sqlite3."""
    with project.script_lock:
        with project.run_catalog:
            project.run_catalog.execute(
                'CREATE TABLE IF NOT EXISTS metadata (name TEXT PRIMARY KEY, value TEXT NOT NULL)'
            )
            project.run_catalog.execute(
                'INSERT INTO metadata(name, value) VALUES (?, ?) '
                'ON CONFLICT(name) DO UPDATE SET value=excluded.value',
                (name, value),
            )


def list_runs(project: Project) -> list[Run]:
    with project.script_lock:
        return [Run(n, created, bool(active), bool(main)) for n, created, active, main in
                project.run_catalog.execute('SELECT number,created,active,main FROM runs ORDER BY number')]


def _require(project: Project, number: int) -> Run:
    _paths(project.root, number)
    for run in list_runs(project):
        if run.number == number:
            return run
    raise ValueError('Lượt chạy không tồn tại trong dự án.')




def _connect(project: Project, number: int) -> sqlite3.Connection:
    from . import store

    filename, output = _paths(project.root, number)
    db = sqlite3.connect(filename.as_uri() + '?mode=rw', uri=True, timeout=30, check_same_thread=False)
    try:
        store.migrate_database(db, project.root)
        store.recover_pending_appends(project.root, output, db)
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA journal_mode=WAL')
        with db:
            db.execute("UPDATE chapter_runs SET state='pending' WHERE state='running'")
            if store.table_exists(db, 'studio_job'):
                db.execute("UPDATE studio_job SET state='paused' WHERE state IN ('running','pausing')")
        return db
    except BaseException:
        db.close()
        raise




def select_run(project: Project, number: int) -> None:
    with project.exclusive_run_change():
        if _require(project, number).active:
            return
        db = _connect(project, number)
        try:
            with project.run_catalog:
                project.run_catalog.execute('UPDATE runs SET active=0 WHERE active=1')
                project.run_catalog.execute('UPDATE runs SET active=1 WHERE number=?', (number,))
            project.bind_run(number, db)
        except BaseException:
            db.close()
            raise


def set_main(project: Project, number: int) -> None:
    with project.exclusive_run_change():
        _require(project, number)
        with project.run_catalog:
            project.run_catalog.execute('UPDATE runs SET main=0 WHERE main=1')
            project.run_catalog.execute('UPDATE runs SET main=1 WHERE number=?', (number,))


def _sources_only(db: sqlite3.Connection) -> None:
    # The original database keeps every legacy history. Only this backup is pruned.
    db.execute('PRAGMA foreign_keys=OFF')
    with db:
        tables = [name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for name in tables:
            if name not in {'settings', 'consent', 'volumes', 'volume_runs', 'chapters', 'sqlite_sequence'}:
                db.execute('DELETE FROM "' + name.replace('"', '""') + '"')
        db.execute('DELETE FROM chapters WHERE id NOT IN (SELECT id FROM active_chapters)')
        db.execute('DELETE FROM volume_runs')
        db.execute('INSERT INTO volume_runs(volume_id,number,active,main) SELECT id,1,1,1 FROM volumes')
        db.execute('UPDATE chapters SET run_number=1')
        db.execute('''DELETE FROM settings WHERE name LIKE 'approved:%'
            OR name LIKE 'analysis_background:%' OR name LIKE 'volume_summary:%'
            OR name LIKE 'registry_legacy_%' OR name LIKE 'omni_voice_design:%'
            OR name LIKE 'voice_work:%' OR name LIKE 'quick_voice_approved%'
            OR name LIKE 'audio_export:%' OR name LIKE 'chapter_audio_receipt:%'
            OR name IN ('quick_address_reviewed','quick_export_sha256','series_export_sha256')''')
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('Dữ liệu nguồn của dự án không hợp lệ.')


def _copy_sources(project: Project, db: sqlite3.Connection, stage: Path, output: Path) -> None:
    for volume, relative, expected_digest in db.execute(
        'SELECT id,source_path,source_sha256 FROM volumes ORDER BY id'
    ).fetchall():
        if relative is None:
            continue
        source = _safe(project.root, project.root / relative)
        if not source.is_file():
            raise ValueError(f'Không tìm thấy tệp nguồn: {source}')
        if not expected_digest:
            raise ValueError(f'Thiếu mã kiểm tra tệp nguồn của tập {volume}: {source}')
        folder = _safe(project.root, stage / 'source')
        folder.mkdir(exist_ok=True)
        stem = 'original' if volume == 1 else f'volume-{volume:04d}'
        filename = stem + source.suffix.lower()
        dest = _safe(project.root, folder / filename)
        shutil.copyfile(source, dest)
        with dest.open('rb') as stream:
            copied_digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if copied_digest != expected_digest:
            raise ValueError(
                f'Tệp nguồn của tập {volume} đã thay đổi so với bản đã lưu: {source}'
            )
        with db:
            db.execute('UPDATE volumes SET source_path=? WHERE id=?',
                       ((output / 'source' / filename).relative_to(project.root).as_posix(), volume))


def new_run(project: Project) -> None:
    with project.exclusive_run_change():
        catalog = project.run_catalog
        with catalog:
            number, = catalog.execute('SELECT highest+1 FROM allocation WHERE id=1').fetchone()
            while _paths(project.root, number)[1].exists():
                number += 1
            catalog.execute('UPDATE allocation SET highest=? WHERE id=1', (number,))
        _, output = _paths(project.root, number)
        stage = _safe(project.root, output.with_name('.creating-' + uuid.uuid4().hex))
        stage.mkdir()
        db = None
        renamed = False
        published = False
        try:
            backup = sqlite3.connect(stage / 'project.db')
            try:
                source = sqlite3.connect(project.database_path.as_uri() + '?mode=ro', uri=True)
                try:
                    source.backup(backup)
                finally:
                    source.close()
                _sources_only(backup)
                _copy_sources(project, backup, stage, output)
                backup.execute('PRAGMA journal_mode=DELETE')
            finally:
                backup.close()
            stage.rename(output)
            renamed = True
            db = _connect(project, number)
            with catalog:
                catalog.execute('UPDATE runs SET active=0 WHERE active=1')
                catalog.execute('INSERT INTO runs(number,active,main) VALUES (?,1,0)', (number,))
            published = True
            project.bind_run(number, db)
        finally:
            if not published:
                if db is not None:
                    db.close()
                # Unpublished directories are left intact after a crash, never mistaken for a version.
                if stage.exists():
                    _remove_directory(project.root, stage)
                if renamed and output.exists():
                    _remove_directory(project.root, output)


def _remove_directory(root: Path, folder: Path) -> None:
    _safe(root, folder)
    for path in folder.rglob('*'):
        _safe(root, path)
    shutil.rmtree(folder)


def delete_run(project: Project, number: int) -> None:
    with project.exclusive_run_change():
        target = _require(project, number)
        if target.main:
            raise ValueError('Không thể xóa lượt chạy chính.')
        _, output = _paths(project.root, number)
        if number != 1:
            for path in output.rglob('*'):
                _safe(project.root, path)
        main = next(run.number for run in list_runs(project) if run.main)
        db = _connect(project, main) if target.active else None
        try:
            with project.run_catalog:
                project.run_catalog.execute('DELETE FROM runs WHERE number=?', (number,))
                if target.active:
                    project.run_catalog.execute('UPDATE runs SET active=1 WHERE number=?', (main,))
            if db is not None:
                project.bind_run(main, db)
        except BaseException:
            if db is not None:
                db.close()
            raise
        # Keep the original database and its historical output even when hidden from the catalog.
        # Close the active database before removing its directory on Windows.
        if number != 1 and not target.active:
            _remove_directory(project.root, output)
    if number != 1 and target.active:
        _remove_directory(project.root, output)
