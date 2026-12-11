from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import uuid
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .store import Project

__all__ = ['SYSTEM_ROLES', 'SYSTEM_TO_ROLE', 'name_key', 'is_group', 'resolve_id',
           'internal_id', 'public_id', 'voice_role', 'registry', 'add_alias',
           'register_character', 'remap_script_ids', 'migrate', '_generic', '_SYSTEM_NAMES']

SYSTEM_ROLES = {
    'SYS_NARRATOR': 'Người kể chuyện',
    'SYS_CROWD': 'Đám đông',
    'SYS_EXTRA_MALE': 'Vai phụ nam',
    'SYS_EXTRA_FEMALE': 'Vai phụ nữ',
}
SYSTEM_TO_ROLE = {
    'SYS_NARRATOR': 'narrator',
    'SYS_CROWD': 'crowd',
    'SYS_EXTRA_MALE': 'extra_male',
    'SYS_EXTRA_FEMALE': 'extra_female',
}
_LONG_VOWELS = str.maketrans({'ā': 'aa', 'ī': 'ii', 'ū': 'uu', 'ē': 'ee', 'ō': 'ou'})
_GROUP_NOUNS = (r'crowd|group|students|classmates|boys|girls|people|voices|soldiers|guards|'
                r'villagers|children|friends|audience|onlookers|spectators|everyone|everybody')
_GROUP_PREFIXES = (r'the|a|an|some|all|many|several|other|remaining|noisy|angry|excited|'
                   r'surrounding|nearby|male|female|young|old|school|fellow|our|their')
_GENERIC_NOUNS = (r'student|classmate|boy|girl|man|woman|child|guard|soldier|teacher|stranger|'
                  r'person|shopkeeper|clerk|waiter|waitress|narrator|speaker|listener')
_SYSTEM_NAMES = {
    label.casefold(): identity
    for identity, labels in {
        'SYS_NARRATOR': ('SYS_NARRATOR', 'narrator', 'người kể chuyện', 'người dẫn chuyện'),
        'SYS_CROWD': ('SYS_CROWD', 'crowd', 'đám đông'),
        'SYS_EXTRA_MALE': ('SYS_EXTRA_MALE', 'extra_male', 'extra male', 'vai phụ nam'),
        'SYS_EXTRA_FEMALE': ('SYS_EXTRA_FEMALE', 'extra_female', 'extra female', 'vai phụ nữ'),
    }.items()
    for label in labels
}


def name_key(name: str) -> str:
    return ' '.join(unicodedata.normalize('NFC', name).casefold().translate(_LONG_VOWELS).split())


def is_group(name: str) -> bool:
    key = name_key(name).strip(' .!?…。!！?？')
    return bool(
        re.fullmatch(rf'(?:(?:{_GROUP_PREFIXES})\s+)*(?:{_GROUP_NOUNS})(?:\s+of\s+.+)?', key)
        or re.fullmatch(r'.+\s+(?:and|&)\s+(?:(?:his|her|their)\s+)?(?:friends|classmates|companions|others)', key)
        or re.fullmatch(r'(?:a |the )?(?:group|crowd|chorus)\s+of\s+.+', key)
        or re.fullmatch(r'(?:nhóm|một nhóm|đám|một đám|các|những)\s+(?:học sinh|sinh viên|nam sinh|nữ sinh|'
                        r'bạn|người|binh lính|lính|trẻ em|giọng nói|dân làng)(?:\s+.+)?', key)
        or re.fullmatch(r'(?:class\s+(?:[0-9]+[- ]?[a-z]?|[a-z])|クラス[0-9a-z]+)', key)
        or re.fullmatch(rf'(?:{_GROUP_NOUNS})\s+(?:and|&)\s+(?:{_GROUP_NOUNS})', key)
        or re.fullmatch(r'.+\s+và\s+(?:các bạn|bạn bè|đồng bọn)', key)
        or key in {'đám đông', 'mọi người', 'tất cả mọi người', 'cả lớp', 'cả nhóm', 'khán giả',
                   'các bạn', 'những người khác', 'みんな', '皆', '皆さん', '群衆',
                   '観客', '生徒たち', '学生たち', 'クラスメイトたち', '彼ら', '彼女ら'}
    )


