---
title: "ADR-0043: Shared --format and --output options for commands that print data"
description: Nineteen commands that print data take --format table|json|csv and --output FILE, and in a JSON or CSV run messages go to stderr.
date: 2026-12-09
audience:
  - contributors
tags:
  - adr
---

# ADR-0043: Shared --format and --output options for commands that print data

## Status

Accepted

`nf data check` is now `nf data find`; see [ADR-0044](0044-cli-commands-are-noun-groups-with-verb-subcommands-named-for-what-they-do.md).

## Context

Commands that print data chose their output with their own flags. `--json` and `--csv` were separate booleans, and `--json` silently won over `--raw`, `--count` and `--flat`. `licenses get --csv` wrote a timestamped file in the output directory, `events get --output` defaulted to `ems_output.csv`, and `cifs session --csv/-c PATH` (now `cifs sessions`) printed the table and also wrote a file, or a timestamped file when PATH was a directory. `cache cluster show` ignored `--json` when no cluster was named. Warnings went to stdout, so `--json` output mixed with them could not be parsed.

## Decision

Nineteen commands take the same pair of options, declared by `output_options()` in `pynetappfoundry.cli.options`: `data query|check|compliance`, `cache cluster show`, `cache cluster history list|show|snapshot`, `cache schema`, `doctor`, `licenses get`, `events get` and `cifs sessions`, and, since #1249, `cache cluster status`, `cache cluster history diff`, `cache occm status|agents`, `cache aiqum status`, `licenses check` and `licenses savings`.

- `--format table|json|csv` picks the format. Each command declares the formats it supports and its default.
- `--output FILE` writes JSON or CSV to a file instead of stdout.
- Neither has a short flag. `-o` is the global `--output-dir`, and `-c` is the global `--config-dir`.

`OutputSpec.from_params()` in `pynetappfoundry.cli.output` enforces one rule:

- An explicit `--format` wins. Otherwise `--output` infers the format from its extension, `.json` or `.csv`, case-insensitive. Otherwise the command's default applies.
- The command exits 2 for an unknown extension, an inferred format the command does not support, `--output` with `--format table`, and `--output` naming a directory.
- `--raw`, `--count` and `--flat` only work with the table format. With JSON, CSV or `--output` they exit 2 instead of being silently overridden.
- JSON and CSV are plain text written by `write_json`, `write_csv` and `write_text`, to stdout or to a file (UTF-8, parent directories created). They are not written through Rich, which wraps lines and reads `[...]` as markup.

| Command | Formats (default) |
| :-- | :-- |
| `data query`, `data check`, `data compliance`, `licenses get`, `licenses check`, `licenses savings`, `cifs sessions`, `cache cluster status`, `cache occm status`, `cache occm agents`, `cache aiqum status` | table, json, csv (table) |
| `cache cluster show`, `cache cluster history list\|show\|diff\|snapshot`, `cache schema`, `doctor` | table, json (table) |
| `events get` | json, csv (csv) |

#1249 extended the options to the status, agents, license check/savings and history diff commands; this is additive, not breaking.

A JSON or CSV run always writes valid output, even with nothing to report (issue #1313): `data find` writes `{}` or a CSV header, `data compliance` writes `[]` or a CSV header, and `data query` writes `{}` or a CSV header before it exits 1 with "No results found.". `--output FILE` is rewritten on every such run, so a stale file never survives a run that found nothing. A usage error (an unknown cluster, rule or field, or a bad selector) writes nothing and leaves the file untouched. The table prints only when there are results.

In a machine-mode run, meaning `--format json|csv` or any `--output`, warnings, errors and progress lines go to stderr, so stdout holds only the data. In table mode they stay on stdout, as ADR-0022 sets for `CliError`. The exception (#1353) is a failure or an incomplete result, and nothing selected: those are reported on stderr in every format, so JSON or CSV on stdout still parses at exit 1 or 2 ([ADR-0022](0022-one-cli-error-exit-convention-raise-clierror.md) item 8).

The old flags are removed with no deprecation period. The change is breaking and carries a `BREAKING CHANGE:` footer.

## Rationale

- One rule is learned once and holds for 19 commands.
- A script can parse stdout without filtering out messages.
- Inferring the format from the extension keeps `--output report.csv` to one option.
- Rejecting table-only options with machine formats replaces a silent override with an error.

## Alternatives considered

- Keep `--json` and `--csv` beside `--format`: rejected, because two ways to say one thing persist.
- Short flags: rejected, because `-o` and `-c` are global options.
- A deprecation period: rejected, because the admin chose a single breaking change.

## Consequences

- Scripts that used the old flags must change; see the migration table.
- ADR-0022 keeps `CliError` on stdout in table mode, and the new stream rule applies only in machine mode. ADR-0022 points here.

## Migration

| Old | New |
| :-- | :-- |
| `--json` on `data query\|check\|compliance`, `cache cluster show\|history`, `cache schema`, `doctor` | `--format json` |
| `--csv` on `data query\|check\|compliance` | `--format csv` |
| `licenses get --csv` (timestamped file in the output dir) | `--format csv` prints to stdout; `--output F.csv` writes a file |
| `licenses get --csv --output F` | `--output F.csv` |
| `events get` (always wrote `ems_output.csv`) | CSV to stdout; `--output ems_output.csv` keeps the old file |
| `events get --output F` | `--output F.csv`, or `--output F.json` for JSON |
| `cifs session --csv PATH` (table and file) | `--output F.csv` writes only the file; the directory form is gone |
| `--raw`, `--count` or `--flat` with `--json` or `--csv` | exit 2; use the table format |

## Related Issues

- Issue #1243: shared `--format` and `--output` options for commands that list data
- Issue #1249: extended the options to the status, agents, license check and savings, and history diff commands
- Issue #1313: an empty result writes valid JSON or CSV and rewrites `--output`
- Issue #1353: failures and gaps go to stderr in every format; `data query` and `data find` with nothing selected still write the empty result, then exit 2

## Related Documentation

- [CLI reference: output format](../reference/cli.md#output-format)
- [Using the CLI](../usage/cli.md)
- [ADR-0022](0022-one-cli-error-exit-convention-raise-clierror.md)
- [ADR-0042](0042-one-cluster-selector-for-every-multi-cluster-command.md)
