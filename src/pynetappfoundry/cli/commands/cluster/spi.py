"""Browse and download node files over the SPI web service (nf cluster spi).

The /spi URL layout, auth and listing HTML shape come from ONTAP documentation
and are not yet verified against a live cluster.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click
lazy import requests
lazy from rich.markup import escape

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.options import cluster_selector, output_options
lazy from pynetappfoundry.cli.errors import CliError
lazy from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_json
lazy from pynetappfoundry.cli.utils import print_success, print_table
lazy from pynetappfoundry.clients.ontap.spi import (
    SpiClient,
    SpiError,
    SpiHTTPError,
    SpiPathError,
)
lazy from pynetappfoundry.clients.trust import HostIdentityChangedError
lazy from pynetappfoundry.core.config import Config

USAGE_EXIT_CODE = 2


def _single_cluster(clusters: dict[str, dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """Return the one selected cluster, or exit 2 when the count is not 1."""
    if len(clusters) != 1:
        matched = ", ".join(clusters) or "none"
        raise CliError(
            f"nf cluster spi works on one cluster; the selection matched {len(clusters)}: "
            f"{matched}",
            exit_code=USAGE_EXIT_CODE,
        )
    name, details = next(iter(clusters.items()))
    return name, details


def _spi_error(name: str, node: str, exc: Exception) -> CliError:
    """Map a client exception to a CliError with a hint."""
    safe = escape(name)
    if isinstance(exc, SpiPathError):
        return CliError(str(exc), exit_code=USAGE_EXIT_CODE)
    if isinstance(exc, SpiHTTPError):
        message = f"SPI request to {name} failed: HTTP {exc.status_code}"
        hints: list[str] = []
        if exc.status_code == 401:
            hints = [
                f"Check the credentials for {safe} (NF_<NAME>_USER/NF_<NAME>_PASSWORD or "
                f"users.toml) and run: nf doctor --api ontap -C {safe}"
            ]
        elif exc.status_code == 403:
            hints = [
                "The account's role needs access to the spi web service, and the service "
                "must be enabled (from ONTAP docs: vserver services web access show -name spi)."
            ]
        elif exc.status_code == 404:
            hints = [
                f'Check the node name (nf cluster exec -C {safe} "node show") and the path '
                f"(nf cluster spi list -C {safe} --node {escape(node)} [DIR])."
            ]
        return CliError(message, hints=hints)
    if isinstance(exc, HostIdentityChangedError):
        return CliError(str(exc), hints=[escape(exc.reset_hint)])
    if isinstance(exc, FileExistsError):
        return CliError(str(exc), hints=["Use --force/-y to overwrite it."])
    return CliError(f"SPI request to {name} failed: {exc}", exc=exc)


@click.group("spi")
def spi() -> None:
    """Browse and download node files over the SPI web service."""


@click.command("list")
@click.argument("path", required=False, default="")
@click.option("--node", "-n", required=True, help="Node name.")
@cluster_selector()
@output_options("table", "json")
@with_config("SPI list failed")
def spi_list(
    config: Config,
    clusters: dict[str, dict[str, Any]],
    path: str,
    node: str,
    output: OutputSpec,
) -> None:
    """List a directory on a node (exactly one cluster).

    PATH is relative to the node root; without it the root is listed.

    Example: nf cluster spi list -C c1 -n node1 etc/log
    """
    name, details = _single_cluster(clusters)
    try:
        entries = SpiClient.from_config(name, details, config).list(node, path)
    except (SpiError, HostIdentityChangedError, requests.RequestException, OSError) as e:
        raise _spi_error(name, node, e) from e

    if output.format is OutputFormat.JSON:
        write_json(
            output,
            [{"name": e.name, "is_dir": e.is_dir, "path": e.path} for e in entries],
            indent=2,
        )
        return
    print_table(
        f"{name}:{node}:/{path}",
        ["Name", "Type"],
        [[e.name, "dir" if e.is_dir else "file"] for e in entries],
    )


@click.command("get")
@click.argument("path")
@click.option("--node", "-n", required=True, help="Node name.")
@click.option(
    "--output-dir",
    "-o",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Directory to save into (default: the output directory).",
)
@click.option("--force", "-y", is_flag=True, help="Overwrite an existing file.")
@cluster_selector()
@with_config("SPI download failed")
def spi_get(
    config: Config,
    clusters: dict[str, dict[str, Any]],
    path: str,
    node: str,
    output_dir: Path | None,
    force: bool,
) -> None:
    """Download one file from a node (exactly one cluster).

    PATH is relative to the node root. The file is saved under its own name.

    Example: nf cluster spi get -C c1 -n node1 etc/log/ems -o ./logs
    """
    name, details = _single_cluster(clusters)
    dest = output_dir if output_dir is not None else config.output_dir
    try:
        result = SpiClient.from_config(name, details, config).download(
            node, path, dest, overwrite=force
        )
    except (
        SpiError,
        HostIdentityChangedError,
        requests.RequestException,
        OSError,
    ) as e:
        raise _spi_error(name, node, e) from e
    print_success(f"Saved {result.path} ({result.size} bytes)")


spi.add_command(spi_list)
spi.add_command(spi_get)
