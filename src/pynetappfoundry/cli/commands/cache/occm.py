"""OCCM (Console agent) cache commands (#1087, ADR-0030)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import click
from rich.console import Console
lazy from rich.markup import escape
lazy from rich.table import Table

from pynetappfoundry.cli.options import all_option, allow_partial_option, output_options
lazy from pynetappfoundry.cache import OccmCacheDB, refresh_occm_cache
lazy from pynetappfoundry.cli.errors import CliError, raise_or_accept
lazy from pynetappfoundry.cli.output import OutputFormat, OutputSpec, write_csv, write_json
lazy from pynetappfoundry.cli.utils import message_console, print_success, print_warning
lazy from pynetappfoundry.core.config import Config, ConfigurationError

console = Console()

STATUS_COLUMNS = (
    "Agent",
    "Name",
    "Scope",
    "Discovery status",
    "Mappings",
    "Records",
    "Cached at (oldest)",
    "Age (days)",
    "State",
    "Completeness",
)
AGENTS_COLUMNS = ("Working environment", "Agents")

# Raw status row: (agent, name, scope, discovery, mappings, records, cached_at, age, state,
# completeness)
StatusRow = tuple[
    str,
    str | None,
    str | None,
    str | None,
    int | None,
    int | None,
    str | None,
    int | None,
    str,
    str | None,
]

_STATE_MARKUP = {
    "Fresh": "[green]Fresh[/green]",
    "Stale": "[red]Stale[/red]",
    "Not collected": "[yellow]Not collected[/yellow]",
}

_COMPLETENESS_MARKUP = {
    "complete": "[green]complete[/green]",
    "incomplete": "[red]incomplete[/red]",
    "unknown": "[yellow]unknown[/yellow]",
}


def _load_config(ctx: click.Context, script_name: str) -> Config:
    """Load the configuration from the CLI's config directory."""
    config_dir = ctx.obj.get("config_dir", "config")
    config_path = Path.cwd() / config_dir
    if not config_path.exists():
        raise CliError(f"Configuration directory not found: {config_path}")
    try:
        return Config(config_dir=config_dir, script_name=script_name)
    except Exception as e:
        raise CliError(f"Failed to load configuration: {e}", exc=e) from e


@click.group()
def occm() -> None:
    """Console agent (OCCM) cache management.

    Commands for refreshing and inspecting the local cache of what the
    Console agents report: their working environments and which agents
    manage each one.

    Examples:

        nf cache occm refresh                 # Discover and collect every account
        nf cache occm status                  # Show per-agent cache status
        nf cache occm agents WE_PUBLIC_ID     # Agents managing a working environment
    """
    pass


@occm.command("refresh")
@click.option(
    "--scope",
    "-s",
    help="Refresh only this configured Console account scope (default: every account).",
)
@allow_partial_option(
    "Exit 0 when some agents, mappings or organizations could not be read. Failures are "
    "still reported on stderr; a run in which no agent was collected still fails."
)
@click.pass_context
def refresh(ctx: click.Context, scope: str | None, allow_partial: bool = False) -> None:
    """Discover the Console agents and refresh the OCCM cache.

    With --allow-partial, a run in which some agents, mappings or organizations
    failed exits 0; the problems are still named on stderr. A run in which no agent
    was collected, or in which discovery or the cache failed, still exits 1.

    Examples:

        nf cache occm refresh                 # Every configured account
        nf cache occm refresh --scope prod    # One account
    """
    config = _load_config(ctx, "cache-occm")

    if scope:
        try:
            available = config.console_account_scopes()
        except ConfigurationError as e:
            raise CliError(f"Failed to read the Console accounts: {e}", exc=e) from e
        names = sorted(s for s in available if s is not None)
        if scope not in names:
            listed = ", ".join(names) if names else "none"
            raise CliError(
                f"Unknown Console scope '{scope}'.", hints=[f"Available scopes: {escape(listed)}"]
            )

    try:
        snapshot = refresh_occm_cache(config, scopes=(scope,) if scope else None)
    except Exception as e:
        raise CliError(f"OCCM discovery failed: {e}", exc=e) from e

    table = Table(title="Collected Agents")
    table.add_column("Agent", style="cyan")
    table.add_column("Scope")
    table.add_column("Records", justify="right")
    for agent in snapshot.agents:
        table.add_row(
            escape(agent.agent_id),
            escape(agent.scope or "(root)"),
            str(sum(len(v) for v in agent.records.values())),
        )
    console.print()
    if snapshot.agents:
        console.print(table)
    else:
        console.print("No agents collected.")

    for agent_id in snapshot.skipped_agents:
        print_warning(f"Agent '{escape(agent_id)}' skipped: not active.")
    for agent_id, mapping in snapshot.failed_mappings:
        reason = snapshot.mapping_errors.get((agent_id, mapping), "")
        print_warning(
            f"Agent '{escape(agent_id)}': mapping {escape(mapping)} failed"
            + (f": {escape(reason)}." if reason else ".")
        )
    for agent_id in snapshot.failed_agents:
        print_warning(f"Agent '{escape(agent_id)}' failed.")
    for org_scope, org_id, reason in snapshot.failed_organizations:
        print_warning(
            f"Organization '{escape(org_id)}' (scope {escape(org_scope or 'root')}) "
            f"discovery failed: {escape(reason)}; its earlier cached inventory was kept."
        )

    skipped_orgs = snapshot.inventory.skipped_organizations()
    for org_scope, org_id, reason in skipped_orgs:
        print_warning(
            f"Organization '{escape(org_id)}' (scope {escape(org_scope or 'root')}) "
            f"has item(s) that could not be read: {escape(reason)}; "
            "its agents were not pruned."
        )

    problems: list[str] = []
    if skipped_orgs:
        org_ids = ", ".join(org_id for _, org_id, _ in skipped_orgs)
        problems.append(f"{len(skipped_orgs)} organization(s) with unreadable items: {org_ids}")
    if snapshot.failed_agents:
        problems.append(f"{len(snapshot.failed_agents)} failed agent(s)")
    if snapshot.failed_mappings:
        problems.append(f"{len(snapshot.failed_mappings)} failed mapping(s)")
    if snapshot.failed_organizations:
        org_names = ", ".join(org_id for _, org_id, _ in snapshot.failed_organizations)
        problems.append(f"{len(snapshot.failed_organizations)} failed organization(s): {org_names}")
    if problems:
        error = CliError(
            f"OCCM refresh finished with {'; '.join(problems)}; "
            "earlier cached rows of the failed parts were kept.",
            stderr=True,
        )
        raise_or_accept(error, accept=allow_partial and bool(snapshot.agents))
        return
    print_success(f"Refreshed {len(snapshot.agents)} agent(s).")


