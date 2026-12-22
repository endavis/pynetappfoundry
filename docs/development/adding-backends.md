---
title: Adding a New API Backend
description: Developer guide for extending the DataSource framework with new API backends
audience:
  - contributors
tags:
  - development
  - datasource
  - backend
  - api
---

# Adding a New API Backend

This guide explains how to add a new API backend to the DataSource framework,
enabling `DataSource.query()` and `DataSource.get()` to fetch data from APIs
beyond ONTAP (e.g., AIQUM, DII, OCCM).

**ADRs:** [ADR-0012](../decisions/0012-unified-datasource-accessor.md) (superseded),
[ADR-0013](../decisions/0013-datasource-as-a-thin-facade-over-the-collector.md) (current)

---

## Architecture Overview

The `DataSource` class is a thin facade that routes queries to backend
implementations based on the `api_type` tag declared on each `TypeMapping`.
The flow is:

```
                         DataSource
                             |
                     _resolve_mapping()
                             |
                      TypeMapping.api_type
                             |
                   _BACKENDS registry lookup
                             |
              +--------------+--------------+
              |              |              |
        OntapBackend    (FutureBackend)   ...
              |
   +----------+----------+
   |          |           |
 cache    live(fetch)   partial
   |          |           |
 CacheDB   Collector   merge(cache+live)
```

1. **`DataSource`** resolves the `TypeMapping` for the requested Pydantic
   model class via the model registry.
2. The `TypeMapping.api_type` string selects the backend from `_BACKENDS`
   in `src/pynetappfoundry/data/source.py`.
3. The **routing layer** (`src/pynetappfoundry/data/_routing.py`) decides which fields come from
   cache and which from the live API, producing a `RoutingDecision`.
4. The **backend** executes the decision: cache read, live fetch, or a
   partial merge of both.

---

## Step-by-Step Checklist

Adding a new backend (e.g., `dii`) requires changes across several layers.
Use this checklist:

### 1. Create an API client

Create `clients/<api_type>/api.py` with a subclass of `APIWrapper`:

```python
# clients/dii/api.py
from pynetappfoundry.clients.openapi import APIWrapper

class DIIAPIClient(APIWrapper):
    def __init__(self, config: Config, **kwargs: Any) -> None:
        dii_settings = config.get_dii_api_settings()
        super().__init__(
            api_json_file=str(config.get_schema_location("dii") / "all.json"),
            base_url=dii_settings.base_url,
            auth_header={"X-CloudInsights-ApiKey": dii_settings.api_ro_token},
            base_api_path=dii_settings.base_api_path,
            timeout=dii_settings.timeout,
            **kwargs,
        )
```

Key differences from `ONTAPAPIClient`:

- **Authentication** varies per API. ONTAP uses HTTP Basic Auth; DII uses an
  API key header. Your client must construct the appropriate `auth_header`.
- **SSL verification** defaults to `True` in `APIWrapper`. ONTAP turns chain
  validation off (`verify_ssl=False`) because clusters typically use self-signed
  certificates, and pins the certificate fingerprint recorded on first use through
  `FingerprintPinningAdapter` (passed as `https_adapter`). See
  [ADR-0025](../decisions/0025-pin-ontap-ssh-host-keys-and-tls-certificate-fingerprints-on-first-use.md). Only disable SSL verification when your API
  requires it, and pin the identity as ONTAP does.
- **OpenAPI spec** must be present at the path returned by
  `config.get_schema_location("<api_type>")`.

### 2. Create Pydantic models

Create models under `models/<api_type>/`:

```
models/
  dii/
    __init__.py
    storage/
      __init__.py
      model.py          # e.g., DiiStoragePool
```

Models should use `BaseModel` from Pydantic and follow the same patterns
as existing ONTAP models. Every field that the `DataSource` might return
should have a default value so that partially-populated instances are valid.

