"""Tests for nf cluster exec."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from click.testing import CliRunner
from rich.errors import MarkupError

from pynetappfoundry.cli.commands.cluster.exec import exec_command
from pynetappfoundry.cli.main import nf
from pynetappfoundry.clients.ontap.cli import CommandResult
from tests.unit.cli._assertions import assert_cli_exit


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
        cli_cls.return_value.run_command_with_stderr.side_effect = RuntimeError("unreachable")

        result = CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        assert_cli_exit(result, 1, "unreachable")

    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_success_exits_zero(self, mock_config_cls: MagicMock, cli_cls: MagicMock) -> None:
        mock_config_cls.return_value = _cfg()
        cli_cls.return_value.run_command_with_stderr.return_value = CommandResult(["line"], [])

        result = CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        assert result.exit_code == 0, result.output


def _cfg_multi() -> MagicMock:
    cfg = MagicMock()
    clusters = {
        "c1": {"ip": "1.1.1.1"},
        "c2": {"ip": "2.2.2.2"},
        "c3": {"ip": "3.3.3.3"},
    }
    cfg.get_clusters.return_value = clusters
    cfg.get_user.return_value = ("admin", "pw")
    cfg.get_trust_store.return_value = "TRUST"
    return cfg


class TestClusterExecArguments:
    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_cluster_selection_and_client_arguments(
        self, mock_config_cls: MagicMock, cli_cls: MagicMock
    ) -> None:
        cfg = _cfg_multi()
        mock_config_cls.return_value = cfg
        cli_cls.return_value.run_command_with_stderr.return_value = CommandResult(["line"], [])

        result = CliRunner().invoke(exec_command, ["-C", "c2", "-C", "c3", "vol show"], obj={})

        assert result.exit_code == 0, result.output
        assert [c.kwargs for c in cli_cls.call_args_list] == [
            {
                "name": n,
                "host_or_ip": ip,
                "username": "admin",
                "password": "pw",
                "trust_store": "TRUST",
            }
            for n, ip in (("c2", "2.2.2.2"), ("c3", "3.3.3.3"))
        ]
        assert [c.args for c in cfg.get_user.call_args_list] == [
            ("clusters", "c2"),
            ("clusters", "c3"),
        ]
        cli_cls.return_value.run_command_with_stderr.assert_called_with("vol show")
        assert cli_cls.return_value.run_command_with_stderr.call_count == 2
        assert "Running command on c1" not in result.output


class TestClusterExecIsolation:
    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_missing_credentials_fail_only_that_cluster(
        self, mock_config_cls: MagicMock, cli_cls: MagicMock
    ) -> None:
        cfg = _cfg_multi()

        def get_user(_kind: str, name: str) -> tuple[str, str]:
            if name == "c2":
                raise KeyError("no credentials for c2")
            return ("admin", "pw")

        cfg.get_user.side_effect = get_user
        mock_config_cls.return_value = cfg
        cli_cls.return_value.run_command_with_stderr.return_value = CommandResult(["line"], [])

        result = CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        assert_cli_exit(result, 1)
        assert cli_cls.return_value.run_command_with_stderr.call_count == 2
        assert "Command failed on 1 cluster(s): c2" in result.output
        assert "Succeeded on 2 cluster(s): c1, c3" in result.output

    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_disconnect_runs_when_command_raises(
        self, mock_config_cls: MagicMock, cli_cls: MagicMock
    ) -> None:
        mock_config_cls.return_value = _cfg()
        cli_cls.return_value.run_command_with_stderr.side_effect = RuntimeError("boom")

        result = CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        assert_cli_exit(result, 1)
        cli_cls.return_value.disconnect.assert_called_once_with()
        assert "Succeeded on 0 cluster(s): none" in result.output

    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_disconnect_runs_on_success(
        self, mock_config_cls: MagicMock, cli_cls: MagicMock
    ) -> None:
        mock_config_cls.return_value = _cfg()
        cli_cls.return_value.run_command_with_stderr.return_value = CommandResult(["x"], [])

        CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        cli_cls.return_value.disconnect.assert_called_once_with()


class TestClusterExecStderr:
    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_stderr_shown_per_cluster_and_escaped_on_success(
        self, mock_config_cls: MagicMock, cli_cls: MagicMock
    ) -> None:
        mock_config_cls.return_value = _cfg()
        cli_cls.return_value.run_command_with_stderr.return_value = CommandResult(
            ["line"], ["careful [/x] here"]
        )

        result = CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        assert result.exit_code == 0, result.output
        assert "stderr: careful [/x] here" in result.output


class TestClusterExecMarkupEscaping:
    """Remote output and exception text with markup-like content must not crash."""

    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_output_line_with_closing_tag(
        self, mock_config_cls: MagicMock, cli_cls: MagicMock
    ) -> None:
        mock_config_cls.return_value = _cfg()
        cli_cls.return_value.run_command_with_stderr.return_value = CommandResult(
            ["foo [/x] bar"], []
        )

        result = CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        assert result.exit_code == 0, result.output
        assert "foo [/x] bar" in result.output

    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_exception_text_with_closing_tag(
        self, mock_config_cls: MagicMock, cli_cls: MagicMock
    ) -> None:
        mock_config_cls.return_value = _cfg()
        cli_cls.return_value.run_command_with_stderr.side_effect = RuntimeError("bad [/x]")

        result = CliRunner().invoke(exec_command, ["--all", "vol show"], obj={})

        assert_cli_exit(result, 1, "bad [/x]")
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
        cli_cls.return_value.run_command_with_stderr.return_value = CommandResult(["line"], [])

        result = CliRunner().invoke(nf, ["cluster", "exec", "--all", "vol show"])

        assert result.exit_code == 0, result.output
        mock_setup.assert_called_once_with("cluster_exec")


class TestClusterExecHasNoAllowPartial:
    """``cluster exec`` may change a cluster, so it never accepts a partial result (#1461)."""

    @patch("pynetappfoundry.cli.commands.cluster.exec.ONTAPCLI")
    @patch("pynetappfoundry.cli.decorators.Config")
    def test_option_is_rejected_and_nothing_runs(
        self, mock_config_cls: MagicMock, cli_cls: MagicMock
    ) -> None:
        mock_config_cls.return_value = _cfg()

        result = CliRunner().invoke(exec_command, ["--all", "--allow-partial", "vol show"], obj={})

        assert_cli_exit(result, 2, "No such option")
        cli_cls.return_value.run_command_with_stderr.assert_not_called()