def _generic(name: str) -> bool:
    key = name_key(name)
    return bool(
        key in {'unknown', 'review', 'anonymous', 'unnamed', 'không rõ', 'vô danh', 'nam sinh',
                'nữ sinh', 'học sinh nam', 'học sinh nữ', 'cậu bé', 'cô bé', 'người đàn ông',
                'người phụ nữ', 'người lạ', 'giáo viên', 'học sinh', 'người nói', 'người nghe'}
        or re.fullmatch(rf'(?:(?:a|an|the|young|old|male|female|another|unknown|unnamed|tall|short|'
                        rf'blond|blonde|black-haired|brown-haired|silver-haired|red-haired)\s+)*'
                        rf'(?:{_GENERIC_NOUNS})(?:\s+(?:with|in|wearing|who|standing|sitting)\s+.+)?', key)
        or re.fullmatch(rf'(?:a|an|the|unknown|unnamed)\s+.+\s+(?:{_GENERIC_NOUNS})', key)
    )


def _novel(project: Project) -> str:
    return project.setting('novel_id')


def _owners(project: Project, identity: str) -> set[int]:
    key = name_key(identity)
    return {i for i, label in project.db.execute('''SELECT id,name FROM characters WHERE novel_id=?
        UNION ALL SELECT c.id,a.name FROM aliases a JOIN characters c ON c.id=a.character WHERE c.novel_id=?''',
                                                (_novel(project), _novel(project))) if name_key(label) == key}


def resolve_id(project: Project, identity: str) -> str | None:
    if identity in SYSTEM_ROLES:
        return identity
    row = project.db.execute('SELECT public_id FROM characters WHERE public_id=? AND novel_id=?',
                             (identity, _novel(project))).fetchone()
    if row:
        return row[0]
    if identity.startswith(('char_', 'SYS_')) or is_group(identity):
        return None
    owners = _owners(project, identity)
    return public_id(project, next(iter(owners))) if len(owners) == 1 else None


def _is_legacy_characters(db: sqlite3.Connection) -> bool:
    row = db.execute('PRAGMA user_version').fetchone()
    version = int(row[0]) if row else 0
    if not (1 <= version < 9):
        return False
    return not any(col[1] == 'public_id' for col in db.execute('PRAGMA table_info(characters)'))


def _snapshot_character_maps(project: Project) -> tuple[bool, dict[int, str], dict[str, int]] | None:
    snap = getattr(project, '_snapshot_cache', None)
    if snap is None:
        return None
    if snap.character_maps is None:
        is_legacy = _is_legacy_characters(project.db)
        if is_legacy:
            rows = project.db.execute('SELECT id FROM characters').fetchall()
            id_to_public = {int(cid): f'legacy_char_{int(cid)}' for (cid,) in rows}
            public_to_id = {pub: cid for cid, pub in id_to_public.items()}
        else:
            novel = _novel(project)
            rows = project.db.execute(
                'SELECT id, public_id FROM characters WHERE novel_id=?',
                (novel,),
            ).fetchall()
            id_to_public = {int(cid): pub for cid, pub in rows if pub is not None}
            public_to_id = {pub: int(cid) for cid, pub in rows if pub is not None}
        snap.character_maps = (is_legacy, id_to_public, public_to_id)
    return snap.character_maps


def internal_id(project: Project, public_id: str) -> int | None:
    maps = _snapshot_character_maps(project)
    if maps is not None:
        is_legacy, id_to_public, public_to_id = maps
        if is_legacy:
            if public_id.startswith('legacy_char_') and public_id[12:].isdigit():
                candidate = int(public_id[12:])
                return candidate if candidate in id_to_public else None
            return None
        return public_to_id.get(public_id)
    if _is_legacy_characters(project.db):
        if public_id.startswith('legacy_char_') and public_id[12:].isdigit():
            candidate = int(public_id[12:])
            row = project.db.execute('SELECT id FROM characters WHERE id=?', (candidate,)).fetchone()
            return row[0] if row else None
        return None
    row = project.db.execute('SELECT id FROM characters WHERE public_id=? AND novel_id=?',
                             (public_id, _novel(project))).fetchone()
    return row[0] if row else None


