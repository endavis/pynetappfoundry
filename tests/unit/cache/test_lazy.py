"""Tests for LazyClusterMetadata lazy-loading proxy."""

from __future__ import annotations

import uuid
import warnings
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from pynetappfoundry.cache import CachedClusterMetadata, LazyClusterMetadata
from pynetappfoundry.cache._lazy import _DATA_FIELDS
from pynetappfoundry.cache.db import ClusterMetadataDB
from pynetappfoundry.core.config import Config
from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
from pynetappfoundry.models.ontap.cluster.model import OntapCluster, OntapClusterVersion
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.models.ontap.storage.model import StorageInfo
from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume


@pytest.fixture
def db_path() -> str:
    """Return a unique shared in-memory DB URI for test isolation."""
    unique = uuid.uuid4().hex[:8]
    return f"file:test_lazy_{unique}?mode=memory&cache=shared"


@pytest.fixture
def mock_config_for_db() -> MagicMock:
    """Stub Config for DB construction; Phase 3b requires it for get_lazy()."""
    cfg = MagicMock(spec=Config)
    return cfg


@pytest.fixture
def db(db_path: str, mock_config_for_db: MagicMock) -> ClusterMetadataDB:
    """Create an in-memory test database bound to a stub Config.

    Phase 3b (#502) requires ``ClusterMetadataDB`` to be constructed with
    a ``Config`` so :meth:`ClusterMetadataDB.get_lazy` can plumb it into
    the :class:`LazyClusterMetadata` DataSource shim.
    """
    return ClusterMetadataDB(db_path=db_path, config=mock_config_for_db)


@pytest.fixture
def sample_metadata() -> CachedClusterMetadata:
    """Create sample metadata with data in multiple field groups."""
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


@pytest.fixture
def populated_db(
    db: ClusterMetadataDB,
    sample_metadata: CachedClusterMetadata,
) -> ClusterMetadataDB:
    """Database with sample data already stored."""
    db.set("test-cluster", sample_metadata)
    return db


