"""Discover old quick runs without migrating them; publish only a confirmed copy."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Generator
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import tempfile

from ..json_types import is_dict, is_list
from .importers import DraftChapter
from .project_library import checked_title
from . import registry as character_registry, volume_prescan
from .store import Project, migrate_v12

_NAME = re.compile(r'([a-f0-9]{24})(?:-run-([1-9][0-9]*))?')
_VERSION_RE = re.compile(r'[a-z]{2,8}(?:-[a-z0-9]{1,8})*')
_EPUB = 'source/original.epub'
_REPORT = 'legacy-import.json'
_PROJECT_RUNS_DIR = '.project-runs'
_TRIVIAL_PROJECT_RUN_FILES = frozenset({
    'catalog.sqlite3',
    'catalog.sqlite3-wal',
    'catalog.sqlite3-shm',
    'catalog.sqlite3-journal',
})
_Stamp = tuple[int, int, int, int]


@dataclass(frozen=True)
class _Source:
    path: Path
    number: int
    digest: str
    title: str
    stamp: tuple[_Stamp, _Stamp]


@dataclass(frozen=True)
class LegacyGroup:
    title: str
    paths: tuple[Path, ...]
    digest: str
    sources: tuple[_Source, ...]


def _stamp(path: Path) -> _Stamp:
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or path.resolve() != path:
        raise ValueError(f'Không phải tệp thường trong dự án: {path}')
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _reader(root: Path) -> sqlite3.Connection:
    # A clean, immutable snapshot cannot create WAL/SHM sidecars or run recovery on an original.
    for name in ('project.db-wal', 'project.db-journal'):
        sidecar = root / name
        if sidecar.exists() and _stamp(sidecar)[2]:
            raise ValueError(f'Đóng dự án trước khi nhập: {root}')
    return sqlite3.connect((root / 'project.db').as_uri() + '?mode=ro&immutable=1', uri=True)


def _project_runs_issue(root: Path) -> str | None:
    """Return an actionable diagnostic when *root* has nested or non-root .project-runs versions."""
    runs_dir = root / _PROJECT_RUNS_DIR
    if not runs_dir.exists() and not runs_dir.is_symlink():
        return None
    if runs_dir.is_symlink() or runs_dir.resolve() != runs_dir or not runs_dir.is_dir():
        return f'Thư mục phiên bản {_PROJECT_RUNS_DIR} không hợp lệ: {root}'
    for entry in runs_dir.iterdir():
        if entry.is_symlink() or entry.resolve() != entry:
            return f'Đường dẫn không an toàn trong {_PROJECT_RUNS_DIR}: {entry}'
        if entry.name not in _TRIVIAL_PROJECT_RUN_FILES:
            return (
                f'Dự án gốc có phiên bản độc lập trong {_PROJECT_RUNS_DIR} ({entry.name}); '
                f'chưa hỗ trợ nhập tự động để tránh ẩn dữ liệu ở phiên bản khác: {root}'
            )
    for name in ('catalog.sqlite3-wal', 'catalog.sqlite3-journal'):
        sidecar = runs_dir / name
        if sidecar.exists() and _stamp(sidecar)[2]:
            raise ValueError(f'Đóng dự án trước khi nhập: {root}')
    catalog = runs_dir / 'catalog.sqlite3'
    if not catalog.exists():
        return None
    _stamp(catalog)
    with closing(sqlite3.connect(catalog.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'runs' not in tables:
            return f'Danh mục {_PROJECT_RUNS_DIR} không hợp lệ: {root}'
        rows = db.execute('SELECT number, active, main FROM runs ORDER BY number').fetchall()
        if rows != [(1, 1, 1)]:
            return (
                f'Dự án gốc có nhiều phiên bản hoặc đang chọn phiên bản khác trong {_PROJECT_RUNS_DIR}; '
                f'chưa hỗ trợ nhập tự động để tránh ẩn chỉnh sửa ở phiên bản khác: {root}'
            )
        if 'metadata' in tables:
            row = db.execute("SELECT value FROM metadata WHERE name='project_title'").fetchone()
            if row and row[0]:
                return f'Dự án gốc đã có tên hiển thị trong {_PROJECT_RUNS_DIR}: {root}'
    return None


def _parse_audio_export_receipt(
    raw: str,
) -> tuple[dict[str, object], list[tuple[int, str]]] | None:
    if not raw:
        return None
    try:
        saved: object = json.loads(raw)
    except ValueError:
        return None
    if not is_dict(saved):
        return None
    raw_chapters = saved.get('chapters')
    if not is_list(raw_chapters) or not raw_chapters:
        return None
    pairs: list[tuple[int, str]] = []
    for item in raw_chapters:
        if not is_list(item) or len(item) != 2 or type(item[0]) is not int or not isinstance(item[1], str):
            return None
        pairs.append((item[0], item[1]))
    return dict(saved), pairs


def _merged_audio_relpath(version: str, scope: str) -> Path | None:
    if not _VERSION_RE.fullmatch(version):
        return None
    if scope == '1':
        return Path('audio') / version / 'tap-0001.mp3'
    if scope == 'all':
        return Path('audio') / version / 'toan-bo.mp3'
    return None


def _has_unpreserved_merged_only_audio(
    db: sqlite3.Connection,
    files: dict[Path, _Stamp],
) -> list[str]:
    """Return merged-export relative paths that are the sole playable audio for at least one current chapter."""
    present = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'audio' not in present or 'settings' not in present:
        return []
    current_audio = {
        (int(cid), str(ver))
        for cid, ver in db.execute('SELECT chapter, version FROM audio WHERE current=1')
    }
    if not current_audio:
        return []
    merged_only: list[str] = []
    for name, raw in db.execute("SELECT name, value FROM settings WHERE name LIKE 'audio_export:%'"):
        parts = str(name).split(':')
        if len(parts) != 3 or parts[0] != 'audio_export':
            continue
        _, version, scope = parts
        rel = _merged_audio_relpath(version, scope)
        if rel is None or rel not in files or files[rel][2] <= 0:
            continue
        parsed = _parse_audio_export_receipt(str(raw))
        if parsed is None:
            continue
        _, pairs = parsed
        for cid, _ in pairs:
            if (cid, version) not in current_audio:
                continue
            chapter_rel = Path('audio') / version / f'{cid:04d}.mp3'
            if chapter_rel not in files or files[chapter_rel][2] <= 0:
                merged_only.append(rel.as_posix())
                break
    return sorted(set(merged_only))


def _collect_main_audio_exports(
    root: Path,
    project: Project,
    db: sqlite3.Connection,
    files: dict[Path, _Stamp],
    chapters: dict[int, int],
) -> tuple[set[Path], list[tuple[str, str]], list[tuple[str, str, int]]]:
    """Copy valid merged exports from main source and build remapped audio_export receipts."""
    copied: set[Path] = set()
    receipts: list[tuple[str, str]] = []
    verified_current: list[tuple[str, str, int]] = []
    present = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'settings' not in present:
        return copied, receipts, verified_current
    current_audio: dict[tuple[int, str], str] = (
        {
            (int(cid), str(ver)): str(fp)
            for cid, ver, fp in db.execute('SELECT chapter, version, fingerprint FROM audio WHERE current=1')
        }
        if 'audio' in present
        else {}
    )
    included_chapters = [
        int(cid)
        for cid, in db.execute(
            "SELECT id FROM chapters WHERE included AND trim(text, char(9,10,13,32))<>'' ORDER BY id"
        )
    ]
    for name, raw in db.execute("SELECT name, value FROM settings WHERE name LIKE 'audio_export:%'"):
        key = str(name)
        parts = key.split(':')
        if len(parts) != 3 or parts[0] != 'audio_export':
            continue
        _, version, scope = parts
        rel = _merged_audio_relpath(version, scope)
        if rel is None or rel not in files:
            continue
        parsed = _parse_audio_export_receipt(str(raw))
        if parsed is None:
            if files[rel][2] > 0 and any(
                ver == version and (Path('audio') / version / f'{cid:04d}.mp3') not in files
                for cid, ver in current_audio
            ):
                raise ValueError(
                    f'Không thể ánh xạ biên nhận audio gộp ({rel.as_posix()}) của bản chính: {root}'
                )
            continue
        saved, pairs = parsed
        if any(cid not in chapters for cid, _ in pairs):
            if files[rel][2] > 0 and any(
                (cid, version) in current_audio and (Path('audio') / version / f'{cid:04d}.mp3') not in files
                for cid, _ in pairs
            ):
                raise ValueError(
                    f'Biên nhận audio gộp ({rel.as_posix()}) tham chiếu chương không hợp lệ: {root}'
                )
            continue
        target = project.output_root / rel
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(root / rel, target)
        copied.add(rel)
        src_stamp = files[rel]
        dst_stat = target.stat()
        remapped = dict(saved)
        remapped['chapters'] = [[chapters[cid], fp] for cid, fp in pairs]
        src_matched = saved.get('file') == [src_stamp[2], src_stamp[3]]
        if src_matched:
            remapped['file'] = [dst_stat.st_size, dst_stat.st_mtime_ns]
            if (
                saved.get('stale') is not True
                and [cid for cid, _ in pairs] == included_chapters
                and all(current_audio.get((cid, version)) == fp for cid, fp in pairs)
            ):
                verified_current.append((version, scope, chapters[pairs[0][0]]))
        receipts.append((key, json.dumps(remapped, ensure_ascii=False)))
    return copied, receipts, verified_current


def _inspect(path: Path) -> _Source | None:
    match = _NAME.fullmatch(path.name)
    if not match or path.is_symlink() or path.absolute() != path.resolve():
        return None
    path = path.resolve()
    if (path / '.volume-delete').exists() or (path / _REPORT).exists():
        return None
    if _project_runs_issue(path) is not None:
        return None
    stamp = _stamp(path / 'project.db'), _stamp(path / _EPUB)
    if set((path / 'source').iterdir()) != {path / _EPUB}:
        return None
    with closing(_reader(path)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        settings = dict(db.execute("SELECT name,value FROM settings WHERE name IN ('quick_import_state',"
                                   "'source_sha256','project_title')"))
        if settings.get('quick_import_state') != 'ready' or settings.get('project_title'):
            return None
        digest = settings.get('source_sha256')
        title = 'EPUB ' + match[1][:8]
        if 'volumes' in tables:
            volumes = db.execute('SELECT title,source_name,source_path,source_sha256 FROM volumes LIMIT 2').fetchall()
            if len(volumes) != 1 or volumes[0][2] != _EPUB:
                return None
            vol_title, name, _, vol_digest = volumes[0]
            if vol_digest and digest and digest != vol_digest:
                return None
            digest = digest or vol_digest
            title = vol_title or (Path(name).stem if name else title)
        if ('volume_runs' in tables and db.execute('SELECT count(*) FROM volume_runs').fetchone()[0] != 1
                or not db.execute('SELECT 1 FROM chapters LIMIT 1').fetchone()):
            return None
    if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest) or digest[:24] != match[1]:
        return None
    return _Source(path, int(match[2] or 1), digest, title, stamp)


def discover_legacy(paths: list[Path]) -> list[LegacyGroup]:
    """Provisional full-digest groups of project roots. No writes or media hashing."""
    by_digest: dict[str, list[_Source]] = defaultdict(list)
    for path in set(paths):
        try:
            source = _inspect(path)
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            continue
        if source:
            by_digest[source.digest].append(source)
    groups: list[LegacyGroup] = []
    for digest, sources in by_digest.items():
        unique = {s.path: s for s in sources}
        ordered = tuple(sorted(unique.values(), key=lambda s: (s.number, s.path)))
        groups.append(LegacyGroup(ordered[0].title, tuple(s.path for s in ordered), digest, ordered))
    return sorted(groups, key=lambda g: (g.title.casefold(), g.digest))


@contextmanager
def _locked(root: Path) -> Generator[None, None, None]:
    path = root / '.project.lock'
    _stamp(path)
    with path.open('r+b') as lock:
        try:
            if sys.platform == 'win32':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError(f'Đóng dự án đang mở trước khi nhập: {root}') from exc
        yield


def adopted_paths(project_roots: list[Path]) -> set[Path]:
    adopted: set[Path] = set()
    for root in project_roots:
        if not (root / _REPORT).is_file():
            continue
        try:
            uri = (root.resolve() / 'project.db').as_uri() + '?mode=ro'
            with closing(sqlite3.connect(uri, uri=True, timeout=0.1)) as db:
                for original, db_stamp, epub_stamp in db.execute('SELECT original,db_stamp,epub_stamp FROM legacy_origins'):
                    path = Path(original)
                    try:
                        if (tuple(json.loads(db_stamp)) == _stamp(path / 'project.db') and
                                tuple(json.loads(epub_stamp)) == _stamp(path / _EPUB) and
                                _project_runs_issue(path) is None):
                            adopted.add(path)
                    except (OSError, ValueError, sqlite3.Error):
                        continue
        except (OSError, ValueError, sqlite3.Error):
            continue
    return adopted


def import_warnings(destination: Path) -> list[str]:
    return json.loads((destination / _REPORT).read_text(encoding='utf-8'))['warnings']


def _files(root: Path) -> dict[Path, _Stamp]:
    result: dict[Path, _Stamp] = {}
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            if path.resolve() != path or path.is_symlink():
                raise ValueError(f'Không nhập đường dẫn liên kết: {path}')
            if path.is_dir():
                pending.append(path)
            else:
                result[path.relative_to(root)] = _stamp(path)
    return result


def _insert(db: sqlite3.Connection, table: str, row: dict[str, object]) -> int:
    cols = ','.join('"' + k.replace('"', '""') + '"' for k in row)
    cursor = db.execute(f"INSERT INTO {table} ({cols}) VALUES ({','.join('?' for _ in row)})", tuple(row.values()))
    assert cursor.lastrowid is not None
    return cursor.lastrowid


# Column names in these application tables are the relationships to translate.
_TABLES = ('characters', 'aliases', 'suggestions', 'suggestion_rejections', 'spans', 'translations',
           'scene_results', 'facts', 'address_rules', 'work', 'chapter_runs', 'reading_pauses', 'audio',
           'script_chunks', 'script_warnings', 'chapter_povs')


def _import_rows(
    project: Project,
    db: sqlite3.Connection,
    chapters: dict[int, int],
) -> tuple[dict[int, int], dict[int, int]]:
    characters: dict[int, int] = {}
    spans: dict[int, int] = {}
    public_ids: dict[str, str] = {}
    refs = {'chapter': chapters, 'character': characters, 'addressee': characters,
            'source': characters, 'target': characters, 'first': characters, 'second': characters,
            'speaker': characters, 'span': spans}
    present = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in _TABLES:
        if table not in present:
            continue  # Older schemas predate scene reviews, pauses and address rules.
        order = ' ORDER BY id' if table in ('characters', 'spans') else ''
        for record in db.execute(f'SELECT * FROM {table}{order}'):
            row = dict(record)
            old_id = row.pop('id', None)
            old_public = row.get('public_id') if table == 'characters' else None
            if table == 'characters':
                row['novel_id'] = project.setting('novel_id')
                if old_public and project.db.execute('SELECT 1 FROM characters WHERE public_id=?', (old_public,)).fetchone():
                    row.pop('public_id')
            elif table in ('spans', 'chapter_povs'):
                for key in ('speaker_id', 'pov_character_id'):
                    if row.get(key) in public_ids:
                        row[key] = public_ids[row[key]]
            elif table == 'script_chunks':
                row['result'] = character_registry.remap_script_ids(row['result'], public_ids)
            for key in refs.keys() & row.keys():
                if row[key] is not None:
                    row[key] = refs[key][row[key]]
            if ((table == 'reading_pauses' and row['version'] != 'original')
                    or (table == 'work' and row['kind'] in ('translate', 'address'))):
                unit = row['unit']
                # Orphan checkpoints predate a re-analysis. Keep them off the live ID range.
                row['unit'] = spans.get(unit, -abs(unit)-1)
            if table == 'work' and row['kind'] == 'translate' and row['state'] == 'done':
                row['fingerprint'] = 'legacy-import:' + row['fingerprint']
            if table == 'chapter_runs' and row['state'] == 'running':
                row['state'] = 'pending'
            new_id = _insert(project.db, table, row)
            if table == 'characters':
                characters[old_id] = new_id
                if old_public:
                    new_public = character_registry.public_id(project, new_id)
                    assert new_public is not None
                    public_ids[old_public] = new_public
            elif table == 'spans':
                spans[old_id] = new_id
    if 'volume_prescans' in present:
        volume, run = project.db.execute('SELECT volume_id,run_number FROM chapters WHERE id=?',
                                        (min(chapters.values()),)).fetchone()
        for old in db.execute('SELECT fingerprint,state,result FROM volume_prescans'):
            fingerprint, state, result = tuple(old)
            result = volume_prescan.remap_result(result, public_ids, chapters)
            fingerprint = volume_prescan.copied_fingerprint(project, volume, run, result) or fingerprint
            project.db.execute('''INSERT INTO volume_prescans(volume_id,run_number,fingerprint,state,result)
                VALUES (?,?,?,?,?)''', (volume, run, fingerprint, state, result))
            project.db.execute('''UPDATE work SET fingerprint=? WHERE chapter IN
                (SELECT id FROM chapters WHERE volume_id=? AND run_number=?) AND kind='prescan' ''',
                (fingerprint, volume, run))
    # Address proposal signatures contain the speaker, listener and first two sample IDs, not text.
    from ..pipeline.backend import _digest
    for unit, in db.execute("SELECT DISTINCT unit FROM work WHERE kind='address' AND state='done'"):
        pair = db.execute('SELECT character,addressee FROM spans WHERE id=?', (unit,)).fetchone()
        if not pair or pair[0] is None or pair[1] is None:
            continue
        samples = tuple(r[0] for r in db.execute('''SELECT s.id FROM spans s JOIN chapters c ON c.id=s.chapter
            WHERE c.included AND s.character=? AND s.addressee=? AND trim(substr(c.text,s.start+1,s.end-s.start))!=''
            ORDER BY c.id,s.start,s.id LIMIT 2''', tuple(pair)))
        old = _digest(*pair, samples)
        new = _digest(characters[pair[0]], characters[pair[1]], tuple(spans[s] for s in samples))
        project.db.execute("UPDATE work SET fingerprint=? WHERE kind='address' AND unit=? AND fingerprint=?",
                           (new, spans[unit], old))
    return characters, spans


def _import_audio_timing(
    project: Project,
    db: sqlite3.Connection,
    chapters: dict[int, int],
    spans: dict[int, int],
) -> None:
    """Remap chapter_audio_index & chapter_audio_cues when valid; otherwise leave MP3 untimed."""
    present = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'chapter_audio_index' not in present or 'chapter_audio_cues' not in present:
        return
    for row in db.execute(
        '''SELECT chapter, version, audio_fingerprint, sample_rate, frame_count, peaks, index_version
           FROM chapter_audio_index'''
    ):
        old_chapter = int(row['chapter'])
        version = str(row['version'])
        new_chapter = chapters.get(old_chapter)
        if new_chapter is None:
            continue
        target = project.audio_path(new_chapter, version)
        if not target.is_file():
            continue
        try:
            st = target.stat()
        except OSError:
            continue
        if st.st_size <= 0:
            continue
        raw_cues = db.execute(
            '''SELECT ordinal, span_id, start_frame, end_frame
               FROM chapter_audio_cues
               WHERE chapter=? AND version=?
               ORDER BY ordinal''',
            (old_chapter, version),
        ).fetchall()
        remapped_cues: list[tuple[int, int, int, int]] = []
        valid = True
        for cue in raw_cues:
            mapped_span = spans.get(int(cue['span_id']))
            sf, ef = int(cue['start_frame']), int(cue['end_frame'])
            if mapped_span is None or not (0 <= sf < ef):
                valid = False
                break
            remapped_cues.append((int(cue['ordinal']), mapped_span, sf, ef))
        if not valid:
            continue
        project.db.execute(
            '''INSERT OR REPLACE INTO chapter_audio_index(
                   chapter, version, audio_fingerprint, file_size, file_mtime_ns,
                   sample_rate, frame_count, peaks, index_version
               ) VALUES (?,?,?,?,?,?,?,?,?)''',
            (
                new_chapter,
                version,
                str(row['audio_fingerprint']),
                int(st.st_size),
                int(st.st_mtime_ns),
                int(row['sample_rate']),
                int(row['frame_count']),
                sqlite3.Binary(bytes(row['peaks'])),
                int(row['index_version']),
            ),
        )
        if remapped_cues:
            project.db.executemany(
                '''INSERT INTO chapter_audio_cues(chapter, version, ordinal, span_id, start_frame, end_frame)
                   VALUES (?,?,?,?,?,?)''',
                ((new_chapter, version, o, sid, sf, ef) for o, sid, sf, ef in remapped_cues),
            )


def _shared(project: Project, db: sqlite3.Connection, main: sqlite3.Connection, is_main: bool,
            chapters: dict[int, int], characters: dict[int, int]) -> list[str]:
    warnings: list[str] = []
    for name, value in db.execute('SELECT name,value FROM settings'):
        if name == 'novel_id':
            continue
        if name.startswith('voice_work:'):
            receipt: dict[str, object] | list[object] | str | float | int | None = json.loads(value)
            if isinstance(receipt, dict) and (state := receipt.get('state')) in ('done', 'uncertain', 'failed', 'pending'):
                project.db.execute("INSERT OR IGNORE INTO work VALUES (?,'voice',?,0,?,?)",
                                   (min(chapters.values()), name.split(':', 1)[1], receipt.get('fingerprint', ''), state))
            else:
                warnings.append(f'{name}: trạng thái giọng không hợp lệ; giữ lại trong bản gốc.')
            continue
        if name.startswith(('audio_export:', 'chapter_audio_receipt:')):
            continue  # Remapped or regenerated with copied audio exports after selecting the main run.
        if name.startswith('analysis_background:'):
            cid = int(name.split(':')[1])
            if cid in chapters:
                project.db.execute('INSERT INTO settings VALUES (?,?)', (f'analysis_background:{chapters[cid]}', value))
        elif is_main and name in ('quick_export_sha256', 'series_export_sha256', 'volume_summary:1'):
            continue  # Install ownership receipts after selecting the run that owns them.
        elif is_main:
            project.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (name, value))
        elif main.execute('SELECT 1 FROM settings WHERE name=? AND value=?', (name, value)).fetchone() is None:
            warnings.append(f'Thiết lập {name} khác bản chính; giữ giá trị riêng trong bản gốc.')
    voice_columns = {row[1] for row in db.execute('PRAGMA table_info(voices)')}
    engine_column = 'engine' if 'engine' in voice_columns else 'NULL'
    for engine, version, role, model, voice, locked in db.execute(
            f'SELECT {engine_column},version,role,model,voice,locked FROM voices'):
        if role.startswith('character:'):
            role = f"character:{characters[int(role.split(':')[1])]}"
        elif not is_main:
            if not main.execute('SELECT 1 FROM voices WHERE version=? AND role=? AND model=? AND voice=? AND locked=?',
                                (version, role, model, voice, locked)).fetchone():
                warnings.append(f'Giọng {role} ({version}): {model} / {voice}; dự án dùng thiết lập bản chính.')
            continue
        project.db.execute('INSERT INTO voices(engine,version,role,model,voice,locked) VALUES (?,?,?,?,?,?)',
                           (engine if engine is not None else model.partition(':')[0], version, role, model, voice, locked))
    for lang, original, target in db.execute('SELECT * FROM glossary'):
        args = (lang, original)
        chosen = main.execute('SELECT translated FROM glossary WHERE language=? AND original=?', args).fetchone()
        previous = project.db.execute('SELECT translated FROM glossary WHERE language=? AND original=?', args).fetchone()
        kept = chosen[0] if chosen else previous[0] if previous else target
        project.db.execute('INSERT OR IGNORE INTO glossary VALUES (?,?,?)', (*args, kept))
        if kept != target:
            warnings.append(f'Thuật ngữ {original} ({lang}): bản gốc dùng {target}; bản nhập dùng {kept}.')
    return warnings


def _media(root: Path, project: Project, files: dict[Path, _Stamp], chapters: dict[int, int],
           is_main: bool, *, copied_exports: set[Path] | None = None) -> list[str]:
    warnings: list[str] = []
    skipped: set[str] = set()
    already_copied = copied_exports or set()
    for path in files:
        if path in already_copied:
            continue
        parts = path.parts
        if (path.as_posix() == _EPUB
                or parts[0] in ('project.db', '.project.lock', 'project.db-shm', 'project.db-wal', 'clips')
                or (parts[0] == _PROJECT_RUNS_DIR and len(parts) == 2 and parts[1] in _TRIVIAL_PROJECT_RUN_FILES)):
            continue
        if (len(parts) == 3 and parts[0] == 'audio' and re.fullmatch(r'[0-9]+\.mp3', path.name)
                and (old := int(path.stem)) in chapters and path.name == f'{old:04d}.mp3'):
            target = project.audio_path(chapters[old], parts[1])
        elif is_main and len(parts) == 1 and path.name in ('ban-dich.vi.txt', 'ban-dich-bo.vi.txt'):
            target = project.root / path
        else:
            skipped.add(parts[0])
            continue
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(root / path, target)
    if skipped:
        warnings.append('Các tệp khác chỉ lưu ở bản gốc: ' + ', '.join(sorted(skipped)))
    return warnings


def _publish(stage: Path, destination: Path) -> None:
    if sys.platform == 'win32':
        stage.rename(destination)  # Does not replace an existing destination on Windows.
        return
    # POSIX rename alone would silently replace a concurrently created empty directory.
    import ctypes
    import os
    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(stage), os.fsencode(destination)
    if sys.platform == 'darwin':
        rc = libc.renamex_np(src, dst, 4)  # RENAME_EXCL
    elif hasattr(libc, 'renameat2'):
        rc = libc.renameat2(-100, src, -100, dst, 1)  # RENAME_NOREPLACE
    else:
        raise OSError('Hệ thống không hỗ trợ đổi tên an toàn vào thư mục mới.')
    if rc:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), str(destination))


def import_legacy(group: LegacyGroup, main_path: Path, destination: Path, title: str) -> None:
    """Copy the confirmed group or raise before publishing. Call only after an explicit main choice."""
    from . import volume_runs

    title = checked_title(title)
    main_path = main_path.resolve()
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    if destination.resolve() != destination or any(destination.is_relative_to(p) for p in group.paths):
        raise ValueError('Chọn thư mục mới nằm ngoài các dự án gốc.')
    if main_path not in group.paths:
        raise ValueError('Chọn rõ lượt chạy làm bản chính trong danh sách.')
    with ExitStack() as stack:
        for path in sorted(group.paths):
            stack.enter_context(_locked(path))
        for path in group.paths:
            issue = _project_runs_issue(path)
            if issue is not None:
                raise ValueError(issue)
        if discover_legacy(list(group.paths)) != [group]:
            raise ValueError('Dự án gốc đã thay đổi; chọn lại danh sách trước khi nhập.')
        snapshots = {p: _files(p) for p in group.paths}
        readers = {p: stack.enter_context(closing(_reader(p))) for p in group.paths}
        for p, db in readers.items():
            db.row_factory = sqlite3.Row
            if db.execute('PRAGMA user_version').fetchone()[0] not in range(1, 13):
                raise ValueError(f'Phiên bản dự án chưa được hỗ trợ: {p}')
            if db.execute('PRAGMA foreign_key_check').fetchone():
                raise ValueError(f'Dữ liệu dự án không nhất quán: {p}')
            with (p / _EPUB).open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != group.digest:
                    raise ValueError(f'Nội dung EPUB không khớp SHA-256: {p}')
            if p != main_path:
                merged_only = _has_unpreserved_merged_only_audio(db, snapshots[p])
                if merged_only:
                    raise ValueError(
                        'Lượt chạy phụ chỉ còn tệp audio gộp (' + ', '.join(merged_only)
                        + ') và không còn MP3 từng chương; không thể nhập gộp mà không làm mất audio phát được: '
                        + str(p)
                    )
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='.legacy-import-', dir=destination.parent)))
        stage = tmp / 'book'
        warnings: list[str] = []
        origins: list[dict[str, str | int]] = []
        main_audio_exports: list[tuple[str, str]] = []
        verified_merged: list[tuple[str, str, int]] = []
        with Project(stage, create=True) as project:
            project.db.execute('CREATE TABLE legacy_origins (original TEXT PRIMARY KEY, volume_id INTEGER NOT NULL '
                               'REFERENCES volumes(id) ON DELETE CASCADE, run INTEGER NOT NULL, '
                               'db_stamp TEXT NOT NULL, epub_stamp TEXT NOT NULL)')
            main_run = group.paths.index(main_path) + 1
            for number, source in enumerate(group.sources, 1):
                path = source.path
                db = readers[path]
                rows = db.execute('SELECT id,title,text,included FROM chapters ORDER BY id').fetchall()
                drafts = [DraftChapter(r[1], r[2], bool(r[3])) for r in rows]
                if number == 1:
                    project.append_volume(path / _EPUB, drafts)
                    actual = project.db.execute('SELECT source_sha256 FROM volumes WHERE id=1').fetchone()[0]
                    if actual != group.digest:
                        raise ValueError(f'EPUB đã thay đổi khi sao chép: {path}')
                with project.db:
                    project.db.execute('BEGIN')
                    if number == 1:
                        ids = [c.id for c in project.chapters()]
                    else:
                        _, ids = volume_runs.add_import_run(project, 1, drafts)
                    chapters = dict(zip((r[0] for r in rows), ids, strict=True))
                    characters, spans = _import_rows(project, db, chapters)
                    messages = _shared(project, db, readers[main_path], path == main_path, chapters, characters)
                    copied_exports: set[Path] = set()
                    if path == main_path:
                        copied_exports, main_audio_exports, verified_merged = _collect_main_audio_exports(
                            path, project, db, snapshots[path], chapters,
                        )
                    messages += _media(
                        path, project, snapshots[path], chapters, path == main_path,
                        copied_exports=copied_exports,
                    )
                    _import_audio_timing(project, db, chapters, spans)
                    warnings.extend(f'{path.name}: {msg}' for msg in messages)
                    project.db.execute('INSERT INTO legacy_origins VALUES (?,1,?,?,?)',
                                       (str(path), number, *(json.dumps(s) for s in source.stamp)))
                origins.append({'original': str(path), 'original_run': source.number, 'run': number})
            main_db = readers[main_path]
            saved = main_db.execute("SELECT name,value FROM settings WHERE name IN "
                                    "('quick_export_sha256','series_export_sha256','volume_summary:1')").fetchall()
            volume_runs.select_run(project, 1, main_run)
            volume_runs.set_main(project, 1, main_run)
            with project.db:
                project.db.executemany('INSERT OR REPLACE INTO settings VALUES (?,?)', saved)
                if main_audio_exports:
                    project.db.executemany('INSERT OR REPLACE INTO settings VALUES (?,?)', main_audio_exports)
                main_source = group.sources[main_run - 1]
                name = None
                if main_db.execute("SELECT 1 FROM sqlite_master WHERE name='volumes'").fetchone():
                    name = main_db.execute('SELECT source_name FROM volumes').fetchone()[0]
                project.db.execute('UPDATE volumes SET title=?,source_name=? WHERE id=1', (main_source.title, name))
                project.db.execute("INSERT OR REPLACE INTO settings VALUES ('project_title',?)", (title,))
                character_registry.migrate(project.db)
                volume_prescan.migrate(project.db)
                migrate_v12(project.db)
            from ..pipeline.script_pipeline import audit_saved_scripts

            audit_saved_scripts(project)
            for ver, scope, cid in verified_merged:
                if project.audio_export_path(cid, ver, current=True, scope=scope) is None:
                    raise ValueError(
                        f'Không thể xác minh tệp audio gộp sau khi nhập ({ver}:{scope}); hủy nhập để giữ bản gốc.'
                    )
            if project.db.execute('PRAGMA foreign_key_check').fetchone():
                raise ValueError('Bản sao không nhất quán; không nhập dự án.')
        report = {'source_sha256': group.digest, 'main': str(main_path), 'runs': origins, 'warnings': warnings}
        (stage / _REPORT).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        if any(_files(p) != before for p, before in snapshots.items()):
            raise ValueError('Dữ liệu gốc đã thay đổi trong lúc nhập; chưa tạo dự án.')
        _publish(stage, destination)