def public_id(project: Project, internal_id: int) -> str | None:
    maps = _snapshot_character_maps(project)
    if maps is not None:
        _, id_to_public, _ = maps
        return id_to_public.get(internal_id)
    if _is_legacy_characters(project.db):
        row = project.db.execute('SELECT id FROM characters WHERE id=?', (internal_id,)).fetchone()
        return f'legacy_char_{row[0]}' if row else None
    row = project.db.execute('SELECT public_id FROM characters WHERE id=? AND novel_id=?',
                             (internal_id, _novel(project))).fetchone()
    return row[0] if row else None


def voice_role(project: Project, speaker_id: str) -> str:
    if speaker_id in SYSTEM_TO_ROLE:
        return SYSTEM_TO_ROLE[speaker_id]
    character = internal_id(project, speaker_id)
    if character is None:
        raise ValueError('ID người nói không có trong danh bạ của truyện.')
    return f'character:{character}'


def registry(project: Project, version: str = 'vi', engine: str = '') -> list[dict[str, Any]]:
    aliases: dict[int, list[str]] = {}
    for character, name in project.db.execute('SELECT character,name FROM aliases ORDER BY folded,name'):
        aliases.setdefault(character, []).append(name)
    voices = project.voice_assignments(version, engine) if engine else {}
    result: list[dict[str, Any]] = []
    for character, identity, name, gender, traits, novel in project.db.execute('''
        SELECT id,public_id,name,gender,traits,novel_id FROM characters WHERE novel_id=? ORDER BY id''',
                                                                           (_novel(project),)):
        item = {'id': identity, 'canonical_name': name,
                'aliases': [alias for alias in aliases.get(character, []) if alias != name],
                'gender': gender, 'traits': traits, 'novel_id': novel}
        if engine:
            assignment = voices.get(f'character:{character}')
            item['voice_id'] = assignment[1] if assignment else None
        result.append(item)
    return result


def alias_error(project: Project, alias: str, *, owner_public_id: str | None = None) -> str | None:
    clean = alias.strip()
    if not clean or is_group(clean) or name_key(clean) in _SYSTEM_NAMES or clean.startswith(('char_', 'SYS_')):
        return 'Bí danh phải chỉ một cá nhân, không phải nhóm hay vai hệ thống.'
    if owner_public_id is not None:
        character = internal_id(project, owner_public_id)
        if character is None:
            return 'Nhân vật không có trong danh bạ của truyện.'
        if _owners(project, clean) - {character}:
            return 'Bí danh đã thuộc một nhân vật khác; cần xác nhận gộp nhân vật trước.'
        return None
    if _owners(project, clean):
        return 'Bí danh đã thuộc một nhân vật khác; cần xác nhận gộp nhân vật trước.'
    return None


def add_alias(project: Project, public_id: str, alias: str) -> None:
    character = internal_id(project, public_id)
    if character is None:
        raise ValueError('Nhân vật không có trong danh bạ của truyện.')
    if err := alias_error(project, alias, owner_public_id=public_id):
        raise ValueError(err)
    clean = alias.strip()
    project.db.execute('INSERT OR IGNORE INTO aliases(name,folded,character) VALUES (?,?,?)',
                       (clean, clean.casefold(), character))


