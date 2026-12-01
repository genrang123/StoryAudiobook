"""Independent project databases. Stop workers and readers before changing versions."""
from __future__ import annotations

import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from . import volume_prescan

if TYPE_CHECKING:
    from .store import Project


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


def _paths(root: Path, number: int) -> tuple[Path, Path]:
    if type(number) is not int or number < 1:
        raise ValueError('Số lượt chạy không hợp lệ.')
    output = root if number == 1 else root / '.project-runs' / f'run-{number:06d}'
    return _database(root, output / 'project.db'), _safe(root, output)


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
    number, = project._run_catalog.execute('SELECT number FROM runs WHERE active=1').fetchone()
    return _paths(project.root, number)


def list_runs(project: Project) -> list[Run]:
    with project.script_lock:
        return [Run(n, created, bool(active), bool(main)) for n, created, active, main in
                project._owner._run_catalog.execute('SELECT number,created,active,main FROM runs ORDER BY number')]


def _require(project: Project, number: int) -> Run:
    _paths(project.root, number)
    for run in list_runs(project):
        if run.number == number:
            return run
    raise ValueError('Lượt chạy không tồn tại trong dự án.')


@contextmanager
def _exclusive(project: Project):
    with project.script_lock, project._binding_lock:
        if project._owner is not project or project._lock is None:
            raise ValueError('Cần mở dự án chính để thay đổi lượt chạy.')
        if project._binding_handles or project.db.in_transaction:
            raise ValueError('Hãy dừng tác vụ và đóng bộ đọc trước khi thay đổi lượt chạy.')
        old = project.db
        timeout, = old.execute('PRAGMA busy_timeout').fetchone()
        old.execute('PRAGMA busy_timeout=0')
        try:
            old.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as exc:
            raise ValueError('Dự án đang có tác vụ ghi dữ liệu.') from exc
        finally:
            old.execute(f'PRAGMA busy_timeout={timeout}')
        try:
            yield
        finally:
            old.rollback()
            if project.db is not old:
                old.close()


def _connect(project: Project, number: int) -> sqlite3.Connection:
    filename, _ = _paths(project.root, number)
    db = sqlite3.connect(filename.as_uri() + '?mode=rw', uri=True, timeout=30, check_same_thread=False)
    try:
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version == 10:
            with db:
                volume_prescan.migrate(db)
            version = 11
        if version != 11:
            raise ValueError('Phiên bản dữ liệu dự án không được hỗ trợ.')
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA journal_mode=WAL')
        with db:
            db.execute("UPDATE chapter_runs SET state='pending' WHERE state='running'")
        return db
    except BaseException:
        db.close()
        raise


def _bind(project: Project, number: int, db: sqlite3.Connection) -> None:
    project.database_path, project._output_root = _paths(project.root, number)
    project.db = db


def select_run(project: Project, number: int) -> None:
    with _exclusive(project):
        if _require(project, number).active:
            return
        db = _connect(project, number)
        try:
            with project._run_catalog:
                project._run_catalog.execute('UPDATE runs SET active=0 WHERE active=1')
                project._run_catalog.execute('UPDATE runs SET active=1 WHERE number=?', (number,))
            _bind(project, number, db)
        except BaseException:
            db.close()
            raise


def set_main(project: Project, number: int) -> None:
    with _exclusive(project):
        _require(project, number)
        with project._run_catalog:
            project._run_catalog.execute('UPDATE runs SET main=0 WHERE main=1')
            project._run_catalog.execute('UPDATE runs SET main=1 WHERE number=?', (number,))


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
            OR name IN ('quick_address_reviewed','quick_export_sha256','series_export_sha256')''')
    if db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('Dữ liệu nguồn của dự án không hợp lệ.')


def _copy_sources(project: Project, db: sqlite3.Connection, stage: Path, output: Path) -> None:
    for volume, relative in db.execute('SELECT id,source_path FROM volumes').fetchall():
        if relative is None:
            continue
        source = _safe(project.root, project.root / relative)
        if not source.is_file():
            raise ValueError(f'Không tìm thấy tệp nguồn: {source}')
        folder = _safe(project.root, stage / 'source')
        folder.mkdir(exist_ok=True)
        stem = 'original' if volume == 1 else f'volume-{volume:04d}'
        filename = stem + source.suffix.lower()
        shutil.copyfile(source, folder / filename)
        with db:
            db.execute('UPDATE volumes SET source_path=? WHERE id=?',
                       ((output / 'source' / filename).relative_to(project.root).as_posix(), volume))


def new_run(project: Project) -> None:
    with _exclusive(project):
        catalog = project._run_catalog
        with catalog:
            number, = catalog.execute('SELECT highest+1 FROM allocation WHERE id=1').fetchone()
            while _paths(project.root, number)[1].exists():
                number += 1
            catalog.execute('UPDATE allocation SET highest=? WHERE id=1', (number,))
        filename, output = _paths(project.root, number)
        stage = _safe(project.root, output.with_name('.creating-' + uuid.uuid4().hex))
        stage.mkdir()
        db = None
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
            db = _connect(project, number)
            with catalog:
                catalog.execute('UPDATE runs SET active=0 WHERE active=1')
                catalog.execute('INSERT INTO runs(number,active,main) VALUES (?,1,0)', (number,))
            published = True
            _bind(project, number, db)
        finally:
            if not published:
                if db is not None:
                    db.close()
                # Unpublished directories are left intact after a crash, never mistaken for a version.
                for folder in (stage, output):
                    if folder.exists():
                        _remove_directory(project.root, folder)


def _remove_directory(root: Path, folder: Path) -> None:
    _safe(root, folder)
    for path in folder.rglob('*'):
        _safe(root, path)
    shutil.rmtree(folder)


def delete_run(project: Project, number: int) -> None:
    with _exclusive(project):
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
            with project._run_catalog:
                project._run_catalog.execute('DELETE FROM runs WHERE number=?', (number,))
                if target.active:
                    project._run_catalog.execute('UPDATE runs SET active=1 WHERE number=?', (main,))
            if db is not None:
                _bind(project, main, db)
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
