"""Tests for the deprecated ``nf cache refresh|status|...`` aliases of ``nf cache cluster``."""

from __future__ import annotations

from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.main import nf

COMMANDS = ["refresh", "status", "clear", "show", "inspect", "history"]


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture(autouse=True)
def _isolated_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    path = tmp_path / "config"
    path.mkdir()
    (path / "settings.toml").write_text('[ontapapi]\n[ontapapi.general]\nbase_api_path = "/api"\n')
    return path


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
    def test_alias_help_mentions_new_path(self, runner: CliRunner, cmd: str) -> None:
        result = runner.invoke(nf, ["cache", cmd, "--help"])
        assert result.exit_code == 0
        assert f"Deprecated: use 'nf cache cluster {cmd}'." in result.output


@pytest.mark.parametrize(
    ("args", "exit_code"),
    [
        (["refresh", "--all"], 0),
        (["refresh"], 1),
        (["status"], 0),
        (["clear"], 1),
        (["show"], 0),
        (["inspect", "c1", "v1"], 1),
        (["history", "list"], 0),
    ],
)
def test_alias_matches_new_path_and_warns_on_stderr(
    runner: CliRunner, config_dir: Path, args: list[str], exit_code: int
) -> None:
    base = ["-c", str(config_dir)]
    new = runner.invoke(nf, [*base, "cache", "cluster", *args])
    old = runner.invoke(nf, [*base, "cache", *args])
    assert new.exit_code == exit_code
    assert old.exit_code == new.exit_code
    assert old.stdout == new.stdout
    assert old.stderr.count("is deprecated") == 1
    assert f"'nf cache {args[0]}' is deprecated" in old.stderr
    assert f"'nf cache cluster {args[0]}'" in old.stderr
    assert "deprecated" not in new.stderr


def _command(path: list[str]) -> click.Command:
    cmd: click.Command = nf
    for name in path:
        assert isinstance(cmd, click.Group)
        found = cmd.commands[name]
        cmd = found
    return cmd


def test_refresh_alias_has_same_params() -> None:
    old = _command(["cache", "refresh"])
    new = _command(["cache", "cluster", "refresh"])
    assert old.params == new.params
    flags = {opt for p in old.params if isinstance(p, click.Option) for opt in p.opts}
    assert {"--all", "-a", "--filter", "-f", "--parallel-clusters"} <= flags


def test_history_alias_shares_subcommands() -> None:
    old = _command(["cache", "history"])
    new = _command(["cache", "cluster", "history"])
    assert isinstance(old, click.Group)
    assert isinstance(new, click.Group)
    assert old.commands is new.commands
