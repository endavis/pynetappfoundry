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
import re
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


def _cluster(name: str = "c") -> CachedClusterMetadata:
    return CachedClusterMetadata.model_validate(
        {"cluster_name": name, "cluster_traits": {"is_ha": True}}
    )


class TestEnvelopeAfterUpgrade:
    """Every schema-changing migration clears the envelope (#1323, #1330)."""

    def test_v5_upgrade_clears_the_envelope(self, tmp_path: Path) -> None:
        """A v5 cluster has no entry after upgrade and falls back to live."""
        old = tmp_path / "old.db"
        _db_from_sql(old, "v5.sql", 5)
        db = ClusterMetadataDB(db_path=old)

        assert db.has_entry("old") is False
        assert db.get("old") is None
        db.close()

    def test_v11_upgrade_clears_the_envelope(self, tmp_path: Path) -> None:
        """v12 adds consoleinfo.connector, so the v11 cluster has no entry afterwards."""
        old = tmp_path / "old.db"
        _db_from_sql(old, "v11.sql", 11)
        db = ClusterMetadataDB(db_path=old)

        assert db._get_schema_version() == ClusterMetadataDB.SCHEMA_VERSION
        assert db.has_entry("old") is False
        assert db.get("old") is None
        db.close()

    @pytest.mark.parametrize(
        ("table", "step"),
        [
            ("consoleinfo", "_upgrade_to_v6"),
            ("ontapsvmwebservice", "_upgrade_to_v7"),
            ("clustertraits", "_upgrade_to_v10"),
        ],
    )
    def test_new_table_steps_clear_the_envelope(
        self, tmp_path: Path, table: str, step: str
    ) -> None:
        db = ClusterMetadataDB(db_path=tmp_path / "c.db")
        db.set("c", _cluster())
        assert db.has_entry("c") is True
        db.conn.execute(f"DROP TABLE {table}")

        getattr(db, step)()

        assert db.has_entry("c") is False
        assert db.get("c") is None
        db.close()

    def test_v12_step_clears_the_envelope(self, tmp_path: Path) -> None:
        db = ClusterMetadataDB(db_path=tmp_path / "c.db")
        db.set("c", _cluster())
        db.conn.execute("ALTER TABLE consoleinfo DROP COLUMN connector")

        db._upgrade_to_v12()

        assert db.has_entry("c") is False
        db.close()

    def test_noop_step_keeps_the_envelope(self, tmp_path: Path) -> None:
        """A step whose schema is already current must not clear a valid envelope."""
        db = ClusterMetadataDB(db_path=tmp_path / "c.db")
        db.set("c", _cluster())

        for number in _step_numbers():
            if number in _NOOP_UNSAFE:
                continue
            getattr(db, f"_upgrade_to_v{number}")()

        assert db.has_entry("c") is True
        db.close()


# step number -> SQL that reverts the schema the step owns to its pre-step state.
_REVERT: dict[int, list[str]] = {
    5: ["ALTER TABLE cloudmetadata DROP COLUMN vm_name"],
    6: ["DROP TABLE consoleinfo"],
    7: ["DROP TABLE ontapsvmwebservice"],
    8: [
        "ALTER TABLE consoleinfo DROP COLUMN folder",
        "ALTER TABLE consoleinfo DROP COLUMN project",
    ],
    10: ["DROP TABLE clustertraits"],
    11: ["DROP TABLE ontapcluster", "CREATE TABLE clusterinfo (cluster_name TEXT)"],
    12: ["ALTER TABLE consoleinfo DROP COLUMN connector"],
}
# step number -> why it has no revert recipe.  A new step must be added to _REVERT or here.
_EXEMPT: dict[int, str] = {
    4: "drops and recreates every model table and clears the envelope itself; the steps "
    "before it rebuild from v1-v3 data and cannot be reverted to a pre-state from a v12 DB",
    9: "reshapes ontapexportpolicy from the old rule shape; reverting needs the historical "
    "DDL, covered by the dedicated TestUpgradeToV9 tests in test_db.py",
}
# Steps that clear the envelope unconditionally when called on a current DB (excluded from the
# no-op check): v4 drops every table by design.
_NOOP_UNSAFE = {4}


def _step_numbers() -> list[int]:
    """Every ``_upgrade_to_vN`` step from 4 up, found by introspection."""
    numbers = sorted(
        int(m.group(1))
        for name in dir(ClusterMetadataDB)
        if (m := re.fullmatch(r"_upgrade_to_v(\d+)", name))
    )
    return [n for n in numbers if n >= 4]


class TestEveryStepClearsTheEnvelope:
    """A schema-changing step must clear the envelope; a new step is picked up automatically."""

    def test_steps_cover_four_through_schema_version(self) -> None:
        assert _step_numbers() == list(range(4, ClusterMetadataDB.SCHEMA_VERSION + 1))

    def test_every_step_has_a_revert_recipe_or_an_exemption(self) -> None:
        missing = [n for n in _step_numbers() if n not in _REVERT and n not in _EXEMPT]
        assert not missing, (
            f"Migration step(s) {missing} have neither a revert recipe in _REVERT nor a reasoned "
            "entry in _EXEMPT. Add the revert SQL that restores the pre-step schema so the "
            "test can prove the step clears the envelope with self._clear_envelope() (#1330)."
        )

    def test_exemptions_and_recipes_do_not_overlap_or_go_stale(self) -> None:
        steps = set(_step_numbers())
        assert not (_REVERT.keys() & _EXEMPT.keys())
        assert (_REVERT.keys() | _EXEMPT.keys()) <= steps
        assert all(_EXEMPT.values())

    @pytest.mark.parametrize("number", sorted(_REVERT))
    def test_step_clears_the_envelope_when_it_changes_the_schema(
        self, tmp_path: Path, number: int
    ) -> None:
        db = ClusterMetadataDB(db_path=tmp_path / "c.db")
        db.set("c", _cluster())
        assert db.has_entry("c") is True
        for sql in _REVERT[number]:
            db.conn.execute(sql)
        db.conn.commit()

        getattr(db, f"_upgrade_to_v{number}")()

        assert db.has_entry("c") is False, (
            f"_upgrade_to_v{number} changed the schema but left the envelope; "
            "call self._clear_envelope() (#1330)."
        )
        assert db.get("c") is None
        db.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--refresh"]:
        refresh_snapshot()
        print(f"Wrote {SNAPSHOT_PATH}")
    else:
        sys.exit(f"usage: {REFRESH_COMMAND}")
