"""Run CLI commands on clusters (nf cluster exec)."""

from __future__ import annotations

from typing import Any

import click
lazy from rich.markup import escape

from pynetappfoundry.cli.decorators import with_config
from pynetappfoundry.cli.options import cluster_selector
lazy from pynetappfoundry.cli.errors import EXIT_FAILED, CliError
lazy from pynetappfoundry.cli.utils import console, print_exception, print_info
lazy from pynetappfoundry.clients.ontap.cli import ONTAPCLI
lazy from pynetappfoundry.core.config import Config


@click.command("exec")
@click.argument("command")
@cluster_selector()
@with_config("Run command failed")
def exec_command(
    config: Config,
    clusters: dict[str, dict[str, Any]],
    command: str,
) -> None:
    """Run CLI commands on clusters.

    Executes the given ONTAP CLI command on all matching clusters
    via SSH.

    Example: nf cluster exec -C cluster1 "vol show"
    """
    succeeded: list[str] = []
    failed: list[str] = []
    for name, details in clusters.items():
        print_info(f"Running command on {name}...")
        if _run_cluster_command(name, details, config, command):
            succeeded.append(name)
        else:
            failed.append(name)

    if failed:
        raise CliError(
            f"Command failed on {len(failed)} cluster(s): {', '.join(failed)}. "
            f"Succeeded on {len(succeeded)} cluster(s): {', '.join(succeeded) or 'none'}",
            exit_code=EXIT_FAILED,
            stderr=True,
        )


def _run_cluster_command(
    name: str,
    details: dict[str, Any],
    config: Config,
    command: str,
) -> bool:
    """Run command on a single cluster.

    Credentials are resolved inside the ``try`` so a cluster without them fails
    on its own, and the connection is always closed.

    Returns:
        True on success, False if the command failed.
    """
    cli: ONTAPCLI | None = None
    try:
        user, password = config.get_user("clusters", name)
        cli = ONTAPCLI(
            name=name,
            host_or_ip=details["ip"],
            username=user,
            password=password,
            trust_store=config.get_trust_store(),
        )

        result = cli.run_command_with_stderr(command)

        console.print(f"\n[bold]{escape(name)}:[/bold]")
        for line in result.output:
            console.print(f"  {escape(line)}")
        for line in result.stderr:
            console.print(f"  [yellow]stderr:[/yellow] {escape(line)}")
        return True

    except Exception as e:
        print_exception(f"Could not run command on {name}: {e}", e)
        return False
    finally:
        if cli is not None:
            try:
                cli.disconnect()
            except Exception as e:
                print_exception(f"Could not disconnect from {name}: {e}", e)
