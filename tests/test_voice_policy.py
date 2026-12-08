from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from story_audiobook.chat.chat_client import ChatConfig, MAX_SCHEMA_ATTEMPTS
from story_audiobook.speech.local_tts import Voice
from story_audiobook.projects.store import Project
from story_audiobook.pipeline.voice_policy import save_voice_policy, voice_policy
from story_audiobook.pipeline.voice_selection import propose_voices, voice_work_state


_CATALOG = [Voice('a', 'A', 'vi'), Voice('b', 'B', 'vi'), Voice('c', 'C', 'vi')]
_ROLES = {'narrator': 'Narrator', 'unknown': 'Unknown', 'crowd': 'Crowd'}
_IDENTITY = 'omnivoice:saved-library'


class _Endpoint:
    def __init__(self, assignments: dict[str, str]) -> None:
        self.config = ChatConfig('http://127.0.0.1:8765/v1', 'fixture')
        self.assignments = assignments
        self.calls = 0
        self.payload: dict = {}

    def complete(self, _instruction, payload, _schema, *, kind):
        assert kind == 'voice'
        self.calls += 1
        self.payload = payload
        return {'assignments': [{'role': role, 'voice': voice} for role, voice in self.assignments.items()]}


def test_policy_persists_selection_and_isolates_engines_and_languages(tmp_path: Path) -> None:
    with Project(tmp_path / 'project', create=True) as project:
        assert voice_policy(project, 'omnivoice', 'VI') == (None, False)
        save_voice_policy(project, 'omnivoice', ' VI ', ['b', 'a'], True)
        save_voice_policy(project, 'vieneu', 'vi', [], False)
        save_voice_policy(project, 'omnivoice', 'en-US', ['c'], False)
        assert json.loads(project.setting('voice_whitelist:omnivoice:vi')) == ['b', 'a']
        assert project.setting('voice_share:omnivoice:vi') == '1'
        assert project.voice_assignments('vi', 'omnivoice') == {}
    with Project(tmp_path / 'project') as project:
        assert voice_policy(project, 'omnivoice', 'vi') == ({'a', 'b'}, True)
        assert voice_policy(project, 'vieneu', 'vi') == (set(), False)
        assert voice_policy(project, 'omnivoice', 'en-US') == ({'c'}, False)
        assert voice_policy(project, 'vieneu', 'en-US') == (None, False)


@pytest.mark.parametrize('ids', [['a', 'a'], [''], ['   '], ['a', 7], ['a', []]])
def test_invalid_selection_does_not_overwrite_policy(tmp_path: Path, ids) -> None:
    with Project(tmp_path / 'project', create=True) as project:
        save_voice_policy(project, 'omnivoice', 'vi', ['a'], False)
        with pytest.raises(ValueError):
            save_voice_policy(project, 'omnivoice', 'vi', ids, True)
        assert voice_policy(project, 'omnivoice', 'vi') == ({'a'}, False)


@pytest.mark.parametrize('saved', ['null', '{}', '["a", "a"]', '[""]', 'broken'])
def test_corrupt_saved_whitelist_never_expands_to_full_catalog(tmp_path: Path, saved: str) -> None:
    with Project(tmp_path / 'project', create=True) as project:
        project.set_setting('voice_whitelist:omnivoice:vi', saved)
        with pytest.raises(ValueError):
            propose_voices(project, 'vi', _IDENTITY, _CATALOG, _ROLES)
        assert project.voice_assignments('vi', 'omnivoice') == {}


@pytest.mark.parametrize('share', [False, True])
def test_enough_voices_always_assign_distinct_selected_ids(tmp_path: Path, share: bool) -> None:
    with Project(tmp_path / 'project', create=True) as project:
        save_voice_policy(project, 'omnivoice', 'vi', ['a', 'c'], share)
        propose_voices(project, 'vi', _IDENTITY, _CATALOG, {'narrator': 'N', 'unknown': 'U'})
        assert project.voice_assignments('vi', 'omnivoice') == {
            'narrator': (_IDENTITY, 'a', False), 'unknown': (_IDENTITY, 'c', False),
        }