@occm.command("status")
@click.option(
    "--ttl",
    "-t",
    type=int,
    default=30,
    help="Days before an agent's cache is considered stale (default: 30).",
)
@output_options("table", "json", "csv")
@click.pass_context
def status(ctx: click.Context, ttl: int, output: OutputSpec) -> None:
    """Show the OCCM cache status for every agent.

    Examples:

        nf cache occm status           # Default TTL
        nf cache occm status --ttl 7   # Stale after 7 days
    """
    config = _load_config(ctx, "cache-occm")
    with OccmCacheDB(config=config) as db:
        statuses = {s.agent_id: s for s in db.agent_status(ttl_days=ttl)}
        inventory = db.agents()

    if not statuses and not inventory:
        print_warning("No OCCM cache data found.")
        message_console().print("Run 'nf cache occm refresh' to populate it.")
        if output.is_machine:
            _write_rows(output, STATUS_COLUMNS, [])
        ctx.exit(0)

    now = datetime.now(UTC)
    fresh = stale = missing = 0
    seen: set[str] = set()
    rows: list[StatusRow] = []

    def add_row(
        agent_id: str, name: str | None, scope: str | None, discovery_status: str | None
    ) -> None:
        nonlocal fresh, stale, missing
        seen.add(agent_id)
        st = statuses.get(agent_id)
        if st is None:
            missing += 1
            rows.append(
                (
                    agent_id,
                    name,
                    scope,
                    discovery_status,
                    None,
                    None,
                    None,
                    None,
                    "Not collected",
                    None,
                )
            )
            return
        age = (now - st.oldest_cached_at).days
        if st.is_stale:
            stale += 1
            state = "Stale"
        else:
            fresh += 1
            state = "Fresh"
        rows.append(
            (
                agent_id,
                name,
                scope,
                discovery_status,
                st.mapping_count,
                st.record_count,
                st.oldest_cached_at.isoformat(),
                age,
                state,
                st.completeness.value,
            )
        )

    for info in inventory:
        add_row(info.agent_id, info.name, info.scope, info.status)
    for agent_id, st in statuses.items():
        if agent_id not in seen:
            add_row(agent_id, None, st.scope, None)

    if output.is_machine:
        _write_rows(output, STATUS_COLUMNS, rows)
        return

    table = Table(title="OCCM Cache Status")
    table.add_column("Agent", style="cyan")
    table.add_column("Name")
    table.add_column("Scope")
    table.add_column("Discovery status")
    table.add_column("Mappings", justify="right")
    table.add_column("Records", justify="right")
    table.add_column("Cached at (oldest)")
    table.add_column("Age (days)", justify="right")
    table.add_column("State", justify="center")
    table.add_column("Completeness", justify="center")
    for (
        agent_id,
        name,
        scope,
        discovery_status,
        mappings,
        records,
        cached_at,
        age,
        state,
        completeness,
    ) in rows:
        collected = state != "Not collected"
        table.add_row(
            escape(agent_id),
            escape(name or "-"),
            escape(scope or "(root)"),
            escape(discovery_status or "-"),
            str(mappings) if collected else "-",
            str(records) if collected else "-",
            cached_at[:19] if cached_at else "-",
            str(age) if collected else "-",
            _STATE_MARKUP[state],
            "-" if completeness is None else _COMPLETENESS_MARKUP[completeness],
        )

    console.print()
    console.print(table)
    console.print(f"\n{fresh} fresh, {stale} stale, {missing} not collected (TTL {ttl} days)\n")


