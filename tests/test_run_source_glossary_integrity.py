from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import errno
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Barrier
import uuid

import pytest

from story_audiobook.projects import project_runs, store as store_module, volume_runs
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project

_APPEND_STAGE = '.volume-append'
_SRC_DIR = str(Path(__file__).resolve().parents[1] / 'src')


def _spawn_python(code: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['STORY_AUDIOBOOK_DISABLE_LEGACY_MIGRATION'] = '1'
    existing_pp = env.get('PYTHONPATH', '')
    env['PYTHONPATH'] = _SRC_DIR + (os.pathsep + existing_pp if existing_pp else '')
    return subprocess.run(
        [sys.executable, '-B', '-c', code, *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _init_book(root: Path, text: str = 'Hello.') -> Path:
    root.parent.mkdir(parents=True, exist_ok=True)
    source = root.parent / f'{root.name}.txt'
    source.write_text(text, encoding='utf-8')
    with Project(root, create=True) as project:
        project.import_book(source, [DraftChapter('Chapter 1', text)])
    return source


def test_append_volume_process_exit_before_commit_recovers_and_allows_retry(tmp_path: Path) -> None:
    root = tmp_path / 'book'
    _init_book(root)
    src_two = tmp_path / 'two.epub'
    src_two.write_bytes(b'epub-volume-two-bytes')

    crash_on_insert = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from story_audiobook.projects.importers import DraftChapter\n"
        "from story_audiobook.projects.store import Project\n"
        "with Project(Path(sys.argv[1])) as p:\n"
        "    p.db.set_trace_callback(lambda sql: os._exit(79) if sql.startswith('INSERT INTO volumes') else None)\n"
        "    p.append_volume(Path(sys.argv[2]), [DraftChapter('Two', 'Two.')])\n"
    )
    proc = _spawn_python(crash_on_insert, str(root), str(src_two))
    assert proc.returncode == 79

    # Reopen cleans uncommitted app-owned staging and allows retrying the same EPUB.
    with Project(root) as project:
        assert [v.id for v in project.volumes()] == [1]
        assert not (root / 'source' / 'volume-0002.epub').exists()
        assert not (root / _APPEND_STAGE).exists()
        assert project.append_volume(src_two, [DraftChapter('Two', 'Two.')]) == 2
        assert (root / 'source' / 'volume-0002.epub').read_bytes() == src_two.read_bytes()
        assert [v.id for v in project.volumes()] == [1, 2]

    # Crash again on volume 3, then retry with a DIFFERENT EPUB for the same slot.
    src_three_a = tmp_path / 'three-a.epub'
    src_three_a.write_bytes(b'epub-volume-three-first-attempt')
    src_three_b = tmp_path / 'three-b.epub'
    src_three_b.write_bytes(b'epub-volume-three-second-attempt')

    proc2 = _spawn_python(crash_on_insert, str(root), str(src_three_a))
    assert proc2.returncode == 79

    with Project(root) as project:
        assert [v.id for v in project.volumes()] == [1, 2]
        assert not (root / 'source' / 'volume-0003.epub').exists()
        assert not (root / _APPEND_STAGE).exists()
        assert project.append_volume(src_three_b, [DraftChapter('Three', 'Three.')]) == 3
        assert (root / 'source' / 'volume-0003.epub').read_bytes() == src_three_b.read_bytes()
        assert (root / 'source' / 'volume-0002.epub').read_bytes() == src_two.read_bytes()
        assert [v.id for v in project.volumes()] == [1, 2, 3]


def test_append_volume_process_exit_after_publish_before_commit_only_removes_verified_orphan(
    tmp_path: Path,
) -> None:
    crash_after_publish = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from story_audiobook.projects.importers import DraftChapter\n"
        "from story_audiobook.projects import store\n"
        "orig = store._publish_file_no_overwrite\n"
        "def publish_then_crash(staged, dest):\n"
        "    orig(staged, dest)\n"
        "    os._exit(82)\n"
        "store._publish_file_no_overwrite = publish_then_crash\n"
        "with store.Project(Path(sys.argv[1])) as p:\n"
        "    p.append_volume(Path(sys.argv[2]), [DraftChapter('Two', 'Two.')])\n"
    )

    # Sub-case A: orphan matches manifest digest -> recovery removes it and retry succeeds.
    root_a = tmp_path / 'book_a'
    _init_book(root_a)
    src_a = tmp_path / 'two_a.epub'
    src_a.write_bytes(b'published-before-commit-a')
    proc_a = _spawn_python(crash_after_publish, str(root_a), str(src_a))
    assert proc_a.returncode == 82
    assert (root_a / 'source' / 'volume-0002.epub').read_bytes() == src_a.read_bytes()
    assert (root_a / _APPEND_STAGE).is_dir()

    with Project(root_a) as project:
        assert [v.id for v in project.volumes()] == [1]
        assert not (root_a / 'source' / 'volume-0002.epub').exists()
        assert not (root_a / _APPEND_STAGE).exists()
        assert project.append_volume(src_a, [DraftChapter('Two', 'Two.')]) == 2
        assert (root_a / 'source' / 'volume-0002.epub').read_bytes() == src_a.read_bytes()

    # Sub-case B: user modifies the published file before reopen -> recovery MUST NOT delete it.
    root_b = tmp_path / 'book_b'
    _init_book(root_b)
    src_b = tmp_path / 'two_b.epub'
    src_b.write_bytes(b'published-before-commit-b')
    proc_b = _spawn_python(crash_after_publish, str(root_b), str(src_b))
    assert proc_b.returncode == 82
    orphan = root_b / 'source' / 'volume-0002.epub'
    orphan.write_bytes(b'user-edited-unverified-bytes')

    with Project(root_b) as project:
        assert [v.id for v in project.volumes()] == [1]
        assert orphan.read_bytes() == b'user-edited-unverified-bytes'
        assert not (root_b / _APPEND_STAGE).exists()
        with pytest.raises(FileExistsError):
            project.append_volume(src_b, [DraftChapter('Two', 'Two.')])
        assert orphan.read_bytes() == b'user-edited-unverified-bytes'


def test_append_volume_recovery_preserves_and_completes_committed_volume(tmp_path: Path) -> None:
    root = tmp_path / 'book'
    _init_book(root)
    src_two = tmp_path / 'two.epub'
    src_two.write_bytes(b'committed-volume-two')
    with Project(root) as project:
        assert project.append_volume(src_two, [DraftChapter('Two', 'Two.')]) == 2
        rel, digest = project.db.execute(
            'SELECT source_path, source_sha256 FROM volumes WHERE id=2'
        ).fetchone()

    # Simulate crash after COMMIT before cleaning up manifest/part.
    stage_dir = root / _APPEND_STAGE
    stage_dir.mkdir()
    token = uuid.uuid4().hex
    (stage_dir / f'{token}.json').write_text(
        json.dumps({'source_path': rel, 'source_sha256': digest}),
        encoding='utf-8',
    )
    (stage_dir / f'{token}.part').write_bytes(src_two.read_bytes())

    with Project(root) as project:
        assert [v.id for v in project.volumes()] == [1, 2]
        assert (root / rel).read_bytes() == src_two.read_bytes()
        assert not stage_dir.exists()

    # Simulate crash after COMMIT where target file was not yet published but verified .part exists.
    (root / rel).unlink()
    stage_dir.mkdir()
    token2 = uuid.uuid4().hex
    (stage_dir / f'{token2}.json').write_text(
        json.dumps({'source_path': rel, 'source_sha256': digest}),
        encoding='utf-8',
    )
    (stage_dir / f'{token2}.part').write_bytes(src_two.read_bytes())

    with Project(root) as project:
        assert [v.id for v in project.volumes()] == [1, 2]
        assert (root / rel).read_bytes() == src_two.read_bytes()
        assert not stage_dir.exists()


def test_append_volume_deferred_commit_failure_rolls_back_published_file(tmp_path: Path) -> None:
    root = tmp_path / 'book'
    _init_book(root)
    src_two = tmp_path / 'two.epub'
    src_two.write_bytes(b'deferred-rollback-source')
    with Project(root) as project:
        with project.db:
            project.db.execute('CREATE TABLE pin (v REFERENCES volumes(id) DEFERRABLE INITIALLY DEFERRED)')
            project.db.execute(
                'CREATE TEMP TRIGGER fail_commit AFTER INSERT ON volumes '
                'WHEN NEW.id=2 BEGIN INSERT INTO pin VALUES (-1); END'
            )
        with pytest.raises(sqlite3.IntegrityError):
            project.append_volume(src_two, [DraftChapter('Two', 'Two.')])
        assert [v.id for v in project.volumes()] == [1]
        assert not (root / 'source' / 'volume-0002.epub').exists()
        assert not (root / _APPEND_STAGE).exists()
        project.db.execute('DROP TRIGGER fail_commit')
        assert project.append_volume(src_two, [DraftChapter('Two', 'Two.')]) == 2
        assert (root / 'source' / 'volume-0002.epub').read_bytes() == src_two.read_bytes()


def test_append_volume_concurrent_threads_allocate_distinct_volumes(tmp_path: Path) -> None:
    root = tmp_path / 'book'
    _init_book(root)
    src_a = tmp_path / 'alpha.epub'
    src_b = tmp_path / 'beta.epub'
    src_a.write_bytes(b'concurrent-alpha-epub')
    src_b.write_bytes(b'concurrent-beta-epub')
    barrier = Barrier(2, timeout=10)

    with Project(root) as project:
        def append_one(src: Path, title: str) -> int:
            barrier.wait()
            return project.append_volume(src, [DraftChapter(title, f'{title} body.')])

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(append_one, src_a, 'Alpha')
            f2 = pool.submit(append_one, src_b, 'Beta')
            ids = sorted([f1.result(), f2.result()])
        assert ids == [2, 3]
        assert not (root / _APPEND_STAGE).exists()

    with Project(root) as reopened:
        assert [v.id for v in reopened.volumes()] == [1, 2, 3]
        rows = reopened.db.execute(
            'SELECT id, source_path, source_sha256 FROM volumes WHERE id IN (2, 3) ORDER BY id'
        ).fetchall()
        observed_bytes: set[bytes] = set()
        for _vol_id, rel, digest in rows:
            data = (root / rel).read_bytes()
            assert hashlib.sha256(data).hexdigest() == digest
            observed_bytes.add(data)
        assert observed_bytes == {src_a.read_bytes(), src_b.read_bytes()}


def test_append_volume_nested_outer_transaction_explicit_rollback_and_retry(tmp_path: Path) -> None:
    root = tmp_path / 'book'
    _init_book(root)
    src_two = tmp_path / 'two.epub'
    src_two.write_bytes(b'nested-volume-two')
    src_three = tmp_path / 'three.epub'
    src_three.write_bytes(b'nested-volume-three')
    src_alt = tmp_path / 'two-alt.epub'
    src_alt.write_bytes(b'nested-volume-two-replacement')

    with Project(root) as project:
        # 1) Single append inside outer transaction that explicitly rolls back -> immediate retry succeeds.
        with pytest.raises(RuntimeError, match='abort outer'):
            with project.db:
                project.db.execute('BEGIN')
                assert project.append_volume(src_two, [DraftChapter('Two', 'Two.')]) == 2
                assert (root / 'source' / 'volume-0002.epub').read_bytes() == src_two.read_bytes()
                assert (root / _APPEND_STAGE).is_dir()
                raise RuntimeError('abort outer')
        assert [v.id for v in project.volumes()] == [1]
        # Retry with a different EPUB in-process (without reopening Project).
        assert project.append_volume(src_alt, [DraftChapter('Two Alt', 'Alt.')]) == 2
        assert (root / 'source' / 'volume-0002.epub').read_bytes() == src_alt.read_bytes()
        assert not (root / _APPEND_STAGE).exists()

        # 2) Two appends inside ONE outer transaction that explicitly rolls back -> both cleaned on retry.
        src_four = tmp_path / 'four.epub'
        src_four.write_bytes(b'nested-volume-four')
        project.db.execute('BEGIN')
        assert project.append_volume(src_three, [DraftChapter('Three', 'Three.')]) == 3
        assert project.append_volume(src_four, [DraftChapter('Four', 'Four.')]) == 4
        assert (root / 'source' / 'volume-0003.epub').is_file()
        assert (root / 'source' / 'volume-0004.epub').is_file()
        project.db.rollback()
        assert [v.id for v in project.volumes()] == [1, 2]
        assert project.append_volume(src_three, [DraftChapter('Three', 'Three.')]) == 3
        assert not (root / 'source' / 'volume-0004.epub').exists()
        assert not (root / _APPEND_STAGE).exists()

        # 3) Outer rollback + user modifies published file before retry -> preserved, retry raises FileExistsError.
        project.db.execute('BEGIN')
        assert project.append_volume(src_four, [DraftChapter('Four', 'Four.')]) == 4
        project.db.rollback()
        user_file = root / 'source' / 'volume-0004.epub'
        user_file.write_bytes(b'user-edited-after-outer-rollback')
        with pytest.raises(FileExistsError):
            project.append_volume(src_four, [DraftChapter('Four', 'Four.')])
        assert user_file.read_bytes() == b'user-edited-after-outer-rollback'
        user_file.unlink()

        # 4) Outer transaction that COMMITS preserves the volume and cleans up staging on close().
        with project.db:
            project.db.execute('BEGIN')
            assert project.append_volume(src_four, [DraftChapter('Four', 'Four.')]) == 4

    assert not (root / _APPEND_STAGE).exists()
    with Project(root) as reopened:
        assert [v.id for v in reopened.volumes()] == [1, 2, 3, 4]
        assert (root / 'source' / 'volume-0004.epub').read_bytes() == src_four.read_bytes()


def test_append_volume_nested_outer_transaction_process_exit_before_commit_recovers(
    tmp_path: Path,
) -> None:
    root = tmp_path / 'book'
    _init_book(root)
    src_two = tmp_path / 'two.epub'
    src_two.write_bytes(b'nested-crash-before-commit')

    crash_in_outer_tx = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from story_audiobook.projects.importers import DraftChapter\n"
        "from story_audiobook.projects.store import Project\n"
        "with Project(Path(sys.argv[1])) as p:\n"
        "    p.db.execute('BEGIN')\n"
        "    p.append_volume(Path(sys.argv[2]), [DraftChapter('Two', 'Two.')])\n"
        "    os._exit(83)\n"
    )
    proc = _spawn_python(crash_in_outer_tx, str(root), str(src_two))
    assert proc.returncode == 83
    assert (root / 'source' / 'volume-0002.epub').read_bytes() == src_two.read_bytes()
    assert (root / _APPEND_STAGE).is_dir()

    with Project(root) as project:
        assert [v.id for v in project.volumes()] == [1]
        assert not (root / 'source' / 'volume-0002.epub').exists()
        assert not (root / _APPEND_STAGE).exists()
        assert project.append_volume(src_two, [DraftChapter('Two', 'Two.')]) == 2
        assert (root / 'source' / 'volume-0002.epub').read_bytes() == src_two.read_bytes()


