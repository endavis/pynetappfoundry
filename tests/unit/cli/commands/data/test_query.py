"""Tests for cache query CLI command."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from pynetappfoundry.cache import CachedClusterMetadata
from pynetappfoundry.cli.main import nf
from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
from pynetappfoundry.models.ontap.cluster.model import OntapCluster, OntapClusterVersion
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse


def _make_lazy_mock(metadata: CachedClusterMetadata) -> MagicMock:
    """Create a mock LazyClusterMetadata that returns a model_dump from the metadata."""
    lazy = MagicMock()
    lazy.model_dump.return_value = metadata.model_dump()
    return lazy


class TestCacheQueryCommand:
    """Tests for nf cache query command."""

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
[ontapapi]
[ontapapi.general]
base_api_path = "/api"
"""
        )
        return config_dir

    @pytest.fixture
    def sample_metadata(self) -> CachedClusterMetadata:
        """Create sample metadata for testing."""
        return CachedClusterMetadata(
            cluster_name="test-cluster",
            cached_at=datetime(2024, 1, 15, 10, 30, 0, tzinfo=UTC),
            cloud=[
                CloudMetadata(
                    provider="AWS",
                    region="us-east-1",
                    instance_type="m5.xlarge",
                )
            ],
            cluster=OntapCluster(
                name="test-cluster",
                uuid="00000000-0000-0000-0000-0000000abc12",
                version=OntapClusterVersion(full="9.14.1"),
            ),
            nodes=[
                OntapNodeResponse(name="node-01", serial_number="SN001"),
                OntapNodeResponse(name="node-02", serial_number="SN002"),
            ],
        )

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_single_cluster_single_field(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test querying a single field from a single cluster."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0].provider",
            ],
        )

        assert result.exit_code == 0
        assert "test-cluster:" in result.output
        assert "cloud[0].provider: AWS" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_single_cluster_multiple_fields(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test querying multiple fields from a single cluster."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0].provider",
                "cluster.version.full",
            ],
        )

        assert result.exit_code == 0
        assert "cloud[0].provider: AWS" in result.output
        assert "cluster.version.full: 9.14.1" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_query_all_clusters(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test querying all cached clusters."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [
            {"cluster_name": "cluster1"},
            {"cluster_name": "cluster2"},
        ]

        metadata1 = CachedClusterMetadata(
            cluster_name="cluster1",
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
            cloud=[CloudMetadata(provider="AWS", instance_type="m5.xlarge")],
        )
        metadata2 = CachedClusterMetadata(
            cluster_name="cluster2",
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
            cloud=[CloudMetadata(provider="Azure", instance_type="Standard_D4s_v3")],
        )
        mock_db.get_lazy.side_effect = lambda name: (
            _make_lazy_mock(metadata1) if name == "cluster1" else _make_lazy_mock(metadata2)
        )
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "query", "--all", "cloud[0].instance_type"],
        )

        assert result.exit_code == 0
        assert "cluster1:" in result.output
        assert "cloud[0].instance_type: m5.xlarge" in result.output
        assert "cluster2:" in result.output
        assert "cloud[0].instance_type: Standard_D4s_v3" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.Config")
    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_query_with_filter(
        self,
        mock_db_class: MagicMock,
        mock_config_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test querying clusters with JSON filter."""
        mock_config = MagicMock()
        mock_config.get_clusters.return_value = {"prod-cluster": {"name": "prod-cluster"}}
        mock_config_class.return_value = mock_config

        mock_db = MagicMock()
        metadata = CachedClusterMetadata(
            cluster_name="prod-cluster",
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
            cloud=[CloudMetadata(provider="AWS", region="us-east-1")],
        )
        mock_db.get_lazy.return_value = _make_lazy_mock(metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "prod-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-f",
                '{"env":"prod"}',
                "cloud[0].provider",
                "cloud[0].region",
            ],
        )

        assert result.exit_code == 0
        assert "prod-cluster:" in result.output
        assert "cloud[0].provider: AWS" in result.output
        assert "cloud[0].region: us-east-1" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_json_output(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test JSON output format."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0].instance_type",
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 0
        output = json.loads(result.output)
        assert output == {"test-cluster": {"cloud[0].instance_type": "m5.xlarge"}}

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_raw_output(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test raw output format."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cluster.version.full",
                "--raw",
            ],
        )

        assert result.exit_code == 0
        assert result.output.strip() == "9.14.1"

    def test_raw_with_multiple_clusters_error(
        self,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test that --raw errors when used with --all."""
        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "--all",
                "cloud[0].provider",
                "--raw",
            ],
        )

        assert result.exit_code != 0
        assert "--raw is only valid when querying a single cluster" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_array_index_access(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test querying array elements by index."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "query", "-C", "test-cluster", "nodes[0].name"],
        )

        assert result.exit_code == 0
        assert "nodes[0].name: node-01" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_invalid_field_path_error(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test error when field path doesn't exist."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "query", "-C", "test-cluster", "invalid.path"],
        )

        assert result.exit_code != 0
        assert "not found" in result.output.lower()

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_missing_cluster_error(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test error when cluster doesn't exist in cache."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = None
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "query", "-C", "nonexistent", "cloud[0].provider"],
        )

        assert result.exit_code != 0
        assert "No cached data" in result.output or "No results found" in result.output

    def test_no_cluster_or_all_or_filter_error(
        self,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test error when no cluster selection method specified."""
        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "query", "cloud[0].provider"],
        )

        assert result.exit_code == 2
        assert "Select clusters with --cluster/-C, --filter/-f or --all/-a." in result.output

    def test_cluster_with_all_is_usage_error(
        self,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test that --cluster and --all together exit 2."""
        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "query", "-C", "c1", "--all", "cloud[0].provider"],
        )

        assert result.exit_code == 2
        assert "Use only one of --cluster/-C, --filter/-f and --all/-a." in result.output

    def test_raw_with_two_clusters_is_error(
        self,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test that --raw needs exactly one --cluster."""
        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "c1",
                "-C",
                "c2",
                "cloud[0].provider",
                "--raw",
            ],
        )

        assert result.exit_code == 1
        assert "--raw is only valid when querying a single cluster" in result.output

    def test_no_fields_error(
        self,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test error when no fields specified."""
        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "query", "--all"],
        )

        assert result.exit_code != 0
        assert "FIELD" in result.output or "field" in result.output.lower()

    def test_config_not_found_error(
        self,
        runner: CliRunner,
        tmp_path: Path,
    ) -> None:
        """Test error when config directory doesn't exist."""
        result = runner.invoke(
            nf,
            [
                "-c",
                str(tmp_path / "nonexistent"),
                "data",
                "query",
                "-C",
                "cluster1",
                "cloud[0].provider",
            ],
        )

        assert result.exit_code != 0
        assert "not found" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_all_with_several_positional_fields(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test that with --all every positional argument is a field."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [{"cluster_name": "cluster1"}]
        metadata = CachedClusterMetadata(
            cluster_name="cluster1",
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
            cloud=[CloudMetadata(provider="AWS", region="us-east-1")],
        )
        mock_db.get_lazy.return_value = _make_lazy_mock(metadata)
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "--all",
                "cloud[0].provider",
                "cloud[0].region",
            ],
        )

        assert result.exit_code == 0
        assert "cloud[0].provider: AWS" in result.output
        assert "cloud[0].region: us-east-1" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_empty_cache_with_all(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test --all with empty cache selects nothing: exit 2."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = []
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "query", "--all", "cloud[0].provider"],
        )

        assert result.exit_code == 2
        assert "No cached clusters" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.Config")
    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_filter_no_matches(
        self,
        mock_db_class: MagicMock,
        mock_config_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test filter with no matching clusters."""
        mock_config = MagicMock()
        mock_config.get_clusters.return_value = {}
        mock_config_class.return_value = mock_config

        mock_db = MagicMock()
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-f",
                '{"env":"nonexistent"}',
                "cloud[0].provider",
            ],
        )

        assert result.exit_code == 2
        assert "matches no configured cluster" in result.output

    def test_invalid_filter_json(
        self,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test error with invalid filter JSON."""
        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-f",
                "not valid json",
                "cloud[0].provider",
            ],
        )

        assert result.exit_code != 0
        assert "Invalid filter JSON" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_multiple_fields_json_output(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test JSON output with multiple fields."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0].provider",
                "cloud[0].region",
                "cluster.version.full",
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 0
        output = json.loads(result.output)
        assert output == {
            "test-cluster": {
                "cloud[0].provider": "AWS",
                "cloud[0].region": "us-east-1",
                "cluster.version.full": "9.14.1",
            }
        }

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_raw_output_multiple_fields(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test raw output with multiple fields (one value per line)."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0].provider",
                "cluster.version.full",
                "--raw",
            ],
        )

        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        assert lines == ["AWS", "9.14.1"]

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_query_boolean_value(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test querying a boolean value."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cluster_traits.is_ha",
                "--raw",
            ],
        )

        assert result.exit_code == 0
        assert result.output.strip() == "false"

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_query_nested_array(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test querying nested array with multiple indices."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "nodes[1].serial_number",
            ],
        )

        assert result.exit_code == 0
        assert "SN002" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_wildcard_array_access(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test querying all array elements with wildcard [*] syntax."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "query", "-C", "test-cluster", "nodes[*].name"],
        )

        assert result.exit_code == 0
        assert "test-cluster:" in result.output
        assert "nodes[*].name:" in result.output
        # Each item is labelled with its identifier (resolved from "name")
        assert "node-01: node-01" in result.output
        assert "node-02: node-02" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_wildcard_json_output(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test wildcard query with JSON output."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "nodes[*].name",
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 0
        output = json.loads(result.output)
        assert output == {
            "test-cluster": {
                "nodes[*].name": [
                    {"key": "node-01", "value": "node-01"},
                    {"key": "node-02", "value": "node-02"},
                ]
            }
        }

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_wildcard_raw_output(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test wildcard query with raw output (one value per line)."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "nodes[*].name",
                "--raw",
            ],
        )

        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        # Raw wildcard output is "key<TAB>value" per item
        assert lines == ["node-01\tnode-01", "node-02\tnode-02"]

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_wildcard_serial_numbers(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test wildcard query for serial numbers."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "nodes[*].serial_number",
                "--raw",
            ],
        )

        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        # Identifier comes from "name" (not "serial_number"); value is the serial number
        assert lines == ["node-01\tSN001", "node-02\tSN002"]

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_csv_output_single_cluster(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test CSV output format with single cluster."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0].provider",
                "cloud[0].region",
                "--format",
                "csv",
            ],
        )

        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        assert lines[0] == "cluster,cloud[0].provider,cloud[0].region"
        assert lines[1] == "test-cluster,AWS,us-east-1"

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_csv_output_multiple_clusters(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test CSV output format with multiple clusters."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [
            {"cluster_name": "cluster1"},
            {"cluster_name": "cluster2"},
        ]

        metadata1 = CachedClusterMetadata(
            cluster_name="cluster1",
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
            cloud=[CloudMetadata(provider="AWS", region="us-east-1")],
        )
        metadata2 = CachedClusterMetadata(
            cluster_name="cluster2",
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
            cloud=[CloudMetadata(provider="Azure", region="eastus")],
        )
        mock_db.get_lazy.side_effect = lambda name: (
            _make_lazy_mock(metadata1) if name == "cluster1" else _make_lazy_mock(metadata2)
        )
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "--all",
                "cloud[0].provider",
                "cloud[0].region",
                "--format",
                "csv",
            ],
        )

        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        assert lines[0] == "cluster,cloud[0].provider,cloud[0].region"
        assert "cluster1,AWS,us-east-1" in lines
        assert "cluster2,Azure,eastus" in lines

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_csv_output_with_wildcard(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test CSV output with wildcard expands to multiple rows."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "nodes[*].name",
                "nodes[*].serial_number",
                "--format",
                "csv",
            ],
        )

        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        # "key" column (from the first wildcard field) is added after "cluster"
        assert lines[0] == "cluster,key,nodes[*].name,nodes[*].serial_number"
        assert lines[1] == "test-cluster,node-01,node-01,SN001"
        assert lines[2] == "test-cluster,node-02,node-02,SN002"

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_csv_output_with_boolean(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test CSV output formats boolean values correctly."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cluster_traits.is_ha",
                "--format",
                "csv",
            ],
        )

        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        assert lines[0] == "cluster,cluster_traits.is_ha"
        assert lines[1] == "test-cluster,false"

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_csv_output_with_empty_value(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test CSV output handles empty string values correctly."""
        mock_db = MagicMock()
        metadata = CachedClusterMetadata(
            cluster_name="test-cluster",
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
            cloud=[CloudMetadata(provider="AWS", region="")],
        )
        mock_db.get_lazy.return_value = _make_lazy_mock(metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0].provider",
                "cloud[0].region",
                "--format",
                "csv",
            ],
        )

        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        assert lines[0] == "cluster,cloud[0].provider,cloud[0].region"
        assert lines[1] == "test-cluster,AWS,"

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_default_output_nested_dict_formatting(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test that nested dicts display as indented JSON in default output."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "data", "query", "-C", "test-cluster", "cloud[0]"],
        )

        assert result.exit_code == 0
        assert "cloud[0]:" in result.output
        # Indented JSON should have the key on separate lines
        assert '"provider"' in result.output
        assert '"region"' in result.output
        # Should NOT be compact single-line JSON
        assert '{"provider"' not in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_default_output_scalar_values(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test that scalar values display inline in default output."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0].provider",
                "cluster.version.full",
            ],
        )

        assert result.exit_code == 0
        # Scalars should be inline (field: value on same line)
        assert "cloud[0].provider: AWS" in result.output
        assert "cluster.version.full: 9.14.1" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_raw_output_unchanged_with_dict(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test that --raw output still uses compact JSON for dicts."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0]",
                "--raw",
            ],
        )

        assert result.exit_code == 0
        # Raw output should be compact single-line JSON
        output = result.output.strip()
        parsed = json.loads(output)
        assert parsed["provider"] == "AWS"
        assert parsed["region"] == "us-east-1"

    # ------------------------------------------------------------------
    # --live flag tests
    # ------------------------------------------------------------------

    @patch("pynetappfoundry.cli.commands.data.query._fetch_live_groups")
    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_live_basic(
        self,
        mock_db_class: MagicMock,
        mock_fetch_live: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test --live fetches data via _fetch_live_groups."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        mock_fetch_live.return_value = {
            "cluster_name": "test-cluster",
            "cloud": [{"provider": "AWS", "region": "us-east-1", "instance_type": "m5.xlarge"}],
        }

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0].provider",
                "--live",
            ],
        )

        assert result.exit_code == 0
        assert "cloud[0].provider: AWS" in result.output
        mock_fetch_live.assert_called_once()

    @patch("pynetappfoundry.cli.commands.data.query._fetch_live_groups")
    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_live_many_groups_warning(
        self,
        mock_db_class: MagicMock,
        mock_fetch_live: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test --live emits warning when >3 field groups are requested."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        mock_fetch_live.return_value = {
            "cluster_name": "test-cluster",
            "cloud": [{"provider": "AWS"}],
            "cluster": {"version": {"full": "9.14.1"}},
            "nodes": [{"name": "node-01"}],
            "storage": {"volumes": []},
        }

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0].provider",
                "cluster.version.full",
                "nodes[0].name",
                "storage.volumes",
                "--live",
            ],
        )

        assert result.exit_code == 0
        assert "field groups" in result.output
        assert "slow" in result.output

    @patch("pynetappfoundry.cli.commands.data.query._fetch_live_groups")
    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_live_json_output(
        self,
        mock_db_class: MagicMock,
        mock_fetch_live: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test --live with JSON output."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        mock_fetch_live.return_value = {
            "cluster_name": "test-cluster",
            "cloud": [{"provider": "AWS", "region": "us-east-1", "instance_type": "m5.xlarge"}],
        }

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[0].provider",
                "--live",
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 0
        output = json.loads(result.output)
        assert output == {"test-cluster": {"cloud[0].provider": "AWS"}}

    @patch("pynetappfoundry.cli.commands.data.query._fetch_live_groups")
    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_live_raw_output(
        self,
        mock_db_class: MagicMock,
        mock_fetch_live: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test --live with raw output."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        mock_fetch_live.return_value = {
            "cluster_name": "test-cluster",
            "cluster": {"version": {"full": "9.14.1"}},
        }

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cluster.version.full",
                "--live",
                "--raw",
            ],
        )

        assert result.exit_code == 0
        assert result.output.strip() == "9.14.1"

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_filter_predicate_text_output(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Filter predicate matches are labelled by identifier in text output."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                'nodes["name=node-01"].serial_number',
            ],
        )

        assert result.exit_code == 0
        assert 'nodes["name=node-01"].serial_number:' in result.output
        assert "node-01: SN001" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_filter_predicate_raw_output(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Filter predicate raw output is one key<TAB>value line per match."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                'nodes["name=node-01"].serial_number',
                "--raw",
            ],
        )

        assert result.exit_code == 0
        assert result.output.strip() == "node-01\tSN001"

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_key_option_overrides_identifier_order(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """--key overrides the default identifier order for every wildcard field."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "nodes[*].serial_number",
                "--key",
                "serial_number",
                "--raw",
            ],
        )

        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        assert lines == ["SN001\tSN001", "SN002\tSN002"]

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_wildcard_index_fallback_without_identifier(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Items matching none of the default identifier keys fall back to the index."""
        mock_db = MagicMock()
        metadata = CachedClusterMetadata(
            cluster_name="test-cluster",
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
            cloud=[
                CloudMetadata(provider="AWS"),
                CloudMetadata(provider="Azure"),
            ],
        )
        mock_db.get_lazy.return_value = _make_lazy_mock(metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "cloud[*].provider",
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 0
        output = json.loads(result.output)
        assert output == {
            "test-cluster": {
                "cloud[*].provider": [
                    {"key": "[0]", "value": "AWS"},
                    {"key": "[1]", "value": "Azure"},
                ]
            }
        }

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_csv_no_key_column_without_wildcard(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """CSV output has no key column when no field is a wildcard or filter path."""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(sample_metadata)
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "nodes[0].name",
                "--format",
                "csv",
            ],
        )

        assert result.exit_code == 0
        lines = result.output.strip().split("\n")
        assert lines[0] == "cluster,nodes[0].name"
        assert lines[1] == "test-cluster,node-01"

    @patch("pynetappfoundry.cli.commands.data.query._fetch_live_groups")
    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_wildcard_svm_name_identifier(
        self,
        mock_db_class: MagicMock,
        mock_fetch_live: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Wildcard results use svm.name as the identifier (issue #848 example)."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        mock_fetch_live.return_value = {
            "cluster_name": "test-cluster",
            "protocols": {
                "cifs_services": [
                    {"svm": {"name": "svm1"}, "security": {"session_security": "none"}},
                    {"svm": {"name": "svm2"}, "security": {"session_security": "sign"}},
                ]
            },
        }

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "protocols.cifs_services[*].security.session_security",
                "--live",
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 0
        output = json.loads(result.output)
        assert output == {
            "test-cluster": {
                "protocols.cifs_services[*].security.session_security": [
                    {"key": "svm1", "value": "none"},
                    {"key": "svm2", "value": "sign"},
                ]
            }
        }

    @patch("pynetappfoundry.cli.commands.data.query._fetch_live_groups")
    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_dotted_field_filter_predicate(
        self,
        mock_db_class: MagicMock,
        mock_fetch_live: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Filter predicate field resolves as a dotted path (issue #850 example)."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        mock_fetch_live.return_value = {
            "cluster_name": "test-cluster",
            "protocols": {
                "cifs_services": [
                    {"svm": {"name": "svm1"}, "security": {"session_security": "none"}},
                    {"svm": {"name": "svm2"}, "security": {"session_security": "sign"}},
                ]
            },
        }

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                'protocols.cifs_services["security.session_security=none"].svm.name',
                "--live",
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 0
        output = json.loads(result.output)
        assert output == {
            "test-cluster": {
                'protocols.cifs_services["security.session_security=none"].svm.name': [
                    {"key": "svm1", "value": "svm1"},
                ]
            }
        }

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_dotted_field_filter_predicate_svm_name(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """A dotted field predicate like volumes["svm.name=svm1"].name works."""
        mock_db = MagicMock()
        metadata = CachedClusterMetadata(
            cluster_name="test-cluster",
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
        )
        dumped = metadata.model_dump()
        dumped["volumes"] = [
            {"name": "vol1", "svm": {"name": "svm1"}},
            {"name": "vol2", "svm": {"name": "svm2"}},
        ]
        lazy = MagicMock()
        lazy.model_dump.return_value = dumped
        mock_db.get_lazy.return_value = lazy
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                'volumes["svm.name=svm1"].name',
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 0
        output = json.loads(result.output)
        assert output == {
            "test-cluster": {
                # Identifier resolves from "name" (default order: name, svm.name, uuid),
                # which the matching item also has.
                'volumes["svm.name=svm1"].name': [
                    {"key": "vol1", "value": "vol1"},
                ]
            }
        }

    @patch("pynetappfoundry.cli.commands.data.query._fetch_live_groups")
    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_nested_wildcard_composes_identifiers(
        self,
        mock_db_class: MagicMock,
        mock_fetch_live: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Nested wildcards compose identifiers with '/' (e.g. svm1/vol1)."""
        mock_db = MagicMock()
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        mock_fetch_live.return_value = {
            "cluster_name": "test-cluster",
            "storage": {
                "svms": [
                    {
                        "name": "svm1",
                        "volumes": [
                            {"name": "vol1", "size": 100},
                            {"name": "vol2", "size": 200},
                        ],
                    },
                ]
            },
        }

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "test-cluster",
                "storage.svms[*].volumes[*].size",
                "--live",
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 0
        output = json.loads(result.output)
        assert output == {
            "test-cluster": {
                "storage.svms[*].volumes[*].size": [
                    {"key": "svm1/vol1", "value": 100},
                    {"key": "svm1/vol2", "value": 200},
                ]
            }
        }


class TestEmptyResultSkipping:
    """Empty list results (no filter matches, empty wildcard arrays) are skipped."""

    @pytest.fixture
    def runner(self) -> CliRunner:
        return CliRunner()

    @pytest.fixture
    def mock_config_dir(self, tmp_path: Path) -> Path:
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        (config_dir / "settings.toml").write_text(
            """
[ontapapi]
[ontapapi.general]
base_api_path = "/api"
"""
        )
        return config_dir

    def _metadata(self, name: str, node_names: list[str]) -> CachedClusterMetadata:
        return CachedClusterMetadata(
            cluster_name=name,
            cached_at=datetime(2024, 1, 15, tzinfo=UTC),
            nodes=[OntapNodeResponse(name=n, serial_number=f"SN-{n}") for n in node_names],
        )

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_filter_no_match_single_cluster_errors(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Single cluster with no filter matches yields 'No results found.'"""
        mock_db = MagicMock()
        mock_db.get_lazy.return_value = _make_lazy_mock(self._metadata("c1", ["node-01"]))
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "c1"}]

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "-C",
                "c1",
                'nodes["name=does-not-exist"].serial_number',
            ],
        )

        assert result.exit_code != 0
        assert "No results found" in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_filter_no_match_all_clusters_skipped(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """--all keeps a zero-match cluster, marked "(no matches)" (#1317)."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [
            {"cluster_name": "c1"},
            {"cluster_name": "c2"},
        ]
        meta1 = self._metadata("c1", ["node-01", "node-02"])
        meta2 = self._metadata("c2", ["other-99"])
        mock_db.get_lazy.side_effect = lambda n: (
            _make_lazy_mock(meta1) if n == "c1" else _make_lazy_mock(meta2)
        )
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "--all",
                'nodes["name=node-01"].serial_number',
            ],
        )

        assert result.exit_code == 0
        assert "c1:" in result.output
        assert "c2:" in result.output
        assert "(no matches)" in result.output
        assert "[]" not in result.output

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_filter_no_match_all_clusters_json(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """--all --json keeps a zero-match cluster as an empty list (#1317)."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [
            {"cluster_name": "c1"},
            {"cluster_name": "c2"},
        ]
        meta1 = self._metadata("c1", ["node-01"])
        meta2 = self._metadata("c2", ["other-99"])
        mock_db.get_lazy.side_effect = lambda n: (
            _make_lazy_mock(meta1) if n == "c1" else _make_lazy_mock(meta2)
        )
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "--all",
                'nodes["name=node-01"].serial_number',
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 0
        output = json.loads(result.output)
        assert output == {
            "c1": {
                'nodes["name=node-01"].serial_number': [{"key": "node-01", "value": "SN-node-01"}]
            },
            "c2": {'nodes["name=node-01"].serial_number': []},
        }

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_filter_no_match_all_clusters_csv(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """--all --csv gives a zero-match cluster one row with an empty key (#1317)."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [
            {"cluster_name": "c1"},
            {"cluster_name": "c2"},
        ]
        meta1 = self._metadata("c1", ["node-01"])
        meta2 = self._metadata("c2", ["other-99"])
        mock_db.get_lazy.side_effect = lambda n: (
            _make_lazy_mock(meta1) if n == "c1" else _make_lazy_mock(meta2)
        )
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "--all",
                'nodes["name=node-01"].serial_number',
                "--format",
                "csv",
            ],
        )

        assert result.exit_code == 0
        lines = [ln for ln in result.output.strip().split("\n") if ln]
        # "key" column is added after "cluster" for this filter predicate field
        assert lines[0] == 'cluster,key,"nodes[""name=node-01""].serial_number"'
        assert "c1,node-01,SN-node-01" in lines[1:]
        assert "c2,," in lines[1:]

    @patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB")
    def test_empty_wildcard_array_skipped(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Wildcard over an empty array keeps the cluster, marked "(no matches)" (#1317)."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [
            {"cluster_name": "c1"},
            {"cluster_name": "c2"},
        ]
        meta1 = self._metadata("c1", ["node-01"])
        meta2 = self._metadata("c2", [])
        mock_db.get_lazy.side_effect = lambda n: (
            _make_lazy_mock(meta1) if n == "c1" else _make_lazy_mock(meta2)
        )
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "data",
                "query",
                "--all",
                "nodes[*].name",
            ],
        )

        assert result.exit_code == 0
        assert "c1:" in result.output
        assert "c2:" in result.output
        assert "(no matches)" in result.output


