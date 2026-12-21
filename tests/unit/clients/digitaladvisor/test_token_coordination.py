"""Tests for token write-back handling and cross-process coordination (#1326).

Placeholder tokens only; no test asserts on, or prints, a real value.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import click
import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.main import NfGroup
from pynetappfoundry.clients.digitaladvisor import api
from pynetappfoundry.clients.digitaladvisor.api import DigitalAdvisorAPIClient
from pynetappfoundry.clients.digitaladvisor.auth import (
    DigitalAdvisorAuthError,
    RefreshingTokenProvider,
    TokenPersistError,
    clear_persist_failures,
    record_persist_failure,
    take_persist_failures,
)
from pynetappfoundry.core.config import Config
from pynetappfoundry.utils.file_lock import FileLock
from tests.unit.clients.digitaladvisor.helpers import (
    FakeClock,
    gql,
    make_jwt,
    response,
    session_with,
)

URL = "https://token.example.test/v1/tokens/accessToken"
OLD_REFRESH = "placeholder-refresh-old"
OTHER_REFRESH = "placeholder-refresh-other"
NEW_REFRESH = "placeholder-refresh-new"
NEW_ACCESS = make_jwt(4_000_000_000, {"sub": "placeholder-new"})
OTHER_ACCESS = make_jwt(4_000_000_000, {"sub": "placeholder-other"})
ALL_VALUES = (OLD_REFRESH, OTHER_REFRESH, NEW_REFRESH, NEW_ACCESS, OTHER_ACCESS)
OK_BODY = {"clusters": {"cursor": None}}


@pytest.fixture(autouse=True)
def _clean_registry() -> Iterator[None]:
    clear_persist_failures()
    yield
    clear_persist_failures()


def _config(tmp_path: Path) -> tuple[Config, Path]:
    path = tmp_path / "cfg" / "apis" / "digitaladvisor" / "digitaladvisorapi.toml"
    path.parent.mkdir(parents=True)
    path.write_text(f'[general]\nrefresh_token = "{OLD_REFRESH}"\n')
    return Config(config_dir=str(tmp_path / "cfg"), script_name="test"), path


def _token_ok(access: str = NEW_ACCESS, refresh: str = NEW_REFRESH) -> Any:
    return response(200, {"access_token": access, "refresh_token": refresh})


def _no_values(text: str) -> None:
    for value in ALL_VALUES:
        assert value not in text


# -- two clients from one Config -------------------------------------------


def test_second_client_starts_from_the_rotated_token(tmp_path: Path) -> None:
    config, path = _config(tmp_path)
    first = DigitalAdvisorAPIClient(config, session=session_with(_token_ok(), gql(OK_BODY)))
    first.query("query { clusters { cursor } }")

    settings = config.get_digital_advisor_api_settings()
    assert settings.refresh_token is not None
    assert settings.refresh_token.get_secret_value() == NEW_REFRESH
    assert NEW_REFRESH in path.read_text()
    second_session = session_with(gql(OK_BODY))
    second = DigitalAdvisorAPIClient(config, session=second_session)
    second.query("query { clusters { cursor } }")
    # the second client holds the rotated access token: no exchange
    assert second_session.post.call_count == 1


def test_second_client_starts_from_the_rotated_token_when_the_write_failed(
    tmp_path: Path,
) -> None:
    config, path = _config(tmp_path)
    with patch.object(api, "write_toml_values", side_effect=PermissionError("denied")):
        first = DigitalAdvisorAPIClient(config, session=session_with(_token_ok(), gql(OK_BODY)))
        first.query("query { clusters { cursor } }")

    assert OLD_REFRESH in path.read_text()  # the file is stale
    assert len(take_persist_failures()) == 1
    second_session = session_with(gql(OK_BODY))
    second = DigitalAdvisorAPIClient(config, session=second_session)
    second.query("query { clusters { cursor } }")
    assert second_session.post.call_count == 1


def test_stale_file_is_not_adopted_after_a_failed_write(tmp_path: Path) -> None:
    """A second client with an expired access token exchanges the NEW token, not the file's."""
    config, _ = _config(tmp_path)
    with patch.object(api, "write_toml_values", side_effect=PermissionError("denied")):
        store = api.make_token_store(config)
        provider = RefreshingTokenProvider(
            refresh_token=OLD_REFRESH,
            token_url=URL,
            timeout=5.0,
            session=session_with(_token_ok()),
            persist=store.persist,
            lock=store.lock,
            load_stored=store.load,
        )
        provider.get_token()

    session = session_with(_token_ok(OTHER_ACCESS, OTHER_REFRESH))
    store2 = api.make_token_store(config)
    settings = config.get_digital_advisor_api_settings()
    assert settings.refresh_token is not None
    second = RefreshingTokenProvider(
        refresh_token=settings.refresh_token.get_secret_value(),
        token_url=URL,
        timeout=5.0,
        session=session,
        persist=None,
        lock=store2.lock,
        load_stored=store2.load,
    )
    second.get_token()
    assert session.post.call_args.kwargs["json"] == {"refresh_token": NEW_REFRESH}