def _write_rows(
    output: OutputSpec, columns: tuple[str, ...], rows: Sequence[Sequence[Any]]
) -> None:
    """Write raw rows as JSON (a list of objects) or CSV."""
    if output.format is OutputFormat.CSV:
        write_csv(output, columns, rows)
    else:
        write_json(output, [dict(zip(columns, row, strict=True)) for row in rows], indent=2)


@occm.command("agents")
@click.argument("public_id", required=False)
@output_options("table", "json", "csv")
@click.pass_context
def agents(ctx: click.Context, public_id: str | None, output: OutputSpec) -> None:
    """Show which agents manage working environments.

    With PUBLIC_ID, list the agents that manage that working environment.
    Without it, list every working environment and its agents.

    Examples:

        nf cache occm agents                 # Every working environment
        nf cache occm agents WE_PUBLIC_ID    # One working environment
    """
    config = _load_config(ctx, "cache-occm")
    with OccmCacheDB(config=config) as db:
        if public_id:
            found = db.agents_for_working_environment(public_id)
            if not found:
                raise CliError(f"No cached agent manages working environment '{public_id}'.")
            if output.is_machine:
                _write_rows(output, AGENTS_COLUMNS, _agents_rows(output, {public_id: found}))
                return
            console.print(f"Working environment {escape(public_id)}:")
            for agent_id in found:
                console.print(f"  - {escape(agent_id)}")
            return
        mapping = db.working_environment_agents()

    if not mapping:
        print_warning("No working environments cached.")
        message_console().print("Run 'nf cache occm refresh' to populate the cache.")
        if output.is_machine:
            _write_rows(output, AGENTS_COLUMNS, [])
        ctx.exit(0)

    if output.is_machine:
        _write_rows(output, AGENTS_COLUMNS, _agents_rows(output, mapping))
        return

    table = Table(title="Working Environments")
    table.add_column("Working environment", style="cyan")
    table.add_column("Agents")
    for we_id, agent_ids in mapping.items():
        table.add_row(escape(we_id), escape(", ".join(agent_ids)))
    console.print()
    console.print(table)
    console.print()


def _agents_rows(output: OutputSpec, mapping: Mapping[str, Sequence[str]]) -> list[tuple[str, Any]]:
    """Build machine rows; Agents is a list in JSON and a joined string in CSV."""
    csv_mode = output.format is OutputFormat.CSV
    return [
        (we_id, ", ".join(agent_ids) if csv_mode else list(agent_ids))
        for we_id, agent_ids in mapping.items()
    ]


@occm.command("clear")
@click.argument("agent_id", required=False)
@all_option(param_name="clear_all", help_text="Clear the whole OCCM cache.", short_flag=True)
@click.option("--force", "-y", is_flag=True, help="Skip confirmation prompt.")
@click.pass_context
def clear(ctx: click.Context, agent_id: str | None, clear_all: bool, force: bool) -> None:
    """Clear the OCCM cache.

    If AGENT_ID is given, clear only that agent's cached rows.
    Use --all to clear everything, including the discovery inventory.

    Examples:

        nf cache occm clear AGENT_ID     # One agent
        nf cache occm clear --all -y     # Everything, no prompt
    """
    config = _load_config(ctx, "cache-occm")
    if not agent_id and not clear_all:
        raise CliError("Specify an agent id or use --all to clear all OCCM cache data.")

    with OccmCacheDB(config=config) as db:
        if agent_id:
            if agent_id not in db.list_agents():
                print_warning(f"No cached data found for agent '{agent_id}'.")
                ctx.exit(0)
            if not force and not click.confirm(f"Clear cache for agent '{agent_id}'?"):
                console.print("Cancelled.")
                ctx.exit(0)
            deleted = db.clear(agent_id)
            print_success(f"Cleared {deleted} record(s) for agent '{agent_id}'.")
            return

        if not force and not click.confirm("Clear the whole OCCM cache?"):
            console.print("Cancelled.")
            ctx.exit(0)
        deleted = db.clear()
        print_success(f"Cleared the OCCM cache ({deleted} record(s)).")