class TestWildcardCsvIdentityJoin:
    """CSV rows join wildcard fields by item identity, not list index (#1317)."""

    F_OFF = 'vols["state=offline"].size'
    F_ON = 'vols["state=online"].size'

    @pytest.fixture
    def runner(self) -> CliRunner:
        """Create a CLI runner."""
        return CliRunner()

    @pytest.fixture
    def mock_config_dir(self, tmp_path: Path) -> Path:
        """Create a mock config directory."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        (config_dir / "settings.toml").write_text("[ontapapi]\n[ontapapi.general]\n")
        return config_dir

    def _invoke(
        self,
        runner: CliRunner,
        config_dir: Path,
        dumps: dict[str, dict[str, Any]],
        args: list[str],
    ) -> str:
        lazies = {}
        for name, dump in dumps.items():
            lazy = MagicMock()
            lazy.model_dump.return_value = dump
            lazies[name] = lazy
        with patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB") as db_class:
            db = MagicMock()
            db.list_clusters.return_value = [{"cluster_name": n} for n in dumps]
            db.get_lazy.side_effect = lambda n: lazies[n]
            db_class.return_value = db
            result = runner.invoke(nf, ["-c", str(config_dir), "data", "query", "--all", *args])
        assert result.exit_code == 0, result.output
        return result.output

    def test_two_filters_over_one_list(self, runner: CliRunner, mock_config_dir: Path) -> None:
        """Items a, b, c land on their own rows with the right cells."""
        dump = {
            "vols": [
                {"name": "a", "state": "online", "size": 1},
                {"name": "b", "state": "offline", "size": 2},
                {"name": "c", "state": "online", "size": 3},
            ]
        }
        out = self._invoke(
            runner, mock_config_dir, {"c1": dump}, [self.F_OFF, self.F_ON, "--format", "csv"]
        )
        lines = out.strip().split("\n")[1:]
        # first appearance: offline field first (b), then online field (a, c)
        assert lines == ["c1,b,2,", "c1,a,,1", "c1,c,,3"]

    def test_same_name_items_not_merged(self, runner: CliRunner, mock_config_dir: Path) -> None:
        """Same-named volumes on two SVMs stay separate rows."""
        dump = {
            "svms": [
                {"name": "s1", "vols": [{"name": "v", "size": 1, "used": 10}]},
                {"name": "s2", "vols": [{"name": "v", "size": 2, "used": 20}]},
            ]
        }
        out = self._invoke(
            runner,
            mock_config_dir,
            {"c1": dump},
            ["svms[*].vols[*].size", "svms[*].vols[*].used", "--format", "csv"],
        )
        lines = out.strip().split("\n")[1:]
        assert lines == ["c1,s1/v,1,10", "c1,s2/v,2,20"]

    def test_duplicate_names_in_flat_list(self, runner: CliRunner, mock_config_dir: Path) -> None:
        """Duplicate names in one flat list are not multiplied."""
        dump = {"vols": [{"name": "v", "size": 1, "used": 5}, {"name": "v", "size": 2, "used": 6}]}
        out = self._invoke(
            runner,
            mock_config_dir,
            {"c1": dump},
            ["vols[*].size", "vols[*].used", "--format", "csv"],
        )
        assert out.strip().split("\n")[1:] == ["c1,v,1,5", "c1,v,2,6"]

    def test_same_name_items_selected_by_different_filters(
        self, runner: CliRunner, mock_config_dir: Path
    ) -> None:
        """Two same-named items picked by different filters are not joined on the name."""
        dump = {
            "vols": [
                {"name": "v", "state": "online", "size": 1},
                {"name": "v", "state": "offline", "size": 2},
            ]
        }
        out = self._invoke(
            runner, mock_config_dir, {"c1": dump}, [self.F_OFF, self.F_ON, "--format", "csv"]
        )
        assert out.strip().split("\n")[1:] == ["c1,v,2,", "c1,v,,1"]

    def test_zero_match_cluster_vs_not_queried(
        self, runner: CliRunner, mock_config_dir: Path
    ) -> None:
        """A zero-match cluster is kept (empty key row, []); an absent one is not."""
        dumps: dict[str, dict[str, Any]] = {
            "c1": {"vols": [{"name": "a", "state": "online", "size": 1}]},
            "c2": {"vols": []},
        }
        csv_out = self._invoke(runner, mock_config_dir, dumps, [self.F_ON, "--format", "csv"])
        assert csv_out.strip().split("\n")[1:] == ["c1,a,1", "c2,,"]
        json_out = json.loads(
            self._invoke(runner, mock_config_dir, dumps, [self.F_ON, "--format", "json"])
        )
        assert json_out["c2"] == {self.F_ON: []}
        assert "c3" not in json_out

    def test_all_empty_still_errors(self, runner: CliRunner, mock_config_dir: Path) -> None:
        """No cluster with any value keeps the 'No results found.' error."""
        with patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB") as db_class:
            lazy = MagicMock()
            lazy.model_dump.return_value = {"vols": []}
            db = MagicMock()
            db.list_clusters.return_value = [{"cluster_name": "c1"}]
            db.get_lazy.return_value = lazy
            db_class.return_value = db
            result = runner.invoke(
                nf, ["-c", str(mock_config_dir), "data", "query", "--all", self.F_ON]
            )
        assert result.exit_code != 0
        assert "No results found" in result.output

    def test_table_output_does_not_pair_fields(
        self, runner: CliRunner, mock_config_dir: Path
    ) -> None:
        """Default output lists each field's records separately."""
        dump = {
            "vols": [
                {"name": "a", "state": "online", "size": 1},
                {"name": "b", "state": "offline", "size": 2},
            ]
        }
        out = self._invoke(runner, mock_config_dir, {"c1": dump}, [self.F_OFF, self.F_ON])
        assert "a: 1" in out
        assert "b: 2" in out

    def test_output_csv_fallback_without_identities(self) -> None:
        """With identities=None, identity is key + nth occurrence."""
        from pynetappfoundry.cli.commands.data.query import _output_csv

        results = {
            "c1": {
                "f1[*]": [{"key": "v", "value": 1}, {"key": "v", "value": 2}],
                "f2[*]": [
                    {"key": "v", "value": 10},
                    {"key": "v", "value": 20},
                    {"key": "w", "value": 30},
                ],
            }
        }
        out = _output_csv(results, ("f1[*]", "f2[*]"))
        assert out.split("\r\n")[1:] == ["c1,v,1,10", "c1,v,2,20", "c1,w,,30"]
