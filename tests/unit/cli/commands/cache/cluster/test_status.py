"""Tests for cache status CLI command."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.main import nf


class TestCacheStatusCommand:
    """Tests for nf cache cluster status command."""

    @pytest.fixture
    def runner(self) -> CliRunner:
        """Create a CLI runner."""
        return CliRunner()

    @pytest.fixture
    def mock_config_dir(self, tmp_path: Path) -> Path:
        """Create a mock config directory with clusters."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        (config_dir / "settings.toml").write_text(
            """
[ontapapi]
[ontapapi.general]
base_api_path = "/api"
"""
        )
        (config_dir / "clusters.toml").write_text(
            """
[settings]
type = "data"

[clusters.cluster1]
ip = "10.0.0.1"

[clusters.cluster2]
ip = "10.0.0.2"
"""
        )
        return config_dir

    @patch("pynetappfoundry.cli.commands.cache.cluster.status.ClusterMetadataDB")
    def test_status_all_cached(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test status when all clusters are cached."""
        mock_db = MagicMock()
        mock_db.get_status.return_value = [
            {
                "cluster_name": "cluster1",
                "cached_at": "2024-01-15T10:30:00+00:00",
                "cache_version": "1.0",
                "age_days": 5,
                "is_stale": False,
            },
            {
                "cluster_name": "cluster2",
                "cached_at": "2024-01-10T10:30:00+00:00",
                "cache_version": "1.0",
                "age_days": 10,
                "is_stale": False,
            },
        ]
        mock_db_class.return_value = mock_db

        result = runner.invoke(nf, ["-c", str(mock_config_dir), "cache", "cluster", "status"])

        assert result.exit_code == 0
        assert "cluster1" in result.output
        assert "cluster2" in result.output
        assert "Fresh" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.status.ClusterMetadataDB")
    def test_status_with_stale(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test status with stale cache."""
        mock_db = MagicMock()
        mock_db.get_status.return_value = [
            {
                "cluster_name": "cluster1",
                "cached_at": "2023-12-01T10:30:00+00:00",
                "cache_version": "1.0",
                "age_days": 50,
                "is_stale": True,
            },
        ]
        mock_db_class.return_value = mock_db

        result = runner.invoke(nf, ["-c", str(mock_config_dir), "cache", "cluster", "status"])

        assert result.exit_code == 0
        assert "Stale" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.status.ClusterMetadataDB")
    def test_status_missing_clusters(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test status when some clusters are not cached."""
        mock_db = MagicMock()
        mock_db.get_status.return_value = [
            {
                "cluster_name": "cluster1",
                "cached_at": "2024-01-15T10:30:00+00:00",
                "cache_version": "1.0",
                "age_days": 5,
                "is_stale": False,
            },
        ]  # cluster2 is missing
        mock_db_class.return_value = mock_db

        result = runner.invoke(nf, ["-c", str(mock_config_dir), "cache", "cluster", "status"])

        assert result.exit_code == 0
        assert "cluster1" in result.output
        assert "cluster2" in result.output
        assert "Not cached" in result.output
        assert "Missing cache for" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.status.ClusterMetadataDB")
    def test_status_empty_cache(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test status when cache is empty."""
        mock_db = MagicMock()
        mock_db.get_status.return_value = []
        mock_db_class.return_value = mock_db

        result = runner.invoke(nf, ["-c", str(mock_config_dir), "cache", "cluster", "status"])

        assert result.exit_code == 0
        assert "cluster1" in result.output
        assert "cluster2" in result.output
        assert "Not cached" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.status.ClusterMetadataDB")
    def test_status_custom_ttl(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test status with custom TTL."""
        mock_db = MagicMock()
        mock_db.get_status.return_value = []
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf, ["-c", str(mock_config_dir), "cache", "cluster", "status", "--ttl", "7"]
        )

        assert result.exit_code == 0
        mock_db.get_status.assert_called_once_with(ttl_days=7)

    @patch("pynetappfoundry.cli.commands.cache.cluster.status.ClusterMetadataDB")
    def test_status_orphaned_cache(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test status with orphaned cache entries."""
        mock_db = MagicMock()
        mock_db.get_status.return_value = [
            {
                "cluster_name": "cluster1",
                "cached_at": "2024-01-15T10:30:00+00:00",
                "cache_version": "1.0",
                "age_days": 5,
                "is_stale": False,
            },
            {
                "cluster_name": "orphaned-cluster",  # Not in config
                "cached_at": "2024-01-15T10:30:00+00:00",
                "cache_version": "1.0",
                "age_days": 5,
                "is_stale": False,
            },
        ]
        mock_db_class.return_value = mock_db

        result = runner.invoke(nf, ["-c", str(mock_config_dir), "cache", "cluster", "status"])

        assert result.exit_code == 0
        assert "Orphaned" in result.output
        assert "orphaned-cluster" in result.output

    def test_status_config_not_found(self, runner: CliRunner, tmp_path: Path) -> None:
        """Test status with missing config directory."""
        result = runner.invoke(
            nf,
            ["-c", str(tmp_path / "nonexistent"), "cache", "cluster", "status"],
        )
        assert result.exit_code != 0
        assert "not found" in result.output


class TestCacheStatusMachineOutput:
    """``--format json`` and ``--format csv`` for nf cache cluster status (#1249)."""

    @staticmethod
    def _config_dir(tmp_path: Path) -> Path:
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        (config_dir / "settings.toml").write_text(
            '[ontapapi]\n[ontapapi.general]\nbase_api_path = "/api"\n'
        )
        (config_dir / "clusters.toml").write_text(
            '[settings]\ntype = "data"\n\n[clusters.cluster1]\nip = "10.0.0.1"\n'
            '[clusters.cluster2]\nip = "10.0.0.2"\n[clusters.cluster3]\nip = "10.0.0.3"\n'
        )
        return config_dir

    @staticmethod
    def _status(name: str, age: int, stale: bool) -> dict[str, object]:
        return {
            "cluster_name": name,
            "cached_at": "2024-01-15T10:30:00+00:00",
            "cache_version": "1.0",
            "age_days": age,
            "is_stale": stale,
            "completeness": "complete" if name != "cluster2" else "incomplete",
        }

    def _invoke(self, tmp_path: Path, mock_db_class: MagicMock, *args: str) -> Any:
        mock_db_class.return_value.get_status.return_value = [
            self._status("cluster1", 5, False),
            self._status("cluster2", 50, True),
            self._status("gone", 3, False),
        ]
        return CliRunner().invoke(
            nf,
            ["-c", str(self._config_dir(tmp_path)), "cache", "cluster", "status", *args],
        )

    @patch("pynetappfoundry.cli.commands.cache.cluster.status.ClusterMetadataDB")
    def test_json_rows(self, mock_db_class: MagicMock, tmp_path: Path) -> None:
        result = self._invoke(tmp_path, mock_db_class, "--format", "json")
        assert result.exit_code == 0
        assert json.loads(result.stdout) == [
            {
                "Cluster": "cluster1",
                "Cached": True,
                "Age (days)": 5,
                "Status": "Fresh",
                "Cache Version": "1.0",
                "Completeness": "complete",
            },
            {
                "Cluster": "cluster2",
                "Cached": True,
                "Age (days)": 50,
                "Status": "Stale",
                "Cache Version": "1.0",
                "Completeness": "incomplete",
            },
            {
                "Cluster": "cluster3",
                "Cached": False,
                "Age (days)": None,
                "Status": "Not cached",
                "Cache Version": None,
                "Completeness": None,
            },
            {
                "Cluster": "gone",
                "Cached": True,
                "Age (days)": 3,
                "Status": "Orphaned",
                "Cache Version": "1.0",
                "Completeness": "complete",
            },
        ]

    @patch("pynetappfoundry.cli.commands.cache.cluster.status.ClusterMetadataDB")
    def test_json_has_no_summary_or_markup_and_warns_on_stderr(
        self, mock_db_class: MagicMock, tmp_path: Path
    ) -> None:
        result = self._invoke(tmp_path, mock_db_class, "--format", "json")
        assert "Summary:" not in result.stdout
        assert "[green]" not in result.stdout
        assert "Missing cache for: cluster3" in result.stderr
        assert "Missing cache" not in result.stdout

    @patch("pynetappfoundry.cli.commands.cache.cluster.status.ClusterMetadataDB")
    def test_csv_header(self, mock_db_class: MagicMock, tmp_path: Path) -> None:
        result = self._invoke(tmp_path, mock_db_class, "--format", "csv")
        assert result.exit_code == 0
        assert (
            result.stdout.splitlines()[0]
            == "Cluster,Cached,Age (days),Status,Cache Version,Completeness"
        )

    @patch("pynetappfoundry.cli.commands.cache.cluster.status.ClusterMetadataDB")
    def test_output_file(self, mock_db_class: MagicMock, tmp_path: Path) -> None:
        target = tmp_path / "out" / "status.json"
        result = self._invoke(tmp_path, mock_db_class, "--output", str(target))
        assert result.exit_code == 0
        assert json.loads(target.read_text(encoding="utf-8"))[0]["Cluster"] == "cluster1"