# -- re-read under the lock ---------------------------------------------------


class _Order:
    """Records the order of lock, load, post and persist events."""

    def __init__(self) -> None:
        self.events: list[str] = []
        self.sent_refresh: list[str] = []

    @contextmanager
    def lock(self) -> Iterator[None]:
        self.events.append("lock enter")
        try:
            yield
        finally:
            self.events.append("lock exit")


def _provider(
    session: MagicMock,
    *,
    order: _Order | None = None,
    stored: tuple[str | None, str] | None = None,
    persist: Any = None,
    clock: FakeClock | None = None,
) -> RefreshingTokenProvider:
    order = order or _Order()

    def load() -> tuple[str | None, str] | None:
        order.events.append("load")
        return stored

    real_post = session.post

    def post(*args: Any, **kwargs: Any) -> Any:
        order.events.append("post")
        order.sent_refresh.append(kwargs["json"]["refresh_token"])
        return real_post(*args, **kwargs)

    session.post = post
    inner_persist = persist

    def persist_wrapper(access: str, refresh: str) -> None:
        order.events.append("persist")
        if inner_persist is not None:
            inner_persist(access, refresh)

    return RefreshingTokenProvider(
        refresh_token=OLD_REFRESH,
        token_url=URL,
        timeout=5.0,
        session=session,
        persist=persist_wrapper,
        clock=clock or FakeClock(),
        lock=order.lock,
        load_stored=load,
    )


def test_exchange_runs_while_the_lock_is_held() -> None:
    order = _Order()
    _provider(session_with(_token_ok()), order=order).get_token()
    assert order.events == ["lock enter", "load", "post", "persist", "lock exit"]


def test_rotated_stored_token_with_valid_access_is_adopted_without_exchange() -> None:
    clock = FakeClock(1000.0)
    valid = make_jwt(clock.now + 3600)
    order = _Order()
    provider = _provider(session_with(), order=order, stored=(valid, OTHER_REFRESH), clock=clock)
    assert provider.get_token() == valid
    assert "post" not in order.events
    assert "persist" not in order.events


def test_rotated_stored_token_without_valid_access_is_exchanged_with_the_stored_one() -> None:
    order = _Order()
    _provider(session_with(_token_ok()), order=order, stored=(None, OTHER_REFRESH)).get_token()
    assert order.sent_refresh == [OTHER_REFRESH]


def test_unchanged_stored_token_is_not_adopted() -> None:
    order = _Order()
    _provider(session_with(_token_ok()), order=order, stored=(None, OLD_REFRESH)).get_token()
    assert order.sent_refresh == [OLD_REFRESH]


def test_failed_persist_keeps_known_stored_refresh() -> None:
    """After a failed write the file still holds the old token; the next refresh ignores it."""
    clock = FakeClock(1000.0)
    short = make_jwt(clock.now + 30)
    session = session_with(_token_ok(short, NEW_REFRESH), _token_ok(NEW_ACCESS, OTHER_REFRESH))
    order = _Order()

    def failing(access: str, refresh: str) -> None:
        raise TokenPersistError("could not write")

    provider = _provider(
        session,
        order=order,
        stored=(make_jwt(clock.now + 3600), OLD_REFRESH),
        clock=clock,
        persist=failing,
    )
    provider.get_token()
    clock.now += 100  # the short access token is now due for renewal
    provider.get_token()
    assert order.sent_refresh == [OLD_REFRESH, NEW_REFRESH]
    assert len(take_persist_failures()) == 2


def test_lock_timeout_raises_a_clear_error_and_never_exchanges(tmp_path: Path) -> None:
    config, _ = _config(tmp_path)
    store = api.make_token_store(config)
    session = session_with(_token_ok())
    provider = RefreshingTokenProvider(
        refresh_token=OLD_REFRESH,
        token_url=URL,
        timeout=5.0,
        session=session,
        persist=store.persist,
        lock=lambda: _short_lock(store),
        load_stored=store.load,
    )
    holder = store.lock()
    with holder, pytest.raises(DigitalAdvisorAuthError) as exc:
        provider.get_token()
    assert "another nf process" in str(exc.value)
    assert "Retry" in str(exc.value)
    session.post.assert_not_called()
    _no_values(str(exc.value))


def _short_lock(store: api.TokenStore) -> FileLock:
    held = store.lock()
    assert isinstance(held, FileLock)
    t = [0.0]

    def sleep(s: float) -> None:
        t[0] += s

    return FileLock(held.path, timeout=0.5, poll_interval=0.25, clock=lambda: t[0], sleep=sleep)


def test_unusable_lock_fails_open(caplog: pytest.LogCaptureFixture) -> None:
    session = session_with(_token_ok())

    def broken() -> Any:
        raise PermissionError(OLD_REFRESH)

    provider = RefreshingTokenProvider(
        refresh_token=OLD_REFRESH,
        token_url=URL,
        timeout=5.0,
        session=session,
        lock=broken,
    )
    with caplog.at_level(logging.DEBUG):
        assert provider.get_token() == NEW_ACCESS
    assert "PermissionError" in caplog.text
    _no_values(caplog.text)


