"""Command error type with a single exit convention.

See ADR-0022 (``docs/decisions/0022-one-cli-error-exit-convention-raise-clierror.md``).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import IO, TYPE_CHECKING, Any

import click
lazy from rich.markup import escape

lazy from pynetappfoundry.cli.utils import (
    is_debug_mode,
    message_console,
    messages_to_stderr,
    print_error,
    print_exception,
    print_warning,
)

if TYPE_CHECKING:
    # Cache types stay out of the import graph so ``nf --help`` stays fast (#960).
    from pynetappfoundry.cache.completeness import CollectionGap, FetchProblem

#: The run read everything it was asked to and found nothing to report.
EXIT_OK = 0
#: Something failed or is not known to be complete (``matches found`` in find/compliance).
EXIT_FAILED = 1
#: Bad usage, or nothing was selected to run on.
EXIT_USAGE = 2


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
        exit_code: Process exit code (1 by default, 2 for usage errors).
        hints: Extra Rich-markup lines printed after the message.
        exc: Underlying exception to log (and show in debug mode).
        stderr: Force the stream: ``True`` for stderr, ``False`` for stdout, ``None``
            (default) to follow machine mode.
    """

    def __init__(
        self,
        message: str,
        exit_code: int = EXIT_FAILED,
        *,
        hints: Sequence[str] = (),
        exc: BaseException | None = None,
        stderr: bool | None = None,
    ) -> None:
        super().__init__(message)
        # click types exit_code as ClassVar[int]; click itself reads it per instance.
        self.exit_code = exit_code  # type: ignore[misc]
        self.hints: tuple[str, ...] = tuple(hints)
        self.exc = exc
        # click calls show() after the context is popped, so capture debug now.
        self.debug = is_debug_mode()
        # Same for the stream: machine mode is read from the live context.
        self.stderr = messages_to_stderr() if stderr is None else stderr

    def show(self, file: IO[Any] | None = None) -> None:
        """Print the message and hints to the shared console (``file`` is ignored)."""
        if self.exc is not None:
            print_exception(self.message, self.exc, debug=self.debug, stderr=self.stderr)
        else:
            print_error(self.message, stderr=self.stderr)
        for hint in self.hints:
            message_console(self.stderr).print(hint)


def _incomplete_message(what: str, failed: Sequence[str], total: int | None) -> str:
    names = ", ".join(failed)
    if total is not None and len(failed) >= total:
        return f"{what} failed: could not read any cluster: {names}"
    return f"{what} incomplete: could not read {len(failed)} cluster(s): {names}"


def raise_or_accept(error: CliError, *, accept: bool) -> None:
    """Raise *error*, or with *accept* print it as a partial-result note instead.

    The note goes to stderr in yellow and is logged at WARNING. It keeps the message
    and the hint lines (already Rich markup), so the gaps stay visible.
    """
    if not accept:
        raise error
    print_warning(f"Accepted with --allow-partial: {error.message}", stderr=True)
    for hint in error.hints:
        message_console(True).print(f"[yellow]{hint}[/yellow]")


def nothing_selected_error(message: str, *, hints: Sequence[str] = ()) -> CliError:
    """Build the error for a run that was given nothing to run on (exit 2, stderr)."""
    return CliError(message, exit_code=EXIT_USAGE, hints=hints, stderr=True)


def all_failed(failed: Sequence[str], total: int | None) -> bool:
    """Return whether every cluster that was attempted failed.

    ``--allow-partial`` never accepts such a run.  Without a *total* any failure
    counts as a total one.

    Args:
        failed: Names of the clusters that could not be read.
        total: Number of clusters attempted, or ``None`` when it is not known.

    Returns:
        ``True`` when *failed* is not empty and covers every attempted cluster.
    """
    return bool(failed) and (total is None or len(failed) >= total)


def finish_run(
    what: str,
    *,
    failed: Sequence[str] = (),
    incomplete: Sequence[str | FetchProblem | CollectionGap] = (),
    total: int | None = None,
    matched: int | bool | None = None,
    allow_partial: bool = False,
) -> None:
    """End a command with the one exit rule (ADR-0022, #1353).

    The caller writes whatever output it has first.  Then this returns for a
    complete run, or raises so the exit code says what happened.  Failures and
    gaps are named on stderr in every output format, so JSON and CSV on stdout
    still parse.

    Without *matched*: complete exits 0, anything failed or incomplete exits 1.
    With *matched* (``data find``, ``data compliance``, where 1 means "matches
    found"): complete exits 0, or 1 when something matched; failed or incomplete
    exits 2, and 2 wins over 1.

    Args:
        what: The result, e.g. ``"Space usage report"``.
        failed: Names of the clusters that could not be read.
        incomplete: What is not known to be complete: text, or items with
            ``describe()`` (``FetchProblem``, ``CollectionGap``).
        total: Number of clusters attempted; when every one failed the message
            says so instead of "incomplete".
        matched: Count (or flag) of matches for a grep-style command, or ``None``.
        allow_partial: Accept a partial result (``--allow-partial``): the gaps are
            still named on stderr, but the exit code follows the complete-run rule.
            A run in which every cluster failed (or *failed* is given without
            *total*) is never accepted.
    """
    lines = [i if isinstance(i, str) else i.describe() for i in incomplete]
    if failed or lines:
        if failed:
            message = _incomplete_message(what, failed, total)
        else:
            message = f"{what} incomplete: not known to be complete"
        code = EXIT_USAGE if matched is not None else EXIT_FAILED
        error = CliError(
            message,
            exit_code=code,
            hints=[escape(line) for line in lines],
            stderr=True,
        )
        raise_or_accept(error, accept=allow_partial and not all_failed(failed, total))
    if matched:
        raise click.exceptions.Exit(EXIT_FAILED)


def incomplete_error(what: str, failed: Sequence[str], *, total: int | None = None) -> CliError:
    """Build the error for a multi-cluster run in which some clusters could not be read.

    ADR-0022 partial-failure rule: the caller writes the output for the clusters that
    worked, then raises this error so the exit code is 1.  It always goes to stderr.

    Args:
        what: The result that is incomplete, e.g. ``"Space usage report"``.
        failed: Names of the clusters that could not be read.
        total: Number of clusters attempted. When every one failed the message says
            so instead of "incomplete".
    """
    return CliError(_incomplete_message(what, failed, total), stderr=True)


def raise_if_incomplete(what: str, failed: Sequence[str], *, total: int | None = None) -> None:
    """Raise ``incomplete_error`` when *failed* is not empty."""
    if failed:
        raise incomplete_error(what, failed, total=total)
