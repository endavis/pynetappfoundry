"""Behavior tests for the HTML report's wiring: config lookups, defaults, data gathering (#1279).

The golden tests cover what the report renders; these cover what never reaches the HTML:
which config keys are read, what a cluster starts with, what is queried and logged.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from pynetappfoundry.cli.commands.reports._cloud_source import CloudDetails
from pynetappfoundry.cli.commands.reports.html import ClusterData, HTMLReportBuilder
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.models.ontap.network.ip.interfaces.model import (
    OntapIpInterface,
    OntapIpInterfaceLocation,
    OntapIpInterfaceLocationHomeNode,
)
from pynetappfoundry.models.ontap.svm.svms.model import OntapSvm

HTML_MODULE = "pynetappfoundry.cli.commands.reports.html"


class _RecordingCloudSource:
    """A cloud source that records how it was asked."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def details(self, cluster_name: str, **kwargs: Any) -> CloudDetails:
        self.calls.append({"cluster_name": cluster_name, **kwargs})
        return CloudDetails("none", [], None)


def _bare_cluster(config: MagicMock, **attrs: Any) -> ClusterData:
    builder = HTMLReportBuilder("T", {}, config)
    with patch.object(ClusterData, "_gather_data"):
        return ClusterData("cl-1", builder, **attrs)


