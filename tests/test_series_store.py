import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from test_volume_runs import V8_TO_V6


def _downgrade_to_v5(root: Path) -> None:
    with closing(sqlite3.connect(root / 'project.db')) as db:
        db.executescript('BEGIN;\n' + V8_TO_V6 + '''
            DROP INDEX chapters_by_volume;
            ALTER TABLE chapters DROP COLUMN volume_id;
            DROP TABLE volumes;
            PRAGMA user_version = 5;
            COMMIT;''')


def test_migrate_append_and_reopen_preserves_chapter_work(tmp_path: Path) -> None:
    root = tmp_path / 'series'
    source = tmp_path / 'book.epub'
    source.write_bytes(b'first archive')
    with Project(root, create=True) as project:
        project.import_book(source, [DraftChapter('One', 'First.'), DraftChapter('Notes', 'Appendix', False)])
        with project.db:
            project.db.execute('UPDATE chapters SET id=8 WHERE id=2')
            project.apply_analysis(1, 0, 6, [AnalysisSpan(0, 6, 'character', 'Linh')], [], {})
        span = project.spans(1)[0]
        role = f'character:{span.character_id}'
        project.set_translation(span.id, 'vi', 'Một.')
        project.set_voice('vi', role, 'model', 'voice', True)
        mp3 = project.audio_path(1, 'vi')
        mp3.parent.mkdir(parents=True)
        mp3.write_bytes(b'old audio')
        with project.db:
            project.db.execute("INSERT INTO audio VALUES (1,'vi','old',1)")
        old_chapters = project.chapters()
        old_spans = project.spans(1, 'vi')
    export = root / 'ban-dich.vi.txt'
    export.write_bytes(b'old export')
    _downgrade_to_v5(root)

    renamed = tmp_path / 'renamed.epub'
    source.rename(renamed)
    with Project(root) as project:
        assert project.chapters() == old_chapters
        assert [v.id for v in project.volumes()] == [1]
        assert project.chapter_volume(8) == 1
        with pytest.raises(ValueError, match='trùng'):
            project.append_volume(renamed, [DraftChapter('Different split', 'Not the source identity')])
        source.write_bytes(b'second archive')
        drafts = [DraftChapter('Cover', 'Second cover', False), DraftChapter('Two', 'Next.')]
        assert project.append_volume(source, drafts) == 2

    source.rename(tmp_path / 'moved.epub')
    with Project(root) as project:
        assert [(v.id, v.title) for v in project.volumes()] == [(1, 'Tập 1'), (2, 'book')]
        chapters = project.chapters()
        assert chapters[:2] == old_chapters
        assert [(c.id, c.volume_id, c.title, c.text, c.included) for c in chapters[2:]] == [
            (9, 2, 'Cover', 'Second cover', False), (10, 2, 'Two', 'Next.', True)]
        assert project.chapter_volume(10) == 2
        assert project.spans(1, 'vi') == old_spans
        assert project.voice_assignments('vi', 'model')[role] == ('model', 'voice', True)
        assert project.audio_current(1, 'vi') and project.audio_path(1, 'vi') == mp3
        assert mp3.read_bytes() == b'old audio' and export.read_bytes() == b'old export'
        for path in (renamed, tmp_path / 'moved.epub'):
            with pytest.raises(ValueError, match='trùng'):
                project.append_volume(path, drafts)
        assert {p.name: p.read_bytes() for p in (root / 'source').iterdir()} == {
            'original.epub': b'first archive', 'volume-0002.epub': b'second archive'}
        assert project.db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_first_import_keeps_identity_through_edits_and_refuses_destructive_series_edit(tmp_path: Path) -> None:
    root = tmp_path / 'series'
    source = tmp_path / 'book.txt'
    source.write_bytes(b'first')
    drafts = [DraftChapter('Chapter', 'Initial')]
    with Project(root, create=True) as project:
        assert not project.volumes()
        project.import_book(source, drafts)
        project.edit_chapters([DraftChapter('Edited', 'Changed')])
        with pytest.raises(ValueError):
            project.import_book(source, drafts)
        with pytest.raises(ValueError, match='trùng'):
            project.append_volume(source, drafts)
        source.write_bytes(b'second')
        assert project.append_volume(source, drafts) == 2
        with pytest.raises(ValueError, match='nhiều tập'):
            project.edit_chapters(drafts)
        assert [(c.volume_id, c.text) for c in project.chapters()] == [(1, 'Changed'), (2, 'Initial')]
        assert (root / 'source' / 'original.txt').read_bytes() == b'first'