def test_publish_fallback_never_overwrites_existing_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    publish = getattr(store_module, '_publish_file_no_overwrite')
    staged = tmp_path / 'staged.part'
    staged.write_bytes(b'new-staged-bytes')

    # Simulate os.link failing with ENOTSUP while a racing actor creates dest right after pre-check.
    for platform_name in ('linux', 'win32'):
        dest = tmp_path / f'target-{platform_name}.epub'

        def link_unsupported_with_race(src: object, dst: object) -> None:
            Path(str(dst)).write_bytes(b'preexisting-user-bytes')
            raise OSError(errno.ENOTSUP, 'hard links unsupported')

        with monkeypatch.context() as patch:
            patch.setattr(store_module.sys, 'platform', platform_name)
            patch.setattr(store_module.os, 'link', link_unsupported_with_race)
            with pytest.raises(FileExistsError):
                publish(staged, dest)
        assert dest.read_bytes() == b'preexisting-user-bytes'
        assert staged.read_bytes() == b'new-staged-bytes'

    # POSIX exclusive-copy fallback publishes cleanly when destination does not exist.
    dest_ok = tmp_path / 'target-posix-ok.epub'

    def link_unsupported(src: object, dst: object) -> None:
        raise OSError(errno.ENOTSUP, 'hard links unsupported')

    with monkeypatch.context() as patch:
        patch.setattr(store_module.sys, 'platform', 'linux')
        patch.setattr(store_module.os, 'link', link_unsupported)
        publish(staged, dest_ok)
    assert dest_ok.read_bytes() == b'new-staged-bytes'

    # Even if pre-check is skipped, _copy_exclusive directly refuses to overwrite existing file.
    copy_exclusive = getattr(store_module, '_copy_exclusive')
    dest_existing = tmp_path / 'existing-direct.epub'
    dest_existing.write_bytes(b'do-not-clobber')
    with pytest.raises(FileExistsError):
        copy_exclusive(staged, dest_existing)
    assert dest_existing.read_bytes() == b'do-not-clobber'


