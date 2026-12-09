"""Tests for the deprecated ``nf cache query|check|compliance`` aliases."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.main import nf

COMMANDS = ["query", "check", "compliance"]


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    path = tmp_path / "config"
    path.mkdir()
    (path / "settings.toml").write_text('[ontapapi]\n[ontapapi.general]\nbase_api_path = "/api"\n')
    return path


class TestDeprecatedAliases:
    def test_hidden_from_cache_help_listed_in_data_help(self, runner: CliRunner) -> None:
        cache_help = runner.invoke(nf, ["cache", "--help"]).output
        data_help = runner.invoke(nf, ["data", "--help"]).output
        for cmd in COMMANDS:
            assert f"\n  {cmd} " not in cache_help
            assert f"\n  {cmd} " in data_help

    @pytest.mark.parametrize("cmd", COMMANDS)
    def test_alias_help_mentions_new_path(self, runner: CliRunner, cmd: str) -> None:
        result = runner.invoke(nf, ["cache", cmd, "--help"])
        assert result.exit_code == 0
        assert f"Deprecated: use 'nf data {cmd}'." in result.output

    @pytest.mark.parametrize("cmd", COMMANDS)
    def test_alias_matches_new_command_and_warns_on_stderr(
        self, runner: CliRunner, config_dir: Path, cmd: str
    ) -> None:
        base = ["-c", str(config_dir)]
        new = runner.invoke(nf, [*base, "data", cmd, "--all", "--json"])
        old = runner.invoke(nf, [*base, "cache", cmd, "--all", "--json"])
        assert old.exit_code == new.exit_code
        assert old.stdout == new.stdout
        assert f"'nf cache {cmd}' is deprecated" in old.stderr
        assert f"'nf data {cmd}'" in old.stderr
        assert "deprecated" not in new.stderr

    def test_check_live_where_still_mutually_exclusive(
        self, runner: CliRunner, config_dir: Path
    ) -> None:
        result = runner.invoke(
            nf,
            [
                "-c",
                str(config_dir),
                "cache",
                "check",
                "c1",
                "nodes",
                "--live",
                "-w",
                "state = 'up'",
            ],
        )
        assert result.exit_code == 2
        assert "--live and --where cannot be used together" in result.output
