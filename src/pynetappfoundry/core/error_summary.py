"""Describe an exception without echoing the data that caused it (#1331).

A pydantic ``ValidationError`` message quotes the offending input, which for a
Console record can be an identifier or a hostname.  :func:`summarize_error` keeps only
the exception type and, for a validation error, the field paths.
"""

from __future__ import annotations

lazy from pydantic import ValidationError


def summarize_error(exc: BaseException) -> str:
    """Return the exception type, plus the failing field names for a validation error.

    Never includes the exception message or any input value.

    Examples:
        ``ValidationError: agentId, region.name`` or ``ConnectionError``.
    """
    name = type(exc).__name__
    if isinstance(exc, ValidationError):
        fields = sorted({".".join(str(p) for p in err["loc"]) for err in exc.errors()})
        if fields:
            return f"{name}: {', '.join(fields)}"
    return name
