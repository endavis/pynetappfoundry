"""Main CLI entry point for pynetappfoundry."""

from __future__ import annotations

import logging
from typing import Any

import click
lazy from rich.markup import escape

from pynetappfoundry._version import __version__
from pynetappfoundry.cli.commands.cache import cache
from pynetappfoundry.cli.commands.cifs import cifs
from pynetappfoundry.cli.commands.cluster import cluster
from pynetappfoundry.cli.commands.config import config
from pynetappfoundry.cli.commands.data import data
from pynetappfoundry.cli.commands.doctor import doctor
from pynetappfoundry.cli.commands.events import events
from pynetappfoundry.cli.commands.licenses import licenses
from pynetappfoundry.cli.commands.metrics import metrics
from pynetappfoundry.cli.commands.reports import reports
from pynetappfoundry.cli.commands.utils import utils
lazy from pynetappfoundry.cli.errors import CliError
lazy from pynetappfoundry.cli.utils import (
    console,
    is_debug_mode,
    message_console,
    print_error,
    print_exception,
)
lazy from pynetappfoundry.clients.digitaladvisor.auth import (
    clear_persist_failures,
    take_persist_failures,
)
lazy from pynetappfoundry.db.base import SchemaUpgradeError

_SET_REFRESH_COMMAND = "nf config set-credential --setting digitaladvisorapi.refresh_token"


def _persist_failure_hints() -> list[str]:
    """Rich-markup next steps after a failed Digital Advisor token write-back."""
    return [
        "[yellow]The stored refresh token may now be stale: the service may no longer accept "
        "the old one, so the next run can fail.[/yellow]",
        "Fix the write error (for example the file's permissions), or log in to the Digital "
        "Advisor portal and store a new refresh token with:",
        f"  [bold]{escape(_SET_REFRESH_COMMAND)}[/bold]",
    ]


def _persist_failure_message(failures: list[str]) -> str:
    """One message for every recorded write-back failure (messages hold no token values)."""
    unique = list(dict.fromkeys(failures))
    return "Digital Advisor tokens were refreshed but not saved: " + "; ".join(unique)


class NfGroup(click.Group):
    """Click group that turns unexpected exceptions into a clean exit code 1."""

    def invoke(self, ctx: click.Context) -> Any:
        """Invoke the command, handling unexpected exceptions at the top level.

        Click's own control-flow exceptions (usage errors, ``Abort``, ``Exit``)
        and ``EOFError`` are re-raised so click handles them as usual.

        A Digital Advisor token write-back failure during the command is reported
        after the command's own output, and makes a command that would have
        succeeded exit 1.
        """
        clear_persist_failures()
        try:
            result = self._invoke_handled(ctx)
        except click.exceptions.Exit as e:
            failures = take_persist_failures()
            if not failures:
                raise
            self._print_persist_failure(failures)
            raise click.exceptions.Exit(e.exit_code or 1) from e
        except BaseException:
            failures = take_persist_failures()
            if failures:
                self._print_persist_failure(failures)
            raise
        failures = take_persist_failures()
        if failures:
            raise CliError(_persist_failure_message(failures), hints=_persist_failure_hints())
        return result

    @staticmethod
    def _print_persist_failure(failures: list[str]) -> None:
        """Print the write-back failure and its next steps on the message console."""
        print_error(_persist_failure_message(failures))
        for hint in _persist_failure_hints():
            message_console().print(hint)

    def _invoke_handled(self, ctx: click.Context) -> Any:
        try:
            return super().invoke(ctx)
        except click.ClickException, click.exceptions.Abort, click.exceptions.Exit, EOFError:
            raise
        except SchemaUpgradeError as e:
            hints = [escape(e.hint)] if e.hint else []
            raise CliError(str(e), hints=hints, exc=e) from e
        except Exception as e:
            print_exception(f"Unexpected error: {e}", e)
            if not is_debug_mode():
                console.print("[dim]Re-run with --debug for the full traceback.[/dim]")
            ctx.exit(1)


@click.group(cls=NfGroup, context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(version=__version__)
@click.option(
    "--config-dir",
    "-c",
    type=click.Path(),
    default="config",
    envvar="NF_CONFIG_DIR",
    help="Configuration directory path. Can also be set via NF_CONFIG_DIR env var.",
)
@click.option(
    "--output-dir",
    "-o",
    type=click.Path(),
    default="",
    envvar="NF_OUTPUT_DIR",
    help="Output directory path. Can also be set via NF_OUTPUT_DIR env var.",
)
@click.option(
    "--debug/--no-debug",
    default=False,
    envvar="NF_DEBUG",
    help="Enable debug logging. Can also be set via NF_DEBUG env var (1/true).",
)
@click.pass_context
def nf(ctx: click.Context, config_dir: str, output_dir: str, debug: bool) -> None:
    """NetApp Foundry - ONTAP administration tools.

    A CLI for managing NetApp ONTAP clusters, including license management,
    space reporting, event tracking, and more.
    """
    # Configure logging - CLI uses Rich for console output, so logging goes to file only
    # Set root logger to WARNING to suppress library noise
    # Add NullHandler to prevent "no handler found" warnings
    logging.getLogger().setLevel(logging.WARNING)
    logging.getLogger().addHandler(logging.NullHandler())

    # Enable DEBUG for pynetappfoundry loggers when debug mode is on
    if debug:
        logging.getLogger("pynetappfoundry").setLevel(logging.DEBUG)

    ctx.ensure_object(dict)
    ctx.obj["config_dir"] = config_dir
    ctx.obj["output_dir"] = output_dir
    ctx.obj["debug"] = debug


# Explicit registration (infrafoundry pattern)
nf.add_command(cache)
nf.add_command(cifs)
nf.add_command(cluster)
nf.add_command(config)
nf.add_command(data)
nf.add_command(doctor)
nf.add_command(events)
nf.add_command(licenses)
nf.add_command(metrics)
nf.add_command(reports)
nf.add_command(utils)


if __name__ == "__main__":
    nf()
