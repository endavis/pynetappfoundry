"""Tests for the shared click option decorators and the no-duplicates guard."""

from __future__ import annotations

import ast
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click
import pytest
from click.testing import CliRunner

import pynetappfoundry.cli
from pynetappfoundry.cli.main import nf
from pynetappfoundry.cli.options import (
    ALL_CONFIGURED_HELP,
    ALL_HELP,
    ALLOW_PARTIAL_HELP,
    CLUSTER_HELP,
    FILTER_HELP,
    FORMAT_HELP,
    OUTPUT_HELP,
    all_option,
    allow_partial_option,
    cluster_option,
    cluster_selector,
    filter_option,
    output_options,
)
from pynetappfoundry.cli.output import OutputSpec

CLI_DIR = Path(pynetappfoundry.cli.__file__).parent
SHARED_FLAGS = {"--filter", "--format", "--output", "--all", "--cluster", "--allow-partial"}
# Whatever this click version reports for an option declared without a default.
_UNSET_DEFAULT = click.Option(["--x"]).default
ALLOWED_LOCAL = {
    ("commands/utils/sqlite_to_excel.py", "--output"),
    ("commands/config/credentials.py", "--cluster"),
}


def _option(decorator: Callable[[Any], Any]) -> click.Option:
    """Apply *decorator* to a throwaway command and return its only option."""

    @click.command()
    @decorator
    def cmd(**kwargs: object) -> None:
        pass

    (opt,) = [p for p in cmd.params if isinstance(p, click.Option)]
    return opt


def _make_cmd(decorator: Callable[[Any], Any]) -> click.Command:
    @click.command()
    @decorator
    def cmd(**kwargs: object) -> None:
        click.echo(repr(sorted(kwargs.items())))

    return cmd


class TestFactories:
    """Tests for the declaration each factory produces."""

    def test_filter_defaults(self) -> None:
        opt = _option(filter_option())
        assert opt.opts == ["--filter", "-f"]
        assert opt.name == "filter"
        assert opt.is_flag is False
        assert opt.default == _UNSET_DEFAULT
        assert opt.help == FILTER_HELP

    def test_filter_param_name(self) -> None:
        assert _option(filter_option("filter_str")).name == "filter_str"

    def test_all_defaults_have_no_short_flag(self) -> None:
        opt = _option(all_option())
        assert (opt.opts, opt.name, opt.is_flag, opt.help) == (
            ["--all"],
            "query_all",
            True,
            ALL_HELP,
        )

    def test_all_short_flag(self) -> None:
        opt = _option(all_option(param_name="clear_all", help_text="H", short_flag=True))
        assert (opt.opts, opt.name, opt.help) == (["--all", "-a"], "clear_all", "H")

    def test_allow_partial_declaration(self) -> None:
        opt = _option(allow_partial_option())
        assert (opt.opts, opt.name, opt.is_flag, opt.help) == (
            ["--allow-partial"],
            "allow_partial",
            True,
            ALLOW_PARTIAL_HELP,
        )


class TestParsing:
    """Tests for how the options parse on a throwaway command."""

    @pytest.mark.parametrize("flag", ["--filter", "-f"])
    def test_filter_reaches_param(self, flag: str) -> None:
        result = CliRunner().invoke(_make_cmd(filter_option("filter_str")), [flag, "{}"])
        assert result.exit_code == 0
        assert "('filter_str', '{}')" in result.output

    @pytest.mark.parametrize(
        ("factory", "flag", "name"),
        [
            (all_option, "--all", "query_all"),
        ],
    )
    def test_flags_true_when_passed_false_when_absent(
        self, factory: Callable[[], Callable[[Any], Any]], flag: str, name: str
    ) -> None:
        cmd = _make_cmd(factory())
        assert f"('{name}', True)" in CliRunner().invoke(cmd, [flag]).output
        assert f"('{name}', False)" in CliRunner().invoke(cmd, []).output

    def test_short_a_only_with_short_flag(self) -> None:
        assert CliRunner().invoke(_make_cmd(all_option()), ["-a"]).exit_code == 2
        result = CliRunner().invoke(_make_cmd(all_option(short_flag=True)), ["-a"])
        assert result.exit_code == 0
        assert "('query_all', True)" in result.output


