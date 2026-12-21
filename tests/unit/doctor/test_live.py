"""Tests for the live checks of ``nf doctor`` (#1113). No test makes a network call."""

from __future__ import annotations

import logging
import shutil
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from unittest.mock import ANY, MagicMock, patch

import pytest
import requests

from pynetappfoundry.clients.console.agent import ConsoleAgentClient
from pynetappfoundry.clients.console.api import ConsoleAPIClient
from pynetappfoundry.clients.console.auth import ConsoleAuthError
from pynetappfoundry.clients.digitaladvisor import DigitalAdvisorAuthError, DigitalAdvisorError
from pynetappfoundry.clients.digitaladvisor.api import ensure_read_only
from pynetappfoundry.clients.digitaladvisor.auth import TokenPersistError
from pynetappfoundry.clients.trust import HostIdentityChangedError
from pynetappfoundry.core.config import Config, ConfigurationError
from pynetappfoundry.core.config_checks import CheckResult, CheckStatus, spec_download_hint
from pynetappfoundry.core.models import RetryConfig
from pynetappfoundry.doctor.live import (
    PROBE_QUERY,
    Factories,
    _check_dii_rw,
    _digitaladvisor_failure,
    _failure,
    _RecordingProvider,
    check_aiqum,
    check_console,
    check_digitaladvisor,
    check_dii,
    check_ontap,
    check_ontap_ssh,
    run_live_checks,
)
from pynetappfoundry.models.console_types import ConsoleAgentInfo
from tests.unit.clients.digitaladvisor.helpers import (
    gql,
    make_jwt,
    response,
    session_with,
    unauthenticated,
)

SENTINEL = "SENTINEL-response-body"
CIPHERTEXT = "SOPS[placeholder-ciphertext]"
DATA = '[settings]\ntype = "data"\n\n'
REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)


def _config(tmp_path: Path, files: dict[str, str]) -> Config:
    config_dir = tmp_path / "cfg"
    config_dir.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        path = config_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return Config(config_dir=str(config_dir), script_name="test")


def _http_error(status: int) -> requests.HTTPError:
    response = requests.Response()
    response.status_code = status
    response._content = SENTINEL.encode()
    return requests.HTTPError(f"{status} Error: {SENTINEL}", response=response)


def _rendered(results: list[CheckResult]) -> str:
    return "\n".join(f"{r.label}|{r.errors}|{r.hint}" for r in results)


def _ontap_factory(*, response: Any = None, error: Exception | None = None) -> MagicMock:
    client = MagicMock()
    if error is not None:
        client.call_endpoint.side_effect = error
    else:
        client.call_endpoint.return_value = response
    return MagicMock(return_value=client)


CLUSTERS = {"c1": {"ip": "192.0.2.1"}}

# --- ONTAP ---


def test_ontap_ok() -> None:
    factory = _ontap_factory(response={"name": "c1"})

    results = check_ontap(MagicMock(), CLUSTERS, client_factory=factory)

    assert [(r.subject, r.status) for r in results] == [("live.ontap.c1", CheckStatus.OK)]
    assert results[0].label == "c1: connected"
    factory.return_value.call_endpoint.assert_called_once_with("/cluster")


def test_ontap_name_mismatch_is_warning() -> None:
    results = check_ontap(
        MagicMock(), CLUSTERS, client_factory=_ontap_factory(response={"name": "other"})
    )

    assert results[0].status is CheckStatus.WARNING
    assert "does not match cluster name other" in results[0].label
    assert results[0].hint == "Rename the [clusters] key or check its ip."
    assert results == [
        CheckResult(
            "live.ontap.c1",
            CheckStatus.WARNING,
            "c1: Config name c1 does not match cluster name other",
            hint="Rename the [clusters] key or check its ip.",
        )
    ]


def test_ontap_http_401_is_error_with_credential_hint() -> None:
    results = check_ontap(
        MagicMock(), CLUSTERS, client_factory=_ontap_factory(error=_http_error(401))
    )

    assert results[0].status is CheckStatus.ERROR
    assert results[0].label == "c1: HTTP 401"
    assert results[0].errors == ("c1: HTTP 401",)
    assert results[0].hint is not None
    assert "nf config set-credential --cluster c1" in results[0].hint
    assert results == [
        CheckResult(
            "live.ontap.c1",
            CheckStatus.ERROR,
            "c1: HTTP 401",
            ("c1: HTTP 401",),
            "Set them with: nf config set-credential --cluster c1 --user USER",
        )
    ]
    assert SENTINEL not in _rendered(results)


def test_ontap_connection_error_is_error() -> None:
    results = check_ontap(
        MagicMock(),
        CLUSTERS,
        client_factory=_ontap_factory(error=requests.ConnectionError(SENTINEL)),
    )

    assert results[0].status is CheckStatus.ERROR
    assert results[0].label == "c1: unreachable (ConnectionError)"
    assert results[0].hint == "Check the address, the network path and any proxy."
    assert SENTINEL not in _rendered(results)


def test_ontap_identity_changed_uses_reset_hint() -> None:
    error = HostIdentityChangedError("192.0.2.1", Path("known"), "run the reset step")

    results = check_ontap(MagicMock(), CLUSTERS, client_factory=_ontap_factory(error=error))

    assert results[0].status is CheckStatus.ERROR
    assert results[0].label == "c1: identity changed"
    assert results[0].hint == "run the reset step"


def test_ontap_other_exception_shows_class_only() -> None:
    results = check_ontap(
        MagicMock(), CLUSTERS, client_factory=_ontap_factory(error=RuntimeError(SENTINEL))
    )

    assert results[0].label == "c1: failed (RuntimeError)"
    assert results[0].hint == "Re-run with --debug for the traceback."
    assert SENTINEL not in _rendered(results)


# --- AIQUM ---

AIQUM_FILES = {
    "inv.toml": DATA + '[aiqums.a1]\nip = "192.0.2.3"\n',
    "Org1/scope.toml": "",
    "Org1/inv.toml": DATA + '[aiqums.a2]\nip = "192.0.2.4"\n',
}


def test_aiqum_call_and_scope(tmp_path: Path) -> None:
    config = _config(tmp_path, AIQUM_FILES)
    client = MagicMock()
    factory = MagicMock(return_value=client)

    results = check_aiqum(config, None, client_factory=factory)

    assert [r.subject for r in results] == ["live.aiqum.a1", "live.aiqum.a2"]
    assert [r.label for r in results] == ["a1: connected", "a2: connected"]
    client.call_endpoint.assert_called_with(
        "/datacenter/cluster/clusters", query_params={"max_records": 1}
    )
    assert [r.subject for r in check_aiqum(config, "Org1", client_factory=factory)] == [
        "live.aiqum.a2"
    ]


def test_aiqum_401_has_set_credential_hint(tmp_path: Path) -> None:
    config = _config(tmp_path, AIQUM_FILES)
    client = MagicMock()
    client.call_endpoint.side_effect = _http_error(401)

    results = check_aiqum(config, "Org1", client_factory=MagicMock(return_value=client))

    assert results[0].status is CheckStatus.ERROR
    assert (
        results[0].hint
        == "Set them with: nf config set-credential --type aiqums --name a2 --user USER"
    )
    assert results == [
        CheckResult(
            "live.aiqum.a2",
            CheckStatus.ERROR,
            "a2: HTTP 401",
            ("a2: HTTP 401",),
            "Set them with: nf config set-credential --type aiqums --name a2 --user USER",
        )
    ]


def test_aiqum_missing_spec_is_an_error(tmp_path: Path) -> None:
    config = _config(tmp_path, AIQUM_FILES)

    results = check_aiqum(config, "Org1", client_factory=MagicMock(side_effect=FileNotFoundError))

    assert results[0].status is CheckStatus.ERROR
    assert results[0].label == "a2: spec file missing"


# --- DII ---

DII_FILES = {"inv.toml": DATA + '[cloudinsights.t1]\nbase_url = "https://t1.invalid"\n'}


def _dii_client(error: Exception | None = None) -> MagicMock:
    client = MagicMock()
    if error is not None:
        client.call_endpoint.side_effect = error
    return client


def test_dii_probe_and_statuses(tmp_path: Path) -> None:
    config = _config(tmp_path, DII_FILES)
    client = _dii_client()
    results = check_dii(config, None, client_factory=MagicMock(return_value=client))
    assert results[0].status is CheckStatus.OK
    client.call_endpoint.assert_called_once_with("/assets/storages/count")

    forbidden = check_dii(
        config, None, client_factory=MagicMock(return_value=_dii_client(_http_error(403)))
    )
    assert forbidden[0].status is CheckStatus.WARNING
    assert forbidden[0].errors == ()
    assert forbidden[0].label == "t1: HTTP 403"

    unauthorized = check_dii(
        config, None, client_factory=MagicMock(return_value=_dii_client(_http_error(401)))
    )
    assert unauthorized[0].status is CheckStatus.ERROR
    assert unauthorized[0].hint is not None
    assert "--type cloudinsights --name t1" in unauthorized[0].hint
    assert unauthorized[0].hint == (
        "Store the token with: nf config set-credential --type cloudinsights --name t1 --user token"
    )
    assert results[0].label == "t1: connected"
    assert SENTINEL not in _rendered(forbidden + unauthorized)


def test_dii_general_only_probes_without_a_name(tmp_path: Path) -> None:
    config = _config(tmp_path, {"diiapi.toml": '[general]\napi_ro_token = "placeholder"\n'})
    factory = MagicMock(return_value=_dii_client())

    results = check_dii(config, None, client_factory=factory)

    factory.assert_called_once_with(config, None)
    assert results[0].subject == "live.dii.general"
    assert check_dii(config, "Org1", client_factory=factory) == []


