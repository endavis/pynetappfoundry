"""Deprecated CLI command aliases."""

from __future__ import annotations

from typing import Any

import click


def _warn(old_path: str, new_path: str) -> None:
    """Print the deprecation warning on stderr, keeping stdout clean for --json/--csv."""
    click.echo(f"Warning: '{old_path}' is deprecated; use '{new_path}' instead.", err=True)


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
        _warn(self.old_path, self.new_path)
        return super().invoke(ctx)


class DeprecatedGroupAlias(click.Group):
    """Hidden copy of a group that shares its subcommands and warns once on stderr."""

    def __init__(self, command: click.Group, old_path: str, new_path: str) -> None:
        """Copy *command*'s definition; the subcommands dict is shared, not copied."""
        super().__init__(
            name=command.name,
            commands=command.commands,
            params=list(command.params),
            callback=command.callback,
            epilog=command.epilog,
            context_settings=dict(command.context_settings),
            no_args_is_help=command.no_args_is_help,
            invoke_without_command=command.invoke_without_command,
            chain=command.chain,
            subcommand_metavar=command.subcommand_metavar,
            result_callback=command._result_callback,
            options_metavar=command.options_metavar,
            hidden=True,
            help=f"Deprecated: use '{new_path}'.\n\n{command.help or ''}",
        )
        self.old_path = old_path
        self.new_path = new_path

    def invoke(self, ctx: click.Context) -> Any:
        """Warn once on stderr, then run the group and its subcommand."""
        _warn(self.old_path, self.new_path)
        return super().invoke(ctx)


def deprecated_alias(command: click.Command, old_path: str, new_path: str) -> click.Command:
    """Return a hidden, deprecated alias of *command*."""
    if isinstance(command, click.Group):
        return DeprecatedGroupAlias(command, old_path, new_path)
    return DeprecatedAlias(command, old_path, new_path)
