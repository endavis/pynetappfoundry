"""Tests for cache clear CLI command."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from pynetappfoundry.cache import CachedClusterMetadata
from pynetappfoundry.cli.main import nf


class TestCacheClearCommand:
    """Tests for nf cache cluster clear command."""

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

    def test_clear_no_args_shows_error(self, runner: CliRunner, mock_config_dir: Path) -> None:
        """Test that clear without args shows error."""
        result = runner.invoke(nf, ["-c", str(mock_config_dir), "cache", "cluster", "clear"])
        assert result.exit_code == 2
        assert "Select clusters with --cluster/-C, --filter/-f or --all/-a." in result.output

    def test_clear_cluster_with_all_is_usage_error(
        self, runner: CliRunner, mock_config_dir: Path
    ) -> None:
        """Test that --cluster and --all together exit 2."""
        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "clear", "-C", "c1", "--all"],
        )
        assert result.exit_code == 2
        assert "Use only one of" in result.output

    def test_clear_force_short_flag_is_y(self, runner: CliRunner) -> None:
        """Test that --force is -y and -f is no longer the force flag."""
        result = runner.invoke(nf, ["cache", "cluster", "clear", "--help"])
        assert "--force" in result.output
        assert "-y," in result.output
        assert "-f, --filter" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.clear.ClusterMetadataDB")
    def test_clear_filter_clears_only_matching_cached_clusters(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test that -f clears the matching clusters that have cached data."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [{"cluster_name": "a"}]
        mock_db.get.side_effect = lambda name: (
            CachedClusterMetadata(cluster_name=name, cached_at=datetime.now(UTC))
            if name == "a"
            else None
        )
        mock_db.clear.return_value = 1
        mock_db_class.return_value = mock_db

        with patch(
            "pynetappfoundry.cli.cluster_selection.Config.get_clusters",
            return_value={"a": {}, "b": {}},
        ):
            result = runner.invoke(
                nf,
                [
                    "-c",
                    str(mock_config_dir),
                    "cache",
                    "cluster",
                    "clear",
                    "-f",
                    '{"env":"Prod"}',
                    "-y",
                ],
            )

        assert result.exit_code == 1
        assert "No cached data found for cluster 'b'" in result.output
        mock_db.clear.assert_called_once_with("a")

    @patch("pynetappfoundry.cli.commands.cache.cluster.clear.ClusterMetadataDB")
    def test_clear_two_clusters_shows_list_and_one_prompt(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test that two -C names show a list and ask once."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [{"cluster_name": "a"}, {"cluster_name": "b"}]
        mock_db.get.side_effect = lambda name: CachedClusterMetadata(
            cluster_name=name, cached_at=datetime.now(UTC)
        )
        mock_db.clear.return_value = 1
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "clear", "-C", "a", "-C", "b"],
            input="y\n",
        )

        assert result.exit_code == 0
        assert "This will clear cache for 2 cluster(s):" in result.output
        assert result.output.count("Proceed?") == 1
        assert mock_db.clear.call_count == 2

    @patch("pynetappfoundry.cli.commands.cache.cluster.clear.ClusterMetadataDB")
    def test_clear_single_cluster(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test clearing single cluster cache."""
        mock_db = MagicMock()
        mock_db.get.return_value = CachedClusterMetadata(
            cluster_name="test-cluster",
            cached_at=datetime.now(UTC),
        )
        mock_db.clear.return_value = 1
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "clear", "-C", "test-cluster", "-y"],
        )

        assert result.exit_code == 0
        assert "Cleared cache" in result.output
        mock_db.clear.assert_called_once_with("test-cluster")

    @patch("pynetappfoundry.cli.commands.cache.cluster.clear.ClusterMetadataDB")
    def test_clear_single_cluster_with_confirmation(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test clearing with confirmation prompt."""
        mock_db = MagicMock()
        mock_db.get.return_value = CachedClusterMetadata(
            cluster_name="test-cluster",
            cached_at=datetime.now(UTC),
        )
        mock_db.clear.return_value = 1
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        # Confirm yes
        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "clear", "-C", "test-cluster"],
            input="y\n",
        )

        assert result.exit_code == 0
        assert "Cleared cache" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.clear.ClusterMetadataDB")
    def test_clear_cancelled(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test clearing cancelled by user."""
        mock_db = MagicMock()
        mock_db.get.return_value = CachedClusterMetadata(
            cluster_name="test-cluster",
            cached_at=datetime.now(UTC),
        )
        mock_db_class.return_value = mock_db
        mock_db.list_clusters.return_value = [{"cluster_name": "test-cluster"}]

        # Confirm no
        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "clear", "-C", "test-cluster"],
            input="n\n",
        )

        assert result.exit_code == 0
        assert "Cancelled" in result.output
        mock_db.clear.assert_not_called()

    @patch("pynetappfoundry.cli.commands.cache.cluster.clear.ClusterMetadataDB")
    def test_clear_nonexistent_cluster(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test clearing nonexistent cluster."""
        mock_db = MagicMock()
        mock_db.get.return_value = None
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "clear", "-C", "nonexistent", "-y"],
        )

        assert result.exit_code == 2
        assert "No cached data found" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.clear.ClusterMetadataDB")
    def test_clear_all(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test clearing all cached data."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [
            {"cluster_name": "cluster1"},
            {"cluster_name": "cluster2"},
        ]
        mock_db.clear.return_value = 2
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "clear", "--all", "-y"],
        )

        assert result.exit_code == 0
        assert "Cleared cache for 2" in result.output
        mock_db.clear.assert_called_once_with()

    @patch("pynetappfoundry.cli.commands.cache.cluster.clear.ClusterMetadataDB")
    def test_clear_all_empty(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Clearing with --all on an empty cache selects nothing: exit 2."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = []
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "clear", "--all", "-y"],
        )

        assert result.exit_code == 2
        assert "No cached data found" in result.output

    def test_clear_config_not_found(self, runner: CliRunner, tmp_path: Path) -> None:
        """Test clear with missing config directory."""
        result = runner.invoke(
            nf,
            ["-c", str(tmp_path / "nonexistent"), "cache", "cluster", "clear", "--all"],
        )
        assert result.exit_code != 0
        assert "not found" in result.output
