---
title: "ADR-0042: One cluster selector for every multi-cluster command"
description: Every multi-cluster command takes one selector, --cluster/-C, --filter/-f or --all/-a, and exactly one of them is required.
date: 2026-12-09
audience:
  - contributors
tags:
  - adr
---

# ADR-0042: One cluster selector for every multi-cluster command

## Status

Accepted

`nf data check` is now `nf data find` and `nf metrics dump-dii` is now `nf metrics dump --source dii`; see [ADR-0044](0044-cli-commands-are-noun-groups-with-verb-subcommands-named-for-what-they-do.md).

## Context

Commands that run across clusters picked clusters in two different ways. `nf data query|check|compliance` and `nf cache cluster refresh|clear` took a positional `CLUSTER`, `--all` and `--filter`, with rules that differed from command to command: `refresh` rejected `--filter` without `--all`, while `data` accepted `--filter` alone. `nf reports`, `licenses`, `events`, `cifs session`, `metrics dump-dii` and `utils run-cmd` and `utils validate` took only `--filter`, and with no option they ran on every cluster. A positional cluster also collides with `FIELDS...` on `data query` and with `OBJECT` on `inspect`.

## Decision

Every command that runs across a set of clusters takes the same selector, declared by `cluster_selector()` in `pynetappfoundry.cli.options`:

- `--cluster/-C NAME`, repeatable
- `--filter/-f JSON`
- `--all/-a`

`ClusterSelection.from_params()` in `pynetappfoundry.cli.cluster_selection` enforces one rule, and `resolve_clusters()` turns the selection into clusters:

