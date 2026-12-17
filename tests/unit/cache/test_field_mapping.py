"""Tests for the declarative field mapping framework."""

from __future__ import annotations

from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel, Field

from pynetappfoundry.cache.field_mapping import (
    FieldMapping,
    TypeMapping,
    _coerce_cli_value,
    parse_api_record,
    parse_api_response,
    parse_cli_record,
    parse_cli_records,
)

# ---------------------------------------------------------------------------
# Test model
# ---------------------------------------------------------------------------


class _SampleModel(BaseModel):
    """Minimal model for testing."""

    name: str = ""
    value: int = 0
    flag: bool = False
    items: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# FieldMapping tests
# ---------------------------------------------------------------------------


class TestFieldMapping:
    """Tests for FieldMapping dataclass."""

    def test_frozen(self) -> None:
        """FieldMapping instances are immutable."""
        fm = FieldMapping(cache_attr="name")
        with pytest.raises(AttributeError):
            fm.cache_attr = "other"  # type: ignore[misc]

    def test_defaults(self) -> None:
        """Unset optional fields get correct defaults."""
        fm = FieldMapping(cache_attr="x")
        assert fm.api_path == "x"  # auto-defaulted from cache_attr
        assert fm.cli_field is None
        assert fm.default == ""
        assert fm.transform is None
        assert fm.cli_transform is None
        assert fm.cache_strategy == "cache"
        assert fm.requires_explicit_fetch is False
        assert fm.post_collection is None
        assert fm.depends_on == ()

    def test_type_mapping_response_shape_default(self) -> None:
        """TypeMapping.response_shape defaults to ``"envelope"`` (issue #541)."""
        tm = TypeMapping(
            name="X",
            model_class=_SampleModel,
            api_endpoint="/x",
        )
        assert tm.response_shape == "envelope"

    def test_with_all_fields(self) -> None:
        """All fields can be set."""
        tx = lambda r: r.get("x")  # noqa: E731  # compact lambda stub for the test
        ctx = lambda r: r.get("y")  # noqa: E731  # compact lambda stub for the test
        fm = FieldMapping(
            cache_attr="a",
            api_path="b.c",
            cli_field="d",
            default=42,
            transform=tx,
            cli_transform=ctx,
        )
        assert fm.cache_attr == "a"
        assert fm.api_path == "b.c"
        assert fm.cli_field == "d"
        assert fm.default == 42
        assert fm.transform is tx
        assert fm.cli_transform is ctx


class TestFieldMappingNewFields:
    """Tests for new FieldMapping fields (strategy, fetch, post_collection)."""

    def test_cache_strategy_values(self) -> None:
        """cache_strategy accepts all valid values."""
        for strategy in ("cache", "realtime", "derived"):
            fm = FieldMapping(cache_attr="x", cache_strategy=strategy)
            assert fm.cache_strategy == strategy

    def test_requires_explicit_fetch(self) -> None:
        """requires_explicit_fetch can be set to True."""
        fm = FieldMapping(cache_attr="x", requires_explicit_fetch=True)
        assert fm.requires_explicit_fetch is True

    def test_post_collection_callable(self) -> None:
        """post_collection accepts a callable with (item, results) signature."""
        fn = lambda x, r: x  # noqa: E731  # compact lambda stub for the test
        fm = FieldMapping(cache_attr="x", cache_strategy="derived", post_collection=fn)
        assert fm.post_collection is fn

    def test_depends_on_default_empty_tuple(self) -> None:
        """depends_on defaults to an empty tuple (no cross-model dependency)."""
        fm = FieldMapping(cache_attr="x")
        assert fm.depends_on == ()

    def test_depends_on_accepts_model_classes(self) -> None:
        """depends_on accepts a tuple of BaseModel subclasses."""
        from pydantic import BaseModel

        class DepAlpha(BaseModel):
            pass

        class DepBeta(BaseModel):
            pass

        fm = FieldMapping(
            cache_attr="x",
            cache_strategy="derived",
            depends_on=(DepAlpha, DepBeta),
        )
        assert fm.depends_on == (DepAlpha, DepBeta)


class TestTypeMappingIdentifierField:
    """Tests for TypeMapping.identifier_field."""

    def test_typemapping_identifier_field_default_none(self) -> None:
        """Default identifier_field is None."""
        tm = TypeMapping(
            name="X",
            model_class=_SampleModel,
            api_endpoint="/x",
        )
        assert tm.identifier_field is None

    def test_typemapping_identifier_field_string(self) -> None:
        """A string identifier_field declares a single-key identifier."""
        tm = TypeMapping(
            name="X",
            model_class=_SampleModel,
            api_endpoint="/x",
            identifier_field="uuid",
        )
        assert tm.identifier_field == "uuid"

    def test_typemapping_identifier_field_tuple(self) -> None:
        """A tuple identifier_field declares a composite key."""
        tm = TypeMapping(
            name="X",
            model_class=_SampleModel,
            api_endpoint="/x",
            identifier_field=("svm.name", "name"),
        )
        assert tm.identifier_field == ("svm.name", "name")


# ---------------------------------------------------------------------------
# FieldMapping api_path auto-defaulting tests
# ---------------------------------------------------------------------------


class TestFieldMappingApiPathDefault:
    """Tests for __post_init__ api_path auto-defaulting from cache_attr."""

    def test_cache_strategy_defaults_api_path(self) -> None:
        """cache_strategy='cache' auto-defaults api_path to cache_attr."""
        fm = FieldMapping(cache_attr="ip.address")
        assert fm.api_path == "ip.address"

    def test_explicit_api_path_preserved(self) -> None:
        """Explicit api_path is not overwritten by auto-default."""
        fm = FieldMapping(cache_attr="name", api_path="cluster_name")
        assert fm.api_path == "cluster_name"

    def test_derived_strategy_keeps_none(self) -> None:
        """Derived fields keep api_path=None (no API extraction)."""
        fm = FieldMapping(cache_attr="is_ha", cache_strategy="derived")
        assert fm.api_path is None

    def test_realtime_strategy_defaults_api_path(self) -> None:
        """cache_strategy='realtime' also auto-defaults api_path."""
        fm = FieldMapping(cache_attr="stats", cache_strategy="realtime")
        assert fm.api_path == "stats"

    def test_dataclasses_replace_works(self) -> None:
        """dataclasses.replace() triggers __post_init__ correctly."""
        import dataclasses

        fm = FieldMapping(cache_attr="name", api_path="cluster_name")
        replaced = dataclasses.replace(fm, cache_attr="new_name", api_path=None)
        # After replace, __post_init__ should set api_path to "new_name"
        assert replaced.api_path == "new_name"

    def test_dataclasses_replace_preserves_explicit(self) -> None:
        """dataclasses.replace() preserves explicit api_path."""
        import dataclasses

        fm = FieldMapping(cache_attr="name", api_path="cluster_name")
        replaced = dataclasses.replace(fm, cache_attr="new_name")
        # Explicit api_path="cluster_name" should remain
        assert replaced.api_path == "cluster_name"

    def test_parse_api_record_with_auto_default(self) -> None:
        """parse_api_record works with auto-defaulted api_path."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(
                FieldMapping(cache_attr="name"),  # api_path auto-defaults to "name"
                FieldMapping(cache_attr="value", default=0),
            ),
        )
        record = {"name": "auto_test", "value": 77}
        result = cast(_SampleModel, parse_api_record(tm, record, "[test]"))
        assert result.name == "auto_test"
        assert result.value == 77

    def test_explicit_fetch_api_fields_with_auto_default(self) -> None:
        """explicit_fetch_api_fields works with auto-defaulted api_path."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t?fields=*",
            fields=(
                FieldMapping(cache_attr="name"),
                FieldMapping(
                    cache_attr="value",
                    requires_explicit_fetch=True,
                    default=0,
                ),
            ),
        )
        assert tm.explicit_fetch_api_fields() == ["value"]


