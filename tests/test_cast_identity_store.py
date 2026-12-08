import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from test_volume_runs import V8_TO_V7


def _chapters(project: Project, count: int) -> None:
    project.edit_chapters([DraftChapter(str(i), '“Yes.”') for i in range(1, count + 1)])


def _speaker(project: Project, chapter: int, name: str, aliases: dict[str, str] | None = None) -> int:
    end = len('“Yes.”')
    with project.db:
        project.apply_analysis(chapter, 0, end, [AnalysisSpan(0, end, 'character', name)], [], aliases or {})
    character = project.spans(chapter)[0].character_id
    assert character is not None
    return character


@pytest.mark.parametrize(('short_name', 'full_name'), [
    ('Ayanokouji', 'Ayanokouji Kiyotaka'),
    ('AYANOKŌJI', 'Ayanokouji Kiyotaka'),
    ('Ayanokouji', 'Kiyotaka Ayanokōji'),
])
@pytest.mark.parametrize('short_first', [True, False])
def test_short_full_suggestion_requires_confirmation_and_reuses_alias(tmp_path: Path, short_name: str,
                                                                   full_name: str, short_first: bool) -> None:
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        _chapters(project, 3)
        if short_first:
            short, full = _speaker(project, 1, short_name), _speaker(project, 2, full_name)
        else:
            full, short = _speaker(project, 1, full_name), _speaker(project, 2, short_name)
        assert short != full
        assert project.merge_suggestions() == [(short, full)]
    with Project(root) as project:
        assert project.merge_suggestions() == [(short, full)]
        project.merge_characters(short, full)
        assert project.characters() == [(full, full_name, short_name)]
        assert project.merge_suggestions() == []
    with Project(root) as project:
        assert _speaker(project, 3, 'ayanokouji') == full


def test_shared_family_supersedes_suggestion_even_with_model_alias(tmp_path: Path) -> None:
    with Project(tmp_path / 'book', create=True) as project:
        _chapters(project, 3)
        short = _speaker(project, 1, 'Ayanokouji')
        full = _speaker(project, 2, 'Ayanokouji Kiyotaka', {'Ayanokouji': 'Ayanokouji Kiyotaka'})
        assert project.merge_suggestions() == [(short, full)]
        other = _speaker(project, 3, 'Ayanokōji Atsuomi', {'Ayanokouji': 'Ayanokōji Atsuomi'})
        with project.db:
            project.db.executemany('INSERT INTO suggestions VALUES (?,?)', [(short, full), (full, other)])
        assert len({short, full, other}) == 3
        assert project.merge_suggestions() == []


def test_model_alias_cannot_skip_confirmation_for_new_short_name(tmp_path: Path) -> None:
    with Project(tmp_path / 'book', create=True) as project:
        _chapters(project, 2)
        full = _speaker(project, 1, 'Ayanokouji Kiyotaka')
        short = _speaker(project, 2, 'Ayanokōji', {'Ayanokōji': 'Ayanokouji Kiyotaka'})
        assert short != full
        assert project.merge_suggestions() == [(short, full)]


def test_confirmed_nickname_wins_over_later_model_suggestion(tmp_path: Path) -> None:
    with Project(tmp_path / 'book', create=True) as project:
        _chapters(project, 4)
        short = _speaker(project, 1, 'Red')
        full = _speaker(project, 2, 'Alice', {'Red': 'Alice'})
        assert project.merge_suggestions() == [(short, full)]
        project.merge_characters(short, full)
        assert _speaker(project, 3, 'Bob') != full
        assert _speaker(project, 4, 'RED', {'RED': 'Bob'}) == full


