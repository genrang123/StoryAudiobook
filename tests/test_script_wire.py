from copy import deepcopy
import json

import pytest

from story_audiobook.chat.chat_client import ChatSchemaError, _schema_mismatch
from story_audiobook.pipeline.script_pipeline import _SCRIPT_SCHEMA, _RECONCILE_SCHEMA
from story_audiobook.pipeline.script_wire import ScriptValidationError, ScriptWire, script_schema


ALICE = 'char_' + '1' * 32
BOB = 'char_' + '2' * 32
POV = {'pov_type': 'first_person', 'pov_character_id': ALICE}


def script_fixture(repetitions=1, *, fixed_pov=True):
    roster = [
        {'id': BOB, 'canonical_name': 'Bob', 'aliases': [], 'gender': 'male', 'traits': 'Quiet'},
        {'id': ALICE, 'canonical_name': 'Alice', 'aliases': ['Red'], 'gender': 'female', 'traits': 'Calm'},
    ]
    specifications = [
        ('narration', ALICE, 'Tôi chờ bên cửa.', 'neutral', 'unknown', None),
        ('dialogue', ALICE, 'Bob, cậu có nghe thấy không?', 'anxious', 'character', BOB),
        ('inner_thought', ALICE, 'Mình phải đi. c1 và TEMP_BOY chỉ là chữ.', 'neutral', 'self', None),
        ('dialogue', BOB, 'Mọi người, hãy đợi!', 'urgent', 'group', None),
        ('dialogue', 'TEMP_BOY', 'Alice, tôi là cậu bé tóc đỏ.', 'neutral', 'character', ALICE),
        ('dialogue', 'SYS_CROWD', 'Chúng tôi hiểu rồi!', 'neutral', 'unknown', None),
    ]
    full_rows, wire_rows = [], []
    codes = {ALICE: 'c1', BOB: 'c2', 'SYS_CROWD': 'g'}
    for index, spec in enumerate(specifications * repetitions, 1):
        kind, speaker, translation, emotion, listener_kind, listener = spec
        pov = POV if fixed_pov or index % 3 else {
            'pov_type': 'third_person', 'pov_character_id': None}
        full = {'first': index, 'last': index, 'type': kind, 'speaker_id': speaker,
                'text_vi': translation, 'emotion': emotion, **pov,
                'addressee_kind': listener_kind, 'addressee_id': listener}
        compact = {'first': index, 'last': index, 'type': kind,
                   'speaker_id': codes.get(speaker, speaker), 'text_vi': translation}
        if emotion != 'neutral':
            compact['emotion'] = emotion
        if listener_kind != 'unknown':
            compact.update(addressee_kind=listener_kind, addressee_id=codes.get(listener, listener))
        if not fixed_pov:
            compact.update(pov_type=pov['pov_type'], pov_character_id=codes.get(pov['pov_character_id']))
        full_rows.append(full)
        wire_rows.append(compact)
    temp = {'temp_id': 'TEMP_BOY', 'description': 'red-haired boy',
            'sample_context': 'The red-haired boy was Bob.', 'gender': 'male', 'canonical_name': 'Bob'}
    fact = {'sentence': 1, 'quote': 'Alice waited.', 'kind': 'diễn biến',
            'claim': 'Alice waited. ' + ALICE, 'provenance': 'stated'}
    alias = {'sentence': 1, 'quote': 'Red was Alice.', 'alias': 'Red', 'canonical_id': ALICE}
    pause = {'sentence': 1, 'after_quote': 'Alice waited.', 'level': 'longer'}
    full = {**POV, 'segments': full_rows, 'temp_entities': [temp],
            'facts': [fact], 'aliases': [alias], 'pauses': [pause]}
    compact = {'segments': wire_rows, 'temp_entities': [deepcopy(temp)],
               'facts': [deepcopy(fact)], 'aliases': [{**alias, 'canonical_id': 'c1'}],
               'pauses': [deepcopy(pause)]}
    if not fixed_pov:
        compact.update(pov_type='first_person', pov_character_id='c1')
    return roster, full, compact


@pytest.mark.parametrize('fixed', [False, True])
def test_compact_script_expands_to_full_identities_and_unmodified_translation(fixed):
    roster, full, compact = script_fixture(fixed_pov=fixed)
    original = deepcopy(compact)
    expanded = ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV if fixed else None)
    assert expanded == full
    assert compact == original
    assert [row['text_vi'] for row in expanded['segments']] == [row['text_vi'] for row in compact['segments']]


