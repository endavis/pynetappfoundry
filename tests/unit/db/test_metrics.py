"""Tests for ``MetricDB.upsert_many`` (#1319)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from pynetappfoundry.db.metrics import MetricDB

_FULL: dict[str, Any] = {
    "read_ops": 1.0,
    "write_ops": 2.0,
    "read_latency": 3.0,
    "write_latency": 4.0,
    "read_throughput": 5.0,
    "write_throughput": 6.0,
}


class _Cfg:
    """Minimal Config-like object exposing ``db_dir``."""

    def __init__(self, db_dir: Path) -> None:
        self.db_dir = db_dir


@pytest.fixture
def db(tmp_path: Path) -> MetricDB:
    metric_db = MetricDB(_Cfg(tmp_path), db_name="m.db")  # type: ignore[arg-type]
    metric_db.create_table("t")
    return metric_db


def _rows(db: MetricDB) -> dict[int, dict[str, Any]]:
    cur = db.conn.execute('SELECT * FROM "t" ORDER BY timestamp')
    return {int(r["timestamp"]): dict(r) for r in cur.fetchall()}


def test_first_row_partial_then_full(db: MetricDB) -> None:
    db.upsert_many("t", [{"timestamp": 1, "read_ops": 9.0}, {"timestamp": 2, **_FULL}])
    rows = _rows(db)
    assert rows[1]["read_ops"] == 9.0
    assert rows[1]["write_ops"] is None
    assert rows[2]["write_throughput"] == 6.0


def test_first_row_full_then_later_partial(db: MetricDB) -> None:
    db.upsert_many("t", [{"timestamp": 1, **_FULL}, {"timestamp": 2, "write_ops": 7.0}])
    rows = _rows(db)
    assert rows[1]["read_latency"] == 3.0
    assert rows[2]["write_ops"] == 7.0
    assert rows[2]["read_ops"] is None


def test_all_values_stored(db: MetricDB) -> None:
    db.upsert_many("t", [{"timestamp": ts, **_FULL} for ts in (1, 2, 3)])
    rows = _rows(db)
    assert len(rows) == 3
    for row in rows.values():
        for key, value in _FULL.items():
            assert row[key] == value


def test_conflict_with_none_keeps_old_value(db: MetricDB) -> None:
    db.upsert_many("t", [{"timestamp": 1, **_FULL}])
    db.upsert_many("t", [{"timestamp": 1, "read_ops": None, "write_ops": 20.0}])
    row = _rows(db)[1]
    assert row["read_ops"] == 1.0
    assert row["write_ops"] == 20.0


def test_conflict_with_missing_key_keeps_old_value(db: MetricDB) -> None:
    db.upsert_many("t", [{"timestamp": 1, **_FULL}])
    db.upsert_many("t", [{"timestamp": 1, "write_ops": 20.0}])
    row = _rows(db)[1]
    assert row["read_ops"] == 1.0
    assert row["write_ops"] == 20.0


def test_empty_list_is_noop(db: MetricDB) -> None:
    db.upsert_many("t", [])
    assert _rows(db) == {}


def test_bad_column_name_raises(db: MetricDB) -> None:
    with pytest.raises(ValueError, match="Invalid column name"):
        db.upsert_many("t", [{"timestamp": 1, "read_ops) VALUES (1); --": 1.0}])
    assert _rows(db) == {}


def test_missing_timestamp_raises(db: MetricDB) -> None:
    with pytest.raises(ValueError, match="timestamp"):
        db.upsert_many("t", [{"timestamp": 1, "read_ops": 1.0}, {"read_ops": 2.0}])


def test_caller_dicts_not_mutated(db: MetricDB) -> None:
    first: dict[str, Any] = {"timestamp": 1, "read_ops": 9.0}
    second: dict[str, Any] = {"timestamp": 2, **_FULL}
    db.upsert_many("t", [first, second])
    assert first == {"timestamp": 1, "read_ops": 9.0}
    assert second == {"timestamp": 2, **_FULL}
