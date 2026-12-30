"""AIQUM cache commands: refresh, status and clear (#1072, ADR-0026)."""

from __future__ import annotations

from pathlib import Path

import click
from rich.console import Console
lazy from rich.markup import escape
lazy from rich.table import Table

from pynetappfoundry.cli.options import all_option, allow_partial_option, output_options
lazy from pynetappfoundry.cache import AiqumCacheDB, refresh_aiqum_cache
lazy from pynetappfoundry.cli.cluster_selection import USAGE_EXIT_CODE
lazy from pynetappfoundry.cli.errors import (
    CliError,
    all_failed,
    nothing_selected_error,
    raise_or_accept,
)
lazy from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_csv, write_json
lazy from pynetappfoundry.cli.utils import print_error, print_success, print_warning
lazy from pynetappfoundry.core.config import Config, ConfigurationError

console = Console()

STATUS_COLUMNS = ("Instance", "Mapping", "Cached At", "Status")

_STATUS_MARKUP = {
    "Not cached": "[yellow]Not cached[/yellow]",
    "Orphaned": "[dim]Orphaned[/dim]",
    "Stale": "[red]Stale[/red]",
    "Fresh": "[green]Fresh[/green]",
}


def _load_config(ctx: click.Context, script_name: str) -> Config:
    """Load the configuration for an AIQUM cache command."""
    config_dir = ctx.obj.get("config_dir", "config")
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}")
    try:
        return Config(config_dir=config_dir, script_name=script_name)
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exc=e) from e


def _configured(config: Config) -> set[str]:
    """Return the names in the ``[aiqums]`` inventory."""
    return set(config.data.get("aiqums", {}))


@click.group()
def aiqum() -> None:
    """AIQUM cache management.

    Commands for refreshing, inspecting and clearing the local cache of
    collected AIQUM collections.
    """


@aiqum.command()
@click.argument("instance", required=False)
@all_option(
    param_name="refresh_all", help_text="Refresh every configured AIQUM instance.", short_flag=True
)
@allow_partial_option(
    "Exit 0 when some instances could not be read. Failures are still reported on "
    "stderr; a run in which every instance failed still fails."
)
@click.pass_context
def refresh(
    ctx: click.Context,
    instance: str | None,
    refresh_all: bool,
    allow_partial: bool = False,
) -> None:
    """Collect AIQUM instances and replace their cached snapshots.

    With --allow-partial, a run in which some instances failed exits 0; the failures
    are still named on stderr. A run in which every instance failed, or in which the
    cache could not be written, still exits 1.

    Examples:

        nf cache aiqum refresh aiq1    # Refresh one instance
        nf cache aiqum refresh --all   # Refresh every configured instance
    """
    # Deferred: importing the collector runner loads the ONTAP models, which
    # `nf --help` must not pay for (#960).
    from pynetappfoundry.cache._collector_runner import CollectionError

    config = _load_config(ctx, "cache-aiqum-refresh")
    if not instance and not refresh_all:
        raise CliError("Specify an AIQUM instance or use --all.")

    targets = [instance] if instance else sorted(_configured(config))
    if not targets:
        raise nothing_selected_error("No AIQUM instances are configured.")

    failed: list[str] = []
    with AiqumCacheDB(config=config) as db:
        for name in targets:
            try:
                snapshot = refresh_aiqum_cache(config, name, db=db)
            except (CollectionError, ConfigurationError, ValueError) as e:
                print_error(f"AIQUM '{escape(name)}': {escape(str(e))}")
                failed.append(name)
                continue
            counts = ", ".join(f"{m}: {len(r)}" for m, r in sorted(snapshot.records.items()))
            print_success(f"Refreshed AIQUM '{escape(name)}' ({escape(counts)}).")

    if failed:
        error = CliError(f"Refresh failed for: {', '.join(failed)}", stderr=True)
        raise_or_accept(error, accept=allow_partial and not all_failed(failed, len(targets)))


