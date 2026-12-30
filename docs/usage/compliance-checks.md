---
title: Compliance Checks
description: Configure and run config-driven compliance checks against cached cluster metadata
audience:
  - users
tags:
  - compliance
  - cache
  - cli
---

# Compliance Checks

`nf data compliance` evaluates declarative compliance rules against cached
cluster metadata. Rules are defined in TOML, target a cache model, and use a
filter expression — any record that matches the filter is reported as a
violation.

This page covers the configuration file format, per-cluster overrides, the
CLI, and worked examples you can copy directly into your own
`checks/compliance.toml`.

Step by step, with the output to expect: [How-to: Run compliance checks against your fleet](../how-to/run-compliance-checks.md).

## Overview

Compliance checks are designed for **scheduled, repeatable** policy enforcement
across many clusters. They read entirely from the local cache database, so
they are fast, deterministic, and safe to run from CI.

| | `nf data compliance` | `nf data find` |
|--|--|--|
| Source | TOML config (`compliance.toml`) | Ad-hoc CLI flags |
| Scope | Many rules, many clusters | One filter, one model |
| Output | Table / JSON / CSV with severity | Raw matches |
| Exit code | 0 / 1 / 2 (CI-friendly) | 0 no matches, 1 matches, 2 error or incomplete data |
| Use case | Scheduled audits, CI gates | Interactive investigation |

Use `nf data find` when you are exploring; promote a stable expression into
`compliance.toml` once you want it enforced everywhere.

## Quick start

Create a settings file named `compliance.toml` in your config directory, such
as `<config>/checks/compliance.toml`. Each rule is a top-level table:

```toml
[vol_autosize]
description = "Volumes must have autosize set to grow_shrink"
model = "storage.volumes"
where = "autosize.mode != 'grow_shrink'"
severity = "warning"
```

Then run it against every cached cluster:

```bash
nf data compliance --all
```

If any volume on any cached cluster has the wrong autosize mode, the command
exits with status `1` and prints a table of violations.

## Configuration file format

Each compliance rule is a top-level table in `compliance.toml`. The rules are
read with `config.get_setting("compliance")`, so the file must be named
`compliance.toml`; a `[compliance.<rule>]` table in `settings.toml` is not
read, and a `[compliance.<rule>]` table inside `compliance.toml` is read as one
invalid rule named `compliance`. The table key becomes the rule name; the table values populate a
[`ComplianceRule`](../reference/api.md) Pydantic model.

```toml
[<rule_name>]
description = "Human-readable description"   # optional, default ""
model       = "storage.volumes"               # REQUIRED — cache model path
where       = "autosize.mode != 'grow_shrink'" # REQUIRED — filter expression
severity    = "warning"                       # optional, default "warning"
enabled     = true                            # optional, default true
```

