"""The HTML report's data-building, called without rendering."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
from pynetappfoundry.models.ontap.cluster.model import OntapCluster
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.models.ontap.network.ip.interfaces.model import (
    OntapIpInterface,
    OntapIpInterfaceLocation,
    OntapIpInterfaceLocationHomeNode,
)
from pynetappfoundry.reports._hierarchy import LOCATION_KEYS, location, nest
from pynetappfoundry.reports.cloud_source import CloudDetails
from pynetappfoundry.reports.html_data import (
    active_element_class,
    build_html_tree,
    html_cloud_info,
    read_html_cluster,
)


class _Result:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def first(self) -> Any:
        return self._items[0] if self._items else None

    def __iter__(self) -> Any:
        return iter(self._items)


def _lif(uuid: str, node: str) -> OntapIpInterface:
    return OntapIpInterface(
        uuid=uuid,
        location=OntapIpInterfaceLocation(home_node=OntapIpInterfaceLocationHomeNode(name=node)),
    )


class TestHierarchy:
    def test_location_of_a_mapping_fills_missing_keys(self) -> None:
        assert location({"div": "d", "region": "r"}) == ("d", "", "", "", "", "", "r")
        assert len(location({})) == len(LOCATION_KEYS)

    def test_location_of_an_object_reads_attributes(self) -> None:
        obj = MagicMock(spec=["div", "bu"])
        obj.div, obj.bu = "d", "b"
        assert location(obj)[:3] == ("d", "b", "")

    def test_nest_creates_levels_and_reuses_them(self) -> None:
        tree: dict[str, Any] = {}
        first: dict[str, Any] = nest(tree, ("a", "b", "c"), dict)
        first["x"] = 1
        again: dict[str, Any] = nest(tree, ("a", "b", "c"), dict)
        assert again is first
        assert tree == {"a": {"b": {"c": {"x": 1}}}}
        nest(tree, ("a", "z", "c"), dict)
        assert set(tree["a"]) == {"b", "z"}


class TestReadHtmlCluster:
    def test_reads_every_model_through_the_injected_source(self) -> None:
        cluster = OntapCluster(name="c1")
        traits = ClusterTraits(is_cloud=True)
        nodes = [OntapNodeResponse(name="n1")]
        interfaces = [_lif("", "x"), _lif("u1", "n1"), _lif("u2", "")]
        ds = MagicMock()

        def query(model: Any, **_: Any) -> _Result:
            by_model: dict[Any, list[Any]] = {
                OntapCluster: [cluster],
                ClusterTraits: [traits],
                OntapNodeResponse: nodes,
                OntapIpInterface: interfaces,
            }
            return _Result(by_model.get(model, []))

        ds.query.side_effect = query
        factory = MagicMock(return_value=ds)
        config = MagicMock()
        record = read_html_cluster(config, "c1", "10.0.0.1", data_source_factory=factory)
        factory.assert_called_once_with(config)
        assert record.management_ip == "10.0.0.1"
        assert record.cluster_info is cluster
        assert record.cluster_traits is traits
        assert record.nodes == nodes
        assert record.svms == []
        assert record.lif_home_node_by_uuid == {"u1": "n1"}

    def test_errors_propagate(self) -> None:
        factory = MagicMock(side_effect=RuntimeError("down"))
        with pytest.raises(RuntimeError, match="down"):
            read_html_cluster(MagicMock(), "c1", "1", data_source_factory=factory)


class _Source:
    def __init__(self, details: CloudDetails) -> None:
        self.details_result = details
        self.calls: list[dict[str, Any]] = []

    def details(self, name: str, **kwargs: Any) -> CloudDetails:
        self.calls.append({"name": name, **kwargs})
        return self.details_result


class TestHtmlCloudInfo:
    def test_no_entry_gives_none(self) -> None:
        assert html_cloud_info("c", None, nodes=[], traits=None, cloud_source=None) is None

    def test_source_details_are_shaped(self) -> None:
        meta = CloudMetadata(node="n1", provider="AWS", account_id="acct", region="us-east-1")
        source = _Source(CloudDetails("occm", [meta], None))
        entry = MagicMock()
        info = html_cloud_info(
            "c",
            entry,
            nodes=[OntapNodeResponse(name="n1")],
            traits=ClusterTraits(is_cloud=True),
            cloud_source=source,  # type: ignore[arg-type]
        )
        assert info is not None
        assert info.metadata == [meta]
        assert info.by_node == {"n1": meta}
        assert info.provider == "AWS"
        assert info.account_id == "acct"
        assert info.region == "us-east-1"
        assert info.source_label == "Console (OCCM cache)"
        assert source.calls[0]["node_names"] == ["n1"]
        assert source.calls[0]["is_cloud"] is True

    def test_cli_only_path_skips_non_cloud_with_a_debug_message(self) -> None:
        messages: list[str] = []
        entry = MagicMock()
        info = html_cloud_info(
            "c",
            entry,
            nodes=[OntapNodeResponse(name="n1")],
            traits=ClusterTraits(is_cloud=False),
            cloud_source=None,
            debug=messages.append,
        )
        assert info is not None
        assert info.metadata == []
        assert messages == ["Skipping cloud metadata for non-cloud cluster c"]

    def test_cli_only_path_reads_entry_cloud_for_a_cloud_cluster(self) -> None:
        meta = CloudMetadata(node="n1", provider="Azure")
        entry = MagicMock()
        entry.ontap.cloud = [meta]
        info = html_cloud_info(
            "c",
            entry,
            nodes=[OntapNodeResponse(name="n1")],
            traits=ClusterTraits(is_cloud=True),
            cloud_source=None,
        )
        assert info is not None
        assert info.provider == "Azure"
        assert info.source_label == ""


class TestActiveElementClass:
    def test_non_active_is_empty(self) -> None:
        assert active_element_class({"div": "d", "tags": ["x"]}) == ""
        assert active_element_class({"div": "d"}) == ""

    def test_active_joins_location_and_strips_symbols(self) -> None:
        entry = {"tags": ["active"], "div": "D&1", "bu": "b/u", "app": "a", "env": "e"}
        assert active_element_class(entry) == "D1-bu-a-e"
        assert active_element_class({**entry, "subapp": "s"}) == "D1-bu-a-e-s"


class TestBuildHtmlTree:
    def test_nests_clusters_by_location(self) -> None:
        a = {
            "div": "d",
            "bu": "b",
            "app": "a",
            "env": "e",
            "subapp": "",
            "cloud": "aws",
            "region": "r",
        }
        b = {**a, "region": "r2"}
        tree = build_html_tree([("c1", a), ("c2", a), ("c3", b)])
        region = tree["d"]["b"]["a"]["e"][""]["aws"]
        assert region["r"] == {"c1": a, "c2": a}
        assert region["r2"] == {"c3": b}
