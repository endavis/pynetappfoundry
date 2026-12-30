"""Reports write their file, name incomplete clusters and exit 1 (#1353, ADR-0022)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import openpyxl
from click.testing import CliRunner

from pynetappfoundry.cli.commands.reports.html import html
from pynetappfoundry.cli.commands.reports.inventory import inventory
from pynetappfoundry.reports.cloud_source import CloudDetails
from pynetappfoundry.reports.html_data import HtmlClusterRecord

HTML = "pynetappfoundry.cli.commands.reports.html"
INV = "pynetappfoundry.cli.commands.reports.inventory"


def _config(tmp_path: Path, names: list[str]) -> MagicMock:
    cfg = MagicMock()
    cfg.get_clusters.return_value = {n: {"ip": "1.1.1.1"} for n in names}
    cfg.output_dir = tmp_path
    cfg.count.return_value = 0
    cfg.find_closest.return_value = None
    cfg.get_setting.return_value = "https://ui.example.test/"
    return cfg


def _run_html(tmp_path: Path, problems: dict[str, list[str]], *args: str) -> Any:
    def read(_config: Any, name: str, ip: str, **_kw: Any) -> HtmlClusterRecord:
        return HtmlClusterRecord(management_ip=ip, problems=problems.get(name, []))

    with (
        patch("pynetappfoundry.cli.decorators.Config", return_value=_config(tmp_path, ["a", "b"])),
        patch(f"{HTML}.ReportCloudSource"),
        patch(f"{HTML}.read_html_cluster", side_effect=read),
        patch(f"{HTML}.html_cloud_info", return_value=None),
    ):
        return CliRunner().invoke(html, ["--all", *args], obj={})


class TestHtmlIncomplete:
    def test_incomplete_cluster_is_named_file_written_exit_one(self, tmp_path: Path) -> None:
        result = _run_html(tmp_path, {"b": ["svms: skipped_parent"]})
        assert result.exit_code == 1, result.output
        assert "HTML report incomplete" in result.output
        (path,) = tmp_path.glob("report_*.html")
        content = path.read_text(encoding="utf-8")
        assert "Incomplete clusters" in content
        assert "b: svms: skipped_parent" in content

    def test_complete_run_has_no_incomplete_section(self, tmp_path: Path) -> None:
        result = _run_html(tmp_path, {})
        assert result.exit_code == 0, result.output
        (path,) = tmp_path.glob("report_*.html")
        assert "Incomplete clusters" not in path.read_text(encoding="utf-8")


def _run_inventory(
    tmp_path: Path, bad: set[str], problems: dict[str, list[str]], *args: str
) -> Any:
    class _Result(list[Any]):
        def first(self) -> Any:
            return None

    def query(_model: type, *, cluster: str, source: str = "auto") -> _Result:
        if cluster in bad:
            raise RuntimeError("down")
        return _Result()

    ds = MagicMock()
    ds.query.side_effect = query
    ds.problems_for.side_effect = lambda c: [
        MagicMock(describe=lambda t=t: t) for t in problems.get(c, [])
    ]
    names = ["good", "bad", "partial"]
    with (
        patch("pynetappfoundry.cli.decorators.Config", return_value=_config(tmp_path, names)),
        patch(f"{INV}.ReportCloudSource") as source_cls,
        patch(f"{INV}.DataSource", return_value=ds),
    ):
        source_cls.from_config.return_value.__enter__.return_value.details.return_value = (
            CloudDetails("none", [], None)
        )
        return CliRunner().invoke(inventory, ["--all", *args], obj={})


class TestInventoryIncomplete:
    def test_one_failed_cluster_does_not_stop_the_report(self, tmp_path: Path) -> None:
        result = _run_inventory(tmp_path, {"bad"}, {"partial": ["svms: skipped_parent"]})
        assert result.exit_code == 1, result.output
        assert "Inventory report incomplete: could not read 1 cluster(s): bad" in result.output
        (path,) = tmp_path.glob("inventory_*.xlsx")
        wb = openpyxl.load_workbook(path)
        assert wb.sheetnames == ["NetApps", "Incomplete clusters", "Missing clusters"]
        names = [row[0] for row in wb["NetApps"].iter_rows(min_row=2, values_only=True)]
        assert names == ["good", "partial"]
        assert list(wb["Missing clusters"].iter_rows(min_row=2, values_only=True)) == [
            ("bad", "RuntimeError")
        ]
        (incomplete,) = wb["Incomplete clusters"].iter_rows(min_row=2, values_only=True)
        assert incomplete[0] == "partial"

    def test_complete_run_has_only_the_netapps_sheet(self, tmp_path: Path) -> None:
        result = _run_inventory(tmp_path, set(), {})
        assert result.exit_code == 0, result.output
        (path,) = tmp_path.glob("inventory_*.xlsx")
        assert openpyxl.load_workbook(path).sheetnames == ["NetApps"]


class TestReportsAllowPartial:
    """``--allow-partial`` accepts incomplete clusters; the report is written either way."""

    def test_html_incomplete_only(self, tmp_path: Path) -> None:
        problems = {"b": ["svms: skipped_parent"]}
        assert _run_html(tmp_path, problems).exit_code == 1
        result = _run_html(tmp_path, problems, "--allow-partial")
        assert result.exit_code == 0, result.output
        assert "Accepted with --allow-partial: HTML report incomplete" in result.output
        assert len(list(tmp_path.glob("report_*.html"))) >= 1

    def test_inventory_incomplete_only(self, tmp_path: Path) -> None:
        problems = {"partial": ["svms: skipped_parent"]}
        assert _run_inventory(tmp_path, set(), problems).exit_code == 1
        result = _run_inventory(tmp_path, set(), problems, "--allow-partial")
        assert result.exit_code == 0, result.output
        assert "partial: svms: skipped_parent" in result.output
        assert len(list(tmp_path.glob("inventory_*.xlsx"))) >= 1

    def test_inventory_one_failed_cluster(self, tmp_path: Path) -> None:
        result = _run_inventory(tmp_path, {"bad"}, {}, "--allow-partial")
        assert result.exit_code == 0, result.output
        assert "Accepted with --allow-partial" in result.output
        assert len(list(tmp_path.glob("inventory_*.xlsx"))) == 1

    def test_inventory_every_cluster_failed(self, tmp_path: Path) -> None:
        result = _run_inventory(tmp_path, {"good", "bad", "partial"}, {}, "--allow-partial")
        assert result.exit_code == 1, result.output
        assert list(tmp_path.glob("inventory_*.xlsx")) == []