def test_load_failure_continues_with_in_memory_tokens(caplog: pytest.LogCaptureFixture) -> None:
    session = session_with(_token_ok())

    def load() -> Any:
        raise OSError(OLD_REFRESH)

    provider = RefreshingTokenProvider(
        refresh_token=OLD_REFRESH,
        token_url=URL,
        timeout=5.0,
        session=session,
        load_stored=load,
    )
    with caplog.at_level(logging.DEBUG):
        assert provider.get_token() == NEW_ACCESS
    assert "OSError" in caplog.text
    _no_values(caplog.text)


def test_lock_file_lives_beside_the_settings_file(tmp_path: Path) -> None:
    config, path = _config(tmp_path)
    held = api.make_token_store(config).lock()
    assert isinstance(held, FileLock)
    assert held.path == path.parent / ".digitaladvisorapi.toml.lock"
    assert held.timeout == api.TOKEN_LOCK_TIMEOUT
    with held:
        pass


def test_load_reads_the_stored_pair(tmp_path: Path) -> None:
    config, path = _config(tmp_path)
    path.write_text(
        f'[general]\nrefresh_token = "{OTHER_REFRESH}"\naccess_token = "{OTHER_ACCESS}"\n'
    )
    assert api.make_token_store(config).load() == (OTHER_ACCESS, OTHER_REFRESH)
    path.write_text("[general]\n")
    assert api.make_token_store(config).load() is None


# -- persist failure on the console ---------------------------------------


def test_persist_failure_is_recorded_without_values(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config, _ = _config(tmp_path)
    with (
        caplog.at_level(logging.DEBUG),
        patch.object(api, "write_toml_values", side_effect=PermissionError(NEW_REFRESH)),
    ):
        client = DigitalAdvisorAPIClient(config, session=session_with(_token_ok(), gql(OK_BODY)))
        assert client.query("query { clusters { cursor } }") == OK_BODY
    failures = take_persist_failures()
    assert len(failures) == 1
    assert "PermissionError" in failures[0]
    _no_values(failures[0])
    _no_values(caplog.text)


def _group(config_dir: Path, session_factory: Any) -> click.Group:
    @click.group(cls=NfGroup)
    def grp() -> None:
        """Test group."""

    @grp.command()
    def fetch() -> None:
        config = Config(config_dir=str(config_dir), script_name="test")
        client = DigitalAdvisorAPIClient(config, session=session_factory())
        data = client.query("query { clusters { cursor } }")
        click.echo(f"DATA {data}")

    @grp.command()
    def boom() -> None:
        record_persist_failure("could not write (PermissionError)")
        raise click.exceptions.Exit(0)

    @grp.command()
    def bad() -> None:
        record_persist_failure("could not write (PermissionError)")
        raise click.exceptions.Exit(3)

    return grp


def test_cli_shows_persist_failure_exits_1_and_still_prints_data(tmp_path: Path) -> None:
    _config(tmp_path)
    grp = _group(tmp_path / "cfg", lambda: session_with(_token_ok(), gql(OK_BODY)))
    with patch.object(api, "write_toml_values", side_effect=PermissionError(NEW_REFRESH)):
        result = CliRunner().invoke(grp, ["fetch"])

    assert result.exit_code == 1
    assert "DATA" in result.output
    assert "not saved" in result.output
    assert "PermissionError" in result.output
    assert "nf config set-credential --setting digitaladvisorapi.refresh_token" in result.output
    assert "stale" in result.output
    _no_values(result.output)


def test_cli_success_without_failure_exits_0(tmp_path: Path) -> None:
    _config(tmp_path)
    grp = _group(tmp_path / "cfg", lambda: session_with(_token_ok(), gql(OK_BODY)))
    result = CliRunner().invoke(grp, ["fetch"])
    assert result.exit_code == 0
    assert "not saved" not in result.output


def test_cli_exit_zero_becomes_exit_one_with_failure(tmp_path: Path) -> None:
    grp = _group(tmp_path, lambda: session_with())
    result = CliRunner().invoke(grp, ["boom"])
    assert result.exit_code == 1
    assert "not saved" in result.output


def test_cli_failing_command_keeps_its_exit_code_and_prints(tmp_path: Path) -> None:
    grp = _group(tmp_path, lambda: session_with())
    result = CliRunner().invoke(grp, ["bad"])
    assert result.exit_code == 3
    assert "not saved" in result.output


def test_cli_clears_stale_failures_at_start(tmp_path: Path) -> None:
    record_persist_failure("left over from an earlier command")
    _config(tmp_path)
    grp = _group(tmp_path / "cfg", lambda: session_with(_token_ok(), gql(OK_BODY)))
    result = CliRunner().invoke(grp, ["fetch"])
    assert result.exit_code == 0
    assert "left over" not in result.output
