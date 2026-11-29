"""Display names are project metadata, never filesystem paths."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from .store import Project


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
    except BaseException:
        project.close()
        raise
    return project


def display_title(root: Path) -> str:
    try:
        uri = (root.resolve() / 'project.db').as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=0.1)) as db:
            row = db.execute("SELECT value FROM settings WHERE name='project_title'").fetchone()
        if row and row[0]:
            return row[0]
    except (OSError, sqlite3.Error):
        pass
    return root.name
