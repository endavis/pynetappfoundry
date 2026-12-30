---
title: CLI Guide
description: The nf command-line interface, its module layout, and how to extend it
audience:
  - users
  - contributors
tags:
  - cli
  - usage
---

# CLI Guide

## Purpose

This page documents the **application's user-facing command-line
interface**: the `nf` console script shipped by the `pynetappfoundry`
package. It covers the entry point, the module layout, how to add new
commands, and how to test them. For every command and option, see the
[CLI Reference](../reference/cli.md).

This page does **not** cover `doit`, which is a contributor-only
development task runner. For `doit` tasks, see the
[Doit Tasks Reference](../development/doit-tasks-reference.md). For the
architectural rationale behind the runtime/dev split, see
[Tooling Roles and Architectural Boundaries](../development/tooling-roles.md).

## Quick reference

After installing the package, the `nf` command is available on your
`PATH`:

```bash
$ nf --help
Usage: nf [OPTIONS] COMMAND [ARGS]...

  NetApp Foundry - ONTAP administration tools.

Options:
  --version              Show the version and exit.
  -c, --config-dir PATH  Configuration directory path. Can also be set via
                         NF_CONFIG_DIR env var.
  -o, --output-dir PATH  Output directory path.
  --debug / --no-debug   Enable debug logging.
  -h, --help             Show this message and exit.

Commands:
  cache     Cluster metadata cache management.
  cifs      CIFS / SMB inspection commands.
  config    Configuration management commands.
  doctor    Check configuration, environment and API access, with fix hints.
  events    Event management commands.
  licenses  License management commands.
  metrics   Metrics commands.
  reports   Report generation commands.
  utils     Utility commands.

$ nf licenses get --all
$ nf licenses get -f '{"env": "Prod"}'
$ nf cache cluster status
```

Global options go before the command group: `nf -c ./config --debug cache status`.

During development, prefix invocations with `uv run` to use the project
virtual environment:

```bash
uv run nf cache cluster status
```

## Entry point and module layout

The CLI is registered in `pyproject.toml` as a console script:

```toml
[project.scripts]
nf = "pynetappfoundry.cli:nf"
```

`pynetappfoundry.cli` re-exports the `nf` group from
`src/pynetappfoundry/cli/main.py`. When the package is installed (via `uv
sync`, `pip install`, etc.), the build backend generates an `nf`
executable that calls it.

The CLI is a package, with one subpackage per command group and one
module per command:

```text
src/pynetappfoundry/cli/
├── __init__.py        # re-exports nf
├── main.py            # the nf group, global options, group registration
├── decorators.py      # @with_config
├── utils.py           # Rich output helpers: print_info, print_error, print_table, ...
└── commands/
    ├── cache/         # check, clear, compliance, history, inspect, query, refresh, schema, show, status
    ├── cifs/          # sessions
    ├── cluster/       # exec
    ├── config/        # init-sops, set-credential, show, validate
    ├── doctor.py      # doctor
    ├── events/        # get, save-azure
    ├── licenses/      # check, get, savings
    ├── metrics/       # dump
    ├── reports/       # html, inventory, locks, space-usage
    └── utils/         # sqlite-to-excel
```

## How the CLI is structured

