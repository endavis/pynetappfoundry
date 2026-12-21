"""Tests for cache database operations."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from pydantic import BaseModel, ConfigDict

from pynetappfoundry.cache import CachedClusterMetadata
from pynetappfoundry.cache.db import (
    ClusterMetadataDB,
    _model_to_row,
    _nested_exclude,
    _row_strip_keys,
    _row_to_model,
    _validate_cluster_name,
    realtime_attrs,
)
from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
from pynetappfoundry.models.ontap.cluster.model import OntapCluster, OntapClusterVersion
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume


class _DeclaresClusterName(BaseModel):
    """Test-only cached model that declares its own ``cluster_name`` column (#895)."""

    id: int = 0
    cluster_name: str = ""


def _add_declaring_model(db: ClusterMetadataDB, cluster: str) -> None:
    """Register ``_DeclaresClusterName`` on *db* only and store one row."""
    from pynetappfoundry.cache.db import _model_to_row
    from pynetappfoundry.cache.db_schema import TableSpec, generate_table_ddl

    spec = TableSpec(
        table_name="declaresclustername",
        model_class=_DeclaresClusterName,
        metadata_path="declares",
        is_list=True,
        has_uuid=False,
    )
    db._registry = {**db._registry, "declares": spec}
    db.conn.execute(generate_table_ddl(spec.table_name, _DeclaresClusterName))
    row = _model_to_row(_DeclaresClusterName(id=1, cluster_name=cluster), spec.model_class)
    cols = ", ".join(f'"{c}"' for c in row)
    marks = ", ".join("?" for _ in row)
    db.conn.execute(
        f"INSERT INTO {spec.table_name} ({cols}) VALUES ({marks})",
        list(row.values()),
    )
    db.conn.commit()


class TestValidateClusterName:
    """Tests for cluster name validation."""

    def test_valid_names(self) -> None:
        """Test valid cluster names pass validation."""
        valid_names = [
            "cluster1",
            "my-cluster",
            "cluster_prod",
            "CLUSTER-PROD-01",
            "a" * 128,  # Max length
        ]
        for name in valid_names:
            _validate_cluster_name(name)  # Should not raise

    def test_invalid_names(self) -> None:
        """Test invalid cluster names raise ValueError."""
        invalid_names = [
            "123cluster",  # Starts with number
            "_cluster",  # Starts with underscore
            "-cluster",  # Starts with hyphen
            "cluster.name",  # Contains period
            "cluster name",  # Contains space
            "cluster;drop",  # Contains semicolon
            "",  # Empty
            "a" * 129,  # Too long
        ]
        for name in invalid_names:
            with pytest.raises(ValueError, match="Invalid cluster name"):
                _validate_cluster_name(name)


class TestClusterMetadataDB:
    """Tests for ClusterMetadataDB class."""

    @pytest.fixture
    def db(self) -> ClusterMetadataDB:
        """Create an in-memory test database."""
        return ClusterMetadataDB(db_path=":memory:")

    @pytest.fixture
    def sample_metadata(self) -> CachedClusterMetadata:
        """Create sample metadata for testing."""
        return CachedClusterMetadata(
            cluster_name="test-cluster",
            cloud=[CloudMetadata(provider="AWS", region="us-east-1")],
            cluster=OntapCluster(
                name="test-cluster",
                version=OntapClusterVersion(full="9.14.1"),
            ),
            nodes=[
                OntapNodeResponse(name="node1", serial_number="123"),
                OntapNodeResponse(name="node2", serial_number="456"),
            ],
        )

    def test_init_creates_tables(self, db: ClusterMetadataDB) -> None:
        """Test that initialization creates required tables."""
        cursor = db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row["name"] for row in cursor.fetchall()}
        assert "cluster_metadata" in tables
        assert "_schema_version" in tables

    def test_set_and_get(
        self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata
    ) -> None:
        """Test storing and retrieving metadata."""
        db.set("test-cluster", sample_metadata)
        retrieved = db.get("test-cluster")

        assert retrieved is not None
        assert retrieved.cluster_name == "test-cluster"
        assert retrieved.cloud[0].provider == "AWS"
        assert retrieved.cluster.version.full == "9.14.1"
        assert len(retrieved.nodes) == 2

    def test_get_nonexistent(self, db: ClusterMetadataDB) -> None:
        """Test getting nonexistent cluster returns None."""
        result = db.get("nonexistent")
        assert result is None

    def test_set_updates_existing(
        self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata
    ) -> None:
        """Test that set updates existing entry."""
        db.set("test-cluster", sample_metadata)

        # Update with new metadata
        updated_metadata = CachedClusterMetadata(
            cluster_name="test-cluster",
            cloud=[CloudMetadata(provider="Azure", region="eastus")],
        )
        db.set("test-cluster", updated_metadata)

        retrieved = db.get("test-cluster")
        assert retrieved is not None
        assert retrieved.cloud[0].provider == "Azure"
        assert retrieved.cloud[0].region == "eastus"

    def test_clear_specific_cluster(
        self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata
    ) -> None:
        """Test clearing specific cluster cache."""
        db.set("cluster1", sample_metadata)
        db.set("cluster2", sample_metadata)

        deleted = db.clear("cluster1")
        assert deleted == 1

        assert db.get("cluster1") is None
        assert db.get("cluster2") is not None

    def test_clear_all(self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata) -> None:
        """Test clearing all cached data."""
        db.set("cluster1", sample_metadata)
        db.set("cluster2", sample_metadata)

        deleted = db.clear()
        assert deleted == 2

        assert db.get("cluster1") is None
        assert db.get("cluster2") is None

    def test_clear_nonexistent(self, db: ClusterMetadataDB) -> None:
        """Test clearing nonexistent cluster returns 0."""
        deleted = db.clear("nonexistent")
        assert deleted == 0

    def test_is_stale_fresh(
        self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata
    ) -> None:
        """Test is_stale returns False for fresh cache."""
        db.set("test-cluster", sample_metadata)
        result = db.is_stale("test-cluster", ttl_days=30)
        assert result is False

    def test_is_stale_old(self, db: ClusterMetadataDB) -> None:
        """Test is_stale returns True for old cache."""
        old_time = datetime.now(UTC) - timedelta(days=35)
        old_metadata = CachedClusterMetadata(
            cluster_name="old-cluster",
            cached_at=old_time,
        )
        db.set("old-cluster", old_metadata)

        result = db.is_stale("old-cluster", ttl_days=30)
        assert result is True

    def test_is_stale_nonexistent(self, db: ClusterMetadataDB) -> None:
        """Test is_stale returns None for nonexistent cluster."""
        result = db.is_stale("nonexistent", ttl_days=30)
        assert result is None

    def test_list_clusters_empty(self, db: ClusterMetadataDB) -> None:
        """Test listing clusters when empty."""
        clusters = db.list_clusters()
        assert clusters == []

    def test_list_clusters(
        self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata
    ) -> None:
        """Test listing cached clusters."""
        db.set("cluster1", sample_metadata)
        db.set("cluster2", sample_metadata)

        clusters = db.list_clusters()
        assert len(clusters) == 2
        names = {c["cluster_name"] for c in clusters}
        assert names == {"cluster1", "cluster2"}

        # Check fields
        for cluster in clusters:
            assert "cluster_name" in cluster
            assert "cached_at" in cluster
            assert "cache_version" in cluster

    def test_get_status(
        self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata
    ) -> None:
        """Test getting cache status."""
        db.set("fresh-cluster", sample_metadata)

        old_metadata = CachedClusterMetadata(
            cluster_name="old-cluster",
            cached_at=datetime.now(UTC) - timedelta(days=35),
        )
        db.set("old-cluster", old_metadata)

        status = db.get_status(ttl_days=30)
        assert len(status) == 2

        status_by_name = {s["cluster_name"]: s for s in status}

        assert status_by_name["fresh-cluster"]["is_stale"] is False
        assert status_by_name["old-cluster"]["is_stale"] is True

    def test_context_manager(self, tmp_path: Path) -> None:
        """Test using database as context manager."""
        db_path = tmp_path / "context_test.db"
        with ClusterMetadataDB(db_path=db_path) as db:
            metadata = CachedClusterMetadata(cluster_name="test")
            db.set("test", metadata)
            assert db.get("test") is not None
        # Connection should be closed after context exit

    def test_invalid_cluster_name_on_get(self, db: ClusterMetadataDB) -> None:
        """Test that invalid cluster name raises error on get."""
        with pytest.raises(ValueError, match="Invalid cluster name"):
            db.get("123invalid")

    def test_invalid_cluster_name_on_set(
        self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata
    ) -> None:
        """Test that invalid cluster name raises error on set."""
        with pytest.raises(ValueError, match="Invalid cluster name"):
            db.set("123invalid", sample_metadata)

    def test_invalid_cluster_name_on_clear(self, db: ClusterMetadataDB) -> None:
        """Test that invalid cluster name raises error on clear."""
        with pytest.raises(ValueError, match="Invalid cluster name"):
            db.clear("123invalid")

    # ------------------------------------------------------------------
    # New v2 tests
    # ------------------------------------------------------------------

    def test_set_decomposes_to_tables(
        self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata
    ) -> None:
        """Verify rows exist in per-model tables after set()."""
        db.set("test-cluster", sample_metadata)

        # Check nodes table
        cursor = db.conn.execute(
            "SELECT * FROM ontapnoderesponse WHERE cluster_name = ?",
            ("test-cluster",),
        )
        rows = cursor.fetchall()
        assert len(rows) == 2

        # Check cloud table
        cursor = db.conn.execute(
            "SELECT * FROM cloudmetadata WHERE cluster_name = ?",
            ("test-cluster",),
        )
        rows = cursor.fetchall()
        assert len(rows) == 1

        # Check envelope table has no metadata_json
        cursor = db.conn.execute(
            "SELECT * FROM cluster_metadata WHERE cluster_name = ?",
            ("test-cluster",),
        )
        row = dict(cursor.fetchone())
        assert "metadata_json" not in row
        assert "cached_at" in row
        assert "cache_version" in row

    def test_get_reconstructs_metadata(
        self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata
    ) -> None:
        """Round-trip set() → get() preserves all data."""
        db.set("test-cluster", sample_metadata)
        got = db.get("test-cluster")

        assert got is not None
        assert got.cluster_name == sample_metadata.cluster_name
        assert got.cluster.version.full == sample_metadata.cluster.version.full
        assert got.cluster.name == sample_metadata.cluster.name
        assert len(got.nodes) == len(sample_metadata.nodes)
        assert got.nodes[0].name == sample_metadata.nodes[0].name
        assert got.nodes[1].serial_number == sample_metadata.nodes[1].serial_number
        assert len(got.cloud) == len(sample_metadata.cloud)
        assert got.cloud[0].provider == sample_metadata.cloud[0].provider

    def test_query_model_basic(self, db: ClusterMetadataDB) -> None:
        """query_model returns filtered results."""
        meta = CachedClusterMetadata(
            cluster_name="test-cluster",
            nodes=[
                OntapNodeResponse(name="node1", serial_number="AAA"),
                OntapNodeResponse(name="node2", serial_number="BBB"),
            ],
        )
        db.set("test-cluster", meta)

        results = cast(
            list[OntapNodeResponse], db.query_model("test-cluster", "nodes", name="node1")
        )
        assert len(results) == 1
        assert results[0].name == "node1"
        assert results[0].serial_number == "AAA"

    def test_query_model_no_filter(self, db: ClusterMetadataDB) -> None:
        """query_model without filters returns all rows."""
        meta = CachedClusterMetadata(
            cluster_name="test-cluster",
            nodes=[
                OntapNodeResponse(name="n1"),
                OntapNodeResponse(name="n2"),
                OntapNodeResponse(name="n3"),
            ],
        )
        db.set("test-cluster", meta)

        results = db.query_model("test-cluster", "nodes")
        assert len(results) == 3

    def test_query_model_unknown_model(self, db: ClusterMetadataDB) -> None:
        """query_model raises for unknown model name."""
        with pytest.raises(ValueError, match="Unknown model name"):
            db.query_model("test-cluster", "nonexistent.path")

    def test_query_model_keeps_declared_cluster_name(self, db: ClusterMetadataDB) -> None:
        """query_model keeps cluster_name when the model declares it (#895)."""
        _add_declaring_model(db, "test-cluster")
        results = cast(list[_DeclaresClusterName], db.query_model("test-cluster", "declares"))
        assert [r.cluster_name for r in results] == ["test-cluster"]

    def test_query_model_returns_nested_cluster(self, db: ClusterMetadataDB) -> None:
        """query_model returns the generated OntapCluster with its nested version."""
        db.set(
            "test-cluster",
            CachedClusterMetadata(
                cluster_name="test-cluster",
                cluster=OntapCluster(
                    name="test-cluster", version=OntapClusterVersion(full="9.14.1")
                ),
            ),
        )
        results = cast(list[OntapCluster], db.query_model("test-cluster", "cluster"))
        assert len(results) == 1
        assert results[0].name == "test-cluster"
        assert results[0].version.full == "9.14.1"

    def test_query_model_strips_undeclared_cluster_name(self, db: ClusterMetadataDB) -> None:
        """query_model still strips the FK column for models without cluster_name (#895)."""
        assert "cluster_name" not in OntapNodeResponse.model_fields
        db.set(
            "test-cluster",
            CachedClusterMetadata(
                cluster_name="test-cluster",
                nodes=[OntapNodeResponse(name="node1", serial_number="AAA")],
            ),
        )
        results = cast(list[OntapNodeResponse], db.query_model("test-cluster", "nodes"))
        assert [n.name for n in results] == ["node1"]

    def test_query_model_unknown_field(self, db: ClusterMetadataDB) -> None:
        """query_model raises for unknown filter field."""
        with pytest.raises(ValueError, match="Unknown field"):
            db.query_model("test-cluster", "nodes", bogus_field="x")

    def test_export_import_round_trip(
        self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata
    ) -> None:
        """export_json → import_json preserves data."""
        db.set("test-cluster", sample_metadata)
        exported = db.export_json("test-cluster")
        assert exported is not None

        db.clear("test-cluster")
        assert db.get("test-cluster") is None

        db.import_json("test-cluster", exported)
        got = db.get("test-cluster")
        assert got is not None
        assert got.cluster.version.full == "9.14.1"
        assert len(got.nodes) == 2

    def test_export_nonexistent(self, db: ClusterMetadataDB) -> None:
        """export_json returns None for missing cluster."""
        assert db.export_json("nonexistent") is None

    def test_clear_removes_from_all_tables(
        self, db: ClusterMetadataDB, sample_metadata: CachedClusterMetadata
    ) -> None:
        """clear() should remove rows from all model tables."""
        db.set("test-cluster", sample_metadata)
        db.clear("test-cluster")

        # Check model tables are empty
        cursor = db.conn.execute(
            "SELECT COUNT(*) FROM ontapnoderesponse WHERE cluster_name = ?",
            ("test-cluster",),
        )
        assert cursor.fetchone()[0] == 0

        cursor = db.conn.execute(
            "SELECT COUNT(*) FROM cloudmetadata WHERE cluster_name = ?",
            ("test-cluster",),
        )
        assert cursor.fetchone()[0] == 0

    def test_list_field_json_round_trip(self, db: ClusterMetadataDB) -> None:
        """Sub-model list fields survive serialization round-trip."""
        from pynetappfoundry.models.ontap.cluster.nodes.model import (
            OntapNodeResponseClusterInterface2,
            OntapNodeResponseClusterInterface2Ip,
        )

        meta = CachedClusterMetadata(
            cluster_name="test-cluster",
            nodes=[
                OntapNodeResponse(
                    name="node1",
                    cluster_interfaces=[
                        OntapNodeResponseClusterInterface2(
                            name="e0a",
                            ip=OntapNodeResponseClusterInterface2Ip(address="10.0.0.1"),
                        ),
                    ],
                ),
            ],
        )
        db.set("test-cluster", meta)
        got = db.get("test-cluster")

        assert got is not None
        assert len(got.nodes[0].cluster_interfaces) == 1
        assert got.nodes[0].cluster_interfaces[0].name == "e0a"
        assert got.nodes[0].cluster_interfaces[0].ip.address == "10.0.0.1"

    def test_list_field_model_dump_uses_json_mode(self) -> None:
        """model_dump(mode='json') ensures non-JSON-native types serialize correctly.

        Without ``mode="json"``, ``model_dump()`` returns Python objects (e.g.
        ``datetime``) that ``json.dumps`` cannot handle.  The fix adds
        ``mode="json"`` so that list items with such types are converted to
        JSON-compatible primitives (e.g. ISO-8601 strings for datetimes).
        """

        class _Inner(BaseModel):
            ts: datetime
            label: str = ""

        class _Outer(BaseModel):
            items: list[_Inner] = []

        stamp = datetime(2025, 6, 15, 12, 0, 0, tzinfo=UTC)
        outer = _Outer(items=[_Inner(ts=stamp, label="a")])

        row = _model_to_row(outer, _Outer)

        # The 'items' column must be a valid JSON string
        parsed = json.loads(row["items"])
        assert isinstance(parsed, list)
        assert len(parsed) == 1
        # datetime should be serialized as an ISO-8601 string, not a raw object
        assert parsed[0]["ts"] == "2025-06-15T12:00:00Z"
        assert parsed[0]["label"] == "a"

    def test_dict_field_with_basemodel_values_serializes(self) -> None:
        """dict JSON columns containing BaseModel values must serialize.

        Defensive coverage for #483: ``_model_to_row`` falls through to
        ``json.dumps`` for dict-typed JSON columns. If a future model
        declares ``dict[str, SomeSubmodel]`` the encoder must handle the
        nested Pydantic instances rather than crashing with TypeError.
        """

        class _Inner(BaseModel):
            label: str = ""

        class _Outer(BaseModel):
            mapping: dict[str, _Inner] = {}

        outer = _Outer(mapping={"a": _Inner(label="hello")})

        row = _model_to_row(outer, _Outer)

        parsed = json.loads(row["mapping"])
        assert parsed == {"a": {"label": "hello"}}

    def test_extra_fields_with_basemodel_values_serialize(self) -> None:
        """Extra (``extra='allow'``) fields holding BaseModel values must serialize.

        Defensive coverage for #483: extras flow through ``_extra_json``
        unchecked. If a model accepted a Pydantic submodel as an extra
        attribute, the old encoder would have crashed.
        """

        class _Extra(BaseModel):
            kind: str = ""

        class _Outer(BaseModel):
            model_config = {"extra": "allow"}
            name: str = ""

        outer = _Outer(name="x", bonus=_Extra(kind="y"))  # type: ignore[call-arg]

        row = _model_to_row(outer, _Outer)

        parsed = json.loads(row["_extra_json"])
        assert parsed == {"bonus": {"kind": "y"}}

    def test_extra_fields_preserved(self, db: ClusterMetadataDB) -> None:
        """Extra fields (extra='allow') round-trip via _extra_json."""
        meta = CachedClusterMetadata(
            cluster_name="test-cluster",
            cloud=[CloudMetadata(provider="AWS", **{"future_field": "hello"})],
        )
        db.set("test-cluster", meta)
        got = db.get("test-cluster")

        assert got is not None
        assert got.cloud[0].future_field == "hello"  # type: ignore[attr-defined]

    def test_set_updates_clears_old_model_data(self, db: ClusterMetadataDB) -> None:
        """Updating a cluster replaces all model rows, not appends."""
        meta1 = CachedClusterMetadata(
            cluster_name="test-cluster",
            nodes=[
                OntapNodeResponse(name="node1"),
                OntapNodeResponse(name="node2"),
            ],
        )
        db.set("test-cluster", meta1)

        # Update with fewer nodes
        meta2 = CachedClusterMetadata(
            cluster_name="test-cluster",
            nodes=[OntapNodeResponse(name="node3")],
        )
        db.set("test-cluster", meta2)

        got = db.get("test-cluster")
        assert got is not None
        assert len(got.nodes) == 1
        assert got.nodes[0].name == "node3"

    def test_multiple_clusters_isolated(self, db: ClusterMetadataDB) -> None:
        """Data for different clusters is isolated."""
        meta1 = CachedClusterMetadata(
            cluster_name="cluster-a",
            nodes=[OntapNodeResponse(name="nodeA")],
        )
        meta2 = CachedClusterMetadata(
            cluster_name="cluster-b",
            nodes=[OntapNodeResponse(name="nodeB1"), OntapNodeResponse(name="nodeB2")],
        )
        db.set("clusterA", meta1)
        db.set("clusterB", meta2)

        got_a = db.get("clusterA")
        got_b = db.get("clusterB")
        assert got_a is not None
        assert got_b is not None
        assert len(got_a.nodes) == 1
        assert len(got_b.nodes) == 2
        assert got_a.nodes[0].name == "nodeA"

    def test_storage_volumes_round_trip(self, db: ClusterMetadataDB) -> None:
        """Large models like OntapVolume serialize and deserialize correctly."""
        from pynetappfoundry.models.ontap.storage.model import StorageInfo

        meta = CachedClusterMetadata(
            cluster_name="test-cluster",
            storage=StorageInfo(
                volumes=[
                    OntapVolume(
                        name="vol1",
                        uuid="11111111-1111-1111-1111-111111111111",
                        size=1073741824,
                        state="online",
                    ),
                ],
            ),
        )
        db.set("test-cluster", meta)
        got = db.get("test-cluster")

        assert got is not None
        assert len(got.storage.volumes) == 1
        assert got.storage.volumes[0].name == "vol1"
        assert got.storage.volumes[0].uuid == "11111111-1111-1111-1111-111111111111"
        assert got.storage.volumes[0].size == 1073741824


