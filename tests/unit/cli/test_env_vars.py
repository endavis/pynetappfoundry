"""Tests for NF_OUTPUT_DIR and NF_DEBUG environment variables on the nf group."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import click
import pytest
from click.testing import CliRunner, Result

from pynetappfoundry.cli.main import nf


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """Register a probe command that records ctx.obj; restore logger level after."""
    seen: dict[str, Any] = {}

    @click.command(name="probe-env")
    @click.pass_context
    def probe(ctx: click.Context) -> None:
        seen.update(ctx.obj)
        seen["level"] = logging.getLogger("pynetappfoundry").level

    monkeypatch.setitem(nf.commands, "probe-env", probe)
    logger = logging.getLogger("pynetappfoundry")
    original_level = logger.level
    logger.setLevel(logging.NOTSET)
    try:
        yield seen
    finally:
        logger.setLevel(original_level)


def _run(args: list[str], env: dict[str, str]) -> Result:
    result = CliRunner().invoke(nf, [*args, "probe-env"], env=env)
    assert result.exit_code == 0, result.output
    return result


class TestOutputDirEnvVar:
    def test_env_var_sets_output_dir(self, captured: dict[str, Any]) -> None:
        _run([], {"NF_OUTPUT_DIR": "some-out"})
        assert captured["output_dir"] == "some-out"

    def test_option_overrides_env_var(self, captured: dict[str, Any]) -> None:
        _run(["--output-dir", "cli-out"], {"NF_OUTPUT_DIR": "env-out"})
        assert captured["output_dir"] == "cli-out"

    def test_default_without_env_var(self, captured: dict[str, Any]) -> None:
        _run([], {"NF_OUTPUT_DIR": ""})
        assert captured["output_dir"] == ""


class TestDebugEnvVar:
    @pytest.mark.parametrize("value", ["1", "true"])
    def test_env_var_enables_debug(self, captured: dict[str, Any], value: str) -> None:
        _run([], {"NF_DEBUG": value})
        assert captured["debug"] is True
        assert captured["level"] == logging.DEBUG

    def test_no_debug_overrides_env_var(self, captured: dict[str, Any]) -> None:
        _run(["--no-debug"], {"NF_DEBUG": "1"})
        assert captured["debug"] is False
        assert captured["level"] != logging.DEBUG

    def test_debug_flag_overrides_env_var(self, captured: dict[str, Any]) -> None:
        _run(["--debug"], {"NF_DEBUG": "0"})
        assert captured["debug"] is True

    def test_default_without_env_var(self, captured: dict[str, Any]) -> None:
        _run([], {"NF_DEBUG": "0"})
        assert captured["debug"] is False
