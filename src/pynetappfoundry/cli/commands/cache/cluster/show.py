"""Cache show command."""

from __future__ import annotations

import logging
from pathlib import Path

import click
from rich.console import Console
lazy from pydantic import BaseModel
lazy from rich.markup import escape
lazy from rich.panel import Panel
lazy from rich.tree import Tree

from pynetappfoundry.cli.options import output_options
lazy from pynetappfoundry.cache import ClusterMetadataDB
lazy from pynetappfoundry.cache.db import realtime_attrs
lazy from pynetappfoundry.cli.errors import CliError
lazy from pynetappfoundry.cli.output import OutputSpec, write_json
lazy from pynetappfoundry.cli.utils import (
    format_value_markup,
    print_warning,
)
lazy from pynetappfoundry.core.config import Config

logger = logging.getLogger(__name__)

# A key of this name is never shown, on any model or in any plain dict: it can hold a
# secret, and only some models mark it realtime. Core masking's broad key matching would
# hide unrelated fields, so the name is matched exactly.
_ALWAYS_HIDDEN_FIELD = "password"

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


def _hidden_for_children(hidden: frozenset[str], key: str) -> frozenset[str]:
    """Return the hidden names that apply below ``key``.

    A dotted entry such as ``transfer.state`` hides ``state`` once the walk is
    inside ``transfer``.
    """
    prefix = f"{key}."
    return frozenset(name[len(prefix) :] for name in hidden if name.startswith(prefix))


def _strip_value(obj: object, dumped: object, hidden: frozenset[str]) -> object:
    """Strip hidden keys from one dumped value, following *obj* in parallel."""
    if isinstance(obj, BaseModel) and isinstance(dumped, dict):
        return _strip_model(obj, dumped, hidden)
    if isinstance(obj, list) and isinstance(dumped, list) and len(obj) == len(dumped):
        return [_strip_value(o, d, hidden) for o, d in zip(obj, dumped, strict=True)]
    if isinstance(obj, dict) and isinstance(dumped, dict):
        return _strip_mapping(obj, dumped, hidden)
    return dumped


def _strip_mapping(
    obj: object, dumped: dict[str, object], hidden: frozenset[str]
) -> dict[str, object]:
    """Strip hidden keys from a dumped model or dict.

    A key is dropped only when it is in *hidden* or is ``password``;
    a sub-dict that the stripping emptied is dropped with it.
    """
    result: dict[str, object] = {}
    for key, value in dumped.items():
        if key == _ALWAYS_HIDDEN_FIELD:
            continue
        child_obj: object = obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
        if isinstance(obj, dict) and isinstance(child_obj, BaseModel):
            # A dict of models: the keys are data, so the hidden names pass through.
            child_hidden = hidden
        else:
            if key in hidden:
                continue
            child_hidden = _hidden_for_children(hidden, key)
        stripped = _strip_value(child_obj, value, child_hidden)
        if isinstance(stripped, dict) and not stripped and isinstance(value, dict) and value:
            continue
        result[key] = stripped
    return result


def _strip_model(
    model: BaseModel, dumped: dict[str, object], inherited: frozenset[str]
) -> dict[str, object]:
    """Strip the fields that are realtime on *model* (plus *inherited* names)."""
    hidden = realtime_attrs(type(model)) | inherited
    return _strip_mapping(model, dumped, hidden)


def strip_realtime_fields(model: BaseModel, dumped: dict[str, object]) -> dict[str, object]:
    """Remove the realtime fields of each model from its own dump.

    A field is left out only when it is realtime on the model that holds it, or
    when a parent model names it through a dotted entry (``transfer.state``).
    A name that is realtime on another model stays. ``password`` is always left out.

    Args:
        model: The model that was dumped.
        dumped: ``model.model_dump()`` or ``model.model_dump(mode="json")``.

    Returns:
        A new dict without the hidden fields.
    """
    return _strip_model(model, dumped, frozenset())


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

    if output.is_machine:
        data = strip_realtime_fields(metadata, metadata.model_dump(mode="json"))
        write_json(output, _select_section(data, section) if section else data, indent=2)
        return

    # Build display tree
    data = strip_realtime_fields(metadata, metadata.model_dump())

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