def register_character(project: Project, canonical_name: str, *, aliases: Iterable[str] = (), gender: str = 'unknown',
                       traits: object = '') -> str:
    name = canonical_name.strip()
    if (not name or is_group(name) or (_generic(name) and not _owners(project, name)) or name_key(name) in _SYSTEM_NAMES
            or name.startswith(('char_', 'SYS_'))):
        raise ValueError('Chỉ tên riêng của một cá nhân được thêm vào danh bạ.')
    if gender not in {'unknown', 'male', 'female', 'other', 'nonbinary'} or not isinstance(traits, str):
        raise ValueError('Thông tin nhân vật không hợp lệ.')
    labels = list(dict.fromkeys([name, *(alias.strip() for alias in aliases)]))
    owners: set[int] = set()
    for label in labels:
        if not label or is_group(label) or name_key(label) in _SYSTEM_NAMES or label.startswith(('char_', 'SYS_')):
            raise ValueError('Bí danh phải chỉ một cá nhân, không phải nhóm hay vai hệ thống.')
        owners.update(_owners(project, label))
    if len(owners) > 1:
        raise ValueError('Tên và bí danh trỏ tới nhiều nhân vật; cần xác nhận gộp nhân vật trước.')
    character: int | None
    if owners:
        character = next(iter(owners))
        project.db.execute('''UPDATE characters SET gender=CASE WHEN gender='unknown' THEN ? ELSE gender END,
            traits=CASE WHEN traits='' THEN ? ELSE traits END WHERE id=?''', (gender, traits, character))
    else:
        character = project.db.execute('''INSERT INTO characters(name,public_id,novel_id,gender,traits)
            VALUES (?,?,?,?,?)''', (name, 'char_' + uuid.uuid4().hex, _novel(project), gender, traits)).lastrowid
        assert character is not None
    identity = public_id(project, character)
    assert identity is not None
    for label in labels:
        add_alias(project, identity, label)
    return identity


def remap_script_ids(result: str, identities: dict[str, str]) -> str:
    try:
        value = json.loads(result)
    except (ValueError, TypeError):
        return result
    changed = False

    def visit(item: dict[str, Any] | list[Any] | str | int | float | None) -> None:
        nonlocal changed
        if isinstance(item, dict):
            for key, child in item.items():
                if key in {'speaker_id', 'pov_character_id', 'canonical_id', 'addressee_id'} and isinstance(child, str):
                    if child in identities:
                        item[key] = identities[child]
                        changed = True
                else:
                    visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)

    visit(value)
    return json.dumps(value, ensure_ascii=False) if changed else result


def _records(db: sqlite3.Connection, sql: str, args: tuple[int | str, ...]) -> list[dict[str, object]]:
    cursor = db.execute(sql, args)
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor]


