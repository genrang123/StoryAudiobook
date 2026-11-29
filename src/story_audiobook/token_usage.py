import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class UsageRow:
    kind: str
    requests: int | None
    incoming: int
    outgoing: int
    missing: int


@contextmanager
def _open(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        # Keep the old schema so an older app can still read and increment these totals.
        db.execute("CREATE TABLE IF NOT EXISTS totals (id INTEGER PRIMARY KEY, "
                   "input INTEGER NOT NULL, output INTEGER NOT NULL, missing INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS attempts (kind TEXT NOT NULL, "
                   "recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                   "input INTEGER, output INTEGER)")
        yield db


def record_usage(path: Path, kind: str, incoming: int | None,
                 outgoing: int | None) -> tuple[int, int, int]:
    """Record one UTC-timestamped attempt and return the updated library totals."""
    if kind == "legacy":
        raise ValueError("'legacy' is reserved for unclassified totals")

    with _open(path) as db:
        db.execute("INSERT INTO attempts (kind,input,output) VALUES (?,?,?)",
                   (kind, incoming, outgoing))
        db.execute("INSERT INTO totals VALUES (1,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                   "input=input+excluded.input, output=output+excluded.output, "
                   "missing=missing+excluded.missing",
                   (incoming or 0, outgoing or 0, int(incoming is None or outgoing is None)))
        totals = _read_totals(db)
        assert totals is not None
        return totals


def _read_totals(db: sqlite3.Connection) -> tuple[int, int, int] | None:
    return db.execute("SELECT input,output,missing FROM totals WHERE id=1").fetchone()


def usage_totals(path: Path) -> tuple[int, int, int]:
    """Return recorded input, output, and missing-usage counts without scanning attempts."""
    with _open(path) as db:
        return _read_totals(db) or (0, 0, 0)


def usage_rows(path: Path) -> list[UsageRow]:
    """Rank operations by known tokens and report requests with either count missing."""
    with _open(path) as db:
        db.execute("BEGIN")
        totals = _read_totals(db)
        rows = [UsageRow(*values) for values in db.execute(
            "SELECT kind,COUNT(*),COALESCE(SUM(input),0),COALESCE(SUM(output),0),"
            "SUM(input IS NULL OR output IS NULL) FROM attempts GROUP BY kind"
        )]

    if totals is not None:
        # Both versions increment totals, but only new writes create attempt rows.
        legacy = (totals[0] - sum(row.incoming for row in rows),
                  totals[1] - sum(row.outgoing for row in rows),
                  totals[2] - sum(row.missing for row in rows))
        if any(legacy) or not rows:
            rows.append(UsageRow("legacy", None, *legacy))
    return sorted(rows, key=lambda row: (-(row.incoming + row.outgoing), row.kind))