@pytest.mark.parametrize('fixed', [False, True])
@pytest.mark.parametrize('reduced_schema', [False, True])
def test_metadata_validation_expands_ids_and_defaults_without_translation(fixed, reduced_schema):
    roster, full, compact = script_fixture(fixed_pov=fixed)
    for result in (full, compact):
        for row in result['segments']:
            del row['text_vi']
    schema = deepcopy(_SCRIPT_SCHEMA)
    if reduced_schema:
        segment = schema['properties']['segments']['items']
        del segment['properties']['text_vi']
        segment['required'].remove('text_vi')
    original_schema = deepcopy(schema)
    original = deepcopy(compact)
    assert ScriptWire(roster).script(compact, schema, POV if fixed else None, metadata=True) == full
    assert compact == original
    assert schema == original_schema


def test_metadata_validation_rejects_translation_instead_of_silently_discarding_it():
    roster, _, compact = script_fixture()
    with pytest.raises(ChatSchemaError):
        ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV, metadata=True)


def test_missing_defaults_are_added_without_mutating_explicit_values():
    roster, full, compact = script_fixture()
    for key in ('facts', 'aliases', 'pauses'):
        del compact[key]
        full[key] = []
    expanded = ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)
    assert expanded == full
    assert expanded['segments'][1]['emotion'] == 'anxious'
    assert expanded['segments'][1]['addressee_id'] == BOB


@pytest.mark.parametrize('listener', ['c1', ALICE])
def test_self_listener_matching_speaker_is_normalized_without_changing_translation(listener):
    roster, full, compact = script_fixture()
    compact['segments'][2]['addressee_id'] = listener
    original = deepcopy(compact)
    expanded = ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)
    assert expanded == full
    assert compact == original


def test_self_listener_naming_another_character_is_not_silently_removed():
    roster, _, compact = script_fixture()
    compact['segments'][2]['addressee_id'] = 'c2'
    expanded = ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)
    assert expanded['segments'][2]['addressee_id'] == BOB


@pytest.mark.parametrize('field,value', [
    ('emotion', None), ('emotion', 0), ('first', True), ('last', '1'), ('text_vi', None),
    ('speaker_id', None), ('pov_type', None), ('addressee_kind', None),
    ('addressee_kind', 'unknown'), ('addressee_id', None),
])
def test_explicit_bad_types_and_half_listener_pairs_are_not_defaulted(field, value):
    roster, _, compact = script_fixture()
    compact['segments'][0][field] = value
    with pytest.raises((ScriptValidationError, ChatSchemaError)):
        ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)


@pytest.mark.parametrize('field', ['first', 'last', 'type', 'speaker_id', 'text_vi'])
def test_required_content_is_never_invented(field):
    roster, _, compact = script_fixture()
    del compact['segments'][0][field]
    with pytest.raises(ChatSchemaError):
        ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)


@pytest.mark.parametrize('key', ['facts', 'aliases', 'pauses', 'temp_entities'])
def test_explicit_null_collections_are_not_replaced_with_empty_lists(key):
    roster, _, compact = script_fixture()
    compact[key] = None
    with pytest.raises(ChatSchemaError):
        ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)


@pytest.mark.parametrize('field,identity', [
    ('speaker_id', 'c99'), ('speaker_id', 'char_missing'), ('speaker_id', 'Alice'),
    ('speaker_id', 'SYS_MISSING'), ('pov_character_id', 'n'), ('addressee_id', 'g'),
])
def test_unknown_codes_and_wrong_identity_types_are_rejected(field, identity):
    roster, _, compact = script_fixture(fixed_pov=False)
    row = compact['segments'][0]
    row[field] = identity
    if field == 'addressee_id':
        row['addressee_kind'] = 'character'
    with pytest.raises(ScriptValidationError, match='ID'):
        ScriptWire(roster).script(compact, _SCRIPT_SCHEMA)


def test_alias_must_target_a_confirmed_character_not_system_or_temp():
    roster, _, compact = script_fixture()
    for identity in ('n', 'TEMP_BOY'):
        compact['aliases'][0]['canonical_id'] = identity
        with pytest.raises(ScriptValidationError):
            ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)