def test_append_failure_preserves_sources_and_allows_retry(tmp_path: Path) -> None:
    root = tmp_path / 'series'
    source = tmp_path / 'next.epub'
    source.write_bytes(b'next')
    drafts = [DraftChapter('Two', 'Second')]
    with Project(root, create=True) as project:
        project.edit_chapters([DraftChapter('One', 'First')])
        folder = root / 'source'
        folder.mkdir()
        reserved = folder / 'volume-0002.epub'
        reserved.write_bytes(b'keep me')
        with pytest.raises(FileExistsError):
            project.append_volume(source, drafts)
        assert reserved.read_bytes() == b'keep me'
        reserved.unlink()
        with pytest.raises(ValueError):
            project.append_volume(source, [DraftChapter('Notes', 'Only excluded', False)])
        with project.db:
            project.db.execute('''CREATE TEMP TRIGGER refuse BEFORE INSERT ON chapters
                WHEN NEW.volume_id=2 BEGIN SELECT raise(ABORT,'refused'); END''')
        with pytest.raises(sqlite3.IntegrityError, match='refused'):
            project.append_volume(source, drafts)
        assert list(folder.iterdir()) == []
        assert [v.id for v in project.volumes()] == [1]
        assert [c.text for c in project.chapters()] == ['First']
        project.db.execute('DROP TRIGGER refuse')
        assert project.append_volume(source, drafts) == 2


def test_migrated_digest_survives_missing_source_copy(tmp_path: Path) -> None:
    root = tmp_path / 'series'
    source = tmp_path / 'renamed.txt'
    source.write_bytes(b'first archive')
    drafts = [DraftChapter('One', 'First')]
    with Project(root, create=True) as project:
        project.import_book(source, drafts)
    _downgrade_to_v5(root)
    with Project(root):
        pass
    (root / 'source' / 'original.txt').unlink()
    with Project(root) as project:
        with pytest.raises(ValueError, match='trùng'):
            project.append_volume(source, drafts)
        assert [c.id for c in project.chapters()] == [1]


def test_migration_refuses_ambiguous_original_without_modifying_v5(tmp_path: Path) -> None:
    root = tmp_path / 'series'
    source = tmp_path / 'book.epub'
    source.write_bytes(b'book')
    with Project(root, create=True) as project:
        project.import_book(source, [DraftChapter('One', 'Unmodified')])
    _downgrade_to_v5(root)
    extra = root / 'source' / 'original.txt'
    extra.write_bytes(b'other')
    with pytest.raises(ValueError, match='tệp gốc'):
        Project(root)
    with closing(sqlite3.connect(root / 'project.db')) as db:
        assert db.execute('PRAGMA user_version').fetchone() == (5,)
        assert db.execute('SELECT * FROM chapters').fetchall() == [(1, 'One', 'Unmodified', 1)]
    assert extra.read_bytes() == b'other'
    extra.rename(tmp_path / 'other.txt')
    with Project(root) as reopened:
        assert reopened.chapter_volume(1) == 1


