"""Tests for ``doit spec_fetch`` protocol and password handling (#1350).

Every network call is mocked; no test contacts a real system.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tools.doit import codegen as doit_codegen
from tools.scripts import fetch_occm_spec

_ENV = doit_codegen._PASSWORD_ENV
_KEY_ENV = doit_codegen._API_KEY_ENV


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(_ENV, raising=False)
    monkeypatch.delenv(_KEY_ENV, raising=False)
    monkeypatch.setattr(doit_codegen, "_SPEC_DIR", tmp_path / "apis")


def _stub_occm(monkeypatch: pytest.MonkeyPatch, calls: dict[str, Any]) -> None:
    def fake_opener(no_verify: bool) -> str:
        calls["no_verify"] = no_verify
        return "opener"

    def fake_auth(opener: object, base_url: str, user: str, password: str) -> None:
        calls["base_url"] = base_url
        calls["password"] = password

    monkeypatch.setattr(fetch_occm_spec, "build_opener", fake_opener)
    monkeypatch.setattr(fetch_occm_spec, "authenticate", fake_auth)
    monkeypatch.setattr(fetch_occm_spec, "fetch_index", lambda o, b: [])
    monkeypatch.setattr(fetch_occm_spec, "assemble_spec", lambda r, v: {"paths": {}})


def test_occm_defaults_to_https_and_verifies(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, Any] = {}
    _stub_occm(monkeypatch, calls)
    monkeypatch.setenv(_ENV, "pw")
    doit_codegen._fetch_spec("occm", "h", "u@x", "", "", no_verify=False)
    assert calls == {"no_verify": False, "base_url": "https://h", "password": "pw"}


def test_occm_no_verify_stays_https(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, Any] = {}
    _stub_occm(monkeypatch, calls)
    monkeypatch.setenv(_ENV, "pw")
    doit_codegen._fetch_spec("occm", "h", "u@x", "", "", no_verify=True)
    assert calls["base_url"] == "https://h"
    assert calls["no_verify"] is True


def test_occm_insecure_http_is_explicit_and_warns(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: dict[str, Any] = {}
    _stub_occm(monkeypatch, calls)
    monkeypatch.setenv(_ENV, "pw")
    doit_codegen._fetch_spec("occm", "h", "u@x", "", "", no_verify=False, insecure_http=True)
    assert calls["base_url"] == "http://h"
    assert "WARNING" in capsys.readouterr().err


def test_insecure_http_rejected_for_https_only_api() -> None:
    with pytest.raises(ValueError, match="occm only"):
        doit_codegen._fetch_spec("ontap", "h", "u", "", "", no_verify=False, insecure_http=True)


def test_password_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(_ENV, "from-env")
    assert doit_codegen._resolve_password("ontap") == "from-env"


def test_password_prompt_when_tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doit_codegen.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(doit_codegen.getpass, "getpass", lambda prompt: "typed")
    assert doit_codegen._resolve_password("ontap") == "typed"


def test_password_missing_without_tty_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doit_codegen.sys.stdin, "isatty", lambda: False)
    with pytest.raises(ValueError, match=_ENV):
        doit_codegen._resolve_password("ontap")


def test_ontap_fetch_uses_resolved_password(monkeypatch: pytest.MonkeyPatch) -> None:
    from tools.scripts import fetch_ontap_spec

    seen: dict[str, Any] = {}

    def fake_fetch(host: str, user: str, password: str, no_verify: bool) -> dict[str, Any]:
        seen.update(password=password, no_verify=no_verify)
        return {"paths": {}}

    monkeypatch.setattr(fetch_ontap_spec, "fetch_spec", fake_fetch)
    monkeypatch.setattr(fetch_ontap_spec, "_sanitize_spec", lambda s: s)
    monkeypatch.setenv(_ENV, "pw")
    doit_codegen._fetch_spec("ontap", "h", "u", "", "", no_verify=False)
    assert seen == {"password": "pw", "no_verify": False}


def test_password_not_a_task_param() -> None:
    names = {p["name"] for p in doit_codegen.task_spec_fetch()["params"]}
    assert "password" not in names
    assert "api_key" not in names
    assert "insecure_http" in names


def test_dii_api_key_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    from tools.scripts import fetch_dii_spec

    seen: dict[str, Any] = {}

    def fake_fetch(host: str, api_key: str, no_verify: bool) -> dict[str, Any]:
        seen.update(api_key=api_key, no_verify=no_verify)
        return {"paths": {}}

    monkeypatch.setattr(fetch_dii_spec, "fetch_spec", fake_fetch)
    monkeypatch.setattr(fetch_dii_spec, "_sanitize_spec", lambda s: s)
    monkeypatch.setenv(_KEY_ENV, "tok")
    doit_codegen._fetch_spec("dii", "h", "", "", "", no_verify=False)
    assert seen == {"api_key": "tok", "no_verify": False}


def test_api_key_prompt_when_tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doit_codegen.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(doit_codegen.getpass, "getpass", lambda prompt: "typed-key")
    assert doit_codegen._resolve_secret("dii", "API key", _KEY_ENV) == "typed-key"


def test_api_key_missing_without_tty_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doit_codegen.sys.stdin, "isatty", lambda: False)
    with pytest.raises(ValueError, match=_KEY_ENV):
        doit_codegen._fetch_spec("dii", "h", "", "", "", no_verify=False)