@pytest.mark.parametrize('identity', [ALICE, 'c1', 'TEMP_BOY', 'SYS_NARRATOR'])
def test_duplicate_or_non_character_registry_entries_cannot_define_a_code(identity):
    roster, _, _ = script_fixture()
    roster.append({**roster[1], 'id': identity})
    with pytest.raises(ScriptValidationError) as failure:
        ScriptWire(roster)
    assert failure.value.code == 'identity_map'


def test_request_codes_cover_pov_listeners_manual_and_structured_context_only():
    roster, _, _ = script_fixture()
    payload = {'registry': [roster[1]], 'system_roles': {'SYS_NARRATOR': 'Narrator'}, **POV,
               'prior_pov_character_ids': [ALICE, BOB],
               'address_preferences': [{'speaker_id': ALICE, 'addressee_id': BOB}],
               'manual_context': [{'speaker_id': BOB, 'addressee_id': ALICE, 'text_vi': ALICE}],
               'sentences': [{'id': 1, 'text': ALICE}], 'previous_context': BOB,
               'facts': [{'claim': ALICE, 'quote': BOB, 'speaker_id': ALICE}],
               'temp_entities': [{'temp_id': 'TEMP_BOY', 'description': 'c1 ' + ALICE}],
               'glossary': {'speaker_id': ALICE, 'pov_character_id': BOB}}
    original = deepcopy(payload)
    wire = ScriptWire(roster).payload(payload)
    assert payload == original
    assert wire == ScriptWire(list(reversed(roster))).payload(payload)
    assert wire['pov_character_id'] == 'c1'
    assert wire['prior_pov_character_ids'] == ['c1', 'c2']
    assert wire['system_roles'] == {'n': 'Narrator'}
    assert {row['id'] for row in wire['registry']} == {'c1', 'c2'}
    assert wire['address_preferences'] == [{'speaker_id': 'c1', 'addressee_id': 'c2'}]
    assert wire['manual_context'] == [{'speaker_id': 'c2', 'addressee_id': 'c1', 'text_vi': ALICE}]
    assert wire['sentences'] == payload['sentences'] and wire['previous_context'] == BOB
    assert wire['facts'] == [{'claim': ALICE, 'quote': BOB, 'speaker_id': 'c1'}]
    assert wire['temp_entities'] == payload['temp_entities']
    assert wire['glossary'] == payload['glossary']


def test_full_legacy_ids_are_decoded_without_reinterpreting_them_as_local_codes():
    roster, full, _ = script_fixture()
    assert ScriptWire(roster).script(full, _SCRIPT_SCHEMA, POV) == full


@pytest.mark.parametrize('location', ['top', 'segment'])
@pytest.mark.parametrize('explicit', [
    {'pov_type': 'third_person', 'pov_character_id': None},
    {'pov_type': 'first_person', 'pov_character_id': 'c2'},
    {'pov_type': 'first_person'}, {'pov_character_id': 'c1'},
])
def test_confirmed_pov_rejects_conflicting_or_partial_legacy_metadata(location, explicit):
    roster, _, compact = script_fixture()
    target = compact if location == 'top' else compact['segments'][0]
    target.update(explicit)
    with pytest.raises(ScriptValidationError) as failure:
        ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)
    assert failure.value.code == 'pov'


def test_matching_explicit_pov_is_compatible_and_thought_narrator_binding_is_code_owned():
    roster, full, compact = script_fixture()
    compact.update(pov_type='first_person', pov_character_id='c1')
    compact['segments'][0].update(speaker_id='n', pov_type='first_person', pov_character_id=ALICE)
    compact['segments'][2]['speaker_id'] = 'n'
    assert ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV) == full


def test_variable_pov_remains_required_and_allows_character_changes():
    roster, _, compact = script_fixture(fixed_pov=False)
    compact['segments'][2].update(pov_type='first_person', pov_character_id='c2')
    result = ScriptWire(roster).script(compact, _SCRIPT_SCHEMA)
    assert result['segments'][2]['pov_character_id'] == BOB
    del compact['segments'][2]['pov_type']
    with pytest.raises(ChatSchemaError):
        ScriptWire(roster).script(compact, _SCRIPT_SCHEMA)


