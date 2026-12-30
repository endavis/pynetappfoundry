---
title: CLI Reference
description: Command-line interface documentation
audience:
  - users
tags:
  - reference
  - cli
---

# CLI Reference

Complete reference for the `nf` command-line interface.

## Global Options

All commands support these global options:

| Option | Description |
|--------|-------------|
| `--version` | Show version and exit |
| `-c, --config-dir PATH` | Configuration directory path |
| `-o, --output-dir PATH` | Output directory path |
| `--debug / --no-debug` | Enable debug logging and print full tracebacks for unexpected errors |
| `--help` | Show help and exit |

### Cluster Selection

Every command that runs across a set of clusters takes the same three options.
Give exactly one of them:

| Option | Selects |
|--------|---------|
| `-C, --cluster NAME` | The named cluster. Repeat it to select several |
| `-f, --filter JSON` | The clusters that match the filter |
| `-a, --all` | Every cluster |

With none of them, or with two or more, the command exits 2 with a usage error
before it does any work. An invalid filter JSON also exits 2, as does an empty filter object `{}` or a
non-string filter value. A filter that matches no configured cluster exits 2
and names the filter; no client is built and no email is sent. A `--cluster` name
that is not in the configuration exits 2 and lists the available clusters.

The commands are `data query|find|compliance`, `cache cluster refresh|clear`,
`reports html|inventory|locks|space-usage`, `licenses get|check|savings`,
`events get|save-azure`, `cifs sessions`, `metrics dump --source dii` and
`cluster exec`. `cluster spi get|list` also takes the selector but needs the selection to
resolve to exactly one cluster (exit 2 otherwise). `data query|find|compliance` and `cache cluster clear`
read the cache, so there `--all` means every cached cluster and a `--cluster` name is checked
against the cache and the configuration:

