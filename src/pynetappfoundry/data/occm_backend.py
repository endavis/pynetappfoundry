"""OCCM (Console agent) backend for the unified DataSource accessor.

Implements :class:`OccmBackend`, which reads the Console agent's ``/occm/api`` through
the typed ops on :class:`pynetappfoundry.clients.console.agent.ConsoleAgentClient`
(ADR-0019, ADR-0027).  It is a thin delegator: each mapping endpoint maps to one
``ConsoleAgentOps`` method (:data:`_OPS`) that returns validated model instances.

The mappings in ``OCCM_CACHED_MAPPINGS`` are also served from the OCCM cache database
(``src/pynetappfoundry/cache/occm_db.py``, #1076, ADR-0030); every other mapping is
live-only.  A partial decision (some fields cached, some live) goes live for all of the
requested fields.  Those are the on-prem list and the six cloud working-environment
lists (#1074); the backend routes all of them by ``mapping.api_endpoint``.

The agent has no server-side filtering this backend relies on, so equality filters are
applied in memory on dotted paths.  Fields the agent returns only on request
(``requires_explicit_fetch``) are sent as a ``fields=`` CSV.
"""

from __future__ import annotations

import logging
import re
from functools import cached_property
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel

from pynetappfoundry.cache.completeness import (
    CollectionGap,
    CollectionProblem,
    Completeness,
)
from pynetappfoundry.cache.occm_collector import OCCM_CACHED_MAPPINGS
from pynetappfoundry.cache.occm_collector import OCCM_LIST_OPS as _OPS
from pynetappfoundry.data.backends import Backend
from pynetappfoundry.utils.dict_path import PathNotFoundError, get_nested_value

if TYPE_CHECKING:
    from pynetappfoundry.cache.field_mapping import TypeMapping
    from pynetappfoundry.cache.occm_db import OccmCacheDB
    from pynetappfoundry.clients.console.agent import ConsoleAgentClient
    from pynetappfoundry.core.config import Config
    from pynetappfoundry.data._routing import RoutingDecision

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_TOP_LEVEL_SPLIT = re.compile(r"[.\[]")


def _top_level(key: str) -> str:
    """Return the first path segment of a dotted filter *key*."""
    return _TOP_LEVEL_SPLIT.split(key, maxsplit=1)[0]


