"""Tests that the command names retired by #1245 and #1247 are gone and the new ones work."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.main import nf

REMOVED = [
    ["data", "check"],
    ["config", "download-schema"],
    ["config", "download-spec"],
    ["metrics", "dump-dii"],
    ["utils", "run-cmd"],
]
NEW = [
    ["data", "find"],
    ["config", "download"],
    ["metrics", "dump"],
    ["cluster", "exec"],
]


@pytest.mark.parametrize("path", REMOVED, ids=" ".join)
def test_old_name_is_gone(path: list[str]) -> None:
    result = CliRunner().invoke(nf, [*path, "--help"])
    assert result.exit_code == 2
    assert "No such command" in result.output


@pytest.mark.parametrize("path", NEW, ids=" ".join)
def test_new_name_has_help(path: list[str]) -> None:
    result = CliRunner().invoke(nf, [*path, "--help"])
    assert result.exit_code == 0
