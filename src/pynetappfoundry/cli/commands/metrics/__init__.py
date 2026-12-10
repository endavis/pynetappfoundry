"""Metrics commands."""

import click

from pynetappfoundry.cli.commands.metrics.dump_dii import dump


@click.group()
def metrics() -> None:
    """Metrics commands."""
    pass


metrics.add_command(dump)