# --- DII read-write key ---

RW_GENERAL = (
    '[general]\napi_ro_token = "placeholder"\napi_rw_token = "placeholder-rw"\n'
    'base_url = "https://t.invalid"\n'
)
RO_GENERAL = '[general]\napi_ro_token = "placeholder"\nbase_url = "https://t.invalid"\n'


def _rw_factory(rw_error: Exception | None = None, ro_error: Exception | None = None) -> MagicMock:
    def build(config: Config, tenant: str | None, **kwargs: Any) -> MagicMock:
        if kwargs.get("read_write"):
            return _dii_client(rw_error)
        return _dii_client(ro_error)

    return MagicMock(side_effect=build)


def test_dii_rw_absent_is_skipped_without_a_request(tmp_path: Path) -> None:
    config = _config(tmp_path, {"diiapi.toml": RO_GENERAL})
    factory = _rw_factory()

    results = check_dii(config, None, client_factory=factory)

    assert [r.subject for r in results] == ["live.dii.general", "live.dii.general.rw"]
    assert results[1].status is CheckStatus.SKIPPED
    assert results[1].errors == ()
    assert results[1].hint is not None
    assert "diiapi.api_rw_token" in results[1].hint
    factory.assert_called_once_with(config, None)


def test_dii_rw_accepted_sends_one_get(tmp_path: Path) -> None:
    config = _config(tmp_path, {"diiapi.toml": RW_GENERAL})
    rw_client = _dii_client()
    ro_client = _dii_client()
    factory = MagicMock(side_effect=lambda c, t, **kw: rw_client if kw else ro_client)

    results = check_dii(config, None, client_factory=factory)

    factory.assert_any_call(config, None, read_write=True)
    rw_client.call_endpoint.assert_called_once_with("/assets/storages/count")
    assert results[1].status is CheckStatus.OK
    assert results[1].label == "general read-write key: connected"
    assert results[1] == CheckResult(
        "live.dii.general.rw", CheckStatus.OK, "general read-write key: connected"
    )


def test_dii_rw_401_is_an_error_with_hint(tmp_path: Path) -> None:
    config = _config(tmp_path, {"diiapi.toml": RW_GENERAL})

    results = check_dii(config, None, client_factory=_rw_factory(rw_error=_http_error(401)))

    assert results[0].status is CheckStatus.OK
    assert results[1].status is CheckStatus.ERROR
    assert results[1].hint == "Set it with: nf config set-credential --setting diiapi.api_rw_token"
    assert results[1] == CheckResult(
        "live.dii.general.rw",
        CheckStatus.ERROR,
        "general read-write key: HTTP 401",
        ("general read-write key: HTTP 401",),
        "Set it with: nf config set-credential --setting diiapi.api_rw_token",
    )
    assert "placeholder-rw" not in _rendered(results)
    assert SENTINEL not in _rendered(results)


def test_dii_rw_403_is_a_warning(tmp_path: Path) -> None:
    config = _config(tmp_path, {"diiapi.toml": RW_GENERAL})

    results = check_dii(config, None, client_factory=_rw_factory(rw_error=_http_error(403)))

    assert results[1].status is CheckStatus.WARNING
    assert results[1].errors == ()


def test_dii_rw_probe_runs_after_a_read_only_http_error(tmp_path: Path) -> None:
    config = _config(tmp_path, {"diiapi.toml": RW_GENERAL})

    results = check_dii(config, None, client_factory=_rw_factory(ro_error=_http_error(401)))

    assert results[0].status is CheckStatus.ERROR
    assert results[1].status is CheckStatus.OK
    assert results[0] == CheckResult(
        "live.dii.general",
        CheckStatus.ERROR,
        "general: HTTP 401",
        ("general: HTTP 401",),
        "Set the token in <config>/apis/dii/diiapi.toml.",
    )
    assert results[1] == CheckResult(
        "live.dii.general.rw", CheckStatus.OK, "general read-write key: connected"
    )


def test_dii_rw_row_omitted_after_a_read_only_non_http_failure(tmp_path: Path) -> None:
    config = _config(tmp_path, {"diiapi.toml": RW_GENERAL})

    results = check_dii(config, None, client_factory=_rw_factory(ro_error=FileNotFoundError()))

    assert [r.subject for r in results] == ["live.dii.general"]
    assert results == [
        CheckResult(
            "live.dii.general",
            CheckStatus.ERROR,
            "general: spec file missing",
            ("general: spec file missing",),
            spec_download_hint("dii"),
        )
    ]


def test_dii_rw_named_tenant_with_its_own_key_is_skipped(tmp_path: Path) -> None:
    files = {
        "diiapi.toml": RW_GENERAL,
        "inv.toml": DATA
        + '[cloudinsights.t1]\nbase_url = "https://t1.invalid"\nenc = "tenant-key"\n',
    }
    config = _config(tmp_path, files)
    factory = _rw_factory()

    results = check_dii(config, None, client_factory=factory)

    assert results[1].subject == "live.dii.t1.rw"
    assert results[1].status is CheckStatus.SKIPPED
    assert results[1].hint is not None
    assert "only when it has no key of its own" in results[1].hint
    factory.assert_called_once_with(config, "t1")


def test_dii_rw_named_tenant_without_its_own_key_probes(tmp_path: Path) -> None:
    files = {"diiapi.toml": RW_GENERAL, "inv.toml": DII_FILES["inv.toml"]}
    config = _config(tmp_path, files)
    factory = _rw_factory()

    results = check_dii(config, None, client_factory=factory)

    factory.assert_any_call(config, "t1", read_write=True)
    assert results[1].status is CheckStatus.OK


def test_dii_rw_named_tenant_absent_hint_names_the_tenant_command(tmp_path: Path) -> None:
    files = {
        "diiapi.toml": RW_GENERAL,
        "inv.toml": DATA
        + '[cloudinsights.t1]\nbase_url = "https://t1.invalid"\nenc = "tenant-key"\n',
    }
    config = _config(tmp_path, files)

    results = check_dii(config, None, client_factory=_rw_factory())

    assert results[1].hint is not None
    assert "nf config set-credential --type cloudinsights --name t1 --read-write" in results[1].hint
    assert results[1] == CheckResult(
        "live.dii.t1.rw",
        CheckStatus.SKIPPED,
        "t1 read-write key: not set",
        hint=(
            "Optional, needed only for DII writes. Set it with: "
            "nf config set-credential --type cloudinsights --name t1 --read-write. "
            "Without one, a tenant uses the diiapi.toml [general] api_rw_token only when "
            "it has no key of its own."
        ),
    )


def test_dii_rw_named_tenant_own_rw_key_probes(tmp_path: Path) -> None:
    files = {
        "diiapi.toml": RO_GENERAL,
        "inv.toml": DATA
        + '[cloudinsights.t1]\nbase_url = "https://t1.invalid"\nenc = "tenant-key"\n'
        + 'rw_enc = "tenant-rw-key"\n',
    }
    config = _config(tmp_path, files)
    factory = _rw_factory()

    results = check_dii(config, None, client_factory=factory)

    factory.assert_any_call(config, "t1", read_write=True)
    assert results[1].status is CheckStatus.OK


def test_dii_rw_named_tenant_401_hint_uses_the_tenant_command(tmp_path: Path) -> None:
    files = {
        "diiapi.toml": RO_GENERAL,
        "inv.toml": DATA
        + '[cloudinsights.t1]\nbase_url = "https://t1.invalid"\nenc = "tenant-key"\n'
        + 'rw_enc = "tenant-rw-key"\n',
    }
    config = _config(tmp_path, files)

    results = check_dii(config, None, client_factory=_rw_factory(rw_error=_http_error(401)))

    assert results[1].status is CheckStatus.ERROR
    assert (
        results[1].hint
        == "Set it with: nf config set-credential --type cloudinsights --name t1 --read-write"
    )
    assert "tenant-rw-key" not in _rendered(results)


# --- Console ---


def _console_config(tmp_path: Path) -> Config:
    return _config(
        tmp_path,
        {
            "consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n',
            "Org1/scope.toml": "",
            "Org1/consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n',
        },
    )


def _org(org_id: str = "org-1", name: str | None = "Org Name") -> MagicMock:
    org = MagicMock()
    org.id = org_id
    org.name = name
    return org


def _agent(agent_id: str, status: str) -> ConsoleAgentInfo:
    return ConsoleAgentInfo(agentId=agent_id, name=f"name-{agent_id}", status=status)


def _api_client(agents: list[ConsoleAgentInfo]) -> MagicMock:
    client = MagicMock(spec=ConsoleAPIClient)
    client.list_organizations.return_value = [_org()]
    client.list_agents.return_value = agents
    client.user_token_provider = None
    client.service_token_provider = MagicMock()
    return client


