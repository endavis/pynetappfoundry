"""CIFS commands."""

import click

from pynetappfoundry.cli.commands.cifs.sessions import sessions


@click.group()
def cifs() -> None:
    """CIFS / SMB inspection commands."""
    pass


cifs.add_command(sessions)
