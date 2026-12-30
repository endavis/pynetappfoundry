"""Cache status command."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click
from rich.console import Console
lazy from rich.markup import escape
lazy from rich.table import Table

from pynetappfoundry.cli.options import output_options
lazy from pynetappfoundry.cache import ClusterMetadataDB
lazy from pynetappfoundry.cli.errors import CliError
lazy from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_csv, write_json
lazy from pynetappfoundry.cli.utils import print_warning
lazy from pynetappfoundry.core.config import Config

console = Console()

STATUS_COLUMNS = ("Cluster", "Cached", "Age (days)", "Status", "Cache Version", "Completeness")

# (cluster, cached, age_days, status, cache_version, completeness)
StatusRow = tuple[str, bool, Any, str, str | None, str | None]

_STATUS_MARKUP = {
    "Fresh": "[green]Fresh[/green]",
    "Stale": "[red]Stale[/red]",
    "Not cached": "[yellow]Not cached[/yellow]",
    "Orphaned": "[dim]Orphaned[/dim]",
}

_COMPLETENESS_MARKUP = {
    "complete": "[green]complete[/green]",
    "incomplete": "[red]incomplete[/red]",
    "unknown": "[yellow]unknown[/yellow]",
}


@click.command()
@click.option(
    "--ttl",
    "-t",
    type=int,
    default=30,
    help="Days before cache is considered stale (default: 30).",
)
@output_options("table", "json", "csv")
@click.pass_context
def status(ctx: click.Context, ttl: int, output: OutputSpec) -> None:
    """Show cache status for all clusters.

    Displays which clusters have cached data and whether
    the cache is stale.

    Examples:

        nf cache cluster status           # Show status with default TTL
        nf cache cluster status --ttl 7   # Consider stale after 7 days
        nf cache cluster status --format json
    """
    config_dir = ctx.obj.get("config_dir", "config")

    # Check if config directory exists
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}")

    try:
        config = Config(config_dir=config_dir, script_name="cache-status")
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exc=e) from e

    db = ClusterMetadataDB(config=config)

    # Get configured clusters
    configured_clusters = set(config.data.get("clusters", {}).keys())

    # Get cache status
    cache_status = db.get_status(ttl_days=ttl)
    cached_clusters: set[str] = {str(s["cluster_name"]) for s in cache_status}

    db.close()

    # Map cache status by cluster name
    status_by_name = {str(s["cluster_name"]): s for s in cache_status}

    # Raw rows: (cluster, cached, age_days, status, cache_version, completeness)
    rows: list[StatusRow] = []
    for cluster in sorted(configured_clusters):
        if cluster in status_by_name:
            s = status_by_name[cluster]
            rows.append(
                (
                    cluster,
                    True,
                    s.get("age_days", 0),
                    "Stale" if s.get("is_stale", False) else "Fresh",
                    str(s.get("cache_version", "")),
                    str(s.get("completeness", "unknown")),
                )
            )
        else:
            rows.append((cluster, False, None, "Not cached", None, None))

    # Cached but not configured
    orphaned: set[str] = cached_clusters - configured_clusters
    for cluster in sorted(orphaned):
        s = status_by_name[cluster]
        rows.append(
            (
                cluster,
                True,
                s.get("age_days", 0),
                "Orphaned",
                str(s.get("cache_version", "")),
                str(s.get("completeness", "unknown")),
            )
        )

    total_configured = len(configured_clusters)
    total_cached = len(cached_clusters & configured_clusters)

    if output.is_machine:
        if output.format is OutputFormat.CSV:
            write_csv(output, STATUS_COLUMNS, rows)
        else:
            write_json(output, [dict(zip(STATUS_COLUMNS, r, strict=True)) for r in rows], indent=2)
        if orphaned:
            print_warning(f"Orphaned cache entries: {len(orphaned)}")
        if total_cached < total_configured:
            _warn_missing(configured_clusters - cached_clusters)
        return

    table = Table(title="Cache Status")
    table.add_column("Cluster", style="cyan", min_width=16)
    table.add_column("Cached", justify="center")
    table.add_column("Age (days)", justify="right")
    table.add_column("Status", justify="center")
    table.add_column("Cache Version")
    table.add_column("Completeness", justify="center")
    for cluster, cached, age_days, status_name, version, completeness in rows:
        table.add_row(
            escape(cluster),
            "[green]Yes[/green]" if cached else "[yellow]No[/yellow]",
            "-" if age_days is None else str(age_days),
            _STATUS_MARKUP[status_name],
            "-" if version is None else version,
            "-" if completeness is None else _COMPLETENESS_MARKUP.get(completeness, completeness),
        )

    console.print()
    console.print(table)

    # Summary
    stale_count = sum(
        1
        for s in cache_status
        if s["cluster_name"] in configured_clusters and s.get("is_stale", False)
    )

    console.print()
    console.print("[bold]Summary:[/bold]")
    console.print(f"  Configured clusters: {total_configured}")
    console.print(f"  Cached: {total_cached}")
    console.print(f"  Stale (>{ttl} days): {stale_count}")
    if orphaned:
        print_warning(f"  Orphaned cache entries: {len(orphaned)}")
    console.print()

    if total_cached < total_configured:
        _warn_missing(configured_clusters - cached_clusters)
        console.print("Run 'nf cache cluster refresh --all' to populate the cache.")


def _warn_missing(uncached: set[str]) -> None:
    """Warn about configured clusters that have no cache entry."""
    print_warning(
        f"Missing cache for: {', '.join(sorted(uncached)[:5])}"
        + (f" and {len(uncached) - 5} more" if len(uncached) > 5 else "")
    )
