"""Filesystem helpers shared by the writers of the output tree."""

from __future__ import annotations

from pathlib import Path


def ensure_parent(path: str | Path) -> Path:
    """Create the parent directory of ``path`` and return ``path`` as a Path.

    The output tree under ``data/<command>/`` is created lazily: a writer calls
    this right before it writes, so a read-only command leaves nothing behind.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p
