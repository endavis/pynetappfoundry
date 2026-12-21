"""Cache schema guard (#1330): a schema change must come with a version bump and migration.

``tests/fixtures/cache_schema/schema_snapshot.json`` holds the DDL a fresh cache database
runs (envelope, one table and its indexes per cached model), keyed by ``SCHEMA_VERSION``.
Also covers upgrades from databases built with the historical DDL of v5 and v11
(``tests/fixtures/cache_schema/v5.sql`` and ``v11.sql``).

Refresh the snapshot after bumping ``SCHEMA_VERSION`` and adding the migration::

    uv run python tests/unit/cache/test_schema_snapshot.py --refresh
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

from pynetappfoundry.cache import CachedClusterMetadata
from pynetappfoundry.cache.db import ClusterMetadataDB, schema_statements
from pynetappfoundry.cache.db_schema import _ensure_registry
from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "cache_schema"
SNAPSHOT_PATH = FIXTURES / "schema_snapshot.json"
REFRESH_COMMAND = "uv run python tests/unit/cache/test_schema_snapshot.py --refresh"


def current_snapshot() -> dict[str, object]:
    """Return the snapshot of the schema a fresh database is created with."""
    statements = {
        name: statement.strip().splitlines()
        for name, statement in schema_statements(_ensure_registry())
    }
    return {"schema_version": ClusterMetadataDB.SCHEMA_VERSION, "statements": statements}


def refresh_snapshot() -> None:
    """Rewrite the committed snapshot from the current generators."""
    SNAPSHOT_PATH.write_text(json.dumps(current_snapshot(), indent=2) + "\n", encoding="utf-8")


class TestSchemaSnapshot:
    """The generated schema must match the committed snapshot of its version."""

    @staticmethod
    def _advice(problem: str) -> str:
        return (
            f"{problem}\n"
            "The cached schema changed. Bump ClusterMetadataDB.SCHEMA_VERSION in "
            "src/pynetappfoundry/cache/db.py, add an _upgrade_to_vN() migration for the "
            f"new version, then refresh the snapshot with: {REFRESH_COMMAND}"
        )

    def test_snapshot_version_is_current(self) -> None:
        snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
        assert snapshot["schema_version"] == ClusterMetadataDB.SCHEMA_VERSION, self._advice(
            f"Snapshot is for schema version {snapshot['schema_version']}, "
            f"SCHEMA_VERSION is {ClusterMetadataDB.SCHEMA_VERSION}."
        )

    def test_generated_statements_match_snapshot(self) -> None:
        snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))["statements"]
        current = current_snapshot()["statements"]
        assert isinstance(current, dict)
        changed = sorted(n for n in snapshot.keys() & current.keys() if snapshot[n] != current[n])
        added = sorted(current.keys() - snapshot.keys())
        removed = sorted(snapshot.keys() - current.keys())
        assert not (changed or added or removed), self._advice(
            f"Generated DDL differs from the snapshot. changed={changed} added={added} "
            f"removed={removed}."
        )


def _db_from_sql(path: Path, sql_file: str, version: int) -> None:
    """Create *path* from the historical DDL in *sql_file* at schema *version*."""
    conn = sqlite3.connect(path)
    conn.executescript((FIXTURES / sql_file).read_text(encoding="utf-8"))
    conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO _schema_version (version) VALUES (?)", (version,))
    conn.execute(
        "INSERT INTO cluster_metadata (cluster_name, cached_at, cache_version) "
        "VALUES ('old', '2026-01-01T00:00:00+00:00', '1')"
    )
    conn.execute("INSERT INTO cloudmetadata (cluster_name, node) VALUES ('old', 'n1')")
    conn.commit()
    conn.close()


def _schema(db: ClusterMetadataDB) -> dict[str, set[tuple[str, str]]]:
    tables = [
        r[0]
        for r in db.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    return {t: {(r[1], r[2]) for r in db.conn.execute(f"PRAGMA table_info({t})")} for t in tables}


@pytest.mark.parametrize(("sql_file", "version"), [("v5.sql", 5), ("v11.sql", 11)])
class TestUpgradeFromHistoricalSchema:
    """A database built with an old version's own DDL upgrades to the current schema."""

    def test_upgrade_reaches_fresh_schema(
        self, tmp_path: Path, sql_file: str, version: int
    ) -> None:
        old = tmp_path / "old.db"
        _db_from_sql(old, sql_file, version)
        fresh = ClusterMetadataDB(db_path=tmp_path / "fresh.db")
        db = ClusterMetadataDB(db_path=old)

        assert db._get_schema_version() == ClusterMetadataDB.SCHEMA_VERSION
        assert _schema(db) == _schema(fresh)
        fresh.close()
        db.close()

    def test_set_get_round_trip_after_upgrade(
        self, tmp_path: Path, sql_file: str, version: int
    ) -> None:
        old = tmp_path / "old.db"
        _db_from_sql(old, sql_file, version)
        db = ClusterMetadataDB(db_path=old)
        metadata = CachedClusterMetadata.model_validate(
            {
                "cluster_name": "c1",
                "storage": {"volumes": [OntapVolume(name="vol1", uuid="u-1")]},
            }
        )

        db.set("c1", metadata)
        got = db.get("c1")

        assert got is not None
        assert [v.name for v in got.storage.volumes] == ["vol1"]
        db.close()