def test_crash_before_publish_preserves_independent_equal_byte_file(tmp_path: Path) -> None:
    """Exact P0 verifier repro: crash after manifest fsync but before _publish_file_no_overwrite."""
    root = tmp_path / 'book'
    _init_book(root)
    upload = tmp_path / 'upload.epub'
    payload = b'identical-book-payload-bytes'
    upload.write_bytes(payload)

    crash_before_publish = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from story_audiobook.projects.importers import DraftChapter\n"
        "from story_audiobook.projects import store\n"
        "def crash_here(staged, dest):\n"
        "    os._exit(84)\n"
        "store._publish_file_no_overwrite = crash_here\n"
        "with store.Project(Path(sys.argv[1])) as p:\n"
        "    p.append_volume(Path(sys.argv[2]), [DraftChapter('Two', 'Two.')])\n"
    )
    proc = _spawn_python(crash_before_publish, str(root), str(upload))
    assert proc.returncode == 84
    assert (root / _APPEND_STAGE).is_dir()
    reserved = root / 'source' / 'volume-0002.epub'
    assert not reserved.exists()

    # Independent application restores a distinct non-hardlinked file with identical bytes
    # at the reserved destination and deletes the original upload.
    reserved.parent.mkdir(exist_ok=True)
    reserved.write_bytes(payload)
    upload.unlink()
    part = next((root / _APPEND_STAGE).glob('*.part'))
    assert not os.path.samestat(part.lstat(), reserved.lstat())

    # Reopen MUST preserve the independent equal-byte file and clean up staging.
    with Project(root) as project:
        assert [v.id for v in project.volumes()] == [1]
        assert reserved.is_file() and reserved.read_bytes() == payload
        assert not (root / _APPEND_STAGE).exists()
        retry_src = tmp_path / 'retry.epub'
        retry_src.write_bytes(payload)
        with pytest.raises(FileExistsError):
            project.append_volume(retry_src, [DraftChapter('Two', 'Two.')])
        assert reserved.read_bytes() == payload


