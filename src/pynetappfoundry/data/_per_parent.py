"""Per-parent fetch loop shared by the live-only DII and AIQUM backends.

A mapping whose endpoint has ``{placeholder}`` path segments and a
``parent_mapping`` is fetched once per parent object (#985, #1057).  The
backend supplies two callables -- one that queries the parent mapping and one
that fetches a single child request -- and this module owns the rest: chain
validation, the parent registry lookup, the id-count check, the optional
request cap, and the skip/log behaviour.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.cache.completeness import FetchProblem, request_path
from pynetappfoundry.cache.fetchers import (
    is_vanished_parent,
    iter_parent_ids,
    validate_parent_chain,
)
from pynetappfoundry.data._path_params import caller_path_params
from pynetappfoundry.data._routing import RoutingDecision

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from pydantic import BaseModel

    from pynetappfoundry.cache.field_mapping import TypeMapping

logger = logging.getLogger(__name__)


def fetch_per_parent(
    mapping: TypeMapping,
    placeholders: list[str],
    *,
    query_parents: Callable[[TypeMapping, RoutingDecision], Sequence[BaseModel]],
    fetch_child: Callable[[dict[str, str]], list[Any]],
    log_prefix: str,
    max_parents: int | None = None,
    problems: list[FetchProblem] | None = None,
) -> list[Any]:
    """Fetch *mapping* once per parent and return the concatenated raw records.

    The parent chain is validated and the parent mapping looked up before any
    request.  *query_parents* receives the parent mapping and a live
    :class:`RoutingDecision` covering all its fields.  Each usable parent
    (``SKIP_PARENT`` is logged for one without an identifier) fills the
    placeholders; *fetch_child* is called with that ``path_params`` dict.
    The values are validated and percent-encoded first (#1324), outside the
    guarded block: an unusable value (empty, ``.`` or ``..``) raises
    :class:`ValueError` instead of being skipped, so a result is never silently
    short.  The encoded ``path_params`` are substituted verbatim by the client.

    A parent whose child request answers HTTP 404 (it vanished between the
    two requests) is logged as ``CHILD_PARENT_GONE`` and skipped; any other
    failure propagates and fails the mapping (#1302).  A positive *max_parents*
    smaller than the number of usable
    parents raises :class:`ValueError` before any child request; ``None`` or
    ``0`` means unlimited.

    A *problems* sink gets a record for every parent skipped for want of an
    identifier or because it vanished (#1353).
    """
    validate_parent_chain(mapping)
    parent_map = model_registry.get_mapping(mapping.parent_mapping or "")
    if parent_map is None:  # pragma: no cover - guarded by validate_parent_chain
        msg = f"{mapping.name}: parent mapping {mapping.parent_mapping!r} is not registered"
        raise ValueError(msg)
    if len(mapping.effective_parent_id_fields()) != len(placeholders):
        msg = (
            f"{mapping.name}: {len(mapping.effective_parent_id_fields())} parent id "
            f"field(s) for {len(placeholders)} placeholder(s) in {mapping.api_endpoint}"
        )
        raise ValueError(msg)

    parent_decision = RoutingDecision(
        cache_fields=(), live_fields=tuple(f.cache_attr for f in parent_map.fields)
    )
    parents = query_parents(parent_map, parent_decision)
    usable = list(iter_parent_ids(mapping, parents, log_prefix, problems=problems))
    if max_parents and len(usable) > max_parents:
        msg = (
            f"{mapping.name}: {len(usable)} parent objects exceed max_parent_requests="
            f"{max_parents}; pass path_params to fetch one parent, or raise "
            "max_parent_requests (0 = unlimited)"
        )
        raise ValueError(msg)

    results: list[Any] = []
    for parent, values in usable:
        # An unusable value (empty, "." or "..") raises: a result must never be short.
        path_params = caller_path_params(
            mapping, placeholders, dict(zip(placeholders, values, strict=True))
        )
        try:
            results.extend(fetch_child(path_params))
        except Exception as e:
            if not is_vanished_parent(e):
                raise
            logger.warning(
                "%s CHILD_PARENT_GONE: %s for parent %s - %s",
                log_prefix,
                mapping.name,
                getattr(parent, "name", repr(parent)),
                e,
            )
            if problems is not None:
                name = getattr(parent, "name", "")
                problems.append(
                    FetchProblem(
                        mapping=mapping.name,
                        reason="parent_gone",
                        request=request_path(mapping.api_endpoint),
                        parent=name if isinstance(name, str) and name else type(parent).__name__,
                        detail="HTTP 404",
                    )
                )
    return results