class TestEnvelopeAfterUpgrade:
    """What an envelope row means once models were added by a migration (#1323)."""

    def test_v5_upgrade_clears_the_envelope(self, tmp_path: Path) -> None:
        """v9 clears the envelope, so a v5 cluster has no entry and falls back to live."""
        old = tmp_path / "old.db"
        _db_from_sql(old, "v5.sql", 5)
        db = ClusterMetadataDB(db_path=old)

        assert db.has_entry("old") is False
        assert db.get("old") is None
        db.close()

    def test_v11_upgrade_keeps_the_envelope_and_new_column_is_empty(self, tmp_path: Path) -> None:
        """v12 only adds consoleinfo.connector; the envelope stays and reads are defaults."""
        old = tmp_path / "old.db"
        _db_from_sql(old, "v11.sql", 11)
        db = ClusterMetadataDB(db_path=old)

        assert db.has_entry("old") is True
        got = db.get("old")
        assert got is not None
        assert got.console.connector is None
        db.close()

    def test_new_table_steps_leave_a_stale_envelope(self, tmp_path: Path) -> None:
        """Observed (#1330): v6/v7/v10 keep the envelope, so new-model reads are defaults.

        The envelope still says "cached", so ``has_entry`` is True (no live fallback, #1323)
        while the new tables hold no rows for the cluster: ``get()`` returns the model
        defaults (``is_ha=False``, an all-None ``ConsoleInfo``, no SVM web services) as if
        they were the cached answer.  Recorded as behaviour, not endorsed; see the issue.
        """
        db = ClusterMetadataDB(db_path=tmp_path / "c.db")
        db.set(
            "c",
            CachedClusterMetadata.model_validate(
                {"cluster_name": "c", "cluster_traits": {"is_ha": True}}
            ),
        )
        assert db.get("c") is not None
        for table, step in (
            ("consoleinfo", "_upgrade_to_v6"),
            ("ontapsvmwebservice", "_upgrade_to_v7"),
            ("clustertraits", "_upgrade_to_v10"),
        ):
            db.conn.execute(f"DROP TABLE {table}")
            getattr(db, step)()

        assert db.has_entry("c") is True
        got = db.get("c")
        assert got is not None
        assert got.console.model_dump() == {
            "organization": None,
            "folder": None,
            "project": None,
            "connector": None,
        }
        assert got.cluster_traits.is_ha is False
        assert got.storage.svm_web_services == []
        db.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--refresh"]:
        refresh_snapshot()
        print(f"Wrote {SNAPSHOT_PATH}")
    else:
        sys.exit(f"usage: {REFRESH_COMMAND}")