def test_console_active_agent_ok_and_inactive_warns(tmp_path: Path) -> None:
    config = _config(tmp_path, {"consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n'})
    api = _api_client([_agent("a-active", "active"), _agent("a-off", "inactive")])
    agent = MagicMock(spec=ConsoleAgentClient)
    agent_factory = MagicMock(return_value=agent)

    results = check_console(
        config,
        None,
        api_client_factory=MagicMock(return_value=api),
        agent_client_factory=agent_factory,
    )

    by_status = {r.subject: r.status for r in results}
    assert by_status["live.console.root"] is CheckStatus.OK
    assert by_status["live.console.root.org-1.a-active"] is CheckStatus.OK
    assert by_status["live.console.root.org-1.a-off"] is CheckStatus.WARNING
    assert "not probed" in next(r.label for r in results if r.subject.endswith("a-off"))
    agent_factory.assert_called_once()
    assert agent_factory.call_args.args[1] == "a-active"
    assert agent_factory.call_args.kwargs["token_provider"] is api.service_token_provider
    agent.about.assert_called_once_with()
    # Only the read-only calls were made.
    assert {c[0] for c in api.method_calls} <= {"list_organizations", "list_agents"}
    assert {c[0] for c in agent.method_calls} == {"about"}


def test_console_auth_error_at_construction_is_error(tmp_path: Path) -> None:
    config = _console_config(tmp_path)
    factory = MagicMock(side_effect=ConsoleAuthError("token endpoint answered HTTP 401"))

    results = check_console(config, None, api_client_factory=factory)

    assert len(results) == 2
    assert all(r.status is CheckStatus.ERROR for r in results)
    assert "token endpoint answered HTTP 401" in results[0].label


def test_console_scope_limits_accounts(tmp_path: Path) -> None:
    config = _console_config(tmp_path)
    factory = MagicMock(return_value=_api_client([]))

    results = check_console(config, "Org1", api_client_factory=factory)

    assert [r.subject for r in results] == ["live.console.Org1"]
    factory.assert_called_once_with(config, scope="Org1")


def test_console_without_account_is_skipped(tmp_path: Path) -> None:
    config = _config(tmp_path, {})

    results = check_console(config, None)

    assert [(r.status, r.label) for r in results] == [
        (CheckStatus.SKIPPED, "No Console account configured")
    ]


def test_console_agent_failure_is_error(tmp_path: Path) -> None:
    config = _console_config(tmp_path)
    agent = MagicMock(spec=ConsoleAgentClient)
    agent.about.side_effect = _http_error(502)

    results = check_console(
        config,
        "Org1",
        api_client_factory=MagicMock(return_value=_api_client([_agent("a1", "active")])),
        agent_client_factory=MagicMock(return_value=agent),
    )

    failed = next(r for r in results if r.subject.endswith("a1"))
    assert failed.status is CheckStatus.ERROR
    assert failed.label.endswith("HTTP 502")
    assert failed.hint == "Check the service state and re-run."
    assert SENTINEL not in _rendered(results)


# --- Digital Advisor ---

PAT = "PLACEHOLDER-pat-token"
OLD_REFRESH = "PLACEHOLDER-old-refresh"
NEW_REFRESH = "PLACEHOLDER-new-refresh"
NEW_ACCESS = make_jwt(time.time() + 7200, {"tag": "new"})
OK_BODY = {"clusters": {"cursor": None}}
PERSIST = "pynetappfoundry.clients.digitaladvisor.api.make_token_persister"


def _da_config(
    tmp_path: Path, *, pat: bool = False, access: str | None = None, both: bool = False
) -> Config:
    lines = ["[general]"]
    if pat or both:
        lines.append(f'personal_access_token = "{PAT}"')
    if not pat:
        lines.append(f'refresh_token = "{OLD_REFRESH}"')
        if access is not None:
            lines.append(f'access_token = "{access}"')
    return _config(tmp_path, {"digitaladvisorapi.toml": "\n".join(lines) + "\n"})


def _token_ok() -> requests.Response:
    return response(200, {"access_token": NEW_ACCESS, "refresh_token": NEW_REFRESH})


def _no_token_in(results: list[CheckResult], *tokens: str) -> None:
    text = _rendered(results)
    for token in (PAT, OLD_REFRESH, NEW_REFRESH, NEW_ACCESS, *tokens):
        assert token not in text


def _posted_urls(session: MagicMock) -> list[str]:
    return [c.args[0] for c in session.post.call_args_list]


def test_da_pat_probes_once_and_never_refreshes(tmp_path: Path) -> None:
    config = _da_config(tmp_path, pat=True)
    session = session_with(gql(OK_BODY))

    results = check_digitaladvisor(config, None, session=session)

    assert [(r.subject, r.status) for r in results] == [("live.digitaladvisor", CheckStatus.OK)]
    assert "personal access token" in results[0].label
    assert _posted_urls(session) == [config.get_digital_advisor_api_settings().graphql_url]
    _no_token_in(results)


def test_da_unexpired_access_token_is_sent_without_refresh_or_write(tmp_path: Path) -> None:
    access = make_jwt(time.time() + 3600, {"tag": "stored"})
    config = _da_config(tmp_path, access=access)
    session = session_with(gql(OK_BODY))

    with patch(PERSIST) as persister:
        results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.OK
    assert "no refresh" in results[0].label
    assert results == [
        CheckResult(
            "live.digitaladvisor",
            CheckStatus.OK,
            "Digital Advisor: token works (stored access token; no refresh)",
        )
    ]
    assert results[0].hint is None
    assert session.post.call_count == 1
    assert session.post.call_args.kwargs["headers"]["Authorization"].endswith(access)
    persister.return_value.assert_not_called()
    _no_token_in(results, access)


@pytest.mark.parametrize("access", [None, make_jwt(1.0)])
def test_da_missing_or_expired_token_refreshes_and_writes_back(
    tmp_path: Path, access: str | None
) -> None:
    config = _da_config(tmp_path, access=access)
    settings = config.get_digital_advisor_api_settings()
    session = session_with(_token_ok(), gql(OK_BODY))

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.OK
    assert results[0].label == (
        "Digital Advisor: token works; the access token was missing or expired, so doctor "
        "refreshed it and wrote the rotated tokens to digitaladvisorapi.toml"
    )
    assert "missing or expired" in results[0].label
    assert "digitaladvisorapi.toml" in results[0].label
    assert _posted_urls(session) == [settings.token_url, settings.graphql_url]
    written = (tmp_path / "cfg" / "digitaladvisorapi.toml").read_text()
    assert NEW_REFRESH in written
    assert NEW_ACCESS in written
    assert OLD_REFRESH not in written
    _no_token_in(results, *([access] if access else []))


def test_da_write_back_failure_is_a_warning(tmp_path: Path) -> None:
    config = _da_config(tmp_path)
    session = session_with(_token_ok(), gql(OK_BODY))

    with patch(PERSIST, return_value=MagicMock(side_effect=TokenPersistError("path SECRET"))):
        results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.WARNING
    assert "TokenPersistError" in results[0].label
    assert "set-credential --setting digitaladvisorapi.refresh_token" in (results[0].hint or "")
    assert results == [
        CheckResult(
            "live.digitaladvisor",
            CheckStatus.WARNING,
            "Digital Advisor: token works, but the rotated tokens could not be written back "
            "(TokenPersistError)",
            hint="The stored refresh token may now be stale. Log in to the portal and run: "
            "nf config set-credential --setting digitaladvisorapi.refresh_token",
        )
    ]
    assert "SECRET" not in _rendered(results)
    _no_token_in(results)


def test_da_refresh_rejected_is_an_error_with_the_client_hint(tmp_path: Path) -> None:
    config = _da_config(tmp_path)
    session = session_with(response(401, {"message": SENTINEL}))

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.ERROR
    assert results[0].label == "Digital Advisor: token refresh failed"
    assert "Log in to the Digital Advisor portal" in (results[0].hint or "")
    assert session.post.call_count == 1
    assert SENTINEL not in _rendered(results)
    _no_token_in(results)


def test_da_rejected_unexpired_token_is_refreshed_once_and_retried(tmp_path: Path) -> None:
    access = make_jwt(time.time() + 3600, {"tag": "stored"})
    config = _da_config(tmp_path, access=access)
    settings = config.get_digital_advisor_api_settings()
    session = session_with(unauthenticated(), _token_ok(), gql(OK_BODY))

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.OK
    assert results[0].label == (
        "Digital Advisor: token works; the server rejected the stored access token, so doctor "
        "refreshed it and wrote the rotated tokens to digitaladvisorapi.toml"
    )
    assert "rejected the stored access token" in results[0].label
    assert results[0] == CheckResult("live.digitaladvisor", CheckStatus.OK, results[0].label)
    assert _posted_urls(session) == [
        settings.graphql_url,
        settings.token_url,
        settings.graphql_url,
    ]
    assert NEW_REFRESH in (tmp_path / "cfg" / "digitaladvisorapi.toml").read_text()
    _no_token_in(results, access)


def test_da_still_rejected_after_refresh_is_an_error(tmp_path: Path) -> None:
    access = make_jwt(time.time() + 3600, {"tag": "stored"})
    config = _da_config(tmp_path, access=access)
    session = session_with(unauthenticated(), _token_ok(), unauthenticated())

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.ERROR
    assert results[0].label == "Digital Advisor: token rejected (UNAUTHENTICATED)"
    assert "fresh refresh token" in (results[0].hint or "")
    assert "personal access token" not in (results[0].hint or "")
    assert results[0].hint == (
        "The access token was rejected, and so was the one doctor got by refreshing. "
        "Log in to the Digital Advisor portal, then store a fresh refresh token with: "
        "nf config set-credential --setting digitaladvisorapi.refresh_token"
    )
    assert session.post.call_count == 3
    _no_token_in(results, access)


def _stored() -> str:
    return make_jwt(time.time() + 3600, {"tag": "stored"})


def test_da_both_pat_works_without_token_request_or_write(tmp_path: Path) -> None:
    config = _da_config(tmp_path, both=True)
    before = (tmp_path / "cfg" / "digitaladvisorapi.toml").read_text()
    session = session_with(gql(OK_BODY))

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.OK
    assert "personal access token" in results[0].label
    assert session.post.call_count == 1
    assert (tmp_path / "cfg" / "digitaladvisorapi.toml").read_text() == before
    _no_token_in(results)


def test_da_both_pat_rejected_uses_stored_access_token_with_a_warning(tmp_path: Path) -> None:
    access = _stored()
    config = _da_config(tmp_path, both=True, access=access)
    before = (tmp_path / "cfg" / "digitaladvisorapi.toml").read_text()
    session = session_with(unauthenticated(), gql(OK_BODY))

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.WARNING
    assert "refresh_token fallback" in results[0].label
    assert "digitaladvisorapi.personal_access_token" in (results[0].hint or "")
    assert results == [
        CheckResult(
            "live.digitaladvisor",
            CheckStatus.WARNING,
            "Digital Advisor: token works via the refresh_token fallback "
            "(stored access token; no refresh)",
            hint=DA_PAT_RENEW_HINT,
        )
    ]
    assert session.post.call_count == 2
    assert (tmp_path / "cfg" / "digitaladvisorapi.toml").read_text() == before
    _no_token_in(results, access)


@pytest.mark.parametrize("access", [None, make_jwt(1.0)])
def test_da_both_pat_rejected_refreshes_and_writes_back(tmp_path: Path, access: str | None) -> None:
    config = _da_config(tmp_path, both=True, access=access)
    settings = config.get_digital_advisor_api_settings()
    session = session_with(unauthenticated(), _token_ok(), gql(OK_BODY))

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.WARNING
    assert results == [
        CheckResult(
            "live.digitaladvisor",
            CheckStatus.WARNING,
            "Digital Advisor: token works via the refresh_token fallback; the access token was "
            "missing or expired, so doctor refreshed it and wrote the rotated tokens to "
            "digitaladvisorapi.toml",
            hint=DA_PAT_RENEW_HINT,
        )
    ]
    assert "refresh_token fallback" in results[0].label
    assert "missing or expired" in results[0].label
    assert "digitaladvisorapi.toml" in results[0].label
    assert "digitaladvisorapi.personal_access_token" in (results[0].hint or "")
    assert _posted_urls(session) == [
        settings.graphql_url,
        settings.token_url,
        settings.graphql_url,
    ]
    written = (tmp_path / "cfg" / "digitaladvisorapi.toml").read_text()
    assert NEW_REFRESH in written
    assert OLD_REFRESH not in written
    _no_token_in(results, *([access] if access else []))


def test_da_both_write_back_failure_hint_has_both_commands(tmp_path: Path) -> None:
    config = _da_config(tmp_path, both=True)
    session = session_with(unauthenticated(), _token_ok(), gql(OK_BODY))

    with patch(PERSIST, return_value=MagicMock(side_effect=TokenPersistError("path SECRET"))):
        results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.WARNING
    assert "TokenPersistError" in results[0].label
    hint = results[0].hint or ""
    assert "digitaladvisorapi.refresh_token" in hint
    assert "digitaladvisorapi.personal_access_token" in hint
    assert hint == (
        "The stored refresh token may now be stale. Log in to the portal and run: "
        "nf config set-credential --setting digitaladvisorapi.refresh_token. "
        "The personal access token was rejected; renew it before the refresh token's 90-day "
        "login window ends: "
        "nf config set-credential --setting digitaladvisorapi.personal_access_token"
    )
    assert "SECRET" not in _rendered(results)
    _no_token_in(results)


def test_da_both_refresh_rejected_is_an_error_with_both_commands(tmp_path: Path) -> None:
    config = _da_config(tmp_path, both=True)
    session = session_with(unauthenticated(), response(401, {"message": SENTINEL}))

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.ERROR
    assert results[0].label == "Digital Advisor: token refresh failed"
    hint = results[0].hint or ""
    assert "digitaladvisorapi.refresh_token" in hint
    assert "digitaladvisorapi.personal_access_token" in hint
    assert SENTINEL not in _rendered(results)
    _no_token_in(results)


def test_da_both_rejected_after_refresh_is_an_error_with_both_commands(tmp_path: Path) -> None:
    access = _stored()
    config = _da_config(tmp_path, both=True, access=access)
    session = session_with(unauthenticated(), unauthenticated(), _token_ok(), unauthenticated())

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.ERROR
    assert results[0].label == "Digital Advisor: token rejected (UNAUTHENTICATED)"
    hint = results[0].hint or ""
    assert "digitaladvisorapi.refresh_token" in hint
    assert "digitaladvisorapi.personal_access_token" in hint
    assert hint == (
        "The personal access token was rejected, and so was the access token doctor got by "
        "refreshing. Log in to the Digital Advisor portal, then store a fresh refresh token "
        "with: nf config set-credential --setting digitaladvisorapi.refresh_token; also store "
        "a new personal access token with: "
        "nf config set-credential --setting digitaladvisorapi.personal_access_token"
    )
    _no_token_in(results, access)


def test_da_pat_rejected_has_the_pat_hint(tmp_path: Path) -> None:
    config = _da_config(tmp_path, pat=True)
    session = session_with(unauthenticated())

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.ERROR
    assert results[0].label == "Digital Advisor: token rejected (UNAUTHENTICATED)"
    assert "digitaladvisorapi.personal_access_token" in (results[0].hint or "")
    assert results == [
        CheckResult(
            "live.digitaladvisor",
            CheckStatus.ERROR,
            "Digital Advisor: token rejected (UNAUTHENTICATED)",
            ("Digital Advisor: token rejected (UNAUTHENTICATED)",),
            "The personal access token is probably expired (valid 1-90 days). Store a new one "
            "with: nf config set-credential --setting digitaladvisorapi.personal_access_token",
        )
    ]
    assert session.post.call_count == 1
    _no_token_in(results)


_DA_PROXY_HINT = "Check the address, the network path and any proxy."


@pytest.mark.parametrize(
    ("outcome", "expected", "hint"),
    [
        (
            response(503, {"errors": [{"message": SENTINEL}]}),
            "failed (DigitalAdvisorError)",
            "Check the service state and re-run with --debug.",
        ),
        (requests.ConnectionError(SENTINEL), "unreachable (ConnectionError)", _DA_PROXY_HINT),
        (requests.Timeout(SENTINEL), "unreachable (Timeout)", _DA_PROXY_HINT),
    ],
)
def test_da_failures_make_one_attempt(
    tmp_path: Path, outcome: requests.Response | BaseException, expected: str, hint: str
) -> None:
    config = _da_config(tmp_path, pat=True)
    session = session_with(outcome, outcome)

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.ERROR
    assert expected in results[0].label
    assert results[0].hint == hint
    assert session.post.call_count == 1
    assert SENTINEL not in _rendered(results)
    _no_token_in(results)


def test_da_query_error_shows_the_code_and_the_server_message(tmp_path: Path) -> None:
    config = _da_config(tmp_path, pat=True)
    body = {"errors": [{"message": SENTINEL, "extensions": {"code": "GRAPHQL_VALIDATION_FAILED"}}]}
    session = session_with(response(200, body))

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].label == "Digital Advisor: query rejected (GRAPHQL_VALIDATION_FAILED)"
    assert SENTINEL in (results[0].hint or "")
    assert "--debug" not in (results[0].hint or "")
    _no_token_in(results)


def test_da_query_error_without_message_has_a_generic_hint(tmp_path: Path) -> None:
    config = _da_config(tmp_path, pat=True)
    body = {"errors": [{"extensions": {"code": "BAD"}}]}
    session = session_with(response(200, body))

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.ERROR
    assert results[0].hint == "The server gave no error message."


def test_da_fallback_then_query_error_keeps_the_pat_renewal_hint(tmp_path: Path) -> None:
    config = _da_config(tmp_path, both=True, access=_stored())
    body = {"errors": [{"message": SENTINEL, "extensions": {"code": "BAD"}}]}
    session = session_with(unauthenticated(), response(200, body))

    results = check_digitaladvisor(config, None, session=session)

    assert results[0].status is CheckStatus.ERROR
    assert results[0].label == "Digital Advisor: query rejected (BAD)"
    hint = results[0].hint or ""
    assert SENTINEL in hint
    assert "digitaladvisorapi.personal_access_token" in hint
    _no_token_in(results)


def test_da_unconfigured_or_scoped_has_no_rows(tmp_path: Path) -> None:
    session = session_with()
    assert check_digitaladvisor(_config(tmp_path, {"inv.toml": DATA}), None, session=session) == []
    configured = _da_config(tmp_path, pat=True)
    assert check_digitaladvisor(configured, "Org1", session=session) == []
    session.post.assert_not_called()


def test_da_invalid_settings_use_the_configuration_error_path(tmp_path: Path) -> None:
    config = _config(tmp_path, {"digitaladvisorapi.toml": "[general]\ntimeout = 5\n"})

    results = check_digitaladvisor(config, None, session=session_with())

    assert results[0].status is CheckStatus.ERROR
    assert results[0].subject == "live.digitaladvisor"


def test_da_sends_only_read_only_queries(tmp_path: Path) -> None:
    config = _da_config(tmp_path)
    settings = config.get_digital_advisor_api_settings()
    session = session_with(_token_ok(), gql(OK_BODY))

    check_digitaladvisor(config, None, session=session)

    assert {c[0] for c in session.method_calls} == {"post"}
    graphql = [c for c in session.post.call_args_list if c.args[0] == settings.graphql_url]
    assert len(graphql) == 1
    for call in graphql:
        document = call.kwargs["json"]
        ensure_read_only(document["query"])
        assert document["query"] == PROBE_QUERY
    assert _posted_urls(session).count(settings.token_url) == 1


def test_run_live_checks_puts_digitaladvisor_last(tmp_path: Path) -> None:
    config = _da_config(tmp_path, pat=True)
    client = MagicMock()
    client.query.return_value = OK_BODY
    factory = MagicMock(return_value=client)

    sections = run_live_checks(
        config,
        apis=("digitaladvisor",),
        scope=None,
        clusters={},
        factories=Factories(digitaladvisor=factory),
    )

    assert [s.title for s in sections] == ["Digital Advisor"]
    factory.assert_called_once()
    client.query.assert_called_once_with(PROBE_QUERY)
    unconfigured = run_live_checks(
        _config(tmp_path / "x", {"inv.toml": DATA}),
        apis=("digitaladvisor",),
        scope=None,
        clusters={},
    )
    assert unconfigured == []


# --- run_live_checks ---


def test_run_live_checks_emits_skipped_row_when_scope_leaves_no_clusters(tmp_path: Path) -> None:
    config = _config(tmp_path, {"inv.toml": DATA + '[clusters.c1]\nip = "192.0.2.1"\n'})

    sections = run_live_checks(config, apis=("ontap",), scope="Org1", clusters={})

    assert [s.title for s in sections] == ["ONTAP"]
    row = sections[0].results[0]
    assert (row.subject, row.status, row.label) == (
        "live.ontap",
        CheckStatus.SKIPPED,
        "ONTAP: no clusters selected",
    )
    assert row.hint


def test_run_live_checks_no_clusters_configured_adds_no_row(tmp_path: Path) -> None:
    config = _config(tmp_path, {"inv.toml": DATA})

    assert run_live_checks(config, apis=("ontap",), scope=None, clusters={}) == []


def test_run_live_checks_sections_follow_apis(tmp_path: Path) -> None:
    config = _config(tmp_path, {"inv.toml": AIQUM_FILES["inv.toml"]})
    factories = Factories(aiqum=MagicMock(return_value=MagicMock()))

    sections = run_live_checks(
        config, apis=("aiqum", "ontap"), scope=None, clusters={}, factories=factories
    )

    assert [s.title for s in sections] == ["AIQUM"]


# --- GET at the wire ---


def test_every_request_is_a_get(tmp_path: Path) -> None:
    files = {
        "users.toml": (
            '[clusters]\nuser = "u"\nenc = "placeholder"\n\n'
            '[aiqums]\nuser = "u"\nenc = "placeholder"\n'
        ),
        "ontapapi.toml": '[general]\nbase_api_path = "/api"\n',
        "aiqumapi.toml": '[general]\nbase_api_path = "/api"\n',
        "diiapi.toml": (
            '[general]\napi_ro_token = "placeholder"\napi_rw_token = "placeholder-rw"\n'
            'base_url = "https://t.invalid"\n'
        ),
        "inv.toml": DATA + '[clusters.c1]\nip = "192.0.2.1"\n\n[aiqums.a1]\nip = "192.0.2.3"\n',
    }
    config = _config(tmp_path, files)
    for api in ("ontap", "aiqum", "dii"):
        target = tmp_path / "cfg" / "apis" / api
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / "docs" / "example-config" / "apis" / api / "all.json", target)
    methods: list[str] = []

    def fake_execute(self: Any, method: str, url: str, **kwargs: Any) -> requests.Response:
        methods.append(method)
        response = requests.Response()
        response.status_code = 200
        response._content = b'{"name": "c1"}'
        return response

    with patch(
        "pynetappfoundry.clients.openapi.APIWrapper._execute_request_with_retry", fake_execute
    ):
        sections = run_live_checks(
            config,
            apis=("ontap", "aiqum", "dii"),
            scope=None,
            clusters=config.get_clusters({}),
        )

    assert methods
    assert set(methods) == {"GET"}
    assert [s.title for s in sections] == ["ONTAP", "AIQUM", "DII"]
    assert all(r.status is CheckStatus.OK for s in sections for r in s.results), sections