class TestQueryWithFilters:
    """Tests for ClusterMetadataDB.query_with_filters()."""

    @pytest.fixture
    def db(self) -> ClusterMetadataDB:
        """Create an in-memory test database."""
        return ClusterMetadataDB(db_path=":memory:")

    @pytest.fixture
    def db_with_volumes(self, db: ClusterMetadataDB) -> ClusterMetadataDB:
        """Database with sample volume data including JSON fields."""
        from pynetappfoundry.models.ontap.storage.model import StorageInfo
        from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolumeAutosize

        meta = CachedClusterMetadata(
            cluster_name="test-cluster",
            storage=StorageInfo(
                volumes=[
                    OntapVolume(
                        name="vol1",
                        uuid="11111111-1111-1111-1111-111111111111",
                        size=1073741824,
                        state="online",
                        autosize=OntapVolumeAutosize(
                            mode="grow_shrink",
                            grow_threshold=85,
                            maximum=2147483648,
                        ),
                    ),
                    OntapVolume(
                        name="vol2",
                        uuid="22222222-2222-2222-2222-222222222222",
                        size=536870912,
                        state="online",
                        autosize=OntapVolumeAutosize(
                            mode="off",
                            grow_threshold=0,
                            maximum=0,
                        ),
                    ),
                    OntapVolume(
                        name="vol3",
                        uuid="33333333-3333-3333-3333-333333333333",
                        size=2147483648,
                        state="offline",
                        autosize=OntapVolumeAutosize(
                            mode="grow_shrink",
                            grow_threshold=90,
                            maximum=4294967296,
                        ),
                    ),
                ],
            ),
        )
        db.set("test-cluster", meta)
        return db

    def test_filter_by_scalar_column(self, db_with_volumes: ClusterMetadataDB) -> None:
        """Filter by scalar column returns matching models."""
        results = cast(
            list[OntapVolume],
            db_with_volumes.query_with_filters(
                "test-cluster", "storage.volumes", ["name = 'vol1'"]
            ),
        )
        assert len(results) == 1
        assert results[0].name == "vol1"

    def test_filter_by_json_sub_field(self, db_with_volumes: ClusterMetadataDB) -> None:
        """Filter by JSON sub-field returns matching models."""
        results = cast(
            list[OntapVolume],
            db_with_volumes.query_with_filters(
                "test-cluster",
                "storage.volumes",
                ["autosize.mode = 'grow_shrink'"],
            ),
        )
        assert len(results) == 2
        names = {r.name for r in results}
        assert names == {"vol1", "vol3"}

    def test_filter_comparison_on_json_numeric(self, db_with_volumes: ClusterMetadataDB) -> None:
        """Filter with comparison on JSON numeric field."""
        results = cast(
            list[OntapVolume],
            db_with_volumes.query_with_filters(
                "test-cluster",
                "storage.volumes",
                ["autosize.grow_threshold >= 85"],
            ),
        )
        assert len(results) == 2
        names = {r.name for r in results}
        assert names == {"vol1", "vol3"}

    def test_multiple_filters_and(self, db_with_volumes: ClusterMetadataDB) -> None:
        """Multiple filters narrow results (AND logic)."""
        results = cast(
            list[OntapVolume],
            db_with_volumes.query_with_filters(
                "test-cluster",
                "storage.volumes",
                [
                    "state = 'online'",
                    "autosize.mode = 'grow_shrink'",
                ],
            ),
        )
        assert len(results) == 1
        assert results[0].name == "vol1"

    def test_no_matches_returns_empty(self, db_with_volumes: ClusterMetadataDB) -> None:
        """No matches returns empty list."""
        results = cast(
            list[OntapVolume],
            db_with_volumes.query_with_filters(
                "test-cluster",
                "storage.volumes",
                ["name = 'nonexistent'"],
            ),
        )
        assert results == []

    def test_invalid_model_name_raises(self, db_with_volumes: ClusterMetadataDB) -> None:
        """Invalid model name raises ValueError."""
        with pytest.raises(ValueError, match="Unknown model name"):
            db_with_volumes.query_with_filters(
                "test-cluster", "nonexistent.path", ["name = 'vol1'"]
            )

    def test_invalid_field_raises(self, db_with_volumes: ClusterMetadataDB) -> None:
        """Invalid field path raises ValueError."""
        with pytest.raises(ValueError, match="Unknown field"):
            db_with_volumes.query_with_filters("test-cluster", "storage.volumes", ["bogus = 'val'"])

    def test_empty_filters_returns_all(self, db_with_volumes: ClusterMetadataDB) -> None:
        """Empty filters list returns all rows for cluster."""
        results = db_with_volumes.query_with_filters("test-cluster", "storage.volumes", [])
        assert len(results) == 3

    def test_filter_by_size_greater_than(self, db_with_volumes: ClusterMetadataDB) -> None:
        """Filter by scalar numeric comparison."""
        results = cast(
            list[OntapVolume],
            db_with_volumes.query_with_filters(
                "test-cluster",
                "storage.volumes",
                ["size > 1073741824"],
            ),
        )
        assert len(results) == 1
        assert results[0].name == "vol3"

    def test_in_operator(self, db_with_volumes: ClusterMetadataDB) -> None:
        """Filter with in operator."""
        results = cast(
            list[OntapVolume],
            db_with_volumes.query_with_filters(
                "test-cluster",
                "storage.volumes",
                ["state in ('online', 'offline')"],
            ),
        )
        assert len(results) == 3

    def test_inequality_json_field(self, db_with_volumes: ClusterMetadataDB) -> None:
        """Filter JSON sub-field with inequality."""
        results = cast(
            list[OntapVolume],
            db_with_volumes.query_with_filters(
                "test-cluster",
                "storage.volumes",
                ["autosize.mode != 'off'"],
            ),
        )
        assert len(results) == 2
        names = {r.name for r in results}
        assert names == {"vol1", "vol3"}

    def test_invalid_cluster_name_raises(self, db_with_volumes: ClusterMetadataDB) -> None:
        """Invalid cluster name raises ValueError."""
        with pytest.raises(ValueError, match="Invalid cluster name"):
            db_with_volumes.query_with_filters("123invalid", "storage.volumes", ["name = 'vol1'"])

    def test_keeps_declared_cluster_name(self, db: ClusterMetadataDB) -> None:
        """query_with_filters keeps cluster_name when the model declares it (#895)."""
        _add_declaring_model(db, "test-cluster")
        results = cast(
            list[_DeclaresClusterName],
            db.query_with_filters("test-cluster", "declares", ["id = 1"]),
        )
        assert [r.cluster_name for r in results] == ["test-cluster"]

    def test_filters_cluster_on_top_level_name(self, db: ClusterMetadataDB) -> None:
        """query_with_filters filters the generated OntapCluster on its top-level name."""
        db.set(
            "test-cluster",
            CachedClusterMetadata(
                cluster_name="test-cluster",
                cluster=OntapCluster(
                    name="test-cluster", version=OntapClusterVersion(full="9.14.1")
                ),
            ),
        )
        results = cast(
            list[OntapCluster],
            db.query_with_filters("test-cluster", "cluster", ["name = 'test-cluster'"]),
        )
        assert len(results) == 1
        assert results[0].name == "test-cluster"

    def test_strips_undeclared_cluster_name(self, db: ClusterMetadataDB) -> None:
        """query_with_filters still strips the FK column for other models (#895)."""
        db.set(
            "test-cluster",
            CachedClusterMetadata(
                cluster_name="test-cluster",
                nodes=[OntapNodeResponse(name="node1", serial_number="AAA")],
            ),
        )
        results = cast(
            list[OntapNodeResponse],
            db.query_with_filters("test-cluster", "nodes", ["name = 'node1'"]),
        )
        assert [n.name for n in results] == ["node1"]


