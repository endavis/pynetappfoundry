"""Validate and percent-encode identifiers that fill request-path placeholders (#1324).

One shared function, so every route from an identifier (a parent's name, a
caller's ``path_params`` value, a ``Mutation`` item id) to a URL path encodes it
the same way, exactly once.  Pure function, no I/O.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

#: Values that are not usable as a path segment: empty, or a dot segment.
_UNUSABLE = ("", ".", "..")


def encode_path_value(value: Any, *, label: str) -> str:
    """Return *value* as one percent-encoded path segment.

    The value is ``str()``-ed and quoted with no safe characters, so the
    requested path never gains a ``{``, ``}``, ``/``, ``?``, ``#`` or an extra
    ``%`` escape from it (``%`` itself becomes ``%25``).

    Args:
        value: The identifier.
        label: What the value is, as the start of the error message (for example
            ``"path_params value for {name}"``).

    Raises:
        ValueError: If the value is empty, ``.`` or ``..``.
    """
    text = str(value)
    if text in _UNUSABLE:
        msg = f"{label} must not be {text!r}"
        raise ValueError(msg)
    return quote(text, safe="")