# ---------------------------------------------------------------------------
# TypeMapping tests
# ---------------------------------------------------------------------------


class TestTypeMapping:
    """Tests for TypeMapping dataclass."""

    @pytest.fixture
    def sample_mapping(self) -> TypeMapping:
        """TypeMapping with varied field definitions."""
        return TypeMapping(
            name="Sample",
            model_class=_SampleModel,
            api_endpoint="/test?fields=*",
            cli_command="test show",
            fields=(
                FieldMapping(cache_attr="name", api_path="name", cli_field="name"),
                FieldMapping(
                    cache_attr="value",
                    api_path="nested.value",
                    cli_field="val",
                    default=0,
                ),
                FieldMapping(cache_attr="flag", api_path="nested.flag", default=False),
                FieldMapping(
                    cache_attr="items",
                    default=[],
                    transform=lambda r: r.get("items", []),
                    cli_transform=lambda r: r.get("items", "").split(","),
                ),
            ),
        )

    def test_api_expected_fields_deduplication(self, sample_mapping: TypeMapping) -> None:
        """api_expected_fields deduplicates nested paths to top-level keys."""
        expected = sample_mapping.api_expected_fields()
        # "items" now included because api_path auto-defaults from cache_attr
        assert expected == ["items", "name", "nested"]

    def test_api_expected_fields_with_index(self) -> None:
        """Array index paths extract the key before brackets."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            cli_command="t show",
            fields=(FieldMapping(cache_attr="name", api_path="items[0].name"),),
        )
        assert tm.api_expected_fields() == ["items"]

    def test_cli_expected_fields(self, sample_mapping: TypeMapping) -> None:
        """cli_expected_fields returns only fields with cli_field set."""
        expected = sample_mapping.cli_expected_fields()
        assert expected == ["name", "val"]

    def test_id_field_default(self, sample_mapping: TypeMapping) -> None:
        """Default id_field is 'name'."""
        assert sample_mapping.id_field == "name"

    def test_frozen(self, sample_mapping: TypeMapping) -> None:
        """TypeMapping instances are immutable."""
        with pytest.raises(AttributeError):
            sample_mapping.name = "other"  # type: ignore[misc]

    def test_records_path_default(self, sample_mapping: TypeMapping) -> None:
        """Default records_path is 'records'."""
        assert sample_mapping.records_path == "records"

    def test_records_path_custom(self) -> None:
        """records_path can be set to a custom value."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
            records_path="_embedded.items",
        )
        assert tm.records_path == "_embedded.items"

    def test_api_type_default(self, sample_mapping: TypeMapping) -> None:
        """Default api_type is 'ontap'."""
        assert sample_mapping.api_type == "ontap"

    def test_api_type_custom(self) -> None:
        """api_type can be set to other values."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
            api_type="aiqum",
        )
        assert tm.api_type == "aiqum"

    def test_cli_command_default(self) -> None:
        """Default cli_command is empty string."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.cli_command == ""

    def test_cli_command_optional(self) -> None:
        """TypeMapping can be constructed without cli_command."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert isinstance(tm, TypeMapping)
        assert tm.cli_command == ""

    def test_parent_mapping_defaults(self) -> None:
        """parent_mapping and parent_id_field default to None."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.parent_mapping is None
        assert tm.parent_id_field is None

    def test_parent_mapping_set(self) -> None:
        """parent_mapping and parent_id_field can be set."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/svms/{svm.uuid}/t",
            parent_mapping="Svm",
            parent_id_field="uuid",
        )
        assert tm.parent_mapping == "Svm"
        assert tm.parent_id_field == "uuid"

    def test_explicit_fetch_fields(self) -> None:
        """explicit_fetch_fields returns only requires_explicit_fetch=True fields."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(cache_attr="stats", api_path="stats", requires_explicit_fetch=True),
                FieldMapping(cache_attr="metric", api_path="metric", requires_explicit_fetch=True),
            ),
        )
        assert tm.explicit_fetch_fields() == ["stats", "metric"]

    def test_cached_fields(self) -> None:
        """cached_fields returns only cache_strategy='cache' fields."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(
                FieldMapping(cache_attr="name", cache_strategy="cache"),
                FieldMapping(cache_attr="stats", cache_strategy="realtime"),
                FieldMapping(cache_attr="computed", cache_strategy="derived"),
            ),
        )
        cached = tm.cached_fields()
        assert len(cached) == 1
        assert cached[0].cache_attr == "name"

    def test_realtime_fields(self) -> None:
        """realtime_fields returns only cache_strategy='realtime' fields."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(
                FieldMapping(cache_attr="name", cache_strategy="cache"),
                FieldMapping(cache_attr="stats", cache_strategy="realtime"),
            ),
        )
        rt = tm.realtime_fields()
        assert len(rt) == 1
        assert rt[0].cache_attr == "stats"

    def test_derived_fields(self) -> None:
        """derived_fields returns only cache_strategy='derived' fields."""
        fn = lambda x, r: x  # noqa: E731  # compact lambda stub for the test
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(
                FieldMapping(cache_attr="name", cache_strategy="cache"),
                FieldMapping(cache_attr="computed", cache_strategy="derived", post_collection=fn),
            ),
        )
        derived = tm.derived_fields()
        assert len(derived) == 1
        assert derived[0].cache_attr == "computed"
        assert derived[0].post_collection is fn


