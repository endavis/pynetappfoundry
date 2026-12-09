"""Cluster data commands (query, check, compliance)."""

import click

from pynetappfoundry.cli.commands.data.check import check
from pynetappfoundry.cli.commands.data.compliance import compliance
from pynetappfoundry.cli.commands.data.query import query


@click.group()
def data() -> None:
    """Query and check cluster data.

    Commands that read cluster data from the local cache. 'query' and
    'check' also take --live to fetch from the clusters instead.

    Use 'nf data query' to read specific fields.
    Use 'nf data check' to filter and project model data.
    Use 'nf data compliance' to run compliance rules.
    """
    pass


data.add_command(check)
data.add_command(compliance)
data.add_command(query)
