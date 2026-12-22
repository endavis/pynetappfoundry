"""Exit codes follow completeness, end to end with a real cache (#1353).

A real ``Config`` and ``ClusterMetadataDB``: the cache stores a status per path, the
commands read the gaps of what they read, and ``finish_run`` turns them into an exit
code. JSON stdout must still parse while the gap is named on stderr.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import click
import pytest
from click.testing import CliRunner, Result

from pynetappfoundry.cache import CachedClusterMetadata, ClusterMetadataDB
from pynetappfoundry.cache.completeness import (
    CollectionProblem,
    CollectionStatus,
    Completeness,
    complete_statuses,
)
from pynetappfoundry.cli.main import nf
from pynetappfoundry.core.config import Config
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse

CLUSTER_TOML = '[settings]\ntype = "data"\n\n[clusters.{name}]\nip = "10.0.0.1"\n'
RULE = '[down]\nmodel = "nodes"\nwhere = "state != \'up\'"\n'


def _statuses(**states: str) -> list[CollectionStatus]:
    """Complete statuses for every path, with *states* (path -> state) overriding."""
    out = []
    for status in complete_statuses():
        state = states.get(status.metadata_path)
        if state == "incomplete":
            status = CollectionStatus(
                metadata_path=status.metadata_path,
                state=Completeness.INCOMPLETE.value,
                problems=[CollectionProblem(mapping="nodes", reason="skipped_parent")],
            )
        out.append(status)
    return out


def _cache(config: Config, name: str, state: str, statuses: list[CollectionStatus] | None) -> None:
    db = ClusterMetadataDB(config=config)
    db.set(
        name,
        CachedClusterMetadata(
            cluster_name=name,
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
            nodes=[OntapNodeResponse(name="node-01", state=state)],
            collection_status=statuses or [],
        ),
    )
    db.close()


@pytest.fixture
def cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    """Config with five configured clusters and an empty cache."""
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "cfg"
    d.mkdir()
    for name in ("ok", "okdown", "gapnodes", "gapother", "unknown"):
        (d / f"{name}.toml").write_text(CLUSTER_TOML.format(name=name))
    (d / "compliance.toml").write_text(RULE)
    return Config("cfg", "", script_name="test")


@pytest.fixture
def populated(cfg: Config) -> Config:
    """ok (up, complete), okdown (down, complete), gapnodes (nodes incomplete),
    gapother (only storage.volumes incomplete), unknown (no statuses stored)."""
    _cache(cfg, "ok", "up", _statuses())
    _cache(cfg, "okdown", "down", _statuses())
    _cache(cfg, "gapnodes", "up", _statuses(nodes="incomplete"))
    _cache(cfg, "gapother", "up", _statuses(**{"storage.volumes": "incomplete"}))
    _cache(cfg, "unknown", "up", None)
    return cfg


def _run(*args: str) -> Result:
    return CliRunner().invoke(nf, ["-c", "cfg", *args])


class TestQuery:
    def test_complete_exits_0(self, populated: Config) -> None:
        result = _run("data", "query", "-C", "ok", "nodes[0].name", "--format", "json")
        assert result.exit_code == 0, result.output

    def test_incomplete_read_model_exits_1_and_json_parses(self, populated: Config) -> None:
        result = _run("data", "query", "-C", "gapnodes", "nodes[0].name", "--format", "json")
        assert result.exit_code == 1
        assert json.loads(result.stdout) == {"gapnodes": {"nodes[0].name": "node-01"}}
        assert "gapnodes: nodes is incomplete" in result.stderr

    def test_unknown_completeness_exits_1(self, populated: Config) -> None:
        result = _run("data", "query", "-C", "unknown", "nodes[0].name", "--format", "json")
        assert result.exit_code == 1
        assert "unknown: nodes is unknown" in result.stderr

    def test_gap_in_unread_model_does_not_change_exit(self, populated: Config) -> None:
        result = _run("data", "query", "-C", "gapother", "nodes[0].name")
        assert result.exit_code == 0, result.output

    def test_empty_all_writes_empty_json_and_exits_2(self, cfg: Config) -> None:
        result = _run("data", "query", "--all", "nodes[0].name", "--format", "json")
        assert result.exit_code == 2
        assert json.loads(result.stdout) == {}
        assert "No cached clusters found" in result.stderr


class TestFind:
    def test_complete_no_match_exits_0(self, populated: Config) -> None:
        result = _run("data", "find", "-C", "ok", "nodes", "-w", "state != 'up'")
        assert result.exit_code == 0, result.output

    def test_complete_match_exits_1(self, populated: Config) -> None:
        result = _run("data", "find", "-C", "okdown", "nodes", "-w", "state != 'up'")
        assert result.exit_code == 1, result.output

    def test_incomplete_without_match_exits_2_json_parses(self, populated: Config) -> None:
        result = _run(
            "data", "find", "-C", "gapnodes", "nodes", "-w", "state != 'up'", "--format", "json"
        )
        assert result.exit_code == 2
        assert json.loads(result.stdout) == {}
        assert "gapnodes: nodes is incomplete" in result.stderr

    def test_incomplete_with_match_exit_2_wins_over_1(self, populated: Config) -> None:
        result = _run("data", "find", "-C", "okdown", "-C", "gapnodes", "nodes", "--format", "json")
        assert result.exit_code == 2
        assert "okdown" in json.loads(result.stdout)

    def test_unknown_completeness_exits_2(self, populated: Config) -> None:
        result = _run("data", "find", "-C", "unknown", "nodes", "-w", "state != 'up'")
        assert result.exit_code == 2
        assert "unknown: nodes is unknown" in result.stderr

    def test_gap_in_unread_model_does_not_change_exit(self, populated: Config) -> None:
        result = _run("data", "find", "-C", "gapother", "nodes", "-w", "state != 'up'")
        assert result.exit_code == 0, result.output

    def test_empty_all_exits_2(self, cfg: Config) -> None:
        result = _run("data", "find", "--all", "nodes", "--format", "json")
        assert result.exit_code == 2
        assert json.loads(result.stdout) == {}


class TestCompliance:
    def test_complete_violation_exits_1(self, populated: Config) -> None:
        result = _run("data", "compliance", "-C", "okdown", "--format", "json")
        assert result.exit_code == 1, result.output

    def test_complete_clean_exits_0(self, populated: Config) -> None:
        result = _run("data", "compliance", "-C", "ok", "--format", "json")
        assert result.exit_code == 0, result.output

    def test_incomplete_model_exits_2_and_names_the_rule(self, populated: Config) -> None:
        result = _run("data", "compliance", "-C", "gapnodes", "--format", "json")
        assert result.exit_code == 2
        assert json.loads(result.stdout) == []
        assert "[completeness]" in result.stderr
        assert "gapnodes: nodes is incomplete" in result.stderr

    def test_unknown_completeness_exits_2(self, populated: Config) -> None:
        result = _run("data", "compliance", "-C", "unknown", "--format", "json")
        assert result.exit_code == 2
        assert "[completeness]" in result.stderr

    def test_gap_in_unread_model_does_not_change_exit(self, populated: Config) -> None:
        result = _run("data", "compliance", "-C", "gapother", "--format", "json")
        assert result.exit_code == 0, result.output

    def test_violations_still_listed_when_incomplete(self, populated: Config) -> None:
        result = _run("data", "compliance", "-C", "okdown", "-C", "gapnodes", "--format", "json")
        assert result.exit_code == 2
        assert [r["cluster_name"] for r in json.loads(result.stdout)] == ["okdown"]

    def test_empty_all_exits_2(self, cfg: Config) -> None:
        result = _run("data", "compliance", "--all", "--format", "json")
        assert result.exit_code == 2
        assert json.loads(result.stdout) == []


class TestRefreshSummary:
    """A refresh that read everything it could but is short exits 1."""

    @staticmethod
    def _summary(incomplete: dict[str, tuple[str, ...]], failed: int = 0) -> MagicMock:
        summary = MagicMock()
        summary.succeeded = 1
        summary.failed = failed
        summary.failures = {}
        summary.incomplete = incomplete
        return summary

    def test_incomplete_exits_1_and_names_the_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pynetappfoundry.cli.commands.cache.cluster.refresh import _report_summary

        summary = self._summary({"c1": ("cloud",)})
        monkeypatch.setitem(
            nf.commands, "rs", click.Command("rs", callback=lambda: _report_summary(summary))
        )
        result = CliRunner().invoke(nf, ["rs"])
        assert result.exit_code == 1
        assert "c1: cloud is not known to be complete" in result.stderr

    def test_complete_exits_0(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pynetappfoundry.cli.commands.cache.cluster.refresh import _report_summary

        summary = self._summary({})
        monkeypatch.setitem(
            nf.commands, "rs", click.Command("rs", callback=lambda: _report_summary(summary))
        )
        assert CliRunner().invoke(nf, ["rs"]).exit_code == 0


class TestClear:
    def test_all_with_nothing_cached_exits_2(self, cfg: Config) -> None:
        assert _run("cache", "cluster", "clear", "--all", "-y").exit_code == 2

    def test_cancelled_prompt_stays_0(self, populated: Config) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "cache", "cluster", "clear", "-C", "ok"], input="n\n"
        )
        assert result.exit_code == 0
        assert "Cancelled" in result.output


class TestRefreshNothingSelected:
    def test_empty_all_exits_2(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(tmp_path)
        (tmp_path / "cfg").mkdir()
        result = CliRunner().invoke(nf, ["-c", "cfg", "cache", "cluster", "refresh", "--all"])
        assert result.exit_code == 2
