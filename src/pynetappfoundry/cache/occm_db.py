"""SQLite cache for the Console agent (OCCM) inventory (#1076, ADR-0030).

A separate database file (``occm_cache.db``) from the ONTAP cache and the AIQUM
cache.  It holds three tables:

* ``occm_collections``: one row per ``(agent_id, mapping)`` with its ``cached_at`` and, since
  schema 2, whether the last collection read it completely (``complete``: 1, 0, or NULL for
  a row written before the column existed, which reads UNKNOWN) and why not (``problem``);
* ``occm_records``: the raw JSON records each agent returned, keyed by
  ``agent_id`` and the mapping's identifier (``record_key``);
* ``occm_inventory``: what ``ConsoleDiscovery`` found (organizations, agents and
  working environments), replaced on every :meth:`OccmCacheDB.set`.

The working environment -> agent mapping is derived from the records: the agents
whose list contains a working environment's ``publicId`` are the agents that
manage it.  Equality filters become ``json_extract(record, ?) = ?`` with both the
path and the value bound, so no caller text reaches the SQL string.  Indexed
``json_extract`` paths are not supported.  The ONTAP cache and its
``SCHEMA_VERSION`` are untouched (ADR-0018 scope paragraph).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from pynetappfoundry.cache._json_records import json_path
from pynetappfoundry.cache.completeness import Completeness
from pynetappfoundry.cache.occm_collector import OCCM_WORKING_ENVIRONMENT_MAPPINGS
from pynetappfoundry.db.base import SQLiteDB
from pynetappfoundry.models.console_types import (
    ConsoleAgentInfo,
    ConsoleWorkingEnvironment,
    Organization,
)

if TYPE_CHECKING:
    from pynetappfoundry.cache.occm_collector import OccmSnapshot
    from pynetappfoundry.core.config import Config

_COLLECTIONS = "occm_collections"
_RECORDS = "occm_records"
_INVENTORY = "occm_inventory"

#: The mappings whose records define the working environment -> agent mapping.
_WORKING_ENVIRONMENT_MAPPINGS = OCCM_WORKING_ENVIRONMENT_MAPPINGS
_WE_PLACEHOLDERS = ", ".join("?" for _ in _WORKING_ENVIRONMENT_MAPPINGS)

_ORGANIZATION = "organization"
_AGENT = "agent"
_WORKING_ENVIRONMENT = "working_environment"


@dataclass(frozen=True)
class OccmAgentStatus:
    """Cache status of one agent that has collected rows.

    Attributes:
        agent_id: The agent id.
        scope: The Console account scope of the agent (None for the root).
        organization_id: The organization the agent was listed under, if known.
        oldest_cached_at: The oldest collection time across the agent's mappings.
        newest_cached_at: The newest collection time across the agent's mappings.
        mapping_count: Number of mappings collected.
        record_count: Number of stored records.
        is_stale: Whether the oldest collection is older than the TTL.
        completeness: INCOMPLETE when any mapping's last collection was short, else
            UNKNOWN when any has no recorded completeness, else COMPLETE.
    """

    agent_id: str
    scope: str | None
    organization_id: str | None
    oldest_cached_at: datetime
    newest_cached_at: datetime
    mapping_count: int
    record_count: int
    is_stale: bool
    completeness: Completeness = Completeness.UNKNOWN


class OccmCacheDB(SQLiteDB):
    """SQLite database holding collected Console agent data, keyed by agent id.

    Args:
        db_path: Direct path to the database file, ``":memory:"`` or a
            ``file:`` URI.
        config: Configuration whose ``config_dir`` holds
            ``.cache/occm_cache.db`` when *db_path* is not given.

    Raises:
        ValueError: If neither *db_path* nor *config* is provided.
    """

    SCHEMA_VERSION: ClassVar[int] = 2
    REBUILDABLE: ClassVar[bool] = True

    @staticmethod
    def default_path(config: Config) -> Path:
        """Return the cache file path for *config*, without creating anything."""
        return Path(config.config_dir) / ".cache" / "occm_cache.db"

    def __init__(
        self,
        db_path: Path | str | None = None,
        config: Config | None = None,
    ) -> None:
        if db_path:
            self.db_path: Path | str = db_path
        elif config:
            self.db_path = self.default_path(config)
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            raise ValueError("Either db_path or config must be provided")

        is_uri = isinstance(self.db_path, str) and self.db_path.startswith("file:")
        self.conn = sqlite3.connect(self.db_path, uri=is_uri)
        self.conn.row_factory = sqlite3.Row
        self._init_db()

    def _create_schema(self) -> None:
        """Create the collection, record and inventory tables."""
        self.conn.execute(f"""
            CREATE TABLE {_COLLECTIONS} (
                agent_id TEXT NOT NULL,
                mapping TEXT NOT NULL,
                scope TEXT,
                organization_id TEXT,
                cached_at TEXT NOT NULL,
                complete INTEGER,
                problem TEXT,
                PRIMARY KEY (agent_id, mapping)
            )
        """)
        self.conn.execute(f"""
            CREATE TABLE {_RECORDS} (
                _row_id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                mapping TEXT NOT NULL,
                record_key TEXT,
                record TEXT NOT NULL
            )
        """)
        self.conn.execute(f"""
            CREATE TABLE {_INVENTORY} (
                _row_id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                scope TEXT,
                organization_id TEXT,
                object_id TEXT NOT NULL,
                record TEXT NOT NULL,
                cached_at TEXT NOT NULL
            )
        """)
        self.conn.execute(f"CREATE INDEX idx_occm_records_map ON {_RECORDS}(agent_id, mapping)")
        self.conn.execute(f"CREATE INDEX idx_occm_records_key ON {_RECORDS}(mapping, record_key)")

    def _upgrade_to_v2(self) -> None:
        """Add the nullable ``complete`` and ``problem`` columns to ``occm_collections`` (#1353).

        Existing rows keep their data and read UNKNOWN until the next refresh.  Idempotent:
        the columns are added only when ``PRAGMA table_info`` does not list them.
        """
        existing = {
            str(row["name"]) for row in self.conn.execute(f"PRAGMA table_info({_COLLECTIONS})")
        }
        if "complete" not in existing:
            self.conn.execute(f"ALTER TABLE {_COLLECTIONS} ADD COLUMN complete INTEGER")
        if "problem" not in existing:
            self.conn.execute(f"ALTER TABLE {_COLLECTIONS} ADD COLUMN problem TEXT")

    def set(self, snapshot: OccmSnapshot) -> None:
        """Store *snapshot* in one transaction.

        The inventory is replaced.  Each collected agent's records are replaced.
        Agents no longer discovered are pruned; a failed or skipped agent keeps
        its rows.  When ``snapshot.scopes`` is set, only the inventory rows and
        the agents of those scopes are replaced and pruned; other scopes keep
        theirs.  The agents and working environments of an organization in
        ``snapshot.failed_organizations`` keep their previous inventory rows.  An
        organization with a skipped malformed agent item was listed short: its stored
        agents are not pruned.

        Completeness (#1353): a collected mapping is stored complete; a failed mapping,
        and every mapping of a failed agent, is marked incomplete with the reason on its
        existing rows; a skipped (inactive) agent is left untouched.
        """
        from pynetappfoundry.cache._registry import model_registry

        cached_at = snapshot.cached_at.isoformat()
        discovered = (
            {a.agent_id for a in snapshot.agents}
            | set(snapshot.failed_agents)
            | set(snapshot.skipped_agents)
        )
        # An organization whose discovery failed was not read, not found empty: keep its
        # previous agent and working-environment rows (#1331).
        kept: list[sqlite3.Row] = []
        for failed_scope, failed_org, _reason in snapshot.failed_organizations:
            kept.extend(
                self.conn.execute(
                    "SELECT kind, scope, organization_id, object_id, record, cached_at "
                    f"FROM {_INVENTORY} WHERE kind != ? AND scope IS ? AND organization_id = ?",
                    (_ORGANIZATION, failed_scope, failed_org),
                ).fetchall()
            )
        discovered |= {str(r["object_id"]) for r in kept if r["kind"] == _AGENT}
        # An organization listed short (a malformed agent item was skipped) may hide an agent
        # that is still there: do not prune the agents stored under it.
        for short_scope, short_org, _items in snapshot.inventory.skipped_organizations():
            discovered |= {
                str(r["agent_id"])
                for r in self.conn.execute(
                    f"SELECT DISTINCT agent_id FROM {_COLLECTIONS} "
                    "WHERE scope IS ? AND organization_id = ?",
                    (short_scope, short_org),
                )
            }
        with self.conn:
            if snapshot.scopes is None:
                self.conn.execute(f"DELETE FROM {_INVENTORY}")
            else:
                for scope in snapshot.scopes:
                    self.conn.execute(f"DELETE FROM {_INVENTORY} WHERE scope IS ?", (scope,))
            rows: list[tuple[str, str | None, str | None, str, str, str]] = []
            for account in snapshot.inventory.accounts:
                for org in account.organizations:
                    rows.append(
                        (
                            _ORGANIZATION,
                            account.scope,
                            org.id,
                            org.id,
                            json.dumps(org.model_dump(mode="json", by_alias=False)),
                            cached_at,
                        )
                    )
                for agent in account.agents:
                    rows.append(
                        (
                            _AGENT,
                            account.scope,
                            agent.organization_id,
                            agent.agent_id,
                            json.dumps(agent.model_dump(mode="json", by_alias=False)),
                            cached_at,
                        )
                    )
                for env in account.working_environments:
                    rows.append(
                        (
                            _WORKING_ENVIRONMENT,
                            account.scope,
                            env.organization_id,
                            env.id,
                            json.dumps(env.model_dump(mode="json", by_alias=False)),
                            cached_at,
                        )
                    )
            self.conn.executemany(
                f"INSERT INTO {_INVENTORY} "
                "(kind, scope, organization_id, object_id, record, cached_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                rows,
            )
            self.conn.executemany(
                f"INSERT INTO {_INVENTORY} "
                "(kind, scope, organization_id, object_id, record, cached_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [tuple(r) for r in kept],
            )

            in_scope = (
                self.list_agents()
                if snapshot.scopes is None
                else self._agents_in_scopes(snapshot.scopes)
            )
            for stored in in_scope:
                if stored not in discovered:
                    self._delete_agent(stored)

            for agent_snapshot in snapshot.agents:
                agent_cached_at = agent_snapshot.cached_at.isoformat()
                for mapping_name, records in agent_snapshot.records.items():
                    mapping = model_registry.get_mapping(mapping_name)
                    identifier = mapping.identifier_field if mapping else None
                    self.conn.execute(
                        f"DELETE FROM {_RECORDS} WHERE agent_id = ? AND mapping = ?",
                        (agent_snapshot.agent_id, mapping_name),
                    )
                    self.conn.executemany(
                        f"INSERT INTO {_RECORDS} (agent_id, mapping, record_key, record) "
                        "VALUES (?, ?, ?, ?)",
                        [
                            (
                                agent_snapshot.agent_id,
                                mapping_name,
                                _record_key(rec, identifier),
                                json.dumps(rec, default=str),
                            )
                            for rec in records
                        ],
                    )
                    self.conn.execute(
                        f"INSERT INTO {_COLLECTIONS} "
                        "(agent_id, mapping, scope, organization_id, cached_at, complete, problem) "
                        "VALUES (?, ?, ?, ?, ?, 1, NULL) "
                        "ON CONFLICT(agent_id, mapping) DO UPDATE SET "
                        "scope = excluded.scope, organization_id = excluded.organization_id, "
                        "cached_at = excluded.cached_at, complete = 1, problem = NULL",
                        (
                            agent_snapshot.agent_id,
                            mapping_name,
                            agent_snapshot.scope,
                            agent_snapshot.organization_id,
                            agent_cached_at,
                        ),
                    )
            for failed_agent_id, failed_mapping in snapshot.failed_mappings:
                self.conn.execute(
                    f"UPDATE {_COLLECTIONS} SET complete = 0, problem = ? "
                    "WHERE agent_id = ? AND mapping = ?",
                    (
                        snapshot.mapping_errors.get(
                            (failed_agent_id, failed_mapping), "mapping failed"
                        ),
                        failed_agent_id,
                        failed_mapping,
                    ),
                )
            for failed_agent_id in snapshot.failed_agents:
                self.conn.execute(
                    f"UPDATE {_COLLECTIONS} SET complete = 0, problem = ? WHERE agent_id = ?",
                    ("agent collection failed", failed_agent_id),
                )

    def _agents_in_scopes(self, scopes: tuple[str | None, ...]) -> list[str]:
        """Return the ids of the collected agents whose scope is in *scopes*."""
        found: set[str] = set()
        for scope in scopes:
            rows = self.conn.execute(
                f"SELECT DISTINCT agent_id FROM {_COLLECTIONS} WHERE scope IS ?", (scope,)
            )
            found.update(str(row["agent_id"]) for row in rows)
        return sorted(found)

    def _delete_agent(self, agent_id: str) -> int:
        """Delete one agent's records and collection rows; return the records removed."""
        cursor = self.conn.execute(f"DELETE FROM {_RECORDS} WHERE agent_id = ?", (agent_id,))
        self.conn.execute(f"DELETE FROM {_COLLECTIONS} WHERE agent_id = ?", (agent_id,))
        return cursor.rowcount

    def query_records(
        self, agent_id: str, mapping: str, filters: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Return the stored records of *mapping* on *agent_id* matching *filters*.

        Each filter is an exact match on a dotted JSON path.  ``None`` matches a
        null or missing value and a bool is compared as an int.

        Raises:
            ValueError: If a filter value is a list or dict.
        """
        sql = f"SELECT record FROM {_RECORDS} WHERE agent_id = ? AND mapping = ?"
        params: list[Any] = [agent_id, mapping]
        for key, value in filters.items():
            if isinstance(value, (list, dict, tuple, set)):
                raise ValueError(
                    f"Cache filter {key!r}: value must be a scalar, got {type(value).__name__}"
                )
            path = json_path(key)
            if path is None:
                return []
            if value is None:
                sql += " AND json_extract(record, ?) IS NULL"
                params.append(path)
            else:
                sql += " AND json_extract(record, ?) = ?"
                params.extend([path, int(value) if isinstance(value, bool) else value])
        sql += " ORDER BY _row_id"
        return [json.loads(row["record"]) for row in self.conn.execute(sql, params)]

    def agents_for_working_environment(self, public_id: str) -> list[str]:
        """Return the sorted ids of the agents whose list holds *public_id*."""
        rows = self.conn.execute(
            f"SELECT DISTINCT agent_id FROM {_RECORDS} "
            f"WHERE mapping IN ({_WE_PLACEHOLDERS}) AND record_key = ? ORDER BY agent_id",
            (*_WORKING_ENVIRONMENT_MAPPINGS, public_id),
        )
        return [str(row["agent_id"]) for row in rows]

    def working_environment_agents(self) -> dict[str, list[str]]:
        """Return every working environment ``publicId`` mapped to its sorted agent ids."""
        rows = self.conn.execute(
            f"SELECT DISTINCT record_key, agent_id FROM {_RECORDS} "
            f"WHERE mapping IN ({_WE_PLACEHOLDERS}) AND record_key IS NOT NULL "
            "ORDER BY record_key, agent_id",
            _WORKING_ENVIRONMENT_MAPPINGS,
        )
        result: dict[str, list[str]] = {}
        for row in rows:
            result.setdefault(str(row["record_key"]), []).append(str(row["agent_id"]))
        return result

    def _inventory_records(self, kind: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            f"SELECT record FROM {_INVENTORY} WHERE kind = ? ORDER BY _row_id", (kind,)
        )
        return [json.loads(row["record"]) for row in rows]

    def organizations(self) -> list[Organization]:
        """Return the cached organizations."""
        return [Organization.model_validate(r) for r in self._inventory_records(_ORGANIZATION)]

    def agents(self) -> list[ConsoleAgentInfo]:
        """Return the cached agents."""
        return [ConsoleAgentInfo.model_validate(r) for r in self._inventory_records(_AGENT)]

    def agents_named(self, name: str, *, scope: str | None) -> list[ConsoleAgentInfo]:
        """Return the cached agents called *name* (exact, case-sensitive) in *scope*.

        ``scope=None`` is the root account.  An agent listed under several organizations of
        the account appears once (the first row wins).
        """
        found: dict[str, ConsoleAgentInfo] = {}
        for agent in self.agents():
            if agent.name == name and agent.scope == scope:
                found.setdefault(agent.agent_id, agent)
        return list(found.values())

    def agent_scopes(self, agent_id: str) -> list[str | None]:
        """Return the distinct scopes of the cached agents with *agent_id*, in cache order.

        ``None`` is the root account.  An unknown id gives ``[]``.
        """
        scopes: list[str | None] = []
        for agent in self.agents():
            if agent.agent_id == agent_id and agent.scope not in scopes:
                scopes.append(agent.scope)
        return scopes

    def working_environments(self) -> list[ConsoleWorkingEnvironment]:
        """Return the cached working environments."""
        return [
            ConsoleWorkingEnvironment.model_validate(r)
            for r in self._inventory_records(_WORKING_ENVIRONMENT)
        ]

    def clear(self, agent_id: str | None = None) -> int:
        """Delete one agent's rows, or everything (inventory too) when *agent_id* is ``None``.

        Returns:
            The number of record rows deleted.
        """
        with self.conn:
            if agent_id is None:
                cursor = self.conn.execute(f"DELETE FROM {_RECORDS}")
                self.conn.execute(f"DELETE FROM {_COLLECTIONS}")
                self.conn.execute(f"DELETE FROM {_INVENTORY}")
                return cursor.rowcount
            return self._delete_agent(agent_id)

    def list_agents(self) -> list[str]:
        """Return the sorted ids of the agents with a collected snapshot."""
        rows = self.conn.execute(f"SELECT DISTINCT agent_id FROM {_COLLECTIONS} ORDER BY agent_id")
        return [str(row["agent_id"]) for row in rows]

    def is_collected(self, agent_id: str, mapping: str) -> bool:
        """Return whether *mapping* has been collected for *agent_id*."""
        row = self.conn.execute(
            f"SELECT 1 FROM {_COLLECTIONS} WHERE agent_id = ? AND mapping = ?",
            (agent_id, mapping),
        ).fetchone()
        return row is not None

    def collection_state(self, agent_id: str, mapping: str) -> tuple[Completeness, str | None]:
        """Return how completely *mapping* was last collected for *agent_id*, and why not.

        A mapping never collected, or collected before schema 2 recorded completeness,
        is :attr:`Completeness.UNKNOWN`.  The second item is the stored reason of an
        incomplete mapping (the exception type and field names, never values).
        """
        row = self.conn.execute(
            f"SELECT complete, problem FROM {_COLLECTIONS} WHERE agent_id = ? AND mapping = ?",
            (agent_id, mapping),
        ).fetchone()
        if row is None or row["complete"] is None:
            return Completeness.UNKNOWN, None
        if row["complete"]:
            return Completeness.COMPLETE, None
        return Completeness.INCOMPLETE, row["problem"]

    def is_stale(self, agent_id: str, ttl_days: int = 30) -> bool | None:
        """Return whether *agent_id*'s oldest collection is older than *ttl_days*.

        Returns ``None`` when nothing was collected for *agent_id*.  Age never
        affects routing; this only reports it (ADR-0026).
        """
        row = self.conn.execute(
            f"SELECT MIN(cached_at) AS oldest FROM {_COLLECTIONS} WHERE agent_id = ?",
            (agent_id,),
        ).fetchone()
        if row is None or row["oldest"] is None:
            return None
        oldest = datetime.fromisoformat(row["oldest"])
        return datetime.now(UTC) - oldest > timedelta(days=ttl_days)

    def agent_status(self, ttl_days: int = 30) -> list[OccmAgentStatus]:
        """Return the cache status of every agent with collected rows, by agent id.

        An agent is stale under the same rule as :meth:`is_stale`.
        """
        counts = {
            str(row["agent_id"]): int(row["n"])
            for row in self.conn.execute(
                f"SELECT agent_id, COUNT(*) AS n FROM {_RECORDS} GROUP BY agent_id"
            )
        }
        rows = self.conn.execute(
            f"SELECT agent_id, MIN(scope) AS scope, MIN(organization_id) AS organization_id, "
            f"MIN(cached_at) AS oldest, MAX(cached_at) AS newest, COUNT(*) AS mappings, "
            f"COUNT(complete) AS known, SUM(complete = 0) AS bad "
            f"FROM {_COLLECTIONS} GROUP BY agent_id ORDER BY agent_id"
        )
        now = datetime.now(UTC)
        result: list[OccmAgentStatus] = []
        for row in rows:
            oldest = datetime.fromisoformat(row["oldest"])
            if row["bad"]:
                completeness = Completeness.INCOMPLETE
            elif row["known"] < row["mappings"]:
                completeness = Completeness.UNKNOWN
            else:
                completeness = Completeness.COMPLETE
            result.append(
                OccmAgentStatus(
                    agent_id=str(row["agent_id"]),
                    scope=row["scope"],
                    organization_id=row["organization_id"],
                    oldest_cached_at=oldest,
                    newest_cached_at=datetime.fromisoformat(row["newest"]),
                    mapping_count=int(row["mappings"]),
                    record_count=counts.get(str(row["agent_id"]), 0),
                    is_stale=now - oldest > timedelta(days=ttl_days),
                    completeness=completeness,
                )
            )
        return result


def _record_key(record: dict[str, Any], identifier: Any) -> str | None:
    """Return the string key of *record* under the mapping's *identifier* field."""
    if not isinstance(identifier, str):
        return None
    value = record.get(identifier)
    return None if value is None else str(value)
