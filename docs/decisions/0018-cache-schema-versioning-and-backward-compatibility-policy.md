---
title: "ADR-0018: Cache schema versioning and backward-compatibility policy"
description: Codify the on-disk SQLite cache schema's compatibility contract -- rebuild-tolerant, no downgrade support, and `SCHEMA_VERSION` kept internal.
date: 2026-05-08
audience:
  - contributors
tags:
  - adr
---

# ADR-0018: Cache schema versioning and backward-compatibility policy

## Status

Accepted

## Context

[ADR-0001](0001-use-sqlite-for-cluster-metadata-caching.md) established SQLite as the cache substrate for cluster metadata, and [ADR-0003](0003-use-base-sqlitedb-class-with-version-based-migrations.md) established the version-based migration mechanism (the `_schema_version` table and the convention-based `_upgrade_to_v{N}()` methods on the shared `SQLiteDB` base class). Together they document the **mechanism** but not the **contract**: what migrations may do, what users must accept, and what downgrade means.

The cache is a derived store. Its on-disk shape changes whenever cached models are refactored — the v3 → v4 migration that accompanied the nested-model refactor ([ADR-0011](0011-nested-models-to-replace-flat-model-pattern.md)) dropped and recreated every per-model table, losing cached data on upgrade. That precedent has not been written down anywhere as policy, so each new cache-touching change re-litigates "what are we allowed to do here?"

This ADR records the contract behind the mechanism so future cache-schema changes (and reviewers) have something to point to.

Scope: this ADR covers the on-disk SQLite schema version (`SCHEMA_VERSION` in `src/pynetappfoundry/cache/db.py`). The snapshot-level `METADATA_SCHEMA_VERSION` (`src/pynetappfoundry/cache/_base.py`) is a separate mechanism with its own contract documented in [Cache System Reference](../reference/cache.md); it is out of scope here.