def test_missing_spec_row_names_the_download_command(tmp_path: Path) -> None:
    config = _config(tmp_path, AIQUM_FILES)

    results = check_aiqum(config, "Org1", client_factory=MagicMock(side_effect=FileNotFoundError))

    assert results[0].hint is not None
    assert "nf config download --api aiqum" in results[0].hint


# --- ONTAP SSH (#1244) ---


def _ssh_config(user: tuple[str, str] = ("u", "p")) -> MagicMock:
    config = MagicMock()
    config.get_user.return_value = user
    config.get_trust_store.return_value = "TRUST"
    return config


def _ssh_factory(*, connect: Exception | None = None, run: Exception | None = None) -> MagicMock:
    cli = MagicMock()
    cli.connect.side_effect = connect
    cli.run_command.side_effect = run
    return MagicMock(return_value=cli)


def test_ssh_ok_runs_node_show_and_disconnects() -> None:
    factory = _ssh_factory()
    config = _ssh_config()

    results = check_ontap_ssh(config, CLUSTERS, client_factory=factory)

    assert [(r.subject, r.status, r.label) for r in results] == [
        ("live.ontap_ssh.c1", CheckStatus.OK, "c1: connected")
    ]
    config.get_user.assert_called_once_with("clusters", "c1")
    factory.assert_called_once_with("c1", "192.0.2.1", "u", "p", trust_store="TRUST")
    cli = factory.return_value
    cli.connect.assert_called_once_with()
    cli.run_command.assert_called_once_with("node show")
    cli.disconnect.assert_called_once_with()


