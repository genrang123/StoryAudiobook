"""Request-local identity codes and omitted defaults; receipts keep expanded real IDs."""
from __future__ import annotations

from copy import deepcopy
import re
from typing import Any

from .chat_client import ChatSchemaError, _schema_mismatch

_SYSTEM_CODES = {'n': 'SYS_NARRATOR', 'g': 'SYS_CROWD',
                 'm': 'SYS_EXTRA_MALE', 'f': 'SYS_EXTRA_FEMALE'}
_ID_FIELDS = {'speaker_id', 'pov_character_id', 'canonical_id', 'addressee_id'}
_TEMP = re.compile(r'TEMP_[A-Za-z0-9_]+\Z')
_REGISTRY_FIELDS = ('id', 'canonical_name', 'aliases', 'gender', 'traits')


class ScriptValidationError(ValueError):
    def __init__(self, message: str, code: str, path: str | None = None) -> None:
        super().__init__(f'{path}: {message}' if path else message)
        self.code = code
        self.path = path


def normalized_listener_id(kind: Any, listener: Any, speaker: Any) -> Any:
    if kind == 'group' and listener in ('g', 'SYS_CROWD'):
        return None
    if kind == 'self' and isinstance(listener, str) and listener == speaker:
        return None
    return listener


def script_schema(full: dict, *, fixed_pov: bool = False) -> dict:
    schema = deepcopy(full)
    schema['required'] = [key for key in schema['required'] if key not in {'facts', 'aliases', 'pauses'}]
    segment = schema['properties']['segments']['items']
    segment['required'] = [key for key in segment['required']
                           if key not in {'emotion', 'addressee_kind', 'addressee_id'}]
    if fixed_pov:
        for node in (schema, segment):
            node['required'] = [key for key in node['required'] if key not in {'pov_type', 'pov_character_id'}]
    return schema


