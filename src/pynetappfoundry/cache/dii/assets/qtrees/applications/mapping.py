"""DiiAssetsQtreesApplication type mapping."""

from __future__ import annotations

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.cache.field_mapping import FieldMapping, TypeMapping
from pynetappfoundry.models.dii.assets.qtrees.applications.model import DiiAssetsQtreesApplication

DIIASSETSQTREESAPPLICATION_MAPPING = TypeMapping(
    name="DiiAssetsQtreesApplication",
    model_class=DiiAssetsQtreesApplication,
    api_endpoint="/assets/qtrees/{id}/applications",
    api_type="dii",
    records_path="",
    fields=(
        FieldMapping(
            cache_attr="shares",
            default=[],
        ),
        FieldMapping(
            cache_attr="performance",
            default={},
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
            cache_attr="computeResources",
            default=[],
        ),
        FieldMapping(
            cache_attr="id",
            default=0,
        ),
        FieldMapping(
            cache_attr="priority",
        ),
        FieldMapping(
            cache_attr="ignoreShareViolations",
            default=False,
        ),
        FieldMapping(
            cache_attr="qtrees",
            default=[],
        ),
    ),
)

model_registry.register_mapping("DiiAssetsQtreesApplication", DIIASSETSQTREESAPPLICATION_MAPPING)