# ---------------------------------------------------------------------------
# _coerce_cli_value tests
# ---------------------------------------------------------------------------


class TestCoerceCliValue:
    """Tests for CLI value coercion."""

    def test_dash_returns_default(self) -> None:
        """Dash means missing → default."""
        assert _coerce_cli_value("-", 0) == 0
        assert _coerce_cli_value("-", "") == ""
        assert _coerce_cli_value("-", False) is False

    def test_empty_returns_default(self) -> None:
        """Empty string returns default."""
        assert _coerce_cli_value("", 42) == 42

    def test_int_conversion(self) -> None:
        """String integers are converted."""
        assert _coerce_cli_value("123", 0) == 123

    def test_int_with_percent_suffix(self) -> None:
        """Percentage suffix is stripped before int conversion."""
        assert _coerce_cli_value("90%", 0) == 90

    def test_int_invalid_returns_default(self) -> None:
        """Non-numeric string with int default returns default."""
        assert _coerce_cli_value("abc", 0) == 0

    def test_bool_true_variants(self) -> None:
        """Various truthy CLI values are coerced to True."""
        for val in ("true", "True", "yes", "1", "on", "ON"):
            assert _coerce_cli_value(val, False) is True

    def test_bool_false_variants(self) -> None:
        """Various falsy CLI values are coerced to False."""
        for val in ("false", "False", "no", "0", "off"):
            assert _coerce_cli_value(val, False) is False

    def test_bool_precedence_over_int(self) -> None:
        """Bool default takes precedence over int (bool is subclass of int)."""
        assert _coerce_cli_value("1", False) is True
        assert isinstance(_coerce_cli_value("1", False), bool)

    def test_string_passthrough(self) -> None:
        """String defaults pass through unchanged."""
        assert _coerce_cli_value("hello", "") == "hello"

    def test_whitespace_stripped(self) -> None:
        """Leading/trailing whitespace is stripped."""
        assert _coerce_cli_value("  42  ", 0) == 42


# ---------------------------------------------------------------------------
# parse_api_record tests
# ---------------------------------------------------------------------------


class TestParseApiRecord:
    """Tests for parsing a single API record."""

    @pytest.fixture
    def mapping(self) -> TypeMapping:
        """Simple TypeMapping for testing."""
        return TypeMapping(
            name="Test",
            model_class=_SampleModel,
            api_endpoint="/test",
            cli_command="test show",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(cache_attr="value", api_path="nested.value", default=0),
                FieldMapping(cache_attr="flag", api_path="deep.nested.flag", default=False),
            ),
        )

    def test_simple_path(self, mapping: TypeMapping) -> None:
        """Top-level key extraction works."""
        record = {"name": "test1", "nested": {"value": 42}, "deep": {"nested": {"flag": True}}}
        result = cast(_SampleModel, parse_api_record(mapping, record, "[test]"))
        assert result.name == "test1"

    def test_nested_path(self, mapping: TypeMapping) -> None:
        """Dot-path extraction works."""
        record = {"name": "test1", "nested": {"value": 99}, "deep": {"nested": {"flag": True}}}
        result = cast(_SampleModel, parse_api_record(mapping, record, "[test]"))
        assert result.value == 99

    def test_three_level_path(self, mapping: TypeMapping) -> None:
        """Three-level dot-path extraction works."""
        record = {"name": "test1", "nested": {"value": 0}, "deep": {"nested": {"flag": True}}}
        result = cast(_SampleModel, parse_api_record(mapping, record, "[test]"))
        assert result.flag is True

    def test_missing_path_uses_default(self, mapping: TypeMapping) -> None:
        """Missing path falls back to default."""
        record = {"name": "test1"}
        result = cast(_SampleModel, parse_api_record(mapping, record, "[test]"))
        assert result.value == 0
        assert result.flag is False

    def test_transform_overrides_api_path(self) -> None:
        """Transform function takes precedence over api_path."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            cli_command="t",
            fields=(
                FieldMapping(cache_attr="name", api_path="wrong", transform=lambda _: "custom"),
            ),
        )
        result = cast(_SampleModel, parse_api_record(tm, {"wrong": "original"}, "[test]"))
        assert result.name == "custom"

    def test_transform_exception_propagates(self) -> None:
        """Transform exception propagates (not caught) with TRANSFORM_FAILURE log."""

        def bad_transform(_: dict[str, Any]) -> str:
            raise ValueError("boom")

        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            cli_command="t",
            fields=(FieldMapping(cache_attr="name", default="fallback", transform=bad_transform),),
        )
        with pytest.raises(ValueError, match="boom"):
            parse_api_record(tm, {}, "[test]")

    def test_no_api_path_no_transform_uses_default(self) -> None:
        """Field with neither api_path nor transform uses default (derived strategy)."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            cli_command="t",
            fields=(
                FieldMapping(
                    cache_attr="name",
                    default="def",
                    cache_strategy="derived",
                ),
            ),
        )
        result = cast(_SampleModel, parse_api_record(tm, {"name": "ignored"}, "[test]"))
        assert result.name == "def"


# ---------------------------------------------------------------------------
# parse_cli_record tests
# ---------------------------------------------------------------------------


