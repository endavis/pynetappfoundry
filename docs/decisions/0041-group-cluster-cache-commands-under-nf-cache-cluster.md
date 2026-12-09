---
title: "ADR-0041: Group cluster cache commands under nf cache cluster"
description: The ONTAP cluster cache commands move to nf cache cluster, with hidden deprecated aliases at the old paths.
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

The old `nf cache refresh|status|clear|show|inspect|history` paths stay as hidden deprecated aliases. The `nf cache query|check|compliance` aliases from ADR-0040 were removed in #1235 before any release shipped them. Removing these cluster aliases is tracked in #1238.

`history` is a `click.Group`, which `DeprecatedAlias` (a `click.Command` copy) cannot wrap. `pynetappfoundry.cli.deprecation` gains `DeprecatedGroupAlias`, a `click.Group` copy that passes the real group's `commands` dict, so the alias and the group share their subcommands. `deprecated_alias()` returns it when given a group. Its `invoke()` warns once on stderr and then runs the group, so stdout is unchanged. As with the other aliases, `--help` and a bare `nf cache history` (which prints help) do not warn.

The doctor hints now name each cache's own clear command: `nf cache cluster clear --all`, `nf cache aiqum clear --all` and `nf cache occm clear --all`. They all said `nf cache clear` before, which was never the right command for the AIQUM and OCCM caches.

## Rationale

- Per-source groups keep a source's commands together and leave room for source-specific commands without crowding the `nf cache` root.
- A shared `commands` dict means the group alias cannot drift when a history subcommand is added.

## Alternatives considered

- A combined root `refresh|status|clear` that spans every source: rejected, because the sources differ in options and in what a clear means.
- Wrapping each `history` subcommand in a `DeprecatedAlias`: rejected, because it duplicates four commands, warns with only the leaf path, and goes out of step when a subcommand is added.

## Related Issues

- Issue #1237: move the cluster cache commands into an nf cache cluster subgroup
- Issue #1234: move nf cache query, check and compliance to a new nf data group
- Issue #1238: remove the deprecated nf cache aliases

## Related Documentation

- [CLI reference: cache](../reference/cli.md#cache)
- [Run nf unattended](../how-to/run-unattended.md)
- [ADR-0040](0040-split-cluster-data-commands-out-of-nf-cache-into-nf-data.md)
