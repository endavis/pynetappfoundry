"""Completeness of collected data (#1353).

A fetch that logged a problem and returned less must not look the same as one that
returned everything.  :class:`FetchProblem` is the record the fetch layer appends to
an optional sink when it skips a parent, loses a response or is refused;
:class:`CollectionStatus` is what the collector stores per cache path
(``collectionstatus`` table, one row per cluster and path); :func:`gaps_for` answers
"what is not known to be complete" for a set of paths.

A path with no stored status reads :attr:`Completeness.UNKNOWN`, never complete: an
existing cache written before this module existed has no statuses, and the safe
answer for it is "refresh to find out".

Problem text never carries a host, a response body or an exception message: only the
request path, the mapping name, a parent's name, an exception type and an HTTP status.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from pydantic import Field

from pynetappfoundry.cache._base import CacheModel
from pynetappfoundry.core.error_summary import summarize_error

__all__ = [
    "COLLECTION_STATUS_PATH",
    "CollectionGap",
    "CollectionProblem",
    "CollectionStatus",
    "Completeness",
    "FetchProblem",
    "ProblemReason",
    "complete_statuses",
    "gaps_for",
    "http_status",
    "paths_for_field",
    "problem_from_exception",
    "request_path",
    "worst",
]

#: Metadata path of the status table itself; it never has a status of its own.
COLLECTION_STATUS_PATH = "collection_status"


class Completeness(StrEnum):
    """Whether a path holds everything the source has."""

    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    UNKNOWN = "unknown"


ProblemReason = Literal[
    "skipped_parent",
    "parent_gone",
    "not_permitted",
    "failed",
    "bad_response",
    "missing_records",
]


def request_path(url: str) -> str:
    """Return *url* reduced to its path: no scheme, host or query string."""
    path = url.split("?", 1)[0]
    if "://" in path:
        path = "/" + path.split("://", 1)[1].partition("/")[2]
    return path


@dataclass(frozen=True)
class FetchProblem:
    """One thing a fetch could not read, as the fetch layer reports it.

    Attributes:
        mapping: Name of the mapping being fetched.
        reason: Why the data is short.
        request: Request path (never host or query string); empty when none was made.
        parent: Name of the parent object involved, if any.
        detail: Exception type and HTTP status, never the message or a body.
        truncated: True when paging stopped before the end.
    """

    mapping: str
    reason: ProblemReason
    request: str = ""
    parent: str = ""
    detail: str = ""
    truncated: bool = False

    @property
    def affects_completeness(self) -> bool:
        """False for a parent that vanished: it has no children, nothing is missing."""
        return self.reason != "parent_gone"

    def describe(self) -> str:
        """One line naming the mapping, the reason and what is known of the request."""
        parts = [p for p in (self.request, self.parent, self.detail) if p]
        if self.truncated:
            parts.append("truncated")
        tail = f" ({', '.join(parts)})" if parts else ""
        return f"{self.mapping}: {self.reason}{tail}"

    def to_model(self) -> CollectionProblem:
        """Return the stored form."""
        return CollectionProblem(
            mapping=self.mapping,
            reason=self.reason,
            request=self.request,
            parent=self.parent,
            detail=self.detail,
            truncated=self.truncated,
        )


def http_status(error: BaseException) -> int | None:
    """Return the HTTP status carried by *error*, or ``None`` when it has none."""
    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None)
    return status if isinstance(status, int) else None


def problem_from_exception(
    mapping: str,
    error: BaseException,
    *,
    request: str = "",
    reason: ProblemReason = "failed",
    parent: str = "",
) -> FetchProblem:
    """Describe *error* as a :class:`FetchProblem` without echoing its message.

    The detail is the exception type (plus failing field names of a validation
    error) and the HTTP status.  A ``PaginationLimitError`` marks the problem
    ``truncated``.
    """
    from pynetappfoundry.clients.openapi import PaginationLimitError

    detail = summarize_error(error)
    status = http_status(error)
    if status is not None:
        detail = f"{detail} (HTTP {status})"
    return FetchProblem(
        mapping=mapping,
        reason=reason,
        request=request_path(request),
        parent=parent,
        detail=detail,
        truncated=isinstance(error, PaginationLimitError),
    )


class CollectionProblem(CacheModel):
    """A stored :class:`FetchProblem`."""

    mapping: str = ""
    reason: str = ""
    request: str = ""
    parent: str = ""
    detail: str = ""
    truncated: bool = False

    @property
    def affects_completeness(self) -> bool:
        """False for a vanished parent."""
        return self.reason != "parent_gone"


class CollectionStatus(CacheModel):
    """Stored completeness of one cache path of one cluster.

    Attributes:
        metadata_path: The cache path, for example ``storage.volumes``.
        state: A :class:`Completeness` value; empty or unknown text reads UNKNOWN.
        truncated: True when paging stopped before the end.
        rows_kept: True when the previous rows were copied in because this
            refresh could not read the path, so they are trusted as far as the
            previous refresh was.
        problems: What the fetch reported.
    """

    metadata_path: str = ""
    state: str = ""
    truncated: bool = False
    rows_kept: bool = False
    problems: list[CollectionProblem] = Field(default_factory=list)

    @property
    def completeness(self) -> Completeness:
        """The state as an enum; anything unrecognised is UNKNOWN."""
        try:
            return Completeness(self.state)
        except ValueError:
            return Completeness.UNKNOWN

    @classmethod
    def from_problems(
        cls,
        path: str,
        problems: Iterable[FetchProblem],
        *,
        unread: bool = False,
    ) -> CollectionStatus:
        """Build the status for *path* from what its fetch reported.

        A path is incomplete when it was not read at all (*unread*) or when any
        problem affects completeness or truncated the result.
        """
        items = list(problems)
        incomplete = unread or any(p.affects_completeness or p.truncated for p in items)
        return cls(
            metadata_path=path,
            state=(Completeness.INCOMPLETE if incomplete else Completeness.COMPLETE).value,
            truncated=any(p.truncated for p in items),
            problems=[p.to_model() for p in items],
        )


@dataclass(frozen=True)
class CollectionGap:
    """A path that is not known to be complete."""

    cluster: str
    path: str
    state: Completeness
    truncated: bool = False
    rows_kept: bool = False
    problems: tuple[CollectionProblem, ...] = ()

    def describe(self) -> str:
        """One line naming the cluster, path and why it is not complete."""
        if self.state is Completeness.UNKNOWN:
            why = "no completeness recorded; refresh the cluster"
        else:
            reasons = sorted({p.reason for p in self.problems if p.affects_completeness})
            parts = list(reasons)
            if self.truncated:
                parts.append("truncated")
            if self.rows_kept:
                parts.append("previous rows kept")
            why = ", ".join(parts) if parts else "not fully read"
        return f"{self.cluster}: {self.path} is {self.state.value} ({why})"


def gaps_for(
    cluster: str,
    statuses: Iterable[CollectionStatus],
    paths: Iterable[str],
) -> list[CollectionGap]:
    """Return a gap for every path in *paths* that is not COMPLETE.

    A path with no status is UNKNOWN and is reported.  Order follows *paths*.
    """
    by_path = {s.metadata_path: s for s in statuses}
    gaps: list[CollectionGap] = []
    for path in paths:
        status = by_path.get(path)
        if status is None:
            gaps.append(CollectionGap(cluster, path, Completeness.UNKNOWN))
            continue
        state = status.completeness
        if state is Completeness.COMPLETE:
            continue
        gaps.append(
            CollectionGap(
                cluster,
                path,
                state,
                truncated=status.truncated,
                rows_kept=status.rows_kept,
                problems=tuple(status.problems),
            )
        )
    return gaps


def worst(states: Iterable[Completeness]) -> Completeness:
    """Return the weakest of *states*: INCOMPLETE, then UNKNOWN, then COMPLETE."""
    seen = set(states)
    if Completeness.INCOMPLETE in seen:
        return Completeness.INCOMPLETE
    if Completeness.UNKNOWN in seen or not seen:
        return Completeness.UNKNOWN
    return Completeness.COMPLETE


def _data_paths() -> list[str]:
    """Every cache path that holds data (the status table is excluded)."""
    from pynetappfoundry.cache.db_schema import _ensure_registry

    return [p for p in _ensure_registry() if p != COLLECTION_STATUS_PATH]


def paths_for_field(name: str) -> list[str]:
    """Return the cache paths under top-level field *name* (``storage`` -> ``storage.*``)."""
    return [p for p in _data_paths() if p == name or p.startswith(f"{name}.")]


def complete_statuses() -> list[CollectionStatus]:
    """Return a COMPLETE status for every data path (for tests and fixtures)."""
    return [
        CollectionStatus(metadata_path=p, state=Completeness.COMPLETE.value) for p in _data_paths()
    ]