class TestParseCliRecord:
    """Tests for parsing a single CLI record."""

    @pytest.fixture
    def mapping(self) -> TypeMapping:
        """Simple TypeMapping for CLI testing."""
        return TypeMapping(
            name="Test",
            model_class=_SampleModel,
            api_endpoint="/test",
            cli_command="test show",
            fields=(
                FieldMapping(cache_attr="name", cli_field="name"),
                FieldMapping(cache_attr="value", cli_field="val", default=0),
                FieldMapping(cache_attr="flag", cli_field="is-active", default=False),
            ),
        )

    def test_simple_lookup(self, mapping: TypeMapping) -> None:
        """Simple CLI field lookup works."""
        record = {"name": "vol1", "val": "42", "is-active": "true"}
        result = cast(_SampleModel, parse_cli_record(mapping, record, "[test]"))
        assert result.name == "vol1"

    def test_int_coercion(self, mapping: TypeMapping) -> None:
        """CLI string values are coerced to int based on default type."""
        record = {"name": "vol1", "val": "100", "is-active": "false"}
        result = cast(_SampleModel, parse_cli_record(mapping, record, "[test]"))
        assert result.value == 100

    def test_bool_coercion(self, mapping: TypeMapping) -> None:
        """CLI boolean strings are coerced correctly."""
        record = {"name": "vol1", "val": "0", "is-active": "true"}
        result = cast(_SampleModel, parse_cli_record(mapping, record, "[test]"))
        assert result.flag is True

    def test_missing_field_uses_default(self, mapping: TypeMapping) -> None:
        """Missing CLI field returns default."""
        record = {"name": "vol1"}
        result = cast(_SampleModel, parse_cli_record(mapping, record, "[test]"))
        assert result.value == 0
        assert result.flag is False

    def test_cli_transform(self) -> None:
        """cli_transform overrides cli_field lookup."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            cli_command="t",
            fields=(
                FieldMapping(
                    cache_attr="items",
                    default=[],
                    cli_transform=lambda r: r.get("raw", "").split(","),
                ),
            ),
        )
        result = cast(_SampleModel, parse_cli_record(tm, {"raw": "a,b,c"}, "[test]"))
        assert result.items == ["a", "b", "c"]

    def test_cli_transform_exception_propagates(self) -> None:
        """cli_transform exception propagates (not caught) with TRANSFORM_FAILURE log."""

        def bad_cli_transform(_: dict[str, Any]) -> list[str]:
            raise ValueError("boom")

        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            cli_command="t",
            fields=(FieldMapping(cache_attr="items", default=[], cli_transform=bad_cli_transform),),
        )
        with pytest.raises(ValueError, match="boom"):
            parse_cli_record(tm, {}, "[test]")

    def test_non_string_value_passthrough(self) -> None:
        """Non-string CLI values are passed through without coercion."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            cli_command="t",
            fields=(FieldMapping(cache_attr="value", cli_field="val", default=0),),
        )
        result = cast(_SampleModel, parse_cli_record(tm, {"val": 42}, "[test]"))
        assert result.value == 42


# ---------------------------------------------------------------------------
# parse_api_response tests
# ---------------------------------------------------------------------------


class TestParseApiResponse:
    """Tests for parsing a full API response."""

    @pytest.fixture
    def mapping(self) -> TypeMapping:
        """TypeMapping for response-level testing."""
        return TypeMapping(
            name="Test",
            model_class=_SampleModel,
            api_endpoint="/test",
            cli_command="test show",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(cache_attr="value", api_path="value", default=0),
            ),
        )

    def test_none_response_returns_empty(self, mapping: TypeMapping) -> None:
        """None response returns empty list."""
        assert parse_api_response(mapping, None, "[t]", MagicMock()) == []

    def test_empty_records_returns_empty(self, mapping: TypeMapping) -> None:
        """Empty records list returns empty list."""
        result = parse_api_response(mapping, {"records": []}, "[t]", MagicMock())
        assert result == []

    def test_multiple_records(self, mapping: TypeMapping) -> None:
        """Multiple records are parsed individually."""
        response = {
            "records": [
                {"name": "a", "value": 1},
                {"name": "b", "value": 2},
            ]
        }
        results = cast(
            list[_SampleModel], parse_api_response(mapping, response, "[t]", MagicMock())
        )
        assert len(results) == 2
        assert results[0].name == "a"
        assert results[1].name == "b"

    def test_calls_log_missing_fn(self, mapping: TypeMapping) -> None:
        """log_missing_fn is called for each record."""
        mock_log = MagicMock()
        response = {"records": [{"name": "a"}, {"name": "b"}]}
        parse_api_response(mapping, response, "[t]", mock_log)
        assert mock_log.call_count == 2
        # Verify expected fields are passed
        call_args = mock_log.call_args_list[0]
        assert call_args[0][1] == ["name", "value"]  # api_expected_fields()
        assert call_args[0][2] == "Test"  # mapping.name

    def test_custom_records_path(self) -> None:
        """Response with non-'records' key is parsed correctly."""
        tm = TypeMapping(
            name="Test",
            model_class=_SampleModel,
            api_endpoint="/test",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(cache_attr="value", api_path="value", default=0),
            ),
            records_path="hits",
        )
        response = {"hits": [{"name": "x", "value": 10}]}
        results = cast(list[_SampleModel], parse_api_response(tm, response, "[t]", MagicMock()))
        assert len(results) == 1
        assert results[0].name == "x"
        assert results[0].value == 10

    def test_nested_records_path(self) -> None:
        """Dot-notation path like 'data.items' works."""
        tm = TypeMapping(
            name="Test",
            model_class=_SampleModel,
            api_endpoint="/test",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
            records_path="data.items",
        )
        response = {"data": {"items": [{"name": "nested1"}, {"name": "nested2"}]}}
        results = cast(list[_SampleModel], parse_api_response(tm, response, "[t]", MagicMock()))
        assert len(results) == 2
        assert results[0].name == "nested1"
        assert results[1].name == "nested2"

    def test_invalid_records_path_returns_empty(self) -> None:
        """Bad records_path returns empty list (not crash)."""
        tm = TypeMapping(
            name="Test",
            model_class=_SampleModel,
            api_endpoint="/test",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
            records_path="nonexistent.path",
        )
        response = {"records": [{"name": "a"}]}
        results = cast(list[_SampleModel], parse_api_response(tm, response, "[t]", MagicMock()))
        assert results == []


# ---------------------------------------------------------------------------
# parse_cli_records tests
# ---------------------------------------------------------------------------


class TestParseCliRecords:
    """Tests for parsing CLI output records."""

    @pytest.fixture
    def mapping(self) -> TypeMapping:
        """TypeMapping for CLI records testing."""
        return TypeMapping(
            name="Test",
            model_class=_SampleModel,
            api_endpoint="/test",
            cli_command="test show",
            fields=(
                FieldMapping(cache_attr="name", api_path="name", cli_field="name"),
                FieldMapping(cache_attr="value", api_path="value", cli_field="val", default=0),
            ),
        )

    def test_empty_records_returns_empty(self, mapping: TypeMapping) -> None:
        """Empty records list returns empty list."""
        assert parse_cli_records(mapping, [], "[t]", MagicMock()) == []

    def test_multiple_records(self, mapping: TypeMapping) -> None:
        """Multiple CLI records are parsed individually."""
        records = [
            {"name": "a", "val": "1"},
            {"name": "b", "val": "2"},
        ]
        results = cast(list[_SampleModel], parse_cli_records(mapping, records, "[t]", MagicMock()))
        assert len(results) == 2
        assert results[0].name == "a"
        assert results[1].value == 2

    def test_calls_log_missing_fn(self, mapping: TypeMapping) -> None:
        """log_missing_fn is called for each CLI record."""
        mock_log = MagicMock()
        records = [{"name": "a"}, {"name": "b"}]
        parse_cli_records(mapping, records, "[t]", mock_log)
        assert mock_log.call_count == 2
        call_args = mock_log.call_args_list[0]
        assert call_args[0][1] == ["name", "val"]  # cli_expected_fields()
        assert call_args[0][2] == "Test(CLI)"


