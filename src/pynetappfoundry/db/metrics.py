"""Metrics database for storing time-series data."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar

from pynetappfoundry.db.base import SQLiteDB, adapt_datetime, convert_datetime
lazy from pynetappfoundry.core.fs import ensure_parent

if TYPE_CHECKING:
    from pynetappfoundry.core.config import Config

# Register converters for this module
sqlite3.register_adapter(datetime, adapt_datetime)
sqlite3.register_converter("timestamp", convert_datetime)

# Pattern for valid table names: alphanumeric, underscores, hyphens, dots
# Must start with a letter or underscore, max 512 characters
_TABLE_NAME_PATTERN = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_.\-]{0,511}$")

# Pattern for valid column names (identifiers interpolated into SQL)
_COLUMN_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _validate_table_name(table_name: str) -> None:
    """Validate a table name to prevent SQL injection.

    Args:
        table_name: The table name to validate.

    Raises:
        ValueError: If the table name is invalid.
    """
    if not _TABLE_NAME_PATTERN.match(table_name):
        raise ValueError(
            f"Invalid table name: {table_name!r}. "
            "Table names must start with a letter or underscore, "
            "contain only alphanumeric characters, underscores, hyphens, or dots, "
            "and be at most 512 characters."
        )


class MetricDB(SQLiteDB):
    """SQLite database for storing metrics data.

    Note: MetricDB creates tables dynamically per cluster/metric, so there's
    no fixed schema at initialization. The _create_schema method is empty
    but required by the base class contract.
    """

    SCHEMA_VERSION: ClassVar[int] = 1

    def __init__(self, config: Config, db_name: str = "metrics.db") -> None:
        """Initialize the metrics database.

        Args:
            config: Configuration object with db_dir path.
            db_name: Name of the database file.
        """
        self.db_location = config.db_dir / db_name
        ensure_parent(self.db_location)
        self.conn = sqlite3.connect(self.db_location, detect_types=sqlite3.PARSE_DECLTYPES)
        self.conn.row_factory = sqlite3.Row  # Enables dictionary-like access
        self._init_db()

    def _create_schema(self) -> None:
        """Create the database schema.

        MetricDB creates tables dynamically per cluster/metric via create_table(),
        so there's no fixed schema to create at initialization.
        """
        # No fixed tables - tables are created dynamically via create_table()

    def create_table(self, table_name: str) -> None:
        """Create a metrics table if it doesn't exist.

        Args:
            table_name: Name of the table to create.

        Raises:
            ValueError: If the table name is invalid.
        """
        _validate_table_name(table_name)
        cur = self.conn.cursor()
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        )
        if cur.fetchone() is None:
            sql = f'''
                    CREATE TABLE IF NOT EXISTS "{table_name}" (
                        timestamp TEXT PRIMARY KEY,
                        read_ops REAL,
                        write_ops REAL,
                        read_latency REAL,
                        write_latency REAL,
                        read_throughput REAL,
                        write_throughput REAL
                    )
                '''
            with self.conn:
                self.conn.execute(sql)

    def upsert_data(self, table_name: str, data: dict[str, Any]) -> None:
        """Insert or update a single row of data.

        Args:
            table_name: Target table name.
            data: Dictionary of column/value pairs.

        Raises:
            ValueError: If the table name is invalid.
        """
        _validate_table_name(table_name)
        columns = ", ".join(data.keys())
        placeholders = ", ".join(f":{key}" for key in data)
        updates = ", ".join(f"{key}=excluded.{key}" for key in data)

        sql = f'''
            INSERT INTO "{table_name}" ({columns})
            VALUES ({placeholders})
            ON CONFLICT(timestamp) DO UPDATE SET
            {updates}
        '''

        with self.conn:
            self.conn.execute(sql, data)

    def upsert_many(self, table_name: str, all_data: list[dict[str, Any]]) -> None:
        """Insert or update multiple rows of data.

        The column list is the union of the keys of every row, in first-seen
        order. A row missing a column is stored with NULL for it (the caller's
        dicts are not modified). On a timestamp conflict a NULL incoming value
        never overwrites a stored value: ``COALESCE(excluded.col, table.col)``
        keeps the old one.

        Args:
            table_name: Target table name.
            all_data: List of dictionaries with column/value pairs. Every row
                must contain ``"timestamp"``. An empty list is a no-op.

        Raises:
            ValueError: If the table name or a column name is invalid, or a
                row has no ``"timestamp"``.
        """
        _validate_table_name(table_name)
        if not all_data:
            return
        columns: list[str] = []
        for row in all_data:
            if "timestamp" not in row:
                raise ValueError(f"Row is missing the 'timestamp' key: {row!r}")
            for key in row:
                if key not in columns:
                    columns.append(key)
        for column in columns:
            if not _COLUMN_NAME_PATTERN.match(column):
                raise ValueError(
                    f"Invalid column name: {column!r}. "
                    "Column names must start with a letter or underscore and "
                    "contain only alphanumeric characters or underscores."
                )
        rows = [{column: row.get(column) for column in columns} for row in all_data]
        placeholders = ", ".join(f":{column}" for column in columns)
        updates = ", ".join(
            f'{column}=COALESCE(excluded.{column}, "{table_name}".{column})'
            for column in columns
            if column != "timestamp"
        )
        conflict = f"DO UPDATE SET {updates}" if updates else "DO NOTHING"

        sql = f'''
            INSERT INTO "{table_name}" ({", ".join(columns)})
            VALUES ({placeholders})
            ON CONFLICT(timestamp) {conflict}
        '''
        with self.conn:
            self.conn.executemany(sql, rows)
