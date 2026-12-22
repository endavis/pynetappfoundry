"""Tests for cache diff engine."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from pynetappfoundry.cache._metadata import CachedClusterMetadata
from pynetappfoundry.cache.diff import (
    EntityConfig,
    _build_entity_configs,
    _diff_cluster_info,
    _diff_entity_list,
    _diff_mediator_info,
    _get_display_name,
    _get_entities,
    _get_entity_configs,
    _get_tracked_fields,
    compute_diff,
    format_diff_summary,
)
from pynetappfoundry.models.ontap.cluster.mediators.model import OntapMediatorResponse
from pynetappfoundry.models.ontap.cluster.model import OntapCluster, OntapClusterVersion
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
from pynetappfoundry.models.ontap.protocols.cifs.shares.model import OntapCifsShare
from pynetappfoundry.models.ontap.protocols.nfs.export_policies.model import OntapExportPolicy
from pynetappfoundry.models.ontap.snapmirror.relationships.model import (
    OntapSnapmirrorRelationship,
)
from pynetappfoundry.models.ontap.storage.aggregates.model import OntapAggregate
from pynetappfoundry.models.ontap.storage.qtrees.model import OntapQtree

# ---------------------------------------------------------------------------
# Constants — valid UUID strings for OntapUUID-validated fields
# ---------------------------------------------------------------------------

UUID1 = "00000000-0000-0000-0000-000000000001"
UUID2 = "00000000-0000-0000-0000-000000000002"
UUID3 = "00000000-0000-0000-0000-000000000003"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_metadata(**kwargs: Any) -> CachedClusterMetadata:
    """Create a CachedClusterMetadata with sensible defaults."""
    defaults: dict[str, Any] = {"cluster_name": "test-cluster"}
    defaults.update(kwargs)
    return CachedClusterMetadata(**defaults)


def _node(uuid: str, name: str, **kw: Any) -> OntapNodeResponse:
    return OntapNodeResponse(uuid=uuid, name=name, **kw)


def _aggregate(uuid: str, name: str, **kw: Any) -> OntapAggregate:
    return OntapAggregate(uuid=uuid, name=name, **kw)


def _snapmirror(uuid: str, source_path: str, destination_path: str) -> OntapSnapmirrorRelationship:
    from pynetappfoundry.models.ontap.snapmirror.relationships.model import (
        OntapSnapmirrorRelationshipDestination,
        OntapSnapmirrorRelationshipSource,
    )

    return OntapSnapmirrorRelationship(
        uuid=uuid,
        source=OntapSnapmirrorRelationshipSource(path=source_path),
        destination=OntapSnapmirrorRelationshipDestination(path=destination_path),
    )


# ---------------------------------------------------------------------------
# TestGetEntities
# ---------------------------------------------------------------------------


class TestGetEntities:
    """Verify _get_entities() path resolution."""

    def test_top_level_list(self) -> None:
        """'nodes' resolves to metadata.nodes."""
        md = _make_metadata(nodes=[_node(UUID1, "n1")])
        result = _get_entities(md, "nodes")
        assert len(result) == 1
        assert result[0].name == "n1"

    def test_nested_list(self) -> None:
        """'storage.aggregates' resolves to metadata.storage.aggregates."""
        from pynetappfoundry.models.ontap.storage.model import StorageInfo

        aggr = _aggregate(UUID1, "aggr1")
        md = _make_metadata(storage=StorageInfo(aggregates=[aggr]))
        result = _get_entities(md, "storage.aggregates")
        assert len(result) == 1
        assert result[0].name == "aggr1"

    def test_missing_path_returns_empty(self) -> None:
        """Nonexistent path returns []."""
        md = _make_metadata()
        result = _get_entities(md, "nonexistent.path")
        assert result == []

    def test_none_intermediate_returns_empty(self) -> None:
        """Path through None intermediate returns []."""
        md = _make_metadata()
        # Force an intermediate to None via object manipulation
        object.__setattr__(md, "storage", None)
        result = _get_entities(md, "storage.aggregates")
        assert result == []


# ---------------------------------------------------------------------------
# TestGetTrackedFields
# ---------------------------------------------------------------------------


class TestGetTrackedFields:
    """Verify _get_tracked_fields()."""

    def test_excludes_key_field(self) -> None:
        """key_field is excluded from tracked fields."""
        config = EntityConfig(
            key_field="uuid",
            model_class=OntapNodeResponse,
            display_field="name",
        )
        tracked = _get_tracked_fields(config)
        assert "uuid" not in tracked

    def test_returns_all_other_fields(self) -> None:
        """All non-key fields are returned."""
        config = EntityConfig(
            key_field="uuid",
            model_class=OntapNodeResponse,
            display_field="name",
        )
        tracked = _get_tracked_fields(config)
        all_fields = list(OntapNodeResponse.model_fields)
        expected = [f for f in all_fields if f != "uuid"]
        assert tracked == expected


# ---------------------------------------------------------------------------
# TestGetDisplayName
# ---------------------------------------------------------------------------


class TestGetDisplayName:
    """Verify _get_display_name()."""

    def test_simple_attribute(self) -> None:
        """Plain attribute name lookup."""
        node = _node(UUID1, "node-1")
        assert _get_display_name(node, "name") == "node-1"

    def test_format_template(self) -> None:
        """{source.path}->{destination.path} style template."""
        sm = _snapmirror(UUID1, "svm1:vol1", "svm2:vol2")
        result = _get_display_name(sm, "{source.path}->{destination.path}")
        assert result == "svm1:vol1->svm2:vol2"

    def test_int_display_field_zero(self) -> None:
        """Int display_field with value 0 returns '0', not model repr."""
        policy = OntapExportPolicy(id=0)
        result = _get_display_name(policy, "id")
        assert result == "0"

    def test_missing_attribute_fallback(self) -> None:
        """Falls back to str(entity) when attribute is empty."""
        node = _node(UUID1, "")
        result = _get_display_name(node, "name")
        # name is empty string, so falls back to str(entity)
        assert result == str(node)


# ---------------------------------------------------------------------------
# TestDiffEntityList
# ---------------------------------------------------------------------------


class TestDiffEntityList:
    """Verify _diff_entity_list()."""

    @pytest.fixture
    def node_config(self) -> EntityConfig:
        return EntityConfig(
            key_field="uuid",
            model_class=OntapNodeResponse,
            display_field="name",
        )

    def test_no_changes(self, node_config: EntityConfig) -> None:
        """Identical lists produce empty diff."""
        nodes = [_node(UUID1, "n1")]
        changes = _diff_entity_list("nodes", nodes, nodes, node_config)
        assert changes == []

    def test_entity_added(self, node_config: EntityConfig) -> None:
        """New entity detected as 'added'."""
        before: list[Any] = []
        after = [_node(UUID1, "n1")]
        changes = _diff_entity_list("nodes", before, after, node_config)
        assert len(changes) == 1
        assert changes[0]["type"] == "added"
        assert changes[0]["entity"] == "n1"
        assert changes[0]["category"] == "nodes"

    def test_entity_removed(self, node_config: EntityConfig) -> None:
        """Missing entity detected as 'removed'."""
        before = [_node(UUID1, "n1")]
        after: list[Any] = []
        changes = _diff_entity_list("nodes", before, after, node_config)
        assert len(changes) == 1
        assert changes[0]["type"] == "removed"
        assert changes[0]["entity"] == "n1"

    def test_entity_modified(self, node_config: EntityConfig) -> None:
        """Changed field detected with old/new values."""
        before = [_node(UUID1, "n1", serial_number="SN-OLD")]
        after = [_node(UUID1, "n1", serial_number="SN-NEW")]
        changes = _diff_entity_list("nodes", before, after, node_config)
        mod_changes = [c for c in changes if c["type"] == "modified"]
        assert len(mod_changes) == 1
        assert mod_changes[0]["field"] == "serial_number"
        assert mod_changes[0]["old"] == "SN-OLD"
        assert mod_changes[0]["new"] == "SN-NEW"

    def test_multiple_changes(self, node_config: EntityConfig) -> None:
        """Added + removed + modified in one diff."""
        before = [
            _node(UUID1, "n1", serial_number="SN1"),
            _node(UUID2, "n2"),
        ]
        after = [
            _node(UUID1, "n1", serial_number="SN1-MOD"),
            _node(UUID3, "n3"),
        ]
        changes = _diff_entity_list("nodes", before, after, node_config)
        types = {c["type"] for c in changes}
        assert types == {"added", "removed", "modified"}

    def test_entity_with_int_key_zero_added(self) -> None:
        """Entity with int key_field=0 detected as added."""
        config = _get_entity_configs()["protocols.nfs_export_policies"]
        before: list[Any] = []
        after = [OntapExportPolicy(id=0, name="default", svm={"name": "svm1"})]  # type: ignore[arg-type]
        changes = _diff_entity_list("protocols.nfs_export_policies", before, after, config)
        assert len(changes) == 1
        assert changes[0]["type"] == "added"
        assert changes[0]["entity"] == "svm1/default"

    def test_entity_with_int_key_zero_removed(self) -> None:
        """Entity with int key_field=0 detected as removed."""
        config = _get_entity_configs()["protocols.nfs_export_policies"]
        before = [OntapExportPolicy(id=0, name="default", svm={"name": "svm1"})]  # type: ignore[arg-type]
        after: list[Any] = []
        changes = _diff_entity_list("protocols.nfs_export_policies", before, after, config)
        assert len(changes) == 1
        assert changes[0]["type"] == "removed"
        assert changes[0]["entity"] == "svm1/default"

    def test_entity_with_int_key_zero_modified(self) -> None:
        """Entity with int key_field=0 and changed field detected as modified."""
        config = _get_entity_configs()["protocols.nfs_export_policies"]
        svm: Any = {"name": "svm1"}
        before = [OntapExportPolicy(id=0, name="default", svm=svm)]
        after = [OntapExportPolicy(id=0, name="renamed", svm=svm)]
        changes = _diff_entity_list("protocols.nfs_export_policies", before, after, config)
        mod_changes = [c for c in changes if c["type"] == "modified"]
        assert len(mod_changes) == 1
        assert mod_changes[0]["entity"] == "svm1/renamed"
        assert mod_changes[0]["field"] == "name"
        assert mod_changes[0]["old"] == "default"
        assert mod_changes[0]["new"] == "renamed"

    def test_same_named_policies_on_different_svms_are_distinct(self) -> None:
        """Two same-named policies with different ids are two entities."""
        config = _get_entity_configs()["protocols.nfs_export_policies"]
        after = [
            OntapExportPolicy(id=1, name="default", svm={"name": "svm1"}),  # type: ignore[arg-type]
            OntapExportPolicy(id=2, name="default", svm={"name": "svm2"}),  # type: ignore[arg-type]
        ]
        changes = _diff_entity_list("protocols.nfs_export_policies", [], after, config)
        assert sorted(c["entity"] for c in changes) == ["svm1/default", "svm2/default"]


# ---------------------------------------------------------------------------
# TestComputeDiff
# ---------------------------------------------------------------------------


class TestComputeDiff:
    """Verify compute_diff() end-to-end."""

    def test_initial_capture_all_added(self) -> None:
        """before=None records all entities as 'added'."""
        md = _make_metadata(
            nodes=[_node(UUID1, "n1")],
            cluster=OntapCluster(name="test-cluster"),
        )
        changes = compute_diff(None, md)
        added = [c for c in changes if c["type"] == "added"]
        # At minimum: 1 node + 1 cluster
        assert len(added) >= 2
        entities = [c["entity"] for c in added]
        assert "n1" in entities
        assert "test-cluster" in entities

    def test_no_changes(self) -> None:
        """Identical snapshots produce empty diff."""
        md = _make_metadata(
            nodes=[_node(UUID1, "n1")],
            cluster=OntapCluster(name="test-cluster"),
        )
        changes = compute_diff(md, md)
        assert changes == []

    def test_changes_across_categories(self) -> None:
        """Detects changes in storage and nodes simultaneously."""
        from pynetappfoundry.models.ontap.storage.model import StorageInfo

        before = _make_metadata(
            nodes=[_node(UUID1, "n1")],
            storage=StorageInfo(aggregates=[_aggregate(UUID2, "aggr1", state="online")]),
        )
        after = _make_metadata(
            nodes=[_node(UUID1, "n1", serial_number="NEW-SN")],
            storage=StorageInfo(aggregates=[_aggregate(UUID2, "aggr1", state="offline")]),
        )
        changes = compute_diff(before, after)
        categories = {c["category"] for c in changes}
        assert "nodes" in categories
        assert "storage.aggregates" in categories


# ---------------------------------------------------------------------------
# TestDiffClusterInfo
# ---------------------------------------------------------------------------


class TestDiffClusterInfo:
    """Verify _diff_cluster_info()."""

    def test_initial_capture(self) -> None:
        """Records cluster as 'added' on initial capture."""
        md = _make_metadata(cluster=OntapCluster(name="test-cluster"))
        changes = _diff_cluster_info(None, md)
        assert len(changes) == 1
        assert changes[0]["type"] == "added"
        assert changes[0]["entity"] == "test-cluster"
        assert changes[0]["category"] == "cluster"

    def test_no_change(self) -> None:
        """Identical cluster info produces empty diff."""
        md = _make_metadata(
            cluster=OntapCluster(name="c1", version=OntapClusterVersion(full="9.14"))
        )
        changes = _diff_cluster_info(md, md)
        assert changes == []

    def test_field_modified(self) -> None:
        """Changed field detected."""
        before = _make_metadata(
            cluster=OntapCluster(name="c1", version=OntapClusterVersion(full="9.13")),
        )
        after = _make_metadata(
            cluster=OntapCluster(name="c1", version=OntapClusterVersion(full="9.14")),
        )
        changes = _diff_cluster_info(before, after)
        assert len(changes) == 1
        assert changes[0]["type"] == "modified"
        assert changes[0]["field"] == "version"
        assert changes[0]["old"].full == "9.13"
        assert changes[0]["new"].full == "9.14"


class TestDiffClusterTraits:
    """#967: ``ClusterTraits`` changes report under category ``cluster``."""

    def test_is_ha_change_reported_under_cluster(self) -> None:
        from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits

        before = _make_metadata(
            cluster=OntapCluster(name="c1"), cluster_traits=ClusterTraits(is_ha=False)
        )
        after = _make_metadata(
            cluster=OntapCluster(name="c1"), cluster_traits=ClusterTraits(is_ha=True)
        )
        changes = _diff_cluster_info(before, after)
        assert len(changes) == 1
        assert changes[0]["category"] == "cluster"
        assert changes[0]["entity"] == "c1"
        assert changes[0]["field"] == "is_ha"
        assert changes[0]["old"] is False
        assert changes[0]["new"] is True

    def test_nested_changes_serialize_into_history(self) -> None:
        import json

        from pynetappfoundry.cache._json import json_default

        before = _make_metadata(
            cluster=OntapCluster(name="c1", version=OntapClusterVersion(full="9.13"))
        )
        after = _make_metadata(
            cluster=OntapCluster(name="c1", version=OntapClusterVersion(full="9.14"))
        )
        change = _diff_cluster_info(before, after)[0]
        dumped = json.loads(json.dumps(change, default=json_default))
        assert dumped["field"] == "version"
        assert dumped["entity"] == "c1"
        assert dumped["new"]["full"] == "9.14"