def test_ssh_without_ip_is_an_error() -> None:
    factory = _ssh_factory()

    results = check_ontap_ssh(_ssh_config(), {"c1": {}}, client_factory=factory)

    assert results == [
        CheckResult(
            "live.ontap_ssh.c1",
            CheckStatus.ERROR,
            "c1: no ip configured; SSH not checked",
            ("c1: no ip configured; SSH not checked",),
            "Add `ip` to [clusters.c1].",
        )
    ]
    assert results[0].status is CheckStatus.ERROR
    assert results[0].label == "c1: no ip configured; SSH not checked"
    assert results[0].hint == "Add `ip` to [clusters.c1]."
    factory.assert_not_called()


def test_ssh_authentication_failure_hints_credentials() -> None:
    import paramiko

    factory = _ssh_factory(connect=paramiko.AuthenticationException(SENTINEL))

    (result,) = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=factory)

    assert result.status is CheckStatus.ERROR
    assert result.label == "c1: authentication failed"
    assert result.hint is not None
    assert "nf config set-credential --cluster c1" in result.hint
    assert SENTINEL not in _rendered([result])


@pytest.mark.parametrize("error", [TimeoutError(SENTINEL), OSError(SENTINEL)])
def test_ssh_unreachable(error: Exception) -> None:
    factory = _ssh_factory(connect=error)

    (result,) = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=factory)

    assert result.label == f"c1: unreachable ({type(error).__name__})"
    assert SENTINEL not in _rendered([result])


def test_ssh_no_valid_connections_is_unreachable() -> None:
    from paramiko.ssh_exception import NoValidConnectionsError

    error = NoValidConnectionsError({("192.0.2.1", 22): OSError(SENTINEL)})

    (result,) = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=_ssh_factory(connect=error))

    assert result.label == "c1: unreachable (NoValidConnectionsError)"


def test_ssh_identity_changed_uses_reset_hint() -> None:
    error = HostIdentityChangedError("192.0.2.1", Path("known"), "run the reset step")

    (result,) = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=_ssh_factory(connect=error))

    assert result.status is CheckStatus.ERROR
    assert result.label == "c1: identity changed"
    assert result.hint == "run the reset step"


def test_ssh_command_error_hides_output_and_disconnects() -> None:
    from pynetappfoundry.clients.ontap.cli import CLICommandError

    factory = _ssh_factory(run=CLICommandError(SENTINEL))

    (result,) = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=factory)

    assert result.status is CheckStatus.ERROR
    assert result.label == "c1: node show failed (CLICommandError)"
    assert SENTINEL not in _rendered([result])
    factory.return_value.disconnect.assert_called_once_with()


def test_ssh_command_timeout() -> None:
    from pynetappfoundry.clients.ontap.cli import CLITimeoutError

    factory = _ssh_factory(run=CLITimeoutError(SENTINEL, 5.0))

    (result,) = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=factory)

    assert result.label == "c1: node show timed out"
    assert SENTINEL not in _rendered([result])


def test_ssh_generic_error_shows_class_name_only() -> None:
    (result,) = check_ontap_ssh(
        _ssh_config(), CLUSTERS, client_factory=_ssh_factory(run=ValueError(SENTINEL))
    )

    assert result.label == "c1: failed (ValueError)"
    assert SENTINEL not in _rendered([result])


def test_ssh_disconnect_failure_does_not_change_result() -> None:
    factory = _ssh_factory()
    factory.return_value.disconnect.side_effect = RuntimeError(SENTINEL)

    (result,) = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=factory)

    assert result.status is CheckStatus.OK


def test_ssh_configuration_error_skips_factory() -> None:
    config = _ssh_config()
    config.get_user.side_effect = ConfigurationError("no user for c1")
    factory = _ssh_factory()

    (result,) = check_ontap_ssh(config, CLUSTERS, client_factory=factory)

    assert result.status is CheckStatus.ERROR
    assert result.label == "c1: no user for c1"
    assert result.hint == "See nf config validate."
    factory.assert_not_called()


