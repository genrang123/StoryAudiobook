from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
import re
import sqlite3
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .store import Project

ADDRESSEE_KINDS = frozenset({'character', 'group', 'self', 'unknown'})
RULE_SCOPES = frozenset({'default', 'scene', 'from_marker'})


@dataclass(frozen=True)
class AddressRule:
    id: int
    version: str
    speaker_id: int
    target_kind: str
    target_id: int | None
    scope: str
    chapter_id: int | None
    start_offset: int | None
    end_offset: int | None
    self_term: str
    address_term: str
    note: str = ''
    manual: bool = True
    approved: bool = True


@dataclass(frozen=True)
class DirectedPairCount:
    speaker_id: int
    target_kind: str
    target_id: int | None
    count: int
    sample_span_ids: tuple[int, ...]


@dataclass(frozen=True)
class DriftItem:
    chapter_id: int
    span_id: int
    rule_id: int | None
    reason: str
    expected_self: str
    expected_address: str
    conflicting_terms: tuple[str, ...]
    manual_translation: bool


@dataclass(frozen=True)
class ImportRulesResult:
    imported: int
    skipped: tuple[tuple[str, str, str], ...]


@contextmanager
def _transaction(db: sqlite3.Connection) -> Iterator[None]:
    if db.in_transaction:
        yield
    else:
        with db:
            yield


def _language_code(version: str) -> str:
    from .store import language_code

    return language_code(version)


def _name_key(name: str) -> str:
    from .store import _name_key as store_name_key

    return store_name_key(name)


def _row_to_rule(row: tuple[Any, ...]) -> AddressRule:
    (
        rule_id,
        version,
        speaker_id,
        target_kind,
        target_id,
        scope,
        chapter_id,
        start_offset,
        end_offset,
        self_term,
        address_term,
        note,
        manual,
        approved,
    ) = row
    return AddressRule(
        id=rule_id,
        version=version,
        speaker_id=speaker_id,
        target_kind=target_kind,
        target_id=target_id,
        scope=scope,
        chapter_id=chapter_id,
        start_offset=start_offset,
        end_offset=end_offset,
        self_term=self_term,
        address_term=address_term,
        note=note,
        manual=bool(manual),
        approved=bool(approved),
    )


def _pref_key(rule: AddressRule | None) -> tuple[str, str, str] | None:
    if rule is None:
        return None
    return (rule.self_term, rule.address_term, rule.note)


def _chapter_order(project: Project) -> dict[int, int]:
    return {cid: i for i, (cid,) in enumerate(project.db.execute(
        'SELECT id FROM active_chapters ORDER BY volume_id,id'))}


def _match_rank(
    rule: AddressRule,
    order: dict[int, int],
    chapter_id: int,
    start_offset: int,
    end_offset: int,
) -> tuple[int, int, int, int] | None:
    if rule.scope == 'scene':
        if (
            rule.chapter_id == chapter_id
            and rule.start_offset is not None
            and rule.end_offset is not None
            and rule.start_offset < end_offset
            and rule.end_offset > start_offset
        ):
            return (0, rule.end_offset - rule.start_offset, -rule.start_offset, -rule.id)
        return None
    if rule.scope == 'from_marker':
        if (
            rule.chapter_id is not None
            and rule.start_offset is not None
            and chapter_id in order and rule.chapter_id in order
            and (order[rule.chapter_id] < order[chapter_id]
                 or (rule.chapter_id == chapter_id and rule.start_offset <= start_offset))
        ):
            return (1, -order[rule.chapter_id], -rule.start_offset, -rule.id)
        return None
    return (2, 0, 0, -rule.id)


def _pick_rule(
    order: dict[int, int],
    candidates: Sequence[AddressRule],
    chapter_id: int,
    start_offset: int,
    end_offset: int,
) -> AddressRule | None:
    best_rule: AddressRule | None = None
    best_rank: tuple[int, int, int, int] | None = None
    for rule in candidates:
        rank = _match_rank(rule, order, chapter_id, start_offset, end_offset)
        if rank is not None and (best_rank is None or rank < best_rank):
            best_rank = rank
            best_rule = rule
    return best_rule


def _validate_target(
    db: sqlite3.Connection,
    speaker_id: int,
    target_kind: str,
    target_id: int | None,
) -> None:
    if target_kind not in ADDRESSEE_KINDS or (target_kind == 'character') != (target_id is not None):
        raise ValueError('Loại người nghe không hợp lệ.')
    if not db.execute('SELECT 1 FROM characters WHERE id=?', (speaker_id,)).fetchone():
        raise ValueError('Nhân vật nói không còn tồn tại.')
    if target_kind == 'character':
        if target_id == speaker_id:
            raise ValueError('Dùng loại "self" khi nhân vật tự nói với chính mình.')
        if not db.execute('SELECT 1 FROM characters WHERE id=?', (target_id,)).fetchone():
            raise ValueError('Nhân vật nghe không còn tồn tại.')


