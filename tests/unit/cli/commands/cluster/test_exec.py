"""Tests for nf cluster exec."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from click.testing import CliRunner
from rich.errors import MarkupError

from pynetappfoundry.cli.commands.cluster.exec import exec_command
from pynetappfoundry.cli.main import nf


def _cfg() -> MagicMock:
    cfg = MagicMock()
    cfg.get_clusters.return_value = {"c1": {"ip": "1.1.1.1"}}
    cfg.get_user.return_value = ("admin", "pw")
    return cfg


class TestClusterExecExitCode:
    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_failure_exits_nonzero(self, mock_config_cls: MagicMock, cli_cls: MagicMock) -> None:
        mock_config_cls.return_value = _cfg()
        cli_cls.return_value.run_command.side_effect = RuntimeError("unreachable")

        result = CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        assert result.exit_code != 0
        assert "unreachable" in result.output

    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_success_exits_zero(self, mock_config_cls: MagicMock, cli_cls: MagicMock) -> None:
        mock_config_cls.return_value = _cfg()
        cli_cls.return_value.run_command.return_value = ["line"]

        result = CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        assert result.exit_code == 0, result.output


class TestClusterExecMarkupEscaping:
    """Remote output and exception text with markup-like content must not crash."""

    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_output_line_with_closing_tag(
        self, mock_config_cls: MagicMock, cli_cls: MagicMock
    ) -> None:
        mock_config_cls.return_value = _cfg()
        cli_cls.return_value.run_command.return_value = ["foo [/x] bar"]

        result = CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        assert result.exit_code == 0, result.output
        assert "foo [/x] bar" in result.output

    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_exception_text_with_closing_tag(
        self, mock_config_cls: MagicMock, cli_cls: MagicMock
    ) -> None:
        mock_config_cls.return_value = _cfg()
        cli_cls.return_value.run_command.side_effect = RuntimeError("bad [/x]")

        result = CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        assert result.exit_code != 0
        assert "bad [/x]" in result.output
        assert not isinstance(result.exception, MarkupError)


class TestClusterGroup:
    def test_cluster_help_lists_exec_and_points_to_cache(self) -> None:
        result = CliRunner().invoke(nf, ["cluster", "--help"])
        assert result.exit_code == 0
        assert "exec" in result.output
        assert "nf cache cluster" in result.output

    def test_utils_help_lists_only_sqlite_to_excel(self) -> None:
        result = CliRunner().invoke(nf, ["utils", "--help"])
        assert result.exit_code == 0
        assert "sqlite-to-excel" in result.output
        assert "run-cmd" not in result.output

    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.setup_logger")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_log_name_is_cluster_exec(
        self, mock_config_cls: MagicMock, mock_setup: MagicMock, cli_cls: MagicMock
    ) -> None:
        mock_config_cls.return_value = _cfg()
        cli_cls.return_value.run_command.return_value = ["line"]

        result = CliRunner().invoke(nf, ["cluster", "exec", "--all", "vol show"])

        assert result.exit_code == 0, result.output
        mock_setup.assert_called_once_with("cluster_exec")
