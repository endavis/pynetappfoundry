"""Download the API schema and specs into the configuration directory (ADR-0044)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import click
lazy import requests
lazy from rich.markup import escape

from pynetappfoundry._version import __version__
from pynetappfoundry.core.config_checks import SPEC_FILES, configured_apis
lazy from pynetappfoundry.cli.commands.config.credentials import _load_config
lazy from pynetappfoundry.cli.errors import CliError
lazy from pynetappfoundry.cli.utils import print_info, print_success, print_warning
lazy from pynetappfoundry.core.settings_files import atomic_write_text
lazy from pynetappfoundry.core.spec_source import (
    SpecSourceError,
    installed_repository,
    parse_spec,
    resolve_ref,
    spec_url,
)

_DEFAULT_GRAPHQL_URL = "https://gql.aiq.netapp.com/graphql"
_DEFAULT_TIMEOUT = 70.0

_TIMEOUT = 120.0
"""Seconds: the ONTAP spec is about 12 MB."""


def _fetch(url: str, file_name: str, ref: str, owner: str, repo: str, source: str) -> str:
    """Download one spec file and return its text.

    Raises:
        SpecSourceError: The request failed, the ref is unknown or the body is not a spec.
    """
    try:
        response = requests.get(url, timeout=_TIMEOUT)
    except requests.RequestException as e:
        raise SpecSourceError(f"download failed: {type(e).__name__}") from e
    if response.status_code == 404:
        raise SpecSourceError(
            f"{owner}/{repo} has no {source} at {ref} (HTTP 404)",
            hint="A development build's commit must be pushed to GitHub first.",
        )
    if response.status_code != 200:
        raise SpecSourceError(f"download failed: HTTP {response.status_code}")
    text = response.text
    parse_spec(text, file_name)
    return text


_SCHEMA_FILES = (("Digital Advisor", "digitaladvisor", "schema.json"),)
"""(display name, API, file name) of each API whose schema is introspected."""


def _download_schema(config: Any, target: Path) -> None:
    """Introspect the Digital Advisor GraphQL endpoint and write ``target``.

    Raises:
        CliError: The settings are invalid, the request failed or the file could not be written.
    """
    # Imported here: ``clients/__init__`` imports every client, and ``nf --help``
    # must stay cheap.
    from pynetappfoundry.clients.digitaladvisor.api import fetch_schema
    from pynetappfoundry.clients.digitaladvisor.auth import DigitalAdvisorError

    general: Any = config.settings.get("digitaladvisorapi", {}).get("general", {})
    if not isinstance(general, dict):
        general = {}
    url = general.get("graphql_url", _DEFAULT_GRAPHQL_URL)
    timeout = general.get("timeout", _DEFAULT_TIMEOUT)
    if (
        not isinstance(url, str)
        or isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
    ):
        raise CliError(
            "digitaladvisorapi.toml [general] has an invalid graphql_url or timeout",
            hints=["graphql_url must be a string and timeout a number of seconds."],
        )

    try:
        data = fetch_schema(url, float(timeout))
    except (requests.RequestException, DigitalAdvisorError) as e:
        raise CliError(
            f"Schema download failed: {type(e).__name__}: {e}"
            if isinstance(e, DigitalAdvisorError)
            else f"Schema download failed: {type(e).__name__}",
            hints=[f"Check graphql_url ({escape(url)}) and your network access."],
            exc=e,
        ) from e

    try:
        atomic_write_text(target, json.dumps({"data": data}, indent=2) + "\n")
    except OSError as e:
        raise CliError(f"Could not write {target}: {type(e).__name__}", exc=e) from e

    types = data["__schema"].get("types", [])
    count = len(types) if isinstance(types, list) else 0
    print_success(f"Wrote {target} ({count} types)")


def _download_specs(todo: list[tuple[str, str, str, Path]]) -> list[str]:
    """Download the OpenAPI specs in ``todo`` from the installed release.

    Returns:
        One line per spec that failed (empty when all were written).

    Raises:
        CliError: The release or repository could not be resolved.
    """
    try:
        release = resolve_ref(__version__)
        owner, repo = installed_repository()
    except SpecSourceError as e:
        raise CliError(str(e), hints=[e.hint] if e.hint else []) from e
    if release.dirty:
        print_warning(
            f"Local changes are not in the download: the spec comes from commit {release.ref}."
        )

    failures: list[str] = []
    for display, file_name, source, target in todo:
        url = spec_url(owner, repo, release.ref, source)
        try:
            text = _fetch(url, file_name, release.ref, owner, repo, source)
            atomic_write_text(target, text)
        except SpecSourceError as e:
            failures.append(f"{display}: {e}" + (f" ({e.hint})" if e.hint else ""))
        except OSError as e:
            failures.append(f"{display}: could not write {target}: {type(e).__name__}")
        else:
            print_success(f"Wrote {target}")
    return failures


@click.command("download")
@click.option(
    "--api",
    "api_name",
    type=click.Choice([api for _, api, _, _ in SPEC_FILES] + [api for _, api, _ in _SCHEMA_FILES]),
    default=None,
    help="API to download (default: every configured API whose file is missing).",
)
@click.option("--force", is_flag=True, help="Replace a schema or spec that already exists.")
@click.pass_context
def download(ctx: click.Context, api_name: str | None, force: bool) -> None:
    """Download each API's schema or spec into the configuration directory.

    The API picks the method. digitaladvisor is fetched by GraphQL introspection
    (no credentials needed) into <config>/apis/digitaladvisor/schema.json. ontap,
    aiqum, dii and console are the committed OpenAPI specs of the installed
    release on GitHub, written verbatim after they parse and have a 'paths' map;
    a development build uses the commit its version names, never a live system.

    Without --api, every configured API whose file is missing is downloaded.
    An existing file is kept unless --force is given. One failure does not stop
    the other downloads.

    \b
    Examples:
        nf config download
        nf config download --api ontap --force
        nf config download --api digitaladvisor
    """
    _, config = _load_config(ctx)
    wanted = {api_name} if api_name else configured_apis(config)

    schema_todo: list[tuple[str, Path]] = []
    for display, api, file_name in _SCHEMA_FILES:
        if api not in wanted:
            continue
        target = config.get_schema_location(api) / file_name
        if target.exists() and not force:
            print_info(f"{display} schema exists: {target} (use --force to replace it)")
            continue
        schema_todo.append((display, target))

    spec_todo: list[tuple[str, str, str, Path]] = []
    for display, api, file_name, source in SPEC_FILES:
        if api not in wanted:
            continue
        target = config.get_schema_location(api) / file_name
        if target.exists() and not force:
            print_info(f"{display} spec exists: {target} (use --force to replace it)")
            continue
        spec_todo.append((display, file_name, source, target))

    if not schema_todo and not spec_todo:
        print_info("Nothing to download.")
        return

    # The schema runs first: it does not depend on resolving the release ref.
    if not spec_todo:
        _download_schema(config, schema_todo[0][1])
        return
    if not schema_todo:
        failures = _download_specs(spec_todo)
        if failures:
            raise CliError(
                f"{len(failures)} spec download(s) failed",
                hints=[escape(f) for f in failures],
            )
        return

    failures = []
    try:
        _download_schema(config, schema_todo[0][1])
    except CliError as e:
        failures.append(f"{schema_todo[0][0]}: {e.message}")
    try:
        failures.extend(_download_specs(spec_todo))
    except CliError as e:
        failures.append(f"Specs: {e.message}")
    if failures:
        raise CliError(
            f"{len(failures)} download(s) failed",
            hints=[escape(f) for f in failures],
        )
