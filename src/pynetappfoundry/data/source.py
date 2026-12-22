"""Top-level :class:`DataSource` accessor and :class:`QueryBuilder`.

The unified entry point for fetching model instances regardless of
whether they live in the cache, the live REST API, or both.

See ADR-0012 for the design rationale; this module is the Phase 2
spike implementation against ``OntapVolume``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.data._path_params import placeholders as _placeholders
from pynetappfoundry.data._routing import SourceMode, decide_path
from pynetappfoundry.data.aiqum_backend import AiqumBackend
from pynetappfoundry.data.backends import Backend, OntapBackend
from pynetappfoundry.data.digitaladvisor_backend import DigitalAdvisorBackend
from pynetappfoundry.data.dii_backend import DiiBackend
from pynetappfoundry.data.filters import FilterExpression, compile_filters
from pynetappfoundry.data.occm_backend import OccmBackend

if TYPE_CHECKING:
    from collections.abc import Iterator

    from pynetappfoundry.cache.completeness import CollectionGap, FetchProblem
    from pynetappfoundry.cache.field_mapping import TypeMapping
    from pynetappfoundry.core.config import Config

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


# Backend registry: maps TypeMapping.api_type → Backend subclass.
# Registered backends: ONTAP (cache + live), DII (live-only), AIQUM (cache for
# the collected collections, live for the rest: Backend.is_live_only, #1055),
# OCCM (Console agent: cache for the on-prem working environments, live for the
# rest, #1050, #1076), Digital Advisor (GraphQL, live-only, #1116).
_BACKENDS: dict[str, type[Backend]] = {
    "ontap": OntapBackend,
    "dii": DiiBackend,
    "aiqum": AiqumBackend,
    "occm": OccmBackend,
    "digitaladvisor": DigitalAdvisorBackend,
}


def _field_strategy(mapping: TypeMapping, cache_attr: str) -> str | None:
    """Return the ``cache_strategy`` for *cache_attr*, or ``None`` if unknown."""
    for f in mapping.fields:
        if f.cache_attr == cache_attr:
            return f.cache_strategy
    return None


def _take_problems(backend: Backend) -> list[FetchProblem]:
    """Return and clear *backend*'s live problems; a stand-in without the hook has none."""
    taken = backend.take_problems()
    return taken if isinstance(taken, list) else []


