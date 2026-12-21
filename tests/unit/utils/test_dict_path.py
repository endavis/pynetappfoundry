"""Tests for dict_path utility module."""

from __future__ import annotations

import pytest

from pynetappfoundry.utils.dict_path import (
    DEFAULT_IDENTIFIER_KEYS,
    PathNotFoundError,
    _parse_filter_predicate,
    _split_path,
    get_dotted_attr,
    get_dotted_item,
    get_nested_value,
    get_nested_value_with_identifiers,
    get_nested_value_with_identity,
    set_nested_value,
)


class TestGetNestedValue:
    """Tests for get_nested_value function."""

    def test_simple_field_access(self) -> None:
        """Test accessing a simple top-level field."""
        data = {"name": "test-cluster"}
        assert get_nested_value(data, "name") == "test-cluster"

    def test_nested_field_access(self) -> None:
        """Test accessing nested fields with dot notation."""
        data = {"cloud": {"instance_type": "m5.xlarge"}}
        assert get_nested_value(data, "cloud.instance_type") == "m5.xlarge"

    def test_deeply_nested_access(self) -> None:
        """Test accessing deeply nested fields."""
        data = {"a": {"b": {"c": {"d": "value"}}}}
        assert get_nested_value(data, "a.b.c.d") == "value"

    def test_array_index_access(self) -> None:
        """Test accessing array elements by index."""
        data = {"nodes": [{"name": "node-01"}, {"name": "node-02"}]}
        assert get_nested_value(data, "nodes[0].name") == "node-01"
        assert get_nested_value(data, "nodes[1].name") == "node-02"

    def test_array_index_only(self) -> None:
        """Test accessing array element directly."""
        data = {"items": ["first", "second", "third"]}
        assert get_nested_value(data, "items[0]") == "first"
        assert get_nested_value(data, "items[2]") == "third"

    def test_array_of_dicts(self) -> None:
        """Test accessing complex nested array structures."""
        data = {
            "cluster": {
                "nodes": [
                    {"name": "node-01", "status": "healthy"},
                    {"name": "node-02", "status": "warning"},
                ]
            }
        }
        assert get_nested_value(data, "cluster.nodes[0].name") == "node-01"
        assert get_nested_value(data, "cluster.nodes[1].status") == "warning"

    def test_returns_various_types(self) -> None:
        """Test returning various value types."""
        data = {
            "string": "text",
            "number": 42,
            "float": 3.14,
            "boolean": True,
            "null": None,
            "list": [1, 2, 3],
            "dict": {"nested": "value"},
        }
        assert get_nested_value(data, "string") == "text"
        assert get_nested_value(data, "number") == 42
        assert get_nested_value(data, "float") == 3.14
        assert get_nested_value(data, "boolean") is True
        assert get_nested_value(data, "null") is None
        assert get_nested_value(data, "list") == [1, 2, 3]
        assert get_nested_value(data, "dict") == {"nested": "value"}


class TestPathNotFoundError:
    """Tests for PathNotFoundError exception."""

    def test_missing_field_error(self) -> None:
        """Test error when field doesn't exist."""
        data = {"name": "test"}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "missing")
        assert exc_info.value.path == "missing"
        assert exc_info.value.position == "missing"
        assert "key not found" in exc_info.value.reason

    def test_missing_nested_field_error(self) -> None:
        """Test error when nested field doesn't exist."""
        data = {"cloud": {"provider": "AWS"}}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "cloud.missing")
        assert exc_info.value.path == "cloud.missing"
        assert exc_info.value.position == "cloud.missing"
        assert "key not found" in exc_info.value.reason

    def test_index_out_of_range_error(self) -> None:
        """Test error when array index is out of range."""
        data = {"nodes": [{"name": "node-01"}]}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "nodes[5]")
        assert exc_info.value.path == "nodes[5]"
        assert "index 5 out of range" in exc_info.value.reason
        assert "list has 1 items" in exc_info.value.reason

    def test_non_dict_access_error(self) -> None:
        """Test error when trying to access field on non-dict."""
        data = {"name": "test"}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "name.sub")
        assert exc_info.value.path == "name.sub"
        assert "expected dict" in exc_info.value.reason
        assert "got str" in exc_info.value.reason

    def test_non_list_index_access_error(self) -> None:
        """Test error when trying array access on non-list."""
        data = {"cloud": {"provider": "AWS"}}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "cloud.provider[0]")
        assert exc_info.value.path == "cloud.provider[0]"
        assert "expected list for index access" in exc_info.value.reason

    def test_empty_path_error(self) -> None:
        """Test error when path is empty."""
        data = {"name": "test"}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "")
        assert "empty path" in exc_info.value.reason

    def test_empty_segment_error(self) -> None:
        """Test error when path has empty segment."""
        data = {"a": {"b": "value"}}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "a..b")
        assert "empty path segment" in exc_info.value.reason

    def test_error_message_format(self) -> None:
        """Test that error message contains useful information."""
        data = {"cloud": {"provider": "AWS"}}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "cloud.missing_field")
        error = exc_info.value
        error_str = str(error)
        assert "cloud.missing_field" in error_str
        assert "not found" in error_str

    def test_exception_attributes(self) -> None:
        """Test PathNotFoundError has correct attributes."""
        error = PathNotFoundError(
            path="a.b.c",
            position="a.b",
            reason="key not found",
        )
        assert error.path == "a.b.c"
        assert error.position == "a.b"
        assert error.reason == "key not found"