def _validate_scope(
    db: sqlite3.Connection,
    scope: str,
    chapter_id: int | None,
    start_offset: int | None,
    end_offset: int | None,
) -> None:
    if scope not in RULE_SCOPES:
        raise ValueError('Phạm vi quy tắc xưng hô không hợp lệ.')
    if scope == 'default':
        if chapter_id is not None or start_offset is not None or end_offset is not None:
            raise ValueError('Quy tắc mặc định không dùng chương hoặc vị trí.')
        return
    if chapter_id is None or start_offset is None or start_offset < 0:
        raise ValueError('Quy tắc theo phạm vi cần chương và vị trí bắt đầu hợp lệ.')
    if not db.execute('SELECT 1 FROM chapters WHERE id=?', (chapter_id,)).fetchone():
        raise ValueError('Chương không tồn tại.')
    if scope == 'scene':
        if end_offset is None or end_offset <= start_offset:
            raise ValueError('Quy tắc theo cảnh cần khoảng vị trí hợp lệ.')
    elif end_offset is not None:
        raise ValueError('Quy tắc từ mốc không nhận vị trí kết thúc.')


def _find_slot_rule(
    db: sqlite3.Connection,
    version: str,
    speaker_id: int,
    target_kind: str,
    target_id: int | None,
    scope: str,
    chapter_id: int | None,
    start_offset: int | None,
    end_offset: int | None,
) -> AddressRule | None:
    row = db.execute(
        '''SELECT id,version,speaker,target_kind,target,scope,chapter,start_offset,end_offset,
                  self_term,address_term,note,manual,approved
           FROM address_rules
           WHERE version=? AND speaker=? AND target_kind=? AND coalesce(target,-1)=coalesce(?,-1)
             AND scope=? AND coalesce(chapter,-1)=coalesce(?,-1)
             AND coalesce(start_offset,-1)=coalesce(?,-1)
             AND coalesce(end_offset,-1)=coalesce(?,-1)''',
        (version, speaker_id, target_kind, target_id, scope, chapter_id, start_offset, end_offset),
    ).fetchone()
    return _row_to_rule(row) if row is not None else None


def _candidate_spans_for_pair(
    db: sqlite3.Connection,
    version: str,
    speaker_id: int,
    target_kind: str,
    target_id: int | None,
    *,
    scope: str = 'default',
    chapter_id: int | None = None,
    start_offset: int | None = None,
    end_offset: int | None = None,
) -> list[tuple[int, int, int, int]]:
    where = [
        's.character=?',
        's.addressee_kind=?',
        'coalesce(s.addressee,-1)=coalesce(?,-1)',
        't.language=?',
        't.edited IS NULL',
    ]
    params: list[Any] = [speaker_id, target_kind, target_id, version]
    if scope == 'scene':
        assert chapter_id is not None and start_offset is not None and end_offset is not None
        where.extend(['s.chapter=?', 's.start<?', 's.end>?'])
        params.extend([chapter_id, end_offset, start_offset])
    elif scope == 'from_marker':
        assert chapter_id is not None and start_offset is not None
        where.append('((c.volume_id,c.id) > (SELECT volume_id,id FROM chapters WHERE id=?) '
                     'OR (s.chapter=? AND s.start>=?))')
        params.extend([chapter_id, chapter_id, start_offset])
    sql = (
        'SELECT s.id,s.chapter,s.start,s.end FROM spans s '
        'JOIN active_chapters c ON c.id=s.chapter '
        'JOIN translations t ON t.span=s.id '
        f'WHERE {" AND ".join(where)}'
    )
    return db.execute(sql, params).fetchall()


def _invalidate_changed_spans(
    project: Project,
    version: str,
    spans: Sequence[tuple[int, int, int, int]],
    before: dict[int, tuple[str, str, str] | None],
    speaker_id: int,
    target_kind: str,
    target_id: int | None,
) -> None:
    if not spans:
        return
    rules = list_address_rules(
        project,
        version,
        speaker_id=speaker_id,
        target_kind=target_kind,
        target_id=target_id,
        approved_only=True,
    )
    dirty_chapters: set[int] = set()
    order = _chapter_order(project)
    for span_id, chapter_id, start_offset, end_offset in spans:
        after_pref = _pref_key(_pick_rule(order, rules, chapter_id, start_offset, end_offset))
        if before[span_id] != after_pref:
            project.db.execute(
                'UPDATE translations SET stale=1 WHERE span=? AND language=? AND edited IS NULL',
                (span_id, version),
            )
            project.db.execute(
                'DELETE FROM reading_pauses WHERE chapter=? AND version=? AND unit=?',
                (chapter_id, version, span_id),
            )
            dirty_chapters.add(chapter_id)
    for chapter_id in dirty_chapters:
        project._invalidate_audio(chapter_id, version)


