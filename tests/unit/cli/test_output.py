"""Tests for the shared --format/--output resolution and writers."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import click
import pytest
from click.testing import CliRunner

from pynetappfoundry.cli.errors import CliError
from pynetappfoundry.cli.main import nf
from pynetappfoundry.cli.options import output_options
from pynetappfoundry.cli.output import (
    OutputFormat,
    OutputSpec,
    resolve_output,
    write_csv,
    write_json,
    write_text,
)
from pynetappfoundry.cli.utils import (
    MESSAGES_TO_STDERR_META,
    err_console,
    message_console,
    print_warning,
)
from tests.unit.cli._assertions import assert_cli_exit

ALL = ("table", "json", "csv")


def _exit_code(**kwargs: Any) -> int:
    with pytest.raises(CliError) as info:
        OutputSpec.from_params(**kwargs)
    return info.value.exit_code


class TestFromParams:
    """Resolution of --format and --output."""

    def test_default_applies(self) -> None:
        spec = OutputSpec.from_params(None, None, formats=ALL)
        assert spec == OutputSpec(OutputFormat.TABLE, None)
        assert not spec.is_machine

    def test_command_default_applies(self) -> None:
        spec = OutputSpec.from_params(None, None, formats=("json", "csv"), default="csv")
        assert spec.format is OutputFormat.CSV

    def test_explicit_format_kept(self) -> None:
        assert OutputSpec.from_params("json", None, formats=ALL).format is OutputFormat.JSON

    @pytest.mark.parametrize(
        ("name", "expected"),
        [("a.json", OutputFormat.JSON), ("a.csv", OutputFormat.CSV), ("a.JSON", OutputFormat.JSON)],
    )
    def test_extension_inferred(self, name: str, expected: OutputFormat, tmp_path: Path) -> None:
        spec = OutputSpec.from_params(None, tmp_path / name, formats=ALL)
        assert spec.format is expected
        assert spec.path == tmp_path / name

    @pytest.mark.parametrize("name", ["a.txt", "noext"])
    def test_unknown_extension_exits_2(self, name: str, tmp_path: Path) -> None:
        assert _exit_code(output_format=None, output_path=tmp_path / name, formats=ALL) == 2

    def test_explicit_format_beats_extension(self, tmp_path: Path) -> None:
        spec = OutputSpec.from_params("json", tmp_path / "a.csv", formats=ALL)
        assert spec.format is OutputFormat.JSON

    def test_unsupported_inferred_format_exits_2(self, tmp_path: Path) -> None:
        code = _exit_code(
            output_format=None, output_path=tmp_path / "a.csv", formats=("table", "json")
        )
        assert code == 2

    def test_output_with_table_exits_2(self, tmp_path: Path) -> None:
        code = _exit_code(output_format="table", output_path=tmp_path / "a.json", formats=ALL)
        assert code == 2


class TestRejectWith:
    def test_machine_mode_exits_2(self) -> None:
        with pytest.raises(CliError, match="--raw") as info:
            OutputSpec(OutputFormat.JSON).reject_with("--raw")
        assert info.value.exit_code == 2

    def test_table_mode_is_a_no_op(self) -> None:
        OutputSpec(OutputFormat.TABLE).reject_with("--raw")


class TestResolveOutput:
    """The machine-mode flag on the click context."""

    @staticmethod
    def _meta(args: list[str]) -> bool:
        seen: dict[str, bool] = {}

        @click.command()
        @output_options("table", "json", "csv")
        def cmd(output: OutputSpec) -> None:
            ctx = click.get_current_context()
            seen["flag"] = bool(ctx.meta.get(MESSAGES_TO_STDERR_META))

        result = CliRunner().invoke(cmd, args)
        assert result.exit_code == 0, result.output
        return seen["flag"]

    def test_table_leaves_flag_unset(self) -> None:
        assert self._meta([]) is False

    @pytest.mark.parametrize("args", [["--format", "json"], ["--format", "csv"]])
    def test_machine_formats_set_flag(self, args: list[str]) -> None:
        assert self._meta(args) is True

    def test_output_sets_flag(self, tmp_path: Path) -> None:
        assert self._meta(["--output", str(tmp_path / "a.json")]) is True

    def test_flag_set_before_validation(self) -> None:
        """A bad --output already routes its error to stderr."""

        @click.command()
        @output_options("table", "json")
        def cmd(output: OutputSpec) -> None:
            pass

        result = CliRunner().invoke(cmd, ["--output", "a.txt"])
        assert result.exit_code == 2
        assert "Cannot infer" in result.stderr
        assert "Cannot infer" not in result.stdout

    def test_resolve_without_context(self) -> None:
        spec = resolve_output("json", None, formats=ALL)
        assert spec.format is OutputFormat.JSON


class TestWriters:
    def test_text_to_stdout(self, capsys: pytest.CaptureFixture[str]) -> None:
        write_text(OutputSpec(OutputFormat.JSON), "[1, 2]")
        assert capsys.readouterr().out == "[1, 2]\n"

    def test_json_parses_back(self, capsys: pytest.CaptureFixture[str]) -> None:
        write_json(OutputSpec(OutputFormat.JSON), {"a": [1, "[x]"]}, indent=2)
        assert json.loads(capsys.readouterr().out) == {"a": [1, "[x]"]}

    def test_csv_parses_back(self, capsys: pytest.CaptureFixture[str]) -> None:
        write_csv(OutputSpec(OutputFormat.CSV), ["a", "b"], [["1", "x,y"], ["2", "[z]"]])
        rows = list(csv.reader(io.StringIO(capsys.readouterr().out)))
        assert rows == [["a", "b"], ["1", "x,y"], ["2", "[z]"]]

    def test_csv_to_stdout_passes_no_crlf_to_echo(self) -> None:
        # csv.writer ends rows with "\r\n"; stdout must get "\n" so a text-mode
        # stream does not print "\r\r\n" on Windows. Checked at the echo call,
        # because CliRunner and capsys drop the "\r" on POSIX and hide the bug.
        with patch("pynetappfoundry.cli.output.click.echo") as echo:
            write_csv(OutputSpec(OutputFormat.CSV), ["a", "b"], [["1", "2"]])
        written = echo.call_args.args[0]
        assert written == "a,b\n1,2\n"

    def test_file_creates_parents_and_is_utf8(self, tmp_path: Path) -> None:
        target = tmp_path / "a" / "b" / "out.csv"
        write_csv(OutputSpec(OutputFormat.CSV, target), ["h"], [["é"], ["x"]])
        raw = target.read_bytes()
        assert raw == "h\r\né\r\nx\r\n".encode()

    def test_oserror_exits_1(self, tmp_path: Path) -> None:
        blocker = tmp_path / "file"
        blocker.write_text("x", encoding="utf-8")
        with pytest.raises(CliError) as info:
            write_text(OutputSpec(OutputFormat.JSON, blocker / "out.json"), "{}")
        assert info.value.exit_code == 1

    def test_confirmation_goes_to_stderr(self, tmp_path: Path) -> None:
        @click.command()
        @output_options("json")
        def cmd(output: OutputSpec) -> None:
            write_json(output, {"a": 1})

        target = tmp_path / "o.json"
        result = CliRunner().invoke(cmd, ["--output", str(target)])
        assert result.exit_code == 0, result.output
        assert "JSON written to" in result.stderr
        assert result.stdout == ""


class TestMessageRouting:
    def test_message_console_follows_flag(self) -> None:
        assert message_console().stderr is False
        assert message_console(stderr=True) is err_console

        @click.command()
        def cmd() -> None:
            click.get_current_context().meta[MESSAGES_TO_STDERR_META] = True
            assert message_console() is err_console
            print_warning("careful")

        result = CliRunner().invoke(cmd, [])
        assert "careful" in result.stderr
        assert "careful" not in result.stdout

    def test_clierror_stream_follows_mode(self) -> None:
        @click.command()
        @output_options("table", "json")
        def cmd(output: OutputSpec) -> None:
            raise CliError("boom")

        machine = CliRunner().invoke(cmd, ["--format", "json"])
        assert "boom" in machine.stderr
        assert "boom" not in machine.stdout
        table = CliRunner().invoke(cmd, [])
        assert "boom" in table.stdout
        assert "boom" not in table.stderr


class TestCommandStreams:
    """JSON on stdout and messages on stderr, through real commands."""

    def test_schema_json_parses(self) -> None:
        result = CliRunner().invoke(nf, ["cache", "schema", "--format", "json"])
        assert result.exit_code == 0, result.output
        assert "properties" in json.loads(result.stdout)

    def test_schema_output_file(self, tmp_path: Path) -> None:
        target = tmp_path / "s.json"
        result = CliRunner().invoke(nf, ["cache", "schema", "--output", str(target)])
        assert result.exit_code == 0, result.output
        assert "properties" in json.loads(target.read_text(encoding="utf-8"))

    def test_schema_bad_extension_exits_2(self, tmp_path: Path) -> None:
        result = CliRunner().invoke(nf, ["cache", "schema", "--output", str(tmp_path / "s.txt")])
        assert_cli_exit(result, 2, "Cannot infer the format")

    @pytest.mark.parametrize(
        "args",
        [
            ["cache", "schema", "--flat", "--format", "json"],
            ["data", "query", "--raw", "--format", "json", "-C", "x", "a.b"],
            ["data", "find", "--count", "--format", "csv", "-C", "x", "storage.volumes"],
        ],
    )
    def test_table_only_options_exit_2(self, args: list[str]) -> None:
        result = CliRunner().invoke(nf, args)
        assert result.exit_code == 2, result.output
        assert "only works with --format table" in result.output

    def test_show_list_mode_json(self, tmp_path: Path) -> None:
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        db = MagicMock()
        db.list_clusters.return_value = [
            {"cluster_name": "c1", "cached_at": "2024-01-01", "cache_version": 1}
        ]
        with (
            patch(
                "pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB", return_value=db
            ),
            patch("pynetappfoundry.cli.commands.cache.cluster.show.Config"),
        ):
            result = CliRunner().invoke(
                nf, ["-c", str(config_dir), "cache", "cluster", "show", "--format", "json"]
            )
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)[0]["cluster_name"] == "c1"

    def test_history_list_json(self, tmp_path: Path) -> None:
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        db = MagicMock()
        db.get_change_history.return_value = [{"id": 1, "cluster_name": "c1"}]
        db.get_history_count.return_value = 1
        with (
            patch(
                "pynetappfoundry.cli.commands.cache.cluster.history.CacheHistoryDB",
                return_value=db,
            ),
            patch("pynetappfoundry.cli.commands.cache.cluster.history.Config"),
        ):
            result = CliRunner().invoke(
                nf,
                ["-c", str(config_dir), "cache", "cluster", "history", "list", "--format", "json"],
            )
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == [{"id": 1, "cluster_name": "c1"}]

    def test_query_warning_goes_to_stderr(self, tmp_path: Path) -> None:
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        db = MagicMock()
        db.list_clusters.return_value = []
        with (
            patch("pynetappfoundry.cli.commands.data.query.ClusterMetadataDB", return_value=db),
            patch("pynetappfoundry.cli.commands.data.query.Config"),
        ):
            result = CliRunner().invoke(
                nf,
                ["-c", str(config_dir), "data", "query", "--all", "--format", "json", "a.b"],
            )
        assert result.exit_code == 0, result.output
        assert "No cached clusters found" in result.stderr
        assert result.stdout == "{}\n"
