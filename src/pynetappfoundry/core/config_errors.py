"""The configuration error type, shared by the config modules."""

from __future__ import annotations


class ConfigurationError(Exception):
    """Raised when configuration is missing or invalid."""

    pass