def set_listener(
    project: Project,
    span_id: int,
    addressee_kind: str,
    addressee_id: int | None = None,
) -> bool:
    if addressee_kind not in ADDRESSEE_KINDS or (addressee_kind == 'character') != (addressee_id is not None):
        raise ValueError('Người nghe không hợp lệ.')
    row = project.db.execute(
        'SELECT chapter,role,character,addressee_kind,addressee FROM spans WHERE id=?',
        (span_id,),
    ).fetchone()
    if row is None:
        raise ValueError('Đoạn gốc không còn tồn tại.')
    chapter_id, role, speaker_id, old_kind, old_id = row
    if role == 'narrator' and addressee_kind != 'unknown':
        raise ValueError('Đoạn người kể không có người nghe.')
    if addressee_kind == 'character':
        if speaker_id is not None and addressee_id == speaker_id:
            raise ValueError('Dùng loại "self" khi nhân vật tự nói với chính mình.')
        if not project.db.execute('SELECT 1 FROM characters WHERE id=?', (addressee_id,)).fetchone():
            raise ValueError('Nhân vật nghe không còn tồn tại.')
    with _transaction(project.db):
        if (addressee_kind, addressee_id) == (old_kind, old_id):
            project.db.execute('UPDATE spans SET addressee_manual=1 WHERE id=?', (span_id,))
            return False
        project.db.execute(
            'UPDATE spans SET addressee_kind=?,addressee=?,addressee_manual=1 WHERE id=?',
            (addressee_kind, addressee_id, span_id),
        )
        updated = project.db.execute(
            'UPDATE translations SET stale=1 WHERE span=? AND edited IS NULL',
            (span_id,),
        ).rowcount
        project.db.execute(
            'DELETE FROM reading_pauses WHERE chapter=? AND version<>? AND unit=?',
            (chapter_id, 'original', span_id),
        )
        if updated:
            project.db.execute(
                'UPDATE audio SET current=0 WHERE chapter=? AND version<>?',
                (chapter_id, 'original'),
            )
    return True


def list_address_rules(
    project: Project,
    version: str | None = None,
    *,
    speaker_id: int | None = None,
    target_kind: str | None = None,
    target_id: int | None = None,
    scope: str | None = None,
    chapter_id: int | None = None,
    approved_only: bool = False,
) -> list[AddressRule]:
    clauses = ['(chapter IS NULL OR chapter IN (SELECT id FROM active_chapters))']
    params: list[Any] = []
    if version is not None:
        clauses.append('version=?')
        params.append(_language_code(version))
    if speaker_id is not None:
        clauses.append('speaker=?')
        params.append(speaker_id)
    if target_kind is not None:
        if target_kind not in ADDRESSEE_KINDS:
            raise ValueError('Loại người nghe không hợp lệ.')
        clauses.append('target_kind=?')
        params.append(target_kind)
    if target_id is not None:
        clauses.append('target=?')
        params.append(target_id)
    if scope is not None:
        if scope not in RULE_SCOPES:
            raise ValueError('Phạm vi quy tắc xưng hô không hợp lệ.')
        clauses.append('scope=?')
        params.append(scope)
    if chapter_id is not None:
        clauses.append('chapter=?')
        params.append(chapter_id)
    if approved_only:
        clauses.append('approved=1')
    where = f'WHERE {" AND ".join(clauses)}' if clauses else ''
    rows = project.db.execute(
        f'''SELECT id,version,speaker,target_kind,target,scope,chapter,start_offset,end_offset,
                   self_term,address_term,note,manual,approved
            FROM address_rules {where}
            ORDER BY version,speaker,target_kind,coalesce(target,-1),scope,
                     coalesce(chapter,-1),coalesce(start_offset,-1),id''',
        params,
    ).fetchall()
    return [_row_to_rule(row) for row in rows]


def resolve_address_rule(
    project: Project,
    version: str,
    speaker_id: int | None,
    target_kind: str,
    target_id: int | None,
    chapter_id: int,
    start_offset: int,
    end_offset: int,
) -> AddressRule | None:
    if speaker_id is None or target_kind not in ADDRESSEE_KINDS:
        return None
    if target_kind == 'character' and target_id is None:
        return None
    if target_kind != 'character':
        target_id = None
    rules = list_address_rules(
        project,
        version,
        speaker_id=speaker_id,
        target_kind=target_kind,
        target_id=target_id,
        approved_only=True,
    )
    return _pick_rule(_chapter_order(project), rules, chapter_id, start_offset, end_offset)


