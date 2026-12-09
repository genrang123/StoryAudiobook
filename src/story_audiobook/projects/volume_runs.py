"""Select the live chapters for one volume. Stop project workers before switching runs."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from . import volume_delete

if TYPE_CHECKING:
    from .importers import DraftChapter
    from .store import Project


_RUN_TABLE = '''
CREATE TABLE volume_runs (
    volume_id INTEGER NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
    number INTEGER NOT NULL CHECK(number>0), created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0,1)),
    main INTEGER NOT NULL DEFAULT 0 CHECK(main IN (0,1)), PRIMARY KEY(volume_id,number));
CREATE UNIQUE INDEX one_active_run ON volume_runs(volume_id) WHERE active;
CREATE UNIQUE INDEX one_main_run ON volume_runs(volume_id) WHERE main;
CREATE TRIGGER start_initial_run AFTER INSERT ON volumes BEGIN
    INSERT INTO volume_runs(volume_id,number,active,main) VALUES (NEW.id,1,1,1);
END;
'''

_CHAPTER_COLUMNS = '''(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, text TEXT NOT NULL,
    included INTEGER NOT NULL, volume_id INTEGER NOT NULL DEFAULT 1, run_number INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY(volume_id,run_number) REFERENCES volume_runs(volume_id,number));'''

_ACTIVE_VIEW = '''
CREATE INDEX chapters_by_volume ON chapters(volume_id,run_number);
CREATE VIEW active_chapters AS SELECT c.* FROM chapters c JOIN volume_runs r
    ON (c.volume_id,c.run_number)=(r.volume_id,r.number) WHERE r.active;
'''

SCHEMA = _RUN_TABLE + 'CREATE TABLE chapters ' + _CHAPTER_COLUMNS + _ACTIVE_VIEW

# SQLite cannot add AUTOINCREMENT or the composite foreign key with ALTER COLUMN.
MIGRATE_V6 = _RUN_TABLE + '''
INSERT INTO volume_runs(volume_id,number,active,main) SELECT id,1,1,1 FROM volumes;
CREATE TABLE chapters_v7 ''' + _CHAPTER_COLUMNS + '''
INSERT INTO chapters_v7(id,title,text,included,volume_id) SELECT id,title,text,included,volume_id FROM chapters;
DROP TABLE chapters;
ALTER TABLE chapters_v7 RENAME TO chapters;
''' + _ACTIVE_VIEW + 'PRAGMA user_version = 7;'


@dataclass(frozen=True)
class Run:
    number: int
    created: str
    active: bool
    main: bool


def list_runs(project: Project, volume_id: int) -> list[Run]:
    with project.script_lock:
        return [Run(n, created, bool(active), bool(main)) for n, created, active, main in project.db.execute(
            'SELECT number,created,active,main FROM volume_runs WHERE volume_id=? ORDER BY number', (volume_id,))]


def _add(project: Project, volume_id: int, created: str | None = None) -> int:
    highest, = project.db.execute('SELECT max(number) FROM volume_runs WHERE volume_id=?', (volume_id,)).fetchone()
    if highest is None:
        raise ValueError('Tập không tồn tại.')
    if project.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='retired_run_numbers'").fetchone():
        row = project.db.execute('SELECT highest FROM retired_run_numbers WHERE volume_id=?', (volume_id,)).fetchone()
        if row:
            highest = max(highest, row[0])
    number = highest + 1
    project.db.execute('INSERT INTO volume_runs(volume_id,number,created) VALUES (?,?,coalesce(?,CURRENT_TIMESTAMP))',
                       (volume_id, number, created))
    return number


def add_import_run(project: Project, volume_id: int, chapters: list[DraftChapter], *,
                   created: str | None = None) -> tuple[int, list[int]]:
    """Allocate an inactive run in the caller's transaction; return IDs in draft order."""
    from .store import _check_chapters

    if not project.db.in_transaction:
        raise ValueError('Cần mở giao dịch trước khi nhập lượt chạy.')
    _check_chapters(chapters)
    number = _add(project, volume_id, created)
    project.insert_chapters(volume_id, chapters, number)
    ids = project.db.execute('SELECT id FROM chapters WHERE volume_id=? AND run_number=? ORDER BY id',
                             (volume_id, number))
    return number, [cid for cid, in ids]


