import sqlite3
from pathlib import Path

import pytest

from story_audiobook.projects import project_runs, volume_runs
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project, StoryFact


def _project(tmp_path: Path) -> Project:
    project = Project(tmp_path / 'book', create=True)
    for number in (1, 2):
        source = tmp_path / f'volume-{number}.epub'
        source.write_bytes(f'source {number}'.encode())
        project.append_volume(source, [DraftChapter(f'Chapter {number}', 'text'),
                                      DraftChapter('Excluded', 'note', False)])
    return project


def _results(project: Project, chapter: int, value: str) -> None:
    with project.db:
        project.apply_analysis(chapter, 0, 4, [AnalysisSpan(0, 4, 'character', 'Kim', 'group')],
                               [StoryFact(0, 4, 'event', value, 'explicit')], {})
        span = project.spans(chapter)[0]
        project.db.execute("INSERT INTO work VALUES (?,'script','vi',0,'fingerprint','done')", (chapter,))
        project.db.execute("INSERT INTO chapter_runs VALUES (?,'script','vi','done')", (chapter,))
        project.db.execute("INSERT INTO audio VALUES (?,'vi','fingerprint',1)", (chapter,))
        project.db.execute("INSERT OR REPLACE INTO voices VALUES ('fixture','vi','narrator','fixture:model','voice',1)")
        project.db.execute("INSERT OR REPLACE INTO glossary VALUES ('vi','term',?)", (value,))
    project.set_translation(span.id, 'vi', value)
    audio = project.audio_path(chapter, 'vi')
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(value.encode())


def test_new_project_run_copies_all_sources_without_any_results(tmp_path: Path) -> None:
    with _project(tmp_path) as project:
        original = project.chapters()
        _results(project, original[0].id, 'manual one')
        _results(project, original[2].id, 'manual two')
        project.set_setting('base_url', 'http://localhost:8080/v1')
        project.set_setting('model', 'fixture')
        project.set_setting('approved:script:vi', '1')
        project.set_setting('registry_legacy_character:9', 'old identity')
        project.set_setting('voice_work:vi', 'old receipt')
        project.set_setting('omni_voice_design:vi:all', 'old design')
        project.set_setting('volume_summary:1', 'old recap')
        project.allow_endpoint('http://localhost:8080/v1')
        old_database = project.database_path
        old_audio = project.audio_path(original[0].id, 'vi')
        sources = dict(project.db.execute('SELECT id,source_path FROM volumes'))
        with project.db:
            project.db.execute('CREATE TABLE volume_state (volume INTEGER, content TEXT)')
            project.db.execute("INSERT INTO volume_state VALUES (1,'old generated registry')")
            project.db.execute('CREATE TABLE tracked_volumes (volume INTEGER)')
            project.db.execute('INSERT INTO tracked_volumes VALUES (1)')
        project_runs.new_run(project)
        assert project.chapters() == original
        assert project.database_path != old_database
        assert project.database_path.parent == project.output_root
        assert project.root == old_database.parent
        assert project.setting('base_url') == 'http://localhost:8080/v1'
        assert project.setting('model') == 'fixture'
        assert project.has_consent('http://localhost:8080/v1')
        assert not any(project.setting(key) for key in (
            'approved:script:vi', 'registry_legacy_character:9', 'voice_work:vi',
            'omni_voice_design:vi:all', 'volume_summary:1'))
        for table in ('characters', 'aliases', 'spans', 'translations', 'glossary', 'voices', 'facts',
                      'work', 'chapter_runs', 'audio', 'script_chunks', 'script_warnings', 'address_rules',
                      'volume_state', 'tracked_volumes'):
            assert project.db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == 0
        for volume, source in project.db.execute('SELECT id,source_path FROM volumes'):
            assert source != sources[volume]
            assert (project.root / source).read_bytes() == f'source {volume}'.encode()
            assert (project.root / source).is_relative_to(project.output_root)
        assert old_audio.read_bytes() == b'manual one'
        assert project.audio_path(original[0].id, 'vi') != old_audio
        assert not project.audio_path(original[0].id, 'vi').exists()
        _results(project, original[0].id, 'new result')
        project_runs.select_run(project, 1)
        assert project.database_path == old_database
        assert project.spans(original[0].id, 'vi')[0].translation == 'manual one'
        assert project.spans(original[2].id, 'vi')[0].translation == 'manual two'
        assert project.audio_path(original[0].id, 'vi') == old_audio
        project_runs.select_run(project, 2)
    with Project(tmp_path / 'book') as reopened:
        assert [run.number for run in project_runs.list_runs(reopened) if run.active] == [2]
        assert reopened.spans(original[0].id, 'vi')[0].translation == 'new result'
        for opener in (reopened.open_worker, reopened.open_read_only):
            with opener() as child:
                assert child.database_path == reopened.database_path
                assert child.output_root == reopened.output_root
                assert child.spans(original[0].id, 'vi')[0].translation == 'new result'


