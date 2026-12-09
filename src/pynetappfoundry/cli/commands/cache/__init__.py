"""Cache management CLI commands."""

import click

from pynetappfoundry.cli.commands.cache.aiqum import aiqum
from pynetappfoundry.cli.commands.cache.cluster import cluster
from pynetappfoundry.cli.commands.cache.occm import occm
from pynetappfoundry.cli.commands.cache.schema import schema


@click.group()
def cache() -> None:
    """Cache management.

    Commands for the local caches of cluster and console metadata.

    Use 'nf cache cluster ...' for the ONTAP cluster cache (refresh, status,
    clear, show, inspect, history).
    Use 'nf cache aiqum ...' for the AIQUM cache.
    Use 'nf cache occm ...' for the OCCM cache.
    Use 'nf cache schema' to print the cache schema.
    Use 'nf data query|check|compliance' to read cluster data.
    """
    pass


cache.add_command(aiqum)
cache.add_command(cluster)
cache.add_command(occm)
cache.add_command(schema)
