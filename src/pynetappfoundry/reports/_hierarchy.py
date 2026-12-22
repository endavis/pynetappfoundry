"""The location hierarchy the grouped reports nest clusters under."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

LOCATION_KEYS: tuple[str, ...] = ("div", "bu", "app", "env", "subapp", "cloud", "region")


def location(entry: Any) -> tuple[str, ...]:
    """Return an entry's location, one value per ``LOCATION_KEYS`` (missing ones are ``""``).

    Args:
        entry: A cluster mapping, or an object whose attributes carry the location keys.
    """
    if isinstance(entry, Mapping):
        return tuple(entry.get(key, "") for key in LOCATION_KEYS)
    return tuple(getattr(entry, key, "") for key in LOCATION_KEYS)


def nest[T](
    tree: dict[str, Any],
    path: tuple[str, ...],
    leaf_factory: Callable[[], T],
) -> T:
    """Walk ``path`` through ``tree``, creating missing levels, and return the leaf.

    The leaf is created by ``leaf_factory`` the first time the last path element is seen.

    Args:
        tree: The nested dict to walk.
        path: One key per level.
        leaf_factory: Builds the value stored under the last key.
    """
    node = tree
    for key in path[:-1]:
        node = node.setdefault(key, {})
    last = path[-1]
    if last not in node:
        node[last] = leaf_factory()
    leaf: T = node[last]
    return leaf
