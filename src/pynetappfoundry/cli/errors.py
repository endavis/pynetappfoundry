"""Command error type with a single exit convention.

See ADR-0022 (``docs/decisions/0022-one-cli-error-exit-convention-raise-clierror.md``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import IO, Any

import click

from pynetappfoundry.cli.utils import (
    is_debug_mode,
    message_console,
    messages_to_stderr,
    print_error,
    print_exception,
)


class CliError(click.ClickException):
    """A command error that exits with ``exit_code`` and prints a red message.

    Unlike a plain ``ClickException`` the message goes to stdout through the
    shared console, in red, exactly like ``print_error``. In a machine-mode run
    (``--format json|csv`` or ``--output``) it goes to stderr instead, so stdout
    stays parseable; see ADR-0043. Optional ``hints``
    are printed after the message as Rich markup lines. With ``exc`` the
    traceback is logged, and printed when ``--debug`` was active.

    Args:
        message: Error text (printed escaped).
        exit_code: Process exit code (1 by default, 2 for grep-style commands).
        hints: Extra Rich-markup lines printed after the message.
        exc: Underlying exception to log (and show in debug mode).
    """

    def __init__(
        self,
        message: str,
        exit_code: int = 1,
        *,
        hints: Sequence[str] = (),
        exc: BaseException | None = None,
    ) -> None:
        super().__init__(message)
        # click types exit_code as ClassVar[int]; click itself reads it per instance.
        self.exit_code = exit_code  # type: ignore[misc]
        self.hints: tuple[str, ...] = tuple(hints)
        self.exc = exc
        # click calls show() after the context is popped, so capture debug now.
        self.debug = is_debug_mode()
        # Same for the stream: machine mode is read from the live context.
        self.stderr = messages_to_stderr()

    def show(self, file: IO[Any] | None = None) -> None:
        """Print the message and hints to the shared console (``file`` is ignored)."""
        if self.exc is not None:
            print_exception(self.message, self.exc, debug=self.debug, stderr=self.stderr)
        else:
            print_error(self.message, stderr=self.stderr)
        for hint in self.hints:
            message_console(self.stderr).print(hint)


def incomplete_error(what: str, failed: Sequence[str], *, total: int | None = None) -> CliError:
    """Build the error for a multi-cluster run in which some clusters could not be read.

    ADR-0022 partial-failure rule: the caller writes the output for the clusters that
    worked, then raises this error so the exit code is 1.

    Args:
        what: The result that is incomplete, e.g. ``"Space usage report"``.
        failed: Names of the clusters that could not be read.
        total: Number of clusters attempted. When every one failed the message says
            so instead of "incomplete".
    """
    names = ", ".join(failed)
    if total is not None and len(failed) >= total:
        return CliError(f"{what} failed: could not read any cluster: {names}")
    return CliError(f"{what} incomplete: could not read {len(failed)} cluster(s): {names}")


def raise_if_incomplete(what: str, failed: Sequence[str], *, total: int | None = None) -> None:
    """Raise ``incomplete_error`` when *failed* is not empty."""
    if failed:
        raise incomplete_error(what, failed, total=total)
