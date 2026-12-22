---
title: Report Data Layer
description: Where the data behind the html, inventory and space-usage reports is built, how to call it without rendering, and the one shared cluster platform and license type answer
audience:
  - users
  - contributors
tags:
  - reports
  - architecture
---

# Report Data Layer

The three reports split into two layers. The library package `src/pynetappfoundry/reports/` builds the data. The commands in `src/pynetappfoundry/cli/commands/reports/` render it: the xlsxwriter sheets and formulas, the HTML, CSS and JS, the click options and the `print_*` messages.

## Library modules

| Module | Builds |
| :--- | :--- |
| `src/pynetappfoundry/reports/html_data.py` | A cluster's cached records, its cloud details and the Division > BU > App > Environment > SubApp > Cloud > Region tree for `nf reports html` |
| `src/pynetappfoundry/reports/space_usage_data.py` | The per-volume rows, the marker tree and the totals blocks for `nf reports space-usage` |
| `src/pynetappfoundry/reports/inventory_data.py` | The inventory rows and the `HEADERS` column contract for `nf reports inventory` |
| `src/pynetappfoundry/reports/cloud_source.py` | OCCM or CLI cloud details per cluster, see [Report Cloud Details](report-cloud-details.md) |
| `src/pynetappfoundry/reports/_hierarchy.py` | The nesting helper shared by html and space-usage |

The library imports nothing from `pynetappfoundry.cli`, `click`, `xlsxwriter` or `yattag` (a test enforces it). Progress and errors go out through callbacks the command passes in. Data access is injected as a factory with the real class as default, for example `data_source_factory=DataSource`, so a test builds the data with fakes and no workbook.

## Cluster platform and license type

`src/pynetappfoundry/core/cluster_platform.py` is the one answer used by the three reports, `nf events azevents`, `nf licenses check` and `nf licenses savings`:

- `is_cloud` is the cached `ClusterTraits.is_cloud`. Without a traits record it applies the collector's own rule (`compute_is_cloud`) to the nodes. The import is lazy, so `nf --help` does not load the ONTAP models.
- `is_ha` is true when the cluster has more than one node.
- `node_count` is the number of nodes and `provider` is the provider of the first cloud metadata record, or empty.
- `license_type(serial)` maps a serial prefix to `ONTAP Cloud Capacity` (9092), `Data Tiering` (2265), `ONTAP Select` (3200) or `ONTAP BYOL`. `nf licenses check` and `nf licenses savings` print the same labels.

The decision is [ADR-0045](../decisions/0045-report-data-building-lives-in-a-library-reports-package-with-one-cache-backed-cluster-platform-answer.md).
