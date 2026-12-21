"""APIWrapper substitutes already-encoded path values verbatim and guards raw ones (#1324)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from pynetappfoundry.clients.openapi import APIWrapper, PaginationConfig, ResponseValidationError
from pynetappfoundry.core.models import ValidationConfig

BASE = "https://api.example.test"


@pytest.fixture
def wrapper(tmp_path: Path) -> APIWrapper:
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "t", "version": "1"},
        "paths": {
            "/things/{id}": {
                "get": {
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "required": ["name"],
                                        "properties": {"name": {"type": "string"}},
                                    }
                                }
                            },
                        }
                    }
                }
            },
            "/things": {"get": {"responses": {"200": {"description": "ok"}}}},
        },
    }
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(spec))
    return APIWrapper(
        api_json_file=str(spec_file), base_url=BASE, base_api_path="/api", timeout=5.0
    )


def _response(payload: dict[str, object]) -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = payload
    return resp


def test_encoded_value_is_substituted_verbatim_once(wrapper: APIWrapper) -> None:
    with patch.object(wrapper.session, "request", return_value=_response({"name": "x"})) as sent:
        wrapper.call_endpoint("/things/{id}", "GET", path_params={"id": "a%2Fb%25"})
    assert sent.call_args.args[1] == f"{BASE}/api/things/a%2Fb%25"


def test_response_validation_still_uses_the_template(wrapper: APIWrapper) -> None:
    config = ValidationConfig(enabled=True, strict=True)
    with (
        patch.object(wrapper.session, "request", return_value=_response({})) as sent,
        pytest.raises(ResponseValidationError, match=r"GET /things/\{id\}"),
    ):
        wrapper.call_endpoint(
            "/things/{id}", "GET", path_params={"id": "a%2Fb"}, validation_config=config
        )
    assert sent.call_args.args[1] == f"{BASE}/api/things/a%2Fb"


@pytest.mark.parametrize("raw", ["", ".", "..", "a/b", "a?b", "a#b"])
def test_unencoded_value_is_rejected_before_any_request(wrapper: APIWrapper, raw: str) -> None:
    with (
        patch.object(wrapper.session, "request") as sent,
        pytest.raises(ValueError, match="percent-encode"),
    ):
        wrapper.call_endpoint("/things/{id}", "GET", path_params={"id": raw})
    sent.assert_not_called()


def test_next_link_is_requested_verbatim(wrapper: APIWrapper) -> None:
    href = "/api/things?start.uuid=a%2Fb%3Fc&max_records=1"
    pages = [
        _response({"records": [{"n": 1}], "_links": {"next": {"href": href}}}),
        _response({"records": [{"n": 2}]}),
    ]
    with patch.object(wrapper.session, "request", side_effect=pages) as sent:
        out = wrapper.get_all_records("/things", pagination_config=PaginationConfig(max_pages=5))
    assert [r["n"] for r in out["records"]] == [1, 2]
    assert sent.call_args_list[1].args[1] == f"{BASE}{href}"