# ---------------------------------------------------------------------------
# TestDiffMediatorInfo
# ---------------------------------------------------------------------------


class TestDiffMediatorInfo:
    """Verify _diff_mediator_info()."""

    def test_initial_capture_empty(self) -> None:
        """Empty mediator not recorded."""
        md = _make_metadata(mediator=OntapMediatorResponse())
        changes = _diff_mediator_info(None, md)
        assert changes == []

    def test_initial_capture_populated(self) -> None:
        """Populated mediator recorded as 'added'."""
        md = _make_metadata(
            mediator=OntapMediatorResponse(ip_address="10.0.0.1", port=31784),
        )
        changes = _diff_mediator_info(None, md)
        assert len(changes) == 1
        assert changes[0]["type"] == "added"
        assert changes[0]["entity"] == "mediator_config"

    def test_field_modified(self) -> None:
        """Changed field detected."""
        before = _make_metadata(
            mediator=OntapMediatorResponse(ip_address="10.0.0.1"),
        )
        after = _make_metadata(
            mediator=OntapMediatorResponse(ip_address="10.0.0.2"),
        )
        changes = _diff_mediator_info(before, after)
        mod = [c for c in changes if c["field"] == "ip_address"]
        assert len(mod) == 1
        assert mod[0]["old"] == "10.0.0.1"
        assert mod[0]["new"] == "10.0.0.2"


