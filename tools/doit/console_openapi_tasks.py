"""Doit tasks for the console_openapi build-time tool."""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from tools.doit.drift_guard import DirtyTreeError, path_status, regeneration_guard


def _run_refresh(ref: str) -> list[list[str]]:
    """Build the argv for the refresh action with the user-supplied ref."""
    cmd = ["uv", "run", "python", "-m", "tools.console_openapi.cli", "build"]
    if ref:
        cmd.extend(["--ref", ref])
    return [cmd]


def task_console_openapi_refresh() -> dict[str, Any]:
    """Regenerate tools/console_openapi/generated/console_openapi.yaml from upstream docs.

    Pass a full commit SHA with ``--ref`` so the lockfile pin is reproducible.
    """

    def action(ref: str) -> None:
        import subprocess  # nosec B404  # subprocess is required for doit tasks

        cmd = _run_refresh(ref)[0]
        subprocess.run(cmd, check=True)

    return {
        "actions": [action],
        "verbosity": 2,
        "params": [
            {
                "name": "ref",
                "long": "ref",
                "short": "r",
                "default": "main",
                "help": "Git ref to fetch.",
            },
        ],
    }


_CONSOLE_GENERATED_DIR = Path("tools/console_openapi/generated")
_CONSOLE_LOCKFILE = _CONSOLE_GENERATED_DIR / "console_openapi.lock.json"


def _pinned_ref(lockfile: Path | None = None) -> str:
    """Return the commit SHA the committed spec was built from, read from the lock file."""
    from tools.console_openapi.lockfile import Lockfile

    return Lockfile.read(lockfile or _CONSOLE_LOCKFILE).resolved_sha


def _build_console_spec(ref: str) -> None:
    """Rebuild the spec and lock file in place from upstream at *ref*."""
    import subprocess  # nosec B404  # subprocess is required for doit tasks

    subprocess.run(_run_refresh(ref)[0], check=True)


def _check_paths_unchanged(
    generate: Callable[[], object], paths: Sequence[Path], task: str, fix: str
) -> bool:
    """Run *generate*, fail if git sees a change under *paths*, then restore them.

    Refuses to start, touching nothing, when *paths* hold uncommitted changes, and
    restores them in ``finally`` however *generate* ends (#1327).  Returns False,
    printing why, on a refusal or on drift; an error from *generate* propagates.
    """
    try:
        with regeneration_guard(paths, task):
            generate()
            drift = path_status(paths)
    except DirtyTreeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return False
    if drift:
        print(f"Generated Console files differ from the committed tree:\n{drift}", file=sys.stderr)
        print(f"Run '{fix}' and commit the result.", file=sys.stderr)
        return False
    print(f"{task}: the committed files match a fresh build.")
    return True


def task_console_openapi_check() -> dict[str, Any]:
    """Verify the checked-in spec matches a build from the commit its lock file pins.

    Reads the commit from ``console_openapi.lock.json``, rebuilds the spec from it
    and fails if git sees a change under ``tools/console_openapi/generated/``, then
    restores that directory.  It refuses to run while the directory holds
    uncommitted changes.  A build from the pin is reproducible; a build from
    ``main`` is not, so upstream edits never fail this check (#1327).

    This task performs a network git-clone of the upstream docs repo and a full
    rebuild, so it is **not** wired into ``doit code_check`` (which is designed to
    run quickly and offline).  The scheduled ``console-spec-check`` workflow runs it.
    """

    def check() -> bool:
        return _check_paths_unchanged(
            lambda: _build_console_spec(_pinned_ref()),
            [_CONSOLE_GENERATED_DIR],
            "console_openapi_check",
            "doit console_openapi_refresh --ref=<sha>",
        )

    return {"actions": [check], "verbosity": 2}