# (command path, supported formats, default)
OUTPUT_COMMANDS: list[tuple[str, list[str], str]] = [
    ("data query", ["table", "json", "csv"], "table"),
    ("data find", ["table", "json", "csv"], "table"),
    ("data compliance", ["table", "json", "csv"], "table"),
    ("cache cluster show", ["table", "json"], "table"),
    ("cache cluster history list", ["table", "json"], "table"),
    ("cache cluster history show", ["table", "json"], "table"),
    ("cache cluster history snapshot", ["table", "json"], "table"),
    ("cache schema", ["table", "json"], "table"),
    ("doctor", ["table", "json"], "table"),
    ("licenses get", ["table", "json", "csv"], "table"),
    ("events get", ["json", "csv"], "csv"),
    ("cluster spi list", ["table", "json"], "table"),
    ("cifs sessions", ["table", "json", "csv"], "table"),
    ("cache cluster status", ["table", "json", "csv"], "table"),
    ("cache occm status", ["table", "json", "csv"], "table"),
    ("cache occm agents", ["table", "json", "csv"], "table"),
    ("cache aiqum status", ["table", "json", "csv"], "table"),
    ("licenses check", ["table", "json", "csv"], "table"),
    ("licenses savings", ["table", "json", "csv"], "table"),
    ("cache cluster history diff", ["table", "json"], "table"),
]


def _resolve(path: str) -> click.Command:
    cmd: click.Command = nf
    for part in path.split():
        assert isinstance(cmd, click.Group)
        found = cmd.commands[part]
        cmd = found
    return cmd


class TestOutputOptions:
    """``output_options`` and the 19 commands that carry it."""

    def test_declaration(self) -> None:
        @click.command()
        @output_options("table", "json", default="table")
        def cmd(output: object) -> None:
            click.echo(repr(output))

        opts = {p.name: p for p in cmd.params if isinstance(p, click.Option)}
        assert list(opts) == ["output_format", "output_path"]
        assert opts["output_format"].opts == ["--format"]
        assert isinstance(opts["output_format"].type, click.Choice)
        assert list(opts["output_format"].type.choices) == ["table", "json"]
        assert opts["output_format"].help == FORMAT_HELP.format(default="table")
        assert opts["output_path"].opts == ["--output"]
        assert opts["output_path"].help == OUTPUT_HELP
        path_type = opts["output_path"].type
        assert isinstance(path_type, click.Path)
        assert path_type.dir_okay is False

    def test_injects_output_spec(self) -> None:
        @click.command()
        @output_options("table", "json")
        def cmd(output: OutputSpec) -> None:
            click.echo(f"{output.format.value}|{output.path}")

        assert CliRunner().invoke(cmd, []).output.strip() == "table|None"
        assert CliRunner().invoke(cmd, ["--format", "json"]).output.strip() == "json|None"

    @pytest.mark.parametrize(("path", "formats", "default"), OUTPUT_COMMANDS)
    def test_command_declares_options(self, path: str, formats: list[str], default: str) -> None:
        params = {p.name: p for p in _resolve(path).params if isinstance(p, click.Option)}
        fmt = params["output_format"]
        assert isinstance(fmt.type, click.Choice)
        assert list(fmt.type.choices) == formats
        assert f"default: {default}" in (fmt.help or "")
        assert params["output_path"].opts == ["--output"]
        assert fmt.opts == ["--format"]

    @pytest.mark.parametrize(("path", "formats", "default"), OUTPUT_COMMANDS)
    def test_bad_extension_exits_2(
        self, path: str, formats: list[str], default: str, tmp_path: Path
    ) -> None:
        required = {
            "data query": ["a.b"],
            "data find": ["storage.volumes"],
            "cluster spi list": ["--node", "n1"],
            "cache cluster history show": ["1"],
            "cache cluster history diff": ["1"],
            "cache cluster history snapshot": ["c1", "--date", "2025-01-01"],
        }.get(path, [])
        result = CliRunner().invoke(
            nf, [*path.split(), *required, "--output", str(tmp_path / "x.txt")]
        )
        assert result.exit_code == 2, result.output
        assert "Cannot infer the format" in result.output

    def test_no_command_declares_json_or_csv_flags(self) -> None:
        """The old ``--json`` and ``--csv`` flags are gone from the whole tree."""
        found: list[str] = []

        def walk(cmd: click.Command, path: str) -> None:
            for param in cmd.params:
                if isinstance(param, click.Option) and {"--json", "--csv"} & set(param.opts):
                    found.append(f"{path}: {param.opts}")
            if isinstance(cmd, click.Group):
                for name, sub in cmd.commands.items():
                    walk(sub, f"{path} {name}")

        walk(nf, "nf")
        assert found == []


