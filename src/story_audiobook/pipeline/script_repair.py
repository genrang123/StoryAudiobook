"""Checked metadata patches and syntax-only recovery of paid output."""
from __future__ import annotations

from copy import deepcopy
import json
import re
from typing import Any

from ..chat.chat_client import ChatSchemaError, _schema_mismatch
from ..json_types import is_dict, is_list
from .script_wire import ScriptValidationError, normalized_listener_id

PATCH_SCHEMA: dict[str, Any] = {'type': 'object', 'properties': {'patches': {'type': 'array', 'items': {
    'type': 'object', 'properties': {'path': {'type': 'string'}, 'value': {},
                                  'delete': {'type': 'boolean'}},
    'required': ['path'], 'additionalProperties': False}}},
    'required': ['patches'], 'additionalProperties': False}
SYNTAX_SCHEMA: dict[str, Any] = {'type': 'object', 'properties': {'json': {'type': 'string'}},
                 'required': ['json'], 'additionalProperties': False}
_IDS = {'speaker_id', 'pov_character_id', 'canonical_id', 'addressee_id'}
_TEXT = re.compile(r'"text_vi"\s*:\s*("(?:[^"\\]|\\.)*")', re.DOTALL)


def repair_fields(candidate: Any, schema: dict[str, Any], payload: dict[str, Any],
                  real_ids: set[str] | None = None, error: Exception | None = None) -> dict[str, Any]:
    """Expose malformed metadata leaves, or only the failed source-evidence fields."""
    fields: dict[str, Any] = {}
    if getattr(error, 'code', None) == 'evidence':
        path = getattr(error, 'path', '') or ''
        match = re.fullmatch(r'/(temp_entities|facts|aliases|pauses)/(\d+)/(\w+)', path)
        if not match:
            return fields
        collection, index, field = match.groups()
        row = candidate[collection][int(index)]
        permitted = {'temp_entities': {'sample_context'}, 'facts': {'sentence', 'quote'},
                     'aliases': {'sentence', 'quote'}, 'pauses': {'sentence', 'after_quote'}}
        if field not in permitted[collection]:
            return fields
        # Confirmed aliases stay fixed; TEMP wording may be grounded in its existing exact quote.
        label = row.get('description') if collection == 'temp_entities' else row.get('alias') if collection == 'aliases' else None
        if label is not None and (not isinstance(label, str) or not label.strip() or not any(
                label in sentence['text'] for sentence in payload.get('sentences', []))):
            if collection != 'temp_entities':
                return fields
            source = ''.join(sentence['text'] for sentence in payload.get('sentences', []))
            for temp_index, temp in enumerate(candidate[collection]):
                sample = temp.get('sample_context')
                description = temp.get('description')
                if (isinstance(sample, str) and sample.strip() and isinstance(description, str)
                        and description.strip() and description not in sample
                        and sample in source):
                    fields[f'/temp_entities/{temp_index}/description'] = description
            return fields
        return {f'/{collection}/{index}/{key}': row[key] for key in permitted[collection]}
    characters: set[str] = {row['id'] for row in payload.get('registry', [])}
    characters.update(real_ids or ())
    systems: set[str] = set(payload.get('system_roles', {})) | {'SYS_NARRATOR', 'SYS_CROWD', 'SYS_EXTRA_MALE', 'SYS_EXTRA_FEMALE'}
    temps: set[str] = set()
    for value in (candidate, payload):
        rows = value.get('temp_entities') if is_dict(value) else None
        if is_list(rows):
            temps.update(row['temp_id'] for row in rows if is_dict(row)
                         and isinstance(row.get('temp_id'), str))

    def walk(value: object, node: dict[str, Any], path: str) -> None:
        if is_dict(value) and node.get('type') == 'object':
            props: dict[str, Any] = node.get('properties', {})
            pair = {'addressee_kind', 'addressee_id'}
            listener = value.get('addressee_id')
            if pair <= props.keys() and pair & value.keys():
                kind = value.get('addressee_kind')
                if kind != 'self' or isinstance(value.get('speaker_id'), str) and value['speaker_id'] in characters | temps:
                    listener = normalized_listener_id(kind, listener, value.get('speaker_id'))
                if (not pair <= value.keys() or
                        (kind == 'character') != (isinstance(listener, str) and bool(listener.strip())) or
                        kind != 'character' and listener is not None or
                        isinstance(listener, str) and listener not in characters | temps):
                    for key in pair:
                        fields[path + '/' + key] = value.get(key)
            for key in node.get('required', []):
                if (key not in value and key not in {'text_vi', 'first', 'last', 'temp_id', 'description', 'canonical_name', 'alias'}
                        and props[key].get('type') not in ('object', 'array')):
                    fields[path + '/' + key.replace('~', '~0').replace('/', '~1')] = None
            for key, item in value.items():
                if key in {'text_vi', 'first', 'last', 'temp_id', 'description', 'canonical_name', 'alias'}:
                    continue
                child = path + '/' + key.replace('~', '~0').replace('/', '~1')
                if key not in props:
                    if not isinstance(item, (dict, list)):
                        fields[child] = {'delete_only': True, 'original': item}
                elif key in _IDS:
                    valid: set[str] = characters | (systems if key == 'speaker_id' else set())
                    if key == 'speaker_id' and value.get('type') == 'dialogue':
                        valid -= {'n', 'SYS_NARRATOR'}
                    if key != 'canonical_id':
                        valid |= temps
                    checked = listener if key == 'addressee_id' and pair <= props.keys() else item
                    if _schema_mismatch(checked, props[key]) or checked is not None and (not isinstance(checked, str) or checked not in valid):
                        fields[child] = item
                else:
                    walk(item, props[key], child)
        elif is_list(value) and node.get('type') == 'array':
            for index, item in enumerate(value):
                walk(item, node['items'], path + '/' + str(index))
        elif _schema_mismatch(value, node) and node.get('type') not in ('object', 'array'):
            fields[path] = value

    walk(candidate, schema, '')
    return fields