@pytest.mark.parametrize(
    ("ssh", "apis", "titles"),
    [
        (True, ("ontap",), ["ONTAP", "ONTAP SSH"]),
        (False, ("ontap",), ["ONTAP"]),
        (True, ("aiqum",), ["AIQUM"]),
    ],
)
def test_run_live_checks_ssh_section(
    tmp_path: Path, ssh: bool, apis: tuple[str, ...], titles: list[str]
) -> None:
    config = _config(tmp_path, {"inv.toml": AIQUM_FILES["inv.toml"]})
    ssh_factory = _ssh_factory()
    factories = Factories(
        ontap=_ontap_factory(response={"name": "c1"}),
        ontap_ssh=ssh_factory,
        aiqum=MagicMock(return_value=MagicMock()),
    )
    with patch.object(Config, "get_user", return_value=("u", "p")):
        sections = run_live_checks(
            config, apis=apis, scope=None, clusters=CLUSTERS, factories=factories, ssh=ssh
        )

    assert [s.title for s in sections] == titles


def test_missing_spec_without_api_names_the_digitaladvisor_download() -> None:
    _, hint, _ = _failure(FileNotFoundError())

    assert hint is not None
    assert "nf config download --api digitaladvisor" in hint
    assert hint == (
        "Run: nf config download --api digitaladvisor; see docs/getting-started/configuration.md."
    )


# --- Mutation triage (#1283) ---

LIVE_LOGGER = "pynetappfoundry.doctor.live"
SET_RO_FORBIDDEN = "The account authenticated but lacks permission for this read-only request."
SERVICE_HINT = "Check the service state and re-run."
DA_PAT_RENEW_HINT = (
    "The personal access token was rejected; renew it before the refresh token's 90-day "
    "login window ends: nf config set-credential --setting digitaladvisorapi.personal_access_token"
)


def _live_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == LIVE_LOGGER]


def _summaries(records: list[logging.LogRecord]) -> list[tuple[str, int, str]]:
    return [(r.name, r.levelno, r.getMessage()) for r in records]


# G1: _chain, _failure and _failed_row


def test_chain_follows_context_to_identity_change() -> None:
    identity = HostIdentityChangedError("192.0.2.1", Path("known"), "run the reset step")
    error = RuntimeError(SENTINEL)
    error.__context__ = identity
    assert error.__cause__ is None

    results = check_ontap(MagicMock(), CLUSTERS, client_factory=_ontap_factory(error=error))

    assert results == [
        CheckResult(
            "live.ontap.c1",
            CheckStatus.ERROR,
            "c1: identity changed",
            ("c1: identity changed",),
            "run the reset step",
        )
    ]


def test_failure_http_403_describes_the_whole_tuple() -> None:
    assert _failure(_http_error(403)) == ("HTTP 403", SET_RO_FORBIDDEN, CheckStatus.ERROR)


def test_failure_http_401_describes_the_whole_tuple() -> None:
    assert _failure(_http_error(401)) == (
        "HTTP 401",
        "Check the stored credentials.",
        CheckStatus.ERROR,
    )


def test_failure_http_error_without_response_has_the_service_hint() -> None:
    assert _failure(requests.HTTPError("x"))[1:] == (SERVICE_HINT, CheckStatus.ERROR)


def test_failure_http_error_without_response_label_is_not_http_none() -> None:
    assert _failure(requests.HTTPError("x"))[0] == "HTTP error (no response)"


def test_ontap_403_is_an_error_with_both_hints() -> None:
    results = check_ontap(
        MagicMock(), CLUSTERS, client_factory=_ontap_factory(error=_http_error(403))
    )

    assert results == [
        CheckResult(
            "live.ontap.c1",
            CheckStatus.ERROR,
            "c1: HTTP 403",
            ("c1: HTTP 403",),
            f"{SET_RO_FORBIDDEN} Set them with: nf config set-credential --cluster c1 --user USER",
        )
    ]


def test_dii_tenant_403_hint_appends_the_store_command(tmp_path: Path) -> None:
    config = _config(tmp_path, DII_FILES)

    results = check_dii(
        config, None, client_factory=MagicMock(return_value=_dii_client(_http_error(403)))
    )

    assert results[0].hint == (
        f"{SET_RO_FORBIDDEN} Store the token with: nf config set-credential "
        "--type cloudinsights --name t1 --user token"
    )


def test_ontap_runtime_error_is_logged_with_its_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    error = RuntimeError(SENTINEL)

    with caplog.at_level(logging.DEBUG, logger=LIVE_LOGGER):
        check_ontap(MagicMock(), CLUSTERS, client_factory=_ontap_factory(error=error))

    records = _live_records(caplog)
    assert _summaries(records) == [(LIVE_LOGGER, logging.DEBUG, "Live check failed")]
    assert records[0].exc_info is not None
    assert records[0].exc_info[1] is error


# G2: check_ontap


def test_ontap_missing_spec_is_an_error_with_the_download_hint() -> None:
    results = check_ontap(
        MagicMock(), CLUSTERS, client_factory=_ontap_factory(error=FileNotFoundError())
    )

    assert results == [
        CheckResult(
            "live.ontap.c1",
            CheckStatus.ERROR,
            "c1: spec file missing",
            ("c1: spec file missing",),
            spec_download_hint("ontap"),
        )
    ]


def test_ontap_probes_every_cluster_after_a_failure() -> None:
    client = MagicMock()
    client.call_endpoint.side_effect = [_http_error(500), {"name": "c2"}]
    clusters = {"c1": {"ip": "192.0.2.1"}, "c2": {"ip": "192.0.2.2"}}

    results = check_ontap(MagicMock(), clusters, client_factory=MagicMock(return_value=client))

    assert [(r.subject, r.status, r.label) for r in results] == [
        ("live.ontap.c1", CheckStatus.ERROR, "c1: HTTP 500"),
        ("live.ontap.c2", CheckStatus.OK, "c2: connected"),
    ]


# G3: check_ontap_ssh and _ssh_failure


def test_ssh_default_factory_is_the_ontap_cli() -> None:
    with patch("pynetappfoundry.clients.ontap.cli.ONTAPCLI") as cli_class:
        results = check_ontap_ssh(_ssh_config(), CLUSTERS)

    assert [(r.subject, r.status, r.label) for r in results] == [
        ("live.ontap_ssh.c1", CheckStatus.OK, "c1: connected")
    ]
    cli_class.assert_called_once_with("c1", "192.0.2.1", "u", "p", trust_store="TRUST")


def test_ssh_checks_every_cluster_after_a_skipped_one() -> None:
    clusters: dict[str, dict[str, Any]] = {"c0": {}, "c1": {"ip": "192.0.2.1"}}

    results = check_ontap_ssh(_ssh_config(), clusters, client_factory=_ssh_factory())

    assert [r.subject for r in results] == ["live.ontap_ssh.c0", "live.ontap_ssh.c1"]
    assert results[1].status is CheckStatus.OK


def test_ssh_authentication_failure_row() -> None:
    import paramiko

    factory = _ssh_factory(connect=paramiko.AuthenticationException(SENTINEL))

    results = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=factory)

    assert results == [
        CheckResult(
            "live.ontap_ssh.c1",
            CheckStatus.ERROR,
            "c1: authentication failed",
            ("c1: authentication failed",),
            "Set them with: nf config set-credential --cluster c1 --user USER",
        )
    ]


def test_ssh_timeout_row() -> None:
    factory = _ssh_factory(connect=TimeoutError(SENTINEL))

    results = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=factory)

    assert results == [
        CheckResult(
            "live.ontap_ssh.c1",
            CheckStatus.ERROR,
            "c1: unreachable (TimeoutError)",
            ("c1: unreachable (TimeoutError)",),
            "Check the ip, that SSH (port 22) is reachable, and any firewall.",
        )
    ]


def test_ssh_command_timeout_row() -> None:
    from pynetappfoundry.clients.ontap.cli import CLITimeoutError

    factory = _ssh_factory(run=CLITimeoutError(SENTINEL, 5.0))

    results = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=factory)

    assert results == [
        CheckResult(
            "live.ontap_ssh.c1",
            CheckStatus.ERROR,
            "c1: node show timed out",
            ("c1: node show timed out",),
            "Re-run, and check the cluster load.",
        )
    ]


def test_ssh_command_error_row() -> None:
    from pynetappfoundry.clients.ontap.cli import CLICommandError

    factory = _ssh_factory(run=CLICommandError(SENTINEL))

    results = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=factory)

    assert results == [
        CheckResult(
            "live.ontap_ssh.c1",
            CheckStatus.ERROR,
            "c1: node show failed (CLICommandError)",
            ("c1: node show failed (CLICommandError)",),
            "The account logged in but `node show` failed; check its role.",
        )
    ]


def test_ssh_other_ssh_exception_row() -> None:
    import paramiko

    factory = _ssh_factory(run=paramiko.SSHException(SENTINEL))

    results = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=factory)

    assert results == [
        CheckResult(
            "live.ontap_ssh.c1",
            CheckStatus.ERROR,
            "c1: SSH error (SSHException)",
            ("c1: SSH error (SSHException)",),
            "Re-run with --debug for the traceback.",
        )
    ]


def test_ssh_identity_change_behind_an_ssh_exception() -> None:
    import paramiko

    error = paramiko.SSHException(SENTINEL)
    error.__cause__ = HostIdentityChangedError("192.0.2.1", Path("known"), "run the reset step")

    results = check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=_ssh_factory(connect=error))

    assert results[0].label == "c1: identity changed"
    assert results[0].hint == "run the reset step"