class TestHelpSmoke:
    """--help still renders the shared options."""

    @pytest.mark.parametrize(
        ("args", "expected"),
        [
            (["data", "query", "--help"], ["-C, --cluster", "-f, --filter", "JSON cluster filter"]),
            (
                ["licenses", "get", "--help"],
                ["-C, --cluster", "-f, --filter", "JSON cluster filter"],
            ),
            (
                ["cache", "cluster", "refresh", "--help"],
                ["-C, --cluster", "-a, --all", "-f, --filter"],
            ),
            (["reports", "locks", "--help"], ["-C, --cluster", "-a, --all", "-f, --filter"]),
            (
                ["cifs", "sessions", "--help"],
                ["-C, --cluster", "-f, --filter", "--format [table|json|csv]", "--output FILE"],
            ),
        ],
    )
    def test_help(self, args: list[str], expected: list[str]) -> None:
        result = CliRunner().invoke(nf, args)
        assert result.exit_code == 0
        for text in expected:
            assert text in result.output


# (command path, extra arguments a valid invocation needs)
SELECTOR_COMMANDS: list[tuple[str, list[str]]] = [
    ("data query", ["a.b"]),
    ("data find", ["storage.volumes"]),
    ("data compliance", []),
    ("cache cluster refresh", []),
    ("cache cluster clear", []),
    ("reports html", []),
    ("reports inventory", []),
    ("reports locks", []),
    ("reports space-usage", []),
    ("licenses get", []),
    ("cluster spi list", ["--node", "n1"]),
    ("cluster spi get", ["--node", "n1", "f.txt"]),
    ("licenses check", []),
    ("licenses savings", []),
    ("events get", []),
    ("events save-azure", []),
    ("cifs sessions", []),
    ("metrics dump", ["--source", "dii", "--date", "2025-01-01"]),
    ("cluster exec", ["version"]),
]


def test_cluster_option_declaration() -> None:
    @click.command()
    @cluster_option()
    def cmd(**kwargs: object) -> None:
        pass

    (opt,) = [p for p in cmd.params if isinstance(p, click.Option)]
    assert opt.name == "cluster_names"
    assert opt.opts == ["--cluster", "-C"]
    assert opt.multiple is True
    assert opt.help == CLUSTER_HELP


class TestClusterSelector:
    """The selector declaration and the 17 commands that carry it."""

    def test_declares_three_options(self) -> None:
        @click.command()
        @cluster_selector()
        def cmd(**kwargs: object) -> None:
            pass

        opts = {p.name: p for p in cmd.params if isinstance(p, click.Option)}
        assert list(opts) == ["cluster_names", "filter_str", "select_all"]
        assert opts["cluster_names"].opts == ["--cluster", "-C"]
        assert opts["cluster_names"].multiple is True
        assert opts["cluster_names"].help == CLUSTER_HELP
        assert opts["filter_str"].opts == ["--filter", "-f"]
        assert opts["filter_str"].help == FILTER_HELP
        assert opts["select_all"].opts == ["--all", "-a"]
        assert opts["select_all"].is_flag is True
        assert opts["select_all"].help == ALL_CONFIGURED_HELP

    def test_all_help_override(self) -> None:
        @click.command()
        @cluster_selector(all_help="Custom.")
        def cmd(**kwargs: object) -> None:
            pass

        (opt,) = [p for p in cmd.params if isinstance(p, click.Option) and p.name == "select_all"]
        assert opt.help == "Custom."

    @pytest.mark.parametrize(("path", "extra"), SELECTOR_COMMANDS)
    def test_command_declares_selector(self, path: str, extra: list[str]) -> None:
        names = {p.opts[0]: p for p in _resolve(path).params if isinstance(p, click.Option)}
        assert names["--cluster"].opts == ["--cluster", "-C"]
        assert names["--cluster"].multiple is True
        assert names["--filter"].opts == ["--filter", "-f"]
        assert names["--all"].opts == ["--all", "-a"]

    @pytest.mark.parametrize(("path", "extra"), SELECTOR_COMMANDS)
    def test_no_selector_exits_2(self, path: str, extra: list[str]) -> None:
        result = CliRunner().invoke(nf, [*path.split(), *extra])
        assert result.exit_code == 2, result.output
        assert "Select clusters with --cluster/-C, --filter/-f or --all/-a." in result.output

    @pytest.mark.parametrize(("path", "extra"), SELECTOR_COMMANDS)
    def test_cluster_with_all_exits_2(self, path: str, extra: list[str]) -> None:
        result = CliRunner().invoke(nf, [*path.split(), "-C", "x", "--all", *extra])
        assert result.exit_code == 2, result.output
        assert "Use only one of --cluster/-C, --filter/-f and --all/-a." in result.output

    @pytest.mark.parametrize(
        "path", ["cache cluster clear", "cache aiqum clear", "cache occm clear"]
    )
    def test_clear_commands_force_is_y(self, path: str) -> None:
        (opt,) = [
            p for p in _resolve(path).params if isinstance(p, click.Option) and p.name == "force"
        ]
        assert opt.opts == ["--force", "-y"]

    def test_every_with_config_file_uses_the_selector(self) -> None:
        missing = []
        for path in sorted(CLI_DIR.rglob("commands/**/*.py")):
            text = path.read_text(encoding="utf-8")
            if "@with_config(" in text and "@cluster_selector(" not in text:
                missing.append(path.relative_to(CLI_DIR).as_posix())
        assert missing == []