def apply_patches(candidate: Any, response: Any, allowed: dict[str, Any]) -> Any:
    if issue := _schema_mismatch(response, PATCH_SCHEMA):
        raise ChatSchemaError(issue)
    result = deepcopy(candidate)
    seen: set[str] = set()
    for index, patch in enumerate(response['patches']):
        path: str = patch['path']
        if path not in allowed or path in seen:
            reason = 'bị lặp' if path in seen else 'không được phép'
            raise ScriptValidationError(f'Đường dẫn sửa {reason}: {path!r}.', 'repair_path', f'/patches/{index}/path')
        seen.add(path)
        delete_only = is_dict(allowed[path]) and allowed[path].get('delete_only') is True
        if delete_only:
            if patch.get('delete') is not True or 'value' in patch:
                raise ScriptValidationError('Trường thừa ngoài schema chỉ được xóa.', 'repair_path', f'/patches/{index}/path')
        elif patch.get('delete') or 'value' not in patch or isinstance(patch['value'], (dict, list)):
            raise ScriptValidationError('Chỉ được thay giá trị đơn của trường đã cho phép.', 'repair_path', f'/patches/{index}/path')
        parts = [part.replace('~1', '/').replace('~0', '~') for part in path.split('/')[1:]]
        parent: Any = result
        try:
            for part in parts[:-1]:
                parent = parent[int(part)] if is_list(parent) else parent[part]
            key = parts[-1]
            existing = parent[int(key)] if is_list(parent) else parent.get(key)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ScriptValidationError('Đường dẫn sửa không còn khớp kết quả đã lưu.', 'repair_path', f'/patches/{index}/path') from exc
        if existing != (allowed[path]['original'] if delete_only else allowed[path]):
            raise ScriptValidationError('Giá trị cần sửa đã thay đổi so với kết quả đã lưu.', 'repair_path', f'/patches/{index}/path')
        if len(parts) == 3 and parts[0] == 'temp_entities' and parts[2] == 'description':
            assert is_dict(parent)
            description = patch.get('value')
            if not isinstance(description, str) or not description.strip() or description not in parent['sample_context']:
                raise ScriptValidationError('Mô tả TEMP phải là cụm nguyên văn trong bằng chứng đã giữ.',
                                            'repair_path', f'/patches/{index}/path')
        if (len(parts) == 3 and parts[0] == 'segments' and parts[2] == 'speaker_id'
                and is_dict(parent) and parent.get('type') == 'dialogue'
                and existing in {'n', 'SYS_NARRATOR'}):
            replacement = patch.get('value')
            if replacement in {'n', 'SYS_NARRATOR'}:
                raise ScriptValidationError(
                    'Lời thoại không được gán vai người kể hệ thống (SYS_NARRATOR).',
                    'identity',
                    path,
                )
            if (parent.get('addressee_kind') == 'character'
                    and isinstance(parent.get('addressee_id'), str)
                    and replacement == parent['addressee_id']):
                raise ScriptValidationError(
                    'Không tự gán người nói trùng với người được gọi (addressee) khi sửa lời thoại vai kể.',
                    'identity',
                    path,
                )
        target: Any = parent
        if delete_only:
            del target[key]
            continue
        if is_list(parent):
            parent[int(key)] = patch['value']
        else:
            target[key] = patch['value']
    return result

