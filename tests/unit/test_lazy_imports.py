"""Guards for the lazy imports that keep ``nf`` start-up fast (#1454, ADR-0046)."""

from __future__ import annotations

import ast
import json
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import pynetappfoundry

PACKAGE_DIR = Path(pynetappfoundry.__file__).parent

# pydantic is not listed: the eager _perf_patches import loads it.
HEAVY_MODULES = [
    "requests",
    "urllib3",
    "paramiko",
    "cryptography",
    "netapp_ontap",
    "xlsxwriter",
    "jsonschema",
    "yaml",
    "tomlkit",
    "tenacity",
    "yattag",
]


def _run_python(
    code: str, *args: str, check: bool = True, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code), *args],
        check=check,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )


def _last_json(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    data: dict[str, object] = json.loads(result.stdout.strip().splitlines()[-1])
    return data


def _package_files() -> list[Path]:
    return sorted(PACKAGE_DIR.rglob("*.py"))


def _imports(path: Path) -> list[ast.Import | ast.ImportFrom]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]


def _module_name(path: Path) -> str:
    rel = path.relative_to(PACKAGE_DIR).with_suffix("")
    parts = [pynetappfoundry.__name__, *rel.parts]
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


class TestPerfPatches:
    def test_patch_is_active_after_package_import(self) -> None:
        """Importing the package alone applies the pydantic patch."""
        code = """
            import json, sys
            import pynetappfoundry
            from pydantic._internal import _fields
            print(json.dumps({
                "loaded": "pynetappfoundry._perf_patches" in sys.modules,
                "patched": type(_fields.takes_validated_data_argument).__name__,
            }))
            """
        data = _last_json(_run_python(code))
        assert data["loaded"] is True
        assert data["patched"] == "_lru_cache_wrapper"

    def test_patch_import_is_first_and_eager(self) -> None:
        init = PACKAGE_DIR / "__init__.py"
        tree = ast.parse(init.read_text(encoding="utf-8"))
        first = next(n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom)))
        assert isinstance(first, ast.Import)
        assert first.names[0].name == "pynetappfoundry._perf_patches"
        assert not first.is_lazy


class TestStaysLight:
    def test_cli_help_skips_heavy_modules(self) -> None:
        code = """
            import json, sys
            code = 0
            try:
                from pynetappfoundry.cli import nf
                nf(['--help'])
            except SystemExit as exc:
                code = exc.code or 0
            heavy = json.loads(sys.argv[1])
            print(json.dumps({"code": code, "heavy": [m for m in heavy if m in sys.modules]}))
            """
        data = _last_json(_run_python(code, json.dumps(HEAVY_MODULES)))
        assert data["code"] == 0
        assert data["heavy"] == []

    def test_library_import_skips_heavy_modules(self) -> None:
        code = """
            import json, sys
            import pynetappfoundry
            heavy = json.loads(sys.argv[1])
            print(json.dumps({"heavy": [m for m in heavy if m in sys.modules]}))
            """
        data = _last_json(_run_python(code, json.dumps(HEAVY_MODULES)))
        assert data["heavy"] == []


class TestLazyImportRules:
    def test_no_lazy_name_matches_a_submodule(self) -> None:
        """A lazy name equal to a submodule name is replaced by the module on import."""
        hits: list[str] = []
        for path in _package_files():
            if path.name != "__init__.py":
                continue
            siblings = {p.stem for p in path.parent.glob("*.py") if p.name != "__init__.py"}
            siblings |= {p.name for p in path.parent.iterdir() if (p / "__init__.py").exists()}
            for node in _imports(path):
                if not node.is_lazy:
                    continue
                for alias in node.names:
                    bound = alias.asname or alias.name.split(".")[0]
                    if bound in siblings:
                        hits.append(f"{path.relative_to(PACKAGE_DIR)}:{node.lineno} {bound}")
        assert hits == []

    def test_commands_reexports_are_click_groups(self) -> None:
        code = """
            import json
            import click
            import pynetappfoundry.cli.main
            from pynetappfoundry.cli import commands
            print(json.dumps({
                "names": list(commands.__all__),
                "groups": [isinstance(getattr(commands, n), click.Group) for n in commands.__all__],
            }))
            """
        data = _last_json(_run_python(code))
        assert len(data["names"]) == 7  # type: ignore[arg-type]
        assert all(data["groups"])  # type: ignore[arg-type]

    def test_lazy_targets_exist(self) -> None:
        """Every lazy ``from x import y`` names a real attribute or submodule of ``x``."""
        targets: dict[str, list[str]] = {}
        for path in _package_files():
            if "generated" in path.parts:
                continue
            for node in _imports(path):
                if not node.is_lazy:
                    continue
                if isinstance(node, ast.ImportFrom):
                    assert node.module is not None
                    targets.setdefault(node.module, []).extend(a.name for a in node.names)
                else:
                    targets.setdefault(node.names[0].name, [])
        assert targets
        code = """
            import importlib, json, sys
            targets = json.loads(sys.argv[1])
            missing = []
            for module, names in targets.items():
                try:
                    mod = importlib.import_module(module)
                except Exception as exc:
                    missing.append(f"{module}: {exc!r}")
                    continue
                for name in names:
                    if name == "*" or hasattr(mod, name):
                        continue
                    try:
                        importlib.import_module(f"{module}.{name}")
                    except ImportError:
                        missing.append(f"{module}.{name}")
            print(json.dumps({"missing": missing}))
            """
        data = _last_json(_run_python(code, json.dumps(targets)))
        assert data["missing"] == []

    def test_no_global_lazy_switch(self) -> None:
        """Library code must not change lazy-import mode for the importing application."""
        hits: list[str] = []
        for path in _package_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func
                    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                    if name.startswith("set_lazy_imports"):
                        hits.append(f"{path.relative_to(PACKAGE_DIR)}:{node.lineno}")
        assert hits == []


def test_missing_dependency_fails_at_first_use(tmp_path: Path) -> None:
    """A missing ``xlsxwriter`` is reported as an error when the command runs, not a traceback."""
    db = tmp_path / "small.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (a INTEGER)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    conn.close()
    code = """
        import sys
        from importlib.abc import MetaPathFinder

        class Blocker(MetaPathFinder):
            def find_spec(self, name, path=None, target=None):
                if name.split(".")[0] == "xlsxwriter":
                    raise ModuleNotFoundError(f"No module named {name!r}", name=name)
                return None

        sys.meta_path.insert(0, Blocker())
        from pynetappfoundry.cli import nf
        try:
            nf(["utils", "sqlite-to-excel", sys.argv[1]])
        except SystemExit as exc:
            sys.exit(exc.code)
        """
    result = _run_python(code, str(db), check=False)
    combined = result.stdout + result.stderr
    assert result.returncode == 1
    assert "xlsxwriter" in combined
    assert "Traceback" not in combined


@pytest.mark.parametrize("name", ["utils", "models"])
def test_unused_subpackage_attributes_are_not_required(name: str) -> None:
    """Explicit imports of ``utils`` and ``models`` work without the package attribute."""
    code = f"""
        import json
        import pynetappfoundry.{name} as m
        print(json.dumps({{"name": m.__name__}}))
        """
    assert _last_json(_run_python(code))["name"] == f"pynetappfoundry.{name}"
