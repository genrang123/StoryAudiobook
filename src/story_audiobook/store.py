from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import sys
import threading
import weakref
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from . import project_runs, registry as character_registry, volume_delete, volume_prescan, volume_runs

if TYPE_CHECKING:
    from .importers import DraftChapter

__all__ = ['Volume', 'Chapter', 'Span', 'AnalysisSpan', 'StoryFact', 'Project',
           'language_code', '_name_key', '_check_chapters']


_READING_PAUSES = '''CREATE TABLE reading_pauses (
    chapter INTEGER NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    version TEXT NOT NULL, unit INTEGER NOT NULL, offset INTEGER NOT NULL,
    level TEXT NOT NULL CHECK(level IN ('shorter','longer')),
    PRIMARY KEY(chapter,version,unit,offset))'''

_SCENE_RESULTS = '''
CREATE TABLE scene_results (
    span INTEGER PRIMARY KEY REFERENCES spans(id) ON DELETE CASCADE,
    evidence_start INTEGER, evidence_end INTEGER,
    CHECK((evidence_start IS NULL AND evidence_end IS NULL) OR
          (evidence_start IS NOT NULL AND evidence_end IS NOT NULL AND
           evidence_start >= 0 AND evidence_start < evidence_end)));
CREATE INDEX scene_review_spans ON spans(chapter,start) WHERE role='review' AND manual=0;
'''

_SUGGESTION_REJECTIONS = '''CREATE TABLE IF NOT EXISTS suggestion_rejections (
    first INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    second INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    PRIMARY KEY(first,second), CHECK(first < second))'''

_ADDRESS_RULES = '''CREATE TABLE IF NOT EXISTS address_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version TEXT NOT NULL,
    speaker INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    target_kind TEXT NOT NULL CHECK(target_kind IN ('character','group','self','unknown')),
    target INTEGER REFERENCES characters(id) ON DELETE CASCADE,
    scope TEXT NOT NULL CHECK(scope IN ('default','scene','from_marker')),
    chapter INTEGER REFERENCES chapters(id) ON DELETE CASCADE,
    start_offset INTEGER,
    end_offset INTEGER,
    self_term TEXT NOT NULL DEFAULT '',
    address_term TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    manual INTEGER NOT NULL DEFAULT 1,
    approved INTEGER NOT NULL DEFAULT 1,
    CHECK((target_kind = 'character') = (target IS NOT NULL)),
    CHECK(
        (scope = 'default' AND chapter IS NULL AND start_offset IS NULL AND end_offset IS NULL) OR
        (scope = 'scene' AND chapter IS NOT NULL AND start_offset IS NOT NULL AND end_offset IS NOT NULL AND start_offset >= 0 AND start_offset < end_offset) OR
        (scope = 'from_marker' AND chapter IS NOT NULL AND start_offset IS NOT NULL AND end_offset IS NULL AND start_offset >= 0)
    ));
CREATE UNIQUE INDEX IF NOT EXISTS address_rules_slot ON address_rules(
    version,speaker,target_kind,coalesce(target,-1),scope,
    coalesce(chapter,-1),coalesce(start_offset,-1),coalesce(end_offset,-1));
CREATE INDEX IF NOT EXISTS address_rules_lookup ON address_rules(version,speaker,target_kind,target);
'''

_SCENE_ELIGIBLE = '''s.chapter=? AND s.role='review' AND s.manual=0
    AND NOT EXISTS (SELECT 1 FROM translations t WHERE t.span=s.id AND t.edited IS NOT NULL)
    AND NOT EXISTS (SELECT 1 FROM scene_results r WHERE r.span=s.id)'''
_SCENE_GOAL_ELIGIBLE = '''s.chapter=? AND s.role='review'
    AND NOT EXISTS (SELECT 1 FROM scene_results r WHERE r.span=s.id AND r.evidence_start IS NOT NULL)'''


_VOLUMES = '''CREATE TABLE IF NOT EXISTS volumes (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, source_name TEXT,
    source_path TEXT UNIQUE, source_sha256 TEXT UNIQUE)'''

_VOICES = '''CREATE TABLE voices (engine TEXT NOT NULL, version TEXT NOT NULL,
    role TEXT NOT NULL, model TEXT NOT NULL, voice TEXT NOT NULL, locked INTEGER NOT NULL,
    PRIMARY KEY(engine,version,role))'''

_SCHEMA = _VOLUMES + ';\n' + volume_runs.SCHEMA + _VOICES + ';\n' + '''
CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE aliases (name TEXT NOT NULL, folded TEXT NOT NULL, character INTEGER NOT NULL
    REFERENCES characters(id) ON DELETE CASCADE, PRIMARY KEY (folded,character));
CREATE TABLE spans (id INTEGER PRIMARY KEY AUTOINCREMENT, chapter INTEGER NOT NULL REFERENCES chapters(id),
    start INTEGER NOT NULL, end INTEGER NOT NULL, role TEXT NOT NULL,
    character INTEGER REFERENCES characters(id), manual INTEGER NOT NULL DEFAULT 0,
    addressee_kind TEXT NOT NULL DEFAULT 'unknown' CHECK(addressee_kind IN ('character','group','self','unknown')),
    addressee INTEGER REFERENCES characters(id), addressee_manual INTEGER NOT NULL DEFAULT 0,
    UNIQUE(chapter,start,end), CHECK(start >= 0 AND start < end),
    CHECK((addressee_kind = 'character') = (addressee IS NOT NULL)));
CREATE TABLE translations (span INTEGER NOT NULL REFERENCES spans(id) ON DELETE CASCADE,
    language TEXT NOT NULL, generated TEXT, edited TEXT, stale INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(span,language), CHECK(generated IS NOT NULL OR edited IS NOT NULL));
CREATE TABLE glossary (language TEXT NOT NULL, original TEXT NOT NULL, translated TEXT NOT NULL,
    PRIMARY KEY(language,original));
CREATE TABLE facts (chapter INTEGER NOT NULL REFERENCES chapters(id), unit INTEGER NOT NULL,
    start INTEGER NOT NULL, end INTEGER NOT NULL, kind TEXT NOT NULL, claim TEXT NOT NULL,
    provenance TEXT NOT NULL, UNIQUE(chapter,unit,start,end,kind,claim));
CREATE TABLE suggestions (source INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    target INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE, PRIMARY KEY(source,target));
CREATE TABLE consent (base TEXT PRIMARY KEY);
CREATE TABLE chapter_runs (chapter INTEGER NOT NULL REFERENCES chapters(id), kind TEXT NOT NULL,
    version TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(chapter,kind,version));
CREATE TABLE work (chapter INTEGER NOT NULL REFERENCES chapters(id), kind TEXT NOT NULL,
    version TEXT NOT NULL, unit INTEGER NOT NULL, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
    PRIMARY KEY(chapter,kind,version,unit));
CREATE TABLE audio (chapter INTEGER NOT NULL REFERENCES chapters(id), version TEXT NOT NULL,
    fingerprint TEXT NOT NULL, current INTEGER NOT NULL, PRIMARY KEY(chapter,version));
''' + _READING_PAUSES + ';\n' + _SCENE_RESULTS + _SUGGESTION_REJECTIONS + ';\n' + _ADDRESS_RULES + '''
PRAGMA user_version = 8;
'''

