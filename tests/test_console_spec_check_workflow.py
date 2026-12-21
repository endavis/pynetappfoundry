"""Tests for the scheduled Console spec check workflow (#1327)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

WORKFLOW_PATH = Path(__file__).parent.parent / ".github" / "workflows" / "console-spec-check.yml"


def _workflow() -> dict[Any, Any]:
    data: dict[Any, Any] = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    return data


def _steps() -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = _workflow()["jobs"]["check"]["steps"]
    return steps


def test_runs_on_a_schedule_and_by_hand() -> None:
    on = _workflow()[True]  # YAML 1.1 reads the bare key `on` as True
    assert on["schedule"]
    assert "workflow_dispatch" in on


def test_runs_the_pinned_spec_check() -> None:
    runs = [step.get("run", "") for step in _steps()]
    assert "uv run doit console_openapi_check" in runs


def test_actions_are_pinned_to_a_commit_sha() -> None:
    uses = [s["uses"] for s in _steps() if "uses" in s and not s["uses"].startswith("./")]
    assert uses
    for ref in uses:
        assert re.search(r"@[0-9a-f]{40}$", ref), ref


def test_uv_is_pointed_at_the_installed_python() -> None:
    assert any("UV_PYTHON=" in step.get("run", "") for step in _steps())


def test_a_failure_opens_an_issue() -> None:
    report = next(s for s in _steps() if s.get("name") == "Open or update failure issue")
    assert report["if"] == "failure()"
    assert "issues" in _workflow()["permissions"]
