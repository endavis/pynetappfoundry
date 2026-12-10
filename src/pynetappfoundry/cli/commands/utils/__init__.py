"""Utility commands."""

import click

from pynetappfoundry.cli.commands.utils.sqlite_to_excel import sqlite_to_excel


@click.group()
def utils() -> None:
    """Utility commands."""
    pass


utils.add_command(sqlite_to_excel)