def test_crash_after_publish_preserves_equal_byte_same_path_replacement(tmp_path: Path) -> None:
    """After app publishes volume-0002, replacing it with a distinct equal-byte file must survive recovery."""
    payload = b'published-then-replaced-equal-bytes'

    # Case 1: crash right after os.link (manifest still 'pending').
    root1 = tmp_path / 'book1'
    _init_book(root1)
    src1 = tmp_path / 'v2_1.epub'
    src1.write_bytes(payload)
    crash_after_link = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from story_audiobook.projects.importers import DraftChapter\n"
        "from story_audiobook.projects import store\n"
        "orig = store._publish_file_no_overwrite\n"
        "def publish_then_crash(staged, dest):\n"
        "    orig(staged, dest)\n"
        "    os._exit(85)\n"
        "store._publish_file_no_overwrite = publish_then_crash\n"
        "with store.Project(Path(sys.argv[1])) as p:\n"
        "    p.append_volume(Path(sys.argv[2]), [DraftChapter('Two', 'Two.')])\n"
    )
    proc1 = _spawn_python(crash_after_link, str(root1), str(src1))
    assert proc1.returncode == 85
    reserved1 = root1 / 'source' / 'volume-0002.epub'
    orig_stat1 = reserved1.lstat()
    reserved1.unlink()
    reserved1.write_bytes(payload)
    assert not os.path.samestat(orig_stat1, reserved1.lstat())

    with Project(root1) as project:
        assert [v.id for v in project.volumes()] == [1]
        assert reserved1.is_file() and reserved1.read_bytes() == payload
        assert not (root1 / _APPEND_STAGE).exists()

    # Case 2: crash right after second manifest update ('link'), before COMMIT.
    root2 = tmp_path / 'book2'
    _init_book(root2)
    src2 = tmp_path / 'v2_2.epub'
    src2.write_bytes(payload)
    crash_after_link_manifest = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from story_audiobook.projects.importers import DraftChapter\n"
        "from story_audiobook.projects import store\n"
        "orig = store._write_append_manifest\n"
        "calls = 0\n"
        "def write_then_crash(*args, **kwargs):\n"
        "    global calls\n"
        "    res = orig(*args, **kwargs)\n"
        "    calls += 1\n"
        "    if calls == 2:\n"
        "        os._exit(86)\n"
        "    return res\n"
        "store._write_append_manifest = write_then_crash\n"
        "with store.Project(Path(sys.argv[1])) as p:\n"
        "    p.append_volume(Path(sys.argv[2]), [DraftChapter('Two', 'Two.')])\n"
    )
    proc2 = _spawn_python(crash_after_link_manifest, str(root2), str(src2))
    assert proc2.returncode == 86
    reserved2 = root2 / 'source' / 'volume-0002.epub'
    orig_stat2 = reserved2.lstat()
    reserved2.unlink()
    reserved2.write_bytes(payload)
    assert not os.path.samestat(orig_stat2, reserved2.lstat())

    with Project(root2) as project:
        assert [v.id for v in project.volumes()] == [1]
        assert reserved2.is_file() and reserved2.read_bytes() == payload
        assert not (root2 / _APPEND_STAGE).exists()


