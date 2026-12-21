"""Mutation item ids are validated and percent-encoded once, on the wire (#1324)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from pydantic import BaseModel

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.cache.field_mapping import FieldMapping, TypeMapping
from pynetappfoundry.clients.openapi import APIWrapper
from pynetappfoundry.query.mutation import Mutation

BASE = "https://api.example.test"

_BODY = {
    "content": {
        "application/json": {
            "schema": {
                "type": "object",
                "properties": {"state": {"type": "string", "enum": ["online", "offline"]}},
                "additionalProperties": False,
            }
        }
    }
}
_OK = {"200": {"description": "ok"}}


class PathVolume(BaseModel):
    """ONTAP-style model."""

    name: str = ""
    state: str = ""


class PathAnnotation(BaseModel):
    """DII-style model."""

    name: str = ""
    state: str = ""


def _fields() -> tuple[FieldMapping, ...]:
    return (
        FieldMapping(cache_attr="name", api_path="name"),
        FieldMapping(cache_attr="state", api_path="state"),
    )


def _wrapper(tmp_path: Path, paths: dict[str, Any], base_api_path: str) -> APIWrapper:
    spec = {"openapi": "3.0.0", "info": {"title": "t", "version": "1"}, "paths": paths}
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(spec))
    return APIWrapper(
        api_json_file=str(spec_file),
        base_url=BASE,
        base_api_path=base_api_path,
        timeout=5.0,
    )


def _ok_response() -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {}
    return resp


@pytest.fixture
def _mappings() -> Iterator[None]:
    model_registry.register_mapping(
        "PathVolume",
        TypeMapping(
            name="PathVolumeMut",
            model_class=PathVolume,
            api_endpoint="/storage/volumes?fields=*",
            fields=_fields(),
            id_field="name",
        ),
    )
    model_registry.register_mapping(
        "PathAnnotation",
        TypeMapping(
            name="PathAnnotationMut",
            model_class=PathAnnotation,
            api_endpoint="/assets/annotations",
            api_type="dii",
            fields=_fields(),
            id_field="name",
        ),
    )
    yield
    model_registry._mappings.pop("PathVolume", None)
    model_registry._mappings.pop("PathAnnotation", None)


@pytest.fixture
def ontap(tmp_path: Path, _mappings: None) -> tuple[Mutation, APIWrapper]:
    wrapper = _wrapper(
        tmp_path,
        {
            "/storage/volumes/{uuid}": {
                "patch": {"requestBody": _BODY, "responses": _OK},
                "delete": {"responses": _OK},
            }
        },
        "/api",
    )
    return Mutation(PathVolume, wrapper), wrapper


@pytest.fixture
def dii(tmp_path: Path, _mappings: None) -> tuple[Mutation, APIWrapper]:
    wrapper = _wrapper(
        tmp_path,
        {
            "/assets/annotations/{id}": {
                "patch": {"requestBody": _BODY, "responses": _OK},
                "delete": {"responses": _OK},
            }
        },
        "/rest/v1",
    )
    wrapper.read_write = True  # type: ignore[attr-defined]
    return Mutation(PathAnnotation, wrapper), wrapper


def _sent_url(request: MagicMock) -> str:
    return str(request.call_args.args[1])


class TestRejectedIds:
    @pytest.mark.parametrize("bad", ["", ".", ".."])
    @pytest.mark.parametrize("kind", ["ontap", "dii"])
    def test_update_and_delete_raise_without_a_request(
        self, kind: str, bad: str, request: pytest.FixtureRequest
    ) -> None:
        mutation, wrapper = request.getfixturevalue(kind)
        with patch.object(wrapper.session, "request") as sent:
            with pytest.raises(ValueError, match="item id"):
                mutation.update(bad, state="online")
            with pytest.raises(ValueError, match="item id"):
                mutation.delete(bad)
        sent.assert_not_called()


class TestWireUrl:
    def test_ontap_update_encodes_once(self, ontap: tuple[Mutation, APIWrapper]) -> None:
        mutation, wrapper = ontap
        with patch.object(wrapper.session, "request", return_value=_ok_response()) as sent:
            mutation.update("a/b?c#d%", state="online")
        assert sent.call_args.args[0] == "PATCH"
        assert _sent_url(sent) == f"{BASE}/api/storage/volumes/a%2Fb%3Fc%23d%25"

    def test_ontap_delete_colon_id(self, ontap: tuple[Mutation, APIWrapper]) -> None:
        mutation, wrapper = ontap
        with patch.object(wrapper.session, "request", return_value=_ok_response()) as sent:
            mutation.delete("a:b")
        assert sent.call_args.args[0] == "DELETE"
        assert _sent_url(sent) == f"{BASE}/api/storage/volumes/a%3Ab"

    def test_ontap_already_percent_text_is_encoded_exactly_once(
        self, ontap: tuple[Mutation, APIWrapper]
    ) -> None:
        mutation, wrapper = ontap
        with patch.object(wrapper.session, "request", return_value=_ok_response()) as sent:
            mutation.delete("100%25")
        assert _sent_url(sent) == f"{BASE}/api/storage/volumes/100%2525"

    def test_ontap_body_validation_runs_for_the_item_template(
        self, ontap: tuple[Mutation, APIWrapper]
    ) -> None:
        mutation, wrapper = ontap
        with (
            patch.object(wrapper.session, "request", return_value=_ok_response()) as sent,
            pytest.raises(ValueError, match="body validation"),
        ):
            mutation.update("uuid-1", state="bogus")
        sent.assert_not_called()

    def test_ontap_without_item_template_uses_literal_encoded_path(
        self, tmp_path: Path, _mappings: None
    ) -> None:
        wrapper = _wrapper(tmp_path, {"/storage/volumes": {"get": {"responses": _OK}}}, "/api")
        with patch.object(wrapper.session, "request", return_value=_ok_response()) as sent:
            Mutation(PathVolume, wrapper).delete("a/b?c")
        assert _sent_url(sent) == f"{BASE}/api/storage/volumes/a%2Fb%3Fc"

    def test_dii_update_encodes_once(self, dii: tuple[Mutation, APIWrapper]) -> None:
        mutation, wrapper = dii
        with patch.object(wrapper.session, "request", return_value=_ok_response()) as sent:
            mutation.update("a/b?c%", state="online")
        assert sent.call_args.args[0] == "PATCH"
        assert _sent_url(sent) == f"{BASE}/rest/v1/assets/annotations/a%2Fb%3Fc%25"

    def test_dii_delete_colon_id(self, dii: tuple[Mutation, APIWrapper]) -> None:
        mutation, wrapper = dii
        with patch.object(wrapper.session, "request", return_value=_ok_response()) as sent:
            mutation.delete("a:b")
        assert _sent_url(sent) == f"{BASE}/rest/v1/assets/annotations/a%3Ab"

    def test_dii_call_still_encodes_once(self, dii: tuple[Mutation, APIWrapper]) -> None:
        mutation, wrapper = dii
        with patch.object(wrapper.session, "request", return_value=_ok_response()) as sent:
            mutation.call("DELETE", "/assets/annotations/{id}", path_params={"id": "a/b"})
        assert _sent_url(sent) == f"{BASE}/rest/v1/assets/annotations/a%2Fb"

    def test_dii_call_rejects_dot_segment(self, dii: tuple[Mutation, APIWrapper]) -> None:
        mutation, wrapper = dii
        with (
            patch.object(wrapper.session, "request") as sent,
            pytest.raises(ValueError, match="must not be"),
        ):
            mutation.call("DELETE", "/assets/annotations/{id}", path_params={"id": ".."})
        sent.assert_not_called()
