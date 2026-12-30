"""Tests for cache history CLI rendering."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from pynetappfoundry.cli.main import nf
from tests.unit.cli._assertions import assert_cli_exit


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
        assert_cli_exit(result, 2, "'csv' is not one of")


class TestListUnknownCluster:
    """``history list CLUSTER`` rejects a name that is neither configured nor has history."""

    @staticmethod
    def _run(tmp_path: Path, mock_db_class: MagicMock, total: int, *args: str) -> Any:
        config_dir = _config_dir(tmp_path)
        (config_dir / "c.toml").write_text(
            '[settings]\ntype = "data"\n\n[clusters.known]\nip = "10.0.0.1"\n'
        )
        db = mock_db_class.return_value
        db.get_change_by_id.return_value = None
        db.get_change_history.return_value = (
            []
            if total == 0
            else [
                {
                    "id": 1,
                    "cluster_name": "gone",
                    "changed_at": "2025-01-01T00:00:00",
                    "summary": [],
                }
            ]
        )
        db.get_history_count.return_value = total
        return CliRunner().invoke(
            nf, ["-c", str(config_dir), "cache", "cluster", "history", "list", *args]
        )

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_unknown_cluster_exits_2(self, mock_db_class: MagicMock, tmp_path: Path) -> None:
        result = self._run(tmp_path, mock_db_class, 0, "nope")
        assert result.exit_code == 2
        assert "not in the configuration" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_unknown_cluster_json_exits_2_without_output(
        self, mock_db_class: MagicMock, tmp_path: Path
    ) -> None:
        result = self._run(tmp_path, mock_db_class, 0, "nope", "--format", "json")
        assert result.exit_code == 2
        assert "[]" not in result.stdout

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_configured_cluster_without_history_warns(
        self, mock_db_class: MagicMock, tmp_path: Path
    ) -> None:
        result = self._run(tmp_path, mock_db_class, 0, "known")
        assert result.exit_code == 0
        assert "No change history found for cluster 'known'" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_removed_cluster_with_history_still_lists(
        self, mock_db_class: MagicMock, tmp_path: Path
    ) -> None:
        result = self._run(tmp_path, mock_db_class, 1, "gone")
        assert result.exit_code == 0
        assert "gone" in result.output


class TestShowDiffUnconfirmed:
    """A diff that shows an unconfirmed change exits 1 (#1353)."""

    @staticmethod
    def _invoke(tmp_path: Path, mock_db_class: MagicMock, *args: str) -> Any:
        summary: list[dict[str, object]] = [
            {"type": "added", "category": "nodes", "entity": "n1"},
            {"type": "unconfirmed", "was": "removed", "category": "cloud", "entity": "cloud"},
        ]
        mock_db_class.return_value.get_change_by_id.return_value = {
            "id": 9,
            "cluster_name": "c1",
            "changed_at": "2025-01-01T00:00:00",
            "summary": summary,
        }
        return CliRunner().invoke(
            nf,
            ["-c", str(_config_dir(tmp_path)), "cache", "cluster", "history", "diff", "9", *args],
        )

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_table_lists_unconfirmed_and_exits_1(
        self, mock_db_class: MagicMock, tmp_path: Path
    ) -> None:
        result = self._invoke(tmp_path, mock_db_class)
        assert result.exit_code == 1
        assert "Unconfirmed (1)" in result.output
        assert "cloud: cloud (was removed; collection incomplete)" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_json_parses_on_stdout_and_exits_1(
        self, mock_db_class: MagicMock, tmp_path: Path
    ) -> None:
        result = self._invoke(tmp_path, mock_db_class, "--format", "json")
        assert result.exit_code == 1
        assert json.loads(result.stdout)["changes"][1]["type"] == "unconfirmed"
        assert "was removed" in result.stderr

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_confirmed_diff_still_exits_0(self, mock_db_class: MagicMock, tmp_path: Path) -> None:
        mock_db_class.return_value.get_change_by_id.return_value = {
            "id": 9,
            "cluster_name": "c1",
            "changed_at": "2025-01-01T00:00:00",
            "summary": [{"type": "added", "category": "nodes", "entity": "n1"}],
        }
        result = CliRunner().invoke(
            nf,
            ["-c", str(_config_dir(tmp_path)), "cache", "cluster", "history", "diff", "9"],
        )
        assert result.exit_code == 0

    def test_brief_summary_counts_unconfirmed(self) -> None:
        from pynetappfoundry.cli.commands.cache.cluster.history import _format_summary_brief

        brief = _format_summary_brief(
            [{"type": "added"}, {"type": "unconfirmed"}, {"type": "unconfirmed"}]
        )
        assert brief == "+1 ?2"


class TestShowDiffAllowPartial:
    """``--allow-partial`` accepts unconfirmed changes; the output does not change (#1418)."""

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_json_is_the_same_and_exit_goes_from_1_to_0(
        self, mock_db_class: MagicMock, tmp_path: Path
    ) -> None:
        invoke = TestShowDiffUnconfirmed._invoke
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        plain = invoke(tmp_path / "a", mock_db_class, "--format", "json")
        accepted = invoke(tmp_path / "b", mock_db_class, "--format", "json", "--allow-partial")
        assert (plain.exit_code, accepted.exit_code) == (1, 0)
        assert accepted.stdout == plain.stdout
        assert "Accepted with --allow-partial" in accepted.stderr
        assert "was removed" in accepted.stderr

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_table_lists_unconfirmed_and_exits_0(
        self, mock_db_class: MagicMock, tmp_path: Path
    ) -> None:
        result = TestShowDiffUnconfirmed._invoke(tmp_path, mock_db_class, "--allow-partial")
        assert result.exit_code == 0
        assert "Unconfirmed (1)" in result.output
