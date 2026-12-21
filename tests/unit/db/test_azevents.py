"""Tests for AzEventsDB."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from pynetappfoundry.db.azevents import AzEventsDB


@pytest.fixture
def mock_config(tmp_path: Path) -> MagicMock:
    """Create a mock config with db_dir."""
    config = MagicMock()
    config.db_dir = tmp_path
    return config


@pytest.fixture
def db(mock_config: MagicMock) -> Iterator[AzEventsDB]:
    """Open an AzEventsDB and close it afterwards."""
    with AzEventsDB(mock_config) as database:
        yield database


def _columns(conn: sqlite3.Connection) -> list[sqlite3.Row | tuple[object, ...]]:
    return conn.execute("PRAGMA table_info(maintenance_events)").fetchall()


class TestInit:
    """Database creation and schema."""

    def test_default_name(self, mock_config: MagicMock, tmp_path: Path) -> None:
        with AzEventsDB(mock_config):
            pass
        assert (tmp_path / "azevents.db").exists()

    def test_custom_name(self, mock_config: MagicMock, tmp_path: Path) -> None:
        with AzEventsDB(mock_config, db_name="custom.db"):
            pass
        assert (tmp_path / "custom.db").exists()
        assert not (tmp_path / "azevents.db").exists()

    def test_schema_version(self, db: AzEventsDB) -> None:
        row = db.conn.execute("SELECT version FROM _schema_version").fetchone()
        assert row["version"] == 3

    def test_columns_in_order(self, db: AzEventsDB) -> None:
        names = [row["name"] for row in _columns(db.conn)]  # type: ignore[call-overload]
        assert names == [n for n, _ in AzEventsDB.V1_COLUMNS + AzEventsDB.V2_COLUMNS]

    def test_primary_key_and_defaults(self, db: AzEventsDB) -> None:
        pks = {row["name"]: row["pk"] for row in _columns(db.conn)}  # type: ignore[call-overload]
        assert pks["cluster"] == 1
        assert pks["event_id"] == 2
        db.upsert_event({"event_id": "e1"})
        row = db.get_event_by_id("e1")
        assert row is not None
        assert row["event_id"] == "e1"
        assert row["cluster"] == "Unknown"
        assert row["node"] == "Unknown"
        assert row["type"] == "Unknown"


class TestUpgrade:
    """Upgrade from a v1 database."""

    def test_upgrade_from_v1(self, mock_config: MagicMock, tmp_path: Path) -> None:
        path = tmp_path / "azevents.db"
        cols = ", ".join(f"{n} {t}" for n, t in AzEventsDB.V1_COLUMNS)
        conn = sqlite3.connect(path)
        try:
            conn.execute(f"CREATE TABLE maintenance_events ({cols})")
            conn.execute("INSERT INTO maintenance_events (event_id, cluster) VALUES ('old', 'c0')")
            conn.commit()
        finally:
            conn.close()

        with AzEventsDB(mock_config) as db:
            version = db.conn.execute("SELECT version FROM _schema_version").fetchone()
            assert version["version"] == 3
            info = {row["name"]: row["type"] for row in _columns(db.conn)}  # type: ignore[call-overload]
            for name, col_type in AzEventsDB.V2_COLUMNS:
                assert info[name] == col_type.split()[0]
            row = db.get_event_by_id("old")
            assert row is not None
            assert row["cluster"] == "c0"
            assert row["cifs_transition_ms"] is None


class TestQueries:
    """Upsert and lookups."""

    def test_upsert_inserts_then_updates(self, db: AzEventsDB) -> None:
        db.upsert_event({"event_id": "e1", "cluster": "c1", "node": "n1"})
        db.upsert_event({"event_id": "e1", "cluster": "c1", "node": "n2"})
        count = db.conn.execute("SELECT COUNT(*) AS n FROM maintenance_events").fetchone()["n"]
        assert count == 1
        row = db.get_event_by_id("e1")
        assert row is not None
        assert row["node"] == "n2"
        assert row["cluster"] == "c1"

    def test_get_event_by_id(self, db: AzEventsDB) -> None:
        db.upsert_event({"event_id": "e1", "cluster": "c1"})
        db.upsert_event({"event_id": "e2", "cluster": "c2"})
        row = db.get_event_by_id("e2")
        assert row is not None
        assert row["cluster"] == "c2"
        assert db.get_event_by_id("missing") is None

    def test_by_cluster_and_node(self, db: AzEventsDB) -> None:
        db.upsert_event({"event_id": "e1", "cluster": "c1", "node": "n1"})
        db.upsert_event({"event_id": "e2", "cluster": "c2", "node": "n2"})
        assert [r["event_id"] for r in db.get_events_by_cluster("c1")] == ["e1"]
        assert [r["event_id"] for r in db.get_events_by_cluster("c2")] == ["e2"]
        assert db.get_events_by_cluster("nope") == []
        assert [r["event_id"] for r in db.get_events_by_node("n2")] == ["e2"]
        assert [r["event_id"] for r in db.get_events_by_node("n1")] == ["e1"]
        assert db.get_events_by_node("nope") == []

    def test_between_datetimes(self, db: AzEventsDB) -> None:
        db.upsert_event({"event_id": "early", "az_maint_started": datetime(2024, 3, 1, 0, 0, 0)})
        db.upsert_event({"event_id": "start", "az_maint_started": datetime(2024, 3, 10, 0, 0, 0)})
        db.upsert_event({"event_id": "mid", "az_maint_started": datetime(2024, 3, 15, 10, 0, 0)})
        db.upsert_event({"event_id": "end", "az_maint_started": datetime(2024, 3, 20, 0, 0, 0)})
        db.upsert_event({"event_id": "late", "az_maint_started": datetime(2024, 4, 1, 0, 0, 0)})
        db.upsert_event({"event_id": "other", "az_maint_complete": datetime(2024, 3, 15, 0, 0, 0)})
        start = datetime(2024, 3, 10, 0, 0, 0)
        end = datetime(2024, 3, 20, 0, 0, 0)

        rows = db.get_events_between_datetimes("az_maint_started", start, end)
        assert sorted(r["event_id"] for r in rows) == ["end", "mid", "start"]

        rows = db.get_events_between_datetimes("az_maint_complete", start, end)
        assert [r["event_id"] for r in rows] == ["other"]

    def test_datetimes_come_back_as_iso_strings(self, db: AzEventsDB) -> None:
        # Documented contract (#1172): datetime columns are stored and returned
        # as ISO-8601 strings; no converters are applied on read.
        db.upsert_event({"event_id": "e1", "az_maint_started": datetime(2024, 3, 15, 10, 0, 0)})
        row = db.get_event_by_id("e1")
        assert row is not None
        assert row["az_maint_started"] == "2024-03-15T10:00:00"

    def test_text_columns_ignore_global_converters(
        self, mock_config: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A process-global converter for TEXT must never reach this DB (#1172).
        monkeypatch.setitem(sqlite3.converters, "TEXT", lambda b: "converted")
        with AzEventsDB(mock_config) as database:
            database.upsert_event({"event_id": "e1", "az_maint_started": datetime(2024, 3, 15, 10)})
            row = database.get_event_by_id("e1")
        assert row is not None
        assert row["az_maint_started"] == "2024-03-15T10:00:00"
        assert row["event_id"] == "e1"


class TestPerCluster:
    """The same event id on two clusters is two rows (#1337)."""

    def test_same_event_id_two_clusters(self, db: AzEventsDB) -> None:
        db.upsert_event({"event_id": "e1", "cluster": "c1", "node": "n1"})
        db.upsert_event({"event_id": "e1", "cluster": "c2", "node": "n2"})
        db.upsert_event({"event_id": "e1", "cluster": "c2", "node": "n3"})
        assert [r["node"] for r in db.get_events_by_cluster("c1")] == ["n1"]
        assert [r["node"] for r in db.get_events_by_cluster("c2")] == ["n3"]

    def test_lookup_by_id_and_cluster(self, db: AzEventsDB) -> None:
        db.upsert_event({"event_id": "e1", "cluster": "c1", "node": "n1"})
        db.upsert_event({"event_id": "e1", "cluster": "c2", "node": "n2"})
        row = db.get_event_by_id("e1", "c2")
        assert row is not None
        assert row["node"] == "n2"
        assert db.get_event_by_id("e1", "c3") is None

    def test_lookup_by_id_alone(self, db: AzEventsDB) -> None:
        db.upsert_event({"event_id": "e1", "cluster": "c2", "node": "n2"})
        db.upsert_event({"event_id": "e1", "cluster": "c1", "node": "n1"})
        row = db.get_event_by_id("e1")
        assert row is not None
        assert row["cluster"] == "c1"
        assert [r["cluster"] for r in db.get_events_by_event_id("e1")] == ["c1", "c2"]
        assert db.get_events_by_event_id("missing") == []

    def test_missing_cluster_stored_as_unknown(self, db: AzEventsDB) -> None:
        db.upsert_event({"event_id": "e1"})
        db.upsert_event({"event_id": "e1", "node": "n1"})
        rows = db.get_events_by_event_id("e1")
        assert len(rows) == 1
        assert rows[0]["cluster"] == "Unknown"
        assert rows[0]["node"] == "n1"

    def test_event_id_required(self, db: AzEventsDB) -> None:
        with pytest.raises(ValueError, match="event_id"):
            db.upsert_event({"cluster": "c1"})


class TestColumnAllowlist:
    """Column names come from fixed lists, values are bound (#1337)."""

    @pytest.mark.parametrize(
        ("status", "column"),
        [
            ("scheduled", "az_maint_scheduled"),
            ("started", "az_maint_started"),
            ("complete", "az_maint_complete"),
        ],
    )
    def test_status_column(self, status: str, column: str) -> None:
        assert AzEventsDB.status_column(status) == column
        assert column in AzEventsDB._all_column_names()

    @pytest.mark.parametrize("status", [None, "", "bogus", "x = 1; DROP TABLE maintenance_events"])
    def test_status_column_rejects_other_values(self, status: str | None) -> None:
        assert AzEventsDB.status_column(status) is None

    def test_upsert_rejects_unknown_column(self, db: AzEventsDB) -> None:
        with pytest.raises(ValueError, match="Unknown maintenance event fields"):
            db.upsert_event({"event_id": "e1", "node) VALUES ('x'); --": "y"})
        assert db.conn.execute("SELECT COUNT(*) FROM maintenance_events").fetchone()[0] == 0

    def test_value_with_sql_is_bound(self, db: AzEventsDB) -> None:
        payload = "n1'); DROP TABLE maintenance_events; --"
        db.upsert_event({"event_id": "e1", "cluster": "c1", "node": payload})
        row = db.get_event_by_id("e1", "c1")
        assert row is not None
        assert row["node"] == payload

    def test_between_rejects_non_timestamp_field(self, db: AzEventsDB) -> None:
        now = datetime(2024, 1, 1)
        for field in ("node", "1=1; --", "event_id"):
            with pytest.raises(ValueError, match="Not a timestamp column"):
                db.get_events_between_datetimes(field, now, now)

    def test_datetime_columns_are_real_columns(self) -> None:
        assert AzEventsDB._all_column_names() >= AzEventsDB.DATETIME_COLUMNS


def _make_v1(path: Path, rows: list[tuple[str, str | None]]) -> None:
    cols = ", ".join(f"{n} {t}" for n, t in AzEventsDB.V1_COLUMNS)
    conn = sqlite3.connect(path)
    try:
        conn.execute(f"CREATE TABLE maintenance_events ({cols})")
        for event_id, cluster in rows:
            conn.execute(
                "INSERT INTO maintenance_events (event_id, cluster, node) VALUES (?, ?, 'n')",
                (event_id, cluster),
            )
        conn.commit()
    finally:
        conn.close()


class TestMigration:
    """v1 and v2 databases move to the composite key without losing rows (#1337)."""

    def test_v1_rows_survive_and_key_changes(self, mock_config: MagicMock, tmp_path: Path) -> None:
        _make_v1(tmp_path / "azevents.db", [("a", "c1"), ("b", None)])
        with AzEventsDB(mock_config) as db:
            pks = {r["name"]: r["pk"] for r in _columns(db.conn)}  # type: ignore[call-overload]
            assert (pks["cluster"], pks["event_id"]) == (1, 2)
            assert [r["event_id"] for r in db.get_events_by_cluster("c1")] == ["a"]
            assert [r["event_id"] for r in db.get_events_by_cluster("Unknown")] == ["b"]
            db.upsert_event({"event_id": "a", "cluster": "c2"})
            assert len(db.get_events_by_event_id("a")) == 2

    def test_v2_database_upgrades_to_v3(self, mock_config: MagicMock, tmp_path: Path) -> None:
        path = tmp_path / "azevents.db"
        _make_v1(path, [("a", "c1")])
        conn = sqlite3.connect(path)
        try:
            for name, col_type in AzEventsDB.V2_COLUMNS:
                conn.execute(f"ALTER TABLE maintenance_events ADD COLUMN {name} {col_type}")
            conn.execute("UPDATE maintenance_events SET cifs_transition_ms = 42")
            conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
            conn.execute("INSERT INTO _schema_version VALUES (2)")
            conn.commit()
        finally:
            conn.close()
        with AzEventsDB(mock_config) as db:
            row = db.get_event_by_id("a", "c1")
            assert row is not None
            assert row["cifs_transition_ms"] == 42
            assert db.conn.execute("SELECT version FROM _schema_version").fetchone()[0] == 3

    def test_reopen_upgraded_database(self, mock_config: MagicMock, tmp_path: Path) -> None:
        _make_v1(tmp_path / "azevents.db", [("a", "c1")])
        with AzEventsDB(mock_config):
            pass
        with AzEventsDB(mock_config) as db:
            assert [r["event_id"] for r in db.get_events_by_cluster("c1")] == ["a"]

    def test_upgrade_to_v2_rerun_is_safe(self, mock_config: MagicMock, tmp_path: Path) -> None:
        _make_v1(tmp_path / "azevents.db", [("a", "c1")])
        with AzEventsDB(mock_config) as db:
            before = [r["name"] for r in _columns(db.conn)]  # type: ignore[call-overload]
            db._upgrade_to_v2()
            db._upgrade_to_v2()
            assert [r["name"] for r in _columns(db.conn)] == before  # type: ignore[call-overload]

    def test_upgrade_to_v3_rerun_is_safe(self, mock_config: MagicMock, tmp_path: Path) -> None:
        _make_v1(tmp_path / "azevents.db", [("a", "c1")])
        with AzEventsDB(mock_config) as db:
            db._upgrade_to_v3()
            db._upgrade_to_v3()
            assert [r["event_id"] for r in db.get_events_by_cluster("c1")] == ["a"]

    def test_upgrade_to_v2_partial_columns(self, mock_config: MagicMock, tmp_path: Path) -> None:
        # An earlier attempt added some v2 columns before failing.
        path = tmp_path / "azevents.db"
        _make_v1(path, [("a", "c1")])
        conn = sqlite3.connect(path)
        try:
            conn.execute("ALTER TABLE maintenance_events ADD COLUMN lif_failover_start TEXT")
            conn.commit()
        finally:
            conn.close()
        with AzEventsDB(mock_config) as db:
            names = {r["name"] for r in _columns(db.conn)}  # type: ignore[call-overload]
            assert {n for n, _ in AzEventsDB.V2_COLUMNS} <= names

    def test_leftover_new_table_is_replaced(self, mock_config: MagicMock, tmp_path: Path) -> None:
        path = tmp_path / "azevents.db"
        _make_v1(path, [("a", "c1")])
        conn = sqlite3.connect(path)
        try:
            conn.execute("CREATE TABLE maintenance_events_new (junk TEXT)")
            conn.commit()
        finally:
            conn.close()
        with AzEventsDB(mock_config) as db:
            assert [r["event_id"] for r in db.get_events_by_cluster("c1")] == ["a"]
            tables = {
                r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            assert "maintenance_events_new" not in tables


def test_no_datetime_column_converters_registered() -> None:
    """The module must not register global converters named after its columns (#1172)."""
    skip = {"event_id", "cluster", "node", "type"}
    names = {
        name.upper()
        for name, col_type in AzEventsDB.V1_COLUMNS + AzEventsDB.V2_COLUMNS
        if col_type.split()[0] == "TEXT" and name not in skip
    }
    assert names
    assert not names & set(sqlite3.converters)
