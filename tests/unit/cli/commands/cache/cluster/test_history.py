"""Tests for cache history CLI rendering."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from pynetappfoundry.cli.main import nf


def _config_dir(tmp_path: Path) -> Path:
    """Create a minimal config directory."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.toml").write_text(
        '[ontapapi]\n[ontapapi.general]\nbase_api_path = "/api"\n'
    )
    return config_dir


class TestShowDiffMarkup:
    """Cached values containing Rich markup must render literally."""

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_markup_in_values_is_rendered_literally(
        self, mock_db_class: MagicMock, tmp_path: Path
    ) -> None:
        """Brackets in category, entity, field, old and new values do not break rendering."""
        summary: list[dict[str, object]] = [
            {"type": "added", "category": "cat[/x]", "entity": "ent[b]"},
            {"type": "removed", "category": "cat[/x]", "entity": "ent[b]"},
            {
                "type": "modified",
                "category": "cat[/x]",
                "entity": "ent[b]",
                "field": "fld[/x]",
                "old": "old[b]",
                "new": "new[/x]",
            },
        ]
        mock_db_class.return_value.get_change_by_id.return_value = {
            "id": 1,
            "cluster_name": "c[/x]",
            "changed_at": "2025-01-01T00:00:00",
            "summary": summary,
        }

        result = CliRunner().invoke(
            nf, ["-c", str(_config_dir(tmp_path)), "cache", "cluster", "history", "diff", "1"]
        )

        assert result.exception is None or isinstance(result.exception, SystemExit)
        assert "cat[/x]: ent[b]" in result.output
        assert "fld[/x]: old[b] -> new[/x]" in result.output


class TestShowDiffMachineOutput:
    """``--format json`` for ``history diff`` (#1249)."""

    @staticmethod
    def _invoke(tmp_path: Path, mock_db_class: MagicMock, *args: str) -> Any:
        summary: list[dict[str, object]] = [
            {"type": "added", "category": "nodes", "entity": "n1"},
            {"type": "removed", "category": "storage.aggregates", "entity": "a1"},
        ]
        mock_db_class.return_value.get_change_by_id.return_value = {
            "id": 7,
            "cluster_name": "c1",
            "changed_at": "2025-01-01T00:00:00",
            "summary": summary,
        }
        return CliRunner().invoke(
            nf,
            ["-c", str(_config_dir(tmp_path)), "cache", "cluster", "history", "diff", "7", *args],
        )

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_json_object(self, mock_db_class: MagicMock, tmp_path: Path) -> None:
        result = self._invoke(tmp_path, mock_db_class, "--format", "json")
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert data["id"] == 7
        assert data["cluster_name"] == "c1"
        assert data["category"] is None
        assert len(data["changes"]) == 2

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_json_category_filter(self, mock_db_class: MagicMock, tmp_path: Path) -> None:
        result = self._invoke(tmp_path, mock_db_class, "--format", "json", "-c", "nodes")
        data = json.loads(result.stdout)
        assert data["category"] == "nodes"
        assert [c["entity"] for c in data["changes"]] == ["n1"]

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_json_empty_filtered(self, mock_db_class: MagicMock, tmp_path: Path) -> None:
        result = self._invoke(tmp_path, mock_db_class, "--format", "json", "-c", "zzz")
        assert result.exit_code == 0
        assert json.loads(result.stdout)["changes"] == []
        assert "No changes found in category 'zzz'" in result.stderr

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_csv_is_a_usage_error(self, mock_db_class: MagicMock, tmp_path: Path) -> None:
        result = self._invoke(tmp_path, mock_db_class, "--format", "csv")
        assert result.exit_code == 2