- Exactly one selector is required. With none, or with two or more, the command exits 2 with a usage error, before any configuration is loaded. Invalid filter JSON also exits 2.
- A filter must be a non-empty JSON object whose keys and values are strings. An empty object, which would select every cluster, and a non-string value exit 2. A filter that matches no configured cluster exits 2 with a message naming the filter, before any client is built or email sent (issue #1300). A filter always matches against the configuration, including for the commands that read the cache.
- `-C` replaces the positional `CLUSTER`. Duplicate names are removed and their order is kept.
- Commands that work on configured clusters check `-C` names against the configuration (an unknown name exits 2 and lists the available clusters).
- Commands that read the cache (`data query|find|compliance`, `cache cluster clear`) take `--all` to mean every cached cluster, and check each `-C` name against the cache and the configuration (issue #1313), through `resolve_cached_clusters()`:
    - A name that is neither cached nor configured exits 2 before any output, with a hint listing the cached and configured clusters. A mistyped name used to look like "nothing found".
    - A cluster that is configured but not cached, selected with `-C` or `-f`, gets a warning naming it. The cached clusters are still processed and printed, then the command exits non-zero: 2 for `data find` and `data compliance` (1 already means matches or violations, and 2 wins over 1 as rule errors already do), 1 for `data query` and `cache cluster clear` (their existing error code). `clear` still clears the cached clusters first, and also exits 1 when the user cancels the prompt.
    - A cluster that is cached but no longer configured is accepted, so a cluster removed from the configuration can still be cleared.
    - `--all` is every cached cluster. An empty cache is "nothing selected": it exits 2 on stderr (`nothing_selected_error`, issue #1353), where it used to warn and exit 0. `data query` and `data find` still write the empty JSON or CSV result first. The same holds for a selection that resolves to no configured cluster (`@with_config`), `cache cluster refresh` with no configured cluster, and `cache aiqum refresh --all` with no instance.
    - With `--live` (`data query`, `data find`) a configured cluster with no cached data is valid and gets no warning, because nothing is read from the cache. An unknown name still exits 2.
    - `cache cluster refresh` does not read the cache, so it keeps accepting a configured cluster that is not cached.
- A command that runs across a set of clusters takes the selector. A command that reads one cluster's record keeps a positional `CLUSTER`: `cache cluster show`, `cache cluster inspect`, `cache cluster history list|snapshot`.
- `--force` on `cache cluster|aiqum|occm clear` becomes `--force/-y`, because `-f` now means `--filter`.
- `nf doctor` is excluded. It keeps its optional `-C` and `-f`, which narrow the checks (intersecting with each other and `--scope`); with neither it checks every cluster (issue #1244).

There is no deprecation period. The change is breaking and carries a `BREAKING CHANGE:` footer.

## Rationale

- One rule is learned once and holds for 17 commands.
- Running on every cluster by default is unsafe for `refresh` and `clear`, and a silent default hides mistakes in the other commands.
- A flag for the cluster name removes the positional clash and lets a command take several clusters.

## Alternatives considered

- Run on every cluster by default: rejected as unsafe for `refresh` and `clear`.
- A positional list of clusters: rejected, because it collides with `FIELDS...` and `OBJECT`.
- A deprecation period: rejected, because the admin chose a single breaking change.

## Migration

| Old | New |
| :-- | :-- |
| `nf data query CLUSTER FIELD...` | `nf data query -C CLUSTER FIELD...` |
| `nf data check CLUSTER MODEL ...` | `nf data check -C CLUSTER MODEL ...` |
| `nf data compliance CLUSTER` | `nf data compliance -C CLUSTER` |
| `nf data ... --all -f F` | error: use one of them |
| `nf cache cluster refresh CLUSTER` | `nf cache cluster refresh -C CLUSTER` |
| `nf cache cluster refresh --all -f F` | `nf cache cluster refresh -f F` |
| `nf cache cluster clear CLUSTER [-f]` | `nf cache cluster clear -C CLUSTER [-y]` |
| `nf cache cluster clear --all -f` | `nf cache cluster clear --all -y` |
| `nf cache aiqum clear ... -f`, `nf cache occm clear ... -f` | `... -y` |
| `nf reports *`, `licenses *`, `events *`, `cifs session`, `metrics dump-dii`, `utils run-cmd` with no option | add `--all`, `-C` or `-f`; with none they exit 2 |
| `nf utils validate [--ssh]` | removed in #1244: `nf doctor --api ontap [-C NAME] [--ssh]` |
| Unknown cluster on `refresh`, no selection on `data query`, invalid filter JSON | exit code 1 becomes 2 |
| `nf data query\|find\|compliance -C X` and `nf cache cluster clear -C X` with `X` neither cached nor configured (#1313) | exit code 0 (find, compliance, clear) or 1 (query) becomes 2 |
| The same commands with `-C` or `-f` naming a configured cluster that is not cached (#1313) | warning as before, but the exit code is now 2 (`find`, `compliance`) or 1 (`query`, `clear`) instead of 0 |
| `--all` on an empty cache or configuration, and any selection that resolves to no cluster (#1353) | exit code 0 with a warning becomes 2 with the error on stderr |
| `cache cluster show`, `inspect`, `history list`, `history snapshot`, `nf doctor -f` | unchanged (`nf doctor` also gains `-C`) | |

## Related Issues

- Issue #1242: one shared cluster selector for every multi-cluster command
- Issue #1300: a filter that matches nothing, or an empty filter, is a usage error
- Issue #1313: an uncached or mistyped cluster, and an unknown `-k` rule or `--fields` name, are reported
- Issue #1353: nothing selected exits 2 (completeness carried with fetched data and one exit policy)
- Issues #1243, #1244, #1245, #1246 and #1247: the rest of the CLI usability review

## Related Documentation

- [CLI reference: cluster selection](../reference/cli.md#cluster-selection)
- [Cluster resolver](../usage/cluster-resolver.md)
- [Using the CLI](../usage/cli.md)
- [ADR-0022](0022-one-cli-error-exit-convention-raise-clierror.md)
- [ADR-0040](0040-split-cluster-data-commands-out-of-nf-cache-into-nf-data.md)
- [ADR-0041](0041-group-cluster-cache-commands-under-nf-cache-cluster.md)
