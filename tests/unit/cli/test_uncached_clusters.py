"""A cluster that is mistyped or has no cached data is reported, not silently skipped.

End-to-end with a real ``Config`` and SQLite cache (issue #1313, ADR-0042 and ADR-0043).
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from click.testing import CliRunner

from pynetappfoundry.cache import CachedClusterMetadata, ClusterMetadataDB
from pynetappfoundry.cache.completeness import complete_statuses
from pynetappfoundry.cli.main import nf
from pynetappfoundry.core.config import Config
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
from tests.unit.cli._assertions import assert_cli_exit

CLUSTER_TOML = '[settings]\ntype = "data"\n\n[clusters.{name}]\nip = "10.0.0.1"\nenv = "Dev"\n'
RULE = '[down]\nmodel = "nodes"\nwhere = "state != \'up\'"\n'


def _cache(config: Config, name: str, state: str) -> None:
    db = ClusterMetadataDB(config=config)
    db.set(
        name,
        CachedClusterMetadata(
            cluster_name=name,
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
            nodes=[OntapNodeResponse(name="node-01", state=state)],
            collection_status=complete_statuses(),
        ),
    )
    db.close()


@pytest.fixture
def cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    """Config with clusters alpha (cached, node down), beta (not cached) and gamma (cached)."""
    monkeypatch.chdir(tmp_path)
    d = tmp_path / "cfg"
    d.mkdir()
    for name in ("alpha", "beta", "gamma"):
        (d / f"{name}.toml").write_text(CLUSTER_TOML.format(name=name))
    (d / "compliance.toml").write_text(RULE)
    config = Config("cfg", "", script_name="test")
    _cache(config, "alpha", "down")
    _cache(config, "gamma", "up")
    return config


def _run(*args: str) -> object:
    return CliRunner().invoke(nf, ["-c", "cfg", *args])


class TestUnknownCluster:
    """A name that is neither cached nor configured exits 2 before any output."""

    @pytest.mark.parametrize(
        "args",
        [
            ["data", "query", "-C", "typo", "nodes[0].name"],
            ["data", "find", "-C", "typo", "nodes"],
            ["data", "compliance", "-C", "typo"],
            ["cache", "cluster", "clear", "-C", "typo", "-y"],
        ],
        ids=["query", "find", "compliance", "clear"],
    )
    def test_exit_2(self, cfg: Config, args: list[str]) -> None:
        result = CliRunner().invoke(nf, ["-c", "cfg", *args])
        assert result.exit_code == 2, result.output
        assert "No cached data found for cluster 'typo'" in result.output
        assert "not in the configuration" in result.output

    def test_unknown_name_writes_nothing(self, cfg: Config, tmp_path: Path) -> None:
        out = tmp_path / "out.json"
        out.write_text("stale")
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "compliance", "-C", "typo", "--output", str(out)]
        )
        assert result.exit_code == 2
        assert "No cached data found for cluster 'typo'" in result.output
        assert out.read_text() == "stale"


class TestConfiguredButUncached:
    """A configured cluster with no cached data is named and fails the run."""

    def test_find_exit_2_still_prints_cached(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf,
            ["-c", "cfg", "data", "find", "-C", "alpha", "-C", "beta", "nodes", "--format", "json"],
        )
        assert result.exit_code == 2, result.output
        assert "No cached data found for cluster 'beta'" in result.output
        assert "alpha" in result.stdout

    def test_find_cached_cluster_without_matches_exits_0(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "find", "-C", "gamma", "nodes", "-w", "state != 'up'"]
        )
        assert result.exit_code == 0, result.output

    def test_find_count_omits_uncached(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "find", "-C", "alpha", "-C", "beta", "nodes", "--count"]
        )
        assert result.exit_code == 2
        assert "alpha: 1" in result.stdout
        assert "beta: " not in result.stdout

    def test_compliance_exit_2_still_reports_violations(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf,
            ["-c", "cfg", "data", "compliance", "-C", "alpha", "-C", "beta", "--format", "json"],
        )
        assert result.exit_code == 2, result.output
        assert "No cached data found for cluster 'beta'" in result.output
        assert json.loads(result.stdout)[0]["cluster_name"] == "alpha"

    def test_compliance_filter_selector(self, cfg: Config) -> None:
        result = CliRunner().invoke(nf, ["-c", "cfg", "data", "compliance", "-f", '{"env":"Dev"}'])
        assert result.exit_code == 2
        assert "No cached data found for cluster 'beta'" in result.output

    def test_query_exit_1_still_prints_cached(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "query", "-C", "alpha", "-C", "beta", "nodes[0].name"]
        )
        assert result.exit_code == 1, result.output
        assert "No cached data found for cluster 'beta'" in result.output
        assert "alpha:" in result.stdout

    def test_clear_clears_cached_then_exits_1(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "cache", "cluster", "clear", "-C", "alpha", "-C", "beta", "-y"]
        )
        assert result.exit_code == 1, result.output
        assert "Cleared cache for cluster 'alpha'" in result.output
        assert "No cached data found for cluster 'beta'" in result.output
        db = ClusterMetadataDB(config=cfg)
        assert [c["cluster_name"] for c in db.list_clusters()] == ["gamma"]
        db.close()

    def test_clear_cancelled_still_exits_1(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf,
            ["-c", "cfg", "cache", "cluster", "clear", "-C", "alpha", "-C", "beta"],
            input="n\n",
        )
        assert result.exit_code == 1
        assert "Cancelled" in result.output

    def test_clear_removes_cached_cluster_no_longer_configured(self, cfg: Config) -> None:
        _cache(cfg, "removed", "up")
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "cache", "cluster", "clear", "-C", "removed", "-y"]
        )
        assert result.exit_code == 0, result.output
        assert "Cleared cache for cluster 'removed'" in result.output

    def test_all_is_unchanged(self, cfg: Config) -> None:
        result = CliRunner().invoke(nf, ["-c", "cfg", "data", "find", "--all", "nodes"])
        assert result.exit_code == 1
        assert "No cached data" not in result.output


class TestLive:
    """``--live`` accepts an uncached configured cluster and still rejects unknown names."""

    def test_unknown_name_exits_2(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "query", "-C", "typo", "--live", "nodes[0].name"]
        )
        assert_cli_exit(result, 2, "No cached data found for cluster 'typo'")

    def test_uncached_configured_cluster_has_no_warning(
        self, cfg: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # No network: the live fetch finds no field group, so the run ends with no results.
        monkeypatch.setattr(
            sys.modules["pynetappfoundry.cli.commands.data.query"],
            "_fetch_live_groups",
            lambda config, name, groups, problems=None: {
                "cluster_name": name,
                "nodes": [{"name": "n1"}],
            },
        )
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "query", "-C", "beta", "--live", "nodes[0].name"]
        )
        assert result.exit_code == 0, result.output
        assert "No cached data found" not in result.output

    def test_find_live_unknown_name_exits_2(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "find", "-C", "typo", "--live", "nodes"]
        )
        assert_cli_exit(result, 2, "No cached data found for cluster 'typo'")


class TestComplianceRules:
    """``-k`` is checked against the merged rules."""

    def test_unknown_rule_exits_2(self, cfg: Config) -> None:
        result = CliRunner().invoke(nf, ["-c", "cfg", "data", "compliance", "--all", "-k", "nope"])
        assert result.exit_code == 2
        assert "'nope'" in result.output
        assert "down" in result.output

    def test_unknown_rule_with_empty_cache(self, cfg: Config) -> None:
        db = ClusterMetadataDB(config=cfg)
        db.clear()
        db.close()
        result = CliRunner().invoke(nf, ["-c", "cfg", "data", "compliance", "--all", "-k", "nope"])
        assert_cli_exit(result, 2, "Compliance rule 'nope' is not defined")

    def test_unknown_rule_without_global_rules(self, cfg: Config, tmp_path: Path) -> None:
        (tmp_path / "cfg" / "compliance.toml").write_text("")
        result = CliRunner().invoke(nf, ["-c", "cfg", "data", "compliance", "--all", "-k", "nope"])
        assert_cli_exit(result, 2, "Compliance rule 'nope' is not defined")

    def test_rule_defined_only_in_cluster_overrides_runs(self, cfg: Config, tmp_path: Path) -> None:
        (tmp_path / "cfg" / "compliance.toml").write_text("")
        (tmp_path / "cfg" / "alpha.toml").write_text(
            CLUSTER_TOML.format(name="alpha")
            + "\n[clusters.alpha.checks.compliance.local]\n"
            + 'model = "nodes"\nwhere = "state != \'up\'"\n'
        )
        result = CliRunner().invoke(
            nf,
            ["-c", "cfg", "data", "compliance", "-C", "alpha", "-k", "local", "--format", "json"],
        )
        assert result.exit_code == 1, result.output
        assert json.loads(result.stdout)[0]["rule_name"] == "local"

    def test_known_rule_runs(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "compliance", "-C", "alpha", "-k", "down"]
        )
        assert_cli_exit(result, 1, "Compliance Check Results")


class TestEmptyMachineOutput:
    """JSON and CSV are always written, and ``--output`` is rewritten."""

    def test_compliance_json_empty_list(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "compliance", "-C", "gamma", "--format", "json"]
        )
        assert result.exit_code == 0
        assert json.loads(result.stdout) == []

    def test_compliance_csv_header(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "compliance", "-C", "gamma", "--format", "csv"]
        )
        assert result.exit_code == 0
        assert result.stdout.strip() == "cluster,rule,severity,match_count,description"

    def test_compliance_stale_output_rewritten(self, cfg: Config, tmp_path: Path) -> None:
        out = tmp_path / "out.json"
        out.write_text("stale")
        result = CliRunner().invoke(
            nf,
            [
                "-c",
                "cfg",
                "data",
                "compliance",
                "-C",
                "gamma",
                "--format",
                "json",
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 0
        assert json.loads(out.read_text()) == []

    def test_compliance_severity_filter_removes_everything(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf,
            ["-c", "cfg", "data", "compliance", "-C", "alpha", "-s", "error", "--format", "json"],
        )
        assert result.exit_code == 0
        assert json.loads(result.stdout) == []

    def test_compliance_no_rules(self, cfg: Config, tmp_path: Path) -> None:
        (tmp_path / "cfg" / "compliance.toml").write_text("")
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "compliance", "-C", "alpha", "--format", "json"]
        )
        assert result.exit_code == 0
        assert json.loads(result.stdout) == []

    def test_find_json_empty_object(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf,
            [
                "-c",
                "cfg",
                "data",
                "find",
                "-C",
                "gamma",
                "nodes",
                "-w",
                "state != 'up'",
                "--format",
                "json",
            ],
        )
        assert result.exit_code == 0
        assert json.loads(result.stdout) == {}

    def test_find_csv_header_without_fields(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf,
            [
                "-c",
                "cfg",
                "data",
                "find",
                "-C",
                "gamma",
                "nodes",
                "-w",
                "state != 'up'",
                "--format",
                "csv",
            ],
        )
        assert result.exit_code == 0
        assert result.stdout.strip() == "cluster,name,uuid,state"

    def test_find_csv_header_with_fields(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf,
            [
                "-c",
                "cfg",
                "data",
                "find",
                "-C",
                "gamma",
                "nodes",
                "-w",
                "state != 'up'",
                "-F",
                "name,state",
                "--format",
                "csv",
            ],
        )
        assert result.stdout.strip() == "cluster,name,state"

    def test_find_stale_output_rewritten(self, cfg: Config, tmp_path: Path) -> None:
        out = tmp_path / "out.json"
        out.write_text("stale")
        result = CliRunner().invoke(
            nf,
            [
                "-c",
                "cfg",
                "data",
                "find",
                "-C",
                "gamma",
                "nodes",
                "-w",
                "state != 'up'",
                "--format",
                "json",
                "--output",
                str(out),
            ],
        )
        assert result.exit_code == 0
        assert json.loads(out.read_text()) == {}

    def test_query_no_results_writes_empty_and_exits_1(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "query", "-C", "alpha", "cloud", "--format", "json"]
        )
        assert result.exit_code == 1
        assert result.stdout.strip() == "{}"


class TestFindFields:
    """``--fields`` names are checked against the model."""

    @pytest.mark.parametrize(
        "fields",
        ["nope", "name,nope", "name.sub", "name[0]"],
    )
    def test_unknown_field_exits_2(self, cfg: Config, fields: str) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "find", "-C", "alpha", "nodes", "-F", fields]
        )
        assert result.exit_code == 2, result.output
        assert "Unknown field" in result.output
        assert "nf cache schema --flat" in result.output

    def test_unindexed_list_path_exits_2(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf,
            [
                "-c",
                "cfg",
                "data",
                "find",
                "-C",
                "alpha",
                "nodes",
                "-F",
                "management_interfaces.name",
            ],
        )
        assert result.exit_code == 2, result.output
        assert "Unknown field" in result.output

    @pytest.mark.parametrize(
        "fields",
        [
            "name,state",
            "management_interfaces",
            "management_interfaces[0].name",
            "metrocluster.custom_vlan_capable",
        ],
    )
    def test_valid_paths_pass(self, cfg: Config, fields: str) -> None:
        result = CliRunner().invoke(
            nf, ["-c", "cfg", "data", "find", "-C", "alpha", "nodes", "-F", fields]
        )
        assert_cli_exit(result, 1, "Cache Check Results")

    def test_valid_nested_fields_on_volumes_pass(self, cfg: Config) -> None:
        result = CliRunner().invoke(
            nf,
            [
                "-c",
                "cfg",
                "data",
                "find",
                "-C",
                "alpha",
                "storage.volumes",
                "-F",
                "name,svm.name,autosize.mode",
            ],
        )
        assert result.exit_code == 0, result.output
