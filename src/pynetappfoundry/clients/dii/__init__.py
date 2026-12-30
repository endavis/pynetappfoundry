"""Data Infrastructure Insights (DII) client modules."""

lazy from pynetappfoundry.clients.dii.api import DIIAPIClient, DIIWriteTokenMissingError

__all__ = ["DIIAPIClient", "DIIWriteTokenMissingError"]
