---
title: "ADR-0040: Split cluster data commands out of nf cache into nf data"
description: Cluster data commands move from nf cache to a new nf data group, with no nf cache aliases kept.
date: 2026-12-09
audience:
  - contributors
tags:
  - adr
---

# ADR-0040: Split cluster data commands out of nf cache into nf data

## Status

Accepted

`nf data check` is now `nf data find`; see [ADR-0044](0044-cli-commands-are-noun-groups-with-verb-subcommands-named-for-what-they-do.md).

## Decision

`nf cache` manages the cache itself: `refresh`, `show`, `schema`, `status`, `clear`, `history`, `inspect`, `occm`, `aiqum`. The commands that read cluster data move to a new top-level `nf data` group: `nf data query`, `nf data check` and `nf data compliance`. Options, exit codes and the `--live` behaviour are unchanged. `query` and `check` take `--live` to bypass the cache, so they were never cache-only.

`nf cache query|check|compliance` were first added as hidden, deprecated aliases (#1234). Each ran the same callback as the new command and printed a warning naming the new command to stderr, so `--json` and `--csv` output on stdout was unchanged. No release shipped them, so #1235 removed them with no deprecation period: `nf cache query|check|compliance` now fail with "No such command".

The alias mechanism, a small `click.Command` subclass in `pynetappfoundry.cli.deprecation` (`deprecated_alias`), was kept for the cluster cache aliases in [ADR-0041](0041-group-cluster-cache-commands-under-nf-cache-cluster.md), and #1238 deleted it once those aliases were removed too.

## Rationale

- `nf cache` mixed cache management with data access, and `--live` made the cache label wrong for the data commands.
- The deprecation aliases used a custom alias class instead of click's `deprecated=`: the project allows `click>=8.1`, and click's built-in message names only the leaf command (`query`), which is the same in both groups. The custom class writes the full old and new path and does not depend on the click version.
- The alias warning went to stderr with `click.echo(err=True)`. `print_warning` writes to stdout and would corrupt `--json` output.
- The aliases were dropped before any release shipped them, so no user had a script to migrate.

Rejected alternatives:

- Rename with no aliases: breaks scripts and CI jobs that call `nf cache compliance`. Initially rejected; adopted in #1235 once it was clear no release shipped the old paths.
- Click's `deprecated=True`: wording depends on the click version and omits the group.
- Keep everything under `nf cache`: leaves the `--live` mismatch.

Follow-up: the `nf cache cluster` subgroup for the cluster-scoped cache commands is decided in [ADR-0041](0041-group-cluster-cache-commands-under-nf-cache-cluster.md).

## Related Issues

- Issue #1234: move nf cache query, check and compliance to a new nf data group
- Issue #1235: remove the deprecated nf cache query, check and compliance aliases (done before any release shipped them)

## Related Documentation

- [CLI reference: data](../reference/cli.md#data)
- [Cache reference](../reference/cache.md)