class OccmBackend(Backend):
    """Backend that reads a Console agent through its typed ops, with a cache for some mappings.

    ``cluster`` names the agent: a key of ``[connectors]`` resolves to that entry's
    ``agent_id`` (without one, to the cached agent of the same name in the connector's
    scope, #1083); any other value is used as the agent id itself, in the scope of the
    cached agent with that id (root when not cached).  Clients are created
    lazily and cached per agent id.  The mappings in ``OCCM_CACHED_MAPPINGS`` are read
    from :class:`OccmCacheDB` for a cache decision; a partial decision goes live.

    ``where_expressions``, ``path_params`` and ``parent_filters`` are not supported.

    Args:
        config: The :class:`pynetappfoundry.core.config.Config` instance.
    """

    supports_where_expressions: bool = False
    supports_path_params: bool = False
    supports_parent_filters: bool = False
    # Cache-capable per mapping: see ``is_live_only``.
    live_only: bool = False

    def __init__(self, config: Config) -> None:
        super().__init__(config)
        self._api_clients: dict[tuple[str | None, str], ConsoleAgentClient] = {}

    @classmethod
    def is_live_only(cls, mapping: TypeMapping) -> bool:
        """Only the collected mappings have a cache; every other mapping is live-only."""
        return mapping.name not in OCCM_CACHED_MAPPINGS

    @cached_property
    def _cache_db(self) -> OccmCacheDB:
        """The OCCM cache database, opened on first use."""
        from pynetappfoundry.cache.occm_db import OccmCacheDB

        return OccmCacheDB(config=self._config)

    def _resolve_agent_id(self, cluster: str) -> str:
        """Return the agent id for *cluster* (a ``[connectors]`` name or an agent id).

        A connector without a non-blank ``agent_id`` is resolved by name from the cached
        agents of its own scope (#1083).

        Raises:
            ValueError: If *cluster* is a connector without ``agent_id`` whose name matches
                no cached agent, or several, in its scope.
        """
        connectors = self._config.data.get("connectors", {})
        if isinstance(connectors, dict) and cluster in connectors:
            entry = connectors[cluster]
            agent_id = entry.get("agent_id") if isinstance(entry, dict) else None
            if not isinstance(agent_id, str) or not agent_id.strip():
                return self._agent_id_from_cache(cluster, self._resolve_scope(cluster))
            return agent_id
        return cluster

    def _cache_exists(self) -> bool:
        """Return whether the OCCM cache file exists, so a lookup never creates it (#1083)."""
        from pynetappfoundry.cache.occm_db import OccmCacheDB

        return OccmCacheDB.default_path(self._config).exists()

    def _agent_id_from_cache(self, connector: str, scope: str | None) -> str:
        """Return the id of the one cached agent named *connector* in *scope*.

        Raises:
            ValueError: If no agent, or more than one, matches.
        """
        label = f"connectors.{connector}"
        where = f"scope {scope!r}" if scope is not None else "the root account"
        cached = self._cache_exists()
        matches = self._cache_db.agents_named(connector, scope=scope) if cached else []
        if not matches:
            reason = (
                "the OCCM cache holds no agents"
                if not cached or not self._cache_db.agents()
                else f"no cached agent is named {connector!r} in {where}"
            )
            msg = (
                f"{label} has no 'agent_id' and {reason}; set 'agent_id' or run "
                "'nf cache occm refresh'"
            )
            raise ValueError(msg)
        if len(matches) > 1:
            listed = ", ".join(f"{a.agent_id} (status {a.status})" for a in matches)
            msg = (
                f"{label} has no 'agent_id' and several cached agents in {where} are named "
                f"{connector!r}: {listed}; set 'agent_id' to pick one"
            )
            raise ValueError(msg)
        return matches[0].agent_id

    def _owner_scope(self, agent_id: str) -> str | None:
        """Return the scope owning a raw *agent_id*, from the cached agents (#1083).

        An id not in the cache, or cached under the root account, uses the root account.
        A missing cache file counts as an empty cache and is not created.

        Raises:
            ValueError: If the id is cached under several scopes, none of them the root.
        """
        if not self._cache_exists():
            return None
        scopes = self._cache_db.agent_scopes(agent_id)
        if not scopes or None in scopes:
            return None
        if len(scopes) == 1:
            return scopes[0]
        msg = (
            f"agent {agent_id!r} is cached under several scopes ({', '.join(map(str, scopes))}); "
            "define a [connectors] entry with its 'agent_id' to pick the account"
        )
        raise ValueError(msg)

    def _resolve_scope(self, cluster: str) -> str | None:
        """Return the config scope of a ``[connectors]`` entry, else the cached owner.

        A connector outside any scope uses the root Console account.  A raw agent id uses
        the scope of the cached agent with that id (root when not cached).
        """
        connectors = self._config.data.get("connectors", {})
        if not (isinstance(connectors, dict) and cluster in connectors):
            return self._owner_scope(cluster)
        scope = self._config.get_scope("connectors", cluster)
        return scope if isinstance(scope, str) else None

    def _get_api_client(self, agent_id: str, scope: str | None = None) -> ConsoleAgentClient:
        """Lazily create a :class:`ConsoleAgentClient`, cached per scope and *agent_id*.

        A scoped client uses that scope's Console account; ``scope=None`` the root one.
        """
        key = (scope, agent_id)
        if key not in self._api_clients:
            from pynetappfoundry.clients.console.agent import ConsoleAgentClient

            if scope is None:
                self._api_clients[key] = ConsoleAgentClient(self._config, agent_id)
            else:
                self._api_clients[key] = ConsoleAgentClient(self._config, agent_id, scope=scope)
        return self._api_clients[key]

    @staticmethod
    def _fields_param(
        mapping: TypeMapping, decision: RoutingDecision, filters: dict[str, Any]
    ) -> str:
        """Return the ``fields=`` CSV: the explicit-fetch fields the call needs, or ``""``."""
        wanted = set(decision.live_fields) | {_top_level(key) for key in filters}
        return ",".join(f for f in mapping.explicit_fetch_fields() if f in wanted)

    @staticmethod
    def _matches(item: BaseModel, filters: dict[str, Any]) -> bool:
        """Return whether every equality filter matches *item* (missing path: no match)."""
        dumped = item.model_dump()
        for key, expected in filters.items():
            try:
                actual = get_nested_value(dumped, key)
            except PathNotFoundError:
                return False
            if actual != expected:
                return False
        return True

    def has_cache_entry(self, mapping: TypeMapping, cluster: str) -> bool:
        """Return whether *mapping* has been collected for the agent named by *cluster*.

        An agent that was never collected, or collected before *mapping* was added,
        has no entry.  An agent with no records of *mapping* does (#1323).
        """
        if mapping.name not in OCCM_CACHED_MAPPINGS or not self._cache_exists():
            return False
        return self._cache_db.is_collected(self._resolve_agent_id(cluster), mapping.name)

    def cache_gaps(self, mapping: TypeMapping, cluster: str) -> list[CollectionGap]:
        """Return a gap when *mapping* was not completely collected for the agent (#1353).

        A mapping the cache does not hold has none.  One never collected, or collected
        before completeness was recorded, is UNKNOWN; a failed mapping is INCOMPLETE and
        carries its stored reason (the exception type and field names, never values).
        """
        if mapping.name not in OCCM_CACHED_MAPPINGS or not self._cache_exists():
            return []
        state, problem = self._cache_db.collection_state(
            self._resolve_agent_id(cluster), mapping.name
        )
        if state is Completeness.COMPLETE:
            return []
        problems = (
            (CollectionProblem(mapping=mapping.name, reason="failed", detail=problem),)
            if problem
            else ()
        )
        return [CollectionGap(cluster, mapping.name, state, problems=problems)]

    def require_collected(self, mapping: TypeMapping, cluster: str) -> None:
        """Raise :class:`ValueError` naming the refresh when *cluster* has no entry (#1331).

        A mapping the cache does not hold is left to :meth:`_query_cache`, which reports it.
        """
        if mapping.name in OCCM_CACHED_MAPPINGS and not self.has_cache_entry(mapping, cluster):
            msg = (
                f"{mapping.name} has not been collected for {cluster!r} (never refreshed, "
                "skipped as inactive, or the mapping failed); "
                "run 'nf cache occm refresh' to collect it"
            )
            raise ValueError(msg)

    def _query_cache(
        self,
        model_class: type[T],
        mapping: TypeMapping,
        decision: RoutingDecision,
        cluster: str,
        filters: dict[str, Any],
    ) -> list[T]:
        """Serve *mapping* from the OCCM cache for the agent named by *cluster* (#1076).

        Filters are exact matches on the stored JSON records.  No client is built
        and no Console account is needed.
        """
        if mapping.name not in OCCM_CACHED_MAPPINGS:
            msg = (
                f"OCCM backend does not support cache-only queries for {mapping.name}: "
                f"only {', '.join(OCCM_CACHED_MAPPINGS)} are collected"
            )
            raise NotImplementedError(msg)
        agent_id = self._resolve_agent_id(cluster)
        records = self._cache_db.query_records(agent_id, mapping.name, filters)
        results: list[T] = []
        for record in records:
            item = model_class.model_validate(record)
            fetched = getattr(item, "_fetched_fields", None)
            if fetched is not None:
                fetched.update(decision.cache_fields)
            results.append(item)
        return results

    def query(
        self,
        model_class: type[T],
        mapping: TypeMapping,
        decision: RoutingDecision,
        cluster: str,
        filters: dict[str, Any],
        *,
        where_expressions: tuple[str, ...] = (),
        path_params: dict[str, Any] | None = None,
    ) -> list[T]:
        """List the agent's records for *mapping* and filter them in memory.

        A cache-only decision reads :class:`OccmCacheDB`; a partial decision goes
        live for the union of the cached and live fields.

        Raises:
            NotImplementedError: For ``where_expressions``, a cache-only decision on a
                mapping that is not cached, or an endpoint with no entry in :data:`_OPS`.
            ValueError: For non-empty ``path_params``, an unresolvable connector, or a raw
                agent id cached under several scopes.
            TypeError: If the op returns an item that is not a *model_class*.
        """
        if where_expressions:
            msg = "OCCM backend does not support where_expressions"
            raise NotImplementedError(msg)
        if path_params:
            msg = f"{mapping.name}: OCCM backend does not support path_params"
            raise ValueError(msg)
        if decision.cache_fields and not decision.live_fields:
            return self._query_cache(model_class, mapping, decision, cluster, filters)
        if decision.cache_fields:
            from pynetappfoundry.data._routing import RoutingDecision

            decision = RoutingDecision(
                cache_fields=(), live_fields=decision.cache_fields + decision.live_fields
            )
        if not decision.live_fields:
            return []

        op_name = _OPS.get(mapping.api_endpoint)
        if op_name is None:
            msg = f"OCCM backend has no op for endpoint {mapping.api_endpoint}"
            raise NotImplementedError(msg)

        scope = self._resolve_scope(cluster)
        agent_id = self._resolve_agent_id(cluster)
        client = (
            self._get_api_client(agent_id)
            if scope is None
            else self._get_api_client(agent_id, scope)
        )
        fields = self._fields_param(mapping, decision, filters)
        kwargs: dict[str, Any] = {"fields": fields} if fields else {}
        items = getattr(client.ops, op_name)(**kwargs)

        results: list[T] = []
        for item in items:
            if not isinstance(item, model_class):
                msg = (
                    f"{mapping.name}: op {op_name} returned {type(item).__name__}, "
                    f"expected {model_class.__name__}"
                )
                raise TypeError(msg)
            if not self._matches(item, filters):
                continue
            fetched = getattr(item, "_fetched_fields", None)
            if fetched is not None:
                fetched.update(decision.live_fields)
            results.append(item)
        return results
