---
title: "ADR-0011: Nested models to replace flat model pattern"
description: Replace flat Pydantic model field naming with nested models that mirror the ONTAP API's nested structure, moving flattening to a dedicated adapter at the cache boundary.
date: 2026-04-02
audience:
  - contributors
tags:
  - adr
---

# ADR-0011: Nested models to replace flat model pattern

## Status

Accepted, amended by [#1352](https://github.com/endavis/pynetappfoundry/issues/1352)

## Context

All Pydantic models use a flat field naming convention where nested API paths are encoded in the attribute name (e.g., `ip.address` → `ip_address`, `location.home_node.name` → `location_home_node_name`). This was originally driven by the cache storage layer (SQLite flat rows, ADR-0001/ADR-0009).

However, this design has caused systemic issues:

- **75 broken sub-model transforms** — `SubModel(**item)` fails because raw API dicts are nested but models expect flat keys. The `FieldMapping` translation layer handles top-level fields via `get_nested_value()` but was never extended to sub-objects.
- **User-hostile API** — users writing scripts must learn `iface.ip_address` instead of `iface.ip.address`, which doesn't match ONTAP API docs or responses.
- **Unnecessary complexity** — the `FieldMapping` translation layer, codegen flattening logic, and verbose field names (`location_broadcast_domain_name`) all exist solely to bridge the flat-nested gap.
- **Codegen constraints** — `datamodel-code-generator` output was rejected (ADR-0008) because it produces nested models. Custom flattening logic was built instead.

## Decision

Replace flat Pydantic models with **nested models that mirror the API structure**. Models will use nested sub-objects matching the ONTAP REST API response shape:

```python
# Before (flat)
class OntapSvmIpInterface(OntapModel):
    ip_address: str = ""
    ip_netmask: str = ""
    location_home_node_name: str = ""

# After (nested)
class OntapSvmIpInterface(OntapModel):
    class Ip(OntapModel):
        address: str = ""
        netmask: str = ""
    class Location(OntapModel):
        class HomeNode(OntapModel):
            name: str = ""
        home_node: HomeNode = HomeNode()
    ip: Ip = Ip()
    location: Location = Location()
```

Access becomes `iface.ip.address` — matching the API docs.

### Cache Serialization

The cache layer is the only consumer that needs flat representation. This will be handled by a flatten/nest adapter at the cache boundary:

- **Write**: nested model → flat dict for SQLite storage
- **Read**: flat dict from SQLite → nested model

This keeps the internal concern (storage format) separate from the public API (model structure).

### Sub-Model Transforms

With nested models, `SubModel(**item)` works directly because the raw API dict structure matches the model structure. The 75 broken transforms (issue #443) are fixed by the architecture change itself, not by individual patches.

### FieldMapping Impact

The `api_path` field on `FieldMapping` becomes simpler or unnecessary for most fields, since model attribute names match API paths directly. `FieldMapping` may still be needed for:

- `cache_strategy` annotations (cache/realtime/derived)
- `requires_explicit_fetch` flags
- Fields where API path differs from model path (edge cases)
- CLI field mapping (CLI output structure differs from REST API)

### Codegen Impact

The codegen tool (ADR-0008) can leverage `datamodel-code-generator` more directly for nested model generation. The custom flattening logic in `adapters.py` can be removed or simplified.

## Rationale

1. **Matches user mental model** — dot notation mirrors the API docs, reducing learning curve for script authors.
2. **Eliminates the transform bug class** — nested models make `SubModel(**item)` correct by construction. The 75 broken transforms and the need for `flatten_api_record` disappear.
3. **Simplifies codegen** — generating nested models from OpenAPI specs is the natural output; flattening was the custom part.
4. **Separates concerns** — cache serialization is an internal detail that shouldn't dictate the public model API.
5. **Reduces field name verbosity** — `iface.location.home_node.name` is self-documenting; `iface.location_home_node_name` is a learned convention.

### Alternatives Considered

- **Fix all 75 transforms with `flatten_api_record`** (issue #443): Patches the symptom without addressing the root cause. Adds more translation infrastructure instead of removing the need for it.
- **Keep flat models, improve codegen**: Still leaves the user-facing API mismatched from the ONTAP API and doesn't eliminate the transform bug class.

## Consequences

- All existing model consumers must migrate to nested access patterns
- Cache read/write layer needs flatten/nest adapters
- Codegen tool needs updates to produce nested models
- ADR-0004 (FieldMapping) may need amendments for simplified field mapping
- ADR-0008 (codegen) will be amended for nested model generation
- Issue #443 (fix 75 transforms) becomes unnecessary — superseded by this change

## Amendment ([#1352](https://github.com/endavis/pynetappfoundry/issues/1352), 2026-12): no flatten/nest adapter was built; sub-models are JSON columns

The "Cache Serialization" section, the "Cache read/write layer needs flatten/nest adapters" consequence and the "custom flattening logic in `adapters.py`" line describe an adapter that does not exist. The nested models were adopted, but the cache boundary works another way.

- **No adapter.** No function flattens a nested model into a flat dict for SQLite or nests one on read. `grep -rniE "flatten_api_record"` over `src/` and `tools/` finds nothing. The two helpers with similar names do other jobs: `_nest_kwargs` (`src/pynetappfoundry/cache/field_mapping.py`) turns dot-path API values into nested dicts when a model is built, and `_flatten_model_attrs` (`src/pynetappfoundry/cache/diff.py`) flattens attributes for the history diff.
- **Sub-models are JSON columns.** `_is_json_column` and `_python_type_to_sql` (`src/pynetappfoundry/cache/db_schema.py`) map any `list`, `dict` or nested `BaseModel` field to a `TEXT` column. `src/pynetappfoundry/cache/db.py` writes it with `model_dump_json` or `json.dumps` and reads it back through the model class. A nested value is one column holding JSON, not a set of flat columns. Schema v4 ([Cache System Reference](../reference/cache.md)) dropped the old flat column names for this layout.
- **Codegen.** `tools/codegen/adapters.py` `_flatten_schema` now builds a tree of dot-path fields with `sub_fields`, and `tools/codegen/generators.py` emits one nested `OntapModel` class per sub-object. `datamodel-code-generator` was not adopted for the cache pipeline (see [ADR-0008](0008-openapi-codegen-for-model-generation.md)).

What this means for the Decision: nested models and `iface.ip.address` access stand. The cache-boundary adapter stands only as the JSON-column storage above. SQL-level filters on a sub-field go through `json_extract`, not a flat column.

## Related Issues

- Issue #444: refactor: evaluate nested models to replace flat model pattern
- Issue #443: refactor: fix all sub-model transforms to use declarative field mapping (superseded)
- Issue #440: fix: HTML report bugs - missing data, title formatting, cloud section placement (catalyst)
- Issue #447: refactor: simplify or remove FieldMapping after nested model migration
- Issue #479: doc: refresh cache architecture documentation

## Related Documentation

- [Field Mapping Framework Developer Guide](../development/field-mapping.md)
- [Cache System Reference](../reference/cache.md) — Nested Models Pattern section