# ---------------------------------------------------------------------------
# TestFormatDiffSummary
# ---------------------------------------------------------------------------


class TestFormatDiffSummary:
    """Verify format_diff_summary()."""

    def test_no_changes(self) -> None:
        """Returns 'No changes detected.' for empty list."""
        assert format_diff_summary([]) == "No changes detected."

    def test_added_format(self) -> None:
        """'Added (N):' section with '+ category: entity'."""
        changes: list[dict[str, object]] = [
            {"type": "added", "category": "nodes", "entity": "n1"},
        ]
        result = format_diff_summary(changes)
        assert "Added (1):" in result
        assert "+ nodes: n1" in result

    def test_removed_format(self) -> None:
        """'Removed (N):' section."""
        changes: list[dict[str, object]] = [
            {"type": "removed", "category": "nodes", "entity": "n1"},
        ]
        result = format_diff_summary(changes)
        assert "Removed (1):" in result
        assert "- nodes: n1" in result

    def test_modified_format(self) -> None:
        """'Modified (N):' section with field/old/new."""
        changes: list[dict[str, object]] = [
            {
                "type": "modified",
                "category": "nodes",
                "entity": "n1",
                "field": "state",
                "old": "up",
                "new": "down",
            },
        ]
        result = format_diff_summary(changes)
        assert "Modified (1):" in result
        assert "~ nodes: n1.state: up -> down" in result

    def test_mixed_changes(self) -> None:
        """All three sections present."""
        changes: list[dict[str, object]] = [
            {"type": "added", "category": "nodes", "entity": "n1"},
            {"type": "removed", "category": "nodes", "entity": "n2"},
            {
                "type": "modified",
                "category": "nodes",
                "entity": "n3",
                "field": "state",
                "old": "up",
                "new": "down",
            },
        ]
        result = format_diff_summary(changes)
        assert "Added (1):" in result
        assert "Removed (1):" in result
        assert "Modified (1):" in result