def _shared_flag_hits(root: Path) -> set[tuple[str, str]]:
    """Return (relative path, flag) for each ``option(...)`` call declaring a shared flag."""
    hits: set[tuple[str, str]] = set()
    for path in sorted(root.rglob("*.py")):
        if path.name == "options.py" and path.parent == root:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name != "option":
                continue
            for arg in node.args:
                if isinstance(arg, ast.Constant) and arg.value in SHARED_FLAGS:
                    hits.add((path.relative_to(root).as_posix(), str(arg.value)))
    return hits


def test_no_duplicate_shared_option_declarations() -> None:
    """Test that only the allowlisted command declares a shared flag by hand."""
    assert _shared_flag_hits(CLI_DIR) == ALLOWED_LOCAL


def test_guard_detects_hand_written_options(tmp_path: Path) -> None:
    """Test that the scan catches both call forms and ignores docstrings."""
    (tmp_path / "sample.py").write_text(
        "import click\n"
        "from click import option\n"
        '@click.option("--format", "output_format")\n'
        '@option("--all")\n'
        "def f() -> None:\n"
        '    """Mentions "--format" and click.option("--output")."""\n',
        encoding="utf-8",
    )
    assert _shared_flag_hits(tmp_path) == {("sample.py", "--format"), ("sample.py", "--all")}


#: The commands that accept a known partial result (#1418, #1461). Each ends through
#: ``finish_run`` or ``raise_or_accept``. ``nf cluster exec`` and ``nf cache cluster clear``
#: do not.
ALLOW_PARTIAL_COMMANDS = {
    "nf cache cluster refresh",
    "nf cache cluster history diff",
    "nf cifs sessions",
    "nf data query",
    "nf data find",
    "nf data compliance",
    "nf licenses get",
    "nf licenses savings",
    "nf reports html",
    "nf reports inventory",
    "nf reports space-usage",
    "nf reports locks",
    "nf events get",
    "nf events save-azure",
    "nf licenses check",
    "nf cache aiqum refresh",
    "nf cache occm refresh",
    "nf metrics dump",
}


def _walk_commands(cmd: click.Command, path: str) -> list[tuple[str, click.Command]]:
    found = [(path, cmd)]
    if isinstance(cmd, click.Group):
        for name, sub in cmd.commands.items():
            found.extend(_walk_commands(sub, f"{path} {name}"))
    return found


class TestAllowPartial:
    """Tests for which commands declare ``--allow-partial``."""

    def test_option_works_on_a_throwaway_command(self) -> None:
        cmd = _make_cmd(allow_partial_option())
        assert "('allow_partial', True)" in CliRunner().invoke(cmd, ["--allow-partial"]).output
        assert "('allow_partial', False)" in CliRunner().invoke(cmd, []).output

    def test_exactly_the_listed_commands_declare_it(self) -> None:
        declared = {
            path
            for path, cmd in _walk_commands(nf, "nf")
            if any("--allow-partial" in getattr(p, "opts", []) for p in cmd.params)
        }
        assert declared == ALLOW_PARTIAL_COMMANDS
        assert "nf cache cluster clear" not in declared
        assert "nf cluster exec" not in declared
