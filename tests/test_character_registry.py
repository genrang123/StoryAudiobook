import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.legacy_runs import discover_legacy, import_legacy
from story_audiobook.projects.registry import (
    SYSTEM_ROLES,
    SYSTEM_TO_ROLE,
    add_alias,
    internal_id,
    is_group,
    public_id,
    register_character,
    registry,
    resolve_id,
    voice_role,
)
from story_audiobook.projects.store import AnalysisSpan, Project, _SCHEMA


def test_registry_identity_survives_names_volumes_reopen_and_is_novel_scoped(tmp_path):
    root = tmp_path / 'one'
    with Project(root, create=True) as project:
        novel = project.setting('novel_id')
        with project.db:
            alice = register_character(project, 'Alice', aliases=['Red'], gender='female', traits='Calm')
            assert register_character(project, 'RED') == alice
            add_alias(project, alice, 'the girl with the red ribbon')
            raw = project.db.execute("INSERT INTO characters(name) VALUES ('Bob')").lastrowid
        bob = public_id(project, raw)
        assert bob and bob.startswith('char_')
        assert resolve_id(project, 'The Girl With The Red Ribbon') == alice
        assert resolve_id(project, 'alice') == alice
        character = internal_id(project, alice)
        assert voice_role(project, alice) == f'character:{character}'
        project.set_voice('vi', f'character:{character}', 'vieneu:local', 'preset', True)
        project.set_voice('vi', f'character:{character}', 'omnivoice:local', 'designed', False)
        project.set_voice('en', f'character:{character}', 'vieneu:local', 'english', False)
        project.edit_chapters([DraftChapter('One', 'Hello.')])
        source = tmp_path / 'next.txt'
        source.write_text('Next volume', encoding='utf-8')
        project.append_volume(source, [DraftChapter('Two', 'Next.')])
        with project.db:
            project.db.execute('UPDATE characters SET name=? WHERE id=?', ('Alice Smith', character))
        with pytest.raises(ValueError, match='ID'):
            project.set_setting('novel_id', 'changed')
        project.set_setting('novel_id', novel)

    with Project(root) as project:
        assert project.setting('novel_id') == novel
        assert resolve_id(project, 'Alice Smith') == alice
        assert resolve_id(project, 'Red') == alice
        assert public_id(project, raw) == bob
        item = registry(project, engine='vieneu')[0]
        assert (item['id'], item['gender'], item['traits'], item['novel_id'], item['voice_id']) == (
            alice, 'female', 'Calm', novel, 'preset')
        assert registry(project, engine='omnivoice')[0]['voice_id'] == 'designed'
        assert registry(project, 'en', 'vieneu')[0]['voice_id'] == 'english'
        assert registry(project, engine='kokoro')[0]['voice_id'] is None
        assert 'the girl with the red ribbon' in item['aliases']
    with Project(tmp_path / 'two', create=True) as other:
        with other.db:
            same_name = register_character(other, 'Alice Smith')
        assert other.setting('novel_id') != novel
        assert same_name != alice
        assert resolve_id(other, alice) is None
        assert internal_id(other, alice) is None
        with pytest.raises(ValueError):
            voice_role(other, alice)


@pytest.mark.parametrize('name', ['students', 'Noisy Crowd', 'Ike and friends', 'the girls',
                                 'Class 1-D', 'đám đông', 'các học sinh', '生徒たち'])
def test_collectives_are_excluded_without_creating_characters(tmp_path, name):
    assert is_group(name)
    with Project(tmp_path / 'book', create=True) as project:
        with pytest.raises(ValueError):
            register_character(project, name)
        assert registry(project) == []
        assert project.characters() == []


@pytest.mark.parametrize('name', ['Student Alice', 'Student Council President Horikita', 'Crowder',
                                 'Class McDonald', 'the girl with the red ribbon', 'Ike'])
def test_individual_names_and_descriptors_are_not_collectives(name):
    assert not is_group(name)


