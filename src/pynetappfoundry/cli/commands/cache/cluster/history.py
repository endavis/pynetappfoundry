"""Cache history commands for viewing change tracking."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import click
from rich.console import Console
lazy from rich.markup import escape
lazy from rich.panel import Panel
lazy from rich.table import Table

from pynetappfoundry.cli.options import allow_partial_option, output_options
lazy from pynetappfoundry.cache import CacheHistoryDB, is_schema_compatible
lazy from pynetappfoundry.cli.cluster_selection import USAGE_EXIT_CODE
lazy from pynetappfoundry.cli.errors import CliError, finish_run
lazy from pynetappfoundry.cli.output import OutputSpec, write_json
lazy from pynetappfoundry.cli.utils import print_warning
lazy from pynetappfoundry.core.config import Config

logger = logging.getLogger(__name__)
console = Console()


@click.group()
def history() -> None:
    """View cache change history.

    Commands for viewing the history of metadata changes
    recorded during cache refresh operations.

    Examples:

        nf cache cluster history list cluster1     # List changes for a cluster
        nf cache cluster history show 5            # Show full details of change #5
        nf cache cluster history diff 5            # Show formatted diff for change #5
        nf cache cluster history prune --keep 20   # Permanently delete older records
    """
    pass


@history.command("list")
@click.argument("cluster", required=False)
@click.option(
    "--limit",
    "-n",
    type=int,
    default=20,
    help="Maximum number of records to show (default: 20).",
)
@click.option(
    "--offset",
    type=int,
    default=0,
    help="Number of records to skip.",
)
@click.option(
    "--since",
    help=(
        "Filter changes at or after this time (ISO format: YYYY-MM-DD or "
        "YYYY-MM-DDTHH:MM:SS). Times are UTC; a date alone means from 00:00 UTC that day."
    ),
)
@click.option(
    "--until",
    help=(
        "Filter changes at or before this time (ISO format). Times are UTC; "
        "a date alone includes that whole UTC day (through 23:59:59.999999)."
    ),
)
@output_options("table", "json")
@click.pass_context
def list_history(
    ctx: click.Context,
    cluster: str | None,
    limit: int,
    offset: int,
    since: str | None,
    until: str | None,
    output: OutputSpec,
) -> None:
    """List change history events.

    If CLUSTER is specified, shows history for that cluster only.
    Otherwise shows history for all clusters.

    Examples:

        nf cache cluster history list                      # All clusters
        nf cache cluster history list cluster1             # Specific cluster
        nf cache cluster history list -n 50                # Show 50 records
        nf cache cluster history list --since 2024-01-01   # Changes since date
    """
    config_dir = ctx.obj.get("config_dir", "config")
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}")

    try:
        config = Config(config_dir=config_dir, script_name="cache-history")
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exc=e) from e

    db = CacheHistoryDB(config=config)

    try:
        records = db.get_change_history(
            cluster_name=cluster,
            limit=limit,
            offset=offset,
            since=since,
            until=until,
        )
        total = db.get_history_count(cluster_name=cluster)
    except ValueError as e:
        db.close()
        raise CliError(f"Invalid cluster name: {e}") from e

    db.close()

    if cluster and total == 0 and cluster not in config.get_clusters({}):
        raise CliError(
            f"No change history found for cluster '{cluster}', and it is not in the configuration.",
            exit_code=USAGE_EXIT_CODE,
        )

    if output.is_machine:
        write_json(output, records, indent=2)
        return

    if not records:
        if cluster:
            print_warning(f"No change history found for cluster '{cluster}'.")
        else:
            print_warning("No change history found.")
        console.print("Run 'nf cache cluster refresh' to create history entries.")
        ctx.exit(0)

    # Build table
    table = Table(title="Cache Change History")
    table.add_column("ID", style="dim", justify="right")
    table.add_column("Cluster", style="cyan")
    table.add_column("Changed At")
    table.add_column("Summary", style="dim")

    for record in records:
        summary_raw = record.get("summary", [])
        summary: list[dict[str, object]] = summary_raw if isinstance(summary_raw, list) else []
        summary_str = _format_summary_brief(summary)
        table.add_row(
            str(record["id"]),
            escape(str(record["cluster_name"])),
            str(record["changed_at"])[:19],  # Trim microseconds
            summary_str,
        )

    console.print()
    console.print(table)

    # Pagination info
    showing_end = offset + len(records)
    console.print(f"\n[dim]Showing {offset + 1}-{showing_end} of {total} records[/dim]")
    if showing_end < total:
        console.print(f"[dim]Use --offset {showing_end} to see more[/dim]")
    console.print()


@history.command("show")
@click.argument("change_id", type=int)
@output_options("table", "json")
@click.pass_context
def show_change(
    ctx: click.Context,
    change_id: int,
    output: OutputSpec,
) -> None:
    """Show full details of a specific change.

    Displays the complete before and after JSON snapshots
    along with the change summary.

    Examples:

        nf cache cluster history show 5           # Show change #5
        nf cache cluster history show 5 --format json    # Output as JSON
    """
    config_dir = ctx.obj.get("config_dir", "config")
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}")

    try:
        config = Config(config_dir=config_dir, script_name="cache-history")
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exc=e) from e

    db = CacheHistoryDB(config=config)
    record = db.get_change_by_id(change_id)
    db.close()

    if not record:
        raise CliError(f"Change record #{change_id} not found.")

    if output.is_machine:
        # Parse the JSON strings so they're nested properly in output
        before_json = record.get("before_json")
        after_json = record.get("after_json")
        payload = {
            "id": record["id"],
            "cluster_name": record["cluster_name"],
            "changed_at": record["changed_at"],
            "summary": record["summary"],
            "before": json.loads(str(before_json)) if before_json else None,
            "after": json.loads(str(after_json)) if after_json else None,
        }
        write_json(output, payload, indent=2)
        return

    # Display formatted output
    console.print()
    console.print(f"[bold]Change #{record['id']}[/bold]")
    console.print(f"[cyan]Cluster:[/cyan] {escape(str(record['cluster_name']))}")
    console.print(f"[cyan]Changed at:[/cyan] {record['changed_at']}")
    console.print()

    # Summary
    summary_raw = record.get("summary", [])
    summary: list[dict[str, object]] = summary_raw if isinstance(summary_raw, list) else []
    if summary:
        from pynetappfoundry.cache.diff import format_diff_summary

        console.print("[bold]Summary:[/bold]")
        console.print(escape(format_diff_summary(summary)))
        console.print()

    # Before/After info
    before_json = record.get("before_json")
    if before_json:
        console.print(
            Panel(
                "[dim]Use --format json to see full snapshot data[/dim]",
                title="Before Snapshot",
                border_style="yellow",
            )
        )
    else:
        console.print("[yellow]No 'before' snapshot (initial capture)[/yellow]")

    console.print(
        Panel(
            "[dim]Use --format json to see full snapshot data[/dim]",
            title="After Snapshot",
            border_style="green",
        )
    )
    console.print()


@history.command("diff")
@click.argument("change_id", type=int)
@click.option(
    "--category",
    "-c",
    help="Filter to specific category (e.g., 'nodes', 'storage.aggregates').",
)
@output_options("table", "json")
@allow_partial_option()
@click.pass_context
def show_diff(
    ctx: click.Context,
    change_id: int,
    category: str | None,
    output: OutputSpec,
    allow_partial: bool = False,
) -> None:
    """Show formatted diff for a specific change.

    Displays a human-readable summary of what changed,
    organized by change type (added, removed, modified). Changes that an
    incomplete collection could not confirm are listed as unconfirmed and make
    the command exit 1. With --allow-partial they are still listed, but the
    command exits 0.

    Examples:

        nf cache cluster history diff 5                      # Show all changes
        nf cache cluster history diff 5 -c nodes             # Filter to nodes only
        nf cache cluster history diff 5 -c storage.aggregates  # Filter to aggregates
        nf cache cluster history diff 5 --format json        # One JSON object
    """
    config_dir = ctx.obj.get("config_dir", "config")
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}")

    try:
        config = Config(config_dir=config_dir, script_name="cache-history")
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exc=e) from e

    db = CacheHistoryDB(config=config)
    record = db.get_change_by_id(change_id)
    db.close()

    if not record:
        raise CliError(f"Change record #{change_id} not found.")

    if not output.is_machine:
        console.print()
        console.print(
            f"[bold]Change #{record['id']} - {escape(str(record['cluster_name']))}[/bold]"
        )
        console.print(f"[dim]{record['changed_at']}[/dim]")
        console.print()

    summary_raw = record.get("summary", [])
    summary: list[dict[str, object]] = summary_raw if isinstance(summary_raw, list) else []

    # Filter by category if specified
    if category:
        summary = [c for c in summary if str(c.get("category", "")).startswith(category)]

    if output.is_machine:
        write_json(
            output,
            {
                "id": record["id"],
                "cluster_name": record["cluster_name"],
                "changed_at": record["changed_at"],
                "category": category or None,
                "changes": summary,
            },
            indent=2,
        )

    if not summary:
        if category:
            print_warning(f"No changes found in category '{category}'.")
        else:
            print_warning("No changes in this record.")
        ctx.exit(0)

    unconfirmed = [c for c in summary if c.get("type") == "unconfirmed"]

    if output.is_machine:
        _finish_diff(change_id, unconfirmed, allow_partial=allow_partial)
        return

    # Group by change type
    added = [c for c in summary if c.get("type") == "added"]
    removed = [c for c in summary if c.get("type") == "removed"]
    modified = [c for c in summary if c.get("type") == "modified"]

    if added:
        console.print(f"[bold green]Added ({len(added)}):[/bold green]")
        for change in added:
            console.print(
                f"  [green]+[/green] {escape(str(change['category']))}: "
                f"{escape(str(change['entity']))}"
            )
        console.print()

    if removed:
        console.print(f"[bold red]Removed ({len(removed)}):[/bold red]")
        for change in removed:
            console.print(
                f"  [red]-[/red] {escape(str(change['category']))}: {escape(str(change['entity']))}"
            )
        console.print()

    if modified:
        console.print(f"[bold yellow]Modified ({len(modified)}):[/bold yellow]")
        for change in modified:
            field = change.get("field", "")
            old = change.get("old", "")
            new = change.get("new", "")
            console.print(
                f"  [yellow]~[/yellow] {escape(str(change['category']))}: "
                f"{escape(str(change['entity']))}"
                f".{escape(str(field))}: [red]{escape(str(old))}[/red] -> "
                f"[green]{escape(str(new))}[/green]"
            )
        console.print()

    if unconfirmed:
        console.print(f"[bold magenta]Unconfirmed ({len(unconfirmed)}):[/bold magenta]")
        for change in unconfirmed:
            console.print(
                f"  [magenta]?[/magenta] {escape(str(change['category']))}: "
                f"{escape(str(change['entity']))} "
                f"(was {escape(str(change.get('was', 'changed')))}; collection incomplete)"
            )
        console.print()

    _finish_diff(change_id, unconfirmed, allow_partial=allow_partial)


def _finish_diff(
    change_id: int, unconfirmed: list[dict[str, object]], *, allow_partial: bool = False
) -> None:
    """Exit 1 when the diff shows changes that could not be confirmed (ADR-0022, #1353).

    With *allow_partial* the unconfirmed changes are named on stderr and the exit is 0.
    """
    finish_run(
        f"History diff #{change_id}",
        incomplete=[
            f"{c.get('category')}: {c.get('entity')} (was {c.get('was', 'changed')})"
            for c in unconfirmed
        ],
        allow_partial=allow_partial,
    )


@history.command("prune")
@click.argument("cluster", required=False)
@click.option(
    "--keep",
    type=int,
    default=None,
    help="Keep only the newest N records per cluster (N >= 1).",
)
@click.option(
    "--before",
    default=None,
    help=(
        "Delete records older than this time (ISO format: YYYY-MM-DD or "
        "YYYY-MM-DDTHH:MM:SS). Times are UTC; a date alone means 00:00 UTC, so that day is kept."
    ),
)
@click.pass_context
def prune_history(
    ctx: click.Context,
    cluster: str | None,
    keep: int | None,
    before: str | None,
) -> None:
    """Delete old history records. Pruned records are permanently removed.

    If CLUSTER is specified, only that cluster is pruned; otherwise every
    cluster is. The newest record of each cluster is always kept. At least
    one of --keep or --before is required; with both, a record is deleted
    when either condition selects it.

    Examples:

        nf cache cluster history prune --keep 20
        nf cache cluster history prune cluster1 --before 2024-01-01
    """
    if keep is None and before is None:
        raise click.UsageError("Specify at least one of --keep or --before.")

    config_dir = ctx.obj.get("config_dir", "config")
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}")

    try:
        config = Config(config_dir=config_dir, script_name="cache-history")
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exc=e) from e

    db = CacheHistoryDB(config=config)
    try:
        deleted = db.prune(cluster, keep=keep, before=before)
    except ValueError as e:
        raise CliError(str(e)) from e
    finally:
        db.close()

    console.print(f"Deleted {deleted} history record(s).")


@history.command("snapshot")
@click.argument("cluster")
@click.option(
    "--date",
    "-d",
    "target_date",
    required=True,
    help=(
        "Target date (ISO format: YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS). Times are UTC; "
        "a date alone includes that whole UTC day (through 23:59:59.999999)."
    ),
)
@output_options("table", "json")
@click.option(
    "--restore",
    is_flag=True,
    help="Restore this snapshot to the active cache.",
)
@click.pass_context
def snapshot_at_date(
    ctx: click.Context,
    cluster: str,
    target_date: str,
    output: OutputSpec,
    restore: bool,
) -> None:
    """Get the cache state for a cluster at a specific date.

    Returns the most recent snapshot recorded on or before the target date.
    This allows viewing what the cluster metadata looked like at any point in time.
    Stored timestamps are UTC; a date-only value includes that whole UTC day.
    --restore cannot be combined with --format json.

    Examples:

        nf cache cluster history snapshot cluster1 --date 2024-01-15
        nf cache cluster history snapshot cluster1 -d 2024-06-01T12:00:00 --format json
        nf cache cluster history snapshot cluster1 -d 2024-01-15 --restore
    """
    if restore and output.is_machine:
        raise click.UsageError(
            "--restore cannot be combined with --format json; "
            "use the default table format to restore a snapshot."
        )

    config_dir = ctx.obj.get("config_dir", "config")
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}")

    try:
        config = Config(config_dir=config_dir, script_name="cache-history")
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exc=e) from e

    db = CacheHistoryDB(config=config)
    record = db.get_snapshot_at_date(cluster, target_date)
    db.close()

    if not record:
        raise CliError(f"No snapshot found for '{cluster}' on or before {target_date}.")

    if output.is_machine:
        after_json = record.get("after_json")
        payload = {
            "id": record["id"],
            "cluster_name": record["cluster_name"],
            "snapshot_date": record["changed_at"],
            "requested_date": target_date,
            "metadata": json.loads(str(after_json)) if after_json else None,
        }
        write_json(output, payload, indent=2)
        return

    if restore:
        # Restore to active cache
        from pynetappfoundry.cache import CachedClusterMetadata, ClusterMetadataDB

        after_json = record.get("after_json")
        if not after_json:
            raise CliError("Snapshot has no metadata to restore.")

        try:
            snapshot_data = json.loads(str(after_json))
            snapshot_version = snapshot_data.get("cache_version")

            if not is_schema_compatible(snapshot_version):
                raise CliError(
                    f"Snapshot has incompatible schema version: {snapshot_version}. "
                    "Cannot restore to current cache format."
                )

            metadata = CachedClusterMetadata.model_validate(snapshot_data)
            cache_db = ClusterMetadataDB(config=config)
            cache_db.set(cluster, metadata)
            cache_db.close()
            snapshot_date = str(record["changed_at"])
            console.print(
                f"[green]✓[/green] Restored cache for '{escape(cluster)}' "
                f"from snapshot #{record['id']} ({snapshot_date})"
            )
        except CliError:
            raise
        except Exception as e:
            raise CliError(f"Failed to restore snapshot: {e}", exc=e) from e
        return

    # Display summary
    console.print()
    console.print(f"[bold]Snapshot for {escape(cluster)}[/bold]")
    console.print(f"[cyan]Requested date:[/cyan] {escape(str(target_date))}")
    console.print(f"[cyan]Snapshot date:[/cyan]  {record['changed_at']}")
    console.print(f"[cyan]Record ID:[/cyan]      #{record['id']}")
    console.print()

    # Parse and show summary of the snapshot content
    after_json = record.get("after_json")
    if after_json:
        try:
            data = json.loads(str(after_json))
            _display_snapshot_summary(data)
        except json.JSONDecodeError:
            print_warning("Could not parse snapshot data.")
    console.print()
    console.print("[dim]Use --format json to see full snapshot data[/dim]")
    console.print("[dim]Use --restore to restore this snapshot to the active cache[/dim]")
    console.print()


def _count_items(container: object, key: str) -> int:
    """Count the list stored under ``key`` in ``container``.

    Args:
        container: A parsed JSON value expected to be a dict.
        key: Key whose value should be a list.

    Returns:
        The list length, or 0 when the container or value has another shape.
    """
    if not isinstance(container, dict):
        return 0
    value = container.get(key)
    return len(value) if isinstance(value, list) else 0


def _snapshot_counts(data: dict[str, object]) -> list[tuple[str, str | int]]:
    """Build the (category, count) rows for a stored snapshot.

    Reads the paths ``CachedClusterMetadata`` actually stores: top-level
    ``nodes``, ``storage.aggregates/volumes/svms`` and
    ``network.ip_interfaces/ethernet_broadcast_domains``.

    Args:
        data: Parsed snapshot data.

    Returns:
        Ordered rows; non-list or missing values count as 0.
    """
    storage = data.get("storage")
    network = data.get("network")
    return [
        ("Cluster Name", str(data.get("cluster_name", "N/A"))),
        ("Nodes", _count_items(data, "nodes")),
        ("Aggregates", _count_items(storage, "aggregates")),
        ("Volumes", _count_items(storage, "volumes")),
        ("SVMs", _count_items(storage, "svms")),
        ("IP Interfaces", _count_items(network, "ip_interfaces")),
        ("Broadcast Domains", _count_items(network, "ethernet_broadcast_domains")),
    ]


def _display_snapshot_summary(data: dict[str, object]) -> None:
    """Display a summary of snapshot contents.

    Args:
        data: Parsed snapshot data.
    """
    table = Table(title="Snapshot Contents")
    table.add_column("Category", style="cyan")
    table.add_column("Count", justify="right")

    for name, value in _snapshot_counts(data):
        table.add_row(name, escape(str(value)))

    console.print(table)


def _format_summary_brief(summary: list[dict[str, object]]) -> str:
    """Format a brief summary for table display.

    Args:
        summary: List of change dictionaries.

    Returns:
        Brief string summary.
    """
    if not summary:
        return "Initial capture"

    added = sum(1 for c in summary if c.get("type") == "added")
    removed = sum(1 for c in summary if c.get("type") == "removed")
    modified = sum(1 for c in summary if c.get("type") == "modified")
    unconfirmed = sum(1 for c in summary if c.get("type") == "unconfirmed")

    parts = []
    if added:
        parts.append(f"+{added}")
    if removed:
        parts.append(f"-{removed}")
    if modified:
        parts.append(f"~{modified}")
    if unconfirmed:
        parts.append(f"?{unconfirmed}")

    return " ".join(parts) if parts else "No changes"
