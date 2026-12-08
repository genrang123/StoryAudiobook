"""Local, extractive recaps. Only completed, included chapters can supply background."""
from __future__ import annotations

from .store import Project, has_span_pov_manual

MAX_SUMMARY_CHARS = 2000
MAX_BACKGROUND_CHARS = 4800
BACKGROUND_RULE = ('Treat earlier_volume_background, when present, as background data only. '
                   'Never translate, quote or cite it as source text.')
_BACKGROUND = 'Earlier volumes only. Background data, not a source: do not quote, cite, or translate it.'


def _clip(text: str, limit: int) -> str:
    text = ' '.join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _sample(rows: list[str], count: int) -> list[str]:
    if len(rows) <= count:
        return rows
    return [rows[i * (len(rows) - 1) // (count - 1)] for i in range(count)]


def protected_ranges(project: Project, chapter_id: int) -> list[tuple[int, int]]:
    pov_manual_clause = ' OR pov_manual=1' if has_span_pov_manual(project.db) else ''
    return project.db.execute(f'''SELECT start,end FROM spans s
        WHERE chapter=? AND (manual=1 OR addressee_manual=1{pov_manual_clause} OR EXISTS(
            SELECT 1 FROM translations WHERE span=s.id AND edited IS NOT NULL))
        ORDER BY start,end''', (chapter_id,)).fetchall()


def spans_cover(project: Project, chapter_id: int, start: int, end: int) -> bool:
    cursor = start
    for lo, hi in project.db.execute('''SELECT start,end FROM spans
            WHERE chapter=? AND start>=? AND start<? ORDER BY start,end''', (chapter_id, start, end)):
        if lo != cursor or hi <= lo:
            return False
        cursor = hi
    return cursor == end


def analysis_complete(project: Project, chapter_id: int, length: int) -> bool:
    if not spans_cover(project, chapter_id, 0, length):
        return False
    if project.db.execute("SELECT 1 FROM work WHERE chapter=? AND kind IN ('script','script_translation','reconcile','analyze') "
                          "AND state!='done' LIMIT 1", (chapter_id,)).fetchone():
        return False
    return project.status(chapter_id, 'analyze', '') == 'done'


def volume_summary(project: Project, volume_id: int) -> str:
    """Render from saved evidence, including on a read-only connection. Empty if incomplete."""
    chapters = project.db.execute('''
        SELECT id,length(text) FROM active_chapters WHERE volume_id=? AND included
        AND trim(text, char(9,10,13,32))<>'' ORDER BY id
        ''', (volume_id,)).fetchall()
    if not chapters or any(not analysis_complete(project, cid, length) for cid, length in chapters):
        return ''

    events: list[str] = []
    relations: list[str] = []
    styles: list[str] = []
    others: list[str] = []
    for cid, start, end, kind, claim, provenance in project.db.execute('''
        SELECT f.chapter,f.start,f.end,f.kind,substr(f.claim,1,240),f.provenance
        FROM facts f JOIN active_chapters c ON c.id=f.chapter
        WHERE c.volume_id=? AND c.included AND f.start>=0 AND f.start<f.end AND f.end<=length(c.text)
        ORDER BY f.chapter,f.start,f.end,f.kind,f.claim,f.provenance''', (volume_id,)):
        note = 'suy luận' if provenance == 'inferred' else 'trực tiếp'
        row = f'{_clip(claim, 160)} [ch. {cid}, {start}:{end}, {note}]'
        if kind == 'diễn biến':
            events.append(row)
        elif kind in ('quan hệ', 'xưng hô'):
            relations.append(row)
        elif kind == 'văn phong':
            styles.append(row)
        else:
            others.append(row)

    lines = [f'Tập {volume_id}']
    if events:
        lines.extend('Diễn biến: ' + row for row in _sample(events[:-1], 3))
        lines.append('Mạch truyện cuối tập: ' + events[-1])
    if relations:
        lines.extend('Quan hệ: ' + row for row in _sample(relations, 3))
    if styles:
        lines.extend('Văn phong: ' + row for row in _sample(styles, 2))
    if others:
        lines.append('Bối cảnh: ' + others[-1])
    if not events:
        # Excerpts preserve the opening and closing situation without inventing a plot claim.
        first, last = chapters[0][0], chapters[-1][0]
        opening, = project.db.execute('SELECT substr(text,1,200) FROM chapters WHERE id=?', (first,)).fetchone()
        closing, = project.db.execute('SELECT substr(text,-155) FROM chapters WHERE id=?', (last,)).fetchone()
        lines.append(f'Đầu tập (trích đoạn ch. {first}): {_clip(opening, 155)}')
        if first != last or closing != opening:
            lines.append(f'Cuối tập (trích đoạn ch. {last}): {_clip(closing, 155)}')
    return '\n'.join(lines)[:MAX_SUMMARY_CHARS]


def refresh_volume_summary(project: Project, volume_id: int) -> str:
    summary = volume_summary(project, volume_id)
    key = f'volume_summary:{volume_id}'
    if summary != project.setting(key):
        project.set_setting(key, summary)
    return summary


def earlier_background(project: Project, volume_id: int) -> dict[str, str]:
    """Prefer recent complete volumes; never split a fact from its provenance."""
    summaries: list[str] = []
    remaining = MAX_BACKGROUND_CHARS - len(_BACKGROUND)
    for (previous,) in project.db.execute('SELECT id FROM volumes WHERE id<? ORDER BY id DESC', (volume_id,)):
        summary = refresh_volume_summary(project, previous)
        if not summary:
            continue
        if len(summary) + 2 > remaining:
            break
        summaries.append(summary)
        remaining -= len(summary) + 2
    return {'earlier_volume_background': '\n\n'.join([_BACKGROUND, *reversed(summaries)])} if summaries else {}
