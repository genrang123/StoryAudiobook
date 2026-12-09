import json

import pytest

from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import add_alias, internal_id, register_character, registry
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.projects.volume_state import capture, reset_volume


def _book(tmp_path):
    project = Project(tmp_path / 'book', create=True)
    for index in (1, 2):
        source = tmp_path / f'{index}.epub'
        source.write_text(str(index), encoding='utf-8')
        project.append_volume(source, [DraftChapter(f'Chapter {index}', 'Alice spoke.')])
    return project


def _result(project, chapter, identity, text):
    with project.db:
        project.apply_analysis(chapter.id, 0, len(chapter.text),
                               [AnalysisSpan(0, len(chapter.text), 'character', identity)], [], {})
    span, = project.spans(chapter.id)
    project.set_translation(span.id, 'vi', text)
    path = project.audio_path(chapter.id, 'vi')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    with project.db:
        project.db.execute("INSERT INTO audio VALUES (?,'vi','audio',1)", (chapter.id,))
        project.db.execute("INSERT INTO chapter_runs VALUES (?,'translate','vi','done')", (chapter.id,))
    return span.id, path


def test_reset_second_epub_keeps_first_results_and_reverts_only_second_registry_changes(tmp_path):
    with _book(tmp_path) as project:
        first, second = project.chapters()
        with capture(project, first.volume_id):
            alice = register_character(project, 'Alice')
            project.set_voice('vi', f'character:{internal_id(project, alice)}', 'engine:model', 'first', True)
        first_span, first_audio = _result(project, first, alice, 'Bản một sửa tay.')
        with capture(project, second.volume_id):
            add_alias(project, alice, 'Alice-chan')
            register_character(project, 'Alice', gender='female', traits='Added in second')
            bob = register_character(project, 'Bob')
            project.set_voice('vi', f'character:{internal_id(project, bob)}', 'engine:model', 'second', False)
        _, second_audio = _result(project, second, bob, 'Bản hai sửa tay.')
        reset_volume(project, second.volume_id)
        assert [c.text for c in project.chapters()] == ['Alice spoke.', 'Alice spoke.']
        assert project.spans(first.id, 'vi')[0].id == first_span
        assert project.spans(first.id, 'vi')[0].translation == 'Bản một sửa tay.'
        assert first_audio.read_bytes() == 'Bản một sửa tay.'.encode()
        assert not second_audio.exists() and not project.spans(second.id, 'vi')
        remaining, = registry(project)
        assert (remaining['id'], remaining['canonical_name'], remaining['aliases'],
                remaining['gender'], remaining['traits']) == (alice, 'Alice', [], 'unknown', '')
        assert len(project.voice_assignments('vi', 'engine')) == 1
        assert project.status(first.id, 'translate', 'vi') == 'done'
        assert project.status(second.id, 'translate', 'vi') == 'pending'
        with capture(project, second.volume_id):
            register_character(project, 'Bob')
        reset_volume(project, second.volume_id)
        assert [r['canonical_name'] for r in registry(project)] == ['Alice']


def test_reset_first_epub_discards_its_own_generated_state(tmp_path):
    with _book(tmp_path) as project:
        chapter = project.chapters()[0]
        with capture(project, chapter.volume_id):
            alice = register_character(project, 'Alice')
        _result(project, chapter, alice, 'Đã dịch.')
        reset_volume(project, chapter.volume_id)
        assert registry(project) == []
        assert project.spans(chapter.id, 'vi') == []
        assert project.chapters()[0].text == chapter.text


def test_legacy_reset_keeps_previous_epub_registry_and_removes_duplicate_current_profiles(tmp_path):
    with _book(tmp_path) as project:
        first, second = project.chapters()
        with project.db:
            alice = register_character(project, 'Alice')
            bob = register_character(project, 'Bob')
            scan = {'new_or_updated_characters': [{'id': alice, 'canonical_name': 'Alice',
                    'aliases': [], 'gender': 'unknown', 'traits': ''}], 'chapter_povs': []}
            project.db.execute("INSERT INTO volume_prescans VALUES (?,1,'scan','done',?)",
                               (first.volume_id, json.dumps(scan)))
            project.db.execute("INSERT INTO volume_prescans VALUES (?,1,'scan','done',?)",
                               (second.volume_id, json.dumps({'new_or_updated_characters': [
                                   *scan['new_or_updated_characters'], {'id': bob}]})))
            add_alias(project, alice, 'Second-only')
        _result(project, first, alice, 'Một.')
        _result(project, second, bob, 'Hai.')
        reset_volume(project, second.volume_id)
        assert [r['canonical_name'] for r in registry(project)] == ['Alice']
        assert registry(project)[0]['aliases'] == []
        assert project.spans(first.id, 'vi')[0].translation == 'Một.'


