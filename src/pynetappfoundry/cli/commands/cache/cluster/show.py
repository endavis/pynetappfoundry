"""Cache show command."""

from __future__ import annotations

import logging
from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.tree import Tree

from pynetappfoundry.cache import ClusterMetadataDB
from pynetappfoundry.cache.db import all_realtime_attrs
from pynetappfoundry.cli.errors import CliError
from pynetappfoundry.cli.options import output_options
from pynetappfoundry.cli.output import OutputSpec, write_json
from pynetappfoundry.cli.utils import (
    format_value_markup,
    print_warning,
)
from pynetappfoundry.core.config import Config

logger = logging.getLogger(__name__)
console = Console()


# The stored sections of ``CachedClusterMetadata``. Kept literal because importing
# the model loads every ONTAP model, which ``nf --help`` must not pay for (#960);
# a unit test checks the list against ``CachedClusterMetadata.model_fields``.
SECTION_CHOICES: list[str] = [
    "cloud",
    "cluster",
    "cluster_traits",
    "nodes",
    "network",
    "storage",
    "license_packages",
    "mediator",
    "relationships",
    "protocols",
    "collection_status",
]


def _select_section(data: dict[str, object], section: str) -> object:
    """Return one section of the cached data.

    Args:
        data: Cached data with realtime fields stripped.
        section: Section name (case-insensitive).

    Returns:
        The section's data.

    Raises:
        CliError: When the section is not in the data.
    """
    section_lower = section.lower()
    if section_lower not in data:
        raise CliError(f"Section '{section}' not found.")
    return data[section_lower]


def _strip_realtime_fields(data: dict[str, object], rt_attrs: frozenset[str]) -> dict[str, object]:
    """Remove realtime fields from a nested model dump dict.

    Args:
        data: Dictionary from ``model_dump()``.
        rt_attrs: Set of realtime attribute names to strip.

    Returns:
        New dictionary with realtime keys removed at every nesting level.
    """
    result: dict[str, object] = {}
    for key, value in data.items():
        if key in rt_attrs:
            continue
        if isinstance(value, dict):
            result[key] = _strip_realtime_fields(value, rt_attrs)
        elif isinstance(value, list):
            result[key] = [
                _strip_realtime_fields(item, rt_attrs) if isinstance(item, dict) else item
                for item in value
            ]
        else:
            result[key] = value
    return result


def _format_value(value: object) -> str:
    """Format a value for display.

    Args:
        value: Value to format.

    Returns:
        Formatted string.
    """
    result = format_value_markup(value)
    if result is not None:
        return result
    if isinstance(value, list):
        if not value:
            return "[dim](empty list)[/dim]"
        return f"[cyan]{len(value)} items[/cyan]"
    return escape(str(value))


def _build_tree_from_dict(
    tree: Tree, data: dict[str, object], max_depth: int = 3, depth: int = 0
) -> None:
    """Build a Rich tree from a dictionary.

    Args:
        tree: Rich Tree to populate.
        data: Dictionary data.
        max_depth: Maximum nesting depth to display.
        depth: Current depth.
    """
    for key, value in data.items():
        if key.startswith("_"):
            continue  # Skip internal keys

        if isinstance(value, dict) and depth < max_depth:
            branch = tree.add(f"[bold cyan]{escape(key)}[/bold cyan]")
            _build_tree_from_dict(branch, value, max_depth, depth + 1)
        elif isinstance(value, list) and depth < max_depth:
            if value and isinstance(value[0], dict):
                branch = tree.add(f"[bold cyan]{escape(key)}[/bold cyan] ({len(value)} items)")
                for i, item in enumerate(value[:5]):  # Show first 5
                    item_branch = branch.add(f"[dim]#{i + 1}[/dim]")
                    _build_tree_from_dict(item_branch, item, max_depth, depth + 1)
                if len(value) > 5:
                    branch.add(f"[dim]... and {len(value) - 5} more[/dim]")
            else:
                tree.add(f"[cyan]{escape(key)}[/cyan]: {_format_value(value)}")
        else:
            tree.add(f"[cyan]{escape(key)}[/cyan]: {_format_value(value)}")