class TestQueryWithFiltersMissingValues:
    """``!=`` and ``not in`` match rows whose field is missing or NULL (#1312)."""

    @pytest.fixture
    def db(self) -> ClusterMetadataDB:
        db = ClusterMetadataDB(db_path=":memory:")
        db.set(
            "c1",
            CachedClusterMetadata.model_validate(
                {
                    "cluster_name": "c1",
                    "storage": {
                        "volumes": [
                            {
                                "name": name,
                                "uuid": f"u-{name}",
                                "state": "online",
                                "autosize": {"mode": mode} if mode else {},
                            }
                            for name, mode in (
                                ("off_vol", "off"),
                                ("null_vol", None),
                                ("empty_vol", None),
                                ("ok_vol", "grow_shrink"),
                            )
                        ]
                    },
                }
            ),
        )
        # Real stored shapes for "missing": SQL NULL column, and an empty object.
        table = OntapVolume.__name__.lower()
        db.conn.execute(f"UPDATE {table} SET autosize = NULL WHERE name = 'null_vol'")
        db.conn.execute(f"UPDATE {table} SET autosize = '{{}}' WHERE name = 'empty_vol'")
        db.conn.execute(f"UPDATE {table} SET state = NULL WHERE name = 'null_vol'")
        db.conn.commit()
        return db

    @staticmethod
    def _names(db: ClusterMetadataDB, flt: str) -> list[str]:
        found = db.query_with_filters("c1", "storage.volumes", [flt])
        return sorted(cast("OntapVolume", v).name for v in found)

    def test_not_equal_json_field_includes_null_and_empty(self, db: ClusterMetadataDB) -> None:
        assert self._names(db, "autosize.mode != 'grow_shrink'") == [
            "empty_vol",
            "null_vol",
            "off_vol",
        ]

    def test_not_in_json_field_includes_null_and_empty(self, db: ClusterMetadataDB) -> None:
        assert self._names(db, "autosize.mode not in ('grow_shrink')") == [
            "empty_vol",
            "null_vol",
            "off_vol",
        ]

    def test_not_equal_scalar_column_includes_null(self, db: ClusterMetadataDB) -> None:
        assert self._names(db, "state != 'offline'") == [
            "empty_vol",
            "null_vol",
            "off_vol",
            "ok_vol",
        ]

    def test_not_in_scalar_column_includes_null(self, db: ClusterMetadataDB) -> None:
        assert self._names(db, "state not in ('offline', 'mixed')") == [
            "empty_vol",
            "null_vol",
            "off_vol",
            "ok_vol",
        ]

    def test_not_equal_still_excludes_equal_rows(self, db: ClusterMetadataDB) -> None:
        assert self._names(db, "state != 'online'") == ["null_vol"]

    def test_not_in_with_null_item_excludes_missing(self, db: ClusterMetadataDB) -> None:
        assert self._names(db, "autosize.mode not in ('grow_shrink', null)") == ["off_vol"]

    def test_null_checks_unchanged(self, db: ClusterMetadataDB) -> None:
        assert self._names(db, "autosize.mode = null") == ["empty_vol", "null_vol"]
        assert self._names(db, "autosize.mode != null") == ["off_vol", "ok_vol"]


