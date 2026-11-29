import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from story_audiobook.address_rules import list_address_rules, resolve_address_rule, scan_listener_pairs, upsert_address_rule
from story_audiobook.backend import Runner
from story_audiobook.importers import DraftChapter
from story_audiobook.legacy_runs import adopted_paths, discover_legacy, import_legacy
from story_audiobook.series_context import refresh_volume_summary, volume_summary
from story_audiobook.store import AnalysisSpan, Project, StoryFact
from story_audiobook.volume_runs import add_import_run, delete_run, list_runs, new_run, select_run, set_main

from test_legacy_runs import old_run, snapshot


# Older migration fixtures construct their input by downgrading a freshly populated database.
V8_TO_V7 = '''
    CREATE TABLE voices_v7 (version TEXT NOT NULL, role TEXT NOT NULL, model TEXT NOT NULL,
        voice TEXT NOT NULL, locked INTEGER NOT NULL, PRIMARY KEY(version,role));
    INSERT INTO voices_v7(version,role,model,voice,locked) SELECT version,role,model,voice,locked FROM voices;
    DROP TABLE voices;
    ALTER TABLE voices_v7 RENAME TO voices;
    PRAGMA user_version=7;
'''

V8_TO_V6 = V8_TO_V7 + '''
    DROP VIEW active_chapters;
    DROP TRIGGER start_initial_run;
    CREATE TABLE chapters_v6 (id INTEGER PRIMARY KEY, title TEXT NOT NULL, text TEXT NOT NULL,
        included INTEGER NOT NULL, volume_id INTEGER NOT NULL DEFAULT 1 REFERENCES volumes(id));
    INSERT INTO chapters_v6 SELECT id,title,text,included,volume_id FROM chapters;
    DROP TABLE chapters;
    ALTER TABLE chapters_v6 RENAME TO chapters;
    CREATE INDEX chapters_by_volume ON chapters(volume_id);
    DROP TABLE volume_runs;
    PRAGMA user_version=6;
'''


def _record(p: Project, cid: int, value: str) -> int:
    with p.db:
        p.apply_analysis(cid, 0, 4, [AnalysisSpan(0, 4, 'character', 'Kim', 'group')],
                         [StoryFact(0, 4, 'diễn biến', value, 'explicit')], {})
        span, = p.spans(cid)
        p.db.execute("INSERT INTO chapter_runs VALUES (?,'analyze','','done')", (cid,))
        p.db.execute("INSERT INTO work VALUES (?,'translate','vi',?,'signature','uncertain')", (cid, span.id))
    p.set_translation(span.id, 'vi', value)
    with p.db:
        p.replace_reading_pauses(cid, 'vi', span.id, {1: 'longer'})
        p.db.execute("INSERT INTO audio VALUES (?,'vi',?,1)", (cid, value))
    audio = p.audio_path(cid, 'vi')
    audio.parent.mkdir(exist_ok=True, parents=True)
    audio.write_bytes(value.encode())
    return span.id