def _retire_system_characters(db: sqlite3.Connection) -> None:
    for character, name, identity in db.execute('SELECT id,name,public_id FROM characters').fetchall():
        system = _SYSTEM_NAMES.get(name_key(name))
        if system is None and is_group(name):
            system = 'SYS_CROWD'
        if system is None:
            invalid = [(alias, folded) for alias, folded in db.execute(
                'SELECT name,folded FROM aliases WHERE character=?', (character,))
                if is_group(alias) or name_key(alias) in _SYSTEM_NAMES]
            if invalid:
                db.execute('INSERT OR REPLACE INTO settings(name,value) VALUES (?,?)',
                           (f'registry_legacy_aliases:{character}', json.dumps(invalid, ensure_ascii=False)))
                db.executemany('DELETE FROM aliases WHERE character=? AND folded=?',
                               ((character, folded) for _, folded in invalid))
            continue
        role = SYSTEM_TO_ROLE[system]
        archive = {
            'character': _records(db, 'SELECT * FROM characters WHERE id=?', (character,)),
            'aliases': _records(db, 'SELECT * FROM aliases WHERE character=?', (character,)),
            'voices': _records(db, 'SELECT * FROM voices WHERE role=?', (f'character:{character}',)),
            'rules': _records(db, 'SELECT * FROM address_rules WHERE speaker=? OR target=?', (character, character)),
            'suggestions': _records(db, 'SELECT * FROM suggestions WHERE source=? OR target=?', (character, character)),
            'rejections': _records(db, 'SELECT * FROM suggestion_rejections WHERE first=? OR second=?',
                                   (character, character)),
        }
        db.execute('INSERT OR REPLACE INTO settings(name,value) VALUES (?,?)',
                   (f'registry_legacy_character:{character}', json.dumps(archive, ensure_ascii=False)))
        affected = 'SELECT chapter FROM spans WHERE character=? OR addressee=? OR speaker_id=? OR pov_character_id=?'
        refs = (character, character, identity, identity)
        db.execute(f'UPDATE audio SET current=0 WHERE chapter IN ({affected})', refs)
        db.execute('''UPDATE translations SET stale=1 WHERE edited IS NULL AND span IN
            (SELECT id FROM spans WHERE character=? OR addressee=?)''', (character, character))
        db.execute('''UPDATE spans SET role=?,character=NULL,speaker_id=?,
            segment_type=CASE WHEN ?='narrator' THEN 'narration' ELSE 'dialogue' END,
            pov_type='third_person',pov_character_id=NULL WHERE character=?''', (role, system, role, character))
        if system == 'SYS_NARRATOR':
            db.execute(
                "UPDATE spans SET role=CASE WHEN segment_type='dialogue' THEN 'review' ELSE role END, "
                "character=CASE WHEN segment_type='dialogue' THEN NULL ELSE character END, "
                "speaker_id=? WHERE speaker_id=?",
                (system, identity),
            )
        else:
            db.execute('UPDATE spans SET speaker_id=? WHERE speaker_id=?', (system, identity))
        db.execute("UPDATE spans SET pov_type='third_person',pov_character_id=NULL WHERE pov_character_id=?", (identity,))
        listener = 'group' if system == 'SYS_CROWD' else 'unknown'
        db.execute('UPDATE spans SET addressee_kind=?,addressee=NULL WHERE addressee=?', (listener, character))
        db.execute('DELETE FROM address_rules WHERE speaker=?', (character,))
        db.execute('UPDATE OR IGNORE address_rules SET target_kind=?,target=NULL WHERE target=?', (listener, character))
        db.execute('DELETE FROM address_rules WHERE target=?', (character,))
        db.execute('''INSERT OR IGNORE INTO voices(engine,version,role,model,voice,locked)
            SELECT engine,version,?,model,voice,locked FROM voices WHERE role=?''', (role, f'character:{character}'))
        db.execute('DELETE FROM voices WHERE role=?', (f'character:{character}',))
        for table, left, right in (('suggestions', 'source', 'target'), ('suggestion_rejections', 'first', 'second')):
            db.execute(f'DELETE FROM {table} WHERE {left}=? OR {right}=?', (character, character))
        db.execute('DELETE FROM aliases WHERE character=?', (character,))
        db.execute('DELETE FROM characters WHERE id=?', (character,))
        for chapter, version, unit, result in db.execute('SELECT chapter,version,unit,result FROM script_chunks').fetchall():
            remapped = remap_script_ids(result, {identity: system})
            if result != remapped:
                db.execute('UPDATE script_chunks SET result=? WHERE chapter=? AND version=? AND unit=?',
                           (remapped, chapter, version, unit))