@pytest.mark.parametrize('selected', [[], ['a'], ['a', 'b']])
def test_shortage_without_sharing_fails_before_request_or_mutation(tmp_path: Path, selected: list[str]) -> None:
    with Project(tmp_path / 'project', create=True) as project:
        save_voice_policy(project, 'omnivoice', 'vi', selected, False)
        endpoint = _Endpoint(dict.fromkeys(_ROLES, 'a'))
        project.allow_endpoint(endpoint.config.base_url)
        before = list(project.db.execute('SELECT name,value FROM settings ORDER BY name'))
        with pytest.raises(ValueError):
            propose_voices(project, 'vi', _IDENTITY, _CATALOG, _ROLES, chat=endpoint)
        assert endpoint.calls == 0
        assert project.voice_assignments('vi', 'omnivoice') == {}
        assert list(project.db.execute('SELECT name,value FROM settings ORDER BY name')) == before


def test_empty_selection_cannot_fallback_even_with_sharing(tmp_path: Path) -> None:
    with Project(tmp_path / 'project', create=True) as project:
        save_voice_policy(project, 'omnivoice', 'vi', [], True)
        with pytest.raises(ValueError):
            propose_voices(project, 'vi', _IDENTITY, _CATALOG, _ROLES)
        assert project.voice_assignments('vi', 'omnivoice') == {}


def test_opted_in_shortage_balances_reuse_and_preserves_current_assignments(tmp_path: Path) -> None:
    with Project(tmp_path / 'project', create=True) as project:
        project.set_voice('vi', 'narrator', _IDENTITY, 'a', True)
        project.set_voice('vi', 'unknown', _IDENTITY, 'a', False)
        save_voice_policy(project, 'omnivoice', 'vi', ['a', 'b'], True)
        roles = {**_ROLES, 'extra_male': 'Male', 'extra_female': 'Female'}
        propose_voices(project, 'vi', _IDENTITY, _CATALOG, roles)
        saved = project.voice_assignments('vi', 'omnivoice')
        assert saved['narrator'] == (_IDENTITY, 'a', True)
        assert saved['unknown'] == (_IDENTITY, 'a', False)
        assert {role: saved[role][1] for role in ('crowd', 'extra_male', 'extra_female')} == {
            'crowd': 'b', 'extra_male': 'b', 'extra_female': 'a',
        }
        assert Counter(value[1] for value in saved.values()) == {'a': 3, 'b': 2}


@pytest.mark.parametrize('locked', [False, True])
def test_current_excluded_voice_is_preserved_and_other_scope_ids_are_reserved(tmp_path: Path, locked: bool) -> None:
    with Project(tmp_path / 'project', create=True) as project:
        project.set_voice('vi', 'narrator', _IDENTITY, 'a', locked)
        project.set_voice('vi', 'crowd', _IDENTITY, 'b', False)
        save_voice_policy(project, 'omnivoice', 'vi', ['b', 'c'], False)
        endpoint = _Endpoint({'unknown': 'c'})
        project.allow_endpoint(endpoint.config.base_url)
        propose_voices(project, 'vi', _IDENTITY, _CATALOG, {'narrator': 'N', 'unknown': 'U'}, chat=endpoint)
        assert project.voice_assignments('vi', 'omnivoice') == {
            'narrator': (_IDENTITY, 'a', locked), 'crowd': (_IDENTITY, 'b', False),
            'unknown': (_IDENTITY, 'c', False),
        }
        assert endpoint.payload['voices'] == {'c': {'label': 'C', 'language': 'vi', 'description': ''}}
        assert endpoint.payload['already_used'] == ['a', 'b']
        assert endpoint.payload['allow_sharing'] is False


@pytest.mark.parametrize('goal', [False, True])
@pytest.mark.parametrize('invalid', ['excluded', 'duplicate', 'reserved'])
def test_ai_rejects_unselected_and_duplicate_ids_without_changing_bindings(
    tmp_path: Path, goal: bool, invalid: str,
) -> None:
    with Project(tmp_path / 'project', create=True) as project:
        project.set_setting('goal_mode', '1' if goal else '0')
        project.set_voice('vi', 'crowd', _IDENTITY, 'b', True)
        catalog = [*_CATALOG, Voice('d', 'D', 'vi')]
        save_voice_policy(project, 'omnivoice', 'vi', ['a', 'b', 'c'], True)
        assignments = {'narrator': 'a', 'unknown': {'excluded': 'd', 'duplicate': 'a', 'reserved': 'b'}[invalid]}
        endpoint = _Endpoint(assignments)
        project.allow_endpoint(endpoint.config.base_url)
        with pytest.raises(ValueError):
            propose_voices(project, 'vi', _IDENTITY, catalog, {'narrator': 'N', 'unknown': 'U'}, chat=endpoint)
        assert endpoint.calls == (MAX_SCHEMA_ATTEMPTS if goal else 1)
        assert endpoint.payload['allow_sharing'] is False
        assert project.voice_assignments('vi', 'omnivoice') == {'crowd': (_IDENTITY, 'b', True)}
        assert voice_work_state(project, 'vi') == 'failed'