def test_switch_preserves_each_run_and_unrelated_volume_across_reopen(tmp_path: Path) -> None:
    root = tmp_path / 'book'
    with Project(root, create=True) as p:
        p.edit_chapters([DraftChapter('One', 'text'), DraftChapter('Note', 'note', False)])
        other = tmp_path / 'two.txt'
        other.write_bytes(b'two')
        p.append_volume(other, [DraftChapter('Two', 'next')])
        original, note, survivor = p.chapters()
        sid = _record(p, original.id, 'run one')
        _record(p, survivor.id, 'survivor')
        assert 'run one' in refresh_volume_summary(p, 1)
        initial, = list_runs(p, 1)
        assert initial.active and initial.main and initial.number == 1 and initial.created
        new_run(p, 1)
        trial, trial_note, same = p.chapters()
        assert same == survivor and p.status(same.id, 'translate', 'vi') == 'uncertain'
        assert trial.id > survivor.id and trial_note.id > trial.id
        assert [trial.title, trial_note.title] == [original.title, note.title]
        assert trial.text == original.text and not trial_note.included
        assert not p.spans(trial.id) and p.status(trial.id, 'translate', 'vi') == 'pending'
        assert not p.audio_path(trial.id, 'vi').exists()
        assert volume_summary(p, 1) == p.setting('volume_summary:1') == ''
        assert [f[2] for f in p.facts()] == ['survivor']
        assert [(r.active, r.main) for r in list_runs(p, 1)] == [(False, True), (True, False)]
        trial_sid = _record(p, trial.id, 'alternate')
        export = tmp_path / 'selected.txt'
        Runner(p).export_translation('vi', export)
        assert export.read_text(encoding='utf-8') == 'One\n\nalternate\n\nTwo\n\nsurvivor\n'
        with pytest.raises(ValueError, match='lượt chạy'):
            Runner(p).analyze_chapters([original], None)
        assert trial_sid != sid and 'alternate' in volume_summary(p, 1)
        with p.open_read_only() as reader:
            assert reader.chapters() == p.chapters()
            assert [f[2] for f in reader.facts()] == ['alternate', 'survivor']
        select_run(p, 1, 1)
        set_main(p, 1, 2)

    with Project(root) as p:
        assert p.chapters() == [original, note, survivor]
        assert [(r.active, r.main) for r in list_runs(p, 1)] == [(True, False), (False, True)]
        for number, cid, span_id, value in [(1, original.id, sid, 'run one'), (2, trial.id, trial_sid, 'alternate')]:
            select_run(p, 1, number)
            assert p.spans(cid, 'vi')[0].translation == value
            assert p.reading_pauses(cid, 'vi') == {(span_id, 1): 'longer'}
            assert p.status(cid, 'translate', 'vi') == 'uncertain'
            assert p.audio_current(cid, 'vi') and p.audio_path(cid, 'vi').read_bytes() == value.encode()
            assert [fact[2] for fact in p.facts()] == [value, 'survivor']
            assert value in volume_summary(p, 1)
        p.set_setting('quick_run_volume', '1')
        for chapter in (trial, original, survivor):
            p.set_setting(f'quick_voice_approved:{chapter.id}', '1')
        p.delete_volume(1)
        assert not p.setting('quick_run_volume')
        assert not any(p.setting(f'quick_voice_approved:{c.id}') for c in (trial, original))
        assert p.setting(f'quick_voice_approved:{survivor.id}') == '1'
        assert not list_runs(p, 1) and p.chapters() == [survivor]
        assert not any(p.audio_path(c.id, 'vi').exists() for c in (trial, original))
        assert p.audio_current(survivor.id, 'vi') and p.db.execute('PRAGMA foreign_key_check').fetchall() == []
        new_run(p, 2)
        assert p.chapters()[0].id > trial_note.id


def test_marker_follows_story_order_and_inactive_rules_do_not_apply(tmp_path: Path) -> None:
    with Project(tmp_path / 'series', create=True) as p:
        p.edit_chapters([DraftChapter('One', 'text')])
        other = tmp_path / 'two.txt'
        other.write_bytes(b'two')
        p.append_volume(other, [DraftChapter('Two', 'more')])
        _record(p, 1, 'first')
        _record(p, 2, 'second')
        char = p.spans(1)[0].character_id
        old_rule = upsert_address_rule(p, 'vi', char, 'group', None, 'from_marker', chapter_id=1,
                                       start_offset=0, self_term='old')
        new_run(p, 1)
        first = p.chapters()[0]
        assert list_address_rules(p) == []
        assert scan_listener_pairs(p)[0].count == 1
        rule = upsert_address_rule(p, 'vi', char, 'group', None, 'from_marker', chapter_id=first.id,
                                   start_offset=0, self_term='new')
        assert resolve_address_rule(p, 'vi', char, 'group', None, 2, 0, 4) == rule
        select_run(p, 1, 1)
        assert list_address_rules(p) == [old_rule]
        assert resolve_address_rule(p, 'vi', char, 'group', None, 2, 0, 4) == old_rule


