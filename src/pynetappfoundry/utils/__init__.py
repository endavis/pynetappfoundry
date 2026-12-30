"""Utility modules for common operations."""

lazy from pynetappfoundry.utils.cloud import (
    build_azure_id,
    build_azure_portal_link,
    get_cloud_account_name,
    get_cloud_types,
)
lazy from pynetappfoundry.utils.dict_path import PathNotFoundError, get_nested_value
lazy from pynetappfoundry.utils.email import send_email
lazy from pynetappfoundry.utils.size import (
    SUFFIXES,
    approximate_size,
    approximate_size_specific,
    convert_size,
)
lazy from pynetappfoundry.utils.time import to_epoch_ms

__all__ = [
    "SUFFIXES",
    "PathNotFoundError",
    "approximate_size",
    "approximate_size_specific",
    "build_azure_id",
    "build_azure_portal_link",
    "convert_size",
    "get_cloud_account_name",
    "get_cloud_types",
    "get_nested_value",
    "send_email",
    "to_epoch_ms",
]
