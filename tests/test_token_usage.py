import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from story_audiobook.chat.token_usage import UsageRow, record_usage, request_usage_rows, usage_rows, usage_totals


def _old_app_record(path: Path, delta: tuple[int, int, int]) -> tuple[int, int, int]:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS totals (id INTEGER PRIMARY KEY, "
                   "input INTEGER NOT NULL, output INTEGER NOT NULL, missing INTEGER NOT NULL)")
        db.execute("INSERT INTO totals VALUES (1,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                   "input=input+excluded.input, output=output+excluded.output, "
                   "missing=missing+excluded.missing", delta)
        return db.execute("SELECT input,output,missing FROM totals WHERE id=1").fetchone()


def test_reads_existing_library_totals_without_guessing_request_count(tmp_path: Path) -> None:
    path = tmp_path / "token-usage.db"
    assert _old_app_record(path, (140, 15, 2)) == (140, 15, 2)

    assert usage_totals(path) == (140, 15, 2)
    assert usage_rows(path) == [UsageRow("legacy", None, 140, 15, 2)]
    assert usage_rows(path) == [UsageRow("legacy", None, 140, 15, 2)]


def test_preserves_zero_only_legacy_totals(tmp_path: Path) -> None:
    path = tmp_path / "token-usage.db"
    assert _old_app_record(path, (0, 0, 0)) == (0, 0, 0)

    assert usage_rows(path) == [UsageRow("legacy", None, 0, 0, 0)]


def test_old_and_new_writers_share_totals_without_double_counting(tmp_path: Path) -> None:
    path = tmp_path / "token-usage.db"
    assert _old_app_record(path, (11, 4, 1)) == (11, 4, 1)
    assert record_usage(path, "translation", 40, 5) == (51, 9, 1)
    assert _old_app_record(path, (7, 0, 1)) == (58, 9, 2)
    assert record_usage(path, "analysis", 30, 20) == (88, 29, 2)
    assert record_usage(path, "translation", 5, None) == (93, 29, 3)

    expected = [
        UsageRow("analysis", 1, 30, 20, 0),
        UsageRow("translation", 2, 45, 5, 1),
        UsageRow("legacy", None, 18, 4, 2),
    ]
    assert usage_rows(path) == expected
    assert usage_totals(path) == (93, 29, 3)
    assert usage_rows(path) == expected


def test_zero_and_partial_counts_survive_reopening(tmp_path: Path) -> None:
    path = tmp_path / "library" / "token-usage.db"
    assert record_usage(path, "complete", 0, 0) == (0, 0, 0)
    assert record_usage(path, "partial", None, 7) == (0, 7, 1)
    assert record_usage(path, "partial", 8, None) == (8, 7, 2)
    assert record_usage(path, "missing", None, None) == (8, 7, 3)

    assert usage_rows(path) == [
        UsageRow("partial", 2, 8, 7, 2),
        UsageRow("complete", 1, 0, 0, 0),
        UsageRow("missing", 1, 0, 0, 1),
    ]
    assert usage_totals(path) == (8, 7, 3)


def test_empty_library_has_no_usage_rows(tmp_path: Path) -> None:
    path = tmp_path / "library" / "token-usage.db"
    assert usage_totals(path) == (0, 0, 0)
    assert usage_rows(path) == []


def test_failed_total_update_rolls_back_attempt(tmp_path: Path) -> None:
    path = tmp_path / "token-usage.db"
    assert record_usage(path, "analysis", 12, 4) == (12, 4, 0)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TRIGGER reject_total_update BEFORE UPDATE ON totals "
                   "BEGIN SELECT RAISE(ABORT, 'rejected'); END")

    with pytest.raises(sqlite3.IntegrityError, match="rejected"):
        record_usage(path, "translation", 8, None)

    assert usage_totals(path) == (12, 4, 0)
    assert usage_rows(path) == [UsageRow("analysis", 1, 12, 4, 0)]


def test_existing_attempts_gain_nullable_context_without_changing_totals(tmp_path):
    path = tmp_path / 'token-usage.db'
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE totals(id INTEGER PRIMARY KEY, input INTEGER, output INTEGER, missing INTEGER)')
        db.execute('INSERT INTO totals VALUES(1,12,4,0)')
        db.execute('CREATE TABLE attempts(kind TEXT NOT NULL, recorded_at TEXT NOT NULL '
                   'DEFAULT CURRENT_TIMESTAMP, input INTEGER, output INTEGER)')
        db.execute("INSERT INTO attempts(kind,input,output) VALUES('script',12,4)")

    assert record_usage(path, 'script', 8, None, request_id='a' * 32, chapter=5, unit=160) == (20, 4, 1)
    assert usage_rows(path) == [UsageRow('script', 2, 20, 4, 1)]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('SELECT request_id,chapter,unit FROM attempts ORDER BY rowid').fetchall() == [
            (None, None, None), ('a' * 32, 5, 160)]
        db.execute("INSERT INTO attempts(kind,input,output) VALUES('voice',0,0)")
        db.commit()
    assert usage_totals(path) == (20, 4, 1)
    assert usage_rows(path) == [UsageRow('script', 2, 20, 4, 1), UsageRow('voice', 1, 0, 0, 0)]


