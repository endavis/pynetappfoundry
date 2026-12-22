"""Tests for the shared cluster platform and license type answers."""

from __future__ import annotations

import pytest

from pynetappfoundry.core.cluster_platform import (
    LICENSE_BYOL,
    LICENSE_CLOUD_CAPACITY,
    LICENSE_DATA_TIERING,
    LICENSE_SELECT,
    SHORT_CHECK_LICENSE_TYPES,
    ClusterPlatform,
    cluster_platform,
    license_type,
)
from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits


def _node(model: str = "", serial: str = "", ha_enabled: bool = False) -> OntapNodeResponse:
    return OntapNodeResponse.model_validate(
        {"model": model, "serial_number": serial, "ha": {"enabled": ha_enabled}}
    )


class TestClusterPlatform:
    def test_traits_win_over_node_signals(self) -> None:
        cvo_node = _node("CDvM200", "909201400")
        assert cluster_platform([cvo_node], ClusterTraits(is_cloud=False)).is_cloud is False
        assert cluster_platform([_node("FAS8200")], ClusterTraits(is_cloud=True)).is_cloud is True

    def test_no_traits_cloud_by_model(self) -> None:
        assert cluster_platform([_node("CDvM200")]).is_cloud is True

    def test_no_traits_cloud_by_serial(self) -> None:
        assert cluster_platform([_node("", "909201400")]).is_cloud is True

    def test_no_traits_onprem(self) -> None:
        assert cluster_platform([_node("FAS8200", "721000")]).is_cloud is False

    def test_ha_by_node_count_regardless_of_ha_enabled(self) -> None:
        platform = cluster_platform([_node(), _node()])
        assert platform.is_ha is True
        assert platform.node_count == 2

    def test_single_node_is_not_ha_even_if_traits_say_ha(self) -> None:
        assert cluster_platform([_node()], ClusterTraits(is_ha=True)).is_ha is False

    def test_empty_nodes_use_traits_ha(self) -> None:
        assert cluster_platform([], ClusterTraits(is_ha=True)).is_ha is True
        assert cluster_platform([]).is_ha is False
        assert cluster_platform([]).node_count == 0

    def test_provider_from_first_cloud_record(self) -> None:
        cloud = [CloudMetadata(provider="Azure"), CloudMetadata(provider="AWS")]
        assert cluster_platform([_node()], cloud=cloud).provider == "Azure"
        assert cluster_platform([_node()]).provider == ""

    @pytest.mark.parametrize(
        ("is_cloud", "is_ha", "label"),
        [
            (True, False, "CVO"),
            (True, True, "CVO HA"),
            (False, False, "On-prem"),
            (False, True, "On-prem HA"),
        ],
    )
    def test_cluster_type_labels(self, is_cloud: bool, is_ha: bool, label: str) -> None:
        assert ClusterPlatform(is_cloud, is_ha, 1, "").cluster_type == label


class TestLicenseType:
    @pytest.mark.parametrize(
        ("serial", "label"),
        [
            ("9092000001", LICENSE_CLOUD_CAPACITY),
            ("2265000001", LICENSE_DATA_TIERING),
            ("3200000001", LICENSE_SELECT),
            ("1000000001", LICENSE_BYOL),
            ("", LICENSE_BYOL),
        ],
    )
    def test_prefixes(self, serial: str, label: str) -> None:
        assert license_type(serial) == label

    def test_short_check_set(self) -> None:
        expected = frozenset({LICENSE_CLOUD_CAPACITY, LICENSE_DATA_TIERING})
        assert expected == SHORT_CHECK_LICENSE_TYPES