# ---------------------------------------------------------------------------
# TestEntityConfigsIntegrity
# ---------------------------------------------------------------------------


class TestEntityConfigsIntegrity:
    """Verify _get_entity_configs() are correct."""

    def test_all_category_paths_resolve(self) -> None:
        """Every _get_entity_configs() key resolves on a default CachedClusterMetadata."""
        md = _make_metadata()
        for category in _get_entity_configs():
            result = _get_entities(md, category)
            assert isinstance(result, list), f"{category} did not resolve to a list"

    def test_all_key_fields_exist_on_model(self) -> None:
        """Each config's key_field resolves on model_class (supports dotted paths)."""
        for category, config in _get_entity_configs().items():
            for key_field in (*config.key_fields, *config.fallback_key_fields):
                parts = key_field.split(".")
                current_model: Any = config.model_class
                for i, part in enumerate(parts):
                    assert part in current_model.model_fields, (
                        f"{category}: key field '{key_field}' part '{part}' not in "
                        f"{current_model.__name__}.model_fields"
                    )
                    if i < len(parts) - 1:
                        current_model = current_model.model_fields[part].annotation

    def test_all_display_fields_exist_or_are_templates(self) -> None:
        """Each config's display_field is a valid field name or contains '{'."""
        for category, config in _get_entity_configs().items():
            if "{" in config.display_field:
                continue  # Template — valid
            assert config.display_field in config.model_class.model_fields, (
                f"{category}: display_field '{config.display_field}' not in "
                f"{config.model_class.__name__}.model_fields"
            )

    def test_entity_config_count(self) -> None:
        """Currently 27 configs (catches accidental additions/removals)."""
        assert len(_get_entity_configs()) == 27


