"""Tests for the Console model codegen doit tasks (#825)."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tools.doit import console_openapi_tasks as tasks

MODELS = Path("models")


def _git(repo: Path, *args: str) -> str:
    """Run ``git`` in ``repo`` with a fixed identity and no signing; return stdout."""
    result = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A git repo with one committed module under ``models/``, as the working directory."""
    _git(tmp_path, "init", "-q")
    (tmp_path / MODELS).mkdir()
    (tmp_path / MODELS / "a.py").write_text("A = 1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "init")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_formatters_are_pinned() -> None:
    flags = tasks._DATAMODEL_CODEGEN_FLAGS
    i = flags.index("--formatters")
    assert flags[i + 1 : i + 3] == ("black", "isort")


def _check(generate: Callable[[], object] | None = None) -> bool:
    return tasks._check_paths_unchanged(
        generate or (lambda: None), [MODELS], "the_check", "doit fix"
    )


def test_unchanged_tree_passes(repo: Path) -> None:
    assert _check() is True
    assert _git(repo, "status", "--porcelain") == ""


def test_new_untracked_file_fails(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _check(lambda: (repo / MODELS / "new.py").write_text("B = 2\n")) is False
    err = capsys.readouterr().err
    assert "?? models/new.py" in err
    assert "doit fix" in err
    assert not (repo / MODELS / "new.py").exists()


def test_new_file_in_new_subpackage_fails(repo: Path) -> None:
    def add() -> None:
        (repo / MODELS / "sub").mkdir()
        (repo / MODELS / "sub" / "x.py").write_text("X = 1\n")

    assert _check(add) is False
    assert not (repo / MODELS / "sub").exists()


def test_deleted_file_fails_and_is_restored(repo: Path) -> None:
    assert _check(lambda: (repo / MODELS / "a.py").unlink()) is False
    assert (repo / MODELS / "a.py").read_text() == "A = 1\n"


def test_edited_file_fails_and_is_restored(repo: Path) -> None:
    assert _check(lambda: (repo / MODELS / "a.py").write_text("A = 2\n")) is False
    assert (repo / MODELS / "a.py").read_text() == "A = 1\n"


def test_change_outside_the_tree_is_ignored(repo: Path) -> None:
    assert _check(lambda: (repo / "other.py").write_text("C = 3\n")) is True


def test_dirty_tree_is_refused_and_work_kept(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Uncommitted work under the checked path is neither regenerated over nor discarded."""
    (repo / MODELS / "a.py").write_text("mine\n")
    (repo / MODELS / "wip.py").write_text("WIP = 1\n")
    called: list[bool] = []

    assert _check(lambda: called.append(True)) is False

    assert called == []
    assert (repo / MODELS / "a.py").read_text() == "mine\n"
    assert (repo / MODELS / "wip.py").read_text() == "WIP = 1\n"
    assert "uncommitted changes" in capsys.readouterr().err


def test_generation_failure_restores_the_tree(repo: Path) -> None:
    def boom() -> None:
        shutil.rmtree(repo / MODELS)
        (repo / MODELS).mkdir()
        (repo / MODELS / "half.py").write_text("X = 1\n")
        raise RuntimeError("generator failed")

    with pytest.raises(RuntimeError, match="generator failed"):
        _check(boom)

    assert _git(repo, "status", "--porcelain") == ""
    assert (repo / MODELS / "a.py").read_text() == "A = 1\n"


def test_generation_clears_stale_modules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A module the generator stops producing must not survive regeneration."""
    spec = tmp_path / "spec.yaml"
    spec.write_text("openapi: 3.0.3\n")
    out = tmp_path / "console"
    out.mkdir()
    (out / "stale.py").write_text("OLD = 1\n")
    monkeypatch.setattr(tasks, "_CONSOLE_SPEC", spec)
    monkeypatch.setattr(tasks, "_CONSOLE_MODELS_DIR", out)

    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if "datamodel-codegen" in cmd:
            (out / "fresh.py").write_text("NEW = 1\n")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    tasks._generate_console_models()

    assert sorted(p.name for p in out.iterdir()) == ["fresh.py"]
    codegen = next(c for c in calls if "datamodel-codegen" in c)
    assert "--formatters" in codegen


def test_models_check_task_regenerates_and_restores(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tasks, "_CONSOLE_MODELS_DIR", MODELS)
    monkeypatch.setattr(
        tasks, "_generate_console_models", lambda: (repo / MODELS / "a.py").write_text("A = 2\n")
    )
    (action,) = tasks.task_console_models_check()["actions"]

    assert action() is False
    assert _git(repo, "status", "--porcelain") == ""


def test_client_check_task_regenerates_and_restores(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tasks, "_CONSOLE_CLIENT_DIR", MODELS)
    generated: list[bool] = []
    monkeypatch.setattr(tasks, "_generate_console_client", lambda: generated.append(True))
    (action,) = tasks.task_console_client_check()["actions"]

    assert action() is True
    assert generated == [True]


def test_client_check_refuses_a_dirty_tree(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tasks, "_CONSOLE_CLIENT_DIR", MODELS)
    monkeypatch.setattr(tasks, "_generate_console_client", lambda: pytest.fail("generated"))
    (repo / MODELS / "a.py").write_text("mine\n")
    (action,) = tasks.task_console_client_check()["actions"]

    assert action() is False
    assert (repo / MODELS / "a.py").read_text() == "mine\n"


def test_client_generation_clears_stale_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = tmp_path / "spec.yaml"
    spec.write_text("openapi: 3.0.3\n")
    out = tmp_path / "generated"
    out.mkdir()
    (out / "stale.py").write_text("OLD = 1\n")
    monkeypatch.setattr(tasks, "_CONSOLE_SPEC", spec)
    monkeypatch.setattr(tasks, "_CONSOLE_CLIENT_DIR", out)
    from tools.console_openapi import client_codegen

    def fake_generate(out_dir: Path, **_: Any) -> list[Path]:
        (out_dir).mkdir(parents=True, exist_ok=True)
        (out_dir / "fresh.py").write_text("NEW = 1\n")
        return [out_dir / "fresh.py"]

    monkeypatch.setattr(client_codegen, "generate", fake_generate)
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    tasks._generate_console_client()

    assert sorted(p.name for p in out.iterdir()) == ["fresh.py"]
    assert any("format" in c for c in calls)
    assert any("--fix" in c for c in calls)


def test_fragments_task_runs_the_offline_apply_command() -> None:
    task = tasks.task_console_openapi_fragments()

    assert task["actions"] == [
        ["uv", "run", "python", "-m", "tools.console_openapi.cli", "apply-fragments"]
    ]
    assert all("build" not in action for action in task["actions"])