@click.command()
@click.argument("cluster", required=False)
@click.option(
    "--section",
    "-s",
    type=click.Choice(SECTION_CHOICES, case_sensitive=False),
    help="Show only a specific section (a stored field of the cached metadata).",
)
@output_options("table", "json")
@click.pass_context
def show(ctx: click.Context, cluster: str | None, section: str | None, output: OutputSpec) -> None:
    """Display cached metadata for a cluster.

    If CLUSTER is not specified, lists all cached clusters.

    Examples:

        nf cache cluster show                    # List cached clusters
        nf cache cluster show cluster1           # Show all cached data
        nf cache cluster show cluster1 -s nodes  # Show only nodes
        nf cache cluster show cluster1 -s license_packages --format json
        nf cache cluster show cluster1 --format json    # Output as JSON
    """
    config_dir = ctx.obj.get("config_dir", "config")

    # Check if config directory exists
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}")

    try:
        config = Config(config_dir=config_dir, script_name="cache-show")
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exc=e) from e

    db = ClusterMetadataDB(config=config)

    if not cluster:
        # List all cached clusters
        clusters = db.list_clusters()
        if output.is_machine:
            db.close()
            write_json(output, clusters, indent=2)
            return
        if not clusters:
            print_warning("No cached clusters found. Use 'nf cache cluster refresh' to populate.")
            ctx.exit(0)

        console.print("\n[bold]Cached Clusters:[/bold]\n")
        for c in clusters:
            console.print(
                f"  [cyan]{escape(str(c['cluster_name']))}[/cyan] - "
                f"cached at {c['cached_at']} (version {c['cache_version']})"
            )
        console.print()
        db.close()
        return

    # Show specific cluster
    try:
        metadata = db.get(cluster)
    except ValueError as e:
        logger.debug("Invalid cluster name: %s", e)
        db.close()
        hints: list[str] = []
        # Check if it looks like a query path
        if "." in cluster or "[" in cluster:
            hints = [
                "Did you mean to use [cyan]nf data query[/cyan] instead?",
                f"  Example: nf data query --all {escape(cluster)}",
            ]
        raise CliError(f"Invalid cluster name: '{cluster}'", hints=hints) from e
    db.close()

    if not metadata:
        raise CliError(
            f"No cached data found for cluster '{cluster}'.",
            hints=[f"Use 'nf cache cluster refresh -C {escape(cluster)}' to populate the cache."],
        )

    rt = all_realtime_attrs()

    if output.is_machine:
        data = _strip_realtime_fields(metadata.model_dump(mode="json"), rt)
        write_json(output, _select_section(data, section) if section else data, indent=2)
        return

    # Build display tree
    data = _strip_realtime_fields(metadata.model_dump(), rt)

    if section:
        section_data = _select_section(data, section)
        tree = Tree(f"[bold blue]{escape(cluster)} - {escape(section)}[/bold blue]")
        if isinstance(section_data, dict):
            _build_tree_from_dict(tree, section_data)
        elif isinstance(section_data, list):
            for i, item in enumerate(section_data):
                if isinstance(item, dict):
                    item_branch = tree.add(f"[dim]#{i + 1}[/dim]")
                    _build_tree_from_dict(item_branch, item)
                else:
                    tree.add(escape(str(item)))
    else:
        tree = Tree(f"[bold blue]{escape(cluster)}[/bold blue]")
        _build_tree_from_dict(tree, data)

    console.print()
    console.print(tree)

    # Summary panel
    summary = [
        f"Cluster: {escape(metadata.cluster_name)}",
        f"Cached at: {metadata.cached_at.isoformat()}",
        f"Cache version: {metadata.cache_version}",
        f"Stale: {'Yes' if metadata.is_stale() else 'No'}",
    ]
    console.print()
    console.print(Panel("\n".join(summary), title="Cache Info", border_style="dim"))