def test_request_ranking_retains_context_and_subsets_without_double_counting(tmp_path):
    path = tmp_path / 'token-usage.db'
    assert record_usage(path, 'script', 40, 10, request_id='request', chapter=2, unit=3,
                        model='model', host='host', operation='field_repair',
                        reasoning_tokens=8, cached_tokens=30, timings={'total': 123.5}, sent=True) == (40, 10, 0)
    record_usage(path, 'unknown', None, None)
    record_usage(path, 'partial', 60, None)
    record_usage(path, 'zero', 0, 0)
    record_usage(path, 'unsent', None, None, sent=False, timings={'connect': 5})
    rows = request_usage_rows(path)
    assert [row.kind for row in rows] == ['partial', 'script', 'zero', 'unknown', 'unsent']
    assert rows[0].missing and rows[0].total is None
    row = rows[1]
    assert not row.missing and row.total == 50
    assert (row.request_id, row.chapter, row.unit, row.model, row.host, row.operation, row.sent) == (
        'request', 2, 3, 'model', 'host', 'field_repair', True)
    assert (row.reasoning_tokens, row.cached_tokens, row.timings) == (8, 30, {'total': 123.5})
    assert row.recorded_at
    assert rows[4].sent is False and rows[4].total is None
    assert usage_totals(path) == (100, 10, 2)
    assert sum(row.requests for row in usage_rows(path)) == 4
    assert request_usage_rows(path, limit=1) == rows[:1]
    assert request_usage_rows(path, limit=0) == []


def test_request_ranking_migrates_old_attempts_and_never_fabricates_legacy_requests(tmp_path):
    path = tmp_path / 'token-usage.db'
    _old_app_record(path, (20, 3, 1))
    assert request_usage_rows(path) == []
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO attempts(kind,input,output) VALUES('old',12,3)")
    row, = request_usage_rows(path)
    assert row.total == 15 and not row.missing
    assert (row.model, row.host, row.operation, row.sent, row.reasoning_tokens, row.cached_tokens) == (None,) * 6
    assert row.timings == {}
    assert usage_totals(path) == (20, 3, 1)


@pytest.mark.parametrize('limit', [-1, True, 1.5])
def test_request_ranking_rejects_invalid_limit(tmp_path, limit):
    with pytest.raises(ValueError, match='limit'):
        request_usage_rows(tmp_path / 'usage.db', limit=limit)


def test_concurrent_first_use_schema_migration_preserves_both_calls(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from unittest.mock import patch
    from story_audiobook.chat import token_usage

    path = tmp_path / 'usage.db'
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            'CREATE TABLE attempts(kind TEXT NOT NULL, recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, '
            'input INTEGER, output INTEGER)'
        )
        db.execute(
            'CREATE TABLE totals(id INTEGER PRIMARY KEY, input INTEGER NOT NULL, output INTEGER NOT NULL, '
            'missing INTEGER NOT NULL)'
        )

    barrier = Barrier(2, timeout=10)
    original_connect = sqlite3.connect

    class _TracedConnection(sqlite3.Connection):
        def execute(self, sql: str, *args: object):  # type: ignore[override]
            if sql.startswith('ALTER TABLE attempts ADD COLUMN request_id '):
                barrier.wait()
            return super().execute(sql, *args)

    def _record(index: int) -> str:
        token_usage.record_usage(path, 'analysis', 1, 1, request_id=f'req-{index}')
        return 'ok'

    with patch.object(
        token_usage.sqlite3,
        'connect',
        lambda *args, **kw: original_connect(*args, factory=_TracedConnection, **kw),
    ):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_record, [1, 2]))

    assert results == ['ok', 'ok']
    assert usage_totals(path) == (2, 2, 0)
    rows = request_usage_rows(path)
    assert len(rows) == 2
    assert {row.request_id for row in rows} == {'req-1', 'req-2'}


@pytest.mark.parametrize('legacy', [False, True])
def test_concurrent_record_usage_preserves_all_attempts_and_totals(tmp_path: Path, legacy: bool) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    path = tmp_path / 'concurrent.db'
    if legacy:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                'CREATE TABLE attempts(kind TEXT NOT NULL, recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, '
                'input INTEGER, output INTEGER)'
            )
            db.execute(
                'CREATE TABLE totals(id INTEGER PRIMARY KEY, input INTEGER NOT NULL, output INTEGER NOT NULL, '
                'missing INTEGER NOT NULL)'
            )

    workers = 6
    start = Barrier(workers, timeout=10)

    def _worker(index: int) -> None:
        start.wait()
        record_usage(path, 'script', 1, 2, request_id=f'w-{index}')

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(_worker, range(workers)))

    assert usage_totals(path) == (workers, workers * 2, 0)
    assert len(request_usage_rows(path)) == workers