def test_system_roles_and_generic_descriptions_do_not_become_characters(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        for name in [*SYSTEM_ROLES, 'narrator', 'unknown', 'student', 'the girl with the red ribbon']:
            with pytest.raises(ValueError):
                register_character(project, name)
        assert registry(project) == []
        for identity, role in SYSTEM_TO_ROLE.items():
            assert voice_role(project, identity) == role
        with project.db:
            alice = register_character(project, 'Alice', aliases=['Red'])
            bob = register_character(project, 'Bob')
        with pytest.raises(ValueError):
            add_alias(project, bob, 'RED')
        with pytest.raises(ValueError):
            register_character(project, 'Alice', aliases=['Bob'])
        with pytest.raises(ValueError):
            add_alias(project, alice, 'Ike and friends')
        with project.db:
            project.db.execute('INSERT INTO aliases(name,folded,character) VALUES (?,?,?)',
                               ('Red', 'red', internal_id(project, bob)))
        assert resolve_id(project, 'Red') is None
        assert resolve_id(project, 'Alice') == alice


def test_v8_migration_preserves_manual_text_voices_receipts_and_retires_only_clear_groups(tmp_path):
    root = tmp_path / 'legacy'
    root.mkdir()
    with closing(sqlite3.connect(root / 'project.db')) as db:
        db.executescript(_SCHEMA)
        with db:
            db.execute("INSERT INTO volumes(id,title) VALUES (1,'One')")
            db.execute("INSERT INTO chapters(id,title,text,included,volume_id,run_number) VALUES (1,'One','0123456789',1,1,1)")
            db.executemany('INSERT INTO characters(id,name) VALUES (?,?)',
                           [(1, 'Alice'), (2, 'students'), (3, 'Student Council President Horikita'),
                            (4, 'SYS_NARRATOR'), (5, 'Bob')])
            db.executemany('INSERT INTO aliases(name,folded,character) VALUES (?,?,?)',
                           [('Alice', 'alice', 1), ('students', 'students', 2), ('Crowd', 'crowd', 1)])
            db.executemany('''INSERT INTO spans(id,chapter,start,end,role,character,manual,addressee_kind,addressee,addressee_manual)
                VALUES (?,1,?,?,?,?,?,?,?,?)''',
                           [(1, 0, 2, 'narrator', 1, 1, 'unknown', None, 0),
                            (2, 2, 4, 'character', 2, 1, 'unknown', None, 0),
                            (3, 4, 6, 'character', 3, 0, 'character', 2, 1),
                            (4, 6, 8, 'character', 4, 0, 'unknown', None, 0),
                            (5, 8, 10, 'character', 5, 0, 'unknown', None, 0)])
            db.executemany('INSERT INTO translations VALUES (?,?,?,?,?)',
                           [(1, 'vi', 'Generated narration', 'Manual narration', 0),
                            (2, 'vi', 'Generated group', 'Manual group', 0),
                            (3, 'vi', 'Generated listener', None, 0)])
            db.executemany('INSERT INTO voices VALUES (?,?,?,?,?,?)',
                           [('vieneu', 'vi', 'character:1', 'vieneu:paid', 'alice preset', 1),
                            ('omnivoice', 'vi', 'character:1', 'omnivoice:paid', 'alice design', 1),
                            ('vieneu', 'vi', 'character:2', 'vieneu:paid', 'group paid', 1)])
            db.executemany('''INSERT INTO address_rules(version,speaker,target_kind,target,scope,address_term,note)
                VALUES ('vi',?,?,?,'default',?,?)''',
                           [(1, 'group', None, 'mọi người', 'existing'),
                            (1, 'character', 2, 'các cậu', 'manual conflicting target'),
                            (2, 'character', 1, 'cậu', 'manual group speaker')])
            db.execute('INSERT INTO suggestions VALUES (2,1)')
            db.execute('INSERT INTO suggestion_rejections VALUES (2,3)')
            db.execute("INSERT INTO work VALUES (1,'translate','vi',1,'paid receipt','uncertain')")
            db.execute("INSERT INTO audio VALUES (1,'vi','paid audio',1)")
    audio = root / 'audio' / 'vi' / '0001.mp3'
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b'paid media')

    with Project(root) as project:
        assert project.db.execute('PRAGMA user_version').fetchone() == (12,)
        assert project.db.execute('PRAGMA foreign_key_check').fetchall() == []
        assert [(i, name) for i, name, _ in project.characters()] == [
            (1, 'Alice'), (3, 'Student Council President Horikita'), (5, 'Bob')]
        spans = project.spans(1, 'vi')
        alice = public_id(project, 1)
        assert (spans[0].speaker_id, spans[0].segment_type, spans[0].pov_type, spans[0].pov_character_id) == (
            'SYS_NARRATOR', 'narration', 'first_person', alice)
        assert (spans[1].character_id, spans[1].role, spans[1].speaker_id, spans[1].manual) == (
            None, 'crowd', 'SYS_CROWD', True)
        assert (spans[1].translation, spans[1].stale) == ('Manual group', False)
        assert spans[0].translation == 'Manual narration'
        assert (spans[2].addressee_kind, spans[2].addressee_id, spans[2].addressee_manual) == ('group', None, True)
        assert spans[2].stale
        assert (spans[3].role, spans[3].speaker_id) == ('narrator', 'SYS_NARRATOR')
        assert project.voice_assignments('vi', 'vieneu') == {
            'character:1': ('vieneu:paid', 'alice preset', True), 'crowd': ('vieneu:paid', 'group paid', True)}
        assert project.voice_assignments('vi', 'omnivoice') == {'character:1': ('omnivoice:paid', 'alice design', True)}
        archive = json.loads(project.setting('registry_legacy_character:2'))
        assert {row['note'] for row in archive['rules']} == {'manual conflicting target', 'manual group speaker'}
        assert archive['voices'][0]['voice'] == 'group paid'
        assert project.db.execute('SELECT * FROM suggestions').fetchall() == []
        assert project.db.execute('SELECT * FROM suggestion_rejections').fetchall() == []
        assert project.db.execute('SELECT note FROM address_rules').fetchall() == [('existing',)]
        assert project.db.execute('SELECT * FROM work').fetchall() == [(1, 'translate', 'vi', 1, 'paid receipt', 'uncertain')]
        assert not project.audio_current(1, 'vi')
        assert audio.read_bytes() == b'paid media'
        assert project.chapters()[0].text == '0123456789'
        assert resolve_id(project, 'Crowd') is None
        identity = registry(project)[0]['id']
    with Project(root) as project:
        assert registry(project)[0]['id'] == identity
        assert audio.read_bytes() == b'paid media'


