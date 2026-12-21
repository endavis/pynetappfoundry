"""Parent values that fill child paths are validated and encoded once (#1324)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from pydantic import BaseModel

from pynetappfoundry.cache.collector import MetadataCollector
from pynetappfoundry.cache.fetchers import _fetch_parameterized, iter_parent_urls
from pynetappfoundry.cache.field_mapping import FieldMapping, TypeMapping
from pynetappfoundry.clients.openapi import APIWrapper

BASE = "https://api.example.test"


class _Parent(BaseModel):
    name: str = ""
    uuid: str = ""


class _Child(BaseModel):
    name: str = ""


_SINGLE = TypeMapping(
    name="PathChild",
    model_class=_Child,
    api_endpoint="/protocols/cifs/shares/{share.name}/acls?fields=*",
    fields=(FieldMapping(cache_attr="name", api_path="name"),),
    parent_mapping="Parent",
    parent_id_field="name",
)
_DOUBLE = TypeMapping(
    name="PathChild2",
    model_class=_Child,
    api_endpoint="/svms/{svm.uuid}/groups/{group.name}/users?fields=*",
    fields=(FieldMapping(cache_attr="name", api_path="name"),),
    parent_mapping="Parent",
    parent_id_fields=("uuid", "name"),
)


@pytest.fixture
def wrapper(tmp_path: Path) -> APIWrapper:
    spec = {"openapi": "3.0.0", "info": {"title": "t", "version": "1"}, "paths": {}}
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(spec))
    return APIWrapper(
        api_json_file=str(spec_file), base_url=BASE, base_api_path="/api", timeout=5.0
    )


def _response() -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"records": [{"name": "r1"}], "num_records": 1}
    return resp


class TestBuildParameterizedUrl:
    def test_str_form_encodes_value(self) -> None:
        url = _SINGLE.build_parameterized_url("a/b?c#d%")
        assert url == "/protocols/cifs/shares/a%2Fb%3Fc%23d%25/acls?fields=*"

    def test_colon_value(self) -> None:
        assert _SINGLE.build_parameterized_url("a:b").startswith("/protocols/cifs/shares/a%3Ab/")

    def test_tuple_form_encodes_each_value(self) -> None:
        url = _DOUBLE.build_parameterized_url(("u/1", "g?x"))
        assert url == "/svms/u%2F1/groups/g%3Fx/users?fields=*"

    @pytest.mark.parametrize("bad", ["", ".", ".."])
    def test_unusable_value_raises(self, bad: str) -> None:
        with pytest.raises(ValueError, match="must not be"):
            _SINGLE.build_parameterized_url(bad)
        with pytest.raises(ValueError, match="must not be"):
            _DOUBLE.build_parameterized_url(("ok", bad))


class TestIterParentUrls:
    def test_unusable_parent_value_raises(self) -> None:
        parents = [_Parent(name="ok/1"), _Parent(name="..")]
        urls = iter_parent_urls(_SINGLE, parents, "T")
        assert next(urls)[1] == "/protocols/cifs/shares/ok%2F1/acls?fields=*"
        with pytest.raises(ValueError, match="must not be"):
            next(urls)


class TestWireUrl:
    def test_fetchers_child_path(self, wrapper: APIWrapper) -> None:
        with patch.object(wrapper.session, "request", return_value=_response()) as sent:
            out = _fetch_parameterized(_SINGLE, [_Parent(name="my share/x?y")], wrapper, "T")  # type: ignore[arg-type]
        assert [c.name for c in out] == ["r1"]  # type: ignore[attr-defined]
        assert sent.call_args.args[1] == (
            f"{BASE}/api/protocols/cifs/shares/my%20share%2Fx%3Fy/acls?fields=*"
        )

    def test_fetchers_bad_parent_raises_and_sends_no_request(self, wrapper: APIWrapper) -> None:
        with (
            patch.object(wrapper.session, "request", return_value=_response()) as sent,
            pytest.raises(ValueError, match="must not be"),
        ):
            _fetch_parameterized(_SINGLE, [_Parent(name="..")], wrapper, "T")  # type: ignore[arg-type]
        sent.assert_not_called()

    def test_collector_child_path(self, wrapper: APIWrapper) -> None:
        collector = MetadataCollector(api_client=wrapper, cli_client=None)  # type: ignore[arg-type]
        with patch.object(wrapper.session, "request", return_value=_response()) as sent:
            out = collector._collect_parameterized(_SINGLE, [_Parent(name="a/b?c:d")])
        assert len(out) == 1
        assert sent.call_args.args[1] == (
            f"{BASE}/api/protocols/cifs/shares/a%2Fb%3Fc%3Ad/acls?fields=*"
        )

    def test_collector_bad_parent_raises(self, wrapper: APIWrapper) -> None:
        collector = MetadataCollector(api_client=wrapper, cli_client=None)  # type: ignore[arg-type]
        parents: list[Any] = [_Parent(name="ok"), _Parent(name="..")]
        with (
            patch.object(wrapper.session, "request", return_value=_response()) as sent,
            pytest.raises(ValueError, match="must not be"),
        ):
            collector._collect_parameterized(_SINGLE, parents)
        assert sent.call_count == 1