class TestWildcardArrayAccess:
    """Tests for wildcard array access [*] syntax."""

    def test_wildcard_simple_field(self) -> None:
        """Test wildcard access to get field from all array items."""
        data = {"nodes": [{"name": "node-01"}, {"name": "node-02"}, {"name": "node-03"}]}
        assert get_nested_value(data, "nodes[*].name") == ["node-01", "node-02", "node-03"]

    def test_wildcard_nested_path(self) -> None:
        """Test wildcard access with nested paths after the wildcard."""
        data = {
            "clusters": [
                {"info": {"name": "cluster-1", "status": "healthy"}},
                {"info": {"name": "cluster-2", "status": "warning"}},
            ]
        }
        assert get_nested_value(data, "clusters[*].info.name") == ["cluster-1", "cluster-2"]
        assert get_nested_value(data, "clusters[*].info.status") == ["healthy", "warning"]

    def test_wildcard_no_remaining_path(self) -> None:
        """Test wildcard without remaining path returns all items."""
        data = {"items": ["a", "b", "c"]}
        assert get_nested_value(data, "items[*]") == ["a", "b", "c"]

    def test_wildcard_with_nested_prefix(self) -> None:
        """Test wildcard with nested path before the array."""
        data = {
            "cluster": {
                "nodes": [
                    {"name": "node-01", "cpus": 4},
                    {"name": "node-02", "cpus": 8},
                ]
            }
        }
        assert get_nested_value(data, "cluster.nodes[*].name") == ["node-01", "node-02"]
        assert get_nested_value(data, "cluster.nodes[*].cpus") == [4, 8]

    def test_wildcard_empty_array(self) -> None:
        """Test wildcard on empty array returns empty list."""
        data: dict[str, list[object]] = {"nodes": []}
        assert get_nested_value(data, "nodes[*].name") == []
        assert get_nested_value(data, "nodes[*]") == []

    def test_wildcard_single_item(self) -> None:
        """Test wildcard on single-item array."""
        data = {"nodes": [{"name": "only-node"}]}
        assert get_nested_value(data, "nodes[*].name") == ["only-node"]

    def test_wildcard_on_non_list_error(self) -> None:
        """Test error when using wildcard on non-list value."""
        data = {"config": {"name": "test"}}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "config[*].name")
        assert "expected list for wildcard access" in exc_info.value.reason

    def test_wildcard_missing_key_error(self) -> None:
        """Test error when wildcard key doesn't exist."""
        data = {"nodes": [{"name": "node-01"}]}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "missing[*].name")
        assert "key not found" in exc_info.value.reason

    def test_wildcard_nested_field_missing_error(self) -> None:
        """Test error when nested field after wildcard doesn't exist."""
        data = {"nodes": [{"name": "node-01"}, {"name": "node-02"}]}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "nodes[*].missing")
        assert "key not found" in exc_info.value.reason

    def test_wildcard_on_primitive_array_with_path_error(self) -> None:
        """Test error when using path after wildcard on primitive array."""
        data = {"items": ["a", "b", "c"]}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "items[*].name")
        assert "expected dict for nested access" in exc_info.value.reason

    def test_wildcard_complex_nested_objects(self) -> None:
        """Test wildcard with complex nested structures."""
        data = {
            "relationships": {
                "cluster_peers": [
                    {"name": "peer-1", "state": "available"},
                    {"name": "peer-2", "state": "unavailable"},
                    {"name": "peer-3", "state": "available"},
                ]
            }
        }
        assert get_nested_value(data, "relationships.cluster_peers[*].name") == [
            "peer-1",
            "peer-2",
            "peer-3",
        ]
        assert get_nested_value(data, "relationships.cluster_peers[*].state") == [
            "available",
            "unavailable",
            "available",
        ]


class TestEdgeCases:
    """Tests for edge cases."""

    def test_key_with_underscores(self) -> None:
        """Test keys containing underscores."""
        data = {"instance_type": "m5.xlarge", "is_ha": True}
        assert get_nested_value(data, "instance_type") == "m5.xlarge"
        assert get_nested_value(data, "is_ha") is True

    def test_key_with_numbers(self) -> None:
        """Test keys containing numbers."""
        data = {"node1": {"name": "first"}, "node2": {"name": "second"}}
        assert get_nested_value(data, "node1.name") == "first"
        assert get_nested_value(data, "node2.name") == "second"

    def test_empty_list(self) -> None:
        """Test accessing index on empty list."""
        data: dict[str, list[object]] = {"items": []}
        with pytest.raises(PathNotFoundError) as exc_info:
            get_nested_value(data, "items[0]")
        assert "index 0 out of range" in exc_info.value.reason
        assert "list has 0 items" in exc_info.value.reason

    def test_empty_dict(self) -> None:
        """Test accessing key on empty dict."""
        data: dict[str, object] = {"nested": {}}
        with pytest.raises(PathNotFoundError):
            get_nested_value(data, "nested.key")

    def test_zero_index(self) -> None:
        """Test accessing index 0."""
        data = {"items": ["zero", "one", "two"]}
        assert get_nested_value(data, "items[0]") == "zero"

    def test_nested_list_in_list(self) -> None:
        """Test nested arrays (arrays within arrays)."""
        data = {"matrix": [[1, 2], [3, 4]]}
        # First access gets [1, 2], but we can't do [0][1] in dot notation
        result = get_nested_value(data, "matrix[0]")
        assert result == [1, 2]

    def test_mixed_access_patterns(self) -> None:
        """Test combining dict and array access in complex paths."""
        data = {
            "clusters": [
                {
                    "name": "cluster-1",
                    "nodes": [
                        {"name": "node-a", "cpus": 4},
                        {"name": "node-b", "cpus": 8},
                    ],
                },
                {
                    "name": "cluster-2",
                    "nodes": [
                        {"name": "node-c", "cpus": 16},
                    ],
                },
            ]
        }
        assert get_nested_value(data, "clusters[0].name") == "cluster-1"
        assert get_nested_value(data, "clusters[0].nodes[1].cpus") == 8
        assert get_nested_value(data, "clusters[1].nodes[0].name") == "node-c"