class TestClusterMetadataDBMigration:
    """Tests for v1 → v2 migration."""

    def test_migration_v1_to_v2(self, tmp_path: Path) -> None:
        """Create a v1 database, then open with v2 code and verify data."""
        db_path = tmp_path / "migrate.db"

        # Create v1 database manually
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE cluster_metadata ("
            "  cluster_name TEXT PRIMARY KEY,"
            "  cached_at TEXT NOT NULL,"
            "  cache_version TEXT NOT NULL,"
            "  metadata_json TEXT NOT NULL"
            ")"
        )
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version (version) VALUES (1)")

        # Insert a v1 row
        meta = CachedClusterMetadata(
            cluster_name="migrated-cluster",
            cloud=[CloudMetadata(provider="GCP", region="us-central1")],
            cluster=OntapCluster(
                name="migrated-cluster", version=OntapClusterVersion(full="9.13.1")
            ),
            nodes=[OntapNodeResponse(name="mnode1", serial_number="M001")],
        )
        conn.execute(
            "INSERT INTO cluster_metadata (cluster_name, cached_at, cache_version, metadata_json) "
            "VALUES (?, ?, ?, ?)",
            (
                "migrated-cluster",
                meta.cached_at.isoformat(),
                meta.cache_version,
                meta.model_dump_json(),
            ),
        )
        conn.commit()
        conn.close()

        # Open with current code — should trigger migration v1→v2→v3→v4
        db = ClusterMetadataDB(db_path=db_path)

        # v4 migration drops and recreates all model tables (nested model
        # refactoring changed column names), so cached data is lost.
        got = db.get("migrated-cluster")
        assert got is None

        # Verify envelope table no longer has metadata_json
        cursor = db.conn.execute("PRAGMA table_info(cluster_metadata)")
        columns = {row[1] for row in cursor.fetchall()}
        assert "metadata_json" not in columns
        assert "cached_at" in columns

        db.close()