class TestEnvelopeFields:
    """Envelope fields are available without DB access."""

    def test_cluster_name_immediate(self, populated_db: ClusterMetadataDB) -> None:
        """cluster_name is available without loading data fields."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        assert lazy.cluster_name == "test-cluster"

    def test_cached_at_immediate(self, populated_db: ClusterMetadataDB) -> None:
        """cached_at is available without loading data fields."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        assert lazy.cached_at is not None
        assert len(lazy.cached_at) > 0

    def test_cache_version_immediate(self, populated_db: ClusterMetadataDB) -> None:
        """cache_version is available without loading data fields."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        assert lazy.cache_version is not None


class TestLazyLoading:
    """Data fields load lazily from the database."""

    def test_lazy_loads_only_accessed_field(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """Accessing .cloud queries only cloud-related model classes."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None

        queried_models: list[str] = []

        from pynetappfoundry.data.source import DataSource

        original_query = DataSource.query

        def tracking_query(self: DataSource, model_class: type, **kwargs: Any) -> Any:
            queried_models.append(model_class.__name__)
            return original_query(self, model_class, **kwargs)

        with patch.object(DataSource, "query", tracking_query):
            _ = lazy.cloud

        # CloudMetadata should have been queried. Storage/network models
        # should not have.
        assert "CloudMetadata" in queried_models
        assert "OntapVolume" not in queried_models
        assert "OntapAggregate" not in queried_models

    def test_lazy_does_not_load_unaccessed_fields(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """Accessing .cloud does not trigger loading of storage model classes."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None

        queried_models: list[str] = []

        from pynetappfoundry.data.source import DataSource

        original_query = DataSource.query

        def tracking_query(self: DataSource, model_class: type, **kwargs: Any) -> Any:
            queried_models.append(model_class.__name__)
            return original_query(self, model_class, **kwargs)

        with patch.object(DataSource, "query", tracking_query):
            _ = lazy.cloud

        # No storage-side model classes should have been queried.
        storage_models = {
            "OntapVolume",
            "OntapAggregate",
            "OntapLun",
            "OntapQtree",
            "OntapSnapshotPolicy",
            "OntapSchedule",
            "OntapIgroup",
            "OntapQosPolicy",
            "OntapFlexcache",
            "OntapCloudTarget",
            "OntapSvm",
            "OntapTopMetricsSvmUser",
        }
        assert not (storage_models & set(queried_models)), (
            f"Storage models unexpectedly queried: {storage_models & set(queried_models)}"
        )

    def test_field_cached_on_second_access(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """Second access to same field uses cache, no re-query."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None

        # First access — loads via DataSource shim
        result1 = lazy.cloud

        query_count = 0

        from pynetappfoundry.data.source import DataSource

        original_query = DataSource.query

        def counting_query(self: DataSource, *args: Any, **kwargs: Any) -> Any:
            nonlocal query_count
            query_count += 1
            return original_query(self, *args, **kwargs)

        with patch.object(DataSource, "query", counting_query):
            result2 = lazy.cloud

        assert result1 is result2
        assert query_count == 0, "DataSource.query was called on second access"

    def test_cloud_data_correct(self, populated_db: ClusterMetadataDB) -> None:
        """Lazy-loaded cloud data matches what was stored."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        assert len(lazy.cloud) == 1
        assert lazy.cloud[0].provider == "AWS"
        assert lazy.cloud[0].region == "us-east-1"

    def test_nodes_data_correct(self, populated_db: ClusterMetadataDB) -> None:
        """Lazy-loaded nodes data matches what was stored."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        assert len(lazy.nodes) == 2
        assert lazy.nodes[0].name == "node1"
        assert lazy.nodes[1].serial_number == "456"

    def test_cluster_singleton_correct(self, populated_db: ClusterMetadataDB) -> None:
        """Lazy-loaded singleton (cluster) matches what was stored."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        assert lazy.cluster.version.full == "9.14.1"
        assert lazy.cluster.name == "test-cluster"

    def test_container_fields_load_sub_tables(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """Accessing .storage loads volumes and other storage sub-tables."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        assert len(lazy.storage.volumes) == 1
        assert lazy.storage.volumes[0].name == "vol1"
        assert lazy.storage.volumes[0].uuid == "11111111-1111-1111-1111-111111111111"

    def test_unknown_attribute_raises(self, populated_db: ClusterMetadataDB) -> None:
        """Accessing a non-existent attribute raises AttributeError."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        with pytest.raises(AttributeError, match="no_such_field"):
            lazy.no_such_field  # noqa: B018  # attribute access is the behaviour under test


class TestMaterialize:
    """Tests for _materialize() — full CachedClusterMetadata construction."""

    def test_materialize_returns_cached_cluster_metadata(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """_materialize() returns a real CachedClusterMetadata."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        full = lazy._materialize()
        assert isinstance(full, CachedClusterMetadata)

    def test_materialize_data_matches_eager(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """Materialized data matches eager get()."""
        lazy = populated_db.get_lazy("test-cluster")
        eager = populated_db.get("test-cluster")
        assert lazy is not None
        assert eager is not None

        full = lazy._materialize()
        assert full.model_dump() == eager.model_dump()

    def test_materialize_cached(self, populated_db: ClusterMetadataDB) -> None:
        """Second _materialize() call returns same instance."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        m1 = lazy._materialize()
        m2 = lazy._materialize()
        assert m1 is m2

    def test_uuid_index_triggers_full_load(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """uuid_index property triggers materialization."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        with pytest.warns(DeprecationWarning, match="uuid_index is deprecated"):
            index = lazy.uuid_index
        # Volume has a UUID, so it should appear in the index
        assert "11111111-1111-1111-1111-111111111111" in index

    def test_lazy_uuid_index_warns_once_at_caller(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """Lazy accessor emits exactly one DeprecationWarning attributed to the caller."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            lazy.uuid_index  # noqa: B018  # attribute access is the behaviour under test
        deprecations = [w for w in caught if issubclass(w.category, DeprecationWarning)]
        assert len(deprecations) == 1
        assert deprecations[0].filename == __file__
        assert "#1379" in str(deprecations[0].message)

    def test_lazy_uuid_index_repeated_access_same_object(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """The index is built once; repeated access returns the identical object."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        with pytest.warns(DeprecationWarning):
            first = lazy.uuid_index
        with pytest.warns(DeprecationWarning):
            second = lazy.uuid_index
        assert first is second

    def test_metadata_uuid_index_warns_at_caller_and_is_cached(
        self,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """CachedClusterMetadata.uuid_index warns at the caller and is built once."""
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            first = sample_metadata.uuid_index
            second = sample_metadata.uuid_index
        deprecations = [w for w in caught if issubclass(w.category, DeprecationWarning)]
        assert len(deprecations) == 2
        assert all(w.filename == __file__ for w in deprecations)
        assert first is second
        assert "11111111-1111-1111-1111-111111111111" in first


class TestIsStaleDelegation:
    """is_stale works without materialization."""

    def test_is_stale_fresh(self, populated_db: ClusterMetadataDB) -> None:
        """Fresh cache is not stale."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None
        assert lazy.is_stale(ttl_days=30) is False

    def test_is_stale_old(self, db: ClusterMetadataDB) -> None:
        """Old cache is stale."""
        old_time = datetime.now(UTC) - timedelta(days=35)
        meta = CachedClusterMetadata(
            cluster_name="old-cluster",
            cached_at=old_time,
        )
        db.set("old-cluster", meta)

        lazy = db.get_lazy("old-cluster")
        assert lazy is not None
        assert lazy.is_stale(ttl_days=30) is True

    def test_is_stale_no_materialization(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """is_stale does not trigger a DataSource query (uses envelope data)."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None

        query_count = 0

        from pynetappfoundry.data.source import DataSource

        original_query = DataSource.query

        def counting_query(self: DataSource, *args: Any, **kwargs: Any) -> Any:
            nonlocal query_count
            query_count += 1
            return original_query(self, *args, **kwargs)

        with patch.object(DataSource, "query", counting_query):
            lazy.is_stale(ttl_days=30)

        assert query_count == 0, "is_stale should not query DataSource"


class TestDelegatedMethods:
    """Tests for methods that delegate to the materialized instance."""

    def test_to_flat_dict(self, populated_db: ClusterMetadataDB) -> None:
        """to_flat_dict() delegates to materialized metadata."""
        lazy = populated_db.get_lazy("test-cluster")
        eager = populated_db.get("test-cluster")
        assert lazy is not None
        assert eager is not None
        assert lazy.to_flat_dict() == eager.to_flat_dict()

    def test_model_dump_matches_eager(self, populated_db: ClusterMetadataDB) -> None:
        """model_dump() matches eager loading."""
        lazy = populated_db.get_lazy("test-cluster")
        eager = populated_db.get("test-cluster")
        assert lazy is not None
        assert eager is not None
        assert lazy.model_dump() == eager.model_dump()

    def test_model_dump_json_matches_eager(self, populated_db: ClusterMetadataDB) -> None:
        """model_dump_json() matches eager loading."""
        lazy = populated_db.get_lazy("test-cluster")
        eager = populated_db.get("test-cluster")
        assert lazy is not None
        assert eager is not None
        # Parse both to compare as dicts (ordering may differ)
        import json

        lazy_data = json.loads(lazy.model_dump_json())
        eager_data = json.loads(eager.model_dump_json())
        assert lazy_data == eager_data


class TestGetLazy:
    """Tests for ClusterMetadataDB.get_lazy()."""

    def test_get_lazy_returns_lazy_instance(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """get_lazy() returns a LazyClusterMetadata instance."""
        result = populated_db.get_lazy("test-cluster")
        assert isinstance(result, LazyClusterMetadata)

    def test_get_lazy_returns_none_for_missing(
        self,
        db: ClusterMetadataDB,
    ) -> None:
        """get_lazy() returns None when cluster not in DB."""
        result = db.get_lazy("nonexistent")
        assert result is None

    def test_get_lazy_invalid_name(self, db: ClusterMetadataDB) -> None:
        """get_lazy() raises ValueError for invalid cluster name."""
        with pytest.raises(ValueError, match="Invalid cluster name"):
            db.get_lazy("123invalid")

    def test_get_lazy_equivalent_to_get(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """get_lazy()._materialize() produces same data as get()."""
        lazy = populated_db.get_lazy("test-cluster")
        eager = populated_db.get("test-cluster")
        assert lazy is not None
        assert eager is not None
        assert lazy._materialize().model_dump() == eager.model_dump()


class TestDefaultFallback:
    """Tests for the DataSource -> default fallback chain."""

    def test_default_when_no_datasource(
        self,
        lazy_metadata_factory: Callable[..., LazyClusterMetadata],
    ) -> None:
        """Without DataSource, model defaults are returned."""
        lazy = lazy_metadata_factory(
            cluster_name="test-cluster",
            cached_at="2024-01-01T00:00:00+00:00",
            cache_version="1.0",
            config=None,
        )

        # cloud default is an empty list
        assert lazy.cloud == []
        # cluster default is an empty OntapCluster
        assert isinstance(lazy.cluster, OntapCluster)

    def test_db_less_materialize(
        self,
        lazy_metadata_factory: Callable[..., LazyClusterMetadata],
    ) -> None:
        """Materialization works without a DataSource (defaults only)."""
        lazy = lazy_metadata_factory(
            cluster_name="test-cluster",
            cached_at="2024-01-01T00:00:00+00:00",
            cache_version="1.0",
            config=None,
        )

        full = lazy._materialize()
        assert isinstance(full, CachedClusterMetadata)
        assert full.cluster_name == "test-cluster"


class TestDataFieldsConstant:
    """Verify _DATA_FIELDS matches CachedClusterMetadata data fields."""

    def test_data_fields_match_model(self) -> None:
        """_DATA_FIELDS matches CachedClusterMetadata non-envelope fields."""
        envelope = {"cluster_name", "cached_at", "cache_version"}
        model_data_fields = set(CachedClusterMetadata.model_fields.keys()) - envelope
        assert model_data_fields == _DATA_FIELDS


class TestDataSourceShim:
    """Phase 3b (#502): verify the shim routes through :class:`DataSource`.

    Mirrors the ``OntapBackend`` test style from ``test_backends.py``:
    the shim's ``DataSource`` is patched or observed, and each test
    pins one routing behavior.
    """

    def test_storage_access_routes_through_datasource(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """Accessing .storage calls DataSource.query for storage models."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None

        from pynetappfoundry.data.source import DataSource

        observed_models: list[str] = []
        original_query = DataSource.query

        def tracking_query(self: DataSource, model_class: type, **kwargs: Any) -> Any:
            observed_models.append(model_class.__name__)
            return original_query(self, model_class, **kwargs)

        with patch.object(DataSource, "query", tracking_query):
            _ = lazy.storage

        # At minimum, OntapVolume must be among the storage-side queries.
        assert "OntapVolume" in observed_models
        # And everything queried must correspond to a storage table entry.
        expected_storage = {
            "OntapAggregate",
            "OntapSvm",
            "OntapCloudTarget",
            "OntapVolume",
            "OntapQtree",
            "OntapSnapshotPolicy",
            "OntapSchedule",
            "OntapLun",
            "OntapIgroup",
            "OntapQosPolicy",
            "OntapFlexcache",
            "OntapTopMetricsSvmUser",
            "OntapSvmWebService",
        }
        assert set(observed_models).issubset(expected_storage), (
            f"Unexpected non-storage model queried: {set(observed_models) - expected_storage}"
        )

    def test_lazy_isolation_storage_does_not_load_network(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """Accessing .storage does not call DataSource.query for network models."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None

        from pynetappfoundry.data.source import DataSource

        observed_models: list[str] = []
        original_query = DataSource.query

        def tracking_query(self: DataSource, model_class: type, **kwargs: Any) -> Any:
            observed_models.append(model_class.__name__)
            return original_query(self, model_class, **kwargs)

        with patch.object(DataSource, "query", tracking_query):
            _ = lazy.storage

        network_models = {
            "OntapDns",
            "OntapIpInterface",
            "OntapIpSubnet",
            "OntapBroadcastDomain",
        }
        assert not (network_models & set(observed_models)), (
            f"Network model queried while loading storage: {network_models & set(observed_models)}"
        )

    def test_storage_reassembles_into_storage_info(
        self,
        populated_db: ClusterMetadataDB,
    ) -> None:
        """Lazy-loaded .storage validates as a StorageInfo instance."""
        lazy = populated_db.get_lazy("test-cluster")
        assert lazy is not None

        storage = lazy.storage
        assert isinstance(storage, StorageInfo)
        assert len(storage.volumes) == 1
        assert storage.volumes[0].name == "vol1"

    def test_cache_miss_falls_back_to_default(
        self,
        db: ClusterMetadataDB,
    ) -> None:
        """When DataSource returns empty, the group falls through to default."""
        # Populate only the envelope + cloud so storage queries return empty.
        empty = CachedClusterMetadata(
            cluster_name="empty-cluster",
            cloud=[CloudMetadata(provider="GCP")],
        )
        db.set("empty-cluster", empty)

        lazy = db.get_lazy("empty-cluster")
        assert lazy is not None

        # Storage should be the StorageInfo default (all empty lists).
        storage = lazy.storage
        assert isinstance(storage, StorageInfo)
        assert storage.volumes == []
        assert storage.aggregates == []


class TestLiveLoader:
    """Issue #869: with a live_loader, field groups come from it and never from the cache."""

    @staticmethod
    def _lazy(loader: Callable[[str], Any]) -> LazyClusterMetadata:
        return LazyClusterMetadata(
            cluster_name="c1",
            cached_at=datetime.now(UTC).isoformat(),
            cache_version="2.1",
            config=MagicMock(),
            live_loader=loader,
        )

    def test_groups_come_from_the_loader(self) -> None:
        nodes = [OntapNodeResponse(name="node1")]
        loader = MagicMock(side_effect=lambda group: {"nodes": nodes}.get(group))

        lazy = self._lazy(loader)

        assert lazy.nodes == nodes
        loader.assert_called_once_with("nodes")

    def test_each_group_is_loaded_once(self) -> None:
        loader = MagicMock(return_value=[])
        lazy = self._lazy(loader)

        _ = lazy.nodes
        _ = lazy.nodes
        _ = lazy.license_packages

        assert [c.args[0] for c in loader.call_args_list] == ["nodes", "license_packages"]

    def test_never_builds_a_data_source(self) -> None:
        """Live reads must not open the cache through DataSource."""
        lazy = self._lazy(MagicMock(return_value=OntapCluster(name="c1")))

        with patch.object(LazyClusterMetadata, "_query_group_via_datasource") as cache_read:
            _ = lazy.cluster

        cache_read.assert_not_called()
        assert lazy._data_source is None

    def test_none_falls_back_to_the_default(self) -> None:
        lazy = self._lazy(MagicMock(return_value=None))

        assert lazy.storage == StorageInfo()

    def test_container_dicts_still_validate(self) -> None:
        lazy = self._lazy(MagicMock(return_value={"svms": []}))

        assert isinstance(lazy.storage, StorageInfo)


class TestLazyClusterTraits:
    """#967: ``cluster_traits`` is a lazily loaded data field."""

    def test_lazy_loads_cluster_traits(self, db: ClusterMetadataDB) -> None:
        db.set(
            "test-cluster",
            CachedClusterMetadata(
                cluster_name="test-cluster",
                cluster_traits=ClusterTraits(is_ha=True, is_cloud=True),
            ),
        )
        lazy = db.get_lazy("test-cluster")
        assert lazy is not None
        got = lazy.cluster_traits
        assert isinstance(got, ClusterTraits)
        assert got.model_dump() == {"is_ha": True, "is_cloud": True}


class TestCollectionGaps:
    """LazyClusterMetadata reads completeness like the database does (#1353)."""

    def test_entry_without_statuses_reports_unknown_gaps(self, db: ClusterMetadataDB) -> None:
        db.set("c1", CachedClusterMetadata(cluster_name="c1"))
        lazy = db.get_lazy("c1")
        assert lazy is not None
        assert [g.path for g in lazy.collection_gaps(["nodes", "cloud"])] == ["nodes", "cloud"]

    def test_complete_entry_has_no_gaps(self, db: ClusterMetadataDB) -> None:
        from pynetappfoundry.cache.completeness import complete_statuses

        db.set(
            "c1", CachedClusterMetadata(cluster_name="c1", collection_status=complete_statuses())
        )
        lazy = db.get_lazy("c1")
        assert lazy is not None
        assert lazy.collection_gaps(["nodes", "cloud"]) == []

    def test_live_loader_status_is_never_memoized(self) -> None:
        calls: list[str] = []
        statuses: list[Any] = []

        def loader(name: str) -> Any:
            calls.append(name)
            return list(statuses) if name == "collection_status" else None

        lazy = LazyClusterMetadata("c1", "2024-01-01T00:00:00+00:00", "3.1", live_loader=loader)
        assert lazy.collection_status == []
        from pynetappfoundry.cache.completeness import CollectionStatus

        statuses.append(CollectionStatus(metadata_path="nodes", state="complete"))
        assert len(lazy.collection_status) == 1
        assert calls.count("collection_status") == 2

    def test_materialize_loads_status_last(self) -> None:
        order: list[str] = []

        def loader(name: str) -> Any:
            order.append(name)
            return None

        lazy = LazyClusterMetadata("c1", "2024-01-01T00:00:00+00:00", "3.1", live_loader=loader)
        lazy._materialize()
        assert order[-1] == "collection_status"
