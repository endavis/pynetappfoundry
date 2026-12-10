"""Live cluster operation commands."""

import click

from pynetappfoundry.cli.commands.cluster.exec import exec_command


@click.group()
def cluster() -> None:
    """Live operations on clusters. For cached cluster data, see nf cache cluster."""
    pass


cluster.add_command(exec_command)
