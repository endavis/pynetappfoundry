---
title: Cache Model Architecture
description: End-to-end guide for the codegen pipeline, cache models, field strategies, and SQL storage
audience:
  - contributors
tags:
  - development
  - cache
  - codegen
  - architecture
---

# Cache Model Architecture

This document covers the complete lifecycle of cache models: fetching API specs,
generating models and mappings, customizing field strategies, and understanding
how changes propagate to the SQLite storage layer.

**ADRs:** [ADR-0004](../decisions/0004-declarative-field-mapping-framework.md),
[ADR-0007](../decisions/0007-url-tree-model-registry.md),
[ADR-0008](../decisions/0008-openapi-codegen-for-model-generation.md),
[ADR-0009](../decisions/0009-sql-table-storage.md)

---

## Pipeline Overview

```
API Endpoint (live cluster)
  │  doit spec_fetch --api=<type>
  ▼
Raw Spec (Swagger 1.2/2.0 or OpenAPI 3.0)
  │  docs/example-config/apis/<type>/all.json
  │  doit spec_convert
  ▼
OpenAPI 3.0 Spec (normalized)
  │  docs/example-config/apis/<type>/openapi3.json
  │  doit models_generate --api=<type>
  ▼
Generated Files (per endpoint)
  ├── model.py          Pydantic model classes
  ├── mapping.py        TypeMapping + FieldMapping definitions
  ├── __init__.py       Package exports
  └── <name>.toml       TOML overlay (field strategy customization)
```

Each stage is idempotent. Re-running any step updates outputs while preserving
user edits in TOML overlays.

---

## Step 1: Fetching API Specs

API specs are fetched from live endpoints and saved as raw JSON.

### Available APIs

| API | Auth Type | Spec Format | Spec Size |
|-----|-----------|-------------|-----------|
| ONTAP | Basic (admin/password) | Swagger 2.0 (YAML→JSON) | ~12MB, 550 paths, 1103 definitions |
| AIQUM | Basic (admin/password) | Swagger 2.0 | 89 paths, 191 definitions |
| DII | API Key | OpenAPI 3.0.1 | 363 paths, 199 schemas |
| OCCM | Session (email/password) | Swagger 1.2 | Custom multi-resource format |

### Fetching

```bash
# ONTAP
doit spec_fetch --api=ontap --host=10.0.0.1 --username=admin

# AIQUM
doit spec_fetch --api=aiqum --host=aiqum.local --username=admin

# DII (Data Infrastructure Insights)
doit spec_fetch --api=dii --host=tenant.cloudinsights.netapp.com

# OCCM (BlueXP Connector)
doit spec_fetch --api=occm --host=connector.local --username=user@co.com

# Skip TLS certificate verification (self-signed certs)
doit spec_fetch --api=ontap --host=10.0.0.1 --username=admin --no-verify
```

Every API is fetched over https and the certificate is verified. Neither the password nor the DII API key is a command-line argument: set `NF_SPEC_FETCH_PASSWORD` (ONTAP, AIQUM, OCCM) or `NF_SPEC_FETCH_API_KEY` (DII) in the shell, or leave it unset and type it at the prompt when run from a terminal. Without either, the task stops with an error. `--no-verify` skips only the certificate check. `--insecure-http` (OCCM only) is a separate opt-in that fetches over unencrypted http and prints a warning.

The check includes the host name, so pass `--host` a name that is in the certificate. An IP address fails with a name mismatch unless the certificate lists it, which an OCCM connector's may not.

```bash
export NF_SPEC_FETCH_PASSWORD=...   # or omit it to be prompted
doit spec_fetch --api=ontap --host=10.0.0.1 --username=admin
```

Output: `docs/example-config/apis/<type>/all.json`

Each fetch script also sanitizes the spec (removes security blocks, fixes
dangling `$ref` references, removes fake paths).

### Spec Location

```
docs/example-config/apis/
├── ontap/
│   ├── all.json          ← raw fetched spec
│   └── openapi3.json     ← converted (Step 2)
├── aiqum/
│   ├── all.json
│   └── openapi3.json
├── dii/
│   ├── all.json
│   └── openapi3.json
└── occm/
    ├── all.json
    └── openapi3.json
```

---

## Step 2: Converting Specs to OpenAPI 3.0

All specs must be normalized to OpenAPI 3.0 before codegen can process them.

