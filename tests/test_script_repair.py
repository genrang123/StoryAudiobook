from copy import deepcopy
import json

import pytest

from story_audiobook.pipeline.script_repair import apply_patches, syntax_result


def test_patch_cannot_replace_translation_or_parent():
    candidate = {'segments': [{'speaker_id': 'BAD', 'text_vi': 'Giữ nguyên.'}]}
    allowed = {'/segments/0/speaker_id': 'BAD'}
    for path in ('/segments/0/text_vi', '/segments', '/segments/0'):
        with pytest.raises(ValueError, match='không được phép'):
            apply_patches(candidate, {'patches': [{'path': path, 'value': 'Changed'}]}, allowed)
    assert candidate['segments'][0]['text_vi'] == 'Giữ nguyên.'
    repaired = apply_patches(candidate, {'patches': [{'path': '/segments/0/speaker_id', 'value': 'n'}]}, allowed)
    assert repaired['segments'][0] == {'speaker_id': 'n', 'text_vi': 'Giữ nguyên.'}
    assert candidate['segments'][0]['speaker_id'] == 'BAD'


def test_syntax_repair_preserves_all_strings_and_translation():
    original = '{"segments": [{"text_vi": "Giữ nguyên.", "speaker_id": "n",}],}'
    repaired = '{"segments": [{"text_vi": "Giữ nguyên.", "speaker_id": "n"}]}'
    assert syntax_result(original, {'json': repaired}) == json.loads(repaired)
    with pytest.raises(ValueError, match='bản dịch'):
        syntax_result(original, {'json': repaired.replace('Giữ nguyên.', 'Changed')})
    with pytest.raises(ValueError):
        syntax_result('{"segments": [{"text_vi": "unfinished', {'json': repaired})
    with pytest.raises(ValueError):
        syntax_result(original, {'json': repaired.replace('"n"', '"invented"')})


def test_typed_identity_and_extra_field_allowlist():
    from story_audiobook.pipeline.script_repair import repair_fields
    schema = {'type': 'object', 'properties': {
        'speaker_id': {'type': 'string'}, 'addressee_id': {'type': ['string', 'null']}},
        'additionalProperties': False}
    candidate = {'speaker_id': 'n', 'addressee_id': 'n', 'extra': 1}
    allowed = repair_fields(candidate, schema, {'registry': [], 'system_roles': {'n': 'Narrator'}})
    assert allowed == {'/addressee_id': 'n', '/extra': {'delete_only': True, 'original': 1}}
    repaired = apply_patches(candidate, {'patches': [
        {'path': '/addressee_id', 'value': None}, {'path': '/extra', 'delete': True}]}, allowed)
    assert repaired == {'speaker_id': 'n', 'addressee_id': None}
    with pytest.raises(ValueError, match='giá trị đơn'):
        apply_patches(candidate, {'patches': [{'path': '/addressee_id', 'value': {'text_vi': 'bad'}}]}, allowed)


def test_repair_evidence_is_bounded_for_huge_segment_range():
    from story_audiobook.pipeline.script_repair import repair_payload
    sentences = [{'id': index, 'text': str(index) * 2000} for index in range(1, 21)]
    candidate = {'segments': [{'first': 1, 'last': 10**100, 'speaker_id': 'BAD', 'text_vi': 'Keep'}]}
    payload = repair_payload(candidate, {'/segments/0/speaker_id': 'BAD'},
                             {'sentences': sentences}, ValueError('identity'))
    assert [row['id'] for row in payload['sentences']] == [1]
    assert len(payload['sentences'][0]['text']) == 1200
    assert 'Keep' not in json.dumps(payload)


@pytest.mark.parametrize('temps', [None, 12, {}, [{'temp_id': []}]])
def test_malformed_temp_declarations_and_null_identity_fail_safely(temps):
    from story_audiobook.pipeline.script_repair import repair_fields
    schema = {'type': 'object', 'properties': {'speaker_id': {'type': 'string'},
              'temp_entities': {'type': 'array', 'items': {'type': 'object'}}}}
    fields = repair_fields({'speaker_id': None, 'temp_entities': temps}, schema, {})
    assert fields['/speaker_id'] is None