class TestBuilderWiring:
    def test_builder_keeps_name_and_cloud_source(self, mock_config: MagicMock) -> None:
        source: Any = _RecordingCloudSource()
        builder = HTMLReportBuilder("My Report", {}, mock_config, cloud_source=source)
        assert builder.name == "My Report"
        assert builder.cloud_source is source

    def test_builder_without_cloud_source(self, mock_config: MagicMock) -> None:
        assert HTMLReportBuilder("T", {}, mock_config).cloud_source is None

    def test_counts_read_the_ip_key_of_each_section(self, mock_config: MagicMock) -> None:
        counts = {("aiqums", "ip"): 4, ("connectors", "ip"): 7}
        mock_config.count.side_effect = lambda section, key: counts[(section, key)]
        builder = HTMLReportBuilder("T", {}, mock_config)
        assert builder.counts == {"ha": 0, "sn": 0, "aiqums": 4, "connectors": 7}

    def test_cluster_gets_its_key_as_name_and_the_cloud_source(
        self, mock_config: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(ClusterData, "_gather_data", lambda self: None)
        source: Any = _RecordingCloudSource()
        entry: Any = {"ip": "10.0.0.1"}
        builder = HTMLReportBuilder("T", {"cl-key": entry}, mock_config, cloud_source=source)
        cluster = builder.clusterdata["cl-key"]
        assert cluster.name == "cl-key"
        assert cluster._cloud_source is source
        assert cluster._cluster_entry is entry
        assert cluster.app_instance is builder

    def test_cluster_missing_hierarchy_fields_files_under_empty_names(
        self, mock_config: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(ClusterData, "_gather_data", lambda self: None)
        builder = HTMLReportBuilder("T", {"cl-1": {"ip": "10.0.0.1"}}, mock_config)
        path = builder.divisions[""][""][""][""][""][""][""]
        assert list(path) == ["cl-1"]
        assert builder.button_ids == []

    def test_active_cluster_missing_hierarchy_fields_gets_empty_parts(
        self, mock_config: MagicMock
    ) -> None:
        cluster = _bare_cluster(mock_config, tags=["active"])
        assert cluster.ele_class == "---"

    def test_active_cluster_ele_class_uses_every_part(self, mock_config: MagicMock) -> None:
        cluster = _bare_cluster(
            mock_config, tags=["active"], div="D", bu="B", app="A", env="E/x&y", subapp="S"
        )
        assert cluster.ele_class == "D-B-A-Exy-S"

    def test_format_azure_info_without_azure_section(self, mock_config: MagicMock) -> None:
        mock_config.data = {}
        builder = HTMLReportBuilder("T", {}, mock_config)
        builder.format_azure_info({"location": "sub", "resource_group": "rg"})
        assert "Azure Subscription ID" in builder.doc.getvalue()


class TestClusterDataDefaults:
    def test_new_cluster_starts_empty(self, mock_config: MagicMock) -> None:
        cluster = _bare_cluster(mock_config, ip="10.0.0.1")
        assert cluster.cluster_info is None
        assert cluster.cluster_traits is None
        assert cluster.nodes == []
        assert cluster.svms == []
        assert cluster.cifs_services == []
        assert cluster.lif_home_node_by_uuid == {}
        assert cluster.management_ip == ""
        assert cluster.cloud_metadata == []
        assert cluster.cloud_metadata_by_node == {}
        assert cluster.cloud_provider == ""
        assert cluster.cloud_account_id == ""
        assert cluster.cloud_resource_group_name == ""
        assert cluster.cloud_region == ""
        assert cluster.cloud_resource_group_link == ""
        assert cluster.cloud_source_label == ""
        assert cluster.console_links is None
        assert cluster.ele_class == ""

    def test_build_cloud_info_asks_the_source_about_this_cluster(
        self, mock_config: MagicMock
    ) -> None:
        source: Any = _RecordingCloudSource()
        entry = MagicMock()
        cluster = _bare_cluster(mock_config, cloud_source=source, cluster_entry=entry)
        cluster.nodes = [OntapNodeResponse(name="n1"), OntapNodeResponse(name="n2")]
        cluster.cluster_traits = ClusterTraits(is_cloud=True)
        cluster._build_cloud_info()
        assert source.calls == [
            {"cluster_name": "cl-1", "is_cloud": True, "node_names": ["n1", "n2"], "entry": entry}
        ]


class _Result:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def first(self) -> Any:
        return self._items[0] if self._items else None

    def __iter__(self) -> Iterator[Any]:
        return iter(self._items)


class TestGatherData:
    def test_gather_data_stores_ip_and_home_nodes_of_every_usable_interface(
        self, mock_config: MagicMock
    ) -> None:
        def lif(uuid: str, home: str) -> OntapIpInterface:
            return OntapIpInterface(
                uuid=uuid,
                location=OntapIpInterfaceLocation(
                    home_node=OntapIpInterfaceLocationHomeNode(name=home)
                ),
            )

        interfaces = [lif("", "node-x"), lif("u1", "node-1"), lif("u2", ""), lif("u3", "node-3")]
        data_source = MagicMock()
        data_source.query.side_effect = lambda model, **_: _Result(
            interfaces if model is OntapIpInterface else []
        )
        with patch(f"{HTML_MODULE}.DataSource", return_value=data_source):
            builder = HTMLReportBuilder("T", {}, mock_config)
            cluster = ClusterData("cl-1", builder, ip="10.0.0.1")
        assert cluster.management_ip == "10.0.0.1"
        assert cluster.lif_home_node_by_uuid == {"u1": "node-1", "u3": "node-3"}

    def test_gather_data_without_ip_reports_and_stops(self, mock_config: MagicMock) -> None:
        with (
            patch(f"{HTML_MODULE}.print_error") as print_error,
            patch(f"{HTML_MODULE}.print_debug") as print_debug,
            patch(f"{HTML_MODULE}.DataSource") as data_source,
        ):
            builder = HTMLReportBuilder("T", {}, mock_config)
            cluster = ClusterData("cl-1", builder)
        print_debug.assert_called_once_with("Gathering data for cl-1")
        print_error.assert_called_once_with("No IP address for cluster cl-1")
        data_source.assert_not_called()
        assert cluster.management_ip == ""


class TestDebugMessages:
    """The debug log is output too: pin what an operator sees with ``--debug``."""

    def test_generate_html_logs_cluster_counts(
        self, mock_config: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def gather(cluster_self: Any) -> None:
            if cluster_self.name == "ha":
                cluster_self.nodes = [OntapNodeResponse(name="a"), OntapNodeResponse(name="b")]

        monkeypatch.setattr(ClusterData, "_gather_data", gather)
        clusters = {"ha": {"ip": "1"}, "sn1": {"ip": "2"}, "sn2": {"ip": "3"}}
        builder = HTMLReportBuilder("T", clusters, mock_config)
        with patch(f"{HTML_MODULE}.print_debug") as print_debug:
            builder.generate_html()
        assert [call.args[0] for call in print_debug.call_args_list][-3:] == [
            "Processed 3 clusters",
            "   Single Node : 2",
            "   HA          : 1",
        ]

    def test_non_cloud_cluster_logs_skipped_cloud_metadata(self, mock_config: MagicMock) -> None:
        cluster = _bare_cluster(mock_config, cluster_entry=MagicMock())
        with patch(f"{HTML_MODULE}.print_debug") as print_debug:
            cluster._build_cloud_info()
        print_debug.assert_called_once_with("Skipping cloud metadata for non-cloud cluster cl-1")

    def test_format_logs_the_cluster_name(self, mock_config: MagicMock) -> None:
        cluster = _bare_cluster(mock_config)
        with patch(f"{HTML_MODULE}.print_debug") as print_debug:
            cluster.format()
        print_debug.assert_called_once_with("Formatting cluster: cl-1")

    def test_vservers_info_logs_each_svm_in_name_order(self, mock_config: MagicMock) -> None:
        cluster = _bare_cluster(mock_config)
        cluster.svms = [OntapSvm(name="svm-b"), OntapSvm(name="svm-a")]
        with patch(f"{HTML_MODULE}.print_debug") as print_debug:
            cluster._format_netapp_vservers_info()
        assert [call.args[0] for call in print_debug.call_args_list] == [
            "  SVM: svm-a",
            "  SVM: svm-b",
        ]