def test_ai_can_reuse_selected_voice_only_during_opted_in_shortage(tmp_path: Path) -> None:
    with Project(tmp_path / 'project', create=True) as project:
        save_voice_policy(project, 'omnivoice', 'vi', ['a'], True)
        endpoint = _Endpoint(dict.fromkeys(_ROLES, 'a'))
        project.allow_endpoint(endpoint.config.base_url)
        propose_voices(project, 'vi', _IDENTITY, _CATALOG, _ROLES, chat=endpoint)
        assert endpoint.payload['allow_sharing'] is True
        assert project.voice_assignments('vi', 'omnivoice') == {
            role: (_IDENTITY, 'a', False) for role in _ROLES
        }


def test_emotion_variant_cannot_be_selected_as_an_independent_voice(tmp_path: Path) -> None:
    catalog = [*_CATALOG, Voice('a-happy', 'A happy', 'vi', base_voice_id='a', emotion='happy')]
    with Project(tmp_path / 'project', create=True) as project:
        save_voice_policy(project, 'omnivoice', 'vi', ['a-happy'], True)
        with pytest.raises(ValueError):
            propose_voices(project, 'vi', _IDENTITY, catalog, {'narrator': 'N'})
        save_voice_policy(project, 'omnivoice', 'vi', ['a', 'a-happy'], False)
        with pytest.raises(ValueError):
            propose_voices(project, 'vi', _IDENTITY, catalog, {'narrator': 'N', 'unknown': 'U'})
        assert project.voice_assignments('vi', 'omnivoice') == {}


def test_policy_save_rolls_back_both_settings_if_storage_fails(tmp_path: Path) -> None:
    import sqlite3

    with Project(tmp_path / 'project', create=True) as project:
        save_voice_policy(project, 'omnivoice', 'vi', ['a'], False)
        with project.db:
            project.db.execute('''CREATE TRIGGER reject_voice_share BEFORE UPDATE ON settings
                WHEN NEW.name='voice_share:omnivoice:vi'
                BEGIN SELECT RAISE(ABORT, 'storage failure'); END''')
        with pytest.raises(sqlite3.IntegrityError, match='storage failure'):
            save_voice_policy(project, 'omnivoice', 'vi', ['b'], True)
        assert voice_policy(project, 'omnivoice', 'vi') == ({'a'}, False)


def test_empty_whitelist_does_not_remove_already_assigned_voices(tmp_path: Path) -> None:
    with Project(tmp_path / 'project', create=True) as project:
        project.set_voice('vi', 'narrator', _IDENTITY, 'a', False)
        save_voice_policy(project, 'omnivoice', 'vi', [], False)
        propose_voices(project, 'vi', _IDENTITY, _CATALOG, {'narrator': 'N'})
        assert project.voice_assignments('vi', 'omnivoice') == {'narrator': (_IDENTITY, 'a', False)}


def test_ai_sharing_payload_includes_usage_counts_and_narrator_separation_guidance(tmp_path: Path) -> None:
    captured: list[tuple[str, dict]] = []

    class _CapturingEndpoint(_Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            captured.append((instruction, payload))
            return super().complete(instruction, payload, schema, kind=kind)

    with Project(tmp_path / 'project', create=True) as project:
        project.set_voice('vi', 'narrator', _IDENTITY, 'a', True)
        save_voice_policy(project, 'omnivoice', 'vi', ['a', 'b'], True)
        roles = {'narrator': 'N', 'unknown': 'U', 'crowd': 'C', 'extra_male': 'M'}
        endpoint = _CapturingEndpoint({'unknown': 'b', 'crowd': 'b', 'extra_male': 'b'})
        project.allow_endpoint(endpoint.config.base_url)
        propose_voices(project, 'vi', _IDENTITY, _CATALOG, roles, chat=endpoint)
        assert len(captured) == 1
        instruction, payload = captured[0]
        assert payload['allow_sharing'] is True
        assert payload['usage_counts'] == {'a': 1, 'b': 0}
        assert 'keep the narrator distinct' in instruction
        assert 'usage_counts' in instruction