_EXTRA_INDEXES = (
    'CREATE INDEX IF NOT EXISTS spans_by_character ON spans(character)',
    'CREATE INDEX IF NOT EXISTS spans_by_addressee ON spans(addressee)',
    'CREATE INDEX IF NOT EXISTS spans_by_speaker_id ON spans(speaker_id)',
    'CREATE INDEX IF NOT EXISTS spans_by_pov_character_id ON spans(pov_character_id)',
    'CREATE INDEX IF NOT EXISTS aliases_by_character ON aliases(character)',
    'CREATE INDEX IF NOT EXISTS chapter_povs_by_pov ON chapter_povs(pov_character_id)',
    'CREATE INDEX IF NOT EXISTS address_rules_by_target ON address_rules(target)',
    'CREATE INDEX IF NOT EXISTS address_rules_by_chapter ON address_rules(chapter)',
    'CREATE INDEX IF NOT EXISTS translations_edited_by_lang ON translations(language, span) WHERE edited IS NOT NULL',
)


def ensure_indexes(db: sqlite3.Connection) -> None:
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='translations_edited_by_lang'").fetchone():
        return
    if db.in_transaction:
        for stmt in _EXTRA_INDEXES:
            db.execute(stmt)
    else:
        with db:
            for stmt in _EXTRA_INDEXES:
                db.execute(stmt)


def _migrate_volumes(db: sqlite3.Connection, root: Path) -> None:
    # Foreign keys are still off here: SQLite permits adding a non-null FK with
    # a default this way without rebuilding chapters or renumbering its children.
    with db:
        db.execute('BEGIN')
        db.execute(_VOLUMES)
        columns = {row[1] for row in db.execute('PRAGMA table_info(chapters)')}
        if 'volume_id' not in columns:
            db.execute('''ALTER TABLE chapters ADD COLUMN volume_id INTEGER
                NOT NULL DEFAULT 1 REFERENCES volumes(id)''')
        if (db.execute('SELECT 1 FROM chapters LIMIT 1').fetchone()
                and not db.execute('SELECT 1 FROM volumes LIMIT 1').fetchone()):
            folder = _portable_path(root, 'source')
            copies = [p for p in folder.glob('original*')
                      if p.stem == 'original' and p.is_file()]
            if len(copies) > 1:
                raise ValueError('Không xác định được tệp gốc của tập 1 trong thư mục source.')
            row = db.execute("SELECT value FROM settings WHERE name='source_sha256'").fetchone()
            digest = row[0] if row else None
            relative = None
            if copies:
                copy = _portable_path(folder, copies[0].name)
                with copy.open('rb') as stream:
                    copied_digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                if digest and digest != copied_digest:
                    raise ValueError('Tệp gốc của tập 1 không khớp với dữ liệu dự án.')
                digest = copied_digest
                relative = copy.relative_to(root).as_posix()
            db.execute('''INSERT INTO volumes(id,title,source_path,source_sha256)
                VALUES (1,'Tập 1',?,?)''', (relative, digest))
        db.execute('CREATE INDEX IF NOT EXISTS chapters_by_volume ON chapters(volume_id)')
        db.execute('PRAGMA user_version = 6')


def migrate_database(db: sqlite3.Connection, root: Path) -> None:
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version in (1, 2, 3, 4):
        steps: list[str] = []
        if version == 1:
            steps.append(_READING_PAUSES + ';\nUPDATE audio SET current=0;')
        if version in (1, 2):
            steps.append(_SCENE_RESULTS)
        if version in (1, 2, 3):
            steps.append(_SUGGESTION_REJECTIONS + ';')
        span_cols = {row[1] for row in db.execute('PRAGMA table_info(spans)')}
        if 'addressee_kind' not in span_cols:
            steps.append(
                "ALTER TABLE spans ADD COLUMN addressee_kind TEXT NOT NULL DEFAULT 'unknown';"
            )
        if 'addressee' not in span_cols:
            steps.append('ALTER TABLE spans ADD COLUMN addressee INTEGER REFERENCES characters(id);')
        if 'addressee_manual' not in span_cols:
            steps.append('ALTER TABLE spans ADD COLUMN addressee_manual INTEGER NOT NULL DEFAULT 0;')
        steps.append(_ADDRESS_RULES)
        steps.append('PRAGMA user_version = 5;')
        db.executescript('BEGIN;\n' + '\n'.join(steps) + '\nCOMMIT;')
        version = 5
    if version == 5:
        _migrate_volumes(db, root)
        version = 6
    if version == 6:
        db.executescript('BEGIN;\n' + volume_runs.MIGRATE_V6)
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Dữ liệu liên kết của dự án không hợp lệ.')
        db.commit()
        version = 7
    if version == 7:
        with db:
            db.execute('BEGIN')
            db.execute('ALTER TABLE voices RENAME TO voices_v7')
            db.execute(_VOICES)
            db.execute('''INSERT INTO voices(engine,version,role,model,voice,locked)
                SELECT CASE WHEN instr(model,':') > 0 THEN substr(model,1,instr(model,':')-1)
                            ELSE model END, version,role,model,voice,locked FROM voices_v7''')
            db.execute('DROP TABLE voices_v7')
            db.execute('PRAGMA user_version = 8')
        version = 8
    if version == 8:
        character_registry.migrate(db)
        version = 9
    if version in (9, 10):
        volume_prescan.migrate(db)
        version = 11
    if version != 11:
        raise ValueError('Phiên bản dữ liệu dự án không được hỗ trợ.')
    ensure_indexes(db)


@dataclass(frozen=True)
class Volume:
    id: int
    title: str


@dataclass(frozen=True)
class Chapter:
    id: int
    title: str
    text: str
    included: bool
    volume_id: int = 1


@dataclass(frozen=True)
class Span:
    id: int
    start: int
    end: int
    text: str
    role: str
    character_id: int | None
    manual: bool
    translation: str | None
    stale: bool
    addressee_kind: str = 'unknown'
    addressee_id: int | None = None
    addressee_manual: bool = False
    segment_type: str = ''
    speaker_id: str = ''
    emotion: str = ''
    pov_type: str = 'third_person'
    pov_character_id: str | None = None


@dataclass(frozen=True)
class AnalysisSpan:
    start: int
    end: int
    role: str
    speaker: str
    addressee_kind: str = 'unknown'
    addressee: str = ''


@dataclass(frozen=True)
class StoryFact:
    start: int
    end: int
    kind: str
    claim: str
    provenance: str


def _name_key(name: str) -> str:
    return character_registry.name_key(name)


def _name_ends(key: str) -> set[str]:
    words = key.split()
    return {words[0], words[-1]} if len(words) > 1 and all(word.isalpha() for word in words) else set()


def language_code(value: str) -> str:
    value = value.lower().strip()
    if not re.fullmatch(r'[a-z]{2,8}(?:-[a-z0-9]{1,8})*', value) or value == 'original':
        raise ValueError('Nhập mã ngôn ngữ, ví dụ vi, en hoặc zh.')
    return value


def _portable_path(root: Path, folder: str) -> Path:
    path = root / folder
    if path.is_symlink() or path.resolve().parent != root.resolve():
        raise ValueError('Đường dẫn trong dự án trỏ ra ngoài thư mục dự án.')
    return path


def _check_chapters(chapters: list[DraftChapter]) -> None:
    if not any(c.included and c.text.strip() for c in chapters):
        raise ValueError('Cần ít nhất một phần có nội dung được chọn.')