def test_delete_volume_preserves_survivor_rows_and_files(tmp_path: Path) -> None:
    root = tmp_path / 'series'
    first, second = tmp_path / 'first.epub', tmp_path / 'second.epub'
    first.write_bytes(b'first')
    second.write_bytes(b'second')
    drafts = [DraftChapter('Chapter', 'word')]
    with Project(root, create=True) as project:
        project.append_volume(first, drafts)
        project.append_volume(second, drafts)
        db = project.db
        with db:
            for cid in (1, 2):
                project.apply_analysis(cid, 0, 4, [AnalysisSpan(0, 4, 'character', 'Linh')], [], {})
                span = project.spans(cid)[0]
                db.execute('INSERT INTO translations VALUES (?,\'vi\',NULL,\'dịch\',0)', (span.id,))
                db.execute('INSERT INTO scene_results VALUES (?,0,4)', (span.id,))
                db.execute("INSERT INTO facts VALUES (?,0,0,4,'event','claim','direct')", (cid,))
                db.execute("INSERT INTO work VALUES (?,'audio','vi',0,'test','done')", (cid,))
                db.execute("INSERT INTO chapter_runs VALUES (?,'audio','vi','done')", (cid,))
                db.execute("INSERT INTO audio VALUES (?,'vi','test',1)", (cid,))
                db.execute("INSERT INTO reading_pauses VALUES (?,'vi',0,2,'longer')", (cid,))
                db.execute('''INSERT INTO address_rules(version,speaker,target_kind,scope,chapter,start_offset)
                    VALUES ('vi',?,'group','from_marker',?,0)''', (span.character_id, cid))
        for cid in (1, 2):
            project.set_setting(f'volume_summary:{cid}', f'summary {cid}')
            project.set_setting(f'analysis_background:{cid}', f'background {cid}')
            for version in ('vi', 'original'):
                path = project.audio_path(cid, version)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(f'{cid}-{version}'.encode())
        project.set_setting('quick_import_state', 'ready')
        project.set_setting('source_sha256', 'legacy')
        project.set_voice('vi', 'character:1', 'model', 'voice', True)
        chapters, spans, characters = project.chapters(), project.spans(2, 'vi'), project.characters()
        project.delete_volume(1)

    with Project(root) as project:
        assert [v.id for v in project.volumes()] == [2]
        assert project.chapters() == chapters[1:]
        assert project.spans(2, 'vi') == spans
        assert project.characters() == characters
        assert project.voice_assignments('vi', 'model')['character:1'] == ('model', 'voice', True)
        for table in ('facts', 'work', 'chapter_runs', 'audio', 'reading_pauses', 'address_rules'):
            assert project.db.execute(f'SELECT chapter FROM {table}').fetchall() == [(2,)]
        for table in ('translations', 'scene_results'):
            assert project.db.execute(f'SELECT span FROM {table}').fetchall() == [(spans[0].id,)]
        assert project.db.execute('PRAGMA foreign_key_check').fetchall() == []
        assert project.setting('volume_summary:1') == project.setting('analysis_background:1') == ''
        assert project.setting('volume_summary:2') == 'summary 2'
        assert project.setting('analysis_background:2') == 'background 2'
        assert not project.setting('source_sha256') and project.setting('quick_import_state') == 'ready'
        assert not (root / 'source' / 'original.epub').exists()
        assert (root / 'source' / 'volume-0002.epub').read_bytes() == b'second'
        assert first.read_bytes() == b'first'
        for version in ('vi', 'original'):
            assert not project.audio_path(1, version).exists()
            assert project.audio_path(2, version).read_bytes() == f'2-{version}'.encode()


def test_surviving_nonfirst_volume_can_be_edited_deleted_and_replaced(tmp_path: Path) -> None:
    source = tmp_path / 'second.epub'
    source.write_bytes(b'second')
    draft = [DraftChapter('Two', 'Text')]
    with Project(tmp_path / 'series', create=True) as project:
        project.edit_chapters(draft)
        project.append_volume(source, draft)
        project.delete_volume(1)
        project.edit_chapters([DraftChapter('Edited', 'New text')])
        assert [v.id for v in project.volumes()] == [2]
        assert [(c.volume_id, c.text) for c in project.chapters()] == [(2, 'New text')]
        project.set_setting('quick_import_state', 'ready')
        with pytest.raises(ValueError, match='không tồn tại'):
            project.delete_volume(1)
        project.delete_volume(2)
        assert not project.volumes() and not project.chapters() and not project.setting('quick_import_state')
        project.import_book(source, draft)
        assert project.chapters()[0].volume_id == 1
        assert (project.root / 'source' / 'original.epub').read_bytes() == b'second'


@pytest.mark.parametrize('volume,single,series,remove_single,remove_series', [
    (1, 'owned', 'owned', True, True), (2, 'owned', 'owned', False, True),
    (1, 'edited', 'untracked', False, False), (2, 'owned', 'edited', False, False),
])
def test_delete_removes_only_matching_owned_exports(tmp_path: Path, volume: int, single: str, series: str,
                                                   remove_single: bool, remove_series: bool) -> None:
    drafts = [DraftChapter('Chapter', 'Text')]
    with Project(tmp_path / 'series', create=True) as project:
        project.edit_chapters(drafts)
        source = tmp_path / 'two.epub'
        source.write_bytes(b'two')
        project.append_volume(source, drafts)
        exports = [(project.root / 'ban-dich.vi.txt', 'quick_export_sha256', single, remove_single),
                   (project.root / 'ban-dich-bo.vi.txt', 'series_export_sha256', series, remove_series)]
        digest = hashlib.sha256(b'generated').hexdigest()
        for path, key, state, _ in exports:
            path.write_bytes(b'my copy' if state == 'edited' else b'generated')
            if state != 'untracked':
                project.set_setting(key, digest)
        project.delete_volume(volume)
        for path, key, state, removed in exports:
            if removed:
                assert not path.exists() and not project.setting(key)
            else:
                assert path.read_bytes() == (b'my copy' if state == 'edited' else b'generated')
                assert project.setting(key) == ('' if state == 'untracked' else digest)


