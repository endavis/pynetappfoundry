---
title: "ADR-0014: Parallel Cluster Refresh"
description: Add a `--parallel-clusters` flag to `nf cache refresh --all` that collects clusters concurrently with a thread pool while all cache writes stay serialized on the main thread.
date: 2026-04-14
audience:
  - contributors
tags:
  - adr
---

# ADR-0014: Parallel Cluster Refresh

## Status

Accepted, amended by [#1352](https://github.com/endavis/pynetappfoundry/issues/1352)

## Decision

`nf cache refresh --all` accepts a `--parallel-clusters N` flag (default `4`,
minimum `1`). When `N > 1`, clusters are collected concurrently using a
`ThreadPoolExecutor`; when `N == 1`, the command executes the historical
strictly-sequential code path unchanged.

The implementation follows a **workers collect, main thread persists** split:

- `_collect_cluster()` — worker-safe. Builds API/CLI clients, runs
  `MetadataCollector.collect_all()`, and (in verbose mode) captures its own
  phase output into a Rich `Console(record=True)` buffer. Returns a
  `_CollectResult` dataclass. **Takes zero DB handles** — neither
  `ClusterMetadataDB` nor `CacheHistoryDB` is passed into a worker, for reads
  or writes (see Amendments / issue #596). The previous snapshot is preloaded
  on the main thread and passed in as a plain `CachedClusterMetadata`.
- `_persist_cluster()` — main-thread only. Computes the diff via
  `compute_diff()`, records history via `history_db.record_change()`, and
  writes the cache via `db.set()`. All database writes for every cluster flow
  through this function on the main thread.

For verbose parallel mode, each worker's captured buffer is flushed as a
single block on the main thread when its future completes, keeping per-cluster
output coherent. Cluster blocks may appear in any completion order; the
internal structure of each block (phase lines, summary) is preserved.

## Rationale

1. **SQLite single connection is not thread-safe.** `ClusterMetadataDB` keeps
   a single shared connection (`src/pynetappfoundry/cache/db.py:301`). Sharing
   it across threads is unsupported. Serialising every write on the main
   thread preserves the existing substrate with no cache-layer changes.

2. **Cluster collection is already independent.** Each cluster has its own
   API/CLI clients, its own configuration lookup, and no inter-cluster derived
   fields. Inter-phase ordering inside a cluster is already handled by the
   inner parallelism in `MetadataCollector._collect_all_parallel()`
   (`src/pynetappfoundry/cache/_collector_runner.py`, `PhaseRunner.run_parallel`), with `CLOUD` running
   sequentially after parallel phases. Outer cluster-level parallelism adds
   no new coordination.

3. **Workload is I/O-bound.** Per-cluster wall time is dominated by REST API
   calls and SSH round trips. Threads (not processes) are the right tool.

4. **4 × default expected speedup.** With 66+ clusters at ~1–2s each, a full
   refresh takes 66–132s sequentially. Four parallel workers reduce that to
   ~12–24s without increasing cache-layer surface area.

5. **`N == 1` preserves historical behaviour.** The sequential path remains
   in `_process_cluster()` unchanged, so users who want the old ordering or
   who hit an unforeseen parallelism bug can opt out with no behavioural
   difference. Existing tests on the sequential path continue to pass.

6. **Inner collector concurrency is unchanged.** `max_workers=8` inside
   `MetadataCollector` is retained. At default settings peak concurrency is
   roughly `4 × 8 = 32` worker threads, which is comfortable for a CLI tool
   against one API server per cluster.

### Consequences

**Positive:**

- 4 × default speedup on `nf cache refresh --all` with no cache-schema or
  collector changes.
- No new DB-threading surface area — the cache substrate is unchanged.
- Failure of one cluster does not block others; each future is independent
  and its failure is reported in the existing failure summary.
- Opt-out (`--parallel-clusters 1`) is a stable fallback.

**Negative:**

- In parallel verbose mode, cluster blocks complete in non-deterministic
  order (by wall-clock). The per-cluster block is internally coherent, but
  the overall ordering is not the configuration order.
- Peak connection count per host is higher; clusters that share an egress
  proxy or have per-client rate limits may need to lower `--parallel-clusters`.
- Log lines from parallel workers interleave in the log file; per-cluster
  context is carried via a `[cluster_name]` prefix on refresh-level logs.

**Neutral:**

- Single-cluster invocations (`nf cache refresh c1`) always use the
  sequential path regardless of the flag — no change in behaviour.
- `N` is clamped to `min(N, len(clusters_to_refresh))` so a large `N` with
  a small fleet does not oversubscribe the executor.

### Alternatives Considered

- **Share the SQLite connection across threads.** Rejected: requires changing
  `ClusterMetadataDB` and all downstream code to use a connection-per-thread
  or a lock-wrapped connection. Touches the cache substrate for a benefit
  (parallel writes) that is not needed — writes are short and fast compared
  to the collection phase.
- **One connection per worker thread.** Rejected: still requires substrate
  changes, and SQLite's write serialisation means concurrent writers don't
  gain throughput anyway.
- **Process pool instead of thread pool.** Rejected: the workload is I/O
  bound, processes add pickling overhead for the `Config` object and
  API/CLI clients, and would complicate the single-connection DB writes.
- **Keep the existing sequential behaviour.** Rejected: 66+ clusters at
  1–2s each is a real operational pain point (issue #149).

## Amendments

### 2026-04-15 — Issue #596: SQLite thread-safety correction

The original description of `_collect_cluster()` allowed workers to perform
"read-side" SQLite access against `CacheHistoryDB` (loading the previous
snapshot via `_load_previous_metadata()`). This was incorrect: SQLite
connections cannot cross thread boundaries at all — `check_same_thread=True`
(the default) rejects *any* use of the connection from a thread other than
the one that created it, including reads. This produced random per-cluster
failures in parallel mode with the error `SQLite objects created in a thread
can only be used in that same thread`.

**Corrected rule: no DB handle crosses thread boundaries, for reads or
writes.** `_collect_cluster()` now takes zero DB handles. The main thread
preloads previous snapshots for every cluster before submitting futures and
passes each snapshot into its worker call as a plain value. Workers remain
purely network/CPU.

See issue #596 and the corresponding PR for the implementation.

### Amendment (2026-11, #898): orchestration moved into `cache/`

The refresh orchestration (client construction, snapshot loading, diffing,
history and cache writes, failure categorisation) moved out of the CLI into
`src/pynetappfoundry/cache/refresher.py` (`CacheRefresher`). The CLI keeps
option parsing, the database lifecycle (it opens both databases and closes
them in a `finally`) and rendering, through a `RefreshObserver` protocol.

The sequential path (`--parallel-clusters 1`, or a single cluster) now runs
the same per-cluster pipeline inline instead of a separate historical code
path: load the previous snapshot, `_collect_cluster()`, then persist and
notify, all on the calling thread, without constructing a
`ThreadPoolExecutor`. This supersedes Rationale point 5 and the "historical
strictly-sequential code path unchanged" wording in the Decision. The
"workers collect, main thread persists" rule and the "no DB handle crosses
a thread" rule are unchanged. `_CollectResult` no longer carries captured
output; verbose capture is the observer's concern.

### Amendment (2026-11, #899): collector split and in-flight sharing

`src/pynetappfoundry/cache/collector.py` was split into `MetadataCollector` plus private
sibling modules. The inner concurrency now lives in
`src/pynetappfoundry/cache/_collector_runner.py`: `PhaseRunner` runs the
nine phases through a sequential or a thread-pool executor, and
`run_tasks()` replaces the four hand-written pool blocks inside the
composite phases. Pool sizes are named constants
(`DEFAULT_MAX_WORKERS = 8`, `NETWORK_FETCH_WORKERS = 5`,
`STORAGE_FETCH_WORKERS = 12`, `RELATIONSHIPS_FETCH_WORKERS = 3`,
`PROTOCOLS_FETCH_WORKERS = 5`); Rationale point 6 is otherwise unchanged.

Two behaviours changed with it. `_cached_api_call()` (in
`src/pynetappfoundry/cache/_collector_api.py`) now shares one in-flight request per endpoint
between concurrent callers instead of letting each one fetch; failures are
shared with the waiting callers but not cached. And the background SSH
pre-connect is no longer abandoned after a 1 second join: the cloud phase
waits for it just before its CLI call, which only cloud (CVO) clusters reach.

### Amendment ([#1352](https://github.com/endavis/pynetappfoundry/issues/1352), 2026-12): command names and function names

- **Command.** `nf cache refresh` is now `nf cache cluster refresh` ([ADR-0041](0041-group-cluster-cache-commands-under-nf-cache-cluster.md)). Clusters are selected with exactly one of `--cluster/-C` (repeatable), `--filter/-f` or `--all/-a`, so the positional form `nf cache refresh c1` is `nf cache cluster refresh -C c1`. `--parallel-clusters N` (default 4, minimum 1) is unchanged. The old path fails with "No such command".
- **`_persist_cluster()`** is now `CacheRefresher._persist()` in `src/pynetappfoundry/cache/refresher.py`; it still runs only on the calling thread. `_collect_cluster()` keeps its name and its no-database-handle rule. `_process_cluster()`, named in Rationale item 5, no longer exists (see the #898 amendment).
- `N` is clamped by `effective_workers()` (`1` for zero or one cluster, otherwise `min(requested, n_clusters)`).

## Related Issues

- Issue #149: feat: parallelize cluster refresh in `nf cache refresh --all`
- Issue #596: fix: SQLite thread-safety regression in parallel cache refresh
- Issue #898: refactor: move cache refresh orchestration out of the CLI into `cache/`
- Issue #899: refactor: split `src/pynetappfoundry/cache/collector.py` and dedupe the parallel and sequential runners

## Related Documentation

- [ADR-0001: Use SQLite for cluster metadata caching](0001-use-sqlite-for-cluster-metadata-caching.md)
- [ADR-0003: Use base SQLiteDB class with version-based migrations](0003-use-base-sqlitedb-class-with-version-based-migrations.md)
- [Cache System Reference](../reference/cache.md)
- CLI command: `nf cache refresh --all [--parallel-clusters N]`
- Source: `src/pynetappfoundry/cache/refresher.py` (`CacheRefresher`, `_collect_cluster`)
- Source: `src/pynetappfoundry/cli/commands/cache/cluster/refresh.py` (option parsing, DB lifecycle, rendering)
- Source: `src/pynetappfoundry/cache/collector.py` and `src/pynetappfoundry/cache/_collector_runner.py` (inner per-phase parallelism)
- Source: `src/pynetappfoundry/cache/db.py` (single SQLite connection)
