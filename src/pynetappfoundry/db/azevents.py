"""Azure maintenance events database."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar

from pynetappfoundry.db.base import SQLiteDB, adapt_datetime
lazy from pynetappfoundry.core.fs import ensure_parent

if TYPE_CHECKING:
    from pynetappfoundry.core.config import Config

# Adapter for writes only: no converters are registered, reads return ISO strings.
sqlite3.register_adapter(datetime, adapt_datetime)


class AzEventsDB(SQLiteDB):
    """SQLite database for storing Azure maintenance events.

    Datetime columns are stored and returned as ISO-8601 strings. ``datetime``
    values passed in are adapted to ISO strings on write; no converters run on read.
    """

    SCHEMA_VERSION: ClassVar[int] = 3

    # V1 columns (original schema)
    V1_COLUMNS: ClassVar[list[tuple[str, str]]] = [
        ("event_id", "TEXT PRIMARY KEY"),
        ("cluster", "TEXT DEFAULT 'Unknown'"),
        ("node", "TEXT DEFAULT 'Unknown'"),
        ("type", "TEXT DEFAULT 'Unknown'"),
        ("az_maint_not_before", "TEXT"),
        ("az_maint_scheduled", "TEXT"),
        ("az_maint_started", "TEXT"),
        ("az_maint_complete", "TEXT"),
        ("node_takeover_complete", "TEXT"),
        ("node_reboot_starts", "TEXT"),
        ("node_reboot_complete", "TEXT"),
        ("node_ready_for_giveback", "TEXT"),
        ("node_giveback_starts", "TEXT"),
        ("node_giveback_complete", "TEXT"),
    ]

    # V2 columns (SMB client impact tracking)
    V2_COLUMNS: ClassVar[list[tuple[str, str]]] = [
        ("lif_failover_start", "TEXT"),
        ("lif_failover_complete", "TEXT"),
        ("cifs_transition_ms", "INTEGER"),
        ("cifs_witness_time", "TEXT"),
        ("cifs_witness_clients", "INTEGER"),
        ("aggr_giveback_start", "TEXT"),
        ("aggr_giveback_complete", "TEXT"),
    ]

    # Maps the status parameter of a scheduled-event EMS message to its column.
    # This is the only route from EMS text to a column name.
    STATUS_COLUMNS: ClassVar[dict[str, str]] = {
        "scheduled": "az_maint_scheduled",
        "started": "az_maint_started",
        "complete": "az_maint_complete",
    }

    # Columns that hold a timestamp and may be used as a range filter.
    DATETIME_COLUMNS: ClassVar[frozenset[str]] = frozenset(
        {
            "az_maint_not_before",
            "az_maint_scheduled",
            "az_maint_started",
            "az_maint_complete",
            "node_takeover_complete",
            "node_reboot_starts",
            "node_reboot_complete",
            "node_ready_for_giveback",
            "node_giveback_starts",
            "node_giveback_complete",
            "lif_failover_start",
            "lif_failover_complete",
            "cifs_witness_time",
            "aggr_giveback_start",
            "aggr_giveback_complete",
        }
    )

    _TABLE: ClassVar[str] = "maintenance_events"

    @classmethod
    def status_column(cls, status: str | None) -> str | None:
        """Return the column for an EMS status value, or None if it is not allowed.

        Args:
            status: The ``status`` parameter of a scheduled-event EMS message.

        Returns:
            The column name from the fixed allowlist, or None for any other value.
        """
        if status is None:
            return None
        return cls.STATUS_COLUMNS.get(status)

    @classmethod
    def _all_column_names(cls) -> frozenset[str]:
        """Return every column name of the current schema."""
        return frozenset(name for name, _ in cls.V1_COLUMNS + cls.V2_COLUMNS)

    @classmethod
    def _current_columns_sql(cls) -> str:
        """Return the column and key definitions of the current schema.

        The key is ``(cluster, event_id)``: Azure may reuse an event id on
        another cluster, and each cluster needs its own row.
        """
        overrides = {
            "event_id": "TEXT NOT NULL",
            "cluster": "TEXT NOT NULL DEFAULT 'Unknown'",
        }
        defs = [
            f"{name} {overrides.get(name, col_type)}"
            for name, col_type in cls.V1_COLUMNS + cls.V2_COLUMNS
        ]
        defs.append("PRIMARY KEY (cluster, event_id)")
        return ", ".join(defs)

    def __init__(self, config: Config, db_name: str = "azevents.db") -> None:
        """Initialize the Azure events database.

        Args:
            config: Configuration object with db_dir path.
            db_name: Name of the database file.
        """
        db_location = config.db_dir / db_name
        ensure_parent(db_location)
        self.conn = sqlite3.connect(db_location)
        self.conn.row_factory = sqlite3.Row  # Enables dictionary-like access
        self._init_db()

    def _create_schema(self) -> None:
        """Create the maintenance_events table with current schema."""
        self.conn.execute(f"CREATE TABLE {self._TABLE} ({self._current_columns_sql()})")

    def _table_columns(self) -> dict[str, int]:
        """Return the table's column names mapped to their primary-key position."""
        rows = self.conn.execute(f"PRAGMA table_info({self._TABLE})").fetchall()
        return {row["name"]: int(row["pk"]) for row in rows}

    def _upgrade_to_v2(self) -> None:
        """Add SMB client impact tracking columns, skipping any already present."""
        existing = self._table_columns()
        for col_name, col_type in self.V2_COLUMNS:
            if col_name in existing:
                continue
            # For ALTER TABLE, use simple type (no DEFAULT, no constraints)
            simple_type = col_type.split()[0]  # Gets TEXT, INTEGER, etc.
            self.conn.execute(f"ALTER TABLE {self._TABLE} ADD COLUMN {col_name} {simple_type}")

    def _upgrade_to_v3(self) -> None:
        """Key events by ``(cluster, event_id)`` instead of ``event_id`` alone.

        Rebuilds the table and copies every row. Safe to rerun: a table that
        already has the composite key is left alone, and a ``maintenance_events_new``
        left behind by an earlier attempt is dropped first.
        """
        columns = self._table_columns()
        if not columns:
            self._create_schema()
            return
        if columns.get("cluster", 0) > 0 and columns.get("event_id", 0) > 0:
            return
        for name, _ in self.V2_COLUMNS:
            if name not in columns:
                self._upgrade_to_v2()
                break
        names = [name for name, _ in self.V1_COLUMNS + self.V2_COLUMNS]
        select = ", ".join(
            "COALESCE(cluster, 'Unknown')" if name == "cluster" else name for name in names
        )
        new = f"{self._TABLE}_new"
        self.conn.execute(f"DROP TABLE IF EXISTS {new}")
        self.conn.execute(f"CREATE TABLE {new} ({self._current_columns_sql()})")
        self.conn.execute(
            f"INSERT INTO {new} ({', '.join(names)}) SELECT {select} FROM {self._TABLE}"
        )
        self.conn.execute(f"DROP TABLE {self._TABLE}")
        self.conn.execute(f"ALTER TABLE {new} RENAME TO {self._TABLE}")

    def upsert_event(self, event: dict[str, Any]) -> None:
        """Insert or update a maintenance event, keyed by cluster and event id.

        A missing ``cluster`` is stored as ``'Unknown'``.

        Args:
            event: Dictionary with event fields.

        Raises:
            ValueError: If ``event_id`` is missing or a key is not a column.
        """
        unknown = set(event) - self._all_column_names()
        if unknown:
            raise ValueError(f"Unknown maintenance event fields: {sorted(unknown)}")
        if "event_id" not in event:
            raise ValueError("A maintenance event needs an event_id")
        values = dict(event)
        if values.get("cluster") is None:
            values["cluster"] = "Unknown"

        columns = ", ".join(values)
        placeholders = ", ".join(f":{key}" for key in values)
        updates = ", ".join(
            f"{key}=excluded.{key}" for key in values if key not in ("cluster", "event_id")
        )
        conflict = f"DO UPDATE SET {updates}" if updates else "DO NOTHING"

        sql = f"""
            INSERT INTO {self._TABLE} ({columns})
            VALUES ({placeholders})
            ON CONFLICT(cluster, event_id) {conflict}
        """

        with self.conn:
            self.conn.execute(sql, values)

    def get_event_by_id(self, event_id: str, cluster: str | None = None) -> sqlite3.Row | None:
        """Get an event by its ID.

        Args:
            event_id: The event ID to look up.
            cluster: Cluster the event belongs to. Without it, the match with
                the lowest cluster name is returned; use
                :meth:`get_events_by_event_id` to see them all.

        Returns:
            The event row or None if not found.
        """
        cur = self.conn.cursor()
        if cluster is None:
            cur.execute(
                f"SELECT * FROM {self._TABLE} WHERE event_id = ? ORDER BY cluster LIMIT 1",
                (event_id,),
            )
        else:
            cur.execute(
                f"SELECT * FROM {self._TABLE} WHERE event_id = ? AND cluster = ?",
                (event_id, cluster),
            )
        result: sqlite3.Row | None = cur.fetchone()
        return result

    def get_events_by_event_id(self, event_id: str) -> list[sqlite3.Row]:
        """Get every row with an event ID, one per cluster.

        Args:
            event_id: The event ID to look up.

        Returns:
            Matching rows ordered by cluster.
        """
        cur = self.conn.cursor()
        cur.execute(f"SELECT * FROM {self._TABLE} WHERE event_id = ? ORDER BY cluster", (event_id,))
        return cur.fetchall()

    def get_events_by_cluster(self, cluster: str) -> list[sqlite3.Row]:
        """Get all events for a cluster.

        Args:
            cluster: Cluster name to filter by.

        Returns:
            List of matching events.
        """
        cur = self.conn.cursor()
        cur.execute("SELECT * FROM maintenance_events WHERE cluster = ?", (cluster,))
        return cur.fetchall()

    def get_events_by_node(self, node: str) -> list[sqlite3.Row]:
        """Get all events for a node.

        Args:
            node: Node name to filter by.

        Returns:
            List of matching events.
        """
        cur = self.conn.cursor()
        cur.execute("SELECT * FROM maintenance_events WHERE node = ?", (node,))
        return cur.fetchall()

    def get_events_between_datetimes(
        self,
        field: str,
        start_datetime: datetime,
        end_datetime: datetime,
    ) -> list[sqlite3.Row]:
        """Get events within a time range for a specific field.

        Args:
            field: Date field to filter on.
            start_datetime: Start of time range.
            end_datetime: End of time range.

        Returns:
            List of matching events.

        Raises:
            ValueError: If ``field`` is not a timestamp column.
        """
        if field not in self.DATETIME_COLUMNS:
            raise ValueError(f"Not a timestamp column: {field!r}")
        query = f"SELECT * FROM {self._TABLE} WHERE {field} BETWEEN ? AND ?"
        cur = self.conn.cursor()
        cur.execute(query, (start_datetime, end_datetime))
        return cur.fetchall()