# ---------------------------------------------------------------------------
# TRANSFORM_FAILURE log tag tests
# ---------------------------------------------------------------------------


class TestTransformFailureLogTag:
    """Tests for TRANSFORM_FAILURE error log tag."""

    def test_api_transform_logs_transform_failure(self, caplog: pytest.LogCaptureFixture) -> None:
        """Transform exception logs TRANSFORM_FAILURE at error level before propagating."""
        import logging

        def bad_transform(_: dict[str, Any]) -> str:
            raise ValueError("data error")

        tm = TypeMapping(
            name="Volume",
            model_class=_SampleModel,
            api_endpoint="/t",
            cli_command="t",
            fields=(FieldMapping(cache_attr="name", default="", transform=bad_transform),),
        )
        with caplog.at_level(logging.ERROR), pytest.raises(ValueError, match="data error"):
            parse_api_record(tm, {"name": "vol1"}, "[testcluster:collector]")
        tf_msgs = [r for r in caplog.records if "TRANSFORM_FAILURE" in r.message]
        assert len(tf_msgs) == 1
        assert tf_msgs[0].levelno == logging.ERROR
        assert "Volume" in tf_msgs[0].message
        assert "name" in tf_msgs[0].message

    def test_cli_transform_logs_transform_failure(self, caplog: pytest.LogCaptureFixture) -> None:
        """CLI transform exception logs TRANSFORM_FAILURE at error level before propagating."""
        import logging

        def bad_cli_transform(_: dict[str, Any]) -> list[str]:
            raise KeyError("aggregates")

        tm = TypeMapping(
            name="Volume",
            model_class=_SampleModel,
            api_endpoint="/t",
            cli_command="t",
            fields=(FieldMapping(cache_attr="items", default=[], cli_transform=bad_cli_transform),),
        )
        with caplog.at_level(logging.ERROR), pytest.raises(KeyError, match="aggregates"):
            parse_cli_record(tm, {}, "[testcluster:collector]")
        tf_msgs = [r for r in caplog.records if "TRANSFORM_FAILURE" in r.message]
        assert len(tf_msgs) == 1
        assert tf_msgs[0].levelno == logging.ERROR


# ---------------------------------------------------------------------------
# collection_endpoint tests
# ---------------------------------------------------------------------------


class TestCollectionEndpoint:
    """Tests for TypeMapping.collection_endpoint property."""

    def test_non_parameterized_returns_unchanged(self) -> None:
        """Non-parameterized endpoint returns api_endpoint unchanged."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/storage/volumes?fields=*",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.collection_endpoint == "/storage/volumes?fields=*"

    def test_strips_id_placeholder(self) -> None:
        """Parameterized endpoint strips {id} placeholder."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/protocols/nfs/export-policies/{id}?fields=*",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.collection_endpoint == "/protocols/nfs/export-policies?fields=*"

    def test_strips_named_placeholder(self) -> None:
        """Parameterized endpoint strips named placeholders like {svm.uuid}."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/svm/svms/{svm.uuid}/top-metrics/files?fields=*",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.collection_endpoint == "/svm/svms/top-metrics/files?fields=*"

    def test_preserves_query_params(self) -> None:
        """Query parameters are preserved after stripping placeholder."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/storage/volumes/{uuid}?fields=*,statistics",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.collection_endpoint == "/storage/volumes?fields=*,statistics"

    def test_no_query_string(self) -> None:
        """Endpoint without query string works."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/storage/volumes/{uuid}",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.collection_endpoint == "/storage/volumes"


# ---------------------------------------------------------------------------
# explicit_fetch_api_fields tests
# ---------------------------------------------------------------------------


class TestExplicitFetchApiFields:
    """Tests for TypeMapping.explicit_fetch_api_fields."""

    def test_extracts_top_level_name(self) -> None:
        """Extracts the first segment of api_path for expensive fields."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t?fields=*",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(
                    cache_attr="analytics_state",
                    api_path="analytics.state",
                    requires_explicit_fetch=True,
                ),
            ),
        )
        assert tm.explicit_fetch_api_fields() == ["analytics"]

    def test_deduplicates_top_level(self) -> None:
        """Multiple fields under the same top-level are deduplicated."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t?fields=*",
            fields=(
                FieldMapping(
                    cache_attr="analytics_state",
                    api_path="analytics.state",
                    requires_explicit_fetch=True,
                ),
                FieldMapping(
                    cache_attr="analytics_progress",
                    api_path="analytics.progress",
                    requires_explicit_fetch=True,
                ),
            ),
        )
        assert tm.explicit_fetch_api_fields() == ["analytics"]

    def test_transform_with_api_path_uses_api_path(self) -> None:
        """Transform fields with api_path use api_path for derivation."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t?fields=*",
            fields=(
                FieldMapping(
                    cache_attr="copies",
                    api_path="copies",
                    transform=lambda r: r.get("copies", []),
                    default=[],
                    requires_explicit_fetch=True,
                ),
            ),
        )
        assert tm.explicit_fetch_api_fields() == ["copies"]

    def test_transform_with_dotted_api_path(self) -> None:
        """Transform fields with dotted api_path derive top-level segment."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t?fields=*",
            fields=(
                FieldMapping(
                    cache_attr="connectivity_tracking_alerts",
                    api_path="connectivity_tracking.alerts",
                    transform=lambda r: r.get("connectivity_tracking", {}).get("alerts", []),
                    default=[],
                    requires_explicit_fetch=True,
                ),
            ),
        )
        assert tm.explicit_fetch_api_fields() == ["connectivity_tracking"]

    def test_transform_without_explicit_api_path_uses_default(self) -> None:
        """Transform fields without explicit api_path use auto-defaulted api_path."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t?fields=*",
            fields=(
                FieldMapping(
                    cache_attr="copies",
                    transform=lambda r: r.get("copies", []),
                    default=[],
                    requires_explicit_fetch=True,
                ),
            ),
        )
        # api_path auto-defaults to "copies" from cache_attr
        assert tm.explicit_fetch_api_fields() == ["copies"]

    def test_derived_transform_without_api_path_excluded(self) -> None:
        """Derived transform fields keep api_path=None and are excluded."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t?fields=*",
            fields=(
                FieldMapping(
                    cache_attr="copies",
                    transform=lambda r: r.get("copies", []),
                    default=[],
                    requires_explicit_fetch=True,
                    cache_strategy="derived",
                ),
            ),
        )
        assert tm.explicit_fetch_api_fields() == []

    def test_excludes_non_cache_strategy(self) -> None:
        """Fields with strategy != 'cache' are excluded."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t?fields=*",
            fields=(
                FieldMapping(
                    cache_attr="rt_metric",
                    api_path="metric.throughput",
                    requires_explicit_fetch=True,
                    cache_strategy="realtime",
                ),
            ),
        )
        assert tm.explicit_fetch_api_fields() == []

    def test_empty_when_none_require_explicit_fetch(self) -> None:
        """Returns empty list when no fields need explicit fetch."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t?fields=*",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(cache_attr="value", api_path="value", default=0),
            ),
        )
        assert tm.explicit_fetch_api_fields() == []

    def test_sorted_output(self) -> None:
        """Output is sorted alphabetically."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t?fields=*",
            fields=(
                FieldMapping(
                    cache_attr="z_field",
                    api_path="zebra.data",
                    requires_explicit_fetch=True,
                ),
                FieldMapping(
                    cache_attr="a_field",
                    api_path="alpha.data",
                    requires_explicit_fetch=True,
                ),
            ),
        )
        assert tm.explicit_fetch_api_fields() == ["alpha", "zebra"]