@aiqum.command()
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
    """Show the AIQUM cache status per instance and mapping.

    Examples:

        nf cache aiqum status           # Show status with default TTL
        nf cache aiqum status --ttl 7   # Consider stale after 7 days
    """
    config = _load_config(ctx, "cache-aiqum-status")
    configured = _configured(config)

    # Raw rows: (instance, mapping, cached_at, status)
    data: list[tuple[str, str | None, str | None, str]] = []
    with AiqumCacheDB(config=config) as db:
        cached = set(db.list_instances())
        stale_count = 0
        for name in sorted(configured | cached):
            rows = db.list_collections(name)
            if not rows:
                data.append((name, None, None, "Not cached"))
                continue
            if name not in configured:
                label = "Orphaned"
            elif db.is_stale(name, ttl):
                label = "Stale"
                stale_count += 1
            else:
                label = "Fresh"
            for row in rows:
                data.append((name, row["mapping"], row["cached_at"], label))

    if output.format is OutputFormat.CSV:
        write_csv(output, STATUS_COLUMNS, data)
        return
    if output.format is OutputFormat.JSON:
        write_json(output, [dict(zip(STATUS_COLUMNS, r, strict=True)) for r in data], indent=2)
        return

    table = Table(title="AIQUM Cache Status")
    table.add_column("Instance")
    table.add_column("Mapping")
    table.add_column("Cached At")
    table.add_column("Status")
    for name, mapping, cached_at, label in data:
        table.add_row(
            escape(name),
            "-" if mapping is None else escape(mapping),
            "-" if cached_at is None else escape(cached_at),
            _STATUS_MARKUP[label],
        )

    console.print()
    console.print(table)
    console.print()
    console.print("[bold]Summary:[/bold]")
    console.print(f"  Configured instances: {len(configured)}")
    console.print(f"  Cached: {len(cached & configured)}")
    console.print(f"  Stale (>{ttl} days): {stale_count}")
    console.print()


@aiqum.command()
@click.argument("instance", required=False)
@all_option(param_name="clear_all", help_text="Clear the cache for all instances.", short_flag=True)
@click.option("--force", "-y", is_flag=True, help="Skip confirmation prompt.")
@click.pass_context
def clear(ctx: click.Context, instance: str | None, clear_all: bool, force: bool) -> None:
    """Clear the AIQUM cache.

    Examples:

        nf cache aiqum clear aiq1     # Clear one instance
        nf cache aiqum clear --all -y # Clear everything without confirmation
    """
    config = _load_config(ctx, "cache-aiqum-clear")
    if not instance and not clear_all:
        raise CliError("Specify an AIQUM instance or use --all to clear all cached data.")

    with AiqumCacheDB(config=config) as db:
        cached = db.list_instances()
        if instance:
            if instance not in cached:
                if instance not in _configured(config):
                    raise CliError(
                        f"No cached data found for AIQUM '{instance}', "
                        "and it is not in the configuration.",
                        exit_code=USAGE_EXIT_CODE,
                    )
                print_warning(f"No cached data found for AIQUM '{escape(instance)}'.")
                ctx.exit(0)
            if not force and not click.confirm(f"Clear cache for AIQUM '{instance}'?"):
                console.print("Cancelled.")
                ctx.exit(0)
            db.clear(instance)
            print_success(f"Cleared AIQUM cache for '{escape(instance)}'.")
            return

        if not cached:
            print_warning("No cached data found.")
            ctx.exit(0)
        if not force:
            console.print(f"This will clear the cache for {len(cached)} instance(s):")
            for name in cached:
                console.print(f"  - {escape(name)}")
            if not click.confirm("Proceed?"):
                console.print("Cancelled.")
                ctx.exit(0)
        db.clear()
        print_success(f"Cleared AIQUM cache for {len(cached)} instance(s).")
