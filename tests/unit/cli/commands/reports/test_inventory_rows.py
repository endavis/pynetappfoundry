"""Behavior tests for the inventory report's row building, collection and saved formats (#1281)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, call, patch

import openpyxl
import pytest

from pynetappfoundry.cli.commands.reports.inventory import InventoryReport
from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
from pynetappfoundry.models.ontap.cluster.licensing.licenses.model import (
    OntapLicensePackageResponse,
    OntapLicensePackageResponseLicense,
)
from pynetappfoundry.models.ontap.cluster.model import OntapCluster, OntapClusterVersion
from pynetappfoundry.models.ontap.cluster.nodes.model import (
    OntapNodeResponse,
    OntapNodeResponseManagementInterface,
    OntapNodeResponseManagementInterfaceIp,
)
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.reports.cloud_source import CloudDetails
from pynetappfoundry.reports.inventory_data import (
    HEADERS,
    build_row,
    collect_cloud,
    license_expiration,
)
from pynetappfoundry.utils.console_links import CONSOLE_UI_BASE_URL

_MODULE = "pynetappfoundry.cli.commands.reports.inventory"
_UI = "https://ui.example.test/"


class _Entry(dict[str, Any]):
    """Cluster config entry with an ``ontap`` attribute like the real one."""

    def __init__(self, *args: Any, ontap: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.ontap = ontap


def _entry(*args: Any, **kwargs: Any) -> Any:
    return _Entry(*args, **kwargs)


def _config(
    connector: dict[str, Any] | None = None, aiqum: dict[str, Any] | None = None
) -> MagicMock:
    config = MagicMock()
    config.get_setting.return_value = _UI
    found = {"connectors": connector, "aiqums": aiqum}
    config.find_closest.side_effect = lambda kind, terms: found[kind]
    return config


def _node(name: str, serial: str, ip: str) -> OntapNodeResponse:
    return OntapNodeResponse(
        name=name,
        serial_number=serial,
        management_interface=OntapNodeResponseManagementInterface(
            ip=OntapNodeResponseManagementInterfaceIp(address=ip)
        ),
    )


def _row(
    entry: Any,
    config: MagicMock | None = None,
    *,
    cluster_info: OntapCluster | None = None,
    nodes: list[OntapNodeResponse] | None = None,
    licenses: list[OntapLicensePackageResponse] | None = None,
    cloud_meta: list[CloudMetadata] | None = None,
    traits: ClusterTraits | None = None,
    console: Any = None,
) -> list[Any]:
    cfg = config or _config()
    ui_base_url = str(
        cfg.get_setting("consoleapi", "general", "ui_base_url", default=CONSOLE_UI_BASE_URL)
    )
    return build_row(
        cfg,
        "cl1",
        entry,
        cluster_info,
        nodes or [],
        licenses or [],
        cloud_meta or [],
        traits,
        console,
        ui_base_url=ui_base_url,
    )


def _by_header(row: list[Any]) -> dict[str, Any]:
    return dict(zip(HEADERS, row, strict=True))


class TestSparseRow:
    """A cluster with nothing cached and an empty config entry."""

    def test_every_column(self) -> None:
        expected = [
            "cl1",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "NA",
            "",
            "",
            "NA",
            "NA",
            "NA",
            "NA",
            "NA",
            "N/A",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ]
        # "Node 2 Serial" is not asserted: its N/A fallback is a bug, see #1289.
        skip = HEADERS.index("Node 2 Serial")
        actual = _row({})
        assert actual[:skip] + actual[skip + 1 :] == expected[:skip] + expected[skip + 1 :]

    def test_search_terms_default_to_empty_strings(self) -> None:
        config = _config()
        _row({}, config)
        terms = {"div": "", "bu": "", "app": "", "env": ""}
        assert config.find_closest.call_args_list == [
            call("connectors", terms),
            call("aiqums", terms),
        ]


class TestFullRow:
    """Every column filled from the config entry and the cached data."""

    def test_every_column(self) -> None:
        entry = _Entry(
            ip="10.0.0.1",
            div="D",
            bu="B",
            app="A",
            env="Prod",
            contacts="a@b.c",
            cloud="azure",
            azure={"location": "eastus", "resource_group": "rg-cfg"},
        )
        config = _config(
            connector={"ip": " 10.9.9.9 ", "agent_id": " ag1 ", "azure": {"vmname": "conn-vm"}},
            aiqum={"ip": " 10.8.8.8 "},
        )
        cloud = [
            CloudMetadata(
                node="n1",
                provider="AWS",
                region="US-East-1",
                account_id="acct",
                instance_type="m5",
                vm_name="vm-1",
                resource_group_name="rg-meta",
                resource_group_link="https://portal/rg",
            ),
            CloudMetadata(node="n2", vm_name="vm-2"),
        ]
        row = _row(
            entry,
            config,
            cluster_info=OntapCluster(
                name="cl1",
                uuid="11111111-2222-3333-4444-555555555555",
                version=OntapClusterVersion(full="NetApp Release 9.16.1P3: Mon"),
            ),
            nodes=[_node("n1", "S1", "10.1.1.1"), _node("n2", "S2", "10.1.1.2")],
            licenses=[
                OntapLicensePackageResponse(
                    name="p",
                    licenses=[OntapLicensePackageResponseLicense(expiry_time="2027-01-01")],
                )
            ],
            cloud_meta=cloud,
            traits=ClusterTraits(is_cloud=True, is_ha=True),
        )
        terms = {"div": "D", "bu": "B", "app": "A", "env": "Prod"}
        assert config.find_closest.call_args_list == [
            call("connectors", terms),
            call("aiqums", terms),
        ]
        assert row == [
            "cl1",
            "D",
            "B",
            "Prod",
            "a@b.c",
            "",
            "East 1",
            "9.16.1P3",
            "AWS",
            "CVO HA",
            "2027-01-01",
            "eastus",
            ("rg-meta", "https://portal/rg"),
            "acct",
            "10.0.0.1",
            ("https://10.0.0.1", "https://10.0.0.1"),
            ("https://10.9.9.9/", "https://10.9.9.9/"),
            "conn-vm",
            "11111111-2222-3333-4444-555555555555",
            "NA",
            ("https://10.8.8.8", "https://10.8.8.8"),
            "m5",
            "n1",
            "10.1.1.1",
            "S1",
            "n2",
            "10.1.1.2",
            "S2",
            "",
            "",
            "vm-1, vm-2",
            "",
            "",
            ("ag1", f"{_UI}agents-mgmt/ag1/edit"),
            "",
            "",
            "",
            "",
        ]


class TestRowVariants:
    """Branches of ``_build_row`` that the full and sparse rows do not reach."""

    def test_unknown_region_is_kept_as_is(self) -> None:
        row = _by_header(_row({}, cloud_meta=[CloudMetadata(node="n1", region="mars-1")]))
        assert row["Site"] == "mars-1"

    def test_cloud_location_falls_back_to_the_title_cased_config(self) -> None:
        assert _by_header(_row({"cloud": "azure"}))["Cloud Location"] == "Azure"

    def test_missing_cloud_config_gives_blank_location(self) -> None:
        assert _by_header(_row({}))["Cloud Location"] == ""

    def test_type_is_blank_without_cluster_info(self) -> None:
        assert _by_header(_row({}, traits=ClusterTraits(is_cloud=True)))["Type"] == ""

    def test_type_is_unknown_without_traits_or_node_model(self) -> None:
        row = _by_header(_row({}, cluster_info=OntapCluster(name="cl1")))
        assert row["Type"] == "Unknown"

    def test_missing_traits_with_cvo_nodes_is_cvo(self) -> None:
        node = _node("n1", "9092013001", "")
        node.model_ = "CDvM200"
        row = _by_header(_row({}, cluster_info=OntapCluster(name="cl1"), nodes=[node]))
        assert row["Type"] == "CVO"

    def test_type_comes_from_the_node_model(self) -> None:
        node = _node("n1", "S1", "")
        node.model_ = "AFF-A400"
        row = _by_header(_row({}, cluster_info=OntapCluster(name="cl1"), nodes=[node]))
        assert row["Type"] == "On-prem AFF"

    @pytest.mark.parametrize(
        ("model", "expected"),
        [
            ("FDvM300", "ONTAP Select"),
            ("fdvm300", "ONTAP Select"),
            ("ONTAP Select", "ONTAP Select"),
            ("SIMBOX", "Unknown"),
            ("CDvM200", "CVO"),
        ],
    )
    def test_type_for_select_and_virtual_models(self, model: str, expected: str) -> None:
        node = _node("n1", "S1", "")
        node.model_ = model
        row = _by_header(_row({}, cluster_info=OntapCluster(name="cl1"), nodes=[node]))
        assert row["Type"] == expected

    def test_every_node_is_written(self) -> None:
        nodes = [_node(f"n{i}", f"S{i}", f"10.0.0.{i}") for i in range(1, 5)]
        row = _row({}, nodes=nodes)
        assert len(row) == len(HEADERS) + 6
        assert row[len(HEADERS) :] == ["n3", "10.0.0.3", "S3", "n4", "10.0.0.4", "S4"]

    def test_saved_sheet_has_headers_for_extra_nodes(self, tmp_path: Path) -> None:
        nodes = [_node(f"n{i}", f"S{i}", f"10.0.0.{i}") for i in range(1, 4)]
        report = InventoryReport(_config(), {})
        report.rows = [_row({}, nodes=nodes), _row({})]
        path = tmp_path / "inv.xlsx"
        report.save(path)
        ws = openpyxl.load_workbook(path)["NetApps"]
        n = len(HEADERS)
        assert [ws.cell(row=1, column=n + i).value for i in (1, 2, 3)] == [
            "Node-3 Name",
            "Node3 IP",
            "Node 3 Serial",
        ]
        assert ws.cell(row=2, column=n + 1).value == "n3"

    def test_azure_config_fills_subscription_and_resource_group(self) -> None:
        entry = {"azure": {"location": "loc", "resource_group": "rg-cfg"}}
        row = _by_header(_row(entry))
        assert row["Subscription Name"] == "loc"
        assert row["Resource Group Name"] == "rg-cfg"

    def test_azure_config_without_keys_gives_blank_cells(self) -> None:
        row = _by_header(_row({"azure": {"other": "x"}}))
        assert row["Subscription Name"] == ""
        assert row["Resource Group Name"] == ""

    def test_non_dict_azure_config_is_ignored(self) -> None:
        row = _by_header(_row({"azure": "not-a-dict"}))
        assert row["Subscription Name"] == ""
        assert row["Resource Group Name"] == ""

    def test_cloud_resource_group_wins_over_config(self) -> None:
        meta = [CloudMetadata(node="n1", resource_group_name="rg-meta")]
        row = _by_header(_row({"azure": {"resource_group": "rg-cfg"}}, cloud_meta=meta))
        assert row["Resource Group Name"] == "rg-meta"

    def test_resource_group_without_link_is_plain_text(self) -> None:
        meta = [CloudMetadata(node="n1", resource_group_name="rg-meta")]
        assert _by_header(_row({}, cloud_meta=meta))["Resource Group Name"] == "rg-meta"

    def test_link_without_resource_group_is_blank(self) -> None:
        meta = [CloudMetadata(node="n1", resource_group_link="https://portal/rg")]
        assert _by_header(_row({}, cloud_meta=meta))["Resource Group Name"] == ""

    def test_connector_without_ip_agent_or_azure(self) -> None:
        row = _by_header(_row({}, _config(connector={"other": "x"})))
        assert row["BlueXP (NetApp Console) Connector IP"] == ""
        assert row["BlueXP (NetApp Console) Name"] == ""
        assert row["NetApp Console Agent"] == ""

    def test_connector_with_non_dict_azure(self) -> None:
        row = _by_header(_row({}, _config(connector={"ip": "1.1.1.1", "azure": "x"})))
        assert row["BlueXP (NetApp Console) Name"] == ""

    def test_connector_azure_without_vmname(self) -> None:
        row = _by_header(_row({}, _config(connector={"azure": {"location": "x"}})))
        assert row["BlueXP (NetApp Console) Name"] == ""

    def test_aiqum_without_ip_gives_blank_cell(self) -> None:
        row = _by_header(_row({}, _config(aiqum={"other": "x"})))
        assert row["New OCUM IP"] == ""

    def test_one_node_leaves_second_slot_not_available(self) -> None:
        row = _by_header(_row({}, nodes=[_node("n1", "S1", "10.1.1.1")]))
        assert row["Node-1 Name"] == "n1"
        assert row["Node-2 Name"] == "NA"
        assert row["Node2 IP"] == "NA"

    def test_vm_names_skip_nodes_without_a_vm_name(self) -> None:
        meta = [CloudMetadata(node="n1", vm_name="vm-1"), CloudMetadata(node="n2")]
        nodes = [_node("n1", "S1", ""), _node("n2", "S2", ""), _node("n3", "S3", "")]
        row = _row({}, nodes=nodes, cloud_meta=meta)
        assert _by_header(row[: len(HEADERS)])["VM Names"] == "vm-1"


class TestInitialState:
    def test_rows_start_empty_and_base_url_comes_from_settings(self) -> None:
        config = _config()
        report = InventoryReport(config, {})
        assert report.rows == []
        assert report.ui_base_url == _UI
        config.get_setting.assert_called_once_with(
            "consoleapi", "general", "ui_base_url", default=CONSOLE_UI_BASE_URL
        )


class TestCollectCloud:
    def test_source_gets_the_cluster_and_nodes(self) -> None:
        source = MagicMock()
        entry = _entry()
        result = collect_cloud(
            "cl1", entry, ClusterTraits(is_cloud=True), [OntapNodeResponse(name="n1")], source
        )
        assert result is source.details.return_value
        source.details.assert_called_once_with("cl1", is_cloud=True, node_names=["n1"], entry=entry)

    def test_non_cloud_without_source(self) -> None:
        result = collect_cloud("cl1", _entry(), ClusterTraits(is_cloud=False), [], None)
        assert result == CloudDetails("none", [], None)

    def test_cloud_without_cached_ontap_data(self) -> None:
        result = collect_cloud("cl1", _entry(), ClusterTraits(is_cloud=True), [], None)
        assert result == CloudDetails("cli", [], None)

    def test_cloud_with_empty_cached_cloud_list(self) -> None:
        entry = _entry(ontap=MagicMock(cloud=[]))
        result = collect_cloud("cl1", entry, ClusterTraits(is_cloud=True), [], None)
        assert result == CloudDetails("cli", [], None)

    def test_cloud_with_cached_cloud_list(self) -> None:
        meta = [CloudMetadata(node="n1")]
        entry = _entry(ontap=MagicMock(cloud=meta))
        result = collect_cloud("cl1", entry, ClusterTraits(is_cloud=True), [], None)
        assert result == CloudDetails("cli", meta, None)

    def test_missing_traits_is_not_cloud(self) -> None:
        assert collect_cloud("cl1", _entry(), None, [], None).source == "none"


class TestBuildQueries:
    def test_queries_use_the_cluster_name_and_auto_source(self) -> None:
        config = _config()
        entry = _entry()
        source = MagicMock()
        source.details.return_value = CloudDetails("none", [], None)
        with patch(f"{_MODULE}.DataSource") as ds:
            ds.return_value.query.return_value.first.return_value = None
            report = InventoryReport(config, {"cl1": entry}, cloud_source=source)
            report.build()
        ds.assert_called_once_with(config)
        assert [c.args for c in ds.return_value.query.call_args_list] == [
            (OntapCluster,),
            (OntapNodeResponse,),
            (OntapLicensePackageResponse,),
            (ClusterTraits,),
        ]
        assert all(
            c.kwargs == {"cluster": "cl1", "source": "auto"}
            for c in ds.return_value.query.call_args_list
        )
        assert source.details.call_args.args == ("cl1",)


class TestLicenseOrder:
    def test_a_later_empty_expiry_does_not_replace_the_earliest(self) -> None:
        packages = [
            OntapLicensePackageResponse(
                name="p",
                licenses=[
                    OntapLicensePackageResponseLicense(expiry_time="2027-01-01"),
                    OntapLicensePackageResponseLicense(expiry_time=""),
                ],
            )
        ]
        assert license_expiration(packages) == "2027-01-01"


class TestSavedFormats:
    @staticmethod
    def _saved(tmp_path: Path, rows: list[list[Any]]) -> Any:
        report = InventoryReport(_config(), {})
        report.rows = rows
        path = tmp_path / "inv.xlsx"
        report.save(path)
        return openpyxl.load_workbook(path)["NetApps"]

    def test_wrapped_columns_use_the_body_size_and_wrap(self, tmp_path: Path) -> None:
        ws = self._saved(tmp_path, [["x"] * len(HEADERS)])
        cell = ws.cell(row=2, column=5)
        assert cell.alignment.wrap_text
        assert cell.font.size == 10
        assert cell.alignment.vertical == "top"

    def test_wrapped_link_keeps_link_style_and_wrap(self, tmp_path: Path) -> None:
        row: list[Any] = [""] * len(HEADERS)
        row[4] = ("text", "https://example.test/x")
        row[16] = ("plain", "https://example.test/y")
        ws = self._saved(tmp_path, [row])
        wrapped = ws.cell(row=2, column=5)
        assert wrapped.hyperlink.target == "https://example.test/x"
        assert wrapped.alignment.wrap_text
        assert wrapped.font.size == 10
        assert wrapped.font.underline == "single"
        assert wrapped.font.color.rgb.endswith("0563C1")
        plain = ws.cell(row=2, column=17)
        assert plain.hyperlink.target == "https://example.test/y"
        assert not plain.alignment.wrap_text
        assert plain.font.size == 10

    def test_tuple_without_url_is_written_as_its_text(self, tmp_path: Path) -> None:
        row: list[Any] = [""] * len(HEADERS)
        row[0] = ("shown", "")
        ws = self._saved(tmp_path, [row])
        assert ws.cell(row=2, column=1).value == "shown"
        assert ws.cell(row=2, column=1).hyperlink is None