def test_merge_moves_public_speaker_pov_cached_ids_and_engine_voices(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('One', 'abcd')])
        with project.db:
            source_id = register_character(project, 'Ayanokoji', gender='male', traits='Quiet')
            target_id = register_character(project, 'Kiyotaka Ayanokoji')
            other_id = register_character(project, 'Alice')
            source, target, other = [internal_id(project, item) for item in (source_id, target_id, other_id)]
            project.apply_analysis(1, 0, 4, [AnalysisSpan(0, 2, 'narrator', source_id),
                                            AnalysisSpan(2, 4, 'character', source_id, 'character', other_id)], [], {})
            result = json.dumps({'pov_character_id': source_id, 'segments': [{'speaker_id': source_id,
                                'text_vi': source_id}], 'mappings': [{'speaker_id': source_id}],
                                'aliases': [{'canonical_id': source_id}]})
            project.db.execute('INSERT INTO script_chunks VALUES (1,\'vi\',-1,4,\'paid\',\'done\',?)', (result,))
            project.db.execute("INSERT INTO work VALUES (1,'reconcile','vi',0,'paid','done')")
            project.db.execute('INSERT INTO suggestions VALUES (?,?)', (source, other))
            project.db.execute('INSERT INTO suggestion_rejections VALUES (?,?)', tuple(sorted((source, other))))
        manual = project.spans(1)[0]
        project.set_translation(manual.id, 'vi', 'Manual words')
        project.set_voice('vi', f'character:{source}', 'vieneu:paid', 'preset', True)
        project.set_voice('vi', f'character:{target}', 'omnivoice:paid', 'design', True)
        with project.db:
            project.db.execute("INSERT INTO audio VALUES (1,'vi','saved',1)")
        project.merge_characters(source, target)
        spans = project.spans(1, 'vi')
        assert (spans[0].character_id, spans[0].pov_character_id, spans[0].translation) == (target, target_id, 'Manual words')
        assert (spans[1].character_id, spans[1].speaker_id) == (target, target_id)
        assert resolve_id(project, 'Ayanokoji') == target_id
        assert resolve_id(project, source_id) is None
        assert project.voice_assignments('vi', 'vieneu') == {f'character:{target}': ('vieneu:paid', 'preset', True)}
        assert project.voice_assignments('vi', 'omnivoice') == {f'character:{target}': ('omnivoice:paid', 'design', True)}
        moved = json.loads(project.db.execute('SELECT result FROM script_chunks').fetchone()[0])
        assert moved['pov_character_id'] == moved['segments'][0]['speaker_id'] == target_id
        assert moved['mappings'][0]['speaker_id'] == moved['aliases'][0]['canonical_id'] == target_id
        assert moved['segments'][0]['text_vi'] == source_id
        assert project.db.execute('SELECT fingerprint,state FROM work').fetchall() == [('paid', 'done')]
        assert project.db.execute('SELECT source,target FROM suggestions').fetchall() == [(target, other)]
        assert project.db.execute('SELECT first,second FROM suggestion_rejections').fetchall() == [tuple(sorted((target, other)))]
        assert [(r['gender'], r['traits']) for r in registry(project) if r['id'] == target_id] == [('male', 'Quiet')]
        assert not project.audio_current(1, 'vi')
        assert project.db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_manual_cast_updates_thought_pov_and_fixed_roles_without_character_rows(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('One', 'abcd')])
        with project.db:
            alice = register_character(project, 'Alice')
            bob = register_character(project, 'Bob')
            project.apply_analysis(1, 0, 4, [AnalysisSpan(0, 4, 'narrator', alice)], [], {})
            project.db.execute("UPDATE spans SET segment_type='inner_thought'")
        span = project.spans(1)[0]
        project.set_speaker(span.id, 'character', internal_id(project, bob))
        changed = project.spans(1)[0]
        assert (changed.segment_type, changed.speaker_id, changed.pov_type, changed.pov_character_id, changed.manual) == (
            'inner_thought', bob, 'first_person', bob, True)
        project.set_speaker(span.id, 'narrator', None)
        changed = project.spans(1)[0]
        assert (changed.segment_type, changed.speaker_id, changed.pov_type, changed.pov_character_id) == (
            'inner_thought', 'SYS_NARRATOR', 'third_person', None)
        for role, identity in [('crowd', 'SYS_CROWD'), ('extra_male', 'SYS_EXTRA_MALE'), ('extra_female', 'SYS_EXTRA_FEMALE')]:
            project.set_speaker(span.id, role, None)
            assert (project.spans(1)[0].role, project.spans(1)[0].speaker_id) == (role, identity)
            project.set_voice('vi', role, 'kokoro:local', role + ' voice', True)
        assert len(registry(project)) == 2
        assert set(project.voice_assignments('vi', 'kokoro')) == {'crowd', 'extra_male', 'extra_female'}


