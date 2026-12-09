import hashlib
import json
from pathlib import Path
import shutil

import pytest

from story_audiobook.projects import legacy_runs, volume_runs
from story_audiobook.pipeline.backend import UncertainError
from story_audiobook.chat.chat_client import ChatConfig
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.legacy_runs import adopted_paths, discover_legacy, import_legacy, import_warnings
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.pipeline.script_pipeline import prepare_chapter, validate_chapter


def old_run(tmp: Path, number: int, *, content: bytes = b'fixture EPUB') -> Path:
    epub = tmp / 'The Book.epub'
    epub.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    root = tmp / (digest[:24] + (f'-run-{number}' if number != 1 else ''))
    who = f'Name {number}'
    with Project(root, create=True) as p:
        text = 'Hello. Bye.'
        p.import_book(epub, [DraftChapter(f'Run {number}', text)])
        p.set_setting('quick_import_state', 'ready')
        p.set_setting('source_sha256', digest)
        p.apply_analysis(1, 0, len(text), [AnalysisSpan(0, 7, 'character', who),
                                          AnalysisSpan(7, len(text), 'character', who)], [], {})
        one, two = p.spans(1)
        p.set_translation(two.id, 'vi', f'Manual {number}')
        with p.db:
            p.db.execute('INSERT INTO translations VALUES (?, ?, ?, NULL, 0)', (one.id, 'vi', f'Generated {number}'))
            p.db.execute("INSERT INTO work VALUES (1,'translate','vi',?,'old fingerprint','done')", (one.id,))
            p.db.execute("INSERT INTO reading_pauses VALUES (1,'vi',?,1,'shorter')", (two.id,))
            p.db.execute("INSERT INTO scene_results VALUES (?,0,6)", (one.id,))
            p.db.execute("INSERT INTO chapter_runs VALUES (1,'scene','','done')")
            p.db.execute("INSERT INTO audio VALUES (1,'vi','fp',1)")
        p.set_voice('vi', f'character:{one.character_id}', 'model', who, True)
        p.set_voice('vi', 'narrator', 'model', f'narrator {number}', True)
        audio = p.audio_path(1, 'vi')
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(f'MP3 {number}'.encode())
    (root / 'ban-dich.vi.txt').write_text(f'Export {number}')
    return root


def snapshot(root: Path) -> dict[Path, bytes]:
    return {file.relative_to(root): file.read_bytes() for file in root.rglob('*') if file.is_file()}


def test_listing_is_provisional_read_only_and_numeric(tmp_path, monkeypatch):
    one, ten, two = [old_run(tmp_path, n) for n in (1, 10, 2)]
    other = old_run(tmp_path, 7, content=b'other bytes')
    ordinary = tmp_path / 'ordinary'
    shutil.copytree(one, ordinary)
    multi = tmp_path / (one.name + '-run-15')
    shutil.copytree(one, multi)
    extra = tmp_path / 'extra.epub'
    extra.write_bytes(b'another book')
    with Project(multi) as p:
        p.append_volume(extra, [DraftChapter('Two', 'Another volume')])
    before = snapshot(one)
    monkeypatch.setattr(hashlib, 'file_digest', lambda *_: pytest.fail('listing read media'))
    groups = discover_legacy([two, other, ordinary, multi, ten, two, one])
    assert {g.paths for g in groups} == {(one, two, ten), (other,)}
    assert {g.title for g in groups} == {'The Book'}
    assert snapshot(one) == before