def test_immediate_rollback_does_not_unlink_equal_byte_substituted_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / 'book'
    _init_book(root)
    payload = b'immediate-rollback-equal-bytes'
    src_two = tmp_path / 'two.epub'
    src_two.write_bytes(payload)

    with Project(root) as project:
        with project.db:
            project.db.execute('CREATE TABLE pin (v REFERENCES volumes(id) DEFERRABLE INITIALLY DEFERRED)')
            project.db.execute(
                'CREATE TEMP TRIGGER fail_commit AFTER INSERT ON volumes '
                'WHEN NEW.id=2 BEGIN INSERT INTO pin VALUES (-1); END'
            )

        orig_write_manifest = getattr(store_module, '_write_append_manifest')
        calls = 0
        reserved = root / 'source' / 'volume-0002.epub'

        def substitute_before_commit(*args: object, **kwargs: object) -> Path:
            nonlocal calls
            result: Path = orig_write_manifest(*args, **kwargs)
            calls += 1
            if calls == 2:
                # Replace the app-published file with a distinct equal-byte file right before COMMIT fails.
                before_stat = reserved.lstat()
                reserved.unlink()
                reserved.write_bytes(payload)
                assert not os.path.samestat(before_stat, reserved.lstat())
            return result

        with monkeypatch.context() as patch:
            patch.setattr(store_module, '_write_append_manifest', substitute_before_commit)
            with pytest.raises(sqlite3.IntegrityError):
                project.append_volume(src_two, [DraftChapter('Two', 'Two.')])

        assert [v.id for v in project.volumes()] == [1]
        assert reserved.is_file() and reserved.read_bytes() == payload
        assert not (root / _APPEND_STAGE).exists()


def test_nested_outer_rollback_preserves_equal_byte_substituted_file(tmp_path: Path) -> None:
    root = tmp_path / 'book'
    _init_book(root)
    payload = b'nested-outer-equal-byte-substitution'
    src_two = tmp_path / 'two.epub'
    src_two.write_bytes(payload)

    with Project(root) as project:
        project.db.execute('BEGIN')
        assert project.append_volume(src_two, [DraftChapter('Two', 'Two.')]) == 2
        reserved = root / 'source' / 'volume-0002.epub'
        # Hardlink .part anchor MUST still be retained while outer tx is unsettled.
        parts = list((root / _APPEND_STAGE).glob('*.part'))
        assert len(parts) == 1
        assert os.path.samestat(parts[0].lstat(), reserved.lstat())
        project.db.rollback()

        # Replace published file with a distinct equal-byte file before retry.
        reserved.unlink()
        reserved.write_bytes(payload)
        assert not os.path.samestat(parts[0].lstat(), reserved.lstat())

        with pytest.raises(FileExistsError):
            project.append_volume(src_two, [DraftChapter('Two', 'Two.')])
        assert [v.id for v in project.volumes()] == [1]
        assert reserved.is_file() and reserved.read_bytes() == payload
        assert not (root / _APPEND_STAGE).exists()


