---
title: "ADR-0001: Use SQLite for cluster metadata caching"
description: Use SQLite as the storage backend for caching ONTAP cluster metadata, refreshed manually via `nf cache refresh`.
date: 2026-02-09
audience:
  - contributors
tags:
  - adr
---

# ADR-0001: Use SQLite for cluster metadata caching

## Status

Accepted, amended by [#1352](https://github.com/endavis/pynetappfoundry/issues/1352)

## Decision

Use **SQLite** as the storage backend for caching ONTAP cluster metadata that doesn't change frequently. The cache is stored at `{config_dir}/.cache/cluster_metadata.db` and is manually refreshed via CLI commands (`nf cache refresh`).

## Rationale

1. **SQLite is reliable and portable**: Single-file database requires no external dependencies or services, works across all platforms (Windows, macOS, Linux).

2. **Consistent with existing patterns**: The project already uses SQLite for metrics and events storage in the `db/` module.

3. **Manual refresh model**: Cluster metadata (instance IDs, node serials, licenses, etc.) changes infrequently. Automatic refresh would add complexity and potential for stale data issues. Manual refresh via `nf cache refresh` gives users explicit control.

4. **REST API first with CLI fallback**: Some metadata (like cloud VM instance info) is only available via CLI. The collector tries REST API first for performance, then falls back to CLI for unavailable endpoints.

5. **Pydantic models for type safety**: All cached data uses Pydantic models ensuring validation and serialization consistency.

### Alternatives Considered

- **JSON files**: Simpler but no query capability, harder to manage multiple clusters
- **Redis/external cache**: Overkill for local CLI tool, adds deployment complexity
- **Automatic refresh with TTL**: Adds complexity, harder to reason about data freshness

## Evolution

The storage format evolved from a single JSON blob (schema v1) to per-model SQL
tables (schema v2) in [ADR-0009](0009-sql-table-storage.md). The SQLite backend
and manual refresh model remain unchanged; only the internal table structure
changed to enable SQL-level queries and per-field indexing.

## Amendment ([#1352](https://github.com/endavis/pynetappfoundry/issues/1352), 2026-12): command names and no CLI fallback

Two statements in this record no longer match the code.

- **Command names.** The commands moved: `nf cache query` is `nf data query` ([ADR-0040](0040-split-cluster-data-commands-out-of-nf-cache-into-nf-data.md)), and the cluster cache commands are under `nf cache cluster` ([ADR-0041](0041-group-cluster-cache-commands-under-nf-cache-cluster.md)). Today:

  | In the text above | Now |
  | :-- | :-- |
  | `nf cache refresh` | `nf cache cluster refresh` |
  | `nf cache show` | `nf cache cluster show` |
  | `nf cache status` | `nf cache cluster status` |
  | `nf cache clear` | `nf cache cluster clear` |
  | `nf cache query` | `nf data query` |
  | `nf cache schema` | unchanged |

  The old paths fail with "No such command"; none shipped in a release.
- **"REST API first with CLI fallback"** (Rationale item 4) is not how collection works. Since issue #237 ([ADR-0004](0004-declarative-field-mapping-framework.md)), collection is all-or-nothing over the REST API with no CLI fallback; only cloud metadata is CLI-only and optional, and failing it does not abort the collection (`src/pynetappfoundry/cache/collector.py` module docstring). Since #1353 that is a recorded exception, not a silent one: a cloud, mediator or refused-role fetch that could not be read keeps the previous rows, marks its cache path `incomplete` in the `collectionstatus` table, and makes `nf cache cluster refresh` exit 1 ([Cache System: Collection Phases](../reference/cache.md#collection-phases)).
- The cache path `{config_dir}/.cache/cluster_metadata.db` is unchanged (`ClusterMetadataDB.default_path`).

## Related Issues

- Issue #32: feat: add cluster metadata cache for ONTAP clusters
- Issue #38: refactor: move cluster metadata cache to config directory
- Issue #130: feat: add nf cache query command
- Issue #479: doc: refresh cache architecture documentation
- Issue #1353: completeness carried with fetched data and one exit policy

## Related Documentation

- Cache module: `src/pynetappfoundry/cache/`
- [Cache System Reference](../reference/cache.md)
- CLI commands: `nf cache refresh`, `nf cache show`, `nf cache query`, `nf cache schema`, `nf cache status`, `nf cache clear`
- CLI Reference: [docs/reference/cli.md](../reference/cli.md#cache)
- Usage Guide: [docs/usage/basics.md](../usage/basics.md#cluster-metadata-caching)
- [ADR-0018: Cache schema versioning and backward-compatibility policy](0018-cache-schema-versioning-and-backward-compatibility-policy.md)