def test_delete_commit_failure_restores_staged_files_and_settings(tmp_path: Path) -> None:
    source = tmp_path / 'book.txt'
    source.write_bytes(b'book')
    with Project(tmp_path / 'series', create=True) as project:
        project.import_book(source, [DraftChapter('One', 'Text')])
        path = project.audio_path(1, 'vi')
        path.parent.mkdir(parents=True)
        path.write_bytes(b'audio')
        project.set_setting('volume_summary:1', 'unchanged')
        with project.db:
            project.db.execute('CREATE TABLE pinned (v REFERENCES volumes(id) DEFERRABLE INITIALLY DEFERRED)')
            project.db.execute('INSERT INTO pinned VALUES (1)')
        with pytest.raises(sqlite3.IntegrityError):
            project.delete_volume(1)
        assert path.read_bytes() == b'audio'
        assert (project.root / 'source' / 'original.txt').read_bytes() == b'book'
        assert project.chapter_volume(1) == 1 and project.setting('volume_summary:1') == 'unchanged'
        with project.db:
            project.db.execute('DELETE FROM pinned')
        project.delete_volume(1)
        assert not path.exists()


def test_unsafe_source_or_linked_audio_directory_aborts_without_deleting(tmp_path: Path) -> None:
    source = tmp_path / 'book.txt'
    source.write_bytes(b'book')
    with Project(tmp_path / 'series', create=True) as project:
        project.import_book(source, [DraftChapter('One', 'Text')])
        with project.db:
            project.db.execute("UPDATE volumes SET source_path='../book.txt'")
        with pytest.raises(ValueError):
            project.delete_volume(1)
        assert source.read_bytes() == b'book' and project.chapter_volume(1) == 1
        with project.db:
            project.db.execute("UPDATE volumes SET source_path='source/original.txt'")
        audio = project.root / 'audio'
        audio.mkdir()
        outside = tmp_path / '0001.mp3'
        outside.write_bytes(b'external')
        try:
            (audio / 'vi').symlink_to(tmp_path, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f'Directory symlinks unavailable: {exc}')
        with pytest.raises(ValueError):
            project.delete_volume(1)
        assert outside.read_bytes() == b'external' and project.chapter_volume(1) == 1
        assert (project.root / 'source' / 'original.txt').read_bytes() == b'book'


def test_failed_mp3_move_restores_source_and_allows_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / 'book.epub'
    source.write_bytes(b'first')
    with Project(tmp_path / 'series', create=True) as project:
        project.import_book(source, [DraftChapter('One', 'Text')])
        mp3 = project.audio_path(1, 'vi')
        mp3.parent.mkdir(parents=True)
        mp3.write_bytes(b'locked')
        rename = Path.rename

        def refuse_locked(path: Path, dest: Path) -> Path:
            if path == mp3:
                raise PermissionError('locked')
            return rename(path, dest)

        with monkeypatch.context() as patch:
            patch.setattr(Path, 'rename', refuse_locked)
            with pytest.raises(PermissionError, match='locked'):
                project.delete_volume(1)
        assert project.volumes()[0].id == project.chapter_volume(1) == 1
        assert (project.root / 'source' / 'original.epub').read_bytes() == b'first'
        assert mp3.read_bytes() == b'locked'
        project.delete_volume(1)
        assert not project.volumes() and not mp3.exists()


def test_bound_handle_gc_and_exclusive_run_change_guard(tmp_path: Path) -> None:
    import gc
    import json

    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('One', 'Text')])
        bound = project.open_read_only()
        with pytest.raises(ValueError, match='chính'):
            with bound.exclusive_run_change():
                pass
        # Closing the explicit ref or dropping via GC must not wedge owner.close().
        bound.close()
        leaked = project.open_read_only()
        leaked.db.close()
        del leaked
        gc.collect()

        # Verify audio_export_path(..., current=True) works without loading chapter text.
        mp3 = project.audio_path(1, 'vi').with_name('toan-bo.mp3')
        mp3.parent.mkdir(parents=True, exist_ok=True)
        mp3.write_bytes(b'merged')
        stat = mp3.stat()
        with project.script_transaction():
            project.db.execute("INSERT INTO audio VALUES (1, 'vi', 'fp1', 1)")
        project.set_setting('audio_export:vi:all', json.dumps({'chapters': [[1, 'fp1']], 'file': [stat.st_size, stat.st_mtime_ns]}))
        assert project.audio_export_path(1, 'vi', current=True) == mp3
