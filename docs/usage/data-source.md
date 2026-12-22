---
title: DataSource
description: Unified entry point for reading cluster data from cache or live API
audience:
  - users
tags:
  - datasource
  - query
  - cache
  - api
---

# DataSource

`DataSource` is the unified entry point for all cluster reads in pynetappfoundry. It routes requests through cache or live API based on per-field metadata and a per-call `source=` override, and returns typed Pydantic model instances regardless of the underlying path.

Step by step, with the output to expect: [How-to: Script against the Python API](../how-to/script-python-api.md).

## Overview

| Surface | Best for | Returns |
|---------|----------|---------|
| `DataSource` | All new read code: cached, derived, and realtime fields | Pydantic model instances |
| `QuerySet` | Direct REST operations: mutations, job tracking, relationship traversal | Pydantic model instances |
| `LazyClusterMetadata` | Legacy cache reads (migrated to `DataSource` shim internally) | Pydantic model instances |

!!! note "Use DataSource for new code"
    `DataSource` supersedes direct use of `QuerySet` for reads and the `fetch_realtime` family for realtime fields. Both remain available for use cases `DataSource` does not cover (writes, job tracking, relationship traversal). See [Query Layer](query-layer.md) for the full `QuerySet` API.

## Quick Start

```python
from pynetappfoundry.core.config import Config
from pynetappfoundry.data.source import DataSource
from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume

config = Config()
ds = DataSource(config)

# Query: iterate all online volumes for a cluster
for vol in ds.query(OntapVolume, cluster="prod1").filter(state="online"):
    print(vol.name, vol.size)

# Get: fetch a single volume by UUID
vol = ds.get(OntapVolume, cluster="prod1", id="abc-123-def")
if vol is not None:
    print(vol.name)
```

## Querying Data

`DataSource.query()` returns a `QueryBuilder` -- a lazy, chainable object that executes only when iterated.

```python
qb = ds.query(OntapVolume, cluster="prod1")
```

The `QueryBuilder` supports three chaining methods: `.filter()`, `.where()`, and `.fields()`. Each returns `self`, so calls compose freely.

### Filtering with `.filter()`

`.filter()` accepts a positional dict (supports dotted keys for nested fields) and/or keyword arguments (convenience for top-level scalars). On collision, kwargs win.

```python
# Dotted-key dict for nested fields (canonical form)
qb = ds.query(OntapVolume, cluster="prod1").filter({"svm.name": "vs1"})

# Keyword arguments for top-level fields
qb = ds.query(OntapVolume, cluster="prod1").filter(state="online")

# Both together
qb = ds.query(OntapVolume, cluster="prod1").filter(
    {"svm.name": "vs1", "autosize.mode": "grow"},
    state="online",
)
```

!!! note "Dotted keys, not dunder"
    `DataSource` uses dotted-string keys (`"svm.name"`) in filter dicts instead of the `svm__name` dunder syntax used by `QuerySet`. Top-level scalar kwargs like `state="online"` work the same in both.

### Typed Filter Expressions

Instead of stringly-typed dict keys, you can use the `.F` descriptor on any model class to build type-safe filter expressions with IDE autocomplete and mypy validation.

```python
from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume

# Equality — compiles to {"svm.name": "vs1"} (same as dict form)
ds.query(OntapVolume, cluster="prod1").filter(
    OntapVolume.F.svm.name == "vs1",
)

# Comparison operators — compile to where-expression strings
ds.query(OntapVolume, cluster="prod1", source="cache").filter(
    OntapVolume.F.size > 1_073_741_824,
)

# Membership and null checks
ds.query(OntapVolume, cluster="prod1", source="cache").filter(
    OntapVolume.F.state.in_(["online", "mixed"]),
)
ds.query(OntapVolume, cluster="prod1", source="cache").filter(
    OntapVolume.F.comment.is_null(),
)

# Negation with ~
ds.query(OntapVolume, cluster="prod1", source="cache").filter(
    ~(OntapVolume.F.autosize.mode == "off"),
)

# Combining with &
ds.query(OntapVolume, cluster="prod1", source="cache").filter(
    (OntapVolume.F.svm.name == "vs1") & (OntapVolume.F.state == "online"),
)
```

