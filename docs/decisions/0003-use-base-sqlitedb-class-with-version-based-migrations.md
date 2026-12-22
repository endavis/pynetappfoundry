---
title: "ADR-0003: Use base SQLiteDB class with version-based migrations"
description: Create a base SQLiteDB class, inherited by all SQLite database classes, that provides schema-version tracking and convention-based `_upgrade_to_v{N}` migration methods.
date: 2026-02-09
audience:
  - contributors
tags:
  - adr
---

# ADR-0003: Use base SQLiteDB class with version-based migrations

## Status

Accepted

## Context

The project has multiple SQLite database classes (AzEventsDB, MetricDB, EmsEventsDB, ClusterMetadataDB) each with their own ad-hoc schema initialization and migration logic. This leads to:
- Inconsistent migration approaches
- Duplicated boilerplate code
- No unified version tracking

## Decision

Create a base `SQLiteDB` class that all SQLite database classes inherit from. The base class provides:
- Version tracking via `_schema_version` table
- Convention-based upgrade methods (`_upgrade_to_v{N}`)
- Automatic sequential migration on database open

### API Design

```python
class SQLiteDB(ABC):
    SCHEMA_VERSION: ClassVar[int] = 1

    def _init_db(self) -> None:          # Call in __init__
    def _create_schema(self) -> None:     # Subclass implements
    def _upgrade_to_v2(self, conn) -> None:  # Subclass implements as needed
```

## Rationale

1. **Unified migration approach**: A base class ensures consistent behavior across all database classes.

2. **Convention over configuration**: Using method naming convention (`_upgrade_to_v2`, `_upgrade_to_v3`) allows automatic discovery without decorator/registration overhead.

3. **Backwards compatibility**: Existing databases without version tables are detected and treated as v1, allowing smooth migration path.

4. **Atomic upgrades**: Schema creation plus the version write, and each version upgrade, run in one explicit `BEGIN IMMEDIATE` ... `COMMIT` transaction (`SQLiteDB._transaction()`), with `ROLLBACK` on error. Python's default `sqlite3` handling opens a transaction only before `INSERT`, `UPDATE`, `DELETE` and `REPLACE`, so `with conn:` alone left `CREATE`, `ALTER` and `DROP` committed on failure (issue #1301). The connection's `isolation_level` is restored afterwards, so subclass data methods keep using `with self.conn:`. Upgrade and `_create_schema` code must not call `commit()` or `executescript()`, which would end the transaction early.

5. **No downgrade support**: Standard practice for production databases; simplifies implementation.

### Alternatives Considered

- **Alembic/external migration tool**: Overkill for embedded SQLite; adds external dependency
- **Migration files**: More flexible but adds file management complexity
- **Schema diff approach**: Complex to implement reliably for hand-written tables; adopted only for the model-generated cache tables, where the models are the source of truth (#1355, ADR-0018)

## Consequences

- All DB classes will inherit from SQLiteDB
- Existing databases migrate smoothly with no data loss
- New columns/tables can be added through versioned upgrade methods
- Each upgrade runs in an explicit transaction for atomicity (amended by #1301)
- A subclass whose tables are generated from models can derive its migration from the models instead of writing one per change: `ClusterMetadataDB` reconciles its generated tables in `_upgrade_to_v14` and again on open whenever a stored DDL fingerprint differs (amended by #1355, see ADR-0018). The `_upgrade_to_v{N}` convention is unchanged for hand-written tables and other databases
- A file whose version row is missing and whose upgrade fails raises `SchemaUpgradeError` naming the file, with a hint. The class attribute `REBUILDABLE` selects the hint: derived caches say the file can be deleted and refetched; history, events, EMS and metrics databases hold data that cannot be refetched, so the error says so and the file is never deleted automatically. `nf` shows the error and hint with exit code 1

## Related Issues

- Issue #111: feat: add base SQLiteDB class with version-based migrations
- Issue #1301: fix: make SQLiteDB schema creation and upgrades atomic
- Issue #1355: refactor: derive cache migrations for generated tables from the schema

## Related Documentation

- Database module: `src/pynetappfoundry/db/`
- Cache module: `src/pynetappfoundry/cache/`
- [ADR-0018: Cache schema versioning and backward-compatibility policy](0018-cache-schema-versioning-and-backward-compatibility-policy.md)
