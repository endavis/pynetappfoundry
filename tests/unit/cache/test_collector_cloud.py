"""Characterization tests for the cloud phase of the collector (issue #899)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from pynetappfoundry.cache.collector import MetadataCollector
from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata


def _meta(provider: str, node: str) -> CloudMetadata:
    return CloudMetadata(
        node=node,
        instance_id="inst-1",
        account_id="acct",
        provider=provider,
        resource_group_name="rg",
        instance_link="old-link",
        vm_name="old-name",
    )


class TestUpdateAzureCloudLinks:
    def test_azure_items_get_new_link_and_vm_name(self) -> None:
        collector = MetadataCollector()
        [updated] = collector._update_azure_cloud_links(
            [_meta("Azure", "n1")], "mycluster", is_ha=False
        )
        assert updated.vm_name == "mycluster"
        assert updated.instance_link != "old-link"
        assert updated.node == "n1"
        assert updated.resource_group_name == "rg"

    def test_non_azure_items_unchanged(self) -> None:
        collector = MetadataCollector()
        original = _meta("AWS", "n1")
        [updated] = collector._update_azure_cloud_links([original], "mycluster", is_ha=True)
        assert updated is original
        assert updated.instance_link == "old-link"
        assert updated.vm_name == "old-name"


def _cvo_nodes(*names: str) -> list[Any]:
    from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse

    return [OntapNodeResponse(name=n, model_="CDvM200", serial_number="9092010001") for n in names]


def _collector_with_nodes(nodes: list[Any], *, cli: Any = None) -> MetadataCollector:
    collector = MetadataCollector(cli_client=cli, parallel=False)
    collector._results_cache["OntapNodeResponse"] = nodes
    return collector


class TestCloudCompleteness:
    """Cloud rows come from the CLI only; what that read is recorded (#1353)."""

    def test_on_prem_cluster_is_complete(self) -> None:
        from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse

        collector = _collector_with_nodes([OntapNodeResponse(name="n1", model_="FAS8300")])
        assert collector.collect_cloud_metadata() == []
        assert collector._statuses["cloud"].state == "complete"
        assert collector.unread_paths == []

    def test_cvo_without_cli_client_is_unread(self) -> None:
        collector = _collector_with_nodes(_cvo_nodes("n1"))
        assert collector.collect_cloud_metadata() == []
        assert collector._statuses["cloud"].state == "incomplete"
        assert collector._statuses["cloud"].problems[0].detail == "no CLI client"
        assert collector.unread_paths == ["cloud"]

    def test_cvo_cli_failure_is_unread_without_the_message(self) -> None:
        collector = _collector_with_nodes(_cvo_nodes("n1"), cli=MagicMock())
        with patch.object(
            collector,
            "_collect_cloud_metadata_via_cli",
            side_effect=ConnectionError("ssh to host.example.com refused"),
        ):
            assert collector.collect_cloud_metadata() == []
        assert collector.unread_paths == ["cloud"]
        assert "host.example.com" not in collector._statuses["cloud"].model_dump_json()

    def test_cvo_empty_cli_output_is_unread(self) -> None:
        collector = _collector_with_nodes(_cvo_nodes("n1"), cli=MagicMock())
        with patch.object(collector, "_collect_cloud_metadata_via_cli", return_value=[]):
            assert collector.collect_cloud_metadata() == []
        assert collector._statuses["cloud"].state == "incomplete"
        assert collector.unread_paths == ["cloud"]

    def test_cvo_node_missing_from_the_output_is_incomplete_but_read(self) -> None:
        collector = _collector_with_nodes(_cvo_nodes("n1", "n2"), cli=MagicMock())
        rows = [_meta("AWS", "n1")]
        with patch.object(collector, "_collect_cloud_metadata_via_cli", return_value=rows):
            assert collector.collect_cloud_metadata() == rows
        status = collector._statuses["cloud"]
        assert status.state == "incomplete"
        assert [p.parent for p in status.problems] == ["n2"]
        assert collector.unread_paths == []

    def test_every_cvo_node_present_is_complete(self) -> None:
        collector = _collector_with_nodes(_cvo_nodes("n1", "n2"), cli=MagicMock())
        rows = [_meta("AWS", "n1"), _meta("AWS", "n2")]
        with patch.object(collector, "_collect_cloud_metadata_via_cli", return_value=rows):
            collector.collect_cloud_metadata()
        assert collector._statuses["cloud"].state == "complete"
