"""Partial-failure exit behaviour of the html report command (#1320, ADR-0022)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.commands.reports.html import ClusterData, HTMLReportBuilder, html

MODULE = "pynetappfoundry.cli.commands.reports.html"


def _gather(bad: set[str]) -> Any:
    def fake(self: ClusterData) -> None:
        if self.name in bad:
            self.failed = True

    return fake


def _run(tmp_path: Path, names: list[str], bad: set[str], *args: str) -> Any:
    cfg = MagicMock()
    cfg.get_clusters.return_value = {n: {"ip": "1.1.1.1"} for n in names}
    cfg.output_dir = tmp_path
    cfg.count.return_value = 0
    with (
        patch("pynetappfoundry.cli.decorators.Config", return_value=cfg),
        patch(f"{MODULE}.ReportCloudSource"),
        patch.object(ClusterData, "_gather_data", _gather(bad)),
    ):
        return CliRunner().invoke(html, ["--all", *args], obj={})


class TestHtmlPartialFailure:
    def test_one_failed_cluster_exits_one_and_writes_the_rest(self, tmp_path: Path) -> None:
        result = _run(tmp_path, ["good", "bad"], {"bad"})
        assert result.exit_code == 1, result.output
        assert "HTML report incomplete: could not read 1 cluster(s): bad" in result.output
        (path,) = tmp_path.glob("report_*.html")
        content = path.read_text(encoding="utf-8")
        assert "Missing clusters" in content
        assert "<li>bad</li>" in content.replace("\n", "").replace("  ", "") or ">bad<" in content
        assert "good" in content

    def test_all_failed_exits_one_and_writes_nothing(self, tmp_path: Path) -> None:
        result = _run(tmp_path, ["a", "b"], {"a", "b"})
        assert result.exit_code == 1, result.output
        assert "could not read any cluster: a, b" in result.output
        assert list(tmp_path.glob("report_*.html")) == []
        assert "Report saved" not in result.output

    def test_all_ok_exits_zero_without_missing_section(self, tmp_path: Path) -> None:
        result = _run(tmp_path, ["a"], set())
        assert result.exit_code == 0, result.output
        (path,) = tmp_path.glob("report_*.html")
        assert "Missing clusters" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("ip", [None, ""])
def test_cluster_without_ip_is_marked_failed(ip: str | None) -> None:
    builder = MagicMock()
    kwargs: dict[str, Any] = {} if ip is None else {"ip": ip}
    assert ClusterData("c", builder, **kwargs).failed is True


def test_datasource_error_marks_cluster_failed() -> None:
    builder = MagicMock()
    with patch(f"{MODULE}.DataSource", side_effect=RuntimeError("down")):
        assert ClusterData("c", builder, ip="10.0.0.1").failed is True


def test_builder_skips_failed_cluster_in_tree_and_counts() -> None:
    cfg = MagicMock()
    cfg.count.return_value = 0
    with patch.object(ClusterData, "_gather_data", _gather({"bad"})):
        builder = HTMLReportBuilder("T", {"good": {"ip": "1"}, "bad": {"ip": "2"}}, cfg)
    assert builder.failed_clusters == ["bad"]
    assert list(builder.clusterdata) == ["good"]


class TestHtmlAllowPartial:
    def test_one_failed_cluster_exits_zero_and_writes_the_rest(self, tmp_path: Path) -> None:
        assert _run(tmp_path, ["good", "bad"], {"bad"}).exit_code == 1
        result = _run(tmp_path, ["good", "bad"], {"bad"}, "--allow-partial")
        assert result.exit_code == 0, result.output
        assert "Accepted with --allow-partial: HTML report incomplete" in result.output
        assert len(list(tmp_path.glob("report_*.html"))) >= 1

    def test_all_failed_still_exits_one_and_writes_nothing(self, tmp_path: Path) -> None:
        result = _run(tmp_path, ["a", "b"], {"a", "b"}, "--allow-partial")
        assert result.exit_code == 1, result.output
        assert list(tmp_path.glob("report_*.html")) == []
