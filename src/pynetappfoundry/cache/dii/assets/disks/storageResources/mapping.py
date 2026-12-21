"""DiiAssetsDisksStorageresource type mapping."""

from __future__ import annotations

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.cache.field_mapping import FieldMapping, TypeMapping
from pynetappfoundry.models.dii.assets.disks.storageResources.model import (
    DiiAssetsDisksStorageresource,
)

DIIASSETSDISKSSTORAGERESOURCE_MAPPING = TypeMapping(
    name="DiiAssetsDisksStorageresource",
    model_class=DiiAssetsDisksStorageresource,
    api_endpoint="/assets/disks/{id}/storageResources",
    api_type="dii",
    records_path="",
    fields=(
        FieldMapping(
            cache_attr="dataStores",
            default=[],
        ),
        FieldMapping(
            cache_attr="performance",
            default={},
        ),
        FieldMapping(
            cache_attr="storagePools",
            default=[],
        ),
        FieldMapping(
            cache_attr="simpleName",
        ),
        FieldMapping(
            cache_attr="name",
        ),
        FieldMapping(
            cache_attr="computeResources",
            default=[],
        ),
        FieldMapping(
            cache_attr="isThinProvisioned",
            default=False,
        ),
        FieldMapping(
            cache_attr="id",
            default=0,
        ),
        FieldMapping(
            cache_attr="storage",
            default={},
        ),
        FieldMapping(
            cache_attr="capacity",
            default={},
        ),
        FieldMapping(
            cache_attr="resourceType",
        ),
        FieldMapping(
            cache_attr="applications",
            default=[],
        ),
    ),
)

model_registry.register_mapping(
    "DiiAssetsDisksStorageresource", DIIASSETSDISKSSTORAGERESOURCE_MAPPING
)