class TestClusterMetadataDBMigrationV3:
    """Tests for v2 → v3 migration (drop _uuid_index table)."""

    def test_migration_v2_to_v3(self, tmp_path: Path) -> None:
        """Create a v2 database with _uuid_index data, open with v3 code, verify table is gone."""
        db_path = tmp_path / "migrate_v3.db"

        # Create a v2 database manually
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row

        # Envelope table
        conn.execute(
            "CREATE TABLE cluster_metadata ("
            "  cluster_name TEXT PRIMARY KEY,"
            "  cached_at TEXT NOT NULL,"
            "  cache_version TEXT NOT NULL"
            ")"
        )

        # _uuid_index table (the one v3 removes)
        conn.execute(
            "CREATE TABLE _uuid_index ("
            "  cluster_name TEXT NOT NULL,"
            "  uuid TEXT NOT NULL,"
            "  table_name TEXT NOT NULL,"
            "  PRIMARY KEY (cluster_name, uuid)"
            ")"
        )
        conn.execute(
            "INSERT INTO _uuid_index (cluster_name, uuid, table_name) VALUES (?, ?, ?)",
            ("test-cluster", "aaaa-bbbb-cccc", "ontapnoderesponse"),
        )

        # Schema version = 2
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version (version) VALUES (2)")

        # Insert envelope row
        conn.execute(
            "INSERT INTO cluster_metadata (cluster_name, cached_at, cache_version) "
            "VALUES (?, ?, ?)",
            ("test-cluster", "2025-01-01T00:00:00+00:00", "1.0.0"),
        )

        # Create per-model tables so the v3 DB can reconstruct metadata.
        # We need at least the tables that CachedClusterMetadata expects.
        # Open a temporary in-memory v3 DB to discover table DDL, then replay.
        from pynetappfoundry.cache.db_schema import (
            _ensure_registry,
            generate_cluster_name_index_ddl,
            generate_table_ddl,
            generate_uuid_column_index_ddl,
        )

        registry = _ensure_registry()
        for spec in registry.values():
            ddl = generate_table_ddl(spec.table_name, spec.model_class)
            conn.execute(ddl)
            conn.execute(generate_cluster_name_index_ddl(spec.table_name))
            if spec.has_uuid:
                conn.execute(generate_uuid_column_index_ddl(spec.table_name))

        conn.commit()
        conn.close()

        # Open with current code — should trigger migration v2→v3→v4
        db = ClusterMetadataDB(db_path=db_path)

        # Verify _uuid_index table is gone (dropped in v3)
        cursor = db.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='_uuid_index'"
        )
        assert cursor.fetchone() is None

        # Verify schema version is the current SCHEMA_VERSION (migrations run forward)
        cursor = db.conn.execute("SELECT version FROM _schema_version")
        assert cursor.fetchone()[0] == ClusterMetadataDB.SCHEMA_VERSION

        # v4 clears envelope data (nested model refactoring)
        got = db.get("test-cluster")
        assert got is None

        db.close()

    def test_upgrade_v4_to_v5_adds_vm_name_column(self, tmp_path: Path) -> None:
        """v4→v5 migration adds vm_name column to cloudmetadata table."""
        db_path = tmp_path / "v4.db"
        conn = sqlite3.connect(db_path)

        # Create a v4 schema: envelope + per-model tables
        conn.execute(
            "CREATE TABLE cluster_metadata ("
            "    cluster_name TEXT PRIMARY KEY,"
            "    cached_at TEXT NOT NULL,"
            "    cache_version TEXT NOT NULL"
            ")"
        )
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version (version) VALUES (4)")

        # Create cloudmetadata table WITHOUT vm_name (simulates pre-#582 state)
        conn.execute(
            "CREATE TABLE cloudmetadata ("
            "    cluster_name TEXT NOT NULL,"
            "    _row_id INTEGER PRIMARY KEY AUTOINCREMENT,"
            '    "node" TEXT,'
            '    "instance_id" TEXT,'
            '    "provider" TEXT,'
            '    "region" TEXT,'
            '    "account_id" TEXT,'
            '    "instance_link" TEXT,'
            '    "resource_group_link" TEXT,'
            '    "instance_sso_link" TEXT,'
            "    _extra_json TEXT DEFAULT NULL"
            ")"
        )

        # Create remaining model tables so _init_db doesn't fail
        from pynetappfoundry.cache.db_schema import (
            _ensure_registry,
            generate_cluster_name_index_ddl,
            generate_table_ddl,
            generate_uuid_column_index_ddl,
        )

        registry = _ensure_registry()
        for spec in registry.values():
            if spec.table_name == "cloudmetadata":
                continue  # already created above (without vm_name)
            ddl = generate_table_ddl(spec.table_name, spec.model_class)
            conn.execute(ddl)
            conn.execute(generate_cluster_name_index_ddl(spec.table_name))
            if spec.has_uuid:
                conn.execute(generate_uuid_column_index_ddl(spec.table_name))

        conn.commit()
        conn.close()

        # Open with current code — should trigger v4→v5 (→...) migrations
        db = ClusterMetadataDB(db_path=db_path)

        # Verify schema version is the current SCHEMA_VERSION (migrations run forward)
        cursor = db.conn.execute("SELECT version FROM _schema_version")
        assert cursor.fetchone()[0] == ClusterMetadataDB.SCHEMA_VERSION

        # Verify vm_name column exists
        cursor = db.conn.execute("PRAGMA table_info(cloudmetadata)")
        columns = {row[1] for row in cursor.fetchall()}
        assert "vm_name" in columns

        db.close()

    def test_upgrade_v5_to_v6_creates_consoleinfo_table(self, tmp_path: Path) -> None:
        """v5→v6 migration creates the consoleinfo table for ADR-0019 / #713."""
        db_path = tmp_path / "v5.db"
        conn = sqlite3.connect(db_path)

        # Create a v5 schema: envelope + per-model tables (excluding consoleinfo)
        conn.execute(
            "CREATE TABLE cluster_metadata ("
            "    cluster_name TEXT PRIMARY KEY,"
            "    cached_at TEXT NOT NULL,"
            "    cache_version TEXT NOT NULL"
            ")"
        )
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version (version) VALUES (5)")

        # Create remaining model tables except consoleinfo (simulates pre-#713 state)
        from pynetappfoundry.cache.db_schema import (
            _ensure_registry,
            generate_cluster_name_index_ddl,
            generate_table_ddl,
            generate_uuid_column_index_ddl,
        )

        registry = _ensure_registry()
        for spec in registry.values():
            if spec.table_name == "consoleinfo":
                continue  # v5 had no consoleinfo table — that's what v6 adds
            ddl = generate_table_ddl(spec.table_name, spec.model_class)
            conn.execute(ddl)
            conn.execute(generate_cluster_name_index_ddl(spec.table_name))
            if spec.has_uuid:
                conn.execute(generate_uuid_column_index_ddl(spec.table_name))

        conn.commit()
        conn.close()

        # Open with current code — should trigger v5→v6 migration
        db = ClusterMetadataDB(db_path=db_path)

        # Verify schema version is the current SCHEMA_VERSION
        cursor = db.conn.execute("SELECT version FROM _schema_version")
        assert cursor.fetchone()[0] == ClusterMetadataDB.SCHEMA_VERSION

        # Verify consoleinfo table exists with an organization column
        cursor = db.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='consoleinfo'"
        )
        assert cursor.fetchone() is not None

        cursor = db.conn.execute("PRAGMA table_info(consoleinfo)")
        columns = {row[1] for row in cursor.fetchall()}
        assert "organization" in columns
        assert "cluster_name" in columns

        db.close()

    @staticmethod
    def _create_v6_db(db_path: Path) -> None:
        """Create a v6 database: every current table except ontapsvmwebservice."""
        from pynetappfoundry.cache.db_schema import (
            _ensure_registry,
            generate_cluster_name_index_ddl,
            generate_table_ddl,
            generate_uuid_column_index_ddl,
        )

        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE cluster_metadata ("
            "    cluster_name TEXT PRIMARY KEY,"
            "    cached_at TEXT NOT NULL,"
            "    cache_version TEXT NOT NULL"
            ")"
        )
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version (version) VALUES (6)")
        for spec in _ensure_registry().values():
            if spec.table_name == "ontapsvmwebservice":
                continue  # v6 had no ontapsvmwebservice table — that's what v7 adds
            conn.execute(generate_table_ddl(spec.table_name, spec.model_class))
            conn.execute(generate_cluster_name_index_ddl(spec.table_name))
            if spec.has_uuid:
                conn.execute(generate_uuid_column_index_ddl(spec.table_name))
        conn.commit()
        conn.close()

    def test_upgrade_v6_to_v7_creates_svm_web_service_table(self, tmp_path: Path) -> None:
        """v6→v7 migration creates the ontapsvmwebservice table for #866."""
        db_path = tmp_path / "v6.db"
        self._create_v6_db(db_path)

        db = ClusterMetadataDB(db_path=db_path)

        cursor = db.conn.execute("SELECT version FROM _schema_version")
        assert cursor.fetchone()[0] == ClusterMetadataDB.SCHEMA_VERSION

        cursor = db.conn.execute("PRAGMA table_info(ontapsvmwebservice)")
        columns = {row[1] for row in cursor.fetchall()}
        assert {"cluster_name", "vserver", "name", "enabled", "service_key"} <= columns

        db.close()

    def test_upgrade_v6_to_v7_then_stores_web_services(self, tmp_path: Path) -> None:
        """A migrated v6 database stores and returns storage.svm_web_services."""
        from pynetappfoundry.models.ontap.private.cli.vserver.services.web.model import (
            OntapSvmWebService,
        )
        from pynetappfoundry.models.ontap.storage.model import StorageInfo

        db_path = tmp_path / "v6.db"
        self._create_v6_db(db_path)
        services = [OntapSvmWebService(vserver="svm1", name="sysmgr", enabled=True)]

        db = ClusterMetadataDB(db_path=db_path)
        db.set(
            "test-cluster",
            CachedClusterMetadata(
                cluster_name="test-cluster", storage=StorageInfo(svm_web_services=services)
            ),
        )
        loaded = db.get("test-cluster")
        db.close()

        assert loaded is not None
        assert loaded.storage.svm_web_services == services

    def test_upgrade_to_v7_is_idempotent(self, tmp_path: Path) -> None:
        """Running the v7 step on a database that already has the table is a no-op."""
        db = ClusterMetadataDB(db_path=tmp_path / "current.db")

        db._upgrade_to_v7()

        cursor = db.conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='ontapsvmwebservice'"
        )
        assert cursor.fetchone()[0] == 1
        db.close()

    @staticmethod
    def _create_v7_db(db_path: Path) -> None:
        """Create a v7 database: consoleinfo without the folder/project columns."""
        from pynetappfoundry.cache.db_schema import (
            _ensure_registry,
            generate_cluster_name_index_ddl,
            generate_table_ddl,
            generate_uuid_column_index_ddl,
        )

        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE cluster_metadata ("
            "    cluster_name TEXT PRIMARY KEY,"
            "    cached_at TEXT NOT NULL,"
            "    cache_version TEXT NOT NULL"
            ")"
        )
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version (version) VALUES (7)")
        for spec in _ensure_registry().values():
            conn.execute(generate_table_ddl(spec.table_name, spec.model_class))
            conn.execute(generate_cluster_name_index_ddl(spec.table_name))
            if spec.has_uuid:
                conn.execute(generate_uuid_column_index_ddl(spec.table_name))
        # v7 had no folder/project columns — that's what v8 adds
        conn.execute("ALTER TABLE consoleinfo DROP COLUMN folder")
        conn.execute("ALTER TABLE consoleinfo DROP COLUMN project")
        conn.commit()
        conn.close()

    def test_upgrade_v7_to_v8_adds_console_folder_and_project(self, tmp_path: Path) -> None:
        """v7→v8 migration adds the consoleinfo folder and project columns for #734."""
        db_path = tmp_path / "v7.db"
        self._create_v7_db(db_path)

        db = ClusterMetadataDB(db_path=db_path)

        cursor = db.conn.execute("SELECT version FROM _schema_version")
        assert cursor.fetchone()[0] == ClusterMetadataDB.SCHEMA_VERSION

        cursor = db.conn.execute("PRAGMA table_info(consoleinfo)")
        columns = {row[1] for row in cursor.fetchall()}
        assert {"organization", "folder", "project"} <= columns

        db.close()

    def test_upgrade_v7_to_v8_then_stores_folder_and_project(self, tmp_path: Path) -> None:
        """A migrated v7 database stores and returns console.folder / console.project."""
        from pynetappfoundry.cache._metadata import ConsoleInfo
        from pynetappfoundry.models.console_types import Folder, Project

        db_path = tmp_path / "v7.db"
        self._create_v7_db(db_path)
        folder = Folder.model_validate(
            {"id": "f-1", "name": "F", "resourceClass": "tenancyv4", "resourceType": "folder"}
        )
        project = Project.model_validate(
            {
                "id": "p-1",
                "name": "P",
                "resourceClass": "tenancyv4",
                "resourceType": "project",
                "parentId": "f-1",
            }
        )

        db = ClusterMetadataDB(db_path=db_path)
        db.set(
            "test-cluster",
            CachedClusterMetadata(
                cluster_name="test-cluster",
                console=ConsoleInfo(folder=folder, project=project),
            ),
        )
        loaded = db.get("test-cluster")
        db.close()

        assert loaded is not None
        assert loaded.console.folder == folder
        assert loaded.console.project == project

    def test_upgrade_to_v8_is_idempotent(self, tmp_path: Path) -> None:
        """Running the v8 step on a database that already has the columns is a no-op."""
        db = ClusterMetadataDB(db_path=tmp_path / "current.db")

        db._upgrade_to_v8()

        cursor = db.conn.execute("PRAGMA table_info(consoleinfo)")
        names = [row[1] for row in cursor.fetchall()]
        assert names.count("folder") == 1
        assert names.count("project") == 1
        db.close()

    @staticmethod
    def _create_v8_db(db_path: Path) -> None:
        """Create a v8 database: rule-shaped ontapexportpolicy table and one envelope row."""
        from pynetappfoundry.cache.db_schema import (
            _ensure_registry,
            generate_cluster_name_index_ddl,
            generate_table_ddl,
            generate_uuid_column_index_ddl,
        )

        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE cluster_metadata ("
            "    cluster_name TEXT PRIMARY KEY,"
            "    cached_at TEXT NOT NULL,"
            "    cache_version TEXT NOT NULL"
            ")"
        )
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version (version) VALUES (8)")
        for spec in _ensure_registry().values():
            if spec.table_name == "ontapexportpolicy":
                continue
            conn.execute(generate_table_ddl(spec.table_name, spec.model_class))
            conn.execute(generate_cluster_name_index_ddl(spec.table_name))
            if spec.has_uuid:
                conn.execute(generate_uuid_column_index_ddl(spec.table_name))
        conn.execute(
            "CREATE TABLE ontapexportpolicy ("
            "    cluster_name TEXT NOT NULL,"
            "    _row_id INTEGER PRIMARY KEY AUTOINCREMENT,"
            '    "index" INTEGER, "clients" TEXT, "ro_rule" TEXT, "rw_rule" TEXT,'
            "    _extra_json TEXT DEFAULT NULL"
            ")"
        )
        conn.execute(generate_cluster_name_index_ddl("ontapexportpolicy"))
        conn.execute("INSERT INTO ontapexportpolicy (cluster_name, \"index\") VALUES ('c', 0)")
        conn.execute(
            "INSERT INTO cluster_metadata (cluster_name, cached_at, cache_version) "
            "VALUES ('c', '2026-01-01T00:00:00+00:00', '2.1')"
        )
        conn.commit()
        conn.close()

    def test_upgrade_v8_to_v9_reshapes_export_policy_table(self, tmp_path: Path) -> None:
        """v8→v9 replaces the rule-shaped table with the policy shape and clears the envelope."""
        db_path = tmp_path / "v8.db"
        self._create_v8_db(db_path)

        db = ClusterMetadataDB(db_path=db_path)

        cursor = db.conn.execute("SELECT version FROM _schema_version")
        assert cursor.fetchone()[0] == ClusterMetadataDB.SCHEMA_VERSION
        columns = {row[1] for row in db.conn.execute("PRAGMA table_info(ontapexportpolicy)")}
        assert {"id", "name", "rules", "svm"} <= columns
        assert not columns & {"index", "clients", "ro_rule"}
        assert db.conn.execute("SELECT count(*) FROM cluster_metadata").fetchone()[0] == 0
        assert db.conn.execute("SELECT count(*) FROM ontapexportpolicy").fetchone()[0] == 0
        db.close()

    def test_upgrade_v8_to_v9_then_round_trips_export_policy(self, tmp_path: Path) -> None:
        """A migrated v8 database stores and returns a reshaped export policy."""
        from pynetappfoundry.models.ontap.protocols.model import ProtocolsInfo
        from pynetappfoundry.models.ontap.protocols.nfs.export_policies.model import (
            OntapExportPolicy,
            OntapExportPolicyRule,
        )

        db_path = tmp_path / "v8.db"
        self._create_v8_db(db_path)
        policy = OntapExportPolicy.model_validate(
            {
                "id": 42,
                "name": "default",
                "svm": {"name": "svm1", "uuid": "u"},
                "rules": [OntapExportPolicyRule(index=1, ro_rule=["any"])],
            }
        )

        db = ClusterMetadataDB(db_path=db_path)
        db.set(
            "c",
            CachedClusterMetadata(
                cluster_name="c", protocols=ProtocolsInfo(nfs_export_policies=[policy])
            ),
        )
        loaded = db.get("c")
        db.close()

        assert loaded is not None
        assert loaded.protocols.nfs_export_policies == [policy]

    def test_upgrade_to_v9_is_idempotent(self, tmp_path: Path) -> None:
        """Running the v9 step on a current database changes nothing, envelope included."""
        db = ClusterMetadataDB(db_path=tmp_path / "current.db")
        db.conn.execute(
            "INSERT INTO cluster_metadata (cluster_name, cached_at, cache_version) "
            "VALUES ('c', '2026-01-01T00:00:00+00:00', '2.1')"
        )

        db._upgrade_to_v9()

        columns = [row[1] for row in db.conn.execute("PRAGMA table_info(ontapexportpolicy)")]
        assert {"id", "name", "rules", "svm"} <= set(columns)
        assert db.conn.execute("SELECT count(*) FROM cluster_metadata").fetchone()[0] == 1
        db.close()

    def test_fresh_db_has_policy_shaped_export_policy_table(self, tmp_path: Path) -> None:
        db = ClusterMetadataDB(db_path=tmp_path / "fresh.db")
        columns = {row[1] for row in db.conn.execute("PRAGMA table_info(ontapexportpolicy)")}
        assert {"id", "name", "rules", "svm"} <= columns
        assert "index" not in columns
        db.close()


class TestClusterMetadataDBInitialization:
    """Tests for database initialization options."""

    def test_init_with_db_path(self, tmp_path: Path) -> None:
        """Test initializing with direct db_path."""
        db_path = tmp_path / "direct.db"
        db = ClusterMetadataDB(db_path=db_path)
        assert db.db_path == db_path
        db.close()

    def test_init_requires_path_or_config(self) -> None:
        """Test that either db_path or config must be provided."""
        with pytest.raises(ValueError, match="Either db_path or config"):
            ClusterMetadataDB()

    def test_close(self) -> None:
        """Test closing database connection."""
        db = ClusterMetadataDB(db_path=":memory:")
        db.close()
        # Attempting operations after close should fail
        with pytest.raises(sqlite3.ProgrammingError):
            db.list_clusters()


