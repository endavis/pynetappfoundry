"""Diff computation for cluster metadata changes.

Computes differences between two CachedClusterMetadata snapshots
for change history tracking.

Tracked fields are derived dynamically from each model's ``model_fields``,
so new fields added to cache models are automatically tracked without
manual updates to this module.

Entity configurations are built dynamically by introspecting
``CachedClusterMetadata`` model fields and looking up ``TypeMapping``
entries in the model registry.  A small overrides dict handles
models whose key/display fields don't follow the convention
(``uuid`` if present, else ``name``).
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, get_args, get_origin

from pydantic import BaseModel

from pynetappfoundry.cache._base import CacheModel
from pynetappfoundry.cache.completeness import Completeness
from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
from pynetappfoundry.models.ontap.cluster.licensing.licenses.model import (
    OntapLicensePackageResponse,
)
from pynetappfoundry.models.ontap.cluster.model import OntapCluster
from pynetappfoundry.models.ontap.cluster.traits.model import ClusterTraits
from pynetappfoundry.models.ontap.name_services.dns.model import OntapDns
from pynetappfoundry.models.ontap.private.cli.vserver.services.web.model import (
    OntapSvmWebService,
)
from pynetappfoundry.models.ontap.protocols.cifs.services.model import OntapCifsService
from pynetappfoundry.models.ontap.protocols.cifs.shares.model import OntapCifsShare
from pynetappfoundry.models.ontap.protocols.nfs.export_policies.model import OntapExportPolicy
from pynetappfoundry.models.ontap.protocols.nfs.services.model import OntapNfsService
from pynetappfoundry.models.ontap.snapmirror.relationships.model import (
    OntapSnapmirrorRelationship,
)
from pynetappfoundry.models.ontap.storage.qtrees.model import OntapQtree
from pynetappfoundry.utils.dict_path import get_dotted_attr

if TYPE_CHECKING:
    from pynetappfoundry.cache._metadata import CachedClusterMetadata

logger = logging.getLogger(__name__)


class ChangeEntry(BaseModel):
    """A single change entry in the diff summary.

    Attributes:
        category: The metadata category (e.g., 'nodes', 'storage.aggregates').
        change_type: Type of change ('added', 'removed', 'modified', or
            'unconfirmed': a removal or addition that one side's incomplete
            collection may explain, with the original type under ``was``).
        entity: The entity identifier (e.g., node name, aggregate name).
        field: For modifications, the field that changed.
        old_value: For modifications, the old value.
        new_value: For modifications, the new value.
    """

    category: str
    change_type: str  # 'added', 'removed', 'modified'
    entity: str
    field: str | None = None
    old_value: Any = None
    new_value: Any = None


def _is_unconfirmed(metadata: CachedClusterMetadata, category: str) -> bool:
    """True when *metadata* holds *category* incompletely, so a diff against it proves nothing.

    That is an INCOMPLETE status whose rows were not carried over from an
    earlier refresh. A category with no status (UNKNOWN: a snapshot written
    before completeness was recorded) keeps the plain change types.
    """
    for status in metadata.collection_status:
        if status.metadata_path == category:
            return status.completeness is Completeness.INCOMPLETE and not status.rows_kept
    return False


def _unconfirmed(change: dict[str, Any]) -> dict[str, Any]:
    """Return *change* retyped ``unconfirmed``, remembering its type under ``was``."""
    return {**change, "type": "unconfirmed", "was": change["type"]}


def _is_populated(value: Any) -> bool:
    """Check whether a value is meaningfully populated.

    Pydantic sub-models with all-default/empty fields are considered
    *not* populated, so they behave like ``""`` or ``0`` when deciding
    whether a parent record should be treated as "present".
    """
    if isinstance(value, BaseModel):
        return any(_is_populated(getattr(value, f)) for f in type(value).model_fields)
    return bool(value)


@dataclass(frozen=True, slots=True)
class EntityConfig:
    """Configuration for diffing a category of entities.

    Attributes:
        key_field: Field used to identify entities (usually 'uuid' or 'name');
            may be a dotted path such as ``svm.name``.
        also_key_on: Further fields that, together with ``key_field``, form a
            composite key. Use it when ``key_field`` alone repeats, for example
            a share name repeats on every SVM.
        fallback_key_fields: Fields tried, as a composite key, when every key
            field is blank on an entity (for example a ``uuid`` that defaulted
            to ``""``). Entities with no usable key at all are matched on their
            full content instead, so they never collapse into one key.
        model_class: The Pydantic model class. Tracked fields are derived from
            model_class.model_fields at runtime, excluding key_field.
        display_field: Field or format string for human-readable entity names
            in change output. If it contains '{', it is treated as a format
            template (e.g., '{source_path}->{destination_path}'); otherwise
            it is a plain attribute name.
    """

    key_field: str
    model_class: type[CacheModel]
    display_field: str
    also_key_on: tuple[str, ...] = ()
    fallback_key_fields: tuple[str, ...] = ()

    @property
    def key_fields(self) -> tuple[str, ...]:
        """All fields of the composite key, ``key_field`` first."""
        return (self.key_field, *self.also_key_on)


def _get_tracked_fields(config: EntityConfig) -> list[str]:
    """Derive tracked fields from model_class.model_fields, excluding key fields.

    Args:
        config: Entity configuration.

    Returns:
        List of field names to compare for modifications.
    """
    return [f for f in config.model_class.model_fields if f not in config.key_fields]


def _flatten_model_attrs(entity: Any, prefix: str = "") -> dict[str, Any]:
    """Build a flat dict of model attributes including dotted nested paths.

    For a model with ``source.path``, the returned dict contains both
    ``"source": <OntapSource(...)>`` and ``"source.path": "svm1:vol1"``.
    """
    result: dict[str, Any] = {}
    model_cls = type(entity)
    if not hasattr(model_cls, "model_fields"):
        return result
    for field_name in model_cls.model_fields:
        value = getattr(entity, field_name, "")
        key = f"{prefix}{field_name}" if prefix else field_name
        result[key] = value
        # Recurse into nested Pydantic models (not lists/dicts)
        if hasattr(type(value), "model_fields"):
            nested = _flatten_model_attrs(value, prefix=f"{key}.")
            result.update(nested)
    return result


def _get_display_name(entity: Any, display_field: str) -> str:
    """Get a human-readable display name for an entity.

    If *display_field* contains ``{``, it is treated as a format template
    where placeholders are resolved from entity attributes.  Otherwise it
    is a simple attribute name lookup.

    Args:
        entity: The model instance.
        display_field: Attribute name or format string.

    Returns:
        Display name string, or ``str(entity)`` as fallback.
    """
    if "{" in display_field:
        try:
            fmt_dict = _flatten_model_attrs(entity)
            return display_field.format(**fmt_dict)
        except (KeyError, AttributeError):
            return str(entity)
    value = getattr(entity, display_field, None)
    if value is None or value == "":
        return str(entity)
    return str(value)


# ---------------------------------------------------------------------------
# Dynamic entity config builder
# ---------------------------------------------------------------------------

# Overrides for models whose key/display fields don't follow the convention
# (convention: key_field="uuid" if present, else "name"; display_field="name").
# key: model class, value: (key_field, display_field, also_key_on).
#
# Every cached model's key and why it is unique per cluster (ONTAP spec):
#   uuid-keyed (the object's own uuid): nodes, ip_interfaces,
#     ethernet_broadcast_domains, ip_subnets, aggregates, svms, cloud_targets,
#     volumes, snapshot_policies, schedules, luns, igroups, qos_policies,
#     flexcaches, snapmirror_destinations, cluster_peers, svm_peers, s3_buckets,
#     and dns (the DNS object's uuid, one per SVM).
#   cloud: ``node`` (one metadata record per node).
#   license_packages: ``name`` (the license package name is the REST path key).
#   nfs_export_policies: ``id`` (the REST path key, cluster-wide).
#   nfs_services, cifs_services: ``svm.name`` (one service per SVM).
#   svm_web_services: ``service_key`` (``vserver/name``; name alone repeats).
#   cifs_shares: ``svm.name`` + ``name`` (a share name repeats across SVMs).
#   qtrees: ``svm.name`` + ``volume.name`` + ``name`` (a qtree name repeats
#     across volumes; the root qtree of every volume has the name "").
_DIFF_OVERRIDES: dict[type[CacheModel], tuple[str, str, tuple[str, ...]]] = {
    CloudMetadata: ("node", "node", ()),
    OntapDns: ("uuid", "{svm.uuid}", ()),
    OntapQtree: ("svm.name", "{svm.name}/{volume.name}/{name}", ("volume.name", "name")),
    OntapExportPolicy: ("id", "{svm.name}/{name}", ()),
    OntapCifsShare: ("svm.name", "{svm.name}/{name}", ("name",)),
    OntapNfsService: ("svm.name", "{svm.name}", ()),
    OntapCifsService: ("svm.name", "{svm.name}", ()),
    OntapSnapmirrorRelationship: ("uuid", "{source.path}->{destination.path}", ()),
    OntapLicensePackageResponse: ("name", "name", ()),
    # name repeats on every SVM (sysmgr, saml, ...); service_key is vserver/name.
    OntapSvmWebService: ("service_key", "{vserver}/{name}", ()),
}

# Blank-key fallbacks, tried when a model's key fields are all blank on an
# entity. Only models whose own key is not already a name.
_DIFF_FALLBACKS: dict[type[CacheModel], tuple[str, ...]] = {
    OntapDns: ("svm.uuid",),
    OntapSvmWebService: ("vserver", "name"),
    OntapExportPolicy: ("svm.name", "name"),
}

# Singleton fields on CachedClusterMetadata that are diffed separately
# by _diff_cluster_info() and _diff_mediator_info().
_SINGLETON_FIELDS = frozenset({"cluster", "cluster_traits", "mediator"})

# Metadata-only fields on CachedClusterMetadata (not diffable entities).
_METADATA_FIELDS = frozenset({"cluster_name", "cached_at", "cache_version", "collection_status"})


def _build_entity_configs() -> dict[str, EntityConfig]:
    """Build entity configs by introspecting CachedClusterMetadata.

    Walks the model fields of ``CachedClusterMetadata`` recursively to
    discover all ``list[CacheModel]`` fields and their category paths.
    For each discovered model, looks up a matching ``TypeMapping`` in the
    model registry to confirm it is a diffable entity, then applies
    convention-based defaults or overrides for key/display fields.

    Returns:
        Mapping of category path to EntityConfig.
    """
    from pynetappfoundry.cache._metadata import CachedClusterMetadata
    from pynetappfoundry.cache._registry import model_registry

    # Build a set of model classes that have TypeMappings registered
    mapped_classes: set[type[BaseModel]] = {
        mapping.model_class for mapping in model_registry.mappings.values()
    }

    configs: dict[str, EntityConfig] = {}

    def _walk(model_cls: type[BaseModel], prefix: str) -> None:
        for field_name, field_info in model_cls.model_fields.items():
            path = f"{prefix}.{field_name}" if prefix else field_name

            # Skip metadata and singleton fields at the top level
            if not prefix and field_name in (_METADATA_FIELDS | _SINGLETON_FIELDS):
                continue

            annotation = field_info.annotation
            origin = get_origin(annotation)
            args = get_args(annotation)

            if origin is list and args:
                inner = args[0]
                if not (isinstance(inner, type) and issubclass(inner, CacheModel)):
                    continue  # list[str] or other non-model list
                if inner not in mapped_classes:
                    continue  # no TypeMapping → not a diffable entity

                # Determine key_field and display_field
                also_key_on: tuple[str, ...] = ()
                if inner in _DIFF_OVERRIDES:
                    key_field, display_field, also_key_on = _DIFF_OVERRIDES[inner]
                elif "uuid" in inner.model_fields:
                    key_field = "uuid"
                    display_field = "name"
                elif "name" in inner.model_fields:
                    key_field = "name"
                    display_field = "name"
                else:
                    continue  # no suitable identity key

                fallback = _DIFF_FALLBACKS.get(inner)
                if fallback is None and key_field == "uuid" and "name" in inner.model_fields:
                    # uuid defaults to "": fall back to name, scoped by SVM when
                    # the model has one.
                    fallback = ("svm.name", "name") if "svm" in inner.model_fields else ("name",)

                configs[path] = EntityConfig(
                    key_field=key_field,
                    model_class=inner,
                    display_field=display_field,
                    also_key_on=also_key_on,
                    fallback_key_fields=fallback or (),
                )

            elif isinstance(annotation, type) and issubclass(annotation, BaseModel):
                # Container model (e.g., StorageInfo, NetworkInfo) — recurse
                _walk(annotation, path)

    _walk(CachedClusterMetadata, "")
    return configs


# Lazy singleton — built on first access.
_entity_configs: dict[str, EntityConfig] | None = None


def _get_entity_configs() -> dict[str, EntityConfig]:
    """Return the entity configs dict, building it on first access.

    Returns:
        Mapping of category path to EntityConfig.
    """
    global _entity_configs
    if _entity_configs is None:
        _entity_configs = _build_entity_configs()
    return _entity_configs


def compute_diff(
    before: CachedClusterMetadata | None,
    after: CachedClusterMetadata,
) -> list[dict[str, Any]]:
    """Compute differences between two metadata snapshots.

    Args:
        before: Previous metadata snapshot (None for initial capture).
        after: New metadata snapshot.

    Returns:
        List of change dictionaries with keys:
        - category: The category path (e.g., 'nodes', 'storage.aggregates')
        - type: 'added', 'removed', 'modified', or 'unconfirmed' (a removal,
          addition or mediator change that an incomplete collection on one
          side may explain; ``was`` holds the original type)
        - entity: The entity display name
        - field: (for modified) Which field changed
        - old: (for modified) The old value
        - new: (for modified) The new value
    """
    changes: list[dict[str, Any]] = []

    # Handle initial capture (no before)
    if before is None:
        # Record all entities as "added"
        for category, config in _get_entity_configs().items():
            entities = _get_entities(after, category)
            for entity in entities:
                display = _get_display_name(entity, config.display_field)
                changes.append(
                    {
                        "category": category,
                        "type": "added",
                        "entity": display,
                    }
                )
        # Also check singleton categories
        changes.extend(_diff_cluster_info(None, after))
        changes.extend(_diff_mediator_info(None, after))
        return changes

    # Compare each category
    for category, config in _get_entity_configs().items():
        before_entities = _get_entities(before, category)
        after_entities = _get_entities(after, category)
        changes.extend(
            _diff_entity_list(
                category=category,
                before_list=before_entities,
                after_list=after_entities,
                config=config,
                before_incomplete=_is_unconfirmed(before, category),
                after_incomplete=_is_unconfirmed(after, category),
            )
        )

    # Compare singleton categories
    changes.extend(_diff_cluster_info(before, after))
    changes.extend(_diff_mediator_info(before, after))

    return changes


def _get_entities(metadata: CachedClusterMetadata, category: str) -> list[Any]:
    """Get the entity list for a given category path.

    Args:
        metadata: The metadata object.
        category: Dot-separated category path (e.g., 'storage.aggregates').

    Returns:
        List of entities for that category.
    """
    obj = get_dotted_attr(metadata, category)

    if obj is None:
        return []
    if isinstance(obj, list):
        return obj
    return [obj]


def _is_blank(value: Any) -> bool:
    """Return True for a value that cannot identify an entity (None or "")."""
    return value is None or value == ""


def _composite_key(entity: Any, fields: tuple[str, ...]) -> tuple[Any, ...] | None:
    """Resolve *fields* on *entity* into a key tuple.

    Returns None when *fields* is empty or every component is blank, so a
    record with a defaulted ``uuid`` never becomes the key ``("",)``.
    ``0`` is a usable component.
    """
    if not fields:
        return None
    values = tuple(get_dotted_attr(entity, f) for f in fields)
    if all(_is_blank(v) for v in values):
        return None
    return values


def _entity_key(entity: Any, config: EntityConfig) -> tuple[Any, ...]:
    """Return the identity key of *entity*.

    Tries the config's key fields, then its fallback fields, then the entity's
    full content, so entities without an identity never share a key.
    """
    key = _composite_key(entity, config.key_fields)
    if key is not None:
        return ("key", *key)
    key = _composite_key(entity, config.fallback_key_fields)
    if key is not None:
        return ("fallback", *key)
    dump = entity.model_dump_json() if hasattr(entity, "model_dump_json") else repr(entity)
    return ("content", dump)


def _build_key_map(
    category: str,
    entities: list[Any],
    config: EntityConfig,
    side: str,
) -> dict[tuple[Any, ...], Any]:
    """Map identity key to entity, tolerating blank and duplicate keys.

    A duplicate key is logged as a warning and never raises. The nth entity
    with the same key gets the occurrence index ``n`` appended to its key, so
    surplus entities still show up as added or removed instead of being
    overwritten.
    """
    result: dict[tuple[Any, ...], Any] = {}
    seen: Counter[tuple[Any, ...]] = Counter()
    unkeyed = 0
    for entity in entities:
        base = _entity_key(entity, config)
        if base[0] != "key":
            unkeyed += 1
        occurrence = seen[base]
        seen[base] += 1
        result[(*base, occurrence)] = entity

    duplicates = {k: n for k, n in seen.items() if n > 1}
    if duplicates:
        examples = ", ".join(
            f"{_get_display_name(result[(*k, 0)], config.display_field)!r} x{n}"
            for k, n in list(duplicates.items())[:5]
        )
        logger.warning(
            "cache diff: %s (%s snapshot) has %d key(s) shared by several entities "
            "(key fields %s): %s. Entities are matched in order; check the diff key.",
            category,
            side,
            len(duplicates),
            ", ".join(config.key_fields),
            examples,
        )
    if unkeyed:
        logger.warning(
            "cache diff: %s (%s snapshot) has %d entit%s with no value in the key "
            "fields (%s); matched by fallback fields or full content.",
            category,
            side,
            unkeyed,
            "y" if unkeyed == 1 else "ies",
            ", ".join(config.key_fields),
        )
    return result


def _diff_entity_list(
    category: str,
    before_list: list[Any],
    after_list: list[Any],
    config: EntityConfig,
    *,
    before_incomplete: bool = False,
    after_incomplete: bool = False,
) -> list[dict[str, Any]]:
    """Diff two lists of entities.

    Args:
        category: Category name for the change entries.
        before_list: Entities from before snapshot.
        after_list: Entities from after snapshot.
        config: EntityConfig with key_field, model_class, and display_field.
        before_incomplete: The before side was collected incompletely, so an
            added entity is ``unconfirmed``.
        after_incomplete: The after side was collected incompletely, so a
            removed entity is ``unconfirmed``.

    Returns:
        List of change dictionaries.
    """
    changes: list[dict[str, Any]] = []
    tracked_fields = _get_tracked_fields(config)

    before_map = _build_key_map(category, before_list, config, "before")
    after_map = _build_key_map(category, after_list, config, "after")

    # Find removed entities; unconfirmed when the after side may be short.
    for key in before_map:
        if key not in after_map:
            change = {
                "category": category,
                "type": "removed",
                "entity": _get_display_name(before_map[key], config.display_field),
            }
            changes.append(_unconfirmed(change) if after_incomplete else change)

    # Find added entities; unconfirmed when the before side may have been short.
    for key in after_map:
        if key not in before_map:
            change = {
                "category": category,
                "type": "added",
                "entity": _get_display_name(after_map[key], config.display_field),
            }
            changes.append(_unconfirmed(change) if before_incomplete else change)

    # Find modified entities
    for key in before_map:
        if key in after_map:
            before_entity = before_map[key]
            after_entity = after_map[key]

            for field in tracked_fields:
                old_val = getattr(before_entity, field, None)
                new_val = getattr(after_entity, field, None)

                if old_val != new_val:
                    changes.append(
                        {
                            "category": category,
                            "type": "modified",
                            "entity": _get_display_name(after_entity, config.display_field),
                            "field": field,
                            "old": old_val,
                            "new": new_val,
                        }
                    )

    return changes


def _diff_cluster_info(
    before: CachedClusterMetadata | None,
    after: CachedClusterMetadata,
) -> list[dict[str, Any]]:
    """Diff cluster info (singleton).

    Tracked fields are derived dynamically from ``OntapCluster.model_fields``
    (on ``cluster``) and ``ClusterTraits.model_fields`` (on ``cluster_traits``).
    Both report under category ``"cluster"`` so history keeps the field names
    ``is_ha`` and ``is_cloud``.

    Args:
        before: Previous snapshot (None for initial).
        after: New snapshot.

    Returns:
        List of change dictionaries.
    """
    changes: list[dict[str, Any]] = []
    category = "cluster"
    entity = after.cluster.name or "cluster"

    if before is None:
        # Initial capture - just record existence
        if after.cluster.name:
            changes.append({"category": category, "type": "added", "entity": entity})
        return changes

    sources: tuple[tuple[BaseModel, BaseModel, type[BaseModel]], ...] = (
        (before.cluster, after.cluster, OntapCluster),
        (before.cluster_traits, after.cluster_traits, ClusterTraits),
    )
    for before_obj, after_obj, model_cls in sources:
        for field in model_cls.model_fields:
            old_val = getattr(before_obj, field, None)
            new_val = getattr(after_obj, field, None)

            if old_val != new_val:
                changes.append(
                    {
                        "category": category,
                        "type": "modified",
                        "entity": entity,
                        "field": field,
                        "old": old_val,
                        "new": new_val,
                    }
                )

    return changes


def _diff_mediator_info(
    before: CachedClusterMetadata | None,
    after: CachedClusterMetadata,
) -> list[dict[str, Any]]:
    """Diff mediator info (singleton).

    Tracked fields are derived dynamically from OntapMediatorResponse.model_fields.

    Args:
        before: Previous snapshot (None for initial).
        after: New snapshot.

    Returns:
        List of change dictionaries.
    """
    from pynetappfoundry.models.ontap.cluster.mediators.model import OntapMediatorResponse

    changes: list[dict[str, Any]] = []
    category = "mediator"
    tracked_fields = list(OntapMediatorResponse.model_fields)

    if before is None:
        # Initial capture - record mediator if any field is populated.
        # Nested sub-models are considered populated only when they contain
        # at least one truthy leaf value.
        mediator = after.mediator
        if any(_is_populated(getattr(mediator, f)) for f in tracked_fields):
            changes.append(
                {
                    "category": category,
                    "type": "added",
                    "entity": "mediator_config",
                }
            )
        return changes

    before_mediator = before.mediator
    after_mediator = after.mediator
    unconfirmed = _is_unconfirmed(before, category) or _is_unconfirmed(after, category)

    for field in tracked_fields:
        old_val = getattr(before_mediator, field, None)
        new_val = getattr(after_mediator, field, None)

        if old_val != new_val:
            change = {
                "category": category,
                "type": "modified",
                "entity": "mediator_config",
                "field": field,
                "old": old_val,
                "new": new_val,
            }
            changes.append(_unconfirmed(change) if unconfirmed else change)

    return changes


def format_diff_summary(changes: list[dict[str, object]]) -> str:
    """Format a diff summary for display.

    Args:
        changes: List of change dictionaries from compute_diff.

    Returns:
        Human-readable summary string.
    """
    if not changes:
        return "No changes detected."

    lines: list[str] = []
    added = [c for c in changes if c["type"] == "added"]
    removed = [c for c in changes if c["type"] == "removed"]
    modified = [c for c in changes if c["type"] == "modified"]
    unconfirmed = [c for c in changes if c["type"] == "unconfirmed"]

    if added:
        lines.append(f"Added ({len(added)}):")
        for change in added:
            lines.append(f"  + {change['category']}: {change['entity']}")

    if removed:
        lines.append(f"Removed ({len(removed)}):")
        for change in removed:
            lines.append(f"  - {change['category']}: {change['entity']}")

    if modified:
        lines.append(f"Modified ({len(modified)}):")
        for change in modified:
            field = change.get("field", "")
            old = change.get("old", "")
            new = change.get("new", "")
            lines.append(f"  ~ {change['category']}: {change['entity']}.{field}: {old} -> {new}")

    if unconfirmed:
        lines.append(f"Unconfirmed ({len(unconfirmed)}):")
        for change in unconfirmed:
            lines.append(
                f"  ? {change['category']}: {change['entity']} "
                f"(was {change.get('was', 'changed')}; collection incomplete)"
            )

    return "\n".join(lines)
