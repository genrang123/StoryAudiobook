"""Project-local catalog selection and voice-sharing consent."""
from __future__ import annotations

import json
from typing import Protocol

from ..json_types import is_list
from ..projects.store import Project, language_code


class _SettingsReader(Protocol):
    def setting(self, name: str, default: str = '') -> str: ...


def _validate_ids(ids: object) -> list[str]:
    if (not is_list(ids)
            or any(not isinstance(voice, str) or not voice.strip() for voice in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError('Danh sách giọng phải chứa các ID không rỗng và không trùng lặp.')
    return ids


def voice_policy(project: _SettingsReader, engine: str, language: str) -> tuple[set[str] | None, bool]:
    """Return the selected IDs, or all catalog voices, and explicit sharing consent."""
    scope = f'{engine}:{language_code(language)}'
    saved = project.setting(f'voice_whitelist:{scope}')
    if not saved:
        selected = None
    else:
        try:
            selected = set(_validate_ids(json.loads(saved)))
        except (ValueError, TypeError) as exc:
            raise ValueError('Danh sách giọng đã lưu không hợp lệ. Hãy chọn lại giọng.') from exc
    return selected, project.setting(f'voice_share:{scope}') == '1'


def save_voice_policy(project: Project, engine: str, language: str, ids: list[str], share: bool) -> None:
    """Atomically save catalog selection without changing assignments or audio."""
    selected = _validate_ids(ids)
    scope = f'{engine}:{language_code(language)}'
    with project.script_transaction():
        project.db.executemany(
            'INSERT INTO settings(name,value) VALUES (?,?) '
            'ON CONFLICT(name) DO UPDATE SET value=excluded.value',
            [(f'voice_whitelist:{scope}', json.dumps(selected, ensure_ascii=False)),
             (f'voice_share:{scope}', '1' if share else '0')],
        )
