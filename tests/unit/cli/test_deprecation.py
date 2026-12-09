"""Tests for the deprecated CLI alias helper."""

from __future__ import annotations

import click
from click.testing import CliRunner

from pynetappfoundry.cli.deprecation import DeprecatedAlias, deprecated_alias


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
