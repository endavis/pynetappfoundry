---
title: "ADR-0041: Group cluster cache commands under nf cache cluster"
description: The ONTAP cluster cache commands move to nf cache cluster, with no aliases at the old paths.
date: 2026-12-09
audience:
  - contributors
tags:
  - adr
---

# ADR-0041: Group cluster cache commands under nf cache cluster

## Status

Accepted

## Context

After ADR-0040 moved the cluster data commands to `nf data`, `nf cache` still held the commands for the ONTAP cluster cache (`refresh`, `status`, `clear`, `show`, `inspect`, `history`) next to the per-source groups `nf cache aiqum` and `nf cache occm`. The cluster cache was the only source without its own group.

## Decision

Each cache source gets its own subgroup. The ONTAP cluster cache commands move to `nf cache cluster ...` (`refresh`, `status`, `clear`, `show`, `inspect`, `history`). The `nf cache` root lists only `aiqum`, `cluster`, `occm` and `schema`. Options, behaviour, exit codes and log directory names are unchanged.

The old `nf cache refresh|status|clear|show|inspect|history` paths were first kept as hidden deprecated aliases. `history` is a `click.Group`, so `pynetappfoundry.cli.deprecation` gained a `DeprecatedGroupAlias` that shared the real group's subcommands. Issue #1238 removed these aliases before any release carried them, so there was no deprecation period and they now fail with "No such command". The `nf cache query|check|compliance` aliases from ADR-0040 were removed the same way in #1235. With no aliases left, #1238 also deleted `pynetappfoundry.cli.deprecation`.

The doctor hints now name each cache's own clear command: `nf cache cluster clear --all`, `nf cache aiqum clear --all` and `nf cache occm clear --all`. They all said `nf cache clear` before, which was never the right command for the AIQUM and OCCM caches.

## Rationale

- Per-source groups keep a source's commands together and leave room for source-specific commands without crowding the `nf cache` root.
- The old paths never shipped in a release, so keeping aliases would only add code to remove later.

## Alternatives considered

- A combined root `refresh|status|clear` that spans every source: rejected, because the sources differ in options and in what a clear means.
- Keeping hidden deprecated aliases for a release: rejected, because the old paths were never released.

## Related Issues

- Issue #1237: move the cluster cache commands into an nf cache cluster subgroup
- Issue #1234: move nf cache query, check and compliance to a new nf data group
- Issue #1238: remove the deprecated nf cache aliases

## Related Documentation

- [CLI reference: cache](../reference/cli.md#cache)
- [Run nf unattended](../how-to/run-unattended.md)
- [ADR-0040](0040-split-cluster-data-commands-out-of-nf-cache-into-nf-data.md)
