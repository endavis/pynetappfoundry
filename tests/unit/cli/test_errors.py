"""Tests for CliError, the single command error-exit convention (ADR-0022)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

import click
import pytest
from click.testing import CliRunner
from rich.markup import escape

from pynetappfoundry.cache.completeness import CollectionGap, Completeness, FetchProblem
from pynetappfoundry.cli.commands.cache.cluster.refresh import (
    _failure_summary_lines,
    _report_summary,
)
from pynetappfoundry.cli.errors import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    CliError,
    all_failed,
    finish_run,
    incomplete_error,
    nothing_selected_error,
    raise_or_accept,
)
from pynetappfoundry.cli.main import nf


def _register(monkeypatch: pytest.MonkeyPatch, name: str, func: Callable[[], None]) -> None:
    monkeypatch.setitem(nf.commands, name, click.Command(name, callback=func))


class TestCliErrorAttributes:
    """Constructor behaviour."""

    def test_default_exit_code_is_one(self) -> None:
        assert CliError("x").exit_code == 1

    def test_exit_code_is_honoured(self) -> None:
        assert CliError("x", exit_code=2).exit_code == 2

    def test_hints_and_exc_stored(self) -> None:
        exc = ValueError("v")
        err = CliError("x", hints=["a", "b"], exc=exc)
        assert err.hints == ("a", "b")
        assert err.exc is exc

    def test_debug_is_captured_at_construction(self) -> None:
        """click shows the error after the context is gone, so debug is recorded early."""
        with click.Context(click.Command("c"), obj={"debug": True}):
            err = CliError("x")
        assert err.debug is True
        assert CliError("x").debug is False


class TestCliErrorOutput:
    """Rendering through the nf group and through a plain click command."""

    def test_exit_one_with_escaped_message(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        def bad() -> None:
            raise CliError("bad [/x]")

        _register(monkeypatch, "bad", bad)
        with caplog.at_level(logging.ERROR):
            result = CliRunner().invoke(nf, ["bad"])

        assert result.exit_code == 1
        assert "bad [/x]" in result.output
        assert "Error:" not in result.output
        assert "Unexpected error" not in result.output
        assert "Re-run with --debug" not in result.output
        assert any(r.getMessage() == "bad [/x]" for r in caplog.records)

    def test_exit_code_two(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def bad() -> None:
            raise CliError("bad", exit_code=2)

        _register(monkeypatch, "bad", bad)
        assert CliRunner().invoke(nf, ["bad"]).exit_code == 2

    def test_hints_follow_message_in_order(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def bad() -> None:
            raise CliError("the message", hints=["first hint", "second hint"])

        _register(monkeypatch, "bad", bad)
        out = CliRunner().invoke(nf, ["bad"]).output
        assert out.index("the message") < out.index("first hint") < out.index("second hint")

    def test_plain_click_command(self) -> None:
        @click.command()
        def cmd() -> None:
            raise CliError("plain failure", exit_code=2, hints=["a hint"])

        result = CliRunner().invoke(cmd, [])
        assert result.exit_code == 2
        assert "plain failure" in result.output
        assert "a hint" in result.output

    def test_message_goes_to_stdout_not_stderr(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def bad() -> None:
            raise CliError("on stdout")

        _register(monkeypatch, "bad", bad)
        result = CliRunner().invoke(nf, ["bad"])
        assert "on stdout" in result.stdout
        assert "on stdout" not in result.stderr

    def test_exc_without_debug_hides_traceback_but_logs_it(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        def bad() -> None:
            try:
                raise ValueError("inner")
            except ValueError as e:
                raise CliError("outer", exc=e) from e

        _register(monkeypatch, "bad", bad)
        with caplog.at_level(logging.ERROR):
            result = CliRunner().invoke(nf, ["bad"])

        assert result.exit_code == 1
        assert "Traceback" not in result.output
        records = [r for r in caplog.records if r.getMessage() == "outer"]
        assert records
        assert records[0].exc_info
        assert records[0].exc_info[0] is ValueError

    def test_exc_with_debug_prints_traceback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def bad() -> None:
            try:
                raise ValueError("inner")
            except ValueError as e:
                raise CliError("outer", exc=e) from e

        _register(monkeypatch, "bad", bad)
        result = CliRunner().invoke(nf, ["--debug", "bad"])

        assert result.exit_code == 1
        assert "Traceback" in result.output
        assert "outer" in result.output


class TestRefreshFailureSummary:
    """The failure summary follows the failure line as hints."""

    def test_lines_empty_without_failures(self) -> None:
        assert _failure_summary_lines({}) == []

    def test_summary_after_failure_line(self, monkeypatch: pytest.MonkeyPatch) -> None:
        summary = MagicMock()
        summary.succeeded = 1
        summary.failed = 2
        summary.failures = {"c2": ["boom [/x]"]}

        def run() -> None:
            _report_summary(summary)

        _register(monkeypatch, "rs", run)
        result = CliRunner().invoke(nf, ["rs"])

        assert result.exit_code == 1
        out = result.output
        assert out.index("Failed to refresh 2 cluster(s)") < out.index("Failure Summary:")
        assert out.index("Failure Summary:") < out.index("c2:") < out.index("boom [/x]")


class TestHistoryRestoreIncompatibleSchema:
    """An incompatible snapshot exits 1 with the schema message only once."""

    @patch("pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB")
    def test_no_bogus_restore_failure_line(self, mock_db_class: MagicMock, tmp_path: Path) -> None:
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        (config_dir / "settings.toml").write_text(
            '[ontapapi]\n[ontapapi.general]\nbase_api_path = "/api"\n'
        )
        mock_db_class.return_value.get_snapshot_at_date.return_value = {
            "id": 1,
            "after_json": '{"cache_version": 0}',
        }

        with patch(
            "pynetappfoundry.cli.commands.cache.cluster.history.is_schema_compatible",
            return_value=False,
        ):
            result = CliRunner().invoke(
                nf,
                [
                    "-c",
                    str(config_dir),
                    "cache",
                    "cluster",
                    "history",
                    "snapshot",
                    "c1",
                    "--date",
                    "2025-01-01",
                    "--restore",
                ],
                catch_exceptions=False,
            )

        assert result.exit_code == 1
        assert result.output.count("incompatible schema version") == 1
        assert "Failed to restore snapshot" not in result.output


class TestIncompleteError:
    """The shared partial-failure error (ADR-0022, #1320)."""

    def test_some_failed_message(self) -> None:
        from pynetappfoundry.cli.errors import incomplete_error

        err = incomplete_error("Report", ["a", "b"], total=3)
        assert err.exit_code == 1
        assert err.message == "Report incomplete: could not read 2 cluster(s): a, b"

    def test_all_failed_message(self) -> None:
        from pynetappfoundry.cli.errors import incomplete_error

        err = incomplete_error("Report", ["a", "b"], total=2)
        assert err.message == "Report failed: could not read any cluster: a, b"

    def test_without_total_is_incomplete(self) -> None:
        from pynetappfoundry.cli.errors import incomplete_error

        assert "incomplete" in incomplete_error("Report", ["a"]).message

    def test_raise_if_incomplete(self) -> None:
        from pynetappfoundry.cli.errors import raise_if_incomplete

        raise_if_incomplete("Report", [])
        with pytest.raises(CliError, match="could not read 1 cluster"):
            raise_if_incomplete("Report", ["a"])


class TestFinishRun:
    """The one exit rule (#1353): both table columns, 2 wins over 1."""

    @staticmethod
    def _exit_code(**kwargs: object) -> int:
        try:
            finish_run("Thing", **kwargs)  # type: ignore[arg-type]
        except click.exceptions.Exit as e:
            return e.exit_code
        except CliError as e:
            return e.exit_code
        return EXIT_OK

    @pytest.mark.parametrize(
        ("kwargs", "expected"),
        [
            ({}, EXIT_OK),
            ({"failed": ["a"]}, EXIT_FAILED),
            ({"incomplete": ["gap"]}, EXIT_FAILED),
            ({"failed": ["a"], "incomplete": ["gap"]}, EXIT_FAILED),
            ({"matched": 0}, EXIT_OK),
            ({"matched": 3}, EXIT_FAILED),
            ({"matched": 0, "failed": ["a"]}, EXIT_USAGE),
            ({"matched": 0, "incomplete": ["gap"]}, EXIT_USAGE),
            ({"matched": 3, "incomplete": ["gap"]}, EXIT_USAGE),
            ({"matched": 3, "failed": ["a"], "incomplete": ["gap"]}, EXIT_USAGE),
        ],
    )
    def test_exit_code(self, kwargs: dict[str, object], expected: int) -> None:
        assert self._exit_code(**kwargs) == expected

    def test_names_failures_and_gaps_on_stderr(self, monkeypatch: pytest.MonkeyPatch) -> None:
        gap = CollectionGap("c1", "nodes", Completeness.UNKNOWN)
        problem = FetchProblem("storage.volumes", "skipped_parent", parent="svm1")

        def run() -> None:
            finish_run("Thing", failed=["bad"], incomplete=[gap, problem, "plain text"], total=3)

        _register(monkeypatch, "fr", run)
        result = CliRunner().invoke(nf, ["fr"])
        assert result.exit_code == 1
        assert "Thing incomplete: could not read 1 cluster(s): bad" in result.stderr
        assert "c1: nodes is unknown" in result.stderr
        assert "storage.volumes: skipped_parent" in result.stderr
        assert "plain text" in result.stderr
        assert result.stdout == ""

    def test_every_cluster_failed_says_failed(self) -> None:
        with pytest.raises(CliError, match="Thing failed: could not read any cluster: a, b"):
            finish_run("Thing", failed=["a", "b"], total=2)

    def test_gap_text_is_not_parsed_as_markup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def run() -> None:
            finish_run("Thing", incomplete=["x: [/oops] gap"])

        _register(monkeypatch, "fr2", run)
        result = CliRunner().invoke(nf, ["fr2"])
        assert result.exit_code == 1
        assert "[/oops]" in result.stderr

    def test_nothing_selected_is_usage_on_stderr(self) -> None:
        err = nothing_selected_error("Nothing here")
        assert err.exit_code == EXIT_USAGE
        assert err.stderr is True

    def test_incomplete_error_wrapper_text_and_stream(self) -> None:
        err = incomplete_error("Report", ["a"], total=2)
        assert err.message == "Report incomplete: could not read 1 cluster(s): a"
        assert err.exit_code == EXIT_FAILED
        assert err.stderr is True


class TestAllFailed:
    """``all_failed`` is the shared "nothing was read" test (#1461)."""

    @pytest.mark.parametrize(
        ("failed", "total", "expected"),
        [
            ([], 3, False),
            ([], None, False),
            (["a"], 3, False),
            (["a", "b"], 3, False),
            (["a", "b", "c"], 3, True),
            (["a"], 1, True),
            (["a"], None, True),
        ],
    )
    def test_all_failed(self, failed: list[str], total: int | None, expected: bool) -> None:
        assert all_failed(failed, total) is expected


class TestFinishRunAllowPartial:
    """``--allow-partial`` accepts a known partial result, never a total failure (#1418)."""

    @staticmethod
    def _exit_code(**kwargs: object) -> int:
        return TestFinishRun._exit_code(allow_partial=True, **kwargs)

    @pytest.mark.parametrize(
        ("kwargs", "expected"),
        [
            ({"failed": ["a"], "total": 3}, EXIT_OK),
            ({"incomplete": ["gap"]}, EXIT_OK),
            ({"failed": ["a"], "incomplete": ["gap"], "total": 2}, EXIT_OK),
            ({"failed": ["a", "b"], "total": 2}, EXIT_FAILED),
            ({"failed": ["a"], "total": 1}, EXIT_FAILED),
            ({"failed": ["a"]}, EXIT_FAILED),
            ({"matched": 0, "failed": ["a", "b"], "total": 2}, EXIT_USAGE),
            ({"matched": 0, "failed": ["a"]}, EXIT_USAGE),
            ({"matched": 0, "failed": ["a"], "total": 2}, EXIT_OK),
            ({"matched": 0, "incomplete": ["gap"]}, EXIT_OK),
            ({"matched": 3, "incomplete": ["gap"]}, EXIT_FAILED),
            ({"matched": 3, "failed": ["a"], "total": 2}, EXIT_FAILED),
            ({"matched": 3}, EXIT_FAILED),
            ({"matched": 0}, EXIT_OK),
            ({}, EXIT_OK),
        ],
    )
    def test_exit_code(self, kwargs: dict[str, object], expected: int) -> None:
        assert self._exit_code(**kwargs) == expected

    def test_complete_run_prints_no_note(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _register(monkeypatch, "ap0", lambda: finish_run("Thing", allow_partial=True))
        result = CliRunner().invoke(nf, ["ap0"])
        assert result.exit_code == 0
        assert result.stderr == ""
        assert result.stdout == ""

    def test_note_is_on_stderr_and_names_the_gaps(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        def run() -> None:
            finish_run(
                "Thing",
                failed=["bad"],
                incomplete=["c1: [/oops] gap"],
                total=3,
                allow_partial=True,
            )

        _register(monkeypatch, "ap1", run)
        with caplog.at_level(logging.WARNING):
            result = CliRunner().invoke(nf, ["ap1"])
        assert result.exit_code == 0
        assert result.stdout == ""
        assert result.stderr.startswith("Accepted with --allow-partial: Thing incomplete")
        assert "could not read 1 cluster(s):" in result.stderr
        assert "bad" in result.stderr
        assert "c1: [/oops] gap" in result.stderr
        assert any(
            r.levelno == logging.WARNING and "Accepted with --allow-partial" in r.getMessage()
            for r in caplog.records
        )
        assert not any(r.levelno >= logging.ERROR for r in caplog.records)

    def test_total_failure_still_raises_the_error_on_stderr(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def run() -> None:
            finish_run("Thing", failed=["a", "b"], total=2, allow_partial=True)

        _register(monkeypatch, "ap2", run)
        result = CliRunner().invoke(nf, ["ap2"])
        assert result.exit_code == 1
        assert "Thing failed: could not read any cluster: a, b" in result.stderr
        assert "Accepted" not in result.stderr


class TestRaiseOrAccept:
    """``raise_or_accept`` raises, or prints the same text as a note."""

    def test_raises_without_accept(self) -> None:
        with pytest.raises(CliError, match="boom"):
            raise_or_accept(CliError("boom"), accept=False)

    def test_accept_prints_message_and_hints(self, capsys: pytest.CaptureFixture[str]) -> None:
        raise_or_accept(CliError("boom", hints=["detail line"], stderr=True), accept=True)
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "Accepted with --allow-partial: boom" in captured.err
        assert "detail line" in captured.err

    def test_accept_escapes_markup(self, capsys: pytest.CaptureFixture[str]) -> None:
        error = CliError("m [/x]", hints=[escape("l [bold]")], stderr=True)
        raise_or_accept(error, accept=True)
        captured = capsys.readouterr()
        assert "m [/x]" in captured.err
        assert "l [bold]" in captured.err
        assert captured.out == ""