def test_named_copy_keeps_independent_runs_and_user_selected_main(tmp_path):
    two, ten = old_run(tmp_path, 2), old_run(tmp_path, 10)
    for root, number in ((two, 2), (ten, 10)):
        with Project(root) as p:
            role = f'character:{p.spans(1)[0].character_id}'
            for engine in ('vieneu', 'omnivoice'):
                p.set_voice('vi', role, f'{engine}:local', f'{engine} {number}', False)
                p.set_voice('vi', 'narrator', f'{engine}:local', f'{engine} narrator {number}', True)
    group, = discover_legacy([ten, two])
    before = [snapshot(p) for p in group.paths]
    dest = tmp_path / 'named'
    import_legacy(group, two, dest, 'My Series')
    assert [snapshot(p) for p in group.paths] == before
    assert adopted_paths([two, ten, dest]) == {two, ten}
    assert len(list(dest.rglob('*.epub'))) == 1
    assert (dest / 'ban-dich.vi.txt').read_text() == 'Export 2'
    assert any('ban-dich.vi.txt' in line for line in import_warnings(dest))
    assert any('narrator 10' in line for line in import_warnings(dest))
    report = json.loads((dest / 'legacy-import.json').read_text(encoding='utf-8'))
    assert [(r['original_run'], r['run']) for r in report['runs']] == [(2, 1), (10, 2)]
    with Project(dest) as p:
        assert p.setting('project_title') == 'My Series'
        assert [(r.active, r.main) for r in volume_runs.list_runs(p, 1)] == [(True, True), (False, False)]
        for selected, old in ((1, 2), (2, 10)):
            volume_runs.select_run(p, 1, selected)
            chapter, = p.chapters()
            assert chapter.title == f'Run {old}'
            first, second = p.spans(chapter.id, 'vi')
            assert first.translation == f'Generated {old}' and second.translation == f'Manual {old}'
            assert p.db.execute("SELECT edited FROM translations WHERE span=?", (first.id,)).fetchone() == (None,)
            assert p.db.execute('SELECT name FROM characters WHERE id=?', (first.character_id,)).fetchone() == (f'Name {old}',)
            assert p.voice_assignments('vi', 'model')[f'character:{first.character_id}'] == ('model', f'Name {old}', True)
            assert p.voice_assignments('vi', 'model')['narrator'] == ('model', 'narrator 2', True)
            for engine in ('vieneu', 'omnivoice'):
                saved = p.voice_assignments('vi', engine)
                assert saved[f'character:{first.character_id}'] == (f'{engine}:local', f'{engine} {old}', False)
                assert saved['narrator'] == (f'{engine}:local', f'{engine} narrator 2', True)
            assert p.audio_path(chapter.id, 'vi').read_bytes() == f'MP3 {old}'.encode()
            assert p.db.execute('SELECT unit FROM reading_pauses WHERE chapter=?', (chapter.id,)).fetchone() == (second.id,)
            assert p.status(chapter.id, 'scene', '') == 'done'
            validate_chapter(p, chapter.id, 'vi')
        assert not p.db.execute('PRAGMA foreign_key_check').fetchall()
        p.delete_volume(1)
    assert not adopted_paths([dest])


def test_uncertain_checkpoint_blocks_after_id_remap(tmp_path):
    from story_audiobook.pipeline.voice_selection import has_uncertain_voice

    first, second = old_run(tmp_path, 1), old_run(tmp_path, 9)
    with Project(second) as p:
        p.set_setting('voice_work:vi', '{"state":"uncertain","fingerprint":"old voice request"}')
        with p.db:
            p.db.execute("UPDATE work SET state='uncertain'")
    g, = discover_legacy([first, second])
    dest = tmp_path / 'named'
    import_legacy(g, second, dest, 'T')
    with Project(dest) as p:
        chapter, = p.chapters()
        assert chapter.title == 'Run 9'
        assert volume_runs.list_runs(p, 1)[1].main
        one, _ = p.spans(chapter.id, 'vi')
        assert p.db.execute("SELECT unit FROM work WHERE chapter=? AND kind='translate'", (chapter.id,)).fetchone() == (one.id,)
        assert has_uncertain_voice(p, 'vi', 1)
        class Offline:
            config = ChatConfig('http://127.0.0.1/v1', 'fixture')

            def complete(self, *args, **kwargs):
                pytest.fail('uncertain request resent')
        p.allow_endpoint(Offline.config.base_url)
        with pytest.raises(UncertainError):
            prepare_chapter(p, chapter, Offline())
        volume_runs.select_run(p, 1, 1)
        assert not has_uncertain_voice(p, 'vi', 1)


def test_refuses_busy_stale_tampered_and_existing_destinations(tmp_path):
    root = old_run(tmp_path, 10)
    g, = discover_legacy([root])
    dest = tmp_path / 'new'
    with Project(root):
        with pytest.raises(ValueError, match='Đóng'):
            import_legacy(g, root, dest, 'T')
    with pytest.raises(ValueError):
        import_legacy(g, tmp_path, dest, 'T')
    with Project(root) as p:
        p.set_setting('updated', 'true')
    with pytest.raises(ValueError, match='thay đổi'):
        import_legacy(g, root, dest, 'T')
    epub = root / 'source/original.epub'
    epub.write_bytes(b'already tampered')
    g, = discover_legacy([root])
    with pytest.raises(ValueError, match='SHA-256'):
        import_legacy(g, root, dest, 'T')
    assert not dest.exists()
    dest.mkdir()
    with pytest.raises(FileExistsError):
        import_legacy(g, root, dest, 'T')
    assert dest.is_dir()


