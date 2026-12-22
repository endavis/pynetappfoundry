---
title: "ADR-0008: OpenAPI codegen for model and mapping generation"
description: Build a codegen tool that parses OpenAPI 3.0 specs to generate Pydantic model classes, FieldMapping/TypeMapping declarations, and TOML config overlays, with its own `$ref` resolution rather than `datamodel-code-generator`.
date: 2026-02-16
audience:
  - contributors
tags:
  - adr
---

# ADR-0008: OpenAPI codegen for model and mapping generation

## Status

Accepted

## Decision

Build a codegen tool (`tools/codegen/`) that parses OpenAPI 3.0 specs and generates:

1. **Pydantic model classes** — flat `CacheModel` subclasses with every field the API returns, following ADR-0007 naming conventions
2. **FieldMapping + TypeMapping declarations** — with `cache_strategy`, `requires_explicit_fetch`, and `parent_mapping` annotations (ADR-0004 extensions)
3. **TOML config overlays** — per-field customization files that are preserved across re-runs

The cache-coupled pipeline (`tools/codegen/`) does its own `$ref` resolution
and type mapping in `adapters.py`; it does **not** use `datamodel-code-generator`.
The adapter layer handles spec normalization, expensive field detection
(ONTAP-specific), and the custom generation of flat models and mappings.
`datamodel-code-generator` is used only by the separate Console pipeline
(see "Codegen integration for Console (Issue #699)" below) — a vestigial
import in `tools/codegen/openapi_codegen.py` was removed as dead code in
PR #693.

### Architecture

```
OpenAPI 3.0 spec (JSON)
  → adapters.py (parse endpoints, resolve $refs, flatten schemas)
  → expensive_fields.py (extract ONTAP expensive field patterns)
  → generators.py (produce model.py, mapping.py, __init__.py, TOML overlay)
  → openapi_codegen.py (CLI entry point)
```

All API specs are pre-converted to OpenAPI 3.0 by `doit spec_convert` before codegen runs.

### Spec Support

| API | Expensive Fields | Records Path |
|-----|-----------------|--------------|
| ONTAP | Parsed from endpoint descriptions | `records` |
| DII | None | Varies |
| AIQUM | None | `records` |
| OCCM | None | Varies |

### TOML Overlay Workflow

Each generated endpoint gets an overlay file where field strategies can be customized:

```toml
[fields.statistics_iops_total]
cache_strategy = "realtime"

[fields.is_ha]
cache_strategy = "derived"
```

Re-running codegen preserves user edits, adds new fields with defaults, and warns about removed fields in a `_removed_fields` key.

## Rationale

1. **Eliminates hand-written models** — the ONTAP spec has 1100+ schemas and 550 endpoints.  Hand-writing models is error-prone and doesn't scale.

2. **Single source of truth** — the OpenAPI spec defines the API contract.  Generating from it ensures models stay in sync with the API.

3. **Customizable via TOML** — field strategies (cache/realtime/derived) vary by use case.  TOML overlays separate generation from customization.

4. **In-house `$ref` resolution** — `tools/codegen/adapters.py` walks the spec
   itself, handling `$ref` chains, `allOf` merging, and type mapping. This
   was originally meant to be `datamodel-code-generator`; that import was
   removed as dead code in PR #693. The Console pipeline (Issue #699) uses
   `datamodel-code-generator` end-to-end for a different purpose — emitting
   plain Pydantic v2 modules — but the cache-coupled pipeline's flat-model
   shape never benefited from it.

5. **Multi-API support** — the same tool works for ONTAP, DII, AIQUM, and OCCM specs with per-API-type configuration (expensive field detection, records path detection).

### Alternatives Considered

- **Pure `datamodel-code-generator` output**: Generates nested models that don't match the project's flat `CacheModel` + `FieldMapping` pattern.
- **Hand-written $ref resolver**: Simpler but fragile for edge cases (`allOf`, circular refs, deeply nested schemas).
- **No codegen (continue hand-writing)**: Doesn't scale to 30+ model types with 50+ fields each.

## Alignment with the code ([#1352](https://github.com/endavis/pynetappfoundry/issues/1352), 2026-12)

A check of this record against the code found these statements out of date. The body above is left as written; read it with these corrections.

- **Models are nested, not flat.** Decision item 1 ("flat `CacheModel` subclasses"), Rationale item 4 ("the cache-coupled pipeline's flat-model shape") and the first Alternative ("nested models that don't match the project's flat pattern") predate [ADR-0011](0011-nested-models-to-replace-flat-model-pattern.md). Generated models are nested `OntapModel` classes, one per sub-object (`src/pynetappfoundry/models/ontap/network/ip/interfaces/model.py` has `OntapIpInterfaceIp`, `OntapIpInterfaceLocation` and so on). `_flatten_schema` in `tools/codegen/adapters.py` builds a tree of dot-path fields with `sub_fields`; it no longer produces flat attribute names. The reason not to use `datamodel-code-generator` for this pipeline now is that it emits no `TypeMapping`, no TOML overlay and no expensive-field handling, not the model shape.
- **No flatten/nest adapter at the cache boundary.** The ADR-0011 text that said codegen "adapters" would flatten for the cache was not built; see the amendment in ADR-0011.
- **TOML overlay keys are dot paths.** The overlay example uses `[fields.statistics_iops_total]`. Real overlays quote the dot path, for example `[fields."activity_tracking.state"]` in `src/pynetappfoundry/cache/ontap/storage/volumes/volumes.toml`.
- **"ADR-0011 would also be in play" is settled.** The Console split section says the split should be revisited, "at which point ADR-0011 would also be in play". ADR-0011 is already in effect for ONTAP, DII and AIQUM output; the Console models are plain `datamodel-code-generator` Pydantic modules and are not cache-coupled.
- **OCCM has no generated cache output.** The spec table and Rationale item 5 list OCCM among the APIs the tool serves. `--api occm` is accepted (`tools/codegen/openapi_codegen.py`), but no OCCM output is committed: `src/pynetappfoundry/models/occm/` does not exist, and the OCCM mappings in `src/pynetappfoundry/cache/occm/_working_environments.py` are hand-written over the generated Console models ([ADR-0027](0027-occm-backend-is-live-only-and-delegates-to-the-typed-console-agent-ops.md) D3).
- **Counts.** "550 endpoints" is the order of magnitude of the committed result: 548 `mapping.py` files, of which 542 define a `TypeMapping`. The "1100+ schemas" figure was not re-measured.

