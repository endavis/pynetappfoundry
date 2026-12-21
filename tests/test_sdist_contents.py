"""The sdist ships the files `[tool.hatch.build.targets.sdist]` lists and nothing else (#1348).

Hatchling honours `.gitignore` only, so an untracked output directory such as `data/` would
otherwise be packed. The test builds an sdist from a scratch project holding decoy files, so it
never reads the real checkout's `data/` or config directories, and lists the archive members.
"""

from __future__ import annotations

import shutil
import subprocess
import tarfile
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

PRESENT = [
    "pyproject.toml",
    "README.md",
    "LICENSE",
    "tests/test_marker.py",
    "docs/index.md",
]
DECOYS = [
    "data/ontap/clusters.json",
    "tmp/agents/claude/scratch.txt",
    "worktrees/chore/1-x/pyproject.toml",
    "endavis-config/config.yaml",
    "endavis-config.local/config.yaml",
    ".envrc.local",
    "cache.db",
    "cache.db-wal",
    "logs/app.log",
    ".claude/settings.json",
    ".agents/skills/x/SKILL.md",
    ".codex/config.toml",
    ".copilot/config.json",
    "src/PKG/__pycache__/mod.cpython-313.pyc",
]


@pytest.fixture(scope="module")
def sdist_members(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    """Build an sdist of a scratch project and return its member paths, without the top dir."""
    if shutil.which("uv") is None:
        pytest.skip("uv is not on PATH")
    root = tmp_path_factory.mktemp("sdist-project")
    shutil.copy(REPO_ROOT / "pyproject.toml", root / "pyproject.toml")
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    version_file = pyproject["tool"]["hatch"]["build"]["hooks"]["vcs"]["version-file"]
    package = Path(version_file).parent
    files = [str(package / "__init__.py"), str(package / "data" / "__init__.py")]
    files += [p.replace("src/PKG", str(package)) for p in DECOYS if p.startswith("src/PKG")]
    files += PRESENT + [p for p in DECOYS if not p.startswith("src/PKG")]
    for rel in files:
        target = root / rel
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x\n", encoding="utf-8")
    out = tmp_path_factory.mktemp("sdist-out")
    build = subprocess.run(
        ["uv", "build", "--sdist", "--out-dir", str(out), str(root)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert build.returncode == 0, build.stderr
    (archive,) = out.glob("*.tar.gz")
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    return [n.split("/", 1)[1] for n in names if "/" in n]


def test_sdist_has_the_declared_files(sdist_members: list[str]) -> None:
    missing = [p for p in PRESENT if p not in sdist_members]
    assert missing == []


def test_sdist_keeps_the_package_data_subpackage(sdist_members: list[str]) -> None:
    """The root `/data` exclude must not swallow a package named `data`."""
    assert any(m.startswith("src/") and m.endswith("/data/__init__.py") for m in sdist_members)


def test_sdist_omits_local_state_and_agent_config(sdist_members: list[str]) -> None:
    present = [
        m
        for m in sdist_members
        if m.startswith(("data/", "tmp/", "worktrees/", "endavis-config", "logs/"))
        or m.startswith((".envrc", ".claude", ".agents", ".codex", ".copilot"))
        or m.endswith((".db", ".db-wal", ".log", ".pyc"))
    ]
    assert present == []
