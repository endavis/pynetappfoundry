"""Shared assertions for CLI failure-path tests."""

from __future__ import annotations

from typing import Any


def assert_cli_exit(result: Any, exit_code: int, *messages: str) -> None:
    """Assert ``result`` ended through click's exit path with ``exit_code``.

    A bare non-zero exit also passes when the command crashed, because click
    reports an uncaught exception as exit code 1. This checks that
    ``result.exception`` is the ``SystemExit`` click raises for a
    ``CliError``, usage error or ``ctx.exit``, and that each of ``messages``
    appears in the output.
    """
    assert result.exit_code == exit_code, result.output
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    for message in messages:
        assert message in result.output, result.output
