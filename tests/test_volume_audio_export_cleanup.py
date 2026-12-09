"""Regression tests for RC-12 / RC-12b: receipt-verified merged audio export cleanup on volume reset/delete."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Literal

import pytest

from story_audiobook.pipeline.backend import Runner
from story_audiobook.projects import project_runs, volume_delete, volume_runs, volume_state
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import Project

Action = Literal['reset', 'delete']
_UNSET = object()


def _two_volume_project(tmp_path: Path) -> Project:
    src1 = tmp_path / 'vol1.epub'
    src2 = tmp_path / 'vol2.epub'
    src1.write_bytes(b'epub-volume-1')
    src2.write_bytes(b'epub-volume-2')
    project = Project(tmp_path / 'book', create=True)
    project.append_volume(src1, [DraftChapter('Chapter 1', 'First volume text.')])
    project.append_volume(src2, [DraftChapter('Chapter 2', 'Second volume text.')])
    return project


def _write_receipt_file(
    project: Project,
    version: str,
    scope: int | Literal['all'],
    chapter_ids: list[int],
    payload: bytes,
    *,
    stale: bool = False,
    include_sha256: bool = True,
    sha256_override: object = _UNSET,
) -> Path:
    filename = 'toan-bo.mp3' if scope == 'all' else f'tap-{scope:04d}.mp3'
    folder = project.output_root / 'audio' / version
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    path.write_bytes(payload)
    st = path.stat()
    receipt: dict[str, object] = {
        'chapters': [[cid, f'fp-{cid}'] for cid in chapter_ids],
        'file': [st.st_size, st.st_mtime_ns],
    }
    if sha256_override is not _UNSET:
        receipt['sha256'] = sha256_override
    elif include_sha256:
        receipt['sha256'] = hashlib.sha256(payload).hexdigest()
    if stale:
        receipt['stale'] = True
    project.set_setting(f'audio_export:{version}:{scope}', json.dumps(receipt))
    return path


def _replace_preserving_size_and_mtime(path: Path, replacement: bytes) -> None:
    before = path.stat()
    assert len(replacement) == before.st_size
    assert path.read_bytes() != replacement
    path.write_bytes(replacement)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert after.st_size == before.st_size
    assert after.st_mtime_ns == before.st_mtime_ns


def _run_action(project: Project, action: Action, volume: int) -> None:
    if action == 'reset':
        volume_state.reset_volume(project, volume)
    else:
        volume_delete.delete(project, volume)


@pytest.mark.parametrize('action', ['reset', 'delete'])
def test_preserves_equal_size_mtime_preserving_replacement_and_deleted_receipts(
    tmp_path: Path, action: Action,
) -> None:
    with _two_volume_project(tmp_path) as project:
        # 1) Valid sha256 receipts whose files are replaced with equal size AND preserved mtime.
        replaced_vol = _write_receipt_file(project, 'vi', 1, [1], b'app-vol1-orig-01')
        _replace_preserving_size_and_mtime(replaced_vol, b'usr-vol1-edit-99')

        replaced_all = _write_receipt_file(project, 'vi', 'all', [1, 2], b'app-all-orig-001', stale=True)
        _replace_preserving_size_and_mtime(replaced_all, b'usr-all-edit-999')

        # 2) Valid sha256 receipts that were deleted before reset/delete (files remain on disk).
        deleted_receipt_vol = _write_receipt_file(project, 'en', 1, [1], b'app-en-vol1')
        deleted_receipt_all = _write_receipt_file(project, 'en', 'all', [1, 2], b'app-en-all')
        with project.script_transaction():
            project.db.execute(
                "DELETE FROM settings WHERE name IN ('audio_export:en:1', 'audio_export:en:all')"
            )

        with project.script_transaction():
            project.db.execute("INSERT INTO audio VALUES (1, 'vi', 'fp-1', 1)")
            project.db.execute("INSERT INTO audio VALUES (2, 'vi', 'fp-2', 1)")

        _run_action(project, action, 1)

        assert project.setting('audio_export:vi:1') == ''
        assert project.setting('audio_export:vi:all') == ''
        if action == 'reset':
            assert project.audio_export_path(1, 'vi') is None
            assert project.audio_export_path(1, 'vi', current=True) is None
        assert replaced_vol.read_bytes() == b'usr-vol1-edit-99'
        assert replaced_all.read_bytes() == b'usr-all-edit-999'
        assert deleted_receipt_vol.read_bytes() == b'app-en-vol1'
        assert deleted_receipt_all.read_bytes() == b'app-en-all'


@pytest.mark.parametrize('action', ['reset', 'delete'])
@pytest.mark.parametrize(
    'bad_sha256',
    [
        hashlib.sha256(b'app-vol1').hexdigest().upper(),
        'abc123',
        'z' * 64,
        '',
        None,
        12345,
        ['not-a-string'],
    ],
)
def test_present_invalid_sha256_cannot_authorize_deletion(
    tmp_path: Path, action: Action, bad_sha256: object,
) -> None:
    with _two_volume_project(tmp_path) as project:
        vol_file = _write_receipt_file(project, 'vi', 1, [1], b'app-vol1', sha256_override=bad_sha256)
        all_file = _write_receipt_file(project, 'vi', 'all', [1, 2], b'app-vol1', sha256_override=bad_sha256)

        _run_action(project, action, 1)

        assert project.setting('audio_export:vi:1') == ''
        assert project.setting('audio_export:vi:all') == ''
        assert vol_file.read_bytes() == b'app-vol1'
        assert all_file.read_bytes() == b'app-vol1'


@pytest.mark.parametrize('action', ['reset', 'delete'])
def test_legacy_size_mtime_only_receipt_revokes_playback_and_preserves_file(
    tmp_path: Path, action: Action,
) -> None:
    with _two_volume_project(tmp_path) as project:
        legacy_vol = _write_receipt_file(project, 'vi', 1, [1], b'legacy-v1-bytes!', include_sha256=False)
        legacy_all = _write_receipt_file(project, 'vi', 'all', [1, 2], b'legacy-all-bytes', include_sha256=False)
        _replace_preserving_size_and_mtime(legacy_all, b'restored-master!')
        with project.script_transaction():
            project.db.execute("INSERT INTO audio VALUES (1, 'vi', 'fp-1', 1)")
            project.db.execute("INSERT INTO audio VALUES (2, 'vi', 'fp-2', 1)")

        _run_action(project, action, 1)

        assert project.setting('audio_export:vi:1') == ''
        assert project.setting('audio_export:vi:all') == ''
        if action == 'reset':
            assert project.audio_export_path(1, 'vi') is None
            assert project.audio_export_path(1, 'vi', current=True) is None
        assert legacy_vol.read_bytes() == b'legacy-v1-bytes!'
        assert legacy_all.read_bytes() == b'restored-master!'


@pytest.mark.parametrize('action', ['reset', 'delete'])
def test_preserves_unreceipted_and_user_replaced_merged_exports(
    tmp_path: Path, action: Action,
) -> None:
    with _two_volume_project(tmp_path) as project:
        vi_dir = project.output_root / 'audio' / 'vi'
        en_dir = project.output_root / 'audio' / 'en'
        fr_dir = project.output_root / 'audio' / 'fr'
        de_dir = project.output_root / 'audio' / 'de'
        for folder in (vi_dir, en_dir, fr_dir, de_dir):
            folder.mkdir(parents=True, exist_ok=True)

        # 1) Completely unreceipted files with reserved basenames.
        untracked_en_vol = en_dir / 'tap-0001.mp3'
        untracked_en_all = en_dir / 'toan-bo.mp3'
        untracked_en_vol.write_bytes(b'user-untracked-vol1')
        untracked_en_all.write_bytes(b'user-untracked-all')

        # 2) Valid receipts whose files were manually replaced by user:
        #    - tap-0001.mp3 replaced with different size
        #    - toan-bo.mp3 replaced with same size and bumped mtime_ns
        replaced_vol = _write_receipt_file(project, 'vi', 1, [1], b'app-v1')
        replaced_vol.write_bytes(b'user-replaced-master-volume-1')

        replaced_all = _write_receipt_file(project, 'vi', 'all', [1, 2], b'app-all!')
        old_stat = replaced_all.stat()
        replaced_all.write_bytes(b'usr-all!')
        os.utime(replaced_all, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns + 5_000_000))

        # 3) Corrupt / empty receipt and tampered wrong-volume receipt.
        corrupt_file = fr_dir / 'tap-0001.mp3'
        corrupt_file.write_bytes(b'keep-corrupt')
        project.set_setting('audio_export:fr:1', '{not-json')

        empty_file = fr_dir / 'toan-bo.mp3'
        empty_file.write_bytes(b'keep-empty-receipt')
        project.set_setting('audio_export:fr:all', '')

        tampered_file = _write_receipt_file(project, 'de', 1, [2], b'wrong-volume-chapters')

        with project.script_transaction():
            project.db.execute("INSERT INTO audio VALUES (1, 'vi', 'fp-1', 1)")
            project.db.execute("INSERT INTO audio VALUES (2, 'vi', 'fp-2', 1)")

        _run_action(project, action, 1)

        # All affected receipts are revoked so stale playback cannot resolve.
        assert project.setting('audio_export:vi:1') == ''
        assert project.setting('audio_export:vi:all') == ''
        assert project.setting('audio_export:fr:1') == ''
        assert project.setting('audio_export:fr:all') == ''
        assert project.setting('audio_export:de:1') == ''
        if action == 'reset':
            assert project.audio_export_path(1, 'vi') is None
            assert project.audio_export_path(1, 'vi', current=True) is None

        # Every unreceipted, replaced, corrupt-receipt, or wrong-volume file survives untouched.
        assert untracked_en_vol.read_bytes() == b'user-untracked-vol1'
        assert untracked_en_all.read_bytes() == b'user-untracked-all'
        assert replaced_vol.read_bytes() == b'user-replaced-master-volume-1'
        assert replaced_all.read_bytes() == b'usr-all!'
        assert corrupt_file.read_bytes() == b'keep-corrupt'
        assert empty_file.read_bytes() == b'keep-empty-receipt'
        assert tampered_file.read_bytes() == b'wrong-volume-chapters'


@pytest.mark.parametrize('action', ['reset', 'delete'])
def test_deletes_confirmed_app_owned_exports_and_preserves_other_volumes_and_languages(
    tmp_path: Path, action: Action,
) -> None:
    with _two_volume_project(tmp_path) as project:
        # Confirmed app-owned volume 1 export and stale whole-book export (still unchanged on disk).
        vi_v1 = _write_receipt_file(project, 'vi', 1, [1], b'app-vi-v1')
        vi_all = _write_receipt_file(project, 'vi', 'all', [1, 2], b'app-vi-all', stale=True)
        # Confirmed app-owned volume 2 export (must survive).
        vi_v2 = _write_receipt_file(project, 'vi', 2, [2], b'app-vi-v2')
        vi_v2_receipt = project.setting('audio_export:vi:2')
        # Second language: whole-book export only covering volume 2 (must survive untouched).
        en_all_v2_only = _write_receipt_file(project, 'en', 'all', [2], b'app-en-v2-only')
        en_all_receipt = project.setting('audio_export:en:all')
        # Third language: confirmed app-owned volume 1 export with bumped mtime (sha256 authoritative).
        ja_v1 = _write_receipt_file(project, 'ja', 1, [1], b'app-ja-v1')
        ja_st = ja_v1.stat()
        os.utime(ja_v1, ns=(ja_st.st_atime_ns, ja_st.st_mtime_ns + 10_000_000))
        # Fourth language: unreceipted tap-0001.mp3 (must survive).
        ko_dir = project.output_root / 'audio' / 'ko'
        ko_dir.mkdir(parents=True, exist_ok=True)
        ko_v1_untracked = ko_dir / 'tap-0001.mp3'
        ko_v1_untracked.write_bytes(b'user-ko-v1')

        _run_action(project, action, 1)

        assert not vi_v1.exists()
        assert not vi_all.exists()
        assert not ja_v1.exists()
        assert project.setting('audio_export:vi:1') == ''
        assert project.setting('audio_export:vi:all') == ''
        assert project.setting('audio_export:ja:1') == ''

        # Unaffected volume, volume-2-only whole-book export, and unreceipted language file survive.
        assert vi_v2.read_bytes() == b'app-vi-v2'
        assert project.setting('audio_export:vi:2') == vi_v2_receipt
        assert en_all_v2_only.read_bytes() == b'app-en-v2-only'
        assert project.setting('audio_export:en:all') == en_all_receipt
        assert ko_v1_untracked.read_bytes() == b'user-ko-v1'


@pytest.mark.parametrize('action', ['reset', 'delete'])
def test_active_project_run_cleanup_leaves_other_run_exports_and_receipts_untouched(
    tmp_path: Path, action: Action,
) -> None:
    with _two_volume_project(tmp_path) as project:
        run1_v1 = _write_receipt_file(project, 'vi', 1, [1], b'run1-v1-audio')
        run1_all = _write_receipt_file(project, 'vi', 'all', [1, 2], b'run1-all-audio')
        run1_v1_receipt = project.setting('audio_export:vi:1')
        run1_all_receipt = project.setting('audio_export:vi:all')

        project_runs.new_run(project)
        assert [r.number for r in project_runs.list_runs(project) if r.active] == [2]
        run2_v1 = _write_receipt_file(project, 'vi', 1, [1], b'run2-v1-audio')
        run2_all = _write_receipt_file(project, 'vi', 'all', [1, 2], b'run2-all-audio')
        assert run2_v1 != run1_v1

        _run_action(project, action, 1)

        assert not run2_v1.exists()
        assert not run2_all.exists()
        assert project.setting('audio_export:vi:1') == ''
        assert project.setting('audio_export:vi:all') == ''

        # Run 1 files and receipts remain completely intact.
        assert run1_v1.read_bytes() == b'run1-v1-audio'
        assert run1_all.read_bytes() == b'run1-all-audio'
        project_runs.select_run(project, 1)
        assert project.setting('audio_export:vi:1') == run1_v1_receipt
        assert project.setting('audio_export:vi:all') == run1_all_receipt


@pytest.mark.parametrize('action', ['reset', 'delete'])
def test_rolls_back_when_merged_export_changes_mid_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: Action,
) -> None:
    with _two_volume_project(tmp_path) as project:
        ch1_mp3 = project.audio_path(1, 'vi')
        ch1_mp3.parent.mkdir(parents=True, exist_ok=True)
        ch1_mp3.write_bytes(b'chapter-1-mp3')
        v1_mp3 = _write_receipt_file(project, 'vi', 1, [1], b'app-v1-bytes')
        all_mp3 = _write_receipt_file(project, 'vi', 'all', [1, 2], b'app-all-byte!')
        v1_receipt = project.setting('audio_export:vi:1')
        all_receipt = project.setting('audio_export:vi:all')
        with project.script_transaction():
            project.db.execute("INSERT INTO audio VALUES (1, 'vi', 'fp-1', 1)")

        original_rename = Path.rename
        mutated = False

        def mutate_before_stage(self: Path, target: Path | str) -> Path:
            nonlocal mutated
            if not mutated and self == all_mp3:
                mutated = True
                # Equal-size, mtime-preserving replacement mid-operation must still trigger staged rehash rollback.
                _replace_preserving_size_and_mtime(self, b'usr-all-edit!')
            return original_rename(self, target)

        monkeypatch.setattr(Path, 'rename', mutate_before_stage)
        with pytest.raises(ValueError, match='Bản xuất vừa được sửa'):
            _run_action(project, action, 1)

        assert mutated
        assert all_mp3.read_bytes() == b'usr-all-edit!'
        assert v1_mp3.read_bytes() == b'app-v1-bytes'
        assert ch1_mp3.read_bytes() == b'chapter-1-mp3'
        assert project.setting('audio_export:vi:1') == v1_receipt
        assert project.setting('audio_export:vi:all') == all_receipt
        assert project.db.execute('SELECT current FROM audio WHERE chapter=1').fetchone() == (1,)
        assert [v.id for v in project.volumes()] == [1, 2]
        assert not (project.root / '.volume-delete').exists()


@pytest.mark.parametrize('action', ['reset', 'delete'])
def test_rolls_back_when_merged_export_is_locked_mid_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: Action,
) -> None:
    with _two_volume_project(tmp_path) as project:
        ch1_mp3 = project.audio_path(1, 'vi')
        ch1_mp3.parent.mkdir(parents=True, exist_ok=True)
        ch1_mp3.write_bytes(b'chapter-1-mp3')
        v1_mp3 = _write_receipt_file(project, 'vi', 1, [1], b'app-v1-bytes')
        all_mp3 = _write_receipt_file(project, 'vi', 'all', [1, 2], b'app-all-bytes')
        v1_receipt = project.setting('audio_export:vi:1')
        all_receipt = project.setting('audio_export:vi:all')
        with project.script_transaction():
            project.db.execute("INSERT INTO audio VALUES (1, 'vi', 'fp-1', 1)")

        original_rename = Path.rename

        def refuse_locked(self: Path, target: Path | str) -> Path:
            if self == all_mp3:
                raise PermissionError('file is locked by audio player')
            return original_rename(self, target)

        monkeypatch.setattr(Path, 'rename', refuse_locked)
        with pytest.raises(PermissionError, match='locked'):
            _run_action(project, action, 1)

        assert all_mp3.read_bytes() == b'app-all-bytes'
        assert v1_mp3.read_bytes() == b'app-v1-bytes'
        assert ch1_mp3.read_bytes() == b'chapter-1-mp3'
        assert project.setting('audio_export:vi:1') == v1_receipt
        assert project.setting('audio_export:vi:all') == all_receipt
        assert project.db.execute('SELECT current FROM audio WHERE chapter=1').fetchone() == (1,)
        assert [v.id for v in project.volumes()] == [1, 2]
        assert not (project.root / '.volume-delete').exists()


@pytest.mark.parametrize('action', ['reset', 'delete'])
def test_real_merge_audio_receipts_cleanup_and_manual_replacement(tmp_path: Path, action: Action) -> None:
    with _two_volume_project(tmp_path) as project:
        runner = Runner(project)
        chapters = project.chapters()
        for ch in chapters:
            mp3 = project.audio_path(ch.id, 'vi')
            mp3.parent.mkdir(parents=True, exist_ok=True)
            mp3.write_bytes(f'chapter-{ch.id}-audio'.encode())
            with project.script_transaction():
                project.db.execute('INSERT INTO audio VALUES (?,?,?,1)', (ch.id, 'vi', f'fp-{ch.id}'))

        def fake_merge(inputs: list[Path], output: Path) -> None:
            output.write_bytes(b'|'.join(p.read_bytes() for p in inputs))

        def noop_progress(_msg: str) -> None:
            return None

        v1_out = runner.merge_audio([chapters[0]], 'vi', 1, noop_progress, merge=fake_merge, keep_chapter_files=True)
        v2_out = runner.merge_audio([chapters[1]], 'vi', 2, noop_progress, merge=fake_merge, keep_chapter_files=True)
        all_out = runner.merge_audio(chapters, 'vi', None, noop_progress, merge=fake_merge, keep_chapter_files=True)

        assert json.loads(project.setting('audio_export:vi:1'))['sha256'] == hashlib.sha256(v1_out.read_bytes()).hexdigest()
        assert json.loads(project.setting('audio_export:vi:all'))['sha256'] == hashlib.sha256(all_out.read_bytes()).hexdigest()
        assert project.audio_export_path(1, 'vi', current=True, scope='1') == v1_out
        assert project.audio_export_path(2, 'vi', current=True, scope='2') == v2_out
        assert project.audio_export_path(1, 'vi', current=True, scope='all') == all_out

        # Case 1: Unmodified newly generated exports for volume 1 + all are deleted; volume 2 stays.
        volume_state.reset_volume(project, 1)
        assert not v1_out.exists()
        assert not all_out.exists()
        assert v2_out.read_bytes() == b'chapter-2-audio'
        assert project.setting('audio_export:vi:1') == ''
        assert project.setting('audio_export:vi:all') == ''
        assert project.audio_export_path(1, 'vi') is None
        assert project.audio_export_path(2, 'vi', current=True, scope='2') == v2_out

        # Case 2: Re-merge volume 1 and all, replace toan-bo.mp3 with equal-size mtime-preserving bytes,
        # and run reset or delete: unchanged tap-0001.mp3 is deleted while replaced toan-bo.mp3 survives.
        ch1_mp3 = project.audio_path(1, 'vi')
        ch1_mp3.write_bytes(b'chapter-1-audio-v2')
        with project.script_transaction():
            project.db.execute("INSERT INTO audio VALUES (1, 'vi', 'fp-1-v2', 1)")
        v1_out = runner.merge_audio([chapters[0]], 'vi', 1, noop_progress, merge=fake_merge, keep_chapter_files=True)
        all_out = runner.merge_audio(chapters, 'vi', None, noop_progress, merge=fake_merge, keep_chapter_files=True)

        replacement = b'X' * all_out.stat().st_size
        _replace_preserving_size_and_mtime(all_out, replacement)
        _run_action(project, action, 1)

        assert not v1_out.exists()
        assert all_out.read_bytes() == replacement
        assert v2_out.read_bytes() == b'chapter-2-audio'
        assert project.setting('audio_export:vi:1') == ''
        assert project.setting('audio_export:vi:all') == ''
        if action == 'reset':
            assert project.audio_export_path(1, 'vi') is None
        assert project.audio_export_path(2, 'vi', current=True, scope='2') == v2_out


def test_preserves_directory_at_export_path_and_revokes_receipt(tmp_path: Path) -> None:
    with _two_volume_project(tmp_path) as project:
        folder = project.output_root / 'audio' / 'vi' / 'tap-0001.mp3'
        folder.mkdir(parents=True)
        nested = folder / 'keep.txt'
        nested.write_text('user folder', encoding='utf-8')
        project.set_setting(
            'audio_export:vi:1',
            json.dumps({
                'chapters': [[1, 'fp-1']],
                'file': [0, 1],
                'sha256': hashlib.sha256(b'').hexdigest(),
            }),
        )

        volume_state.reset_volume(project, 1)
        assert project.setting('audio_export:vi:1') == ''
        assert nested.read_text(encoding='utf-8') == 'user folder'


def _save_chapter_audio(
    project: Project,
    chapter_id: int,
    version: str,
    payload: bytes,
    *,
    fingerprint: str = 'fp-ch',
    with_receipt: bool = True,
    with_index: bool = True,
    receipt_stale: bool = False,
) -> Path:
    path = project.audio_path(chapter_id, version)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    st = path.stat()
    if with_index:
        project.save_chapter_audio_index(
            chapter_id,
            version,
            audio_fingerprint=fingerprint,
            file_size=st.st_size,
            file_mtime_ns=st.st_mtime_ns,
            sample_rate=24000,
            frame_count=2400,
            peaks=b'\x10\x20',
            cues=[],
            file_sha256=hashlib.sha256(payload).hexdigest() if with_receipt else None,
            receipt_stale=receipt_stale,
        )
    else:
        with project.script_transaction():
            project.db.execute(
                'INSERT OR REPLACE INTO audio VALUES (?,?,?,1)',
                (chapter_id, version, fingerprint),
            )
    return path


@pytest.mark.parametrize('action', ['reset', 'delete'])
def test_chapter_audio_receipt_removes_verified_and_preserves_same_size_mtime_substitution(
    tmp_path: Path, action: Action,
) -> None:
    with _two_volume_project(tmp_path) as project:
        # Volume 1 chapter 1: vi is verified generated; en is equal-size, mtime-preserving substitution;
        # fr has stale receipt; ja has malformed receipt.
        vi_ch1 = _save_chapter_audio(project, 1, 'vi', b'generated-ch1-vi', fingerprint='fp-1-vi')
        en_ch1 = _save_chapter_audio(project, 1, 'en', b'generated-ch1-en', fingerprint='fp-1-en')
        _replace_preserving_size_and_mtime(en_ch1, b'user-sub!-ch1-en')
        fr_ch1 = _save_chapter_audio(
            project, 1, 'fr', b'stale-ch1-fr-mp3', fingerprint='fp-1-fr', receipt_stale=True,
        )
        ja_ch1 = _save_chapter_audio(project, 1, 'ja', b'bad-receipt-mp3!', fingerprint='fp-1-ja')
        project.set_setting('chapter_audio_receipt:ja:1', '{corrupt')

        # Volume 2 chapter 2: must survive untouched.
        vi_ch2 = _save_chapter_audio(project, 2, 'vi', b'generated-ch2-vi', fingerprint='fp-2-vi')
        vi_ch2_receipt = project.setting('chapter_audio_receipt:vi:2')

        _run_action(project, action, 1)

        # Verified generated chapter 1 file is removed; all volume 1 chapter receipts are revoked.
        assert not vi_ch1.exists()
        assert project.setting('chapter_audio_receipt:vi:1') == ''
        assert project.setting('chapter_audio_receipt:en:1') == ''
        assert project.setting('chapter_audio_receipt:fr:1') == ''
        assert project.setting('chapter_audio_receipt:ja:1') == ''

        # Equal-size mtime-preserving substitution, stale, and malformed chapter files survive intact.
        assert en_ch1.read_bytes() == b'user-sub!-ch1-en'
        assert fr_ch1.read_bytes() == b'stale-ch1-fr-mp3'
        assert ja_ch1.read_bytes() == b'bad-receipt-mp3!'

        # Other volume chapter file and receipt remain untouched.
        assert vi_ch2.read_bytes() == b'generated-ch2-vi'
        assert project.setting('chapter_audio_receipt:vi:2') == vi_ch2_receipt


@pytest.mark.parametrize('action', ['reset', 'delete'])
def test_legacy_chapter_audio_keeps_historical_cleanup_unless_index_proves_mismatch(
    tmp_path: Path, action: Action,
) -> None:
    with _two_volume_project(tmp_path) as project:
        # 1) Historical pre-index, pre-digest chapter (no receipt, no index): deleted as before.
        hist_vi = _save_chapter_audio(
            project, 1, 'vi', b'legacy-no-index', with_receipt=False, with_index=False,
        )
        # 2) Legacy v12 chapter with authoritative chapter_audio_index and unchanged file: deleted.
        idx_match_en = _save_chapter_audio(
            project, 1, 'en', b'indexed-match-en', with_receipt=False, with_index=True,
        )
        # 3) Legacy v12 chapter with authoritative chapter_audio_index and modified file: preserved.
        idx_mismatch_fr = _save_chapter_audio(
            project, 1, 'fr', b'indexed-orig-fr', with_receipt=False, with_index=True,
        )
        idx_mismatch_fr.write_bytes(b'user-replaced-indexed-fr-audio')

        _run_action(project, action, 1)

        assert not hist_vi.exists()
        assert not idx_match_en.exists()
        assert idx_mismatch_fr.read_bytes() == b'user-replaced-indexed-fr-audio'


@pytest.mark.parametrize('action', ['reset', 'delete'])
def test_chapter_audio_mid_operation_equal_size_substitution_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: Action,
) -> None:
    with _two_volume_project(tmp_path) as project:
        vi_ch1 = _save_chapter_audio(project, 1, 'vi', b'generated-ch1-vi', fingerprint='fp-1-vi')
        receipt_before = project.setting('chapter_audio_receipt:vi:1')

        original_rename = Path.rename
        mutated = False

        def mutate_before_stage(self: Path, target: Path | str) -> Path:
            nonlocal mutated
            if not mutated and self == vi_ch1:
                mutated = True
                _replace_preserving_size_and_mtime(self, b'midflight-sub-vi')
            return original_rename(self, target)

        monkeypatch.setattr(Path, 'rename', mutate_before_stage)
        with pytest.raises(ValueError, match='Bản xuất vừa được sửa'):
            _run_action(project, action, 1)

        assert mutated
        assert vi_ch1.read_bytes() == b'midflight-sub-vi'
        assert project.setting('chapter_audio_receipt:vi:1') == receipt_before
        assert project.db.execute('SELECT current FROM audio WHERE chapter=1').fetchone() == (1,)
        assert not (project.root / '.volume-delete').exists()


def test_chapter_audio_receipt_preserves_inactive_run_and_prunes_on_sources_only_run(
    tmp_path: Path,
) -> None:
    with _two_volume_project(tmp_path) as project:
        run1_ch1 = _save_chapter_audio(project, 1, 'vi', b'inactive-run1-v1', fingerprint='fp-r1')
        run1_receipt = project.setting('chapter_audio_receipt:vi:1')

        # Create active Volume Run 2 for volume 1; reset must keep inactive Run 1 receipt + file.
        volume_runs.new_run(project, 1)
        active_ch = [c for c in project.chapters() if c.volume_id == 1][0]
        assert active_ch.id != 1
        run2_ch = _save_chapter_audio(project, active_ch.id, 'vi', b'active-run2-v1!!', fingerprint='fp-r2')

        volume_state.reset_volume(project, 1)

        assert not run2_ch.exists()
        assert project.setting(f'chapter_audio_receipt:vi:{active_ch.id}') == ''
        assert run1_ch1.read_bytes() == b'inactive-run1-v1'
        assert project.setting('chapter_audio_receipt:vi:1') == run1_receipt

        # Creating a sources-only project run must prune chapter_audio_receipt:* in the new run
        # while leaving Run 1's receipt and file untouched.
        project_runs.new_run(project)
        assert project.db.execute(
            "SELECT name FROM settings WHERE name LIKE 'chapter_audio_receipt:%'"
        ).fetchall() == []
        project_runs.select_run(project, 1)
        assert project.setting('chapter_audio_receipt:vi:1') == run1_receipt
        assert run1_ch1.read_bytes() == b'inactive-run1-v1'
