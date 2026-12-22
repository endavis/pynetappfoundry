"""Pagination links and redirects never leave the origin of ``base_url``."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from pynetappfoundry.clients.openapi import (
    APIWrapper,
    CrossOriginError,
    PaginationConfig,
    _is_same_origin,
)

BASE = "https://cluster.local"
SECRET = "Basic SECRET"
API_KEY = {"X-Api-Key": "KEYSECRET"}


@pytest.fixture
def wrapper(tmp_path: Path) -> APIWrapper:
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "t", "version": "1"},
        "paths": {"/vols": {"get": {"responses": {"200": {"description": "ok"}}}}},
    }
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(spec))
    return APIWrapper(
        api_json_file=str(spec_file),
        base_url=BASE,
        base_api_path="/api",
        auth_header={"authorization": SECRET, **API_KEY},
    )


def _resp(
    status: int = 200, payload: dict[str, object] | None = None, location: str | None = None
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = payload or {}
    resp.headers = {"Location": location} if location else {}
    return resp


def _page(next_href: str | None) -> MagicMock:
    payload: dict[str, object] = {"records": [{"n": 1}]}
    if next_href:
        payload["_links"] = {"next": {"href": next_href}}
    return _resp(payload=payload)


@pytest.mark.parametrize(
    "href",
    [
        "https://other-host.invalid/api/x",
        "http://cluster.local/api/x",
        "https://cluster.local:8443/api/x",
        "https://cluster.local.evil.invalid/api/x",
        "@evil.invalid/x",
    ],
)
def test_foreign_next_link_is_refused(
    wrapper: APIWrapper, monkeypatch: pytest.MonkeyPatch, href: str
) -> None:
    sent = MagicMock(side_effect=[_page(href), _page(None)])
    monkeypatch.setattr(wrapper.session, "request", sent)
    with pytest.raises(CrossOriginError):
        wrapper.get_all_records("/vols", pagination_config=PaginationConfig())
    assert sent.call_count == 1


@pytest.mark.parametrize(
    "href",
    [
        "/api/vols?c=2",
        "https://cluster.local/api/vols?c=2",
        "https://CLUSTER.local:443/api/vols?c=2",
    ],
)
def test_same_origin_next_link_is_followed(
    wrapper: APIWrapper, monkeypatch: pytest.MonkeyPatch, href: str
) -> None:
    sent = MagicMock(side_effect=[_page(href), _page(None)])
    monkeypatch.setattr(wrapper.session, "request", sent)
    result = wrapper.get_all_records("/vols", pagination_config=PaginationConfig())
    assert len(result["records"]) == 2
    assert sent.call_args_list[1].args[1].endswith("/api/vols?c=2")


def test_cross_origin_redirect_is_refused_and_never_sent(
    wrapper: APIWrapper, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = MagicMock(return_value=_resp(307, location="https://other-host.invalid/x"))
    monkeypatch.setattr(wrapper.session, "request", sent)
    with pytest.raises(CrossOriginError):
        wrapper.call_endpoint("/vols", "GET")
    assert sent.call_count == 1
    assert sent.call_args.kwargs["allow_redirects"] is False


def test_same_origin_redirect_is_followed_with_headers(
    wrapper: APIWrapper, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = MagicMock(side_effect=[_resp(302, location="/api/moved"), _resp(payload={"ok": True})])
    monkeypatch.setattr(wrapper.session, "request", sent)
    wrapper.call_endpoint("/vols", "GET")
    assert sent.call_args.args[1] == f"{BASE}/api/moved"


def test_redirect_loop_is_bounded(wrapper: APIWrapper, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        wrapper.session, "request", MagicMock(return_value=_resp(302, location="/api/vols"))
    )
    with pytest.raises(requests.TooManyRedirects):
        wrapper.call_endpoint("/vols", "GET")


def test_real_session_does_not_resend_custom_header_to_other_host(
    wrapper: APIWrapper,
) -> None:
    """Through a real Session with a stub adapter, nothing reaches the other host."""
    seen: list[tuple[str, dict[str, str]]] = []

    class Stub(requests.adapters.BaseAdapter):
        def send(self, request, **kwargs):  # type: ignore[override,no-untyped-def]
            seen.append((request.url or "", dict(request.headers)))
            resp = requests.Response()
            resp.status_code = 302
            resp.headers["Location"] = "https://other-host.invalid/x"
            resp.url = request.url or ""
            resp.request = request
            return resp

        def close(self) -> None:
            pass

    wrapper.session.mount("https://", Stub())
    with pytest.raises(CrossOriginError):
        wrapper.call_endpoint("/vols", "GET")
    assert [u for u, _ in seen if "other-host" in u] == []


def test_is_same_origin_rejects_malformed_port() -> None:
    assert not _is_same_origin("https://cluster.local:abc/x", BASE)
    assert not _is_same_origin("/relative", BASE)