def test_ssh_disconnect_failure_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    factory = _ssh_factory()
    error = RuntimeError(SENTINEL)
    factory.return_value.disconnect.side_effect = error

    with caplog.at_level(logging.DEBUG, logger=LIVE_LOGGER):
        check_ontap_ssh(_ssh_config(), CLUSTERS, client_factory=factory)

    records = _live_records(caplog)
    assert _summaries(records) == [(LIVE_LOGGER, logging.DEBUG, "SSH disconnect failed")]
    assert records[0].exc_info is not None
    assert records[0].exc_info[1] is error


def test_ssh_configuration_error_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    config = _ssh_config()
    config.get_user.side_effect = ConfigurationError("no user for c1")

    with caplog.at_level(logging.DEBUG, logger=LIVE_LOGGER):
        check_ontap_ssh(config, CLUSTERS, client_factory=_ssh_factory())

    assert _live_records(caplog) == []


# G5: check_dii and _check_dii_rw


def test_dii_scope_selects_only_the_scoped_tenants(tmp_path: Path) -> None:
    files = {
        "inv.toml": DATA + '[cloudinsights.t1]\nbase_url = "https://t1.invalid"\n',
        "Org1/scope.toml": "",
        "Org1/inv.toml": DATA + '[cloudinsights.t2]\nbase_url = "https://t2.invalid"\n',
    }
    config = _config(tmp_path, files)

    results = check_dii(config, "Org1", client_factory=MagicMock(return_value=_dii_client()))

    assert [r.subject for r in results] == ["live.dii.t2"]


def test_dii_without_tenants_or_general_probes_nothing(tmp_path: Path) -> None:
    config = _config(tmp_path, {"inv.toml": DATA})
    factory = MagicMock()

    assert check_dii(config, None, client_factory=factory) == []
    factory.assert_not_called()


def test_dii_rw_general_asks_for_settings_without_a_tenant() -> None:
    config = MagicMock()
    config.get_dii_api_settings.return_value = MagicMock(api_rw_token=None)

    row = _check_dii_rw(config, None, "general", None, None)

    config.get_dii_api_settings.assert_called_once_with()
    assert row is not None
    assert row.subject == "live.dii.general.rw"


def test_dii_rw_absent_general_row(tmp_path: Path) -> None:
    config = _config(tmp_path, {"diiapi.toml": RO_GENERAL})

    results = check_dii(config, None, client_factory=_rw_factory())

    assert results[1] == CheckResult(
        "live.dii.general.rw",
        CheckStatus.SKIPPED,
        "general read-write key: not set",
        hint="Optional, needed only for DII writes. Set it with: "
        "nf config set-credential --setting diiapi.api_rw_token",
    )


def test_dii_rw_missing_spec_is_an_error(tmp_path: Path) -> None:
    config = _config(tmp_path, {"diiapi.toml": RW_GENERAL})

    results = check_dii(config, None, client_factory=_rw_factory(rw_error=FileNotFoundError()))

    assert results[1] == CheckResult(
        "live.dii.general.rw",
        CheckStatus.ERROR,
        "general read-write key: spec file missing",
        ("general read-write key: spec file missing",),
        spec_download_hint("dii"),
    )


# G6: _RecordingProvider


def test_recording_provider_private_names_are_not_delegated() -> None:
    rec = _RecordingProvider(MagicMock(refreshable=True), [])

    with pytest.raises(AttributeError) as info:
        rec._secret  # noqa: B018  # attribute access is the behavior under test

    assert info.value.args == ("_secret",)


def test_recording_provider_without_credential_records_no_refresh() -> None:
    inner = MagicMock(spec=["get_token", "invalidate", "refreshable"])
    inner.get_token.return_value = "tok"
    rec = _RecordingProvider(inner, [])

    assert rec.get_token() == "tok"
    assert rec.first_refresh_call is None


# G7: _digitaladvisor_failure


def test_da_failure_pat_rejection_tuple() -> None:
    assert _digitaladvisor_failure(
        DigitalAdvisorAuthError("x"), refresh_mode=False, refresh_failed=False
    ) == (
        "token rejected (UNAUTHENTICATED)",
        "The personal access token is probably expired (valid 1-90 days). Store a new one with: "
        "nf config set-credential --setting digitaladvisorapi.personal_access_token",
        CheckStatus.ERROR,
    )


def test_da_query_error_joins_codes_and_messages(tmp_path: Path) -> None:
    config = _da_config(tmp_path, pat=True)
    body = {
        "errors": [
            {"message": "m1", "extensions": {"code": "A"}},
            {"message": "m2", "extensions": {"code": "B"}},
        ]
    }

    results = check_digitaladvisor(config, None, session=session_with(response(200, body)))

    assert results[0].label == "Digital Advisor: query rejected (A, B)"
    assert results[0].hint == "The server said: m1; m2"


def test_da_query_error_without_a_code(tmp_path: Path) -> None:
    config = _da_config(tmp_path, pat=True)
    body = {"errors": [{"message": "m"}]}

    results = check_digitaladvisor(config, None, session=session_with(response(200, body)))

    assert results[0].label == "Digital Advisor: query rejected (no code)"


def test_da_client_error_is_logged_with_its_traceback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config = _da_config(tmp_path, pat=True)
    err = DigitalAdvisorError("x")
    client = MagicMock()
    client.query.side_effect = err

    with caplog.at_level(logging.DEBUG, logger=LIVE_LOGGER):
        check_digitaladvisor(
            config, None, client_factory=MagicMock(return_value=client), session=session_with()
        )

    records = _live_records(caplog)
    assert _summaries(records) == [
        (LIVE_LOGGER, logging.DEBUG, "Digital Advisor live check failed")
    ]
    assert records[0].exc_info is not None
    assert records[0].exc_info[1] is err


def test_da_factory_configuration_error_row(tmp_path: Path) -> None:
    config = _da_config(tmp_path, pat=True)
    factory = MagicMock(side_effect=ConfigurationError("bad config"))

    results = check_digitaladvisor(config, None, client_factory=factory, session=session_with())

    assert results == [
        CheckResult(
            "live.digitaladvisor",
            CheckStatus.ERROR,
            "Digital Advisor: bad config",
            ("Digital Advisor: bad config",),
            "See nf config validate.",
        )
    ]


# G8: check_digitaladvisor


def test_da_default_session_and_factory_arguments(tmp_path: Path) -> None:
    config = _da_config(tmp_path, pat=True)
    factory = MagicMock()

    with patch("pynetappfoundry.doctor.live.requests.Session") as session_class:
        check_digitaladvisor(config, None, client_factory=factory)

    factory.assert_called_once_with(
        config,
        token_provider=ANY,
        session=session_class.return_value,
        retry_config=RetryConfig(enabled=False),
    )


def test_da_missing_spec_is_an_error_with_the_download_hint(tmp_path: Path) -> None:
    config = _da_config(tmp_path, pat=True)
    factory = MagicMock(side_effect=FileNotFoundError())

    results = check_digitaladvisor(config, None, client_factory=factory, session=session_with())

    assert results == [
        CheckResult(
            "live.digitaladvisor",
            CheckStatus.ERROR,
            "Digital Advisor: spec file missing",
            ("Digital Advisor: spec file missing",),
            "Run: nf config download --api digitaladvisor; "
            "see docs/getting-started/configuration.md.",
        )
    ]


def test_da_fallback_with_an_empty_failure_hint_uses_the_renewal_hint(tmp_path: Path) -> None:
    config = _da_config(tmp_path, pat=True)
    client = MagicMock()
    client.query.side_effect = HostIdentityChangedError("h", Path("k"), "")
    provider = MagicMock(refreshable=False, fell_back=True)

    with patch(
        "pynetappfoundry.clients.digitaladvisor.api.build_token_provider", return_value=provider
    ):
        results = check_digitaladvisor(
            config, None, client_factory=MagicMock(return_value=client), session=session_with()
        )

    assert results == [
        CheckResult(
            "live.digitaladvisor",
            CheckStatus.ERROR,
            "Digital Advisor: identity changed",
            ("Digital Advisor: identity changed",),
            DA_PAT_RENEW_HINT,
        )
    ]


# G9: check_console


def test_console_configuration_error_row(tmp_path: Path) -> None:
    config = MagicMock()
    config.console_account_scopes.side_effect = ConfigurationError("bad console")

    results = check_console(config, None)

    assert results == [
        CheckResult(
            "live.console",
            CheckStatus.ERROR,
            "Console: bad console",
            ("Console: bad console",),
            "See nf config validate.",
        )
    ]


def test_console_without_account_whole_row(tmp_path: Path) -> None:
    results = check_console(_config(tmp_path, {}), None)

    assert results == [
        CheckResult("live.console", CheckStatus.SKIPPED, "No Console account configured")
    ]