def test_conservative_fallback_preserves_file_when_identity_unavailable_or_fallback_methods(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = b'fallback-identity-test-bytes'
    digest = hashlib.sha256(payload).hexdigest()

    # 1) Unsupported filesystem identity (st_dev/st_ino unavailable -> None): never unlink on rollback/reopen.
    root_no_id = tmp_path / 'book_no_id'
    _init_book(root_no_id)
    src = tmp_path / 'v2.epub'
    src.write_bytes(payload)
    with Project(root_no_id) as project:
        with project.db:
            project.db.execute('CREATE TABLE pin (v REFERENCES volumes(id) DEFERRABLE INITIALLY DEFERRED)')
            project.db.execute(
                'CREATE TEMP TRIGGER fail_commit AFTER INSERT ON volumes '
                'WHEN NEW.id=2 BEGIN INSERT INTO pin VALUES (-1); END'
            )
        def no_identity(_st: os.stat_result) -> None:
            return None

        with monkeypatch.context() as patch:
            patch.setattr(store_module, '_stable_file_identity', no_identity)
            with pytest.raises(sqlite3.IntegrityError):
                project.append_volume(src, [DraftChapter('Two', 'Two.')])
        # Without stable identity, immediate rollback conservatively keeps the file.
        reserved = root_no_id / 'source' / 'volume-0002.epub'
        assert reserved.is_file() and reserved.read_bytes() == payload

    # Legacy manifest lacking file_dev/file_ino also conservatively preserves equal-byte file on reopen.
    root_legacy = tmp_path / 'book_legacy'
    _init_book(root_legacy)
    reserved_legacy = root_legacy / 'source' / 'volume-0002.epub'
    reserved_legacy.write_bytes(payload)
    stage_legacy = root_legacy / _APPEND_STAGE
    stage_legacy.mkdir()
    tok = uuid.uuid4().hex
    (stage_legacy / f'{tok}.json').write_text(
        json.dumps({'source_path': 'source/volume-0002.epub', 'source_sha256': digest}),
        encoding='utf-8',
    )
    with Project(root_legacy) as project:
        assert [v.id for v in project.volumes()] == [1]
        assert reserved_legacy.is_file() and reserved_legacy.read_bytes() == payload
        assert not stage_legacy.exists()

    # 2) POSIX copy_exclusive and Win32 rename fallback: untouched uncommitted file recovers;
    #    distinct equal-byte replacement is preserved.
    for platform_name in ('linux', 'win32'):
        root_ok = tmp_path / f'book_{platform_name}_ok'
        _init_book(root_ok)
        src_p = tmp_path / f'{platform_name}.epub'
        src_p.write_bytes(payload)

        def fail_link(_src: object, _dst: object) -> None:
            raise OSError(errno.ENOTSUP, 'unsupported')

        with Project(root_ok) as project:
            with monkeypatch.context() as patch:
                patch.setattr(store_module.sys, 'platform', platform_name)
                patch.setattr(store_module.os, 'link', fail_link)
                project.db.execute('BEGIN')
                assert project.append_volume(src_p, [DraftChapter('Two', 'Two.')]) == 2
                project.db.rollback()
            # Untouched fallback-published file matches recorded (file_dev, file_ino) -> recovers & retries.
            assert project.append_volume(src_p, [DraftChapter('Two', 'Two.')]) == 2
            assert (root_ok / 'source' / 'volume-0002.epub').read_bytes() == payload

        root_sub = tmp_path / f'book_{platform_name}_sub'
        _init_book(root_sub)
        with Project(root_sub) as project:
            with monkeypatch.context() as patch:
                patch.setattr(store_module.sys, 'platform', platform_name)
                patch.setattr(store_module.os, 'link', fail_link)
                project.db.execute('BEGIN')
                assert project.append_volume(src_p, [DraftChapter('Two', 'Two.')]) == 2
                project.db.rollback()
            target = root_sub / 'source' / 'volume-0002.epub'
            before_st = target.lstat()
            target.unlink()
            target.write_bytes(payload)
            assert not os.path.samestat(before_st, target.lstat())
            with pytest.raises(FileExistsError):
                project.append_volume(src_p, [DraftChapter('Two', 'Two.')])
            assert target.is_file() and target.read_bytes() == payload


def test_append_volume_crash_recovery_on_non_first_project_run(tmp_path: Path) -> None:
    root = tmp_path / 'book'
    _init_book(root)
    with Project(root) as project:
        project_runs.new_run(project)
        run2_output = project.output_root

    src_two = tmp_path / 'two.epub'
    src_two.write_bytes(b'run-two-append')
    crash_script = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from story_audiobook.projects.importers import DraftChapter\n"
        "from story_audiobook.projects.store import Project\n"
        "with Project(Path(sys.argv[1])) as p:\n"
        "    p.db.set_trace_callback(lambda sql: os._exit(79) if sql.startswith('INSERT INTO volumes') else None)\n"
        "    p.append_volume(Path(sys.argv[2]), [DraftChapter('Two', 'Two.')])\n"
    )
    proc = _spawn_python(crash_script, str(root), str(src_two))
    assert proc.returncode == 79
    assert (run2_output / _APPEND_STAGE).is_dir()

    with Project(root) as project:
        assert [v.id for v in project.volumes()] == [1]
        assert not (run2_output / _APPEND_STAGE).exists()
        assert not (run2_output / 'source' / 'volume-0002.epub').exists()
        assert project.append_volume(src_two, [DraftChapter('Two', 'Two.')]) == 2
        assert (run2_output / 'source' / 'volume-0002.epub').read_bytes() == src_two.read_bytes()


def test_project_runs_new_run_verifies_copied_source_hash_and_rolls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / 'book'
    _init_book(root, 'Hello.')
    src_two = tmp_path / 'two.txt'
    src_two.write_text('Second volume.', encoding='utf-8')

    with Project(root) as project:
        project.append_volume(src_two, [DraftChapter('Chapter 2', 'Second volume.')])
        cid = project.chapters()[0].id
        with project.script_transaction():
            project.apply_analysis(cid, 0, 6, [AnalysisSpan(0, 6, 'narrator', '')], [], {})
        project.set_translation(project.spans(cid)[0].id, 'vi', 'Xin chào.')

        # 1) Manually modified source copy on disk must block publication without deleting user bytes.
        vol2_rel = project.db.execute('SELECT source_path FROM volumes WHERE id=2').fetchone()[0]
        vol2_owned = root / vol2_rel
        original_vol2_bytes = vol2_owned.read_bytes()
        vol2_owned.write_text('This is a different novel.', encoding='utf-8')

        with pytest.raises(ValueError, match='đã thay đổi'):
            project_runs.new_run(project)

        assert [r.number for r in project_runs.list_runs(project)] == [1]
        assert project.database_path == root / 'project.db'
        assert vol2_owned.read_text(encoding='utf-8') == 'This is a different novel.'
        assert project.spans(cid, 'vi')[0].translation == 'Xin chào.'
        runs_dir = root / '.project-runs'
        assert [p.name for p in runs_dir.iterdir() if p.is_dir()] == []

        # Restore volume 2 bytes.
        vol2_owned.write_bytes(original_vol2_bytes)

        # 2) Mid-copy tampering (TOCTOU) caught by verifying the copied destination file.
        real_copyfile = project_runs.shutil.copyfile

        def tamper_copy(
            src: str | os.PathLike[str],
            dst: str | os.PathLike[str],
            *,
            follow_symlinks: bool = True,
        ) -> str | os.PathLike[str]:
            result: str | os.PathLike[str] = real_copyfile(src, dst, follow_symlinks=follow_symlinks)
            Path(os.fspath(dst)).write_bytes(b'corrupted-during-copy')
            return result

        with monkeypatch.context() as patch:
            patch.setattr(project_runs.shutil, 'copyfile', tamper_copy)
            with pytest.raises(ValueError, match='đã thay đổi'):
                project_runs.new_run(project)

        assert [r.number for r in project_runs.list_runs(project)] == [1]
        assert [p.name for p in runs_dir.iterdir() if p.is_dir()] == []

        # 3) Missing recorded source_sha256 is also rejected.
        old_sha = project.db.execute('SELECT source_sha256 FROM volumes WHERE id=1').fetchone()[0]
        with project.db:
            project.db.execute('UPDATE volumes SET source_sha256=NULL WHERE id=1')
        with pytest.raises(ValueError, match='mã kiểm tra'):
            project_runs.new_run(project)
        with project.db:
            project.db.execute('UPDATE volumes SET source_sha256=? WHERE id=1', (old_sha,))

        # 4) Valid sources publish cleanly and preserve run 1.
        project_runs.new_run(project)
        active = next(r.number for r in project_runs.list_runs(project) if r.active)
        assert active > 1
        for _vid, rel, expected_sha in project.db.execute('SELECT id, source_path, source_sha256 FROM volumes'):
            assert hashlib.sha256((root / rel).read_bytes()).hexdigest() == expected_sha
        project_runs.select_run(project, 1)
        assert project.spans(cid, 'vi')[0].translation == 'Xin chào.'