def migrate(db: sqlite3.Connection) -> None:
    db.execute('SAVEPOINT character_registry')
    try:
        db.execute("INSERT OR IGNORE INTO settings(name,value) VALUES ('novel_id',?)", ('novel_' + uuid.uuid4().hex,))
        novel = db.execute("SELECT value FROM settings WHERE name='novel_id'").fetchone()[0]
        for table, columns in {
            'characters': {'public_id': "TEXT NOT NULL DEFAULT ''", 'novel_id': "TEXT NOT NULL DEFAULT ''",
                           'gender': "TEXT NOT NULL DEFAULT 'unknown'", 'traits': "TEXT NOT NULL DEFAULT ''"},
            'spans': {'segment_type': "TEXT NOT NULL DEFAULT ''", 'speaker_id': "TEXT NOT NULL DEFAULT ''",
                      'emotion': "TEXT NOT NULL DEFAULT ''", 'pov_type': "TEXT NOT NULL DEFAULT 'third_person'",
                      'pov_character_id': 'TEXT', 'pov_manual': 'INTEGER NOT NULL DEFAULT 0'},
        }.items():
            present = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
            for column, declaration in columns.items():
                if column not in present:
                    db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {declaration}')
        db.execute("UPDATE characters SET public_id='char_' || lower(hex(randomblob(16))) WHERE public_id=''")
        db.execute("UPDATE characters SET novel_id=? WHERE novel_id=''", (novel,))
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS character_public_id ON characters(public_id)')
        db.execute('''CREATE TABLE IF NOT EXISTS script_chunks (
            chapter INTEGER REFERENCES chapters(id) ON DELETE CASCADE, version TEXT, unit INTEGER,
            end_offset INTEGER, fingerprint TEXT, state TEXT, result TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(chapter,version,unit))''')
        db.execute('''CREATE TABLE IF NOT EXISTS script_warnings (
            chapter INTEGER REFERENCES chapters(id) ON DELETE CASCADE, start INTEGER, end INTEGER,
            code TEXT, message TEXT, UNIQUE(chapter,start,end,code))''')
        _retire_system_characters(db)
        db.execute('''UPDATE spans SET
            segment_type=CASE WHEN segment_type<>'' THEN segment_type
                WHEN role='narrator' THEN 'narration' ELSE 'dialogue' END,
            speaker_id=CASE WHEN speaker_id<>'' THEN speaker_id WHEN role='narrator' THEN 'SYS_NARRATOR'
                WHEN character IS NOT NULL THEN coalesce((SELECT public_id FROM characters WHERE id=spans.character),'SYS_EXTRA_MALE')
                WHEN role='crowd' THEN 'SYS_CROWD' WHEN role='extra_female' THEN 'SYS_EXTRA_FEMALE' ELSE 'SYS_EXTRA_MALE' END,
            pov_type=CASE WHEN role='narrator' AND character IS NOT NULL AND pov_character_id IS NULL
                THEN 'first_person' ELSE pov_type END,
            pov_character_id=CASE WHEN role='narrator' AND character IS NOT NULL AND pov_character_id IS NULL
                THEN (SELECT public_id FROM characters WHERE id=spans.character) ELSE pov_character_id END
            WHERE segment_type='' OR speaker_id='' ''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS character_registry_insert AFTER INSERT ON characters BEGIN
            UPDATE characters SET public_id=CASE WHEN NEW.public_id='' THEN 'char_' || lower(hex(randomblob(16))) ELSE NEW.public_id END,
                novel_id=CASE WHEN NEW.novel_id='' THEN (SELECT value FROM settings WHERE name='novel_id') ELSE NEW.novel_id END
                WHERE id=NEW.id;
        END''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS span_script_insert AFTER INSERT ON spans
            WHEN NEW.segment_type='' OR NEW.speaker_id='' BEGIN
            UPDATE spans SET segment_type=CASE WHEN NEW.segment_type<>'' THEN NEW.segment_type
                    WHEN NEW.role='narrator' THEN 'narration' ELSE 'dialogue' END,
                speaker_id=CASE WHEN NEW.speaker_id<>'' THEN NEW.speaker_id
                    WHEN NEW.role='narrator' THEN 'SYS_NARRATOR'
                    WHEN NEW.character IS NOT NULL THEN coalesce((SELECT public_id FROM characters WHERE id=NEW.character),'SYS_EXTRA_MALE')
                    WHEN NEW.role='crowd' THEN 'SYS_CROWD' WHEN NEW.role='extra_female' THEN 'SYS_EXTRA_FEMALE' ELSE 'SYS_EXTRA_MALE' END,
                pov_type=CASE WHEN NEW.role='narrator' AND NEW.character IS NOT NULL THEN 'first_person' ELSE NEW.pov_type END,
                pov_character_id=CASE WHEN NEW.role='narrator' AND NEW.character IS NOT NULL
                    THEN (SELECT public_id FROM characters WHERE id=NEW.character) ELSE NEW.pov_character_id END
                WHERE id=NEW.id;
        END''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS novel_id_immutable BEFORE UPDATE OF value ON settings
            WHEN OLD.name='novel_id' AND NEW.value<>OLD.value BEGIN
            SELECT RAISE(ABORT,'Novel ID is immutable'); END''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS novel_id_retained BEFORE DELETE ON settings
            WHEN OLD.name='novel_id' BEGIN SELECT RAISE(ABORT,'Novel ID is immutable'); END''')
        db.execute('PRAGMA user_version = 9')
        db.execute('RELEASE character_registry')
    except BaseException:
        db.execute('ROLLBACK TO character_registry')
        db.execute('RELEASE character_registry')
        raise
