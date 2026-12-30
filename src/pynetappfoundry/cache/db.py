"""SQLite database operations for cluster metadata cache.

The per-model SQL tables are generated from the Pydantic models, so their
migrations are derived too (#1355, ADR-0018): ``_reconcile_schema`` compares each
table with what the models generate and creates, alters or recreates it.  A
fingerprint of the generated DDL is stored, so a model change is reconciled on the
next open even without a ``SCHEMA_VERSION`` bump.  Only the hand-written envelope
table and the first steps keep explicit migrations.

Completeness (#1353): the ``collectionstatus`` table is generated from
``CachedClusterMetadata.collection_status`` like every other model table, so an
existing database gets it from ``_reconcile_schema`` with no hand-written step
and no ``SCHEMA_VERSION`` bump.  Rows that predate it have no status; a path
with none reads ``UNKNOWN`` (:meth:`ClusterMetadataDB.completeness`), never
complete.

Previous versions:
- v14: reconcile generated tables with the models; v5-v13 became no-op steps.
- v4: dropped and recreated all per-model tables for nested-model columns
  (ADR-0011 / issue #444); cached data was lost.
- v3: removed unused ``_uuid_index`` table.
- v2: decomposed ``CachedClusterMetadata`` into per-model SQL tables.
- v1: single JSON blob.
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import BaseModel

from pynetappfoundry.cache._json import json_default
from pynetappfoundry.cache.db_schema import (
    ENVELOPE_DDL,
    TableSpec,
    _ensure_registry,
    _is_json_column,
    generate_cluster_name_index_ddl,
    generate_table_ddl,
    generate_uuid_column_index_ddl,
)
from pynetappfoundry.cache.query_engine import build_where_clause, parse_filters
from pynetappfoundry.db.base import SQLiteDB
from pynetappfoundry.utils.dict_path import get_dotted_attr, set_nested_value

if TYPE_CHECKING:
    from pynetappfoundry.cache._lazy import LazyClusterMetadata
    from pynetappfoundry.cache._metadata import CachedClusterMetadata
    from pynetappfoundry.cache.completeness import CollectionGap, Completeness
    from pynetappfoundry.core.config import Config

# Pattern for valid cluster names: alphanumeric, underscores, hyphens
# Must start with a letter, max 128 characters
_CLUSTER_NAME_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9_\-]{0,127}$")


def _validate_cluster_name(cluster_name: str) -> None:
    """Validate a cluster name to prevent SQL injection.

    Args:
        cluster_name: The cluster name to validate.

    Raises:
        ValueError: If the cluster name is invalid.
    """
    if not _CLUSTER_NAME_PATTERN.match(cluster_name):
        raise ValueError(
            f"Invalid cluster name: {cluster_name!r}. "
            "Cluster names must start with a letter, "
            "contain only alphanumeric characters, underscores, or hyphens, "
            "and be at most 128 characters."
        )


# ---------------------------------------------------------------------------
# Row conversion helpers
# ---------------------------------------------------------------------------


@functools.cache
def realtime_attrs(model_class: type[BaseModel]) -> frozenset[str]:
    """Return cache_attr names of realtime fields for a model class.

    The mapping is found by the class object, not its name: two models may share a name
    (#1345).  Uses deferred import of ``model_registry`` to avoid circular imports.
    The ``functools.cache`` ensures each model class is resolved only once.
    """
    from pynetappfoundry.cache._registry import model_registry

    mapping = model_registry.get_mapping_by_model_class(model_class)
    if mapping is None:
        return frozenset()
    return frozenset(f.cache_attr for f in mapping.realtime_fields())


@functools.cache
def all_realtime_attrs() -> frozenset[str]:
    """Return all realtime cache_attr names across all registered models."""
    from pynetappfoundry.cache._registry import model_registry

    attrs: set[str] = set()
    for mapping in model_registry.mappings.values():
        attrs.update(f.cache_attr for f in mapping.realtime_fields())
    return frozenset(attrs)


def _nested_exclude(exclude: frozenset[str], field_name: str) -> dict[str, Any]:
    """Build a pydantic ``exclude`` mapping for dotted realtime attrs under *field_name*.

    ``{"active_directory.password"}`` with ``field_name="active_directory"`` gives
    ``{"password": True}``; deeper paths nest (``{"a": {"b": True}}``).
    """
    result: dict[str, Any] = {}
    prefix = f"{field_name}."
    for attr in exclude:
        if not attr.startswith(prefix):
            continue
        parts = attr[len(prefix) :].split(".")
        node = result
        for part in parts[:-1]:
            child = node.setdefault(part, {})
            if child is True:  # a shallower path already excludes the whole subtree
                break
            node = child
        else:
            node[parts[-1]] = True
    return result


def _model_to_row(
    model_instance: BaseModel,
    model_class: type[BaseModel],
    exclude: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Convert a Pydantic model instance to a dict suitable for SQL INSERT.

    Scalar fields are passed through.  ``list``/``dict``/sub-model fields
    are serialised to JSON strings.  Any extra fields (from ``extra="allow"``)
    are collected into the ``_extra_json`` column.

    Args:
        model_instance: The Pydantic model to convert.
        model_class: The model's class (for field introspection).
        exclude: Field names to skip (e.g. realtime fields). Dotted names
            (``"active_directory.password"``) are stripped from the JSON of
            the matching sub-model column.
    """
    row: dict[str, Any] = {}
    known_fields = set(model_class.model_fields)

    for field_name, field_info in model_class.model_fields.items():
        if field_name in exclude:
            continue
        value = getattr(model_instance, field_name)
        if _is_json_column(field_info.annotation):
            # Serialize list/dict/sub-model to JSON
            nested = _nested_exclude(exclude, field_name) if exclude else {}
            if isinstance(value, BaseModel):
                row[field_name] = value.model_dump_json(exclude=nested or None)
            elif isinstance(value, list):
                row[field_name] = json.dumps(
                    [
                        item.model_dump(mode="json", exclude=nested or None)
                        if isinstance(item, BaseModel)
                        else item
                        for item in value
                    ]
                )
            elif isinstance(value, dict):
                row[field_name] = json.dumps(value, default=json_default)
            else:
                row[field_name] = json.dumps(value, default=json_default)
        elif isinstance(value, datetime):
            row[field_name] = value.isoformat()
        elif isinstance(value, bool):
            row[field_name] = int(value)
        else:
            row[field_name] = value

    # Collect extra fields
    extra_data: dict[str, Any] = {}
    for attr_name in model_instance.model_fields_set | set(model_instance.__pydantic_extra__ or {}):
        if attr_name not in known_fields:
            extra_data[attr_name] = getattr(model_instance, attr_name)

    row["_extra_json"] = json.dumps(extra_data, default=json_default) if extra_data else None
    return row


def _row_to_model(
    row: dict[str, Any],
    model_class: type[BaseModel],
) -> BaseModel:
    """Convert a SQL row dict back to a Pydantic model instance.

    Reverses ``_model_to_row``: JSON columns are parsed, booleans are
    coerced from int, and extra fields from ``_extra_json`` are merged.
    """
    kwargs: dict[str, Any] = {}

    for field_name, field_info in model_class.model_fields.items():
        value = row.get(field_name)
        if value is None:
            continue
        if _is_json_column(field_info.annotation):
            kwargs[field_name] = json.loads(value) if isinstance(value, str) else value
        else:
            kwargs[field_name] = value

    # Merge extra fields
    extra_json = row.get("_extra_json")
    if extra_json:
        extra = json.loads(extra_json) if isinstance(extra_json, str) else extra_json
        kwargs.update(extra)

    return model_class.model_validate(kwargs)


# ---------------------------------------------------------------------------
# Metadata path helpers
# ---------------------------------------------------------------------------


def _row_strip_keys(model_class: type[BaseModel]) -> set[str]:
    """Return the DB-only row keys to drop before building ``model_class``.

    ``_row_id`` is always dropped. ``cluster_name`` is the foreign key added
    to every table, so it is dropped only when the model does not declare it
    itself.
    """
    strip_keys = {"_row_id"}
    if "cluster_name" not in model_class.model_fields:
        strip_keys.add("cluster_name")
    return strip_keys


def _query_registry_subset(
    conn: sqlite3.Connection,
    cluster_name: str,
    registry_subset: dict[str, Any],
) -> dict[str, Any]:
    """Query a subset of registry tables and build a kwargs dict.

    Shared helper used by both :meth:`ClusterMetadataDB._reconstruct_metadata`
    and :class:`LazyClusterMetadata._load_field_group`.

    Args:
        conn: Open SQLite connection with ``row_factory = sqlite3.Row``.
        cluster_name: Cluster name to filter rows.
        registry_subset: ``{metadata_path: TableSpec}`` entries to query.

    Returns:
        Nested dict suitable for ``CachedClusterMetadata.model_validate()``.
    """
    root_kwargs: dict[str, Any] = {}

    for path, spec in registry_subset.items():
        cursor = conn.execute(
            f"SELECT * FROM {spec.table_name} WHERE cluster_name = ?",
            (cluster_name,),
        )
        rows = [dict(r) for r in cursor.fetchall()]

        strip_keys = _row_strip_keys(spec.model_class)

        if spec.is_list:
            models = [
                _row_to_model(
                    {k: v for k, v in row.items() if k not in strip_keys},
                    spec.model_class,
                )
                for row in rows
            ]
            set_nested_value(root_kwargs, path, models)
        else:
            if rows:
                row = rows[0]
                model = _row_to_model(
                    {k: v for k, v in row.items() if k not in strip_keys},
                    spec.model_class,
                )
                set_nested_value(root_kwargs, path, model)

    return root_kwargs


# ---------------------------------------------------------------------------
# ClusterMetadataDB
# ---------------------------------------------------------------------------


def schema_statements(registry: dict[str, TableSpec]) -> list[tuple[str, str]]:
    """Return the ``(name, DDL)`` statements ``_create_schema`` runs, in order.

    Shared with ``_schema_fingerprint`` so the fingerprint covers exactly what a fresh
    database executes.
    """
    statements: list[tuple[str, str]] = [("cluster_metadata", ENVELOPE_DDL)]
    for spec in registry.values():
        name = spec.table_name
        statements.append((name, generate_table_ddl(name, spec.model_class)))
        statements.append((f"{name}.cluster_name_index", generate_cluster_name_index_ddl(name)))
        if spec.has_uuid:
            statements.append((f"{name}.uuid_index", generate_uuid_column_index_ddl(name)))
    return statements


_FINGERPRINT_TABLE = "_schema_fingerprint"
#: Tables the schema reconciliation never touches: the hand-written envelope and bookkeeping.
_HAND_WRITTEN_TABLES = frozenset(
    {"cluster_metadata", "_schema_version", _FINGERPRINT_TABLE, "sqlite_sequence"}
)

#: ``(name, type, notnull, default, primary_key)`` of one column, from ``PRAGMA table_info``.
_Column = tuple[str, str, int, str | None, int]


def _quote(identifier: str) -> str:
    """Return *identifier* as a quoted SQL identifier."""
    return '"' + identifier.replace('"', '""') + '"'


def _table_columns(conn: sqlite3.Connection, table: str) -> set[_Column]:
    """Return the columns of *table* as comparable tuples."""
    return {
        (str(r[1]), str(r[2]), int(r[3]), None if r[4] is None else str(r[4]), int(r[5]))
        for r in conn.execute(f"PRAGMA table_info({_quote(table)})")
    }


def _only_missing_nullable(have: set[_Column], wanted: set[_Column]) -> bool:
    """True if *have* differs from *wanted* only by nullable, non-key columns it lacks."""
    return have <= wanted and all(c[2] == 0 and c[4] == 0 for c in wanted - have)


def _column_ddl(column: _Column) -> str:
    """Return the column definition for ``ALTER TABLE ... ADD COLUMN``."""
    name, sql_type, _notnull, default, _pk = column
    suffix = "" if default is None else f" DEFAULT {default}"
    return f"{_quote(name)} {sql_type}{suffix}"


def _schema_fingerprint(registry: dict[str, TableSpec]) -> str:
    """Return a sha256 of every statement a fresh database runs."""
    digest = hashlib.sha256()
    for name, statement in schema_statements(registry):
        digest.update(f"{name}\n{statement}\n".encode())
    return digest.hexdigest()


class ClusterMetadataDB(SQLiteDB):
    """SQLite database for caching cluster metadata.

    Schema v3 decomposes CachedClusterMetadata into per-model SQL tables.
    The ``_uuid_index`` SQL table was removed in v3 (UUID resolution uses
    the in-memory ``CachedClusterMetadata.uuid_index``, which was removed in
    #1379; ADR-0005 is superseded by ADR-0032).
    The public ``get``/``set``/``clear`` API is preserved.

    Note: Change history is stored in a separate database (CacheHistoryDB)
    for data safety and isolation.
    """

    SCHEMA_VERSION: ClassVar[int] = 14
    REBUILDABLE: ClassVar[bool] = True
    TABLE_NAME: ClassVar[str] = "cluster_metadata"

    @staticmethod
    def default_path(config: Config) -> Path:
        """Return the cache file path for *config*, without creating anything."""
        return Path(config.config_dir) / ".cache" / "cluster_metadata.db"

    def __init__(
        self,
        db_path: Path | str | None = None,
        config: Config | None = None,
    ) -> None:
        """Initialize the metadata cache database.

        Args:
            db_path: Direct path to database file (for testing).
            config: Configuration object. If provided, uses
                   {config_dir}/.cache/cluster_metadata.db.

        Raises:
            ValueError: If neither db_path nor config is provided.
        """
        self._config = config
        if db_path:
            self.db_path = db_path
        elif config:
            self.db_path = self.default_path(config)
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            raise ValueError("Either db_path or config must be provided")

        is_uri = isinstance(self.db_path, str) and str(self.db_path).startswith("file:")
        self.conn = sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES, uri=is_uri)
        self.conn.row_factory = sqlite3.Row
        self._registry = _ensure_registry()
        self._migrate_old_schema_info()
        self._init_db()

    def _migrate_old_schema_info(self) -> None:
        """Migrate from old schema_info table to _schema_version if needed."""
        cursor = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_info'"
        )
        if cursor.fetchone() is not None:
            self.conn.execute("DROP TABLE schema_info")

    # ------------------------------------------------------------------
    # Schema creation (new DB)
    # ------------------------------------------------------------------

    def _create_schema(self) -> None:
        """Create all tables for a fresh database at the current ``SCHEMA_VERSION``."""
        for _name, statement in schema_statements(self._registry):
            self.conn.execute(statement)
        self._store_fingerprint()

    def _clear_envelope(self) -> None:
        """Delete every ``cluster_metadata`` envelope row.

        ``_reconcile_schema`` and any migration that changes the schema call
        this when something actually changed, so
        ``has_entry`` is false and ``get`` returns ``None`` until the cluster
        is refetched.  Without it the envelope survives, ``has_entry`` stays
        true and ``get`` rebuilds a model from defaults as if it were cached.
        The cache is rebuild-tolerant (ADR-0018), so a refetch is the intended
        recovery (#1330).

        Per-model child rows are left alone, as in v4/v9/v11: ``set`` calls
        ``_delete_model_data`` before re-inserting, so stale child rows are
        replaced on the next store and are unreachable without an envelope row.
        """
        self.conn.execute("DELETE FROM cluster_metadata")

    # ------------------------------------------------------------------
    # Migrations
    #
    # The generated per-model tables are not migrated by hand: ``_reconcile_schema``
    # (step v14, and again on open whenever the models changed) compares each table
    # with what the models generate.  Only the hand-written envelope table and the
    # steps that must run before reconciliation stay explicit.
    # ------------------------------------------------------------------

    def _upgrade_to_v2(self) -> None:
        """Convert the v1 envelope (JSON blob) to the v2 envelope.

        Drops the ``metadata_json`` column.  The v1 payload is not parsed: the
        per-model tables are created by ``_reconcile_schema`` and v4 threw this data
        away anyway.  Parsing it with the current models failed on a real v1 file
        (its ``cloud`` field was a dict), so v2 only reshapes the envelope.
        """
        columns = {row[1] for row in self.conn.execute("PRAGMA table_info(cluster_metadata)")}
        if "metadata_json" not in columns:
            raise ValueError(
                "cluster_metadata has no metadata_json column, so this is not a v1 cache file"
            )
        # SQLite doesn't support DROP COLUMN before 3.35, so rebuild the table.
        self.conn.execute("ALTER TABLE cluster_metadata RENAME TO _old_cluster_metadata")
        self.conn.execute(ENVELOPE_DDL)
        self.conn.execute(
            "INSERT INTO cluster_metadata (cluster_name, cached_at, cache_version) "
            "SELECT cluster_name, cached_at, cache_version FROM _old_cluster_metadata"
        )
        self.conn.execute("DROP TABLE _old_cluster_metadata")

    def _upgrade_to_v3(self) -> None:
        """Remove the unused _uuid_index table (never queried in production)."""
        self.conn.execute("DROP TABLE IF EXISTS _uuid_index")

    def _upgrade_to_v4(self) -> None:
        """Drop and recreate per-model tables for nested model columns.

        The nested-model refactoring changed column names (flat
        ``ip_address`` → nested sub-model ``ip`` serialised as JSON).
        Existing cached data is incompatible, so we drop all model
        tables, recreate them with the new schema, and clear the
        envelope table so collectors know a fresh run is needed.
        """
        for spec in self._registry.values():
            self.conn.execute(f"DROP TABLE IF EXISTS {spec.table_name}")
        for spec in self._registry.values():
            self.conn.execute(generate_table_ddl(spec.table_name, spec.model_class))
            self.conn.execute(generate_cluster_name_index_ddl(spec.table_name))
            if spec.has_uuid:
                self.conn.execute(generate_uuid_column_index_ddl(spec.table_name))
        self._clear_envelope()

    def _schema_derived_noop(self) -> None:
        """No-op: the schema change this step once made is covered by ``_reconcile_schema``.

        v5 to v13 each hand-wrote one change to a generated table (a column added, a
        table created, reshaped or dropped, and a backfill).  Step v14 derives the
        same result from the models for a database at any of those versions, so the
        steps do nothing.  The names stay so the step sequence is unbroken
        (``SQLiteDB._run_upgrades`` needs one method per version).  The data the
        v10 backfill copied is not preserved: the envelope is cleared whenever a
        table changes, so the cluster is refetched (ADR-0018).
        """

    _upgrade_to_v5 = _schema_derived_noop
    _upgrade_to_v6 = _schema_derived_noop
    _upgrade_to_v7 = _schema_derived_noop
    _upgrade_to_v8 = _schema_derived_noop
    _upgrade_to_v9 = _schema_derived_noop
    _upgrade_to_v10 = _schema_derived_noop
    _upgrade_to_v11 = _schema_derived_noop
    _upgrade_to_v12 = _schema_derived_noop
    _upgrade_to_v13 = _schema_derived_noop

    def _upgrade_to_v14(self) -> None:
        """Reconcile every generated table with the models (#1355)."""
        self._reconcile_schema()

    # ------------------------------------------------------------------
    # Schema reconciliation (generated tables)
    # ------------------------------------------------------------------

    def _init_db(self) -> None:
        """Run the version migrations, then reconcile if the models changed.

        A model change without a ``SCHEMA_VERSION`` bump changes the generated DDL
        and so its fingerprint; the stored fingerprint then differs and the tables
        are reconciled in one transaction.  Failures raise ``SchemaUpgradeError``.
        """
        super()._init_db()
        expected = _schema_fingerprint(self._registry)
        if self._stored_fingerprint() == expected:
            return
        try:
            with self._transaction():
                if self._stored_fingerprint() != expected:
                    self._reconcile_schema()
        except Exception as e:
            raise self._schema_error(
                f"Failed to reconcile the cache schema with the models: {e}"
            ) from e

    def _stored_fingerprint(self) -> str | None:
        """Return the stored schema fingerprint, or None if there is none."""
        cursor = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (_FINGERPRINT_TABLE,),
        )
        if cursor.fetchone() is None:
            return None
        row = self.conn.execute(f"SELECT fingerprint FROM {_FINGERPRINT_TABLE}").fetchone()
        return None if row is None else str(row[0])

    def _store_fingerprint(self) -> None:
        """Record the fingerprint of the schema the models generate."""
        self.conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_FINGERPRINT_TABLE} (fingerprint TEXT NOT NULL)"
        )
        self.conn.execute(f"DELETE FROM {_FINGERPRINT_TABLE}")
        self.conn.execute(
            f"INSERT INTO {_FINGERPRINT_TABLE} (fingerprint) VALUES (?)",
            (_schema_fingerprint(self._registry),),
        )

    def _reconcile_schema(self) -> bool:
        """Make every generated table match what the models generate.

        Run inside a transaction.  A missing table is created, a table that only
        lacks nullable columns gets them with ``ALTER TABLE``, and any other
        difference (a removed or retyped column, a new required column) drops and
        recreates the table, as ADR-0018 allows for a rebuildable cache.  Tables
        the models no longer generate are dropped.  The envelope is cleared only
        when something changed, so ``has_entry`` is false and ``get`` returns
        ``None`` until the cluster is refetched (#1330).  The hand-written
        envelope and version tables are left alone.

        Returns:
            True if any table was created, altered, recreated or dropped.
        """
        changed = False
        scratch = sqlite3.connect(":memory:")
        try:
            existing = {
                row[0]
                for row in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            for spec in self._registry.values():
                name = spec.table_name
                ddl = generate_table_ddl(name, spec.model_class)
                if name not in existing:
                    self.conn.execute(ddl)
                    changed = True
                else:
                    scratch.execute(ddl)
                    wanted = _table_columns(scratch, name)
                    have = _table_columns(self.conn, name)
                    if have != wanted:
                        changed = True
                        if _only_missing_nullable(have, wanted):
                            for column in wanted - have:
                                self.conn.execute(
                                    f"ALTER TABLE {_quote(name)} ADD COLUMN {_column_ddl(column)}"
                                )
                        else:
                            self.conn.execute(f"DROP TABLE {_quote(name)}")
                            self.conn.execute(ddl)
                self.conn.execute(generate_cluster_name_index_ddl(name))
                if spec.has_uuid:
                    self.conn.execute(generate_uuid_column_index_ddl(name))
            wanted_tables = {spec.table_name for spec in self._registry.values()}
            for orphan in sorted(existing - wanted_tables - _HAND_WRITTEN_TABLES):
                if not orphan.startswith("sqlite_"):
                    self.conn.execute(f"DROP TABLE {_quote(orphan)}")
                    changed = True
        finally:
            scratch.close()
        if changed:
            self._clear_envelope()
        self._store_fingerprint()
        return changed

    # ------------------------------------------------------------------
    # Internal: decompose metadata into tables
    # ------------------------------------------------------------------

    def _insert_model_data(
        self,
        cluster_name: str,
        metadata: CachedClusterMetadata,
    ) -> None:
        """Walk TABLE_REGISTRY and insert model data into per-model tables."""
        for path, spec in self._registry.items():
            data = get_dotted_attr(metadata, path, strict=True)
            rt = realtime_attrs(spec.model_class)

            if spec.is_list:
                if not data:
                    continue
                rows = [_model_to_row(item, spec.model_class, rt) for item in data]
                for row in rows:
                    row["cluster_name"] = cluster_name
                self._bulk_insert(spec.table_name, rows)
            else:
                # Singleton
                row = _model_to_row(data, spec.model_class, rt)
                row["cluster_name"] = cluster_name
                self._bulk_insert(spec.table_name, [row])

    def _bulk_insert(self, table_name: str, rows: list[dict[str, Any]]) -> None:
        """Insert multiple rows into a table using executemany."""
        if not rows:
            return
        columns = list(rows[0].keys())
        placeholders = ", ".join("?" for _ in columns)
        col_names = ", ".join(f'"{c}"' for c in columns)
        sql = f"INSERT INTO {table_name} ({col_names}) VALUES ({placeholders})"
        values = [tuple(row[c] for c in columns) for row in rows]
        self.conn.executemany(sql, values)

    # ------------------------------------------------------------------
    # Internal: reconstruct metadata from tables
    # ------------------------------------------------------------------

    def _reconstruct_metadata(
        self,
        cluster_name: str,
        envelope: dict[str, str],
    ) -> CachedClusterMetadata:
        """Read all model tables and rebuild a CachedClusterMetadata."""
        from pynetappfoundry.cache._metadata import CachedClusterMetadata

        root_kwargs: dict[str, Any] = {
            "cluster_name": cluster_name,
            "cached_at": envelope["cached_at"],
            "cache_version": envelope["cache_version"],
        }

        data_kwargs = _query_registry_subset(self.conn, cluster_name, self._registry)
        root_kwargs.update(data_kwargs)

        return CachedClusterMetadata.model_validate(root_kwargs)

    # ------------------------------------------------------------------
    # Internal: delete model data for a cluster
    # ------------------------------------------------------------------

    def _delete_model_data(self, cluster_name: str) -> None:
        """Delete all model rows for a cluster from every table."""
        for spec in self._registry.values():
            self.conn.execute(
                f"DELETE FROM {spec.table_name} WHERE cluster_name = ?",
                (cluster_name,),
            )

    def _delete_all_model_data(self) -> None:
        """Delete all model rows from every table."""
        for spec in self._registry.values():
            self.conn.execute(f"DELETE FROM {spec.table_name}")

    # ------------------------------------------------------------------
    # Public API — preserved interface
    # ------------------------------------------------------------------

    def get(self, cluster_name: str) -> CachedClusterMetadata | None:
        """Retrieve cached metadata for a cluster.

        Args:
            cluster_name: Name of the cluster.

        Returns:
            CachedClusterMetadata if found, None otherwise.

        Raises:
            ValueError: If cluster_name is invalid.
        """
        _validate_cluster_name(cluster_name)
        cursor = self.conn.execute(
            "SELECT cluster_name, cached_at, cache_version "
            "FROM cluster_metadata WHERE cluster_name = ?",
            (cluster_name,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        return self._reconstruct_metadata(cluster_name, dict(row))

    def get_lazy(self, cluster_name: str) -> LazyClusterMetadata | None:
        """Retrieve a lazy-loading proxy for cached metadata.

        Only the envelope table is queried.  Data field groups are loaded
        from the database on first attribute access via :class:`DataSource`.

        Args:
            cluster_name: Name of the cluster.

        Returns:
            LazyClusterMetadata proxy if found, None otherwise.

        Raises:
            ValueError: If cluster_name is invalid.
        """
        _validate_cluster_name(cluster_name)
        cursor = self.conn.execute(
            "SELECT cluster_name, cached_at, cache_version "
            "FROM cluster_metadata WHERE cluster_name = ?",
            (cluster_name,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        envelope = dict(row)
        if self._config is None:
            msg = (
                "ClusterMetadataDB.get_lazy() requires the DB to be "
                "constructed with a Config instance so the underlying "
                "LazyClusterMetadata can build a DataSource. "
                "Pass config=... to ClusterMetadataDB()."
            )
            raise ValueError(msg)
        # Build a DataSource that shares THIS open connection for cache
        # reads, so the lazy proxy hits the same in-memory/test database
        # as the caller instead of opening a second one under a fresh
        # ``OntapBackend._cache_db``.
        from pynetappfoundry.cache._lazy import LazyClusterMetadata
        from pynetappfoundry.data.source import DataSource

        data_source = DataSource(self._config)
        backend = data_source._get_backend("ontap")
        backend._cache_db = self  # type: ignore[attr-defined]
        lazy = LazyClusterMetadata(
            cluster_name=cluster_name,
            cached_at=envelope["cached_at"],
            cache_version=envelope["cache_version"],
            config=self._config,
        )
        lazy._data_source = data_source
        return lazy

    def set(self, cluster_name: str, metadata: CachedClusterMetadata) -> None:
        """Store or update cached metadata for a cluster.

        Decomposes the metadata into per-model tables within a single
        transaction.

        Args:
            cluster_name: Name of the cluster.
            metadata: Metadata to cache.

        Raises:
            ValueError: If cluster_name is invalid.
        """
        _validate_cluster_name(cluster_name)
        with self.conn:
            # Upsert envelope
            self.conn.execute(
                "INSERT OR REPLACE INTO cluster_metadata "
                "(cluster_name, cached_at, cache_version) VALUES (?, ?, ?)",
                (
                    cluster_name,
                    metadata.cached_at.isoformat(),
                    metadata.cache_version,
                ),
            )
            # Delete old model rows then re-insert
            self._delete_model_data(cluster_name)
            self._insert_model_data(cluster_name, metadata)

    def clear(self, cluster_name: str | None = None) -> int:
        """Clear cached metadata.

        Args:
            cluster_name: If provided, clear only this cluster.
                         If None, clear all cached data.

        Returns:
            Number of envelope rows deleted.

        Raises:
            ValueError: If cluster_name is provided but invalid.
        """
        with self.conn:
            if cluster_name:
                _validate_cluster_name(cluster_name)
                self._delete_model_data(cluster_name)
                cursor = self.conn.execute(
                    "DELETE FROM cluster_metadata WHERE cluster_name = ?",
                    (cluster_name,),
                )
            else:
                self._delete_all_model_data()
                cursor = self.conn.execute("DELETE FROM cluster_metadata")
            return cursor.rowcount

    def is_stale(self, cluster_name: str, ttl_days: int = 30) -> bool | None:
        """Check if cached data is stale (optimized — envelope only).

        Args:
            cluster_name: Name of the cluster.
            ttl_days: Number of days before cache is considered stale.

        Returns:
            True if stale, False if fresh, None if not cached.

        Raises:
            ValueError: If cluster_name is invalid.
        """
        _validate_cluster_name(cluster_name)
        cursor = self.conn.execute(
            "SELECT cached_at FROM cluster_metadata WHERE cluster_name = ?",
            (cluster_name,),
        )
        row = cursor.fetchone()
        if row is None:
            return None

        cached_at_str = row["cached_at"]
        if cached_at_str.endswith("Z"):
            cached_at_str = cached_at_str[:-1] + "+00:00"
        if "+" not in cached_at_str and "-" not in cached_at_str[-6:]:
            cached_at = datetime.fromisoformat(cached_at_str).replace(tzinfo=UTC)
        else:
            cached_at = datetime.fromisoformat(cached_at_str)

        age = datetime.now(UTC) - cached_at
        return age.days > ttl_days

    def has_entry(self, cluster_name: str) -> bool:
        """Return whether *cluster_name* has an envelope row (envelope only, no model reads).

        Raises:
            ValueError: If cluster_name is invalid.
        """
        _validate_cluster_name(cluster_name)
        row = self.conn.execute(
            "SELECT 1 FROM cluster_metadata WHERE cluster_name = ?", (cluster_name,)
        ).fetchone()
        return row is not None

    def list_clusters(self) -> list[dict[str, str]]:
        """List all cached clusters with cache info.

        Returns:
            List of dicts with cluster_name, cached_at, cache_version.
        """
        cursor = self.conn.execute(
            "SELECT cluster_name, cached_at, cache_version FROM cluster_metadata"
        )
        return [dict(row) for row in cursor.fetchall()]

    def get_status(self, ttl_days: int = 30) -> list[dict[str, str | int | bool]]:
        """Get cache status for all clusters.

        Args:
            ttl_days: Number of days before cache is considered stale.

        Returns:
            List of dicts with cluster info and staleness status.
        """
        clusters = self.list_clusters()
        result: list[dict[str, str | int | bool]] = []
        for cluster in clusters:
            cached_at_str = cluster["cached_at"]
            if cached_at_str.endswith("Z"):
                cached_at_str = cached_at_str[:-1] + "+00:00"
            if "+" not in cached_at_str and "-" not in cached_at_str[-6:]:
                cached_at = datetime.fromisoformat(cached_at_str).replace(tzinfo=UTC)
            else:
                cached_at = datetime.fromisoformat(cached_at_str)
            age = datetime.now(UTC) - cached_at
            result.append(
                {
                    "cluster_name": cluster["cluster_name"],
                    "cached_at": cluster["cached_at"],
                    "cache_version": cluster["cache_version"],
                    "age_days": age.days,
                    "is_stale": age.days > ttl_days,
                    "completeness": self._cluster_completeness(cluster["cluster_name"]).value,
                }
            )
        return result

    # ------------------------------------------------------------------
    # Completeness (#1353)
    # ------------------------------------------------------------------

    def _statuses(self, cluster_name: str) -> list[Any]:
        """Return the stored ``CollectionStatus`` rows of *cluster_name*."""
        from pynetappfoundry.cache.completeness import COLLECTION_STATUS_PATH

        spec = self._registry[COLLECTION_STATUS_PATH]
        rows = self.conn.execute(
            f"SELECT * FROM {spec.table_name} WHERE cluster_name = ?", (cluster_name,)
        ).fetchall()
        strip = _row_strip_keys(spec.model_class)
        return [
            _row_to_model({k: v for k, v in dict(row).items() if k not in strip}, spec.model_class)
            for row in rows
        ]

    def completeness(self, cluster_name: str, path: str) -> Completeness:
        """Return whether *path* of *cluster_name* is known to hold everything.

        A path with no stored status (a cache written before completeness was
        recorded, or a path the refresh never recorded) is UNKNOWN, never complete.

        Raises:
            ValueError: If cluster_name is invalid.
        """
        from pynetappfoundry.cache.completeness import Completeness

        _validate_cluster_name(cluster_name)
        for status in self._statuses(cluster_name):
            if status.metadata_path == path:
                return Completeness(status.completeness)
        return Completeness.UNKNOWN

    def collection_gaps(self, cluster_name: str, paths: Iterable[str]) -> list[CollectionGap]:
        """Return the gaps among *paths*: every one not known to be complete.

        Raises:
            ValueError: If cluster_name is invalid.
        """
        from pynetappfoundry.cache.completeness import gaps_for

        _validate_cluster_name(cluster_name)
        return gaps_for(cluster_name, self._statuses(cluster_name), paths)

    def _cluster_completeness(self, cluster_name: str) -> Completeness:
        """Return the worst completeness across every data path of a cluster."""
        from pynetappfoundry.cache.completeness import (
            COLLECTION_STATUS_PATH,
            Completeness,
            worst,
        )

        by_path = {s.metadata_path: s.completeness for s in self._statuses(cluster_name)}
        return worst(
            by_path.get(path, Completeness.UNKNOWN)
            for path in self._registry
            if path != COLLECTION_STATUS_PATH
        )

    # ------------------------------------------------------------------
    # New public methods
    # ------------------------------------------------------------------

    def query_model(
        self,
        cluster_name: str,
        model_name: str,
        **filters: Any,
    ) -> list[BaseModel]:
        """Query a specific model table with optional equality filters.

        Args:
            cluster_name: Name of the cluster.
            model_name: The metadata_path key (e.g. ``"storage.volumes"``).
            **filters: Field-name=value equality filters.

        Returns:
            List of deserialized model instances.

        Raises:
            ValueError: If cluster_name is invalid or model_name not found.
        """
        _validate_cluster_name(cluster_name)
        spec = self._registry.get(model_name)
        if spec is None:
            raise ValueError(f"Unknown model name: {model_name!r}")

        conditions = ['"cluster_name" = ?']
        params: list[Any] = [cluster_name]
        for col, val in filters.items():
            if col not in spec.model_class.model_fields:
                raise ValueError(f"Unknown field {col!r} on {spec.model_class.__name__}")
            conditions.append(f'"{col}" = ?')
            params.append(val)

        sql = f"SELECT * FROM {spec.table_name} WHERE {' AND '.join(conditions)}"
        cursor = self.conn.execute(sql, params)
        rows = [dict(r) for r in cursor.fetchall()]

        strip_keys = _row_strip_keys(spec.model_class)
        return [
            _row_to_model(
                {k: v for k, v in row.items() if k not in strip_keys},
                spec.model_class,
            )
            for row in rows
        ]

    def query_with_filters(
        self,
        cluster_name: str,
        model_name: str,
        filters: list[str],
    ) -> list[BaseModel]:
        """Query a model table with expressive filter expressions.

        Supports equality, comparison, in/not in, null checks, and
        nested JSON field filtering via ``json_extract()``.

        ``!=`` and ``not in`` also match rows whose field is missing or
        NULL (a missing value is not equal to, and not in, anything).

        Filter expression format::

            name = 'vol1'
            autosize.mode != 'grow_shrink'
            size > 1073741824
            state in ('online', 'mixed')
            comment = null

        Multiple filters are AND-joined.

        Args:
            cluster_name: Name of the cluster.
            model_name: The metadata_path key (e.g. ``"storage.volumes"``).
            filters: List of filter expression strings.

        Returns:
            List of deserialized model instances matching all filters.

        Raises:
            ValueError: If cluster_name is invalid, model_name not found,
                or a filter expression is malformed.
        """
        _validate_cluster_name(cluster_name)
        spec = self._registry.get(model_name)
        if spec is None:
            raise ValueError(f"Unknown model name: {model_name!r}")

        parsed = parse_filters(filters)
        where_clause, params = build_where_clause(
            parsed,
            spec.model_class,
            cluster_name=cluster_name,
        )

        sql = f"SELECT * FROM {spec.table_name}"
        if where_clause:
            sql = f"{sql} {where_clause}"

        cursor = self.conn.execute(sql, params)
        rows = [dict(r) for r in cursor.fetchall()]

        strip_keys = _row_strip_keys(spec.model_class)
        return [
            _row_to_model(
                {k: v for k, v in row.items() if k not in strip_keys},
                spec.model_class,
            )
            for row in rows
        ]

    def export_json(self, cluster_name: str) -> str | None:
        """Export cluster metadata as a JSON string.

        Args:
            cluster_name: Name of the cluster.

        Returns:
            JSON string or None if cluster not found.
        """
        metadata = self.get(cluster_name)
        if metadata is None:
            return None
        return metadata.model_dump_json()

    def import_json(self, cluster_name: str, json_str: str) -> None:
        """Import cluster metadata from a JSON string.

        Args:
            cluster_name: Name of the cluster.
            json_str: JSON string of CachedClusterMetadata.
        """
        from pynetappfoundry.cache._metadata import CachedClusterMetadata

        metadata = CachedClusterMetadata.model_validate_json(json_str)
        self.set(cluster_name, metadata)
