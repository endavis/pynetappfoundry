"""Tests that the old ``nf cache refresh|status|...`` paths are gone."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.main import nf

COMMANDS = ["refresh", "status", "clear", "show", "inspect", "history"]


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def _listed(help_text: str) -> set[str]:
    """Return the command names under the ``Commands:`` heading of a help page."""
    section = help_text.split("Commands:", 1)[1]
    return {line.split()[0] for line in section.splitlines() if line.strip()}


class TestHelp:
    def test_cache_root_lists_only_source_groups(self, runner: CliRunner) -> None:
        result = runner.invoke(nf, ["cache", "--help"])
        assert _listed(result.output) == {"aiqum", "cluster", "occm", "schema"}

    def test_cluster_lists_six_commands(self, runner: CliRunner) -> None:
        result = runner.invoke(nf, ["cache", "cluster", "--help"])
        assert _listed(result.output) == set(COMMANDS)


@pytest.mark.parametrize("cmd", COMMANDS)
def test_removed_name_is_unknown(runner: CliRunner, cmd: str) -> None:
    result = runner.invoke(nf, ["cache", cmd])
    assert result.exit_code == 2
    assert "No such command" in result.output


@pytest.mark.parametrize(
    "args",
    [["refresh", "--all"], ["history", "list"], ["inspect", "c1", "v1"]],
)
def test_removed_argument_forms_fail(runner: CliRunner, args: list[str]) -> None:
    result = runner.invoke(nf, ["cache", *args])
    assert result.exit_code == 2
    assert "No such command" in result.output
