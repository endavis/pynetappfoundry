---
title: "ADR-0040: Split cluster data commands out of nf cache into nf data"
description: Cluster data commands move from nf cache to a new nf data group, with deprecated nf cache aliases.
date: 2026-12-09
audience:
  - contributors
tags:
  - adr
---

# ADR-0040: Split cluster data commands out of nf cache into nf data

## Status

Accepted

## Decision

`nf cache` manages the cache itself: `refresh`, `show`, `schema`, `status`, `clear`, `history`, `inspect`, `occm`, `aiqum`. The commands that read cluster data move to a new top-level `nf data` group: `nf data query`, `nf data check` and `nf data compliance`. Options, exit codes and the `--live` behaviour are unchanged. `query` and `check` take `--live` to bypass the cache, so they were never cache-only.

`nf cache query|check|compliance` stay as hidden, deprecated aliases. Each runs the same callback as the new command and prints a warning naming the new command to stderr, so `--json` and `--csv` output on stdout is unchanged. The aliases are removed in a later release (#1235).

The alias is a small `click.Command` subclass in `pynetappfoundry.cli.deprecation` (`deprecated_alias`).

## Rationale

- `nf cache` mixed cache management with data access, and `--live` made the cache label wrong for the data commands.
- A custom alias class instead of click's `deprecated=`: the project allows `click>=8.1`, and click's built-in message names only the leaf command (`query`), which is the same in both groups. The custom class writes the full old and new path and does not depend on the click version.
- The warning goes to stderr with `click.echo(err=True)`. `print_warning` writes to stdout and would corrupt `--json` output.

Rejected alternatives:

- Rename with no aliases: breaks scripts and CI jobs that call `nf cache compliance`.
- Click's `deprecated=True`: wording depends on the click version and omits the group.
- Keep everything under `nf cache`: leaves the `--live` mismatch.

Follow-up: the `nf cache cluster` subgroup for the cluster-scoped cache commands is decided in [ADR-0041](0041-group-cluster-cache-commands-under-nf-cache-cluster.md).

## Related Issues

- Issue #1234: move nf cache query, check and compliance to a new nf data group
- Issue #1235: remove the deprecated nf cache query, check and compliance aliases

## Related Documentation

- [CLI reference: data](../reference/cli.md#data)
- [Cache reference](../reference/cache.md)
