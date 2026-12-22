"""Path-placeholder helpers shared by the DII and AIQUM backends.

A mapping's ``api_endpoint`` may carry ``{name}`` path placeholders.  These
helpers find them and validate and percent-encode caller-supplied
``path_params`` values (#990, #1054).  Pure functions, no I/O.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from pynetappfoundry.utils.path_encoding import encode_path_value

if TYPE_CHECKING:
    from pynetappfoundry.cache.field_mapping import TypeMapping


def placeholders(mapping: TypeMapping) -> list[str]:
    """Return the ``{name}`` path placeholders of ``mapping.api_endpoint``, in order."""
    return re.findall(r"\{([^}]+)\}", mapping.api_endpoint.split("?", 1)[0])


def require_query_params(mapping: TypeMapping, filters: dict[str, Any] | None) -> None:
    """Raise :class:`ValueError` when a required query parameter has no value (#1345).

    ``mapping.required_query_params`` names query parameters the endpoint requires
    and nothing else supplies, so the caller passes each one as a filter.
    """
    missing = [q for q in mapping.required_query_params if not (filters and q in filters)]
    if missing:
        names = ", ".join(repr(q) for q in missing)
        msg = (
            f"{mapping.name}: endpoint {mapping.api_endpoint} requires query "
            f"parameter(s) {names}; pass them as filters"
        )
        raise ValueError(msg)


def caller_path_params(
    mapping: TypeMapping, placeholders: list[str], path_params: dict[str, Any]
) -> dict[str, str]:
    """Validate and percent-encode caller-supplied *path_params* (#990).

    Raises :class:`ValueError` for an unknown key, a missing placeholder, or a
    value that is empty, ``.`` or ``..``.  Each value goes through
    :func:`~pynetappfoundry.utils.path_encoding.encode_path_value`, the one
    shared encoder (#1324).
    """
    valid = ", ".join("{" + p + "}" for p in placeholders) or "(none)"
    unknown = [key for key in path_params if key not in placeholders]
    if unknown:
        msg = (
            f"{mapping.name}: unknown path_params key(s) {', '.join(repr(k) for k in unknown)}; "
            f"valid placeholder(s) for {mapping.api_endpoint}: {valid}"
        )
        raise ValueError(msg)
    missing = [p for p in placeholders if p not in path_params]
    if missing:
        names = ", ".join("{" + p + "}" for p in missing)
        msg = (
            f"{mapping.name}: path_params is missing value(s) for {names} in {mapping.api_endpoint}"
        )
        raise ValueError(msg)
    return {
        key: encode_path_value(value, label=f"{mapping.name}: path_params value for {{{key}}}")
        for key, value in path_params.items()
    }
