"""DiiAssetsStoragesStoragenode type mapping."""

from __future__ import annotations

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.cache.field_mapping import FieldMapping, TypeMapping
from pynetappfoundry.models.dii.assets.storages.storageNodes.model import (
    DiiAssetsStoragesStoragenode,
)

DIIASSETSSTORAGESSTORAGENODE_MAPPING = TypeMapping(
    name="DiiAssetsStoragesStoragenode",
    model_class=DiiAssetsStoragesStoragenode,
    api_endpoint="/assets/storages/{id}/storageNodes",
    api_type="dii",
    records_path="",
    parent_mapping="DiiAssetsStorage",
    parent_id_field="id",
    fields=(
        FieldMapping(
            cache_attr="cache",
            default={},
        ),
        FieldMapping(
            cache_attr="internalVolumes",
            default=[],
        ),
        FieldMapping(
            cache_attr="serialNumber",
        ),
        FieldMapping(
            cache_attr="memory",
            default={},
        ),
        FieldMapping(
            cache_attr="volumes",
            default=[],
        ),
        FieldMapping(
            cache_attr="annotations",
            default=[],
        ),
        FieldMapping(
            cache_attr="nodeVersion",
        ),
        FieldMapping(
            cache_attr="storage",
            default={},
        ),
        FieldMapping(
            cache_attr="monitoring",
            default={},
        ),
        FieldMapping(
            cache_attr="ports",
            default=[],
        ),
        FieldMapping(
            cache_attr="uuid",
        ),
        FieldMapping(
            cache_attr="performance",
            default={},
        ),
        FieldMapping(
            cache_attr="numberOfProcessors",
            default=0,
        ),
        FieldMapping(
            cache_attr="risks",
            default=[],
        ),
        FieldMapping(
            cache_attr="partner",
            default={},
        ),
        FieldMapping(
            cache_attr="datasources",
            default=[],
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
            cache_attr="model_",
            api_path="model",
        ),
        FieldMapping(
            cache_attr="id",
            default=0,
        ),
        FieldMapping(
            cache_attr="state",
        ),
    ),
)

model_registry.register_mapping(
    "DiiAssetsStoragesStoragenode", DIIASSETSSTORAGESSTORAGENODE_MAPPING
)