def test_failed_switch_restores_exports_recap_and_selection(tmp_path: Path) -> None:
    with Project(tmp_path, create=True) as p:
        p.edit_chapters([DraftChapter('One', 'text')])
        digest = hashlib.sha256(b'machine').hexdigest()
        owned = p.root / 'ban-dich.vi.txt'
        edited = p.root / 'ban-dich-bo.vi.txt'
        owned.write_bytes(b'machine')
        edited.write_bytes(b'my edit')
        p.set_setting('quick_export_sha256', digest)
        p.set_setting('series_export_sha256', digest)
        p.set_setting('volume_summary:1', 'keep')
        with p.db:
            p.db.execute('CREATE TABLE pin (id REFERENCES volumes(id) DEFERRABLE INITIALLY DEFERRED)')
            p.db.execute('''CREATE TEMP TRIGGER refuse AFTER UPDATE OF active ON volume_runs
                BEGIN INSERT INTO pin VALUES (-1); END''')
        with pytest.raises(sqlite3.IntegrityError):
            new_run(p, 1)
        assert owned.read_bytes() == b'machine' and p.setting('quick_export_sha256') == digest
        assert p.setting('volume_summary:1') == 'keep' and edited.read_bytes() == b'my edit'
        assert len(list_runs(p, 1)) == 1 and p.chapters()[0].id == 1
        p.db.execute('DROP TRIGGER refuse')
        with pytest.raises(ValueError):
            select_run(p, 1, 99)
        new_run(p, 1)
        assert not owned.exists() and not p.setting('quick_export_sha256')
        assert edited.read_bytes() == b'my edit' and not p.setting('volume_summary:1')


def test_v6_migration_and_import_resplit_do_not_reuse_ids(tmp_path: Path) -> None:
    with Project(tmp_path, create=True) as p:
        p.edit_chapters([DraftChapter('Old', 'text')])
        _record(p, 1, 'legacy')
    with closing(sqlite3.connect(tmp_path / 'project.db')) as db:
        db.executescript(V8_TO_V6)
    with Project(tmp_path) as p:
        first = p.chapters()[0]
        assert list_runs(p, 1)[0].number == 1 and p.spans(1, 'vi')[0].translation == 'legacy'
        with p.db:
            p.db.execute('BEGIN')
            number, ids = add_import_run(p, 1, [DraftChapter('Imported', 'copy')], created='2020-07-01')
        assert number == 2 and len(ids) == 1 and p.chapters() == [first]
        assert list_runs(p, 1)[1].created == '2020-07-01'
        select_run(p, 1, number)
        assert p.chapters()[0].id == ids[0]
        p.edit_chapters([DraftChapter('Revised', 'more')])
        assert p.chapters()[0].id > ids[0]
        select_run(p, 1, 1)
        assert p.chapters() == [first] and p.audio_current(first.id, 'vi')


def test_delete_refuses_missing_main_and_last_run(tmp_path: Path) -> None:
    with Project(tmp_path, create=True) as p:
        p.edit_chapters([DraftChapter('Only', 'text')])
        chapter, = p.chapters()
        with pytest.raises(ValueError):
            delete_run(p, 1, 1)
        new_run(p, 1)
        before = list_runs(p, 1), p.chapters()
        for volume, number in ((1, 1), (1, 99), (99, 2)):
            with pytest.raises(ValueError):
                delete_run(p, volume, number)
            assert (list_runs(p, 1), p.chapters()) == before
        select_run(p, 1, 1)
        assert p.chapters() == [chapter]