class TestModelToRowExclude:
    """Tests for _model_to_row exclude parameter."""

    def test_excludes_fields_in_exclude_set(self) -> None:
        """_model_to_row skips fields listed in the exclude frozenset."""

        class _Sample(BaseModel):
            name: str = ""
            value: int = 0
            metric: float = 0.0

        instance = _Sample(name="test", value=42, metric=3.14)
        row = _model_to_row(instance, _Sample, frozenset({"metric"}))

        assert "name" in row
        assert "value" in row
        assert "metric" not in row

    def test_includes_all_fields_when_exclude_empty(self) -> None:
        """_model_to_row includes all fields when exclude is empty (backward compat)."""

        class _Sample2(BaseModel):
            name: str = ""
            value: int = 0

        instance = _Sample2(name="test", value=42)
        row = _model_to_row(instance, _Sample2, frozenset())

        assert "name" in row
        assert "value" in row
        assert row["name"] == "test"
        assert row["value"] == 42

    def test_includes_all_fields_when_exclude_not_provided(self) -> None:
        """_model_to_row includes all fields when exclude defaults."""

        class _Sample3(BaseModel):
            name: str = ""
            count: int = 0

        instance = _Sample3(name="hello", count=7)
        row = _model_to_row(instance, _Sample3)

        assert "name" in row
        assert "count" in row

    def test_excludes_multiple_fields(self) -> None:
        """_model_to_row can exclude multiple fields at once."""

        class _Multi(BaseModel):
            keep: str = ""
            drop_a: int = 0
            drop_b: float = 0.0

        instance = _Multi(keep="yes", drop_a=1, drop_b=2.0)
        row = _model_to_row(instance, _Multi, frozenset({"drop_a", "drop_b"}))

        assert "keep" in row
        assert "drop_a" not in row
        assert "drop_b" not in row


class TestRealtimeAttrs:
    """Tests for realtime_attrs helper."""

    def test_returns_realtime_cache_attrs_for_mapped_model(self) -> None:
        """realtime_attrs returns correct field names for models with realtime mappings."""
        from pynetappfoundry.models.ontap.network.fc.ports.model import OntapFcPort

        # Clear cache to ensure fresh lookup
        realtime_attrs.cache_clear()

        result = realtime_attrs(OntapFcPort)

        assert isinstance(result, frozenset)
        assert len(result) > 0
        # These are known realtime fields from ports.toml (dotted paths with nested models)
        assert "metric.duration" in result
        assert "metric.iops.total" in result

    def test_returns_empty_frozenset_for_unmapped_model(self) -> None:
        """realtime_attrs returns empty frozenset for models without mappings."""
        realtime_attrs.cache_clear()

        # CachedClusterMetadata is a container model with no TypeMapping
        result = realtime_attrs(CachedClusterMetadata)

        assert isinstance(result, frozenset)
        assert len(result) == 0

    def test_returns_empty_frozenset_for_model_without_realtime_fields(self) -> None:
        """realtime_attrs returns empty frozenset when mapping has no realtime fields."""
        realtime_attrs.cache_clear()

        # Create a mock mapping with no realtime fields
        mock_mapping = MagicMock()
        mock_mapping.realtime_fields.return_value = ()

        class _NoRealtime(BaseModel):
            name: str = ""

        with patch("pynetappfoundry.cache._registry.model_registry") as mock_registry:
            mock_registry.get_mapping_by_model_class.return_value = mock_mapping
            result = realtime_attrs(_NoRealtime)

        assert isinstance(result, frozenset)
        assert len(result) == 0

    def test_same_named_models_get_their_own_realtime_attrs(self) -> None:
        """Two models sharing a ``__name__`` resolve to their own mappings (#1345)."""
        from pynetappfoundry.cache._registry import ModelRegistry, model_registry
        from pynetappfoundry.cache.field_mapping import FieldMapping, TypeMapping

        def _make(field: str) -> type[BaseModel]:
            return type("SameName", (BaseModel,), {"__annotations__": {field: str}, field: ""})

        first, second = _make("alpha"), _make("beta")
        assert first.__name__ == second.__name__
        registry = ModelRegistry()
        for name, cls, attr in (("SameNameA", first, "alpha"), ("SameNameB", second, "beta")):
            registry.register_mapping(
                name,
                TypeMapping(
                    name=name,
                    model_class=cls,
                    api_endpoint="/x",
                    fields=(FieldMapping(cache_attr=attr, cache_strategy="realtime"),),
                ),
            )
        realtime_attrs.cache_clear()
        with patch.object(model_registry, "get_mapping_by_model_class") as lookup:
            lookup.side_effect = registry.get_mapping_by_model_class
            assert realtime_attrs(first) == frozenset({"alpha"})
            assert realtime_attrs(second) == frozenset({"beta"})
        realtime_attrs.cache_clear()

    def test_occm_models_sharing_a_class_name_resolve_by_class(self) -> None:
        """Every mapped model class resolves to its own mapping, whatever its name (#1345)."""
        from pynetappfoundry.cache._registry import model_registry

        realtime_attrs.cache_clear()
        mappings = model_registry.mappings
        shared = [m for m in mappings.values() if m.model_class.__name__ == "ResponseBody"]
        assert len(shared) > 1
        for mapping in shared:
            assert realtime_attrs(mapping.model_class) == frozenset(
                f.cache_attr for f in mapping.realtime_fields()
            )
            assert model_registry.get_mapping_by_model_class(mapping.model_class) is mapping

    def test_caches_result_per_model_class(self) -> None:
        """realtime_attrs caches results (functools.cache)."""
        realtime_attrs.cache_clear()

        # First call populates cache
        result1 = realtime_attrs(CachedClusterMetadata)
        result2 = realtime_attrs(CachedClusterMetadata)

        assert result1 is result2
        # Verify cache was used
        info = realtime_attrs.cache_info()
        assert info.hits >= 1


class TestUpgradeToV10:
    """#967: v10 creates and backfills ``clustertraits`` from ``clusterinfo``."""

    @staticmethod
    def _make_v9_db(db_path: Path) -> ClusterMetadataDB:
        """A database in the v9 shape: no clustertraits, a hand-written v9-era clusterinfo.

        The v10 migration is then called directly on its connection, so the
        later migrations (v11 drops ``clusterinfo``) do not run.
        """
        db = ClusterMetadataDB(db_path=db_path)
        db.conn.execute("DROP TABLE IF EXISTS clustertraits")
        db.conn.execute("DROP TABLE IF EXISTS ontapcluster")
        db.conn.execute(
            "CREATE TABLE clusterinfo ("
            "    _row_id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "    cluster_name TEXT NOT NULL,"
            "    cluster_uuid TEXT,"
            "    ontap_version TEXT,"
            "    is_ha INTEGER,"
            "    is_cloud INTEGER"
            ")"
        )
        db.conn.execute(
            "INSERT INTO clusterinfo (cluster_name, is_ha, is_cloud) VALUES ('c', 1, 1)"
        )
        db.conn.execute(
            "INSERT INTO cluster_metadata (cluster_name, cached_at, cache_version) "
            "VALUES ('c', '2026-01-01T00:00:00+00:00', '2.1')"
        )
        db.conn.commit()
        return db

    def test_v9_database_gets_backfilled_traits_and_clears_envelope(self, tmp_path: Path) -> None:
        db_path = tmp_path / "v9.db"
        db = self._make_v9_db(db_path)

        db._upgrade_to_v10()

        assert db.conn.execute("SELECT version FROM _schema_version").fetchone()[0] == (
            ClusterMetadataDB.SCHEMA_VERSION
        )
        row = db.conn.execute("SELECT cluster_name, is_ha, is_cloud FROM clustertraits").fetchall()
        assert [tuple(r) for r in row] == [("c", 1, 1)]
        assert db.conn.execute("SELECT count(*) FROM cluster_metadata").fetchone()[0] == 0
        db.close()

    def test_upgrade_to_v10_is_idempotent(self, tmp_path: Path) -> None:
        db_path = tmp_path / "v9.db"
        db = self._make_v9_db(db_path)
        db._upgrade_to_v10()

        db._upgrade_to_v10()

        assert db.conn.execute("SELECT count(*) FROM clustertraits").fetchone()[0] == 1
        db.close()

    def test_fresh_database_has_clustertraits_table(self, tmp_path: Path) -> None:
        db = ClusterMetadataDB(db_path=tmp_path / "fresh.db")
        columns = {row[1] for row in db.conn.execute("PRAGMA table_info(clustertraits)")}
        assert {"cluster_name", "is_ha", "is_cloud"} <= columns
        db.close()

    def test_cluster_traits_round_trip(self, tmp_path: Path) -> None:
        db = ClusterMetadataDB(db_path=tmp_path / "rt.db")
        db.set(
            "c",
            CachedClusterMetadata(
                cluster_name="c", cluster_traits=ClusterTraits(is_ha=True, is_cloud=True)
            ),
        )
        loaded = db.get("c")
        db.close()
        assert loaded is not None
        assert loaded.cluster_traits == ClusterTraits(is_ha=True, is_cloud=True)