class ScriptWire:
    def __init__(self, roster: list[dict]) -> None:
        self.roster: dict[str, dict] = {}
        for row in roster:
            identity = row.get('id')
            if (not isinstance(identity, str) or not identity.startswith('char_') or len(identity) <= 5
                    or identity in self.roster):
                raise ScriptValidationError('Bảng mã ID nhân vật không hợp lệ hoặc trùng ID.', 'identity_map')
            self.roster[identity] = {key: row[key] for key in _REGISTRY_FIELDS}
        self.codes = {**_SYSTEM_CODES, **{f'c{index}': identity
                      for index, identity in enumerate(sorted(self.roster), 1)}}
        self.reverse = {identity: code for code, identity in self.codes.items()}
        self.allowed = set(self.roster)

    def _id(self, value: Any, *, character: bool = False, temp: bool = True) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ScriptValidationError('Tham chiếu ID phải là chuỗi hoặc null đúng loại.', 'identity')
        identity = self.codes.get(value, value)
        if identity in self.allowed or temp and _TEMP.fullmatch(identity):
            return identity
        if not character and identity in _SYSTEM_CODES.values():
            return identity
        raise ScriptValidationError('Mã hoặc ID không có trong request, hoặc tham chiếu sai loại.', 'identity')

    def payload(self, payload: dict) -> dict:
        referenced: set[str] = set()

        def encode_id(value):
            if value is not None and (not isinstance(value, str) or value not in self.reverse and not _TEMP.fullmatch(value)):
                raise ScriptValidationError('Ngữ cảnh phải chứa ID thật, không phải mã cục bộ.', 'identity')
            identity = self._id(value)
            if identity is None:
                return None
            if identity in self.roster:
                referenced.add(identity)
            return self.reverse.get(identity, identity)

        def encode(value):
            if isinstance(value, list):
                return [encode(item) for item in value]
            if not isinstance(value, dict):
                return value
            result: dict[str, Any] = {}
            for key, item in value.items():
                if key == 'registry':
                    result[key] = [{**encode(row), 'id': encode_id(row['id'])} for row in item]
                elif key == 'system_roles':
                    result[key] = {encode_id(identity): label for identity, label in item.items()}
                elif key == 'prior_pov_character_ids':
                    result[key] = [encode_id(identity) for identity in item]
                elif key in _ID_FIELDS:
                    result[key] = encode_id(item)
                else:
                    result[key] = encode(item) if key in {
                        'address_preferences', 'manual_context', 'facts', 'segments', 'temp_entities'} else item
            return result

        result = encode(payload)
        present = {row['id'] for row in result['registry']}
        for identity in sorted(referenced):
            code = self.reverse[identity]
            if code not in present:
                result['registry'].append({**self.roster[identity], 'id': code})
        result['registry'].sort(key=lambda row: row['id'])
        self.allowed = referenced
        return result

    def _pov(self, row: dict) -> None:
        if 'pov_character_id' in row:
            row['pov_character_id'] = self._id(row['pov_character_id'], character=True)

    def script(self, raw: Any, full_schema: dict, chapter_pov: dict | None = None,
               *, metadata: bool = False) -> dict:
        if metadata:
            full_schema = deepcopy(full_schema)
            segment = full_schema['properties']['segments']['items']
            segment['properties'].pop('text_vi', None)
            segment['required'] = [key for key in segment['required'] if key != 'text_vi']
        if not isinstance(raw, dict):
            raise ChatSchemaError('at $: expected object')
        if issue := _schema_mismatch(raw, script_schema(full_schema, fixed_pov=chapter_pov is not None)):
            raise ChatSchemaError(issue)
        result = deepcopy(raw)
        rows = result.get('segments')
        nodes = [result, *(row for row in rows if isinstance(row, dict))] if isinstance(rows, list) else [result]
        for node in nodes:
            self._pov(node)
            if chapter_pov is not None:
                present = {key for key in ('pov_type', 'pov_character_id') if key in node}
                if present and (len(present) != 2 or any(node[key] != chapter_pov[key] for key in present)):
                    raise ScriptValidationError('POV trả về thiếu cặp hoặc mâu thuẫn POV đã xác nhận.', 'pov')
                node.update(chapter_pov)
        for key in ('facts', 'aliases', 'pauses'):
            result.setdefault(key, [])
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                row.setdefault('emotion', 'neutral')
                pair = {key for key in ('addressee_kind', 'addressee_id') if key in row}
                if len(pair) == 1:
                    raise ScriptValidationError('Người nghe phải có đủ cặp loại và ID.', 'addressee')
                if not pair:
                    row.update(addressee_kind='unknown', addressee_id=None)
                if 'speaker_id' in row:
                    row['speaker_id'] = self._id(row['speaker_id'])
                if 'addressee_id' in row:
                    listener = row['addressee_id']
                    if row.get('addressee_kind') == 'self':
                        listener = self._id(listener, character=True)
                    listener = normalized_listener_id(row.get('addressee_kind'), listener, row.get('speaker_id'))
                    row['addressee_id'] = self._id(listener, character=True)
                if (chapter_pov is not None and row.get('type') in {'narration', 'inner_thought'}
                        and row.get('speaker_id') is not None):
                    row['speaker_id'] = chapter_pov['pov_character_id'] or 'SYS_NARRATOR'
                elif (row.get('pov_type') == 'first_person' and row.get('pov_character_id') is None
                      and row.get('type') in {'narration', 'inner_thought'}):
                    row['speaker_id'] = 'SYS_NARRATOR'
        aliases = result.get('aliases')
        if isinstance(aliases, list):
            for alias in aliases:
                if isinstance(alias, dict) and 'canonical_id' in alias:
                    alias['canonical_id'] = self._id(alias['canonical_id'], character=True, temp=False)
        if issue := _schema_mismatch(result, full_schema):
            raise ChatSchemaError(issue)
        return result

    def reconciliation(self, raw: Any, schema: dict) -> dict:
        if issue := _schema_mismatch(raw, schema):
            raise ChatSchemaError(issue)
        result = deepcopy(raw)
        for row in result['mappings']:
            row['speaker_id'] = self._id(row['speaker_id'], character=row['action'] == 'merge', temp=False)
            if row['action'] == 'fallback' and row['speaker_id'] not in {
                    'SYS_EXTRA_MALE', 'SYS_EXTRA_FEMALE', 'SYS_CROWD'}:
                raise ScriptValidationError('Vai dự phòng phải là mã vai phụ hoặc đám đông.', 'identity')
        return result
