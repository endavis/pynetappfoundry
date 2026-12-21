"""DiiAssetsDatastoresVmdk type mapping."""

from __future__ import annotations

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.cache.field_mapping import FieldMapping, TypeMapping
from pynetappfoundry.models.dii.assets.dataStores.vmdks.model import DiiAssetsDatastoresVmdk

DIIASSETSDATASTORESVMDK_MAPPING = TypeMapping(
    name="DiiAssetsDatastoresVmdk",
    model_class=DiiAssetsDatastoresVmdk,
    api_endpoint="/assets/dataStores/{id}/vmdks",
    api_type="dii",
    records_path="",
    parent_mapping="DiiAssetsDatastore",
    parent_id_field="id",
    fields=(
        FieldMapping(
            cache_attr="virtualMachine",
            default={},
        ),
        FieldMapping(
            cache_attr="performance",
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
            cache_attr="storageResources",
            default=[],
        ),
        FieldMapping(
            cache_attr="dataStore",
            default={},
        ),
        FieldMapping(
            cache_attr="annotations",
            default=[],
        ),
        FieldMapping(
            cache_attr="id",
            default=0,
        ),
        FieldMapping(
            cache_attr="isRdm",
            default=False,
        ),
        FieldMapping(
            cache_attr="type_",
            api_path="type",
        ),
        FieldMapping(
            cache_attr="capacity",
            default={},
        ),
    ),
)

model_registry.register_mapping("DiiAssetsDatastoresVmdk", DIIASSETSDATASTORESVMDK_MAPPING)