class Project:
    def __init__(self, root: Path, create: bool = False):
        self.root = root.resolve()
        self.script_lock = threading.RLock()
        self._binding_handles: weakref.WeakSet[Project] = weakref.WeakSet()
        self._binding_lock = threading.RLock()
        self._owner = self
        if create:
            self.root.mkdir(parents=True, exist_ok=True)
        filename = _portable_path(self.root, 'project.db')
        if (not create and not filename.is_file()) or (create and any(self.root.iterdir())):
            raise ValueError('Chọn thư mục trống để tạo dự án.' if create else 'Không tìm thấy project.db trong dự án.')
        self._lock: BinaryIO | None = _portable_path(self.root, '.project.lock').open('a+b')
        try:
            if sys.platform == 'win32':
                import msvcrt

                self._lock.seek(0)
                msvcrt.locking(self._lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self._lock.close()
            raise ValueError('Dự án đang mở trong một cửa sổ khác.') from exc
        try:
            self._run_catalog = project_runs._open_catalog(self.root)
            self.database_path, self._output_root = project_runs._active_paths(self)
            filename = self.database_path
            uri = filename.as_uri() + ('?mode=rwc' if create else '?mode=rw')
            volume_delete.check_interrupted(self.root)
            self.db = sqlite3.connect(uri, uri=True, timeout=30, check_same_thread=False)
            if create:
                self.db.executescript('BEGIN;\n' + _SCHEMA + '\nCOMMIT;')
            migrate_database(self.db, self.root)
            self.db.execute('PRAGMA foreign_keys = ON')
            self.db.execute('PRAGMA journal_mode = WAL')
            with self.db:
                self.db.execute("UPDATE chapter_runs SET state='pending' WHERE state='running'")
        except BaseException:
            self.close()
            raise

    @property
    def output_root(self) -> Path:
        return self._output_root

    @property
    def run_catalog(self) -> sqlite3.Connection:
        return self._owner._run_catalog

    def bind_run(self, number: int, db: sqlite3.Connection) -> None:
        self.database_path, self._output_root = project_runs._paths(self.root, number)
        self.db = db

    @contextmanager
    def exclusive_run_change(self) -> Generator[None]:
        with self.script_lock, self._binding_lock:
            if self._owner is not self or self._lock is None:
                raise ValueError('Cần mở dự án chính để thay đổi lượt chạy.')
            if self._binding_handles or self.db.in_transaction:
                raise ValueError('Hãy dừng tác vụ và đóng bộ đọc trước khi thay đổi lượt chạy.')
            old = self.db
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
                if self.db is not old:
                    old.close()

    def _open_bound(self, read_only: bool) -> Project:
        with self._owner._binding_lock:
            owner = self._owner
            if owner._lock is None:
                raise ValueError('Dự án đã đóng.')
            bound = Project.__new__(Project)
            bound.root = self.root
            bound.database_path = self.database_path
            bound._output_root = self.output_root
            bound._lock = None
            bound._owner = owner
            bound.script_lock = self.script_lock
            bound._binding_lock = owner._binding_lock
            bound._binding_handles = weakref.WeakSet()
            mode = 'ro' if read_only else 'rw'
            bound.db = sqlite3.connect(bound.database_path.as_uri() + f'?mode={mode}&cache=private',
                                       uri=True, timeout=0.1 if read_only else 30)
            try:
                bound.db.execute('PRAGMA foreign_keys = ON')
            except BaseException:
                bound.db.close()
                raise
            owner._binding_handles.add(bound)
            return bound

    def open_read_only(self) -> Project:
        """Read the current version without taking another project lock."""
        return self._open_bound(True)

    def open_worker(self) -> Project:
        """Bind a worker to the current version until the worker closes."""
        return self._open_bound(False)

    @contextmanager
    def script_transaction(self):
        with self.script_lock:
            if self.db.in_transaction:
                yield
            else:
                with self.db:
                    self.db.execute('BEGIN')
                    yield

    def __enter__(self) -> Project:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        with self.script_lock, self._owner._binding_lock:
            if self._owner is self and self._binding_handles:
                raise ValueError('Hãy đóng tác vụ và bộ đọc trước khi đóng dự án.')
            try:
                try:
                    if hasattr(self, 'db'):
                        self.db.close()
                finally:
                    if self._owner is self and hasattr(self, '_run_catalog'):
                        self._run_catalog.close()
            finally:
                if self._owner is not self:
                    self._owner._binding_handles.discard(self)
                if self._lock is not None:
                    self._lock.close()
                    self._lock = None

    def setting(self, name: str, default: str = '') -> str:
        row = self.db.execute('SELECT value FROM settings WHERE name=?', (name,)).fetchone()
        return row[0] if row else default

    def set_setting(self, name: str, value: str) -> None:
        if name == 'novel_id' and self.setting(name) != value:
            raise ValueError('ID truyện không thể thay đổi sau khi tạo dự án.')
        with self.script_transaction():
            self.db.execute('''INSERT INTO settings(name,value) VALUES (?,?)
                ON CONFLICT(name) DO UPDATE SET value=excluded.value''', (name, value))

    def chapters(self) -> list[Chapter]:
        return [Chapter(i, title, text, bool(included), volume) for i, title, text, included, volume in
                self.db.execute('SELECT id,title,text,included,volume_id FROM active_chapters ORDER BY volume_id,id')]

    def volumes(self) -> list[Volume]:
        return [Volume(*row) for row in self.db.execute('SELECT id,title FROM volumes ORDER BY id')]

    def chapter_volume(self, chapter_id: int) -> int:
        row = self.db.execute('SELECT volume_id FROM chapters WHERE id=?', (chapter_id,)).fetchone()
        if row is None:
            raise ValueError('Chương không tồn tại.')
        return row[0]

    def import_book(self, path: Path, chapters: list[DraftChapter]) -> None:
        if self.db.execute('SELECT 1 FROM volumes LIMIT 1').fetchone():
            raise ValueError('Dự án đã có truyện. Dùng chức năng thêm tập mới.')
        self.append_volume(path, chapters)

    def append_volume(self, source: Path, chapters: list[DraftChapter]) -> int:
        _check_chapters(chapters)
        volume = self.db.execute('SELECT coalesce(max(id),0)+1 FROM volumes').fetchone()[0]
        folder = _portable_path(self.output_root, 'source')
        folder.mkdir(exist_ok=True)
        stem = 'original' if volume == 1 else f'volume-{volume:04d}'
        copy = _portable_path(folder, stem + source.suffix.lower())
        with source.open('rb') as original:
            output = copy.open('x+b')
            try:
                with output:
                    shutil.copyfileobj(original, output)
                    output.seek(0)
                    digest = hashlib.file_digest(output, 'sha256').hexdigest()
            except BaseException:
                copy.unlink()
                raise
        try:
            with self.script_transaction():
                if self.db.execute('SELECT 1 FROM volumes WHERE source_sha256=?', (digest,)).fetchone():
                    raise ValueError('Tệp trùng nội dung với một tập đã có trong dự án.')
                self.db.execute('INSERT INTO volumes(id,title,source_name,source_path,source_sha256) '
                                'VALUES (?,?,?,?,?)', (volume, source.stem, source.name,
                                                       copy.relative_to(self.root).as_posix(), digest))
                self.insert_chapters(volume, chapters)
        except BaseException:
            copy.unlink()
            raise
        return volume

    def delete_volume(self, volume_id: int) -> None:
        """Remove one volume and its owned files. The caller must stop project workers first."""
        volume_delete.delete(self, volume_id)

    def insert_chapters(self, volume: int, chapters: list[DraftChapter], run: int = 1) -> None:
        self.db.executemany('INSERT INTO chapters(volume_id,run_number,title,text,included) VALUES (?,?,?,?,?)',
                            ((volume, run, c.title, c.text, c.included) for c in chapters))

    def edit_chapters(self, chapters: list[DraftChapter]) -> None:
        _check_chapters(chapters)
        volumes = self.volumes()
        if len(volumes) > 1:
            raise ValueError('Không thể chia lại toàn bộ chương khi dự án có nhiều tập.')
        if any(self.db.execute(f'SELECT 1 FROM {table} JOIN active_chapters ON active_chapters.id=chapter LIMIT 1')
               .fetchone() for table in ('work', 'spans')):
            raise ValueError('Không thể chia lại chương sau khi đã bắt đầu phân tích.')
        with self.script_transaction():
            self.db.execute('DELETE FROM chapters WHERE id IN (SELECT id FROM active_chapters)')
            if not volumes:
                self.db.execute("INSERT INTO volumes(id,title) VALUES (1,'Tập 1')")
            volume = volumes[0].id if volumes else 1
            run, = self.db.execute('SELECT number FROM volume_runs WHERE volume_id=? AND active', (volume,)).fetchone()
            self.insert_chapters(volume, chapters, run)

    def spans(self, chapter: int, target: str = '') -> list[Span]:
        text = self.db.execute('SELECT text FROM chapters WHERE id=?', (chapter,)).fetchone()[0]
        return [Span(i, start, end, text[start:end], role, char, bool(manual), translated, bool(stale),
                     akind, aid, bool(amanual), segment_type, speaker_id, emotion, pov_type, pov_character_id)
                for i, start, end, role, char, manual, translated, stale, akind, aid, amanual,
                    segment_type, speaker_id, emotion, pov_type, pov_character_id in self.db.execute('''
                    SELECT s.id,s.start,s.end,s.role,s.character,s.manual,
                           coalesce(t.edited,t.generated),t.stale,
                           s.addressee_kind,s.addressee,s.addressee_manual,
                           s.segment_type,s.speaker_id,s.emotion,s.pov_type,s.pov_character_id
                    FROM spans s LEFT JOIN translations t ON t.span=s.id AND t.language=?
                    WHERE s.chapter=? ORDER BY s.start''', (target, chapter))]

    def _scene_filter(self) -> str:
        return _SCENE_GOAL_ELIGIBLE if self.setting('goal_mode') == '1' else _SCENE_ELIGIBLE

    def scene_targets(self, chapter: int) -> list[Span]:
        rows = self.db.execute(f'''SELECT s.id,s.start,s.end,s.character,s.addressee_kind,s.addressee,s.addressee_manual
            FROM spans s WHERE {self._scene_filter()} ORDER BY s.start''', (chapter,)).fetchall()
        if not rows:
            return []
        text = self.db.execute('SELECT text FROM chapters WHERE id=?', (chapter,)).fetchone()[0]
        return [Span(i, start, end, text[start:end], 'review', char, False, None, False,
                     akind, aid, bool(amanual))
                for i, start, end, char, akind, aid, amanual in rows]

    def save_scene_result(self, chapter: int, span_id: int, character_id: int | None,
                          evidence_start: int | None, evidence_end: int | None) -> None:
        """Record one attempt in the caller's transaction using chapter-relative [start, end) offsets."""
        goal = self.setting('goal_mode') == '1'
        eligible = _SCENE_GOAL_ELIGIBLE if goal else _SCENE_ELIGIBLE
        if not self.db.execute(f'''SELECT 1 FROM spans s WHERE {eligible} AND s.id=?''',
                               (chapter, span_id)).fetchone():
            return
        if character_id is None:
            if goal:
                raise ValueError('Chế độ GOAL yêu cầu xác định người nói, không được bỏ trống.')
            if evidence_start is not None or evidence_end is not None:
                raise ValueError('Không thể lưu căn cứ khi chưa xác định người nói.')
        else:
            text = self.db.execute('SELECT text FROM chapters WHERE id=?', (chapter,)).fetchone()[0]
            if (evidence_start is None or evidence_end is None
                    or not 0 <= evidence_start < evidence_end <= len(text)):
                raise ValueError('Căn cứ gán vai không nằm trong nguyên văn chương.')
            self._change_speaker(span_id, chapter, 'character', character_id, False)
            if goal:
                self.db.execute('UPDATE translations SET stale=0 WHERE span=? AND edited IS NOT NULL', (span_id,))
            self.db.execute('''UPDATE chapter_runs SET state='pending'
                WHERE chapter=? AND kind='audio' ''', (chapter,))
            self.db.execute('''UPDATE chapter_runs SET state='pending'
                WHERE chapter=? AND kind='translate' AND (
                    ? = 0 OR EXISTS (
                        SELECT 1 FROM translations t WHERE t.span=? AND t.language=chapter_runs.version AND t.edited IS NULL
                    ) OR NOT EXISTS (
                        SELECT 1 FROM translations t WHERE t.span=? AND t.language=chapter_runs.version
                    )
                )''', (chapter, int(goal), span_id, span_id))
        self.db.execute('INSERT OR REPLACE INTO scene_results VALUES (?,?,?)',
                        (span_id, evidence_start, evidence_end))

    def scene_evidence(self, span_id: int) -> str:
        row = self.db.execute('''SELECT c.text,r.evidence_start,r.evidence_end FROM scene_results r
            JOIN spans s ON s.id=r.span JOIN chapters c ON c.id=s.chapter
            WHERE r.span=? AND r.evidence_start IS NOT NULL''', (span_id,)).fetchone()
        return row[0][row[1]:row[2]] if row else ''

    def characters(self) -> list[tuple[int, str, str]]:
        names: dict[int, list[str]] = {}
        for i, name in self.db.execute('SELECT character,name FROM aliases ORDER BY folded'):
            names.setdefault(i, []).append(name)
        return [(i, name, ', '.join(a for a in names.get(i, []) if a != name)) for i, name in
                self.db.execute('SELECT id,name FROM characters ORDER BY id')]

    def fact_rows(self) -> sqlite3.Cursor:
        return self.db.execute('''SELECT c.id,c.title,f.start,f.kind,f.claim,
            substr(c.text,f.start+1,f.end-f.start),f.provenance FROM facts f
            JOIN active_chapters c ON f.chapter=c.id ORDER BY c.volume_id,c.id,f.start,f.rowid''')

    def facts(self) -> list[tuple[str, str, str, str, str]]:
        return [(title, kind, claim, quote, provenance)
                for _, title, _, kind, claim, quote, provenance in self.fact_rows()]

    def fact_locations(self) -> list[tuple[int, int]]:
        return [(chapter, start) for chapter, _, start, *_ in self.fact_rows()]

    def merge_suggestions(self) -> list[tuple[int, int]]:
        names = {i: _name_key(name) for i, name in self.db.execute('SELECT id,name FROM characters')}
        owners: dict[str, set[int]] = {}
        full_names: dict[str, set[int]] = {}
        for i, name in self.db.execute('SELECT id,name FROM characters UNION ALL SELECT character,name FROM aliases'):
            key = _name_key(name)
            owners.setdefault(key, set()).add(i)
            for short in _name_ends(key):
                full_names.setdefault(short, set()).add(i)

        candidates: dict[int, set[int]] = {}
        for source, short in names.items():
            matches = full_names.get(short)
            if matches and len(matches) == 1 and owners[short] == {source}:
                target = next(iter(matches))
                if (source != target and short in _name_ends(names[target])
                        and owners[names[target]] == {target}):
                    candidates[source] = {target}

        for source, target in self.db.execute('SELECT source,target FROM suggestions'):
            left, right = names[source], names[target]
            # Re-evaluate saved suggestions against the current family, including legacy projects.
            if (full_names.get(left, set()) - {source} or full_names.get(right, set()) - {target}
                    or (_name_ends(left) & _name_ends(right) and left != right)):
                continue
            if len(owners[left]) == len(owners[right]) == 1:
                candidates.setdefault(source, set()).add(target)

        rejected = {
            (first, second)
            for first, second in self.db.execute('SELECT first,second FROM suggestion_rejections')
        }
        return sorted(
            (source, target)
            for source, targets in candidates.items()
            if len(targets) == 1
            for target in targets
            if (min(source, target), max(source, target)) not in rejected
        )

    def reject_merge_suggestion(self, first: int, second: int) -> None:
        if first == second:
            raise ValueError('Hai nhân vật cần tách phải khác nhau.')
        existing = {
            i for (i,) in self.db.execute('SELECT id FROM characters WHERE id IN (?,?)', (first, second))
        }
        if existing != {first, second}:
            raise ValueError('Nhân vật không tồn tại.')
        lo, hi = (first, second) if first < second else (second, first)
        with self.script_transaction():
            self.db.execute(
                'INSERT OR IGNORE INTO suggestion_rejections (first,second) VALUES (?,?)',
                (lo, hi),
            )

    def pending_identity_pairs(self) -> list[tuple[int, int]]:
        active = {
            char_id
            for (char_id,) in self.db.execute(
                '''SELECT DISTINCT s.character FROM spans s
                   JOIN active_chapters c ON c.id = s.chapter
                   WHERE c.included = 1 AND trim(c.text) != ''
                     AND s.character IS NOT NULL AND trim(substr(c.text,s.start+1,s.end-s.start)) != '' '''
            )
        }
        return [
            (source, target)
            for source, target in self.merge_suggestions()
            if source in active and target in active
        ]

    def _alias_owners(self, name: str) -> set[int]:
        exact = {i for (i,) in self.db.execute('SELECT character FROM aliases WHERE folded=?', (name.casefold(),))}
        if exact:
            return exact
        key = _name_key(name)
        return {i for label, i in self.db.execute('SELECT name,character FROM aliases') if _name_key(label) == key}

    def _character(self, name: str) -> int | None:
        name = name.strip()
        if name.startswith('id:') and name[3:].isdigit():
            candidate = int(name[3:])
            return candidate if character_registry.public_id(self, candidate) else None
        if name.startswith('char_'):
            return character_registry.internal_id(self, name)
        if (not name or character_registry.is_group(name)
                or name.upper() in character_registry.SYSTEM_ROLES
                or _name_key(name) in character_registry.SYSTEM_TO_ROLE.values()
                or _name_key(name) in {_name_key(label) for label in character_registry.SYSTEM_ROLES.values()}):
            return None
        matches = self._alias_owners(name)
        if len(matches) == 1:
            return next(iter(matches))
        if matches:
            return None
        i = self.db.execute('INSERT INTO characters(name) VALUES (?)', (name,)).lastrowid
        assert i is not None
        self.db.execute('INSERT INTO aliases VALUES (?,?,?)', (name, name.casefold(), i))
        return i

    def analysis_replacement_error(self, chapter: int, start: int, end: int) -> str | None:
        row = self.db.execute('SELECT length(text) FROM chapters WHERE id=?', (chapter,)).fetchone()
        if row is None:
            return 'Không tìm thấy chương để cập nhật phân tích.'
        text_len = row[0]
        if start < 0 or end > text_len or start >= end:
            return 'Khoảng phân tích không khớp độ dài nguyên văn; hãy mở lại hoặc nhập lại chương trước khi chạy lại.'
        if self.db.execute(
            'SELECT 1 FROM spans WHERE chapter=? AND (start<0 OR end<=start OR end>?)',
            (chapter, text_len),
        ).fetchone():
            return 'Các đoạn đã lưu vượt khỏi nguyên văn; hãy đặt lại phân tích chương trước khi chạy lại.'
        protected = self.db.execute('''SELECT start,end FROM spans s
            WHERE chapter=? AND start<? AND end>? AND (manual=1 OR addressee_manual=1 OR EXISTS(
                SELECT 1 FROM translations WHERE span=s.id AND edited IS NOT NULL))
            ORDER BY start,end''', (chapter, end, start)).fetchall()
        prev_end = start
        for lo, hi in protected:
            if lo < prev_end or hi > end:
                return 'Các đoạn sửa tay chồng chéo hoặc vượt khỏi khoảng cập nhật; hãy giữ bản dịch tay rồi đặt lại phân tích chương.'
            prev_end = hi
        return None

    def _resolve_addressee(
        self,
        role: str,
        speaker_id: int | None,
        addressee_kind: str,
        addressee: str,
    ) -> tuple[str, int | None]:
        if addressee_kind not in {'character', 'group', 'self', 'unknown'}:
            raise ValueError('Loại người nghe không hợp lệ.')
        if role == 'narrator':
            return ('unknown', None)
        if addressee_kind != 'character':
            return (addressee_kind, None)
        clean = addressee.strip()
        if character_registry.is_group(clean) or clean == 'SYS_CROWD':
            return ('group', None)
        if clean in character_registry.SYSTEM_ROLES:
            return ('unknown', None)
        target_id: int | None = None
        if clean.startswith('id:') and clean[3:].isdigit():
            candidate = int(clean[3:])
            if self.db.execute('SELECT 1 FROM characters WHERE id=?', (candidate,)).fetchone():
                target_id = candidate
        elif clean:
            target_id = self._character(clean)
        if target_id is None:
            return ('unknown', None)
        if speaker_id is not None and target_id == speaker_id:
            return ('self', None)
        return ('character', target_id)

    def apply_analysis(self, chapter: int, start: int, end: int, proposed: list[AnalysisSpan],
                       facts: list[StoryFact], aliases: dict[str, str]) -> None:
        if not proposed or proposed[0].start != start or proposed[-1].end != end or any(
            s.start >= s.end or (i > 0 and proposed[i-1].end != s.start)
            for i, s in enumerate(proposed)
        ):
            raise ValueError('Kết quả phân tích không phủ nguyên văn đúng thứ tự.')
        if issue := self.analysis_replacement_error(chapter, start, end):
            raise ValueError(issue)
        for alias, canonical in aliases.items():
            if character_registry.is_group(alias) or character_registry.is_group(canonical):
                continue
            left, right = _name_key(alias), _name_key(canonical)
            left_ends, right_ends = _name_ends(left), _name_ends(right)
            if left in right_ends or right in left_ends:
                # A shared name component is a merge candidate, not an alias until confirmed.
                self._character(canonical if left in right_ends else alias)
                continue
            if left != right and left_ends & right_ends:
                continue
            owners = self._alias_owners(alias)
            if len(owners) > 1:
                continue
            if owners:
                owner_name = self.db.execute('SELECT name FROM characters WHERE id=?', (next(iter(owners)),))
                if _name_key(owner_name.fetchone()[0]) != left:
                    continue
            target = self._character(canonical)
            if target is None:
                continue
            if len(owners) == 1 and target not in owners:
                self.db.execute('INSERT OR IGNORE INTO suggestions VALUES (?,?)', (next(iter(owners)), target))
            elif not owners or owners == {target}:
                self.db.execute('INSERT OR IGNORE INTO aliases VALUES (?,?,?)', (alias, alias.casefold(), target))
        old = self.db.execute('''SELECT id,start,end,role,character,addressee_kind,addressee,addressee_manual,
            manual OR addressee_manual OR EXISTS(
                SELECT 1 FROM translations WHERE span=s.id AND edited IS NOT NULL) FROM spans s
            WHERE chapter=? AND start<? AND end>? ORDER BY start''', (chapter, end, start)).fetchall()
        protected = [(lo, hi) for _, lo, hi, *_, is_protected in old if is_protected]
        existing = {
            (lo, hi): (i, role, char, akind, aid, bool(amanual))
            for i, lo, hi, role, char, akind, aid, amanual, _ in old
        }
        keep = {(lo, hi) for lo, hi in protected}
        for item in proposed:
            system_role = character_registry.SYSTEM_TO_ROLE.get(item.speaker)
            role = system_role or item.role
            if role == 'character' and character_registry.is_group(item.speaker):
                role = 'crowd'
            char = self._character(item.speaker) if item.speaker and role in {'character', 'narrator'} else None
            if role == 'narrator' and item.speaker and system_role is None and char is None:
                raise ValueError('Danh tính người kể trùng với nhiều nhân vật; cần tên phân biệt rõ ràng.')
            role = 'review' if role == 'character' and char is None else role
            akind, aid = self._resolve_addressee(role, char, item.addressee_kind, item.addressee)
            cursor = item.start
            pieces: list[tuple[int, int]] = []
            for lo, hi in protected:
                if hi <= cursor or lo >= item.end:
                    continue
                if cursor < lo:
                    pieces.append((cursor, lo))
                cursor = hi
            if cursor < item.end:
                pieces.append((cursor, item.end))
            for lo, hi in pieces:
                keep.add((lo, hi))
                previous = existing.get((lo, hi))
                if previous is None:
                    self.db.execute(
                        'INSERT INTO spans(chapter,start,end,role,character,addressee_kind,addressee) '
                        'VALUES (?,?,?,?,?,?,?)',
                        (chapter, lo, hi, role, char, akind, aid),
                    )
                    self.invalidate_audio(chapter)
                else:
                    prev_id, prev_role, prev_char, prev_akind, prev_aid, prev_amanual = previous
                    if (prev_role, prev_char) != (role, char):
                        self._change_speaker(prev_id, chapter, role, char, False)
                        self.db.execute('DELETE FROM scene_results WHERE span=?', (prev_id,))
                    if not prev_amanual and (prev_akind, prev_aid) != (akind, aid):
                        self.db.execute(
                            'UPDATE spans SET addressee_kind=?,addressee=? WHERE id=?',
                            (akind, aid, prev_id),
                        )
                        self.db.execute('UPDATE translations SET stale=1 WHERE span=? AND edited IS NULL', (prev_id,))
                        self.db.execute(
                            'DELETE FROM reading_pauses WHERE chapter=? AND version<>? AND unit=?',
                            (chapter, 'original', prev_id),
                        )
                        self.db.execute(
                            "UPDATE audio SET current=0 WHERE chapter=? AND version<>'original'",
                            (chapter,),
                        )
        for (lo, hi), (i, *_) in existing.items():
            if (lo, hi) not in keep:
                self.db.execute('DELETE FROM spans WHERE id=?', (i,))
                self.db.execute('DELETE FROM reading_pauses WHERE chapter=? AND version<>? AND unit=?',
                                (chapter, 'original', i))
                self.invalidate_audio(chapter)
        self.db.execute('DELETE FROM facts WHERE chapter=? AND unit=?', (chapter, start))
        self.db.executemany('INSERT OR IGNORE INTO facts VALUES (?,?,?,?,?,?,?)',
                           ((chapter, start, f.start, f.end, f.kind, f.claim, f.provenance) for f in facts))

    def reading_pauses(self, chapter: int, version: str) -> dict[tuple[int, int], str]:
        return {(unit, offset): level for unit, offset, level in self.db.execute(
            'SELECT unit,offset,level FROM reading_pauses WHERE chapter=? AND version=?', (chapter, version))}

    def replace_reading_pauses(self, chapter: int, version: str, unit: int, pauses: dict[int, str]) -> None:
        key = (chapter, version, unit)
        current = dict(self.db.execute('SELECT offset,level FROM reading_pauses '
                                       'WHERE chapter=? AND version=? AND unit=?', key))
        if current == pauses:
            return
        self.db.execute('DELETE FROM reading_pauses WHERE chapter=? AND version=? AND unit=?', key)
        self.db.executemany('INSERT INTO reading_pauses VALUES (?,?,?,?,?)',
                            ((*key, offset, level) for offset, level in pauses.items()))
        self.invalidate_audio(chapter, version)

    def invalidate_audio(self, chapter: int, version: str | None = None) -> None:
        if version is None:
            self.db.execute('UPDATE audio SET current=0 WHERE chapter=?', (chapter,))
        else:
            self.db.execute('UPDATE audio SET current=0 WHERE chapter=? AND version=?', (chapter, version))

    def _change_speaker(self, span: int, chapter: int, role: str, character: int | None, manual: bool) -> None:
        previous = self.db.execute('SELECT segment_type FROM spans WHERE id=?', (span,)).fetchone()
        thought = bool(previous and previous[0] == 'inner_thought' and role in {'narrator', 'character'})
        segment_type = 'inner_thought' if thought else ('narration' if role == 'narrator' else 'dialogue')
        identity = character_registry.public_id(self, character) if character is not None else None
        systems = {value: key for key, value in character_registry.SYSTEM_TO_ROLE.items()}
        speaker = identity if role == 'character' else systems.get(role, 'SYS_EXTRA_MALE')
        pov = identity if role == 'narrator' or thought else None
        self.db.execute('''UPDATE spans SET role=?,character=?,manual=?,segment_type=?,speaker_id=?,
            pov_type=?,pov_character_id=? WHERE id=?''',
                        (role, character, manual, segment_type, speaker,
                         'first_person' if pov else 'third_person', pov, span))
        if role == 'narrator':
            self.db.execute("UPDATE spans SET addressee_kind='unknown',addressee=NULL WHERE id=?", (span,))
        elif character is not None:
            self.db.execute(
                "UPDATE spans SET addressee_kind='self',addressee=NULL "
                "WHERE id=? AND addressee_kind='character' AND addressee=?",
                (span, character),
            )
        self.db.execute('UPDATE translations SET stale=1 WHERE span=?', (span,))
        self.db.execute('DELETE FROM reading_pauses WHERE chapter=? AND version<>? AND unit=?',
                        (chapter, 'original', span))
        self.invalidate_audio(chapter)

    def set_speaker(self, span: int, role: str, character: int | None) -> None:
        roles = {'narrator', 'character', 'unknown', 'review', 'crowd', 'extra_male', 'extra_female'}
        if (role not in roles or (role == 'character' and character is None)
                or (role not in {'character', 'narrator'} and character is not None)):
            raise ValueError('Vai đọc không hợp lệ.')
        if character is not None and not self.db.execute('SELECT 1 FROM characters WHERE id=?', (character,)).fetchone():
            raise ValueError('Nhân vật không còn tồn tại.')
        row = self.db.execute('''SELECT chapter,role,character,segment_type,speaker_id,pov_type,pov_character_id
            FROM spans WHERE id=?''', (span,)).fetchone()
        if row is None:
            raise ValueError('Đoạn gốc không còn tồn tại.')
        chapter, previous, old_character, segment_type, speaker_id, pov_type, pov_character_id = row
        identity = character_registry.public_id(self, character) if character is not None else None
        thought = segment_type == 'inner_thought' and role in {'narrator', 'character'}
        expected_type = 'inner_thought' if thought else ('narration' if role == 'narrator' else 'dialogue')
        expected_speaker = identity if role == 'character' else next(
            (key for key, value in character_registry.SYSTEM_TO_ROLE.items() if value == role), 'SYS_EXTRA_MALE')
        expected_pov = identity if role == 'narrator' or thought else None
        unchanged = ((role, character, expected_type, expected_speaker,
                      'first_person' if expected_pov else 'third_person', expected_pov)
                     == (previous, old_character, segment_type, speaker_id, pov_type, pov_character_id))
        with self.script_transaction():
            if unchanged:
                self.db.execute('UPDATE spans SET manual=1 WHERE id=?', (span,))
            else:
                self._change_speaker(span, chapter, role, character, True)
                self.db.execute('DELETE FROM scene_results WHERE span=?', (span,))

    def merge_characters(self, source: int, target: int, *, rule_conflict: str = 'raise') -> None:
        from .address_rules import merge_character_rules

        source_public = character_registry.public_id(self, source)
        target_public = character_registry.public_id(self, target)
        names = dict(self.db.execute('SELECT id,name FROM characters WHERE id IN (?,?)', (source, target)))
        if len(names) != 2 or source_public is None or target_public is None:
            raise ValueError('Chọn hai nhân vật khác nhau để gộp.')
        source_role, target_role = f'character:{source}', f'character:{target}'
        with self.script_transaction():
            voices = self.db.execute('''SELECT s.engine,s.version,s.model,s.voice,s.locked,t.model,t.voice,t.locked
                FROM voices s LEFT JOIN voices t ON t.role=? AND t.version=s.version AND t.engine=s.engine
                WHERE s.role=? ORDER BY s.engine,s.version''', (target_role, source_role)).fetchall()
            for engine, version, model, voice, locked, other_model, other_voice, other_locked in voices:
                if locked and other_locked and (model, voice) != (other_model, other_voice):
                    raise ValueError(f'Hai nhân vật đã khóa giọng khác nhau cho bản {version} ({engine}). '
                                     'Chọn cùng giọng hoặc bỏ khóa một giọng trước khi gộp.')
            merge_character_rules(self, source, target, rule_conflict=rule_conflict)

            self.db.execute('''UPDATE translations SET stale=1 WHERE span IN
                (SELECT id FROM spans WHERE character IN (?,?) OR speaker_id IN (?,?) OR pov_character_id IN (?,?))''',
                            (source, target, source_public, target_public, source_public, target_public))
            self.db.execute('''UPDATE audio SET current=0 WHERE chapter IN
                (SELECT chapter FROM spans WHERE character IN (?,?) OR speaker_id IN (?,?) OR pov_character_id IN (?,?))''',
                            (source, target, source_public, target_public, source_public, target_public))
            self.db.execute('''UPDATE spans SET character=CASE WHEN character=? THEN ? ELSE character END,
                speaker_id=CASE WHEN speaker_id=? THEN ? ELSE speaker_id END,
                pov_character_id=CASE WHEN pov_character_id=? THEN ? ELSE pov_character_id END
                WHERE character=? OR speaker_id=? OR pov_character_id=?''',
                            (source, target, source_public, target_public, source_public, target_public,
                             source, source_public, source_public))
            for chapter, version, unit, result in self.db.execute(
                    'SELECT chapter,version,unit,result FROM script_chunks').fetchall():
                remapped = character_registry.remap_script_ids(result, {source_public: target_public})
                if remapped != result:
                    self.db.execute('UPDATE script_chunks SET result=? WHERE chapter=? AND version=? AND unit=?',
                                    (remapped, chapter, version, unit))
            self.db.execute('UPDATE chapter_povs SET pov_character_id=? WHERE pov_character_id=?',
                            (target_public, source_public))
            for volume, run, result in self.db.execute(
                    'SELECT volume_id,run_number,result FROM volume_prescans').fetchall():
                remapped = volume_prescan.remap_result(result, {source_public: target_public})
                if remapped != result:
                    self.db.execute('UPDATE volume_prescans SET result=? WHERE volume_id=? AND run_number=?',
                                    (remapped, volume, run))
            self.db.execute('''INSERT OR IGNORE INTO aliases(name,folded,character)
                SELECT name,folded,? FROM aliases WHERE character=?''', (target, source))
            if _name_key(names[target]) in _name_ends(_name_key(names[source])):
                self.db.execute('UPDATE characters SET name=? WHERE id=?', (names[source], target))
            self.db.execute('''UPDATE characters SET
                gender=CASE WHEN gender='unknown' THEN (SELECT gender FROM characters WHERE id=?) ELSE gender END,
                traits=CASE WHEN traits='' THEN (SELECT traits FROM characters WHERE id=?) ELSE traits END WHERE id=?''',
                            (source, source, target))
            self.db.execute('''INSERT OR IGNORE INTO aliases(name,folded,character) VALUES (?,?,?)''',
                            (names[source], names[source].casefold(), target))
            for old_source, old_target in self.db.execute('SELECT source,target FROM suggestions WHERE source=? OR target=?',
                                                         (source, source)).fetchall():
                moved_source = target if old_source == source else old_source
                moved_target = target if old_target == source else old_target
                if moved_source != moved_target:
                    self.db.execute('INSERT OR IGNORE INTO suggestions(source,target) VALUES (?,?)',
                                    (moved_source, moved_target))
            for first, second in self.db.execute('SELECT first,second FROM suggestion_rejections WHERE first=? OR second=?',
                                                 (source, source)).fetchall():
                pair = sorted(target if item == source else item for item in (first, second))
                if pair[0] != pair[1]:
                    self.db.execute('INSERT OR IGNORE INTO suggestion_rejections(first,second) VALUES (?,?)', pair)
            self.db.executemany('INSERT OR REPLACE INTO voices(engine,version,role,model,voice,locked) '
                                'VALUES (?,?,?,?,?,?)',
                                ((engine, version, target_role, model, voice, locked)
                                 for engine, version, model, voice, locked, other_model, _, _ in voices
                                 if other_model is None or locked))
            self.db.execute('DELETE FROM voices WHERE role=?', (source_role,))
            self.db.execute('DELETE FROM aliases WHERE character=?', (source,))
            self.db.execute('DELETE FROM suggestions WHERE source=? OR target=?', (source, source))
            self.db.execute('DELETE FROM suggestion_rejections WHERE first=? OR second=?', (source, source))
            self.db.execute('DELETE FROM characters WHERE id=?', (source,))

    def set_translation(self, span: int, language: str, text: str) -> None:
        language = language_code(language)
        if not text.strip():
            raise ValueError('Bản dịch của đoạn không được để trống.')
        with self.script_transaction():
            previous = self.db.execute('SELECT coalesce(edited,generated) FROM translations '
                                       'WHERE span=? AND language=?', (span, language)).fetchone()
            self.db.execute('''INSERT INTO translations(span,language,edited) VALUES (?,?,?)
                ON CONFLICT(span,language) DO UPDATE SET edited=excluded.edited,stale=0''',
                            (span, language, text))
            chapter = self.db.execute('SELECT chapter FROM spans WHERE id=?', (span,)).fetchone()[0]
            if previous != (text,):
                self.replace_reading_pauses(chapter, language, span, {})
            self.invalidate_audio(chapter, language)

    def confirm_translation(self, span: int, language: str) -> None:
        with self.script_transaction():
            self.db.execute('''UPDATE translations SET edited=coalesce(edited,generated),stale=0
                WHERE span=? AND language=?''', (span, language_code(language)))

    def save_generated(self, chapter: int, language: str, translations: dict[int, str]) -> None:
        self.db.executemany('''INSERT INTO translations(span,language,generated) VALUES (?,?,?)
            ON CONFLICT(span,language) DO UPDATE SET generated=excluded.generated,
            stale=CASE WHEN edited IS NULL THEN 0 ELSE stale END''',
                           ((i, language, value) for i, value in translations.items()))
        self.invalidate_audio(chapter, language)

    def glossary(self, language: str) -> dict[str, str]:
        return dict(self.db.execute('SELECT original,translated FROM glossary WHERE language=? ORDER BY original',
                                    (language,)))

    def replace_glossary(self, language: str, entries: dict[str, str]) -> None:
        language = language_code(language)
        if any(not source.strip() or not target.strip() for source, target in entries.items()):
            raise ValueError('Thuật ngữ và bản dịch đều cần nội dung.')
        old = self.glossary(language)
        changed = {term.casefold() for term in old.keys() | entries.keys() if old.get(term) != entries.get(term)}
        if not changed:
            return
        with self.script_transaction():
            self.db.execute('DELETE FROM glossary WHERE language=?', (language,))
            self.db.executemany('INSERT INTO glossary VALUES (?,?,?)',
                                ((language, source, target) for source, target in entries.items()))
            for chapter in self.chapters():
                for span in self.spans(chapter.id, language):
                    if any(term in span.text.casefold() for term in changed):
                        self.db.execute('UPDATE translations SET stale=1 WHERE language=? AND span=?',
                                        (language, span.id))
                        self.invalidate_audio(chapter.id, language)

    def voice_assignments(self, version: str, engine: str) -> dict[str, tuple[str, str, bool]]:
        return {role: (model, voice, bool(locked)) for role, model, voice, locked in self.db.execute(
            'SELECT role,model,voice,locked FROM voices WHERE version=? AND engine=?', (version, engine))}

    def set_voice(self, version: str, role: str, model: str, voice: str, locked: bool) -> None:
        if version != 'original':
            version = language_code(version)
        character = None
        span_role = role
        identity = None
        if role.startswith('character:'):
            suffix = role.split(':', 1)[1]
            if not suffix.isdigit():
                raise ValueError('Vai đọc không hợp lệ.')
            character = int(suffix)
            identity = character_registry.public_id(self, character)
            span_role = 'character'
            if identity is None:
                raise ValueError('Nhân vật không còn tồn tại.')
        elif role not in {'narrator', 'unknown', 'crowd', 'extra_male', 'extra_female'}:
            raise ValueError('Vai đọc không hợp lệ.')
        engine = model.partition(':')[0]
        old = self.voice_assignments(version, engine).get(role)
        with self.script_transaction():
            self.db.execute('INSERT OR REPLACE INTO voices(engine,version,role,model,voice,locked) '
                            'VALUES (?,?,?,?,?,?)', (engine, version, role, model, voice, locked))
            if old is None or old[:2] != (model, voice):
                if identity is not None:
                    self.db.execute('''UPDATE audio SET current=0 WHERE version=? AND chapter IN
                        (SELECT chapter FROM spans WHERE character=? OR speaker_id=? OR pov_character_id=?)''',
                                    (version, character, identity, identity))
                else:
                    system = next((key for key, value in character_registry.SYSTEM_TO_ROLE.items() if value == role), '')
                    self.db.execute('''UPDATE audio SET current=0 WHERE version=? AND chapter IN
                        (SELECT chapter FROM spans WHERE ((role=? AND character IS NULL) OR speaker_id=?)
                         AND NOT (segment_type IN ('narration','inner_thought') AND pov_type='first_person'
                                  AND EXISTS (SELECT 1 FROM characters c WHERE c.public_id=spans.pov_character_id)))''',
                                    (version, span_role, system))
                    if role in {'unknown', 'extra_male'}:
                        self.db.execute('''UPDATE audio SET current=0 WHERE version=? AND chapter IN
                            (SELECT chapter FROM spans WHERE role IN ('unknown','review') AND character IS NULL)''', (version,))

    def status(self, chapter: int, kind: str, version: str) -> str:
        if kind in {'script', 'script_translation', 'reconcile', 'prescan'}:
            states = {row[0] for row in self.db.execute(
                'SELECT state FROM work WHERE chapter=? AND kind=? AND version=?', (chapter, kind, version))}
            for state in ('uncertain', 'failed', 'pending', 'running'):
                if state in states:
                    return state
            return 'done' if states == {'done'} else 'pending'
        if kind in {'analyze', 'scene', 'translate'}:
            script_version = version if kind == 'translate' else self.setting('target_language', 'vi')
            states = {row[0] for row in self.db.execute('''SELECT state FROM work WHERE chapter=?
                AND kind IN ('script','script_translation','reconcile') AND version=?''', (chapter, script_version))}
            if 'uncertain' in states:
                return 'uncertain'
            if states - {'done'}:
                return 'failed' if 'failed' in states else 'pending'
        if self.db.execute('''SELECT 1 FROM work WHERE chapter=? AND kind=? AND version=?
            AND state='uncertain' ''', (chapter, kind, version)).fetchone():
            return 'uncertain'
        row = self.db.execute('SELECT state FROM chapter_runs WHERE chapter=? AND kind=? AND version=?',
                              (chapter, kind, version)).fetchone()
        state = row[0] if row else 'pending'
        if state == 'done' and kind == 'audio' and not self.audio_current(chapter, version):
            return 'pending'
        if state == 'done' and kind == 'translate' and any(
            s.text.strip() and (s.translation is None or s.stale) for s in self.spans(chapter, version)
        ):
            return 'pending'
        if state == 'done' and kind == 'scene' and self.scene_targets(chapter):
            return 'pending'
        return state

    def approved(self, kind: str, version: str) -> bool:
        return self.setting(f'approved:{kind}:{version}') == '1'

    def approve(self, kind: str, version: str) -> None:
        candidates = [c for c in self.chapters() if c.included and self.status(c.id, kind, version) == 'done']
        if kind == 'analyze':
            candidates = [c for c in candidates if all(s.role != 'review' for s in self.spans(c.id))]
        if not candidates:
            raise ValueError('Cần hoàn thành và kiểm tra một chương mẫu trước.')
        self.set_setting(f'approved:{kind}:{version}', '1')

    def allow_endpoint(self, base: str) -> None:
        with self.script_transaction():
            self.db.execute('INSERT OR IGNORE INTO consent VALUES (?)', (base,))

    def has_consent(self, base: str) -> bool:
        return self.db.execute('SELECT 1 FROM consent WHERE base=?', (base,)).fetchone() is not None

    def audio_path(self, chapter: int, version: str) -> Path:
        safe = version if version == 'original' else language_code(version)
        return _portable_path(self.output_root, 'audio') / safe / f'{chapter:04d}.mp3'

    def audio_current(self, chapter: int, version: str) -> bool:
        row = self.db.execute('SELECT current FROM audio WHERE chapter=? AND version=?',
                              (chapter, version)).fetchone()
        return bool(row and row[0] and (self.audio_path(chapter, version).is_file()
                                       or self.audio_export_path(chapter, version, current=True) is not None))

    def audio_export_path(self, chapter: int, version: str, *, current: bool = False) -> Path | None:
        volume = self.db.execute('SELECT volume_id FROM active_chapters WHERE id=?', (chapter,)).fetchone()
        if volume is None:
            return None
        for scope in (str(volume[0]), 'all'):
            receipt = self.setting(f'audio_export:{version}:{scope}')
            if not receipt:
                continue
            saved = json.loads(receipt)
            if chapter not in {row[0] for row in saved['chapters']}:
                continue
            path = self.audio_path(chapter, version).with_name(
                'toan-bo.mp3' if scope == 'all' else f'tap-{int(scope):04d}.mp3')
            if not path.is_file():
                continue
            if current:
                if scope == 'all':
                    selected = [row[0] for row in self.db.execute(
                        "SELECT id FROM active_chapters WHERE included AND trim(text, char(9,10,13,32))<>'' ORDER BY id"
                    )]
                else:
                    selected = [row[0] for row in self.db.execute(
                        "SELECT id FROM active_chapters WHERE volume_id=? AND included "
                        "AND trim(text, char(9,10,13,32))<>'' ORDER BY id",
                        (int(scope),),
                    )]
                saved_chapters = saved['chapters']
                if selected != [row[0] for row in saved_chapters]:
                    continue
                stat = path.stat()
                if [stat.st_size, stat.st_mtime_ns] != saved['file']:
                    continue
                placeholders = ','.join('?' * len(selected))
                audio_rows = (
                    {cid: (fp, cur) for cid, fp, cur in self.db.execute(
                        f'SELECT chapter, fingerprint, current FROM audio WHERE version=? AND chapter IN ({placeholders})',
                        (version, *selected),
                    )}
                    if selected
                    else {}
                )
                if any(audio_rows.get(identity) != (fingerprint, 1)
                       for identity, fingerprint in saved_chapters):
                    continue
            return path
        return None

    def audio_playback_path(self, chapter: int, version: str) -> Path:
        own = self.audio_path(chapter, version)
        return own if own.is_file() else self.audio_export_path(chapter, version) or own