class TestParseFilterPredicate:
    """Tests for _parse_filter_predicate helper."""

    def test_simple_predicate(self) -> None:
        """Single field=value clause."""
        assert _parse_filter_predicate("name=vol1") == [("name", "vol1")]

    def test_or_predicate(self) -> None:
        """Multiple clauses joined by ||."""
        result = _parse_filter_predicate("name=A || name=B")
        assert result == [("name", "a"), ("name", "b")]

    def test_whitespace_variations(self) -> None:
        """Whitespace around || should not matter."""
        assert _parse_filter_predicate("name=A||name=B") == [("name", "a"), ("name", "b")]
        assert _parse_filter_predicate("name=A  ||  name=B") == [("name", "a"), ("name", "b")]

    def test_value_with_spaces(self) -> None:
        """Value may contain spaces."""
        assert _parse_filter_predicate("name=my volume") == [("name", "my volume")]

    def test_value_with_equals(self) -> None:
        """Split on first = only; value may contain =."""
        assert _parse_filter_predicate("desc=a=b") == [("desc", "a=b")]

    def test_empty_field_raises(self) -> None:
        """Empty field name before = is invalid."""
        with pytest.raises(ValueError, match="empty field name"):
            _parse_filter_predicate("=value")

    def test_no_equals_raises(self) -> None:
        """Clause without = is invalid."""
        with pytest.raises(ValueError, match="missing '='"):
            _parse_filter_predicate("justtext")


