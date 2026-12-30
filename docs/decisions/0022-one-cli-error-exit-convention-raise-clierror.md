---
title: "ADR-0022: One CLI error-exit convention: raise CliError"
description: Commands report errors by raising CliError, a ClickException that keeps the red stdout output, instead of print_error plus ctx.exit.
date: 2026-11-10
audience:
  - contributors
tags:
  - adr
---

# ADR-0022: One CLI error-exit convention: raise CliError

## Status

Accepted. Amended by [#1353](https://github.com/endavis/pynetappfoundry/issues/1353): item 8 (exit 0 means complete) and the stderr rule of items 2 and 7. Amended by [#1418](https://github.com/endavis/pynetappfoundry/issues/1418): item 8 gains `--allow-partial` and the private CLI exception. Amended by [#1461](https://github.com/endavis/pynetappfoundry/issues/1461): item 8 extends `--allow-partial` to the commands that end with their own message.

## Context

Commands left an error three ways: `print_error(...)` then `ctx.exit(n)` (the large majority), a plain `click.ClickException`, and `raise SystemExit`. The first needs two statements at every site and can be followed by code that runs when `ctx.exit` is mocked or caught. `ctx.exit` inside a broad `try/except Exception` is also caught, because `click.exceptions.Exit` is an `Exception` (`cache history snapshot --restore` printed a bogus `Failed to restore snapshot: 1`). A plain `ClickException` prints `Error: msg` on stderr, which differs from the red stdout line of `print_error`.

## Decision

1. **Commands report an error by raising `CliError`** (`src/pynetappfoundry/cli/errors.py`, a `click.ClickException`): `raise CliError(msg)` exits 1, `raise CliError(msg, exit_code=2)` exits 2. The codes are the constants `EXIT_OK` (0), `EXIT_FAILED` (1) and `EXIT_USAGE` (2). The top-level handler in `NfGroup` already passes `ClickException` through.
2. **`CliError.show()` keeps the existing output**: the red escaped message on stdout through the shared console (stderr in machine mode, or whenever `stderr=True` is passed, as item 8 does), and the same log record. Optional `hints` (Rich markup lines) print after the message; `exc=` logs the traceback and prints it under `--debug`.
3. **`CliError` records the debug flag when it is constructed.** Click calls `show()` after the context is popped, so `is_debug_mode()` is always false there.
4. **`ctx.exit(0)` stays** for early successful exits. The grep-style commands `nf data find` and `nf data compliance` (formerly `nf cache check` and `nf cache compliance`) keep 1 for "matches or violations found" and 2 for an error; they end through `finish_run` (item 8) with `matched=`, and their error paths (code 2) raise `CliError(msg, exit_code=2)`.
5. **Existing plain `ClickException` raises are kept** (decorators, reports), except that a selection resolving to no cluster is now `nothing_selected_error` (item 8); the locks report and CIFS sessions now use the partial-failure `CliError` of item 7; switching them would move their output from stderr to stdout.
6. **A `CliError` raised inside a broad `except Exception` is re-raised first** (`except CliError: raise`).
7. **A multi-cluster command that cannot read some clusters finishes the rest, then exits 1** (2 for `data find` and `data compliance`, item 8). It writes the output for the clusters that worked, names the failed clusters in that output (a `Missing clusters` worksheet or section for `reports space-usage` and `reports html`) and in the error message, then raises `CliError` (exit 1). When no cluster worked it writes no empty output and raises `CliError`. The shared helpers `incomplete_error` and `raise_if_incomplete` in `src/pynetappfoundry/cli/errors.py` build the message (`<what> incomplete: could not read N cluster(s): a, b`, or `<what> failed: could not read any cluster: a, b`). `licenses check` and `events get` follow the same rule with their own message text. Item 8 generalises this rule to data that is not known to be complete.

8. **Exit 0 means everything that was asked for was read completely** (#1353). A command that reads or collects data ends with `finish_run(what, failed=, incomplete=, total=, matched=)` in `src/pynetappfoundry/cli/errors.py`, after it has written the output it could produce:
    - Complete: exit 0.
    - A cluster that could not be read, a cache path that is `incomplete` or `unknown`, or a fetch that skipped part of its data: exit 1.
    - `data find` and `data compliance` keep 1 for matches or violations, so failed or incomplete is 2 there, and 2 wins over 1. A run that is complete with matches exits 1; one with a failure exits 2 even when it found matches (they are still printed). This is the same code path, selected by `matched=`.
    - **Nothing selected** (`--all` on an empty cache, no configured cluster or AIQUM instance, a selection that resolves to no cluster) is a usage error: exit 2 through `nothing_selected_error()`, on stderr. It was a warning with exit 0.
    - Failures and gaps always go to **stderr**, in every output format and at every exit code, so JSON or CSV on stdout still parses. `incomplete_error` and `raise_if_incomplete` stay as wrappers and now write to stderr too.
    - **`--allow-partial`** (#1418) lets a user accept a known partial result. `finish_run(..., allow_partial=True)` then prints the same message and gap lines on stderr as a yellow note starting with `Accepted with --allow-partial` and returns, so the exit code follows the complete-run rule (0, or 1 for matches in `data find` and `data compliance`). These commands have it: `cache cluster refresh`, `cache cluster history diff`, `cache aiqum refresh`, `cache occm refresh`, `cifs sessions`, `data query`, `data find`, `data compliance`, `events get`, `events save-azure`, `licenses check`, `licenses get`, `licenses savings`, `metrics dump`, `reports html`, `reports inventory`, `reports locks` and `reports space-usage`. A command with its own message ends through `raise_or_accept(error, accept=allow_partial and not all_failed(failed, total))` (#1461); `all_failed` is the same test `finish_run` uses. Stdout does not change. Never accepted: a run in which every cluster failed (or `failed` given without `total`), a refresh in which a cluster could not be written to the cache, a compliance rule that could not be loaded, merged or run (only the `completeness` stage is accepted), and the early errors (nothing selected, bad expression, no results). Also never accepted: a failed write of a workbook, an output file or a SQLite database (including the metrics databases of `metrics dump`), an email that was not sent (`licenses check`), a `metrics dump` run in which no volume had its rows stored, and a `cache occm refresh` run in which no agent was collected. `cluster exec` does not have the option: it runs commands that may change a cluster, so a failure is not a gap in data that was read. `cache cluster clear` does not have it either.
    - **A refused private CLI path does not fail `nf cache cluster refresh`** (#1418), with or without the option. A path qualifies when it is `incomplete`, not truncated, and every problem has the reason `not_permitted` on a mapping whose endpoint starts with `/private/cli/`. It is named on stderr, and the stored status stays `incomplete`, so a command that reads the path still reports the gap. A refused `cloud_targets` still exits 1.
    - Completeness is carried with the data: the fetch layer reports what it skipped as `FetchProblem` records, the collector stores a status per cache path, and a path with no stored status is `unknown`, never complete ([Cache System: Completeness](../reference/cache.md#completeness)).

## Rationale

- One statement per error exit, and control flow ends at the raise.
- Exit codes and output text stay the same, so scripts that read them are unaffected.
- It builds on click's own error path, so nothing outside the command layer changes.

## Consequences

- New commands raise `CliError` for errors instead of `print_error` plus `ctx.exit(1)`.
- `print_exception` takes a `debug` argument and logs with `exc_info=exc`, so it can be called from `show()`.
- One output change: `cache history snapshot --restore` on an incompatible schema no longer prints the extra `Failed to restore snapshot: 1`; the exit code stays 1.
- `CliError` output stays on stdout in table mode. In a machine-mode run (`--format json|csv` or `--output`) it goes to stderr, so stdout holds only the data; see [ADR-0043](0043-shared-format-and-output-options-for-commands-that-print-data.md). The exceptions are the errors item 8 defines (a failure or gap, and nothing selected): they go to stderr in every mode (`CliError(..., stderr=True)`).
- Breaking (#1353): a command that used to exit 0 with a warning now exits non-zero when data was skipped or could not be confirmed. Existing caches read `unknown` until `nf cache cluster refresh --all` runs once. An empty `--all` selection exits 2 instead of 0. `data find` and `data compliance` exit 2 instead of 0 or 1 when something failed or is incomplete.

## Related Issues

- Issue #942: one CLI exit convention via CliError
- Issue #904: CLI error handling and exit convention (parent)
- Issue #1320: exit 1 when a selected cluster cannot be read (partial-failure rule)
- Issue #1353: completeness carried with fetched data and one exit policy
- Issue #1418: `--allow-partial` and the private CLI refusal that does not fail a refresh
- Issue #1461: `--allow-partial` for the commands that end with their own message

## Related Documentation

- [CLI Reference: Exit Codes](../reference/cli.md#exit-codes)
- [CLI usage: adding a command](../usage/cli.md)