# ---------------------------------------------------------------------------
# TestBuildEntityConfigs
# ---------------------------------------------------------------------------


class TestBuildEntityConfigs:
    """Verify _build_entity_configs() dynamic builder."""

    def test_returns_correct_count(self) -> None:
        """Builder discovers exactly 27 diffable entity categories."""
        configs = _build_entity_configs()
        assert len(configs) == 27

    def test_matches_lazy_accessor(self) -> None:
        """_build_entity_configs() and _get_entity_configs() return same data."""
        built = _build_entity_configs()
        cached = _get_entity_configs()
        assert set(built.keys()) == set(cached.keys())
        for key in built:
            assert built[key].key_field == cached[key].key_field
            assert built[key].model_class is cached[key].model_class
            assert built[key].display_field == cached[key].display_field

    def test_convention_uuid_model_gets_uuid_key(self) -> None:
        """Models with uuid field and no override get key_field='uuid'."""
        configs = _build_entity_configs()
        # OntapAggregate has uuid, no override
        config = configs["storage.aggregates"]
        assert config.key_field == "uuid"
        assert config.display_field == "name"

    def test_convention_name_default_display(self) -> None:
        """Convention defaults display_field to 'name'."""
        configs = _build_entity_configs()
        config = configs["nodes"]
        assert config.display_field == "name"

    def test_override_cloud_metadata(self) -> None:
        """CloudMetadata override: key_field='node', display_field='node'."""
        configs = _build_entity_configs()
        config = configs["cloud"]
        assert config.key_field == "node"
        assert config.display_field == "node"

    def test_override_dns(self) -> None:
        """OntapDns override: display_field='{svm.uuid}'."""
        configs = _build_entity_configs()
        config = configs["network.dns"]
        assert config.key_field == "uuid"
        assert config.display_field == "{svm.uuid}"

    def test_override_snapmirror_template(self) -> None:
        """OntapSnapmirrorRelationship override uses format template."""
        configs = _build_entity_configs()
        config = configs["relationships.snapmirror_destinations"]
        assert config.key_field == "uuid"
        assert "{" in config.display_field

    def test_override_export_policy(self) -> None:
        """OntapExportPolicy override: key_field='id'."""
        configs = _build_entity_configs()
        config = configs["protocols.nfs_export_policies"]
        assert config.key_field == "id"
        assert config.display_field == "{svm.name}/{name}"

    def test_override_nfs_services(self) -> None:
        """OntapNfsService override: key_field='svm.name'."""
        configs = _build_entity_configs()
        config = configs["protocols.nfs_services"]
        assert config.key_field == "svm.name"
        assert config.display_field == "{svm.name}"

    def test_override_cifs_services(self) -> None:
        """OntapCifsService override: key_field='svm.name'."""
        configs = _build_entity_configs()
        config = configs["protocols.cifs_services"]
        assert config.key_field == "svm.name"
        assert config.display_field == "{svm.name}"

    def test_override_cifs_shares(self) -> None:
        """OntapCifsShare override: key is svm.name + name (names repeat across SVMs)."""
        configs = _build_entity_configs()
        config = configs["protocols.cifs_shares"]
        assert config.key_fields == ("svm.name", "name")
        assert config.display_field == "{svm.name}/{name}"

    def test_override_license_packages(self) -> None:
        """OntapLicensePackageResponse override: key_field='name'."""
        configs = _build_entity_configs()
        config = configs["license_packages"]
        assert config.key_field == "name"
        assert config.display_field == "name"

    def test_override_qtrees(self) -> None:
        """OntapQtree override: key is svm.name + volume.name + name."""
        configs = _build_entity_configs()
        config = configs["storage.qtrees"]
        assert config.key_fields == ("svm.name", "volume.name", "name")
        assert config.display_field == "{svm.name}/{volume.name}/{name}"

    def test_singletons_excluded(self) -> None:
        """Singleton fields (cluster, mediator) are not in configs."""
        configs = _build_entity_configs()
        assert "cluster" not in configs
        assert "mediator" not in configs

    def test_metadata_fields_excluded(self) -> None:
        """Metadata fields (cluster_name, cached_at, cache_version) excluded."""
        configs = _build_entity_configs()
        assert "cluster_name" not in configs
        assert "cached_at" not in configs
        assert "cache_version" not in configs

    def test_nested_categories_have_dotted_paths(self) -> None:
        """Container fields produce dotted category paths."""
        configs = _build_entity_configs()
        nested = [k for k in configs if "." in k]
        assert len(nested) > 0
        assert "storage.aggregates" in configs
        assert "network.ip_interfaces" in configs
        assert "protocols.s3_buckets" in configs
        assert "relationships.cluster_peers" in configs

    def test_models_without_identity_key_excluded(self) -> None:
        """Models with no uuid/name and no override are skipped."""
        configs = _build_entity_configs()
        # OntapTopMetricsSvmUser has a TypeMapping but no uuid/name field
        categories_models = {cfg.model_class.__name__ for cfg in configs.values()}
        assert "OntapTopMetricsSvmUser" not in categories_models