# ---------------------------------------------------------------------------
# build_collection_url tests
# ---------------------------------------------------------------------------


class TestBuildParameterizedUrl:
    """Tests for TypeMapping.build_parameterized_url."""

    def test_substitutes_named_placeholder(self) -> None:
        """Named placeholder like {svm.uuid} is replaced with parent_id."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/svm/svms/{svm.uuid}/top-metrics/users?fields=*",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        url = tm.build_parameterized_url("abc-123")
        assert url == "/svm/svms/abc-123/top-metrics/users?fields=*"

    def test_substitutes_bare_placeholder(self) -> None:
        """Bare placeholder like {uuid} is replaced with parent_id."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/storage/volumes/{uuid}/snapshots?fields=*",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        url = tm.build_parameterized_url("vol-uuid-456")
        assert url == "/storage/volumes/vol-uuid-456/snapshots?fields=*"

    def test_appends_explicit_fetch_fields(self) -> None:
        """Expensive fields are appended after substitution."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/svm/svms/{svm.uuid}/metrics?fields=*",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(
                    cache_attr="throughput",
                    api_path="throughput.total",
                    requires_explicit_fetch=True,
                ),
            ),
        )
        url = tm.build_parameterized_url("svm-uuid")
        assert url == "/svm/svms/svm-uuid/metrics?fields=*,throughput"

    def test_no_placeholder_returns_unchanged(self) -> None:
        """URL without {placeholder} passes through unchanged."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/storage/volumes?fields=*",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        url = tm.build_parameterized_url("some-id")
        assert url == "/storage/volumes?fields=*"

    def test_only_first_placeholder_replaced(self) -> None:
        """Multi-placeholder URL: only the first placeholder is replaced."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/a/{parent.uuid}/b/{child.uuid}?fields=*",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        url = tm.build_parameterized_url("parent-id")
        assert url == "/a/parent-id/b/{child.uuid}?fields=*"

    def test_tuple_fills_placeholders_in_order(self) -> None:
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/a/{parent.uuid}/b/{child.uuid}/c?fields=*",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.build_parameterized_url(("p1", "c1")) == "/a/p1/b/c1/c?fields=*"

    def test_tuple_wrong_length_raises(self) -> None:
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/a/{parent.uuid}/b/{child.uuid}/c?fields=*",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        with pytest.raises(ValueError, match="2 placeholders"):
            tm.build_parameterized_url(("only-one",))

    def test_str_behaviour_unchanged_for_single_placeholder(self) -> None:
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/a/{parent.uuid}/c",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.build_parameterized_url("p1") == "/a/p1/c"

    def test_preserves_non_fields_star_query_params(self) -> None:
        """Query params that don't start with fields=* are preserved."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/svm/svms/{svm.uuid}/data?order_by=name",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        url = tm.build_parameterized_url("svm-id")
        assert url == "/svm/svms/svm-id/data?order_by=name"