def test_voice_changes_invalidate_pov_only_and_system_audio_but_keep_files(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('One', 'aa'), DraftChapter('Two', 'bb'), DraftChapter('Three', 'cc')])
        with project.db:
            alice = register_character(project, 'Alice')
            project.apply_analysis(1, 0, 2, [AnalysisSpan(0, 2, 'narrator', '')], [], {})
            project.db.execute("UPDATE spans SET pov_type='first_person',pov_character_id=? WHERE chapter=1", (alice,))
            project.apply_analysis(2, 0, 2, [AnalysisSpan(0, 2, 'narrator', '')], [], {})
            project.apply_analysis(3, 0, 2, [AnalysisSpan(0, 2, 'crowd', '')], [], {})
            project.db.executemany("INSERT INTO audio VALUES (?,'vi','saved',1)", [(1,), (2,), (3,)])
        for chapter in (1, 2, 3):
            audio = project.audio_path(chapter, 'vi')
            audio.parent.mkdir(parents=True, exist_ok=True)
            audio.write_bytes(b'paid')
        project.set_voice('vi', voice_role(project, alice), 'vieneu:paid', 'alice', True)
        assert not project.audio_current(1, 'vi')
        assert project.audio_current(2, 'vi') and project.audio_current(3, 'vi')
        project.set_voice('vi', 'crowd', 'vieneu:paid', 'crowd', True)
        assert not project.audio_current(3, 'vi')
        assert all(project.audio_path(chapter, 'vi').read_bytes() == b'paid' for chapter in (1, 2, 3))