# ---------------------------------------------------------------------------
# TestCompositeKeys (#1315)
# ---------------------------------------------------------------------------


def _share(svm: str, name: str, **kw: Any) -> OntapCifsShare:
    return OntapCifsShare.model_validate({"name": name, "svm": {"name": svm}, **kw})


def _qtree(svm: str, volume: str, name: str, **kw: Any) -> OntapQtree:
    return OntapQtree.model_validate(
        {"name": name, "svm": {"name": svm}, "volume": {"name": volume}, **kw}
    )


class TestCompositeKeys:
    """Names that repeat across SVMs or volumes must not collide."""

    def test_same_named_share_removed_from_one_svm(self) -> None:
        before = _make_metadata(
            protocols={"cifs_shares": [_share("svm1", "data"), _share("svm2", "data")]}
        )
        after = _make_metadata(protocols={"cifs_shares": [_share("svm1", "data")]})
        changes = [
            c for c in compute_diff(before, after) if c["category"] == "protocols.cifs_shares"
        ]
        assert changes == [
            {"category": "protocols.cifs_shares", "type": "removed", "entity": "svm2/data"}
        ]

    def test_same_named_share_added_on_second_svm(self) -> None:
        before = _make_metadata(protocols={"cifs_shares": [_share("svm1", "data")]})
        after = _make_metadata(
            protocols={"cifs_shares": [_share("svm1", "data"), _share("svm2", "data")]}
        )
        changes = [
            c for c in compute_diff(before, after) if c["category"] == "protocols.cifs_shares"
        ]
        assert [(c["type"], c["entity"]) for c in changes] == [("added", "svm2/data")]

    def test_same_named_share_modified_only_on_one_svm(self) -> None:
        before = _make_metadata(
            protocols={
                "cifs_shares": [
                    _share("svm1", "data", path="/a"),
                    _share("svm2", "data", path="/b"),
                ]
            }
        )
        after = _make_metadata(
            protocols={
                "cifs_shares": [
                    _share("svm1", "data", path="/a"),
                    _share("svm2", "data", path="/c"),
                ]
            }
        )
        changes = [
            c for c in compute_diff(before, after) if c["category"] == "protocols.cifs_shares"
        ]
        assert [(c["type"], c["entity"], c["field"], c["old"], c["new"]) for c in changes] == [
            ("modified", "svm2/data", "path", "/b", "/c")
        ]

    def test_same_named_qtrees_in_different_volumes(self) -> None:
        before = _make_metadata(
            storage={
                "qtrees": [
                    _qtree("s", "vol1", "q1"),
                    _qtree("s", "vol2", "q1"),
                    _qtree("s", "vol2", ""),
                ]
            }
        )
        after = _make_metadata(
            storage={"qtrees": [_qtree("s", "vol1", "q1"), _qtree("s", "vol2", "")]}
        )
        changes = [c for c in compute_diff(before, after) if c["category"] == "storage.qtrees"]
        assert [(c["type"], c["entity"]) for c in changes] == [("removed", "s/vol2/q1")]