def test_corruption_during_copy_does_not_publish(tmp_path, monkeypatch):
    root = old_run(tmp_path, 5)
    g, = discover_legacy([root])
    audio = root / 'audio/vi/0001.mp3'
    copy = shutil.copyfile
    def concurrent_change(src, dst, **kwargs):
        result = copy(src, dst, **kwargs)
        if src == audio:
            audio.write_bytes(b'changed outside the app')
        return result
    monkeypatch.setattr(shutil, 'copyfile', concurrent_change)
    with pytest.raises(ValueError, match='thay đổi'):
        import_legacy(g, root, tmp_path / 'new', 'T')
    assert not (tmp_path / 'new').exists() and not list(tmp_path.glob('.legacy-import-*'))


def test_never_adopts_on_publish_collision(tmp_path, monkeypatch):
    root = old_run(tmp_path, 5)
    g, = discover_legacy([root])
    dest = tmp_path / 'occupied'
    publish = legacy_runs._publish
    def race(stage, path):
        path.mkdir()
        publish(stage, path)
    monkeypatch.setattr(legacy_runs, '_publish', race)
    with pytest.raises(OSError):
        import_legacy(g, root, dest, 'T')
    assert list(dest.iterdir()) == [] and not adopted_paths([dest])


def test_same_prefix_different_recorded_full_digest_never_groups(tmp_path):
    a, b = old_run(tmp_path, 1), old_run(tmp_path, 2)
    digest = a.name + '0' * 40
    with Project(b) as p:
        p.set_setting('source_sha256', digest)
        with p.db:
            p.db.execute('UPDATE volumes SET source_sha256=?', (digest,))
    assert {g.paths for g in discover_legacy([a, b])} == {(a,), (b,)}


def test_pre_volume_project_imports_without_migrating_original(tmp_path):
    from test_series_store import _downgrade_to_v5

    root = old_run(tmp_path, 17)
    _downgrade_to_v5(root)
    before = snapshot(root)
    group, = discover_legacy([root])
    dest = tmp_path / 'named'
    import_legacy(group, root, dest, 'Archive')
    assert snapshot(root) == before
    assert adopted_paths([dest]) == {root}
    with Project(dest) as project:
        chapter, = project.chapters()
        assert chapter.title == 'Run 17'
        assert project.spans(chapter.id, 'vi')[1].translation == 'Manual 17'
        assert project.voice_assignments('vi', 'model') == {
            f'character:{project.spans(chapter.id)[0].character_id}': ('model', 'Name 17', True),
            'narrator': ('model', 'narrator 17', True),
        }
    with Project(root) as original:
        original.set_setting('later_edit', 'retain')
    assert not adopted_paths([dest])


def _web_service(library: Path):
    from story_audiobook.web import WebService
    from test_web import _FakeMachine

    return WebService(
        library,
        machine=_FakeMachine(),
        get_secret_fn=lambda _u: '',
        set_secret_fn=lambda _u, _v: None,
        installed_tts_fn=lambda _e: {},
        which_fn=lambda _c: None,
    )


def _make_merged_only(root: Path, payload: bytes) -> Path:
    from story_audiobook.pipeline.backend import Runner

    with Project(root) as p:
        ch = p.chapters()[0]
        audio = p.audio_path(ch.id, 'vi')
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(payload)
        with p.script_transaction():
            p.db.execute("INSERT OR REPLACE INTO audio VALUES (?,'vi','fp-merged',1)", (ch.id,))

        def combine(files: list[Path], output: Path) -> None:
            output.write_bytes(b''.join(f.read_bytes() for f in files))

        Runner(p).merge_audio([ch], 'vi', 1, lambda _: None, merge=combine)
        playable = p.audio_current_path(ch.id, 'vi')
        assert playable is not None and playable.name == 'tap-0001.mp3'
        assert not p.audio_path(ch.id, 'vi').exists()
        return playable