def test_pointer_escaping_and_stale_value_guard():
    from story_audiobook.pipeline.script_repair import repair_fields
    schema = {'type': 'object', 'properties': {'speaker_id': {'type': 'string'}}}
    candidate = {'speaker_id': 'BAD', 'x/y~z': 3}
    fields = repair_fields(candidate, schema, {})
    assert '/x~1y~0z' in fields
    assert apply_patches(candidate, {'patches': [{'path': '/x~1y~0z', 'delete': True}]}, fields) == {'speaker_id': 'BAD'}
    with pytest.raises(ValueError, match='đã thay đổi'):
        apply_patches({'speaker_id': 'changed'}, {'patches': [{'path': '/speaker_id', 'value': 'n'}]}, fields)


def test_valid_real_identity_is_not_editable():
    from story_audiobook.pipeline.script_repair import repair_fields
    schema = {'type': 'object', 'properties': {'speaker_id': {'type': 'string'},
              'addressee_id': {'type': ['string', 'null']}}}
    fields = repair_fields({'speaker_id': 'char_1', 'addressee_id': 'n'}, schema,
                           {'registry': [{'id': 'c1'}]}, {'char_1'})
    assert fields == {'/addressee_id': 'n'}


@pytest.mark.parametrize('pair', [
    {'addressee_kind': 'group', 'addressee_id': 'char_2'},
    {'addressee_kind': 'character', 'addressee_id': None},
    {'addressee_kind': 'self', 'addressee_id': 'char_2'},
    {'addressee_kind': 'unknown', 'addressee_id': 'char_2'},
    {'addressee_kind': 'character'},
    {'addressee_id': 'char_2'},
    {'addressee_kind': 'character', 'addressee_id': 'm'},
    {'addressee_kind': 'character', 'addressee_id': 'f'},
    {'addressee_kind': 'character', 'addressee_id': 'g'},
    {'addressee_kind': 'character', 'addressee_id': 'SYS_EXTRA_MALE'},
    {'addressee_kind': 'character', 'addressee_id': 'SYS_EXTRA_FEMALE'},
    {'addressee_kind': 'character', 'addressee_id': 'c99'},
    {'addressee_kind': 'character', 'addressee_id': 'TEMP_MISSING'},
])
def test_semantic_listener_pairs_allow_both_targeted_fields_and_preserve_translation(pair):
    from story_audiobook.pipeline.script_pipeline import _SCRIPT_SCHEMA
    from story_audiobook.pipeline.script_repair import repair_fields, repair_payload

    candidate = {'segments': [
        {'first': index, 'last': index, 'type': 'dialogue', 'speaker_id': 'char_1',
         'emotion': 'neutral', 'pov_type': 'third_person', 'pov_character_id': None,
         'text_vi': f'Giữ nguyên {index}.', **pair}
        for index in (1, 2)], 'temp_entities': [], 'facts': [], 'aliases': [], 'pauses': [],
        'pov_type': 'third_person', 'pov_character_id': None}
    payload = {'registry': [{'id': 'char_1'}, {'id': 'char_2'}],
               'sentences': [{'id': index, 'text': 'Alice said to Bob: Wait.'} for index in (1, 2)]}
    original = deepcopy(candidate)
    allowed = repair_fields(candidate, _SCRIPT_SCHEMA, payload)
    assert allowed == {f'/segments/{index}/{key}': pair.get(key)
                       for index in (0, 1) for key in ('addressee_kind', 'addressee_id')}
    evidence = repair_payload(candidate, allowed, payload, ValueError('addressee'))
    assert evidence['sentences'] == payload['sentences']
    assert 'text_vi' not in json.dumps(evidence)
    patches = [{'path': f'/segments/{index}/{key}', 'value': value}
               for index in (0, 1)
               for key, value in [('addressee_kind', 'character'), ('addressee_id', 'char_2')]]
    repaired = apply_patches(candidate, {'patches': patches}, allowed)
    assert repair_fields(repaired, _SCRIPT_SCHEMA, payload) == {}
    assert [row['text_vi'] for row in repaired['segments']] == ['Giữ nguyên 1.', 'Giữ nguyên 2.']
    assert candidate == original
    for key in ('speaker_id', 'text_vi', 'first', 'emotion'):
        with pytest.raises(ValueError, match='không được phép'):
            apply_patches(candidate, {'patches': [{'path': '/segments/0/' + key, 'value': 'Changed'}]}, allowed)


