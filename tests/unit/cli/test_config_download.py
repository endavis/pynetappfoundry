"""Dispatch and mixed-run tests for ``nf config download`` (#1245)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests
from click.testing import CliRunner

from pynetappfoundry.cli.main import nf
from tests.unit.clients.digitaladvisor.helpers import response, session_with

CMD = "pynetappfoundry.cli.commands.config.download"
FETCH_SESSION = "pynetappfoundry.clients.digitaladvisor.api.requests.Session"
SCHEMA = {"data": {"__schema": {"types": [{"name": "A"}]}}}
SPEC = json.dumps({"paths": {"/a": {}}})
SHA_VERSION = "0.1.1.dev275+g1369c1b98"


def _resp(status: int = 200, text: str = SPEC) -> MagicMock:
    result = MagicMock()
    result.status_code = status
    result.text = text
    return result


def _get(url: str, **_: object) -> MagicMock:
    return _resp()


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    path = tmp_path / "cfg"
    path.mkdir()
    (path / "ontapapi.toml").write_text("[general]\n")
    return path


@pytest.fixture(autouse=True)
def repo() -> object:
    with (
        patch(f"{CMD}.installed_repository", return_value=("example-owner", "example-repo")),
        patch(f"{CMD}.__version__", SHA_VERSION),
    ):
        yield


def _invoke(cfg: Path, *extra: str) -> tuple[int, str]:
    result = CliRunner().invoke(nf, ["--config-dir", str(cfg), "config", "download", *extra])
    return result.exit_code, result.output


def _schema(cfg: Path) -> Path:
    return cfg / "apis" / "digitaladvisor" / "schema.json"


def _ontap(cfg: Path) -> Path:
    return cfg / "apis" / "ontap" / "all.json"


def _with_da(cfg: Path) -> None:
    (cfg / "digitaladvisorapi.toml").write_text("[general]\n")


def test_api_digitaladvisor_makes_no_spec_call(cfg: Path) -> None:
    with (
        patch(f"{CMD}.requests.get") as get,
        patch(FETCH_SESSION, return_value=session_with(response(200, SCHEMA))),
    ):
        code, _ = _invoke(cfg, "--api", "digitaladvisor")
    assert code == 0
    assert _schema(cfg).exists()
    get.assert_not_called()


def test_api_ontap_makes_no_graphql_call(cfg: Path) -> None:
    session = session_with(response(200, SCHEMA))
    with patch(f"{CMD}.requests.get", side_effect=_get), patch(FETCH_SESSION, return_value=session):
        code, _ = _invoke(cfg, "--api", "ontap")
    assert code == 0
    assert _ontap(cfg).read_text() == SPEC
    session.post.assert_not_called()


def test_default_run_downloads_both_when_configured(cfg: Path) -> None:
    _with_da(cfg)
    with (
        patch(f"{CMD}.requests.get", side_effect=_get),
        patch(FETCH_SESSION, return_value=session_with(response(200, SCHEMA))),
    ):
        code, _ = _invoke(cfg)
    assert code == 0
    assert _schema(cfg).exists()
    assert _ontap(cfg).exists()


def test_default_run_skips_unconfigured_digitaladvisor(cfg: Path) -> None:
    session = session_with(response(200, SCHEMA))
    with patch(f"{CMD}.requests.get", side_effect=_get), patch(FETCH_SESSION, return_value=session):
        code, _ = _invoke(cfg)
    assert code == 0
    assert not _schema(cfg).exists()
    session.post.assert_not_called()


def test_schema_only_run_works_on_unresolvable_version(cfg: Path) -> None:
    with (
        patch(f"{CMD}.__version__", "0.1.1.dev3"),
        patch(FETCH_SESSION, return_value=session_with(response(200, SCHEMA))),
    ):
        code, _ = _invoke(cfg, "--api", "digitaladvisor")
    assert code == 0
    assert _schema(cfg).exists()


def test_mixed_run_schema_fails_spec_still_written(cfg: Path) -> None:
    _with_da(cfg)
    with (
        patch(f"{CMD}.requests.get", side_effect=_get),
        patch(FETCH_SESSION, return_value=session_with(requests.ConnectionError("x"))),
    ):
        code, output = _invoke(cfg)
    assert code == 1
    assert "Digital Advisor" in output
    assert not _schema(cfg).exists()
    assert _ontap(cfg).read_text() == SPEC


def test_mixed_run_spec_fails_schema_still_written(cfg: Path) -> None:
    _with_da(cfg)
    with (
        patch(f"{CMD}.requests.get", side_effect=lambda url, **_: _resp(500)),
        patch(FETCH_SESSION, return_value=session_with(response(200, SCHEMA))),
    ):
        code, output = _invoke(cfg)
    assert code == 1
    assert "ONTAP" in output
    assert _schema(cfg).exists()
    assert not _ontap(cfg).exists()


def test_api_choices_are_the_five_apis(cfg: Path) -> None:
    from pynetappfoundry.cli.commands.config.download import download

    api = next(p for p in download.params if p.name == "api_name")
    assert sorted(api.type.choices) == ["aiqum", "console", "digitaladvisor", "dii", "ontap"]  # type: ignore[attr-defined]
    code, _ = _invoke(cfg, "--api", "occm")
    assert code == 2
