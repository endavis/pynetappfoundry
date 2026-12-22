"""Every registered mapping agrees with its committed OpenAPI specification (#1310).

``doit models_generate_check`` cannot catch a wrong rule: the generator reproduces
its own mistake.  This test reads the spec's 200 response for each mapping's
endpoint, independently of the generator's detection, and checks that the
mapping's ``response_shape`` and ``records_path`` fit it:

- ``singleton``: the response is one object, not an array.
- ``envelope`` with ``records_path=""``: the response is a bare array.
- ``envelope`` with a path: the path names an array property of the response.

It also checks the identifier (#1354): each part of ``identifier_field`` must resolve, through the
mapping's own field declarations, to a property of the spec's record schema.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.cache.field_mapping import TypeMapping

_APIS_DIR = Path(__file__).resolve().parents[3] / "docs" / "example-config" / "apis"

# Endpoint prefix the mapping carries that the spec's paths do not (spec servers base).
_PATH_PREFIX: dict[str, str] = {"occm": "/occm/api"}

# Mappings the spec cannot verify.  A name here must still be unverifiable; the stale
# test fails once a spec or endpoint makes it checkable, so the entry gets removed.
_UNVERIFIABLE: dict[str, str] = {
    "CloudMetadata": "hand-written mapping with an empty api_endpoint",
    "OntapSvmWebService": "private CLI passthrough path; not in the public ONTAP spec",
    "ClusterTraits": "response_shape='computed': no endpoint to check",
    "DigitalAdvisorCluster": "no committed Digital Advisor OpenAPI spec",
    "DigitalAdvisorSystem": "no committed Digital Advisor OpenAPI spec",
    "DigitalAdvisorVolume": "no committed Digital Advisor OpenAPI spec",
}

_SPECS: dict[str, dict[str, Any]] = {}


def _spec(api_type: str) -> dict[str, Any] | None:
    if api_type not in _SPECS:
        path = _APIS_DIR / api_type / "openapi3.json"
        if not path.is_file():
            return None
        _SPECS[api_type] = json.loads(path.read_text(encoding="utf-8"))
    return _SPECS[api_type]


def _resolve(spec: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """Follow a ``$ref`` chain; return ``{}`` for a dangling reference."""
    seen = 0
    while "$ref" in schema and seen < 20:
        node: Any = spec
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node.get(part, {}) if isinstance(node, dict) else {}
        schema = node if isinstance(node, dict) else {}
        seen += 1
    return schema


def _response_schema(spec: dict[str, Any], path: str) -> dict[str, Any] | None:
    for candidate in (path, path.rstrip("/"), path + "/"):
        op = spec.get("paths", {}).get(candidate, {}).get("get")
        if op:
            break
    else:
        return None
    content = op.get("responses", {}).get("200", {}).get("content", {})
    media = content.get("application/json", content.get("application/hal+json", {}))
    return _resolve(spec, media.get("schema", {}))


def _property_at(
    spec: dict[str, Any], schema: dict[str, Any], dotted: str
) -> dict[str, Any] | None:
    node = schema
    for part in (p for p in dotted.split(".") if p):
        prop = node.get("properties", {}).get(part)
        if prop is None:
            return None
        node = _resolve(spec, prop)
    return node


def check_mapping(mapping: TypeMapping) -> str | None:
    """Return why ``mapping`` disagrees with (or cannot be checked against) its spec."""
    if mapping.response_shape == "computed":
        return "computed: no endpoint"
    spec = _spec(mapping.api_type)
    if spec is None:
        return f"no committed spec for api_type {mapping.api_type!r}"
    endpoint = mapping.api_endpoint.split("?", 1)[0]
    if not endpoint:
        return "empty api_endpoint"
    endpoint = endpoint.removeprefix(_PATH_PREFIX.get(mapping.api_type, ""))
    schema = _response_schema(spec, endpoint)
    if schema is None:
        return f"endpoint {endpoint!r} has no GET in the spec"
    if mapping.response_shape == "singleton":
        if schema.get("type") == "array":
            return "singleton mapping but the spec response is an array"
        return None
    if mapping.records_path == "":
        if schema.get("type") != "array":
            return "records_path='' but the spec response is not a bare array"
        return None
    target = _property_at(spec, schema, mapping.records_path)
    if target is None or target.get("type") != "array":
        keys = sorted(schema.get("properties", {}))[:6]
        return (
            f"envelope records_path={mapping.records_path!r} is not an array property "
            f"of the spec response (properties: {keys}); the runtime returns []"
        )
    return None


def _record_schema(mapping: TypeMapping) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Return ``(spec, record schema)`` for ``mapping``, or ``None`` when it cannot be found."""
    spec = _spec(mapping.api_type)
    if spec is None or mapping.response_shape == "computed":
        return None
    endpoint = mapping.api_endpoint.split("?", 1)[0]
    endpoint = endpoint.removeprefix(_PATH_PREFIX.get(mapping.api_type, ""))
    schema = _response_schema(spec, endpoint) if endpoint else None
    if schema is None:
        return None
    if mapping.response_shape == "envelope" and mapping.records_path:
        schema = _property_at(spec, schema, mapping.records_path) or {}
    if schema.get("type") == "array":
        schema = _resolve(spec, schema.get("items", {}))
    return spec, schema