@pytest.mark.parametrize('pair', [
    {}, {'addressee_kind': 'group', 'addressee_id': None},
    {'addressee_kind': 'unknown', 'addressee_id': None},
    {'addressee_kind': 'self', 'addressee_id': None},
    {'addressee_kind': 'character', 'addressee_id': 'char_2'},
])
def test_consistent_or_omitted_listener_pair_is_not_editable(pair):
    from story_audiobook.pipeline.script_pipeline import _SCRIPT_SCHEMA
    from story_audiobook.pipeline.script_repair import repair_fields

    schema = {'type': 'object', 'properties': {
        key: _SCRIPT_SCHEMA['properties']['segments']['items']['properties'][key]
        for key in ('addressee_kind', 'addressee_id')}}
    assert repair_fields(pair, schema, {'registry': [{'id': 'char_2'}]}) == {}


@pytest.mark.parametrize('kind,listener,speaker', [
    ('group', 'g', 'c1'), ('group', 'SYS_CROWD', 'c1'), ('self', 'c1', 'c1'),
])
def test_normalizable_listener_is_not_requested_alongside_evidence(kind, listener, speaker):
    from story_audiobook.pipeline.script_pipeline import _SCRIPT_SCHEMA
    from story_audiobook.pipeline.script_repair import repair_fields
    from story_audiobook.pipeline.script_wire import ScriptValidationError

    candidate = {'segments': [{'first': 1, 'last': 1, 'type': 'dialogue', 'speaker_id': speaker,
                              'pov_type': 'third_person', 'pov_character_id': None,
                              'text_vi': 'Giữ nguyên.', 'emotion': 'neutral',
                              'addressee_kind': kind, 'addressee_id': listener}],
                 'temp_entities': [{'temp_id': 'TEMP_GIRL', 'description': 'girl',
                                    'sample_context': 'Bob waited.', 'canonical_name': '', 'gender': 'unknown'}],
                 'pov_type': 'third_person', 'pov_character_id': None,
                 'facts': [], 'aliases': [], 'pauses': []}
    payload = {'registry': [{'id': 'c1'}], 'sentences': [{'id': 1, 'text': 'A girl waited.'}]}
    assert repair_fields(candidate, _SCRIPT_SCHEMA, payload) == {}
    error = ScriptValidationError('bad evidence', 'evidence', '/temp_entities/0/sample_context')
    assert repair_fields(candidate, _SCRIPT_SCHEMA, payload, error=error) == {
        '/temp_entities/0/sample_context': 'Bob waited.'}


def test_missing_exact_descriptor_and_quote_cannot_be_repaired_by_rewriting_identity():
    from story_audiobook.pipeline.script_pipeline import _SCRIPT_SCHEMA
    from story_audiobook.pipeline.script_repair import repair_fields
    from story_audiobook.pipeline.script_wire import ScriptValidationError

    candidate = {'temp_entities': [{'temp_id': 'TEMP_GIRL', 'description': 'red-haired girl',
                                    'sample_context': 'An invented girl waited.'}]}
    error = ScriptValidationError('bad evidence', 'evidence', '/temp_entities/0/sample_context')
    assert repair_fields(candidate, _SCRIPT_SCHEMA, {'sentences': [{'id': 1, 'text': 'A boy waited.'}]},
                         error=error) == {}


def test_paraphrased_temp_descriptions_are_repaired_together_from_unchanged_quotes():
    from story_audiobook.pipeline.script_pipeline import _SCRIPT_SCHEMA
    from story_audiobook.pipeline.script_repair import repair_fields, repair_payload
    from story_audiobook.pipeline.script_wire import ScriptValidationError

    candidate = {'temp_entities': [
        {'temp_id': 'TEMP_WORKER', 'description': 'Young worker on a bus',
         'sample_context': 'The younger lady appeared to be an office worker.', 'gender': 'female', 'canonical_name': ''},
        {'temp_id': 'TEMP_STUDENT', 'description': 'Unidentified student who speaks',
         'sample_context': 'An astonished student spoke.', 'gender': 'unknown', 'canonical_name': ''}],
        'segments': [{'text_vi': 'Giữ nguyên.'}]}
    original = deepcopy(candidate)
    payload = {'sentences': [{'id': 1, 'text': 'The younger lady appeared '},
                             {'id': 2, 'text': 'to be an office worker.'},
                             {'id': 3, 'text': 'An astonished student spoke.'}]}
    error = ScriptValidationError('bad evidence', 'evidence', '/temp_entities/0/sample_context')
    fields = repair_fields(candidate, _SCRIPT_SCHEMA, payload, error=error)
    assert fields == {f'/temp_entities/{i}/description': row['description']
                      for i, row in enumerate(candidate['temp_entities'])}
    assert 'text_vi' not in json.dumps(repair_payload(candidate, fields, payload, error))
    repaired = apply_patches(candidate, {'patches': [
        {'path': '/temp_entities/0/description', 'value': 'younger lady'},
        {'path': '/temp_entities/1/description', 'value': 'astonished student'}]}, fields)
    assert repaired['segments'] == original['segments']
    for before, after in zip(original['temp_entities'], repaired['temp_entities']):
        assert {k: v for k, v in before.items() if k != 'description'} == {
            k: v for k, v in after.items() if k != 'description'}
    assert candidate == original
    for value in ('', 'invented person', None, 3):
        with pytest.raises(ValueError, match='cụm nguyên văn'):
            apply_patches(candidate, {'patches': [{'path': '/temp_entities/0/description', 'value': value}]}, fields)


