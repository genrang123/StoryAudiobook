"""Display names are project metadata, never filesystem paths."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from .store import Project, language_code


def checked_title(value: str) -> str:
    title = value.strip()
    if not title or len(title) > 160 or any(ord(c) < 32 for c in title):
        raise ValueError('Nhập tên bộ truyện từ 1 đến 160 ký tự trên một dòng.')
    return title


def destination(library: Path) -> Path:
    library.mkdir(parents=True, exist_ok=True)
    return library / f'bo-{uuid4().hex}'


def create_named(library: Path, title: str) -> Project:
    title = checked_title(title)
    project = Project(destination(library), create=True)
    try:
        project.set_setting('project_title', title)
        set_display_title(project, title)
    except BaseException:
        project.close()
        raise
    return project


def set_display_title(project: Project, title: str) -> str:
    """Atomically store the canonical project-wide display title across all runs."""
    from .project_runs import set_project_metadata

    clean = checked_title(title)
    set_project_metadata(project, 'project_title', clean)
    return clean


def project_display_title(project: Project) -> str:
    """Read the canonical project-wide display title for an open Project with legacy fallback."""
    from .project_runs import read_project_metadata

    try:
        canonical = read_project_metadata(project.root, 'project_title')
        if canonical:
            return canonical
    except (OSError, sqlite3.Error, TypeError, ValueError):
        pass
    return project.setting('project_title', project.root.name) or project.root.name


def _active_db_path(root: Path) -> tuple[int, Path]:
    from .project_runs import run_paths, safe_database_path

    resolved_root = root.resolve()
    number = 1
    catalog = safe_database_path(resolved_root, resolved_root / '.project-runs' / 'catalog.sqlite3')
    if catalog.is_file():
        with closing(sqlite3.connect(catalog.as_uri() + '?mode=ro', uri=True, timeout=0.1)) as db:
            row = db.execute('SELECT number FROM runs WHERE active=1').fetchone()
        if row is None:
            raise ValueError('Chưa có lượt chạy đang dùng.')
        number = int(row[0])
    database, _ = run_paths(resolved_root, number)
    return number, database


def display_title(root: Path) -> str:
    from .project_runs import read_project_metadata

    try:
        canonical = read_project_metadata(root, 'project_title')
        if canonical:
            return canonical
        _, database = _active_db_path(root)
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=0.1)) as db:
            row = db.execute("SELECT value FROM settings WHERE name='project_title'").fetchone()
        if row and row[0]:
            return row[0]
    except (OSError, sqlite3.Error, TypeError, ValueError):
        pass
    return root.name


def database_progress_summary(db: sqlite3.Connection, number: int) -> str:
    """Summarize the active run using its already-open database."""
    try:
        volumes, = db.execute('SELECT count(*) FROM volumes').fetchone()
        language_row = db.execute("SELECT value FROM settings WHERE name='target_language'").fetchone()
        target_language = language_code(language_row[0] if language_row and language_row[0] else 'vi')
        total, included = db.execute(
            "SELECT count(*),coalesce(sum(included AND trim(text, char(9,10,13,32))<>''),0) FROM active_chapters"
        ).fetchone()
        audio, = db.execute(
            "SELECT count(*) FROM active_chapters c JOIN audio a ON a.chapter=c.id "
            "WHERE c.included AND trim(c.text, char(9,10,13,32))<>'' AND a.version=? AND a.current=1",
            (target_language,),
        ).fetchone()
        return f'{volumes} tập · {total} chương · Audio đã ghi nhận {audio}/{included} · Phiên bản {number}'
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return 'Mở dự án để xem tiến độ'


def progress_summary(root: Path) -> str:
    """Read library metadata without opening/migrating a project or loading its text."""
    try:
        number, database = _active_db_path(root)
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=0.1)) as db:
            return database_progress_summary(db, number)
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return 'Mở dự án để xem tiến độ'