def _require_run(project: Project, volume_id: int, number: int) -> Run:
    for run in list_runs(project, volume_id):
        if run.number == number:
            return run
    raise ValueError('Lượt chạy không tồn tại trong tập này.')


def _select(project: Project, volume_id: int, number: int, files: dict[Path, str | None]) -> None:
    db = project.db
    db.execute('UPDATE volume_runs SET active=0 WHERE volume_id=? AND active', (volume_id,))
    db.execute('UPDATE volume_runs SET active=1 WHERE volume_id=? AND number=?', (volume_id, number))
    db.execute('DELETE FROM settings WHERE name=?', (f'volume_summary:{volume_id}',))
    # Ensure stale non-edited translations in the reactivated run cannot leave
    # translation status or audio marked fresh.
    db.execute(
        """UPDATE chapter_runs SET state='pending'
           WHERE chapter IN (SELECT id FROM chapters WHERE volume_id=? AND run_number=?)
             AND kind='translate' AND state='done'
             AND EXISTS (
                 SELECT 1 FROM spans s
                 JOIN translations t ON t.span = s.id AND t.language = chapter_runs.version
                 WHERE s.chapter = chapter_runs.chapter AND t.stale = 1 AND t.edited IS NULL
             )""",
        (volume_id, number),
    )
    db.execute(
        """UPDATE audio SET current=0
           WHERE chapter IN (SELECT id FROM chapters WHERE volume_id=? AND run_number=?)
             AND current=1
             AND EXISTS (
                 SELECT 1 FROM spans s
                 JOIN translations t ON t.span = s.id AND t.language = audio.version
                 WHERE s.chapter = audio.chapter AND t.stale = 1 AND t.edited IS NULL
             )""",
        (volume_id, number),
    )
    volume_delete.collect_exports(project, volume_id == 1, files)


def new_run(project: Project, volume_id: int) -> None:
    """Copy only the selected chapter drafts, leaving their output and main marker alone."""
    with volume_delete.file_transaction(project, volume_id) as files:
        number = _add(project, volume_id)
        project.db.execute('''INSERT INTO chapters(volume_id,run_number,title,text,included)
            SELECT volume_id,?,title,text,included FROM active_chapters WHERE volume_id=? ORDER BY id''',
                           (number, volume_id))
        _select(project, volume_id, number, files)


def select_run(project: Project, volume_id: int, number: int) -> None:
    with volume_delete.file_transaction(project, volume_id) as files:
        if not _require_run(project, volume_id, number).active:
            _select(project, volume_id, number, files)


def set_main(project: Project, volume_id: int, number: int) -> None:
    with volume_delete.file_transaction(project, volume_id):
        if not _require_run(project, volume_id, number).main:
            project.db.execute('UPDATE volume_runs SET main=0 WHERE volume_id=? AND main', (volume_id,))
            project.db.execute('UPDATE volume_runs SET main=1 WHERE volume_id=? AND number=?', (volume_id, number))


def delete_run(project: Project, volume_id: int, number: int) -> None:
    """Delete a non-main run and its output. Stop project workers before calling."""
    db = project.db
    with volume_delete.file_transaction(project, volume_id) as files:
        target = _require_run(project, volume_id, number)
        if target.main:
            raise ValueError('Không thể xóa lượt chạy chính.')
        main = db.execute('SELECT number FROM volume_runs WHERE volume_id=? AND main', (volume_id,)).fetchone()
        if main is None:
            raise ValueError('Không thể xóa lượt chạy khi tập không có lượt chính để giữ lại.')
        if target.active:
            _select(project, volume_id, main[0], files)
        volume_delete.delete_chapters(project, volume_id, files, run=number)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='legacy_origins'").fetchone():
            db.execute('DELETE FROM legacy_origins WHERE volume_id=? AND run=?', (volume_id, number))
        db.execute('DELETE FROM volume_runs WHERE volume_id=? AND number=?', (volume_id, number))
        # Keep this history out of settings: legacy imports copy the main project's settings.
        db.execute('''CREATE TABLE IF NOT EXISTS retired_run_numbers (
            volume_id INTEGER PRIMARY KEY REFERENCES volumes(id) ON DELETE CASCADE, highest INTEGER NOT NULL)''')
        db.execute('''INSERT INTO retired_run_numbers VALUES (?,?) ON CONFLICT(volume_id)
            DO UPDATE SET highest=max(highest,excluded.highest)''', (volume_id, number))