| Selection | Result |
|-----------|--------|
| `-C` name neither cached nor configured | Exit 2 before any output, with a hint listing the cached and configured clusters |
| `-C` or `-f` cluster configured but not cached | A warning names it. The cached clusters are still processed and printed, then the exit code is non-zero: 2 for `data find` and `data compliance`, 1 for `data query` and `cache cluster clear` (see [Exit Codes](#exit-codes)) |
| Cached but no longer configured | Accepted, so `cache cluster clear` can still remove it |
| `--all` | Every cached cluster. An empty cache is "nothing selected": the error goes to stderr and the command exits 2 (`data query|find` still write an empty JSON or CSV result first) |
| `--live` (`data query`, `data find`) | A configured cluster with no cached data is valid, with no warning. An unknown name still exits 2. With `--all` the target is every configured cluster, not every cached one |

`cache cluster clear` clears the cached clusters first and then exits 1; it also exits 1 when you cancel
the prompt and a selected cluster had no cached data. `cache cluster refresh` does not read the cache,
so it accepts a configured cluster that has none.

A command that reads one cluster's record keeps a positional `CLUSTER`:
`cache cluster show`, `cache cluster inspect`, `cache cluster history list` and
`cache cluster history snapshot`. `cache cluster history list CLUSTER` exits 2 when CLUSTER is neither
configured nor has history; `cache aiqum clear INSTANCE` exits 2 for an instance that is neither
configured nor cached. `nf doctor` keeps its optional `-C, --cluster` and
`-f, --filter`, which narrow the checks; with neither it checks every cluster.

```bash
-C cluster1 -C cluster2
-a
```

The filter is a JSON object matched against cluster metadata fields such as
`bu` (business unit) and `env` (environment):

```bash
-f '{"bu":"Business","env":"Prod"}'
```

The built-in `scope` key matches the [scope](config-schema.md#scopes) a cluster
belongs to; `""` means a cluster outside any scope:

```bash
-f '{"scope":"Org1"}'
-f '{"scope":"Org1","env":"Prod"}'
```

### Output Format

Commands that print data take the same two options:

| Option | Meaning |
|--------|---------|
| `--format table\|json\|csv` | The output format. Each command offers the formats in the table below |
| `--output FILE` | Write JSON or CSV to FILE instead of stdout. Parent directories are created and an existing file is overwritten |

Neither has a short flag, because `-o` is the global `--output-dir` and `-c` is the global `--config-dir`.

The format is resolved in this order:

1. An explicit `--format` wins.
2. Otherwise `--output` infers it from the extension, `.json` or `.csv`, case-insensitive.
3. Otherwise the command's default applies.

The command exits 2 when `--output` has any other extension (and no `--format`), when the inferred format is not one the command offers, when `--output` is combined with `--format table`, and when `--output` names a directory. An error writing the file exits 1.

JSON and CSV are written as plain text. In such a run (`--format json|csv` or any `--output`) warnings, errors and progress lines go to stderr, so stdout holds only the data. With the table format they stay on stdout.

JSON and CSV are written even when there is nothing to report, and `--output FILE` is rewritten on every run, so a stale file never survives a run that found nothing: `data find` writes `{}` (or a CSV header), `data compliance` writes `[]` (or a CSV header), and `data query` writes `{}` (or a CSV header) before it exits 1 with "No results found.". A usage error (an unknown cluster, rule or field, a bad selector) writes nothing and leaves the file untouched.

`--raw` (`data query`), `--count` (`data find`) and `--flat` (`cache schema`) only work with the table format. With `--format json|csv` or `--output` they exit 2.

| Command | Formats (default) |
|---------|-------------------|
| `data query`, `data find`, `data compliance`, `licenses get`, `licenses check`, `licenses savings`, `cifs sessions`, `cache cluster status`, `cache occm status`, `cache occm agents`, `cache aiqum status` | `table`, `json`, `csv` (`table`) |
| `cache cluster show`, `cache cluster history list\|show\|diff\|snapshot`, `cache schema`, `doctor` | `table`, `json` (`table`) |
| `events get` | `json`, `csv` (`csv`) |

`licenses get`, `cifs sessions`, `licenses check`, `licenses savings`, `cache cluster status`, `cache occm status`, `cache occm agents` and `cache aiqum status` write JSON as a list of objects keyed by their CSV column names. The JSON and CSV values are raw: no Rich markup, `None` as `null` (an empty CSV field), numbers as numbers and full ISO datetimes. An empty result is `[]` (a header-only CSV) with the warning on stderr and exit 0. `licenses check` always writes its issues, `[]` when there are none, before it sends email or exits 1 for an unreadable cluster; email is unchanged. In a JSON or CSV run the table summaries and `Run 'nf ... refresh'` hints do not reach stdout. `cache occm agents` writes `Agents` as a list in JSON and joined with `, ` in CSV. `cache cluster history diff` has no CSV: it writes one object with `id`, `cluster_name`, `changed_at`, `category` (the `-c` filter or `null`) and `changes`. `events get` writes its event objects.

```bash
nf cache schema --format json | python -m json.tool
nf data compliance --all --output violations.csv
nf events get --all --format json
```

**Migration from the old flags**

| Old | New |
|-----|-----|
| `--json` | `--format json` |
| `--csv` on `data query\|check\|compliance` | `--format csv` |
| `licenses get --csv` (timestamped file in the output directory) | `--format csv` prints to stdout; `--output F.csv` writes a file |
| `licenses get --csv --output F` | `--output F.csv` |
| `events get` (always wrote `ems_output.csv`) | CSV on stdout; `--output ems_output.csv` keeps the old file |
| `events get --output F` | `--output F.csv`, or `F.json` for JSON |
| `cifs session --csv PATH` (table and file) | `--output F.csv` writes only the file; the directory form is gone |

See [ADR-0043](../decisions/0043-shared-format-and-output-options-for-commands-that-print-data.md).

## Commands

### licenses

License management commands.

```bash
nf licenses [OPTIONS] COMMAND [ARGS]...
```

**Subcommands:**

| Command | Description |
|---------|-------------|
| `get` | Get license information from clusters |
| `check` | Check clusters for licensing issues |
| `savings` | Calculate license savings information |

**`licenses get` options:**

| Option | Description |
|--------|-------------|
| `-C, --cluster NAME` | Select a cluster by name. Repeat to select several |
| `-f, --filter TEXT` | JSON cluster filter, e.g. `'{"bu":"Business","env":"Prod"}'` |
| `-a, --all` | Select every cluster |
| `--format [table\|json\|csv]` | Output format (default: table) |
| `--output FILE` | Write JSON or CSV to FILE; the extension picks the format |
| `--live` | Bypass the cache and fetch licenses live from each cluster |

!!! note "About `--live`"
    The `--live` flag bypasses the metadata cache and fetches the data
    directly from each cluster over the network. This is **significantly
    slower** than the default cache-backed path. `licenses get`, `data query`
    and `data find` support it; the other commands read from the cache.
    On `data find` it cannot be combined with `--where`.

**`licenses check` options:**

| Option | Description |
|--------|-------------|
| `-C, --cluster NAME` | Select a cluster by name. Repeat to select several |
| `-f, --filter TEXT` | JSON cluster filter |
| `-a, --all` | Select every cluster |
| `--send-email / --no-send-email` | Send email notification (default: enabled) |
| `--format [table\|json\|csv]` | Output format (default: table) |
| `--output FILE` | Write the data to a file; the format comes from the extension or `--format` |
| `--allow-partial` | Exit 0 when some clusters or data could not be read; the gaps are still named on stderr. A run in which everything failed still exits 1 |

**`licenses savings` options:**

| Option | Description |
|--------|-------------|
| `-C, --cluster NAME` | Select a cluster by name. Repeat to select several |
| `-f, --filter TEXT` | JSON cluster filter |
| `-a, --all` | Select every cluster |
| `--format [table\|json\|csv]` | Output format (default: table) |
| `--output FILE` | Write the data to a file; the format comes from the extension or `--format` |

The `License Type` column uses the same labels as `licenses check`: `ONTAP BYOL`, `ONTAP Cloud Capacity`, `Data Tiering` and `ONTAP Select`.

### reports

Report generation commands.

```bash
nf reports [OPTIONS] COMMAND [ARGS]...
```

**Subcommands:**

| Command | Description |
|---------|-------------|
| `html` | Generate HTML reports with hierarchical tree view |
| `inventory` | Generate the inventory spreadsheet (Excel) |
| `locks` | Generate client lock reports (Excel) |
| `space-usage` | Generate space usage reports (Excel) |

All `reports` subcommands take the [cluster selector](#cluster-selection):
`-C, --cluster`, `-f, --filter` or `-a, --all`.

`inventory` and `html` read AWS cloud provider details from the OCCM cache first and fall back to
the ONTAP CLI path per cluster (Azure and GCP always use the CLI path); see [Report Cloud Details](../usage/report-cloud-details.md).

`inventory` writes every node: the first two in the fixed `Node-1`/`Node-2` columns, further nodes in
`Node-3 Name`, `Node3 IP` and `Node 3 Serial` columns added after the last fixed column. `Type` is
`CVO` or `CVO HA` for cloud clusters, `ONTAP Select` or `On-prem FAS`/`AFF`/`ASA` when the node model
says so (ONTAP Select models start with `FDvM`), and `Unknown` otherwise.

`space-usage` and `locks` accept `--allow-partial`: clusters that could not be read are still named on stderr and the workbook is still written, but the command exits 0. If no cluster could be read, or the workbook cannot be written, it still exits 1.

`space-usage` totals every provider found (Azure and AWS first, then GCP, on-prem and any other).
`Cluster Type` comes from the node model or serial: `CVO` or `CVO HA` for cloud nodes, `On-prem` or
`On-prem HA` otherwise. An offline volume's used space is unknown and left blank, not counted as zero.
The `% Used` totals are summed used over the summed provisioned space of volumes whose used space is
known (the `Provisioned (Used Known) TiB` column), not an average of per-volume percentages.

### events

Event management commands.

```bash
nf events [OPTIONS] COMMAND [ARGS]...
```

**Subcommands:**

| Command | Description |
|---------|-------------|
| `get` | Get EMS events from clusters |
| `save-azure` | Save Azure maintenance events to database |

**`events get` options:**

| Option | Description |
|--------|-------------|
| `-C, --cluster NAME` | Select a cluster by name. Repeat to select several |
| `-f, --filter TEXT` | JSON cluster filter |
| `-a, --all` | Select every cluster |
| `-s, --severity` | Filter by severity: `emergency`, `alert`, `error`, `notice`, `informational`, `debug` |
| `-n, --name TEXT` | Filter by event name (repeatable) |
| `--format [json\|csv]` | Output format (default: csv, on stdout) |
| `--output FILE` | Write to FILE instead of stdout; the extension picks the format |
| `--sort [time|-time]` | Sort order (default: `time` ascending; `-time` for descending) |
| `-l, --limit INTEGER` | Maximum number of events to retrieve (default: 50) |
| `--allow-partial` | Exit 0 when some clusters or data could not be read; the gaps are still named on stderr. A run in which everything failed still exits 1 |

`nf events get` has no console table. It prints CSV on stdout, or JSON with `--format json`; `--output events.csv` writes the file the command wrote before. The CSV includes `cluster`, `node`, `time`, `name`, `severity`, and `message` columns.

**`events save-azure` options:**

| Option | Description |
|--------|-------------|
| `-C, --cluster NAME` | Select a cluster by name. Repeat to select several |
| `-f, --filter TEXT` | JSON cluster filter |
| `-a, --all` | Select every cluster |
| `--allow-partial` | Exit 0 when some clusters or data could not be read; the gaps are still named on stderr. A run in which everything failed still exits 1 |

### cifs

CIFS / SMB inspection commands.

```bash
nf cifs [OPTIONS] COMMAND [ARGS]...
```

**Subcommands:**

| Command | Description |
|---------|-------------|
| `sessions` | List active CIFS/SMB sessions across in-scope clusters |

**`cifs sessions` options:**

| Option | Description |
|--------|-------------|
| `-C, --cluster NAME` | Select a cluster by name. Repeat to select several |
| `-f, --filter TEXT` | JSON cluster filter |
| `-a, --all` | Select every cluster |
| `-u, --user TEXT` | Match `user` or `mapped_unix_user`. Substring by default; glob when `*`, `?`, or `[` is present |
| `-i, --ip TEXT` | Match `client_ip`. Exact IP, glob (`10.1.2.*`), or CIDR (`10.1.2.0/24`) |
| `--case-sensitive / --case-insensitive` | Match the `--user` pattern case-sensitively (default: case-insensitive) |
| `--format [table\|json\|csv]` | Output format (default: table) |
| `--output FILE` | Write JSON or CSV to FILE instead of the table; the extension picks the format |

CIFS sessions are transient and never cached; every invocation queries each in-scope cluster live via the ONTAP REST API (there is no `--live` flag because there is no cache to bypass). The Rich table renders without column truncation regardless of terminal width; the CSV and JSON exports use the same column names.

### metrics

Metrics commands.

```bash
nf metrics [OPTIONS] COMMAND [ARGS]...
```

**Subcommands:**

| Command | Description |
|---------|-------------|
| `dump` | Dump per-volume metrics into SQLite. `--source dii` is the only source for now |

**`metrics dump --source dii` options:**

| Option | Description |
|--------|-------------|
| `-C, --cluster NAME` | Select a cluster by name. Repeat to select several |
| `-f, --filter TEXT` | JSON cluster filter |
| `-a, --all` | Select every cluster |
| `--source [dii]` | **Required.** Metrics source. Only `dii` for now |
| `-d, --date TEXT` | **Required.** Anchor date in `YYYY-MM-DD` format. The query window is centered on this date in UTC (see `--window-days`) |
| `--interval TEXT` | Aggregation interval forwarded to DII (default: `60s`; accepts e.g. `5m`, `1h`) |
| `--window-days INTEGER` | Total UTC days in the query window centered on `--date` (default: `3`, yielding `(date - 1 day)` through `(date + 2 days)`) |
| `--allow-partial` | Exit 0 when some clusters or data could not be read; the gaps are still named on stderr. A run in which everything failed still exits 1 |

`metrics dump --source dii` writes one SQLite database per cluster per date (`{cluster}_{date}_metrics.db`) and stores each SVM/volume pair in its own table named `m_<svm>_2<volume>`. In each of the two names `_` becomes `__`, `-` becomes `_0`, `.` becomes `_1` and an ASCII uppercase letter `X` becomes `_x`, so the table name is lowercase and different pairs never share a table, even though SQLite compares table names case-insensitively (for example SVM `a-b` volume `C` is `m_a_0b_2_c` and SVM `a` volume `b-C` is `m_a_2b_0_c`). A volume whose table name would exceed 512 characters or contain a character outside letters, digits, `_`, `.` and `-` is skipped and reported as a failure. Tables from older versions (`{vserver_name}-{volume_name}`) stay in existing databases untouched: they are never read, merged, renamed or dropped.

The command processes every selected cluster, then exits 1 if the DII client cannot be created, the window is invalid, or any cluster or volume failed; the message names each failure and how many clusters succeeded. `Metrics saved to database` is printed only when nothing failed. A cluster with no volumes is a warning, not a failure. With `--allow-partial` the command exits 0 when the rows of at least one volume were stored and every database write worked; the failures are still named on stderr. It still exits 1 when nothing was stored, when a database could not be opened or written, when the DII client cannot be created, or when the window is invalid.

### cache

Cluster metadata cache management. The cache stores discoverable ONTAP cluster information that doesn't change frequently. `nf cache aiqum` manages the separate AIQUM cache.

```bash
nf cache [OPTIONS] COMMAND [ARGS]...
```

**Subcommands:**

| Command | Description |
|---------|-------------|
| `cluster` | ONTAP cluster metadata cache: refresh, status, clear, show, inspect and history (see below) |
| `schema` | Display the cache metadata schema |
| `occm` | Refresh and inspect the Console agent (OCCM) cache (see below) |
| `aiqum` | Manage the AIQUM cache (see below) |

**`cache cluster` sub-subcommands:**

| Command | Description |
|---------|-------------|
| `refresh` | Refresh the metadata cache for the selected clusters (`-C`, `-f` or `-a`). Exits 1 when a cluster failed or a cache path is not known to be complete, unless `--allow-partial` is given or the only gap is private CLI data refused to the role (see [Exit Codes](#exit-codes)); no cluster selected exits 2 |
| `show` | Display cached metadata for a cluster; the section `collection_status` shows what each refresh recorded per cache path (see below) |
| `status` | Show cache status for all clusters, with a `Completeness` column: `complete`, `incomplete` or `unknown` (`--format table\|json\|csv`, `--output`) |
| `clear` | Clear the metadata cache for the selected clusters (`-C`, `-f` or `-a`; `-y, --force` skips the prompt) |
| `history` | View cache change history (see below) |
| `inspect` | Inspect cache, CLI, and API data for a single object |

**`cache cluster history` sub-subcommands:**

| Command | Description |
|---------|-------------|
| `list` | List change history events (optionally filtered by cluster, limit, or date range) |
| `show` | Show full details of a specific change by change ID |
| `diff` | Show a human-readable formatted diff for a specific change (`--format table\|json`, `--output`). Changes an incomplete collection could not confirm are listed as `unconfirmed` and make it exit 1, unless `--allow-partial` is given |
| `snapshot` | Get the cache state for a cluster at a specific date (optionally `--restore`) |
| `prune` | Permanently delete old records (`--keep N`, `--before DATE`; at least one required; the newest record per cluster is kept) |

```bash
# List recent changes for a cluster
nf cache cluster history list cluster1 -n 50

# Show the formatted diff for change #5
nf cache cluster history diff 5

# Snapshot a cluster's cached state as of a given date
nf cache cluster history snapshot cluster1 -d 2024-06-01
```

**Completeness (`collection_status`).** Every refresh records, for each cache path of each cluster (for example `storage.volumes`), whether the fetch read everything: `complete`, `incomplete` or, for a path with no recorded status, `unknown`. A cache written before this was recorded reads `unknown` for every path, never `complete`; run `nf cache cluster refresh` to find out. `nf cache cluster status` shows the worst state over a cluster's paths in its `Completeness` column (`-` for a cluster that is not cached). `nf cache cluster show CLUSTER collection_status` shows the stored statuses: per path the state, `truncated`, `rows_kept` and the problems (each holds the mapping, a reason, the request path, a parent name and the exception type and HTTP status; never a host, a response body or an exception message). A refresh whose optional fetch could not be read (the cloud metadata of a cluster in the cloud, the mediator, or a role that is refused a private CLI path) keeps the previous rows and marks the path `incomplete`; this exits 1, except that a path only a refused private CLI fetch left incomplete is named on stderr and does not change the exit code. In `history list` a diff summary shows `?N` for N unconfirmed changes.

**`cache occm` sub-subcommands:**

| Command | Description |
|---------|-------------|
| `refresh [--scope NAME]` | Discover the Console agents and refresh the OCCM cache; `--scope` limits it to one configured Console account scope and leaves the other scopes' cache untouched. Exits 1 if any agent, mapping or organization failed, or an organization had an agent item that could not be read (the cache is still written; the agents of such an organization are not pruned). With `--allow-partial` it exits 0 when at least one agent was collected |
| `status [--ttl DAYS]` | Per-agent table (`--format table\|json\|csv`, `--output`): discovery status, mappings, records, oldest `cached_at`, age, Fresh, Stale or Not collected, and `Completeness` (`complete`, `incomplete` or `unknown`) |
| `agents [PUBLIC_ID]` | (`--format table\|json\|csv`, `--output`) The agents that manage a working environment, or every working environment and its agents |
| `clear [AGENT_ID] [--all] [--force/-y]` | Clear one agent's cached rows, or everything with `--all`; asks for confirmation unless `--force` (`-y`) |

```bash
nf cache occm refresh --scope prod
nf cache occm status --ttl 7
nf cache occm agents <publicId>
nf cache occm clear --all -y
```

**`cache aiqum` sub-subcommands:**

| Command | Description |
|---------|-------------|
| `refresh` | Collect an AIQUM instance (or `-a, --all` configured instances) into the cache. With `--all` and no configured instance it exits 2. Exits 1 if an instance failed; with `--allow-partial` it exits 0 when at least one instance was refreshed |
| `status` | Show cached instances and mappings with Fresh, Stale, Not cached or Orphaned status (`-t, --ttl` days, default 30; `--format table\|json\|csv`, `--output`) |
| `clear` | Clear one instance or `-a, --all` (`-y, --force` skips the prompt) |

```bash
# Refresh every configured AIQUM instance
nf cache aiqum refresh --all

# Show the AIQUM cache status, stale after 7 days
nf cache aiqum status --ttl 7

# Clear one instance without confirmation
nf cache aiqum clear aiqum1 -y
```

`nf cache refresh`, `nf cache status`, `nf cache clear`, `nf cache show`, `nf cache inspect` and `nf cache history` were removed without a deprecation period, because they never shipped in a release. Use `nf cache cluster refresh|status|clear|show|inspect|history` instead; the old paths now fail with "No such command".

`cache cluster inspect` takes a cluster name and an object name, and accepts
`-t, --type` to choose the object type (default: `volume`; other values include
`aggregate`, `broadcast_domain`, `cloud_metadata`, `cluster_peer`, `license`,
`network_lif`, `node`, `svm`).

### data

Query and check cluster data. By default these commands read the local cache; `--live` fetches from the clusters instead. They were formerly `nf cache query`, `nf cache check` and `nf cache compliance`; those paths were removed with no deprecation period, because no release shipped the aliases.

```bash
nf data [OPTIONS] COMMAND [ARGS]...
```

**Subcommands:**

| Command | Description |
|---------|-------------|
| `query` | Query specific fields from cached metadata |
| `find` | Query cached model data with filtering |
| `compliance` | Run config-driven compliance checks against cached data |

All three take the [cluster selector](#cluster-selection) (`-C, --cluster`, `-f, --filter` or
`-a, --all`). `--raw` on `data query` needs exactly one `-C`. A `-C` name that is neither cached nor
configured exits 2, and a configured cluster with no cached data is named in a warning and makes the
run exit non-zero (see [cluster selection](#cluster-selection)).

The three commands also report **incomplete data**. A cache path that the last refresh could not read
completely, or has no recorded completeness (a cache written before it was recorded reads `unknown`),
counts as not known to be complete; so does a live fetch that skipped a parent or got an unexpected
response. `data query` checks the paths of the field groups it reads, `data find` the model it
queries, and `data compliance` the model of each rule it runs; a gap in a model the command did not
read does not change the exit code. The results that could be read are still printed or written, and
the exit code follows the [rule below](#exit-codes). Each failure and gap is named on stderr in every
output format, so JSON or CSV on stdout still parses. With `--live`, a cluster that cannot be read
fails that cluster and the rest are still queried.

`data compliance -k NAME` checks `NAME` against the rules in effect for the selected clusters (global rules
and per-cluster overrides); an unknown name exits 2 and lists the available rules. `data find -F FIELDS`
checks each field against the model's declared fields and exits 2 for an unknown name; list the valid
ones with `nf cache schema --flat`. A list field needs an index or wildcard before a sub-field, such as
`management_interfaces[0].name`.

`data query` also takes `--live` (fetch only the requested field groups from the clusters), `--raw`, and
`--key PATH`, the identifier field that labels wildcard and filter-predicate results (default order:
`name`, `svm.name`, `uuid`, then the array index). `data find` takes `-w, --where` (repeatable),
`-F, --fields`, `--count` and `--live`.

### config

Configuration management commands. View and validate pynetappfoundry
configuration, bootstrap SOPS encryption, and store encrypted credentials.

```bash
nf config [OPTIONS] COMMAND [ARGS]...
```

**Subcommands:**

| Command | Description |
|---------|-------------|
| `show` | Display current configuration (sensitive values masked by default) |
| `validate` | Validate configuration files |
| `init-sops` | Initialize SOPS encryption with age for credential storage |
| `set-credential` | Set encrypted credentials for a cluster, resource type or settings secret |
| `download` | Download each API's schema (`digitaladvisor`) or committed OpenAPI spec (`ontap`, `aiqum`, `dii`, `console`) into the config directory |

**`config show` options:**

| Option | Description |
|--------|-------------|
| `-s, --section TEXT` | Show only a specific section (e.g. `clusters`, `settings`, `users`) |
| `--scope TEXT` | Show only this [scope](config-schema.md#scopes)'s own files, not a merged view: its objects, its `users`, `monitoring` and `consoleapi` files (`enc` masked) and its `scope.toml` description and tags. Keys the scope does not set fall back to the root. `-s` selects one of those sections. An unknown scope exits 1 |
| `--unmask` | Show secret-bearing values (passwords, tokens, `enc`, encrypted values) unmasked; without it they are masked at every level, including per-cluster entries (use with caution) |

Without `--scope` the summary adds a `Scopes:` line when the config has scopes.

**`config validate` options:**

| Option | Description |
|--------|-------------|
| `--scope TEXT` | Check this scope instead of the root settings: its clusters, AIQUM, connectors and Cloud Insights tenants with their credentials, its `users.toml` sections (errors are keyed `<scope>/users...`), its `monitoring.toml` and its Console account (`Not configured (optional)` when it has no `consoleapi.toml` `[general]`). It checks no spec file. An unknown scope exits 1 |

Checks that all configuration files parse and
contain valid values. A settings section that is absent is reported as not
configured; one that is present but invalid, or whose `SOPS[...]` value cannot be
decrypted, is reported as Invalid. Without `--scope` the root settings are checked,
including a root Console row (`Console: Not configured (optional)` without an account,
`Console: no root account; scope accounts: ...` when only scopes have one, which
`--scope <scope>` checks; a broken account fails validation).

When a Console account has a `client_id` but no `client_secret` and `users.toml` `[console]`
holds a token, validate adds a hint: the secret was probably stored as a refresh token. It
gives the exact `nf config set-credential --setting consoleapi.client_secret` command, with
`--scope NAME` for a scope.

Validate also checks, in root mode, the `aiqumapi.toml` `[general]` section (an error when the `[aiqums]`
inventory exists without it), each `[aiqums]`, `[connectors]` and `[cloudinsights]` entry, the credentials
of each AIQUM and Cloud Insights tenant, and the spec file of every configured API in `<config>/apis/`.
These sections appear only when they have rows. A missing credential or an invalid entry is an error
(exit 1); a missing spec file is a warning (exit 0) whose hint is `nf config download --api API`. An
error is followed by a fix hint, for example `nf config set-credential --type aiqums --name NAME --user USER`.
No check calls the network or prints a secret. To also check the environment and API
access, use [`nf doctor`](#doctor). See
[Configuration: What `nf config validate` checks](../getting-started/configuration.md#what-nf-config-validate-checks).

**`config init-sops` options:**

| Option | Description |
|--------|-------------|
| `--key-path PATH` | Path to store the age private key (default: `~/.sops/age/keys.txt`) |
| `--force` | Replace the existing key file; the old key is restored if generating the new one fails |

`init-sops` exits non-zero when it sets nothing up (an existing key that cannot be read, or a failed key generation). `set-credential` exits non-zero when the password was not stored, including when plain text storage is declined.

**`config set-credential` options:**

| Option | Description |
|--------|-------------|
| `--cluster TEXT` | Set credentials for a specific cluster. Alias for `--type clusters --name TEXT` |
| `--type` | Set default credentials for all resources of a type: `aiqums`, `azure`, `cloudinsights`, `clusters`, `connectors`, `console`, `ibm` (`console` stores the Console refresh token, not the client secret; `--user` is only a label and the password prompt takes the token. Store the client secret with `--setting consoleapi.client_secret`) |
| `--setting TARGET` | Store one SOPS-encrypted settings secret: `consoleapi.client_secret`, `consoleapi.service_token`, `consoleapi.user_token`, `diiapi.api_ro_token`, `diiapi.api_rw_token`, `digitaladvisorapi.personal_access_token`, `digitaladvisorapi.access_token`, `digitaladvisorapi.refresh_token` or `settings.smtp_password`. Prompts for the value (hidden, with confirmation) or reads `--password-stdin`, encrypts it and writes `<field> = "SOPS[...]"` into the right file and table, keeping comments. Cannot be combined with `--cluster`, `--type`, `--name`, `--user`, `--no-encrypt` or `--read-write`; needs `sops` (no plain text fallback). If more than one non-data file carries the target's stem, it refuses and lists them |
| `--name TEXT` | With `--type`, set credentials for that one inventory object, written to its data file entry. An unknown name lists the available ones. For a token-style secret, `--user` is only a label and the password prompt takes the token. Not valid with `--cluster` or `--type console` |
| `--scope TEXT` | With `--type` alone, write to `<config>/<scope>/users.toml` (created if missing) instead of the root `users.toml`. With `--cluster` or `--name`, it must equal the object's own scope; a mismatch fails, names the object's real scope (or the root) and writes nothing. An unknown scope lists the available ones. With `--setting`, only `consoleapi.*` targets accept it: the value goes to `<config>/<scope>/consoleapi.toml` `[general]`, created if missing |
| `--user TEXT` | Username (required with `--cluster` and `--type`, not allowed with `--setting`) |
| `--password TEXT` | Deprecated: the value is visible in the process list and shell history. Prompts (hidden) when omitted; prefer that or `--password-stdin` |
| `--password-stdin` | Read the password, or with `--setting` the value, from one line of standard input |
| `--no-encrypt` | Store password as plain text (not recommended) |
| `--read-write` | Store the value as a Cloud Insights tenant's own read-write key (`rw_enc` on its data entry). Needs `--type cloudinsights` and `--name`; takes no `--user` and rejects `--cluster`. Every check runs before the key is prompted (hidden) or read with `--password-stdin` |

Without `--scope`, `--type console` writes the root Console account's refresh token. With `--scope Org1` it writes the refresh token to the `[console]` section of the scope's own `users.toml`; a warning is printed when that scope has no Console account (a `[general]` table in its own `consoleapi.toml`), and the token is still written.

`--setting` prints the file, table and key it wrote and `Value: (encrypted)`, never the value. It warns when the counterpart is missing: `client_secret` without `client_id`, SMTP `password` without `user`, or a newly created `consoleapi.toml` (it still needs `client_id` and `org_id`). A missing file is created, a root API settings file in `<config>/apis/<name>/` and a scope file in the scope directory; an unknown scope is rejected.

`nf config encrypt-value` was removed in favour of `--setting` (see [ADR-0031](../decisions/0031-one-command-stores-every-sops-secret-and-encrypt-value-is-removed.md)).

**`config download` options:**

| Option | Description |
|--------|-------------|
| `--api` | `ontap`, `aiqum`, `dii`, `console` or `digitaladvisor`. Without it, every configured API whose file is missing |
| `--force` | Replace a schema or spec that already exists |

The API picks the method. `digitaladvisor` sends the GraphQL introspection query with no `Authorization` header (introspection needs no credentials, so this works before any token is set) and writes `<config>/apis/digitaladvisor/schema.json`; `graphql_url` and `timeout` come from `digitaladvisorapi.toml` `[general]` when set, otherwise the defaults. A network error, a non-2xx status or a response without `data.__schema` exits 1 and writes nothing. See [Digital Advisor API](../usage/digital-advisor-api.md#schema).

`ontap`, `aiqum`, `dii` and `console` download the committed spec from GitHub at the installed release (the tag `v<version>`, or for a development build the commit its version names) and write it verbatim to `<config>/apis/ontap/all.json`, `<config>/apis/aiqum/all.json`, `<config>/apis/dii/all.json` or `<config>/apis/console/console_openapi.yaml`. The download must parse (YAML for `.yaml`, else JSON) and have a `paths` map before it is written. A version with no release or commit, an unknown ref (a development build's commit that was not pushed), an HTTP error, a network error or an unusable body exits 1 and writes nothing for that API. It never writes `apis/occm/`.

`--api` handles that API even when it is not configured. Without `--api`, an API counts as configured when its settings file has a `[general]` section, which now includes Digital Advisor. An existing file, schema or spec, is skipped without `--force`; when nothing is to be done it says so and exits 0. One failure does not stop the other downloads; when both a schema and a spec run, the failures are listed together and the exit code is 1. Before [ADR-0044](../decisions/0044-cli-commands-are-noun-groups-with-verb-subcommands-named-for-what-they-do.md) the schema command replaced the file every time; it now needs `--force`. See [Configuration guide: Spec files](../getting-started/configuration.md#spec-files) and [ADR-0038](../decisions/0038-nf-config-download-spec-fetches-the-committed-api-specs-of-the-installed-release.md).

### doctor

Check the configuration, the environment and API access, with a fix hint for each problem.

```bash
nf doctor [OPTIONS]
```

It runs three groups of checks and shows each result as `ok`, `warning`, `error` or `skipped`:

1. **Config:** the static checks of `nf config validate`, with section titles prefixed `Config:`.
2. **Environment (offline):** `sops` on PATH, the age key, that every `SOPS[...]` value decrypts (no value is printed), a warning for each known secret field that holds a plaintext value, with the `nf config set-credential` command that encrypts it (the value is never printed; a warning does not fail doctor), each cache (ONTAP, AIQUM, OCCM) by presence, age (stale after 30 days) and schema version, and that your `[clusters]` names match Console's. Caches are opened read-only: doctor never creates or migrates one.
3. **Live:** read-only requests, one per configured API (the requests change nothing remotely, but the first contact with a host records its TLS fingerprint or SSH host key locally, see below): ONTAP `/cluster` (and that the configured name matches), AIQUM `/datacenter/cluster/clusters?max_records=1`, DII `/assets/storages/count` (and a second row for the optional read-write key, the same `GET` sent with it; it is skipped when no key is set, or when the read-only request failed for a reason other than an HTTP error), Digital Advisor one GraphQL query (`clusters(pageSize: 1) { cursor }`), and for Console a token per account, the organizations, the agents and each active agent's `about`. The Console OAuth token request is a `POST` to the token endpoint (it changes no Console resource); accounts with a static token make none. The Digital Advisor query is a `POST` that reads only. A personal access token is only probed; with both credentials a rejected PAT falls back to the refresh pair and the row is a WARNING with a PAT renewal hint; a refresh-token pair is probed with the stored access token, and only a missing, expired or rejected one is refreshed, with the rotated tokens written to `digitaladvisorapi.toml` (the row says so). No Digital Advisor row appears when it is not configured. The first contact with an ONTAP or AIQUM host records its TLS fingerprint in the local trust store. With `--ssh`, an opt-in "ONTAP SSH" row per selected cluster connects over SSH and runs the read-only `node show`; a cluster with no `ip` is an `error` (a configured cluster that could not be checked), and the first SSH contact records the host key in the local trust store (trust on first use). Node and volume counts are not reported.

**`doctor` options:**

| Option | Description |
|--------|-------------|
| `--offline` | Skip the live checks: no network request is made |
| `--api TEXT` | Limit every check to these APIs: `ontap`, `aiqum`, `dii`, `console`, `digitaladvisor` (comma-separated, case-insensitive). Each API keeps its settings, credentials, SOPS and plaintext secret values, cache and live check, plus the shared `sops` and age-key checks when it has SOPS values. SMTP, Licensing, Monitoring, Azure and IBM rows are hidden. An unknown name exits 2 |
| `--scope TEXT` | Check only this scope's settings, objects and Console account. An unknown scope exits 1 |
| `-C, --cluster NAME` | Narrow the ONTAP checks to this cluster. Repeat to select several. Combines with `-f` and `--scope` by intersection. An unknown name exits 2 and lists the available clusters |
| `-f, --filter TEXT` | JSON cluster filter for the ONTAP live and cache checks and the Console cluster comparison |
| `--ssh` | Also connect to each selected cluster over SSH and run `node show` (ONTAP only; skipped by `--offline`) |
| `--format [table\|json]` | `json` prints one JSON document: `sections` (each with `title`, `group` and `results`), `summary`, `skipped` (a list of `section`, `subject` and `label` per skipped row) and `offline` |

**Console cluster names:** a `[clusters.NAME]` key must equal the cluster's name in Console; when Console reports no cluster name for a working environment (seen on some Azure working environments), the working environment name is used instead. With `--api ontap` or `--api console` (or neither), the "Console clusters" section compares the config with the OCCM cache, per Console account, offline. A key Console knows under another name (found by cluster UUID, then by any management IP, node LIFs included) is an `error`, with a hint to rename the key. A key not found in Console, and a Console cluster not in your config, are `warning`s. A missing or stale OCCM cache is a `warning` with the hint `nf cache occm refresh`; nothing is compared then. With `-f` or `-C`, Console-only clusters are not reported.

Exit code 1 when any result is an `error`; warnings and skipped rows do not fail. A missing API spec file for a configured API, and Console accounts that cannot be resolved for the cluster-name comparison, are an `error` (the API was not verified; fix it with `nf config download-spec`). Every skipped row is listed after the `Summary:` line in the table and under the `skipped` key in JSON. A `-f` or `-C` selection that matches no cluster (with `ontap` selected and clusters configured) exits 2 and checks nothing; when only `--scope` leaves no cluster, the ONTAP section shows one `skipped` row. When the age key is a file readable by group or others, the environment checks add a `warning` with `chmod 600`. No output contains a credential, a token or a ciphertext. A DII `403` is a warning (the token authenticated but lacks the Assets read scope); a `401` is an error. The same holds for the DII read-write key row; an unset key is `skipped`, because it is optional.

```bash
nf doctor
nf doctor --offline
nf doctor --api console --scope Org1
nf doctor --offline --api console
nf doctor --api digitaladvisor
nf doctor --api ontap -C cluster1 --ssh
nf doctor --format json
```

Use `nf config validate` for an offline check in CI. See [ADR-0035](../decisions/0035-nf-doctor-runs-static-environment-and-read-only-live-checks-with-fix-hints.md) and [Configuration: nf doctor or nf config validate](../getting-started/configuration.md#nf-doctor-or-nf-config-validate).

### cluster

Live operations on clusters. For cached cluster data, see `nf cache cluster`.

```bash
nf cluster [OPTIONS] COMMAND [ARGS]...
```

**Subcommands:**

| Command | Description |
|---------|-------------|
| `exec` | Run an ONTAP CLI command on matching clusters via SSH |
| `spi get` | Download one node file over the SPI web service |
| `spi list` | List a node directory over the SPI web service |

**`cluster exec`**: takes a single quoted ONTAP CLI command as its argument,
and takes the [cluster selector](#cluster-selection) to select clusters.
A cluster counts as failed when the command exits non-zero, reports no exit status,
prints a line starting with `Error:` (after any bell, control characters or whitespace), or stops to ask for confirmation (it is never
answered). One cluster's failure does not stop the others; the summary names the
clusters that succeeded and those that failed, and the command exits non-zero.
It has no `--allow-partial` option: it runs commands that may change a cluster, so a failure is not a gap in data that was read.
Standard error from a command that succeeded is printed under that cluster, prefixed `stderr:`.
It was `nf utils run-cmd`, which is removed with no alias; see
[ADR-0044](../decisions/0044-cli-commands-are-noun-groups-with-verb-subcommands-named-for-what-they-do.md).

**`cluster spi`**: browses and downloads node files (logs, core dumps) over the
`/spi` web service, using the cluster's stored credentials and the TLS trust
store. Both subcommands take the [cluster selector](#cluster-selection) and
`--node/-n NODE`, and the selection must resolve to exactly one cluster, or the
command exits 2.

- `nf cluster spi list -C NAME -n NODE [PATH]` lists a directory (the node root
  without `PATH`). It takes `--format table|json` and `--output FILE`.
- `nf cluster spi get -C NAME -n NODE PATH [-o DIR] [--force/-y]` saves one file
  under its own name. `-o` defaults to the output directory (`nf -o` /
  `NF_OUTPUT_DIR`). The body is streamed to `<name>.part` and renamed on success.
  An existing file is kept unless `--force/-y` is given.
- `PATH` is relative to the node root and cannot contain `..` or a leading `/`.
- Exit codes: 2 for a usage error (bad path, selection not one cluster), 1 for
  anything else. HTTP 401, 403 and 404 print a hint (credentials, the account's
  access to the `spi` web service, node name or path).

!!! warning "Not yet verified against a live cluster"
    The `/spi/<node>/<path>` URL layout, the basic-auth login and the HTML shape
    of a directory listing come from ONTAP documentation. They have not been
    verified against a live cluster.

### utils

Utility commands.

```bash
nf utils [OPTIONS] COMMAND [ARGS]...
```

**Subcommands:**

| Command | Description |
|---------|-------------|
| `sqlite-to-excel` | Convert a SQLite database to an Excel workbook |

**`utils sqlite-to-excel`**: takes a `DB_PATH` argument and an optional
`--output PATH` for the destination Excel file (defaults to the same name
as the database with a `.xlsx` extension).

## Examples

### License Management

```bash
# Get licenses for all clusters (cache-backed, fast)
nf licenses get --all

# Get licenses for a filtered set of clusters
nf licenses get -f '{"bu":"Business","env":"Prod"}'

# Write licenses to a CSV file
nf licenses get --all --output licenses.csv

# Bypass the cache and fetch licenses live from each cluster (slow)
nf licenses get --all --live

# Check clusters for license issues and send email notifications
nf licenses check --all

# Run the license check without sending email
nf licenses check --all --no-send-email

# Calculate potential license savings across a filtered fleet
nf licenses savings -f '{"env":"Prod"}'
```

### Report Generation

```bash
# Generate the HTML tree report for all clusters
nf reports html --all

# Generate the HTML tree report for a filtered subset
nf reports html -f '{"bu":"Business","env":"Prod"}'

# Generate the client locks Excel workbook
nf reports locks --all
# The workbook holds byte_range, share_level, op_lock and delegation locks. Offset and
# Length are filled for byte_range only. A lock row that cannot be written is named on the
# console and the command exits 1 after saving the report, unless you add --allow-partial.

# Generate the space-usage Excel workbook
nf reports space-usage -f '{"env":"Prod"}'
```

### Event Monitoring

```bash
# Get the oldest 50 events from each cluster (default; add --sort -time for the newest)
nf events get --all

# Get only error-severity events
nf events get --all -s error

# Filter by one or more event names
nf events get --all -n vsa.mlx.nic.detach -n vsa.mlx.nic.attach

# Sort descending by time and limit to 200 events
nf events get --all --sort -time -l 200

# Write events to a CSV file instead of stdout
nf events get --all --output events.csv

# Record Azure maintenance events to the database
nf events save-azure -f '{"env":"Prod"}'
```

### Metrics Collection

```bash
# Dump DII metrics for a 3-day window centered on 2025-04-13 for all clusters
nf metrics dump --source dii --all --date 2025-04-13

# Dump the same 3-day window for a filtered set of clusters
nf metrics dump --source dii --date 2025-04-13 -f '{"env":"Prod"}'
```

### CIFS Inspection

```bash
# List all active CIFS sessions across the cached clusters
nf cifs sessions --all

# Find sessions for a specific user (substring, case-insensitive)
nf cifs sessions --all -u jdoe

# Glob match against fully-qualified domain user
nf cifs sessions --all -u 'DOMAIN\jdoe'

# Find every session originating from a CIDR range, scoped to Prod
nf cifs sessions -i 10.1.2.0/24 -f '{"env":"Prod"}'

# Combine user + IP filters
nf cifs sessions --all -u '*jdoe*' -i 10.1.2.0/24

# Export to CSV instead of printing the table
nf cifs sessions --all -u jdoe --output ./jdoe-sessions.csv
```

### Configuration

```bash
# Display the full loaded configuration (secrets masked)
nf config show

# Show only the clusters section
nf config show -s clusters

# Reveal passwords and tokens (use with caution)
nf config show --unmask

# Show one scope's own files, or only its users section
nf config show --scope Org1
nf config show --scope Org1 -s users

# Validate all configuration files
nf config validate

# Validate one scope (clusters, users, monitoring and Console account)
nf config validate --scope Org1

# Initialize SOPS + age encryption for credential storage
nf config init-sops

# Initialize SOPS with a custom key path, overwriting any existing key
nf config init-sops --key-path ~/.my-keys/age.txt --force

# Set encrypted credentials for a specific cluster
nf config set-credential --cluster mycluster --user admin

# Set default credentials for all clusters
nf config set-credential --type clusters --user admin

# Set credentials for one AIQUM, or store one Cloud Insights tenant's API token
nf config set-credential --type aiqums --name aiqum1 --user admin
nf config set-credential --type cloudinsights --name tenant1 --user token

# Store that tenant's own read-write key (for DII writes)
nf config set-credential --type cloudinsights --name tenant1 --read-write

# Store the Console refresh token (the user is a label; the prompt takes the token)
nf config set-credential --type console --user console

# Write a scope's own defaults (its own users.toml) and its Console refresh token
nf config set-credential --type clusters --scope Org1 --user admin
nf config set-credential --type console --scope Org1 --user console

# Store a password without encryption (not recommended)
nf config set-credential --cluster mycluster --user admin --no-encrypt

# Store a settings secret, encrypted, in the right file (no pasting)
nf config set-credential --setting consoleapi.client_secret
nf config set-credential --setting consoleapi.client_secret --scope Org1
nf config set-credential --setting diiapi.api_ro_token
nf config set-credential --setting diiapi.api_rw_token
nf config set-credential --setting settings.smtp_password
```

### Utilities

```bash
# Check connectivity for all clusters; add --ssh to check SSH (needed by `cluster exec`)
nf doctor --api ontap
nf doctor --api ontap --ssh

# Run an ONTAP CLI command across matching clusters
nf cluster exec "vol show" -f '{"env":"Prod"}'

# List and download node files over the SPI (one cluster)
nf cluster spi list -C c1 -n node1 etc/log
nf cluster spi get -C c1 -n node1 etc/log/ems -o ./logs

# Convert a SQLite database produced by `metrics dump --source dii` to Excel
nf utils sqlite-to-excel cluster1_2025-04-13_metrics.db

# Convert with a custom output path
nf utils sqlite-to-excel cluster1_2025-04-13_metrics.db --output metrics-report.xlsx
```

### Cache Management

```bash
# Refresh cache for a single cluster
nf cache cluster refresh -C cluster1

# Refresh cache for all configured clusters
nf cache cluster refresh --all

# Refresh with verbose progress output
nf cache cluster refresh --all -v

# Exit 0 even if some clusters failed, for a scheduled job (see Exit Codes)
nf cache cluster refresh --all --allow-partial

# List all cached clusters
nf cache cluster show

# Show all cached data for a cluster
nf cache cluster show cluster1

# Show only a specific section (cloud, cluster, cluster_traits, nodes, network, storage,
# license_packages, mediator, relationships or protocols); applies to JSON too
nf cache cluster show cluster1 -s nodes

# Output cached data as JSON
nf cache cluster show cluster1 --format json

# Query specific fields using dot notation
nf data query -C cluster1 cloud.instance_type

# Query multiple fields
nf data query -C cluster1 cloud.provider cluster.version.full

# Query all cached clusters
nf data query --all cloud.instance_type

# Query with cluster filter
nf data query -f '{"env":"Prod"}' cloud.provider cloud.region

# Query with JSON output (for scripting)
nf data query -C cluster1 cloud.instance_type --format json

# Query with raw output (values only, single cluster)
nf data query -C cluster1 cluster.version.full --raw

# Query array elements
nf data query -C cluster1 nodes[0].name

# Query all array items with wildcard [*] -- each result is labelled with
# an identifier for the item it came from (name, svm.name, uuid, or the
# array index as a fallback, in that order)
nf data query -C cluster1 nodes[*].name
# test-cluster:
#   nodes[*].name:
#     node-01: node-01
#     node-02: node-02

# Choose the identifier field explicitly (overrides the default order
# for every wildcard/filter field in the query)
nf data query -C cluster1 protocols.cifs_services[*].security.session_security --key svm.name

# Wildcard with raw output (one "key<TAB>value" line per item, for scripting)
nf data query -C cluster1 nodes[*].name --raw

# Wildcard with JSON output: a list of {"key", "value"} records per field
# (not a flat array -- see ADR-0020; this is a breaking change from
# versions that returned a flat list for wildcard/filter fields)
nf data query -C cluster1 nodes[*].name --format json
# {"cluster1": {"nodes[*].name": [{"key": "node-01", "value": "node-01"}, ...]}}

# CSV output (no identifier column for plain, non-wildcard fields)
nf data query --all cloud.provider cloud.region --format csv

# CSV with wildcards: a "key" column is added after "cluster" and there is
# one row per item. Fields are joined by item identity (which array and
# position), not by key or list index; an item matched by only some fields
# gets empty cells for the others. A cluster that matched nothing gets one
# row with an empty key (JSON shows "field": [])
nf data query -C cluster1 nodes[*].name nodes[*].serial_number --format csv

# Filter predicate (select items by field value) -- matches are labelled
# with an identifier the same way wildcard results are
nf data query -C cluster1 'volumes["name=vol1"].size'

# OR filter (match multiple values)
nf data query -C cluster1 'volumes["name=vol1 || name=vol2"].size'

# Glob pattern (match by substring or pattern, * and ? supported)
nf data query -C cluster1 'volumes["name=*PROD*"].size'

# Single-quoted predicate (alternative syntax)
nf data query -C cluster1 "volumes['state=online'].name"

# Dotted field in a filter predicate -- the field left of "=" is resolved
# as a dotted path inside each item; a missing intermediate key is no match
nf data query -C cluster1 'volumes["svm.name=svm1"].name'
nf data query --all 'protocols.cifs_services["security.session_security=none"].svm.name'

# SVM web services (vserver services web), collected through the private CLI
# passthrough -- which SVMs have sysmgr or saml enabled? --key service_key
# labels each result vserver/name (e.g. svm1/sysmgr)
nf data query --all 'storage.svm_web_services["name=sysmgr || name=saml"].enabled' --key service_key

# Nested wildcards compose identifiers with '/' (e.g. svm1/vol1)
nf data query -C cluster1 'storage.svms[*].volumes[*].size' --format json

# View cache schema as tree
nf cache schema

# View schema as flat list of queryable paths
nf cache schema --flat

# Output JSON schema
nf cache schema --format json

# Check cache status
nf cache cluster status

# Check with custom staleness threshold
nf cache cluster status --ttl 7

# Clear cache for a cluster
nf cache cluster clear -C cluster1

# Clear all cached data
nf cache cluster clear --all

# Clear without confirmation
nf cache cluster clear --all -y

# Check: find volumes where autosize mode is not grow_shrink
nf data find -C cluster1 storage.volumes \
    -w "autosize.mode != 'grow_shrink'" \
    -F name,svm.name,autosize.mode

# Check all clusters for a model filter
nf data find --all storage.volumes \
    -w "autosize.mode != 'grow_shrink'"

# Check with cluster filter and data filter
nf data find -f '{"env":"Prod"}' storage.volumes \
    -w "autosize.mode != 'grow_shrink'" \
    -F name,svm.name,autosize.mode

# Count matching records only
nf data find --all storage.volumes \
    -w "size > 1073741824" --count

# JSON output for scripting
nf data find --all nodes -w "model_ = 'FAS8200'" --format json

# CSV output
nf data find --all storage.volumes \
    -w "state = 'online'" --format csv

# Query cloud console links
nf data query -C cluster1 cloud[0].instance_link

# Query AWS SSO link (requires aws.toml config)
nf data query -C cluster1 cloud[0].instance_sso_link

# Query Azure resource group link
nf data query -C cluster1 cloud[0].resource_group_link
```

### Compliance Checks

```bash
# Run all compliance checks for a single cluster
nf data compliance -C cluster1

# Run compliance checks for all cached clusters
nf data compliance --all

# Filter clusters and run a specific check
nf data compliance -f '{"env":"Prod"}' -k vol_autosize

# Only show errors (filter by minimum severity)
nf data compliance --all -s error

# JSON output for scripting
nf data compliance --all --format json

# CSV output
nf data compliance --all --format csv
```

See also: [Compliance Checks user guide](../usage/compliance-checks.md) for the full TOML format, per-cluster overrides, and worked examples.

### Cloud Resource Links

The cache includes computed URL fields for quick access to cloud provider consoles:

| Field | Description |
|-------|-------------|
| `cloud[*].instance_link` | Direct URL to the instance in AWS EC2 or Azure portal |
| `cloud[*].instance_sso_link` | AWS SSO shortcut URL with account context (AWS only) |
| `cloud[*].resource_group_link` | URL to the Azure resource group (Azure only) |

#### AWS SSO Configuration

To enable SSO shortcut links that include account context, create `config/aws.toml`:

```toml
[sso]
subdomain = "mycompany"  # -> mycompany.awsapps.com

[sso.account_roles]
"123456789012" = "ProdAdminAccess"
"234567890123" = "DevReadOnly"
```

The `account_roles` mapping associates AWS account IDs with SSO role names. Account IDs are discovered automatically during cache refresh.

### Cache Schema Changes

When the cache schema is updated (e.g., new fields added), the next command that opens the cache brings the tables in line with the models automatically ([ADR-0018](../decisions/0018-cache-schema-versioning-and-backward-compatibility-policy.md)):

- **Tables are updated on open** - a new field adds a column; a removed or changed field recreates its table
- **Cached entries are cleared when the schema changed** - the cluster has no cached entry until it is refetched,, so commands that read the cache go live, where they support it, until it is refreshed
- **Refresh to repopulate** - Run `nf cache cluster refresh <cluster>` (or `--all`)

A cache whose schema did not change keeps its entries.

## Environment Variables

| Variable | Description |
|----------|-------------|
| `NF_CONFIG_DIR` | Default configuration directory |
| `NF_OUTPUT_DIR` | Default output directory (same as `--output-dir`) |
| `NF_DEBUG` | Enable debug logging (`1`/`true`/`yes`; same as `--debug`) |

An explicit command-line option overrides its environment variable, so `--no-debug` wins over `NF_DEBUG=1`.

## Exit Codes

One rule covers every command that reads or collects data: **exit 0 means everything it was asked to
read was read completely.** A command that wrote partial output says so in its exit code.

| Code | Meaning |
|------|---------|
| 0 | Complete: nothing failed and everything read is known to be complete |
| 1 | Anything failed or is not known to be complete: a selected cluster that could not be read, or is configured but not cached, a cache path that is `incomplete` or `unknown`, a fetch that skipped part of its data, a failed refresh, a `data query` with no results, a `history diff` that shows `unconfirmed` changes. Also unexpected errors caught by the top-level handler, `ClickException` and aborted prompts |
| 2 | Usage error (bad option or argument, a `-C` name that is neither cached nor configured, an unknown `-k` rule or `--fields` name), or nothing was selected to run on: `--all` on an empty cache, no configured cluster, no configured AIQUM instance, a selection that resolves to no cluster |

The output of the clusters and paths that could be read is still written first (JSON, CSV, the table,
the workbook, the HTML file), then the command exits non-zero. The failed clusters and the incomplete
paths are always named on **stderr**, in every output format, so JSON or CSV on stdout still parses.
When every selected cluster failed, the message says `failed: could not read any cluster`; otherwise
`incomplete: could not read N cluster(s)`.

`nf data find` and `nf data compliance` follow grep conventions, where 1 already means "matches or
violations found". They keep it: 0 is complete with nothing found, 1 is complete with matches or
violations. A failure or incomplete data in them exits **2** (a cluster that is configured but not
cached or could not be read, an incomplete cache path of a queried model, a rule that failed), and
2 wins over 1: violations found on incomplete data exit 2, and the violations are still printed.

Other commands:

- `nf licenses check` exits 1 when a selected cluster cannot be read or the notification email cannot be sent; `nf events get` exits 1 when a selected cluster cannot be read. Both still finish the other clusters (and write the events CSV) first. A real licensing issue alone still exits 0. With `--allow-partial`, an unreadable cluster is accepted, but an email that was not sent still exits 1.
- `nf licenses get` (which also exits 1 when the cached `license_packages` of a cluster are not known to be complete), `nf licenses savings`, `nf events save-azure`, `nf cifs sessions`, `nf reports locks`, `nf reports space-usage`, `nf reports inventory` and `nf reports html`: when a selected cluster cannot be read, the remaining clusters are still processed and their output is written, the failed clusters are named, and the command exits 1. `nf reports space-usage` adds a `Missing clusters` worksheet to the workbook and `nf reports html` a `Missing clusters` section after the tree. `nf reports inventory` and `nf reports html` also add an `Incomplete clusters` sheet or section, only when a cluster's cloud details or cached data are incomplete, and `nf reports inventory` a `Missing clusters` sheet only when a cluster could not be read. When no selected cluster can be read, these commands write no empty file (`nf reports locks` still writes its workbook, which holds an error sheet per cluster) and exit 1 with `... failed: could not read any cluster: <names>`. All of them accept `--allow-partial` for the clusters that could not be read.
- `nf cache cluster refresh` exits 1 when a cluster failed to refresh, or refreshed with a path that is not known to be complete (it lists them per cluster). A path that only the private CLI refused to this role (for example `storage.svm_web_services`) is named on stderr but does not make it exit 1, with or without `--allow-partial`; the cache still stores that path as `incomplete`. `storage.cloud_targets` refused to the role still exits 1; `nf cache occm refresh` and `nf cache aiqum refresh` exit 1 when an agent, mapping, organization or instance failed (both accept `--allow-partial`). `nf cache cluster clear` clears the cached clusters first and then exits 1 when a selected cluster had no cached data; cancelling the prompt exits 0 when every selected cluster was cached.
- `nf cache cluster history diff` exits 1 only when it shows `unconfirmed` changes.
- Listing commands (`cache cluster status`, `cache cluster history list`, `cache occm status|agents`, `cache aiqum status`) exit 0.

### Accepting a partial result

A scheduled job often cannot fix one cluster that is down. Add `--allow-partial` to accept that:
the run then exits by the normal rule (0, or 1 for `data find` and `data compliance` when they have
matches or violations). These commands have the option: `cache cluster refresh`,
`cache cluster history diff`, `cache aiqum refresh`, `cache occm refresh`, `cifs sessions`,
`data query`, `data find`, `data compliance`, `events get`, `events save-azure`, `licenses check`,
`licenses get`, `licenses savings`, `metrics dump`, `reports html`, `reports inventory`,
`reports locks` and `reports space-usage`.

```bash
nf data query --all cluster.version.full --format json --allow-partial
nf cache cluster refresh --all --allow-partial
```

With the option:

- The failed clusters and the gaps are still named on stderr. A yellow line that starts with
  `Accepted with --allow-partial` replaces the red error. What goes to stdout does not change.
- A run in which every cluster failed still exits non-zero. For `cache aiqum refresh` this means
  every instance, and for `cache occm refresh` it means that no agent was collected. For
  `metrics dump` it means that no volume had its rows stored.
- A run in which a cluster could not be written to the cache (a failed refresh write) still exits 1.
- A failed write of a workbook, an output file or a SQLite database still exits 1. This includes the
  metrics databases of `metrics dump`.
- An email that could not be sent (`licenses check`) still exits 1.
- A broken compliance rule (it could not be loaded, merged or run) still exits 2. Only a rule that
  ran on data that is not known to be complete is accepted.
- Errors found before any data is read keep their codes: a bad option, no cluster selected,
  `data query` with no results, and a bad `data find` expression.

`cluster exec` does not have the option. It runs commands that may change a cluster, so a failure is
not a gap in data that was read. `cache cluster clear` and the commands not listed above do not have
it either.

Commands report an error by raising `CliError`, which prints the red message and exits with the code
above (1 by default, 2 for usage errors and for find/compliance failures). The codes are the
constants `EXIT_OK`, `EXIT_FAILED` and `EXIT_USAGE` in `pynetappfoundry.cli.errors`, and
`finish_run()` applies the rule at the end of a command. A failure or gap message goes to stderr in
every format.
See [ADR-0022](../decisions/0022-one-cli-error-exit-convention-raise-clierror.md).

## Error Handling

`nf` wraps every command in a top-level handler. An exception a command does not
handle prints `Unexpected error: <message>`, is logged with its traceback to the
log file, and exits with code 1. Re-run with `--debug` to print the full
traceback to the console. Click's own errors (usage errors, `Abort`) keep their
normal messages and exit codes.
