"""Cache management CLI commands."""

import click

from pynetappfoundry.cli.commands.cache.aiqum import aiqum
from pynetappfoundry.cli.commands.cache.cluster import cluster
from pynetappfoundry.cli.commands.cache.cluster.clear import clear
from pynetappfoundry.cli.commands.cache.cluster.history import history
from pynetappfoundry.cli.commands.cache.cluster.inspect import inspect
from pynetappfoundry.cli.commands.cache.cluster.refresh import refresh
from pynetappfoundry.cli.commands.cache.cluster.show import show
from pynetappfoundry.cli.commands.cache.cluster.status import status
from pynetappfoundry.cli.commands.cache.occm import occm
from pynetappfoundry.cli.commands.cache.schema import schema
from pynetappfoundry.cli.commands.data.check import check
from pynetappfoundry.cli.commands.data.compliance import compliance
from pynetappfoundry.cli.commands.data.query import query
from pynetappfoundry.cli.deprecation import deprecated_alias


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

    The old 'nf cache refresh|status|clear|show|inspect|history|query|check|
    compliance' forms are hidden deprecated aliases.
    """
    pass


cache.add_command(aiqum)
cache.add_command(cluster)
cache.add_command(occm)
cache.add_command(schema)

# Hidden deprecated aliases; removal is tracked in #1238.
cache.add_command(deprecated_alias(check, "nf cache check", "nf data check"))
cache.add_command(deprecated_alias(compliance, "nf cache compliance", "nf data compliance"))
cache.add_command(deprecated_alias(query, "nf cache query", "nf data query"))
cache.add_command(deprecated_alias(clear, "nf cache clear", "nf cache cluster clear"))
cache.add_command(deprecated_alias(history, "nf cache history", "nf cache cluster history"))
cache.add_command(deprecated_alias(inspect, "nf cache inspect", "nf cache cluster inspect"))
cache.add_command(deprecated_alias(refresh, "nf cache refresh", "nf cache cluster refresh"))
cache.add_command(deprecated_alias(show, "nf cache show", "nf cache cluster show"))
cache.add_command(deprecated_alias(status, "nf cache status", "nf cache cluster status"))
