"""Get events from clusters."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import click

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.options import allow_partial_option, cluster_selector, output_options
lazy from pynetappfoundry.cli.errors import EXIT_FAILED, CliError, all_failed, raise_or_accept
lazy from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_csv, write_json
lazy from pynetappfoundry.cli.utils import print_error, print_info
lazy from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
lazy from pynetappfoundry.core.config import Config
lazy from pynetappfoundry.core.models import ClusterConfig
lazy from pynetappfoundry.query import QuerySet

EVENT_COLUMNS = ("cluster", "node", "time", "name", "severity", "message")


def clean_message(log_message: str, event_name: str) -> str:
    """Clean log message for CSV output.

    Removes event name prefix, replaces commas with semicolons,
    and removes newlines for CSV compatibility.

    Args:
        log_message: The raw log message text.
        event_name: The event name to strip from the message.

    Returns:
        Cleaned message suitable for CSV output.
    """
    return log_message.replace(f"{event_name}: ", "").replace(",", ";").replace("\n", " ").strip()


@click.command()
@cluster_selector()
@click.option(
    "--severity",
    "-s",
    type=click.Choice(["emergency", "alert", "error", "notice", "informational", "debug"]),
    default=None,
    help="Filter by severity level.",
)
@click.option(
    "--name",
    "-n",
    "event_names",
    multiple=True,
    help="Filter by event name (can specify multiple). Example: -n vsa.mlx.nic.detach",
)
@click.option(
    "--sort",
    type=click.Choice(["time", "-time"]),
    default="time",
    help="Sort order (default: time ascending, -time for descending).",
)
@click.option(
    "--limit",
    "-l",
    type=int,
    default=50,
    help="Maximum number of events to retrieve (default: 50).",
)
@output_options("json", "csv", default="csv")
@allow_partial_option()
@with_config("Get events failed")
def get(
    config: Config,
    clusters: dict[str, dict[str, Any]],
    severity: str | None,
    event_names: tuple[str, ...],
    output: OutputSpec,
    sort: str,
    limit: int,
    allow_partial: bool = False,
) -> None:
    """Get events from clusters.

    Retrieves EMS events from matching clusters with optional filtering
    and prints them as CSV on stdout, or JSON with --format json.
    --output FILE writes a file; its extension picks the format.

    With --allow-partial, a run in which some clusters could not be read exits 0;
    the gaps are still named on stderr. A run in which every cluster failed, or in
    which the output could not be written, still exits 1.

    Examples:
        nf events get --all -s error
        nf events get -C cluster1 -n vsa.mlx.nic.detach -n vsa.mlx.nic.attach
        nf events get -f '{"env":"Prod"}' --output events.csv --sort -time
        nf events get --all --format json
    """
    all_events: list[dict[str, Any]] = []
    failed: list[str] = []

    for name, details in clusters.items():
        print_info(f"Getting events for {name}...")
        events = _get_cluster_events(
            name,
            details,
            config,
            severity,
            event_names,
            sort,
            limit,
        )
        if events is None:
            failed.append(name)
        elif events:
            all_events.extend(events)

    if all_events:
        if output.format is OutputFormat.JSON:
            write_json(output, all_events, indent=2)
        else:
            write_csv(output, EVENT_COLUMNS, [[e[c] for c in EVENT_COLUMNS] for e in all_events])
        print_info(f"Total events: {len(all_events)}")

    if failed:
        error = CliError(
            f"Could not retrieve events from {len(failed)} cluster(s): {', '.join(failed)}",
            exit_code=EXIT_FAILED,
            stderr=True,
        )
        raise_or_accept(error, accept=allow_partial and not all_failed(failed, len(clusters)))


def _get_cluster_events(
    name: str,
    details: dict[str, Any],
    config: Config,
    severity: str | None,
    event_names: tuple[str, ...],
    sort: str,
    limit: int,
) -> list[dict[str, Any]] | None:
    """Get events from a single cluster.

    Args:
        name: Cluster name.
        details: Cluster connection details.
        config: Configuration object.
        severity: Optional severity filter.
        event_names: Optional tuple of event names to filter.
        sort: Sort order ("time" or "-time").
        limit: Maximum events to retrieve.

    Returns:
        List of event dictionaries, or None when the cluster could not be read.
    """
    from pynetappfoundry.models.ontap.support.ems.events import OntapEmsEventResponse

    events: list[dict[str, Any]] = []

    try:
        client = ONTAPAPIClient(cluster=ClusterConfig(**details), config=config)
        query = QuerySet(OntapEmsEventResponse, client, config=config).filter(
            **{"message.severity": severity if severity else "*"}
        )
        if event_names:
            # ONTAP ORs alternatives with "|"; "," is a query character.
            query = query.filter(**{"message.name": "|".join(event_names)})

        ems_events: list[OntapEmsEventResponse] = (
            query.order_by("time desc" if sort == "-time" else "time asc").limit(limit).all()
        )

        for event in ems_events:
            event_name = event.message.name
            events.append(
                {
                    "cluster": name,
                    "node": event.node.name,
                    # Matches str() of the datetime the netapp_ontap SDK returned
                    "time": str(datetime.fromisoformat(event.time)),
                    "name": event_name,
                    "severity": event.message.severity,
                    "message": clean_message(event.log_message, event_name),
                }
            )

    except Exception as e:
        print_error(f"Could not retrieve events for {name}: {e}")
        return None

    return events
