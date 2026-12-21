"""DiiAssetsStoragesShare type mapping."""

from __future__ import annotations

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.cache.field_mapping import FieldMapping, TypeMapping
from pynetappfoundry.models.dii.assets.storages.shares.model import DiiAssetsStoragesShare

DIIASSETSSTORAGESSHARE_MAPPING = TypeMapping(
    name="DiiAssetsStoragesShare",
    model_class=DiiAssetsStoragesShare,
    api_endpoint="/assets/storages/{id}/shares",
    api_type="dii",
    records_path="",
    parent_mapping="DiiAssetsStorage",
    parent_id_field="id",
    fields=(
        FieldMapping(
            cache_attr="qtree",
            default={},
        ),
        FieldMapping(
            cache_attr="description",
        ),
        FieldMapping(
            cache_attr="annotations",
            default=[],
        ),
        FieldMapping(
            cache_attr="storage",
            default={},
        ),
        FieldMapping(
            cache_attr="internalVolume",
            default={},
        ),
        FieldMapping(
            cache_attr="initiators",
            default=[],
        ),
        FieldMapping(
            cache_attr="path",
        ),
        FieldMapping(
            cache_attr="protocol",
        ),
        FieldMapping(
            cache_attr="storageVirtualMachine",
            default={},
        ),
        FieldMapping(
            cache_attr="datasources",
            default=[],
        ),
        FieldMapping(
            cache_attr="simpleName",
        ),
        FieldMapping(
            cache_attr="name",
        ),
        FieldMapping(
            cache_attr="id",
            default=0,
        ),
        FieldMapping(
            cache_attr="storagePool",
            default={},
        ),
        FieldMapping(
            cache_attr="applications",
            default=[],
        ),
    ),
)

model_registry.register_mapping("DiiAssetsStoragesShare", DIIASSETSSTORAGESSHARE_MAPPING)
