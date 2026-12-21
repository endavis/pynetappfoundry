"""Base database utilities."""

from __future__ import annotations

import sqlite3
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import ClassVar, Self


class SchemaUpgradeError(Exception):
    """Raised when a schema upgrade fails.

    Args:
        message: What failed, naming the database file.
        hint: Optional recovery advice for the user.
    """

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint


class SQLiteDB(ABC):
    """Abstract base class for SQLite databases with version-based migrations.

    Provides automatic schema versioning and migration support. Subclasses must:
    - Set SCHEMA_VERSION class variable to current schema version
    - Implement _create_schema() for new database creation
    - Implement _upgrade_to_v{N}() methods for each version upgrade

    Example:
        class MyDB(SQLiteDB):
            SCHEMA_VERSION = 2

            def _create_schema(self) -> None:
                self.conn.execute("CREATE TABLE ...")

            def _upgrade_to_v2(self) -> None:
                self.conn.execute("ALTER TABLE ...")
    """

    SCHEMA_VERSION: ClassVar[int] = 1
    #: True for a derived cache that is safe to delete and refetch. Nothing is
    #: ever deleted automatically; this only selects the recovery hint.
    REBUILDABLE: ClassVar[bool] = False
    conn: sqlite3.Connection

    def _db_file(self) -> str:
        """Return the main database file path, or a label for in-memory databases."""
        try:
            row = self.conn.execute(
                "SELECT file FROM pragma_database_list WHERE name='main'"
            ).fetchone()
        except sqlite3.Error:
            return "in-memory database"
        if row is None or not row[0]:
            return "in-memory database"
        return str(row[0])

    def _recovery_hint(self) -> str:
        """Return recovery advice for a database that cannot be opened."""
        db_file = self._db_file()
        if self.REBUILDABLE:
            return f"The file is a rebuildable cache: delete {db_file} and refetch the data."
        return (
            f"{db_file} holds data that cannot be refetched and is never deleted "
            "automatically; restore it from a backup or move it aside yourself."
        )

    def _schema_error(self, message: str) -> SchemaUpgradeError:
        """Build a SchemaUpgradeError naming the database file, with a recovery hint."""
        return SchemaUpgradeError(
            f"{message} (database: {self._db_file()})", hint=self._recovery_hint()
        )

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        """Run the body in one explicit ``BEGIN IMMEDIATE`` transaction.

        Disabling the implicit transaction handling lets DDL take part in the
        transaction, so a failure rolls back every statement. The connection's
        original ``isolation_level`` is restored afterwards.
        """
        original = self.conn.isolation_level
        self.conn.isolation_level = None
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.conn.execute("COMMIT")
            except BaseException:
                if self.conn.in_transaction:
                    self.conn.execute("ROLLBACK")
                raise
        finally:
            self.conn.isolation_level = original

    def _has_version_row(self) -> bool:
        """Return True if a ``_schema_version`` table with a row exists."""
        cursor = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='_schema_version'"
        )
        if cursor.fetchone() is None:
            return False
        return self.conn.execute("SELECT version FROM _schema_version").fetchone() is not None

    def _init_db(self) -> None:
        """Initialize database, creating schema or running migrations as needed.

        Call this in __init__ after establishing the connection.
        """
        current_version = self._get_schema_version()
        if current_version == self.SCHEMA_VERSION:
            return

        if current_version > self.SCHEMA_VERSION:
            raise self._schema_error(
                f"Database version {current_version} is newer than "
                f"supported version {self.SCHEMA_VERSION}. Downgrade not supported."
            )

        if current_version == 0:
            # New database; another process may create it first.
            with self._transaction():
                if self._get_schema_version() == 0:
                    self._create_schema()
                    self._set_schema_version(self.SCHEMA_VERSION)
                    return
            # Another process won the race; re-evaluate against its version.
            self._init_db()
            return

        self._run_upgrades(current_version)

    def _get_schema_version(self) -> int:
        """Get the current schema version from the database.

        Returns:
            0 for new database, 1 for existing database without version table,
            or the actual version number.
        """
        cursor = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='_schema_version'"
        )
        if cursor.fetchone() is None:
            # Check if database has any tables (existing pre-migration DB)
            if self._has_existing_tables():
                return 1  # Treat as v1
            return 0  # New database

        cursor = self.conn.execute("SELECT version FROM _schema_version")
        row = cursor.fetchone()
        if row is None:
            return 1
        return int(row[0])

    def _set_schema_version(self, version: int) -> None:
        """Set the schema version in the database.

        Args:
            version: The version number to set.
        """
        self.conn.execute("CREATE TABLE IF NOT EXISTS _schema_version (version INTEGER NOT NULL)")
        self.conn.execute("DELETE FROM _schema_version")
        self.conn.execute("INSERT INTO _schema_version (version) VALUES (?)", (version,))

    def _has_existing_tables(self) -> bool:
        """Check if the database has any user tables.

        Returns:
            True if tables exist (excluding sqlite internal tables).
        """
        cursor = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' AND name != '_schema_version'"
        )
        return cursor.fetchone() is not None

    def _run_upgrades(self, from_version: int) -> None:
        """Run all required upgrades from from_version to SCHEMA_VERSION.

        Args:
            from_version: The current database version.

        Raises:
            SchemaUpgradeError: If an upgrade method is missing or fails.
        """
        no_version_row = not self._has_version_row()
        for target_version in range(from_version + 1, self.SCHEMA_VERSION + 1):
            method_name = f"_upgrade_to_v{target_version}"
            upgrade_method = getattr(self, method_name, None)

            if upgrade_method is None:
                raise self._schema_error(
                    f"Missing upgrade method {method_name} for version {target_version}"
                )

            try:
                with self._transaction():
                    if self._get_schema_version() >= target_version:
                        continue  # another process already ran this step
                    upgrade_method()
                    self._set_schema_version(target_version)
            except Exception as e:
                detail = f"Failed to upgrade to version {target_version}: {e}"
                if no_version_row and from_version == 1:
                    detail += (
                        "; the file has no schema version row (possibly an interrupted first start)"
                    )
                raise self._schema_error(detail) from e

    @abstractmethod
    def _create_schema(self) -> None:
        """Create the database schema for a new database.

        Called when the database is first created. Subclasses must implement
        this to create all required tables with the current schema.
        """

    def close(self) -> None:
        """Close the database connection."""
        self.conn.close()

    def __enter__(self) -> Self:
        """Context manager entry."""
        return self

    def __exit__(self, _exc_type: object, _exc_val: object, _exc_tb: object) -> None:
        """Context manager exit."""
        self.close()


def adapt_datetime(dt: datetime) -> str:
    """Adapter to convert datetime to ISO format string.

    Args:
        dt: Datetime object to convert.

    Returns:
        ISO format string.
    """
    return dt.isoformat()


def convert_datetime(s: bytes) -> datetime:
    """Converter to convert ISO format string to datetime.

    Args:
        s: Bytes containing ISO format date string.

    Returns:
        Datetime object.
    """
    return datetime.fromisoformat(s.decode())


# Register the default adapter and converter
sqlite3.register_adapter(datetime, adapt_datetime)
