import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from story_audiobook.token_usage import UsageRow, record_usage, usage_rows, usage_totals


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
