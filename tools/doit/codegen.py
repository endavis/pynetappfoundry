"""Codegen doit tasks for fetching, converting, and generating from API specs."""

import getpass
import json
import os
import shutil
import subprocess  # nosec B404  # subprocess is required for doit tasks
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from doit.tools import title_with_actions

from tools.doit.drift_guard import DirtyTreeError, path_status, regeneration_guard

# Spec directory relative to project root
_SPEC_DIR = Path("docs/example-config/apis")

# APIs that support fetching, with their auth type
_FETCH_APIS = {
    "ontap": "basic",
    "aiqum": "basic",
    "dii": "apikey",
    "occm": "session",
}

# Specs and their formats
_SPECS: dict[str, dict[str, str]] = {
    "ontap": {"format": "swagger_2", "source": "all.json"},
    "aiqum": {"format": "swagger_2", "source": "all.json"},
    "dii": {"format": "openapi_3", "source": "all.json"},
    "occm": {"format": "swagger_1", "source": "all.json"},
}

# Output filename for converted specs
_OUTPUT_FILENAME = "openapi3.json"


def _check_npx() -> None:
    """Check that npx is available."""
    if not shutil.which("npx"):
        print(
            "ERROR: npx is not installed. Install Node.js to get it:\n"
            "  curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/"
            "install.sh | bash && nvm install --lts",
            file=sys.stderr,
        )
        raise RuntimeError("npx not found")