def test_legacy_volume_histories_stay_in_original_database(tmp_path: Path) -> None:
    with _project(tmp_path) as project:
        old = project.chapters()[0]
        _results(project, old.id, 'historical')
        volume_runs.new_run(project, 1)
        active = project.chapters()[0]
        project_runs.new_run(project)
        assert project.chapters()[0].id == active.id
        assert project.db.execute('SELECT count(*) FROM volume_runs').fetchone()[0] == 2
        assert project.db.execute('SELECT count(*) FROM chapters').fetchone()[0] == 4
        project_runs.select_run(project, 1)
        assert len(volume_runs.list_runs(project, 1)) == 2
        volume_runs.select_run(project, 1, 1)
        assert project.spans(old.id, 'vi')[0].translation == 'historical'


def test_main_guard_deletion_and_monotonic_allocation(tmp_path: Path) -> None:
    with _project(tmp_path) as project:
        with pytest.raises(ValueError, match='chính'):
            project_runs.delete_run(project, 1)
        project_runs.new_run(project)
        deleted = project.output_root
        project_runs.delete_run(project, 2)
        assert not deleted.exists()
        assert project.database_path == project.root / 'project.db'
        project_runs.new_run(project)
        assert [run.number for run in project_runs.list_runs(project)] == [1, 3]
        project_runs.set_main(project, 3)
        project_runs.select_run(project, 1)
        project_runs.delete_run(project, 1)
        assert project.database_path.parent == project.output_root
        assert project.output_root.name == 'run-000003'
        assert (project.root / 'project.db').is_file()
        assert [run.number for run in project_runs.list_runs(project)] == [3]


def test_switch_refuses_open_handles_and_transactions(tmp_path: Path) -> None:
    with _project(tmp_path) as project:
        project_runs.new_run(project)
        for opener in (project.open_worker, project.open_read_only):
            with opener() as child:
                child.db.execute('BEGIN')
                for operation in (lambda: project_runs.select_run(project, 1),
                                  lambda: project_runs.new_run(project),
                                  lambda: project_runs.set_main(project, 2),
                                  lambda: project_runs.delete_run(project, 2)):
                    with pytest.raises(ValueError, match='tác vụ'):
                        operation()
                child.db.rollback()
        project.db.execute('BEGIN')
        with pytest.raises(ValueError, match='tác vụ'):
            project_runs.select_run(project, 1)
        project.db.rollback()
        external = sqlite3.connect(project.database_path)
        try:
            external.execute('BEGIN IMMEDIATE')
            with pytest.raises(ValueError, match='ghi dữ liệu'):
                project_runs.select_run(project, 1)
        finally:
            external.close()
        project_runs.select_run(project, 1)


def test_project_lock_covers_every_version(tmp_path: Path) -> None:
    with _project(tmp_path) as project:
        project_runs.new_run(project)
        with pytest.raises(ValueError, match='cửa sổ'):
            Project(project.root)


def test_failed_new_run_does_not_change_current_results(tmp_path: Path, monkeypatch) -> None:
    with _project(tmp_path) as project:
        original = project.database_path
        _results(project, project.chapters()[0].id, 'keep')
        def fail(*args):
            raise OSError('copy failed')
        monkeypatch.setattr(project_runs.shutil, 'copyfile', fail)
        with pytest.raises(OSError, match='copy failed'):
            project_runs.new_run(project)
        assert project.database_path == original
        assert [run.number for run in project_runs.list_runs(project)] == [1]
        assert project.spans(project.chapters()[0].id, 'vi')[0].translation == 'keep'