Still true, checked: `doit spec_convert` exists (`tools/doit/codegen.py`), `_removed_fields` is written by `tools/codegen/generators.py`, and `tests/unit/codegen/test_roundtrip.py` exists.

## Amendments

### Model output path change (Issue #402)

Codegen now generates `model.py` files to `models/ontap/` instead of `cache/ontap/`.
Mapping files (`mapping.py`, `__init__.py`, TOML overlays) remain under `cache/ontap/`.
Generated models inherit from `OntapModel` (defined in `models._base`) instead of
`CacheModel`.

### Round-trip invariant and TOML-as-authority (Issue #601)

**Regeneration is a no-op for existing endpoints.**  Running
`doit models_generate --api=<api>` against an endpoint whose output
already exists on disk must produce byte-identical `mapping.py` and
`model.py` files (after `ruff format`).  This invariant is enforced by
`tests/unit/codegen/test_roundtrip.py` for three representative ONTAP
endpoints (`/storage/volumes`, `/storage/aggregates`, `/svm/peers`).  A
failure there means either the generator has drifted or the on-disk
file contains an un-mirrored hand edit — both must be resolved before
codegen is safe to run against the full tree.

**TOML is authoritative for per-field strategy.**  The sibling
`<name>.toml` overlay owns `cache_strategy` and `requires_explicit_fetch`
at runtime — the runtime overlay loader
(`src/pynetappfoundry/cache/overlay_loader.py`) re-applies these values
from the TOML at registry-load time and takes precedence over anything
written into the emitted Python.  The generator mirrors those values
into `mapping.py` so the file is self-describing and round-trippable;
to change the strategy for a field, edit the TOML — the Python will
pick it up on the next regen.

