"""Every `nf ...` command line in the documentation must parse against the Click tree.

A documented command that does not exist, an option the command does not take, or a
positional argument it does not accept is a bug in the docs (#1332): `nf cifs find-user`
and three `cache.md` lines (`-F` on `data query`, positional section and type arguments)
survived because nothing parsed them.

The check walks the real command tree and parses each line's arguments with Click, so it
rejects unknown commands, unknown options, missing or surplus arguments and bad choices.
It never invokes a command callback.

Scanned: fenced code blocks in committed markdown whose line starts with `nf ` (an
optional `$ ` prompt allowed), with `\\` continuations joined. Synopsis lines
(`nf cache status [--ttl 30]`) are skipped. Not scanned: decision
records and plans, which describe commands as they were when written.
"""

from __future__ import annotations

import shlex
from pathlib import Path

import click
import pytest
from doc_scan import committed_markdown_files

from pynetappfoundry.cli import nf

ROOT = Path(__file__).resolve().parent.parent

# Records of past decisions and plans name commands as they were, and may name
# commands that were later renamed or removed.
SKIPPED_PREFIXES = ("docs/decisions/", "docs/plans/")

# Tokens that end the `nf` command in a shell line: pipes, lists and redirections.
_SHELL_STOPS = frozenset({"|", "||", "&&", "&", ";", ">", ">>", "<", "2>", "2>&1"})


def _fenced_lines(text: str) -> list[tuple[int, str]]:
    """Return (line number, logical line) for each line inside a code fence."""
    out: list[tuple[int, str]] = []
    in_fence = False
    pending: list[str] = []
    start = 0
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            pending = []
            continue
        if not in_fence:
            continue
        if not pending:
            start = number
        if stripped.endswith("\\"):
            pending.append(stripped[:-1])
            continue
        pending.append(stripped)
        out.append((start, " ".join(p.strip() for p in pending)))
        pending = []
    return out


def _nf_args(line: str) -> list[str] | None:
    """Return the arguments after `nf`, or None when the line is not an nf command."""
    line = line.removeprefix("$ ").strip()
    if not line.startswith("nf "):
        return None
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = "#"
    tokens: list[str] = []
    try:
        for token in lexer:
            if token in _SHELL_STOPS:
                break
            tokens.append(token)
    except ValueError:
        return None  # an unterminated quote is prose, not a command
    args = tokens[1:]
    if args[:1] == ["="] or any(t.startswith("[") for t in args):
        return None  # an assignment, or a synopsis such as `nf cache status [--ttl 30]`
    return args


def _parse(args: list[str]) -> str | None:
    """Parse *args* against the tree; return an error text, or None when they parse."""
    rest = [a for a in args if a not in ("--help", "-h", "--version")]
    command: click.Command = nf
    parent: click.Context | None = None
    try:
        while True:
            if not rest:
                return None  # a bare group prints its help
            ctx = command.make_context(
                command.name or "nf", rest, parent=parent, resilient_parsing=False
            )
            if not isinstance(command, click.Group):
                return None
            # Click keeps the subcommand name apart from its arguments after a group parses.
            rest = [*ctx._protected_args, *ctx.args]
            if not rest:
                return None
            name, resolved, rest = command.resolve_command(ctx, rest)
            if resolved is None:
                return f"unknown command {name!r}"
            command, parent = resolved, ctx
    except click.BadParameter as exc:
        if "does not exist" in exc.format_message():
            return None  # a documented example file name, not a command error
        return exc.format_message()
    except click.ClickException as exc:
        return exc.format_message()


def _documented_commands() -> list[tuple[str, int, list[str]]]:
    found: list[tuple[str, int, list[str]]] = []
    for path in committed_markdown_files(ROOT):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith(SKIPPED_PREFIXES):
            continue
        for number, line in _fenced_lines(path.read_text(encoding="utf-8")):
            args = _nf_args(line)
            if args is not None:
                found.append((rel, number, args))
    return found


def test_documented_nf_commands_parse() -> None:
    """Every documented `nf` line resolves to a real command with real options."""
    commands = _documented_commands()
    assert len(commands) > 100, "the scan found almost no commands; the extraction is broken"
    failures = [
        f"{rel}:{number}: nf {' '.join(args)}  ->  {error}"
        for rel, number, args in commands
        if (error := _parse(args)) is not None
    ]
    assert not failures, "documented commands that do not parse:\n" + "\n".join(failures)


@pytest.mark.parametrize(
    ("args", "fragment"),
    [
        (["cifs", "find-user"], "find-user"),
        (["data", "query", "-F", "name"], "-F"),
        (["licenses", "get", "--nope"], "--nope"),
        (["nosuchgroup"], "nosuchgroup"),
    ],
)
def test_parser_rejects_nonexistent_commands(args: list[str], fragment: str) -> None:
    """The checker itself fails on the lines the audit found."""
    error = _parse(args)
    assert error is not None
    assert fragment in error


@pytest.mark.parametrize(
    "args",
    [
        ["licenses", "get", "--all", "--live"],
        ["data", "query", "-C", "c", "a.b", "--key", "k"],
        ["cifs"],
    ],
)
def test_parser_accepts_real_commands(args: list[str]) -> None:
    assert _parse(args) is None


def test_nf_args_stops_at_pipes_and_comments() -> None:
    assert _nf_args("$ nf licenses get --all | jq .") == ["licenses", "get", "--all"]
    assert _nf_args("nf cache status  # a note") == ["cache", "status"]
    assert _nf_args("echo nf cache") is None