The CLI uses [click](https://click.palletsprojects.com/). The rationale is
in [ADR-9014: Use click for application CLI](../decisions/9014-use-click-for-application-cli.md).

- **`nf` is a `click.Group`** defined in `main.py`. It owns the global
  options (`--config-dir`, `--output-dir`, `--debug`) and stores them in
  `ctx.obj` for commands to read. It accepts `-h` as well as `--help`.
- **Each command group is a `click.Group`** in
  `commands/<group>/__init__.py`. It imports its commands and attaches them
  with `add_command()`.
- **Registration is explicit.** `main.py` imports every group and calls
  `nf.add_command(<group>)`. Nothing is discovered automatically.
- **`@cluster_selector()`** declares the cluster selector, `-C, --cluster`,
  `-f, --filter` and `-a, --all`. Exactly one is required; with none, or with
  more than one, the command exits 2. A filter that is empty, has a non-string
  value or matches no configured cluster also exits 2. Commands that read the
  cache call `resolve_cached_clusters()`, which also exits 2 for a name that is
  neither cached nor configured and returns the configured clusters with no
  cached data, for the command to warn about and exit non-zero. A selection
  that resolves to no cluster (`--all` on an empty cache or an empty
  configuration) is "nothing selected": raise `nothing_selected_error()`, which
  exits 2 on stderr; `@with_config` does this for you
  ([ADR-0042](../decisions/0042-one-cluster-selector-for-every-multi-cluster-command.md)).
- **`@output_options(*formats, default="table")`** declares `--format` and
  `--output FILE` and passes the command an `output: OutputSpec`. Write data
  with `write_json`, `write_csv` or `write_text` from
  `pynetappfoundry.cli.output`. In a JSON or CSV run, messages go to stderr
  ([ADR-0043](../decisions/0043-shared-format-and-output-options-for-commands-that-print-data.md)).
  Place it below `@click.command()` and above `@with_config`.
- **`@with_config(action)`** reads the selector, builds a `Config` from the
  global options, and calls the command with
  `config` and `clusters` keyword arguments. Any exception becomes a
  `click.ClickException` prefixed with `action`.
- **Commands are thin.** They parse options, read data through the data layer,
  and print with the helpers in `src/pynetappfoundry/cli/utils.py`. The logic lives in the runtime
  package; the report data lives in `src/pynetappfoundry/reports/` ([Report Data Layer](report-data.md)).

A group, from `src/pynetappfoundry/cli/commands/licenses/__init__.py`:

```python
import click

from pynetappfoundry.cli.commands.licenses.check import check
from pynetappfoundry.cli.commands.licenses.get import get
from pynetappfoundry.cli.commands.licenses.savings import savings


@click.group()
def licenses() -> None:
    """License management commands."""
    pass


licenses.add_command(check)
licenses.add_command(get)
licenses.add_command(savings)
```

## How to add a new command

To add a command to an existing group:

1. **Create `src/pynetappfoundry/cli/commands/<group>/<command>.py`** with a
   `@click.command()` function. If it runs across a set of clusters, add
   `@cluster_selector()` and `@with_config("<action> failed")`. A command that
   reads one cluster's record takes a positional `CLUSTER` instead. If it
   prints data, add `@output_options("table", "json")` (list the formats it
   supports) above `@with_config`, take an `output: OutputSpec` argument, and
   write JSON or CSV with `write_json` or `write_csv`.
2. **Register it** in `commands/<group>/__init__.py` with
   `<group>.add_command(<command>)`.
3. **Keep business logic out of the command.** Read data through the data
   layer, put reusable logic in the runtime package, and print with
   `print_info`, `print_warning` or `print_table` from
   `src/pynetappfoundry/cli/utils.py`. Report an error by raising
   `CliError(msg, exit_code=...)` from `pynetappfoundry.cli.errors` rather than
   printing and calling `ctx.exit(1)` ([ADR-0022](../decisions/0022-one-cli-error-exit-convention-raise-clierror.md)).
   Use `EXIT_OK`, `EXIT_FAILED` and `EXIT_USAGE` for the codes. A command that
   reads or collects data writes what it could read, then ends with
   `finish_run(what, failed=..., incomplete=..., total=..., matched=...)`: it
   returns for a complete run and otherwise raises so the exit code says what
   happened (1 for anything failed or not known to be complete; with `matched`,
   as in `data find` and `data compliance`, 1 means matches and failed or
   incomplete is 2). Failures and gaps always go to stderr, so JSON and CSV on
   stdout still parse. Collect the gaps with `QueryBuilder.problems` or
   `DataSource.problems_for(cluster)`, or `db.collection_gaps(cluster, paths)`;
   do not log a skipped item and return less without reporting it.
   If a user may accept a known partial result, add `@allow_partial_option()`
   (from `pynetappfoundry.cli.options`, below `@cluster_selector()`), take an
   `allow_partial: bool = False` parameter and pass `finish_run(..., allow_partial=allow_partial)`.
   A command with its own message ends through `raise_or_accept(error, accept=allow_partial and
   not all_failed(failed, total))` instead. Both still fail when every cluster failed, and your
   command must not accept errors of its own (a write failure, an unsent email, a broken rule)
   this way.
   The `print_*` helpers escape Rich markup in the message. When you call
   `console.print` or `Table.add_row` directly with remote data or exception
   text, wrap it in `rich.markup.escape` or pass `markup=False`; otherwise text
   such as `[/x]` raises `MarkupError`.
4. **Add tests** under `tests/unit/cli/commands/<group>/` (see
   [Testing CLI commands](#testing-cli-commands)).
5. **Document it** in the [CLI Reference](../reference/cli.md).

```python
# src/pynetappfoundry/cli/commands/licenses/expiring.py
from __future__ import annotations

from typing import Any

import click

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.options import cluster_selector
from pynetappfoundry.cli.utils import print_info
from pynetappfoundry.core.config import Config


@click.command()
@cluster_selector()
@click.option("--days", default=30, show_default=True, help="Look-ahead window.")
@with_config("License expiry check failed")
def expiring(config: Config, clusters: dict[str, dict[str, Any]], days: int) -> None:
    """List licenses expiring within DAYS."""
    for name in clusters:
        print_info(f"Checking {name}...")
```

To add a new command group, create `commands/<group>/__init__.py` with a
`@click.group()` function, then import it in `main.py` and register it with
`nf.add_command(<group>)`. Add the group to the `-h` / `--help` checks in
`tests/unit/cli/test_main.py`.

## Testing CLI commands

Use click's in-process `CliRunner` to invoke `nf` without spawning a
subprocess. It is faster than `subprocess.run`, has no shell-quoting
pitfalls, and gives you direct access to exit codes and captured output.
Point `-c` at a temporary config directory and patch the data access the
command makes:

```python
# tests/unit/cli/commands/cache/test_clear.py
from pathlib import Path

from click.testing import CliRunner

from pynetappfoundry.cli.main import nf


def test_clear_no_args_shows_error(tmp_path: Path) -> None:
    """clear without a cluster selector is rejected."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.toml").write_text('[ontapapi.general]\nbase_api_path = "/api"\n')

    result = CliRunner().invoke(nf, ["-c", str(config_dir), "cache", "cluster", "clear"])

    assert result.exit_code == 2
    assert "Select clusters with --cluster/-C, --filter/-f or --all/-a." in result.output
```

Test helper functions (`_check_cluster_licenses`, `_matches_user`, ...)
directly where that is simpler than driving them through the CLI.

What to cover for every new command:

- **Happy path** with default arguments (exit code 0, expected output).
- **Each option**, long form and short form.
- **`-h` / `--help`**: exit code 0, and the two produce the same output.
- **Error paths**: missing required arguments, invalid values, no cluster selector, and
  invalid `--filter` JSON (both exit 2). Click writes the message to
  `result.output`.

## See also

- [CLI Reference](../reference/cli.md): every command, option and example.
- [Usage Guide](basics.md): importing the package as a library.
- [API Reference](../reference/api.md): full API documentation.
- [Doit Tasks Reference](../development/doit-tasks-reference.md): the
  contributor-only task runner. Not the same thing as this page.
- [Tooling Roles and Architectural Boundaries](../development/tooling-roles.md):
  why the runtime CLI and dev tooling are kept separate.
- [ADR-9014: Use click for application CLI](../decisions/9014-use-click-for-application-cli.md)
