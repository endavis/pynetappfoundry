"""Recorded, scrubbed API responses parse with their mapping (#1354).

Hand-written fixtures come from the spec the generator reads, so they cannot catch a generator
mistake.  A file ``tests/fixtures/recorded/<api>/<MappingName>.json`` holds a real response
(scrubbed with ``tools/scripts/scrub_recording.py``); this test parses each one with the mapping
named by its file and fails on any validation error.  With no recordings it skips.  How to
record: ``tests/fixtures/recorded/README.md``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.cache.field_mapping import TypeMapping, parse_api_record, parse_api_response

_RECORDED = Path(__file__).resolve().parents[2] / "fixtures" / "recorded"


def _noop_log(record: dict[str, Any], expected: list[str], name: str, record_id: Any) -> None:
    """Missing fields are not validation errors; the parse itself is the check."""


def parse_recording(mapping: TypeMapping, response: Any) -> list[Any]:
    """Parse a whole response with ``mapping``; raises on a validation error."""
    if mapping.response_shape == "singleton":
        return [parse_api_record(mapping, response, "recorded")]
    return parse_api_response(mapping, response, "recorded", _noop_log)


def recordings(root: Path = _RECORDED) -> list[Path]:
    """Every recorded response under ``root``, sorted."""
    return sorted(root.glob("*/*.json"))


def _mapping_for(path: Path) -> TypeMapping:
    mapping = model_registry.mappings.get(path.stem)
    if mapping is None:
        raise AssertionError(f"{path}: no registered mapping named {path.stem!r}")
    assert mapping.api_type == path.parent.name, (
        f"{path}: mapping {mapping.name} is api_type {mapping.api_type!r}, not {path.parent.name!r}"
    )
    return mapping


def test_recorded_responses_parse_with_their_mapping() -> None:
    files = recordings()
    if not files:
        pytest.skip("no recorded responses committed yet (see tests/fixtures/recorded/README.md)")
    for path in files:
        mapping = _mapping_for(path)
        response = json.loads(path.read_text(encoding="utf-8"))
        parse_recording(mapping, response)


# --- the harness itself, on a synthetic response (not a recording) -------------------------


def _synthetic_users() -> list[dict[str, Any]]:
    """SYNTHETIC: invented to exercise the harness, not recorded from any system."""
    return [
        {
            "id": "u-1",
            "name": "name-0001",
            "email": "user0001@example.invalid",
            "applicationRoles": [],
        },
        {
            "id": "u-2",
            "name": "name-0002",
            "email": "user0002@example.invalid",
            "applicationRoles": [{"role": "r", "application": "a"}],
        },
    ]


def test_harness_parses_a_synthetic_envelope() -> None:
    mapping = model_registry.mappings["DiiUsersresponse"]
    parsed = parse_recording(mapping, {"users": _synthetic_users()})
    assert [p.id for p in parsed] == ["u-1", "u-2"]


def test_harness_fails_on_a_validation_error() -> None:
    mapping = model_registry.mappings["DiiUsersresponse"]
    bad = _synthetic_users()
    bad[0]["id"] = ["not", "a", "string"]
    with pytest.raises(ValidationError):
        parse_recording(mapping, {"users": bad})


def test_harness_finds_and_validates_files(tmp_path: Path) -> None:
    (tmp_path / "dii").mkdir()
    good = tmp_path / "dii" / "DiiUsersresponse.json"
    good.write_text(json.dumps({"users": _synthetic_users()}), encoding="utf-8")
    assert recordings(tmp_path) == [good]
    assert _mapping_for(good).name == "DiiUsersresponse"
    wrong_api = tmp_path / "ontap" / "DiiUsersresponse.json"
    wrong_api.parent.mkdir()
    wrong_api.write_text("[]", encoding="utf-8")
    with pytest.raises(AssertionError, match="api_type"):
        _mapping_for(wrong_api)
    unknown = tmp_path / "dii" / "NoSuchMapping.json"
    unknown.write_text("[]", encoding="utf-8")
    with pytest.raises(AssertionError, match="no registered mapping"):
        _mapping_for(unknown)