def test_reverse_merge_preserves_full_display_name_edits_voices_and_scope(tmp_path: Path) -> None:
    with Project(tmp_path / 'book', create=True) as project:
        _chapters(project, 3)
        target = _speaker(project, 1, 'Ayanokouji')
        source = _speaker(project, 2, 'Ayanokōji Kiyotaka')
        _speaker(project, 3, 'Alice')
        source_role, target_role = f'character:{source}', f'character:{target}'
        moved = project.spans(2)[0]
        project.set_speaker(moved.id, 'character', source)
        project.set_translation(moved.id, 'vi', '“Vâng.”')
        project.set_translation(moved.id, 'en', '“I agree.”')
        with project.db:
            project.replace_reading_pauses(2, 'vi', moved.id, {7: 'longer'})
            project.save_generated(1, 'vi', {project.spans(1)[0].id: '“Được.”'})
        project.set_voice('original', source_role, 'model', 'source', True)
        project.set_voice('original', target_role, 'model', 'target', False)
        project.set_voice('vi', source_role, 'model', 'vi', False)
        project.set_voice('en', source_role, 'model', 'en', True)
        project.set_voice('en', target_role, 'model', 'en', False)
        project.set_voice('zh', target_role, 'model', 'zh', True)
        project.set_voice('ja', source_role, 'model', 'old', False)
        project.set_voice('ja', target_role, 'model', 'chosen', False)
        project.set_voice('vi', source_role, 'vieneu:local', 'preset', True)
        project.set_voice('vi', target_role, 'omnivoice:local', 'designed', True)
        project.set_voice('en', source_role, 'omnivoice:local', 'en designed', True)
        project.set_voice('en', target_role, 'vieneu:local', 'en preset', True)
        with project.db:
            project.db.executemany('INSERT INTO audio VALUES (?,?,?,1)',
                                   [(i, v, 'fixture') for i in (1, 2, 3) for v in ('original', 'vi')])
            receipt = (2, 'translate', 'vi', moved.id, 'fingerprint', 'uncertain')
            project.db.execute('INSERT INTO work VALUES (?,?,?,?,?,?)', receipt)
        for chapter in (1, 2, 3):
            for version in ('original', 'vi'):
                path = project.audio_path(chapter, version)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'fixture')

        project.merge_characters(source, target)

        assert project.characters()[0] == (target, 'Ayanokōji Kiyotaka', 'Ayanokouji')
        assert project.merge_suggestions() == []
        assert project.voice_assignments('original', 'model') == {target_role: ('model', 'source', True)}
        assert project.voice_assignments('vi', 'model') == {target_role: ('model', 'vi', False)}
        assert project.voice_assignments('en', 'model') == {target_role: ('model', 'en', True)}
        assert project.voice_assignments('zh', 'model') == {target_role: ('model', 'zh', True)}
        assert project.voice_assignments('ja', 'model') == {target_role: ('model', 'chosen', False)}
        assert project.voice_assignments('vi', 'vieneu') == {target_role: ('vieneu:local', 'preset', True)}
        assert project.voice_assignments('vi', 'omnivoice') == {target_role: ('omnivoice:local', 'designed', True)}
        assert project.voice_assignments('en', 'omnivoice') == {target_role: ('omnivoice:local', 'en designed', True)}
        assert project.voice_assignments('en', 'vieneu') == {target_role: ('vieneu:local', 'en preset', True)}
        for version, text in [('vi', '“Vâng.”'), ('en', '“I agree.”')]:
            span = project.spans(2, version)[0]
            assert (span.id, span.character_id, span.manual, span.translation, span.stale) == (
                moved.id, target, True, text, True)
        assert project.reading_pauses(2, 'vi') == {(moved.id, 7): 'longer'}
        assert project.spans(1, 'vi')[0].stale
        assert project.db.execute('SELECT * FROM work').fetchall() == [receipt]
        for version in ('original', 'vi'):
            assert not project.audio_current(1, version)
            assert not project.audio_current(2, version)
            assert project.audio_current(3, version)


@pytest.mark.parametrize('foreign_role', ['source', 'target'])
def test_merge_rejects_character_from_another_novel(tmp_path: Path, foreign_role: str) -> None:
    with Project(tmp_path / 'book', create=True) as project:
        _chapters(project, 2)
        source = _speaker(project, 1, 'Alice')
        target = _speaker(project, 2, 'Alicia')
        foreign = source if foreign_role == 'source' else target
        project.db.execute('UPDATE characters SET novel_id=? WHERE id=?', ('another-novel', foreign))
        characters = project.characters()
        spans = [project.spans(chapter) for chapter in (1, 2)]

        with pytest.raises(ValueError, match='hai nhân vật'):
            project.merge_characters(source, target)

        assert project.characters() == characters
        assert [project.spans(chapter) for chapter in (1, 2)] == spans


def test_conflicting_locked_voices_block_the_entire_merge(tmp_path: Path) -> None:
    with Project(tmp_path / 'book', create=True) as project:
        _chapters(project, 2)
        source = _speaker(project, 1, 'Ayanokouji')
        target = _speaker(project, 2, 'Ayanokouji Kiyotaka')
        for character, voice in [(source, 'first'), (target, 'second')]:
            project.set_voice('vi', f'character:{character}', 'model', voice, True)
        chars, voices = project.characters(), project.voice_assignments('vi', 'model')
        with pytest.raises(ValueError, match='vi'):
            project.merge_characters(source, target)
        assert project.characters() == chars
        assert project.voice_assignments('vi', 'model') == voices
        assert project.spans(1)[0].character_id == source
        assert project.merge_suggestions() == [(source, target)]


