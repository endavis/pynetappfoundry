"""The report library layer must not import the CLI or a rendering library."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import pynetappfoundry

PACKAGE_ROOT = Path(pynetappfoundry.__file__).parent
FORBIDDEN = ("pynetappfoundry.cli", "xlsxwriter", "yattag", "click")


def _library_modules() -> list[Path]:
    modules = sorted((PACKAGE_ROOT / "reports").glob("*.py"))
    modules.append(PACKAGE_ROOT / "core" / "cluster_platform.py")
    return modules


def _imported_names(path: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


def test_library_modules_are_found() -> None:
    names = {path.name for path in _library_modules()}
    assert {"cloud_source.py", "html_data.py", "_hierarchy.py", "cluster_platform.py"} <= names


@pytest.mark.parametrize("path", _library_modules(), ids=lambda p: p.name)
def test_module_imports_no_cli_or_rendering_library(path: Path) -> None:
    offenders = [
        name
        for name in _imported_names(path)
        for forbidden in FORBIDDEN
        if name == forbidden or name.startswith(forbidden + ".")
    ]
    assert offenders == []
