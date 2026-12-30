"""Calculate license savings information."""

from __future__ import annotations

from typing import Any

import click
lazy from rich.markup import escape
lazy from rich.table import Table

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.options import allow_partial_option, cluster_selector, output_options
lazy from pynetappfoundry.cli.errors import finish_run, incomplete_error
lazy from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_csv, write_json
lazy from pynetappfoundry.cli.utils import console, print_error, print_info
lazy from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
lazy from pynetappfoundry.core.cluster_platform import license_type as _license_type
lazy from pynetappfoundry.core.config import Config
lazy from pynetappfoundry.core.models import ClusterConfig
lazy from pynetappfoundry.query import QuerySet

SAVINGS_COLUMNS = ("Cluster", "Package", "License Type", "Used Capacity", "Entitled Capacity")

# (package, license type, used capacity, entitled capacity); raw values, None when unknown
SavingsRow = tuple[str | None, str, Any, Any]


@click.command()
@cluster_selector()
@output_options("table", "json", "csv")
@allow_partial_option()
@with_config("License savings calculation failed")
def savings(
    config: Config,
    clusters: dict[str, dict[str, Any]],
    output: OutputSpec,
    allow_partial: bool = False,
) -> None:
    """Calculate license savings information.

    Analyzes license usage across clusters to identify potential savings.
    Use --format json or csv for scripting, and --output FILE to write a file.

    With --allow-partial, a run in which some clusters could not be read exits 0;
    the failures are still named on stderr. A run in which every cluster failed
    still exits 1.
    """
    merged: list[tuple[Any, ...]] = []
    failed: list[str] = []
    for name, details in clusters.items():
        print_info(f"Analyzing license savings for {name}...")
        if not output.is_machine:
            if not _analyze_cluster_savings(name, details, config):
                failed.append(name)
            continue
        rows = _collect_cluster_savings(name, details, config)
        if rows is None:
            failed.append(name)
        else:
            merged.extend((name, *row) for row in rows)

    if failed and len(failed) == len(clusters):
        # No cluster worked: write no empty file.
        raise incomplete_error("License savings", failed, total=len(clusters))

    if output.format is OutputFormat.CSV:
        write_csv(output, SAVINGS_COLUMNS, merged)
    elif output.format is OutputFormat.JSON:
        write_json(output, [dict(zip(SAVINGS_COLUMNS, r, strict=True)) for r in merged], indent=2)

    finish_run("License savings", failed=failed, total=len(clusters), allow_partial=allow_partial)


def _collect_cluster_savings(
    name: str,
    details: dict[str, Any],
    config: Config,
) -> list[SavingsRow] | None:
    """Collect raw license usage rows for a single cluster.

    Returns:
        The rows, or ``None`` (after printing an error) when the cluster fails.
    """
    from pynetappfoundry.models.ontap.cluster.licensing.licenses import (
        OntapLicensePackageResponse,
    )

    try:
        cluster_config = ClusterConfig(**details)
        client = ONTAPAPIClient(cluster=cluster_config, config=config)

        packages: list[OntapLicensePackageResponse] = QuerySet(
            OntapLicensePackageResponse, client, config=config
        ).all()

        rows: list[SavingsRow] = []
        for pkg in packages:
            for lic in pkg.licenses:
                serial = lic.serial_number
                license_type = _license_type(serial)

                rows.append(
                    (
                        pkg.name or None,
                        license_type,
                        lic.capacity.used_size,
                        lic.capacity.maximum_size,
                    )
                )
        return rows
    except Exception as e:
        print_error(f"Could not analyze savings for {name}: {e}")
        return None


def _analyze_cluster_savings(
    name: str,
    details: dict[str, Any],
    config: Config,
) -> bool:
    """Analyze savings for a single cluster and print a table.

    Returns:
        True when the cluster was read, False when it failed.
    """
    rows = _collect_cluster_savings(name, details, config)
    if rows is None:
        return False

    table = Table(title=f"License Usage for {name}")
    table.add_column("Package")
    table.add_column("License Type")
    table.add_column("Used Capacity")
    table.add_column("Entitled Capacity")
    for package, license_type, used, entitled in rows:
        table.add_row(
            escape(package or "Unknown"),
            license_type,
            "N/A" if used is None else str(used),
            "N/A" if entitled is None else str(entitled),
        )
    console.print(table)
    return True