def test_legacy_import_preserves_merged_only_audio_for_main_run_and_remapped_ids(tmp_path):
    # Case 1: Single legacy run with merged-only tap-0001.mp3
    lib_single = tmp_path / 'single'
    lib_single.mkdir()
    source = old_run(lib_single, 1)
    old_playable = _make_merged_only(source, b'ID3-local-legacy-audio')
    before = snapshot(source)

    group, = discover_legacy([source])
    dest = lib_single / 'adopted'
    import_legacy(group, source, dest, 'Collection')

    assert snapshot(source) == before
    assert old_playable.exists()
    assert import_warnings(dest) == []
    with Project(dest) as p:
        ch, = p.chapters()
        adopted_playable = p.audio_current_path(ch.id, 'vi')
        assert adopted_playable is not None and adopted_playable.name == 'tap-0001.mp3'
        assert adopted_playable.read_bytes() == b'ID3-local-legacy-audio'

    svc = _web_service(lib_single)
    try:
        listed = svc.list_projects()
        assert [item['id'] for item in listed] == ['adopted']
        assert listed[0]['current_audio_chapters'] == 1
        detail = svc.get_project_detail('adopted')
        assert detail['merged_audio']['available'] is True
        with svc.open_merged_audio_stream('adopted', volume_id=1) as stream:
            assert stream.handle.read() == b'ID3-local-legacy-audio'
    finally:
        svc.close()

    # Case 2: Multi-run group where Run 2 is selected as main (chapter ID remaps 1 -> 2) with merged-only audio
    lib_multi = tmp_path / 'multi'
    lib_multi.mkdir()
    run1, run2 = old_run(lib_multi, 1), old_run(lib_multi, 2)
    _make_merged_only(run2, b'ID3-run2-merged-main')
    group2, = discover_legacy([run1, run2])
    dest2 = lib_multi / 'adopted-multi'
    import_legacy(group2, run2, dest2, 'Multi Merged')
    with Project(dest2) as p:
        ch, = p.chapters()
        assert ch.id == 2
        adopted_playable = p.audio_current_path(ch.id, 'vi')
        assert adopted_playable is not None and adopted_playable.name == 'tap-0001.mp3'
        assert adopted_playable.read_bytes() == b'ID3-run2-merged-main'


def test_legacy_import_refuses_non_main_merged_only_audio_without_hiding_original(tmp_path):
    lib = tmp_path / 'non_main_merged'
    lib.mkdir()
    run1, run2 = old_run(lib, 1), old_run(lib, 2)
    _make_merged_only(run2, b'ID3-run2-only-playable')
    before1, before2 = snapshot(run1), snapshot(run2)

    group, = discover_legacy([run1, run2])
    dest = lib / 'adopted'
    with pytest.raises(ValueError, match='audio gộp'):
        import_legacy(group, run1, dest, 'Collection')

    assert not dest.exists()
    assert snapshot(run1) == before1 and snapshot(run2) == before2
    svc = _web_service(lib)
    try:
        assert {item['id'] for item in svc.list_projects()} == {run1.name, run2.name}
    finally:
        svc.close()


def test_legacy_import_refuses_nested_project_runs_and_keeps_original_visible(tmp_path):
    from story_audiobook.projects import project_runs

    lib = tmp_path / 'nested'
    lib.mkdir()
    source = old_run(lib, 1)
    # Capture LegacyGroup before adding nested project run to test direct import_legacy refusal too.
    pre_group, = discover_legacy([source])

    with Project(source) as p:
        project_runs.new_run(p)
        ch = p.chapters()[0]
        with p.script_transaction():
            p.apply_analysis(
                ch.id,
                0,
                len(ch.text),
                [AnalysisSpan(0, len(ch.text), 'narrator', '')],
                [],
                {},
            )
        p.set_translation(p.spans(ch.id)[0].id, 'vi', 'Other version manual edit')

    assert discover_legacy([source]) == []

    dest = lib / 'adopted'
    with pytest.raises(ValueError, match=r'\.project-runs'):
        import_legacy(pre_group, source, dest, 'Collection')
    assert not dest.exists()

    svc = _web_service(lib)
    try:
        assert [item['id'] for item in svc.list_projects()] == [source.name]
    finally:
        svc.close()

    with Project(source) as p:
        assert p.spans(p.chapters()[0].id, 'vi')[0].translation == 'Other version manual edit'

    # Also verify that if a previously adopted legacy root later gains a nested .project-runs version,
    # adopted_paths() stops hiding it so Studio keeps it visible.
    lib_later = tmp_path / 'later_nested'
    lib_later.mkdir()
    orig = old_run(lib_later, 1)
    grp, = discover_legacy([orig])
    adopted_dest = lib_later / 'adopted'
    import_legacy(grp, orig, adopted_dest, 'Adopted')
    assert adopted_paths([orig, adopted_dest]) == {orig}

    with Project(orig) as p:
        project_runs.new_run(p)
        ch = p.chapters()[0]
        with p.script_transaction():
            p.apply_analysis(ch.id, 0, len(ch.text), [AnalysisSpan(0, len(ch.text), 'narrator', '')], [], {})
        p.set_translation(p.spans(ch.id)[0].id, 'vi', 'Later nested edit')

    assert adopted_paths([orig, adopted_dest]) == set()
    svc2 = _web_service(lib_later)
    try:
        assert {item['id'] for item in svc2.list_projects()} == {orig.name, adopted_dest.name}
    finally:
        svc2.close()