def test_project_runs_new_run_does_not_delete_preexisting_output_on_rename_conflict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / 'book'
    _init_book(root)
    with Project(root) as project:
        preexisting = root / '.project-runs' / 'run-000002'
        real_rename = Path.rename

        def collide_rename(self: Path, target: Path | str) -> Path:
            dest = Path(target)
            if dest == preexisting:
                dest.mkdir()
                (dest / 'user-note.txt').write_text('keep', encoding='utf-8')
                raise FileExistsError(str(dest))
            return real_rename(self, target)

        with monkeypatch.context() as patch:
            patch.setattr(Path, 'rename', collide_rename)
            with pytest.raises(FileExistsError):
                project_runs.new_run(project)

        assert (preexisting / 'user-note.txt').read_text(encoding='utf-8') == 'keep'
        assert [r.number for r in project_runs.list_runs(project)] == [1]
        assert not any(p.name.startswith('.creating-') for p in (root / '.project-runs').iterdir())


def test_replace_glossary_invalidates_inactive_volume_runs_and_preserves_manual_edits(
    tmp_path: Path,
) -> None:
    root = tmp_path / 'book'
    root.parent.mkdir(parents=True, exist_ok=True)
    source = tmp_path / 'book.txt'
    source.write_text('River. Mountain.\nRiver.', encoding='utf-8')

    with Project(root, create=True) as project:
        project.import_book(
            source,
            [
                DraftChapter('Ch 1', 'River. Mountain.'),
                DraftChapter('Ch 2', 'River.'),
            ],
        )

        # Populate Run 1:
        # - Ch 1 has a generated span ("River.") + unaffected generated span ("Mountain.") + EN translation + audio + export
        # - Ch 2 has ONLY a manually edited span ("River.") + audio
        r1_ch1, r1_ch2 = project.chapters()
        with project.script_transaction():
            project.apply_analysis(
                r1_ch1.id,
                0,
                len(r1_ch1.text),
                [AnalysisSpan(0, 7, 'narrator', ''), AnalysisSpan(7, len(r1_ch1.text), 'narrator', '')],
                [],
                {},
            )
            r1_ch1_spans = project.spans(r1_ch1.id)
            project.save_generated(
                r1_ch1.id,
                'vi',
                {r1_ch1_spans[0].id: 'Old river 1', r1_ch1_spans[1].id: 'Old mountain 1'},
            )
            project.save_generated(r1_ch1.id, 'en', {r1_ch1_spans[0].id: 'The River 1'})
            project.db.execute("INSERT INTO chapter_runs VALUES (?,'translate','vi','done')", (r1_ch1.id,))
            project.db.execute("INSERT INTO audio VALUES (?,'vi','fp-r1-1',1)", (r1_ch1.id,))
            project.db.execute("INSERT INTO audio VALUES (?,'en','fp-r1-en',1)", (r1_ch1.id,))

            project.apply_analysis(r1_ch2.id, 0, len(r1_ch2.text), [AnalysisSpan(0, len(r1_ch2.text), 'narrator', '')], [], {})
        r1_ch2_span = project.spans(r1_ch2.id)[0]
        project.set_translation(r1_ch2_span.id, 'vi', 'Manual river 1')
        with project.script_transaction():
            project.db.execute("INSERT INTO chapter_runs VALUES (?,'translate','vi','done')", (r1_ch2.id,))
            project.db.execute("INSERT INTO audio VALUES (?,'vi','fp-r1-2',1)", (r1_ch2.id,))

        for ch_id, ver in ((r1_ch1.id, 'vi'), (r1_ch1.id, 'en'), (r1_ch2.id, 'vi')):
            mp3 = project.audio_path(ch_id, ver)
            mp3.parent.mkdir(parents=True, exist_ok=True)
            mp3.write_bytes(b'mp3-bytes')
        merged = project.audio_path(r1_ch1.id, 'vi').with_name('tap-0001.mp3')
        merged.write_bytes(b'merged-r1')
        stat = merged.stat()
        project.set_setting(
            'audio_export:vi:1',
            json.dumps({'chapters': [[r1_ch1.id, 'fp-r1-1'], [r1_ch2.id, 'fp-r1-2']], 'file': [stat.st_size, stat.st_mtime_ns]}),
        )

        # Switch to new Run 2 and populate generated + manual spans there too.
        volume_runs.new_run(project, 1)
        r2_ch1, r2_ch2 = project.chapters()
        with project.script_transaction():
            project.apply_analysis(
                r2_ch1.id,
                0,
                len(r2_ch1.text),
                [AnalysisSpan(0, 7, 'narrator', ''), AnalysisSpan(7, len(r2_ch1.text), 'narrator', '')],
                [],
                {},
            )
            r2_ch1_spans = project.spans(r2_ch1.id)
            project.save_generated(
                r2_ch1.id,
                'vi',
                {r2_ch1_spans[0].id: 'Old river 2', r2_ch1_spans[1].id: 'Old mountain 2'},
            )
            project.db.execute("INSERT INTO chapter_runs VALUES (?,'translate','vi','done')", (r2_ch1.id,))
            project.db.execute("INSERT INTO audio VALUES (?,'vi','fp-r2-1',1)", (r2_ch1.id,))

            project.apply_analysis(r2_ch2.id, 0, len(r2_ch2.text), [AnalysisSpan(0, len(r2_ch2.text), 'narrator', '')], [], {})
        r2_ch2_span = project.spans(r2_ch2.id)[0]
        project.set_translation(r2_ch2_span.id, 'vi', 'Manual river 2')
        with project.script_transaction():
            project.db.execute("INSERT INTO audio VALUES (?,'vi','fp-r2-2',1)", (r2_ch2.id,))
        for ch_id in (r2_ch1.id, r2_ch2.id):
            mp3 = project.audio_path(ch_id, 'vi')
            mp3.parent.mkdir(parents=True, exist_ok=True)
            mp3.write_bytes(b'mp3-r2')

        # Edit shared glossary while Run 2 is active.
        project.replace_glossary('vi', {'River': 'New rendering'})

        # Active Run 2 assertions.
        r2_spans_after = project.spans(r2_ch1.id, 'vi')
        assert r2_spans_after[0].stale is True
        assert r2_spans_after[1].stale is False
        assert not project.audio_current(r2_ch1.id, 'vi')
        assert project.status(r2_ch1.id, 'translate', 'vi') == 'pending'
        # Manual edit in Run 2 untouched.
        r2_manual_after = project.spans(r2_ch2.id, 'vi')[0]
        assert r2_manual_after.translation == 'Manual river 2'
        assert r2_manual_after.stale is False
        assert project.audio_current(r2_ch2.id, 'vi')

        # Switch back to Run 1.
        volume_runs.select_run(project, 1, 1)
        r1_spans_after = project.spans(r1_ch1.id, 'vi')
        assert r1_spans_after[0].stale is True
        assert r1_spans_after[0].translation == 'Old river 1'
        assert r1_spans_after[1].stale is False
        assert not project.audio_current(r1_ch1.id, 'vi')
        assert project.status(r1_ch1.id, 'translate', 'vi') == 'pending'
        assert json.loads(project.setting('audio_export:vi:1')).get('stale') is True

        # Other language in Run 1 untouched.
        assert project.spans(r1_ch1.id, 'en')[0].stale is False
        assert project.audio_current(r1_ch1.id, 'en')

        # Manually edited chapter in Run 1 untouched.
        r1_manual_after = project.spans(r1_ch2.id, 'vi')[0]
        assert r1_manual_after.translation == 'Manual river 1'
        assert r1_manual_after.stale is False
        assert project.audio_current(r1_ch2.id, 'vi')

    # Verify full persistence across process reopen.
    with Project(root) as reopened:
        assert reopened.glossary('vi') == {'River': 'New rendering'}
        ch1, ch2 = reopened.chapters()
        assert reopened.spans(ch1.id, 'vi')[0].stale is True
        assert reopened.spans(ch1.id, 'vi')[1].stale is False
        assert not reopened.audio_current(ch1.id, 'vi')
        assert reopened.spans(ch2.id, 'vi')[0].translation == 'Manual river 1'
        assert reopened.spans(ch2.id, 'vi')[0].stale is False
        assert reopened.audio_current(ch2.id, 'vi')