def test_wire_schema_accepts_absent_defaults_but_rejects_content_omission_and_extras():
    _, _, compact = script_fixture()
    schema = script_schema(_SCRIPT_SCHEMA, fixed_pov=True)
    assert _schema_mismatch(compact, schema) is None
    compact['segments'][0]['voice_id'] = 'invented'
    assert _schema_mismatch(compact, schema) is not None
    assert _schema_mismatch({'segments': [], 'temp_entities': []}, script_schema(_SCRIPT_SCHEMA)) is not None


def test_reconcile_decodes_only_mapping_target_not_temp_evidence_or_alias_text():
    roster, _, _ = script_fixture()
    raw = {'mappings': [{'temp_id': 'TEMP_BOY', 'action': 'merge', 'speaker_id': 'c2',
                        'canonical_name': None, 'gender': 'male', 'aliases': ['c1'],
                        'evidence': [{'quote': ALICE + ' c2 TEMP_BOY'}]}]}
    expected = deepcopy(raw)
    expected['mappings'][0]['speaker_id'] = BOB
    assert ScriptWire(roster).reconciliation(raw, _RECONCILE_SCHEMA) == expected
    raw['mappings'][0]['speaker_id'] = 'c99'
    with pytest.raises(ScriptValidationError):
        ScriptWire(roster).reconciliation(raw, _RECONCILE_SCHEMA)


def test_102_segment_size_comparison_keeps_exact_translation_and_complete_internal_rows():
    roster, full, compact = script_fixture(17)
    assert len(full['segments']) == 102
    assert ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV) == full
    sizes = [len(json.dumps(value, ensure_ascii=False, separators=(',', ':'))) for value in (full, compact)]
    assert sizes[1] < sizes[0]


@pytest.mark.parametrize('kind,listener', [('unknown', 'c1'), ('character', None), ('self', 'c2'), ('group', 'c1')])
def test_inconsistent_listener_pair_reaches_semantic_validator_without_defaulting(kind, listener):
    roster, _, compact = script_fixture()
    compact['segments'][0].update(addressee_kind=kind, addressee_id=listener)
    result = ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)
    assert result['segments'][0]['addressee_kind'] == kind
    assert result['segments'][0]['addressee_id'] == {None: None, 'c1': ALICE, 'c2': BOB}[listener]


@pytest.mark.parametrize('speaker', ['c1', 'n', 'TEMP_BOY'])
def test_fallback_reconciliation_rejects_non_extra_targets(speaker):
    roster, _, _ = script_fixture()
    raw = {'mappings': [{'temp_id': 'TEMP_BOY', 'action': 'fallback', 'speaker_id': speaker,
                        'canonical_name': None, 'gender': 'unknown', 'aliases': [], 'evidence': []}]}
    with pytest.raises(ScriptValidationError):
        ScriptWire(roster).reconciliation(raw, _RECONCILE_SCHEMA)


def test_internal_context_does_not_reinterpret_local_codes_as_real_ids():
    roster, _, _ = script_fixture()
    with pytest.raises(ScriptValidationError):
        ScriptWire(roster).payload({'registry': roster, 'speaker_id': 'c1'})


def test_response_cannot_reference_a_character_absent_from_the_sent_registry():
    roster, _, _ = script_fixture()
    codec = ScriptWire(roster)
    codec.payload({'registry': [roster[1]]})
    for speaker in ('c2', BOB):
        with pytest.raises(ScriptValidationError):
            codec.script({'pov_type': 'third_person', 'pov_character_id': None,
                'segments': [{'first': 1, 'last': 1, 'type': 'dialogue',
                              'speaker_id': speaker, 'pov_type': 'third_person',
                              'pov_character_id': None, 'text_vi': 'Không được đoán ID.'}],
                'temp_entities': []}, _SCRIPT_SCHEMA)


def test_fixed_third_person_restores_external_narrator_and_omitted_defaults():
    roster, _, _ = script_fixture()
    raw = {'segments': [{'first': 1, 'last': 1, 'type': 'narration',
                         'speaker_id': 'c1', 'text_vi': 'Bầu trời sáng dần.'}], 'temp_entities': []}
    assert ScriptWire(roster).script(raw, _SCRIPT_SCHEMA, {
        'pov_type': 'third_person', 'pov_character_id': None}) == {
            'pov_type': 'third_person', 'pov_character_id': None,
            'segments': [{'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'SYS_NARRATOR',
                          'text_vi': 'Bầu trời sáng dần.', 'emotion': 'neutral',
                          'pov_type': 'third_person', 'pov_character_id': None,
                          'addressee_kind': 'unknown', 'addressee_id': None}],
            'temp_entities': [], 'facts': [], 'aliases': [], 'pauses': []}