class TestFilterPredicateAccess:
    """Tests for filter predicate access via get_nested_value."""

    @pytest.fixture
    def volumes_data(self) -> dict[str, list[dict[str, object]]]:
        """Sample data with a volumes list."""
        return {
            "volumes": [
                {"name": "vol1", "size": 100, "state": "online"},
                {"name": "vol2", "size": 200, "state": "online"},
                {"name": "vol3", "size": 300, "state": "offline"},
            ]
        }

    def test_single_match(self, volumes_data: dict[str, object]) -> None:
        """Filter matching one item returns single-element list."""
        assert get_nested_value(volumes_data, 'volumes["name=vol1"].size') == [100]

    def test_multiple_matches(self, volumes_data: dict[str, object]) -> None:
        """Filter matching multiple items returns all matching values."""
        result = get_nested_value(volumes_data, 'volumes["state=online"].name')
        assert result == ["vol1", "vol2"]

    def test_no_matches(self, volumes_data: dict[str, object]) -> None:
        """Filter with no matches returns empty list."""
        assert get_nested_value(volumes_data, 'volumes["name=nonexistent"].size') == []

    def test_or_filter(self, volumes_data: dict[str, object]) -> None:
        """OR filter matches multiple named items."""
        result = get_nested_value(volumes_data, 'volumes["name=vol1 || name=vol2"].size')
        assert result == [100, 200]

    def test_case_insensitive(self, volumes_data: dict[str, object]) -> None:
        """Filter comparison is case-insensitive."""
        assert get_nested_value(volumes_data, 'volumes["name=VOL1"].size') == [100]

    def test_no_remaining_path(self, volumes_data: dict[str, object]) -> None:
        """Filter without remaining path returns full matching dicts."""
        result = get_nested_value(volumes_data, 'volumes["name=vol1"]')
        assert result == [{"name": "vol1", "size": 100, "state": "online"}]

    def test_nested_prefix(self, volumes_data: dict[str, object]) -> None:
        """Filter works with nested dict prefix."""
        data = {"storage": volumes_data}
        assert get_nested_value(data, 'storage.volumes["name=vol1"].size') == [100]

    def test_single_quoted_predicate(self, volumes_data: dict[str, object]) -> None:
        """Single-quoted predicate syntax works."""
        assert get_nested_value(volumes_data, "volumes['name=vol1'].size") == [100]

    def test_empty_array(self) -> None:
        """Filter on empty array returns empty list."""
        data: dict[str, list[object]] = {"volumes": []}
        assert get_nested_value(data, 'volumes["name=vol1"]') == []

    def test_non_dict_items_skipped(self) -> None:
        """Non-dict items in the array are silently skipped."""
        data: dict[str, list[object]] = {
            "items": [
                "not-a-dict",
                {"name": "vol1", "size": 100},
                42,
            ]
        }
        assert get_nested_value(data, 'items["name=vol1"].size') == [100]

    def test_missing_filter_field_excludes_item(self) -> None:
        """Items without the filter field are excluded."""
        data = {
            "volumes": [
                {"name": "vol1", "size": 100},
                {"size": 200},  # no 'name' field
            ]
        }
        assert get_nested_value(data, 'volumes["name=vol1"].size') == [100]

    def test_filter_on_non_list_raises(self) -> None:
        """Filter on non-list value raises PathNotFoundError."""
        data = {"config": {"name": "test"}}
        with pytest.raises(PathNotFoundError, match="expected list for filter access"):
            get_nested_value(data, 'config["name=test"]')

    def test_missing_key_raises(self) -> None:
        """Filter on missing key raises PathNotFoundError."""
        data = {"volumes": [{"name": "vol1"}]}
        with pytest.raises(PathNotFoundError, match="key not found"):
            get_nested_value(data, 'missing["name=vol1"]')

    def test_index_still_works(self, volumes_data: dict[str, object]) -> None:
        """Index access [0] still works alongside filter predicates."""
        assert get_nested_value(volumes_data, "volumes[0].name") == "vol1"

    def test_wildcard_still_works(self, volumes_data: dict[str, object]) -> None:
        """Wildcard [*] still works alongside filter predicates."""
        assert get_nested_value(volumes_data, "volumes[*].name") == [
            "vol1",
            "vol2",
            "vol3",
        ]

    def test_glob_star_wildcard(self, volumes_data: dict[str, object]) -> None:
        """Glob * pattern matches substring."""
        assert get_nested_value(volumes_data, 'volumes["name=*ol1"].size') == [100]

    def test_glob_question_mark(self, volumes_data: dict[str, object]) -> None:
        """Glob ? pattern matches single character."""
        result = get_nested_value(volumes_data, 'volumes["state=onlin?"].name')
        assert result == ["vol1", "vol2"]

    def test_glob_contains_pattern(self, volumes_data: dict[str, object]) -> None:
        """Glob *substring* matches multiple items."""
        result = get_nested_value(volumes_data, 'volumes["name=*ol*"].name')
        assert result == ["vol1", "vol2", "vol3"]

    def test_glob_case_insensitive(self, volumes_data: dict[str, object]) -> None:
        """Glob matching is case-insensitive."""
        assert get_nested_value(volumes_data, 'volumes["name=*OL1"].size') == [100]

    def test_glob_or_filter(self, volumes_data: dict[str, object]) -> None:
        """OR filter with glob patterns."""
        result = get_nested_value(volumes_data, 'volumes["name=vol1* || state=offline"].name')
        assert result == ["vol1", "vol3"]

    def test_dotted_field_predicate_matches(self) -> None:
        """Predicate field resolves as a dotted path inside each item."""
        data = {
            "volumes": [
                {"name": "vol1", "svm": {"name": "svm1"}},
                {"name": "vol2", "svm": {"name": "svm2"}},
            ]
        }
        assert get_nested_value(data, 'volumes["svm.name=svm1"].name') == ["vol1"]

    def test_dotted_field_predicate_three_level_path(self) -> None:
        """Predicate field can be a three-level dotted path."""
        data = {
            "cifs_services": [
                {
                    "svm": {"name": "svm1"},
                    "security": {"session_security": "none"},
                },
                {
                    "svm": {"name": "svm2"},
                    "security": {"session_security": "sign"},
                },
            ]
        }
        result = get_nested_value(data, 'cifs_services["security.session_security=none"].svm.name')
        assert result == ["svm1"]

    def test_dotted_field_predicate_missing_intermediate_key_no_match(self) -> None:
        """A missing intermediate key in the dotted path is no match, not an error."""
        data = {
            "volumes": [
                {"name": "vol1"},  # no "svm" key at all
                {"name": "vol2", "svm": {"name": "svm2"}},
            ]
        }
        result = get_nested_value(data, 'volumes["svm.name=svm2"].name')
        assert result == ["vol2"]

    def test_dotted_field_predicate_non_dict_intermediate_no_match(self) -> None:
        """A non-dict intermediate value in the dotted path is no match, not an error."""
        data = {
            "volumes": [
                {"name": "vol1", "svm": "not-a-dict"},
                {"name": "vol2", "svm": {"name": "svm2"}},
            ]
        }
        result = get_nested_value(data, 'volumes["svm.name=svm2"].name')
        assert result == ["vol2"]

    def test_dotted_field_predicate_with_glob(self) -> None:
        """Dotted field predicates work with glob patterns."""
        data = {
            "volumes": [
                {"name": "vol1", "svm": {"name": "svm1"}},
                {"name": "vol2", "svm": {"name": "svm2"}},
            ]
        }
        result = get_nested_value(data, 'volumes["svm.name=svm*"].name')
        assert result == ["vol1", "vol2"]

    def test_dotted_field_predicate_with_or_mixed_with_top_level(self) -> None:
        """Dotted field predicates combine with || and a plain top-level field."""
        data = {
            "volumes": [
                {"name": "vol1", "state": "offline", "svm": {"name": "svm1"}},
                {"name": "vol2", "state": "online", "svm": {"name": "svm2"}},
                {"name": "vol3", "state": "offline", "svm": {"name": "svm3"}},
            ]
        }
        result = get_nested_value(data, 'volumes["svm.name=svm2 || state=offline"].name')
        assert result == ["vol1", "vol2", "vol3"]


