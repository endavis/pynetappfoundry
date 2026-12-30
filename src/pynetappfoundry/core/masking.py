"""Structural masking of secret-bearing configuration values.

One walker used by every output that renders configuration. It masks by shape,
not by a list of known paths: any mapping (``dict``, ``ClusterEntry`` or any other
``Mapping``), list or tuple is walked at every depth, a value under a
credential-style key is masked, and so is any SOPS-encrypted string wherever it sits.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

lazy from pynetappfoundry.utils.sops import is_encrypted

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "enc",
    "token",
    "secret",
    "key",
    "credential",
)


def is_sensitive_key(key: object) -> bool:
    """Return True if ``key`` names a credential-style config field."""
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def _mask_all(value: Any, mask: str) -> Any:
    """Mask every non-empty leaf under a sensitive key, keeping the shape."""
    if isinstance(value, Mapping):
        return {k: _mask_all(v, mask) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_all(v, mask) for v in value]
    if isinstance(value, tuple):
        return tuple(_mask_all(v, mask) for v in value)
    if value is None or value == "":
        return value
    return mask


def mask_sensitive(value: Any, mask: str = "********") -> Any:
    """Return a copy of ``value`` with secret-bearing values replaced by ``mask``.

    Walks any ``Mapping``, list or tuple at every depth. The input is never mutated.
    """
    if isinstance(value, Mapping):
        return {
            k: _mask_all(v, mask) if is_sensitive_key(k) else mask_sensitive(v, mask)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [mask_sensitive(v, mask) for v in value]
    if isinstance(value, tuple):
        return tuple(mask_sensitive(v, mask) for v in value)
    if isinstance(value, str) and is_encrypted(value):
        return mask
    return value
