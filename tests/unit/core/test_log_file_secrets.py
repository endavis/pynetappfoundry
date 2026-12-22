"""No secret or response body reaches the log file, and the file is private."""

from __future__ import annotations

import json
import logging
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from pynetappfoundry.clients.openapi import APIWrapper
from pynetappfoundry.core.config import Config
from pynetappfoundry.core.logging import redact, set_verbose_logging, setup_logger

ENC = "PLAINTEXT-DII-KEY"
RW_ENC = "PLAINTEXT-RW-KEY"
BODY = "BODY-IS-LOGGED"


@pytest.fixture
def log_file(tmp_path: Path) -> Iterator[Path]:
    root = logging.getLogger()
    before, level = list(root.handlers), root.level
    set_verbose_logging(False)
    _, path = setup_logger("scratchcmd")
    yield path
    set_verbose_logging(False)
    for h in [h for h in root.handlers if h not in before]:
        root.removeHandler(h)
        h.close()
    root.setLevel(level)


def _file_handler() -> logging.Handler:
    return next(
        h for h in reversed(logging.getLogger().handlers) if isinstance(h, logging.FileHandler)
    )


def _text(path: Path) -> str:
    """Read the log, creating it first (the file opens on the first INFO record)."""
    logging.info("end of test")
    return path.read_text(encoding="utf-8")


def _wrapper(tmp_path: Path) -> APIWrapper:
    spec = {"swagger": "2.0", "basePath": "/api", "paths": {"/x": {"get": {"responses": {}}}}}
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(spec))
    return APIWrapper(api_json_file=str(spec_path), base_url="https://t.example.invalid")


def _call(wrapper: APIWrapper) -> None:
    resp = MagicMock()
    resp.status_code = 200
    resp.text = json.dumps({"records": [{"name": "vol1", "comment": BODY}]})
    resp.content = resp.text.encode()
    resp.json.return_value = {"records": []}
    with patch.object(wrapper.session, "request", return_value=resp):
        wrapper.call_endpoint("/x", "GET")


def test_response_body_not_in_log_by_default(tmp_path: Path, log_file: Path) -> None:
    _call(_wrapper(tmp_path))
    text = _text(log_file)
    assert BODY not in text


def test_response_body_secret_redacted_with_debug(tmp_path: Path, log_file: Path) -> None:
    set_verbose_logging(True)
    _file_handler().setLevel(logging.DEBUG)
    wrapper = _wrapper(tmp_path)
    resp = MagicMock(status_code=200, content=b"x")
    resp.text = '{"password": "hunter2-body", "name": "ok"}'
    resp.json.return_value = {}
    with patch.object(wrapper.session, "request", return_value=resp):
        wrapper.call_endpoint("/x", "GET")
    text = _text(log_file)
    assert "hunter2-body" not in text
    assert '"name": "ok"' in text


@pytest.mark.parametrize("debug", [False, True])
def test_find_closest_never_logs_enc_values(tmp_path: Path, log_file: Path, debug: bool) -> None:
    if debug:
        _file_handler().setLevel(logging.DEBUG)
    config = Config(config_dir=str(tmp_path / "cfg"), script_name="reports_html")
    config.data["cloudinsights"] = {
        "t1": {"base_url": "https://t1.example.invalid", "bu": "B", "enc": ENC, "rw_enc": RW_ENC},
        "t2": {"base_url": "https://t2.example.invalid", "bu": "C", "enc": ENC, "rw_enc": RW_ENC},
    }
    assert config.find_closest("cloudinsights", {"bu": "B"}) is not None
    text = _text(log_file)
    if debug:
        assert "found = t1" in text
    assert ENC not in text
    assert RW_ENC not in text


def test_filter_masks_secrets_that_reach_the_logger(log_file: Path) -> None:
    _file_handler().setLevel(logging.DEBUG)
    logging.info("entry %s", {"enc": ENC, "rw_enc": RW_ENC, "name": "t1"})
    logging.info("password=hunter2-bare token: abc123 Authorization: Bearer tok-xyz")
    text = _text(log_file)
    for secret in (ENC, RW_ENC, "hunter2-bare", "abc123", "tok-xyz"):
        assert secret not in text
    assert "'name': 't1'" in text


def test_redact_leaves_ordinary_text() -> None:
    assert redact("found cluster c1 in 3 items") == "found cluster c1 in 3 items"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file mode bits")
def test_log_file_and_directory_are_private(log_file: Path) -> None:
    logging.info("hello")
    assert stat.S_IMODE(log_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(log_file.parent.stat().st_mode) == 0o700


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file mode bits")
def test_old_logs_are_pruned(log_file: Path) -> None:
    import os

    log_file.parent.mkdir(parents=True)
    for i in range(30):
        f = log_file.parent / f"old_{i:02d}.log"
        f.write_text("x")
        os.utime(f, (1000 + i, 1000 + i))
    logging.info("hello")
    assert len(list(log_file.parent.glob("*.log"))) <= 20
    assert log_file.exists()
