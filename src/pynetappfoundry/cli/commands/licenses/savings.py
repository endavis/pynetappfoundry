"""Calculate license savings information."""

from __future__ import annotations

from typing import Any

import click
from rich.markup import escape
from rich.table import Table

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.errors import incomplete_error, raise_if_incomplete
from pynetappfoundry.cli.options import cluster_selector, output_options
from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_csv, write_json
from pynetappfoundry.cli.utils import console, print_error, print_info
from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
from pynetappfoundry.core.config import Config
from pynetappfoundry.core.models import ClusterConfig
from pynetappfoundry.query import QuerySet

SAVINGS_COLUMNS = ("Cluster", "Package", "License Type", "Used Capacity", "Entitled Capacity")

# (package, license type, used capacity, entitled capacity); raw values, None when unknown
SavingsRow = tuple[str | None, str, Any, Any]


@click.command()
@cluster_selector()
@output_options("table", "json", "csv")
@with_config("License savings calculation failed")
def savings(
    config: Config,
    clusters: dict[str, dict[str, Any]],
    output: OutputSpec,
) -> None:
    """Calculate license savings information.

    Analyzes license usage across clusters to identify potential savings.
    Use --format json or csv for scripting, and --output FILE to write a file.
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

    raise_if_incomplete("License savings", failed, total=len(clusters))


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
                license_type = "Standard"

                if serial.startswith("9092"):
                    license_type = "Cloud Capacity"
                elif serial.startswith("2265"):
                    license_type = "Data Tiering"
                elif serial.startswith("3200"):
                    license_type = "ONTAP Select"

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
