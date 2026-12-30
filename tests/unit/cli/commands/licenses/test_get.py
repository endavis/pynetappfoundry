"""Tests for licenses get command."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, PropertyMock, patch

import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.commands.licenses.get import (
    _get_cluster_licenses,
    _print_table,
    get,
)
from pynetappfoundry.models.ontap.cluster.licensing.licenses.model import (
    OntapLicensePackageResponse,
    OntapLicensePackageResponseLicense,
)
from tests.unit.cli._assertions import assert_cli_exit


def _make_license(
    *,
    owner: str = "node1",
    serial: str = "SN-001",
    expiry: str = "2026-12-31T00:00:00Z",
) -> OntapLicensePackageResponseLicense:
    """Create a license sub-model with common defaults."""
    return OntapLicensePackageResponseLicense(
        owner=owner,
        serial_number=serial,
        expiry_time=expiry,
    )


def _make_package(
    *,
    description: str = "Base License",
    licenses: list[OntapLicensePackageResponseLicense] | None = None,
) -> OntapLicensePackageResponse:
    """Create a license package model with common defaults."""
    return OntapLicensePackageResponse(
        name="base",
        description=description,
        licenses=licenses or [],
    )


def _make_cluster_entry_mock(
    packages: list[OntapLicensePackageResponse] | None,
) -> MagicMock:
    """Build a mock cluster entry whose .ontap.license_packages returns packages."""
    metadata = MagicMock()
    metadata.license_packages = packages
    entry = MagicMock()
    entry.ontap = metadata
    return entry


def _setup_config_with_packages(
    mock_config: MagicMock,
    name: str,
    packages: list[OntapLicensePackageResponse] | None,
) -> None:
    """Populate mock_config.data with a cluster entry exposing packages."""
    mock_config.data = {"clusters": {name: _make_cluster_entry_mock(packages)}}


@pytest.fixture
def mock_config(tmp_path: Path) -> MagicMock:
    """Create a mock Config object."""
    config = MagicMock()
    config.get_user.return_value = ("admin", "password123")
    config.output_dir = tmp_path
    config.get_ontap_api_settings.return_value = MagicMock(
        base_api_path="/api",
        timeout=30.0,
    )
    config.get_schema_location.return_value = tmp_path / "schema"
    return config


class TestGetClusterLicenses:
    """Tests for _get_cluster_licenses."""

    def test_returns_filtered_rows(self, mock_config: MagicMock) -> None:
        """Test that licenses with expiry and valid owner are included."""
        lic = _make_license()
        pkg = _make_package(description="Cloud ONTAP License", licenses=[lic])
        _setup_config_with_packages(mock_config, "cluster1", [pkg])

        rows = _get_cluster_licenses("cluster1", mock_config)
        assert rows is not None

        assert len(rows) == 1
        assert rows[0] == (
            "cluster1",
            "Cloud ONTAP License",
            "node1",
            "SN-001",
            "2026-12-31T00:00:00Z",
        )

    def test_no_expiry_shows_as_no_expiry(self, mock_config: MagicMock) -> None:
        """Test that licenses without expiry_time show 'No expiry'."""
        lic = _make_license(expiry="")
        pkg = _make_package(description="Cloud ONTAP License", licenses=[lic])
        _setup_config_with_packages(mock_config, "cluster1", [pkg])

        rows = _get_cluster_licenses("cluster1", mock_config)
        assert rows is not None

        assert len(rows) == 1
        assert rows[0] == ("cluster1", "Cloud ONTAP License", "node1", "SN-001", "No expiry")

    def test_filters_owner_none(self, mock_config: MagicMock) -> None:
        """Test that licenses with owner 'none' are excluded."""
        lic = _make_license(owner="none")
        pkg = _make_package(description="Cloud ONTAP License", licenses=[lic])
        _setup_config_with_packages(mock_config, "cluster1", [pkg])

        rows = _get_cluster_licenses("cluster1", mock_config)
        assert rows is not None

        assert rows == []

    def test_filters_empty_owner(self, mock_config: MagicMock) -> None:
        """Test that licenses with empty owner are excluded."""
        lic = _make_license(owner="")
        pkg = _make_package(description="Cloud ONTAP License", licenses=[lic])
        _setup_config_with_packages(mock_config, "cluster1", [pkg])

        rows = _get_cluster_licenses("cluster1", mock_config)
        assert rows is not None

        assert rows == []

    @patch("pynetappfoundry.cli.commands.licenses.get.print_error")
    def test_error_handling_returns_none(
        self,
        mock_print_error: MagicMock,
        mock_config: MagicMock,
    ) -> None:
        """Test that exceptions during access return None (cluster failed, not empty)."""
        entry = MagicMock()
        type(entry).ontap = PropertyMock(side_effect=Exception("boom"))
        mock_config.data = {"clusters": {"cluster1": entry}}

        rows = _get_cluster_licenses("cluster1", mock_config)

        assert rows is None
        mock_print_error.assert_called_once()

    @patch("pynetappfoundry.cli.commands.licenses.get.print_error")
    def test_no_metadata_returns_none(
        self,
        mock_print_error: MagicMock,
        mock_config: MagicMock,
    ) -> None:
        """Test that a None .ontap returns None (cluster failed) and logs an error."""
        entry = MagicMock()
        entry.ontap = None
        mock_config.data = {"clusters": {"cluster1": entry}}

        rows = _get_cluster_licenses("cluster1", mock_config)

        assert rows is None
        mock_print_error.assert_called_once()

    def test_empty_license_packages(self, mock_config: MagicMock) -> None:
        """Test that an empty license_packages list returns []."""
        _setup_config_with_packages(mock_config, "cluster1", [])

        rows = _get_cluster_licenses("cluster1", mock_config)
        assert rows is not None

        assert rows == []

    def test_multiple_packages_and_licenses(self, mock_config: MagicMock) -> None:
        """Test processing multiple packages with multiple licenses."""
        lic1 = _make_license(owner="node1", serial="SN-001")
        lic2 = _make_license(owner="node2", serial="SN-002")
        pkg1 = _make_package(description="Cloud ONTAP License", licenses=[lic1, lic2])

        lic3 = _make_license(owner="node1", serial="SN-003")
        pkg2 = _make_package(description="NFS License", licenses=[lic3])

        _setup_config_with_packages(mock_config, "cluster1", [pkg1, pkg2])

        rows = _get_cluster_licenses("cluster1", mock_config)
        assert rows is not None

        assert len(rows) == 3
        assert rows[0][3] == "SN-001"
        assert rows[1][3] == "SN-002"
        assert rows[2][3] == "SN-003"


class TestPrintTable:
    """Tests for _print_table."""

    @patch("pynetappfoundry.cli.commands.licenses.get.console")
    def test_prints_table(self, mock_console: MagicMock) -> None:
        """Test that a Rich table is printed to console."""
        rows = [("cluster1", "Base License", "node1", "SN-001", "2026-12-31")]
        _print_table(rows)

        mock_console.print.assert_called_once()
        table = mock_console.print.call_args[0][0]
        assert table.title == "Cluster Licenses"

    @patch("pynetappfoundry.cli.commands.licenses.get.console")
    def test_empty_rows(self, mock_console: MagicMock) -> None:
        """Test table with no rows."""
        _print_table([])
        mock_console.print.assert_called_once()


class TestLiveFlag:
    """Tests for the --live CLI flag wiring."""

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_live_flag_accepted_by_command(
        self, mock_config_cls: MagicMock, tmp_path: Path
    ) -> None:
        """`nf licenses get --live` runs and passes no_cache=True to Config."""
        captured: dict[str, object] = {}

        def capture_config(*args: object, **kwargs: object) -> MagicMock:
            captured.update(kwargs)
            mock = MagicMock()
            mock.no_cache = kwargs.get("no_cache", False)
            mock.get_clusters = MagicMock(return_value={})
            mock.output_dir = tmp_path
            return mock

        mock_config_cls.side_effect = capture_config

        runner = CliRunner()
        result = runner.invoke(get, ["--all", "--live"], obj={})

        assert result.exit_code == 2  # no cluster resolves: nothing selected
        assert captured.get("no_cache") is True

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_no_live_flag_defaults_no_cache_false(
        self, mock_config_cls: MagicMock, tmp_path: Path
    ) -> None:
        """Without --live, Config is built with no_cache=False."""
        captured: dict[str, object] = {}

        def capture_config(*args: object, **kwargs: object) -> MagicMock:
            captured.update(kwargs)
            mock = MagicMock()
            mock.no_cache = kwargs.get("no_cache", False)
            mock.get_clusters = MagicMock(return_value={})
            mock.output_dir = tmp_path
            return mock

        mock_config_cls.side_effect = capture_config

        runner = CliRunner()
        result = runner.invoke(get, ["--all"], obj={})

        assert result.exit_code == 2  # no cluster resolves: nothing selected
        assert captured.get("no_cache") is False


class TestOutputOption:
    """`--output` is the only spelling; the short `-o` was dropped (#943)."""

    def test_short_o_rejected(self, tmp_path: Path) -> None:
        """`-o` is not an option of `licenses get`."""
        result = CliRunner().invoke(get, ["--all", "-o", str(tmp_path / "l.csv")])
        assert result.exit_code != 0
        assert "No such option" in result.output

    def test_long_output_accepted(self) -> None:
        """`--output` is declared and `-o` is not."""
        opt = next(p for p in get.params if p.name == "output_path")
        assert opt.opts == ["--output"]
        assert opt.secondary_opts == []


class TestHelpText:
    """The command help must describe what the code does."""

    def test_help_has_no_false_claims(self) -> None:
        """Help does not claim to filter by expiry or flag missing Cloud ONTAP licenses."""
        doc = " ".join((get.help or "").split())
        assert "without expiry or" not in doc
        assert "Flags clusters missing" not in doc
        assert "No expiry" in doc


_ROW = ("c1", "NFS", "node-1", "123", "2030-01-01")


def _invoke_with_rows(args: list[str]) -> object:
    """Run `licenses get` with one cluster whose licenses are `_ROW`."""
    with (
        patch("pynetappfoundry.cli.decorators.Config") as mock_config_cls,
        patch(
            "pynetappfoundry.cli.commands.licenses.get._get_cluster_licenses",
            return_value=[_ROW],
        ),
    ):
        mock_config_cls.return_value.get_clusters.return_value = {"c1": {}}
        mock_config_cls.return_value.data = {"clusters": {"c1": {}}}
        return CliRunner().invoke(get, args, obj={})


class TestFormats:
    """`--format` and `--output` replace the old `--csv` flag."""

    def test_csv_on_stdout(self) -> None:
        """`--format csv` prints the header and rows on stdout."""
        result: Any = _invoke_with_rows(["--all", "--format", "csv"])
        assert result.exit_code == 0, result.output
        lines = result.stdout.splitlines()
        assert lines[0] == "Cluster,License Description,Node,Serial #,Expiration"
        assert lines[1] == "c1,NFS,node-1,123,2030-01-01"

    def test_json_keyed_by_column_names(self) -> None:
        """`--format json` is a list of objects keyed by the CSV columns."""
        result: Any = _invoke_with_rows(["--all", "--format", "json"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.stdout)
        assert data == [
            {
                "Cluster": "c1",
                "License Description": "NFS",
                "Node": "node-1",
                "Serial #": "123",
                "Expiration": "2030-01-01",
            }
        ]
        assert "Getting licenses" in result.stderr

    def test_output_file_infers_csv(self, tmp_path: Path) -> None:
        """`--output x.csv` writes a file with the header row."""
        target = tmp_path / "sub" / "l.csv"
        result: Any = _invoke_with_rows(["--all", "--output", str(target)])
        assert result.exit_code == 0, result.output
        assert target.read_text(encoding="utf-8").startswith("Cluster,License Description")

    def test_output_with_unknown_extension_exits_2(self, tmp_path: Path) -> None:
        """`--output x.txt` cannot infer a format."""
        result: Any = _invoke_with_rows(["--all", "--output", str(tmp_path / "l.txt")])
        assert_cli_exit(result, 2, "Cannot infer the format")

    def test_csv_and_json_flags_removed(self) -> None:
        """`--csv` and `--json` are gone."""
        names = {o for p in get.params for o in p.opts}
        assert "--csv" not in names
        assert "--json" not in names


class TestPartialFailure:
    """A cluster that cannot be read exits 1 after the others are written (#1320)."""

    @staticmethod
    def _invoke(args: list[str], by_cluster: dict[str, list[tuple[str, ...]] | None]) -> Any:
        with (
            patch("pynetappfoundry.cli.decorators.Config") as mock_config_cls,
            patch(
                "pynetappfoundry.cli.commands.licenses.get._get_cluster_licenses",
                side_effect=lambda name, cfg: by_cluster[name],
            ),
        ):
            mock_config_cls.return_value.get_clusters.return_value = {n: {} for n in by_cluster}
            return CliRunner().invoke(get, args, obj={})

    def test_partial_failure_exits_one_and_writes_the_rest(self, tmp_path: Path) -> None:
        target = tmp_path / "lic.csv"
        result = self._invoke(["--all", "--output", str(target)], {"good": [_ROW], "bad": None})
        assert result.exit_code == 1, result.output
        assert "License listing incomplete: could not read 1 cluster(s): bad" in result.output
        assert "c1" in target.read_text(encoding="utf-8")

    def test_partial_failure_table_exits_one(self) -> None:
        result = self._invoke(["--all"], {"good": [_ROW], "bad": None})
        assert result.exit_code == 1, result.output
        assert "NFS" in result.output
        assert "could not read 1 cluster(s): bad" in result.output

    def test_all_failed_writes_no_file(self, tmp_path: Path) -> None:
        target = tmp_path / "lic.json"
        result = self._invoke(["--all", "--output", str(target)], {"a": None, "b": None})
        assert result.exit_code == 1, result.output
        assert "could not read any cluster: a, b" in result.output
        assert not target.exists()


class TestAllowPartial:
    """``--allow-partial`` accepts a failed cluster, never every cluster failing (#1418)."""

    def test_partial_failure_exits_zero_and_writes_the_rest(self, tmp_path: Path) -> None:
        target = tmp_path / "lic.csv"
        args = ["--all", "--output", str(target)]
        rows: dict[str, list[tuple[str, ...]] | None] = {"good": [_ROW], "bad": None}
        assert TestPartialFailure._invoke(args, rows).exit_code == 1
        result = TestPartialFailure._invoke([*args, "--allow-partial"], rows)
        assert result.exit_code == 0, result.output
        assert "Accepted with --allow-partial: License listing incomplete" in result.output
        assert "c1" in target.read_text(encoding="utf-8")

    def test_all_failed_still_exits_one_and_writes_no_file(self, tmp_path: Path) -> None:
        target = tmp_path / "lic.json"
        result = TestPartialFailure._invoke(
            ["--all", "--allow-partial", "--output", str(target)], {"a": None, "b": None}
        )
        assert result.exit_code == 1, result.output
        assert not target.exists()