| Field | Required | Default | Description |
|-------|----------|---------|-------------|
| (rule name) | yes | — | Taken from the TOML key, e.g. `[vol_autosize]` becomes rule `vol_autosize`. |
| `description` | no | `""` | Human-readable description shown in output. |
| `model` | **yes** | — | Cache model path (run `nf cache schema --flat` to discover paths). |
| `where` | **yes** | — | Filter expression — any matching record is a violation. See [Writing `where` expressions](#writing-where-expressions). |
| `severity` | no | `"warning"` | One of `info`, `warning`, `error`. |
| `enabled` | no | `true` | Set to `false` to keep a rule definition without running it. |

An invalid rule is not run, but it is never silent. Each one is reported on
stderr with the rule name and the reason (for example a misspelled field, a
missing `where`, or a bad `severity`), and the command exits `2`. Valid rules
still run and their violations still print, so one typo does not block the
others. `-k <rule>` limits the reported errors to that rule.

Rule tables are strict:

- Unknown keys are rejected, in global rules and in per-cluster overrides.
- A `name` key is rejected. The table key is the rule name.
- `severity` is case-sensitive: `Error` is invalid, `error` is valid.
- A per-cluster override is validated after it is merged into the rule. An
  override that makes the rule invalid omits the rule for that cluster and
  reports the error.
- A rule whose query fails at run time is reported, and the remaining rules
  still run.

A reserved table `[settings]` in `compliance.toml` is ignored by the loader and may be
used for future tuning knobs.

## Per-cluster overrides

Cluster-specific behaviour lives under each cluster entry, using the path
`[clusters.<NAME>.checks.compliance.<rule_name>]`. The merge logic in
`src/pynetappfoundry/compliance/config.py` (`merge_rules`) supports three patterns.

### 1. Override individual fields

Only the fields you set are applied; everything else is inherited from the
global rule.

```toml
# compliance.toml
[vol_autosize]
model    = "storage.volumes"
where    = "autosize.mode != 'grow_shrink'"
severity = "warning"

# the data file that holds the cluster
[clusters.prod-cluster1.checks.compliance.vol_autosize]
severity = "error"   # raise severity for this cluster only
```

### 2. Disable a global rule for one cluster

```toml
[clusters.lab-cluster1.checks.compliance.vol_autosize]
enabled = false
```

The rule still exists in the global config and runs everywhere else.

### 3. Add a cluster-specific rule

A rule that exists only on one cluster must include `model` **and** `where`,
otherwise it is skipped with a warning.

```toml
[clusters.prod-cluster1.checks.compliance.tenant_a_volumes_online]
description = "Tenant A volumes must be online"
model       = "storage.volumes"
where       = "state != 'online'"
severity    = "error"
```

## CLI usage

```text
Usage: nf data compliance [OPTIONS]

  Run compliance checks against cached cluster metadata.
```

| Option | Description |
|--------|-------------|
| `-C, --cluster NAME` | Run checks against a cached cluster by name. Repeat it for several. |
| `-a, --all` | Run checks against every cached cluster. |
| `-f, --filter TEXT` | JSON object filter for cluster selection, e.g. `'{"bu":"Business","env":"Prod"}'`. Matches against cluster entry metadata. |

Give exactly one of `-C`, `--all` and `-f`; with none, or with more than one, the command exits 2.
| `-k, --check TEXT` | Run only the named compliance rule (the TOML key). |
| `-s, --severity [info\|warning\|error]` | Minimum severity to report. `warning` hides `info`; `error` hides everything below. |
| `--format [table\|json\|csv]` | Output format (default: table). `json` emits results as JSON, `csv` as CSV with a header row. |
| `--output FILE` | Write JSON or CSV to FILE; the extension picks the format. |
| `--help` | Show the inline help and exit. |

### Examples

```bash
# Single cluster, all rules
nf data compliance -C cluster1

# All cached clusters
nf data compliance --all

# Filter clusters and run a specific rule
nf data compliance -f '{"env":"Prod"}' -k vol_autosize

# Errors only
nf data compliance --all -s error

# JSON for scripting
nf data compliance --all --format json

# CSV for spreadsheets / Splunk ingest
nf data compliance --all --output violations.csv
```

### Example output

Table (default):

```text
Severity  Cluster        Rule           Matches  Description
error     prod-cluster1  vol_autosize   12       Volumes must have autosize set to grow_shrink
warning   prod-cluster2  node_down      1        All nodes must be up
```

JSON (`--format json`):

```json
[
  {
    "rule_name": "vol_autosize",
    "description": "Volumes must have autosize set to grow_shrink",
    "model": "storage.volumes",
    "severity": "error",
    "cluster_name": "prod-cluster1",
    "match_count": 12,
    "matches": [{"name": "vol_data_01", "autosize": {"mode": "off"}}]
  }
]
```

CSV (`--format csv`):

```csv
severity,cluster,rule,match_count,description
error,prod-cluster1,vol_autosize,12,Volumes must have autosize set to grow_shrink
warning,prod-cluster2,node_down,1,All nodes must be up
```

## Exit codes

| Code | Meaning |
|------|---------|
| `0`  | No violations matched (after severity filtering). |
| `1`  | One or more violations found. |
| `2`  | Error (with `--allow-partial`, data that is not known to be complete or a cluster that is not cached no longer counts; see below): bad config, query engine failure, any invalid or failing rule (reported on stderr), a rule that ran on data not known to be complete (see below), an unknown `-k` rule, a `-C` name that is neither cached nor configured, a selected cluster that is configured but not cached, or nothing to check (`--all` on an empty cache). Violations from the other clusters are still printed. 2 wins over 1: violations found on incomplete data exit `2`. |

A `-C` name that is neither cached nor configured exits `2` before any
output. A cluster that is configured but has no cached data is named in a
warning and makes the run exit `2`, after the other clusters are checked; run
`nf cache cluster refresh -C NAME` first. `-k RULE` is checked against the
rules in effect for the selected clusters (global rules and per-cluster
overrides), and an unknown name exits `2` and lists the available rules.

**Incomplete data.** A missing record is a missed violation, so a clean run on partial data would
be a false pass. After each rule runs, the command checks whether the cache path of the rule's `model`
is known to be complete. A path the last `nf cache cluster refresh` could not read completely
(`incomplete`), or one with no recorded completeness (`unknown`: a cache written before
completeness was recorded), is reported on stderr as a rule error at stage `completeness`, and the
run exits `2`. The violations the rule found are still printed. A gap in a model that no rule reads
does not change the exit code. Run `nf cache cluster refresh -C NAME`, then check again; see
[Cache System: Completeness](../reference/cache.md#completeness).

To accept this known gap, add `--allow-partial`. The `completeness` lines stay on stderr, in yellow,
and the exit code is `0`, or `1` when violations were found. A broken rule (a rule that could not be
loaded, merged or run) still exits `2`, and so does a run where no cluster could be read:

```bash
nf data compliance --all --allow-partial
```

With `--format json` or `--format csv` the output is written even when there
are no violations (`[]`, or the CSV header), and `--output FILE` is rewritten.
A usage error writes nothing and leaves the file untouched.

Both `1` and `2` should be treated as failures in CI: see
[CI integration](#ci-integration).

## Writing `where` expressions

The `where` field is a filter expression interpreted by the cache query
engine. Each rule expression is a single comparison of the form:

```text
<dotted.field.path> <operator> <value>
```

Supported operators (from `src/pynetappfoundry/cache/query_engine.py`):

| Operator | Example |
|----------|---------|
| `=`      | `name = 'vol1'` |
| `!=`     | `autosize.mode != 'grow_shrink'` |
| `<` `<=` `>` `>=` | `size > 1073741824` |
| `in (...)` | `state in ('offline', 'mixed')` |
| `not in (...)` | `state not in ('online')` |

`!=` and `not in` also match a record whose field is missing or null: a
volume with no `autosize` data is reported by `autosize.mode != 'grow_shrink'`.
To exclude such records, add a second condition or use `!= null`
(`autosize.mode != null` matches only records that have a value). A `null`
inside a list (`state not in ('online', null)`) excludes missing values too.

Value types:

- **Strings** — single-quoted: `'grow_shrink'`
- **Integers / floats** — bare: `1073741824`, `0.85`
- **Booleans** — `true`, `false`
- **Null** — `null` (for missing or unset fields)
- **Tuples** — `('a', 'b', 'c')` for `in` / `not in`

Field paths are dotted and may traverse nested JSON, e.g.
`autosize.grow_threshold` or `snapshot_policy.name`. Run
`nf cache schema --flat` to list every queryable path for every model.

For the full grammar — boolean composition, escaping, quoting rules — see
the [Query Layer](query-layer.md) page.

## Worked examples

The model paths and field names below were verified with
`nf cache schema --flat` against the current schema. Copy them into your
`compliance.toml` as a starting point.

### Volume autosize must be `grow_shrink`

```toml
[vol_autosize]
description = "Volumes must have autosize.mode set to grow_shrink"
model       = "storage.volumes"
where       = "autosize.mode != 'grow_shrink'"
severity    = "warning"
```

Verified field: `storage.volumes[N].autosize.mode`.

### Nodes must be up

```toml
[node_down]
description = "All cluster nodes must be in the 'up' state"
model       = "nodes"
where       = "state != 'up'"
severity    = "error"
```

Verified field: `nodes[N].state`.

### Volumes must use the `default` snapshot policy

```toml
[vol_snapshot_policy]
description = "Volumes must use the 'default' snapshot policy"
model       = "storage.volumes"
where       = "snapshot_policy.name != 'default'"
severity    = "warning"
```

Verified field: `storage.volumes[N].snapshot_policy.name`. A volume with no
policy attached is reported by this rule too, because `!=` matches a missing
value. To report only the missing case, use a rule with `null`:

```toml
[vol_snapshot_policy_missing]
description = "Volumes must have a snapshot policy attached"
model       = "storage.volumes"
where       = "snapshot_policy.name = null"
severity    = "error"
```

### Per-cluster override: stricter on production

Reuse the global `vol_autosize` rule but raise its severity to `error` on a
specific production cluster:

```toml
# compliance.toml
[vol_autosize]
description = "Volumes must have autosize.mode set to grow_shrink"
model       = "storage.volumes"
where       = "autosize.mode != 'grow_shrink'"
severity    = "warning"

# the data file that holds the cluster
[clusters.prod-cluster1.checks.compliance.vol_autosize]
severity = "error"
```

`prod-cluster1` will now report violations as `error` (and trip stricter
CI gates), while every other cluster keeps the global `warning` severity.

## CI integration

`nf data compliance` is designed to be a one-line CI gate. The command
exits non-zero on violations (`1`) **and** on errors (`2`), so a simple
GitHub Actions step is enough:

```yaml
name: Compliance

on:
  schedule:
    - cron: "0 6 * * *"   # daily at 06:00 UTC
  workflow_dispatch:

jobs:
  compliance:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - uses: astral-sh/setup-uv@07a047e608db84b3d8c06cd9a7c7dcc9c355c18e # v10.3.2
      - run: uv sync
      - name: Refresh cache
        run: uv run nf cache cluster refresh --all
      - name: Run compliance checks
        run: uv run nf data compliance --all
```

If `nf data compliance --all` exits `1` (violations) or `2` (error or data not known to be
complete), the job fails and the workflow turns red. Pipe `--format json` or `--format csv` into an
artifact upload step if you want to publish the report.

## Related

- [`nf data find`](../reference/cli.md#data) — interactive,
  one-shot variant for ad-hoc investigation.
- [Query Layer](query-layer.md) — full grammar for `where` expressions.
- A standalone HTML compliance report is tracked as follow-up
  [issue #463](https://github.com/endavis/pynetappfoundry/issues/463).