See [Cache Models](cache-models.md) for the full model creation workflow,
including codegen from OpenAPI specs.  See
[ADR-0008](../decisions/0008-openapi-codegen-for-model-generation.md) for
the codegen pipeline's round-trip invariant (regeneration must be a
no-op for existing endpoints) and the TOML-as-authority rule for
`cache_strategy` / `requires_explicit_fetch`.

**Shared response schemas are auto-disambiguated.**  Non-ONTAP specs
often `$ref` the same response schema from multiple endpoints (e.g.
DII's `Count` schema is shared across seven `/foo/count` endpoints).
The codegen detects this and derives class names from the URL path
(`DiiAssetsStoragesCount`, `DiiAssetsFabricsCount`, …) instead of the
schema name — no manual action needed.  If you see a
`Duplicate mapping registration` warning at import time, it means two
endpoints produced the same class name despite the rule; file an
issue so the generator can be tightened.

### 3. Create field mappings

Create mappings under `cache/<api_type>/`:

```
cache/
  dii/
    __init__.py
    storage/
      __init__.py
      mapping.py        # TypeMapping + FieldMapping definitions
```

Each `TypeMapping` must set `api_type` to match the backend registry key:

```python
DII_STORAGE_MAPPING = TypeMapping(
    name="DiiStoragePool",
    model_class=DiiStoragePool,
    api_endpoint="/rest/v1/assets/storagePools",
    fields=(...),
    api_type="dii",                # must match _BACKENDS key
    records_path="_embedded.items", # DII uses HAL, not ONTAP envelope
    identifier_field="id",
)
```

!!! important "The `api_type` field is the routing key"
    `DataSource` uses `TypeMapping.api_type` to look up the backend in
    `_BACKENDS`. If `api_type` does not match a registered backend, queries
    raise `ValueError` at runtime.

### 4. Register mappings in the index

Mappings register lazily ([ADR-0023](../decisions/0023-register-cache-mappings-lazily-from-a-generated-index.md)):
`src/pynetappfoundry/cache/__init__.py` no longer walks `mapping.py` files. The `model_registry` singleton imports a
mapping module on first lookup, using the generated `src/pynetappfoundry/cache/_mapping_index.py`.

For a new API type with its own tree under `cache/<api>/`:

1. Add `<api>` to `_API_DIRS` in `tools/codegen/mapping_index.py`, and its package to
   `_FALLBACK_PACKAGES` in `src/pynetappfoundry/cache/_registry.py` (`ontap`, `dii`, `aiqum`, `occm` and
   `digitaladvisor` are already there). Add the package to `_walk_mapping_modules` in
   `tests/unit/cache/test_registry_lazy.py` too.
2. Run `uv run doit mapping_index` and commit the regenerated index.

For a new mapping in an existing tree, only step 2 is needed (`doit models_generate` runs it for
generated mappings). `uv run doit mapping_index --check` fails with a diff when the index is stale.
A stale index does not break lookups: the first miss runs a one-time walk and logs
`mapping index is stale ... run doit mapping_index`.

### 5. Create the Backend subclass

Add your backend class to `src/pynetappfoundry/data/backends.py`:

```python
class DiiBackend(Backend):
    """Backend for Data Infrastructure Insights."""

    def __init__(self, config: Config) -> None:
        super().__init__(config)

    def query(
        self,
        model_class: type[T],
        mapping: TypeMapping,
        decision: RoutingDecision,
        cluster: str,
        filters: dict[str, Any],
        *,
        where_expressions: tuple[str, ...] = (),
    ) -> list[T]:
        # Implement cache, live, and partial paths
        ...
```

### 6. Register in `_BACKENDS`

In `src/pynetappfoundry/data/source.py`, add your backend to the registry:

```python
_BACKENDS: dict[str, type[Backend]] = {
    "ontap": OntapBackend,
    "dii": DiiBackend,
    "aiqum": AiqumBackend,
    "occm": OccmBackend,
    "digitaladvisor": DigitalAdvisorBackend,
}
```

A backend with no cache sets the class attribute `live_only = True` on `Backend`. Then
`QueryBuilder` routes `source="auto"` as `live` (no cache-miss second call) and raises
`ValueError` for `source="cache"` when `query()` is called.

A backend that caches only some of its mappings leaves `live_only = False` and overrides the
classmethod `Backend.is_live_only(mapping) -> bool` (the default returns `cls.live_only`).
`QueryBuilder` calls it per mapping, so a mapping it reports as live-only is routed live under
`auto` and rejected under `cache`. `AiqumBackend` uses it to cache three collections only.

### 7. Update audit and compliance tools

`doit mapping_audit` checks that every `models/<api>/**/model.py` has a `cache/<api>/**/mapping.py`
or sets `_UNMAPPED_REASON`. `tests/unit/audit/test_mapping_audit.py` runs the same audit under
`doit code_test`, so `doit code_check` and CI fail on a gap (#1346). It audits the APIs listed in
`AUDITED_APIS` in `tools/doit/audit_models.py` (ONTAP, AIQUM and DII). A new backend with the same
`model.py` and `mapping.py` layout is added to that tuple. Console, Digital Advisor and OCCM are not
audited: Console models are generated per spec with no `model.py`, Digital Advisor models are flat
modules, and OCCM has no models of its own.

---

## Backend ABC Contract

The `Backend` abstract base class (`src/pynetappfoundry/data/backends.py`) defines the interface
that every backend must implement:

```python
class Backend(ABC):
    def __init__(self, config: Config) -> None:
        self._config = config

    @abstractmethod
    def query(
        self,
        model_class: type[T],
        mapping: TypeMapping,
        decision: RoutingDecision,
        cluster: str,
        filters: dict[str, Any],
        *,
        where_expressions: tuple[str, ...] = (),
    ) -> list[T]:
        ...
```

### `query()` responsibilities

1. **Inspect the `RoutingDecision`** to determine which fields come from
   cache (`decision.cache_fields`) and which from the live API
   (`decision.live_fields`). If both are populated, `decision.partial` is
   `True` and you must implement a merge strategy.

2. **Return a list of populated Pydantic model instances.** The list may be
   empty if no records match the filters.

3. **Stamp `_fetched_fields`** on every returned instance. Call
   `_mark_fetched(instance, fields_tuple)` or populate the
   `_fetched_fields` set directly. This tells downstream code which fields
   were actually fetched versus left at their defaults.

4. **Handle `where_expressions`** on the cache path. On live and partial
   paths, raise `NotImplementedError` if `where_expressions` is non-empty
   (v1 limitation).

### Arguments

| Argument | Description |
| :--- | :--- |
| `model_class` | The Pydantic model class to instantiate (e.g., `OntapVolume`). |
| `mapping` | The `TypeMapping` that declares the endpoint, fields, and API type. |
| `decision` | A `RoutingDecision` from `decide_path()` indicating cache vs live routing. |
| `cluster` | Cluster name string passed through from the caller. |
| `filters` | Equality filter dict with dotted API paths as keys. |
| `where_expressions` | SQL-like filter strings for the cache path (ANDed with `filters`). |

---

## OntapBackend Reference Patterns

`OntapBackend` is the reference implementation. Key patterns to study:

### Lazy client construction

Clients are created on first use and cached per cluster:

```python
@cached_property
def _cache_db(self) -> ClusterMetadataDB:
    from pynetappfoundry.cache.db import ClusterMetadataDB
    return ClusterMetadataDB(config=self._config)

def _get_api_client(self, cluster: str) -> ONTAPAPIClient:
    if cluster not in self._api_clients:
        ...  # construct and cache
    return self._api_clients[cluster]
```

### Three query paths

The `query()` method dispatches to one of three paths based on the routing
decision:

1. **Cache-only** (`decision.cache_fields` populated, no `live_fields`):
   queries the SQLite cache via `_fetch_cache()`.

2. **Live-only** (`decision.live_fields` populated, no `cache_fields`):
   either delegates to the generic `fetch()` dispatcher for whole-model
   reads, or builds a filtered URL via `_fetch_live_filtered()`.

3. **Partial** (`decision.partial` is `True`): runs the Approach C
   algorithm in `_query_partial()` -- cache defines membership, live
   enriches by identifier, results merge by identifier field.

### Partial-fetch merge algorithm

For partial queries, `OntapBackend` follows this sequence:

1. Validate that filter keys target cache-side fields only.
2. Run the cache query (defines the set of matching records).
3. Extract identifiers from cached instances.
4. Batch-fetch live data for those identifiers (chunked at `_BATCH_SIZE`).
5. Merge each cached instance with its live counterpart by identifier.
6. Stamp `_fetched_fields` on the merged result.

---

## TypeMapping Routing

The `api_type` field on `TypeMapping` is the key that connects a model to
its backend:

```python
# In a mapping.py file:
VOLUME_MAPPING = TypeMapping(
    name="Volume",
    model_class=OntapVolume,
    api_endpoint="/api/storage/volumes?fields=*",
    api_type="ontap",  # routes to OntapBackend
    ...
)
```

When `DataSource.query(OntapVolume, cluster="prod1")` is called:

1. `_resolve_mapping(OntapVolume)` finds the `TypeMapping` in the model
   registry.
2. `mapping.api_type` (e.g., `"ontap"`) is used to look up the backend
   via `_get_backend("ontap")`.
3. The backend is lazily instantiated and cached for the `DataSource`
   lifetime.

New API types simply need a `TypeMapping` with the correct `api_type` and a
corresponding entry in `_BACKENDS`.

---

## Source Routing: Cache vs Live vs Partial

The routing layer (`src/pynetappfoundry/data/_routing.py`) is a pure function with no I/O. It
inspects each field's `cache_strategy` to decide the path:

| `cache_strategy` | `source="auto"` | `source="cache"` | `source="live"` |
| :--- | :--- | :--- | :--- |
| `"cache"` | Cache (unless `requires_explicit_fetch`) | Cache | Live |
| `"realtime"` | Live (only if explicitly named in `fields=`) | Raises `ValueError` | Live |
| `"derived"` | Cache | Cache | Raises `ValueError` |

The `RoutingDecision` dataclass carries two tuples:

- `cache_fields` -- field paths to serve from the cache.
- `live_fields` -- field paths to fetch from the live API.

When both are populated (`decision.partial`), the backend must implement a
merge strategy.

### Cache-miss fallback

Under `source="auto"`, if the cache query returns no results and
`Backend.has_cache_entry(mapping, cluster)` is `False`,
`QueryBuilder.__iter__()` automatically retries with `source="live"`,
excluding derived fields (which only exist in the cache). This fallback
is skipped when `.where()` expressions are present. A backend with a cache
overrides `has_cache_entry` (it must not create or write the cache): an empty result
from a cluster that has an entry is the answer and makes no live request (#1323). The
default returns `False`, so a backend without the override keeps the fallback on any
empty result.

---

## ONTAP Patterns That Do Not Generalize

When building a non-ONTAP backend, be aware of ONTAP-specific patterns in
`OntapBackend` that your backend will need to replace:

### Pipe-OR filter syntax

ONTAP REST accepts `?uuid=id1|id2|id3` to filter by multiple values in one
request. `OntapBackend` uses this in `_fetch_live_by_identifiers()` and
`_fetch_live_by_parent()`. Non-ONTAP APIs may require:

- Multiple requests (one per identifier).
- A POST-based bulk query endpoint.
- A different query parameter syntax (e.g., comma-separated, repeated
  params).

### SSH/CLI fallback

Some ONTAP models (e.g., `CloudMetadata`) are fetched via SSH CLI commands
rather than REST. This is gated by `TypeMapping.cli_command` and
`_is_cloud_cluster()`. Non-ONTAP backends are unlikely to have SSH
fallbacks.

### `fields=*` query parameter

ONTAP supports `?fields=*` to return all fields, and
`?fields=*,expensive_field` to include expensive fields. The URL builder
preserves `fields=*` when present. Other APIs may not support this syntax.

### Cloud cluster gating

`OntapBackend._is_cloud_cluster()` checks whether a cluster is a CVO
(Cloud Volumes ONTAP) instance to decide whether SSH operations are safe.
This is ONTAP-specific and not needed for other backends.

### Singleton endpoints

ONTAP has endpoints that return a single object (e.g., `/cluster`) rather
than a `{"records": [...]}` envelope. This is controlled by
`TypeMapping.response_shape = "singleton"`. Your API may have different
conventions.

---

## Gotchas

### Response envelope shapes

Different APIs use different envelope structures:

- **ONTAP**: `{"records": [...], "num_records": N, "_links": {...}}`
- **AIQUM**: `{"_links": {...}, "num_records": N, "records": [...], "total_records": N}`
  (HAL links with `_links.next.href` paging, `records_path="records"`)
- **DII**: a bare array, an `{offset, count, limit, rows|results|values}` envelope, or a
  wrapper such as `{"users": [...]}` (see the DII example below)

Set `TypeMapping.records_path` to match your API's envelope. The
`parse_api_response()` function uses `get_nested_value()` with this path
to extract the records list.

### Pagination

`APIWrapper.get_all_records()` handles pagination via a pluggable
`NextPageExtractor`. The default `ontap_next_page_extractor` follows
`_links.next.href`. For APIs with different pagination (offset-based,
cursor-based, token-based), provide a custom extractor. Reaching
`PaginationConfig.max_pages` with a next link still present raises
`PaginationLimitError`, never a silently short list. A next link must be relative or
have the same scheme, host and port as `base_url`; any other link raises
`CrossOriginError`. `APIWrapper` follows redirects the same way (same origin only).

`DIIAPIClient.get_all_pages` pages by `offset` instead: each request's `offset` is the
number of records received so far, and only an empty page (or the envelope total) ends
the loop, because a service may clamp `limit` to a smaller page. A page identical to the
one before it means `offset` is ignored and raises `PaginationLimitError`. An endpoint
declaring `limit` without `offset` gets one request and raises if the result looks cut
off. See [ADR-0015](../decisions/0015-dii-backend-live-only-bare-array-envelope-offsetlimit-pagination.md).

```python
def dii_next_page_extractor(response: dict[str, Any]) -> str | None:
    return response.get("next_page_url")
```

### Parent-keyed endpoints

Some endpoints require a parent identifier in the URL path (e.g.,
`/storage/volumes/{volume.uuid}/snapshots`). These are declared via:

- `TypeMapping.parent_mapping` -- name of the parent `TypeMapping`.
- `TypeMapping.parent_id_field` -- field on the parent that provides the
  placeholder value.
- `TypeMapping.parent_id_fields` -- one parent field per placeholder, for
  endpoints with two or more placeholders. Use
  `TypeMapping.effective_parent_id_fields()` to read whichever is set.

`OntapBackend` handles these with `build_parameterized_url()` (which validates and
percent-encodes each parent value once, so pass raw values) and
grouped-by-parent batch fetching. Your backend must implement equivalent
logic if your API has nested resource endpoints.

### Derived fields

Fields with `cache_strategy="derived"` have no `api_path` and are computed
post-collection via the `post_collection` callable on `FieldMapping`. They
exist only in the cache and cannot be fetched live. Backends must not
attempt to fetch derived fields from the API.

### Batch size

The default chunk size for batched identifier fetches is 100
(`_BATCH_SIZE` in `backends.py`). Per-mapping overrides are available via
`TypeMapping(batch_size=N)` for endpoints with narrower URL length limits.

---

## Configuration and Authentication

Each API type requires its own authentication configuration. Patterns in
the existing codebase:

| API Type | Auth Mechanism | Config Method |
| :--- | :--- | :--- |
| ONTAP | HTTP Basic Auth (per-cluster credentials) | `config.get_user("clusters", cluster_name)` |
| DII | API key header | `config.get_dii_api_settings().api_ro_token` |
| AIQUM | HTTP Basic Auth (per-instance credentials) | `config.get_user("aiqums", name)` |
| OCCM | Bearer token plus `x-agent-id` (per Console agent) | `ConsoleAgentClient(config, agent_id)`, credentials from `consoleapi.toml` / `users.toml [console]`; `agent_id` from `[connectors.<name>]` |

Your backend's `__init__` (or lazy client constructor) must resolve
credentials from `Config` and pass the appropriate `auth_header` to
`APIWrapper`.

---

## Cache Database Implications

All backends share the same SQLite cache database (`ClusterMetadataDB`).
When adding models for a new API type:

1. **Table creation is automatic.** `db_schema.py:generate_table_ddl()`
   generates `CREATE TABLE` statements from Pydantic model fields. New
   databases get tables automatically.

2. **Existing databases are reconciled on open.** If deploying against
   databases that predate your models, `ClusterMetadataDB._reconcile_schema()`
   creates the missing tables and columns from your models; there is no
   `_upgrade_to_vN()` to write (ADR-0018, #1355).

3. **Table names** are the lowercased model class name (e.g.,
   `DiiStoragePool` becomes `diistoragepool`).

See [Cache Models: Schema Migrations](cache-models.md) for the full
migration workflow.

---

## Example: DII Backend (Live-Only)

DII (Data Infrastructure Insights) is the first non-ONTAP backend added to the
DataSource framework.  It demonstrates a minimal backend implementation that
validates the multi-API architecture without requiring cache infrastructure.

**ADR:** [ADR-0015](../decisions/0015-dii-backend-live-only-bare-array-envelope-offsetlimit-pagination.md)

### Key design choices

| Concern | DII approach | ONTAP comparison |
| :--- | :--- | :--- |
| Cache | None -- live-only | SQLite snapshot via `ClusterMetadataDB` |
| Response envelope | Bare JSON array or `{offset,count,limit,rows\|results\|values}` envelope (`records_path=""`), or a wrapper such as `{"users": [...]}` (`records_path="users"`) | `{"records": [...]}` dict |
| Pagination | `offset` + `limit` query params | `_links.next.href` HAL links |
| Authentication | API key header (`X-CloudInsights-ApiKey`) | HTTP Basic Auth per-cluster |
| `where_expressions` | `NotImplementedError` | SQL-like cache filters |
| Partial-fetch merge | Not supported (no cache fields) | Approach C: cache + live merge |

### Backend implementation

`DiiBackend` (`src/pynetappfoundry/data/dii_backend.py`) is ~130 lines.  The `query()` method:

1. Rejects cache-only decisions and `where_expressions`.
2. Calls `DIIAPIClient.get_all_pages()` with filter dict as query params.
3. Iterates the records (a bare array, or the records of an
   `{offset,count,limit,rows|results|values}` envelope), parsing each record via
   `parse_api_record()`.
4. Stamps `_fetched_fields` on every instance.

```python
class DiiBackend(Backend):
    def query(self, model_class, mapping, decision, cluster, filters, *,
              where_expressions=()):
        if decision.cache_fields and not decision.live_fields:
            raise NotImplementedError("DII backend does not support cache-only queries")
        if where_expressions:
            raise NotImplementedError("DII backend does not support where_expressions")
        # ... fetch; bare array, else records at mapping.records_path
        # when set, else envelope records; parse each record ...
```

### Codegen surface

The full DII surface (191 endpoints) was generated by the OpenAPI codegen
pipeline (ADR-0008):

- **Models:** `src/pynetappfoundry/models/dii/` -- 191 `model.py` files
- **Mappings:** `src/pynetappfoundry/cache/dii/` -- 191 `mapping.py` files

All DII `TypeMapping` instances set `api_type="dii"`. `records_path` is `""` except for wrapper responses such as `{"users": [...]}`, which name their records key (`records_path="users"`); `DiiBackend.query()` reads it on dict responses before the envelope check. A mapping with `response_shape="singleton"` marks a single-object response: the whole dict is one record. Codegen sets it for every DII response that is not an array and has no array property (`/assets/storages/count`, `/search`), plus the hand-listed `/au/oneTimeToken` and `/au/installCommand/{platform}` (see ADR-0015, #919, #935, #1310).

### What DII does NOT need

Because DII is live-only, the following ONTAP patterns are absent:

- No cache database tables or migrations
- No derived fields or post-fetch hooks
- No SSH/CLI fallback
- No `fields=*` query parameter support
- No partial-fetch merge algorithm
- No `where_expressions` support

This makes DII a useful reference for the simplest possible backend.

---

## Example: AIQUM Backend (Live, Three Cached Collections)

`AiqumBackend` (`src/pynetappfoundry/data/aiqum_backend.py`) is a live backend over the
HAL `records` envelope that also caches three collections. **ADR:** [ADR-0026](../decisions/0026-aiqum-backend-is-live-only-and-reads-the-hal-records-envelope.md).

| Concern | AIQUM approach |
| :--- | :--- |
| Cache | `AiqumCluster`, `AiqumSvm` and `AiqumVolume` only, in `AiqumCacheDB` (`src/pynetappfoundry/cache/aiqum_db.py`), filled by `refresh_aiqum_cache` (`src/pynetappfoundry/cache/aiqum_collector.py`). `Backend.live_only = False` and `is_live_only(mapping)` is true for every other mapping: `source="auto"` goes live, `source="cache"` raises `ValueError` |
| Envelope | `{_links, num_records, records, total_records}`; `records_path="records"` |
| Pagination | `AIQUMAPIClient.get_all_records` follows `_links.next.href` |
| Targeting | `cluster=` is the `[aiqums]` instance name; one client cached per name |
| Singletons | `response_shape="singleton"` uses `call_endpoint` and wraps the dict as `[response]` |
| Placeholders | `supports_path_params = True`: caller `path_params` are validated and encoded by the shared `src/pynetappfoundry/data/_path_params.py` (also used by DII). Without `path_params`, a mapping with a `parent_mapping` is fetched once per parent through the shared `src/pynetappfoundry/data/_per_parent.py` `fetch_per_parent` (also used by DII, which validates and encodes every parent value there; AIQUM adds the `max_parent_requests` cap, [#1057](https://github.com/endavis/pynetappfoundry/issues/1057)); one without a parent raises `ValueError` before any client is built |

The models and mappings are generated with `doit models_generate --api=aiqum` and covered by
`doit models_generate_check`. User-facing usage is in [AIQUM API](../usage/aiqum-api.md#datasource).

---

## Example: OCCM Backend (typed ops, cache for the collected mappings)

`OccmBackend` (`src/pynetappfoundry/data/occm_backend.py`) reads a Console agent through the
generated `ConsoleAgentClient.ops`. **ADRs:** [ADR-0027](../decisions/0027-occm-backend-is-live-only-and-delegates-to-the-typed-console-agent-ops.md), [ADR-0030](../decisions/0030-occm-cache-is-discovery-driven-and-maps-working-environments-to-agents.md).

| Concern | OCCM approach |
| :--- | :--- |
| Cache | `OccmCacheDB` (`src/pynetappfoundry/cache/occm_db.py`) for `OCCM_CACHED_MAPPINGS`, filled by `refresh_occm_cache` (`src/pynetappfoundry/cache/occm_collector.py`). `live_only = False` and `is_live_only(mapping)` is true for every other mapping; a partial decision goes live for all requested fields |
| Dispatch | Typed ops only: `_OPS` maps `mapping.api_endpoint` to a `ConsoleAgentOps` method. No raw paths ([ADR-0019](../decisions/0019-console-runtime-client-architecture-org-scoped-access-and-per-token-type-wrapper-isolation.md)) |
| Mapping | Hand-written, built from `ResponseBody.model_fields` (`src/pynetappfoundry/cache/occm/onprem_working_environments/mapping.py`), not generated. The six cloud lists share the builder in `src/pynetappfoundry/cache/occm/_working_environments.py` |
| Envelope | Bare array, no paging; `records_path=""`. The op returns validated models |
| Targeting | `cluster=` is a `[connectors]` name with an `agent_id` key, or the agent id; one client cached per agent id |
| Filters | Equality only, applied in memory on `model_dump()`; `requires_explicit_fetch` fields are sent as a `fields=` CSV; `where()`, `path_params` and `parent_filters` are unsupported |

---

## Example: Digital Advisor Backend (GraphQL, live-only)

`DigitalAdvisorBackend` (`src/pynetappfoundry/data/digitaladvisor_backend.py`) reads Active IQ Digital Advisor through `DigitalAdvisorAPIClient.paginate`. **ADRs:** [ADR-0036](../decisions/0036-digital-advisor-client-is-a-read-only-graphql-client-with-rotating-refresh-token-write-back.md), [ADR-0037](../decisions/0037-digital-advisor-backend-is-live-only-and-generates-curated-graphql-selections-from-its-models.md).

| Concern | Digital Advisor approach |
| :--- | :--- |
| Cache | None: `live_only = True`, so `source="cache"` raises `ValueError` and `auto` goes live |
| Documents | Generated from the models by `selection_set()`: a nested model becomes a `{ ... }` sub-selection, every name is validated, and a name in `PERSONAL_DATA_FIELDS` raises before any request |
| Mapping | Hand-written, built from `Model.model_fields` (`src/pynetappfoundry/cache/digitaladvisor/*/mapping.py`); `api_endpoint` is the root query field and `records_path` the record key |
| Envelope | `cursor` plus a record array, `totalCount` on `systems` and `volumes` only; `paginate()` follows it |
| Targeting | One account: `cluster=` is only a label |
| Filters | A key in the mapping's argument allowlist is a typed GraphQL variable; any other key is an in-memory equality filter on a dotted path; an unknown top-level key raises `ValueError`. `where()`, `path_params` and `parent_filters` are unsupported |

User-facing usage is in [Digital Advisor API](../usage/digital-advisor-api.md#datasource).

---

## Related Documentation

- [ADR-0012: Unified DataSource Accessor](../decisions/0012-unified-datasource-accessor.md) (superseded)
- [ADR-0013: DataSource as a Thin Facade](../decisions/0013-datasource-as-a-thin-facade-over-the-collector.md) (current)
- [ADR-0015: DII Backend](../decisions/0015-dii-backend-live-only-bare-array-envelope-offsetlimit-pagination.md) (first non-ONTAP backend)
- [Cache Models](cache-models.md) -- model creation, migrations, and adding new API types
- [Field Mapping Framework](field-mapping.md) -- `FieldMapping` and `TypeMapping` reference
- [DataSource User Guide](../usage/data-source.md) -- consumer-facing usage documentation

### Source files

- `src/pynetappfoundry/data/backends.py` -- Backend ABC and OntapBackend
- `src/pynetappfoundry/data/dii_backend.py` -- DiiBackend (live-only, bare-array or envelope)
- `src/pynetappfoundry/data/occm_backend.py` -- OccmBackend (typed Console agent ops, cache for the collected mappings)
- `src/pynetappfoundry/data/digitaladvisor_backend.py` -- DigitalAdvisorBackend (live-only GraphQL, selections generated from the models)
- `src/pynetappfoundry/cache/occm_db.py` -- OccmCacheDB
- `src/pynetappfoundry/cache/occm_collector.py` -- OccmCollector and `refresh_occm_cache`
- `src/pynetappfoundry/data/source.py` -- DataSource facade and `_BACKENDS` registry
- `src/pynetappfoundry/data/_routing.py` -- RoutingDecision and `decide_path()`
- `src/pynetappfoundry/cache/field_mapping.py` -- TypeMapping and FieldMapping
- `src/pynetappfoundry/clients/openapi.py` -- APIWrapper base class
- `src/pynetappfoundry/cache/__init__.py` -- mapping bootstrap