def test_temp_speaker_pov_and_listener_are_preserved_for_evidence_validation():
    roster, _, compact = script_fixture(fixed_pov=False)
    compact.update(pov_character_id='TEMP_BOY')
    compact['segments'][0].update(speaker_id='TEMP_BOY', pov_character_id='TEMP_BOY',
                                  addressee_kind='character', addressee_id='TEMP_BOY')
    expanded = ScriptWire(roster).script(compact, _SCRIPT_SCHEMA)
    assert expanded['pov_character_id'] == 'TEMP_BOY'
    assert expanded['segments'][0]['speaker_id'] == 'TEMP_BOY'
    assert expanded['segments'][0]['pov_character_id'] == 'TEMP_BOY'
    assert expanded['segments'][0]['addressee_id'] == 'TEMP_BOY'


@pytest.mark.parametrize('listener', ['g', 'SYS_CROWD'])
def test_crowd_group_listener_is_null_without_creating_person(listener):
    roster, _, compact = script_fixture()
    compact['segments'][0].update(addressee_kind='group', addressee_id=listener)
    expanded = ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)
    assert expanded['segments'][0]['addressee_kind'] == 'group'
    assert expanded['segments'][0]['addressee_id'] is None


@pytest.mark.parametrize('listener', ['missing', 'SYS_MISSING', 'g'])
def test_self_listener_does_not_clear_unknown_or_wrong_identity(listener):
    roster, _, compact = script_fixture()
    compact['segments'][0].update(speaker_id=listener, addressee_kind='self', addressee_id=listener)
    with pytest.raises(ScriptValidationError):
        ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)


def test_other_listener_kind_is_not_an_accepted_enum():
    roster, _, compact = script_fixture()
    compact['segments'][0].update(addressee_kind='other', addressee_id=None)
    with pytest.raises(ChatSchemaError) as failure:
        ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, POV)
    assert 'addressee_kind' in failure.value.schema_detail



@pytest.mark.parametrize('fixed', [False, True])
@pytest.mark.parametrize('metadata', [False, True])
def test_unresolved_first_person_restores_neutral_roles_without_changing_dialogue(fixed, metadata):
    roster, _, compact = script_fixture(fixed_pov=fixed)
    pov = {'pov_type': 'first_person', 'pov_character_id': None}
    if not fixed:
        compact.update(pov)
        for row in compact['segments']:
            row.update(pov)
    if metadata:
        for row in compact['segments']:
            del row['text_vi']
    result = ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, pov if fixed else None, metadata=metadata)
    assert (result['pov_type'], result['pov_character_id']) == ('first_person', None)
    assert [(row['pov_type'], row['pov_character_id']) for row in result['segments']] == [('first_person', None)] * 6
    assert [row['speaker_id'] for row in result['segments']] == [
        'SYS_NARRATOR', ALICE, 'SYS_NARRATOR', BOB, 'TEMP_BOY', 'SYS_CROWD']
    assert result['segments'][1]['addressee_id'] == BOB
    if not metadata:
        assert [row['text_vi'] for row in result['segments']] == [row['text_vi'] for row in compact['segments']]


@pytest.mark.parametrize('identity', ['c99', 'char_missing', 'm', 'TEMP_MISSING'])
def test_unresolved_authoritative_pov_never_hides_invalid_explicit_identity(identity):
    roster, _, compact = script_fixture()
    compact.update(pov_type='first_person', pov_character_id=identity)
    with pytest.raises(ScriptValidationError):
        ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, {'pov_type': 'first_person', 'pov_character_id': None})


def test_prescanned_third_person_preserves_inner_thought_speaker():
    roster, _, compact = script_fixture(fixed_pov=True)
    pov = {'pov_type': 'third_person', 'pov_character_id': None}
    result = ScriptWire(roster).script(compact, _SCRIPT_SCHEMA, pov)
    assert result['segments'][0]['type'] == 'narration'
    assert result['segments'][0]['speaker_id'] == 'SYS_NARRATOR'
    assert result['segments'][2]['type'] == 'inner_thought'
    assert result['segments'][2]['speaker_id'] == ALICE
