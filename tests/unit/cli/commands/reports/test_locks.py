"""Tests for reports locks command."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import openpyxl
import pytest

from pynetappfoundry.cli.commands.reports.locks import _gather_lock_data
from pynetappfoundry.models.ontap.protocols.locks.model import (
    OntapClientLock,
    OntapClientLockByteLock,
    OntapClientLockShareLock,
    OntapClientLockVolume,
)
from pynetappfoundry.utils.excel import ExcelWorkbook
from tests.unit.cli._assertions import assert_cli_exit


def _make_lock(
    *,
    volume_name: str = "vol1",
    protocol: str = "cifs",
    type_: str = "share_level",
    path: str = "/data/file.txt",
    share_lock_mode: str = "read",
    oplock_level: str = "",
    state: str = "granted",
    client_address: str = "192.168.1.10",
) -> OntapClientLock:
    """Create an OntapClientLock with common defaults."""
    return OntapClientLock(
        volume=OntapClientLockVolume(name=volume_name),
        protocol=protocol,
        type_=type_,
        path=path,
        share_lock=OntapClientLockShareLock(mode=share_lock_mode),
        oplock_level=oplock_level,
        state=state,
        client_address=client_address,
    )


def _read(wb: ExcelWorkbook, tmp_path: Path, sheet: str) -> Any:
    """Close the workbook and read one sheet back."""
    wb.close()
    return openpyxl.load_workbook(tmp_path / "out.xlsx")[sheet]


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


@pytest.fixture
def sample_details() -> dict[str, Any]:
    """Sample cluster connection details."""
    return {"ip": "10.0.0.1", "bu": "Platform", "env": "Prod"}


class TestGatherLockData:
    """Tests for _gather_lock_data."""

    @patch("pynetappfoundry.cli.commands.reports.locks.QuerySet")
    @patch("pynetappfoundry.cli.commands.reports.locks.ONTAPAPIClient")
    def test_creates_sheet(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
        tmp_path: Path,
    ) -> None:
        """Test that a sheet is created for the cluster."""
        lock = _make_lock()
        mock_qs_cls.return_value.all.return_value = [lock]

        wb = ExcelWorkbook(tmp_path / "out.xlsx")

        _gather_lock_data("cluster1", sample_details, mock_config, wb)
        ws = _read(wb, tmp_path, "cluster1")

        # Header row
        assert ws.cell(row=1, column=1).value == "Volume"
        assert ws.cell(row=1, column=7).value == "IP Address"
        # Data row
        assert ws.cell(row=2, column=1).value == "vol1"
        # Verify config= is threaded to QuerySet (DataSource shim)
        for call in mock_qs_cls.call_args_list:
            assert call.kwargs.get("config") is mock_config

    @patch("pynetappfoundry.cli.commands.reports.locks.QuerySet")
    @patch("pynetappfoundry.cli.commands.reports.locks.ONTAPAPIClient")
    def test_share_level_lock_row(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
        tmp_path: Path,
    ) -> None:
        """Test that share_level lock row has correct columns."""
        lock = _make_lock(
            type_="share_level",
            share_lock_mode="read_write",
        )
        mock_qs_cls.return_value.all.return_value = [lock]

        wb = ExcelWorkbook(tmp_path / "out.xlsx")

        _gather_lock_data("cluster1", sample_details, mock_config, wb)
        ws = _read(wb, tmp_path, "cluster1")

        # Row 2 is data (row 1 is header)
        assert ws.cell(row=2, column=1).value == "vol1"
        assert ws.cell(row=2, column=2).value == "cifs"
        assert ws.cell(row=2, column=3).value == "share_level"
        assert ws.cell(row=2, column=4).value == "/data/file.txt"
        assert ws.cell(row=2, column=5).value == "read_write"
        assert ws.cell(row=2, column=6).value == "granted"
        assert ws.cell(row=2, column=7).value == "192.168.1.10"
        # Verify config= is threaded to QuerySet (DataSource shim)
        for call in mock_qs_cls.call_args_list:
            assert call.kwargs.get("config") is mock_config

    @patch("pynetappfoundry.cli.commands.reports.locks.QuerySet")
    @patch("pynetappfoundry.cli.commands.reports.locks.ONTAPAPIClient")
    def test_op_lock_row(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
        tmp_path: Path,
    ) -> None:
        """Test that op_lock row has correct columns."""
        lock = _make_lock(
            type_="op_lock",
            share_lock_mode="",
            oplock_level="batch",
        )
        mock_qs_cls.return_value.all.return_value = [lock]

        wb = ExcelWorkbook(tmp_path / "out.xlsx")

        _gather_lock_data("cluster1", sample_details, mock_config, wb)
        ws = _read(wb, tmp_path, "cluster1")

        assert ws.cell(row=2, column=3).value == "op_lock"
        assert ws.cell(row=2, column=5).value == "batch"
        # Verify config= is threaded to QuerySet (DataSource shim)
        for call in mock_qs_cls.call_args_list:
            assert call.kwargs.get("config") is mock_config

    @patch("pynetappfoundry.cli.commands.reports.locks.print_error")
    @patch("pynetappfoundry.cli.commands.reports.locks.ONTAPAPIClient")
    def test_error_handling_creates_error_sheet(
        self,
        mock_client_cls: MagicMock,
        mock_print_error: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
        tmp_path: Path,
    ) -> None:
        """Test that connection failure creates an error sheet."""
        mock_client_cls.side_effect = Exception("Connection refused")

        wb = ExcelWorkbook(tmp_path / "out.xlsx")

        _gather_lock_data("cluster1", sample_details, mock_config, wb)
        ws = _read(wb, tmp_path, "cluster1")

        assert ws.cell(row=1, column=1).value == "Error"
        assert "Connection refused" in ws.cell(row=1, column=2).value
        mock_print_error.assert_called_once()

    @patch("pynetappfoundry.cli.commands.reports.locks.QuerySet")
    @patch("pynetappfoundry.cli.commands.reports.locks.ONTAPAPIClient")
    def test_empty_locks_creates_header_only(
        self,
        mock_client_cls: MagicMock,
        mock_qs_cls: MagicMock,
        mock_config: MagicMock,
        sample_details: dict[str, Any],
        tmp_path: Path,
    ) -> None:
        """Test that no locks creates a sheet with header only."""
        mock_qs_cls.return_value.all.return_value = []

        wb = ExcelWorkbook(tmp_path / "out.xlsx")

        _gather_lock_data("cluster1", sample_details, mock_config, wb)
        ws = _read(wb, tmp_path, "cluster1")

        assert ws.cell(row=1, column=1).value == "Volume"
        assert ws.cell(row=2, column=1).value is None
        # Verify config= is threaded to QuerySet (DataSource shim)
        for call in mock_qs_cls.call_args_list:
            assert call.kwargs.get("config") is mock_config


class TestLocksExitCode:
    """Exit-code behaviour of the locks command."""

    @staticmethod
    def _run(results: list[bool], tmp_path: Path) -> Any:
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.reports.locks import locks

        clusters = {f"c{i}": {"ip": "1.1.1.1"} for i in range(len(results))}
        cfg = MagicMock()
        cfg.get_clusters.return_value = clusters
        cfg.output_dir = tmp_path
        with (
            patch("pynetappfoundry.cli.decorators.Config", return_value=cfg),
            patch(
                "pynetappfoundry.cli.commands.reports.locks._gather_lock_data",
                side_effect=results,
            ),
            patch("pynetappfoundry.cli.commands.reports.locks.ExcelWorkbook"),
        ):
            return CliRunner().invoke(locks, ["--all"], obj={})

    def test_all_clusters_fail_exits_one(self, tmp_path: Path) -> None:
        assert_cli_exit(
            self._run([False, False], tmp_path),
            1,
            "Locks report failed: could not read any cluster: c0, c1",
        )

    def test_partial_failure_exits_one(self, tmp_path: Path) -> None:
        assert_cli_exit(
            self._run([False, True], tmp_path),
            1,
            "Locks report incomplete: could not read 1 cluster(s): c0",
        )

    def test_gather_returns_false_on_error(
        self, mock_config: MagicMock, sample_details: dict[str, Any], tmp_path: Path
    ) -> None:
        with patch(
            "pynetappfoundry.cli.commands.reports.locks.ONTAPAPIClient",
            side_effect=RuntimeError("down"),
        ):
            wb = ExcelWorkbook(tmp_path / "o.xlsx")
            assert _gather_lock_data("c", sample_details, mock_config, wb) is False


class TestLocksReadBack:
    """Command-level read-back of the saved workbook."""

    @staticmethod
    def _run(tmp_path: Path, names: list[str], locks_data: list[OntapClientLock]) -> Path:
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.reports.locks import locks

        cfg = MagicMock()
        cfg.get_clusters.return_value = {n: {"ip": "1.1.1.1"} for n in names}
        cfg.output_dir = tmp_path
        with (
            patch("pynetappfoundry.cli.decorators.Config", return_value=cfg),
            patch("pynetappfoundry.cli.commands.reports.locks.ONTAPAPIClient"),
            patch("pynetappfoundry.cli.commands.reports.locks.QuerySet") as qs,
        ):
            qs.return_value.all.return_value = locks_data
            result = CliRunner().invoke(locks, ["--all"], obj={})
        assert result.exit_code == 0, result.output
        (path,) = tmp_path.glob("locks_*.xlsx")
        return path

    def test_rows_read_back(self, tmp_path: Path) -> None:
        path = self._run(
            tmp_path, ["c1"], [_make_lock(), _make_lock(type_="op_lock", oplock_level="batch")]
        )
        ws = openpyxl.load_workbook(path)["c1"]
        assert [c.value for c in ws[1]][:2] == ["Volume", "Protocol"]
        assert ws.cell(row=2, column=5).value == "read"
        assert ws.cell(row=3, column=5).value == "batch"

    def test_long_and_colliding_names(self, tmp_path: Path) -> None:
        long_a = "a" * 40
        long_b = "a" * 35 + "bbbbb"
        path = self._run(tmp_path, [long_a, long_b, "Alpha", "alpha"], [_make_lock()])
        names = openpyxl.load_workbook(path).sheetnames
        assert len(names) == 4
        assert len({n.lower() for n in names}) == 4
        assert all(len(n) <= 31 for n in names)
        assert names[0] == "a" * 31


class TestAllLockTypes:
    """Every lock type in the specification is written; failures are reported."""

    @staticmethod
    def _gather(
        tmp_path: Path, locks_data: list[OntapClientLock], dropped: list[str] | None = None
    ) -> Any:
        cfg = MagicMock()
        wb = ExcelWorkbook(tmp_path / "out.xlsx")
        with (
            patch("pynetappfoundry.cli.commands.reports.locks.ONTAPAPIClient"),
            patch("pynetappfoundry.cli.commands.reports.locks.QuerySet") as qs,
        ):
            qs.return_value.all.return_value = locks_data
            _gather_lock_data("c1", {"ip": "1.1.1.1"}, cfg, wb, dropped)
        return _read(wb, tmp_path, "c1")

    def test_byte_range_row_has_offset_and_length(self, tmp_path: Path) -> None:
        lock = _make_lock(type_="byte_range")
        lock.byte_lock = OntapClientLockByteLock(exclusive=True, offset=4096, length=512)
        ws = self._gather(tmp_path, [lock])
        assert ws.cell(row=1, column=8).value == "Offset"
        assert ws.cell(row=1, column=9).value == "Length"
        assert ws.cell(row=2, column=3).value == "byte_range"
        assert ws.cell(row=2, column=5).value == "exclusive"
        assert ws.cell(row=2, column=8).value == 4096
        assert ws.cell(row=2, column=9).value == 512

    def test_delegation_row_and_empty_inapplicable_columns(self, tmp_path: Path) -> None:
        lock = _make_lock(type_="delegation")
        lock.delegation = "read"
        ws = self._gather(tmp_path, [lock])
        assert ws.cell(row=2, column=3).value == "delegation"
        assert ws.cell(row=2, column=5).value == "read"
        assert ws.cell(row=2, column=8).value is None
        assert ws.cell(row=2, column=9).value is None

    def test_non_byte_range_offset_is_empty_not_zero(self, tmp_path: Path) -> None:
        ws = self._gather(tmp_path, [_make_lock()])
        assert ws.cell(row=2, column=8).value is None

    def test_unknown_type_is_counted_and_named(self, tmp_path: Path) -> None:
        dropped: list[str] = []
        with patch("pynetappfoundry.cli.commands.reports.locks.print_error") as pe:
            self._gather(tmp_path, [_make_lock(type_="mystery"), _make_lock()], dropped)
        assert len(dropped) == 1
        assert "mystery" in dropped[0]
        pe.assert_called_once()

    def test_command_exits_nonzero_when_rows_dropped(self, tmp_path: Path) -> None:
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.reports.locks import locks

        cfg = MagicMock()
        cfg.get_clusters.return_value = {"c1": {"ip": "1.1.1.1"}}
        cfg.output_dir = tmp_path
        with (
            patch("pynetappfoundry.cli.decorators.Config", return_value=cfg),
            patch("pynetappfoundry.cli.commands.reports.locks.ONTAPAPIClient"),
            patch("pynetappfoundry.cli.commands.reports.locks.QuerySet") as qs,
        ):
            qs.return_value.all.return_value = [_make_lock(), _make_lock(type_="mystery")]
            result = CliRunner().invoke(locks, ["--all"], obj={})
        assert result.exit_code != 0
        assert "1 lock row(s)" in result.output
        assert "mystery" in result.output
        assert len(list(tmp_path.glob("locks_*.xlsx"))) == 1


class TestLocksPartialFailureWorkbook:
    """The workbook of a partial failure still holds the working clusters (#1320)."""

    def test_good_cluster_written_and_failed_cluster_named(self, tmp_path: Path) -> None:
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.reports.locks import locks

        cfg = MagicMock()
        cfg.get_clusters.return_value = {"good": {"ip": "1.1.1.1"}, "bad": {"ip": "2.2.2.2"}}
        cfg.output_dir = tmp_path

        def client(*, cluster: Any, config: Any) -> MagicMock:
            if cluster.ip == "2.2.2.2":
                raise RuntimeError("down")
            return MagicMock()

        with (
            patch("pynetappfoundry.cli.decorators.Config", return_value=cfg),
            patch("pynetappfoundry.cli.commands.reports.locks.ONTAPAPIClient", side_effect=client),
            patch("pynetappfoundry.cli.commands.reports.locks.QuerySet") as qs,
        ):
            qs.return_value.all.return_value = [_make_lock()]
            result = CliRunner().invoke(locks, ["--all"], obj={})

        assert result.exit_code == 1, result.output
        assert "could not read 1 cluster(s): bad" in result.output
        (path,) = tmp_path.glob("locks_*.xlsx")
        wb = openpyxl.load_workbook(path)
        assert wb["good"].cell(row=2, column=5).value == "read"
        assert "bad" in wb.sheetnames


class TestLocksAllowPartial:
    """``--allow-partial`` on ``reports locks`` (#1461)."""

    @staticmethod
    def _run(
        out_dir: Path,
        clusters: dict[str, dict[str, Any]],
        bad: set[str],
        args: list[str],
        lock_list: list[OntapClientLock] | None = None,
        close_error: Exception | None = None,
    ) -> Any:
        from click.testing import CliRunner

        from pynetappfoundry.cli.commands.reports.locks import locks

        out_dir.mkdir(exist_ok=True)
        cfg = MagicMock()
        cfg.get_clusters.return_value = clusters
        cfg.output_dir = out_dir

        def client(*, cluster: Any, config: Any) -> MagicMock:
            if cluster.ip in bad:
                raise RuntimeError("down")
            return MagicMock()

        with (
            patch("pynetappfoundry.cli.decorators.Config", return_value=cfg),
            patch("pynetappfoundry.cli.commands.reports.locks.ONTAPAPIClient", side_effect=client),
            patch("pynetappfoundry.cli.commands.reports.locks.QuerySet") as qs,
        ):
            qs.return_value.all.return_value = [_make_lock()] if lock_list is None else lock_list
            if close_error is not None:
                with patch.object(ExcelWorkbook, "close", side_effect=close_error):
                    return CliRunner().invoke(locks, args, obj={})
            return CliRunner().invoke(locks, args, obj={})

    @staticmethod
    def _stable(text: str, out_dir: Path) -> str:
        import re

        # The console wraps a long path, so join the lines before looking for it.
        text = text.replace("\n", "").replace(str(out_dir), "D")
        return re.sub(r"locks_[0-9_-]+\.xlsx", "locks_TS.xlsx", text)

    def test_partial_failure_is_accepted_with_same_stdout(self, tmp_path: Path) -> None:
        clusters = {"good": {"ip": "1.1.1.1"}, "bad": {"ip": "2.2.2.2"}}
        a, b = tmp_path / "a", tmp_path / "b"
        without = self._run(a, clusters, {"2.2.2.2"}, ["--all"])
        with_flag = self._run(b, clusters, {"2.2.2.2"}, ["--all", "--allow-partial"])
        assert without.exit_code == 1
        assert with_flag.exit_code == 0, with_flag.output
        assert self._stable(without.stdout, a) == self._stable(with_flag.stdout, b)
        assert "Accepted with --allow-partial" in with_flag.stderr
        assert "bad" in with_flag.stderr

    def test_all_failed_still_exits_one(self, tmp_path: Path) -> None:
        clusters = {"a": {"ip": "1.1.1.1"}, "b": {"ip": "2.2.2.2"}}
        result = self._run(tmp_path, clusters, {"1.1.1.1", "2.2.2.2"}, ["--all", "--allow-partial"])
        assert_cli_exit(result, 1, "could not read any cluster")
        assert "Accepted" not in result.output

    def test_dropped_row_on_single_readable_cluster_is_accepted(self, tmp_path: Path) -> None:
        result = self._run(
            tmp_path,
            {"c1": {"ip": "1.1.1.1"}},
            set(),
            ["--all", "--allow-partial"],
            lock_list=[_make_lock(), _make_lock(type_="mystery")],
        )
        assert result.exit_code == 0, result.output
        assert "Accepted with --allow-partial" in result.stderr
        assert "1 lock row(s)" in result.stderr

    def test_failed_workbook_close_exits_one(self, tmp_path: Path) -> None:
        clusters = {"good": {"ip": "1.1.1.1"}, "bad": {"ip": "2.2.2.2"}}
        result = self._run(
            tmp_path,
            clusters,
            {"2.2.2.2"},
            ["--all", "--allow-partial"],
            close_error=OSError("disk full"),
        )
        assert result.exit_code == 1, result.output
        assert "Accepted" not in result.output
