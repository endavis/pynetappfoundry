---
title: "ADR-0021: Collect CLI-only ONTAP data through the private CLI REST passthrough"
description: Collect ONTAP data that has no public REST endpoint through the private CLI REST passthrough, with hand-written models at the URL-tree path, an optional fetch, and a derived diff key.
date: 2026-10-26
audience:
  - contributors
tags:
  - adr
---

# ADR-0021: Collect CLI-only ONTAP data through the private CLI REST passthrough

## Status

Accepted

## Context

Some ONTAP state has no public REST endpoint. Per-SVM web services (`vserver services web`: `sysmgr`, `saml`, ... and whether each is enabled) are one example. The ONTAP models here are generated from the REST spec ([ADR-0008](0008-openapi-codegen-for-model-generation.md)), and the spec does not describe `/api/private/cli`, so codegen cannot produce models for such data (#866).

The project already collects one CLI-only dataset, cloud metadata (`virtual-machine instance show`), over SSH, with a hand-written model and a text parser.

ONTAP also exposes CLI commands through its private CLI REST passthrough: `GET /api/private/cli/<command path>?fields=...` returns JSON `records` with the CLI's field names as keys.

## Decision

1. **Collect CLI-only ONTAP data through the private CLI REST passthrough**, not SSH, when the command is available there. The `TypeMapping.api_endpoint` is the passthrough path (for example `/private/cli/vserver/services/web?fields=vserver,name,enabled`), so the generic `fetch()` → `get_all_records()` → `parse_api_response()` path collects it.
2. **Hand-write the model and mapping at the URL-tree path** ([ADR-0007](0007-url-tree-model-registry.md)): `models/ontap/private/cli/<command path>/model.py` and `cache/ontap/private/cli/<command path>/mapping.py`.
3. **Treat only "endpoint not available" as optional.** The two optional fetches are `cloud_targets` and `svm_web_services`. They are classified by the HTTP status of the failure:
    - **HTTP 404** (the endpoint or private CLI command does not exist on this cluster): the collector logs at debug level and stores an empty list, and the path is recorded `complete`. This is the only case where "none exist" is true.
    - **HTTP 401 or 403, or ONTAP error code 6691623** "User is not authorized for this operation", which the committed REST spec documents with HTTP 400 (a restricted role): the role cannot see the data, so an empty list would be false. The collector returns an empty list but flags the field in `MetadataCollector.restricted_fields`; the refresher copies that field's rows from the cluster's previous snapshot into the new one and warns on the console and in the log. Without a previous snapshot there is nothing to keep, and the warning says so. The refresh still writes the cache, because a documented setup (a role without private CLI access) would otherwise never refresh. Since #1353 the path is stored `incomplete` (`rows_kept` when the previous rows were copied in), `nf cache cluster refresh` lists it, and a command that reads it reports the gap: the refusal is no longer silent. Since #1418 the refresh exits 1 for a refused `cloud_targets` only; a refused `svm_web_services` (a private CLI path) is named on stderr and does not change the exit code. Measured ([#1439](https://github.com/endavis/pynetappfoundry/issues/1439)): the built-in `readonly` role is not refused; `vserver services web` answers HTTP 200 with records. What a custom restricted role gets has not been measured.
    - **Any other error** (timeout, 5xx, validation error, connection error): the phase fails like every other model, so the previous rows stay and the history records no removals.
4. **Give records without a unique field a derived key field** for `nf cache cluster history diff`, filled by a model validator. `OntapSvmWebService.service_key` is `vserver/name`.

## Rationale

- **REST over SSH.** The passthrough reuses the REST client, its credentials, pagination and parallel collection, and returns JSON. SSH would need credentials for SSH on every cluster and a text parser per command, as cloud metadata does.
- **URL-tree placement.** Codegen writes only paths in the spec and never deletes files, so a hand-written model under `private/cli/` cannot be overwritten. The path still says where the data comes from, as ADR-0007 intends.
- **Optional fetch, narrowly.** Access to the private CLI depends on the user's role, so a refused role must not abort the refresh of everything else. But a transient failure or a refusal is not "none exist": storing an empty list made the history report every previous row as removed, then added again on the next good refresh (#1322).
- **Derived key field, not a property.** `nf cache cluster history diff` requires its key to be a model field (`test_all_key_fields_exist_on_model`). Deriving it in a validator keeps it consistent with `vserver` and `name` even when it is loaded from the cache.

## Consequences

- A new CLI-only dataset is a model, a mapping and a collector entry, with no SSH dependency.
- Private CLI field names are the CLI's (`vserver`, not `svm.name`), so the default query labels (`name`, `svm.name`, `uuid`) do not identify the SVM. Queries pass `--key service_key` (or `--key vserver`).
- The private CLI is not a versioned public API. If a later ONTAP release renames a field, the mapping falls back to the field's default without an error, so hand-written models need checking by hand on ONTAP upgrades.
- Existing SSH collection (cloud metadata) is unchanged.

## Related Issues

- Issue #866: collect SVM web services (vserver services web) into the cache
- Issue #1322: only an unavailable endpoint is an optional empty fetch; a refused role keeps the previous rows
- Issue #1353: completeness carried with fetched data and one exit policy (a refused role marks the path incomplete and the refresh exits 1)
- Issue #1418: a refused private CLI path no longer makes the refresh exit 1 (`cloud_targets` still does)
- Issue #1439: chore: confirm the audit fixes against real systems (first measurements)

## Related Documentation

- [Cache Model Architecture: Hand-written private CLI models](../development/cache-models.md#hand-written-private-cli-models)
- [Cache System Reference](../reference/cache.md)
- [CLI Reference: Cache Management](../reference/cli.md#cache-management)
