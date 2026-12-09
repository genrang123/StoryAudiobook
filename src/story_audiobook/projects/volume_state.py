"""Undo one volume's generated shared data without replacing another volume's results."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any

from ..json_types import is_dict, is_list
from . import edition_exports, volume_delete

if TYPE_CHECKING:
    from .store import Project


_KEYS = {'characters': ('id',), 'aliases': ('folded', 'character'),
         'voices': ('engine', 'version', 'role'), 'glossary': ('language', 'original')}
_VERSION_RE = re.compile(r'[a-z]{2,8}(?:-[a-z0-9]{1,8})*')


def _install(project: Project) -> None:
    project.db.execute('''CREATE TABLE IF NOT EXISTS volume_state (
        volume INTEGER NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
        table_name TEXT NOT NULL, row_key TEXT NOT NULL, before_row TEXT, after_row TEXT,
        PRIMARY KEY(volume,table_name,row_key))''')

    project.db.execute('''CREATE TABLE IF NOT EXISTS tracked_volumes (
        volume INTEGER PRIMARY KEY REFERENCES volumes(id) ON DELETE CASCADE)''')

def _snapshot(project: Project) -> dict[tuple[str, str], dict[str, object]]:
    result: dict[tuple[str, str], dict[str, object]] = {}
    for table, keys in _KEYS.items():
        cursor = project.db.execute(f'SELECT * FROM {table}')
        columns = [column[0] for column in cursor.description]
        for values in cursor:
            row = dict(zip(columns, values))
            key = json.dumps([row[name] for name in keys], ensure_ascii=False)
            result[table, key] = row
    return result


@contextmanager
def capture(project: Project, volume: int):
    """Wrap a short local write, never an LLM call or a worker join."""
    with project.script_transaction():
        _install(project)
        before = _snapshot(project)
        if not project.db.execute('''SELECT 1 FROM spans WHERE chapter IN (SELECT id FROM chapters WHERE volume_id=?)
            UNION ALL SELECT 1 FROM volume_prescans WHERE volume_id=? AND state='done' LIMIT 1''', (volume, volume)).fetchone():
            project.db.execute('INSERT OR IGNORE INTO tracked_volumes VALUES (?)', (volume,))
        yield
        after = _snapshot(project)
        for table, key in before.keys() | after.keys():
            old, new = before.get((table, key)), after.get((table, key))
            if old == new:
                continue
            project.db.execute('''INSERT INTO volume_state VALUES (?,?,?,?,?)
                ON CONFLICT(volume,table_name,row_key) DO UPDATE SET after_row=excluded.after_row''',
                (volume, table, key, json.dumps(old, ensure_ascii=False), json.dumps(new, ensure_ascii=False)))


def _referenced(project: Project, character: int, identity: str) -> bool:
    return bool(project.db.execute('''SELECT 1 FROM spans WHERE character=? OR addressee=?
        OR speaker_id=? OR pov_character_id=? LIMIT 1''', (character, character, identity, identity)).fetchone()
        or project.db.execute('SELECT 1 FROM chapter_povs WHERE pov_character_id=? LIMIT 1', (identity,)).fetchone()
        or project.db.execute('SELECT 1 FROM address_rules WHERE speaker=? OR target=? LIMIT 1',
                              (character, character)).fetchone())


def _restore(project: Project, volume: int) -> bool:
    tracked = project.db.execute('SELECT 1 FROM tracked_volumes WHERE volume=?', (volume,)).fetchone()
    rows = project.db.execute('SELECT table_name,row_key,before_row,after_row FROM volume_state WHERE volume=?',
                              (volume,)).fetchall()
    for table, key, old_json, new_json in sorted(rows, key=lambda row: row[0] == 'characters'):
        old, new = json.loads(old_json), json.loads(new_json)
        keys = _KEYS[table]
        args = json.loads(key)
        where = ' AND '.join(f'{name}=?' for name in keys)
        cursor = project.db.execute(f'SELECT * FROM {table} WHERE {where}', args)
        values = cursor.fetchone()
        current = dict(zip([column[0] for column in cursor.description], values)) if values else None
        if current is None:
            continue
        if old is None:
            if current != new:
                continue
            if table == 'characters' and _referenced(project, current['id'], current['public_id']):
                continue
            if table == 'aliases':
                identity = project.db.execute('SELECT public_id,name FROM characters WHERE id=?', (current['character'],)).fetchone()
                if identity and identity[1] == current['name'] and _referenced(project, current['character'], identity[0]):
                    continue
            if project.db.execute('''SELECT 1 FROM volume_state WHERE volume!=? AND table_name=?
                AND row_key=? LIMIT 1''', (volume, table, key)).fetchone():
                continue
            if table == 'voices':
                role = current['role']
                if role.startswith('character:'):
                    character = int(role.partition(':')[2])
                    identity = project.db.execute('SELECT public_id FROM characters WHERE id=?', (character,)).fetchone()
                    if identity and _referenced(project, character, identity[0]):
                        continue
                elif project.db.execute('SELECT 1 FROM spans WHERE role=? LIMIT 1', (role,)).fetchone():
                    continue
            if table == 'characters':
                project.db.execute("DELETE FROM voices WHERE role=?", (f"character:{current['id']}",))
            project.db.execute(f'DELETE FROM {table} WHERE {where}', args)
        elif new is not None:
            changed = {
                name: old[name]
                for name in old
                if name in current and old[name] != new.get(name) and current[name] == new.get(name)
            }
            if changed:
                assignments = ','.join('"' + name.replace('"', '""') + '"=?' for name in changed)
                project.db.execute(f'UPDATE {table} SET {assignments} WHERE {where}',
                                   [*changed.values(), *args])
    project.db.execute('DELETE FROM volume_state WHERE volume=?', (volume,))
    project.db.execute('DELETE FROM tracked_volumes WHERE volume=?', (volume,))
    return bool(tracked)


def _legacy_registry(project: Project, volume: int, candidates: set[str]) -> None:
    # Legacy writes lack provenance; only remove identities evidenced in the EPUB being reset.
    retained: dict[str, dict[str, Any]] = {}
    for result, in project.db.execute('''SELECT p.result FROM volume_prescans p JOIN volume_runs r
        ON (p.volume_id,p.run_number)=(r.volume_id,r.number)
        WHERE ((p.volume_id!=? AND r.active) OR (p.volume_id=? AND NOT r.active))
          AND p.state='done' ''',
                                      (volume, volume)):
        for row in json.loads(result).get('new_or_updated_characters', []):
            retained[row['id']] = row
    for character, identity in project.db.execute('SELECT id,public_id FROM characters').fetchall():
        if identity not in candidates:
            continue
        row = retained.get(identity)
        if row is not None:
            labels = {row['canonical_name'], *row['aliases']}
            project.db.execute('UPDATE characters SET name=?,gender=?,traits=? WHERE id=?',
                               (row['canonical_name'], row['gender'], row['traits'], character))
            for alias, folded in project.db.execute('SELECT name,folded FROM aliases WHERE character=?', (character,)).fetchall():
                if alias not in labels:
                    project.db.execute('DELETE FROM aliases WHERE character=? AND folded=?', (character, folded))
        elif not _referenced(project, character, identity):
            project.db.execute('DELETE FROM voices WHERE role=?', (f'character:{character}',))
            project.db.execute('DELETE FROM characters WHERE id=?', (character,))


def _inactive_run_audio_exports(
    project: Project,
    volume: int,
    active_ids: set[int],
    inactive_ids: set[int],
) -> list[tuple[str, str, Path]]:
    """Return audio_export receipts that belong exclusively to inactive runs of *volume*."""
    if not inactive_ids:
        return []
    volume_key = str(volume)
    preserved: list[tuple[str, str, Path]] = []
    rows: list[tuple[str, str]] = project.db.execute(
        'SELECT name, value FROM settings WHERE name LIKE ? OR name LIKE ?',
        (f'audio_export:%:{volume_key}', 'audio_export:%:all'),
    ).fetchall()
    for name, raw in rows:
        parts = name.split(':')
        if len(parts) == 4 and parts[0] == 'audio_export' and parts[1] == '__previous__':
            _, _, version, scope = parts
            if scope not in {volume_key, 'all'} or not _VERSION_RE.fullmatch(version):
                continue
            parsed_prev = edition_exports.parse_previous_export_receipt(
                raw, version=version, scope=scope
            )
            if parsed_prev is None:
                continue
            prev_cids = [cid for cid, _ in parsed_prev.chapters]
            if any(cid in active_ids for cid in prev_cids):
                continue
            if not any(cid in inactive_ids for cid in prev_cids):
                continue
            preserved.append((
                name,
                raw,
                project.output_root / 'audio' / version / edition_exports.PREVIOUS_DIR_NAME / parsed_prev.archive_name,
            ))
            continue
        if len(parts) != 3 or parts[0] != 'audio_export':
            continue
        _, version, scope = parts
        if scope not in {volume_key, 'all'} or not _VERSION_RE.fullmatch(version):
            continue
        try:
            saved: object = json.loads(raw)
        except ValueError:
            continue
        if not is_dict(saved):
            continue
        raw_chapters = saved.get('chapters')
        if not is_list(raw_chapters) or not raw_chapters:
            continue
        chapter_ids: list[int] = []
        valid = True
        for row in raw_chapters:
            if not is_list(row) or len(row) != 2 or type(row[0]) is not int or not isinstance(row[1], str):
                valid = False
                break
            chapter_ids.append(row[0])
        if not valid:
            continue
        if any(cid in active_ids for cid in chapter_ids):
            continue
        if not any(cid in inactive_ids for cid in chapter_ids):
            continue
        filename = 'toan-bo.mp3' if scope == 'all' else f'tap-{volume:04d}.mp3'
        preserved.append((name, raw, project.output_root / 'audio' / version / filename))
    return preserved


def reset_volume(project: Project, volume: int) -> None:
    """Discard this EPUB's active-run processing inside the current project version; keep its source drafts."""
    if not project.db.execute('SELECT 1 FROM volumes WHERE id=?', (volume,)).fetchone():
        raise ValueError('Tập không tồn tại.')
    with volume_delete.file_transaction(project, volume) as files:
        _install(project)
        active_row = project.db.execute(
            'SELECT number FROM volume_runs WHERE volume_id=? AND active=1',
            (volume,),
        ).fetchone()
        active_run = int(active_row[0]) if active_row is not None else 1
        has_inactive_runs = bool(
            project.db.execute(
                'SELECT 1 FROM volume_runs WHERE volume_id=? AND number<>? LIMIT 1',
                (volume, active_run),
            ).fetchone()
        )
        scope = 'SELECT id FROM chapters WHERE volume_id=? AND run_number=?'
        scope_params = (volume, active_run)
        candidates = {identity for row in project.db.execute(f'''SELECT c.public_id,s.speaker_id,s.pov_character_id
            FROM spans s LEFT JOIN characters c ON c.id=s.character OR c.id=s.addressee
            WHERE s.chapter IN ({scope})''', scope_params)
                      for identity in row if identity}
        for result, in project.db.execute(
            'SELECT result FROM volume_prescans WHERE volume_id=? AND run_number=?',
            scope_params,
        ):
            candidates.update(row['id'] for row in json.loads(result or '{}').get('new_or_updated_characters', []))
        ids = [int(row[0]) for row in project.db.execute(scope, scope_params)]
        inactive_ids: set[int] = (
            {
                int(row[0])
                for row in project.db.execute(
                    'SELECT id FROM chapters WHERE volume_id=? AND run_number<>?',
                    scope_params,
                )
            }
            if has_inactive_runs
            else set()
        )
        volume_delete.collect_chapter_audio_files(project, volume, ids, files)
        for table in (
            'chapter_audio_cues', 'chapter_audio_index', 'facts', 'spans',
            'chapter_runs', 'work', 'audio', 'script_chunks', 'script_warnings', 'chapter_povs', 'reading_pauses',
        ):
            project.db.execute(f'DELETE FROM {table} WHERE chapter IN ({scope})', scope_params)
        project.db.execute(f'DELETE FROM address_rules WHERE chapter IN ({scope})', scope_params)
        project.db.execute(
            'DELETE FROM volume_prescans WHERE volume_id=? AND run_number=?',
            scope_params,
        )
        if has_inactive_runs:
            _legacy_registry(project, volume, candidates)
        elif not _restore(project, volume):
            _legacy_registry(project, volume, candidates)
        project.db.execute('DELETE FROM settings WHERE name=?', (f'volume_summary:{volume}',))
        for chapter in ids:
            project.db.execute('DELETE FROM settings WHERE name=?', (f'analysis_background:{chapter}',))
            project.db.execute('DELETE FROM settings WHERE name=?', (f'quick_voice_approved:{chapter}',))
            project.db.execute("DELETE FROM settings WHERE name LIKE ?", (f'omni_voice_design:%:{chapter}',))
        volume_delete.collect_exports(project, volume == 1, files)
        preserved_exports = _inactive_run_audio_exports(project, volume, set(ids), inactive_ids)
        files_before_audio_exports = set(files)
        volume_delete.collect_audio_exports(project, volume, files)
        for name, raw, export_path in preserved_exports:
            if export_path not in files_before_audio_exports:
                files.pop(export_path, None)
            project.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (name, raw))
