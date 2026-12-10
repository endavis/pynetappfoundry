---
title: "ADR-0044: CLI commands are noun groups with verb subcommands named for what they do"
description: The naming rule for nf commands, and the renames of data check, config download-schema and download-spec, and metrics dump-dii, and the move of utils run-cmd to cluster exec.
date: 2026-12-10
audience:
  - contributors
tags:
  - adr
---

# ADR-0044: CLI commands are noun groups with verb subcommands named for what they do

## Status

Accepted

## Context

Four command names did not say what the command does:

- `nf data check` reads and filters cached data. It checks nothing, and `nf licenses check` and `nf data compliance` do check.
- `nf config download-schema` and `nf config download-spec` fetch an API's description from two places by two methods. The first introspects a live GraphQL endpoint (`digitaladvisor` only, no credentials, always overwrites). The second copies the committed OpenAPI specs of the installed release from GitHub (`ontap`, `aiqum`, `dii`, `console`, replaced only with `--force`). The user's goal is the same for both: get the API's description into `<config>/apis/<api>/`.
- `nf metrics dump-dii` puts the data source in the command name, so each source would need its own command.
- `nf events save-azure` also looked odd beside `events get`.

## Decision

The naming rule: a command group is a noun, and its subcommands are verbs named for what the user gets. A choice that varies, such as the source or the API, is an option and not part of the name.

| Old | New |
| :-- | :-- |
| `nf data check` | `nf data find`. Options, `--live` and the grep-style exit codes (0 no match, 1 matches, 2 error) are unchanged. `data query` and `data compliance` keep their names |
| `nf config download-schema`, `nf config download-spec` | `nf config download [--api X] [--force]` |
| `nf metrics dump-dii` | `nf metrics dump --source dii` |
| `nf events save-azure` | unchanged |
| `nf utils run-cmd` | `nf cluster exec`. The argument, cluster selector, output and exit codes are unchanged |

`config download`:

- The API picks the method. `digitaladvisor` is fetched by GraphQL introspection. `ontap`, `aiqum`, `dii` and `console` come from the release spec.
- `--api` takes the union of both old commands' choices.
- Without `--api`, it fetches every configured API whose file is missing. This now includes the Digital Advisor schema when `digitaladvisorapi.toml` has a `[general]` section. `configured_apis()` in `src/pynetappfoundry/core/config_checks.py` reports `digitaladvisor`, and `check_spec_files` is unaffected because it iterates only the spec files.
- An existing file, schema or spec, is replaced only with `--force`. The schema was always overwritten before, so this is a behaviour change for it.
- One failure does not stop the others. When a schema and specs both run, the failures are listed in one `N download(s) failed` error. The schema runs first, because it does not depend on resolving the release ref, so `--api digitaladvisor` works on an unresolvable development version.

`metrics dump`: `--source` is required and has `dii` as its only choice for now, which leaves room for `--source aiqum`. The other options are unchanged. The module stays `src/pynetappfoundry/cli/commands/metrics/dump_dii.py`, as the DII implementation.

`events save-azure` keeps its name. It tracks the Azure maintenance lifecycle (see [ADR-0002](0002-track-smb-client-impact-azure-maintenance.md)) and is not a generic event store, so `events save` would claim more than it does.

`nf cluster` is a new top-level group for live operations on clusters, and `exec` is its first command. It is separate from `nf cache cluster`, which works on cached cluster data, and the group help points there. `nf utils` stays as the home for generic tools and keeps only `sqlite-to-excel`.

The old names are removed with no alias. They give "No such command" (exit 2), and the change carries a `BREAKING CHANGE:` footer.

## Rationale

- A script author and a reader see the goal in the name, and the variation in an option.
- One `config download` replaces two commands whose users want the same result.
- Without `--source`, every new metrics source would add a command and a help entry.

## Alternatives considered

- Keep both download commands and fix only their help text: rejected, because the split stays a thing users must learn.
- Keep `dump-dii` and add `dump-aiqum`: rejected, because the source is a choice, not a verb.
- Rename `events save-azure` to `events save`: rejected, see above.
- Keep the old names as hidden aliases: rejected, because the admin chose a single breaking change.

## Consequences

- Scripts and notes that use the old names must change; see the migration table.
- The Digital Advisor schema is no longer overwritten without `--force`.
- Doctor and validate hints name `nf config download --api <api>`.

## Migration

| Old | New |
| :-- | :-- |
| `nf data check ...` | `nf data find ...` |
| `nf config download-schema` | `nf config download --api digitaladvisor --force` |
| `nf config download-spec [--api X] [--force]` | `nf config download [--api X] [--force]` |
| `nf metrics dump-dii ...` | `nf metrics dump --source dii ...` |
| `nf utils run-cmd ...` | `nf cluster exec ...` |

## Related Issues

- Issue #1245: clearer names for `nf data check/query`, `config download-*`, `events save-azure` and `metrics dump-dii`
- Issue #1247: move `nf utils run-cmd` out of the utils grab-bag to `nf cluster exec`
- Issue #1129: the spec download command
- Issue #1051: the schema download command

## Related Documentation

- [CLI reference](../reference/cli.md)
- [Configuration guide: Spec files](../getting-started/configuration.md#spec-files)
- [Digital Advisor API](../usage/digital-advisor-api.md#schema)
- [ADR-0035](0035-nf-doctor-runs-static-environment-and-read-only-live-checks-with-fix-hints.md)
- [ADR-0036](0036-digital-advisor-client-is-a-read-only-graphql-client-with-rotating-refresh-token-write-back.md)
- [ADR-0038](0038-nf-config-download-spec-fetches-the-committed-api-specs-of-the-installed-release.md)
- [ADR-0040](0040-split-cluster-data-commands-out-of-nf-cache-into-nf-data.md)