class TestGetNestedValueWithIdentifiers:
    """Tests for get_nested_value_with_identifiers()."""

    def test_default_key_precedence(self) -> None:
        """ "name" wins over "svm.name" and "uuid" when all are present."""
        data = {
            "items": [
                {"name": "n1", "svm": {"name": "s1"}, "uuid": "u1"},
            ]
        }
        assert get_nested_value_with_identifiers(data, "items[*].uuid") == [("n1", "u1")]

    def test_svm_name_used_when_name_absent(self) -> None:
        """Falls to "svm.name" when "name" is absent."""
        data = {"items": [{"svm": {"name": "s1"}, "uuid": "u1"}]}
        assert get_nested_value_with_identifiers(data, "items[*].uuid") == [("s1", "u1")]

    def test_uuid_used_when_name_and_svm_name_absent(self) -> None:
        """Falls to "uuid" when neither "name" nor "svm.name" is present."""
        data = {"items": [{"uuid": "u1", "size": 5}]}
        assert get_nested_value_with_identifiers(data, "items[*].size") == [("u1", 5)]

    def test_empty_string_identifier_skipped(self) -> None:
        """An empty-string identifier value is treated as absent."""
        data = {"items": [{"name": "", "uuid": "u1", "size": 5}]}
        assert get_nested_value_with_identifiers(data, "items[*].size") == [("u1", 5)]

    def test_none_identifier_skipped(self) -> None:
        """A None identifier value is treated as absent."""
        data = {"items": [{"name": None, "uuid": "u1", "size": 5}]}
        assert get_nested_value_with_identifiers(data, "items[*].size") == [("u1", 5)]

    def test_index_fallback_when_no_identifier_present(self) -> None:
        """Falls back to the array index when none of the identifier keys match."""
        data = {"items": [{"size": 5}, {"size": 10}]}
        assert get_nested_value_with_identifiers(data, "items[*].size") == [
            ("[0]", 5),
            ("[1]", 10),
        ]

    def test_custom_identifier_key_order(self) -> None:
        """A custom identifier_keys order is respected over the default."""
        data = {"items": [{"name": "n1", "uuid": "u1", "size": 5}]}
        result = get_nested_value_with_identifiers(
            data, "items[*].size", identifier_keys=("uuid", "name")
        )
        assert result == [("u1", 5)]

    def test_custom_single_identifier_key(self) -> None:
        """A single custom identifier key (e.g. from --key) is used directly."""
        data = {"items": [{"name": "n1", "serial_number": "SN1"}]}
        result = get_nested_value_with_identifiers(
            data, "items[*].serial_number", identifier_keys=("serial_number",)
        )
        assert result == [("SN1", "SN1")]

    def test_no_remaining_path_returns_full_item(self) -> None:
        """Wildcard without a remaining path returns the full item as the value."""
        data = {"items": [{"name": "n1", "size": 5}]}
        assert get_nested_value_with_identifiers(data, "items[*]") == [
            ("n1", {"name": "n1", "size": 5})
        ]

    def test_duplicate_identifiers_kept_as_separate_entries(self) -> None:
        """Two items with the same identifier are kept as two entries, never merged."""
        data = {"items": [{"name": "dup", "size": 1}, {"name": "dup", "size": 2}]}
        assert get_nested_value_with_identifiers(data, "items[*].size") == [
            ("dup", 1),
            ("dup", 2),
        ]

    def test_empty_array_returns_empty_list(self) -> None:
        """Wildcard on an empty array returns an empty list."""
        data: dict[str, list[object]] = {"items": []}
        assert get_nested_value_with_identifiers(data, "items[*].size") == []

    def test_filter_predicate_identifiers(self) -> None:
        """Filter predicate matches are labelled the same way as wildcard matches."""
        data = {
            "volumes": [
                {"name": "vol1", "state": "online", "size": 100},
                {"name": "vol2", "state": "online", "size": 200},
                {"name": "vol3", "state": "offline", "size": 300},
            ]
        }
        result = get_nested_value_with_identifiers(data, 'volumes["state=online"].size')
        assert result == [("vol1", 100), ("vol2", 200)]

    def test_dotted_field_predicate_identifiers(self) -> None:
        """Dotted field filter predicates are labelled by identifier too."""
        data = {
            "volumes": [
                {"name": "vol1", "svm": {"name": "svm1"}, "size": 100},
                {"name": "vol2", "svm": {"name": "svm2"}, "size": 200},
            ]
        }
        result = get_nested_value_with_identifiers(data, 'volumes["svm.name=svm1"].size')
        assert result == [("vol1", 100)]

    def test_filter_predicate_no_matches_returns_empty_list(self) -> None:
        """Filter predicate with no matches returns an empty list."""
        data = {"volumes": [{"name": "vol1", "state": "online"}]}
        result = get_nested_value_with_identifiers(data, 'volumes["state=offline"].name')
        assert result == []

    def test_nested_wildcard_composes_identifiers(self) -> None:
        """Nested wildcards compose identifiers with '/'."""
        data = {
            "svms": [
                {
                    "name": "svm1",
                    "vols": [{"name": "vol1", "size": 1}, {"name": "vol2", "size": 2}],
                },
                {
                    "name": "svm2",
                    "vols": [{"name": "vol3", "size": 3}],
                },
            ]
        }
        result = get_nested_value_with_identifiers(data, "svms[*].vols[*].size")
        assert result == [
            ("svm1/vol1", 1),
            ("svm1/vol2", 2),
            ("svm2/vol3", 3),
        ]

    def test_nested_wildcard_composes_index_fallback(self) -> None:
        """Nested wildcard composition falls back to indices at either level."""
        data = {"svms": [{"vols": [{"size": 1}, {"size": 2}]}]}
        result = get_nested_value_with_identifiers(data, "svms[*].vols[*].size")
        assert result == [("[0]/[0]", 1), ("[0]/[1]", 2)]

    def test_path_without_wildcard_or_filter_raises(self) -> None:
        """A plain path (no wildcard or filter segment) is rejected."""
        data = {"cloud": {"provider": "AWS"}}
        with pytest.raises(ValueError, match="no wildcard"):
            get_nested_value_with_identifiers(data, "cloud.provider")

    def test_missing_field_after_wildcard_raises(self) -> None:
        """A missing field after the wildcard still raises PathNotFoundError."""
        data = {"items": [{"name": "n1"}]}
        with pytest.raises(PathNotFoundError, match="key not found"):
            get_nested_value_with_identifiers(data, "items[*].missing")

    def test_default_identifier_keys_constant(self) -> None:
        """The default identifier order is name, svm.name, uuid."""
        assert DEFAULT_IDENTIFIER_KEYS == ("name", "svm.name", "uuid")


class TestGetDottedItem:
    """Tests for get_dotted_item."""

    def test_dotted_hit(self) -> None:
        assert get_dotted_item({"a": {"b": 1}}, "a.b") == 1

    def test_missing_segment_returns_none(self) -> None:
        assert get_dotted_item({"a": {"b": 1}}, "a.x") is None
        assert get_dotted_item({"a": {"b": 1}}, "x.b") is None

    def test_non_dict_partway_returns_none(self) -> None:
        assert get_dotted_item({"a": 5}, "a.b") is None

    def test_none_leaf_returned(self) -> None:
        assert get_dotted_item({"a": {"b": None}}, "a.b") is None

    def test_brackets_are_literal_keys(self) -> None:
        assert get_dotted_item({"a[0]": "lit"}, "a[0]") == "lit"
        assert get_dotted_item({"a": [1]}, "a[0]") is None