def syntax_result(content: str, response: Any) -> Any:
    if issue := _schema_mismatch(response, SYNTAX_SCHEMA):
        raise ChatSchemaError(issue)
    repaired = response['json']
    original = [json.loads(match) for match in _TEXT.findall(content)]
    decoded = json.loads(repaired)
    translations: list[object] = []

    def walk(value: object) -> None:
        if is_dict(value):
            for key, item in value.items():
                if key == 'text_vi':
                    translations.append(item)
                else:
                    walk(item)
        elif is_list(value):
            for item in value:
                walk(item)

    walk(decoded)
    if original != translations or content.count('"text_vi"') != len(original):
        raise ValueError('Sửa cú pháp đã thay đổi hoặc tự tạo bản dịch. Cần kết quả đầy đủ với giới hạn đầu ra lớn hơn.')
    # Every original JSON string must survive. Syntax repair cannot regenerate metadata either.
    strings = re.findall(r'"(?:[^"\\]|\\.)*"', content, re.DOTALL)
    repaired_strings = re.findall(r'"(?:[^"\\]|\\.)*"', repaired, re.DOTALL)
    if strings != repaired_strings:
        raise ValueError('Sửa cú pháp đã thay chuỗi hoặc điền nội dung bị cắt.')
    scalar = r'"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null'
    if re.findall(scalar, content) != re.findall(scalar, repaired):
        raise ValueError('Sửa cú pháp đã thay giá trị hoặc điền nội dung bị cắt.')
    return decoded


def repair_payload(candidate: Any, fields: dict[str, Any], payload: dict[str, Any], error: Exception) -> dict[str, Any]:
    sentence_ids: set[Any] = set()
    affected: list[dict[str, Any]] = []
    dialogue_narrator = False
    for path, original in fields.items():
        parts = path.split('/')
        if len(parts) > 2 and parts[1] == 'segments':
            row = candidate['segments'][int(parts[2])]
            affected.append({key: value[:1200] if isinstance(value, str) else value
                             for key, value in row.items()
                             if key != 'text_vi' and not isinstance(value, (dict, list))})
            first, last = row.get('first'), row.get('last')
            if isinstance(first, int) and isinstance(last, int):
                if (parts[-1] == 'speaker_id' and row.get('type') == 'dialogue'
                        and original in {'n', 'SYS_NARRATOR'}):
                    dialogue_narrator = True
                    wanted = {first, last, first - 1, last + 1}
                    if 0 <= last - first <= 4:
                        wanted.update(range(first, last + 1))
                    sentence_ids.update(sentence['id'] for sentence in payload.get('sentences', [])
                                        if sentence['id'] in wanted)
                else:
                    sentence_ids.update(sentence['id'] for sentence in payload.get('sentences', [])
                                        if sentence['id'] in (first, last))
        elif len(parts) > 2 and is_list(candidate.get(parts[1])):
            row = candidate[parts[1]][int(parts[2])]
            if is_dict(row):
                sentence_ids.add(row.get('sentence'))
                affected.append({key: value[:1200] if isinstance(value, str) else value
                                 for key, value in row.items()
                                 if key != 'text_vi' and not isinstance(value, (dict, list))})
                for quote in (row.get('sample_context'), row.get('quote'), row.get('after_quote'),
                              row.get('description'), row.get('alias')):
                    if isinstance(quote, str) and quote.strip():
                        sentence_ids.update(sentence['id'] for sentence in payload.get('sentences', [])
                                            if quote in sentence['text'])
    extra: dict[str, Any] = {}
    if dialogue_narrator:
        extra['speaker_rules'] = (
            'For type="dialogue", speaker_id MUST NOT be n or SYS_NARRATOR. '
            'Check the sentence and adjacent context to distinguish speaker from addressee: '
            'if addressee_id is the POV character (for example an announcement or someone calling the narrator), '
            'that POV character is the addressee, NOT the speaker. '
            'Assign the POV character ID only when the narrator themselves speaks that dialogue line. '
            'Otherwise use the actual speaker registry ID, a declared TEMP ID, g (crowd), or m/f only when gender '
            'is supported by the source; never guess gender or invent an identity.'
        )
    limit = 6 if dialogue_narrator else 4
    return {'error': str(error), 'allowed_fields': fields, 'affected_metadata': affected,
            'listener_rules': 'For character use only a supplied registry or declared TEMP ID. '
                              'System roles, including extra male/female, are not individual character IDs. '
                              'For an unidentified extra listener use unknown/null unless source evidence '
                              'identifies an existing character or TEMP. For group or self use null. '
                              'Repair both addressee_kind and addressee_id when needed; never guess a person.',
            **extra,
            'sentences': [{'id': row['id'], 'text': row['text'][:1200]}
                          for row in payload.get('sentences', []) if row['id'] in sentence_ids][:limit],
            'registry': payload.get('registry', []), 'system_roles': payload.get('system_roles', {}),
            'temp_entities': payload.get('temp_entities', []),
            **{key: payload[key] for key in ('glossary', 'earlier_volume_background', 'prior_pov_character_ids',
                                             'pov_type', 'pov_character_id') if key in payload}}
