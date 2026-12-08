"""Undo one volume's generated shared data without replacing another volume's results."""
from __future__ import annotations

from contextlib import contextmanager
import json
from typing import TYPE_CHECKING, Any

from . import volume_delete

if TYPE_CHECKING:
    from .store import Project


_KEYS = {'characters': ('id',), 'aliases': ('folded', 'character'),
         'voices': ('engine', 'version', 'role'), 'glossary': ('language', 'original')}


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
        ON (p.volume_id,p.run_number)=(r.volume_id,r.number) WHERE p.volume_id!=? AND r.active AND p.state='done' ''',
                                      (volume,)):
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


def reset_volume(project: Project, volume: int) -> None:
    """Discard this EPUB's processing inside the current project version; keep its source drafts."""
    if not project.db.execute('SELECT 1 FROM volumes WHERE id=?', (volume,)).fetchone():
        raise ValueError('Tập không tồn tại.')
    with volume_delete.file_transaction(project, volume) as files:
        _install(project)
        candidates = {identity for row in project.db.execute('''SELECT c.public_id,s.speaker_id,s.pov_character_id
            FROM spans s LEFT JOIN characters c ON c.id=s.character OR c.id=s.addressee
            WHERE s.chapter IN (SELECT id FROM chapters WHERE volume_id=?)''', (volume,))
                      for identity in row if identity}
        for result, in project.db.execute('SELECT result FROM volume_prescans WHERE volume_id=?', (volume,)):
            candidates.update(row['id'] for row in json.loads(result or '{}').get('new_or_updated_characters', []))
        scope = 'SELECT id FROM chapters WHERE volume_id=?'
        ids = [row[0] for row in project.db.execute(scope, (volume,))]
        files.update(dict.fromkeys(volume_delete._owned_files(
            project.output_root, volume, None, {f'{chapter:04d}.mp3' for chapter in ids})))
        for table in (
            'chapter_audio_cues', 'chapter_audio_index', 'facts', 'spans',
            'chapter_runs', 'work', 'audio', 'script_chunks', 'script_warnings', 'chapter_povs', 'reading_pauses',
        ):
            project.db.execute(f'DELETE FROM {table} WHERE chapter IN ({scope})', (volume,))
        project.db.execute('DELETE FROM address_rules WHERE chapter IN (' + scope + ')', (volume,))
        project.db.execute('DELETE FROM volume_prescans WHERE volume_id=?', (volume,))
        if not _restore(project, volume):
            _legacy_registry(project, volume, candidates)
        project.db.execute('DELETE FROM settings WHERE name=?', (f'volume_summary:{volume}',))
        for chapter in ids:
            project.db.execute('DELETE FROM settings WHERE name=?', (f'analysis_background:{chapter}',))
            project.db.execute('DELETE FROM settings WHERE name=?', (f'quick_voice_approved:{chapter}',))
            project.db.execute("DELETE FROM settings WHERE name LIKE ?", (f'omni_voice_design:%:{chapter}',))
        volume_delete.collect_exports(project, volume == 1, files)
        volume_delete.collect_audio_exports(project, volume, files)
