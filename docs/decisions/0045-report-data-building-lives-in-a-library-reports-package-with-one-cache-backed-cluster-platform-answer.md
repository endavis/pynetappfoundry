---
title: "ADR-0045: Report data-building lives in a library reports package with one cache-backed cluster platform answer"
description: Report data-building moves into a library reports package, and one cache-backed answer decides cluster platform, HA, provider and license type.
date: 2026-12-22
audience:
  - contributors
tags:
  - adr
---

# ADR-0045: Report data-building lives in a library reports package with one cache-backed cluster platform answer

## Status

Accepted

## Decision

Report data-building lives in the library package `pynetappfoundry.reports`; the commands in `src/pynetappfoundry/cli/commands/reports/` keep only rendering (xlsxwriter sheets, HTML, click options, `print_*` output). The library imports nothing from `cli`, `click`, `xlsxwriter` or `yattag`, reports progress through callbacks, and takes its data access (`DataSource`, `ONTAPAPIClient`, `QuerySet`) as injected factories with real defaults, so a report's data can be built without rendering.

One cache-backed answer, `pynetappfoundry.core.cluster_platform`, decides platform (cloud or on-prem), HA, node count and provider for the reports, `events azevents` and the license commands. It uses the cached `ClusterTraits` when it has them and falls back to the collector's own `compute_is_cloud` on the nodes, imported lazily so `nf --help` does not load the ONTAP models. A cluster is HA when it has more than one node. `license_type()` maps a license serial prefix to one set of labels, those of `nf licenses check`, and `nf licenses savings` now uses them.

## Rationale

Each report decided cloud versus on-prem, HA and the license type on its own, with slightly different rules, and mixed that with rendering, so none of it could be tested or reused without building a workbook or an HTML document. One answer removes the drift between reports and commands, and the split lets the data layer be called and tested alone.

## Consequences

- `nf licenses savings` License Type values change from `Standard` to `ONTAP BYOL` and from `Cloud Capacity` to `ONTAP Cloud Capacity`.
- A multi-node cluster is HA whatever its first node reports for storage failover.
- A cluster with no cached traits record but CVO-looking nodes counts as cloud in the html and inventory reports.
- Completeness (#1353): the library reports what it could not read or know to be complete as plain data (`HtmlClusterRecord.problems`, `CloudDetails.problems`, `build_inventory_rows(..., problems=, failed=)`), so one unreadable cluster no longer stops the inventory report; it imports nothing from `cli`. The commands write the file, add an `Incomplete clusters` section or sheet (and `Missing clusters` for the inventory) only when needed, then end through `finish_run`, so the report is written and the exit code is 1.

## Related Issues

- Issue #945: move report data-building out of reports/ rendering (#904 part 6)
- Issue #904: layering refactor
- Issue #1305: December 2026 code audit
- Issue #1353: completeness carried with fetched data and one exit policy (report problems and the exit code)

## Related Documentation

- [Report Data Layer](../usage/report-data.md)
- [Report Cloud Details](../usage/report-cloud-details.md)
- [ADR-0033](0033-reports-read-cloud-details-from-the-occm-cache-first-with-a-whole-record-cli-fallback.md)
