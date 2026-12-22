"""Tests for the space-usage data layer (no workbook library involved)."""

from __future__ import annotations

from typing import Any, ClassVar
from unittest.mock import MagicMock

import pytest

from pynetappfoundry.core.cluster_platform import cluster_platform
from pynetappfoundry.models.ontap.cluster.nodes.model import (
    OntapNodeResponse,
    OntapNodeResponseHa,
)
from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume, OntapVolumeSpace
from pynetappfoundry.reports.space_usage_data import (
    gather_space_usage,
    new_divisions,
    totals_cluster_types,
    totals_providers,
)

_TIB = 1099511627776


def _make_volume(
    *, name: str = "vol1", size: int = _TIB, used: int = _TIB // 2, state: str = "online"
) -> OntapVolume:
    return OntapVolume(
        name=name, size=size, space=OntapVolumeSpace(used=used), state=state, type_="rw"
    )


def _make_node(
    *, name: str = "node1", ha_enabled: bool = False, model: str = "CDvM200"
) -> OntapNodeResponse:
    return OntapNodeResponse(name=name, model_=model, ha=OntapNodeResponseHa(enabled=ha_enabled))


def _details(**extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "c",
        "hostname": "c.example.com",
        "div": "D",
        "bu": "B",
        "app": "A",
        "env": "E",
        "subapp": "S",
        "cloud": "azure",
        "region": "eastus",
    }
    base.update(extra)
    return base


class _FakeQuerySets:
    """Queryset factory serving nodes and volumes per cluster in call order."""

    def __init__(self, per_cluster: list[Any]) -> None:
        self.per_cluster = per_cluster
        self.calls = 0

    def __call__(self, model: type, client: Any, config: Any = None) -> MagicMock:
        qs = MagicMock()
        if model is OntapNodeResponse:
            result = self.per_cluster[self.calls]
            self.calls += 1
            if isinstance(result, Exception):
                qs.all.side_effect = result
            else:
                qs.all.return_value = result[0]
        else:
            qs.filter.return_value.all.return_value = self.per_cluster[self.calls - 1][1]
        return qs


class TestClusterTypeFromNodes:
    """The cluster type comes from the node model or serial, not from a CVO assumption."""

    @pytest.mark.parametrize(
        ("nodes", "expected"),
        [
            ([_make_node()], "CVO"),
            ([_make_node(ha_enabled=True), _make_node(name="n2", ha_enabled=True)], "CVO HA"),
            ([_make_node(model="FAS8200")], "On-prem"),
            (
                [
                    _make_node(model="AFF-A400", ha_enabled=True),
                    _make_node(name="n2", model="AFF-A400", ha_enabled=True),
                ],
                "On-prem HA",
            ),
            ([_make_node(model="")], "On-prem"),
        ],
    )
    def test_cluster_type(self, nodes: list[Any], expected: str) -> None:
        assert cluster_platform(nodes).cluster_type == expected


class TestNewDivisions:
    def test_shape(self) -> None:
        tree = new_divisions({"c": _details()})
        leaf = tree["D"]["B"]["A"]["E"]["S"]["azure"]["eastus"]
        assert set(leaf) == {"CVO HA", "CVO", "On-prem HA", "On-prem"}
        assert leaf["CVO"] == {"RW": False, "DP": False}

    def test_missing_keys_nest_under_empty_strings(self) -> None:
        tree = new_divisions({"c": {}})
        assert "CVO" in tree[""][""][""][""][""][""][""]

    def test_shared_location_shares_a_leaf(self) -> None:
        tree = new_divisions({"a": _details(), "b": _details()})
        assert list(tree) == ["D"]


class TestGatherSpaceUsage:
    def test_rows_marks_and_callbacks(self) -> None:
        clusters = {"c1": _details()}
        seen: list[str] = []
        divisions = new_divisions(clusters)
        data = gather_space_usage(
            MagicMock(),
            clusters,
            divisions=divisions,
            client_factory=MagicMock(),
            queryset_factory=_FakeQuerySets(
                [([_make_node()], [_make_volume(), _make_volume(name="off", state="offline")])]
            ),
            on_cluster=seen.append,
        )
        assert seen == ["c1"]
        assert data.failed == {}
        assert data.divisions is divisions
        assert len(data.volume_rows) == 2
        row = data.volume_rows[0]
        assert row[2] == "c1"
        assert row[8] == "CVO"
        assert row[9] == "RW"
        assert row[13:] == [1.0, 0.5, 50.0]
        assert data.volume_rows[1][14] is None
        assert data.volume_rows[1][15] is None
        assert divisions["D"]["B"]["A"]["E"]["S"]["azure"]["eastus"]["CVO"]["RW"] is True

    def test_failing_cluster_leaves_no_rows_and_is_recorded(self) -> None:
        clusters = {"bad": _details(), "good": _details(region="west")}
        errors: list[tuple[str, str]] = []
        data = gather_space_usage(
            MagicMock(),
            clusters,
            divisions=new_divisions(clusters),
            client_factory=MagicMock(),
            queryset_factory=_FakeQuerySets(
                [RuntimeError("boom"), ([_make_node()], [_make_volume()])]
            ),
            on_error=lambda name, exc: errors.append((name, str(exc))),
        )
        assert data.failed == {"bad": "boom"}
        assert errors == [("bad", "boom")]
        assert [r[2] for r in data.volume_rows] == ["good"]
        assert data.divisions["D"]["B"]["A"]["E"]["S"]["azure"]["eastus"]["CVO"]["RW"] is False

    def test_failure_without_callback_still_recorded(self) -> None:
        clusters = {"bad": _details()}
        data = gather_space_usage(
            MagicMock(),
            clusters,
            divisions=new_divisions(clusters),
            client_factory=MagicMock(),
            queryset_factory=_FakeQuerySets([RuntimeError("boom")]),
        )
        assert data.failed == {"bad": "boom"}
        assert data.volume_rows == []


class TestTotals:
    _rows: ClassVar[list[list[Any]]] = [
        ["", "", "c1", "", "", "", "azure", "", "CVO"],
        ["", "", "c2", "", "", "", "", "", "On-prem HA"],
        ["", "", "c3", "", "", "", "GCP", "", "CVO"],
    ]

    def test_providers_put_azure_and_aws_first(self) -> None:
        assert totals_providers(self._rows) == ["azure", "aws", "", "gcp"]

    def test_cloud_providers_always_list_cvo_types(self) -> None:
        assert totals_cluster_types(self._rows, "azure") == ["CVO", "CVO HA"]

    def test_found_types_only_for_other_providers(self) -> None:
        assert totals_cluster_types(self._rows, "") == ["On-prem HA"]

    def test_unknown_provider_falls_back(self) -> None:
        assert totals_cluster_types([], "gcp") == ["CVO", "CVO HA"]