def task_console_openapi_fragments() -> dict[str, Any]:
    """Re-apply the hand-written spec fragments and overrides to the committed spec, offline.

    Strips the overrides and the entries a previous run merged, merges
    ``tools/console_openapi/fragments/*.yaml`` again (#1078), then applies
    ``tools/console_openapi/overrides.yaml`` (#1095). It needs no network, so use it
    after editing a fragment or an override; ``console_openapi_refresh`` applies the
    same files to a fresh build. Run ``doit console_models`` and
    ``doit console_client`` afterwards.
    """
    return {
        "actions": [
            ["uv", "run", "python", "-m", "tools.console_openapi.cli", "apply-fragments"],
        ],
        "verbosity": 2,
    }


# --- Pydantic codegen from the Console OpenAPI spec --------------------------

# Inputs / outputs for the Console Pydantic codegen pipeline. The spec is a
# committed artifact produced by ``doit console_openapi_refresh``; the
# generated tree is committed alongside it.
_CONSOLE_SPEC = Path("tools/console_openapi/generated/console_openapi.yaml")
_CONSOLE_MODELS_DIR = Path("src/pynetappfoundry/models/console")

# ``datamodel-code-generator`` flags pinned for reproducibility. These are
# inlined here (rather than in a separate config file) so the doit task is
# the single source of truth — ``datamodel-codegen`` 0.56.x reads project
# config from ``pyproject.toml`` and would conflict with any future use of
# the tool by other parts of the project. Keep this list ordered the same
# way it appears in the upstream ``--help`` to make diffs reviewable.
_DATAMODEL_CODEGEN_FLAGS: tuple[str, ...] = (
    # Pinned to the 0.86 default; a later release switches the default to
    # ``builtin``, which would change the generated output (#825).
    "--formatters",
    "black",
    "isort",
    "--input-file-type",
    "openapi",
    "--output-model-type",
    "pydantic_v2.BaseModel",
    "--target-python-version",
    "3.12",
    "--use-double-quotes",
    "--use-standard-collections",
    "--use-union-operator",
    "--field-constraints",
    "--use-schema-description",
    "--disable-timestamp",
)


def _generate_console_models() -> None:
    """Run ``datamodel-codegen`` and ruff post-processing for Console models."""
    import subprocess  # nosec B404  # subprocess is required for doit tasks

    if not _CONSOLE_SPEC.exists():
        raise FileNotFoundError(
            f"Console OpenAPI spec missing at {_CONSOLE_SPEC}; "
            "run 'doit console_openapi_refresh' first."
        )

    # The tree is wholly generated, so clear it first: a module the generator
    # no longer produces then shows up as a deletion instead of lingering.
    shutil.rmtree(_CONSOLE_MODELS_DIR, ignore_errors=True)
    _CONSOLE_MODELS_DIR.mkdir(parents=True, exist_ok=True)

    cmd: list[str] = [
        "uv",
        "run",
        "datamodel-codegen",
        "--input",
        str(_CONSOLE_SPEC),
        "--output",
        str(_CONSOLE_MODELS_DIR),
        *_DATAMODEL_CODEGEN_FLAGS,
    ]
    subprocess.run(cmd, check=True)

    # Add a RootModel list class next to each array response's item class (#1032).
    from tools.console_openapi import client_codegen, list_models

    list_models.add_list_models(client_codegen.load_spec(_CONSOLE_SPEC), _CONSOLE_MODELS_DIR)

    # Mirror the post-processing performed by ``doit models_generate``: format
    # first, then auto-fix lint findings the formatter just made redundant
    # (E501 noqa headers, etc.). Run with ``check=False`` because ruff
    # returns non-zero when it has fixed things — that is the intended
    # outcome here.
    subprocess.run(
        ["uv", "run", "ruff", "format", str(_CONSOLE_MODELS_DIR)],
        check=False,
    )
    subprocess.run(
        ["uv", "run", "ruff", "check", "--fix", str(_CONSOLE_MODELS_DIR)],
        check=False,
    )