def test_script_work_states_bridge_old_status_without_hiding_manual_staleness(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('One', 'abcd')])
        with project.db:
            project.apply_analysis(1, 0, 4, [AnalysisSpan(0, 4, 'narrator', '')], [], {})
            project.db.executemany('INSERT INTO chapter_runs VALUES (1,?,?,\'done\')',
                                   [('analyze', ''), ('scene', ''), ('translate', 'vi')])
            project.db.execute("INSERT INTO work VALUES (1,'script','vi',0,'paid','uncertain')")
        for kind, version in [('analyze', ''), ('scene', '')]:
            assert project.status(1, kind, version) == 'uncertain'
        assert project.status(1, 'translate', 'vi') == 'pending'
        with project.db:
            project.db.execute("INSERT INTO work VALUES (1,'script_translation','vi',0,'paid','uncertain')")
        assert project.status(1, 'translate', 'vi') == 'uncertain'
        with project.db:
            project.db.execute("UPDATE work SET state='pending'")
        assert project.status(1, 'analyze', '') == 'pending'
        span = project.spans(1)[0]
        project.set_translation(span.id, 'vi', 'Manual')
        with project.db:
            project.db.execute("UPDATE work SET state='done'")
            project.db.execute('UPDATE translations SET stale=1')
        assert project.status(1, 'translate', 'vi') == 'pending'


def test_volume_deletion_removes_script_rows_but_keeps_novel_registry(tmp_path):
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('One', 'abcd')])
        with project.db:
            alice = register_character(project, 'Alice')
            project.db.execute("INSERT INTO script_chunks VALUES (1,'vi',0,4,'paid','done','{}')")
            project.db.execute("INSERT INTO script_warnings VALUES (1,0,4,'review','Review')")
        novel = project.setting('novel_id')
        project.delete_volume(1)
        assert project.db.execute('SELECT * FROM script_chunks').fetchall() == []
        assert project.db.execute('SELECT * FROM script_warnings').fetchall() == []
        assert resolve_id(project, 'Alice') == alice
        assert project.setting('novel_id') == novel


def test_legacy_copy_remaps_colliding_public_ids_without_changing_originals(tmp_path):
    content = b'fixture EPUB'
    source = tmp_path / 'book.epub'
    source.write_bytes(content)
    prefix = hashlib.sha256(content).hexdigest()[:24]
    first, second = tmp_path / prefix, tmp_path / (prefix + '-run-2')
    with Project(first, create=True) as project:
        project.import_book(source, [DraftChapter('One', 'abcd')])
        project.set_setting('quick_import_state', 'ready')
        with project.db:
            alice = register_character(project, 'Alice')
            project.apply_analysis(1, 0, 4, [AnalysisSpan(0, 4, 'narrator', alice)], [], {})
            payload = json.dumps({'segments': [{'speaker_id': alice}], 'pov_character_id': alice})
            project.db.execute("INSERT INTO script_chunks VALUES (1,'vi',0,4,'paid','done',?)", (payload,))
            project.db.execute("INSERT INTO script_warnings VALUES (1,0,4,'review','Keep warning')")
        project.set_voice('vi', voice_role(project, alice), 'vieneu:local', 'preset', True)
    second.mkdir()
    with closing(sqlite3.connect(first / 'project.db')) as original, closing(sqlite3.connect(second / 'project.db')) as copied:
        original.backup(copied)
    (second / '.project.lock').write_bytes((first / '.project.lock').read_bytes())
    (second / 'source').mkdir()
    (second / 'source' / 'original.epub').write_bytes(content)
    before = [(root / 'project.db').read_bytes() for root in (first, second)]
    group, = discover_legacy([first, second])
    destination = tmp_path / 'adopted'
    import_legacy(group, first, destination, 'My book')
    assert [(root / 'project.db').read_bytes() for root in (first, second)] == before
    with Project(destination) as project:
        items = registry(project)
        assert len(items) == 2 and items[0]['id'] != items[1]['id']
        assert {item['novel_id'] for item in items} == {project.setting('novel_id')}
        for chapter, result in project.db.execute('SELECT chapter,result FROM script_chunks ORDER BY chapter'):
            identity = project.spans(chapter)[0].pov_character_id
            assert json.loads(result)['pov_character_id'] == identity
            assert json.loads(result)['segments'][0]['speaker_id'] == identity
        assert len(project.voice_assignments('vi', 'vieneu')) == 2
        assert len(project.db.execute('SELECT * FROM script_warnings').fetchall()) == 2
        assert project.db.execute('PRAGMA foreign_key_check').fetchall() == []