def test_console_default_factories_are_the_console_clients(tmp_path: Path) -> None:
    config = _config(tmp_path, {"consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n'})
    api = _api_client([_agent("a1", "active")])
    agent = MagicMock(spec=ConsoleAgentClient)

    with (
        patch("pynetappfoundry.clients.console.api.ConsoleAPIClient", return_value=api) as api_cls,
        patch(
            "pynetappfoundry.clients.console.agent.ConsoleAgentClient", return_value=agent
        ) as agent_cls,
    ):
        results = check_console(config, None)

    assert [(r.subject, r.status, r.label) for r in results] == [
        ("live.console.root", CheckStatus.OK, "root: token works, 1 organization(s)"),
        ("live.console.root.org-1.a1", CheckStatus.OK, "root/Org Name/name-a1: reachable"),
    ]
    api_cls.assert_called_once_with(config)
    agent_cls.assert_called_once()


def test_console_rows_and_call_arguments(tmp_path: Path) -> None:
    config = _config(tmp_path, {"consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n'})
    api = _api_client([_agent("a-active", "active"), _agent("a-off", "inactive")])
    agent = MagicMock(spec=ConsoleAgentClient)
    api_factory = MagicMock(return_value=api)
    agent_factory = MagicMock(return_value=agent)

    results = check_console(
        config, None, api_client_factory=api_factory, agent_client_factory=agent_factory
    )

    assert results == [
        CheckResult("live.console.root", CheckStatus.OK, "root: token works, 1 organization(s)"),
        CheckResult(
            "live.console.root.org-1.a-active",
            CheckStatus.OK,
            "root/Org Name/name-a-active: reachable",
        ),
        CheckResult(
            "live.console.root.org-1.a-off",
            CheckStatus.WARNING,
            "root/Org Name/name-a-off: inactive in Console; not probed",
            hint="Start the agent in Console, then re-run.",
        ),
    ]
    api_factory.assert_called_once_with(config)
    api.list_agents.assert_called_once_with("org-1")
    agent_factory.assert_called_once_with(
        config, "a-active", token_provider=api.service_token_provider, scope=None
    )


def test_console_probes_an_active_agent_listed_after_an_inactive_one(tmp_path: Path) -> None:
    config = _config(tmp_path, {"consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n'})
    api = _api_client([_agent("a-off", "inactive"), _agent("a-active", "active")])
    agent_factory = MagicMock(return_value=MagicMock(spec=ConsoleAgentClient))

    results = check_console(
        config,
        None,
        api_client_factory=MagicMock(return_value=api),
        agent_client_factory=agent_factory,
    )

    assert [(r.subject, r.status) for r in results][1:] == [
        ("live.console.root.org-1.a-off", CheckStatus.WARNING),
        ("live.console.root.org-1.a-active", CheckStatus.OK),
    ]


def test_console_org_without_a_name_is_shown_by_id(tmp_path: Path) -> None:
    config = _config(tmp_path, {"consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n'})
    api = _api_client([_agent("a1", "active")])
    api.list_organizations.return_value = [_org(name=None)]

    results = check_console(
        config,
        None,
        api_client_factory=MagicMock(return_value=api),
        agent_client_factory=MagicMock(return_value=MagicMock(spec=ConsoleAgentClient)),
    )

    assert results[1].label == "root/org-1/name-a1: reachable"


def test_console_agent_failure_whole_row_and_scope(tmp_path: Path) -> None:
    config = _console_config(tmp_path)
    api = _api_client([_agent("a1", "active")])
    agent = MagicMock(spec=ConsoleAgentClient)
    agent.about.side_effect = _http_error(502)
    agent_factory = MagicMock(return_value=agent)

    results = check_console(
        config,
        "Org1",
        api_client_factory=MagicMock(return_value=api),
        agent_client_factory=agent_factory,
    )

    agent_factory.assert_called_once_with(
        config, "a1", token_provider=api.service_token_provider, scope="Org1"
    )
    assert results[1] == CheckResult(
        "live.console.Org1.org-1.a1",
        CheckStatus.ERROR,
        "Org1/Org Name/name-a1: HTTP 502",
        ("Org1/Org Name/name-a1: HTTP 502",),
        SERVICE_HINT,
    )


def test_console_agent_missing_spec_is_an_error(tmp_path: Path) -> None:
    config = _console_config(tmp_path)
    agent = MagicMock(spec=ConsoleAgentClient)
    agent.about.side_effect = FileNotFoundError()

    results = check_console(
        config,
        "Org1",
        api_client_factory=MagicMock(return_value=_api_client([_agent("a1", "active")])),
        agent_client_factory=MagicMock(return_value=agent),
    )

    assert results[1] == CheckResult(
        "live.console.Org1.org-1.a1",
        CheckStatus.ERROR,
        "Org1/Org Name/name-a1: spec file missing",
        ("Org1/Org Name/name-a1: spec file missing",),
        spec_download_hint("console"),
    )


def test_console_account_http_401_row(tmp_path: Path) -> None:
    config = _config(tmp_path, {"consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n'})

    results = check_console(
        config, None, api_client_factory=MagicMock(side_effect=_http_error(401))
    )

    assert results == [
        CheckResult(
            "live.console.root",
            CheckStatus.ERROR,
            "root: HTTP 401",
            ("root: HTTP 401",),
            "Check consoleapi.toml and the stored credentials.",
        )
    ]


def test_console_account_missing_spec_row(tmp_path: Path) -> None:
    config = _config(tmp_path, {"consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n'})

    results = check_console(
        config, None, api_client_factory=MagicMock(side_effect=FileNotFoundError())
    )

    assert results == [
        CheckResult(
            "live.console.root",
            CheckStatus.ERROR,
            "root: spec file missing",
            ("root: spec file missing",),
            spec_download_hint("console"),
        )
    ]


def test_console_org_listing_failure_does_not_stop_the_next_org(tmp_path: Path) -> None:
    config = _config(tmp_path, {"consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n'})
    api = _api_client([])
    api.list_organizations.return_value = [_org("org-1"), _org("org-2")]
    api.list_agents.side_effect = [_http_error(500), [_agent("a1", "active")]]

    results = check_console(
        config,
        None,
        api_client_factory=MagicMock(return_value=api),
        agent_client_factory=MagicMock(return_value=MagicMock(spec=ConsoleAgentClient)),
    )

    assert results[1:] == [
        CheckResult(
            "live.console.root.org-1",
            CheckStatus.ERROR,
            "root/Org Name: HTTP 500",
            ("root/Org Name: HTTP 500",),
            SERVICE_HINT,
        ),
        CheckResult(
            "live.console.root.org-2.a1", CheckStatus.OK, "root/Org Name/name-a1: reachable"
        ),
    ]


def test_console_org_listing_missing_spec_is_an_error(tmp_path: Path) -> None:
    config = _config(tmp_path, {"consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n'})
    api = _api_client([])
    api.list_agents.side_effect = FileNotFoundError()

    results = check_console(config, None, api_client_factory=MagicMock(return_value=api))

    assert results[1] == CheckResult(
        "live.console.root.org-1",
        CheckStatus.ERROR,
        "root/Org Name: spec file missing",
        ("root/Org Name: spec file missing",),
        spec_download_hint("console"),
    )


# G10: run_live_checks


def test_run_live_checks_scoped_passes_config_scope_and_factories(tmp_path: Path) -> None:
    files = {
        "inv.toml": DATA
        + '[aiqums.a1]\nip = "192.0.2.3"\n\n[cloudinsights.t1]\nbase_url = "https://t1.invalid"\n',
        "Org1/scope.toml": "",
        "Org1/inv.toml": DATA
        + '[aiqums.a2]\nip = "192.0.2.4"\n\n[cloudinsights.t2]\nbase_url = "https://t2.invalid"\n',
        "consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n',
        "Org1/consoleapi.toml": '[general]\nuser_token = "placeholder-token"\n',
        "digitaladvisorapi.toml": f'[general]\npersonal_access_token = "{PAT}"\n',
    }
    config = _config(tmp_path, files)
    api = _api_client([_agent("a1", "active")])
    f = Factories(
        ontap=_ontap_factory(response={"name": "c1"}),
        ontap_ssh=_ssh_factory(),
        aiqum=MagicMock(return_value=MagicMock()),
        dii=MagicMock(return_value=_dii_client()),
        console_api=MagicMock(return_value=api),
        console_agent=MagicMock(return_value=MagicMock(spec=ConsoleAgentClient)),
        digitaladvisor=MagicMock(),
    )
    real_clients = [
        "pynetappfoundry.clients.ontap.probe.ONTAPAPIClient",
        "pynetappfoundry.clients.ontap.cli.ONTAPCLI",
        "pynetappfoundry.clients.aiqum.api.AIQUMAPIClient",
        "pynetappfoundry.clients.dii.api.DIIAPIClient",
        "pynetappfoundry.clients.console.api.ConsoleAPIClient",
        "pynetappfoundry.clients.console.agent.ConsoleAgentClient",
        "pynetappfoundry.clients.digitaladvisor.api.DigitalAdvisorAPIClient",
    ]
    with ExitStack() as stack:
        for target in real_clients:
            stack.enter_context(
                patch(target, MagicMock(side_effect=AssertionError("real client built")))
            )
        stack.enter_context(patch.object(Config, "get_user", return_value=("u", "p")))
        sections = run_live_checks(config, scope="Org1", clusters=CLUSTERS, factories=f, ssh=True)

    assert [(s.title, [(r.subject, r.status, r.label) for r in s.results]) for s in sections] == [
        ("ONTAP", [("live.ontap.c1", CheckStatus.OK, "c1: connected")]),
        ("ONTAP SSH", [("live.ontap_ssh.c1", CheckStatus.OK, "c1: connected")]),
        ("AIQUM", [("live.aiqum.a2", CheckStatus.OK, "a2: connected")]),
        ("DII", [("live.dii.t2", CheckStatus.OK, "t2: connected")]),
        (
            "Console (live)",
            [
                (
                    "live.console.Org1",
                    CheckStatus.OK,
                    "Org1: token works, 1 organization(s)",
                ),
                (
                    "live.console.Org1.org-1.a1",
                    CheckStatus.OK,
                    "Org1/Org Name/name-a1: reachable",
                ),
            ],
        ),
    ]
    f.aiqum.assert_called_once_with("a2", config)  # type: ignore[union-attr]
    f.dii.assert_called_once_with(config, "t2")  # type: ignore[union-attr]
    f.console_api.assert_called_once_with(config, scope="Org1")  # type: ignore[union-attr]
    f.digitaladvisor.assert_not_called()  # type: ignore[union-attr]
