"""Tests for the inventory data layer (no workbook library involved)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from pynetappfoundry.models.ontap.cluster.model import OntapCluster
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.reports.cloud_source import CloudDetails
from pynetappfoundry.reports.inventory_data import (
    HEADERS,
    build_inventory_rows,
    collect_cloud,
    extra_node_headers,
)


def _config() -> MagicMock:
    config = MagicMock()
    config.get_setting.return_value = "https://ui.example.test/"
    config.find_closest.return_value = None
    return config


def _fake_source(
    cluster: OntapCluster | None, nodes: list[OntapNodeResponse], traits: ClusterTraits | None
) -> Any:
    """Return a data-source factory answering each model query with fixed data."""

    def query(model: type, **_kwargs: Any) -> MagicMock:
        result = MagicMock()
        data: dict[type, Any] = {
            OntapCluster: [cluster] if cluster else [],
            ClusterTraits: [traits] if traits else [],
        }
        items = data.get(model, nodes if model is OntapNodeResponse else [])
        result.first.return_value = items[0] if items else None
        result.__iter__.side_effect = lambda: iter(items)
        return result

    ds = MagicMock()
    ds.query.side_effect = query
    return lambda _config: ds


class TestBuildInventoryRows:
    def test_one_row_per_cluster_matching_headers(self) -> None:
        nodes = [OntapNodeResponse(name="n1", serial_number="S1")]
        factory = _fake_source(None, nodes, ClusterTraits(is_cloud=False))
        rows = build_inventory_rows(
            _config(), {"cl1": {"div": "D"}, "cl2": {}}, data_source_factory=factory
        )
        assert len(rows) == 2
        assert all(len(row) == len(HEADERS) for row in rows)
        assert rows[0][0] == "cl1"
        assert rows[0][HEADERS.index("Division")] == "D"
        assert rows[0][HEADERS.index("Node-1 Name")] == "n1"

    def test_extra_nodes_extend_the_row(self) -> None:
        nodes = [OntapNodeResponse(name=f"n{i}") for i in range(1, 4)]
        factory = _fake_source(None, nodes, None)
        (row,) = build_inventory_rows(_config(), {"cl1": {}}, data_source_factory=factory)
        assert len(row) == len(HEADERS) + 3
        assert len(extra_node_headers(1)) == 3

    def test_no_clusters_no_rows(self) -> None:
        assert (
            build_inventory_rows(_config(), {}, data_source_factory=_fake_source(None, [], None))
            == []
        )


class TestCollectCloud:
    def test_cloud_source_answers_when_given(self) -> None:
        source = MagicMock()
        source.details.return_value = CloudDetails("occm", [], None)
        result = collect_cloud("cl1", MagicMock(), ClusterTraits(is_cloud=True), [], source)
        assert result.source == "occm"

    def test_non_cloud_without_source(self) -> None:
        result = collect_cloud("cl1", MagicMock(), ClusterTraits(is_cloud=False), [], None)
        assert result == CloudDetails("none", [], None)


class TestBuildInventoryRowsCompleteness:
    """One unreadable cluster no longer stops the report (#1353)."""

    def test_failed_cluster_is_listed_and_the_rest_kept(self) -> None:
        good = _fake_source(None, [OntapNodeResponse(name="n1")], None)(None)
        real_query = good.query.side_effect

        def query(model: type, *, cluster: str, **kwargs: Any) -> Any:
            if cluster == "bad":
                raise RuntimeError("secret detail")
            return real_query(model, **kwargs)

        good.query.side_effect = query
        good.problems_for.side_effect = lambda c: (
            [MagicMock(describe=lambda: "svms: skipped_parent")] if c == "good" else []
        )
        problems: dict[str, list[str]] = {}
        failed: list[str] = []
        rows = build_inventory_rows(
            _config(),
            {"good": {}, "bad": {}},
            data_source_factory=lambda _c: good,
            problems=problems,
            failed=failed,
        )
        assert [r[0] for r in rows] == ["good"]
        assert failed == ["bad"]
        assert problems == {"bad": ["RuntimeError"], "good": ["svms: skipped_parent"]}

    def test_without_failed_the_error_propagates(self) -> None:
        ds = MagicMock()
        ds.query.side_effect = RuntimeError("down")
        with pytest.raises(RuntimeError):
            build_inventory_rows(_config(), {"bad": {}}, data_source_factory=lambda _c: ds)
