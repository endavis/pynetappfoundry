"""One output rule for every command that prints data.

``--format table|json|csv`` and ``--output FILE`` are declared together by
``output_options()`` in ``pynetappfoundry.cli.options``. ``OutputSpec.from_params``
resolves them, and ``write_text``, ``write_json`` and ``write_csv`` write the
result to stdout or to the file.

In a machine-mode run (``--format json|csv`` or any ``--output``) warnings,
errors and progress lines go to stderr, so stdout holds only the data.

See ADR-0043 in ``docs/decisions/``.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

lazy import click

lazy from pynetappfoundry.cli.cluster_selection import USAGE_EXIT_CODE
lazy from pynetappfoundry.cli.errors import CliError
lazy from pynetappfoundry.cli.utils import MESSAGES_TO_STDERR_META, print_success


class OutputFormat(StrEnum):
    """The output formats a command can offer."""

    TABLE = "table"
    JSON = "json"
    CSV = "csv"


@dataclass(frozen=True)
class OutputSpec:
    """The resolved output of a command.

    Attributes:
        format: The format to write.
        path: The file to write to, or ``None`` for stdout.
    """

    format: OutputFormat = OutputFormat.TABLE
    path: Path | None = None

    @property
    def is_machine(self) -> bool:
        """True when the output is JSON or CSV rather than the console table."""
        return self.format is not OutputFormat.TABLE

    @classmethod
    def from_params(
        cls,
        output_format: str | None,
        output_path: Path | None,
        *,
        formats: Sequence[str],
        default: str = "table",
    ) -> OutputSpec:
        """Resolve ``--format`` and ``--output``.

        An explicit ``--format`` wins. Otherwise ``--output`` infers the format
        from its extension (``.json`` or ``.csv``, case-insensitive). Otherwise
        the command's default applies.

        Args:
            output_format: Value of ``--format``, or ``None``.
            output_path: Value of ``--output``, or ``None``.
            formats: The formats the command supports.
            default: The command's default format.

        Returns:
            The resolved spec.

        Raises:
            CliError: (exit 2) for an unknown extension, a format the command
                does not support, or ``--output`` with the table format.
        """
        if output_format is not None:
            resolved = output_format
        elif output_path is not None:
            suffix = output_path.suffix.lower().lstrip(".")
            if suffix not in (OutputFormat.JSON, OutputFormat.CSV):
                raise CliError(
                    f"Cannot infer the format from '{output_path.name}'. "
                    "Use a .json or .csv extension, or pass --format.",
                    exit_code=USAGE_EXIT_CODE,
                )
            resolved = suffix
        else:
            resolved = default
        if resolved not in formats:
            raise CliError(
                f"This command does not support --format {resolved}. "
                f"Choose from: {', '.join(formats)}.",
                exit_code=USAGE_EXIT_CODE,
            )
        if output_path is not None and resolved == OutputFormat.TABLE:
            raise CliError(
                "--output needs --format json or csv; the table is printed to the console.",
                exit_code=USAGE_EXIT_CODE,
            )
        return cls(format=OutputFormat(resolved), path=output_path)

    def reject_with(self, flag: str) -> None:
        """Reject a table-only option combined with JSON or CSV output.

        Args:
            flag: The option name, such as ``--raw``.

        Raises:
            CliError: (exit 2) when the output is not the table.
        """
        if self.is_machine:
            raise CliError(
                f"{flag} only works with --format table.",
                exit_code=USAGE_EXIT_CODE,
            )


def resolve_output(
    output_format: str | None,
    output_path: Path | None,
    *,
    formats: Sequence[str],
    default: str = "table",
) -> OutputSpec:
    """Resolve the output options and route messages to stderr in machine mode.

    The routing flag is set before validation so a usage error is already on
    stderr for a machine-mode run.

    Args:
        output_format: Value of ``--format``, or ``None``.
        output_path: Value of ``--output``, or ``None``.
        formats: The formats the command supports.
        default: The command's default format.

    Returns:
        The resolved spec.
    """
    machine = output_path is not None or (output_format or default) != OutputFormat.TABLE
    ctx = click.get_current_context(silent=True)
    if ctx is not None and machine:
        ctx.meta[MESSAGES_TO_STDERR_META] = True
    return OutputSpec.from_params(output_format, output_path, formats=formats, default=default)


def write_text(spec: OutputSpec, text: str) -> None:
    """Write ``text`` to stdout, or to ``spec.path``.

    The text is plain: it is not wrapped and ``[...]`` is not markup. A file is
    UTF-8 with ``newline=""``, parent directories are created, and a
    confirmation line is printed.

    Args:
        spec: The resolved output.
        text: The text to write; a final newline is added when missing.

    Raises:
        CliError: (exit 1) when the file cannot be written.
    """
    body = text if text.endswith("\n") else text + "\n"
    if spec.path is None:
        # csv.writer ends rows with "\r\n". stdout is a text stream that adds the
        # platform line ending itself, so passing "\r\n" through would print
        # "\r\r\n" on Windows. Files keep the text byte for byte.
        click.echo(body.replace("\r\n", "\n"), nl=False)
        return
    try:
        spec.path.parent.mkdir(parents=True, exist_ok=True)
        with spec.path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(body)
    except OSError as e:
        raise CliError(f"Failed to write {spec.path}: {e}", exc=e) from e
    print_success(f"{spec.format.value.upper()} written to {spec.path}")


def write_json(spec: OutputSpec, data: Any, *, indent: int | None = None) -> None:
    """Write ``data`` as JSON to stdout, or to ``spec.path``.

    Args:
        spec: The resolved output.
        data: JSON-serialisable data (other types are written with ``str``).
        indent: JSON indent, or ``None`` for one line.
    """
    write_text(spec, json.dumps(data, indent=indent, default=str))


def write_csv(spec: OutputSpec, header: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
    """Write a header row and ``rows`` as CSV to stdout, or to ``spec.path``.

    Args:
        spec: The resolved output.
        header: Column names.
        rows: Row values.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(rows)
    write_text(spec, buffer.getvalue())