```bash
# Convert all specs
doit spec_convert

# Convert a single spec
doit spec_convert --api=ontap
```

| Source Format | Conversion |
|---------------|------------|
| Swagger 2.0 (ONTAP, AIQUM) | `swagger2openapi` (via npx) |
| OpenAPI 3.0 (DII) | Direct copy (already compatible) |
| Swagger 1.2 (OCCM) | Python converter → Swagger 2.0 → `swagger2openapi` |

**Prerequisite:** Node.js must be installed for the `swagger2openapi` tool.

---

## Step 3: Generating Models

The codegen tool parses the OpenAPI 3.0 spec and generates Python source files.

```bash
# Generate ontap, aiqum and dii (bare run; never occm)
doit models_generate

# Generate from a single API
doit models_generate --api=ontap

# Generate specific endpoints only
doit models_generate --api=ontap --endpoints=/storage/volumes,/cluster/nodes

# Preview without writing
doit models_generate --api=ontap --dry-run
```

A bare run covers only `ontap`, `aiqum` and `dii`. The committed OCCM mappings
(`cache/occm/aws_ha_working_environments/` and the like, built by `src/pynetappfoundry/cache/occm/_working_environments.py`)
are hand-written and the single source of truth. `doit models_generate --api=occm` is explicit and
exploratory: it writes under `tmp/codegen/occm/` (gitignored), never into `src/`, and does not
refresh the mapping index (#1384).

Generated ONTAP and DII `model.py` and leaf `__init__.py` files start with the line
``# Generated by `doit models_generate` (tools/codegen). Do not edit by hand.`` Hand-written
modules in the same trees, such as `src/pynetappfoundry/models/ontap/cluster/model.py`, have none.

`doit models_generate_check` regenerates `ontap` and `dii` in place and fails on any modified,
deleted, new or stale generated file, then restores the paths. It refuses to run when those paths
have uncommitted changes. CI runs it in the `generated-models` job; it is not part of `doit code_check`.

The check reproduces the generator's own rules, so it cannot find a wrong one.
`tests/unit/cache/test_mapping_spec_agreement.py` checks every registered mapping's response shape
and `records_path` against its committed spec (#1310). Since #1354 it also checks that each
part of `identifier_field` is a property of the spec's record schema, found through the mapping's
own field declarations. A path parameter's name is not always a record property (DII's `userId`
is `id` in the record); `_IDENTIFIER_FIELD_OVERRIDES` in `tools/codegen/generators.py` pins the
right one.

### Recorded responses

A spec cannot show what a server really returns. `tests/fixtures/recorded/<api>/<MappingName>.json`
holds real responses that `tests/unit/cache/test_recorded_responses.py` parses with the named
mapping, failing on any validation error. It skips while nothing is recorded. Recording needs a
real system, so the maintainer supplies it: one read-only GET, then scrub with

```bash
uv run python tools/scripts/scrub_recording.py raw.json -o tests/fixtures/recorded/<api>/<MappingName>.json
```

The script replaces names, hostnames, IPv4 and IPv6 addresses, MACs, serials, UUIDs, e-mail
addresses, WWNs and IQNs with consistent fakes (the same input gives the same fake within a run) and
keeps keys, nesting, types, nulls and list lengths. A key naming a token, password, secret, API or
access key, credential, cookie, session or auth has its whole value replaced, as are JWTs, `Bearer`
values and long high-entropy runs. `--strict` (the default) exits 2 and writes nothing when a long
opaque string is left, listing key paths and no values. It is a plain script like
`tools/scripts/fetch_<api>_spec.py`, not a `doit` task. Read its output before committing: free
text can still hold a private value. The full steps are in `tests/fixtures/recorded/README.md`.

### What Gets Generated

For each GET endpoint with a response schema, the codegen produces files
split between `src/pynetappfoundry/models/<api-type>/` (model classes) and
`src/pynetappfoundry/cache/<api-type>/` (mappings, init, TOML overlays):

#### `model.py` — Pydantic Model (in `models/<api-type>/`)

```python
from pynetappfoundry.models import OntapModel

class OntapVolume(OntapModel):
    """OntapVolume information."""

    name: str = ""
    uuid: str = ""
    state: str = ""
    size: int = 0
    svm_name: str = ""
    svm_uuid: str = ""
    # ... all fields from the API schema
```

- Model files live under `models/<api-type>/`, not `cache/<api-type>/`
- Flat structure: nested API objects are flattened with underscore-joined names
  (e.g., `svm.name` → `svm_name`)
- UUID fields use `OntapUUID` validated type
- Sub-models (arrays of objects) are generated as separate classes
  (e.g., `OntapVolumeAggregate`)
- All fields have defaults — models can be constructed with partial data
- Generated models subclass `OntapModel`, which maps a `null` value on a declared field to its default (#1102, #1311)

#### `mapping.py` — TypeMapping + FieldMapping

```python
ONTAPVOLUME_MAPPING = TypeMapping(
    name="OntapVolume",
    model_class=OntapVolume,
    api_endpoint="/storage/volumes?fields=*",
    api_type="ontap",
    fields=(
        FieldMapping(cache_attr="name", api_path="name"),
        FieldMapping(cache_attr="svm_name", api_path="svm.name"),
        FieldMapping(
            cache_attr="statistics_iops_total",
            api_path="statistics.iops_raw.total",
            requires_explicit_fetch=True,
        ),
        FieldMapping(
            cache_attr="aggregates",
            item_model=OntapVolumeAggregate,
            default=[],
        ),
        # ...
    ),
)
```

- `api_endpoint` stores the base endpoint with `?fields=*` only
- `build_collection_url()` dynamically appends expensive field names by
  inspecting `requires_explicit_fetch` on each field — this is what the
  collector and CLI inspect call instead of `api_endpoint` directly
- List-of-sub-model fields declare `item_model=<SubModel>`; `parse_api_record` builds the list from `api_path` (missing or `null` gives `[]`)
- `requires_explicit_fetch=True` marks ONTAP expensive fields

#### `__init__.py` — Package Exports (in `cache/<api-type>/`)

```python
from pynetappfoundry.cache.ontap.storage.volumes.mapping import ONTAPVOLUME_MAPPING
from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume

__all__ = ["ONTAPVOLUME_MAPPING", "OntapVolume"]
```

#### `<name>.toml` — TOML Overlay

```toml
[endpoint]
path = "/storage/volumes"
schema = "volume"
class_name = "OntapVolume"

[fields.name]
cache_strategy = "cache"

[fields.statistics_iops_total]
cache_strategy = "cache"
requires_explicit_fetch = true

[fields.svm_name]
cache_strategy = "cache"
```

The TOML overlay is the **user-editable configuration** for field strategies.
See [Field Strategies](#field-strategies) below.

### Directory Structure

Models and mappings follow the API URL path hierarchy (ADR-0007), split
across two packages:

```
src/pynetappfoundry/models/          ← Model classes (OntapModel subclasses)
├── _base.py                         ← OntapModel (AiqumModel alias), OntapUUID, HasUUID
├── __init__.py
└── ontap/
    ├── storage/
    │   ├── volumes/
    │   │   └── model.py
    │   ├── aggregates/
    │   └── snapshot_policies/
    ├── cluster/
    │   ├── nodes/
    │   └── schedules/
    ├── protocols/
    │   ├── nfs/
    │   │   ├── services/
    │   │   └── export_policies/
    │   └── cifs/
    └── network/
        ├── ip/
        │   └── interfaces/
        └── ethernet/
            └── broadcast_domains/

src/pynetappfoundry/cache/           ← Mappings, registration, DB, collector
├── ontap/
│   ├── storage/
│   │   ├── volumes/
│   │   │   ├── mapping.py
│   │   │   ├── __init__.py
│   │   │   └── volumes.toml
│   │   ├── aggregates/
│   │   └── snapshot_policies/
│   └── ...
├── _base.py                         ← CacheModel = OntapModel alias, schema versioning
├── _registry.py
├── field_mapping.py
└── ...
```

### Expensive Field Detection

ONTAP REST API specs document expensive fields in endpoint descriptions:

```
### Expensive properties
* `analytics.*`
* `autosize.*`
* `statistics.*`
* `is_svm_root`
```

The header may be any level (`##` or `###`). The codegen parses these
patterns via regex and sets `requires_explicit_fetch=True` on matching
fields. A bare pattern that names an object or an array of objects (such
as `delta` or `volumes`) also marks every field beneath it; a bare scalar
marks only itself. At runtime,
`build_collection_url()` dynamically appends these fields to the query
string (e.g., `?fields=*` becomes `?fields=*,statistics,autosize`).
The `api_endpoint` itself stores only `?fields=*`.

DII, AIQUM, and OCCM specs don't document expensive fields — all fields
default to `requires_explicit_fetch=False`.

### TOML Overlay Preservation

When codegen re-runs, it preserves user edits in existing TOML files:

- **Existing fields**: User-edited entries (e.g., changed `cache_strategy`)
  are preserved as-is
- **New fields**: Added with default `cache_strategy = "cache"`
- **Removed fields**: Noted in a `_removed_fields` key (warning only, not deleted). The list
  accumulates across regenerations; an entry drops only when the field returns to the spec

This means you can safely re-run codegen after updating an API spec without
losing field strategy customizations.

---

## Field Strategies

Every field on a mapping has a `cache_strategy` that controls how it's
collected and stored.

### Strategy Types

| Strategy | Collected During Bulk? | Persisted in DB? | How Accessed |
|----------|----------------------|------------------|--------------|
| `cache` | Yes | Yes | Read from SQLite cache |
| `realtime` | No (skipped) | No | Fetched on-demand per object |
| `derived` | No (skipped) | Yes | Computed post-collection via `post_collection` callable |

### How Strategies Work in Practice

#### `cache` (default)

The standard strategy. During bulk collection, the collector calls the API
endpoint, `parse_api_record()` extracts the field value from the response,
and it's stored in the SQLite table.

```toml
[fields.name]
cache_strategy = "cache"
```

#### `realtime`

The field is **skipped** by `parse_api_record()` during bulk collection.
The model gets its Pydantic default value (e.g., `""` for strings, `0` for
ints). The field is not persisted in the database.

Realtime fields are intended for volatile data that changes too quickly to
cache (e.g., live performance counters, active connection counts). They
would be fetched on-demand via per-object API calls.

```toml
[fields.statistics_iops_total]
cache_strategy = "realtime"
```

#### `derived`

The field is **skipped** by `parse_api_record()` during bulk collection
(gets model default). After all records are parsed, `parse_api_response()`
calls the field's `post_collection` callable to compute the derived value
from other fields.

Derived fields are for values that don't exist in the API response but can
be computed from other cached fields (e.g., `is_ha` computed from node
count, utilization percentages from raw counters).

```toml
[fields.is_ha]
cache_strategy = "derived"
```

The `post_collection` callable is defined in the mapping (not the TOML):

```python
FieldMapping(
    cache_attr="is_ha",
    cache_strategy="derived",
    post_collection=_compute_is_ha,
)
```

### Changing Field Strategies

To change a field's strategy, edit the TOML overlay:

```toml
# Before: field collected during bulk
[fields.statistics_iops_total]
cache_strategy = "cache"
requires_explicit_fetch = true

# After: field fetched on-demand only
[fields.statistics_iops_total]
cache_strategy = "realtime"
```

Then re-run codegen to regenerate the mapping:

```bash
doit models_generate --api=ontap --endpoints=/storage/volumes
```

**Important:** The TOML overlay drives the *intent*, but the codegen
currently generates `cache_strategy` from the TOML when preserving user
edits. If you edit the TOML and re-run codegen, the new strategy is
preserved in the TOML for the next regeneration. However, for the mapping
to reflect the change, you must also manually update `mapping.py` or ensure
the codegen reads the TOML strategy back (currently it preserves the TOML
but generates mappings from the spec). For safety, **manually verify
`mapping.py` after strategy changes**.

---

## Impact on SQLite Storage

### How Models Become Tables

The `db_schema.py` module walks `CachedClusterMetadata.model_fields` at
import time and generates `CREATE TABLE` statements from Pydantic field
definitions.

| Python Type | SQL Type |
|-------------|----------|
| `str`, `OntapUUID` | `TEXT` |
| `int`, `bool` | `INTEGER` |
| `float` | `REAL` |
| `list[...]`, `dict[...]`, sub-models | `TEXT` (JSON) |
| `datetime` | `TEXT` (ISO format) |

Every table has:
- `cluster_name TEXT NOT NULL` — partition key
- `_row_id INTEGER PRIMARY KEY AUTOINCREMENT` — avoids empty-UUID collisions
- `_extra_json TEXT DEFAULT NULL` — preserves `extra="allow"` fields from
  newer ONTAP versions

### What Happens When You Change a Field's Strategy

#### `cache` → `realtime`

1. **Collection**: `parse_api_record()` skips the field. The model gets its
   Pydantic default value.
2. **Storage**: The SQL column **still exists** in the table schema (DDL is
   generated from the Pydantic model, not the mapping). The column will
   contain the default value (empty string, 0, etc.).
3. **Migration**: No schema migration needed. The column remains but holds
   default values going forward. Old cached data retains its previous values
   until the cache is refreshed.

**Key insight**: The SQL table schema is driven by the **Pydantic model**,
not the mapping's `cache_strategy`. Changing a field to `realtime` doesn't
remove its column — it just stops populating it during collection.

#### `realtime` → `cache`

1. **Collection**: `parse_api_record()` now extracts the field. The API
   endpoint must include the field in its `?fields=` query.
2. **Storage**: The SQL column already exists (was getting defaults). It
   now gets real values on the next cache refresh.
3. **Migration**: No schema migration needed. Existing rows have default
   values; new rows get real values.
4. **If the field is expensive**: Add `requires_explicit_fetch = true` in
   the TOML and update the mapping's `api_endpoint` to include the field
   name in the query string.

#### `cache` → `derived`

1. **Collection**: `parse_api_record()` skips the field.
   `parse_api_response()` calls `post_collection` after all records are
   parsed.
2. **Storage**: The column still exists and gets the computed value.
3. **Requirement**: You must add a `post_collection` callable to the
   `FieldMapping` in `mapping.py`.

#### Adding a field to a cache model

If you add a field to a Pydantic model stored in `CachedClusterMetadata`:

1. **New databases**: Get the column automatically — `generate_table_ddl()`
   reads fields from the Pydantic model at import time.
2. **Existing databases**: Nothing to write. On open,
   `ClusterMetadataDB._reconcile_schema()` compares each table with what the
   models generate and adds the missing nullable column with
   `ALTER TABLE <table> ADD COLUMN "<field>" <type>`
   ([ADR-0018](../decisions/0018-cache-schema-versioning-and-backward-compatibility-policy.md),
   #1355). A stored fingerprint of the generated DDL triggers this even when
   `SCHEMA_VERSION` is unchanged. The envelope is cleared, so each cluster is
   refetched (`nf cache cluster refresh`).
3. **Guard**: `tests/unit/cache/test_schema_reconcile.py` upgrades databases
   built from the DDL of every historical version
   (`tests/fixtures/cache_schema/v1.sql` to `v13.sql`) and must keep passing.
   Never regenerate a fixture from the current code.
4. **Table names**: Lowercased model class name (e.g., `CloudMetadata` →
   `cloudmetadata`)

#### Removing or renaming a field on a cache model

Per [ADR-0018](../decisions/0018-cache-schema-versioning-and-backward-compatibility-policy.md),
the cache is rebuild-tolerant and deprecate-in-place is not the default.
Remove or rename a field on the model; the next open drops and recreates the
affected table (any difference other than a missing nullable column does) and
clears the envelope, so cached data for that table is lost and the next
`nf cache cluster refresh` repopulates it. No `_upgrade_to_vN()` is needed.
Write a hand-written step and bump `SCHEMA_VERSION` only to preserve or
transform data, or to change the hand-written envelope table.

---

## Parameterized Endpoints (Planned)

Some API endpoints are parameterized (e.g., `/protocols/nfs/export-policies/{id}`).
These require a parent resource ID to fetch individual objects.

For **bulk collection**, the collector needs the non-parameterized version.
A future `TypeMapping.collection_endpoint` property will strip `{placeholder}`
segments from `api_endpoint` automatically:

```python
# Parameterized mapping (planned)
mapping.api_endpoint        # "/svm/svms/{svm.uuid}/top-metrics?fields=*"
mapping.collection_endpoint # "/svm/svms/top-metrics?fields=*"

# Non-parameterized mapping (unchanged)
mapping.api_endpoint        # "/storage/volumes?fields=*"
mapping.collection_endpoint # "/storage/volumes?fields=*"
```

### `parent_mapping` and `parent_id_field`

For future per-parent fetching, mappings can declare their parent:

```python
TypeMapping(
    api_endpoint="/svm/svms/{svm.uuid}/web?fields=*",
    parent_mapping="OntapSvm",
    parent_id_field="uuid",
)
```

This tells the framework: "To call this endpoint, look up each `OntapSvm`
from the cache, substitute its `uuid` into the `{svm.uuid}` placeholder,
and make individual API calls."

A single `parent_id_field` fills only the **first** placeholder. For an
endpoint with two or more placeholders, declare `parent_id_fields` instead: one
parent field per placeholder, in order, mutually exclusive with
`parent_id_field`.

```python
TypeMapping(
    api_endpoint="/protocols/cifs/shares/{svm.uuid}/{share}/acls?fields=*",
    parent_mapping="OntapCifsShare",
    parent_id_fields=("svm.uuid", "name"),
)
```

A mapping without a parent may carry at most a single trailing item
placeholder, which `collection_endpoint` strips. The code generator does not
emit ONTAP endpoints outside those rules (#952, #955), and
`tests/unit/cache/test_mapping_fetch_url_resolvable.py` fails if a registered
mapping's fetch URL cannot be filled. The runtime is in
`src/pynetappfoundry/cache/field_mapping.py` (`TypeMapping.parent_id_fields`,
`build_parameterized_url`).

---

## Auto-Registration and Discovery

### Model Registration

Models are registered in the `ModelRegistry` singleton via explicit
`register_model()` calls in each cache `__init__.py`, not via
`__init_subclass__`.

### Mapping Registration

Each `mapping.py` explicitly registers its mapping at module level:

```python
model_registry.register_mapping("OntapVolume", ONTAPVOLUME_MAPPING)
```

### Import Chain

Mappings register lazily ([ADR-0023](../decisions/0023-register-cache-mappings-lazily-from-a-generated-index.md)).
`src/pynetappfoundry/cache/__init__.py` imports no mapping sub-package and no model. Its exports
(`ClusterMetadataDB`, `CachedClusterMetadata`, `model_registry` and the rest of `__all__`) resolve
lazily on first attribute access through a PEP 562 `__getattr__` (#960), so `import pynetappfoundry.cache`
loads none of the `models.ontap` chain.

Every mapping, hand-written or generated, is loaded on first lookup. The generated
`src/pynetappfoundry/cache/_mapping_index.py` maps each registered name to its `mapping.py` module, model class and
TOML overlay (under both `ontap/` and `dii/`, as a path relative to `cache/`), so `model_registry.get_mapping(name)` or `get_mapping_by_model_class(cls)` imports
only the module it needs and applies the package overlay once. `model_registry.mappings` imports
all of them.

After adding, renaming or removing any `mapping.py`, run:

```bash
uv run doit mapping_index           # regenerate the index
uv run doit mapping_index --check   # fail with a diff if it is stale; writes nothing
```

`doit models_generate` regenerates the index itself. If the index is stale, a lookup miss on the
singleton runs one `pkgutil.walk_packages` pass, imports only the unindexed modules (never the indexed ones) and logs
`mapping index is stale: <module> is not indexed; run doit mapping_index`. A test fails when the
committed index differs from the package. A mapping renamed inside an already-indexed file is not
found by its new name until `doit mapping_index` runs.

**Rule for CLI command modules:** import `models.ontap` and the heavy `cache` modules (`_metadata`,
`collector`, `diff`, `refresher`, `cache.ontap.*.mapping`) inside the functions that use them, with
`TYPE_CHECKING` imports for annotations. `test_cli_help_skips_ontap_models` fails when `nf --help`
loads any of them.

### Three-Layer Import Hierarchy

Imports flow upward only (DAG, no circular deps):

1. **Layer 1**: `models._base` (OntapModel, AiqumModel, OntapUUID, HasUUID) and `cache._registry` (ModelRegistry)
2. **Layer 2**: Leaf `model.py` files in `models/ontap/` (import only from `models._base`)
3. **Layer 3**: Container models in `cache/`, `_metadata.py` (import leaf models from `models/`)

---

## Hand-written Private CLI Models

Some ONTAP data has no public REST endpoint, so the spec, and therefore codegen,
cannot describe it. Such data is collected through ONTAP's private CLI REST
passthrough (`GET /api/private/cli/<command path>?fields=...`), which returns JSON
`records` keyed by the CLI's field names
([ADR-0021](../decisions/0021-collect-cli-only-ontap-data-through-the-private-cli-rest-passthrough.md)).

The model and mapping are hand-written at the URL-tree path. Codegen writes only
paths in the spec and never deletes files, so it leaves them alone:

| File | Example |
|------|---------|
| Model | `src/pynetappfoundry/models/ontap/private/cli/vserver/services/web/model.py` (`OntapSvmWebService`) |
| Mapping | `src/pynetappfoundry/cache/ontap/private/cli/vserver/services/web/mapping.py` |

The mapping's `api_endpoint` is the passthrough path without `/api`, for example
`/private/cli/vserver/services/web?fields=vserver,name,enabled`. The generic
`fetch()` path collects it like any other flat endpoint.

To add one:

1. Write the model and mapping under `private/cli/<command path>/`, with an
   `__init__.py` in each new directory. Run `uv run doit mapping_index` so the lazy
   registry can find the mapping.
2. Add a list field to a container model (`StorageInfo.svm_web_services`) and a
   task to that container's collector phase. Tolerate failure there: a role
   without private CLI access must not fail the refresh. A refused private CLI path
   is reported on stderr but does not fail `nf cache cluster refresh`; the refresher
   knows it from the `not_permitted` reason and the `/private/cli/` endpoint of the
   mapping.
3. Bump the cache schema and add a migration that creates the new table (see
   [Cache System Reference](../reference/cache.md#sqlite-database-schema-versioning)).
4. If no field identifies a record on its own, add a key field derived in a
   model validator and a `_DIFF_OVERRIDES` entry in `src/pynetappfoundry/cache/diff.py`, so that
   `nf cache cluster history diff` can match records. `OntapSvmWebService.service_key` is
   `vserver/name`.

The private CLI is not a versioned API. If a later ONTAP release renames a
field, the mapping falls back to the field's default without an error, so check
hand-written models by hand after an ONTAP upgrade.

## Adding a New API Type

!!! note "DataSource backend integration"
    This section covers models, mappings, and codegen for a new API type.
    For the full backend integration story (Backend subclass, `_BACKENDS`
    registration, routing, and authentication), see the
    [Adding Backends](adding-backends.md) guide.

To add support for a completely new API (beyond ONTAP/AIQUM/DII/OCCM):

### 1. Create a fetch script

`tools/scripts/fetch_<api>_spec.py` — downloads and sanitizes the spec.

### 2. Register in codegen config

In `tools/doit/codegen.py`, add to `_FETCH_APIS` and `_SPECS`:

```python
_FETCH_APIS = {
    "ontap": "basic",
    "aiqum": "basic",
    "dii": "apikey",
    "occm": "session",
    "newapi": "basic",  # or "apikey", "session"
}

_SPECS = {
    ...
    "newapi": {"format": "openapi_3", "source": "all.json"},
}
```

### 3. Generate models

```bash
doit spec_fetch --api=newapi --host=... --username=...
doit spec_convert --api=newapi
doit models_generate --api=newapi
```

### 4. Wire into the collector

Import the generated mappings and add API calls to the appropriate
collector method.

---

## Computed-values models

A generated `model.py` carries only what the API returns
([ADR-0024](../decisions/0024-generated-models-carry-only-api-data-computed-values-live-in-separate-hand-written-models.md)).
A value computed from other collected data does not go on it, because
regeneration rewrites the file. It goes in a small hand-written model with its
own mapping instead. `ClusterTraits` is the first one:

| File | Role |
|------|------|
| `src/pynetappfoundry/models/ontap/cluster/traits/model.py` | `ClusterTraits` with `is_ha` and `is_cloud`. No "Generated by" header. |
| `src/pynetappfoundry/cache/ontap/cluster/traits/mapping.py` | `CLUSTERTRAITS_MAPPING` (`response_shape="computed"`) and the `compute_is_ha` / `compute_is_cloud` hooks. |

A `computed` mapping has an empty `api_endpoint` and `cli_command`, no parent,
and only `cache_strategy="derived"` fields that each have a `post_collection`
hook. `src/pynetappfoundry/cache/fetchers.py` `fetch` builds an empty
instance, resolves each field's `depends_on` (here `OntapNodeResponse`) and
runs the hooks, with no request to the cluster. The result is cached as
`CachedClusterMetadata.cluster_traits` in the `clustertraits` table.

To add one, write the model and the mapping by hand, run `doit mapping_index`,
and add the field to `src/pynetappfoundry/cache/_metadata.py` with a SQLite
migration ([Schema Versioning](../reference/cache.md#schema-versioning-and-migrations)).

## Common Tasks

### Updating models after an ONTAP upgrade

```bash
# 1. Fetch the new spec from the upgraded cluster
doit spec_fetch --api=ontap --host=10.0.0.1 --username=admin

# 2. Convert to OpenAPI 3.0
doit spec_convert --api=ontap

# 3. Regenerate models (preserves TOML overlay edits)
doit models_generate --api=ontap

# 4. Review changes
git diff src/pynetappfoundry/cache/ontap/

# 5. Run checks
doit code_check
```

### Marking a field as realtime

1. Edit the TOML overlay:

   ```toml
   [fields.statistics_iops_total]
   cache_strategy = "realtime"
   ```

2. Update `mapping.py` to add `cache_strategy="realtime"` on the field:

   ```python
   FieldMapping(
       cache_attr="statistics_iops_total",
       api_path="statistics.iops_raw.total",
       cache_strategy="realtime",
   ),
   ```

3. No need to edit `api_endpoint` — `build_collection_url()` dynamically
   builds the query string from `requires_explicit_fetch` fields.

4. Run `doit code_check` to verify.

### Adding a derived field

1. Add the field to the Pydantic model with a default:

   ```python
   is_ha: bool = False  # on the hand-written ClusterTraits, never on a generated model
   ```

2. Add the `FieldMapping` with `cache_strategy="derived"` and a
   `post_collection` callable:

   ```python
   def _compute_is_ha(item: ClusterTraits, results: dict[str, Any]) -> ClusterTraits:
       return item.model_copy(update={"is_ha": len(results["OntapNodeResponse"]) > 1})

   FieldMapping(
       cache_attr="is_ha",
       cache_strategy="derived",
       post_collection=_compute_is_ha,
   ),
   ```

3. Update the TOML overlay:

   ```toml
   [fields.is_ha]
   cache_strategy = "derived"
   ```

### Adding `requires_explicit_fetch` to an existing field

1. Edit the TOML overlay:

   ```toml
   [fields.copies]
   cache_strategy = "cache"
   requires_explicit_fetch = true
   ```

2. Update `mapping.py`:
   - Add `requires_explicit_fetch=True` to the `FieldMapping`
   - No need to edit `api_endpoint` — `build_collection_url()` dynamically
     appends the field name to the query string at runtime

3. Run `doit code_check` to verify.

---

## Reference: Key Files

| File | Purpose |
|------|---------|
| `tools/codegen/adapters.py` | Parse OpenAPI specs into `ParsedEndpoint`/`ParsedField` |
| `tools/codegen/generators.py` | Generate `model.py`, `mapping.py`, `__init__.py`, TOML |
| `tools/codegen/expensive_fields.py` | Parse ONTAP expensive field annotations |
| `tools/codegen/openapi_codegen.py` | CLI entry point and pipeline orchestration |
| `tools/doit/codegen.py` | `doit` task wrappers for fetch, convert, generate |
| `src/pynetappfoundry/models/_base.py` | `OntapModel` and `AiqumModel` base classes, `OntapUUID` type, `HasUUID` protocol |
| `src/pynetappfoundry/cache/field_mapping.py` | `FieldMapping`, `TypeMapping`, generic parsers |
| `src/pynetappfoundry/cache/_base.py` | `CacheModel` alias for `OntapModel`, schema versioning |
| `src/pynetappfoundry/cache/_registry.py` | `ModelRegistry` singleton |
| `src/pynetappfoundry/cache/db_schema.py` | DDL generation from Pydantic models |
| `src/pynetappfoundry/cache/db.py` | `ClusterMetadataDB` — SQLite storage layer |
| `src/pynetappfoundry/cache/collector.py` | `MetadataCollector`: `collect_all`, `collect_group`, derived fields |
| `src/pynetappfoundry/cache/_collector_api.py` | API phases (`collect_*`), `_cached_api_call` |
| `src/pynetappfoundry/cache/_collector_runner.py` | Sequential and parallel phase runners, `run_tasks` |
| `src/pynetappfoundry/cache/_collector_cloud.py` | Cloud metadata phase (CLI-only) |
