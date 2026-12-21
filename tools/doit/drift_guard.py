"""Shared guard for the doit drift checks that regenerate files in place.

A drift check regenerates committed files and compares the result with git.  Run
carelessly it would discard the user's uncommitted work, so every such check goes
through :func:`regeneration_guard`: it refuses to start when the checked paths
already hold changes, and restores them in ``finally`` however the check ends
(#1327).  ``models_generate_check`` and the Console checks share it.
"""

from __future__ import annotations

import subprocess  # nosec B404  # subprocess is required for doit tasks
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path


class DirtyTreeError(RuntimeError):
    """The checked paths hold uncommitted changes, so regenerating them would discard work."""


def git_output(*args: str) -> str:
    """Return stdout of ``git *args``; raise on failure."""
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def path_status(paths: Sequence[Path | str]) -> str:
    """Return ``git status --porcelain`` for *paths*, untracked files included."""
    return git_output("status", "--porcelain", "--untracked-files=all", "--", *map(str, paths))


def restore_paths(paths: Sequence[Path | str]) -> None:
    """Return *paths* to the committed state: revert edits and deletions, drop new files."""
    args = [str(p) for p in paths]
    subprocess.run(["git", "checkout", "--", *args], check=False, capture_output=True)
    subprocess.run(["git", "clean", "-fdq", "--", *args], check=False, capture_output=True)


@contextmanager
def regeneration_guard(paths: Sequence[Path | str], task: str) -> Iterator[None]:
    """Refuse to run on a dirty *paths*; restore them when the block ends, even on error.

    Raises :class:`DirtyTreeError`, before anything is touched, when *paths* hold
    uncommitted changes.  Read the drift inside the block: the restore runs on exit.
    """
    before = path_status(paths)
    if before:
        raise DirtyTreeError(
            "generated paths have uncommitted changes; commit or discard them "
            f"before running {task}:\n{before}"
        )
    try:
        yield
    finally:
        restore_paths(paths)