**`identifier_field` is auto-inferred; nested cases need a manual
edit.**  The generator infers `TypeMapping.identifier_field` from a
collection endpoint's sibling item endpoint path parameter
(e.g. `/storage/volumes` + `/storage/volumes/{uuid}` →
`identifier_field="uuid"`).  Multi-param item endpoints are left as
`None` — composite identifiers are not auto-inferred.  Paths whose
identifier the spec cannot name are pinned in `_IDENTIFIER_FIELD_OVERRIDES`
in `tools/codegen/generators.py`, keyed by spec path like
`_CLASS_NAME_OVERRIDES` and applied in `generate_mapping` (#933).  It covers
four paths: the consistency-groups snapshots, snapmirror transfers and
volumes snapshots mappings (`"uuid"`) and `/svm/migrations/{svm_migration.uuid}/volumes`
(`"volume.uuid"`, a nested response field).  Regeneration therefore no longer
wipes these values; add a path to the table if another one appears.

Issue: #601

### Shared-schema naming, registry duplicate guard, non-ONTAP support (Issue #603)

**Shared-schema naming rule.**  When an OpenAPI response schema is
``$ref``-ed by more than one endpoint *after* the generator's
same-module-path deduplication pass, the generator derives the class
name from the URL path rather than the schema name.  Example: DII's
``Count`` schema is referenced by 7 distinct ``/foo/count`` endpoints
(``/assets/storages/count``, ``/assets/fabrics/count``, …).  Naming
every generated class ``DiiCount`` would cause 6 of 7 mappings to be
shadowed in ``ModelRegistry``; URL-path-derived naming produces
distinct classes (``DiiAssetsStoragesCount``,
``DiiAssetsFabricsCount``, …) so every endpoint is reachable via
``DataSource.query(<ModelClass>, …)``.

The detection lives in
:func:`tools.codegen.adapters.detect_shared_schemas` and runs after
:func:`tools.codegen.openapi_codegen._deduplicate_endpoints` — ONTAP
collection+item pairs share a schema but only one survives dedup, so
detecting shared schemas post-dedup correctly returns ``set()`` for
ONTAP and preserves byte-identical output (round-trip invariant).
``_path_to_class_name`` accepts a keyword-only ``shared_schemas``
parameter; callers thread it through ``generate_model``,
``generate_mapping``, ``generate_init``, ``generate_toml_overlay``,
and ``write_endpoint_files``.

**Registry duplicate-registration warning.**
``ModelRegistry.register_mapping()`` now emits a ``logger.warning``
when the same class name is registered with a **different**
``model_class`` (the collision shape the shared-schema rule prevents).
Registration still proceeds last-wins for backward compatibility — the
warning surfaces regressions in CI/logs without making registry
import a hard failure.  Legitimate re-registrations that target the
same ``model_class`` (e.g. the overlay-loader pass that replaces a
mapping's ``fields`` tuple) do not warn.

**Non-ONTAP infrastructure fixes.**  The same PR also corrects six
ONTAP-specific assumptions that blocked non-ONTAP codegen:

* ``?fields=*`` query suffix is only appended for ``api_type="ontap"``
  (DII, AIQUM, OCCM do not honor it).
* ``_ensure_init_files`` now seeds both the ``cache/<api>/`` and
  ``models/<api>/`` trees, including api-type roots and cache leaves,
  so ``pkgutil.walk_packages`` can discover mappings on a freshly
  generated tree.
* ``parent_mapping`` is only emitted when the parent path's module
  tree generates a mapping whose class name matches the computed
  ``parent_class`` (via the ``shared_schemas``-aware derivation) —
  orphan child endpoints get ``parent_mapping`` omitted rather than
  dangling.
* ``parent_id_field`` dispatches on ``api_type``
  (``_PARENT_ID_FIELD_BY_API`` — ONTAP/AIQUM → ``"uuid"``, DII/OCCM
  → ``"id"``).
* Generated mappings declare array-of-objects fields with
  ``item_model=<SubModel>`` instead of per-list ``_transform_*`` helpers
  (#900), so the N802 ``noqa`` header for mixedCase helper names no longer
  applies.
* ``doit models_generate`` post-processes the generated tree with
  ``ruff format`` then ``ruff check --fix``, which drops any
  ``# ruff: noqa: E501`` header the formatter made redundant.

**Round-trip invariant extended.**  The regression test
``tests/unit/codegen/test_roundtrip.py`` now parametrizes over both
ONTAP and DII endpoints: three ONTAP (``/storage/volumes``,
``/storage/aggregates``, ``/svm/peers``) plus two DII
(``/assets/storages`` — unique schema; ``/assets/storages/count`` —
shared-schema disambiguation).  The two DII endpoints are committed
alongside the generator fix so the test has on-disk expectations to
diff against; the remaining DII surface is generated under #600.

Issue: #603

### Spec acquisition strategies (Issue #697)

The original ADR assumes the vendor publishes an OpenAPI spec we can drop
into ``docs/example-config/apis/<name>/openapi3.json``.  In practice, that
assumption holds for some APIs and not others.  The supported strategies are:

1. **Vendor-published OpenAPI/Swagger** (preferred).  ONTAP, AIQUM, and DII
   all publish machine-readable specs that we copy in-tree as
   ``all.json`` / ``openapi3.json``.  ``doit spec_convert`` normalizes
   them to OpenAPI 3.0 for the codegen pipeline.

2. **Connector-scraped Swagger 1.2** (legacy).  The OCCM (Cloud Manager
   Connector) API is documented through the Connector's local Swagger UI
   only.  The current ``docs/example-config/apis/occm/`` tree was built
   by hand-walking ``http://<connector_ip>/occm/api/api-docs/`` per
   ``notes.txt``.  Re-acquisition is a manual chore.

3. **Parser-derived from prose docs** (new).  The BlueXP / NetApp Console
   SaaS layer (``api.bluexp.netapp.com``) has no machine-readable spec
   at all — only AsciiDoc reference pages auto-generated from a
   proprietary internal tool, published in ``NetAppDocs/console-automation``.
   ``tools/console_openapi/`` parses those AsciiDoc files into an
   OpenAPI 3.0.3 spec.  Every path key is the full path from the host: the
   builder adds each service's base path (``""`` for the v3 ``tenancy``
   paths; ``/v1/management`` for the v4 ``tenancyv4`` paths; ``/occm/api``
   for the ``cvo`` Console agent paths, #1009) in front of the
   documented path (#1015).  Every ``cvo`` operation also carries a
   required, synthesized ``x-agent-id`` header parameter, because the
   SaaS proxy routes an agent call by that header.  The base paths are recorded once in
   ``info.x-service-base-paths``, and every operation's ``servers`` entry is
   the bare host ``https://api.bluexp.netapp.com``, so the server path is
   empty (see ADR-0019).  The generated spec was validated end-to-end
   against the live SaaS using a user JWT: 9 endpoints' response shapes
   matched their declared schemas with zero validation errors.

   The parser is build-time only — it is not shipped in the wheel.  The
   generated artifact (``tools/console_openapi/generated/console_openapi.yaml``)
   is checked in alongside a lockfile pinning the upstream source commit.

   **Agent data comes from ``cvo/`` (Issue #1009).**  The separate
   ``agentsMgmt`` subservice (``agentsMgmtUrl`` in the service-discovery
   response) has no AsciiDoc reference in ``NetAppDocs/console-automation``,
   and the ``tenancy`` agent endpoints document no response schema, so
   neither yields a ``Connector`` type.  The ``cvo/`` folder documents the
   Console agent (OCCM) API, reached through the SaaS at ``/occm/api`` with
   ``x-agent-id``: for example ``GET /occm/system/about`` returns the agent
   identity and ``GET /onprem/working-environments`` returns each cluster's
   ``clusterUuid``.  The parser covers ``tenancy``, ``tenancyv4``,
   ``cvo`` and ``dw`` (#1034); #733 (an ``agentsMgmt`` parser) is superseded.  The parser maps
   ``Status: Default`` (used by the ``cvo`` pages) to the OpenAPI ``default``
   response, and ``cvo``, ``tenancy`` and ``tenancyv4`` move inline request and
   response bodies into named components (``<service>.<file_stem>.RequestBody``
   / ``ResponseBody``) so the generated models get stable class names
   (Issue #1027 added the two tenancy services).  The ``cvo`` docs over-mark
   response fields as Required (the live agent returns ``null`` or omits
   them), and ``tenancyv4`` marks ``type``, ``version`` and ``items`` Required
   on responses callers omit, so every schema reachable from a response of
   these services has ``required`` renamed to ``x-documented-required`` and
   its fields generate as optional; request-only schemas keep ``required``
   (Issues #1018, #1027).

Issue: #697

### Codegen integration for Console (Issue #699)

1. **Decision: split pipeline.** Console uses ``datamodel-code-generator``
   directly (not ``tools/codegen/``). Rationale: Console's SaaS domain
   (orgs, projects, folders, partnerships) is not a per-cluster cache
   entity; the cache-coupled pipeline's field strategies, TOML overlays,
   and ``OntapModel`` base do not apply. The doit task lives at
   ``tools/doit/console_openapi_tasks.py:task_console_models`` and
   produces a tree under ``src/pynetappfoundry/models/console/``
   (subdivided into ``tenancy/``, ``tenancyv4/``, ``cvo/`` and ``dw/`` packages).

2. **Spec version: 3.0.3.** The parser was updated to emit OpenAPI 3.0.3
   instead of 3.1 (option (a) above, applied at the parser rather than
   in ``spec_convert``). The spec uses no 3.1-only constructs, so the
   downgrade is a one-line change in ``tools/console_openapi/openapi/builder.py``
   and gives wider tool support — most importantly,
   ``datamodel-code-generator`` consumes 3.0.3 directly without an
   intermediate conversion step.

3. **Storage: committed.** ``src/pynetappfoundry/models/console/`` is
   committed in-tree, matching the YAML precedent. CI
   verifies regeneration is a no-op via ``doit console_models_check``,
   which the ``console-models`` job in ``ci.yml`` runs. It clears the output
   directory, re-runs the generator with its formatters pinned, and fails
   if ``git status --porcelain --untracked-files=all`` reports any
   modified, deleted or new file there. The hand-authored compact types
   live outside the tree, in ``src/pynetappfoundry/models/console_types.py`` (Issue #825).

   The typed client surface, out of scope for #699, is generated by a separate
   hand-rolled generator, see ADR-0019, "Generated operation surface (#735)".

4. **Caching Console data is not foreclosed by the split.** Three
   patterns are supported under the current cache architecture
   (ADR-0001, ADR-0010, ADR-0018):

   - **(a) Runtime-only typed access.** Instantiate the generated model
     from a request, hold it for the duration, never persist. No cache
     integration needed.

   - **(b) Embed a Console entity inside an existing per-cluster
     record.** Concrete cluster-scoped attributes that fit this pattern:
     which org owns the cluster, which marketplace subscription it
     consumes, which connector manages it, which folder/project it lives
     in. E.g.
     ``CloudMetadata.organization: Organization | None;
     marketplace_subscription: Subscription | None``.
     ``CachedClusterMetadata`` field types do not have to be
     ``OntapModel``-derived — they just have to be JSON-serializable
     Pydantic. Add the field; the cache table is reconciled
     from the model on open, with no hand-written migration (ADR-0018).

   - **(c) New top-level Console-shaped cache entity.** E.g. a
     ``CachedConsoleAccountMetadata`` keyed by org/account id, holding
     subscriptions and folders, with clusters carrying a reference.
     Hand-authored alongside ``CachedClusterMetadata``, consuming the
     generated Console types as value types. Genuinely new territory;
     not in scope for #699.

   **Type source vs. cache placement is decoupled.** A cluster-scoped
   attribute's type can come from any of: Console (this PR's
   ``models/console/``), DII/ONTAP (existing ``models/<api>/``), or hand-authored. The
   cache layer cares only that the field type is valid Pydantic. This
   decoupling is new to the project — before #699, all generated types
   arrived bundled with cache-strategy machinery; pattern (b) above is
   the first time "have a typed value" and "decide whether to cache it"
   are independent decisions.

   What is **not** supported by this split is automatic per-field
   ``cache_strategy`` annotations across all 222 Console endpoints. By
   design: the project does not intend to cache 222 Console endpoints.
   The handful that are cached get hand-authored using pattern (b) or
   (c). If that calculus changes (many Console entities to cache, all
   needing per-field strategies), the split should be revisited — at
   which point ADR-0011 ("nested models to replace flat model pattern")
   would also be in play.

5. **Out of scope (separate work):** typed client / API surface around
   the generated models; the patterns (b) / (c) cache integrations
   themselves — those are per-need follow-ups, not preconditions for
   this PR.

Issue: #699

### Class-name collision resolution (Issue #894)

The shared-schema rule (#603) falls back to a singularized, `str.capitalize()`d URL-path name.
`/au/acquisitionUnit/{auUuid}` (schema `AcquisitionUnit`, shared) and `/au/acquisitionUnits`
both became `DiiAuAcquisitionunit`, so the second registration silently replaced the first in the
model registry. `resolve_class_name_collisions()` in `tools/codegen/generators.py` now runs in
`openapi_codegen.run()` after shared-schema detection and before the endpoint filter. It computes
the normal class names, and for each group of endpoints sharing a name it assigns every member an
exact path-based name (camelCase kept, no singularize or dedup). It returns a map keyed by module
path parts, which `_path_to_class_name(class_name_overrides=...)` consults right after
`_CLASS_NAME_OVERRIDES` and which is threaded through the model, init, mapping and TOML
generators and `write_endpoint_files`.

- Only colliding classes are renamed; every other name is unchanged. The two renames are
  `DiiAuAcquisitionunit` to `DiiAuAcquisitionUnit` (item) and `DiiAuAcquisitionUnits` (collection).
- A collision that exact names do not resolve, or one involving a `_CLASS_NAME_OVERRIDES` entry,
  raises `ValueError` pointing at `_CLASS_NAME_OVERRIDES`.
- `tests/unit/cache/test_registry.py::TestNoDuplicateRegistrations` and the spec-level uniqueness
  test in `tests/unit/codegen/test_roundtrip.py` guard against regressions.

### ONTAP single-object responses (Issue #925)

`_detect_records_path` fell back to the first array property, so an ONTAP endpoint whose 200 response
is one object (for example `GET /cluster/software`) was modelled as its first array (`nodes`).

- **Rule:** for `api_type="ontap"`, `_is_single_object_response()` in `tools/codegen/adapters.py` is
  true when the 200 schema is not an array and has no `records` property of type array. Such an
  endpoint is modelled from the whole response schema and gets `ParsedEndpoint.response_shape =
  "singleton"`. The DII `_SINGLE_OBJECT_ENDPOINTS` table is checked first; it now yields `response_shape="singleton"` too (#935);
  the `_detect_records_path` first-array fallback stays for aiqum and occm.
- **Emission:** `generate_mapping` writes `response_shape="singleton"` and no `records_path=` for these
  endpoints; envelope endpoints emit neither.
- **Dedup rank:** `_deduplicate_endpoints` first ranks an envelope above a singleton, so a collection
  URL is not replaced by its single-object item endpoint. Leaf count decides only within a shape
  (#925 added the tie-break; #934 made shape rank first).
- **Targeted regeneration:** only 11 endpoints were regenerated: `/cluster/software`,
  `/security/anti-ransomware`, `/support/autosupport`, `/cluster/metrocluster`,
  `/security/authentication/cluster/nis`, `/protocols/file-security/permissions/{svm.uuid}/{path}`,
  `/storage/snaplock/litigations/{id}`, `/protocols/fpolicy`, `/protocols/vscan`,
  `/cluster/counter/tables` and `/storage/flexcache/origins`.
- **Deferred:** `ems` and `filters` mappings are left alone. The other array-less ONTAP singletons
  (about 27) are not regenerated. Six endpoints that become parseable under the rule are not emitted.
  A full regeneration would now overwrite the hand-written `/cluster` mapping. Resolved by #933.
- **Litigations caveat:** fixed by #934, see the next section.

Issue: #925

### Envelope beats singleton in dedup (Issue #934)

Under #925's tie-break an item endpoint with more leaves still won. `/storage/snaplock/litigations/{id}`
(8 leaves) beat `/storage/snaplock/litigations` (7), and `/storage/snaplock/file-fingerprints/{id}`
(13) beat its collection (5). `build_collection_url` strips `/{id}`, so a fetch hit the collection
envelope and parsed it as one object.

- **Rule:** shape ranks first, so an envelope sibling beats a singleton item regardless of leaf counts.
  Within one shape the most leaf fields still wins.
- **Regeneration:** only `/storage/snaplock/litigations` and `/storage/snaplock/file-fingerprints`.
  The collection schemas are named `*_get`, so `_CLASS_NAME_OVERRIDES` pins `OntapSnaplockLitigation`
  and `OntapSnaplockFileFingerprint`. Without the pins the public classes would be renamed and the
  `operations` and `files` children would point `parent_mapping` at a class that no longer exists.
- **Field losses:** the collection schemas are narrower than the item schemas. Litigations loses
  `path`, and its nested operation model loses `num_files_failed`, `num_files_processed`,
  `num_files_skipped`, `num_inodes_ignored`, `path`, `state` and `type_`. File fingerprints loses
  `algorithm`, `data_fingerprint`, `file_size`, `file_type`, `metadata_fingerprint`, `path`, `scope` and
  `state`. Neither model is a cached table, so no migration is needed.
- **Not done:** no rule stops the generator emitting singleton endpoints whose path ends in a
  placeholder with no collection sibling. Measured against the spec it hits 8 endpoints, 6 of them
  already committed (including the `litigations/operations` child), so it belongs with a full
  regeneration. `/protocols/file-security/permissions/{svm.uuid}/{path}` stays committed with two
  literal placeholders and is unfetchable; it needs its own decision. **Resolved by #952** (next
  section). Correction: that mapping has no parent, so it did not request literal placeholders; it
  requested the stripped `/protocols/file-security/permissions?fields=*`, which has no GET.

Issue: #934

### Unfillable path placeholders (Issue #952)

A parent mapping fills only the first `{placeholder}` of a child's path
(`build_parameterized_url`), and a mapping with no parent fetches `build_collection_url`, which
strips every `/{x}` segment. A generated ONTAP endpoint that neither can turn into a real GET was
committed and could never be fetched. Measured against the spec, 29 committed mappings were in that
state.

- **Generator rule:** `is_fetchable_endpoint` in `tools/codegen/generators.py` accepts an endpoint
  with no placeholder, or with a resolvable parent link (`resolve_parent_link`) and exactly one
  placeholder. `_drop_unfetchable_endpoints` in `tools/codegen/openapi_codegen.py` drops every other
  ONTAP endpoint after class-name collision resolution and before the `--endpoints` filter, and
  prints `skipped (unfillable placeholder): <path>`. The rule applies only when `api_type ==
  "ontap"`.
- **Filter bug fixed:** `run()` built `parent_field_names` from the filtered endpoint list, so an
  `--endpoints=` run emitted children with no `parent_mapping`. The parent lookups are now built
  from the full deduped list before the filter.
- **Wired by regeneration (9):** the five `/protocols/fpolicy/{svm.uuid}/*` children get
  `parent_mapping="OntapFpolicy"` and the four `/protocols/vscan/{svm.uuid}/*` children get
  `parent_mapping="OntapVscan"`, both with `parent_id_field="svm.uuid"`.
- **Deleted (18):** the mapping and model packages of endpoints that need two placeholders filled,
  take user input (`{path}`, `{user}`), or have no list endpoint for their id. Among them are
  `protocols/file_security/permissions`, `protocols/cifs/shares/acls`,
  `protocols/san/lun_maps/reporting_nodes`, `security/roles/privileges`, the two S3 bucket children,
  `storage/snaplock/litigations/operations` and `protocols/ndmp/svms/passwords`. ACLs, reporting
  nodes, privileges and litigation operations remain reachable as nested fields on their parent
  models. Multi-placeholder parent fill let 10 of them return (#955, see its section).
- **Known exceptions (none):** `OntapEmsFilterRuleResponse` (parent needed #932) is resolved by #932
  and `OntapExportRule` (parent `OntapExportPolicy` was rule-shaped with no `id`) by #956 (see their
  sections).
- **Guard:** `tests/unit/cache/test_mapping_fetch_url_resolvable.py` checks that every registered
  ONTAP mapping's fetch URL resolves given its parent, apart from the named exceptions, and that the
  exception list and the deleted list stay current.

Issue: #952

### Export policy reshaped (Issue #956)

`/protocols/nfs/export-policies` returns policy records (`id`, `name`, `svm`, `rules[]`), but
`OntapExportPolicy` was generated rule-shaped, so every cached row held only defaults and the diff
override keyed on `index` collapsed every policy to key `0`. Regenerating the two export-policy
endpoints fixes it.

- **Model:** `OntapExportPolicy{id, name, svm, rules: list[OntapExportPolicyRule]}` with
  `identifier_field="id"`. The former top-level rule fields moved into `OntapExportPolicyRule`, and
  `OntapExportPolicyClient` became `OntapExportPolicyRuleClient`. Query and compliance paths change
  from `protocols.nfs_export_policies.<rule-field>` to
  `protocols.nfs_export_policies.rules[].<rule-field>`. **BREAKING.**
- **Child wiring:** `OntapExportRule` gains `parent_mapping="OntapExportPolicy"` and
  `parent_id_field="id"`; it stays live-only with no table. It is removed from the #952 known
  exceptions in the guard test.
- **Diff:** the override is `("id", "{svm.name}/{name}")`.
- **Cache:** `SCHEMA_VERSION` 8 to 9; `_upgrade_to_v9` drops and recreates `ontapexportpolicy` and
  clears the envelope (ADR-0018). Run `nf cache refresh` afterwards. `METADATA_SCHEMA_VERSION`
  stays `"2.1"`, so old snapshots still load and the first diff reports the policies as added once.

Issue: #956

### EMS filter collection (Issue #932)

`OntapEmsFilter` was generated from the item endpoint `/support/ems/filters/{name}` with
`records_path="rules"`, so it modelled a rule, not a filter. The collection schema is named
`ems_filter_response`, which the generator would turn into `OntapEmsFilterResponse`, a rename.

- **Override:** `"/support/ems/filters": "OntapEmsFilter"` in `_CLASS_NAME_OVERRIDES`. A general
  `_response`-stripping rule was rejected: it would rename other collections on their next
  regeneration.
- **Model:** the collection wins dedup, so `OntapEmsFilter{access_control_role, name, rules:
  list[OntapEmsFilterRule], system_defined}` with `identifier_field="name"`. **BREAKING:** the fields
  `index`, `message_criteria`, `parameter_criteria` and `type_` are removed from `OntapEmsFilter`;
  `OntapEmsFilterMessageCriteria` and `OntapEmsFilterParameterCriteria` are replaced by
  `OntapEmsFilterRuleMessageCriteria` and `OntapEmsFilterRuleParameterCriteria` under
  `OntapEmsFilterRule`.
- **Child wiring:** `OntapEmsFilterRuleResponse` gains `parent_mapping="OntapEmsFilter"` and
  `parent_id_field="name"`, and is removed from the #952 known exceptions in the guard test.
- **Targeted regeneration:** only `/support/ems/filters` and `/support/ems/filters/{name}/rules`.
- **Cache:** EMS filters are not a cached table, so `SCHEMA_VERSION` is unchanged.

Issue: #932

### Full ONTAP regeneration (Issue #933)

A full `doit models_generate --api=ontap` now exits 0 and writes only reviewed output.

- **Exclusion:** `_EXCLUDED_ENDPOINTS` (keyed by api_type, `{"ontap": {"/cluster"}}`) in
  `tools/codegen/generators.py`. `openapi_codegen.run()` applies it after the #952 unfetchable drop
  and before the `--endpoints` filter, printing `skipped (excluded): <path>`, so no other endpoint's
  naming or parent linkage changes. `_EXCLUDED_ENDPOINTS` is now empty: `/cluster` is generated as `OntapCluster` (#967, Part B); the mechanism stays.
- **Singletons and new endpoints:** the 21 further `response_shape="singleton"` mappings and the
  additive `security/ssh`, `security/multi_admin_verify` and
  `security/authentication/cluster/ldap` endpoints were adopted (no BREAKING footer).
- **Identifier table:** `_IDENTIFIER_FIELD_OVERRIDES`, see the `identifier_field` paragraph above.
  Inferring from the last placeholder of multi-parameter paths was rejected: it would add about 40
  unreviewed `identifier_field` lines.
- **`_removed_fields`:** `generate_toml_overlay` computes `(existing fields | existing
  _removed_fields) - current spec keys`, so hand-curated lists persist and an entry drops only
  when the field returns to the spec.
- **Cache:** no cached table's columns changed, so `SCHEMA_VERSION` is unchanged.
- **EMS filters:** `support/ems/filters` is handled by #932.

Issue: #933

### Multi-placeholder parent fill (Issue #955)

A child `TypeMapping` can now name one parent field per path placeholder, so ONTAP endpoints with
two or more placeholders are fetchable again.

- **Runtime:** `TypeMapping.parent_id_fields` in `src/pynetappfoundry/cache/field_mapping.py` is a
  tuple of parent fields, in placeholder order, and the last field of the dataclass. It is mutually
  exclusive with `parent_id_field`, and `__post_init__` checks its length against the placeholder
  count. `effective_parent_id_fields()` returns whichever is set.
  `build_parameterized_url` takes a `str` (fills the first placeholder, as before) or a tuple (fills
  all); each value is validated and percent-encoded there, once ([#1324](https://github.com/endavis/pynetappfoundry/issues/1324)). `src/pynetappfoundry/cache/fetchers.py`, `src/pynetappfoundry/cache/_collector_api.py` and
  `src/pynetappfoundry/data/backends.py` resolve every field, log `SKIP_PARENT` when one has no
  value, and group children by tuple key.
- **Generator rule (ONTAP only, two or more placeholders):** `resolve_multi_parent_link` in
  `tools/codegen/generators.py` takes the last placeholder segment L, requires a literal segment
  after it, and takes `segments[:S]` as the parent collection, where S is the start of the run of
  placeholders ending at L. The parent item path is the unique `schema_lookup` key with the same
  literals and placeholders as `segments[:L+1]`; its placeholder names become `parent_id_fields`,
  and each root must be a field of the parent model. `resolve_parent_fields` dispatches: multi
  first, then `resolve_parent_link` unchanged, so single-placeholder output is byte-identical.
  `is_fetchable_endpoint` accepts a tuple whose length equals the placeholder count.
- **Regenerated (10):** `application/applications/components/snapshots`,
  `name_services/unix_groups/users`, `protocols/cifs/local_groups/members`,
  `protocols/cifs/shares/acls`, `protocols/nfs/export_policies/rules/clients`,
  `protocols/s3/services/buckets/rules`, `protocols/s3/services/buckets/snapshots`,
  `protocols/san/lun_maps/reporting_nodes`, `security/roles/privileges` and `storage/qtrees/metrics`.
  They are live-only mappings (no `CachedClusterMetadata` field), so `SCHEMA_VERSION` is unchanged.
- **Still excluded:** endpoints whose last segment is a placeholder, and
  `/security/key-managers/{security_key_manager.uuid}/keys/{node.uuid}/key-ids`, whose parent
  collection is not a GET.
- **Guard:** `tests/unit/cache/test_mapping_fetch_url_resolvable.py` now expects the 10 registered
  with their parent and fields.

Issue: #955

## Drift check and generated header (#901)

- **Header:** `generate_model` and `generate_init` emit ``# Generated by `doit models_generate`
  (tools/codegen). Do not edit by hand.`` as the first line. Hand-written modules, including the
  excluded `/cluster` endpoint, carry none.
- **Check:** `doit models_generate_check` regenerates `ontap` and `dii` in place, fails on any
  modified, deleted, new or stale file under their generated paths, and restores them. It refuses
  to run on a dirty tree. CI runs it in the `generated-models` job; it is not part of `doit code_check`.

Issue: #901

### Bare `models_generate` scope (Issue #1384)

A bare `doit models_generate` also generated occm, writing path-derived packages that duplicated the
mapping names of the hand-written OCCM mappings (ADR-0027 D7). A bare run now generates only
`ontap`, `aiqum` and `dii`. `--api=occm` is explicit and exploratory: it writes under
`tmp/codegen/occm/` and does not refresh the mapping index.

### cvo list responses (Issue #1021)

Amendment to the Console pipeline. The Console agent docs type every `cvo` response body as one object, so the spec typed list responses wrongly.

- **A committed override list.** `tools/console_openapi/array_responses.toml` names the `cvo` GET operations whose success response is a JSON array, each with its evidence: `live` (confirmed against a live agent) or `swagger` (the agent swagger types it as an array). The builder wraps each listed operation's hoisted `ResponseBody` as `{type: array, items: {$ref: ...ResponseBody}}` and reads nothing else.
- **The swagger is a test-time cross-check, not a build input.** `docs/example-config/apis/occm/openapi3.json` is the `doit spec_convert` output of a file that `doit spec_fetch` overwrites from whichever agent it points at, and the lockfile records neither. Reading it at build time would make the spec depend on an input that `(ref, tool_version)` does not pin. `tests/unit/console_openapi/test_array_responses.py` instead checks the list against the committed spec and the swagger, so drift on either side fails `doit code_test`.
- **Scope.** 150 operations are wrapped. Three swagger arrays are left out because the docs give the operation no response body to wrap: `cvo_get_occm_api_aws_ha_metadata_key_pairs`, `cvo_get_occm_api_vsa_metadata_key_pairs` and `cvo_get_occm_api_replication_metadata_snapshot_labels_by_workingEnvironmentId_by_svmName_by_volumeName`. The `swagger` entries came from a v3.2.0 swagger. In #1033 they were probed read-only against the lab agent (4.12.0): each entry that returned an array is now `live`, and each remaining `swagger` entry carries a reason in the toml saying why the lab could not check it. The toml and the `_LIVE` pin in `tests/unit/console_openapi/test_array_responses.py` hold the entries.
- **Item models do not change.** `datamodel-code-generator` runs with its default `--openapi-scopes schemas`, so path response schemas never produce models; the item models keep their names. The list classes added on top of them are described in "List models for array responses (Issue #1032)".
- **Client codegen reads the shape from the spec.** A spec array makes the operation a list; a manifest `response = "list"` on it is a `CodegenError` (redundant) and so is `response = "object"` (contradiction). See [tools/console_openapi/README.md](../../tools/console_openapi/README.md).

Issue: #1021
Issue: #1033

### Console `dw` folder (Issue #1034)

Amendment to the Console pipeline. The `dw` ("Licenses and subscriptions", `/license/...`) folder joins `tenancy`, `tenancyv4` and `cvo`. See [tools/console_openapi/README.md](../../tools/console_openapi/README.md).

- **Base path `""`.** Every documented `dw` path already starts with `/license`, and the `dw/overview.adoc` curl example calls `https://api.bluexp.netapp.com/license/licenses`. A live read of `GET /license/account/{accountId}/subscriptions/preferred` at that path returned 200. The other `dw` paths are not verified live.
- **Token-usage wording.** The regex in `tools/console_openapi/parser/endpoint.py` now accepts `NetApp Console` as well as `BlueXP`. No existing operation's `x-token-type` changes (rebuilding `tenancy`, `tenancyv4` and `cvo` is byte-identical). The "Either a ... user token or service token" lines and the "service token with the following scopes" lines stay untagged, so `x-token-type` stays absent, which already means either token.
- **Nullable cells.** `dw` writes some type cells as `["null", "integer"]`, `["null", "string"]` or `["null", "boolean"]`. The parser reads them as the primitive with `TypeRef.nullable`, and the builder emits `{type: X, nullable: true}`. Any other bracketed cell still falls back to `object`.
- **Hoisted and loosened.** `dw` is in `_HOISTED_BODY_SERVICES`, so its bodies get named models (`dw.<file_stem>.Response200Body`). It is also in `_LOOSE_RESPONSE_SERVICES`, which changes nothing today because every `dw` response field is documented optional.
- **One array entry.** `GET /license/account/{accountId}/subscriptions/preferred` is documented as an object but returned a JSON array live (empty for the probed account), so `array_responses.toml` has a `[dw]` entry for it with evidence `live`. The item fields come from the docs and are not live-verified. The other `dw` GETs have no entry.
- **Regenerated artefacts.** The spec gains the `dw` operations and schemas and no existing path or schema changes; the lockfile gains `dw` in `services` and the new `endpoint_count`; `doit console_models` adds `src/pynetappfoundry/models/console/dw/` and changes no existing module.

Issue: #1034

### List models for array responses (Issue #1032)

Amendment to the Console pipeline. An array response had only its item model (`ResponseBody`); the JSON array body itself had no generated model. See [tools/console_openapi/README.md](../../tools/console_openapi/README.md).

- **A post-processing step.** `_generate_console_models` in `tools/doit/console_openapi_tasks.py` calls `tools/console_openapi/list_models.py` after `datamodel-codegen` and before ruff. For each operation whose success schema is `{type: array, items: {$ref}}` it appends a `RootModel[list[<item>]]` to the item's own module.
- **Naming.** The trailing `Body` of the item class becomes `List`: `ResponseList` next to `ResponseBody`, `Response200List` next to `Response200Body`. The module is the item's own, so no new files appear.
- **Spec-driven scope.** The step reads the spec, not `array_responses.toml`, so it covers every array the spec types: the `cvo` entries (`live` and `swagger` alike) and the one `dw` entry. A unit test pins the count against the committed spec.
- **Fails loudly.** The step raises `ListModelError` for a missing module, a missing item class, an existing list class, two operations on one module, or a module without a single-line `from pydantic import` line.
- **The client is unchanged.** Generated operations and the public wrappers keep returning `list[<item>]`; the list model is available but unused by the client.
- **Rejected: `--openapi-scopes schemas paths`.** Measured with `datamodel-codegen 0.91.0`, it put all 151 classes in the root `__init__.py` (2 lines grew to 1088) under path-derived names up to 118 characters. That `__init__.py` imports 151 modules up front: importing one `dw` module loaded 154 modules in 0.53 to 0.70 s, against 3 modules in about 0.07 s before.
- **Rejected: hoisting an array component in the builder.** It gave byte-identical model output but changed 151 spec paths, made client codegen resolve a `$ref` to detect a list, and needed two existing tests edited. Moving to it later would cause no model diff.

Issue: #1032

## AIQUM null fields (Issue #1102)

Real AIQUM instances return `null` for unset strings, booleans and nested objects, while the AIQUM spec carries no nullability markers (`nullable` and `x-nullable` are both absent), so generated `str = ""` and `bool = False` fields rejected live and cached records.

- **Base class.** Originally `AiqumModel(OntapModel)`, the base of every generated AIQUM class (amended in #1311: the validator now lives on `OntapModel`, see below). The `model_validator(mode="before")` drops `None` for declared fields whose default is not `None`, so the default or `default_factory` applies. It covers list items and direct `model_validate` calls.
- **Rejected: `T | None` on every field.** It would change the public field types and break consumers typed against `str` or `bool`.
- **Trade-off.** Null and empty read the same on AIQUM models (`contact` is `""` either way).
- **Scope.** AIQUM only at the time; widened by #1311 below. The AIQUM cache stores raw JSON, so no cache migration is needed. See [Cache Models](../development/cache-models.md).

Issue: #1102

## Renamed fields keep their API key as a validation alias (Issue #1316)

Codegen renames an API key that is a Python keyword, a Pydantic reserved name or starts with a digit (`type` to `type_`, `model` to `model_`, `95th_percentile` to `n95th_percentile`), and a hyphen becomes an underscore. Top-level and nested-object fields were filled through the mapping's API path, but list items were built straight from the API dictionary, so the key never reached the attribute: `share.acls[n].type_` stayed `""` and the real value sat in the item's extras.

- **Alias.** Each renamed field is emitted as `Field(default=..., validation_alias=AliasChoices("<api key>", "<attribute>"))`. The API key comes first, so raw API data wins over a stale attribute key; the attribute name still validates, so cache rows, snapshots and tests keep working. Every construction path (`item_model(**item)`, `model_validate`, nested objects) fills the field.
- **Validation alias, not `alias`.** mypy reads a plain `alias=` as the only `__init__` keyword and would reject `type_=` at every call site. A validation alias leaves the constructor signature, `model_dump` keys and attribute names unchanged.
- **Stored JSON keeps its keys.** `model_dump`, the cache's JSON columns and history snapshots still use the attribute name (`type_`), so `SCHEMA_VERSION` is not bumped and no migration is needed. Rows cached before the fix hold the real value as an extra key (`type`) beside `type_: ""`; the API key wins on read, so those rows read correctly without a refresh.
- **AIQUM.** The null-dropping validator resolves a validation alias when it drops `null` values.

Issue: #1316

## Null tolerance on every generated model (Issue #1311)

The ONTAP spec marks most mapped fields `nullable: true`, and DII returns null the same way, but only AIQUM models dropped nulls, so an explicit `null` raised a `ValidationError` on ONTAP and DII models. For a child mapping that error was swallowed and the parent's children vanished.

- **Shared base.** The null-dropping `model_validator(mode="before")` moved from `AiqumModel` to `OntapModel`, so every generated model (ONTAP, DII, AIQUM, nested sub-models and list items) maps `null` on a declared field to its default. `_MODEL_BASE_BY_API` is gone and codegen emits `OntapModel` everywhere. `AiqumModel` stays as an alias of `OntapModel` for existing imports.
- **Cheap.** The validator returns at once unless the input holds a `None`; the droppable keys are computed once per class. Measured on `OntapVolume`: 0.23 us per call without nulls, against 251 us for the whole `model_validate`.
- **DII objects.** An object schema without `properties` is typed `dict[str, Any]` (default `{}`) and an array of such objects `list[dict[str, Any]]`; they were `str = ""` and `list[str]`, so an expanded DII response failed validation. 410 DII fields and 466 DII list fields changed; no ONTAP or AIQUM field type changed.
- **Cache.** No column type changes: ONTAP models, the only ones behind generated cache tables, are byte-identical, and the DII and AIQUM caches store raw JSON. No migration.
- **Other bases.** Console models come from `datamodel-codegen` with `| None` fields; Digital Advisor models declare `| None = None`, which the validator leaves alone. OCCM has no committed models.
- **Trade-off.** As for AIQUM, null and empty read the same.

Issue: #1311

## Related Issues

- Issue #301: feat: field annotations, OpenAPI codegen, and SQL cache storage
- Issue #402: refactor: move ONTAP API models from cache/ to models/ package
- Issue #444: refactor: evaluate nested models to replace flat model pattern (see ADR-0011)
- Issue #601: bug(codegen): pipeline drops identifier_field and cache_strategy=realtime on regen
- Issue #603: bug(codegen): shared response schemas cause registry collisions; non-ONTAP support gaps
- Issue #697: feat: add BlueXP/Console SaaS docs to OpenAPI 3.1 parser
- Issue #699: feat: generate Pydantic models from Console OpenAPI spec
- Issue #733: feat: extend Console OpenAPI parser to cover agentsMgmt subservice (blocked: no published source)
- Issue #901: ci: add generator drift check and generated headers for ontap/dii models
- Issue #894: bug: codegen class-name collisions drop model registry mappings
- Issue #925: bug: codegen models ONTAP single-object responses as their first array property
- Issue #933: refactor: review full ONTAP regeneration under the #925 singleton rule
- Issue #934: bug: ONTAP item-endpoint mappings with no fetchable parent (snaplock litigations, file_security permissions)
- Issue #952: bug: generated ONTAP mappings with unfilled path placeholders are unfetchable
- Issue #932: refactor: codegen naming for support/ems/filters collection (deferred from #925)
- Issue #955: feat: multi-placeholder parent fill for ONTAP child mappings (follow-up from #952)
- Issue #956: bug: OntapExportPolicy model is rule-shaped with no id, so OntapExportRule cannot be wired as its child
- Issue #967: refactor: generate /cluster; computed values move to a hand-written model ([ADR-0024](0024-generated-models-carry-only-api-data-computed-values-live-in-separate-hand-written-models.md))
- Issue #1015: refactor: key Console spec operations by their full path from the host
- Issue #1009: feat: parse the Console agent (cvo/) API docs into the Console OpenAPI spec
- Issue #1018: fix: generated cvo response models reject live agent responses (docs over-mark fields as required)
- Issue #1027: feat: typed request/response models for generated tenancy Console ops
- Issue #1021: fix: generated cvo spec types every list response as a single object
- Issue #1034: feat: parse the Console dw (licenses and subscriptions) subservice (see "Console `dw` folder (Issue #1034)")
- Issue #1033: chore: confirm the swagger-sourced cvo array responses against a live agent
- Issue #1032: feat: generated list models for cvo array responses (see "List models for array responses (Issue #1032)")
- Issue #1102: fix: generated AiqumCluster model rejects null contact and location (see "AIQUM null fields (Issue #1102)")
- Issue #1366: chore: the upstream `NetAppDocs/console-automation` repository is no longer public, so the committed Console spec is frozen and is the source of truth; the scheduled `console-spec-check` workflow and its pinned-commit rebuild check are removed (see `tools/console_openapi/README.md`)
- Issue #1316: fix: fill renamed fields inside list items of generated models (see "Renamed fields keep their API key as a validation alias (Issue #1316)")
- Issue #1311: fix: accept null values in generated ONTAP and DII models (see "Null tolerance on every generated model (Issue #1311)")

## Related Documentation

- [ADR-0004: Declarative field mapping framework](0004-declarative-field-mapping-framework.md)
- [ADR-0007: URL-tree model registry](0007-url-tree-model-registry.md)
- [Cache Model Architecture](../development/cache-models.md)
- [Adding Backends](../development/adding-backends.md)