def test_concurrent_glossary_edit_and_volume_run_switch_stay_consistent(tmp_path: Path) -> None:
    root = tmp_path / 'book'
    _init_book(root, 'River.')

    with Project(root) as project:
        for idx in (1, 2):
            if idx == 2:
                volume_runs.new_run(project, 1)
            cid = project.chapters()[0].id
            with project.script_transaction():
                project.apply_analysis(cid, 0, 6, [AnalysisSpan(0, 6, 'narrator', '')], [], {})
                project.save_generated(cid, 'vi', {project.spans(cid)[0].id: f'Generated {idx}'})
                project.db.execute("INSERT INTO audio VALUES (?,'vi',?,1)", (cid, f'fp-{idx}'))
            mp3 = project.audio_path(cid, 'vi')
            mp3.parent.mkdir(parents=True, exist_ok=True)
            mp3.write_bytes(f'mp3-{idx}'.encode())

        barrier = Barrier(2, timeout=10)

        def edit_glossary() -> None:
            barrier.wait()
            project.replace_glossary('vi', {'River': 'Sông lớn'})

        def switch_run() -> None:
            barrier.wait()
            volume_runs.select_run(project, 1, 1)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(edit_glossary)
            f2 = pool.submit(switch_run)
            f1.result()
            f2.result()

        assert project.glossary('vi') == {'River': 'Sông lớn'}
        for run_num in (1, 2):
            volume_runs.select_run(project, 1, run_num)
            cid = project.chapters()[0].id
            assert project.spans(cid, 'vi')[0].stale is True
            assert not project.audio_current(cid, 'vi')
