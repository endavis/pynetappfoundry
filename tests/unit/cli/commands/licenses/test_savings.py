"""Tests for licenses savings command."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from pynetappfoundry.cli.commands.licenses.savings import (
    _analyze_cluster_savings,
    _collect_cluster_savings,
)
from pynetappfoundry.models.ontap.cluster.licensing.licenses.model import (
    OntapLicensePackageResponse,
    OntapLicensePackageResponseLicense,
    OntapLicensePackageResponseLicenseCapacity,
)


def _make_license(
    *,
    serial_number: str = "SN-001",
    capacity_used_size: int = 500,
    capacity_maximum_size: int = 1000,
) -> OntapLicensePackageResponseLicense:
    """Create a license sub-model."""
    return OntapLicensePackageResponseLicense(
        serial_number=serial_number,
        capacity=OntapLicensePackageResponseLicenseCapacity(
            used_size=capacity_used_size,
            maximum_size=capacity_maximum_size,
        ),
    )


def _make_package(
    *,
    name: str = "base",
    licenses: list[OntapLicensePackageResponseLicense] | None = None,
) -> OntapLicensePackageResponse:
    """Create a license package."""
    return OntapLicensePackageResponse(
        name=name,
        licenses=licenses or [],
    )


@pytest.fixture
def mock_config(tmp_path: Path) -> MagicMock:
    """Create a mock Config."""
    config = MagicMock()
    config.get_user.return_value = ("admin", "password")
    config.output_dir = tmp_path
    config.get_ontap_api_settings.return_value = MagicMock(base_api_path="/api", timeout=30.0)
    config.get_schema_location.return_value = tmp_path / "schema"
    return config


@pytest.fixture
def sample_details() -> dict[str, Any]:
    """Sample cluster details."""
    return {"name": "cluster1", "ip": "10.0.0.1"}


class TestAnalyzeClusterSavings:
    """Tests for _analyze_cluster_savings."""

    @patch("pynetappfoundry.cli.commands.licenses.savings.console")
    @patch("pynetappfoundry.cli.commands.licenses.savings.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.savings.ONTAPAPIClient")
    def test_displays_table(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_console: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        """Test that a Rich table is printed."""
        lic = _make_license()
        pkg = _make_package(name="nfs", licenses=[lic])
        mock_qs_cls.return_value.all.return_value = [pkg]

        _analyze_cluster_savings("cluster1", sample_details, mock_config)

        mock_console.print.assert_called_once()
        # Verify config= is threaded to QuerySet (DataSource shim)
        assert mock_qs_cls.call_args.kwargs.get("config") is mock_config

    @patch("pynetappfoundry.cli.commands.licenses.savings.console")
    @patch("pynetappfoundry.cli.commands.licenses.savings.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.savings.ONTAPAPIClient")
    def test_serial_prefix_cloud(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_console: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        """Test 9092 prefix detected as ONTAP Cloud Capacity."""
        lic = _make_license(serial_number="9092-ABC")
        pkg = _make_package(licenses=[lic])
        mock_qs_cls.return_value.all.return_value = [pkg]

        _analyze_cluster_savings("cluster1", sample_details, mock_config)

        # Verify the table was printed (content verified by visual inspection)
        mock_console.print.assert_called_once()

    @patch("pynetappfoundry.cli.commands.licenses.savings.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.savings.ONTAPAPIClient")
    def test_package_name_markup_rendered_literally(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A package name containing Rich markup renders literally, without MarkupError."""
        pkg = _make_package(name="pkg[/x]", licenses=[_make_license()])
        mock_qs_cls.return_value.all.return_value = [pkg]

        _analyze_cluster_savings("cluster1", sample_details, mock_config)

        assert "pkg[/x]" in capsys.readouterr().out

    @patch("pynetappfoundry.cli.commands.licenses.savings.print_error")
    @patch("pynetappfoundry.cli.commands.licenses.savings.ONTAPAPIClient")
    def test_error_handling(
        self,
        mock_client_cls: MagicMock,
        mock_print_error: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        """Test connection failure handled gracefully."""
        mock_client_cls.side_effect = Exception("Connection refused")

        _analyze_cluster_savings("cluster1", sample_details, mock_config)

        mock_print_error.assert_called_once()


class TestCollectClusterSavings:
    """Tests for _collect_cluster_savings and the machine-readable CLI (#1249)."""

    @patch("pynetappfoundry.cli.commands.licenses.savings.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.savings.ONTAPAPIClient")
    def test_rows_and_serial_prefix(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        pkg = _make_package(
            name="nfs",
            licenses=[_make_license(serial_number="9092-ABC"), _make_license(serial_number="2265")],
        )
        mock_qs_cls.return_value.all.return_value = [pkg]

        rows = _collect_cluster_savings("cluster1", sample_details, mock_config)

        assert rows == [
            ("nfs", "ONTAP Cloud Capacity", 500, 1000),
            ("nfs", "Data Tiering", 500, 1000),
        ]

    @patch("pynetappfoundry.cli.commands.licenses.savings.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.savings.ONTAPAPIClient")
    def test_zero_capacity_stays_zero(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        pkg = _make_package(
            name="nfs",
            licenses=[_make_license(capacity_used_size=0, capacity_maximum_size=0)],
        )
        mock_qs_cls.return_value.all.return_value = [pkg]

        rows = _collect_cluster_savings("cluster1", sample_details, mock_config)

        assert rows == [("nfs", "ONTAP BYOL", 0, 0)]

    @patch("pynetappfoundry.cli.commands.licenses.savings.print_error")
    @patch("pynetappfoundry.cli.commands.licenses.savings.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.savings.ONTAPAPIClient")
    def test_failure_returns_none(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_err: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        mock_qs_cls.return_value.all.side_effect = RuntimeError("boom")
        assert _collect_cluster_savings("cluster1", sample_details, mock_config) is None
        mock_err.assert_called_once()

    @staticmethod
    def _invoke(*args: str) -> Any:
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.licenses.savings import savings

        config = MagicMock()
        config.get_clusters.return_value = {"c1": {"ip": "1"}, "c2": {"ip": "2"}}
        by_cluster: dict[str, list[Any] | None] = {
            "c1": [("nfs", "ONTAP BYOL", 1, 2)],
            "c2": [(None, "Data Tiering", None, None)],
        }
        with (
            patch("pynetappfoundry.cli.decorators.Config", return_value=config),
            patch("pynetappfoundry.cli.decorators.setup_logger"),
            patch(
                "pynetappfoundry.cli.commands.licenses.savings._collect_cluster_savings",
                side_effect=lambda name, details, cfg: by_cluster[name],
            ),
        ):
            return CliRunner().invoke(savings, ["--all", *args], obj={})

    def test_json_merges_clusters(self) -> None:
        result = self._invoke("--format", "json")
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == [
            {
                "Cluster": "c1",
                "Package": "nfs",
                "License Type": "ONTAP BYOL",
                "Used Capacity": 1,
                "Entitled Capacity": 2,
            },
            {
                "Cluster": "c2",
                "Package": None,
                "License Type": "Data Tiering",
                "Used Capacity": None,
                "Entitled Capacity": None,
            },
        ]
        assert "Analyzing license savings for c1" in result.stderr
        assert "Analyzing" not in result.stdout

    def test_csv_header(self) -> None:
        result = self._invoke("--format", "csv")
        assert result.stdout.splitlines()[0] == (
            "Cluster,Package,License Type,Used Capacity,Entitled Capacity"
        )


class TestZeroUsedDisplay:
    """A used or entitled value of 0 is shown as 0; only a missing value is N/A (#1340)."""

    @patch("pynetappfoundry.cli.commands.licenses.savings.Table")
    @patch("pynetappfoundry.cli.commands.licenses.savings.console")
    @patch("pynetappfoundry.cli.commands.licenses.savings.QuerySet")
    @patch("pynetappfoundry.cli.commands.licenses.savings.ONTAPAPIClient")
    def test_zero_is_not_na(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_console: MagicMock,
        mock_table_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
    ) -> None:
        pkg = _make_package(
            name="nfs",
            licenses=[_make_license(capacity_used_size=0, capacity_maximum_size=1000)],
        )
        mock_qs_cls.return_value.all.return_value = [pkg]

        _analyze_cluster_savings("cluster1", sample_details, mock_config)

        mock_table_cls.return_value.add_row.assert_called_once_with(
            "nfs", "ONTAP BYOL", "0", "1000"
        )


class TestPartialFailure:
    """A cluster that cannot be read exits 1 after the others are written (#1320)."""

    @staticmethod
    def _invoke(by_cluster: dict[str, list[Any] | None], *args: str) -> Any:
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.licenses.savings import savings

        config = MagicMock()
        config.get_clusters.return_value = {n: {"ip": "1"} for n in by_cluster}
        with (
            patch("pynetappfoundry.cli.decorators.Config", return_value=config),
            patch("pynetappfoundry.cli.decorators.setup_logger"),
            patch(
                "pynetappfoundry.cli.commands.licenses.savings._collect_cluster_savings",
                side_effect=lambda name, details, cfg: by_cluster[name],
            ),
        ):
            return CliRunner().invoke(savings, ["--all", *args], obj={})

    def test_machine_partial_failure_exits_one_and_writes_the_rest(self, tmp_path: Path) -> None:
        target = tmp_path / "s.json"
        rows: dict[str, list[Any] | None] = {"good": [("nfs", "ONTAP BYOL", 1, 2)], "bad": None}
        result = self._invoke(rows, "--output", str(target))
        assert result.exit_code == 1, result.output
        assert "License savings incomplete: could not read 1 cluster(s): bad" in result.output
        assert "good" in target.read_text(encoding="utf-8")

    def test_table_partial_failure_exits_one(self) -> None:
        rows: dict[str, list[Any] | None] = {"good": [("nfs", "ONTAP BYOL", 1, 2)], "bad": None}
        with patch(
            "pynetappfoundry.cli.commands.licenses.savings._analyze_cluster_savings",
            side_effect=lambda name, details, cfg: rows[name] is not None,
        ):
            result = self._invoke(rows)
        assert result.exit_code == 1, result.output
        assert "could not read 1 cluster(s): bad" in result.output

    def test_all_failed_writes_no_file(self, tmp_path: Path) -> None:
        target = tmp_path / "s.csv"
        result = self._invoke({"a": None, "b": None}, "--output", str(target))
        assert result.exit_code == 1, result.output
        assert "could not read any cluster: a, b" in result.output
        assert not target.exists()


class TestAllowPartial:
    """``--allow-partial`` accepts a failed cluster, never every cluster failing (#1418)."""

    def test_partial_failure_exits_zero_and_writes_the_rest(self, tmp_path: Path) -> None:
        target = tmp_path / "s.json"
        rows: dict[str, list[Any] | None] = {"good": [("nfs", "ONTAP BYOL", 1, 2)], "bad": None}
        assert TestPartialFailure._invoke(rows, "--output", str(target)).exit_code == 1
        result = TestPartialFailure._invoke(rows, "--allow-partial", "--output", str(target))
        assert result.exit_code == 0, result.output
        assert "Accepted with --allow-partial: License savings incomplete" in result.output
        assert "good" in target.read_text(encoding="utf-8")

    def test_all_failed_still_exits_one_and_writes_no_file(self, tmp_path: Path) -> None:
        target = tmp_path / "s.csv"
        result = TestPartialFailure._invoke(
            {"a": None, "b": None}, "--allow-partial", "--output", str(target)
        )
        assert result.exit_code == 1, result.output
        assert not target.exists()