def _convert_swagger2_to_openapi3(source: Path, output: Path) -> None:
    """Convert a Swagger 2.0 spec to OpenAPI 3.0."""
    print(f"Converting {source} (Swagger 2.0 -> OpenAPI 3.0)...")
    result = subprocess.run(
        ["npx", "--yes", "swagger2openapi", "--patch", str(source), "-o", str(output)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"FAILED: {result.stderr}", file=sys.stderr)
        raise RuntimeError(f"swagger2openapi failed for {source}")
    print(f"  -> {output}")


def _convert_swagger1_to_openapi3(source: Path, output: Path) -> None:
    """Convert a Swagger 1.2 spec to OpenAPI 3.0 (two-step via Swagger 2.0).

    Step 1 uses a Python converter (tools/scripts/swagger12_to_20.py)
    since the assembled OCCM spec is a custom single-file format that
    api-spec-converter cannot parse. Step 2 uses swagger2openapi.
    """
    from tools.scripts.swagger12_to_20 import convert

    print(f"Converting {source} (Swagger 1.2 -> 2.0 -> OpenAPI 3.0)...")

    # Step 1: Swagger 1.2 -> Swagger 2.0 (Python)
    with open(source, encoding="utf-8") as f:
        spec_12 = json.load(f)
    spec_20 = convert(spec_12)

    intermediate = output.parent / "swagger2_intermediate.json"
    intermediate.write_text(json.dumps(spec_20, indent=2) + "\n")
    paths = len(spec_20.get("paths", {}))
    definitions = len(spec_20.get("definitions", {}))
    print(f"  -> Swagger 2.0: {paths} paths, {definitions} definitions")

    # Step 2: Swagger 2.0 -> OpenAPI 3.0 (swagger2openapi)
    try:
        _convert_swagger2_to_openapi3(intermediate, output)
    finally:
        if intermediate.exists():
            intermediate.unlink()


def _convert_spec(api_name: str) -> None:
    """Convert a single API spec to OpenAPI 3.x."""
    spec_info = _SPECS[api_name]
    spec_dir = _SPEC_DIR / api_name
    source = spec_dir / spec_info["source"]
    output = spec_dir / _OUTPUT_FILENAME

    if not source.exists():
        print(f"SKIP: {source} does not exist")
        return

    fmt = spec_info["format"]
    if fmt == "openapi_3":
        # Already OpenAPI 3.x, just copy
        print(f"Copying {source} (already OpenAPI 3.x)...")
        shutil.copy2(source, output)
        print(f"  -> {output}")
    elif fmt == "swagger_2":
        _convert_swagger2_to_openapi3(source, output)
    elif fmt == "swagger_1":
        _convert_swagger1_to_openapi3(source, output)
    else:
        raise ValueError(f"Unknown format: {fmt}")


def _convert_all() -> None:
    """Convert all API specs to OpenAPI 3.x."""
    _check_npx()

    converted = 0
    skipped = 0
    failed = 0

    for api_name in sorted(_SPECS):
        try:
            _convert_spec(api_name)
            converted += 1
        except FileNotFoundError:
            print(f"SKIP: {api_name} - source spec not found")
            skipped += 1
        except RuntimeError as e:
            print(f"FAIL: {api_name} - {e}", file=sys.stderr)
            failed += 1

    print(f"\nDone: {converted} converted, {skipped} skipped, {failed} failed")
    if failed:
        raise RuntimeError(f"{failed} spec(s) failed to convert")


def task_spec_convert() -> dict[str, Any]:
    """Convert API specs to OpenAPI 3.x format.

    Usage:
        doit spec_convert              # Convert all specs
        doit spec_convert --api=ontap  # Convert a single spec
    """

    def run_convert(api: str) -> None:
        _check_npx()
        if api:
            if api not in _SPECS:
                available = ", ".join(sorted(_SPECS))
                raise ValueError(f"Unknown API: {api}. Available: {available}")
            _convert_spec(api)
        else:
            _convert_all()

    return {
        "actions": [run_convert],
        "title": title_with_actions,
        "verbosity": 2,
        "params": [
            {
                "name": "api",
                "short": "a",
                "long": "api",
                "type": str,
                "default": "",
                "help": "Convert a single API (ontap, aiqum, dii, occm). Omit to convert all.",
            },
        ],
    }


# Environment variables that supply the secrets; they are never arguments.
_PASSWORD_ENV = "NF_SPEC_FETCH_PASSWORD"  # nosec B105  # variable name, not a secret
_API_KEY_ENV = "NF_SPEC_FETCH_API_KEY"


def _resolve_secret(api: str, label: str, env_var: str) -> str:
    """Return a secret from the environment or an interactive prompt.

    The value is never a command-line argument, so it stays out of the
    process list and the shell history.
    """
    value = os.environ.get(env_var, "")
    if value:
        return value
    if sys.stdin.isatty():
        return getpass.getpass(f"{label} for {api}: ")
    raise ValueError(
        f"{api} needs a {label.lower()}: set {env_var}, or run from a terminal to be prompted"
    )


def _resolve_password(api: str) -> str:
    """Return the password from ``NF_SPEC_FETCH_PASSWORD`` or a prompt."""
    return _resolve_secret(api, "Password", _PASSWORD_ENV)


def _fetch_spec(
    api: str,
    host: str,
    username: str,
    password: str,
    api_key: str,
    no_verify: bool,
    insecure_http: bool = False,
) -> None:
    """Fetch a single API spec.

    An empty ``password`` or ``api_key`` for an API that needs one is
    resolved from ``NF_SPEC_FETCH_PASSWORD`` / ``NF_SPEC_FETCH_API_KEY`` or a
    prompt. Every API is fetched over https with the certificate verified;
    ``no_verify`` skips the verification and ``insecure_http`` (OCCM only) switches to plain http.
    """
    if api not in _FETCH_APIS:
        available = ", ".join(sorted(_FETCH_APIS))
        raise ValueError(f"Unknown API: {api}. Available: {available}")

    auth_type = _FETCH_APIS[api]

    if insecure_http and api != "occm":
        raise ValueError(
            f"--insecure-http applies to occm only; {api} is always fetched over https"
        )
    if auth_type in ("basic", "session") and not username:
        raise ValueError(
            f"{api} requires --username" + (" (email)" if auth_type == "session" else "")
        )
    if not host:
        raise ValueError("--host is required")
    if auth_type == "apikey" and not api_key:
        api_key = _resolve_secret(api, "API key", _API_KEY_ENV)
    if auth_type in ("basic", "session") and not password:
        password = _resolve_password(api)

    if api == "ontap":
        from tools.scripts.fetch_ontap_spec import _sanitize_spec as sanitize_ontap
        from tools.scripts.fetch_ontap_spec import fetch_spec as fetch_ontap

        spec = fetch_ontap(host, username, password, no_verify)
        spec = sanitize_ontap(spec)
    elif api == "aiqum":
        from tools.scripts.fetch_aiqum_spec import _sanitize_spec as sanitize_aiqum
        from tools.scripts.fetch_aiqum_spec import fetch_spec as fetch_aiqum

        spec = fetch_aiqum(host, username, password, no_verify)
        spec = sanitize_aiqum(spec)
    elif api == "dii":
        from tools.scripts.fetch_dii_spec import _sanitize_spec as sanitize_dii
        from tools.scripts.fetch_dii_spec import fetch_spec as fetch_dii

        spec = fetch_dii(host, api_key, no_verify)
        spec = sanitize_dii(spec)
    elif api == "occm":
        from tools.scripts.fetch_occm_spec import (
            assemble_spec,
            authenticate,
            build_opener,
            fetch_index,
            fetch_resource,
        )

        protocol = "http" if insecure_http else "https"
        if insecure_http:
            print(
                "WARNING: --insecure-http sends the credentials and spec over plain http, "
                "unencrypted.",
                file=sys.stderr,
            )
        base_url = f"{protocol}://{host}"
        opener = build_opener(no_verify)
        authenticate(opener, base_url, username, password)
        index_apis = fetch_index(opener, base_url)

        print("\nFetching resource declarations:")
        resources: dict[str, dict[str, Any]] = {}
        api_version = "unknown"
        for api_entry in index_apis:
            path = api_entry.get("path", "")
            if not path:
                continue
            resource = fetch_resource(opener, base_url, path)
            if resource:
                resources[path] = resource
                if api_version == "unknown":
                    api_version = resource.get("apiVersion", "unknown")

        print(f"\nFetched {len(resources)}/{len(index_apis)} resources")
        spec = assemble_spec(resources, api_version)

    output = _SPEC_DIR / api / "all.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(spec, indent=2) + "\n")
    print(f"\nSpec written to {output}")


def task_spec_fetch() -> dict[str, Any]:
    """Fetch an API spec from a live endpoint.

    Every API is fetched over https with the certificate verified. The
    password (ONTAP, AIQUM, OCCM) is read from NF_SPEC_FETCH_PASSWORD and the
    DII API key from NF_SPEC_FETCH_API_KEY, or prompted for when stdin is a
    terminal; neither is a command-line argument.

    Usage:
        doit spec_fetch --api=ontap --host=10.0.0.1 --username=admin
        doit spec_fetch --api=aiqum --host=aiqum.local --username=admin
        doit spec_fetch --api=dii --host=tenant.cloudinsights.netapp.com
        doit spec_fetch --api=occm --host=connector.local --username=user@co.com
        doit spec_fetch --api=ontap --host=10.0.0.1 --username=admin --no-verify
    """

    def run_fetch(
        api: str,
        host: str,
        username: str,
        no_verify: bool,
        insecure_http: bool,
    ) -> None:
        if not api:
            available = ", ".join(sorted(_FETCH_APIS))
            raise ValueError(f"--api is required. Available: {available}")
        _fetch_spec(api, host, username, "", "", no_verify, insecure_http)

    return {
        "actions": [run_fetch],
        "title": title_with_actions,
        "verbosity": 2,
        "params": [
            {
                "name": "api",
                "short": "a",
                "long": "api",
                "type": str,
                "default": "",
                "help": "API to fetch (ontap, aiqum, dii, occm).",
            },
            {
                "name": "host",
                "short": "H",
                "long": "host",
                "type": str,
                "default": "",
                "help": "Hostname or IP of the API endpoint.",
            },
            {
                "name": "username",
                "short": "u",
                "long": "username",
                "type": str,
                "default": "",
                "help": "Username for basic/session auth (email for OCCM).",
            },
            {
                "name": "no_verify",
                "long": "no-verify",
                "type": bool,
                "default": False,
                "help": "Skip TLS certificate verification (self-signed certificates).",
            },
            {
                "name": "insecure_http",
                "long": "insecure-http",
                "type": bool,
                "default": False,
                "help": "OCCM only: fetch over plain http instead of https (unencrypted).",
            },
        ],
    }


# Default output directory for generated cache models
_CACHE_OUTPUT_DIR = Path("src/pynetappfoundry/cache")


def _write_mapping_index() -> None:
    """Regenerate ``cache/_mapping_index.py`` and format it with ruff."""
    from tools.codegen.mapping_index import write_index

    target = write_index(_CACHE_OUTPUT_DIR)
    subprocess.run(["uv", "run", "ruff", "format", str(target)], check=False)
    print(f"Wrote {target}")


def task_mapping_index() -> dict[str, Any]:
    """Regenerate the lazy registry's mapping index (cache/_mapping_index.py).

    Usage:
        doit mapping_index           # Rewrite the index
        doit mapping_index --check   # Exit non-zero with a diff if it is stale; write nothing
    """

    def run_mapping_index(check: bool) -> bool | None:
        if check:
            from tools.codegen.mapping_index import check_index

            diff = check_index(_CACHE_OUTPUT_DIR)
            if diff is None:
                print("Mapping index is up to date.")
                return None
            print(diff, file=sys.stderr)
            print(
                "ERROR: mapping index is stale; run 'doit mapping_index'.",
                file=sys.stderr,
            )
            return False
        _write_mapping_index()
        return None

    return {
        "actions": [run_mapping_index],
        "title": title_with_actions,
        "verbosity": 2,
        "params": [
            {
                "name": "check",
                "long": "check",
                "type": bool,
                "default": False,
                "help": "Fail with a diff if the committed index is stale; write nothing.",
            },
        ],
    }


_OCCM_API = "occm"
# Scratch output for ``--api=occm``; models land in ``tmp/codegen/occm/models``.
_OCCM_SCRATCH_DIR = Path("tmp/codegen/occm/cache")


def _output_dir_for(api_name: str) -> Path:
    """Cache output directory for *api_name*: scratch for occm, committed tree otherwise."""
    return _OCCM_SCRATCH_DIR if api_name == _OCCM_API else _CACHE_OUTPUT_DIR


def task_mapping_caller_inputs() -> dict[str, Any]:
    """List the mappings a live query cannot fill by itself (#1345).

    These have path placeholders and no parent mapping (pass ``path_params``) or
    query parameters the spec requires (pass them as filters).

    Usage:
        doit mapping_caller_inputs
    """

    def run_report() -> None:
        from pynetappfoundry.cache._registry import model_registry

        inputs = model_registry.caller_input_mappings()
        by_api: dict[str, list[str]] = {}
        for name, needs in inputs.items():
            mapping = model_registry.get_mapping(name)
            api = mapping.api_type if mapping else "?"
            by_api.setdefault(api, []).append(f"{name}: {', '.join(needs)}")
        for api in sorted(by_api):
            print(f"{api} ({len(by_api[api])})")
            for line in by_api[api]:
                print(f"  {line}")
        print(f"Total: {len(inputs)}")

    return {"actions": [run_report], "title": title_with_actions, "verbosity": 2}


def _generate_models(
    api_list: list[str],
    dry_run: bool = False,
    endpoints: str = "",
    strict: bool = False,
) -> list[Path]:
    """Generate models for *api_list*, post-process with ruff, refresh the index.

    With *strict*, a missing spec raises instead of being skipped, so a drift
    check cannot pass on a tree it never regenerated.  Returns the written paths.
    """
    from tools.codegen.openapi_codegen import run

    wrote_anything = False
    written: list[Path] = []

    for api_name in api_list:
        spec_path = _SPEC_DIR / api_name / _OUTPUT_FILENAME
        if not spec_path.exists():
            if strict:
                raise FileNotFoundError(f"OpenAPI spec not found: {spec_path}")
            print(f"SKIP: {spec_path} does not exist (run 'doit spec_convert' first)")
            continue

        endpoint_filter = endpoints.split(",") if endpoints else None
        written.extend(
            run(
                spec=spec_path,
                output=_output_dir_for(api_name),
                api_type=api_name,
                endpoint_filter=endpoint_filter,
                dry_run=dry_run,
            )
        )
        if not dry_run:
            wrote_anything = True

    if wrote_anything:
        # Post-process: ``ruff format`` normalizes wrapping so long
        # lines that fit after wrapping no longer trigger E501, and
        # ``ruff check --fix`` then drops any generator-emitted
        # E501 noqa headers the formatter made redundant (RUF100,
        # "unused-noqa").  Running the full project check (not
        # just ``--select RUF100``) keeps legitimate N815/N802
        # suppressions in place -- ruff only strips codes that
        # are actually unused in context.
        paths: list[str] = []
        for api_name in api_list:
            out_dir = _output_dir_for(api_name)
            cache_api_dir = out_dir / api_name
            models_api_dir = out_dir.parent / "models" / api_name
            if cache_api_dir.exists():
                paths.append(str(cache_api_dir))
            if models_api_dir.exists():
                paths.append(str(models_api_dir))
        if paths:
            print("\nPost-processing generated files with ruff...")
            subprocess.run(
                ["uv", "run", "ruff", "format", *paths],
                check=False,
            )
            subprocess.run(
                ["uv", "run", "ruff", "check", "--fix", *paths],
                check=False,
            )
        # New or removed mappings change the lazy registry's index (#903).
        # Scratch output (occm) is not indexed.
        if any(api_name in _GENERATED_APIS for api_name in api_list):
            _write_mapping_index()
        if _OCCM_API in api_list:
            print(
                f"\nNOTE: occm output is exploratory, written under {_OCCM_SCRATCH_DIR.parent}. "
                "The committed OCCM mappings are hand-written (ADR-0027 D7, #1384)."
            )

    return written


# APIs a bare ``models_generate`` writes and the drift check regenerates (#901).
# occm is excluded: its committed mappings are hand-written (ADR-0027 D7, #1384).
_GENERATED_APIS: tuple[str, ...] = ("aiqum", "dii", "ontap")


def _generated_paths(apis: tuple[str, ...] = _GENERATED_APIS) -> list[Path]:
    """Paths the generator owns for *apis*: model trees, cache trees and the index."""
    paths: list[Path] = []
    for api_name in apis:
        paths.append(_CACHE_OUTPUT_DIR.parent / "models" / api_name)
        paths.append(_CACHE_OUTPUT_DIR / api_name)
    paths.append(_CACHE_OUTPUT_DIR / "_mapping_index.py")
    return paths


def _git_output(*args: str) -> str:
    """Return stdout of ``git *args``; raise on failure."""
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def _check_generated_models(
    generate: Callable[[list[str]], list[Path]],
    paths: list[Path],
    apis: tuple[str, ...] = _GENERATED_APIS,
) -> bool:
    """Regenerate *apis* with *generate*; return False, printing why, on any drift.

    Refuses to run, touching nothing, when *paths* already hold changes, so the
    restore afterwards cannot discard work.  Drift is a modified, deleted or new
    file (git status), or a tracked ``model.py`` that carries the generated header
    but is no longer written (stale).  Hand-written modules, such as those of
    excluded endpoints, have no header and are never stale.  The restore runs in
    ``finally``.
    """
    from tools.codegen.generators import GENERATED_HEADER

    path_args = [str(p) for p in paths]
    drift = ""
    stale: list[str] = []
    try:
        with regeneration_guard(paths, "models_generate_check"):
            written = {p.resolve() for p in generate(list(apis))}
            drift = path_status(paths)
            for line in _git_output("ls-files", "--", *path_args).splitlines():
                tracked = Path(line)
                if tracked.name != "model.py" or tracked.resolve() in written:
                    continue
                # Hand-written and excluded-endpoint modules carry no header.
                with tracked.open(encoding="utf-8") as fh:
                    if fh.readline().rstrip("\n") == GENERATED_HEADER:
                        stale.append(line)
    except DirtyTreeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return False

    if drift or stale:
        print("Generated models differ from the generator output:", file=sys.stderr)
        if drift:
            print(drift, file=sys.stderr)
        for line in stale:
            print(f"stale (no longer generated): {line}", file=sys.stderr)
        commands = " and ".join(f"'doit models_generate --api={api}'" for api in apis)
        print(f"Run {commands} and commit the result.", file=sys.stderr)
        return False
    print("Generated models match the generator output.")
    return True


def task_models_generate_check() -> dict[str, Any]:
    """Verify the committed aiqum, dii and ontap models match a fresh generator run.

    Regenerates in place, fails on any modified, deleted, new or stale file, then
    restores the generated paths.  Not part of ``doit code_check``; CI runs it in the
    ``generated-models`` job (#901).
    """

    def run_check() -> bool:
        return _check_generated_models(
            lambda apis: _generate_models(apis, strict=True), _generated_paths()
        )

    return {"actions": [run_check], "verbosity": 2}


def task_models_generate() -> dict[str, Any]:
    """Generate cache models and mappings from OpenAPI specs.

    Usage:
        doit models_generate --api=ontap   # Generate from ONTAP spec
        doit models_generate               # Generate ontap, aiqum, dii
        doit models_generate --api=occm    # Exploratory, writes to tmp/codegen/occm

    Bare runs skip occm: its committed mappings are hand-written (#1384).
        doit models_generate --dry-run     # Preview without writing
    """

    def run_generate(api: str, dry_run: bool, endpoints: str) -> None:
        api_list = [api] if api else list(_GENERATED_APIS)
        _generate_models(api_list, dry_run=dry_run, endpoints=endpoints)

    return {
        "actions": [run_generate],
        "title": title_with_actions,
        "verbosity": 2,
        "params": [
            {
                "name": "api",
                "short": "a",
                "long": "api",
                "type": str,
                "default": "",
                "help": "Generate for a single API (ontap, aiqum, dii, occm). "
                "Omit for ontap, aiqum, dii; occm only explicitly, "
                "writes to tmp/codegen/occm.",
            },
            {
                "name": "dry_run",
                "long": "dry-run",
                "type": bool,
                "default": False,
                "help": "Preview what would be generated without writing files.",
            },
            {
                "name": "endpoints",
                "long": "endpoints",
                "type": str,
                "default": "",
                "help": "Comma-separated endpoint paths to generate (e.g. /storage/volumes).",
            },
        ],
    }
