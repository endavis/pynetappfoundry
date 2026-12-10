"""Tests that ``nf cache query|check|compliance`` were removed in favour of ``nf data``."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.main import nf

COMMANDS = ["query", "check", "compliance"]
DATA_COMMANDS = ["query", "find", "compliance"]


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


class TestRemovedDataAliases:
    @pytest.mark.parametrize("cmd", COMMANDS)
    def test_cache_alias_is_gone(self, runner: CliRunner, cmd: str) -> None:
        result = runner.invoke(nf, ["cache", cmd, "--help"])
        assert result.exit_code == 2
        assert "No such command" in result.output

    @pytest.mark.parametrize("cmd", DATA_COMMANDS)
    def test_data_command_still_available(self, runner: CliRunner, cmd: str) -> None:
        result = runner.invoke(nf, ["data", cmd, "--help"])
        assert result.exit_code == 0

    def test_not_listed_in_cache_help(self, runner: CliRunner) -> None:
        cache_help = runner.invoke(nf, ["cache", "--help"]).output
        for cmd in COMMANDS:
            assert f"\n  {cmd} " not in cache_help