def upsert_address_rule(
    project: Project,
    version: str,
    speaker_id: int,
    target_kind: str,
    target_id: int | None,
    scope: str = 'default',
    *,
    chapter_id: int | None = None,
    start_offset: int | None = None,
    end_offset: int | None = None,
    self_term: str = '',
    address_term: str = '',
    note: str = '',
    manual: bool = True,
    approved: bool = True,
    overwrite_manual: bool = True,
    overwrite_existing: bool = True,
) -> AddressRule:
    version = _language_code(version)
    _validate_target(project.db, speaker_id, target_kind, target_id)
    _validate_scope(project.db, scope, chapter_id, start_offset, end_offset)
    clean_self = self_term.strip()
    clean_addr = address_term.strip()
    clean_note = note.strip()
    if not clean_self and not clean_addr:
        raise ValueError('Cần nhập ít nhất một từ xưng hoặc gọi.')

    with _transaction(project.db):
        existing = _find_slot_rule(
            project.db,
            version,
            speaker_id,
            target_kind,
            target_id,
            scope,
            chapter_id,
            start_offset,
            end_offset,
        )
        if existing is not None:
            if not overwrite_existing or (existing.manual and not overwrite_manual):
                return existing
        candidates = _candidate_spans_for_pair(
            project.db,
            version,
            speaker_id,
            target_kind,
            target_id,
            scope=scope,
            chapter_id=chapter_id,
            start_offset=start_offset,
            end_offset=end_offset,
        )
        before_rules = list_address_rules(
            project,
            version,
            speaker_id=speaker_id,
            target_kind=target_kind,
            target_id=target_id,
            approved_only=True,
        )
        order = _chapter_order(project)
        before = {
            sid: _pref_key(_pick_rule(order, before_rules, chap, s_start, s_end))
            for sid, chap, s_start, s_end in candidates
        }
        if existing is None:
            rule_id = project.db.execute(
                '''INSERT INTO address_rules(
                       version,speaker,target_kind,target,scope,chapter,start_offset,end_offset,
                       self_term,address_term,note,manual,approved
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (
                    version,
                    speaker_id,
                    target_kind,
                    target_id,
                    scope,
                    chapter_id,
                    start_offset,
                    end_offset,
                    clean_self,
                    clean_addr,
                    clean_note,
                    int(manual),
                    int(approved),
                ),
            ).lastrowid
            assert rule_id is not None
        else:
            rule_id = existing.id
            project.db.execute(
                '''UPDATE address_rules
                   SET self_term=?,address_term=?,note=?,manual=?,approved=?
                   WHERE id=?''',
                (clean_self, clean_addr, clean_note, int(manual), int(approved), rule_id),
            )
        _invalidate_changed_spans(project, version, candidates, before, speaker_id, target_kind, target_id)
        row = project.db.execute(
            '''SELECT id,version,speaker,target_kind,target,scope,chapter,start_offset,end_offset,
                      self_term,address_term,note,manual,approved
               FROM address_rules WHERE id=?''',
            (rule_id,),
        ).fetchone()
        assert row is not None
        return _row_to_rule(row)


def delete_address_rule(project: Project, rule_id: int) -> bool:
    row = project.db.execute(
        '''SELECT id,version,speaker,target_kind,target,scope,chapter,start_offset,end_offset,
                  self_term,address_term,note,manual,approved
           FROM address_rules WHERE id=?''',
        (rule_id,),
    ).fetchone()
    if row is None:
        return False
    rule = _row_to_rule(row)
    with _transaction(project.db):
        candidates = _candidate_spans_for_pair(
            project.db,
            rule.version,
            rule.speaker_id,
            rule.target_kind,
            rule.target_id,
            scope=rule.scope,
            chapter_id=rule.chapter_id,
            start_offset=rule.start_offset,
            end_offset=rule.end_offset,
        )
        before_rules = list_address_rules(
            project,
            rule.version,
            speaker_id=rule.speaker_id,
            target_kind=rule.target_kind,
            target_id=rule.target_id,
            approved_only=True,
        )
        order = _chapter_order(project)
        before = {
            sid: _pref_key(_pick_rule(order, before_rules, chap, s_start, s_end))
            for sid, chap, s_start, s_end in candidates
        }
        project.db.execute('DELETE FROM address_rules WHERE id=?', (rule_id,))
        _invalidate_changed_spans(
            project,
            rule.version,
            candidates,
            before,
            rule.speaker_id,
            rule.target_kind,
            rule.target_id,
        )
    return True


def set_rule_approved(project: Project, rule_id: int, approved: bool) -> AddressRule:
    row = project.db.execute(
        '''SELECT id,version,speaker,target_kind,target,scope,chapter,start_offset,end_offset,
                  self_term,address_term,note,manual,approved
           FROM address_rules WHERE id=?''',
        (rule_id,),
    ).fetchone()
    if row is None:
        raise ValueError('Quy tắc xưng hô không tồn tại.')
    rule = _row_to_rule(row)
    if rule.approved == approved:
        return rule
    with _transaction(project.db):
        candidates = _candidate_spans_for_pair(
            project.db,
            rule.version,
            rule.speaker_id,
            rule.target_kind,
            rule.target_id,
            scope=rule.scope,
            chapter_id=rule.chapter_id,
            start_offset=rule.start_offset,
            end_offset=rule.end_offset,
        )
        before_rules = list_address_rules(
            project,
            rule.version,
            speaker_id=rule.speaker_id,
            target_kind=rule.target_kind,
            target_id=rule.target_id,
            approved_only=True,
        )
        order = _chapter_order(project)
        before = {
            sid: _pref_key(_pick_rule(order, before_rules, chap, s_start, s_end))
            for sid, chap, s_start, s_end in candidates
        }
        project.db.execute('UPDATE address_rules SET approved=? WHERE id=?', (int(approved), rule_id))
        _invalidate_changed_spans(
            project,
            rule.version,
            candidates,
            before,
            rule.speaker_id,
            rule.target_kind,
            rule.target_id,
        )
        updated = project.db.execute(
            '''SELECT id,version,speaker,target_kind,target,scope,chapter,start_offset,end_offset,
                      self_term,address_term,note,manual,approved
               FROM address_rules WHERE id=?''',
            (rule_id,),
        ).fetchone()
        assert updated is not None
        return _row_to_rule(updated)


def scan_listener_pairs(
    project: Project,
    chapter_ids: Sequence[int] | None = None,
    *,
    min_count: int = 1,
    include_unknown: bool = False,
) -> list[DirectedPairCount]:
    if chapter_ids is not None and not chapter_ids:
        return []
    clauses = [
        "s.role='character'",
        's.character IS NOT NULL',
        "trim(substr(c.text,s.start+1,s.end-s.start)) != ''",
    ]
    params: list[Any] = []
    if not include_unknown:
        clauses.append("s.addressee_kind != 'unknown'")
    if chapter_ids is None:
        clauses.append('c.included=1')
    else:
        placeholders = ','.join('?' for _ in chapter_ids)
        clauses.append(f's.chapter IN ({placeholders})')
        params.extend(chapter_ids)
    rows = project.db.execute(
        f'''SELECT s.id,s.character,s.addressee_kind,s.addressee,
                   substr(c.text,s.start+1,s.end-s.start)
            FROM spans s
            JOIN active_chapters c ON c.id=s.chapter
            WHERE {" AND ".join(clauses)}
            ORDER BY c.volume_id,s.chapter,s.start,s.id''',
        params,
    ).fetchall()
    grouped: dict[tuple[int, str, int | None], list[int]] = defaultdict(list)
    for span_id, speaker_id, target_kind, target_id, span_text in rows:
        if span_text and span_text.strip():
            grouped[(speaker_id, target_kind, target_id)].append(span_id)
    results = [
        DirectedPairCount(
            speaker_id=speaker_id,
            target_kind=target_kind,
            target_id=target_id,
            count=len(span_ids),
            sample_span_ids=tuple(span_ids[:5]),
        )
        for (speaker_id, target_kind, target_id), span_ids in grouped.items()
        if len(span_ids) >= min_count
    ]
    results.sort(key=lambda item: (-item.count, item.speaker_id, item.target_kind, item.target_id or 0))
    return results


def seed_default_rules(
    project: Project,
    version: str,
    entries: Sequence[
        tuple[int, str, int | None, str, str] | tuple[int, str, int | None, str, str, str]
    ],
    *,
    manual: bool = False,
    approved: bool = True,
) -> list[AddressRule]:
    version = _language_code(version)
    inserted: list[AddressRule] = []
    with _transaction(project.db):
        for entry in entries:
            if len(entry) == 5:
                speaker_id, target_kind, target_id, self_term, address_term = entry
                note = ''
            else:
                speaker_id, target_kind, target_id, self_term, address_term, note = entry
            existing = _find_slot_rule(
                project.db,
                version,
                speaker_id,
                target_kind,
                target_id,
                'default',
                None,
                None,
                None,
            )
            if existing is not None:
                continue
            inserted.append(
                upsert_address_rule(
                    project,
                    version,
                    speaker_id,
                    target_kind,
                    target_id,
                    'default',
                    self_term=self_term,
                    address_term=address_term,
                    note=note,
                    manual=manual,
                    approved=approved,
                    overwrite_manual=False,
                    overwrite_existing=False,
                )
            )
    return inserted


def apply_address_rules(
    project: Project,
    chapter_id: int,
    version: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    version = _language_code(version)
    spans = payload.get('spans')
    if not isinstance(spans, list):
        return payload

    span_rows = {
        span_id: (start, end, role, character, akind, aid)
        for span_id, start, end, role, character, akind, aid in project.db.execute(
            'SELECT id,start,end,role,character,addressee_kind,addressee FROM spans WHERE chapter=?',
            (chapter_id,),
        )
    }
    char_names = dict(project.db.execute('SELECT id,name FROM characters').fetchall())
    rules_by_pair: dict[tuple[int, str, int | None], list[AddressRule]] = defaultdict(list)
    for rule in list_address_rules(project, version, approved_only=True):
        rules_by_pair[(rule.speaker_id, rule.target_kind, rule.target_id)].append(rule)

    order = _chapter_order(project)
    for item in spans:
        if not isinstance(item, dict):
            continue
        span_id = item.get('span_id')
        db_row = span_rows.get(span_id) if isinstance(span_id, int) else None
        if db_row is not None:
            start_offset, end_offset, _, db_char, db_akind, db_aid = db_row
            speaker_id = item.get('character_id', db_char)
            akind = item.get('addressee_kind', db_akind)
            aid = item.get('addressee_id', db_aid)
        else:
            start_offset = int(item.get('start', 0))
            end_offset = int(item.get('end', start_offset + 1))
            speaker_id = item.get('character_id')
            akind = item.get('addressee_kind', 'unknown')
            aid = item.get('addressee_id')

        if akind not in ADDRESSEE_KINDS or (akind == 'character' and aid is None):
            akind, aid = 'unknown', None
        elif akind != 'character':
            aid = None
        if speaker_id is not None and akind == 'character' and aid == speaker_id:
            akind, aid = 'self', None

        item['addressee_kind'] = akind
        item['addressee_id'] = aid
        if not item.get('addressee_name'):
            item['addressee_name'] = char_names.get(aid) if akind == 'character' and aid is not None else None

        rule = (
            _pick_rule(order, rules_by_pair.get((speaker_id, akind, aid), ()), chapter_id, start_offset, end_offset)
            if isinstance(speaker_id, int) and item.get('role') != 'narrator'
            else None
        )
        if rule is None:
            item.pop('address_preference', None)
        else:
            pref: dict[str, str] = {}
            if rule.self_term:
                pref['self_term'] = rule.self_term
            if rule.address_term:
                pref['address_term'] = rule.address_term
            if rule.note:
                pref['note'] = rule.note
            item['address_preference'] = pref
    return payload


def _word_present(text: str, term: str) -> bool:
    clean = term.strip().casefold()
    if not clean:
        return False
    pattern = r'(?<!\w)' + re.escape(clean) + r'(?!\w)'
    return re.search(pattern, text.casefold()) is not None


def review_address_drift(
    project: Project,
    version: str,
    chapter_id: int | None = None,
) -> list[DriftItem]:
    version = _language_code(version)
    all_rules = list_address_rules(project, version, approved_only=True)
    rules_by_pair: dict[tuple[int, str, int | None], list[AddressRule]] = defaultdict(list)
    competing_self: set[str] = set()
    competing_addr: set[str] = set()
    for rule in all_rules:
        rules_by_pair[(rule.speaker_id, rule.target_kind, rule.target_id)].append(rule)
        if rule.self_term:
            competing_self.add(rule.self_term)
        if rule.address_term:
            competing_addr.add(rule.address_term)

    chapters = (
        [c for c in project.chapters() if c.id == chapter_id]
        if chapter_id is not None
        else [c for c in project.chapters() if c.included]
    )
    edited_spans = {
        span_id
        for (span_id,) in project.db.execute(
            'SELECT span FROM translations WHERE language=? AND edited IS NOT NULL',
            (version,),
        )
    }
    findings: list[DriftItem] = []
    order = _chapter_order(project)
    for chapter in chapters:
        for span in project.spans(chapter.id, version):
            if span.role == 'narrator' or not span.text.strip() or not span.translation:
                continue
            active = (
                _pick_rule(
                    order,
                    rules_by_pair.get((span.character_id, span.addressee_kind, span.addressee_id), ()),
                    chapter.id,
                    span.start,
                    span.end,
                )
                if span.character_id is not None
                else None
            )
            conflicts: list[str] = []
            if active is not None:
                if active.self_term and not _word_present(span.translation, active.self_term):
                    for term in sorted(competing_self):
                        if term.casefold() != active.self_term.casefold() and _word_present(
                            span.translation, term
                        ):
                            conflicts.append(term)
                if active.address_term and not _word_present(span.translation, active.address_term):
                    for term in sorted(competing_addr):
                        if term.casefold() != active.address_term.casefold() and _word_present(
                            span.translation, term
                        ):
                            conflicts.append(term)
            if span.stale and conflicts:
                reason = 'stale_and_conflict'
            elif span.stale:
                reason = 'stale'
            elif conflicts:
                reason = 'term_conflict'
            else:
                continue
            findings.append(
                DriftItem(
                    chapter_id=chapter.id,
                    span_id=span.id,
                    rule_id=active.id if active is not None else None,
                    reason=reason,
                    expected_self=active.self_term if active is not None else '',
                    expected_address=active.address_term if active is not None else '',
                    conflicting_terms=tuple(dict.fromkeys(conflicts)),
                    manual_translation=span.id in edited_spans,
                )
            )
    return findings


def export_default_rules(project: Project, version: str) -> list[dict[str, str]]:
    version = _language_code(version)
    char_names = dict(project.db.execute('SELECT id,name FROM characters').fetchall())
    rules = list_address_rules(project, version, scope='default', approved_only=True)
    exported: list[dict[str, str]] = []
    for rule in rules:
        speaker_name = char_names.get(rule.speaker_id)
        if not speaker_name:
            continue
        if rule.target_kind == 'character':
            target_name = char_names.get(rule.target_id) if rule.target_id is not None else None
            if not target_name:
                continue
        else:
            target_name = ''
        exported.append(
            {
                'version': version,
                'speaker': speaker_name,
                'target_kind': rule.target_kind,
                'target': target_name,
                'self_term': rule.self_term,
                'address_term': rule.address_term,
                'note': rule.note,
            }
        )
    return exported


def import_default_rules(
    project: Project,
    version: str,
    items: Sequence[Mapping[str, Any]],
    *,
    overwrite_manual: bool = False,
) -> ImportRulesResult:
    version = _language_code(version)
    by_canonical: dict[str, list[int]] = defaultdict(list)
    for char_id, name in project.db.execute('SELECT id,name FROM characters').fetchall():
        by_canonical[_name_key(name)].append(char_id)

    imported = 0
    skipped: list[tuple[str, str, str]] = []
    with _transaction(project.db):
        for entry in items:
            speaker_name = str(entry.get('speaker', '')).strip()
            target_kind = str(entry.get('target_kind', 'character')).strip()
            target_name = str(entry.get('target', '')).strip()
            self_term = str(entry.get('self_term', '')).strip()
            address_term = str(entry.get('address_term', '')).strip()
            note = str(entry.get('note', '')).strip()
            target_label = target_name if target_kind == 'character' else target_kind

            if not speaker_name or target_kind not in ADDRESSEE_KINDS or (not self_term and not address_term):
                skipped.append((speaker_name, target_label, 'invalid'))
                continue

            speaker_matches = by_canonical.get(_name_key(speaker_name), [])
            if not speaker_matches:
                skipped.append((speaker_name, target_label, 'missing_speaker'))
                continue
            if len(speaker_matches) > 1:
                skipped.append((speaker_name, target_label, 'ambiguous_speaker'))
                continue
            speaker_id = speaker_matches[0]

            target_id: int | None = None
            if target_kind == 'character':
                if not target_name:
                    skipped.append((speaker_name, target_label, 'missing_target'))
                    continue
                target_matches = by_canonical.get(_name_key(target_name), [])
                if not target_matches:
                    skipped.append((speaker_name, target_label, 'missing_target'))
                    continue
                if len(target_matches) > 1:
                    skipped.append((speaker_name, target_label, 'ambiguous_target'))
                    continue
                target_id = target_matches[0]
                if target_id == speaker_id:
                    skipped.append((speaker_name, target_label, 'self_target'))
                    continue

            existing = _find_slot_rule(
                project.db,
                version,
                speaker_id,
                target_kind,
                target_id,
                'default',
                None,
                None,
                None,
            )
            if existing is not None and existing.manual and not overwrite_manual:
                skipped.append((speaker_name, target_label, 'existing_manual'))
                continue

            upsert_address_rule(
                project,
                version,
                speaker_id,
                target_kind,
                target_id,
                'default',
                self_term=self_term,
                address_term=address_term,
                note=note,
                manual=True,
                approved=True,
                overwrite_manual=overwrite_manual,
                overwrite_existing=True,
            )
            imported += 1
    return ImportRulesResult(imported=imported, skipped=tuple(skipped))


def merge_character_rules(
    project: Project,
    source: int,
    target: int,
    *,
    rule_conflict: str = 'raise',
) -> None:
    if rule_conflict not in {'raise', 'keep_target', 'keep_source'}:
        raise ValueError('Chế độ xử lý xung đột quy tắc xưng hô không hợp lệ.')

    # Gather rules referencing source before mutating anything.
    source_rules = [
        _row_to_rule(row)
        for row in project.db.execute(
            '''SELECT id,version,speaker,target_kind,target,scope,chapter,start_offset,end_offset,
                      self_term,address_term,note,manual,approved
               FROM address_rules WHERE speaker=? OR target=? ORDER BY id''',
            (source, source),
        )
    ]

    # Validate manual conflicts before modifying spans/rules.
    plans: list[tuple[AddressRule, AddressRule | None, int, int | None]] = []
    for rule in source_rules:
        new_speaker = target if rule.speaker_id == source else rule.speaker_id
        new_target = target if rule.target_id == source else rule.target_id
        if rule.target_kind == 'character' and new_speaker == new_target:
            plans.append((rule, None, new_speaker, new_target))
            continue
        other = _find_slot_rule(
            project.db,
            rule.version,
            new_speaker,
            rule.target_kind,
            new_target,
            rule.scope,
            rule.chapter_id,
            rule.start_offset,
            rule.end_offset,
        )
        if other is not None and other.id != rule.id:
            if (
                _pref_key(rule) != _pref_key(other)
                and rule.manual
                and other.manual
                and rule_conflict == 'raise'
            ):
                raise ValueError(
                    f'Hai nhân vật có quy tắc xưng hô thủ công xung đột cho bản {rule.version}. '
                    'Hãy xóa hoặc thống nhất một quy tắc trước khi gộp.'
                )
        plans.append((rule, other, new_speaker, new_target))

    # Snapshot non-speaker-merged listener spans that currently have unedited translations.
    listener_rows = project.db.execute(
        '''SELECT s.id,s.chapter,s.character,s.addressee_kind,s.addressee,s.start,s.end,t.language
           FROM spans s
           JOIN translations t ON t.span=s.id
           WHERE s.addressee IN (?,?) AND (s.character IS NULL OR s.character NOT IN (?,?))
             AND t.edited IS NULL''',
        (source, target, source, target),
    ).fetchall()
    versions_to_check = {lang for *_, lang in listener_rows}
    rules_cache: dict[tuple[str, int, str, int | None], list[AddressRule]] = {}
    before_listener: dict[tuple[int, str], tuple[tuple[str, str, str] | None, str, int | None]] = {}
    for lang in versions_to_check:
        for rule in list_address_rules(project, lang, approved_only=True):
            rules_cache.setdefault((lang, rule.speaker_id, rule.target_kind, rule.target_id), []).append(rule)
    order = _chapter_order(project)
    for sid, chap, spk, akind, aid, s_start, s_end, lang in listener_rows:
        pref = (
            _pref_key(_pick_rule(order, rules_cache.get((lang, spk, akind, aid), ()), chap, s_start, s_end))
            if spk is not None
            else None
        )
        before_listener[(sid, lang)] = (pref, akind, aid)

    # Update spans.addressee (self-talk when merged speaker == merged addressee).
    project.db.execute(
        '''UPDATE spans SET addressee_kind='self', addressee=NULL
           WHERE addressee IN (?,?) AND character IN (?,?)''',
        (source, target, source, target),
    )
    project.db.execute(
        'UPDATE spans SET addressee=? WHERE addressee=?',
        (target, source),
    )

    # Apply address_rules migration.
    for rule, other, new_speaker, new_target in plans:
        if rule.target_kind == 'character' and new_speaker == new_target:
            project.db.execute('DELETE FROM address_rules WHERE id=?', (rule.id,))
            continue
        if other is None or other.id == rule.id:
            project.db.execute(
                'UPDATE address_rules SET speaker=?,target=? WHERE id=?',
                (new_speaker, new_target, rule.id),
            )
            continue
        if _pref_key(rule) == _pref_key(other):
            project.db.execute(
                'UPDATE address_rules SET manual=?,approved=? WHERE id=?',
                (int(other.manual or rule.manual), int(other.approved or rule.approved), other.id),
            )
            project.db.execute('DELETE FROM address_rules WHERE id=?', (rule.id,))
            continue
        if rule.manual != other.manual:
            keep_source = rule.manual
        elif rule_conflict == 'keep_source':
            keep_source = True
        else:
            keep_source = False
        if keep_source:
            project.db.execute('DELETE FROM address_rules WHERE id=?', (other.id,))
            project.db.execute(
                'UPDATE address_rules SET speaker=?,target=? WHERE id=?',
                (new_speaker, new_target, rule.id),
            )
        else:
            project.db.execute('DELETE FROM address_rules WHERE id=?', (rule.id,))

    # Invalidate only listener-side unedited translations whose effective state changed.
    if listener_rows:
        after_cache: dict[tuple[str, int, str, int | None], list[AddressRule]] = {}
        for lang in versions_to_check:
            for rule in list_address_rules(project, lang, approved_only=True):
                after_cache.setdefault((lang, rule.speaker_id, rule.target_kind, rule.target_id), []).append(
                    rule
                )
        dirty_audio: set[tuple[int, str]] = set()
        for sid, chap, spk, old_akind, old_aid, s_start, s_end, lang in listener_rows:
            new_akind = old_akind
            new_aid = target if old_aid == source else old_aid
            after_pref = (
                _pref_key(_pick_rule(order, after_cache.get((lang, spk, new_akind, new_aid), ()), chap, s_start, s_end))
                if spk is not None
                else None
            )
            before_pref, _, _ = before_listener[(sid, lang)]
            if before_pref != after_pref:
                project.db.execute(
                    'UPDATE translations SET stale=1 WHERE span=? AND language=? AND edited IS NULL',
                    (sid, lang),
                )
                project.db.execute(
                    'DELETE FROM reading_pauses WHERE chapter=? AND version=? AND unit=?',
                    (chap, lang, sid),
                )
                dirty_audio.add((chap, lang))
        for chap, lang in dirty_audio:
            project._invalidate_audio(chap, lang)