#### Mixing with dict-form filters

Typed expressions and dict-form filters can be freely mixed in a single `.filter()` call. Keyword arguments also compose:

```python
ds.query(OntapVolume, cluster="prod1").filter(
    OntapVolume.F.svm.name == "vs1",   # typed expression
    {"autosize.mode": "grow"},          # dict form
    state="online",                     # keyword argument
)
```

#### Supported operators

| Operator | Expression type | Compiles to |
|----------|----------------|-------------|
| `==` | `Eq` | Equality dict entry |
| `!=` | `Ne` | Where: `field != 'value'` |
| `<` | `Lt` | Where: `field < value` |
| `>` | `Gt` | Where: `field > value` |
| `<=` | `Le` | Where: `field <= value` |
| `>=` | `Ge` | Where: `field >= value` |
| `.in_([...])` | `In` | Where: `field in ('a', 'b')` |
| `.not_in([...])` | `NotIn` | Where: `field not in ('a', 'b')` |
| `.is_null()` | `IsNull` | Where: `field is null` |
| `~expr` | `Not` | Negation of inner expression |
| `expr1 & expr2` | `And` | Both expressions ANDed |

!!! warning "Non-equality operators are cache-only"
    Only `==` (equality) expressions work on both cache and live paths. All other operators (`!=`, `<`, `>`, `in_()`, etc.) compile to where-expression strings that are evaluated by the cache query engine. Use `source="cache"` when using non-equality operators. See the [footgun callout](#cache-only-constraint) below the `.where()` section for the exact failure shape.

### SQL-like Expressions with `.where()`

`.where()` accepts one or more string expressions that support comparison operators beyond simple equality. Expressions are ANDed together with any `.filter()` entries.

```python
large_vols = ds.query(OntapVolume, cluster="prod1", source="cache").where(
    "size > 1000000000",
    "state != 'offline'",
)
for vol in large_vols:
    print(vol.name, vol.size)
```

!!! warning "Cache-only"
    `.where()` expressions are evaluated by the cache query engine and are only supported when the routing decision uses the cache path. Use `source="cache"` to opt in explicitly. Combining `.where()` with `source="live"`, or using non-equality typed DSL operators on a live query, now raises `ValueError` immediately at chain time.

#### Cache-only constraint

The cache-only constraint applies equally to `.where()` string expressions and to non-equality typed DSL operators (`>`, `<`, `!=`, `.in_()`, etc.). Both compile to the same where-expression shape.

```python
# Bad: raises ValueError immediately at .filter(...)
query = (
    ds.query(OntapVolume, cluster="prod1", source="live")
    .filter(OntapVolume.F.size > 1_073_741_824)
)

# Also bad: string-expression variant of the same mistake
query = (
    ds.query(OntapVolume, cluster="prod1", source="live")
    .where("size > 1073741824")
)

# Good: opt into the cache path explicitly
query = (
    ds.query(OntapVolume, cluster="prod1", source="cache")
    .filter(OntapVolume.F.size > 1_073_741_824)
)
```

On `OntapBackend`, this incompatibility is detected before iteration. Partial-fetch mixes (`source="auto"` plus live-only projected fields) still raise later at execution time because the mixed cache/live routing decision is only known when the query runs.

The DII backend rejects `.where()` and non-equality DSL expressions **regardless of `source=`** since it has no cache substrate (see [ADR-0015](../decisions/0015-dii-backend-live-only-bare-array-envelope-offsetlimit-pagination.md) §4). Any `.where()` against a DII-backed query now raises `ValueError` at chain time. The DII backend is live-only too: `source="auto"` goes live and `source="cache"` raises `ValueError` when `query()` is called (§1).

A DII query pages until the service returns an empty page, whatever page size it applies, and raises `PaginationLimitError` rather than return a result it knows may be incomplete: the page cap was reached, the service ignored `offset`, or an endpoint without `offset` returned a cut-off result ([ADR-0015](../decisions/0015-dii-backend-live-only-bare-array-envelope-offsetlimit-pagination.md)). The three `/lake/query/*` endpoints page too; they do not stop at the server's default limit of 10.

For a DII model, `cluster=` names a `[cloudinsights.<name>]` tenant: the query uses that tenant's `base_url` and token. A name with no `[cloudinsights]` entry uses the default tenant from `diiapi.toml`. See [Cloud Insights configuration](../reference/config-schema.md#cloud-insights).

The AIQUM backend is live-only per mapping: `AiqumCluster`, `AiqumSvm` and `AiqumVolume` can be served from the AIQUM cache once collected, and every other AIQUM mapping is live-only (`source="auto"` goes live, `source="cache"` raises `ValueError`). `source="cache"` on an instance that was never collected raises `ValueError` naming `nf cache aiqum refresh <instance>`. `.where()` raises `ValueError` at chain time. `cluster=` is the key of the instance in the `[aiqums]` inventory. See [AIQUM API](aiqum-api.md#datasource) and [ADR-0026](../decisions/0026-aiqum-backend-is-live-only-and-reads-the-hal-records-envelope.md).

See [ADR-0017](../decisions/0017-where-expressions-are-cache-only-rationale.md) for the rationale behind the cache-only restriction.

### Field Projection with `.fields()`

`.fields()` restricts which fields are populated on the returned models. Use it to reduce response size and parsing cost on large collections.

```python
qb = ds.query(OntapVolume, cluster="prod1").filter(state="online").fields(
    "name", "uuid", "size",
)
```

Fields not included in the projection fall back to their model defaults (`""`, `0`, `False`, etc.).

### Chaining

All three methods compose in any order. Multiple `.filter()` and `.where()` calls accumulate; `.fields()` replaces any previously set projection.

```python
results = list(
    ds.query(OntapVolume, cluster="prod1", source="cache")
    .filter({"svm.name": "vs1"})
    .where("size > 500000000")
    .fields("name", "size", "state")
)
```

### Iterating Results

`QueryBuilder` implements `__iter__`, so you can use it directly in a `for` loop or wrap it with `list()` to collect all results.

```python
# Iterate lazily
for vol in ds.query(OntapVolume, cluster="prod1").filter(state="online"):
    process(vol)

# Collect into a list
all_vols = list(ds.query(OntapVolume, cluster="prod1"))
```

## Fetching a Single Instance

`DataSource.get()` fetches one model instance by its identifier. It returns `T | None` -- `None` if no match exists.

### Single-Key Models

Most models have a single identifier field (typically `uuid`).

```python
vol = ds.get(OntapVolume, cluster="prod1", id="abc-123-def")
if vol is not None:
    print(vol.name)
```

### Composite-Key Models

Some models have composite identifiers. Pass `id=` as a dict containing all required key fields.

```python
from pynetappfoundry.models.ontap.network.ip.interfaces.model import OntapIpInterface

lif = ds.get(
    OntapIpInterface,
    cluster="prod1",
    id={"svm_name": "vs1", "name": "lif1"},
)
```

### Field Projection on `.get()`

Like `.query()`, `.get()` accepts an optional `fields=` parameter.

```python
vol = ds.get(
    OntapVolume, cluster="prod1", id="abc-123-def",
    fields=["name", "size", "state"],
)
```

## Source Modes

Every `DataSource` method accepts a `source=` parameter that controls where data is read from. The type is `SourceMode`, a literal union of three strings.

| Mode | Behavior | When to use |
|------|----------|-------------|
| `"auto"` (default) | Serves cached and derived fields from cache; fetches realtime and `requires_explicit_fetch` fields live only when explicitly named in `fields=`. **If the cache returns no results and holds no entry for the cluster, automatically retries with live routing** (cache-miss fallback). | General-purpose reads |
| `"cache"` | Forces all requested fields through the cache; raises `ValueError` if any field is realtime-only. No fallback on empty results. | Fast, deterministic reads against local data |
| `"live"` | Forces all requested fields through the live REST API; raises `ValueError` if any field is derived (derived fields exist only in cache). No fallback. | Fresh data from the cluster, bypassing cache |

!!! note "Auto mode cache-miss fallback"
    When `source="auto"` and the initial cache-routed request returns no results (`None` for `.get()`, empty list for `.query()`), and the cache holds no entry for the cluster, DataSource transparently retries with live routing. This means callers get data regardless of whether the cache has been populated for a given cluster. "No entry" means no envelope row for an ONTAP cluster, and no collected row for the mapping on an OCCM agent or AIQUM instance. A cluster that has an entry and simply matches nothing (a filter with no hits, a cached empty list) returns an empty result with no live request, and no credentials or network access are needed. The fallback is skipped when `.where()` expressions are present, since those are cache-only and cannot be evaluated on the live path.

!!! note "Live queries of child models fetch their parents first"
    A model whose endpoint is keyed by a parent (for example a snapshot, keyed by its volume) has no collection endpoint of its own. A live query of such a model fetches its parent collection first, recursively through multi-level chains, then sends one request per parent. The cost therefore scales with the parent count. `order_by` and `max_records` apply per parent; `max_records` also caps the total and stops further parent requests once reached. A parent whose request answers HTTP 404 (it vanished between the two requests) is logged as `CHILD_PARENT_GONE` and skipped; any other failed request (authentication, timeout, 5xx, rate limit, validation) raises, so a live query or count never returns a short result. A parent value that is empty, `.` or `..` cannot be put in a path and raises `ValueError` the same way. A parent value that is empty, `.` or `..` cannot be put in a path and raises `ValueError` the same way ([#1302](https://github.com/endavis/pynetappfoundry/issues/1302)).

    An ONTAP live query or count skips the parent fetch when its filters name every path placeholder of the child endpoint with literal values. The filter key is the placeholder's own name, for example `volume.uuid` for `/storage/volumes/{volume.uuid}/snapshots`, and `a|b` pins several values. The child URLs are then built from those values, one request each. Those keys are left out of the child query string, and a 404 on such a request counts as no records. A value with a wildcard or comparison operator (`*`, `!`, `<`, `>`, `..`), an empty part, or a missing placeholder key keeps the parent fetch. The helper is `pinned_parent_ids` in `src/pynetappfoundry/cache/fetchers.py`; it returns the values raw, and `TypeMapping.build_parameterized_url` percent-encodes each one once when it fills the path (a value that is empty, `.` or `..` raises `ValueError`).

    DII models work the same way: a DII model whose endpoint has a path placeholder and a parent (for example `/assets/fabrics/{id}/ports`) is fetched once per parent, with the parent's identifier filling the placeholder. A DII model with a placeholder but no parent raises `ValueError` naming the placeholder, with no request made, unless you supply the values with `path_params` (below) ([ADR-0015](../decisions/0015-dii-backend-live-only-bare-array-envelope-offsetlimit-pagination.md)).

!!! note "Supplying path values with `path_params` (DII)"
    `ds.query(Model, cluster=..., path_params={"platform": "linux"})` fills the `{placeholder}` segments of a DII endpoint yourself. For example, `DiiAuInstallcommand` (`/au/installCommand/{platform}`) has no parent to supply `platform`, so it is queried like this:

    ```python
    cmds = list(ds.query(DiiAuInstallcommand, cluster="tenant", path_params={"platform": "linux"}))
    ```

    - It sends one request. For a mapping that has a parent, supplying every placeholder skips the parent fetch.
    - An unknown key, or a missing placeholder, raises `ValueError` naming it and no request is made. Supplying only some placeholders of a parent-keyed mapping is an error too; the values are never mixed with parent values.
    - Each value is converted with `str()` and percent-encoded, so `/`, `?`, `#`, `{` and `}` in a value cannot change the requested path. An empty value, `.` and `..` are rejected.
    - Filters still go to the query string.
    - An ONTAP model raises `ValueError` at the `query()` call, since ONTAP endpoints take no caller-supplied path values.
    - AIQUM models take `path_params` the same way, for the `{key}/metrics` models. Without it, an AIQUM model with a parent is fetched once per parent, capped by `max_parent_requests` in `aiqumapi.toml` ([#1057](https://github.com/endavis/pynetappfoundry/issues/1057)); one without a parent raises `ValueError`. See [AIQUM API](aiqum-api.md#datasource).
    - `ds.get()` has no `path_params`; use `ds.query(..., path_params=...).first()`.

!!! note "Finding the models that need caller input"
    A mapping needs input only the caller can give when its endpoint has `{placeholder}` segments and no `parent_mapping` (pass `path_params`), or when the spec marks a query parameter `required` (`TypeMapping.required_query_params`; pass each as a filter). `TypeMapping.caller_inputs()` returns what one mapping needs, `model_registry.caller_input_mappings()` returns all of them, and `uv run doit mapping_caller_inputs` prints them by API. Querying one without the input raises `ValueError` naming what is missing and makes no request. The AIQUM and ONTAP backends check `required_query_params`; the DII backend does not yet (one DII mapping, `/assets/fabrics/{id}/ports`, declares a required `sort`, which is unverified without a tenant).

```python
# Default: auto-routing based on field metadata
vol = ds.get(OntapVolume, cluster="prod1", id="abc-123-def")

# Cache-only: fast, no network calls
vol = ds.get(OntapVolume, cluster="prod1", id="abc-123-def", source="cache")

# Live: bypass cache entirely
vol = ds.get(OntapVolume, cluster="prod1", id="abc-123-def", source="live")
```

!!! note "Relationship to CLI --live"
    The `--live` flag on CLI commands like `nf data find` sets `source="live"` internally. Note that `--live` and `--where` are mutually exclusive on `nf data find` because `.where()` expressions only work on cached data.

## OCCM (Console agent)

`ResponseBody` in `src/pynetappfoundry/models/console/cvo/get_onprem_working_environments.py` is served by the
live-only OCCM backend ([ADR-0027](../decisions/0027-occm-backend-is-live-only-and-delegates-to-the-typed-console-agent-ops.md)).

- `cluster=` is a `[connectors]` name whose entry has an `agent_id` key, or the Console agent id itself. A connector without a non-blank `agent_id` raises `ValueError` naming `connectors.<name>`.
- A connector's [scope](../reference/config-schema.md#scopes) picks the Console account that serves it. A raw agent id passed as `cluster=` uses the root account. To find the agents, organizations and working environments of every account, see [Discovering organizations, agents and working environments](console-agent.md#discovering-organizations-agents-and-working-environments).
- The on-prem working environments are served from the OCCM cache once collected ([ADR-0030](../decisions/0030-occm-cache-is-discovery-driven-and-maps-working-environments-to-agents.md)): `source="cache"` reads it, and `source="auto"` reads it for a collected agent and goes live for one that was not. A query that needs some fields cached and some live goes live for all of them. See [Console Agent: Cache](console-agent.md#cache).
- Equality filters (dotted paths) are applied in memory. `tenantId` is filtered in memory too, because the server's `tenant_id` parameter does not match the item's own `tenantId`. `.where()` and `path_params` are not supported.
- Fifteen fields (for example `ontapClusterProperties`, `svms`, `status`) come back only when requested. Name them in `.fields()` or filter on them and the backend sends `fields=`.
- `ds.get(..., id=<publicId>)` filters the one list response in memory.
- The six cloud lists (AWS, AWS HA, Azure, Azure HA, GCP, GCP HA; models in `src/pynetappfoundry/models/console/cvo/`) work the same way. Everything except the 8 default keys (`cloudProviderName`, `creatorUserEmail`, `isHA`, `name`, `publicId`, `svmName`, `tenantId`, `workingEnvironmentType`) comes back only when requested. In `auto`, a collected agent with no working environments of a type has an empty cache result and is answered from the cache, with no live call; an agent that was never collected goes live.

See [Console Agent: DataSource](console-agent.md#datasource) for an example.

## Digital Advisor

`DigitalAdvisorCluster`, `DigitalAdvisorSystem` and `DigitalAdvisorVolume` are served by the live-only Digital Advisor backend ([ADR-0037](../decisions/0037-digital-advisor-backend-is-live-only-and-generates-curated-graphql-selections-from-its-models.md)). It has no cache, and `cluster=` is only a label. Query arguments, the chosen `systems` defaults and the fields that are never requested are in [Digital Advisor API: DataSource](digital-advisor-api.md#datasource).

## Common Patterns

### Counting Results

Wrap a query in `list()` and take the length, or use a generator expression.

```python
count = sum(1 for _ in ds.query(OntapVolume, cluster="prod1").filter(state="online"))
```

### Existence Check

```python
has_offline = any(
    True for _ in ds.query(OntapVolume, cluster="prod1").filter(state="offline")
)
```

### Error Handling

`DataSource` raises `ValueError` for unregistered models, missing identifiers, and impossible source-mode combinations (e.g. requesting a realtime field with `source="cache"`).

```python
try:
    vol = ds.get(OntapVolume, cluster="prod1", id="bad-uuid", source="cache")
except ValueError as exc:
    print(f"Configuration error: {exc}")
```

### Completeness

A query can return less than the source holds without raising: a parent with no identifier is
skipped, a response has no records list, a role is refused, or the cache for the cluster was only
partly read. The results are returned as before, and what was short is reported next to them
([ADR-0022](../decisions/0022-one-cli-error-exit-convention-raise-clierror.md), #1353):

```python
builder = ds.query(OntapVolume, cluster="prod1")
volumes = list(builder)
for problem in builder.problems:        # after iteration; empty when everything was complete
    print(problem.describe())

for problem in ds.problems_for("prod1"):  # everything queries on this cluster reported so far
    print(problem.describe())
```

- `QueryBuilder.problems` holds what the last execution reported: a `FetchProblem` for each live fetch
  that skipped a parent or got an unexpected response, and a `CollectionGap` for each cache path of the
  answered query that is not known to be complete. `DataSource.problems_for(cluster)` accumulates them
  without duplicates over the life of the `DataSource`.
- A cache path with no recorded completeness is a gap too (`unknown`): a cache written before
  completeness was recorded is never reported complete. Run `nf cache cluster refresh` to record it.
  For the OCCM cache the same holds per mapping and agent (a failed or never-checked mapping).
- A parent that vanished (HTTP 404) is reported but does not make the result incomplete. A caller's own
  `max_records` is not a problem.
- A problem names the mapping, a reason, the request path (never a host), a parent name and the exception
  type and HTTP status. It never holds a response body or an exception message.
- A backend written for `DataSource` appends to its `_problems` list and returns the rest through
  `Backend.take_problems()`; `Backend.cache_gaps(mapping, cluster)` is empty by default and is
  overridden by the backends that read a cache (ONTAP, OCCM).

The commands use this: see [Exit Codes](../reference/cli.md#exit-codes) and
[Cache System: Completeness](../reference/cache.md#completeness).

## See Also

- [ADR-0012: Unified DataSource accessor](../decisions/0012-unified-datasource-accessor.md) -- design rationale and implementation phases
- [Query Layer](query-layer.md) -- `QuerySet`, `Mutation`, `JobTracker`, relationship traversal, and realtime functions
- [ONTAP Access Patterns](ontap-access-patterns.md) -- decision matrix for choosing between access surfaces
