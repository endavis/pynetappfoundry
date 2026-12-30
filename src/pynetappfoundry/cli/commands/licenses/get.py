"""Get license information from clusters."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import click
lazy from rich.markup import escape
lazy from rich.table import Table

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.options import allow_partial_option, cluster_selector, output_options
lazy from pynetappfoundry.cli.errors import finish_run, incomplete_error
lazy from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_csv, write_json
lazy from pynetappfoundry.cli.utils import console, print_error, print_info
lazy from pynetappfoundry.core.cluster_entry import ClusterEntry
lazy from pynetappfoundry.core.config import Config

if TYPE_CHECKING:
    from pynetappfoundry.cache.completeness import CollectionGap

# Column headers used for both table and CSV output
COLUMNS = ("Cluster", "License Description", "Node", "Serial #", "Expiration")

# Row type alias
LicenseRow = tuple[str, str, str, str, str]


@click.command()
@cluster_selector()
@output_options("table", "json", "csv")
@click.option(
    "--live",
    "live",
    is_flag=True,
    default=False,
    help=(
        "Bypass the cache and fetch licenses live from each cluster. "
        "This is significantly slower than reading from the cache because "
        "every field group is fetched over the network."
    ),
)
@allow_partial_option()
@with_config("Get licenses failed")
def get(
    config: Config,
    clusters: dict[str, dict[str, Any]],
    output: OutputSpec,
    allow_partial: bool = False,
) -> None:
    """Get license information from clusters.

    Retrieves and displays license packages from matching clusters.
    Skips licenses with an empty owner or owner 'none'. A license without
    an expiry date is shown as 'No expiry'. Use --format json or csv for
    scripting, and --output FILE to write a file.

    With --allow-partial, a run in which some clusters could not be read exits 0;
    the gaps are still named on stderr. A run in which every cluster failed
    still exits 1.
    """
    all_rows: list[LicenseRow] = []
    failed: list[str] = []
    gaps: list[CollectionGap] = []

    for name in clusters:
        print_info(f"Getting licenses for {name}...")
        rows = _get_cluster_licenses(name, config)
        if rows is None:
            failed.append(name)
            continue
        all_rows.extend(rows)
        gaps.extend(_license_gaps(name, config))

    if failed and len(failed) == len(clusters):
        # No cluster worked: write no empty file or table.
        raise incomplete_error("License listing", failed, total=len(clusters))

    if output.format is OutputFormat.CSV:
        write_csv(output, COLUMNS, all_rows)
    elif output.format is OutputFormat.JSON:
        write_json(output, [dict(zip(COLUMNS, row, strict=True)) for row in all_rows], indent=2)
    else:
        _print_table(all_rows)

    finish_run(
        "License listing",
        failed=failed,
        incomplete=gaps,
        total=len(clusters),
        allow_partial=allow_partial,
    )


def _license_gaps(name: str, config: Config) -> list[CollectionGap]:
    """Return what is not known to be complete in *name*'s license data (#1353)."""
    metadata = getattr(config.data["clusters"][name], "ontap", None)
    return [] if metadata is None else list(metadata.collection_gaps(("license_packages",)))


def _get_cluster_licenses(
    name: str,
    config: Config,
) -> list[LicenseRow] | None:
    """Get licenses from a single cluster via cache + on-demand fetch.

    Args:
        name: Cluster name.
        config: Application configuration.

    Returns:
        List of license row tuples for this cluster, or None when it could not be read.
    """
    try:
        cluster_entry = cast(ClusterEntry, config.data["clusters"][name])
        metadata = cluster_entry.ontap
        if metadata is None:
            print_error(f"No cached or fetchable data for {name}")
            return None
        packages = metadata.license_packages or []

        rows: list[LicenseRow] = []
        for pkg in packages:
            for lic in pkg.licenses:
                if not lic.owner or lic.owner.lower() == "none":
                    continue
                rows.append(
                    (
                        name,
                        pkg.description,
                        lic.owner,
                        lic.serial_number,
                        lic.expiry_time or "No expiry",
                    )
                )
        return rows
    except Exception as e:
        print_error(f"Could not retrieve licenses for {name}: {e}")
        return None


def _print_table(rows: list[LicenseRow]) -> None:
    """Print license rows as a Rich table.

    Args:
        rows: License row tuples.
    """
    table = Table(title="Cluster Licenses")
    for col in COLUMNS:
        table.add_column(col)
    for row in rows:
        table.add_row(*(escape(str(cell)) for cell in row))
    console.print(table)