@pytest.mark.parametrize('legacy', [False, True])
def test_engine_assignments_survive_reopen_and_v7_migration(tmp_path: Path, legacy: bool) -> None:
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        _chapters(project, 1)
        character = _speaker(project, 1, 'Alice')
        role = f'character:{character}'
        project.set_voice('vi', role, 'vieneu:local:revision', 'preset', True)
        project.set_voice('vi', 'narrator', 'omnivoice:local', 'narration', False)
        project.set_voice('en', role, 'legacy-model', 'saved', True)
        audio = project.audio_path(1, 'vi')
        audio.parent.mkdir(parents=True)
        audio.write_bytes(b'preserved audio')
        with project.db:
            project.db.execute("INSERT INTO audio VALUES (1,'vi','saved',1)")
    if legacy:
        with closing(sqlite3.connect(root / 'project.db')) as db:
            db.executescript('BEGIN;\n' + V8_TO_V7 + '\nCOMMIT;')

    vieneu = {role: ('vieneu:local:revision', 'preset', True)}
    omnivoice = {'narrator': ('omnivoice:local', 'narration', False)}
    with Project(root) as project:
        assert project.db.execute('PRAGMA user_version').fetchone() == (12,)
        assert project.voice_assignments('vi', 'vieneu') == vieneu
        assert project.voice_assignments('vi', 'omnivoice') == omnivoice
        assert project.voice_assignments('en', 'legacy-model') == {role: ('legacy-model', 'saved', True)}
        assert project.voice_assignments('en', 'vieneu') == {}
        assert project.audio_current(1, 'vi') and audio.read_bytes() == b'preserved audio'

        project.set_voice('vi', role, 'omnivoice:local', 'designed', False)
        omnivoice[role] = ('omnivoice:local', 'designed', False)
        assert project.voice_assignments('vi', 'vieneu') == vieneu
        assert project.voice_assignments('vi', 'omnivoice') == omnivoice
        project.set_voice('vi', role, 'vieneu:next', 'replacement', False)
        vieneu[role] = ('vieneu:next', 'replacement', False)
        assert project.voice_assignments('vi', 'omnivoice') == omnivoice
        with project.open_read_only() as reader:
            assert reader.voice_assignments('vi', 'vieneu') == vieneu
            assert reader.voice_assignments('vi', 'omnivoice') == omnivoice
            with pytest.raises(sqlite3.OperationalError, match='readonly'):
                reader.set_voice('vi', role, 'omnivoice:local', 'rejected', True)

    with Project(root) as project:
        assert project.voice_assignments('vi', 'vieneu') == vieneu
        assert project.voice_assignments('vi', 'omnivoice') == omnivoice
        assert project.voice_assignments('en', 'legacy-model') == {role: ('legacy-model', 'saved', True)}
        assert audio.read_bytes() == b'preserved audio'


def test_failed_voice_migration_rolls_back_and_releases_project_lock(tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / 'book'
    rows = [('vi', 'narrator', 'vieneu:local', 'preset', True),
            ('vi', 'unknown', 'omnivoice:local', 'designed', False)]
    with Project(root, create=True) as project:
        for row in rows:
            project.set_voice(*row)
    with closing(sqlite3.connect(root / 'project.db')) as db:
        db.executescript('BEGIN;\n' + V8_TO_V7 + '\nCOMMIT;')
    connect = sqlite3.connect

    def refuse_drop(*args, **kwargs):
        db = connect(*args, **kwargs)
        db.set_authorizer(lambda action, name, *_: sqlite3.SQLITE_DENY
                          if action == sqlite3.SQLITE_DROP_TABLE and name == 'voices_v7' else sqlite3.SQLITE_OK)
        return db

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, 'connect', refuse_drop)
        with pytest.raises(sqlite3.DatabaseError):
            Project(root)
    with closing(sqlite3.connect(root / 'project.db')) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (7,)
        assert [r[1] for r in db.execute('PRAGMA table_info(voices)')] == ['version', 'role', 'model', 'voice', 'locked']
        assert db.execute('SELECT * FROM voices ORDER BY role').fetchall() == rows
    with Project(root) as project:
        assert project.voice_assignments('vi', 'vieneu') == {'narrator': ('vieneu:local', 'preset', True)}
        assert project.voice_assignments('vi', 'omnivoice') == {'unknown': ('omnivoice:local', 'designed', False)}