def test_source_traversal_is_rejected_without_publishing(tmp_path: Path) -> None:
    with _project(tmp_path) as project:
        with project.db:
            project.db.execute("UPDATE volumes SET source_path='../outside.epub' WHERE id=1")
        with pytest.raises(ValueError, match='Đường dẫn'):
            project_runs.new_run(project)
        assert [run.number for run in project_runs.list_runs(project)] == [1]


def test_catalog_symlink_is_rejected(tmp_path: Path) -> None:
    project = _project(tmp_path)
    root = project.root
    project.close()
    catalog = root / '.project-runs' / 'catalog.sqlite3'
    saved = tmp_path / 'saved-catalog.sqlite3'
    catalog.rename(saved)
    try:
        catalog.symlink_to(saved)
    except OSError:
        saved.rename(catalog)
        pytest.skip('Symlinks require permission on this platform')
    with pytest.raises(ValueError, match='không an toàn'):
        Project(root)


def test_switching_to_v10_run_migrates_pov_without_losing_paid_results(tmp_path):
    with _project(tmp_path) as project:
        chapter = project.chapters()[0].id
        _results(project, chapter, 'paid result')
        old_database = project.database_path
        with project.db:
            project.db.execute('INSERT INTO chapter_povs VALUES (?,\'third_person\',NULL)', (chapter,))
        project_runs.new_run(project)
        with sqlite3.connect(old_database) as old:
            old.executescript('''BEGIN;
                ALTER TABLE chapter_povs RENAME TO chapter_povs_new;
                CREATE TABLE chapter_povs (
                    chapter INTEGER PRIMARY KEY REFERENCES chapters(id) ON DELETE CASCADE,
                    pov_type TEXT NOT NULL CHECK(pov_type IN ('first_person','third_person')),
                    pov_character_id TEXT,
                    CHECK((pov_type='first_person') = (pov_character_id IS NOT NULL)));
                INSERT INTO chapter_povs SELECT * FROM chapter_povs_new;
                DROP TABLE chapter_povs_new;
                PRAGMA user_version=10;
                COMMIT;''')
        project_runs.select_run(project, 1)
        assert project.db.execute('PRAGMA user_version').fetchone() == (12,)
        assert project.spans(chapter, 'vi')[0].translation == 'paid result'
        assert project.db.execute('SELECT * FROM chapter_povs').fetchone() == (chapter, 'third_person', None)
        with project.db:
            project.db.execute("UPDATE chapter_povs SET pov_type='first_person' WHERE chapter=?", (chapter,))
    with Project(tmp_path / 'book') as project:
        assert project.db.execute('SELECT * FROM chapter_povs').fetchone() == (chapter, 'first_person', None)
        assert project.spans(chapter, 'vi')[0].translation == 'paid result'


def test_switching_to_v9_run_migrates_and_creates_hot_indexes(tmp_path):
    with _project(tmp_path) as project:
        chapter = project.chapters()[0].id
        _results(project, chapter, 'v9 result')
        old_database = project.database_path
        project_runs.new_run(project)
        with sqlite3.connect(old_database) as old:
            old.executescript('''BEGIN;
                DROP TABLE IF EXISTS chapter_povs;
                DROP TABLE IF EXISTS volume_prescans;
                DROP INDEX IF EXISTS translations_edited_by_lang;
                PRAGMA user_version=9;
                COMMIT;''')
        project_runs.select_run(project, 1)
        assert project.db.execute('PRAGMA user_version').fetchone() == (12,)
        indexes = {row[0] for row in project.db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        for expected in (
            'spans_by_character', 'spans_by_addressee', 'spans_by_speaker_id',
            'spans_by_pov_character_id', 'aliases_by_character', 'chapter_povs_by_pov',
            'address_rules_by_target', 'address_rules_by_chapter', 'translations_edited_by_lang',
        ):
            assert expected in indexes
        assert project.spans(chapter, 'vi')[0].translation == 'v9 result'