class TestBlankAndDuplicateKeys:
    """Blank keys never collapse; duplicate keys warn instead of aborting."""

    @pytest.fixture
    def node_config(self) -> EntityConfig:
        return EntityConfig(key_field="uuid", model_class=OntapNodeResponse, display_field="name")

    def test_entities_without_uuid_do_not_collapse(self, node_config: EntityConfig) -> None:
        """Three uuid-less nodes keyed on uuid: removing one is reported."""
        before = [_node("", "a"), _node("", "b"), _node("", "c")]
        after = [_node("", "a"), _node("", "c")]
        changes = _diff_entity_list("nodes", before, after, node_config)
        assert [(c["type"], c["entity"]) for c in changes] == [("removed", "b")]

    def test_blank_key_falls_back_to_name_when_configured(self, node_config: EntityConfig) -> None:
        config = EntityConfig(
            key_field="uuid",
            model_class=OntapNodeResponse,
            display_field="name",
            fallback_key_fields=("name",),
        )
        changes = _diff_entity_list(
            "nodes", [_node("", "a", state="up")], [_node("", "a", state="down")], config
        )
        assert [(c["type"], c["field"], c["old"], c["new"]) for c in changes] == [
            ("modified", "state", "up", "down")
        ]

    def test_default_configs_fall_back_for_uuid_models(self) -> None:
        configs = _get_entity_configs()
        assert configs["nodes"].fallback_key_fields == ("name",)
        assert configs["storage.volumes"].fallback_key_fields == ("svm.name", "name")

    def test_fully_blank_entities_matched_by_content(self, node_config: EntityConfig) -> None:
        changes = _diff_entity_list(
            "nodes", [_node("", "")], [_node("", ""), _node("", "")], node_config
        )
        assert [c["type"] for c in changes] == ["added"]

    def test_duplicate_key_logs_and_still_records_added(
        self, node_config: EntityConfig, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger="pynetappfoundry.cache.diff"):
            changes = _diff_entity_list(
                "nodes", [_node(UUID1, "a")], [_node(UUID1, "a"), _node(UUID1, "a2")], node_config
            )
        assert [c["type"] for c in changes if c["type"] != "modified"] == ["added"]
        assert any("shared by several entities" in r.getMessage() for r in caplog.records)

    def test_duplicate_key_removed_is_recorded(self, node_config: EntityConfig) -> None:
        changes = _diff_entity_list(
            "nodes", [_node(UUID1, "a"), _node(UUID1, "a")], [_node(UUID1, "a")], node_config
        )
        assert [c["type"] for c in changes] == ["removed"]

    def test_duplicate_key_does_not_raise_in_compute_diff(self) -> None:
        before = _make_metadata(nodes=[_node(UUID1, "a"), _node(UUID1, "b")])
        after = _make_metadata(nodes=[_node(UUID1, "a")])
        changes = compute_diff(before, after)
        assert [c["type"] for c in changes if c["category"] == "nodes"] == ["removed"]