class DataSource:
    """Unified accessor for model instances across cache and live API.

    Holds a :class:`Config` instance and lazily instantiates one
    :class:`Backend` per :attr:`TypeMapping.api_type`. Backends are
    cached for the lifetime of the ``DataSource``.

    Example::

        ds = DataSource(config)
        vol = ds.get(OntapVolume, cluster="prod1", id="abc-123")
        vols = list(ds.query(OntapVolume, cluster="prod1").filter({"svm.name": "vs1"}))

    Args:
        config: Configuration object passed through to backends.
    """

    def __init__(self, config: Config) -> None:
        self._config = config
        self._backends: dict[str, Backend] = {}
        self._problems: dict[str, list[FetchProblem | CollectionGap]] = {}

    def _record_problems(self, cluster: str, found: list[FetchProblem | CollectionGap]) -> None:
        """Remember *found* for *cluster*, skipping what is already recorded."""
        known = self._problems.setdefault(cluster, [])
        known.extend(p for p in found if p not in known)

    def problems_for(self, cluster: str) -> list[FetchProblem | CollectionGap]:
        """Return what queries on *cluster* so far could not read or know to be complete.

        Live fetches report each :class:`FetchProblem` (a skipped parent, an unexpected
        response); a query the cache answered reports each :class:`CollectionGap` of the
        cache it read, and an entry with no recorded completeness is such a gap (#1353).
        The list accumulates over the life of the ``DataSource``, without duplicates,
        and is empty when everything read was complete.  A caller's own ``max_records``
        is not a problem.
        """
        return list(self._problems.get(cluster, []))

    def _get_backend(self, api_type: str) -> Backend:
        """Lazily instantiate the backend for *api_type*."""
        if api_type not in self._backends:
            backend_cls = _BACKENDS.get(api_type)
            if backend_cls is None:
                msg = (
                    f"No backend registered for api_type {api_type!r}. "
                    f"Known backends: {sorted(_BACKENDS.keys())}"
                )
                raise ValueError(msg)
            self._backends[api_type] = backend_cls(self._config)
        return self._backends[api_type]

    @staticmethod
    def _resolve_mapping(model_class: type[T]) -> TypeMapping:
        # Use the class-keyed reverse index added in Phase 2 of ADR-0013
        # (see ``_registry.ModelRegistry.get_mapping_by_model_class``).
        # The name-keyed index would fail when a mapping's registered name
        # does not match the Pydantic model class name — e.g., #524, where
        # a mapping was registered as "Cluster" for the ``ClusterInfo`` class.
        mapping = model_registry.get_mapping_by_model_class(model_class)
        if mapping is None:
            msg = (
                f"No TypeMapping registered for {model_class.__name__!r}. "
                f"Mappings are auto-registered; verify a mapping.py module "
                f"exists under cache/ontap/ for this model."
            )
            raise ValueError(msg)
        return mapping

    @staticmethod
    def _normalize_identifier(
        mapping: TypeMapping, id_value: str | dict[str, Any]
    ) -> dict[str, Any]:
        """Normalize *id_value* against ``mapping.identifier_field``.

        Returns a dict suitable for passing to ``Backend.get()``.

        Raises:
            ValueError: If the mapping has no identifier_field declared,
                or if *id_value* doesn't match the declared shape.
        """
        identifier_field = mapping.identifier_field
        if identifier_field is None:
            msg = (
                f"Model {mapping.name!r} has no identifier_field declared in "
                f"its TypeMapping; use query() or add identifier_field to the "
                f"mapping."
            )
            raise ValueError(msg)

        if isinstance(identifier_field, str):
            if isinstance(id_value, str):
                return {identifier_field: id_value}
            # id_value is a dict here per the public type signature.
            if identifier_field not in id_value:
                msg = (
                    f"id dict for {mapping.name!r} must contain "
                    f"{identifier_field!r}; got keys {sorted(id_value.keys())}"
                )
                raise ValueError(msg)
            return {identifier_field: id_value[identifier_field]}

        # Composite key (tuple)
        if isinstance(id_value, str):
            msg = (
                f"Model {mapping.name!r} has a composite identifier "
                f"{identifier_field!r}; pass id= as a dict, not a str."
            )
            raise ValueError(msg)
        missing = [k for k in identifier_field if k not in id_value]
        if missing:
            msg = (
                f"id dict for {mapping.name!r} is missing required key(s) "
                f"{missing}; required: {list(identifier_field)}"
            )
            raise ValueError(msg)
        return {k: id_value[k] for k in identifier_field}

    def get(
        self,
        model_class: type[T],
        *,
        cluster: str,
        id: str | dict[str, Any],
        source: SourceMode = "auto",
        fields: list[str] | None = None,
    ) -> T | None:
        """Fetch one instance of *model_class* by identifier.

        Internally this is a thin wrapper over
        ``self.query(model_class, cluster=cluster, source=source)
        .filter({identifier_field: id}).first()``. Cache-miss fallback
        behavior is inherited from the shared query-iteration path.

        Args:
            model_class: The Pydantic model class to fetch.
            cluster: Name of the cluster to fetch from.
            id: The identifier value (string for single-key models, dict
                for composite-key models).
            source: Per-call routing override (``"auto"``, ``"cache"``,
                or ``"live"``).
            fields: Optional list of ``cache_attr`` paths to populate.
                ``None`` means use the default field set.

        Returns:
            A populated model instance, or ``None`` if no match exists.
        """
        mapping = self._resolve_mapping(model_class)
        identifier = self._normalize_identifier(mapping, id)
        qb = self.query(model_class, cluster=cluster, source=source).filter(identifier)
        if fields is not None:
            qb = qb.fields(*fields)
        return qb.first()

    def query(
        self,
        model_class: type[T],
        *,
        cluster: str,
        source: SourceMode = "auto",
        path_params: dict[str, Any] | None = None,
        parent_filters: dict[str, Any] | None = None,
    ) -> QueryBuilder[T]:
        """Build a query for instances of *model_class*.

        Returns a :class:`QueryBuilder` that supports ``.filter()`` and
        ``.fields()`` chaining; iterating it triggers execution.

        *path_params* supplies values for the ``{placeholder}`` segments of a
        DII or AIQUM endpoint that has no parent mapping to fill them (#990,
        #1054), e.g.
        ``ds.query(Model, cluster="t", path_params={"platform": "linux"})``.
        Raises :class:`ValueError` if the model's backend does not support it.

        *parent_filters* are query parameters for the parent collection request
        of an AIQUM per-parent mapping (a ``{key}/metrics`` model without
        *path_params*), e.g. ``parent_filters={"svm.name": "vs1"}`` (#1061);
        ``.filter()`` entries still go to the child requests only.  Raises
        :class:`ValueError` on a backend or mapping without per-parent fetching,
        or together with *path_params*.
        """
        mapping = self._resolve_mapping(model_class)
        return QueryBuilder(
            source=self,
            model_class=model_class,
            mapping=mapping,
            cluster=cluster,
            source_mode=source,
            path_params=path_params,
            parent_filters=parent_filters,
        )