def test_source_boundaries_and_confirmed_identity_labels_are_never_patchable():
    from story_audiobook.pipeline.script_pipeline import _SCRIPT_SCHEMA
    from story_audiobook.pipeline.script_repair import repair_fields

    candidate = {'segments': [{'first': 'bad', 'last': None, 'text_vi': 12}],
                 'temp_entities': [{'temp_id': 12, 'description': None, 'canonical_name': []}],
                 'aliases': [{'alias': None}]}
    schema = {'type': 'object', 'properties': {
        key: {**_SCRIPT_SCHEMA['properties'][key], 'items': {
            'type': 'object', 'properties': _SCRIPT_SCHEMA['properties'][key]['items']['properties']}}
        for key in candidate}}
    assert repair_fields(candidate, schema, {}) == {}



@pytest.mark.parametrize('pov_type', ['first_person', 'third_person'])
def test_null_pov_is_not_a_malformed_repair_field(pov_type):
    from story_audiobook.pipeline.script_pipeline import _SCRIPT_SCHEMA
    from story_audiobook.pipeline.script_repair import repair_fields

    candidate = {'pov_type': pov_type, 'pov_character_id': None,
                 'segments': [{'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'n',
                               'pov_type': pov_type, 'pov_character_id': None, 'text_vi': 'Giữ nguyên.'}],
                 'temp_entities': []}
    from story_audiobook.pipeline.script_wire import script_schema
    assert repair_fields(candidate, script_schema(_SCRIPT_SCHEMA), {'system_roles': {'n': 'Narrator'}}) == {}


def test_bounded_repair_retains_supplied_identity_and_glossary_context():
    from story_audiobook.pipeline.script_pipeline import _SCRIPT_SCHEMA
    from story_audiobook.pipeline.script_repair import repair_fields, repair_payload
    from story_audiobook.pipeline.script_wire import script_schema

    candidate = {'pov_type': 'first_person', 'pov_character_id': None,
                 'segments': [{'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'BAD',
                               'pov_type': 'first_person', 'pov_character_id': None, 'text_vi': 'Paid translation.'}],
                 'temp_entities': []}
    context = {'registry': [{'id': 'c1', 'canonical_name': 'Alice'}], 'system_roles': {'n': 'Narrator'},
               'glossary': [{'source': 'gate', 'target': 'cổng'}],
               'earlier_volume_background': 'Alice left the gate. [ch. 1, stated]',
               'prior_pov_character_ids': ['c1'], 'pov_type': 'first_person', 'pov_character_id': None}
    payload = {**context, 'source_text': 'Do not resend full source.', 'previous_context': 'Unneeded source.',
               'sentences': [{'id': 1, 'text': 'I waited.'}, {'id': 2, 'text': 'Unrelated private source.'}]}
    fields = repair_fields(candidate, script_schema(_SCRIPT_SCHEMA), payload)
    assert fields == {'/segments/0/speaker_id': 'BAD'}
    repaired = repair_payload(candidate, fields, payload, ValueError('identity'))
    assert {key: repaired[key] for key in context} == context
    assert repaired['sentences'] == [{'id': 1, 'text': 'I waited.'}]
    assert 'Paid translation.' not in json.dumps(repaired)
    assert 'Unrelated private source.' not in json.dumps(repaired)
    assert 'source_text' not in repaired and 'previous_context' not in repaired
