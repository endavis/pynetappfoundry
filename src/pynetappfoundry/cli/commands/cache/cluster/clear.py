"""Cache clear command."""

from __future__ import annotations

from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape

from pynetappfoundry.cache import ClusterMetadataDB
from pynetappfoundry.cli.cluster_selection import ClusterSelection, resolve_clusters
from pynetappfoundry.cli.errors import CliError
from pynetappfoundry.cli.options import cluster_selector
from pynetappfoundry.cli.utils import print_success, print_warning
from pynetappfoundry.core.config import Config

console = Console()


@click.command()
@cluster_selector(all_help="Clear cache for all cached clusters.")
@click.option(
    "--force",
    "-y",
    is_flag=True,
    help="Skip confirmation prompt.",
)
@click.pass_context
def clear(
    ctx: click.Context,
    cluster_names: tuple[str, ...],
    filter_str: str | None,
    select_all: bool,
    force: bool,
) -> None:
    """Clear the metadata cache.

    Select the clusters with exactly one of --cluster/-C (repeatable),
    --filter/-f or --all/-a.

    Examples:

        nf cache cluster clear -C cluster1   # Clear single cluster
        nf cache cluster clear -f '{"env": "Dev"}'  # Clear matching clusters
        nf cache cluster clear --all         # Clear all cached data
        nf cache cluster clear --all -y      # Clear all without confirmation
    """
    selection = ClusterSelection.from_params(cluster_names, filter_str, select_all)
    config_dir = ctx.obj.get("config_dir", "config")

    # Check if config directory exists
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}")

    try:
        config = Config(config_dir=config_dir, script_name="cache-clear")
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exc=e) from e

    db = ClusterMetadataDB(config=config)

    if not selection.select_all:
        # -C names are not checked against the config, so a cluster removed
        # from it can still be cleared.
        cached_names = [str(c["cluster_name"]) for c in db.list_clusters()]
        targets = list(resolve_clusters(config, selection, cached_names=cached_names))
        targets_cached: list[str] = []
        for name in targets:
            if db.get(name):
                targets_cached.append(name)
            else:
                print_warning(f"No cached data found for cluster '{escape(name)}'.")
        if not targets_cached:
            if not targets:
                print_warning("No clusters match the filter criteria.")
            db.close()
            ctx.exit(0)

        if not force:
            if len(targets_cached) == 1:
                prompt = f"Clear cache for cluster '{targets_cached[0]}'?"
            else:
                console.print(f"This will clear cache for {len(targets_cached)} cluster(s):")
                for name in targets_cached:
                    console.print(f"  - {escape(name)}")
                prompt = "Proceed?"
            if not click.confirm(prompt):
                console.print("Cancelled.")
                db.close()
                ctx.exit(0)

        for name in targets_cached:
            deleted = db.clear(name)
            if deleted > 0:
                print_success(f"Cleared cache for cluster '{escape(name)}'.")
            else:
                print_warning(f"No cache entry found for '{escape(name)}'.")
        db.close()

    else:
        # Clear all
        clusters = db.list_clusters()
        if not clusters:
            print_warning("No cached data found.")
            db.close()
            ctx.exit(0)

        if not force:
            console.print(f"This will clear cache for {len(clusters)} cluster(s):")
            for c in clusters:
                console.print(f"  - {escape(str(c['cluster_name']))}")
            if not click.confirm("Proceed?"):
                console.print("Cancelled.")
                db.close()
                ctx.exit(0)

        deleted = db.clear()
        db.close()

        print_success(f"Cleared cache for {deleted} cluster(s).")