def test_failed_reset_rolls_back_rows_and_files(tmp_path, monkeypatch):
    with _book(tmp_path) as project:
        chapter = project.chapters()[0]
        with capture(project, chapter.volume_id):
            alice = register_character(project, 'Alice')
        _, audio = _result(project, chapter, alice, 'Kept.')
        from story_audiobook.projects import volume_state
        monkeypatch.setattr(volume_state, '_restore', lambda *_: (_ for _ in ()).throw(RuntimeError('rollback')))
        with pytest.raises(RuntimeError, match='rollback'):
            reset_volume(project, chapter.volume_id)
        assert audio.read_bytes() == b'Kept.'
        assert project.spans(chapter.id, 'vi')[0].translation == 'Kept.'
        assert registry(project)[0]['id'] == alice


def test_reset_creator_keeps_character_and_canonical_alias_used_by_another_epub(tmp_path):
    from story_audiobook.projects.registry import resolve_id

    with _book(tmp_path) as project:
        first, second = project.chapters()
        with capture(project, first.volume_id):
            alice = register_character(project, 'Alice')
            project.set_voice('vi', f'character:{internal_id(project, alice)}', 'engine:model', 'shared', False)
        _result(project, first, alice, 'First.')
        _result(project, second, alice, 'Second.')
        reset_volume(project, first.volume_id)
        assert resolve_id(project, 'Alice') == alice
        assert project.spans(second.id, 'vi')[0].translation == 'Second.'
        assert project.voice_assignments('vi', 'engine')[f'character:{internal_id(project, alice)}'][1] == 'shared'


def test_reset_volume_preserves_inactive_volume_runs_edits_audio_and_uncertain_receipts(tmp_path):
    from story_audiobook.projects import volume_runs

    with _book(tmp_path) as project:
        # Run 1 (will become inactive) in volume 1
        ch1 = project.chapters()[0]
        with capture(project, 1):
            alice = register_character(project, 'Alice')
        span1, audio1 = _result(project, ch1, alice, 'User edit 1')
        with project.script_transaction():
            project.db.execute("INSERT INTO work VALUES (?,'script','vi',0,'fp1','uncertain')", (ch1.id,))
            project.db.execute(
                "INSERT INTO volume_prescans VALUES (1,1,'scan1','done',?)",
                (json.dumps({'new_or_updated_characters': [{'id': alice, 'canonical_name': 'Alice',
                                                            'aliases': [], 'gender': 'unknown', 'traits': ''}],
                             'chapter_povs': []}),),
            )
        # Merged export owned exclusively by Run 1
        tap1 = project.output_root / 'audio' / 'vi' / 'tap-0001.mp3'
        tap1.write_bytes(b'run1-merged-audio')
        tap1_stat = tap1.stat()
        run1_export_receipt = json.dumps({'chapters': [[ch1.id, 'audio']], 'file': [tap1_stat.st_size, tap1_stat.st_mtime_ns]})
        project.set_setting('audio_export:vi:1', run1_export_receipt)
        project.set_setting(f'quick_voice_approved:{ch1.id}', '1')

        # Run 2 (active) in volume 1
        volume_runs.new_run(project, 1)
        ch2 = [c for c in project.chapters() if c.volume_id == 1][0]
        assert ch2.id != ch1.id
        with capture(project, 1):
            bob = register_character(project, 'Bob')
        _, audio2 = _result(project, ch2, bob, 'User edit 2')
        project.set_setting(f'quick_voice_approved:{ch2.id}', '1')

        reset_volume(project, 1)

        # Active Run 2 is cleanly reset and Bob (only referenced by Run 2) is cleaned up.
        assert project.spans(ch2.id, 'vi') == []
        assert not audio2.exists()
        assert project.setting(f'quick_voice_approved:{ch2.id}') == ''
        assert [r['canonical_name'] for r in registry(project)] == ['Alice']

        # Inactive Run 1 survives intact: manual edit, chapter MP3, merged export, prescan, uncertain receipt!
        assert project.spans(ch1.id, 'vi')[0].id == span1
        assert project.spans(ch1.id, 'vi')[0].translation == 'User edit 1'
        assert audio1.read_bytes() == 'User edit 1'.encode()
        assert tap1.read_bytes() == b'run1-merged-audio'
        assert project.setting('audio_export:vi:1') == run1_export_receipt
        assert project.setting(f'quick_voice_approved:{ch1.id}') == '1'
        assert project.db.execute(
            "SELECT state FROM work WHERE chapter=? AND kind='script' AND version='vi'",
            (ch1.id,),
        ).fetchone() == ('uncertain',)
        assert project.db.execute(
            "SELECT state FROM volume_prescans WHERE volume_id=1 AND run_number=1"
        ).fetchone() == ('done',)