The AIQUM cache ([ADR-0026](0026-aiqum-backend-is-live-only-and-reads-the-hal-records-envelope.md), [#1055](https://github.com/endavis/pynetappfoundry/issues/1055)) is a separate database file, `{config_dir}/.cache/aiqum_cache.db` (`AiqumCacheDB` in `src/pynetappfoundry/cache/aiqum_db.py`, `SCHEMA_VERSION = 1`). The OCCM cache ([ADR-0030](0030-occm-cache-is-discovery-driven-and-maps-working-environments-to-agents.md), [#1076](https://github.com/endavis/pynetappfoundry/issues/1076)) is likewise a separate file, `{config_dir}/.cache/occm_cache.db` (`OccmCacheDB` in `src/pynetappfoundry/cache/occm_db.py`, `SCHEMA_VERSION = 2`, whose `_upgrade_to_v2` adds nullable `complete` and `problem` columns and keeps the rows, #1353). Both are covered by the same contract: rebuild-tolerant, downgrade unsupported, `SCHEMA_VERSION` internal. Its version is independent of the one above, and the "Cache Schema Pitfalls" checklist for cached ONTAP models does not apply to it, because it stores raw JSON records rather than model columns.

## Decision

1. **Compatibility contract: rebuild-tolerant.** The cache is a derived store. Deleting `{config_dir}/.cache/cluster_metadata.db` and running `nf cache refresh` is an acceptable contributor or user fallback for any migration concern. The project does not promise formal cross-upgrade preservation of cached data.

2. **Column lifecycle: derived from the models.** The per-model tables are generated from the Pydantic models (`generate_table_ddl()`), so their migrations are derived too ([#1355](https://github.com/endavis/pynetappfoundry/issues/1355)), not written by hand per change. `ClusterMetadataDB._reconcile_schema()` compares each existing table with what the models generate, inside one transaction:
   - **Table missing:** create it.
   - **Add a column:** a table that only lacks nullable columns gets them with `ALTER TABLE … ADD COLUMN`; its rows stay.
   - **Rename, remove or retype a column:** any other difference drops and recreates the table. Cached data for that table is lost on upgrade. The v3 → v4 migration ([ADR-0011](0011-nested-models-to-replace-flat-model-pattern.md), issue #444) is the precedent.
   - **Orphan table:** a table the models no longer generate is dropped.
   - **Clear the envelope on every schema change.** When reconciliation changed anything, it clears the `cluster_metadata` envelope through `ClusterMetadataDB._clear_envelope()`; when nothing changed the envelope stays. Otherwise `has_entry` stays true and `get()` returns model defaults as if they were cached, and the `source="auto"` live fallback ([#1323](https://github.com/endavis/pynetappfoundry/issues/1323), [#1330](https://github.com/endavis/pynetappfoundry/issues/1330)) is skipped. Child rows are left in place: `set()` replaces them before re-inserting.
   - **A fingerprint closes the gap between version bumps.** A sha256 of the generated DDL is stored in `_schema_fingerprint`. If it differs on open, reconciliation runs, so a model change reaches an existing database even without a `SCHEMA_VERSION` bump. A bump is still needed for what the models do not describe: the hand-written envelope table (`cluster_metadata`), or a transform that must keep data. Those keep explicit `_upgrade_to_v{N}()` steps, as do the history, OCCM and AIQUM databases. v5 to v13 are now one documented no-op, and v14 runs the reconciliation.
   - A failure raises `SchemaUpgradeError` and rolls the transaction back (see section 3).
   - Deprecate-in-place is **not** the default. Cache rebuild is preferred over carrying dead columns forward.

3. **Migration atomicity.** Each version upgrade, and new-database creation with its version write, runs in one explicit `BEGIN IMMEDIATE` transaction ([ADR-0003](0003-use-base-sqlitedb-class-with-version-based-migrations.md), amended by issue #1301; before that fix DDL was committed immediately and this promise did not hold). Interrupted migrations roll back and the database stays at the prior version. Migrations must be safe to re-run from any prior version; the migration chain is replayed in sequence on every open, and reconciliation is idempotent. A file with no version row whose upgrade fails is reported by name with a hint and is never deleted automatically; only the derived caches (cluster, AIQUM, OCCM) are described as safe to delete, never the history, events, EMS or metrics databases.

4. **Downgrade: not supported.** Opening a database whose recorded version exceeds the code's `SCHEMA_VERSION` raises `SchemaUpgradeError` (`src/pynetappfoundry/db/base.py`). Users who downgrade `pynetappfoundry` must manually delete the cache database. This matches the no-downgrade stance already taken by [ADR-0003](0003-use-base-sqlitedb-class-with-version-based-migrations.md).

5. **Visibility: internal.** `SCHEMA_VERSION` is an implementation detail. It is not surfaced in CLI output, log messages, or release notes. Users observe migration effects only as side effects (e.g. an empty cache after a destructive migration). Adding migration logging is a possible future enhancement, not part of this contract.

6. **Out of scope.** `METADATA_SCHEMA_VERSION` (snapshot-level) is a separate mechanism with its own contract documented in [Cache System Reference](../reference/cache.md). This ADR covers only the on-disk SQLite schema version.

## Rationale

- **The cache is derived, so promising preservation costs more than it gives.** Cached data can be reconstructed from the live ONTAP API at any time via `nf cache refresh`. Promising cross-upgrade preservation would constrain contributors (forcing in-place column transforms, multi-step migrations, compatibility shims) for negligible user benefit. Users who want preservation can refresh.

- **Drop-and-recreate is simpler than transforming 50+ models in place.** When a refactor changes the shape of cached models (as ADR-0011 did), the on-disk transform problem grows with the model count. The v3 → v4 migration validated the trade-off: a single destructive migration plus a `nf cache refresh` is cheaper to write, review, and maintain than a per-model in-place column transform.

- **No-downgrade is the standard practice for embedded migration frameworks.** [ADR-0003](0003-use-base-sqlitedb-class-with-version-based-migrations.md) already takes this position to keep the migration framework simple. Carrying down-migrations would double the maintenance burden for a fallback (cache delete) that already exists.

- **Internal visibility matches the scope of the contract.** Surfacing `SCHEMA_VERSION` in CLI output or release notes would invite users to expect a stability guarantee the project does not provide. Keeping it internal aligns visibility with the actual contract.

## Consequences

- Adding a field to a cached model needs no hand-written migration or version bump: the next open reconciles the tables. The `AGENTS.md` checklist shrinks to keeping the upgrade-from-history guard green.

- Contributors may propose data-destructive cache migrations without a preservation justification. The bar is "is this the right shape going forward?" not "can we preserve the data?"

- Users have no formal cache-continuity guarantee across upgrades. They get continuity when migrations happen to be additive (`ALTER TABLE … ADD COLUMN`) and lose cached data when migrations are destructive (drop and recreate). In all cases, `nf cache refresh` restores the cache.

- Migration logging is not required by this contract but may be added as a future enhancement (e.g. a one-line log when a migration runs, surfacing the destructive case to the user).

- The "Cache Schema Pitfalls" section in `AGENTS.md` remains the operational checklist for contributors adding fields to cached models. This ADR provides its policy basis.

- An upgrade-from-history test replaces the old snapshot guard: `tests/unit/cache/test_schema_reconcile.py` builds a database from the DDL of every version v1 to v13 (`tests/fixtures/cache_schema/v1.sql` to `v13.sql`, generated by that version's own code and never regenerated from current code) and requires it to upgrade to the schema a fresh database has, with the envelope cleared exactly when the schema changed. It also covers a model change without a version bump and rollback on failure (#1330, #1355).

## Related Issues

- Issue #620: doc: ADR codifying cache-schema versioning and backward-compat policy (this ADR)
- Issue #444: refactor: nested-model layout for cached ONTAP models (v3 → v4 destructive precedent)
- Issue #111: feat: add base SQLiteDB class with version-based migrations (the migration mechanism)
- Issue #32: feat: add cluster metadata cache for ONTAP clusters (the original cache decision)
- Issue #1301: fix: make SQLiteDB schema creation and upgrades atomic (explicit transactions, damaged-file error)
- Issue #1330: chore: fail a test when the cache schema changes without a version bump (snapshot guard)
- Issue #1355: refactor: derive cache migrations for generated tables from the schema
- Issue #1353: feat: completeness carried with fetched data (the generated `collectionstatus` table needs no version bump; OCCM schema 2 is a hand-written additive step)
- Issue #956: bug: OntapExportPolicy reshaped to a policy record (v8 → v9 drop-and-recreate precedent)

## Related Documentation

- [ADR-0001: Use SQLite for cluster metadata caching](0001-use-sqlite-for-cluster-metadata-caching.md) -- the cache substrate decision
- [ADR-0003: Use base SQLiteDB class with version-based migrations](0003-use-base-sqlitedb-class-with-version-based-migrations.md) -- the migration mechanism
- [ADR-0009: Per-Model SQL Table Storage for Cache Layer](0009-sql-table-storage.md) -- the per-model table layout that migrations evolve
- [ADR-0011: Nested models to replace flat model pattern](0011-nested-models-to-replace-flat-model-pattern.md) -- the v3 → v4 destructive migration precedent
- [Cache System Reference](../reference/cache.md) -- "SQLite database schema versioning" section, plus the snapshot-level `METADATA_SCHEMA_VERSION` contract that this ADR explicitly does not cover
- `AGENTS.md` "Cache Schema Pitfalls" -- operational checklist for contributors adding fields to cached models
