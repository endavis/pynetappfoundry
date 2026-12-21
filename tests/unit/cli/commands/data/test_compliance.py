"""Tests for data compliance CLI command."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.main import nf
from pynetappfoundry.compliance.models import (
    ComplianceResult,
    ComplianceRule,
    ComplianceRuleError,
)
from tests.unit.cli._assertions import assert_cli_exit


class TestCacheComplianceCommand:
    """Tests for nf data compliance command."""

    @pytest.fixture
    def runner(self) -> CliRunner:
        """Create a CLI runner."""
        return CliRunner()

    @pytest.fixture
    def mock_config_dir(self, tmp_path: Path) -> Path:
        """Create a mock config directory."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        (config_dir / "settings.toml").write_text(
            """
[compliance]
[compliance.vol_autosize]
description = "Volumes without grow_shrink autosize"
model = "storage.volumes"
where = "autosize.mode != 'grow_shrink'"
severity = "warning"

[compliance.node_down]
description = "Nodes not up"
model = "nodes"
where = "state != 'up'"
severity = "error"
"""
        )
        return config_dir

    @pytest.fixture
    def sample_results(self) -> list[ComplianceResult]:
        """Create sample compliance results."""
        return [
            ComplianceResult(
                rule_name="vol_autosize",
                description="Volumes without grow_shrink autosize",
                model="storage.volumes",
                severity="warning",
                cluster_name="cluster1",
                match_count=2,
                matches=[{"name": "vol1"}, {"name": "vol2"}],
            ),
        ]

    @pytest.fixture
    def sample_rules(self) -> dict[str, ComplianceRule]:
        """Create sample compliance rules."""
        return {
            "vol_autosize": ComplianceRule(
                name="vol_autosize",
                description="Volumes without grow_shrink autosize",
                model="storage.volumes",
                where="autosize.mode != 'grow_shrink'",
                severity="warning",
            ),
            "node_down": ComplianceRule(
                name="node_down",
                description="Nodes not up",
                model="nodes",
                where="state != 'up'",
                severity="error",
            ),
        }

    @patch("pynetappfoundry.cli.commands.data.compliance.run_compliance_checks")
    @patch("pynetappfoundry.cli.commands.data.compliance.merge_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.get_cluster_overrides")
    @patch("pynetappfoundry.cli.commands.data.compliance.load_global_compliance_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.ClusterMetadataDB")
    def test_single_cluster(
        self,
        mock_db_class: MagicMock,
        mock_load_rules: MagicMock,
        mock_get_overrides: MagicMock,
        mock_merge: MagicMock,
        mock_run_checks: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_results: list[ComplianceResult],
        sample_rules: dict[str, ComplianceRule],
    ) -> None:
        """Test compliance check on a single cluster with violations."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "cluster1"}]
        mock_load_rules.return_value = sample_rules
        mock_get_overrides.return_value = {}
        mock_merge.return_value = sample_rules
        mock_run_checks.return_value = sample_results

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "compliance", "-C", "cluster1"],
        )

        assert result.exit_code == 1
        mock_run_checks.assert_called_once()

    @patch("pynetappfoundry.cli.commands.data.compliance.run_compliance_checks")
    @patch("pynetappfoundry.cli.commands.data.compliance.merge_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.get_cluster_overrides")
    @patch("pynetappfoundry.cli.commands.data.compliance.load_global_compliance_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.ClusterMetadataDB")
    def test_all_flag(
        self,
        mock_db_class: MagicMock,
        mock_load_rules: MagicMock,
        mock_get_overrides: MagicMock,
        mock_merge: MagicMock,
        mock_run_checks: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_results: list[ComplianceResult],
        sample_rules: dict[str, ComplianceRule],
    ) -> None:
        """Test --all queries all cached clusters."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [
            {"cluster_name": "cluster1"},
            {"cluster_name": "cluster2"},
        ]
        mock_db_class.return_value = mock_db
        mock_load_rules.return_value = sample_rules
        mock_get_overrides.return_value = {}
        mock_merge.return_value = sample_rules
        mock_run_checks.return_value = sample_results

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "compliance", "--all"],
        )

        assert result.exit_code == 1
        assert mock_run_checks.call_count == 2

    @patch("pynetappfoundry.cli.commands.data.compliance.run_compliance_checks")
    @patch("pynetappfoundry.cli.commands.data.compliance.merge_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.get_cluster_overrides")
    @patch("pynetappfoundry.cli.commands.data.compliance.Config")
    @patch("pynetappfoundry.cli.commands.data.compliance.load_global_compliance_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.ClusterMetadataDB")
    def test_filter_flag(
        self,
        mock_db_class: MagicMock,
        mock_load_rules: MagicMock,
        mock_config_class: MagicMock,
        mock_get_overrides: MagicMock,
        mock_merge: MagicMock,
        mock_run_checks: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_results: list[ComplianceResult],
        sample_rules: dict[str, ComplianceRule],
    ) -> None:
        """Test --filter for cluster selection."""
        mock_config = MagicMock()
        mock_config.get_clusters.return_value = {"prod-cluster": {"name": "prod-cluster"}}
        mock_config.data = {"clusters": {"prod-cluster": MagicMock()}}
        mock_config_class.return_value = mock_config

        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "prod-cluster"}]
        mock_load_rules.return_value = sample_rules
        mock_get_overrides.return_value = {}
        mock_merge.return_value = sample_rules
        mock_run_checks.return_value = sample_results

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "compliance",
                "-f",
                '{"env":"prod"}',
            ],
        )

        assert result.exit_code == 1
        mock_config.get_clusters.assert_called_once_with({"env": "prod"})

    @patch("pynetappfoundry.cli.commands.data.compliance.run_compliance_checks")
    @patch("pynetappfoundry.cli.commands.data.compliance.merge_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.get_cluster_overrides")
    @patch("pynetappfoundry.cli.commands.data.compliance.load_global_compliance_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.ClusterMetadataDB")
    def test_check_flag(
        self,
        mock_db_class: MagicMock,
        mock_load_rules: MagicMock,
        mock_get_overrides: MagicMock,
        mock_merge: MagicMock,
        mock_run_checks: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_results: list[ComplianceResult],
        sample_rules: dict[str, ComplianceRule],
    ) -> None:
        """Test --check runs only the named rule."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "cluster1"}]
        mock_load_rules.return_value = sample_rules
        mock_get_overrides.return_value = {}
        mock_merge.return_value = sample_rules
        mock_run_checks.return_value = sample_results

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "compliance",
                "-C",
                "cluster1",
                "-k",
                "vol_autosize",
            ],
        )

        assert result.exit_code == 1
        call_kwargs = mock_run_checks.call_args
        assert call_kwargs[1]["check_filter"] == "vol_autosize"

    @patch("pynetappfoundry.cli.commands.data.compliance.run_compliance_checks")
    @patch("pynetappfoundry.cli.commands.data.compliance.merge_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.get_cluster_overrides")
    @patch("pynetappfoundry.cli.commands.data.compliance.load_global_compliance_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.ClusterMetadataDB")
    def test_json_output(
        self,
        mock_db_class: MagicMock,
        mock_load_rules: MagicMock,
        mock_get_overrides: MagicMock,
        mock_merge: MagicMock,
        mock_run_checks: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_results: list[ComplianceResult],
        sample_rules: dict[str, ComplianceRule],
    ) -> None:
        """Test --json output is valid JSON."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "cluster1"}]
        mock_load_rules.return_value = sample_rules
        mock_get_overrides.return_value = {}
        mock_merge.return_value = sample_rules
        mock_run_checks.return_value = sample_results

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "compliance",
                "-C",
                "cluster1",
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 1
        output = json.loads(result.output)
        assert isinstance(output, list)
        assert output[0]["rule_name"] == "vol_autosize"

    @patch("pynetappfoundry.cli.commands.data.compliance.run_compliance_checks")
    @patch("pynetappfoundry.cli.commands.data.compliance.merge_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.get_cluster_overrides")
    @patch("pynetappfoundry.cli.commands.data.compliance.load_global_compliance_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.ClusterMetadataDB")
    def test_csv_output(
        self,
        mock_db_class: MagicMock,
        mock_load_rules: MagicMock,
        mock_get_overrides: MagicMock,
        mock_merge: MagicMock,
        mock_run_checks: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_results: list[ComplianceResult],
        sample_rules: dict[str, ComplianceRule],
    ) -> None:
        """Test --csv output has header and data rows."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "cluster1"}]
        mock_load_rules.return_value = sample_rules
        mock_get_overrides.return_value = {}
        mock_merge.return_value = sample_rules
        mock_run_checks.return_value = sample_results

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "compliance", "-C", "cluster1", "--format", "csv"],
        )

        assert result.exit_code == 1
        lines = result.output.strip().split("\n")
        assert "cluster,rule,severity,match_count,description" in lines[0]

    @patch("pynetappfoundry.cli.commands.data.compliance.run_compliance_checks")
    @patch("pynetappfoundry.cli.commands.data.compliance.merge_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.get_cluster_overrides")
    @patch("pynetappfoundry.cli.commands.data.compliance.load_global_compliance_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.ClusterMetadataDB")
    def test_exit_code_0_no_violations(
        self,
        mock_db_class: MagicMock,
        mock_load_rules: MagicMock,
        mock_get_overrides: MagicMock,
        mock_merge: MagicMock,
        mock_run_checks: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_rules: dict[str, ComplianceRule],
    ) -> None:
        """Test exit code 0 when no violations found."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "cluster1"}]
        mock_load_rules.return_value = sample_rules
        mock_get_overrides.return_value = {}
        mock_merge.return_value = sample_rules
        mock_run_checks.return_value = []

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "compliance", "-C", "cluster1"],
        )

        assert result.exit_code == 0

    @patch("pynetappfoundry.cli.commands.data.compliance.run_compliance_checks")
    @patch("pynetappfoundry.cli.commands.data.compliance.merge_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.get_cluster_overrides")
    @patch("pynetappfoundry.cli.commands.data.compliance.load_global_compliance_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.ClusterMetadataDB")
    def test_exit_code_1_violations_found(
        self,
        mock_db_class: MagicMock,
        mock_load_rules: MagicMock,
        mock_get_overrides: MagicMock,
        mock_merge: MagicMock,
        mock_run_checks: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_results: list[ComplianceResult],
        sample_rules: dict[str, ComplianceRule],
    ) -> None:
        """Test exit code 1 when violations found."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "cluster1"}]
        mock_load_rules.return_value = sample_rules
        mock_get_overrides.return_value = {}
        mock_merge.return_value = sample_rules
        mock_run_checks.return_value = sample_results

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "compliance", "-C", "cluster1"],
        )

        assert_cli_exit(result, 1, "Compliance Check Results", "vol_autosize")

    def test_exit_code_2_config_not_found(
        self,
        runner: CliRunner,
        tmp_path: Path,
    ) -> None:
        """Test exit code 2 when config directory doesn't exist."""
        result = runner.invoke(
            nf,
            [
                "-c",
                str(tmp_path / "nonexistent"),
                "data",
                "compliance",
                "-C",
                "cluster1",
            ],
        )

        assert result.exit_code == 2
        assert "not found" in result.output

    @patch("pynetappfoundry.cli.commands.data.compliance.ClusterMetadataDB")
    @patch("pynetappfoundry.cli.commands.data.compliance.load_global_compliance_rules")
    def test_missing_compliance_config(
        self,
        mock_load_rules: MagicMock,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test graceful exit when no compliance rules defined."""
        mock_load_rules.return_value = {}
        mock_db_class.return_value.list_clusters.return_value = [{"cluster_name": "cluster1"}]

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "compliance", "-C", "cluster1"],
        )

        assert result.exit_code == 0
        assert "No compliance rules" in result.output

    def test_no_cluster_selection_error(
        self,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test error when no cluster selection method specified."""
        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "compliance"],
        )

        assert result.exit_code == 2
        assert "Select clusters with --cluster/-C, --filter/-f or --all/-a." in result.output

    @patch("pynetappfoundry.cli.commands.data.compliance.run_compliance_checks")
    @patch("pynetappfoundry.cli.commands.data.compliance.merge_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.get_cluster_overrides")
    @patch("pynetappfoundry.cli.commands.data.compliance.load_global_compliance_rules")
    @patch("pynetappfoundry.cli.commands.data.compliance.ClusterMetadataDB")
    def test_severity_filter(
        self,
        mock_db_class: MagicMock,
        mock_load_rules: MagicMock,
        mock_get_overrides: MagicMock,
        mock_merge: MagicMock,
        mock_run_checks: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_rules: dict[str, ComplianceRule],
    ) -> None:
        """Test --severity filters results by minimum severity."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "cluster1"}]
        mock_load_rules.return_value = sample_rules
        mock_get_overrides.return_value = {}
        mock_merge.return_value = sample_rules

        # Return both warning and error results
        mock_run_checks.return_value = [
            ComplianceResult(
                rule_name="vol_autosize",
                description="Warning check",
                model="storage.volumes",
                severity="warning",
                cluster_name="cluster1",
                match_count=1,
                matches=[{"name": "vol1"}],
            ),
            ComplianceResult(
                rule_name="node_down",
                description="Error check",
                model="nodes",
                severity="error",
                cluster_name="cluster1",
                match_count=1,
                matches=[{"name": "node1"}],
            ),
        ]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "compliance",
                "-C",
                "cluster1",
                "-s",
                "error",
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 1
        output = json.loads(result.output)
        # Only error severity should remain
        assert len(output) == 1
        assert output[0]["severity"] == "error"


class TestComplianceRuleErrors:
    """Rule errors are reported on stderr and set exit 2 (issue #897)."""

    P = "pynetappfoundry.cli.commands.data.compliance."

    @pytest.fixture
    def runner(self) -> CliRunner:
        return CliRunner()

    @pytest.fixture
    def config_dir(self, tmp_path: Path) -> Path:
        d = tmp_path / "config"
        d.mkdir()
        (d / "settings.toml").write_text(
            '[compliance.r]\nmodel = "nodes"\nwhere = "state != \'up\'"\n'
        )
        return d

    @staticmethod
    def _db_with_c1() -> MagicMock:
        """A cache DB mock in which the cluster the tests select with -C is cached."""
        db = MagicMock()
        db.list_clusters.return_value = [{"cluster_name": "c1"}]
        return db

    @staticmethod
    def _rule() -> dict[str, ComplianceRule]:
        return {"r": ComplianceRule(name="r", model="nodes", where="state != 'up'")}

    @staticmethod
    def _violation() -> ComplianceResult:
        return ComplianceResult(
            rule_name="r",
            description="",
            model="nodes",
            severity="warning",
            cluster_name="c1",
            match_count=1,
            matches=[{"name": "n1"}],
        )

    @staticmethod
    def _load_with(errs: list[ComplianceRuleError], rules: dict[str, ComplianceRule]):  # type: ignore[no-untyped-def]
        def _load(config, errors=None):  # type: ignore[no-untyped-def]
            if errors is not None:
                errors.extend(errs)
            return rules

        return _load

    def _invoke(self, runner: CliRunner, config_dir: Path, *extra: str):  # type: ignore[no-untyped-def]
        return runner.invoke(nf, ["-c", str(config_dir), "data", "compliance", "-C", "c1", *extra])

    def test_brackets_in_stage_and_message_shown_literally(
        self, runner: CliRunner, config_dir: Path
    ) -> None:
        msg = "bad value [type=extra_forbidden, input_value=1, input_type=int]"
        err = ComplianceRuleError(rule_name="bad", stage="load", message=msg)
        with (
            patch(self.P + "load_global_compliance_rules", self._load_with([err], self._rule())),
            patch(self.P + "ClusterMetadataDB", return_value=self._db_with_c1()),
            patch(self.P + "run_compliance_checks", return_value=[]),
        ):
            result = self._invoke(runner, config_dir)

        assert result.exit_code == 2
        assert "[load]" in result.stderr
        assert "[type=extra_forbidden, input_value=1, input_type=int]" in result.stderr

    def test_closing_tag_in_message_does_not_crash(
        self, runner: CliRunner, config_dir: Path
    ) -> None:
        err = ComplianceRuleError(rule_name="bad", stage="load", message="oops [/bold] here")
        with (
            patch(self.P + "load_global_compliance_rules", self._load_with([err], self._rule())),
            patch(self.P + "ClusterMetadataDB", return_value=self._db_with_c1()),
            patch(self.P + "run_compliance_checks", return_value=[]),
        ):
            result = self._invoke(runner, config_dir)

        assert result.exit_code == 2
        assert "[/bold]" in result.stderr

    def test_load_error_exit_2_reason_on_stderr(self, runner: CliRunner, config_dir: Path) -> None:
        err = ComplianceRuleError(
            rule_name="bad", stage="load", message="were: Extra inputs are not permitted"
        )
        with (
            patch(self.P + "load_global_compliance_rules", self._load_with([err], self._rule())),
            patch(self.P + "ClusterMetadataDB", return_value=self._db_with_c1()),
            patch(self.P + "run_compliance_checks", return_value=[]),
        ):
            result = self._invoke(runner, config_dir)

        assert result.exit_code == 2
        assert "bad" in result.stderr
        assert "Extra inputs are not permitted" in result.stderr

    def test_errors_and_violations_exit_2_json_stdout_parses(
        self, runner: CliRunner, config_dir: Path
    ) -> None:
        err = ComplianceRuleError(rule_name="bad", stage="load", message="boom-reason")
        with (
            patch(self.P + "load_global_compliance_rules", self._load_with([err], self._rule())),
            patch(self.P + "ClusterMetadataDB", return_value=self._db_with_c1()),
            patch(self.P + "run_compliance_checks", return_value=[self._violation()]),
        ):
            result = self._invoke(runner, config_dir, "--format", "json")

        assert result.exit_code == 2
        assert "boom-reason" in result.stderr
        data = json.loads(result.stdout)
        assert data[0]["rule_name"] == "r"
        assert "boom-reason" not in result.stdout

    def test_all_rules_invalid_exit_2(self, runner: CliRunner, config_dir: Path) -> None:
        err = ComplianceRuleError(rule_name="bad", stage="load", message="nope")
        with (
            patch(self.P + "load_global_compliance_rules", self._load_with([err], {})),
            patch(self.P + "ClusterMetadataDB", return_value=self._db_with_c1()),
        ):
            result = self._invoke(runner, config_dir)

        assert result.exit_code == 2
        assert "nope" in result.stderr

    def test_query_error_exit_2(self, runner: CliRunner, config_dir: Path) -> None:
        def _run(db, name, rules, check_filter=None, errors=None):  # type: ignore[no-untyped-def]
            errors.append(
                ComplianceRuleError(
                    rule_name="r", cluster_name=name, stage="query", message="RuntimeError: x"
                )
            )
            return []

        with (
            patch(self.P + "load_global_compliance_rules", return_value=self._rule()),
            patch(self.P + "ClusterMetadataDB", return_value=self._db_with_c1()),
            patch(self.P + "run_compliance_checks", side_effect=_run),
        ):
            result = self._invoke(runner, config_dir)

        assert result.exit_code == 2
        assert "RuntimeError: x" in result.stderr

    def test_check_filter_limits_errors_by_rule_name(
        self, runner: CliRunner, config_dir: Path
    ) -> None:
        err = ComplianceRuleError(rule_name="other", stage="load", message="unrelated")
        with (
            patch(self.P + "load_global_compliance_rules", self._load_with([err], self._rule())),
            patch(self.P + "ClusterMetadataDB", return_value=self._db_with_c1()),
            patch(self.P + "run_compliance_checks", return_value=[]),
        ):
            result = self._invoke(runner, config_dir, "-k", "r")

        assert result.exit_code == 0
        assert "unrelated" not in result.stderr
