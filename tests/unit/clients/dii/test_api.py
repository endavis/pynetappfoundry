"""Tests for DIIAPIClient.get_all_pages offset/limit pagination."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests

from pynetappfoundry.clients.dii import api as dii_api
from pynetappfoundry.clients.dii.api import (
    DII_PAGE_SIZE,
    DIIAPIClient,
    extract_envelope_records,
)
from pynetappfoundry.clients.openapi import PaginationLimitError

PATH = "/assets/storages"


def _make_client(
    query_names: list[str] | None = None,
    responses: list[Any] | None = None,
) -> DIIAPIClient:
    """Build a client without __init__, with a stubbed spec lookup and endpoint."""
    client = DIIAPIClient.__new__(DIIAPIClient)
    names = ["limit", "offset"] if query_names is None else query_names
    client._extract_parameters = MagicMock(  # type: ignore[method-assign]
        return_value=([], [{"name": n, "in": "query"} for n in names])
    )
    client.call_endpoint = MagicMock(side_effect=responses or [])  # type: ignore[method-assign]
    return client


def _page(start: int, count: int) -> list[dict[str, int]]:
    return [{"id": i} for i in range(start, start + count)]


def _envelope(
    key: str, start: int, n: int, total: int, *, total_key: str = "count"
) -> dict[str, Any]:
    return {"offset": start, "limit": DII_PAGE_SIZE, total_key: total, key: _page(start, n)}


def _sent(client: DIIAPIClient) -> list[dict[str, Any]]:
    mock: MagicMock = client.call_endpoint  # type: ignore[assignment]
    return [c.kwargs["query_params"] for c in mock.call_args_list]


class TestGetAllPages:
    def test_multi_page_concatenation(self) -> None:
        n = DII_PAGE_SIZE
        client = _make_client(responses=[_page(0, n), _page(n, n), _page(2 * n, 5), []])

        result = client.get_all_pages(PATH, {"vendor": "x"})

        assert [r["id"] for r in result] == list(range(2 * n + 5))
        sent = _sent(client)
        assert [p["offset"] for p in sent] == [0, n, 2 * n, 2 * n + 5]
        assert all(p["limit"] == n and p["vendor"] == "x" for p in sent)

    def test_short_page_does_not_stop(self) -> None:
        client = _make_client(responses=[_page(0, DII_PAGE_SIZE), _page(DII_PAGE_SIZE, 1), []])

        result = client.get_all_pages(PATH)

        assert len(result) == DII_PAGE_SIZE + 1
        assert [p["offset"] for p in _sent(client)] == [0, DII_PAGE_SIZE, DII_PAGE_SIZE + 1]

    def test_clamped_page_size_is_followed_to_the_end(self) -> None:
        pages = [_page(i, 100) for i in range(0, 300, 100)]
        client = _make_client(responses=[*pages, _page(300, 40), []])

        result = client.get_all_pages(PATH)

        assert [r["id"] for r in result] == list(range(340))
        sent = _sent(client)
        assert [p["offset"] for p in sent] == [0, 100, 200, 300, 340]
        assert all(p["limit"] == DII_PAGE_SIZE for p in sent)

    def test_service_ignoring_offset_raises(self) -> None:
        client = _make_client(responses=[_page(0, 10), _page(0, 10)])

        with pytest.raises(PaginationLimitError, match="ignore offset") as exc_info:
            client.get_all_pages(PATH)

        assert exc_info.value.records_fetched == 10

    def test_repeat_after_progress_raises(self) -> None:
        client = _make_client(responses=[_page(0, 10), _page(10, 10), _page(10, 10)])

        with pytest.raises(PaginationLimitError, match="ignore offset") as exc_info:
            client.get_all_pages(PATH)

        assert exc_info.value.records_fetched == 20

    def test_last_page_exactly_full_needs_empty_followup(self) -> None:
        client = _make_client(responses=[_page(0, DII_PAGE_SIZE), []])

        assert len(client.get_all_pages(PATH)) == DII_PAGE_SIZE
        assert len(_sent(client)) == 2

    def test_result_smaller_than_a_page_takes_two_requests(self) -> None:
        client = _make_client(responses=[_page(0, 3), []])

        assert client.get_all_pages(PATH) == _page(0, 3)
        assert [p["offset"] for p in _sent(client)] == [0, 3]

    def test_empty_page_past_the_end(self) -> None:
        client = _make_client(responses=[_page(0, DII_PAGE_SIZE), []])

        result = client.get_all_pages(PATH)

        assert len(result) == DII_PAGE_SIZE
        assert len(_sent(client)) == 2

    def test_non_paginating_endpoint_sends_no_offset_limit(self) -> None:
        client = _make_client(query_names=["vendor"], responses=[_page(0, 3)])

        result = client.get_all_pages(PATH, {"vendor": "x"})

        assert result == _page(0, 3)
        assert _sent(client) == [{"vendor": "x"}]

    def test_endpoint_with_only_limit_sends_one_request_with_page_size(self) -> None:
        client = _make_client(query_names=["limit"], responses=[_page(0, 3)])

        result = client.get_all_pages(PATH)

        assert result == _page(0, 3)
        assert _sent(client) == [{"limit": DII_PAGE_SIZE}]

    def test_limit_only_list_at_limit_raises(self) -> None:
        client = _make_client(query_names=["limit"], responses=[_page(0, DII_PAGE_SIZE)])

        with pytest.raises(PaginationLimitError, match="cut off") as exc_info:
            client.get_all_pages(PATH)

        assert exc_info.value.records_fetched == DII_PAGE_SIZE

    def test_limit_only_list_below_limit_returned(self) -> None:
        client = _make_client(query_names=["limit"], responses=[_page(0, DII_PAGE_SIZE - 1)])

        assert len(client.get_all_pages(PATH)) == DII_PAGE_SIZE - 1

    def test_limit_only_envelope_total_above_records_raises(self) -> None:
        client = _make_client(query_names=["limit"], responses=[_envelope("rows", 0, 10, 50)])

        with pytest.raises(PaginationLimitError, match="cut off"):
            client.get_all_pages(PATH)

    def test_limit_only_envelope_complete_returned_whole(self) -> None:
        env = _envelope("rows", 0, 10, 10)
        client = _make_client(query_names=["limit"], responses=[env])

        assert client.get_all_pages(PATH) == env

    def test_limit_only_non_envelope_dict_returned_as_is(self) -> None:
        client = _make_client(query_names=["limit"], responses=[{"a": 1}])

        assert client.get_all_pages(PATH) == {"a": 1}

    def test_limit_only_caller_limit_sent_as_given(self) -> None:
        client = _make_client(query_names=["limit"], responses=[_page(0, DII_PAGE_SIZE)])

        result = client.get_all_pages(PATH, {"limit": 7})

        assert len(result) == DII_PAGE_SIZE
        assert _sent(client) == [{"limit": 7}]

    def test_limit_only_carries_path_params(self) -> None:
        client = _make_client(query_names=["limit"], responses=[_page(0, 2)])

        client.get_all_pages("/x/{id}", path_params={"id": "5"})

        mock: MagicMock = client.call_endpoint  # type: ignore[assignment]
        assert mock.call_args.kwargs["path_params"] == {"id": "5"}

    @pytest.mark.parametrize(
        ("names", "expected"),
        [
            (["limit", "offset", "x"], {"limit", "offset"}),
            (["limit"], {"limit"}),
            (["offset"], {"offset"}),
            (["x"], set()),
        ],
    )
    def test_paging_params(self, names: list[str], expected: set[str]) -> None:
        client = _make_client(query_names=names)

        assert client._paging_params(PATH) == expected

    @pytest.mark.parametrize("params", [{"offset": 5}, {"limit": 7}, {"offset": 5, "limit": 7}])
    def test_caller_offset_or_limit_is_single_request(self, params: dict[str, Any]) -> None:
        client = _make_client(responses=[_page(0, DII_PAGE_SIZE)])

        result = client.get_all_pages(PATH, params)

        assert len(result) == DII_PAGE_SIZE
        assert _sent(client) == [params]

    def test_non_list_first_page_returned_as_is(self) -> None:
        client = _make_client(responses=[{"items": []}])

        assert client.get_all_pages(PATH) == {"items": []}
        assert len(_sent(client)) == 1

    def test_non_list_mid_loop_stops(self) -> None:
        client = _make_client(responses=[_page(0, DII_PAGE_SIZE), None])

        result = client.get_all_pages(PATH)

        assert len(result) == DII_PAGE_SIZE

    def test_page_cap_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(dii_api, "DII_MAX_PAGES", 3)
        client = _make_client(responses=[_page(i * DII_PAGE_SIZE, DII_PAGE_SIZE) for i in range(5)])

        with pytest.raises(PaginationLimitError, match="DII_MAX_PAGES") as exc_info:
            client.get_all_pages(PATH)

        assert exc_info.value.records_fetched == 3 * DII_PAGE_SIZE
        assert len(_sent(client)) == 3

    def test_first_page_short_does_not_warn(self, caplog: pytest.LogCaptureFixture) -> None:
        client = _make_client(responses=[_page(0, 10), []])

        with caplog.at_level(logging.WARNING, logger=dii_api.logger.name):
            result = client.get_all_pages(PATH)

        assert len(result) == 10
        assert not caplog.records

    def test_empty_first_page_does_not_warn(self, caplog: pytest.LogCaptureFixture) -> None:
        client = _make_client(responses=[[]])

        with caplog.at_level(logging.WARNING, logger=dii_api.logger.name):
            assert client.get_all_pages(PATH) == []

        assert not caplog.records

    def test_caller_limit_does_not_warn(self, caplog: pytest.LogCaptureFixture) -> None:
        client = _make_client(responses=[_page(0, 2)])

        with caplog.at_level(logging.WARNING, logger=dii_api.logger.name):
            client.get_all_pages(PATH, {"limit": 100})

        assert not caplog.records


class TestGetAllPagesEnvelope:
    def test_rows_envelope_three_pages_objectcount(self) -> None:
        n = DII_PAGE_SIZE
        total = 2 * n + 5
        client = _make_client(
            responses=[
                _envelope("rows", 0, n, total, total_key="objectCount") | {"count": n},
                _envelope("rows", n, n, total, total_key="objectCount") | {"count": n},
                _envelope("rows", 2 * n, 5, total, total_key="objectCount") | {"count": 5},
            ]
        )

        result = client.get_all_pages(PATH)

        assert isinstance(result, list)
        assert [r["id"] for r in result] == list(range(total))
        assert [p["offset"] for p in _sent(client)] == [0, n, 2 * n]

    @pytest.mark.parametrize("key", ["rows", "results", "values"])
    def test_record_keys(self, key: str) -> None:
        n = DII_PAGE_SIZE
        client = _make_client(responses=[_envelope(key, 0, n, n + 3), _envelope(key, n, 3, n + 3)])

        result = client.get_all_pages(PATH)

        assert len(result) == n + 3
        assert len(_sent(client)) == 2

    def test_total_stops_without_empty_followup(self) -> None:
        client = _make_client(responses=[_envelope("rows", 0, DII_PAGE_SIZE, DII_PAGE_SIZE)])

        result = client.get_all_pages(PATH)

        assert len(result) == DII_PAGE_SIZE
        assert len(_sent(client)) == 1

    def test_clamped_server_page_does_not_stop_early(self) -> None:
        client = _make_client(responses=[_envelope("rows", i, 10, 30) for i in (0, 10, 20)])

        result = client.get_all_pages(PATH)

        assert len(result) == 30
        assert [p["offset"] for p in _sent(client)] == [0, 10, 20]

    def test_first_page_without_total_does_not_stop_on_short_page(self) -> None:
        # A total-less first page never reaches _page_envelope through get_all_pages
        # (the envelope shape needs a count), so call it directly.
        client = _make_client(
            responses=[_envelope("rows", 10, 3, 999), _envelope("rows", 13, 0, 999)]
        )

        result = client._page_envelope(PATH, {}, _page(0, 10), {"offset": 0, "rows": _page(0, 10)})

        assert [r["id"] for r in result] == list(range(13))
        assert [p["offset"] for p in _sent(client)] == [10, 13]

    def test_repeated_envelope_page_raises(self) -> None:
        client = _make_client(
            responses=[_envelope("rows", 0, 10, 50), _envelope("rows", 0, 10, 50)]
        )

        with pytest.raises(PaginationLimitError, match="ignore offset") as exc_info:
            client.get_all_pages(PATH)

        assert exc_info.value.records_fetched == 10

    def test_objectcount_wins_over_count(self) -> None:
        first = _envelope("rows", 0, 10, 99, total_key="objectCount") | {"count": 10}
        second = _envelope("rows", 10, 10, 99, total_key="objectCount") | {"count": 10}
        client = _make_client(responses=[first, second, _envelope("rows", 20, 0, 20)])

        client.get_all_pages(PATH)

        # count (10) alone would have stopped after page 0; objectCount (99) keeps going.
        assert len(_sent(client)) == 3

    def test_none_objectcount_uses_count(self) -> None:
        page = _envelope("rows", 0, 10, 10) | {"objectCount": None}
        client = _make_client(responses=[page])

        assert len(client.get_all_pages(PATH)) == 10
        assert len(_sent(client)) == 1

    def test_non_integer_count_is_not_an_envelope(self) -> None:
        page = {"offset": 0, "count": "x", "rows": _page(0, 2)}
        client = _make_client(responses=[page])

        assert client.get_all_pages(PATH) == page

    def test_empty_records_with_nonzero_total_stops(self) -> None:
        client = _make_client(responses=[_envelope("rows", 0, 0, 50)])

        assert client.get_all_pages(PATH) == []
        assert len(_sent(client)) == 1

    def test_later_non_envelope_page_stops(self) -> None:
        client = _make_client(responses=[_envelope("rows", 0, 10, 50), {"error": "x"}])

        result = client.get_all_pages(PATH)

        assert len(result) == 10

    def test_page_cap_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(dii_api, "DII_MAX_PAGES", 3)
        client = _make_client(responses=[_envelope("rows", i * 10, 10, 10**9) for i in range(5)])

        with pytest.raises(PaginationLimitError, match="DII_MAX_PAGES") as exc_info:
            client.get_all_pages(PATH)

        assert exc_info.value.records_fetched == 30
        assert len(_sent(client)) == 3

    @pytest.mark.parametrize("params", [{"offset": 5}, {"limit": 7}])
    def test_caller_offset_limit_returns_raw_envelope(self, params: dict[str, Any]) -> None:
        env = _envelope("rows", 0, 3, 100)
        client = _make_client(responses=[env])

        assert client.get_all_pages(PATH, params) == env
        assert _sent(client) == [params]

    def test_http_error_mid_pagination_propagates(self) -> None:
        client = _make_client(responses=[_envelope("rows", 0, 10, 50), requests.HTTPError("400")])

        with pytest.raises(requests.HTTPError):
            client.get_all_pages(PATH)


class TestExtractEnvelopeRecords:
    def test_valid(self) -> None:
        assert extract_envelope_records({"offset": 0, "count": 1, "rows": [1]}) == [1]

    @pytest.mark.parametrize(
        "response",
        [
            {"results": [1]},
            {"offset": 0, "count": 1, "rows": [1], "results": [2]},
            {"offset": 0, "count": 1, "rows": "x"},
            {"offset": 0, "count": True, "rows": [1]},
            {"offset": 0, "count": 1},
            [1],
            None,
        ],
    )
    def test_not_envelope(self, response: Any) -> None:
        assert extract_envelope_records(response) is None


class TestGetAllPagesPathParams:
    """``path_params`` reach every ``call_endpoint`` while the template drives paging (#985)."""

    TEMPLATE = "/assets/fabrics/{id}/ports"

    @staticmethod
    def _kwargs(client: DIIAPIClient) -> list[Mapping[str, Any]]:
        mock: MagicMock = client.call_endpoint  # type: ignore[assignment]
        return [c.kwargs for c in mock.call_args_list]

    def test_list_pages_all_carry_path_params(self) -> None:
        n = DII_PAGE_SIZE
        client = _make_client(responses=[_page(0, n), _page(n, 2), []])

        result = client.get_all_pages(self.TEMPLATE, path_params={"id": "5"})

        assert len(result) == n + 2
        assert [k["path_params"] for k in self._kwargs(client)] == [{"id": "5"}] * 3
        extract: MagicMock = client._extract_parameters  # type: ignore[assignment]
        extract.assert_called_with(self.TEMPLATE, "GET")

    def test_envelope_pages_carry_path_params(self) -> None:
        n = DII_PAGE_SIZE
        client = _make_client(
            responses=[_envelope("rows", 0, n, n + 3), _envelope("rows", n, 3, n + 3)]
        )

        client.get_all_pages(self.TEMPLATE, path_params={"id": "5"})

        kwargs = self._kwargs(client)
        assert len(kwargs) == 2
        assert all(k["path_params"] == {"id": "5"} for k in kwargs)

    def test_non_paging_single_call_carries_path_params(self) -> None:
        client = _make_client(query_names=[], responses=[{"a": 1}])

        client.get_all_pages(self.TEMPLATE, path_params={"id": "5"})

        assert self._kwargs(client) == [{"query_params": {}, "path_params": {"id": "5"}}]

    def test_no_path_params_key_when_unset(self) -> None:
        client = _make_client(responses=[_page(0, 2), []])

        client.get_all_pages(PATH)

        assert all("path_params" not in k for k in self._kwargs(client))


SPEC_PATH = Path(__file__).resolve().parents[4] / "docs/example-config/apis/dii/all.json"
SECRET = "SENTINEL-1185"


@pytest.fixture(scope="module")
def spec_client() -> DIIAPIClient:
    if not SPEC_PATH.exists():
        pytest.skip("DII spec not available")
    client = DIIAPIClient.__new__(DIIAPIClient)
    client.api_spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    client.log_prefix = "[test:api]"
    return client


class TestRequestSchemaFixes:
    @pytest.mark.parametrize("kind", ["volumes", "storagePools", "hosts"])
    def test_valid_per_object_bodies(self, spec_client: DIIAPIClient, kind: str) -> None:
        path = f"/assets/{kind}/{{id}}/annotations"
        assert spec_client.validate_body(path, "PUT", [{"rawValue": 3, "definition": {"id": "1"}}])
        assert spec_client.validate_body(path, "DELETE", [{"definition": {"id": 1}}])

    def test_valid_values_bodies(self, spec_client: DIIAPIClient) -> None:
        path = "/assets/annotations/{id}/values"
        assert spec_client.validate_body(
            path,
            "PUT",
            [{"objectType": "volume", "values": [{"rawValue": "x", "targets": ["1", 2]}]}],
        )
        assert spec_client.validate_body(
            path, "DELETE", [{"objectType": "volume", "targets": ["1"]}]
        )

    @pytest.mark.parametrize(
        ("path", "method", "body"),
        [
            ("/assets/volumes/{id}/annotations", "PUT", {"rawValue": SECRET}),
            ("/assets/volumes/{id}/annotations", "PUT", [{"rawValue": SECRET}]),
            ("/assets/volumes/{id}/annotations", "DELETE", [{"rawValue": SECRET}]),
            (
                "/assets/annotations/{id}/values",
                "PUT",
                [{"objectType": "v", "values": [{"rawValue": SECRET, "targets": SECRET}]}],
            ),
            ("/assets/annotations/{id}/values", "DELETE", [{"objectType": SECRET}]),
        ],
    )
    def test_invalid_bodies_log_no_value(
        self,
        spec_client: DIIAPIClient,
        caplog: pytest.LogCaptureFixture,
        path: str,
        method: str,
        body: Any,
    ) -> None:
        assert not spec_client.validate_body(path, method, body)
        assert SECRET not in caplog.text

    def test_real_spec_schema_wins(
        self, spec_client: DIIAPIClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real = {"type": "array", "items": {"type": "string"}}
        monkeypatch.setattr(dii_api.APIWrapper, "_get_request_schema", lambda *_a: real)
        got = spec_client._get_request_schema("/assets/volumes/{id}/annotations", "PUT")
        assert got == real

    def test_unrelated_path_untouched(self, spec_client: DIIAPIClient) -> None:
        schema = spec_client._get_request_schema("/assets/annotations", "POST")
        assert schema is not None
        assert schema.get("type") != "array"
        assert spec_client._get_request_schema("/assets/annotations", "POST") == (
            dii_api.APIWrapper._get_request_schema(spec_client, "/assets/annotations", "POST")
        )

    def test_get_request_schema_for_endpoint_reports_fix(self, spec_client: DIIAPIClient) -> None:
        raw = spec_client.get_request_schema_for_endpoint(
            "/assets/volumes/{id}/annotations", "PUT", human_readable=False
        )
        assert isinstance(raw, dict)
        assert raw["type"] == "array"