def task_console_models() -> dict[str, Any]:
    """Generate Pydantic v2 models from the Console OpenAPI spec.

    Reads ``tools/console_openapi/generated/console_openapi.yaml`` and emits
    a tree under ``src/pynetappfoundry/models/console/`` (subdivided into
    ``tenancy/``, ``tenancyv4/``, ``cvo/`` and ``dw/`` packages by
    ``datamodel-code-generator``). Each array-response operation also gets a
    ``ResponseList`` (or ``Response<status>List``) ``RootModel`` next to its
    item class, added by ``tools/console_openapi/list_models.py`` (#1032).
    The generated tree is committed alongside the spec; CI verifies that
    re-running this task is a no-op via ``doit console_models_check``.
    """
    return {
        "actions": [_generate_console_models],
        "verbosity": 2,
    }


def task_console_models_check() -> dict[str, Any]:
    """Verify the checked-in Console models match a fresh codegen run.

    Like ``console_openapi_check``, this task is the determinism guard for
    the generated tree: it regenerates the output and fails if git reports
    any change under it, whether a modified, deleted or new untracked file
    (#825).  It refuses to run while the tree holds uncommitted changes and
    restores it afterwards (#1327). It is **not** wired into ``doit code_check``, which
    stays fast; the ``console-models`` job in CI runs it on every pull request.
    """

    def check() -> bool:
        return _check_paths_unchanged(
            _generate_console_models,
            [_CONSOLE_MODELS_DIR],
            "console_models_check",
            "doit console_models",
        )

    return {"actions": [check], "verbosity": 2}


# --- Typed client operations from the Console OpenAPI spec (#735) ------------

_CONSOLE_CLIENT_DIR = Path("src/pynetappfoundry/clients/console/generated")


def _generate_console_client() -> None:
    """Render the Console client operation classes, then format and lint them."""
    import subprocess  # nosec B404  # subprocess is required for doit tasks

    from tools.console_openapi import client_codegen

    if not _CONSOLE_SPEC.exists():
        raise FileNotFoundError(
            f"Console OpenAPI spec missing at {_CONSOLE_SPEC}; "
            "run 'doit console_openapi_refresh' first."
        )

    # Wholly generated, so clear it first: a module the generator no longer
    # produces then shows up as a deletion instead of lingering.
    shutil.rmtree(_CONSOLE_CLIENT_DIR, ignore_errors=True)
    client_codegen.generate(
        _CONSOLE_CLIENT_DIR,
        spec_path=_CONSOLE_SPEC,
        models_root=_CONSOLE_MODELS_DIR,
    )
    # ruff exits non-zero when it fixes things, which is the intended outcome.
    subprocess.run(["uv", "run", "ruff", "format", str(_CONSOLE_CLIENT_DIR)], check=False)
    subprocess.run(
        ["uv", "run", "ruff", "check", "--fix", str(_CONSOLE_CLIENT_DIR)],
        check=False,
    )


def task_console_client() -> dict[str, Any]:
    """Generate the typed Console client operations from the spec and the manifest.

    Reads ``tools/console_openapi/client_ops.toml`` and the committed spec and
    emits ``src/pynetappfoundry/clients/console/generated/``. Run
    ``doit console_models`` first when the models changed.
    """
    return {
        "actions": [_generate_console_client],
        "verbosity": 2,
    }


def task_console_client_check() -> dict[str, Any]:
    """Verify the checked-in Console client operations match a fresh codegen run.

    Regenerates the output and fails if git reports any change under it, then
    restores the tree; it refuses to run on uncommitted changes (#1327). Like
    ``console_models_check`` it is not wired into ``doit code_check``; the
    ``console-models`` job in CI runs it on every pull request.
    """

    def check() -> bool:
        return _check_paths_unchanged(
            _generate_console_client,
            [_CONSOLE_CLIENT_DIR],
            "console_client_check",
            "doit console_client",
        )

    return {"actions": [check], "verbosity": 2}