class _Leaf:
    def __init__(self) -> None:
        self.zero = 0
        self.empty = ""
        self.nothing: object = None


class _Mid:
    def __init__(self) -> None:
        self.leaf = _Leaf()
        self.none_mid: object = None


class TestGetDottedAttr:
    """Tests for get_dotted_attr in both modes."""

    def test_nested_hit(self) -> None:
        assert get_dotted_attr(_Mid(), "leaf.zero") == 0

    def test_single_segment(self) -> None:
        mid = _Mid()
        assert get_dotted_attr(mid, "leaf") is mid.leaf

    def test_missing_returns_none(self) -> None:
        assert get_dotted_attr(_Mid(), "leaf.missing") is None
        assert get_dotted_attr(_Mid(), "missing.x") is None

    def test_none_partway_returns_none(self) -> None:
        assert get_dotted_attr(_Mid(), "none_mid.x") is None

    def test_falsy_leaves_unchanged(self) -> None:
        assert get_dotted_attr(_Mid(), "leaf.zero") == 0
        assert get_dotted_attr(_Mid(), "leaf.empty") == ""

    def test_strict_hit(self) -> None:
        assert get_dotted_attr(_Mid(), "leaf.empty", strict=True) == ""

    def test_strict_missing_raises(self) -> None:
        with pytest.raises(AttributeError):
            get_dotted_attr(_Mid(), "leaf.missing", strict=True)

    def test_strict_none_partway_raises(self) -> None:
        with pytest.raises(AttributeError):
            get_dotted_attr(_Mid(), "none_mid.x", strict=True)


class TestSetNestedValue:
    """Tests for set_nested_value."""

    def test_single_key(self) -> None:
        d: dict[str, object] = {}
        set_nested_value(d, "a", 1)
        assert d == {"a": 1}

    def test_creates_missing_dicts(self) -> None:
        d: dict[str, object] = {}
        set_nested_value(d, "a.b.c", 1)
        assert d == {"a": {"b": {"c": 1}}}

    def test_siblings_merge(self) -> None:
        d: dict[str, object] = {}
        set_nested_value(d, "svm.name", "n")
        set_nested_value(d, "svm.uuid", "u")
        assert d == {"svm": {"name": "n", "uuid": "u"}}

    def test_existing_dict_reused(self) -> None:
        inner = {"keep": 1}
        d: dict[str, object] = {"a": inner}
        set_nested_value(d, "a.b", 2)
        assert d["a"] is inner
        assert inner == {"keep": 1, "b": 2}

    def test_leaf_overwrites(self) -> None:
        d: dict[str, object] = {"a": {"b": 1}}
        set_nested_value(d, "a.b", 2)
        assert d == {"a": {"b": 2}}

    def test_parent_after_children_overwrites(self) -> None:
        d: dict[str, object] = {}
        set_nested_value(d, "network.dns", [1])
        set_nested_value(d, "network", "container")
        assert d == {"network": "container"}

    def test_non_dict_partway_raises_by_default(self) -> None:
        d: dict[str, object] = {"a": 5}
        with pytest.raises(TypeError):
            set_nested_value(d, "a.b", 1)

    def test_replace_non_dict(self) -> None:
        d: dict[str, object] = {}
        set_nested_value(d, "ip", "scalar", replace_non_dict=True)
        set_nested_value(d, "ip.address", "10.0.0.1", replace_non_dict=True)
        assert d == {"ip": {"address": "10.0.0.1"}}


