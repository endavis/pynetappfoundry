"""Cluster cache CLI commands (refresh, status, clear, show, inspect, history)."""

import click

from pynetappfoundry.cli.commands.cache.cluster.clear import clear
from pynetappfoundry.cli.commands.cache.cluster.history import history
from pynetappfoundry.cli.commands.cache.cluster.inspect import inspect
from pynetappfoundry.cli.commands.cache.cluster.refresh import refresh
from pynetappfoundry.cli.commands.cache.cluster.show import show
from pynetappfoundry.cli.commands.cache.cluster.status import status


@click.group()
def cluster() -> None:
    """ONTAP cluster metadata cache.

    Commands for the local cache of ONTAP cluster metadata, which stores
    discoverable cluster information that doesn't change frequently.

    Use 'nf cache cluster refresh' to populate or update the cache.
    Use 'nf cache cluster status' to see how fresh it is.
    Use 'nf cache cluster show' and 'inspect' to look at cached data.
    Use 'nf cache cluster history' to view change tracking.
    """
    pass


cluster.add_command(clear)
cluster.add_command(history)
cluster.add_command(inspect)
cluster.add_command(refresh)
cluster.add_command(show)
cluster.add_command(status)
