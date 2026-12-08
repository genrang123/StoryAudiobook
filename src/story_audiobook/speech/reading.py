from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

_BREAK = re.compile(r'(?:[.!?…。！？]+[”’»」』）)\]\"\']*|[^\s])(?=\s*\n[ \t\r]*\n)|'
                    r'(?:[。！？]+|[.!?…]+(?=[”’»」』）)\]\"\']*(?:\s|$)))[”’»」』）)\]\"\']*')
_PARAGRAPH = re.compile(r'\n[ \t\r]*\n')
_ATTRIBUTION = re.compile(
    r'^(?:[^.!?…。！？\n]+?\b(?:said|asked|replied|whispered|nói|hỏi|đáp|thì thầm)\b|'
    r'[^。！？\n]+?[说問问答道])[.!?…。！？,，:]?(?:\s|$)', re.IGNORECASE)
_ADJUST = {'shorter': -180, 'longer': 250}


def reading_breaks(text: str) -> set[int]:
    """Character offsets after sentence punctuation or at paragraph ends."""
    return {match.end() for match in _BREAK.finditer(text)}


def has_paragraph_break(separator: str) -> bool:
    return _PARAGRAPH.search(separator) is not None


def pause_overrides(rows: list[dict[str, Any]], text: str, boundaries: Iterable[int]) -> dict[int, str]:
    offsets = sorted(set(boundaries))
    result: dict[int, str] = {}
    ambiguous: set[int] = set()
    for row in rows:
        quote, level = row['after_quote'], row['level']
        if not quote or len(quote) > 80 or level not in _ADJUST:
            continue
        matches = [end for end in offsets if text.endswith(quote, 0, end)]
        if len(matches) == 1:
            end = matches[0]
            if end in result and result[end] != level:
                ambiguous.add(end)
            result[end] = level
    return {end: level for end, level in result.items() if end not in ambiguous}


def pause_target(before: str, after: str, paragraph: bool, role: str, next_role: str,
                 level: str | None, *, sentence: bool) -> int:
    if paragraph:
        base = 750
    elif role != next_role:
        # shortcut: recognize common speech tags; use turn timing for other forms.
        attribution = role != 'narrator' and next_role == 'narrator' and (
            before.rstrip().endswith((',', '，', ',”', '，”', ',"', ',»', '，」'))
            or _ATTRIBUTION.match(after.lstrip()) is not None)
        base = 260 if attribution else 540
    elif sentence or level is not None:
        base = 490
    else:
        return 0
    return max(180, base + _ADJUST.get(level or '', 0))
