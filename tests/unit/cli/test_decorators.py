"""Tests for CLI decorators."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import click
import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.options import cluster_selector
from pynetappfoundry.core.config import Config


class TestWithConfigScriptName:
    """Tests for script_name derivation from command path."""

    def _make_cli(self) -> click.Group:
        """Build a test CLI with nested commands."""

        @click.group()
        @click.pass_context
        def nf(ctx: click.Context) -> None:
            ctx.ensure_object(dict)
            ctx.obj["config_dir"] = "config"
            ctx.obj["output_dir"] = ""
            ctx.obj["debug"] = False

        @nf.group()
        def licenses() -> None:
            pass

        @licenses.command()
        @cluster_selector()
        @with_config("test failed")
        def get(config: Config, clusters: object) -> None:
            # Echo the script_name so we can verify it
            click.echo(config.script_name)

        @nf.group()
        def events() -> None:
            pass

        @events.command()
        @cluster_selector()
        @with_config("test failed")
        def get2(config: Config, clusters: object) -> None:
            click.echo(config.script_name)

        # Register get2 as "get" in events group
        events.add_command(get2, "get")

        return nf

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_licenses_get_script_name(self, mock_config_cls: MagicMock) -> None:
        """Test that 'nf licenses get' produces script_name 'licenses_get'."""
        mock_config = MagicMock()
        mock_config.script_name = ""
        mock_config_cls.return_value = mock_config
        mock_config_cls.return_value.get_clusters.return_value = {}

        # Capture the script_name passed to Config
        def capture_config(*args: object, **kwargs: object) -> MagicMock:
            mock_config.script_name = kwargs.get("script_name", "")
            mock_config.get_clusters = MagicMock(return_value={})
            return mock_config

        mock_config_cls.side_effect = capture_config

        runner = CliRunner()
        cli = self._make_cli()
        result = runner.invoke(cli, ["licenses", "get", "--all"])

        assert result.exit_code == 2  # no cluster resolves: nothing selected
        assert mock_config.script_name == "licenses_get"

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_events_get_script_name(self, mock_config_cls: MagicMock) -> None:
        """Test that 'nf events get' produces script_name 'events_get'."""
        mock_config = MagicMock()
        mock_config_cls.return_value = mock_config

        def capture_config(*args: object, **kwargs: object) -> MagicMock:
            mock_config.script_name = kwargs.get("script_name", "")
            mock_config.get_clusters = MagicMock(return_value={})
            return mock_config

        mock_config_cls.side_effect = capture_config

        runner = CliRunner()
        cli = self._make_cli()
        result = runner.invoke(cli, ["events", "get", "--all"])

        assert result.exit_code == 2  # no cluster resolves: nothing selected
        assert mock_config.script_name == "events_get"


class TestWithConfigLiveFlag:
    """Tests for the --live flag wiring through with_config."""

    def _make_cli(self) -> click.Group:
        """Build a test CLI with a --live flag on a leaf command."""

        @click.group()
        @click.pass_context
        def nf(ctx: click.Context) -> None:
            ctx.ensure_object(dict)
            ctx.obj["config_dir"] = "config"
            ctx.obj["output_dir"] = ""
            ctx.obj["debug"] = False

        @nf.command()
        @cluster_selector()
        @click.option("--live", "live", is_flag=True, default=False)
        @with_config("test failed")
        def cmd(config: Config, clusters: object) -> None:
            click.echo(f"no_cache={config.no_cache}")

        return nf

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_live_flag_sets_no_cache_true(self, mock_config_cls: MagicMock) -> None:
        """Invoking with --live calls Config(no_cache=True)."""
        captured: dict[str, object] = {}

        def capture_config(*args: object, **kwargs: object) -> MagicMock:
            captured.update(kwargs)
            mock = MagicMock()
            mock.no_cache = kwargs.get("no_cache", False)
            mock.get_clusters = MagicMock(return_value={})
            return mock

        mock_config_cls.side_effect = capture_config

        runner = CliRunner()
        result = runner.invoke(self._make_cli(), ["cmd", "--all", "--live"])

        assert result.exit_code == 2  # no cluster resolves: nothing selected
        assert captured.get("no_cache") is True

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_no_live_flag_defaults_to_false(self, mock_config_cls: MagicMock) -> None:
        """Invoking without --live calls Config(no_cache=False)."""
        captured: dict[str, object] = {}

        def capture_config(*args: object, **kwargs: object) -> MagicMock:
            captured.update(kwargs)
            mock = MagicMock()
            mock.no_cache = kwargs.get("no_cache", False)
            mock.get_clusters = MagicMock(return_value={})
            return mock

        mock_config_cls.side_effect = capture_config

        runner = CliRunner()
        result = runner.invoke(self._make_cli(), ["cmd", "--all"])

        assert result.exit_code == 2  # no cluster resolves: nothing selected
        assert captured.get("no_cache") is False


class TestWithConfigScopeFilter:
    """``-f '{"scope": ...}'`` reaches get_clusters through with_config (#1081)."""

    def test_scope_filter_injects_only_that_scopes_clusters(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        data = '[settings]\ntype = "data"\n\n[clusters.{name}]\nip = "10.0.0.1"\n'
        cfg = tmp_path / "cfg"
        (cfg / "Org1").mkdir(parents=True)
        (cfg / "Org1" / "scope.toml").write_text("")
        (cfg / "Org1" / "c.toml").write_text(data.format(name="in-scope"))
        (cfg / "root.toml").write_text(data.format(name="at-root"))

        @click.command()
        @cluster_selector()
        @with_config("test failed")
        def cmd(config: Config, clusters: dict[str, object]) -> None:
            click.echo(",".join(sorted(clusters)))

        result = CliRunner().invoke(
            cmd, ["--filter", '{"scope": "Org1"}'], obj={"config_dir": "cfg"}
        )
        assert result.exit_code == 0, result.output
        assert result.output.strip() == "in-scope"


class TestWithConfigErrorHandling:
    """with_config reports only config/filter errors as such."""

    @staticmethod
    def _cli(body: object) -> click.Command:
        @click.command()
        @cluster_selector()
        @with_config("test failed")
        def cmd(config: Config, clusters: object) -> None:
            body()  # type: ignore[operator]

        return cmd

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_command_json_error_not_relabelled(self, _cfg: MagicMock) -> None:
        import json

        def body() -> None:
            json.loads("{bad")

        result = CliRunner().invoke(self._cli(body), ["--all"], obj={})
        assert result.exit_code != 0
        assert "Invalid filter JSON" not in result.output

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_command_click_exception_not_double_prefixed(self, _cfg: MagicMock) -> None:
        def body() -> None:
            raise click.ClickException("inner")

        result = CliRunner().invoke(self._cli(body), ["--all"], obj={})
        assert result.exit_code == 1
        assert "Error: inner" in result.output
        assert "test failed" not in result.output

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_non_dict_filter_rejected(self, _cfg: MagicMock) -> None:
        result = CliRunner().invoke(self._cli(lambda: None), ["--filter", "[1]"], obj={})
        assert result.exit_code == 2
        assert "Invalid filter JSON" in result.output

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_invalid_filter_json(self, _cfg: MagicMock) -> None:
        result = CliRunner().invoke(self._cli(lambda: None), ["--filter", "{bad"], obj={})
        assert result.exit_code == 2
        assert "Invalid filter JSON" in result.output


class TestWithConfigSelection:
    """with_config enforces the cluster selection before it builds Config."""

    @staticmethod
    def _cli() -> click.Command:
        @click.command()
        @cluster_selector()
        @with_config("test failed")
        def cmd(config: Config, clusters: dict[str, object]) -> None:
            click.echo(",".join(sorted(clusters)))

        return cmd

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_no_selector_exits_2_before_config_is_built(self, cfg: MagicMock) -> None:
        result = CliRunner().invoke(self._cli(), [], obj={})
        assert result.exit_code == 2
        assert "Select clusters with --cluster/-C, --filter/-f or --all/-a." in result.output
        cfg.assert_not_called()

    @patch("pynetappfoundry.cli.decorators.Config")
    def test_cluster_injects_only_that_cluster(self, cfg: MagicMock) -> None:
        cfg.return_value.get_clusters.return_value = {"known": {}, "other": {}}
        result = CliRunner().invoke(self._cli(), ["-C", "known"], obj={})
        assert result.exit_code == 0, result.output
        assert result.output.strip() == "known"