@pytest.mark.parametrize('active', [True, False])
def test_delete_removes_only_selected_run(tmp_path: Path, active: bool) -> None:
    root = tmp_path / 'book'
    with Project(root, create=True) as p:
        p.edit_chapters([DraftChapter('One', 'text')])
        source = tmp_path / 'two.epub'
        source.write_bytes(b'source')
        p.append_volume(source, [DraftChapter('Two', 'more')])
        new_run(p, 1)
        other, first = p.chapters()
        _record(p, other.id, 'other volume')
        _record(p, first.id, 'first run')
        new_run(p, 2)
        main = p.chapters()[1]
        _record(p, main.id, 'main run')
        set_main(p, 2, 2)
        new_run(p, 2)
        target = p.chapters()[1]
        _record(p, target.id, 'delete me')
        extra_mp3 = p.audio_path(target.id, 'original')
        extra_mp3.parent.mkdir(parents=True)
        extra_mp3.write_bytes(b'original audio')
        for cid in (first.id, main.id, target.id):
            p.set_setting(f'analysis_background:{cid}', 'context')
            p.set_setting(f'quick_voice_approved:{cid}', '1')
        p.set_voice('vi', 'narrator', 'model', 'shared', True)
        if not active:
            select_run(p, 2, 1)
        others = list_runs(p, 1)
        p.set_setting('volume_summary:2', 'current')
        p.set_setting('volume_summary:1', 'other')
        export = root / 'ban-dich-bo.vi.txt'
        export.write_bytes(b'current')
        p.set_setting('series_export_sha256', hashlib.sha256(b'current').hexdigest())
        delete_run(p, 2, 3)

    with Project(root) as p:
        assert p.chapters() == [other, main if active else first]
        assert list_runs(p, 1) == others
        assert [(r.number, r.main) for r in list_runs(p, 2)] == [(1, False), (2, True)]
        assert (root / 'source' / 'volume-0002.epub').read_bytes() == source.read_bytes() == b'source'
        assert p.voice_assignments('vi', 'model')['narrator'] == ('model', 'shared', True)
        assert p.setting('volume_summary:1') == 'other'
        assert p.setting('volume_summary:2') == ('' if active else 'current')
        if active:
            assert not export.exists() and not p.setting('series_export_sha256')
        else:
            assert export.read_bytes() == b'current' and p.setting('series_export_sha256')
        assert not p.audio_path(target.id, 'vi').exists() and not extra_mp3.exists()
        assert not p.setting(f'analysis_background:{target.id}') and not p.setting(f'quick_voice_approved:{target.id}')
        for chapter, value in ((first, 'first run'), (main, 'main run'), (other, 'other volume')):
            assert p.spans(chapter.id, 'vi')[0].translation == value
            assert p.audio_path(chapter.id, 'vi').read_bytes() == value.encode()
        assert p.setting(f'analysis_background:{main.id}') == 'context'
        assert p.setting(f'quick_voice_approved:{first.id}') == '1'
        with pytest.raises(ValueError):
            p.chapter_volume(target.id)
        assert not p.db.execute('PRAGMA foreign_key_check').fetchall()
        new_run(p, 2)
        assert list_runs(p, 2)[-1].number == 4


def test_delete_legacy_run_rolls_back_then_releases_only_its_origin(tmp_path: Path) -> None:
    one, two = (old_run(tmp_path, n) for n in (1, 2))
    with Project(one) as p:
        new_run(p, 1)
        delete_run(p, 1, 2)
    group, = discover_legacy([one, two])
    root = tmp_path / 'merged'
    import_legacy(group, one, root, 'Merged')
    originals = [snapshot(one), snapshot(two)]
    with Project(root) as p:
        select_run(p, 1, 2)
        runs = list_runs(p, 1)
        chapter, = p.chapters()
        spans = p.spans(chapter.id, 'vi')
        p.set_setting('volume_summary:1', 'trial')
        export = root / 'ban-dich.vi.txt'
        export.write_bytes(b'trial')
        digest = hashlib.sha256(b'trial').hexdigest()
        p.set_setting('quick_export_sha256', digest)
        with p.db:
            p.db.execute('CREATE TABLE pin (chapter REFERENCES chapters(id) DEFERRABLE INITIALLY DEFERRED)')
            p.db.execute('INSERT INTO pin VALUES (?)', (chapter.id,))
        with pytest.raises(sqlite3.IntegrityError):
            delete_run(p, 1, 2)
        assert list_runs(p, 1) == runs and p.chapters() == [chapter]
        assert p.spans(chapter.id, 'vi') == spans
        assert p.audio_path(chapter.id, 'vi').read_bytes() == b'MP3 2'
        assert export.read_bytes() == b'trial' and p.setting('quick_export_sha256') == digest
        assert p.setting('volume_summary:1') == 'trial'
        assert adopted_paths([root]) == {one, two}
        assert not (root / '.volume-delete').exists()
        with p.db:
            p.db.execute('DELETE FROM pin')
        delete_run(p, 1, 2)
        with p.db:
            p.db.execute('BEGIN')
            new_number, _ = add_import_run(p, 1, [DraftChapter('Fresh', 'text')])
        assert new_number == 3 and p.chapters()[0].title == 'Run 1'
        assert (root / 'source' / 'original.epub').read_bytes() == b'fixture EPUB'
    assert adopted_paths([root]) == {one}
    assert [snapshot(one), snapshot(two)] == originals
