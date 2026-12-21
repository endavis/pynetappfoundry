"""Writes are not repeated after an ambiguous failure (#1335)."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests
from urllib3.exceptions import MaxRetryError, NewConnectionError, ProtocolError

from pynetappfoundry.clients.openapi import APIWrapper, _request_never_sent
from pynetappfoundry.core.models import RetryConfig

URL = "https://api.example.com/users/1"
FAST = {"max_attempts": 3, "initial_wait": 0.1, "max_wait": 1.0}


def _wrapper(tmp_path: Path, **kwargs: object) -> APIWrapper:
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"openapi": "3.0.0", "paths": {}}), encoding="utf-8")
    return APIWrapper(
        api_json_file=str(spec),
        base_url="https://api.example.com",
        retry_config=RetryConfig(**{**FAST, **kwargs}),  # type: ignore[arg-type]
    )


def _resp(status: int) -> MagicMock:
    r = MagicMock()
    r.status_code = status
    return r


def _refused() -> requests.ConnectionError:
    inner = NewConnectionError(None, "refused")  # type: ignore[arg-type]
    return requests.ConnectionError(MaxRetryError(None, URL, inner))  # type: ignore[arg-type]


def _reset() -> requests.ConnectionError:
    return requests.ConnectionError(ProtocolError("Connection aborted.", ConnectionResetError()))


def _run(wrapper: APIWrapper, method: str, effects: list[object]) -> tuple[int, object]:
    with patch.object(wrapper.session, "request", side_effect=effects) as mock_request:
        try:
            result: object = wrapper._execute_request_with_retry(method, URL, None, {})
        except requests.RequestException as e:
            result = e
        return mock_request.call_count, result


WRITES = ["POST", "PATCH", "PUT", "DELETE"]


@pytest.mark.parametrize("method", WRITES)
class TestWritesNotRepeated:
    def test_5xx_not_retried(self, tmp_path: Path, method: str) -> None:
        calls, result = _run(_wrapper(tmp_path), method, [_resp(503), _resp(200)])
        assert calls == 1
        assert result.status_code == 503  # type: ignore[attr-defined]

    def test_500_not_retried(self, tmp_path: Path, method: str) -> None:
        calls, _ = _run(_wrapper(tmp_path), method, [_resp(500), _resp(200)])
        assert calls == 1

    def test_read_timeout_not_retried(self, tmp_path: Path, method: str) -> None:
        calls, result = _run(_wrapper(tmp_path), method, [requests.ReadTimeout("slow"), _resp(200)])
        assert calls == 1
        assert isinstance(result, requests.ReadTimeout)

    def test_connection_reset_not_retried(self, tmp_path: Path, method: str) -> None:
        calls, _ = _run(_wrapper(tmp_path), method, [_reset(), _resp(200)])
        assert calls == 1

    def test_refused_connection_retried(self, tmp_path: Path, method: str) -> None:
        ok = _resp(200)
        calls, result = _run(_wrapper(tmp_path), method, [_refused(), ok])
        assert calls == 2
        assert result is ok

    def test_connect_timeout_retried(self, tmp_path: Path, method: str) -> None:
        calls, _ = _run(_wrapper(tmp_path), method, [requests.ConnectTimeout("x"), _resp(200)])
        assert calls == 2

    def test_429_retried(self, tmp_path: Path, method: str) -> None:
        calls, _ = _run(_wrapper(tmp_path), method, [_resp(429), _resp(200)])
        assert calls == 2

    def test_opt_in_retries_5xx_and_timeout(self, tmp_path: Path, method: str) -> None:
        wrapper = _wrapper(tmp_path, retry_ambiguous_writes=True)
        calls, _ = _run(wrapper, method, [_resp(503), requests.ReadTimeout("x"), _resp(200)])
        assert calls == 3


@pytest.mark.parametrize("method", ["GET", "HEAD"])
class TestReadsKeepRetries:
    def test_5xx_retried(self, tmp_path: Path, method: str) -> None:
        calls, _ = _run(_wrapper(tmp_path), method, [_resp(503), _resp(200)])
        assert calls == 2

    def test_read_timeout_retried(self, tmp_path: Path, method: str) -> None:
        calls, _ = _run(_wrapper(tmp_path), method, [requests.ReadTimeout("x"), _resp(200)])
        assert calls == 2


def test_lowercase_method_is_guarded(tmp_path: Path) -> None:
    calls, _ = _run(_wrapper(tmp_path), "delete", [_resp(503), _resp(200)])
    assert calls == 1


def test_never_sent_classification() -> None:
    assert _request_never_sent(_refused())
    assert _request_never_sent(requests.ConnectTimeout("x"))
    assert _request_never_sent(requests.ConnectionError(socket.gaierror("dns")))
    assert not _request_never_sent(_reset())
    assert not _request_never_sent(requests.ReadTimeout("x"))
    assert not _request_never_sent(ValueError("x"))


class TestOAuthTokenPostsAreNotRetried:
    """A token exchange may rotate a refresh token: one POST, never repeated."""

    def test_console_token_post_single_attempt(self) -> None:
        from pydantic import SecretStr

        from pynetappfoundry.clients.console.auth import ConsoleAuthError, RefreshTokenProvider

        session = MagicMock()
        session.post.side_effect = requests.ReadTimeout("slow")
        provider = RefreshTokenProvider(
            refresh_token=SecretStr("rt"),
            client_id="cid",
            token_endpoint="https://auth.example.com/token",
            timeout=5.0,
            session=session,
        )
        with pytest.raises(ConsoleAuthError):
            provider.get_token()
        assert session.post.call_count == 1

    @pytest.mark.parametrize("failure", [requests.ReadTimeout("slow"), _resp(503)])
    def test_digital_advisor_rotating_refresh_single_attempt(self, failure: object) -> None:
        from pynetappfoundry.clients.digitaladvisor.auth import (
            DigitalAdvisorAuthError,
            RefreshingTokenProvider,
        )

        session = MagicMock()
        if isinstance(failure, BaseException):
            session.post.side_effect = failure
        else:
            session.post.return_value = failure
        provider = RefreshingTokenProvider(
            refresh_token="rt",
            token_url="https://auth.example.com/token",
            timeout=5.0,
            session=session,
        )
        with pytest.raises(DigitalAdvisorAuthError):
            provider.get_token()
        assert session.post.call_count == 1
