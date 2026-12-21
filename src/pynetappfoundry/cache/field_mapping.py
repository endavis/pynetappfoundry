"""Declarative field mapping framework for API data collection.

Provides dataclasses and generic parsers that map API and CLI responses
to cache model objects using declarative field definitions.

Example:
    >>> from pynetappfoundry.cache.field_mapping import FieldMapping, TypeMapping
    >>> mapping = FieldMapping(cache_attr="name", api_path="name", cli_field="volume")
    >>> mapping.cache_attr
    'name'
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from pynetappfoundry.utils.dict_path import PathNotFoundError, get_nested_value, set_nested_value
from pynetappfoundry.utils.path_encoding import encode_path_value

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FieldMapping:
    """Maps a single field between API response, CLI output, and cache model attribute.

    Attributes:
        cache_attr: Model attribute name on the target dataclass.
        api_path: Dot-path for API extraction (e.g. ``"svm.name"``).
        cli_field: Hyphenated CLI field name (e.g. ``"vserver"``).
        default: Default value when the field is missing.
        transform: Custom API extraction function receiving the full record dict.
            Overrides ``api_path`` for *extraction* when set.  ``api_path``
            should still be provided alongside ``transform`` so that
            :meth:`TypeMapping.explicit_fetch_api_fields` can derive the
            correct top-level API field name.
        cli_transform: Custom CLI extraction function receiving the full record dict.
            Overrides ``cli_field`` when set.
        cache_strategy: How this field is collected and stored.
            ``"cache"`` — collected during bulk collection, persisted in DB.
            ``"realtime"`` — fetched on-demand per object, not persisted.
            ``"derived"`` — computed from other fields post-collection, persisted.
        requires_explicit_fetch: Whether this field requires explicit ``?fields=``
            in the API request (ONTAP expensive fields).
        post_collection: Optional callable to compute derived field values
            after all collection phases complete.  Signature:
            ``(model_instance, results_dict) -> model_instance`` where
            *results_dict* is the full cross-collection results dictionary.
        depends_on: Tuple of model classes that a ``post_collection`` hook
            needs pre-fetched into the ``results_dict`` before it runs.
            The generic :func:`pynetappfoundry.cache.fetchers.fetch`
            dispatcher iterates this tuple and, for each dependency
            missing from the shared ``results_cache``, recursively fetches
            the model to populate it (keyed by the dependency's
            ``__name__``).  Default empty tuple means the hook has no
            cross-model dependencies (e.g. intra-record derived fields).
        item_model: Pydantic model class for each element of a list of objects
            found at ``api_path``.  ``parse_api_record`` builds
            ``[item_model(**item) for item in <list>]``; a missing path or an
            explicit ``null`` gives ``[]``.  Mutually exclusive with
            ``transform``.
    """

    cache_attr: str
    api_path: str | None = None
    cli_field: str | None = None
    default: Any = ""
    transform: Callable[[dict[str, Any]], Any] | None = None
    cli_transform: Callable[[dict[str, Any]], Any] | None = None
    cache_strategy: Literal["cache", "realtime", "derived"] = "cache"
    requires_explicit_fetch: bool = False
    post_collection: Callable[[Any, dict[str, Any]], Any] | None = None
    depends_on: tuple[type[BaseModel], ...] = ()
    item_model: type[BaseModel] | None = None

    def __post_init__(self) -> None:
        """Default ``api_path`` to ``cache_attr`` for cache/realtime fields.

        Derived fields (``cache_strategy="derived"``) keep ``api_path=None``
        because they have no API extraction path.  Uses
        ``object.__setattr__`` because the dataclass is frozen.

        Raises:
            ValueError: If both ``transform`` and ``item_model`` are set.
        """
        if self.transform is not None and self.item_model is not None:
            raise ValueError(
                f"FieldMapping '{self.cache_attr}': transform and item_model are mutually exclusive"
            )
        if self.api_path is None and self.cache_strategy in ("cache", "realtime"):
            object.__setattr__(self, "api_path", self.cache_attr)


@dataclass(frozen=True)
class TypeMapping:
    """Declarative mapping definition for an API object type.

    Attributes:
        name: Human-readable type name (e.g. ``"Volume"``).
        model_class: Pydantic model class for the cache object.
        api_endpoint: REST API endpoint including query params.
        cli_command: CLI show command name. Empty string if not applicable.
        fields: Tuple of field mapping definitions.
        id_field: Field used for log identification.
        records_path: Dot-notation path to the records list in the API response
            envelope (e.g. ``"records"`` for ONTAP, ``"_embedded.items"`` for
            other APIs). Default: ``"records"``.
        api_type: Tag identifying which API client/unit registry to use
            (e.g. ``"ontap"``, ``"aiqum"``). Default: ``"ontap"``.
        parent_mapping: Name of the parent TypeMapping for parameterized
            endpoints (e.g. ``"Svm"`` for endpoints like
            ``/svm/svms/{svm.uuid}/...``).
        parent_id_field: Field on the parent model that provides the
            placeholder value (e.g. ``"uuid"``).
        identifier_field: Field (or composite tuple of fields) that uniquely
            identifies a single instance of this model. Used by
            :class:`pynetappfoundry.data.DataSource` to normalize ``get(id=...)``
            calls. Default ``None`` means the model cannot be ``get()``'d by
            identifier; only ``query()`` works. A string declares a single-key
            identifier (e.g. ``"uuid"``); a tuple declares a composite key
            (e.g. ``("svm.name", "name")``).
        response_shape: Shape of the API response for this endpoint.
            ``"envelope"`` (default) means the endpoint returns a
            ``{"records": [...]}`` envelope and uses ``get_all_records`` +
            ``parse_api_response`` (pagination-aware). ``"singleton"`` means
            the endpoint returns a single flat-dict object (e.g.
            ``/cluster``) and uses ``call_endpoint`` (paginate=False) +
            ``parse_api_record``. ``"computed"`` means there is no endpoint at
            all: the model is built empty and filled only by its derived
            fields' ``post_collection`` hooks (see ADR-0024).
        batch_size: Per-mapping override for the backend chunk size.
        parent_id_fields: Parent fields filling each path placeholder in
            order, for endpoints with two or more placeholders. Mutually
            exclusive with ``parent_id_field``.
        required_query_params: Query parameters the endpoint requires and only
            the caller can supply (#1345).
    """

    name: str
    model_class: type[BaseModel]
    api_endpoint: str
    cli_command: str = ""
    fields: tuple[FieldMapping, ...] = ()
    id_field: str = "name"
    records_path: str = "records"
    api_type: str = "ontap"
    parent_mapping: str | None = None
    parent_id_field: str | None = None
    identifier_field: str | tuple[str, ...] | None = None
    response_shape: Literal["envelope", "singleton", "computed"] = "envelope"
    batch_size: int | None = None
    """Per-mapping override for the default chunk size used by
    ``_fetch_live_by_identifiers`` and ``_fetch_live_by_parent``.
    When ``None``, the module-level ``_BATCH_SIZE`` constant in
    ``backends.py`` (100) is used."""
    required_query_params: tuple[str, ...] = ()
    """Query parameters the spec marks ``required`` on the endpoint (#1345).  Nothing
    fills them but the caller, so a live query without them is refused."""
    parent_id_fields: tuple[str, ...] = ()
    """Fields on the parent model that fill the endpoint's path placeholders,
    one per placeholder in order (e.g. ``("svm.uuid", "name")`` for
    ``/x/{svm.uuid}/{group.name}/users``).  Mutually exclusive with
    ``parent_id_field``; the length must equal the placeholder count."""

    def __post_init__(self) -> None:
        """Validate the parent-fill declaration.

        Raises:
            ValueError: If both ``parent_id_field`` and ``parent_id_fields``
                are set, or the number of ``parent_id_fields`` differs from
                the number of path placeholders in ``api_endpoint``, or
                ``parent_id_field`` is set and ``api_endpoint`` does not have
                exactly one placeholder; or if a
                ``computed`` mapping declares an endpoint, a CLI command, a
                parent, no fields, or a field that is not derived with a
                ``post_collection`` hook.
        """
        if self.response_shape == "computed":
            self._validate_computed()
        if self.parent_id_field is not None and not self.parent_id_fields:
            placeholders = self._placeholder_count()
            if placeholders != 1:
                raise ValueError(
                    f"TypeMapping '{self.name}': parent_id_field requires exactly 1 "
                    f"placeholder but api_endpoint has {placeholders} placeholders"
                )
            return
        if not self.parent_id_fields:
            return
        if self.parent_id_field is not None:
            raise ValueError(
                f"TypeMapping '{self.name}': parent_id_field and parent_id_fields "
                "are mutually exclusive"
            )
        placeholders = self._placeholder_count()
        if len(self.parent_id_fields) != placeholders:
            raise ValueError(
                f"TypeMapping '{self.name}': parent_id_fields has "
                f"{len(self.parent_id_fields)} entries but api_endpoint has "
                f"{placeholders} placeholders"
            )

    def _placeholder_count(self) -> int:
        """Count the path placeholders in ``api_endpoint`` (the part before ``?``)."""
        return len(re.findall(r"\{[^}]+\}", self.api_endpoint.split("?", 1)[0]))

    def caller_inputs(self) -> tuple[str, ...]:
        """Return what only the caller can supply for a live query (#1345).

        Path placeholders of a mapping with no ``parent_mapping`` come first, as
        ``{name}``, then the required query parameters.  An empty tuple means the
        mapping can be queried with no input.
        """
        inputs: list[str] = []
        if not self.parent_mapping:
            inputs += [
                "{" + name + "}"
                for name in re.findall(r"\{([^}]+)\}", self.api_endpoint.split("?", 1)[0])
            ]
        inputs += self.required_query_params
        return tuple(inputs)

    @property
    def is_computed(self) -> bool:
        """Whether this mapping has no endpoint and only derived fields."""
        return self.response_shape == "computed"

    def _validate_computed(self) -> None:
        """Validate the rules for ``response_shape="computed"``.

        Raises:
            ValueError: If the mapping breaks any computed-mapping rule.
        """
        if self.api_endpoint or self.cli_command:
            raise ValueError(
                f"TypeMapping '{self.name}': a computed mapping must have an "
                "empty api_endpoint and cli_command"
            )
        if self.parent_mapping or self.parent_id_field or self.parent_id_fields:
            raise ValueError(f"TypeMapping '{self.name}': a computed mapping cannot have a parent")
        if not self.fields:
            raise ValueError(f"TypeMapping '{self.name}': a computed mapping needs fields")
        for field in self.fields:
            if field.cache_strategy != "derived" or field.post_collection is None:
                raise ValueError(
                    f"TypeMapping '{self.name}': computed mapping field "
                    f"'{field.cache_attr}' must be derived with a post_collection hook"
                )

    def effective_parent_id_fields(self) -> tuple[str, ...]:
        """Return the parent fields that fill the placeholders, in order.

        Returns:
            ``parent_id_fields`` if set, else ``(parent_id_field,)`` if set,
            else an empty tuple.
        """
        if self.parent_id_fields:
            return self.parent_id_fields
        if self.parent_id_field is not None:
            return (self.parent_id_field,)
        return ()

    def api_expected_fields(self) -> list[str]:
        """Derive top-level API keys expected in a response record.

        Extracts the first segment of each ``api_path`` (before any dot or
        bracket), deduplicates, and sorts alphabetically.

        Returns:
            Sorted list of unique top-level API field names.
        """
        keys: set[str] = set()
        for field in self.fields:
            if field.api_path is not None:
                first_segment = field.api_path.split(".")[0].split("[")[0]
                keys.add(first_segment)
        return sorted(keys)

    def cli_expected_fields(self) -> list[str]:
        """Derive CLI field names expected in a CLI record.

        Returns:
            Sorted list of unique CLI field names (excludes transform-only fields).
        """
        keys: set[str] = set()
        for field in self.fields:
            if field.cli_field is not None:
                keys.add(field.cli_field)
        return sorted(keys)

    def explicit_fetch_fields(self) -> list[str]:
        """Return field names that require explicit ``?fields=`` in the API request.

        Returns:
            List of ``cache_attr`` values for fields with
            ``requires_explicit_fetch=True``.
        """
        return [f.cache_attr for f in self.fields if f.requires_explicit_fetch]

    def cached_fields(self) -> tuple[FieldMapping, ...]:
        """Return fields with ``cache_strategy="cache"``.

        Returns:
            Tuple of FieldMapping instances that are collected and persisted.
        """
        return tuple(f for f in self.fields if f.cache_strategy == "cache")

    def realtime_fields(self) -> tuple[FieldMapping, ...]:
        """Return fields with ``cache_strategy="realtime"``.

        Returns:
            Tuple of FieldMapping instances fetched on-demand.
        """
        return tuple(f for f in self.fields if f.cache_strategy == "realtime")

    def derived_fields(self) -> tuple[FieldMapping, ...]:
        """Return fields with ``cache_strategy="derived"``.

        Returns:
            Tuple of FieldMapping instances computed post-collection.
        """
        return tuple(f for f in self.fields if f.cache_strategy == "derived")

    def explicit_fetch_api_fields(self) -> list[str]:
        """Return deduplicated, sorted top-level API field names for explicit fetch.

        Considers only fields where ``requires_explicit_fetch=True`` AND
        ``cache_strategy="cache"``.  Extracts the first segment of
        ``api_path`` (before ``.`` or ``[``).  Fields without
        ``api_path`` (e.g. derived fields) are silently excluded.

        Returns:
            Sorted list of unique top-level API field names.
        """
        keys: set[str] = set()
        for field in self.fields:
            if not field.requires_explicit_fetch:
                continue
            if field.cache_strategy != "cache":
                continue
            if field.api_path is not None:
                first_segment = field.api_path.split(".")[0].split("[")[0]
                keys.add(first_segment)
        return sorted(keys)

    def _encode_parent_value(self, value: str) -> str:
        """Return *value* validated and percent-encoded for this mapping's path."""
        return encode_path_value(value, label=f"{self.name}: parent id value")

    def build_parameterized_url(self, parent_id: str | tuple[str, ...]) -> str:
        """Build a parameterized endpoint URL by substituting placeholders.

        A ``str`` replaces the first ``{...}`` path placeholder only.  A tuple
        replaces the placeholders in order and must match their count.  Then
        appends explicit-fetch fields the same way
        :meth:`build_collection_url` does.

        Every value is validated and percent-encoded here, once, with
        :func:`~pynetappfoundry.utils.path_encoding.encode_path_value` (#1324),
        so pass raw values: a value such as ``a/b?c`` stays one path segment.

        Args:
            parent_id: The raw parent identifier value, or one per placeholder.

        Returns:
            Fully resolved endpoint URL.

        Raises:
            ValueError: If a tuple's length differs from the placeholder count,
                or a value is empty, ``.`` or ``..``.
        """
        parts = self.api_endpoint.split("?", 1)
        if isinstance(parent_id, str):
            encoded = self._encode_parent_value(parent_id)
            path = re.sub(r"\{[^}]+\}", lambda _m: encoded, parts[0], count=1)
        else:
            count = len(re.findall(r"\{[^}]+\}", parts[0]))
            if len(parent_id) != count:
                raise ValueError(
                    f"{self.name}: {len(parent_id)} values for {count} placeholders "
                    f"in {self.api_endpoint}"
                )
            values = iter([self._encode_parent_value(v) for v in parent_id])
            path = re.sub(r"\{[^}]+\}", lambda _m: next(values), parts[0])

        if len(parts) == 1:
            return path

        query = parts[1]
        if not query.startswith("fields=*"):
            return f"{path}?{query}"

        expensive = self.explicit_fetch_api_fields()
        if expensive:
            return f"{path}?fields=*,{','.join(expensive)}"
        return f"{path}?fields=*"

    def build_collection_url(self) -> str:
        """Build the collection URL with dynamically appended expensive fields.

        Strips ``{id}`` path placeholders (like :attr:`collection_endpoint`).
        If the endpoint contains ``?fields=*``, appends the top-level API
        field names for fields that require explicit fetch.  Otherwise
        returns the endpoint unchanged (after placeholder stripping).

        Returns:
            Endpoint URL suitable for bulk collection.
        """
        parts = self.api_endpoint.split("?", 1)
        path = re.sub(r"/\{[^}]+\}", "", parts[0])

        if len(parts) == 1:
            return path

        query = parts[1]
        if not query.startswith("fields=*"):
            return f"{path}?{query}"

        expensive = self.explicit_fetch_api_fields()
        if expensive:
            return f"{path}?fields=*,{','.join(expensive)}"
        return f"{path}?fields=*"

    @property
    def collection_endpoint(self) -> str:
        """Bulk-collection endpoint (strips ``{id}`` path placeholders).

        For non-parameterized mappings, returns ``api_endpoint`` unchanged.
        For ``/{id}`` mappings, strips the placeholder to produce a bulk
        listing URL.

        Returns:
            Endpoint URL suitable for bulk collection.
        """
        parts = self.api_endpoint.split("?", 1)
        path = re.sub(r"/\{[^}]+\}", "", parts[0])
        return f"{path}?{parts[1]}" if len(parts) > 1 else path


def _coerce_cli_value(value: str, default: Any) -> Any:
    """Coerce a CLI string value to match the default's type.

    ONTAP CLI conventions handled:
    - ``"-"`` means missing/N/A → returns default
    - ``"%"`` suffix on thresholds → stripped before int conversion
    - ``"true"``/``"false"``/``"on"``/``"off"`` for booleans

    Args:
        value: Raw CLI string value.
        default: Default value whose type guides coercion.

    Returns:
        Coerced value matching the default's type.
    """
    value = value.strip()
    if value in ("-", ""):
        return default
    if isinstance(default, bool):
        return value.lower() in ("true", "yes", "1", "on")
    if isinstance(default, int):
        cleaned = value.rstrip("%")
        try:
            return int(cleaned)
        except (ValueError, TypeError):
            return default
    return value


def _nest_kwargs(flat: dict[str, Any]) -> dict[str, Any]:
    """Convert dot-path keys to nested dicts for Pydantic model construction.

    Transforms ``{"ip.address": "10.0.0.1", "ip.family": "ipv4"}`` into
    ``{"ip": {"address": "10.0.0.1", "family": "ipv4"}}``.

    Keys without dots pass through unchanged.  Sibling paths are merged
    into the same sub-dict.

    Args:
        flat: Dict with dot-path keys.

    Returns:
        Nested dict suitable for ``model_class(**kwargs)``.
    """
    nested: dict[str, Any] = {}
    for key, value in flat.items():
        # A scalar already set along the path is replaced: the more-specific
        # (deeper) path wins.
        set_nested_value(nested, key, value, replace_non_dict=True)
    return nested


def _extract_item_list(
    record: dict[str, Any], api_path: str, item_model: type[BaseModel]
) -> list[BaseModel]:
    """Build a list of ``field.item_model`` instances from ``field.api_path``.

    A missing path or an explicit ``None`` gives an empty list.  Any other
    failure (non-list value, non-dict item, item validation error) propagates.

    Args:
        record: Single API response record dict.
        api_path: Dot-path to the list of objects.
        item_model: Model class built from each item.

    Returns:
        A new list of item model instances.
    """
    try:
        items = get_nested_value(record, api_path)
    except PathNotFoundError:
        return []
    if items is None:
        return []
    return [item_model(**item) for item in items]


def parse_api_record(
    mapping: TypeMapping,
    record: dict[str, Any],
    log_prefix: str,
    *,
    skip_realtime: bool = False,
) -> BaseModel:
    """Parse a single API response record into a model instance.

    For each field: uses ``transform(record)`` if set, then ``item_model``
    (a list of sub-models built from ``api_path``), otherwise extracts
    via ``get_nested_value(record, api_path)``. Falls back to default on
    ``PathNotFoundError``. Transform and item_model exceptions propagate
    (logged as ``TRANSFORM_FAILURE``).

    After extraction, dot-path ``cache_attr`` keys are restructured into
    nested dicts via :func:`_nest_kwargs` so that nested Pydantic models
    can be constructed (e.g. ``{"ip.address": "10.0.0.1"}`` becomes
    ``{"ip": {"address": "10.0.0.1"}}``).

    Args:
        mapping: Type mapping definition.
        record: Single API response record dict.
        log_prefix: Prefix for log messages.
        skip_realtime: If True, skip realtime/derived fields (used by cache
            collector to exclude volatile metrics from storage).

    Returns:
        Populated model instance.
    """
    kwargs: dict[str, Any] = {}
    for field in mapping.fields:
        if skip_realtime and field.cache_strategy != "cache":
            continue  # realtime/derived fields not collected during bulk
        if field.transform is not None:
            try:
                kwargs[field.cache_attr] = field.transform(record)
            except Exception:
                logger.error(
                    "%s TRANSFORM_FAILURE: %s '%s' - transform error for field '%s'",
                    log_prefix,
                    mapping.name,
                    record.get(mapping.id_field, record.get("uuid", "unknown")),
                    field.cache_attr,
                )
                raise
        elif field.item_model is not None and field.api_path is not None:
            try:
                kwargs[field.cache_attr] = _extract_item_list(
                    record, field.api_path, field.item_model
                )
            except Exception:
                logger.error(
                    "%s TRANSFORM_FAILURE: %s '%s' - item_model error for field '%s'",
                    log_prefix,
                    mapping.name,
                    record.get(mapping.id_field, record.get("uuid", "unknown")),
                    field.cache_attr,
                )
                raise
        elif field.api_path is not None:
            try:
                kwargs[field.cache_attr] = get_nested_value(record, field.api_path)
            except PathNotFoundError:
                kwargs[field.cache_attr] = field.default
        else:
            kwargs[field.cache_attr] = field.default

    # Restructure dot-path keys into nested dicts for nested models
    nested_kwargs = _nest_kwargs(kwargs)
    return mapping.model_class(**nested_kwargs)


def parse_cli_record(
    mapping: TypeMapping,
    record: dict[str, Any],
    log_prefix: str,
) -> BaseModel:
    """Parse a single CLI output record into a model instance.

    For each field: uses ``cli_transform(record)`` if set, otherwise looks
    up ``record.get(cli_field)`` with type coercion via ``_coerce_cli_value``.

    Args:
        mapping: Type mapping definition.
        record: Single CLI output record dict.
        log_prefix: Prefix for log messages.

    Returns:
        Populated model instance.
    """
    kwargs: dict[str, Any] = {}
    for field in mapping.fields:
        if field.cli_transform is not None:
            try:
                kwargs[field.cache_attr] = field.cli_transform(record)
            except Exception:
                logger.error(
                    "%s TRANSFORM_FAILURE: %s - cli_transform error for field '%s'",
                    log_prefix,
                    mapping.name,
                    field.cache_attr,
                )
                raise
        elif field.cli_field is not None:
            raw = record.get(field.cli_field)
            if raw is None:
                kwargs[field.cache_attr] = field.default
            elif isinstance(raw, str):
                kwargs[field.cache_attr] = _coerce_cli_value(raw, field.default)
            else:
                kwargs[field.cache_attr] = raw
        else:
            kwargs[field.cache_attr] = field.default
    return mapping.model_class(**kwargs)


def parse_api_response(
    mapping: TypeMapping,
    response: Any,
    log_prefix: str,
    log_missing_fn: Callable[
        [dict[str, Any], list[str], str, str],
        None,
    ],
    *,
    skip_realtime: bool = False,
) -> list[BaseModel]:
    """Parse a full API response into a list of model instances.

    Extracts the records list from the response using ``mapping.records_path``
    (supports dot-notation for nested envelopes), logs missing fields via the
    provided callback, and delegates each record to ``parse_api_record``.

    Args:
        mapping: Type mapping definition.
        response: Full API response dict or None.
        log_prefix: Prefix for log messages.
        log_missing_fn: Callback for logging missing fields.
        skip_realtime: If True, skip realtime/derived fields (passed through
            to ``parse_api_record``).

    Returns:
        List of populated model instances.
    """
    if not response:
        return []

    try:
        records = get_nested_value(response, mapping.records_path)
    except PathNotFoundError:
        records = []
    logger.debug("%s API response: %d %ss", log_prefix, len(records), mapping.name.lower())

    expected = mapping.api_expected_fields()
    results: list[BaseModel] = []
    for record in records:
        record_id = record.get(mapping.id_field, record.get("uuid", "unknown"))
        log_missing_fn(record, expected, mapping.name, record_id)
        results.append(parse_api_record(mapping, record, log_prefix, skip_realtime=skip_realtime))

    return results


def parse_cli_records(
    mapping: TypeMapping,
    records: list[dict[str, Any]],
    log_prefix: str,
    log_missing_fn: Callable[
        [dict[str, Any], list[str], str, str],
        None,
    ],
) -> list[BaseModel]:
    """Parse CLI output records into a list of model instances.

    Args:
        mapping: Type mapping definition.
        records: List of CLI output record dicts.
        log_prefix: Prefix for log messages.
        log_missing_fn: Callback for logging missing fields.

    Returns:
        List of populated model instances.
    """
    if not records:
        return []

    logger.debug("%s CLI response: %d %ss", log_prefix, len(records), mapping.name.lower())

    expected = mapping.cli_expected_fields()
    results: list[BaseModel] = []
    for record in records:
        id_field_mapping = next(
            (f for f in mapping.fields if f.cache_attr == mapping.id_field),
            None,
        )
        cli_id_key: str = mapping.id_field
        if id_field_mapping and id_field_mapping.cli_field:
            cli_id_key = id_field_mapping.cli_field
        record_id = record.get(cli_id_key, "unknown")
        log_missing_fn(record, expected, f"{mapping.name}(CLI)", record_id)
        results.append(parse_cli_record(mapping, record, log_prefix))
    return results
