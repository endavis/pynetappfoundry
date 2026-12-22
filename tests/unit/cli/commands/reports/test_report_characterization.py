"""End-to-end characterization of the three report commands (#945).

Each test runs a report command through ``CliRunner`` with the data layer faked and compares what
the command writes against a checked-in snapshot under ``golden/``: a JSON dump of the workbook
for ``space-usage`` and ``inventory``, the page for ``html``. They pin the current output so a
refactor of how the reports gather their data shows any change in what a user gets.

Regenerate with ``UPDATE_GOLDEN=1 uv run pytest
tests/unit/cli/commands/reports/test_report_characterization.py`` and review the diff like code.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import openpyxl
from click.testing import CliRunner
from yattag import indent

from pynetappfoundry.cache.occm_cloud_metadata import ConsoleWorkingEnvironmentLinks
from pynetappfoundry.cli.commands.reports.html import html
from pynetappfoundry.cli.commands.reports.inventory import inventory
from pynetappfoundry.cli.commands.reports.space_usage import space_usage
from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
from pynetappfoundry.models.ontap.cluster.licensing.licenses.model import (
    OntapLicensePackageResponse,
    OntapLicensePackageResponseLicense,
)
from pynetappfoundry.models.ontap.cluster.model import OntapCluster, OntapClusterVersion
from pynetappfoundry.models.ontap.cluster.nodes.model import (
    OntapNodeResponse,
    OntapNodeResponseHa,
    OntapNodeResponseManagementInterface,
    OntapNodeResponseManagementInterfaceIp,
)
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume, OntapVolumeSpace
from pynetappfoundry.reports.cloud_source import CloudDetails
from tests.unit.cli.commands.reports.conftest import assert_matches_golden

_REPORTS = "pynetappfoundry.cli.commands.reports"
_TIB = 1099511627776


class _Entry(dict[str, Any]):
    """A cluster config entry, with the ``ontap`` attribute a real ``ClusterEntry`` has."""

    ontap = None


def _config(tmp_path: Path, clusters: dict[str, Any]) -> MagicMock:
    """A config whose settings fall back to their defaults, writing under *tmp_path*."""
    config = MagicMock()
    config.get_clusters.return_value = clusters
    config.output_dir = tmp_path
    config.count.return_value = 0
    config.find_closest.return_value = None
    config.get_setting.side_effect = lambda *keys, default=None: default
    return config


def _node(
    name: str,
    *,
    model: str = "CDvM200",
    ip: str = "",
    serial: str = "",
    ha: bool = False,
) -> OntapNodeResponse:
    return OntapNodeResponse(
        name=name,
        model_=model,
        serial_number=serial,
        ha=OntapNodeResponseHa(enabled=ha),
        management_interface=OntapNodeResponseManagementInterface(
            ip=OntapNodeResponseManagementInterfaceIp(address=ip)
        ),
    )


def _dump_sheet(ws: Any) -> dict[str, Any]:
    """Every non-empty cell, the tables, column widths and the sheet-level settings."""
    cells: dict[str, Any] = {}
    formats: dict[str, str] = {}
    links: dict[str, str] = {}
    for row in ws.iter_rows():
        for cell in row:
            if cell.value is None:
                continue
            cells[cell.coordinate] = cell.value
            if cell.number_format != "General":
                formats[cell.coordinate] = cell.number_format
            if cell.hyperlink is not None:
                links[cell.coordinate] = cell.hyperlink.target
    return {
        "cells": cells,
        "number_formats": formats,
        "hyperlinks": links,
        "tables": {t.name: t.ref for t in sorted(ws.tables.values(), key=lambda t: t.name)},
        "column_widths": {key: dim.width for key, dim in sorted(ws.column_dimensions.items())},
        "freeze_panes": ws.freeze_panes,
        "auto_filter": ws.auto_filter.ref,
        "dimensions": ws.dimensions,
    }


def _dump_workbook(path: Path) -> str:
    """A deterministic JSON dump of every sheet of the workbook at *path*."""
    workbook = openpyxl.load_workbook(path)
    dump = {ws.title: _dump_sheet(ws) for ws in workbook.worksheets}
    return json.dumps(dump, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


# ----------------------------------------------------------------- space-usage


def _volume(
    name: str, *, size: int = _TIB, used: int = _TIB // 2, state: str = "online", type_: str = "rw"
) -> OntapVolume:
    return OntapVolume(
        name=name, size=size, space=OntapVolumeSpace(used=used), state=state, type_=type_
    )


def _space_clusters() -> dict[str, dict[str, Any]]:
    def entry(name: str, ip: str, **extra: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "name": name,
            "ip": ip,
            "div": "IT",
            "bu": "Platform",
            "app": "Storage",
            "env": "Prod",
            "subapp": "",
            "cloud": "Azure",
            "region": "eastus",
            "tags": [],
        }
        base.update(extra)
        return base

    return {
        "az-ha": entry("az-ha", "10.0.0.1", tags=["prod", "azure"]),
        "aw-sn": entry(
            "aw-sn",
            "10.0.0.2",
            div="Ops",
            bu="Infra",
            app="Backup",
            env="Dev",
            subapp="sub",
            cloud="AWS",
            region="us-east-1",
        ),
        "op-ha": entry(
            "op-ha",
            "10.0.0.3",
            div="Ops",
            bu="Infra",
            app="Files",
            env="Prod",
            cloud="",
            region="DC-EAST",
            tags=["fas"],
        ),
        "gcp-sn": entry(
            "gcp-sn",
            "10.0.0.4",
            div="Research",
            bu="Data",
            app="ML",
            env="Prod",
            cloud="GCP",
            region="us-central1",
        ),
        "wild": entry(
            "wild",
            "10.0.0.5",
            div="Research",
            bu="Data",
            app="App*1?",
            env="Prod",
            cloud="GCP",
            region="us-central1",
        ),
    }


def _space_data() -> list[tuple[list[Any], list[Any]]]:
    """(nodes, volumes) per cluster, in the order the clusters are read."""
    return [
        (
            [_node("az1", ha=True), _node("az2", ha=True)],
            [
                _volume("az_rw_long_name", size=2 * _TIB, used=_TIB),
                _volume("az_dp", type_="dp"),
            ],
        ),
        ([_node("aw1")], [_volume("aw_rw", size=4 * _TIB, used=_TIB // 4)]),
        (
            [
                _node("op1", model="AFF-A400", ha=True),
                _node("op2", model="AFF-A400", ha=True),
            ],
            [_volume("op_rw", size=10 * _TIB, used=3 * _TIB), _volume("op_dp", type_="dp")],
        ),
        ([_node("gc1")], [_volume("gc_on"), _volume("gc_off", state="offline", used=999999)]),
        ([_node("wd1")], [_volume("wild_rw")]),
    ]


def _queryset_effect(per_cluster: list[tuple[list[Any], list[Any]]]) -> Any:
    calls: list[Any] = []
    for nodes, volumes in per_cluster:
        calls.extend([nodes, volumes])
    iterator: Iterator[Any] = iter(calls)

    def side_effect(*args: Any, **kwargs: Any) -> MagicMock:
        data = next(iterator)
        qs = MagicMock()
        qs.all.return_value = data
        qs.filter.return_value.all.return_value = data
        return qs

    return side_effect


def test_space_usage_workbook(tmp_path: Path) -> None:
    config = _config(tmp_path, _space_clusters())
    with (
        patch("pynetappfoundry.cli.decorators.Config", return_value=config),
        patch(f"{_REPORTS}.space_usage.ONTAPAPIClient"),
        patch(f"{_REPORTS}.space_usage.QuerySet", side_effect=_queryset_effect(_space_data())),
    ):
        result = CliRunner().invoke(space_usage, ["--all"], obj={})
    assert result.exit_code == 0, result.output
    (path,) = tmp_path.glob("space_usage_*.xlsx")
    assert_matches_golden("space_usage_workbook", _dump_workbook(path), suffix=".json")


# ------------------------------------------------------------------- data fakes


class _Result(list[Any]):
    """The part of a ``DataSource`` query result the reports use: iteration and ``first``."""

    problems: list[Any] = []  # noqa: RUF012  # read-only, always empty

    def first(self) -> Any:
        return self[0] if self else None


class _FakeDataSource:
    """Serves canned model rows per cluster: ``{cluster: {model class: [rows]}}``."""

    def __init__(self, data: dict[str, dict[type, list[Any]]]) -> None:
        self._data = data

    def __call__(self, config: Any) -> _FakeDataSource:
        return self

    def query(self, model: type, *, cluster: str, source: str = "auto") -> _Result:
        return _Result(self._data.get(cluster, {}).get(model, []))

    def problems_for(self, cluster: str) -> list[Any]:
        return []


class _FakeCloudSource:
    """Stands in for ``ReportCloudSource``: canned details per cluster name."""

    def __init__(self, details: dict[str, CloudDetails]) -> None:
        self._details = details

    def details(
        self, cluster_name: str, *, is_cloud: bool, node_names: list[str], entry: Any
    ) -> CloudDetails:
        return self._details.get(cluster_name, CloudDetails("none", [], None))


def _cloud_class(source: _FakeCloudSource) -> MagicMock:
    """A ``ReportCloudSource`` replacement whose ``from_config`` context yields *source*."""
    cls = MagicMock()
    cls.from_config.return_value.__enter__.return_value = source
    return cls


def _links(wid: str) -> ConsoleWorkingEnvironmentLinks:
    base = "https://console.example.test/working-environments"
    return ConsoleWorkingEnvironmentLinks(
        public_id=wid,
        agent_id="agent-1",
        agent_name="agent",
        scopes=(None,),
        working_environment=f"{base}/{wid}",
        volumes=f"{base}/{wid}/volumes",
        aggregates=f"{base}/{wid}/aggregates",
        system_manager=f"https://sm.example.test/{wid}",
    )


def _azure_meta(node: str, num: int) -> CloudMetadata:
    return CloudMetadata(
        node=node,
        provider="Azure",
        account_id="sub-0001",
        region="eastus",
        resource_group_name="rg-prod",
        resource_group_link="https://portal.example.test/rg-prod",
        instance_type="Standard_E8s_v3",
        instance_id=f"vm-{num}",
        vm_name=f"az-ha-vm{num}",
        instance_link=f"https://portal.example.test/vm{num}",
    )


def _aws_meta(node: str) -> CloudMetadata:
    return CloudMetadata(
        node=node,
        provider="AWS",
        account_id="123456789012",
        region="us-east-1",
        instance_type="m5.xlarge",
        instance_id="i-0abc",
        vm_name="i-0abc",
        availability_zone="us-east-1a",
        instance_link="https://aws.example.test/i-0abc",
    )


# -------------------------------------------------------------------- inventory


def _inventory_data() -> tuple[dict[str, Any], dict[str, dict[type, list[Any]]], dict[str, Any]]:
    clusters: dict[str, Any] = {
        "az-ha": _Entry(
            ip="10.1.0.1",
            div="IT",
            bu="Platform",
            app="Storage",
            env="Prod",
            contacts="a@x.test",
            cloud="azure",
            azure={"location": "sub-name", "resource_group": "rg-prod"},
        ),
        "onprem": _Entry(
            ip="10.1.0.2", div="Ops", bu="Infra", app="Files", env="Prod", contacts="b@x.test"
        ),
        "select": _Entry(ip="10.1.0.3", div="Ops", bu="Infra", app="Lab", env="Dev"),
        "bare": _Entry(),
        "three": _Entry(ip="10.1.0.5", div="Ops", bu="Infra", app="Big", env="Prod"),
    }
    expiry = OntapLicensePackageResponse(
        name="base",
        licenses=[OntapLicensePackageResponseLicense(expiry_time="2031-05-01T00:00:00Z")],
    )
    data: dict[str, dict[type, list[Any]]] = {
        "az-ha": {
            OntapCluster: [
                OntapCluster(
                    name="az-ha",
                    uuid="11111111-1111-4111-8111-111111111111",
                    version=OntapClusterVersion(full="NetApp Release 9.16.1P3: Mon Jan 01 2026"),
                )
            ],
            ClusterTraits: [ClusterTraits(is_cloud=True, is_ha=True)],
            OntapNodeResponse: [
                _node("az-ha-01", ip="10.1.0.11", serial="S1", ha=True),
                _node("az-ha-02", ip="10.1.0.12", serial="S2", ha=True),
            ],
            OntapLicensePackageResponse: [expiry],
        },
        "onprem": {
            OntapCluster: [
                OntapCluster(
                    name="onprem",
                    uuid="22222222-2222-4222-8222-222222222222",
                    version=OntapClusterVersion(full="NetApp Release 9.14.1"),
                )
            ],
            ClusterTraits: [ClusterTraits(is_ha=True)],
            OntapNodeResponse: [
                _node("op-01", model="AFF-A400", ip="10.1.0.21", serial="P1"),
                _node("op-02", model="AFF-A400", ip="10.1.0.22", serial="P2"),
            ],
        },
        "select": {
            OntapCluster: [
                OntapCluster(name="select", uuid="33333333-3333-4333-8333-333333333333")
            ],
            ClusterTraits: [ClusterTraits()],
            OntapNodeResponse: [_node("sel-01", model="ONTAP Select Standard", ip="10.1.0.31")],
        },
        "bare": {},
        "three": {
            OntapCluster: [
                OntapCluster(
                    name="three",
                    uuid="44444444-4444-4444-8444-444444444444",
                    version=OntapClusterVersion(full="NetApp Release 9.15.1"),
                )
            ],
            ClusterTraits: [ClusterTraits(is_ha=True)],
            OntapNodeResponse: [
                _node("t-01", model="FAS8300", ip="10.1.0.51", serial="T1"),
                _node("t-02", model="FAS8300", ip="10.1.0.52", serial="T2"),
                _node("t-03", model="FAS8300", ip="10.1.0.53", serial="T3"),
            ],
        },
    }
    cloud = {
        "az-ha": CloudDetails(
            "occm",
            [_azure_meta("az-ha-01", 1), _azure_meta("az-ha-02", 2)],
            _links("we-az"),
        ),
    }
    return clusters, data, cloud


def test_inventory_workbook(tmp_path: Path) -> None:
    clusters, data, cloud = _inventory_data()
    config = _config(tmp_path, clusters)

    def find_closest(kind: str, terms: dict[str, str]) -> dict[str, Any] | None:
        if terms.get("div") != "IT":
            return None
        if kind == "connectors":
            return {"ip": "10.9.0.1", "agent_id": "agent-1", "azure": {"vmname": "conn-vm"}}
        return {"ip": "10.9.0.2"}

    config.find_closest.side_effect = find_closest
    with (
        patch("pynetappfoundry.cli.decorators.Config", return_value=config),
        patch(f"{_REPORTS}.inventory.DataSource", new=_FakeDataSource(data)),
        patch(f"{_REPORTS}.inventory.ReportCloudSource", _cloud_class(_FakeCloudSource(cloud))),
    ):
        result = CliRunner().invoke(inventory, ["--all"], obj={})
    assert result.exit_code == 0, result.output
    (path,) = tmp_path.glob("inventory_*.xlsx")
    assert_matches_golden("inventory_workbook", _dump_workbook(path), suffix=".json")


# ------------------------------------------------------------------------- html


def test_html_command_report(tmp_path: Path) -> None:
    clusters: dict[str, Any] = {
        "az-ha": _Entry(
            ip="10.2.0.1",
            div="IT",
            bu="Platform",
            app="Storage",
            env="Prod",
            subapp="",
            cloud="azure",
            region="eastus",
            tags=["active"],
        ),
        "aws-sn": _Entry(
            ip="10.2.0.2",
            div="IT",
            bu="Platform",
            app="Storage",
            env="Dev",
            subapp="",
            cloud="aws",
            region="us-east-1",
            tags=[],
        ),
        "onprem": _Entry(
            ip="10.2.0.3",
            div="Ops",
            bu="Infra",
            app="Files",
            env="Prod",
            subapp="",
            cloud="onprem",
            region="DC-EAST",
            tags=["active"],
        ),
        "no-ip": _Entry(div="Ops", bu="Infra", app="Files", env="Prod", cloud="onprem"),
    }
    data: dict[str, dict[type, list[Any]]] = {
        "az-ha": {
            OntapCluster: [
                OntapCluster(
                    name="az-ha", version=OntapClusterVersion(full="NetApp Release 9.16.1")
                )
            ],
            ClusterTraits: [ClusterTraits(is_cloud=True, is_ha=True)],
            OntapNodeResponse: [
                _node("az-ha-01", ip="10.2.0.11", serial="S1", ha=True),
                _node("az-ha-02", ip="10.2.0.12", serial="S2", ha=True),
            ],
        },
        "aws-sn": {
            OntapCluster: [
                OntapCluster(
                    name="aws-sn", version=OntapClusterVersion(full="NetApp Release 9.15.1")
                )
            ],
            ClusterTraits: [ClusterTraits(is_cloud=True)],
            OntapNodeResponse: [_node("aws-sn-01", ip="10.2.0.21", serial="A1")],
        },
        "onprem": {
            OntapCluster: [
                OntapCluster(
                    name="onprem", version=OntapClusterVersion(full="NetApp Release 9.14.1")
                )
            ],
            ClusterTraits: [ClusterTraits(is_ha=True)],
            OntapNodeResponse: [
                _node("op-01", model="AFF-A400", ip="10.2.0.31", serial="P1"),
                _node("op-02", model="AFF-A400", ip="10.2.0.32", serial="P2"),
            ],
        },
    }
    cloud = {
        "az-ha": CloudDetails(
            "cli", [_azure_meta("az-ha-01", 1), _azure_meta("az-ha-02", 2)], None
        ),
        "aws-sn": CloudDetails("occm", [_aws_meta("aws-sn-01")], _links("we-aws")),
    }
    config = _config(tmp_path, clusters)
    with (
        patch("pynetappfoundry.cli.decorators.Config", return_value=config),
        patch(f"{_REPORTS}.html.DataSource", new=_FakeDataSource(data)),
        patch(f"{_REPORTS}.html.ReportCloudSource", _cloud_class(_FakeCloudSource(cloud))),
    ):
        result = CliRunner().invoke(html, ["--all"], obj={})
    # The cluster without an ip cannot be read: the report is written, the command exits 1.
    assert result.exit_code == 1, result.output
    assert "HA Clusters    : 2" in result.output
    assert "Single-Node    : 1" in result.output
    (path,) = tmp_path.glob("report_*.html")
    page = path.read_text(encoding="utf-8")
    assert "Missing clusters" in page
    assert_matches_golden("command_report", indent(page))