# ---------------------------------------------------------------------------
# Unconfirmed changes (#1353)
# ---------------------------------------------------------------------------


def _status(path: str, state: str, *, rows_kept: bool = False) -> Any:
    from pynetappfoundry.cache.completeness import CollectionStatus

    return CollectionStatus(metadata_path=path, state=state, rows_kept=rows_kept)


class TestUnconfirmed:
    """A removal or addition one side's incomplete collection may explain is not a change."""

    def _pair(
        self,
        *,
        before_status: list[Any] | None = None,
        after_status: list[Any] | None = None,
    ) -> tuple[CachedClusterMetadata, CachedClusterMetadata]:
        before = _make_metadata(
            nodes=[_node(UUID1, "n1"), _node(UUID2, "n2")],
            collection_status=before_status or [],
        )
        after = _make_metadata(nodes=[_node(UUID1, "n1")], collection_status=after_status or [])
        return before, after

    def test_removed_on_an_incomplete_after_side_is_unconfirmed(self) -> None:
        before, after = self._pair(after_status=[_status("nodes", "incomplete")])
        [change] = compute_diff(before, after)
        assert change["type"] == "unconfirmed"
        assert change["was"] == "removed"
        assert change["entity"] == "n2"
        assert change["category"] == "nodes"

    def test_added_on_an_incomplete_before_side_is_unconfirmed(self) -> None:
        before = _make_metadata(
            nodes=[_node(UUID1, "n1")], collection_status=[_status("nodes", "incomplete")]
        )
        after = _make_metadata(nodes=[_node(UUID1, "n1"), _node(UUID2, "n2")])
        [change] = compute_diff(before, after)
        assert change["type"] == "unconfirmed"
        assert change["was"] == "added"
        assert change["entity"] == "n2"

    def test_removed_stays_removed_when_the_after_side_is_complete(self) -> None:
        before, after = self._pair(after_status=[_status("nodes", "complete")])
        [change] = compute_diff(before, after)
        assert change["type"] == "removed"

    def test_unknown_keeps_todays_types(self) -> None:
        before, after = self._pair()
        [change] = compute_diff(before, after)
        assert change["type"] == "removed"

    def test_rows_kept_are_trusted(self) -> None:
        before, after = self._pair(after_status=[_status("nodes", "incomplete", rows_kept=True)])
        [change] = compute_diff(before, after)
        assert change["type"] == "removed"

    def test_other_categories_are_unaffected(self) -> None:
        before, after = self._pair(after_status=[_status("storage.volumes", "incomplete")])
        [change] = compute_diff(before, after)
        assert change["type"] == "removed"

    def test_modified_entities_are_still_reported(self) -> None:
        before = _make_metadata(nodes=[_node(UUID1, "n1", model="a")])
        after = _make_metadata(
            nodes=[_node(UUID1, "n1", model="b")],
            collection_status=[_status("nodes", "incomplete")],
        )
        [change] = compute_diff(before, after)
        assert change["type"] == "modified"

    def test_mediator_change_on_an_incomplete_side_is_unconfirmed(self) -> None:
        before = _make_metadata(mediator=OntapMediatorResponse(ip_address="10.0.0.1"))
        after = _make_metadata(collection_status=[_status("mediator", "incomplete")])
        changes = compute_diff(before, after)
        assert changes
        assert {c["type"] for c in changes} == {"unconfirmed"}
        assert {c["was"] for c in changes} == {"modified"}

    def test_summary_lists_unconfirmed_separately(self) -> None:
        before, after = self._pair(after_status=[_status("nodes", "incomplete")])
        text = format_diff_summary(compute_diff(before, after))
        assert "Unconfirmed (1):" in text
        assert "? nodes: n2 (was removed; collection incomplete)" in text
        assert "Removed" not in text

    def test_old_snapshot_without_statuses_still_loads(self) -> None:
        data = {"cluster_name": "c1", "cache_version": "3.0"}
        assert CachedClusterMetadata.model_validate(data).collection_status == []