def check_identifier(mapping: TypeMapping) -> str | None:
    """Return why ``mapping.identifier_field`` is not a property of the spec's record.

    The identifier is a model attribute; its response property is the ``api_path`` of the
    field mapping with that ``cache_attr`` (the attribute itself when none is declared).
    Returns ``None`` when there is no identifier, or the spec cannot be read.
    """
    declared = mapping.identifier_field
    if declared is None:
        return None
    found = _record_schema(mapping)
    if found is None:
        return None
    spec, record = found
    by_attr = {f.cache_attr: f for f in mapping.fields}
    parts = [declared] if isinstance(declared, str) else list(declared)
    for part in parts:
        field = by_attr.get(part)
        api_path = (field.api_path if field is not None else None) or part
        if _property_at(spec, record, api_path) is None:
            props = sorted(record.get("properties", {}))[:8]
            return (
                f"identifier {part!r} (response property {api_path!r}) is not in the spec "
                f"record (properties: {props})"
            )
    return None


def _all_mappings() -> dict[str, TypeMapping]:
    return model_registry.mappings


def test_registry_covers_every_api() -> None:
    api_types = {m.api_type for m in _all_mappings().values()}
    assert {"ontap", "aiqum", "dii", "occm"} <= api_types


def test_every_mapping_agrees_with_its_spec() -> None:
    mismatches = {
        name: reason
        for name, m in _all_mappings().items()
        if name not in _UNVERIFIABLE and (reason := check_mapping(m)) is not None
    }
    assert mismatches == {}


def test_every_identifier_is_a_spec_property() -> None:
    """``get(id=...)`` filters on the identifier: a name the record lacks never matches."""
    mismatches = {
        name: reason
        for name, m in _all_mappings().items()
        if name not in _UNVERIFIABLE and (reason := check_identifier(m)) is not None
    }
    assert mismatches == {}


def test_identifier_check_covers_every_api() -> None:
    """Each API with a spec has mappings whose identifier was actually checked."""
    checked: set[str] = set()
    for name, m in _all_mappings().items():
        if name not in _UNVERIFIABLE and m.identifier_field is not None:
            assert _record_schema(m) is not None, name
            checked.add(m.api_type)
    assert {"ontap", "aiqum", "dii", "occm"} <= checked


def test_identifier_check_flags_a_name_the_record_lacks() -> None:
    mapping = _all_mappings()["DiiUsersresponse"]
    assert check_identifier(mapping) is None
    broken = TypeMapping(
        name=mapping.name,
        model_class=mapping.model_class,
        api_endpoint=mapping.api_endpoint,
        api_type="dii",
        records_path=mapping.records_path,
        identifier_field="userId",
        fields=mapping.fields,
    )
    reason = check_identifier(broken)
    assert reason is not None
    assert "userId" in reason


def test_unverifiable_allow_list_is_not_stale() -> None:
    mappings = _all_mappings()
    stale = [
        name
        for name in _UNVERIFIABLE
        if name not in mappings or check_mapping(mappings[name]) is None
    ]
    assert stale == []


def test_dii_count_endpoint_is_a_checked_singleton() -> None:
    """The spec's ``{value: int}`` response is no envelope: the mapping must be a singleton."""
    mapping = _all_mappings()["DiiAssetsStoragesCount"]
    assert mapping.response_shape == "singleton"
    assert check_mapping(mapping) is None
    broken = TypeMapping(
        name=mapping.name,
        model_class=mapping.model_class,
        api_endpoint=mapping.api_endpoint,
        api_type="dii",
        fields=mapping.fields,
    )
    reason = check_mapping(broken)
    assert reason is not None
    assert "records" in reason


@pytest.mark.parametrize("api_type", ["ontap", "aiqum", "dii", "occm"])
def test_spec_is_committed(api_type: str) -> None:
    assert _spec(api_type) is not None
