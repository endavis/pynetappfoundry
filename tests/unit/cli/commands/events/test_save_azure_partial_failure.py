"""Partial-failure exit behaviour of events save-azure (#1320, ADR-0022)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from pynetappfoundry.cli.commands.events.azevents import ClusterData, save_azure

MODULE = "pynetappfoundry.cli.commands.events.azevents"


def _run(clusters: dict[str, dict[str, Any]], bad: set[str]) -> tuple[Any, list[str]]:
    cfg = MagicMock()
    cfg.get_clusters.return_value = clusters
    processed: list[str] = []

    def fake_gather(self: ClusterData) -> None:
        if self.name in bad:
            self.failed = True

    def fake_process(self: ClusterData) -> None:
        processed.append(self.name)

    with (
        patch("pynetappfoundry.cli.decorators.Config", return_value=cfg),
        patch(f"{MODULE}.AzEventsDB"),
        patch.object(ClusterData, "gather_data", fake_gather),
        patch.object(ClusterData, "process_data", fake_process),
    ):
        result = CliRunner().invoke(save_azure, ["--all"], obj={})
    return result, processed


AZ = {"cloud": "azure", "ip": "1.1.1.1"}


def test_partial_failure_exits_one_and_saves_the_rest() -> None:
    result, processed = _run({"good": AZ, "bad": AZ}, {"bad"})
    assert result.exit_code == 1, result.output
    assert processed == ["good"]
    assert "Azure events saved for 1 of 2 cluster(s)" in result.output
    assert "Azure events incomplete: could not read 1 cluster(s): bad" in result.output


def test_all_failed_exits_one_without_saved_message() -> None:
    result, processed = _run({"a": AZ, "b": AZ}, {"a", "b"})
    assert result.exit_code == 1, result.output
    assert processed == []
    assert "could not read any cluster: a, b" in result.output
    assert "saved" not in result.output


def test_all_ok_exits_zero() -> None:
    result, processed = _run({"a": AZ}, set())
    assert result.exit_code == 0, result.output
    assert processed == ["a"]
    assert "Azure events saved to database" in result.output


def test_no_azure_clusters_selected() -> None:
    result, processed = _run({"a": {"cloud": "aws", "ip": "1"}}, set())
    assert result.exit_code == 0, result.output
    assert processed == []
    assert "No Azure clusters selected." in result.output
    assert "saved" not in result.output


def _run_flag(
    clusters: dict[str, dict[str, Any]],
    bad: set[str],
    args: list[str],
    process_error: Exception | None = None,
) -> Any:
    cfg = MagicMock()
    cfg.get_clusters.return_value = clusters

    def fake_gather(self: ClusterData) -> None:
        if self.name in bad:
            self.failed = True

    def fake_process(self: ClusterData) -> None:
        if process_error is not None:
            raise process_error

    with (
        patch("pynetappfoundry.cli.decorators.Config", return_value=cfg),
        patch(f"{MODULE}.AzEventsDB"),
        patch.object(ClusterData, "gather_data", fake_gather),
        patch.object(ClusterData, "process_data", fake_process),
    ):
        return CliRunner().invoke(save_azure, args, obj={})


class TestAllowPartial:
    """``--allow-partial`` on ``events save-azure`` (#1461)."""

    def test_partial_failure_is_accepted_with_same_stdout(self) -> None:
        clusters = {"good": AZ, "bad": AZ}
        without = _run_flag(clusters, {"bad"}, ["--all"])
        with_flag = _run_flag(clusters, {"bad"}, ["--all", "--allow-partial"])
        assert without.exit_code == 1
        assert with_flag.exit_code == 0, with_flag.output
        assert without.stdout == with_flag.stdout
        assert "saved for 1 of 2" in with_flag.stdout
        assert "saved to database" not in with_flag.stdout
        assert "Accepted with --allow-partial" in with_flag.stderr
        assert "bad" in with_flag.stderr

    def test_all_failed_still_exits_one(self) -> None:
        result = _run_flag({"a": AZ, "b": AZ}, {"a", "b"}, ["--all", "--allow-partial"])
        assert result.exit_code == 1, result.output
        assert "Accepted" not in result.output

    def test_process_data_error_exits_one(self) -> None:
        result = _run_flag(
            {"a": AZ, "b": AZ},
            {"b"},
            ["--all", "--allow-partial"],
            process_error=RuntimeError("database is locked"),
        )
        assert result.exit_code == 1, result.output
        assert "Accepted" not in result.output
