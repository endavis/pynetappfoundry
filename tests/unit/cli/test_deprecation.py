"""Tests for the deprecated CLI alias helper."""

from __future__ import annotations

import click
from click.testing import CliRunner

from pynetappfoundry.cli.deprecation import DeprecatedAlias, DeprecatedGroupAlias, deprecated_alias


@click.command(name="thing")
@click.option("--n", default=1, type=int)
@click.pass_context
def _thing(ctx: click.Context, n: int) -> None:
    """Do the thing."""
    click.echo(f"out {n}")
    if n == 3:
        ctx.exit(3)


def _make_group() -> click.Group:
    @click.group()
    def grp() -> None:
        pass

    grp.add_command(deprecated_alias(_thing, "grp thing", "new thing"))
    return grp


def test_alias_is_hidden_and_copies_definition() -> None:
    alias = deprecated_alias(_thing, "grp thing", "new thing")
    assert isinstance(alias, DeprecatedAlias)
    assert alias.hidden is True
    assert alias.name == "thing"
    assert alias.params == _thing.params
    assert alias.callback is _thing.callback


def test_help_starts_with_deprecated_notice() -> None:
    alias = deprecated_alias(_thing, "grp thing", "new thing")
    assert alias.help is not None
    assert alias.help.startswith("Deprecated: use 'new thing'.")
    assert "Do the thing." in alias.help


def test_warning_on_stderr_only() -> None:
    result = CliRunner().invoke(_make_group(), ["thing", "--n", "2"])
    assert result.exit_code == 0
    assert result.stdout == "out 2\n"
    assert "'grp thing' is deprecated" in result.stderr
    assert "'new thing'" in result.stderr


def test_exit_code_passes_through() -> None:
    result = CliRunner().invoke(_make_group(), ["thing", "--n", "3"])
    assert result.exit_code == 3
    assert result.stdout == "out 3\n"


def test_alias_hidden_from_group_help() -> None:
    result = CliRunner().invoke(_make_group(), ["--help"])
    assert "thing" not in result.output


@click.group(name="sub")
def _sub_group() -> None:
    """Sub group help."""


@_sub_group.command(name="ok")
def _sub_ok() -> None:
    """Succeed."""
    click.echo("ok out")


@_sub_group.command(name="fail")
@click.pass_context
def _sub_fail(ctx: click.Context) -> None:
    """Fail."""
    ctx.exit(4)


def _make_root() -> click.Group:
    @click.group()
    def root() -> None:
        pass

    root.add_command(_sub_group)
    root.add_command(deprecated_alias(_sub_group, "root sub", "root new sub"), name="old")
    return root


def test_group_alias_copies_definition_and_shares_subcommands() -> None:
    alias = deprecated_alias(_sub_group, "root sub", "root new sub")
    assert isinstance(alias, DeprecatedGroupAlias)
    assert alias.hidden is True
    assert alias.commands is _sub_group.commands
    assert alias.callback is _sub_group.callback
    assert alias.params == _sub_group.params
    assert alias.help is not None
    assert alias.help.startswith("Deprecated: use 'root new sub'.")


def test_group_alias_subcommand_warns_once_and_keeps_stdout() -> None:
    result = CliRunner().invoke(_make_root(), ["old", "ok"])
    assert result.exit_code == 0
    assert result.stdout == "ok out\n"
    assert result.stderr.count("is deprecated") == 1
    assert "'root sub'" in result.stderr


def test_group_alias_passes_exit_code_through() -> None:
    result = CliRunner().invoke(_make_root(), ["old", "fail"])
    assert result.exit_code == 4
    assert result.stderr.count("is deprecated") == 1


def test_group_alias_no_args_matches_group_without_warning() -> None:
    root = _make_root()
    runner = CliRunner()
    old = runner.invoke(root, ["old"])
    new = runner.invoke(root, ["sub"])
    assert old.exit_code == new.exit_code
    assert "Succeed." in old.output
    assert "is deprecated" not in old.output


def test_group_alias_help_does_not_warn_and_is_hidden() -> None:
    root = _make_root()
    runner = CliRunner()
    result = runner.invoke(root, ["old", "--help"])
    assert result.exit_code == 0
    assert "is deprecated" not in result.output
    assert "old" not in runner.invoke(root, ["--help"]).stdout.split("Commands:")[1]
