"""Deprecated CLI command aliases."""

from __future__ import annotations

from typing import Any

import click


class DeprecatedAlias(click.Command):
    """Hidden copy of a command that warns on stderr, then runs the target's callback."""

    def __init__(self, command: click.Command, old_path: str, new_path: str) -> None:
        """Copy *command*'s definition, hidden and with a deprecation help prefix."""
        super().__init__(
            name=command.name,
            params=list(command.params),
            callback=command.callback,
            epilog=command.epilog,
            context_settings=dict(command.context_settings),
            no_args_is_help=command.no_args_is_help,
            options_metavar=command.options_metavar,
            hidden=True,
            help=f"Deprecated: use '{new_path}'.\n\n{command.help or ''}",
        )
        self.old_path = old_path
        self.new_path = new_path

    def invoke(self, ctx: click.Context) -> Any:
        """Warn on stderr (stdout stays clean for --json/--csv), then run the command."""
        click.echo(
            f"Warning: '{self.old_path}' is deprecated; use '{self.new_path}' instead.",
            err=True,
        )
        return super().invoke(ctx)


def deprecated_alias(command: click.Command, old_path: str, new_path: str) -> click.Command:
    """Return a hidden, deprecated alias of *command*."""
    return DeprecatedAlias(command, old_path, new_path)