class TestUpgradeToV11:
    """#967: ``clusterinfo`` is replaced by ``ontapcluster``; the envelope is cleared."""

    @staticmethod
    def _make_v10_db(db_path: Path) -> None:
        from pynetappfoundry.cache.db_schema import (
            ENVELOPE_DDL,
            _ensure_registry,
            generate_cluster_name_index_ddl,
            generate_table_ddl,
        )

        conn = sqlite3.connect(db_path)
        conn.execute(ENVELOPE_DDL)
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version (version) VALUES (10)")
        for spec in _ensure_registry().values():
            if spec.table_name == "ontapcluster":
                continue
            conn.execute(generate_table_ddl(spec.table_name, spec.model_class))
            conn.execute(generate_cluster_name_index_ddl(spec.table_name))
        conn.execute("CREATE TABLE clusterinfo (cluster_name TEXT, cluster_uuid TEXT)")
        conn.execute("INSERT INTO clusterinfo VALUES ('c', 'u')")
        conn.execute(
            "INSERT INTO cluster_metadata (cluster_name, cached_at, cache_version) "
            "VALUES ('c', '2026-01-01T00:00:00+00:00', '2.2')"
        )
        conn.commit()
        conn.close()

    @staticmethod
    def _tables(db: ClusterMetadataDB) -> set[str]:
        return {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def test_v10_database_drops_clusterinfo_and_clears_envelope(self, tmp_path: Path) -> None:
        db_path = tmp_path / "v10.db"
        self._make_v10_db(db_path)

        db = ClusterMetadataDB(db_path=db_path)

        tables = self._tables(db)
        assert "clusterinfo" not in tables
        assert "ontapcluster" in tables
        assert db.conn.execute("SELECT count(*) FROM cluster_metadata").fetchone()[0] == 0
        assert db.conn.execute("SELECT version FROM _schema_version").fetchone()[0] == (
            ClusterMetadataDB.SCHEMA_VERSION
        )
        db.close()

    def test_upgrade_to_v11_is_idempotent(self, tmp_path: Path) -> None:
        db = ClusterMetadataDB(db_path=tmp_path / "cur.db")
        db.set("c", CachedClusterMetadata(cluster_name="c"))

        db._upgrade_to_v11()

        assert db.conn.execute("SELECT count(*) FROM cluster_metadata").fetchone()[0] == 1
        db.close()

    def test_fresh_database_has_ontapcluster_and_clustertraits(self, tmp_path: Path) -> None:
        db = ClusterMetadataDB(db_path=tmp_path / "fresh.db")
        tables = self._tables(db)
        assert {"ontapcluster", "clustertraits"} <= tables
        assert "clusterinfo" not in tables
        db.close()

    def test_cluster_with_management_interfaces_round_trips(self, tmp_path: Path) -> None:
        from pynetappfoundry.models.ontap.cluster.model import OntapClusterManagementInterface2

        cluster = OntapCluster(
            name="c",
            version=OntapClusterVersion(full="9.15.1", generation=9, major=15, minor=1),
            management_interfaces=[OntapClusterManagementInterface2(name="mgmt1")],
        )
        db = ClusterMetadataDB(db_path=tmp_path / "rt.db")
        db.set("c", CachedClusterMetadata(cluster_name="c", cluster=cluster))
        loaded = db.get("c")
        db.close()
        assert loaded is not None
        assert loaded.cluster == cluster


class TestUpgradeToV12:
    """#734: ``ConsoleInfo.connector`` adds a column to ``consoleinfo``."""

    @staticmethod
    def _make_v11_db(db_path: Path) -> None:
        from pynetappfoundry.cache.db_schema import (
            ENVELOPE_DDL,
            _ensure_registry,
            generate_cluster_name_index_ddl,
            generate_table_ddl,
            generate_uuid_column_index_ddl,
        )

        conn = sqlite3.connect(db_path)
        conn.execute(ENVELOPE_DDL)
        conn.execute("CREATE TABLE _schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO _schema_version (version) VALUES (11)")
        for spec in _ensure_registry().values():
            conn.execute(generate_table_ddl(spec.table_name, spec.model_class))
            conn.execute(generate_cluster_name_index_ddl(spec.table_name))
            if spec.has_uuid:
                conn.execute(generate_uuid_column_index_ddl(spec.table_name))
        conn.execute("ALTER TABLE consoleinfo DROP COLUMN connector")
        conn.commit()
        conn.close()

    def test_v11_database_gains_connector_column(self, tmp_path: Path) -> None:
        db_path = tmp_path / "v11.db"
        self._make_v11_db(db_path)

        db = ClusterMetadataDB(db_path=db_path)

        assert db.conn.execute("SELECT version FROM _schema_version").fetchone()[0] == (
            ClusterMetadataDB.SCHEMA_VERSION
        )
        columns = {row[1] for row in db.conn.execute("PRAGMA table_info(consoleinfo)")}
        assert "connector" in columns
        db.close()

    def test_migrated_database_stores_connector(self, tmp_path: Path) -> None:
        from pynetappfoundry.cache._metadata import ConsoleInfo
        from pynetappfoundry.models.console_types import Connector, ConnectorSiteIdentifier

        db_path = tmp_path / "v11.db"
        self._make_v11_db(db_path)
        connector = Connector.model_validate(
            {
                "agent_id": "agent-placeholder-0001",
                "version": "0.0.0-test",
                "site_identifier": ConnectorSiteIdentifier(
                    company="example-company", site="example-site"
                ),
            }
        )

        db = ClusterMetadataDB(db_path=db_path)
        db.set(
            "test-cluster",
            CachedClusterMetadata(
                cluster_name="test-cluster", console=ConsoleInfo(connector=connector)
            ),
        )
        loaded = db.get("test-cluster")
        db.close()

        assert loaded is not None
        assert loaded.console.connector == connector

    def test_upgrade_to_v12_is_idempotent(self, tmp_path: Path) -> None:
        db = ClusterMetadataDB(db_path=tmp_path / "current.db")

        db._upgrade_to_v12()

        names = [row[1] for row in db.conn.execute("PRAGMA table_info(consoleinfo)")]
        assert names.count("connector") == 1
        db.close()


def test_default_path_is_under_config_dir_and_creates_nothing(tmp_path: Path) -> None:
    config = MagicMock()
    config.config_dir = tmp_path
    assert ClusterMetadataDB.default_path(config) == tmp_path / ".cache" / "cluster_metadata.db"
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# Mutation triage of pynetappfoundry.cache.db (#1153)
# ---------------------------------------------------------------------------


class _Sub(BaseModel):
    keep: int = 0
    secret: str = ""


class _Holder(BaseModel):
    subs: list[_Sub] = []
    one: _Sub | None = None


class _OpenHolder(BaseModel):
    model_config = ConfigDict(extra="allow")

    subs: list[_Sub] = []
    name: str = ""


class _Bag(BaseModel):
    data: dict[str, Any] = {}
    opt: _Sub | None = None


class _When(BaseModel):
    at: datetime


class _FixedOrder(frozenset[str]):
    """A frozenset iterating in a fixed order, so set-order dependent code is deterministic."""

    reverse: bool = False

    def __iter__(self) -> Iterator[str]:
        return iter(sorted(frozenset.__iter__(self), key=len, reverse=self.reverse))


class TestNestedExclude:
    """``_nested_exclude`` builds a pydantic exclude mapping from dotted paths."""

    def test_deep_paths_nest(self) -> None:
        exclude = frozenset({"f.a.b.c", "f.a.d", "f.e"})
        assert _nested_exclude(exclude, "f") == {"a": {"b": {"c": True}, "d": True}, "e": True}

    def test_other_fields_paths_are_ignored(self) -> None:
        assert _nested_exclude(frozenset({"g.x", "gx.y"}), "g") == {"x": True}

    @pytest.mark.parametrize("reverse", [False, True])
    def test_shallower_path_wins_in_either_order(self, reverse: bool) -> None:
        exclude = _FixedOrder({"f.a", "f.a.b", "f.z.y"})
        exclude.reverse = reverse
        assert _nested_exclude(exclude, "f") == {"a": True, "z": {"y": True}}


class TestRowConversionHelpers:
    """Direct tests of the row conversion helpers."""

    def test_dotted_exclude_strips_keys_from_list_items(self) -> None:
        holder = _Holder(subs=[_Sub(keep=1, secret="s1"), _Sub(keep=2, secret="s2")])
        row = _model_to_row(holder, _Holder, frozenset({"subs.secret"}))
        assert json.loads(row["subs"]) == [{"keep": 1}, {"keep": 2}]

    def test_list_items_keep_all_keys_without_exclude(self) -> None:
        row = _model_to_row(_Holder(subs=[_Sub(keep=1, secret="s")]), _Holder)
        assert json.loads(row["subs"]) == [{"keep": 1, "secret": "s"}]

    def test_non_container_json_values_serialize_with_str_fallback(self) -> None:
        bag = _Bag.model_construct(data=PurePosixPath("/some/dir"), opt=None)
        row = _model_to_row(bag, _Bag)
        assert json.loads(row["data"]) == "/some/dir"
        assert json.loads(row["opt"]) is None

    def test_datetime_field_is_stored_as_iso_string(self) -> None:
        stamp = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
        assert _model_to_row(_When(at=stamp), _When)["at"] == stamp.isoformat()

    def test_extra_json_is_none_without_extras(self) -> None:
        assert _model_to_row(_OpenHolder(name="n"), _OpenHolder)["_extra_json"] is None

    def test_extra_json_collects_extras_missing_from_fields_set(self) -> None:
        instance = _OpenHolder.model_construct(_fields_set=set(), name="n", stray=7)
        row = _model_to_row(instance, _OpenHolder)
        assert json.loads(row["_extra_json"]) == {"stray": 7}

    def test_row_to_model_accepts_already_decoded_values(self) -> None:
        row = {"subs": [{"keep": 3}], "name": "n", "_extra_json": {"stray": 9}}
        model = _row_to_model(row, _OpenHolder)
        assert isinstance(model, _OpenHolder)
        assert model.subs == [_Sub(keep=3)]
        assert model.model_extra == {"stray": 9}

    def test_row_to_model_decodes_json_strings(self) -> None:
        row = {"subs": '[{"keep": 4}]', "name": "n", "_extra_json": '{"stray": 5}'}
        model = _row_to_model(row, _OpenHolder)
        assert isinstance(model, _OpenHolder)
        assert model.subs == [_Sub(keep=4)]
        assert model.model_extra == {"stray": 5}

    def test_strip_keys_include_cluster_name_unless_the_model_declares_it(self) -> None:
        assert _row_strip_keys(_Sub) == {"_row_id", "cluster_name"}
        assert _row_strip_keys(_DeclaresClusterName) == {"_row_id"}


class TestValidateClusterNameMessage:
    """The rejection message tells the caller the naming rules."""

    def test_message_states_the_rules(self) -> None:
        with pytest.raises(ValueError) as excinfo:
            _validate_cluster_name("1bad")
        assert str(excinfo.value) == (
            "Invalid cluster name: '1bad'. "
            "Cluster names must start with a letter, "
            "contain only alphanumeric characters, underscores, or hyphens, "
            "and be at most 128 characters."
        )


class TestInitBehavior:
    """Construction: paths, URIs and the legacy ``schema_info`` table."""

    def test_config_creates_missing_parent_directories_and_tolerates_existing(
        self, tmp_path: Path
    ) -> None:
        config = MagicMock()
        config.config_dir = tmp_path / "a" / "b"
        first = ClusterMetadataDB(config=config)
        first.close()
        second = ClusterMetadataDB(config=config)
        second.close()
        assert (tmp_path / "a" / "b" / ".cache" / "cluster_metadata.db").is_file()

    def test_missing_path_and_config_message(self) -> None:
        with pytest.raises(ValueError) as excinfo:
            ClusterMetadataDB()
        assert str(excinfo.value) == "Either db_path or config must be provided"

    def test_file_uri_is_opened_as_a_uri_not_a_filename(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        uri = "file:triage_1153_shared?mode=memory&cache=shared"
        first = ClusterMetadataDB(db_path=uri)
        first.set("c", CachedClusterMetadata(cluster_name="c"))
        second = ClusterMetadataDB(db_path=uri)
        try:
            assert second.get("c") is not None
        finally:
            first.close()
            second.close()
        assert list(tmp_path.iterdir()) == []

    def test_legacy_schema_info_table_is_dropped(self, tmp_path: Path) -> None:
        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE schema_info (version INTEGER)")
        conn.commit()
        conn.close()

        db = ClusterMetadataDB(db_path=db_path)
        tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
        db.close()
        assert "schema_info" not in tables


class TestGetLazyConfig:
    """``get_lazy`` needs a Config and hands it to the proxy's DataSource."""

    def test_without_config_raises_with_guidance(self) -> None:
        db = ClusterMetadataDB(db_path=":memory:")
        db.set("c", CachedClusterMetadata(cluster_name="c"))
        with pytest.raises(ValueError) as excinfo:
            db.get_lazy("c")
        assert str(excinfo.value) == (
            "ClusterMetadataDB.get_lazy() requires the DB to be "
            "constructed with a Config instance so the underlying "
            "LazyClusterMetadata can build a DataSource. "
            "Pass config=... to ClusterMetadataDB()."
        )

    def test_data_source_uses_the_db_config(self) -> None:
        config = MagicMock()
        db = ClusterMetadataDB(db_path=":memory:", config=config)
        db.set("c", CachedClusterMetadata(cluster_name="c"))
        lazy = db.get_lazy("c")
        assert lazy is not None
        assert lazy._data_source._config is config


def _put_envelope(db: ClusterMetadataDB, name: str, cached_at: str) -> None:
    """Insert an envelope row with an explicit ``cached_at`` string."""
    db.conn.execute(
        "INSERT INTO cluster_metadata (cluster_name, cached_at, cache_version) VALUES (?, ?, ?)",
        (name, cached_at, "2.2"),
    )
    db.conn.commit()


def _cached_at_string(kind: str, now: datetime) -> tuple[str, int]:
    """Return a ``cached_at`` string in format *kind* and the whole days it is old."""
    if kind == "z":
        return (now - timedelta(days=40, hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), 40
    if kind == "naive":
        return (now - timedelta(days=40, hours=1)).strftime("%Y-%m-%dT%H:%M:%S"), 40
    if kind == "utc_offset":
        return (now - timedelta(days=40, hours=1)).isoformat(), 40
    if kind == "east":  # wall clock is 14h ahead of the instant
        instant = now - timedelta(days=30, hours=2)
        return instant.astimezone(timezone(timedelta(hours=14))).isoformat(), 30
    if kind == "west":  # wall clock is 5h behind the instant
        instant = now - timedelta(days=30, hours=20)
        return instant.astimezone(timezone(timedelta(hours=-5))).isoformat(), 30
    raise AssertionError(kind)


_STAMP_KINDS = ["z", "naive", "utc_offset", "east", "west"]


class TestStaleness:
    """``is_stale`` and ``get_status`` over every ``cached_at`` format, with explicit times."""

    @pytest.fixture
    def db(self) -> ClusterMetadataDB:
        return ClusterMetadataDB(db_path=":memory:")

    @pytest.mark.parametrize("kind", _STAMP_KINDS)
    def test_age_and_staleness_threshold(self, db: ClusterMetadataDB, kind: str) -> None:
        stamp, days = _cached_at_string(kind, datetime.now(UTC))
        _put_envelope(db, "c", stamp)

        status = db.get_status(ttl_days=days)[0]
        assert status["age_days"] == days
        assert status["is_stale"] is False  # age equal to the ttl is not stale
        assert db.is_stale("c", ttl_days=days) is False
        assert db.get_status(ttl_days=days - 1)[0]["is_stale"] is True
        assert db.is_stale("c", ttl_days=days - 1) is True

    def test_default_ttl_is_thirty_days(self, db: ClusterMetadataDB) -> None:
        now = datetime.now(UTC)
        _put_envelope(db, "old", (now - timedelta(days=31, hours=1)).isoformat())
        _put_envelope(db, "edge", (now - timedelta(days=30, hours=1)).isoformat())

        assert db.is_stale("old") is True
        assert db.is_stale("edge") is False
        by_name = {s["cluster_name"]: s for s in db.get_status()}
        assert by_name["old"]["is_stale"] is True
        assert by_name["edge"]["is_stale"] is False

    def test_get_status_reports_every_field(self, db: ClusterMetadataDB) -> None:
        stamp = (datetime.now(UTC) - timedelta(days=3, hours=1)).isoformat()
        _put_envelope(db, "c", stamp)

        assert db.get_status() == [
            {
                "cluster_name": "c",
                "cached_at": stamp,
                "cache_version": "2.2",
                "age_days": 3,
                "is_stale": False,
            }
        ]


class TestInsertModelDataPaths:
    """``set`` resolves registry paths strictly and stores the cluster name itself."""

    def test_unresolvable_registry_path_raises(self) -> None:
        from pynetappfoundry.cache.db_schema import TableSpec, generate_table_ddl

        db = ClusterMetadataDB(db_path=":memory:")
        db.conn.execute(generate_table_ddl("declaresclustername", _DeclaresClusterName))
        db._registry = {
            **db._registry,
            "no.such.path": TableSpec(
                table_name="declaresclustername",
                model_class=_DeclaresClusterName,
                metadata_path="no.such.path",
                is_list=True,
                has_uuid=False,
            ),
        }
        with pytest.raises(AttributeError):
            db.set("c", CachedClusterMetadata(cluster_name="c"))

    @pytest.mark.parametrize("is_list", [True, False])
    def test_stored_cluster_name_overrides_a_declared_one(self, is_list: bool) -> None:
        from pynetappfoundry.cache.db_schema import TableSpec, generate_table_ddl

        db = ClusterMetadataDB(db_path=":memory:")
        spec = TableSpec(
            table_name="declaresclustername",
            model_class=_DeclaresClusterName,
            metadata_path="declares",
            is_list=is_list,
            has_uuid=False,
        )
        db._registry = {**db._registry, "declares": spec}
        db.conn.execute(generate_table_ddl(spec.table_name, _DeclaresClusterName))
        item = _DeclaresClusterName(id=1, cluster_name="other")
        metadata = CachedClusterMetadata.model_validate(
            {"cluster_name": "c", "declares": [item] if is_list else item}
        )

        db.set("c", metadata)

        rows = db.conn.execute("SELECT cluster_name FROM declaresclustername").fetchall()
        assert [r[0] for r in rows] == ["c"]

    def test_realtime_fields_are_not_stored(self) -> None:
        db = ClusterMetadataDB(db_path=":memory:")
        volume = OntapVolume.model_validate(
            {"name": "v", "uuid": "u", "files": {"maximum": 5, "used": 999}}
        )
        assert volume.files.used == 999
        db.set(
            "c",
            CachedClusterMetadata.model_validate(
                {"cluster_name": "c", "storage": {"volumes": [volume]}}
            ),
        )

        stored = json.loads(db.conn.execute("SELECT files FROM ontapvolume").fetchone()[0])
        assert "used" not in stored
        assert "maximum" not in stored


class TestQueryWithFiltersScope:
    """Filtered queries stay inside the requested cluster."""

    def test_other_clusters_rows_are_not_returned(self) -> None:
        db = ClusterMetadataDB(db_path=":memory:")
        for cluster, vol in (("c1", "vol1"), ("c2", "vol2")):
            db.set(
                cluster,
                CachedClusterMetadata.model_validate(
                    {
                        "cluster_name": cluster,
                        "storage": {"volumes": [OntapVolume(name=vol, uuid=f"u-{vol}")]},
                    }
                ),
            )

        found = db.query_with_filters("c1", "storage.volumes", ["name != 'nothing'"])

        assert [cast("OntapVolume", v).name for v in found] == ["vol1"]
        assert [cast("OntapVolume", v).name for v in db.query_model("c2", "storage.volumes")] == [
            "vol2"
        ]


class TestMigrationsMatchFreshSchema:
    """Each upgrade step leaves the schema a fresh database has, byte for byte in names/types."""

    @staticmethod
    def _schema(db: ClusterMetadataDB) -> set[tuple[str, str, str]]:
        return {
            (r[0], r[1], r[2])
            for r in db.conn.execute("SELECT type, name, tbl_name FROM sqlite_master")
        }

    @staticmethod
    def _columns(db: ClusterMetadataDB, table: str) -> set[tuple[str, str]]:
        return {(r[1], r[2]) for r in db.conn.execute(f"PRAGMA table_info({table})")}

    @pytest.mark.parametrize(
        ("step", "drop_sql", "table"),
        [
            ("_upgrade_to_v5", ["ALTER TABLE cloudmetadata DROP COLUMN vm_name"], "cloudmetadata"),
            ("_upgrade_to_v6", ["DROP TABLE consoleinfo"], "consoleinfo"),
            ("_upgrade_to_v7", ["DROP TABLE ontapsvmwebservice"], "ontapsvmwebservice"),
            (
                "_upgrade_to_v8",
                [
                    "ALTER TABLE consoleinfo DROP COLUMN folder",
                    "ALTER TABLE consoleinfo DROP COLUMN project",
                ],
                "consoleinfo",
            ),
            ("_upgrade_to_v10", ["DROP TABLE clustertraits"], "clustertraits"),
            ("_upgrade_to_v11", ["DROP TABLE ontapcluster"], "ontapcluster"),
            ("_upgrade_to_v12", ["ALTER TABLE consoleinfo DROP COLUMN connector"], "consoleinfo"),
        ],
    )
    def test_step_restores_what_it_owns(
        self, tmp_path: Path, step: str, drop_sql: list[str], table: str
    ) -> None:
        fresh = ClusterMetadataDB(db_path=tmp_path / "fresh.db")
        db = ClusterMetadataDB(db_path=tmp_path / "old.db")
        for sql in drop_sql:
            db.conn.execute(sql)
        db.conn.commit()
        assert self._schema(db) != self._schema(fresh) or self._columns(db, table) != (
            self._columns(fresh, table)
        )

        getattr(db, step)()

        assert self._schema(db) == self._schema(fresh)
        assert self._columns(db, table) == self._columns(fresh, table)
        fresh.close()
        db.close()


class TestUpgradeEdges:
    """Edge inputs of the v10 and v11 steps."""

    def test_v10_backfills_from_a_clusterinfo_with_exactly_the_needed_columns(
        self, tmp_path: Path
    ) -> None:
        db = TestUpgradeToV10._make_v9_db(tmp_path / "v9.db")
        db.conn.execute("DROP TABLE clusterinfo")
        db.conn.execute(
            "CREATE TABLE clusterinfo (cluster_name TEXT, is_ha INTEGER, is_cloud INTEGER)"
        )
        db.conn.execute("INSERT INTO clusterinfo VALUES ('c', 1, 0)")
        db.conn.commit()

        db._upgrade_to_v10()

        rows = db.conn.execute("SELECT cluster_name, is_ha, is_cloud FROM clustertraits").fetchall()
        assert [tuple(r) for r in rows] == [("c", 1, 0)]
        db.close()

    def test_v11_clears_envelope_when_it_only_drops_clusterinfo(self, tmp_path: Path) -> None:
        db = ClusterMetadataDB(db_path=tmp_path / "both.db")  # has ontapcluster already
        db.conn.execute("CREATE TABLE clusterinfo (cluster_name TEXT)")
        _put_envelope(db, "c", "2026-01-01T00:00:00+00:00")

        db._upgrade_to_v11()

        tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master")}
        assert "clusterinfo" not in tables
        assert db.conn.execute("SELECT count(*) FROM cluster_metadata").fetchone()[0] == 0
        db.close()


def test_has_entry_reflects_the_envelope_row() -> None:
    """#1323: ``has_entry`` is True only for a cluster with an envelope row."""
    from pynetappfoundry.cache import CachedClusterMetadata
    from pynetappfoundry.cache.db import ClusterMetadataDB

    db = ClusterMetadataDB(db_path=":memory:")
    assert db.has_entry("c1") is False
    db.set("c1", CachedClusterMetadata(cluster_name="c1"))
    assert db.has_entry("c1") is True
    db.clear("c1")
    assert db.has_entry("c1") is False
    with pytest.raises(ValueError):
        db.has_entry("bad name!")
    db.close()