_ERROR_CASES: list[tuple[object, str, str, str]] = [
    ({}, "", "", "empty path"),
    ({"a": {"b": 1}}, "a..b", "a", "empty path segment"),
    ({"a": 1}, ".a", "(root)", "empty path segment"),
    ({"a": {"b": {"c": 1}}}, "a.b..c", "a.b", "empty path segment"),
    ([1], 'a["n=1"]', "(root)", "expected dict, got list"),
    ({"c": {"d": {"a": 5}}}, "c.d.a.b[*]", "c.d.a", "expected dict, got int"),
    ({"c": {"d": {"a": 5}}}, 'c.d.a.b["n=1"]', "c.d.a", "expected dict, got int"),
    ({"c": {"d": {"a": 5}}}, "c.d.a.b[0]", "c.d.a", "expected dict, got int"),
    ({"c": {"d": {"a": 5}}}, "c.d.a.b", "c.d.a", "expected dict, got int"),
    ({"c": {"d": {"a": [5]}}}, "c.d.a[1]", "c.d.a[1]", "index 1 out of range (list has 1 items)"),
    ({"c": {"d": {"a": 5}}}, "c.d.a[0]", "c.d.a", "expected list for index access, got int"),
    # Non-dict where a dict is required (root and nested), per segment kind.
    ([1], "a[*]", "(root)", "expected dict, got list"),
    ({"a": 5}, "a.b[*]", "a", "expected dict, got int"),
    ({"c": {"a": 5}}, 'c.a.b["n=1"]', "c.a", "expected dict, got int"),
    ([1], "a[0]", "(root)", "expected dict, got list"),
    ({"c": {"a": 5}}, "c.a.b[0]", "c.a", "expected dict, got int"),
    ([1], "a", "(root)", "expected dict, got list"),
    ({"a": 1}, "a.b", "a", "expected dict, got int"),
    ({"a": [{"b": 1}]}, "a[0].b.c", "a[0].b", "expected dict, got int"),
    # Missing keys, at the root and under a parent.
    ({}, "x[*]", "x", "key not found"),
    ({"a": {}}, "a.x[*]", "a.x", "key not found"),
    ({"a": {}}, 'a.x["n=1"]', "a.x", "key not found"),
    ({}, "x[0]", "x", "key not found"),
    ({"c": {}}, "c.x[0]", "c.x", "key not found"),
    ({}, "a", "a", "key not found"),
    ({"a": {}}, "a.b", "a.b", "key not found"),
    ({"a": [{"b": 1}]}, "a[0].x", "a[0].x", "key not found"),
    ({"a": [{"b": 1}]}, "a[0].x[*]", "a[0].x", "key not found"),
    # Wrong container type.
    ({"a": 5}, "a[*]", "a", "expected list for wildcard access, got int"),
    ({"c": {"a": 5}}, "c.a[*]", "c.a", "expected list for wildcard access, got int"),
    ({"a": 5}, 'a["n=1"]', "a", "expected list for filter access, got int"),
    ({"c": {"a": 5}}, 'c.a["n=1"]', "c.a", "expected list for filter access, got int"),
    ({"a": 5}, "a[0]", "a", "expected list for index access, got int"),
    ({"c": {"a": 5}}, "c.a[0]", "c.a", "expected list for index access, got int"),
    (
        {"a": [{"b": 1}]},
        "a[0].b[*]",
        "a[0].b",
        "expected list for wildcard access, got int",
    ),
    # Index bounds.
    ({"a": [1]}, "a[1]", "a[1]", "index 1 out of range (list has 1 items)"),
    ({"c": {"a": [1]}}, "c.a[3]", "c.a[3]", "index 3 out of range (list has 1 items)"),
    ({"a": []}, "a[0]", "a[0]", "index 0 out of range (list has 0 items)"),
    # Non-dict array items under a wildcard.
    ({"a": [1]}, "a[*].b", "a[0]", "expected dict for nested access, got int"),
    ({"c": {"a": [1]}}, "c.a[*].b", "c.a[0]", "expected dict for nested access, got int"),
    (
        {"a": [{"b": [{"c": 1}, 7]}]},
        "a[0].b[*].c",
        "a[0].b[1]",
        "expected dict for nested access, got int",
    ),
]


@pytest.mark.parametrize("func", [get_nested_value, get_nested_value_with_identifiers])
@pytest.mark.parametrize(("data", "path", "position", "reason"), _ERROR_CASES)
def test_error_reports_exact_path_position_and_reason(
    func: object, data: object, path: str, position: str, reason: str
) -> None:
    """Every failure names the full path, the failing position and the reason."""
    with pytest.raises(PathNotFoundError) as exc_info:
        func(data, path)  # type: ignore[operator]
    err = exc_info.value
    assert (err.path, err.position, err.reason) == (path, position, reason)
    assert str(err) == f"Path '{path}' not found at '{position}': {reason}"


_NOT_DICT = "expected dict for nested access, got int"
_FILTER_DATA = {"a": [{"n": "0", "b": 1}, {"n": "1", "b": {"c": 1}}, {"n": "1", "b": 5}]}

# Failures after a wildcard or filter segment: the error must name the caller's
# path and the failing element's position, never the internal "_" wrapper key (#1162).
_RECURSION_ERROR_CASES = [
    # After a wildcard.
    ({"a": [{"b": 1}]}, "a[*].x", "a[0].x", "key not found"),
    ({"a": [{"b": 1}]}, "a[*].b.c", "a[0].b", "expected dict, got int"),
    (
        {"a": [{"b": [1]}]},
        "a[*].b[3]",
        "a[0].b[3]",
        "index 3 out of range (list has 1 items)",
    ),
    ({"a": [{"b": [1]}]}, "a[*].b[*].c", "a[0].b[0]", _NOT_DICT),
    ({"a": [{"b": 1}, {"b": 2}]}, "a[*].b.c", "a[0].b", "expected dict, got int"),
    ({"c": {"a": [{"b": 1}]}}, "c.a[*].x", "c.a[0].x", "key not found"),
    ({"c": {"a": [{"b": [1]}]}}, "c.a[*].b[*].c", "c.a[0].b[0]", _NOT_DICT),
    (
        {"a": [{"b": [{"c": [1]}]}]},
        "a[*].b[*].c[*].d",
        "a[0].b[0].c[0]",
        _NOT_DICT,
    ),
    # After a filter: the position keeps the element's original array index.
    (_FILTER_DATA, 'a["n=1"].x', "a[1].x", "key not found"),
    (_FILTER_DATA, 'a["n=0"].b.c', "a[0].b", "expected dict, got int"),
    (_FILTER_DATA, 'a["n=1"].b.c', "a[2].b", "expected dict, got int"),
    (
        {"a": [{"n": "0"}, {"n": "1", "b": [1]}]},
        'a["n=1"].b[3]',
        "a[1].b[3]",
        "index 3 out of range (list has 1 items)",
    ),
    (
        {"a": [{"n": "0"}, {"n": "1", "b": [1]}]},
        'a["n=1"].b[*].c',
        "a[1].b[0]",
        _NOT_DICT,
    ),
    (
        {"c": {"a": [{"n": "0"}, {"n": "1", "b": [1]}]}},
        'c.a["n=1"].b[*].c',
        "c.a[1].b[0]",
        _NOT_DICT,
    ),
]


