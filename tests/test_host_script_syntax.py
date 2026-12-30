"""Scripts a host starts with the machine's own `python3` must stay on old syntax (#1453).

Hook commands in `.claude/settings.json`, `.codex/config.toml` and `.agents/hooks.json`,
and the pre-commit commit-message check, run `python3 <script>`, not the project venv.
That interpreter can be older than `requires-python`. Once the floor passes 3.14, `ruff
format` would write `except A, B:` (PEP 758), a SyntaxError on 3.13, and the
command-blocking hook would crash on start.

`[tool.ruff.per-file-target-version]` pins those scripts to `py313`. This test checks the
pin holds: every pinned file still parses with `ast.parse(feature_version=(3, 13))`, and
every script a host config starts is covered by a pin.

It imports neither the package nor `tools/`.
"""

from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"
PINNED_VERSION = "py313"
PINNED_FEATURE_VERSION = (3, 13)

# Files that name a script a host starts with plain `python3`.
HOST_CONFIGS = (
    ".claude/settings.json",
    ".codex/config.toml",
    ".agents/hooks.json",
    ".pre-commit-config.yaml",
)
SCRIPT_REF = re.compile(r"python3\s+\"?[^\s\"']*?(tools/[\w./-]+\.py)")


def _pins() -> dict[str, str]:
    with PYPROJECT.open("rb") as f:
        data: dict[str, Any] = tomllib.load(f)
    pins: dict[str, str] = data["tool"]["ruff"]["per-file-target-version"]
    return pins


def _pinned_files() -> list[Path]:
    files: set[Path] = set()
    for pattern, version in _pins().items():
        if version == PINNED_VERSION:
            files.update(p for p in REPO_ROOT.glob(pattern) if p.is_file())
    return sorted(files)


def _is_pinned(script: str) -> bool:
    return (REPO_ROOT / script) in set(_pinned_files())


def test_feature_version_rejects_except_without_parentheses() -> None:
    """Canary: the parse check below proves nothing if it accepts 3.14-only syntax."""
    source = "try:\n    pass\nexcept A, B:\n    pass\n"
    with pytest.raises(SyntaxError):
        ast.parse(source, feature_version=PINNED_FEATURE_VERSION)


def test_pins_cover_the_hook_scripts() -> None:
    files = _pinned_files()
    assert files, "no file matches [tool.ruff.per-file-target-version]"
    names = {p.relative_to(REPO_ROOT).as_posix() for p in files}
    assert "tools/hooks/ai/block-dangerous-commands.py" in names
    assert "tools/hooks/ai/command_hook/lexer.py" in names


def test_pinned_files_parse_as_python_3_13() -> None:
    bad: list[str] = []
    for path in _pinned_files():
        source = path.read_text(encoding="utf-8")
        try:
            ast.parse(source, filename=str(path), feature_version=PINNED_FEATURE_VERSION)
        except SyntaxError as exc:
            bad.append(f"{path.relative_to(REPO_ROOT).as_posix()}: {exc}")
    assert not bad, "not valid Python 3.13 syntax:\n" + "\n".join(bad)


def test_every_script_a_host_starts_is_pinned() -> None:
    unpinned: list[str] = []
    for config in HOST_CONFIGS:
        path = REPO_ROOT / config
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        if config.endswith(".json"):
            text = json.dumps(json.loads(text))
        for script in SCRIPT_REF.findall(text.replace('\\"', '"')):
            if (REPO_ROOT / script).is_file() and not _is_pinned(script):
                unpinned.append(f"{config}: {script}")
    assert not unpinned, "started by plain python3 but not pinned to py313:\n" + "\n".join(unpinned)


def test_script_reference_pattern_finds_the_known_hooks() -> None:
    claude = (REPO_ROOT / ".claude/settings.json").read_text(encoding="utf-8")
    found = SCRIPT_REF.findall(claude.replace('\\"', '"'))
    assert "tools/hooks/ai/ruff-fix-on-edit.py" in found