class QueryBuilder[T: BaseModel]:
    """Lazy, chainable query builder returned by :meth:`DataSource.query`.

    Iteration triggers execution. Filters and field projections may be
    chained before iteration.
    """

    def __init__(
        self,
        source: DataSource,
        model_class: type[T],
        mapping: TypeMapping,
        cluster: str,
        source_mode: SourceMode,
        path_params: dict[str, Any] | None = None,
        parent_filters: dict[str, Any] | None = None,
    ) -> None:
        self._source = source
        self._model_class = model_class
        self._mapping = mapping
        self._cluster = cluster
        self._source_mode: SourceMode = source_mode
        self._filters: dict[str, Any] = {}
        self._fields: list[str] | None = None
        self._where_expressions: list[str] = []
        self._path_params: dict[str, Any] = dict(path_params) if path_params else {}
        if self._path_params:
            self._validate_path_params()
        self._parent_filters: dict[str, Any] = dict(parent_filters) if parent_filters else {}
        if self._parent_filters:
            self._validate_parent_filters()
        self._validate_live_only()
        self._problems: list[FetchProblem | CollectionGap] = []

    @property
    def problems(self) -> list[FetchProblem | CollectionGap]:
        """What the last execution could not read or know to be complete (#1353).

        The live fetches' :class:`FetchProblem` entries, plus the cache's
        :class:`CollectionGap` entries when the cache answered.  Empty before iteration
        and when everything was complete.
        """
        return list(self._problems)

    def _validate_parent_filters(self) -> None:
        """Raise :class:`ValueError` if ``parent_filters`` cannot apply (#1061).

        It needs a backend that sets ``supports_parent_filters``, a mapping with a
        ``parent_mapping`` and path placeholders, and no ``path_params``.  An
        unregistered backend is deferred to iteration time.
        """
        backend_cls = _BACKENDS.get(self._mapping.api_type)
        if backend_cls is None:
            return
        if not backend_cls.supports_parent_filters:
            msg = (
                f"query(): {backend_cls.__name__} does not support parent_filters; "
                f"it is only available on backends that set supports_parent_filters=True "
                f"(e.g. AiqumBackend)"
            )
            raise ValueError(msg)
        if self._path_params:
            msg = (
                f"query(): {self._mapping.name}: parent_filters and path_params are "
                "mutually exclusive; path_params skips the per-parent fetch"
            )
            raise ValueError(msg)
        if not (self._mapping.parent_mapping and _placeholders(self._mapping)):
            msg = (
                f"query(): {self._mapping.name}: parent_filters apply only to a per-parent "
                "mapping (a placeholder endpoint with a parent_mapping)"
            )
            raise ValueError(msg)

    def _validate_live_only(self) -> None:
        """Raise :class:`ValueError` for ``source="cache"`` on a live-only backend."""
        backend_cls = _BACKENDS.get(self._mapping.api_type)
        if (
            backend_cls is None
            or self._source_mode != "cache"
            or not backend_cls.is_live_only(self._mapping)
        ):
            return
        msg = (
            f"query(): {backend_cls.__name__} is live-only for {self._mapping.name} "
            f"and has no cache; "
            f"use source='auto' or source='live' instead of source='cache'"
        )
        raise ValueError(msg)

    def _validate_path_params(self) -> None:
        """Raise :class:`ValueError` if the backend does not support ``path_params``.

        Reads the capability flag off the registered backend class, like
        :meth:`_validate_where_expressions`; an unregistered backend is deferred
        to iteration time.
        """
        backend_cls = _BACKENDS.get(self._mapping.api_type)
        if backend_cls is None or backend_cls.supports_path_params:
            return
        msg = (
            f"query(): {backend_cls.__name__} does not support path_params; "
            f"it is only available on backends that set supports_path_params=True "
            f"(e.g. DiiBackend, AiqumBackend)"
        )
        raise ValueError(msg)

    def _validate_where_expressions(self, context: str) -> None:
        """Raise :class:`ValueError` early if where-expressions are incompatible.

        Called by :meth:`where` (when expressions are non-empty) and by
        :meth:`filter` (when non-equality DSL operators produce where-strings).

        Two incompatibility classes are caught here — at chain time rather
        than at iteration time — to give callers a clear, actionable error:

        1. **Backend does not support where-expressions at all** (e.g.
           :class:`DiiBackend`): any backend whose
           :attr:`Backend.supports_where_expressions` is ``False`` rejects
           where-expressions unconditionally.

        2. **Source mode is ``"live"``** on a backend that only supports
           where-expressions on the cache path (e.g. :class:`OntapBackend`):
           the cache substrate is bypassed on the live path, so where-strings
           cannot be evaluated. Use ``source="cache"`` to opt into the
           cache-only path. See ADR-0012 §49.

        Reads the capability flag off the registered backend **class** rather
        than instantiating it, so chain-time validation does not eagerly
        construct a backend instance. Backends with no entry in
        :data:`_BACKENDS` are deferred to iteration time, where
        :meth:`DataSource._get_backend` raises a clear ``ValueError``.

        Args:
            context: Human-readable label for the call site, used in the
                error message (e.g. ``"where()"`` or ``"filter()"``).

        Raises:
            ValueError: If the current backend or source mode is incompatible
                with where-expressions.
        """
        backend_cls = _BACKENDS.get(self._mapping.api_type)
        if backend_cls is None:
            return
        backend_name = backend_cls.__name__
        if not backend_cls.supports_where_expressions:
            msg = (
                f"{context}: {backend_name} does not support where-expressions. "
                f"where() and non-equality typed DSL operators (>, >=, <, <=, !=) "
                f"are only available on backends that set "
                f"supports_where_expressions=True (e.g. OntapBackend). "
                f"See ADR-0012 for the supported backend list."
            )
            raise ValueError(msg)
        if self._source_mode == "live":
            msg = (
                f"{context}: where-expressions are not supported with "
                f"source='live' on {backend_name}. "
                f"The live REST path bypasses the cache substrate that "
                f"evaluates where-strings. Use source='cache' to apply "
                f"where-expressions against the local cache. "
                f"See ADR-0012 §49."
            )
            raise ValueError(msg)

    def where(self, *expressions: str) -> QueryBuilder[T]:
        """Add SQL-like filter expressions to the query.

        Accepts one or more string expressions (e.g. ``"size > 1000000000"``,
        ``"state != 'offline'"``) that are ANDed together with any equality
        filters added via :meth:`filter`. Multiple ``.where()`` calls
        accumulate; an empty call (``.where()``) is a no-op.

        Expressions are evaluated by the backend's cache substrate
        (:meth:`ClusterMetadataDB.query_with_filters`) and are only
        supported on cache-backed routes. Backends that set
        ``supports_where_expressions=False`` and queries using
        ``source="live"`` raise :class:`ValueError` immediately at chain
        time. Partial-fetch mixes (for example ``source="auto"`` with
        live-only projected fields) still raise :class:`NotImplementedError`
        at iteration time because the final routing decision is resolved
        during execution. Use ``source="cache"`` to opt into the
        cache-only path and apply ``.where()`` expressions there.

        Composes freely with :meth:`filter` — the final filter list is
        the dict entries translated to ``key = 'value'`` followed by the
        accumulated where-expressions, in a single ANDed list.

        Args:
            *expressions: One or more filter expression strings to AND
                into the query.

        Returns:
            ``self`` for chaining.
        """
        if expressions:
            self._validate_where_expressions("where()")
        self._where_expressions.extend(expressions)
        return self

    def filter(
        self,
        *args: FilterExpression | dict[str, Any],
        **kwargs: Any,
    ) -> QueryBuilder[T]:
        """Add filters to the query.

        Accepts any mix of positional arguments:

        - **dict** — the canonical form with dotted keys
          (``{"svm.name": "vs1"}``).
        - **FilterExpression** — typed DSL objects produced by
          ``Model.F.field == value`` and friends.

        Keyword arguments are convenience for top-level scalars; on
        collision with dict entries, ``kwargs`` win.

        ``Eq`` expressions compile to dict entries (same as passing a
        dict). Non-equality expressions (``Ne``, ``Lt``, ``Gt``, etc.)
        compile to where-expression strings appended to the
        ``_where_expressions`` list.
        """
        expr_args: list[FilterExpression] = []
        dict_args: list[dict[str, Any]] = []
        for arg in args:
            if isinstance(arg, FilterExpression):
                expr_args.append(arg)
            elif isinstance(arg, dict):
                dict_args.append(arg)
            else:  # pragma: no cover — runtime guard for untyped callers
                msg = (  # type: ignore[unreachable]
                    f"filter() positional arguments must be dict or "
                    f"FilterExpression, got {type(arg).__name__}"
                )
                raise TypeError(msg)

        # Compile typed expressions into equality dict + where strings.
        # Validate before mutating state so a rejected call leaves the
        # builder unchanged.
        if expr_args:
            eq_dict, where_tuple = compile_filters(*expr_args)
            if where_tuple:
                self._validate_where_expressions("filter()")
            self._filters.update(eq_dict)
            self._where_expressions.extend(where_tuple)

        # Merge dict positional arguments.
        for d in dict_args:
            self._filters.update(d)

        # kwargs override on collision.
        if kwargs:
            self._filters.update(kwargs)
        return self

    def fields(self, *paths: str) -> QueryBuilder[T]:
        """Restrict the query to a subset of fields."""
        self._fields = list(paths)
        return self

    def first(self) -> T | None:
        """Return the first result or ``None`` if the query is empty.

        Iterates at most once over the underlying query results. Cache-miss
        fallback is inherited from :meth:`__iter__`.
        """
        return next(iter(self), None)

    def __iter__(self) -> Iterator[T]:
        """Execute the query and yield results."""
        backend = self._source._get_backend(self._mapping.api_type)
        mode: SourceMode = self._source_mode
        if (
            backend.live_only is True or backend.is_live_only(self._mapping) is True
        ) and mode == "auto":
            mode = "live"
        decision = decide_path(self._mapping, self._fields, mode)
        if mode == "cache" and decision.cache_fields:
            backend.require_collected(self._mapping, self._cluster)
        self._problems = []
        _take_problems(backend)  # drop what an earlier use of the backend left behind
        # Only pass path_params when used, so backends and mocks that predate it still work.
        extra: dict[str, Any] = {"path_params": self._path_params} if self._path_params else {}
        if self._parent_filters:
            extra["parent_filters"] = self._parent_filters
        results = backend.query(
            self._model_class,
            self._mapping,
            decision,
            self._cluster,
            self._filters,
            where_expressions=tuple(self._where_expressions),
            **extra,
        )
        cache_answered = bool(decision.cache_fields)
        # Cache-miss fallback: if auto routed to cache and got nothing, try live, but only
        # when the cache holds no entry for this cluster and mapping (#1323). An empty
        # result from a cached cluster is the answer.
        # Skip if where_expressions are present (cache-only, would raise on live).
        # Pass the cache_fields explicitly so derived fields are excluded
        # (derived fields cannot be fetched live and would raise ValueError).
        if (
            not results
            and self._source_mode == "auto"
            and decision.cache_fields
            and not self._where_expressions
            and not backend.has_cache_entry(self._mapping, self._cluster)
        ):
            live_fields = [
                f for f in decision.cache_fields if _field_strategy(self._mapping, f) != "derived"
            ]
            if live_fields:
                cache_answered = False
                live_decision = decide_path(self._mapping, live_fields, "live")
                results = backend.query(
                    self._model_class,
                    self._mapping,
                    live_decision,
                    self._cluster,
                    self._filters,
                    where_expressions=(),
                    **extra,
                )
        found: list[FetchProblem | CollectionGap] = list(_take_problems(backend))
        if cache_answered:
            found.extend(backend.cache_gaps(self._mapping, self._cluster))
        self._problems = found
        self._source._record_problems(self._cluster, found)
        return iter(results)