@pytest.mark.parametrize("func", [get_nested_value, get_nested_value_with_identifiers])
@pytest.mark.parametrize(("data", "path", "position", "reason"), _RECURSION_ERROR_CASES)
def test_error_after_wildcard_or_filter_names_callers_path(
    func: object, data: object, path: str, position: str, reason: str
) -> None:
    """A failure after a wildcard or filter reports the caller's path and position."""
    with pytest.raises(PathNotFoundError) as exc_info:
        func(data, path)  # type: ignore[operator]
    err = exc_info.value
    assert (err.path, err.position, err.reason) == (path, position, reason)
    assert str(err) == f"Path '{path}' not found at '{position}': {reason}"
    assert isinstance(err.__cause__, PathNotFoundError)


@pytest.mark.parametrize("func", [get_nested_value, get_nested_value_with_identifiers])
def test_error_after_wildcard_with_non_dict_item_is_not_chained(func: object) -> None:
    """The direct non-dict item error is raised at the outer level, not rewritten."""
    with pytest.raises(PathNotFoundError) as exc_info:
        func({"a": [1]}, "a[*].b")  # type: ignore[operator]
    assert exc_info.value.__cause__ is None


class TestSplitPathBrackets:
    """Dots inside (possibly nested) brackets never split a segment."""

    def test_nested_brackets_keep_inner_dots_together(self) -> None:
        assert _split_path('a["f[0].x=1"].b') == ['a["f[0].x=1"]', "b"]

    def test_single_bracket_keeps_dots_together(self) -> None:
        assert _split_path('a["svm.name=x"].b.c') == ['a["svm.name=x"]', "b", "c"]

    def test_unbalanced_close_bracket_does_not_swallow_later_dots(self) -> None:
        assert _split_path("a].b.c") == ["a]", "b", "c"]


class TestIdentifiersLabelling:
    """Identifier labels for the fallback, index traversal and custom keys."""

    def test_fallback_label_without_remaining_path(self) -> None:
        data = {"a": [{"k": 1}, {"k": 2}]}
        assert get_nested_value_with_identifiers(data, "a[*]") == [
            ("[0]", {"k": 1}),
            ("[1]", {"k": 2}),
        ]

    def test_fallback_label_for_filter_uses_original_array_index(self) -> None:
        data = {"a": [{"k": 1}, {"k": 2}]}
        assert get_nested_value_with_identifiers(data, 'a["k=2"]') == [("[1]", {"k": 2})]

    def test_fallback_label_with_remaining_path(self) -> None:
        data = {"a": [{"k": 1}, {"k": 2}]}
        assert get_nested_value_with_identifiers(data, "a[*].k") == [("[0]", 1), ("[1]", 2)]

    def test_index_segment_before_wildcard(self) -> None:
        data = {"a": [{"x": 0}, {"b": [{"name": "n1", "v": 1}, {"name": "n2", "v": 2}]}]}
        assert get_nested_value_with_identifiers(data, "a[1].b[*].v") == [("n1", 1), ("n2", 2)]
        assert get_nested_value_with_identifiers(data, "a[1].b[*]") == [
            ("n1", {"name": "n1", "v": 1}),
            ("n2", {"name": "n2", "v": 2}),
        ]

    def test_custom_identifier_keys_apply_to_nested_wildcards(self) -> None:
        data = {"a": [{"id": "x", "b": [{"id": "y", "c": 1}, {"id": "z", "c": 2}]}]}
        assert get_nested_value_with_identifiers(data, "a[*].b[*].c", identifier_keys=("id",)) == [
            ("x/y", 1),
            ("x/z", 2),
        ]

    def test_path_without_wildcard_or_filter_raises_value_error(self) -> None:
        with pytest.raises(ValueError) as exc_info:
            get_nested_value_with_identifiers({"a": {"b": 1}}, "a.b")
        assert str(exc_info.value) == (
            "Path 'a.b' has no wildcard [*] or filter predicate segment; "
            "use get_nested_value() instead."
        )


class TestGetNestedValueWithIdentity:
    """Tests for get_nested_value_with_identity()."""

    def test_flat_wildcard_identity(self) -> None:
        data = {"vols": [{"name": "a", "size": 1}, {"name": "b", "size": 2}]}
        assert get_nested_value_with_identity(data, "vols[*].size") == [
            ("a", (("vols", 0),), 1),
            ("b", (("vols", 1),), 2),
        ]

    def test_filter_keeps_original_index(self) -> None:
        data = {"vols": [{"name": "a", "s": "on"}, {"name": "b", "s": "off"}]}
        assert get_nested_value_with_identity(data, 'vols["s=off"].name') == [
            ("b", (("vols", 1),), "b")
        ]

    def test_same_name_items_have_distinct_identities(self) -> None:
        data = {"vols": [{"name": "v", "size": 1}, {"name": "v", "size": 2}]}
        out = get_nested_value_with_identity(data, "vols[*].size")
        assert [o[0] for o in out] == ["v", "v"]
        assert out[0][1] != out[1][1]

    def test_nested_identity_includes_parent(self) -> None:
        data = {
            "svms": [
                {"name": "s1", "vols": [{"name": "v", "size": 1}]},
                {"name": "s2", "vols": [{"name": "v", "size": 2}]},
            ]
        }
        out = get_nested_value_with_identity(data, "svms[*].vols[*].size")
        assert out == [
            ("s1/v", (("svms", 0), ("svms[0].vols", 0)), 1),
            ("s2/v", (("svms", 1), ("svms[1].vols", 0)), 2),
        ]

    def test_different_arrays_never_share_identity(self) -> None:
        data = {"a": [{"name": "x"}], "b": [{"name": "x"}]}
        ia = get_nested_value_with_identity(data, "a[*].name")[0][1]
        ib = get_nested_value_with_identity(data, "b[*].name")[0][1]
        assert ia != ib

    def test_identifiers_wrapper_matches(self) -> None:
        data = {"vols": [{"name": "a", "size": 1}]}
        assert get_nested_value_with_identifiers(data, "vols[*].size") == [("a", 1)]