class TestBuildCollectionUrl:
    """Tests for TypeMapping.build_collection_url."""

    def test_no_expensive_fields(self) -> None:
        """Endpoint with no expensive fields returns ?fields=*."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/cluster?fields=*",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.build_collection_url() == "/cluster?fields=*"

    def test_with_expensive_fields(self) -> None:
        """Expensive fields are appended to ?fields=*."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/storage/volumes?fields=*",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(
                    cache_attr="analytics_state",
                    api_path="analytics.state",
                    requires_explicit_fetch=True,
                ),
                FieldMapping(
                    cache_attr="metric_iops",
                    api_path="metric.iops",
                    requires_explicit_fetch=True,
                ),
            ),
        )
        assert tm.build_collection_url() == "/storage/volumes?fields=*,analytics,metric"

    def test_strips_id_placeholder(self) -> None:
        """Placeholders are stripped from the path."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/storage/volumes/{volume.uuid}/snapshots?fields=*",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(
                    cache_attr="reclaimable_space",
                    api_path="reclaimable_space",
                    requires_explicit_fetch=True,
                ),
            ),
        )
        assert tm.build_collection_url() == "/storage/volumes/snapshots?fields=*,reclaimable_space"

    def test_endpoint_without_fields_star_unchanged(self) -> None:
        """Endpoint without ?fields=* is returned unchanged."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/cluster/nodes?order_by=name",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(
                    cache_attr="metric",
                    api_path="metric.iops",
                    requires_explicit_fetch=True,
                ),
            ),
        )
        assert tm.build_collection_url() == "/cluster/nodes?order_by=name"

    def test_transform_only_fields(self) -> None:
        """Transform fields with api_path use api_path for field name."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/storage/snapshot-policies?fields=*",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(
                    cache_attr="copies",
                    api_path="copies",
                    transform=lambda r: r.get("copies", []),
                    default=[],
                    requires_explicit_fetch=True,
                ),
            ),
        )
        assert tm.build_collection_url() == "/storage/snapshot-policies?fields=*,copies"

    def test_empty_endpoint(self) -> None:
        """Empty endpoint returns empty string."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.build_collection_url() == ""

    def test_no_query_string(self) -> None:
        """Endpoint without query string returns path only."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/storage/volumes/{uuid}",
            fields=(FieldMapping(cache_attr="name", api_path="name"),),
        )
        assert tm.build_collection_url() == "/storage/volumes"


# ---------------------------------------------------------------------------
# cache_strategy filtering in parse_api_record tests
# ---------------------------------------------------------------------------


class TestCacheStrategyFiltering:
    """Tests for cache_strategy filtering in parse_api_record."""

    def test_includes_realtime_fields_by_default(self) -> None:
        """Realtime fields are included when skip_realtime=False (default)."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(
                    cache_attr="value",
                    api_path="value",
                    default=0,
                    cache_strategy="realtime",
                ),
            ),
        )
        record = {"name": "test1", "value": 99}
        result = cast(_SampleModel, parse_api_record(tm, record, "[test]"))
        assert result.name == "test1"
        assert result.value == 99

    def test_skips_realtime_fields_when_requested(self) -> None:
        """Realtime fields are skipped when skip_realtime=True."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(
                    cache_attr="value",
                    api_path="value",
                    default=0,
                    cache_strategy="realtime",
                ),
            ),
        )
        record = {"name": "test1", "value": 99}
        result = cast(_SampleModel, parse_api_record(tm, record, "[test]", skip_realtime=True))
        assert result.name == "test1"
        assert result.value == 0

    def test_skips_derived_fields_when_requested(self) -> None:
        """Derived fields are skipped when skip_realtime=True."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(
                    cache_attr="value",
                    api_path="value",
                    default=0,
                    cache_strategy="derived",
                ),
            ),
        )
        record = {"name": "test1", "value": 42}
        result = cast(_SampleModel, parse_api_record(tm, record, "[test]", skip_realtime=True))
        assert result.name == "test1"
        assert result.value == 0

    def test_includes_cache_fields(self) -> None:
        """Cache fields are extracted normally."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(
                FieldMapping(cache_attr="name", api_path="name", cache_strategy="cache"),
                FieldMapping(
                    cache_attr="value", api_path="value", default=0, cache_strategy="cache"
                ),
            ),
        )
        record = {"name": "test1", "value": 42}
        result = cast(_SampleModel, parse_api_record(tm, record, "[test]"))
        assert result.name == "test1"
        assert result.value == 42


# ---------------------------------------------------------------------------
# post_collection NOT in parse_api_response tests
# ---------------------------------------------------------------------------


class TestPostCollection:
    """Tests verifying post_collection is NOT called in parse_api_response.

    Derived field evaluation has been moved to the collector level
    (``MetadataCollector._evaluate_derived_fields``) where cross-collection
    context is available.
    """

    def test_post_collection_not_called_in_parse_api_response(self) -> None:
        """post_collection is NOT called during parse_api_response."""
        call_log: list[str] = []

        def post_fn(item: _SampleModel, results: dict[str, Any]) -> _SampleModel:
            call_log.append(item.name)
            return item

        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(
                    cache_attr="value",
                    cache_strategy="derived",
                    post_collection=post_fn,
                ),
            ),
        )
        response = {"records": [{"name": "a"}, {"name": "b"}]}
        results = cast(
            list[_SampleModel],
            parse_api_response(tm, response, "[t]", MagicMock(), skip_realtime=True),
        )
        assert len(results) == 2
        # post_collection should NOT have been called
        assert call_log == []

    def test_derived_fields_without_post_collection_harmless(self) -> None:
        """Derived fields without post_collection are harmless in parse_api_response."""
        tm = TypeMapping(
            name="T",
            model_class=_SampleModel,
            api_endpoint="/t",
            fields=(
                FieldMapping(cache_attr="name", api_path="name"),
                FieldMapping(cache_attr="value", cache_strategy="derived"),
            ),
        )
        response = {"records": [{"name": "a"}]}
        # Should not raise
        results = cast(
            list[_SampleModel],
            parse_api_response(tm, response, "[t]", MagicMock(), skip_realtime=True),
        )
        assert len(results) == 1


# ---------------------------------------------------------------------------
# item_model (generic nested-list mapping, #900)
# ---------------------------------------------------------------------------


class _Item(BaseModel):
    """Sub-model used as an ``item_model``."""

    name: str = ""


class _Parent(BaseModel):
    """Parent model holding a list of ``_Item``."""

    uuid: str = ""
    items: list[_Item] = Field(default_factory=list)


def _item_mapping(
    api_path: str | None = None, cache_strategy: Any = "cache", cache_attr: str = "items"
) -> TypeMapping:
    return TypeMapping(
        name="Parent",
        model_class=_Parent,
        api_endpoint="/parents",
        fields=(
            FieldMapping(cache_attr="uuid"),
            FieldMapping(
                cache_attr=cache_attr,
                api_path=api_path,
                item_model=_Item,
                cache_strategy=cache_strategy,
                default=[],
            ),
        ),
    )


class TestItemModel:
    """Tests for ``FieldMapping.item_model``."""

    def test_top_level_path_builds_list(self) -> None:
        record = {"uuid": "u1", "items": [{"name": "a"}, {"name": "b"}]}
        result = cast(_Parent, parse_api_record(_item_mapping(), record, "[t]"))
        assert [i.name for i in result.items] == ["a", "b"]
        assert all(isinstance(i, _Item) for i in result.items)

    def test_dotted_path_builds_list(self) -> None:
        mapping = _item_mapping(api_path="outer.inner.items")
        record = {"uuid": "u1", "outer": {"inner": {"items": [{"name": "x"}]}}}
        result = cast(_Parent, parse_api_record(mapping, record, "[t]"))
        assert [i.name for i in result.items] == ["x"]

    def test_missing_key_gives_empty_list(self) -> None:
        result = cast(_Parent, parse_api_record(_item_mapping(), {"uuid": "u1"}, "[t]"))
        assert result.items == []

    def test_missing_intermediate_gives_empty_list(self) -> None:
        mapping = _item_mapping(api_path="outer.items")
        result = cast(_Parent, parse_api_record(mapping, {"uuid": "u1"}, "[t]"))
        assert result.items == []

    def test_null_leaf_gives_empty_list(self) -> None:
        result = cast(
            _Parent, parse_api_record(_item_mapping(), {"uuid": "u1", "items": None}, "[t]")
        )
        assert result.items == []

    def test_null_intermediate_gives_empty_list(self) -> None:
        mapping = _item_mapping(api_path="outer.items")
        result = cast(_Parent, parse_api_record(mapping, {"uuid": "u1", "outer": None}, "[t]"))
        assert result.items == []

    def test_fresh_list_per_parse(self) -> None:
        mapping = _item_mapping()
        first = cast(_Parent, parse_api_record(mapping, {"uuid": "1"}, "[t]"))
        second = cast(_Parent, parse_api_record(mapping, {"uuid": "2"}, "[t]"))
        assert first.items is not second.items
        first.items.append(_Item(name="mutated"))
        assert second.items == []

    def test_non_dict_item_raises_and_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        import logging

        record = {"uuid": "u1", "items": ["not-a-dict"]}
        with caplog.at_level(logging.ERROR), pytest.raises(TypeError):
            parse_api_record(_item_mapping(), record, "[t]")
        tf_msgs = [r for r in caplog.records if "TRANSFORM_FAILURE" in r.message]
        assert len(tf_msgs) == 1
        assert "items" in tf_msgs[0].message

    def test_non_list_leaf_raises(self) -> None:
        with pytest.raises(TypeError):
            parse_api_record(_item_mapping(), {"uuid": "u1", "items": 5}, "[t]")

    def test_transform_and_item_model_are_exclusive(self) -> None:
        with pytest.raises(ValueError, match="mutually exclusive"):
            FieldMapping(cache_attr="items", item_model=_Item, transform=lambda r: [])

    def test_skip_realtime_skips_item_model_field(self) -> None:
        mapping = _item_mapping(cache_strategy="realtime")
        record = {"uuid": "u1", "items": [{"name": "a"}]}
        result = cast(_Parent, parse_api_record(mapping, record, "[t]", skip_realtime=True))
        assert result.items == []

    def test_realtime_item_model_parses_when_not_skipped(self) -> None:
        mapping = _item_mapping(cache_strategy="realtime")
        record = {"uuid": "u1", "items": [{"name": "a"}]}
        result = cast(_Parent, parse_api_record(mapping, record, "[t]"))
        assert [i.name for i in result.items] == ["a"]

    def test_api_expected_fields_uses_item_model_path(self) -> None:
        mapping = _item_mapping(api_path="outer.items")
        assert mapping.api_expected_fields() == ["outer", "uuid"]


class TestParentIdFields:
    """TypeMapping.parent_id_fields validation and effective_parent_id_fields()."""

    def _tm(self, endpoint: str, **kwargs: Any) -> TypeMapping:
        return TypeMapping(name="T", model_class=_SampleModel, api_endpoint=endpoint, **kwargs)

    def test_is_last_field(self) -> None:
        import dataclasses

        assert dataclasses.fields(TypeMapping)[-1].name == "parent_id_fields"

    def test_both_set_raises(self) -> None:
        with pytest.raises(ValueError, match="mutually exclusive"):
            self._tm("/a/{x}/b/{y}/c", parent_id_field="x", parent_id_fields=("x", "y"))

    def test_both_set_error_message(self) -> None:
        with pytest.raises(ValueError) as exc_info:
            self._tm("/a/{x}/b/{y}/c", parent_id_field="x", parent_id_fields=("x", "y"))
        assert str(exc_info.value) == (
            "TypeMapping 'T': parent_id_field and parent_id_fields are mutually exclusive"
        )

    def test_length_mismatch_raises(self) -> None:
        with pytest.raises(ValueError, match="1 entries but api_endpoint has 2"):
            self._tm("/a/{x}/b/{y}/c", parent_id_fields=("x",))

    @pytest.mark.parametrize("endpoint", ["/a/b", "/a/b?fields={x}"])
    def test_single_field_without_path_placeholder_raises(self, endpoint: str) -> None:
        with pytest.raises(
            ValueError, match=r"parent_id_field requires exactly 1.*has 0 placeholders"
        ):
            self._tm(endpoint, parent_id_field="x")

    def test_single_field_with_two_placeholders_raises(self) -> None:
        with pytest.raises(
            ValueError, match=r"parent_id_field requires exactly 1.*has 2 placeholders"
        ):
            self._tm("/a/{x}/b/{y}/c", parent_id_field="x")

    def test_single_field_with_one_placeholder_accepted(self) -> None:
        tm = self._tm("/a/{x}/c?fields=*", parent_id_field="x")
        assert tm.effective_parent_id_fields() == ("x",)

    def test_single_field_error_names_mapping(self) -> None:
        with pytest.raises(ValueError, match=r"^TypeMapping 'T': parent_id_field requires"):
            self._tm("/a", parent_id_field="x")

    def test_valid_multi(self) -> None:
        tm = self._tm("/a/{x}/b/{y}/c?fields=*", parent_id_fields=("x", "y"))
        assert tm.effective_parent_id_fields() == ("x", "y")

    def test_effective_falls_back_to_single(self) -> None:
        tm = self._tm("/a/{x}/c", parent_id_field="x")
        assert tm.effective_parent_id_fields() == ("x",)

    def test_effective_empty(self) -> None:
        assert self._tm("/a").effective_parent_id_fields() == ()


# ---------------------------------------------------------------------------
# response_shape="computed" validation (#967, ADR-0024)
# ---------------------------------------------------------------------------


def _derived_hook(model: Any, results: dict[str, Any]) -> Any:
    return model


def _derived_field(name: str = "name") -> FieldMapping:
    return FieldMapping(cache_attr=name, cache_strategy="derived", post_collection=_derived_hook)


class TestComputedMapping:
    """A computed mapping has no endpoint and only derived fields with hooks."""

    @staticmethod
    def _build(**overrides: Any) -> TypeMapping:
        kwargs: dict[str, Any] = {
            "name": "T",
            "model_class": _SampleModel,
            "api_endpoint": "",
            "response_shape": "computed",
            "fields": (_derived_field(),),
        }
        kwargs.update(overrides)
        return TypeMapping(**kwargs)

    def test_valid_computed_mapping(self) -> None:
        tm = self._build()
        assert tm.is_computed is True

    def test_envelope_is_not_computed(self) -> None:
        tm = TypeMapping(name="T", model_class=_SampleModel, api_endpoint="/x")
        assert tm.is_computed is False

    def test_rejects_api_endpoint(self) -> None:
        with pytest.raises(ValueError, match="empty api_endpoint"):
            self._build(api_endpoint="/cluster")

    def test_rejects_cli_command(self) -> None:
        with pytest.raises(ValueError, match="empty api_endpoint and cli_command"):
            self._build(cli_command="show")

    def test_rejects_parent(self) -> None:
        with pytest.raises(ValueError, match="cannot have a parent"):
            self._build(parent_mapping="Svm", parent_id_field="uuid")

    def test_rejects_no_fields(self) -> None:
        with pytest.raises(ValueError, match="needs fields"):
            self._build(fields=())

    def test_rejects_non_derived_field(self) -> None:
        with pytest.raises(ValueError, match="must be derived"):
            self._build(fields=(FieldMapping(cache_attr="name", api_path="name"),))

    def test_rejects_derived_field_without_hook(self) -> None:
        with pytest.raises(ValueError, match="post_collection"):
            self._build(fields=(FieldMapping(cache_attr="name", cache_strategy="derived"),))
