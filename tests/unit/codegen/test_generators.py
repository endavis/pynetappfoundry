"""Tests for code generation (models, mappings, TOML overlays)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.codegen.adapters import ParsedEndpoint, ParsedField
from tools.codegen.generators import (
    _CLASS_NAME_OVERRIDES,
    _EXCLUDED_ENDPOINTS,
    _IDENTIFIER_FIELD_OVERRIDES,
    _SINGULAR_EXCEPTIONS,
    GENERATED_HEADER,
    _collect_all_leaves,
    _field_to_cache_attr,
    _has_typed_sub_fields,
    _path_to_class_name,
    _path_to_module_parts,
    _safe_attr_name,
    _schema_to_pascal,
    _singularize,
    _sub_model_name,
    count_path_placeholders,
    generate_init,
    generate_mapping,
    generate_model,
    generate_toml_overlay,
    is_fetchable_endpoint,
    resolve_class_name_collisions,
    resolve_multi_parent_link,
    resolve_parent_fields,
    resolve_parent_link,
    write_endpoint_files,
)

# ---------------------------------------------------------------------------
# Helper: build a simple ParsedEndpoint (tree structure)
# ---------------------------------------------------------------------------


def _make_endpoint(
    path: str = "/storage/volumes",
    fields: list[ParsedField] | None = None,
    expensive_patterns: list[str] | None = None,
    has_parent: bool = False,
    parent_path: str = "",
    schema_name: str = "volume",
) -> ParsedEndpoint:
    if fields is None:
        fields = [
            ParsedField(name="uuid", api_path="uuid", python_type="OntapUUID", is_uuid=True),
            ParsedField(name="name", api_path="name", python_type="str"),
            ParsedField(name="size", api_path="size", python_type="int", default=0),
            ParsedField(
                name="state", api_path="state", python_type="str", enum_values=["online", "offline"]
            ),
            # Nested object: tree structure (svm.name is a sub_field, NOT a sibling)
            ParsedField(
                name="svm",
                api_path="svm",
                python_type="object",
                is_object=True,
                sub_fields=[
                    ParsedField(name="name", api_path="svm.name", python_type="str"),
                ],
            ),
            ParsedField(
                name="tags",
                api_path="tags",
                python_type="list[str]",
                is_list=True,
                default=[],
            ),
        ]
    return ParsedEndpoint(
        path=path,
        schema_name=schema_name,
        fields=fields,
        expensive_patterns=expensive_patterns or [],
        has_parent=has_parent,
        parent_path=parent_path,
    )


# ---------------------------------------------------------------------------
# Naming utilities
# ---------------------------------------------------------------------------


class TestPathToModuleParts:
    def test_simple(self) -> None:
        assert _path_to_module_parts("/storage/volumes") == ["storage", "volumes"]

    def test_deep(self) -> None:
        assert _path_to_module_parts("/network/ip/interfaces") == ["network", "ip", "interfaces"]

    def test_hyphen_to_underscore(self) -> None:
        assert _path_to_module_parts("/network/ethernet/broadcast-domains") == [
            "network",
            "ethernet",
            "broadcast_domains",
        ]

    def test_skip_params(self) -> None:
        assert _path_to_module_parts("/svm/svms/{svm.uuid}/web") == ["svm", "svms", "web"]


class TestSchemaToPascal:
    def test_simple(self) -> None:
        assert _schema_to_pascal("volume") == "Volume"

    def test_snake_case(self) -> None:
        assert _schema_to_pascal("cloud_target") == "CloudTarget"

    def test_multi_segment(self) -> None:
        assert _schema_to_pascal("ip_interface") == "IpInterface"

    def test_single_word(self) -> None:
        assert _schema_to_pascal("svm") == "Svm"


class TestPathToClassName:
    def test_schema_name_with_api_prefix(self) -> None:
        """When schema_name is provided, use {ApiType}{SchemaName}."""
        assert _path_to_class_name("/storage/volumes", "volume", "ontap") == "OntapVolume"

    def test_schema_name_snake_case(self) -> None:
        assert _path_to_class_name("/cloud/targets", "cloud_target", "ontap") == "OntapCloudTarget"

    def test_schema_name_different_api_type(self) -> None:
        assert _path_to_class_name("/some/path", "node", "aiqum") == "AiqumNode"

    def test_inline_fallback_simple(self) -> None:
        """When schema_name is empty, fall back to URL-path-derived name with api prefix."""
        assert _path_to_class_name("/cluster", "", "ontap") == "OntapCluster"

    def test_inline_fallback_deep(self) -> None:
        assert (
            _path_to_class_name("/cluster/licensing/licenses", "", "ontap")
            == "OntapClusterLicensingLicense"
        )

    def test_inline_fallback_redundant_dedup(self) -> None:
        """Inline fallback still deduplicates redundant segments."""
        assert _path_to_class_name("/svm/svms", "", "ontap") == "OntapSvm"

    def test_inline_fallback_hyphen(self) -> None:
        assert (
            _path_to_class_name("/network/ethernet/broadcast-domains", "", "ontap")
            == "OntapNetworkEthernetBroadcastDomain"
        )

    def test_override_map_takes_precedence(self) -> None:
        """_CLASS_NAME_OVERRIDES should override the algorithm."""
        _CLASS_NAME_OVERRIDES["/test/override"] = "MyCustomName"
        try:
            assert _path_to_class_name("/test/override", "test", "ontap") == "MyCustomName"
        finally:
            del _CLASS_NAME_OVERRIDES["/test/override"]

    @pytest.mark.parametrize(
        ("path", "schema", "expected"),
        [
            ("/storage/snaplock/litigations", "snaplock_litigation_get", "OntapSnaplockLitigation"),
            (
                "/storage/snaplock/file-fingerprints",
                "snaplock_file_fingerprint_get",
                "OntapSnaplockFileFingerprint",
            ),
        ],
    )
    def test_snaplock_collection_names_pinned(self, path: str, schema: str, expected: str) -> None:
        """Collection schemas are named ``*_get``; overrides keep the public names (#934)."""
        assert _path_to_class_name(path, schema, "ontap") == expected

    def test_ems_filter_collection_name_pinned(self) -> None:
        """The ``ems_filter_response`` collection keeps the name ``OntapEmsFilter`` (#932)."""
        assert (
            _path_to_class_name("/support/ems/filters", "ems_filter_response", "ontap")
            == "OntapEmsFilter"
        )

    def test_default_api_type(self) -> None:
        """Default api_type is ontap."""
        assert _path_to_class_name("/storage/volumes", "volume") == "OntapVolume"


class TestSingularize:
    def test_regular_plural(self) -> None:
        assert _singularize("volumes") == "volume"

    def test_ies(self) -> None:
        assert _singularize("policies") == "policy"

    def test_ses(self) -> None:
        assert _singularize("addresses") == "address"

    def test_already_singular(self) -> None:
        assert _singularize("web") == "web"

    def test_double_s(self) -> None:
        assert _singularize("access") == "access"

    def test_exception_dns(self) -> None:
        assert _singularize("dns") == "dns"

    def test_exception_licenses(self) -> None:
        assert _singularize("licenses") == "license"

    def test_exception_chassis(self) -> None:
        assert _singularize("chassis") == "chassis"

    def test_exception_flexcaches(self) -> None:
        assert _singularize("flexcaches") == "flexcache"

    def test_exception_status(self) -> None:
        assert _singularize("status") == "status"

    def test_exception_alias(self) -> None:
        assert _singularize("alias") == "alias"

    def test_exception_bus(self) -> None:
        assert _singularize("bus") == "bus"

    def test_exception_nfs(self) -> None:
        assert _singularize("nfs") == "nfs"

    def test_exception_cifs(self) -> None:
        assert _singularize("cifs") == "cifs"

    def test_all_exceptions_covered(self) -> None:
        """Every entry in _SINGULAR_EXCEPTIONS should produce the expected value."""
        for plural, expected in _SINGULAR_EXCEPTIONS.items():
            assert _singularize(plural) == expected, f"_singularize({plural!r}) != {expected!r}"


class TestFieldToCacheAttr:
    def test_simple(self) -> None:
        f = ParsedField(name="name", api_path="name")
        assert _field_to_cache_attr(f) == "name"

    def test_nested(self) -> None:
        """Nested fields use dot-path cache_attr."""
        f = ParsedField(name="name", api_path="svm.name")
        assert _field_to_cache_attr(f) == "svm.name"

    def test_deep_nested(self) -> None:
        f = ParsedField(name="name", api_path="nas.export_policy.name")
        assert _field_to_cache_attr(f) == "nas.export_policy.name"


# ---------------------------------------------------------------------------
# Field selection
# ---------------------------------------------------------------------------


class TestCollectAllLeaves:
    """Tests for _collect_all_leaves (tree-walking)."""

    def test_collects_from_tree(self) -> None:
        fields = [
            ParsedField(name="uuid", api_path="uuid"),
            ParsedField(
                name="svm",
                api_path="svm",
                is_object=True,
                sub_fields=[
                    ParsedField(name="name", api_path="svm.name"),
                    ParsedField(name="uuid", api_path="svm.uuid"),
                ],
            ),
        ]
        leaves = _collect_all_leaves(fields)
        paths = {f.api_path for f in leaves}
        assert paths == {"uuid", "svm.name", "svm.uuid"}

    def test_deep_nesting(self) -> None:
        fields = [
            ParsedField(
                name="location",
                api_path="location",
                is_object=True,
                sub_fields=[
                    ParsedField(
                        name="home_node",
                        api_path="location.home_node",
                        is_object=True,
                        sub_fields=[
                            ParsedField(name="name", api_path="location.home_node.name"),
                        ],
                    ),
                ],
            ),
        ]
        leaves = _collect_all_leaves(fields)
        assert len(leaves) == 1
        assert leaves[0].api_path == "location.home_node.name"

    def test_includes_list_objects(self) -> None:
        fields = [
            ParsedField(
                name="aggregates",
                api_path="aggregates",
                is_list=True,
                is_object=True,
                sub_fields=[
                    ParsedField(name="name", api_path="aggregates.name"),
                ],
            ),
        ]
        leaves = _collect_all_leaves(fields)
        assert len(leaves) == 1
        assert leaves[0].api_path == "aggregates"


# ---------------------------------------------------------------------------
# Model generation
# ---------------------------------------------------------------------------


class TestGenerateModel:
    @pytest.mark.parametrize("api_type", ["ontap", "dii", "aiqum"])
    def test_every_api_uses_the_shared_base(self, api_type: str) -> None:
        code = generate_model(_make_endpoint(), api_type)
        assert "AiqumModel" not in code
        assert "(OntapModel):" in code

    def test_basic_structure(self) -> None:
        ep = _make_endpoint()
        code = generate_model(ep)
        assert "class OntapVolume(OntapModel):" in code
        assert "from pynetappfoundry.models._base import OntapModel" in code

    def test_uuid_import(self) -> None:
        ep = _make_endpoint()
        code = generate_model(ep)
        assert "OntapUUID" in code

    def test_list_field_uses_field_factory(self) -> None:
        ep = _make_endpoint()
        code = generate_model(ep)
        assert "Field(default_factory=list)" in code
        assert "from pydantic import Field" in code

    def test_nested_sub_model_generated(self) -> None:
        """Object fields produce nested sub-model classes."""
        ep = _make_endpoint()
        code = generate_model(ep)
        assert "class OntapVolumeSvm(OntapModel):" in code
        # Parent field typed as sub-model with default_factory
        assert "svm: OntapVolumeSvm = Field(default_factory=OntapVolumeSvm)" in code

    def test_sub_model_has_leaf_fields(self) -> None:
        """Sub-model class has the leaf field attributes."""
        ep = _make_endpoint()
        code = generate_model(ep)
        # The sub-model should have 'name' attribute
        lines = code.split("\n")
        # Find the sub-model section
        in_sub = False
        sub_fields: list[str] = []
        for line in lines:
            if "class OntapVolumeSvm" in line:
                in_sub = True
                continue
            if in_sub:
                if line.startswith("class ") or (line == "" and sub_fields):
                    break
                if line.strip() and not line.strip().startswith('"""'):
                    sub_fields.append(line.strip())
        assert any("name: str" in f for f in sub_fields)

    def test_no_flat_svm_name(self) -> None:
        """Flat field names like svm_name should NOT appear on the parent model."""
        ep = _make_endpoint()
        code = generate_model(ep)
        # Check that svm_name is not on the parent class
        lines = code.split("\n")
        in_parent = False
        for line in lines:
            if "class OntapVolume(OntapModel):" in line:
                in_parent = True
                continue
            if in_parent and "svm_name" in line:
                raise AssertionError("svm_name should not appear on the parent model")


# ---------------------------------------------------------------------------
# Mapping generation
# ---------------------------------------------------------------------------


class TestGenerateMapping:
    def test_singleton_emits_response_shape(self) -> None:
        ep = _make_endpoint()
        ep.response_shape = "singleton"
        code = generate_mapping(ep)
        assert 'response_shape="singleton"' in code
        assert "records_path=" not in code

    def test_required_query_params_are_emitted(self) -> None:
        ep = _make_endpoint()
        ep.required_query_params = ("address", "port")
        assert 'required_query_params=("address", "port",),' in generate_mapping(ep)

    def test_no_required_query_params_emits_nothing(self) -> None:
        assert "required_query_params" not in generate_mapping(_make_endpoint())

    def test_envelope_emits_no_response_shape(self) -> None:
        code = generate_mapping(_make_endpoint())
        assert "response_shape" not in code
        assert "records_path=" not in code

    def test_basic_structure(self) -> None:
        ep = _make_endpoint()
        code = generate_mapping(ep)
        assert "ONTAPVOLUME_MAPPING = TypeMapping(" in code
        assert 'name="OntapVolume"' in code
        assert "model_class=OntapVolume" in code

    def test_field_mappings_use_dot_path_cache_attr(self) -> None:
        """cache_attr values should be dot-paths for nested fields."""
        ep = _make_endpoint()
        code = generate_mapping(ep)
        assert 'cache_attr="svm.name"' in code
        # api_path is omitted when it matches cache_attr (auto-defaults via __post_init__)
        assert 'api_path="svm.name"' not in code

    def test_expensive_fields_in_endpoint(self) -> None:
        fields = [
            ParsedField(name="name", api_path="name"),
            ParsedField(
                name="analytics",
                api_path="analytics",
                python_type="object",
                is_object=True,
                sub_fields=[
                    ParsedField(
                        name="state",
                        api_path="analytics.state",
                        requires_explicit_fetch=True,
                    ),
                ],
            ),
        ]
        ep = _make_endpoint(fields=fields, expensive_patterns=["analytics.*"])
        code = generate_mapping(ep)
        assert "requires_explicit_fetch=True" in code

    def test_parent_mapping_with_schema_lookup(self) -> None:
        ep = _make_endpoint(
            path="/svm/svms/{svm.uuid}/web",
            has_parent=True,
            parent_path="/svm/svms",
            schema_name="web",
            fields=[
                ParsedField(name="enabled", api_path="enabled", python_type="bool", default=False)
            ],
        )
        # Provide schema_lookup so parent path resolves correctly
        schema_lookup = {"/svm/svms": "svm"}
        code = generate_mapping(ep, schema_lookup=schema_lookup)
        assert 'parent_mapping="OntapSvm"' in code
        assert 'parent_id_field="uuid"' in code

    def test_parent_mapping_omitted_without_schema_lookup(self) -> None:
        """Without a schema_lookup confirming parent resolvability, omit parent_mapping.

        Previously the generator emitted a URL-path-derived
        ``parent_mapping`` even when nothing confirmed the parent would
        actually register under that name.  Issue #603 tightens this:
        orphan child endpoints (no sibling collection that registers
        under the expected class name) get ``parent_mapping`` omitted
        rather than pointing to a nonexistent class.
        """
        ep = _make_endpoint(
            path="/svm/svms/{svm.uuid}/web",
            has_parent=True,
            parent_path="/svm/svms",
            schema_name="web",
            fields=[
                ParsedField(name="enabled", api_path="enabled", python_type="bool", default=False)
            ],
        )
        # No schema_lookup — can't confirm parent, so parent_mapping must be omitted.
        code = generate_mapping(ep)
        assert "parent_mapping=" not in code
        assert "parent_id_field=" not in code

    def test_registry_call(self) -> None:
        ep = _make_endpoint()
        code = generate_mapping(ep)
        assert 'model_registry.register_mapping("OntapVolume"' in code

    def test_identifier_field_emitted_when_set(self) -> None:
        """identifier_field on the endpoint emits a line in TypeMapping."""
        ep = _make_endpoint()
        ep.identifier_field = "uuid"
        code = generate_mapping(ep)
        assert 'identifier_field="uuid"' in code
        # Line should sit right after api_type
        api_type_pos = code.index('api_type="ontap",')
        ident_pos = code.index('identifier_field="uuid",')
        fields_pos = code.index("fields=(")
        assert api_type_pos < ident_pos < fields_pos

    def test_identifier_field_omitted_when_none(self) -> None:
        """identifier_field=None leaves the line out entirely."""
        ep = _make_endpoint()
        ep.identifier_field = None
        code = generate_mapping(ep)
        assert "identifier_field" not in code

    def test_custom_identifier_field_name(self) -> None:
        """identifier_field preserves the exact parameter name."""
        ep = _make_endpoint()
        ep.identifier_field = "id"
        code = generate_mapping(ep)
        assert 'identifier_field="id"' in code


class TestGenerateMappingTomlMirroring:
    """Tests for the ``existing_toml_path`` TOML-mirroring behavior."""

    def test_mirrors_cache_strategy_realtime(self, tmp_path: Path) -> None:
        fields = [
            ParsedField(name="foo", api_path="foo", python_type="int", default=0),
        ]
        ep = _make_endpoint(fields=fields)

        toml = tmp_path / "volumes.toml"
        toml.write_text(
            '[endpoint]\npath = "/storage/volumes"\n\n[fields.foo]\ncache_strategy = "realtime"\n'
        )

        code = generate_mapping(ep, existing_toml_path=toml)
        assert 'cache_strategy="realtime"' in code

    def test_mirrors_requires_explicit_fetch(self, tmp_path: Path) -> None:
        fields = [
            ParsedField(name="foo", api_path="foo", python_type="int", default=0),
        ]
        ep = _make_endpoint(fields=fields)

        toml = tmp_path / "volumes.toml"
        toml.write_text(
            '[endpoint]\npath = "/storage/volumes"\n\n'
            "[fields.foo]\nrequires_explicit_fetch = true\n"
        )

        code = generate_mapping(ep, existing_toml_path=toml)
        assert "requires_explicit_fetch=True" in code

    def test_default_cache_strategy_omitted(self, tmp_path: Path) -> None:
        """cache_strategy='cache' (the default) is NOT emitted."""
        fields = [
            ParsedField(name="foo", api_path="foo", python_type="int", default=0),
        ]
        ep = _make_endpoint(fields=fields)

        toml = tmp_path / "volumes.toml"
        toml.write_text(
            '[endpoint]\npath = "/storage/volumes"\n\n[fields.foo]\ncache_strategy = "cache"\n'
        )

        code = generate_mapping(ep, existing_toml_path=toml)
        assert "cache_strategy=" not in code

    def test_no_toml_emits_defaults(self) -> None:
        """No existing_toml_path → behavior matches the old code path."""
        fields = [
            ParsedField(name="foo", api_path="foo", python_type="int", default=0),
        ]
        ep = _make_endpoint(fields=fields)
        code = generate_mapping(ep, existing_toml_path=None)
        assert "cache_strategy=" not in code
        assert "requires_explicit_fetch=" not in code

    def test_missing_toml_file_emits_defaults(self, tmp_path: Path) -> None:
        """Non-existent path → silent fallback to defaults (no error)."""
        fields = [
            ParsedField(name="foo", api_path="foo", python_type="int", default=0),
        ]
        ep = _make_endpoint(fields=fields)
        bogus = tmp_path / "does-not-exist.toml"
        code = generate_mapping(ep, existing_toml_path=bogus)
        assert "cache_strategy=" not in code

    def test_missing_fields_table_emits_defaults(self, tmp_path: Path) -> None:
        """TOML present but no [fields] table → defaults emitted silently."""
        fields = [
            ParsedField(name="foo", api_path="foo", python_type="int", default=0),
        ]
        ep = _make_endpoint(fields=fields)
        toml = tmp_path / "volumes.toml"
        toml.write_text('[endpoint]\npath = "/storage/volumes"\n')
        code = generate_mapping(ep, existing_toml_path=toml)
        assert "cache_strategy=" not in code

    def test_malformed_toml_silent_fallback(self, tmp_path: Path) -> None:
        """Malformed TOML falls back to defaults silently (no raise)."""
        fields = [
            ParsedField(name="foo", api_path="foo", python_type="int", default=0),
        ]
        ep = _make_endpoint(fields=fields)
        toml = tmp_path / "volumes.toml"
        toml.write_text("this is not = valid = toml [[[[")
        code = generate_mapping(ep, existing_toml_path=toml)
        # Must not raise — and emits defaults
        assert "cache_strategy=" not in code

    def test_toml_only_one_of_two_fields(self, tmp_path: Path) -> None:
        """TOML declares a custom strategy for one field; others stay default."""
        fields = [
            ParsedField(name="foo", api_path="foo", python_type="int", default=0),
            ParsedField(name="bar", api_path="bar", python_type="int", default=0),
        ]
        ep = _make_endpoint(fields=fields)
        toml = tmp_path / "volumes.toml"
        toml.write_text(
            '[endpoint]\npath = "/storage/volumes"\n\n'
            '[fields.foo]\ncache_strategy = "realtime"\n\n'
            '[fields.bar]\ncache_strategy = "cache"\n'
        )
        code = generate_mapping(ep, existing_toml_path=toml)
        # foo gets realtime; bar stays default (omitted)
        assert 'cache_strategy="realtime"' in code
        # Only one emission
        assert code.count("cache_strategy=") == 1


# ---------------------------------------------------------------------------
# Init generation
# ---------------------------------------------------------------------------


class TestGenerateInit:
    def test_exports_class(self) -> None:
        ep = _make_endpoint()
        code = generate_init(ep)
        assert "from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume" in code
        assert '__all__ = ["OntapVolume"]' in code


# ---------------------------------------------------------------------------
# TOML overlay
# ---------------------------------------------------------------------------


class TestGenerateTomlOverlay:
    def test_basic_structure(self) -> None:
        ep = _make_endpoint()
        toml = generate_toml_overlay(ep)
        assert "[endpoint]" in toml
        assert 'path = "/storage/volumes"' in toml
        # Dot-path keys in TOML need quoting
        assert 'cache_strategy = "cache"' in toml
        assert 'class_name = "OntapVolume"' in toml

    def test_expensive_field_marked(self) -> None:
        fields = [
            ParsedField(
                name="stats",
                api_path="stats",
                python_type="int",
                default=0,
                requires_explicit_fetch=True,
            ),
        ]
        ep = _make_endpoint(fields=fields)
        toml = generate_toml_overlay(ep)
        assert "requires_explicit_fetch = true" in toml

    def test_preserves_existing_edits(self, tmp_path: Path) -> None:
        fields = [
            ParsedField(name="name", api_path="name"),
            ParsedField(name="size", api_path="size", python_type="int", default=0),
        ]
        ep = _make_endpoint(fields=fields)

        # Write initial overlay with dot-path key
        existing = tmp_path / "overlay.toml"
        existing.write_text(
            '[endpoint]\npath = "/storage/volumes"\n\n[fields.name]\ncache_strategy = "realtime"\n'
        )

        toml = generate_toml_overlay(ep, existing)
        # User's "realtime" edit should be preserved
        assert '"realtime"' in toml
        # New field should get default
        assert "[fields.size]" in toml

    def test_migrates_flat_keys_to_dot_path(self, tmp_path: Path) -> None:
        """Existing flat-key overlays should be migrated to dot-path keys."""
        fields = [
            ParsedField(
                name="svm",
                api_path="svm",
                python_type="object",
                is_object=True,
                sub_fields=[
                    ParsedField(name="name", api_path="svm.name"),
                ],
            ),
        ]
        ep = _make_endpoint(fields=fields)

        # Write initial overlay with old flat key
        existing = tmp_path / "overlay.toml"
        existing.write_text(
            '[endpoint]\npath = "/storage/volumes"\n\n'
            '[fields.svm_name]\ncache_strategy = "realtime"\n'
        )

        toml = generate_toml_overlay(ep, existing)
        # Old flat key should be migrated, user edit preserved
        assert '"realtime"' in toml

    def test_warns_removed_fields(self, tmp_path: Path) -> None:
        fields = [ParsedField(name="name", api_path="name")]
        ep = _make_endpoint(fields=fields)

        existing = tmp_path / "overlay.toml"
        existing.write_text(
            '[endpoint]\npath = "/test"\n\n[fields.old_field]\ncache_strategy = "cache"\n'
        )

        toml = generate_toml_overlay(ep, existing)
        assert "old_field" in toml  # listed in _removed_fields


# ---------------------------------------------------------------------------
# Full file write
# ---------------------------------------------------------------------------


class TestWriteEndpointFiles:
    def test_creates_directory_tree(self, tmp_path: Path) -> None:
        ep = _make_endpoint()
        cache_dir = tmp_path / "cache"
        models_dir = tmp_path / "models"
        written = write_endpoint_files(ep, cache_dir, models_dir=models_dir)

        # Model files go into models/
        assert (models_dir / "ontap" / "storage" / "volumes" / "model.py").exists()
        assert (models_dir / "ontap" / "storage" / "volumes" / "__init__.py").exists()
        # Cache files go into cache/
        assert (cache_dir / "ontap" / "storage" / "volumes" / "mapping.py").exists()
        assert (cache_dir / "ontap" / "storage" / "volumes" / "volumes.toml").exists()
        assert len(written) == 4

    def test_intermediate_init_files(self, tmp_path: Path) -> None:
        ep = _make_endpoint(
            path="/network/ip/interfaces",
            schema_name="ip_interface",
            fields=[
                ParsedField(name="name", api_path="name"),
            ],
        )
        cache_dir = tmp_path / "cache"
        models_dir = tmp_path / "models"
        write_endpoint_files(ep, cache_dir, models_dir=models_dir)

        # Intermediate __init__.py in both trees
        assert (models_dir / "ontap" / "network" / "__init__.py").exists()
        assert (models_dir / "ontap" / "network" / "ip" / "__init__.py").exists()
        assert (cache_dir / "ontap" / "network" / "__init__.py").exists()
        assert (cache_dir / "ontap" / "network" / "ip" / "__init__.py").exists()

    def test_generated_model_is_valid_python(self, tmp_path: Path) -> None:
        ep = _make_endpoint()
        cache_dir = tmp_path / "cache"
        models_dir = tmp_path / "models"
        write_endpoint_files(ep, cache_dir, models_dir=models_dir)

        model_code = (models_dir / "ontap" / "storage" / "volumes" / "model.py").read_text()
        # Should compile without syntax errors
        compile(model_code, "model.py", "exec")

    def test_generated_mapping_is_valid_python(self, tmp_path: Path) -> None:
        ep = _make_endpoint()
        cache_dir = tmp_path / "cache"
        models_dir = tmp_path / "models"
        write_endpoint_files(ep, cache_dir, models_dir=models_dir)

        mapping_code = (cache_dir / "ontap" / "storage" / "volumes" / "mapping.py").read_text()
        compile(mapping_code, "mapping.py", "exec")

    def test_schema_lookup_passed_to_mapping(self, tmp_path: Path) -> None:
        """Verify schema_lookup is used for parent resolution in generated mappings."""
        ep = _make_endpoint(
            path="/svm/svms/{svm.uuid}/web",
            has_parent=True,
            parent_path="/svm/svms",
            schema_name="web",
            fields=[
                ParsedField(name="enabled", api_path="enabled", python_type="bool", default=False)
            ],
        )
        schema_lookup = {"/svm/svms": "svm"}
        cache_dir = tmp_path / "cache"
        models_dir = tmp_path / "models"
        write_endpoint_files(ep, cache_dir, schema_lookup=schema_lookup, models_dir=models_dir)

        mapping_code = (cache_dir / "ontap" / "svm" / "svms" / "web" / "mapping.py").read_text()
        assert 'parent_mapping="OntapSvm"' in mapping_code

    def test_no_orphan_dirs_under_output_dir(self, tmp_path: Path) -> None:
        """Only the api_type subdirectory should exist under each output dir."""
        ep = _make_endpoint()
        cache_dir = tmp_path / "cache"
        models_dir = tmp_path / "models"
        write_endpoint_files(ep, cache_dir, models_dir=models_dir)

        cache_subdirs = [p.name for p in cache_dir.iterdir() if p.is_dir()]
        assert cache_subdirs == ["ontap"]
        models_subdirs = [p.name for p in models_dir.iterdir() if p.is_dir()]
        assert models_subdirs == ["ontap"]

    def test_custom_api_type(self, tmp_path: Path) -> None:
        """Files should land under the custom api_type subdirectory."""
        ep = _make_endpoint()
        cache_dir = tmp_path / "cache"
        models_dir = tmp_path / "models"
        write_endpoint_files(ep, cache_dir, api_type="aiqum", models_dir=models_dir)

        # Model files in models/
        assert (models_dir / "aiqum" / "storage" / "volumes" / "model.py").exists()
        assert (models_dir / "aiqum" / "storage" / "volumes" / "__init__.py").exists()
        # Mapping files in cache/
        assert (cache_dir / "aiqum" / "storage" / "volumes" / "mapping.py").exists()
        # No ontap directory should exist
        assert not (cache_dir / "ontap").exists()
        assert not (models_dir / "ontap").exists()


# ---------------------------------------------------------------------------
# Sub-model helpers
# ---------------------------------------------------------------------------


class TestSubModelName:
    def test_basic(self) -> None:
        """Array-of-objects singularizes the field name."""
        f = ParsedField(name="copies", api_path="copies", is_list=True, is_object=True)
        assert _sub_model_name("OntapSnapshotPolicy", f) == "OntapSnapshotPolicyCopy"

    def test_underscored_field(self) -> None:
        f = ParsedField(name="ip_ranges", api_path="ip_ranges", is_list=True, is_object=True)
        assert _sub_model_name("OntapIpSubnet", f) == "OntapIpSubnetIpRange"

    def test_nested_object(self) -> None:
        """Non-list objects don't singularize."""
        f = ParsedField(name="svm", api_path="svm", is_object=True, is_list=False)
        assert _sub_model_name("OntapVolume", f) == "OntapVolumeSvm"


class TestHasTypedSubFields:
    def test_true_for_list_object_with_sub_fields(self) -> None:
        f = ParsedField(
            name="copies",
            api_path="copies",
            is_list=True,
            is_object=True,
            sub_fields=[
                ParsedField(name="count", api_path="copies.count", python_type="int", default=0)
            ],
        )
        assert _has_typed_sub_fields(f) is True

    def test_false_for_list_without_sub_fields(self) -> None:
        f = ParsedField(name="tags", api_path="tags", is_list=True, is_object=False)
        assert _has_typed_sub_fields(f) is False

    def test_false_for_empty_sub_fields(self) -> None:
        f = ParsedField(name="copies", api_path="copies", is_list=True, is_object=True)
        assert _has_typed_sub_fields(f) is False

    def test_false_for_only_object_sub_fields(self) -> None:
        """If all sub_fields are pure objects (no leaves), return False."""
        f = ParsedField(
            name="copies",
            api_path="copies",
            is_list=True,
            is_object=True,
            sub_fields=[
                ParsedField(name="nested", api_path="copies.nested", is_object=True),
            ],
        )
        assert _has_typed_sub_fields(f) is False


# ---------------------------------------------------------------------------
# Nested sub-model generation
# ---------------------------------------------------------------------------


def _make_endpoint_with_sub_model(
    path: str = "/storage/snapshot-policies",
) -> ParsedEndpoint:
    """Build an endpoint with an array-of-objects field for sub-model testing."""
    copy_sub_fields = [
        ParsedField(name="count", api_path="copies.count", python_type="int", default=0),
        ParsedField(
            name="schedule",
            api_path="copies.schedule",
            python_type="object",
            is_object=True,
            sub_fields=[
                ParsedField(name="name", api_path="copies.schedule.name", python_type="str"),
            ],
        ),
    ]
    return ParsedEndpoint(
        path=path,
        schema_name="snapshot_policy",
        fields=[
            ParsedField(name="uuid", api_path="uuid", python_type="OntapUUID", is_uuid=True),
            ParsedField(name="name", api_path="name", python_type="str"),
            ParsedField(
                name="copies",
                api_path="copies",
                python_type="list[dict[str, Any]]",
                is_list=True,
                is_object=True,
                default=[],
                sub_fields=copy_sub_fields,
            ),
        ],
    )


class TestGenerateModelSubModel:
    def test_sub_model_class_generated(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_model(ep)
        assert "class OntapSnapshotPolicyCopy(OntapModel):" in code

    def test_sub_model_before_parent(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_model(ep)
        sub_pos = code.index("class OntapSnapshotPolicyCopy")
        parent_pos = code.index("class OntapSnapshotPolicy(OntapModel)")
        assert sub_pos < parent_pos

    def test_parent_field_typed_with_sub_model(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_model(ep)
        assert "copies: list[OntapSnapshotPolicyCopy]" in code

    def test_no_any_import_when_all_sub_models_typed(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_model(ep)
        assert "from typing import Any" not in code

    def test_sub_model_has_leaf_fields(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_model(ep)
        assert "    count: int = 0" in code

    def test_valid_python(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_model(ep)
        compile(code, "model.py", "exec")


class TestGenerateMappingSubModel:
    def test_transform_function_generated(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_mapping(ep)
        assert "def _transform_" not in code
        assert "OntapSnapshotPolicyCopy(**item)" not in code
        assert "item_model=OntapSnapshotPolicyCopy" in code

    def test_field_mapping_uses_transform(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_mapping(ep)
        assert "item_model=OntapSnapshotPolicyCopy" in code
        assert "transform=" not in code

    def test_sub_model_field_emits_transform(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_mapping(ep)
        # api_path omitted when it matches cache_attr (auto-defaults via __post_init__)
        assert 'api_path="copies"' not in code
        assert "item_model=OntapSnapshotPolicyCopy" in code

    def test_sub_model_imported(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_mapping(ep)
        assert "OntapSnapshotPolicyCopy" in code

    def test_no_any_or_get_nested_value_import(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_mapping(ep)
        assert "from typing import Any" not in code
        assert "get_nested_value" not in code

    def test_single_blank_line_after_imports(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_mapping(ep)
        assert ")\n\nONTAP" in code
        assert ")\n\n\nONTAP" not in code

    def test_nested_array_emits_item_model_without_helpers(self) -> None:
        ep = ParsedEndpoint(
            path="/some/path",
            schema_name="",
            fields=[
                ParsedField(
                    name="outer",
                    api_path="outer",
                    python_type="dict[str, Any]",
                    is_object=True,
                    sub_fields=[
                        ParsedField(
                            name="items",
                            api_path="outer.items",
                            python_type="list[dict[str, Any]]",
                            is_list=True,
                            is_object=True,
                            default=[],
                            sub_fields=[ParsedField(name="name", api_path="outer.items.name")],
                        ),
                    ],
                ),
            ],
        )
        code = generate_mapping(ep, api_type="ontap")
        assert 'cache_attr="outer.items"' in code
        assert "item_model=" in code
        assert "def _transform_" not in code
        assert "get_nested_value" not in code

    def test_keyword_named_array_keeps_api_path_with_item_model(self) -> None:
        ep = ParsedEndpoint(
            path="/some/path",
            schema_name="",
            fields=[
                ParsedField(
                    name="type",
                    api_path="type",
                    python_type="list[dict[str, Any]]",
                    is_list=True,
                    is_object=True,
                    default=[],
                    sub_fields=[ParsedField(name="name", api_path="type.name")],
                ),
            ],
        )
        code = generate_mapping(ep, api_type="ontap")
        assert 'api_path="type"' in code
        assert "item_model=" in code

    def test_valid_python(self) -> None:
        ep = _make_endpoint_with_sub_model()
        code = generate_mapping(ep)
        compile(code, "mapping.py", "exec")


# ---------------------------------------------------------------------------
# _safe_attr_name
# ---------------------------------------------------------------------------


class TestSafeAttrName:
    """Direct tests for _safe_attr_name."""

    def test_python_keyword(self) -> None:
        assert _safe_attr_name("class") == "class_"

    def test_pydantic_reserved(self) -> None:
        assert _safe_attr_name("model_config") == "model_config_"

    def test_unreserved(self) -> None:
        assert _safe_attr_name("name") == "name"

    def test_compound_not_reserved(self) -> None:
        assert _safe_attr_name("space_metadata") == "space_metadata"

    def test_leading_digit_gets_n_prefix(self) -> None:
        assert _safe_attr_name("95th_percentile") == "n95th_percentile"
        assert _safe_attr_name("used_95th_percentile") == "used_95th_percentile"

    def test_leading_digit_field_keeps_api_path(self) -> None:
        field = ParsedField(name="95th_percentile", api_path="iops.95th_percentile", default=0.0)
        assert _field_to_cache_attr(field) == "iops.n95th_percentile"
        assert field.api_path == "iops.95th_percentile"


# ---------------------------------------------------------------------------
# Shared-schema naming (issue #603)
# ---------------------------------------------------------------------------


class TestPathToClassNameSharedSchemas:
    """Tests for the ``shared_schemas`` disambiguation rule (ADR-0008, #603).

    When a schema is referenced by more than one endpoint, naming the
    class after the schema causes registry collisions.  ``shared_schemas``
    instructs :func:`_path_to_class_name` to fall back to the URL-path
    derivation for those cases.
    """

    def test_empty_shared_schemas_uses_schema_name(self) -> None:
        """Default empty shared_schemas → legacy schema-derived behavior."""
        assert (
            _path_to_class_name("/assets/storages/count", "Count", "dii", shared_schemas=set())
            == "DiiCount"
        )

    def test_schema_not_in_shared_uses_schema_name(self) -> None:
        """Schema unique to its endpoint → schema-derived name."""
        assert (
            _path_to_class_name(
                "/assets/storages", "Storage", "dii", shared_schemas={"Count", "Annotation"}
            )
            == "DiiStorage"
        )

    def test_shared_schema_uses_url_path(self) -> None:
        """Shared schema → URL-path-derived name avoids collision."""
        assert (
            _path_to_class_name("/assets/storages/count", "Count", "dii", shared_schemas={"Count"})
            == "DiiAssetsStoragesCount"
        )

    def test_shared_schema_different_path_yields_different_name(self) -> None:
        """Two endpoints sharing a schema get distinct class names."""
        a = _path_to_class_name("/assets/storages/count", "Count", "dii", shared_schemas={"Count"})
        b = _path_to_class_name("/assets/fabrics/count", "Count", "dii", shared_schemas={"Count"})
        assert a != b
        assert a == "DiiAssetsStoragesCount"
        assert b == "DiiAssetsFabricsCount"

    def test_shared_schemas_frozen_set_accepted(self) -> None:
        """frozenset is also accepted (default parameter)."""
        assert (
            _path_to_class_name("/a/b/count", "Count", "dii", shared_schemas=frozenset({"Count"}))
            == "DiiABCount"
        )

    def test_override_still_wins_over_shared_schema(self) -> None:
        """_CLASS_NAME_OVERRIDES takes precedence regardless of shared_schemas."""
        _CLASS_NAME_OVERRIDES["/shared/override"] = "OverrideWins"
        try:
            assert (
                _path_to_class_name("/shared/override", "Count", "dii", shared_schemas={"Count"})
                == "OverrideWins"
            )
        finally:
            del _CLASS_NAME_OVERRIDES["/shared/override"]


class TestGenerateMappingSharedSchemas:
    """Tests that ``generate_mapping`` threads ``shared_schemas`` through."""

    def test_shared_schema_generates_path_derived_class_name(self) -> None:
        """Shared schema → mapping name / class reference use the URL path."""
        ep = ParsedEndpoint(
            path="/assets/storages/count",
            schema_name="Count",
            fields=[ParsedField(name="value", api_path="value", python_type="int", default=0)],
        )
        code = generate_mapping(ep, api_type="dii", shared_schemas={"Count"})
        assert 'name="DiiAssetsStoragesCount"' in code
        assert "model_class=DiiAssetsStoragesCount" in code
        assert 'register_mapping("DiiAssetsStoragesCount"' in code
        # The colliding schema-derived name must NOT appear
        assert "DiiCount" not in code

    def test_unique_schema_generates_schema_derived_class_name(self) -> None:
        """Schema not in shared_schemas → schema-derived name (legacy)."""
        ep = ParsedEndpoint(
            path="/assets/storages/count",
            schema_name="Count",
            fields=[ParsedField(name="value", api_path="value", python_type="int", default=0)],
        )
        code = generate_mapping(ep, api_type="dii", shared_schemas=set())
        assert 'name="DiiCount"' in code
        assert "DiiAssetsStoragesCount" not in code


class TestGenerateModelSharedSchemas:
    """``generate_model`` must use the same disambiguated class name."""

    def test_shared_schema_model_uses_url_path(self) -> None:
        ep = ParsedEndpoint(
            path="/assets/fabrics/count",
            schema_name="Count",
            fields=[ParsedField(name="value", api_path="value", python_type="int", default=0)],
        )
        code = generate_model(ep, api_type="dii", shared_schemas={"Count"})
        assert "class DiiAssetsFabricsCount(OntapModel):" in code
        assert "class DiiCount" not in code


# ---------------------------------------------------------------------------
# Infrastructure fixes 2-6 (issue #603)
# ---------------------------------------------------------------------------


class TestFieldsSuffixOntapOnly:
    """Gap 2: ``?fields=*`` should only be emitted for api_type='ontap'."""

    def test_ontap_has_fields_suffix(self) -> None:
        ep = _make_endpoint()
        code = generate_mapping(ep, api_type="ontap")
        assert 'api_endpoint="/storage/volumes?fields=*"' in code

    def test_dii_no_fields_suffix(self) -> None:
        ep = _make_endpoint(path="/assets/storages", schema_name="Storage")
        code = generate_mapping(ep, api_type="dii")
        assert 'api_endpoint="/assets/storages"' in code
        assert "?fields=*" not in code

    def test_aiqum_no_fields_suffix(self) -> None:
        ep = _make_endpoint(path="/datacenter/cluster/clusters", schema_name="cluster")
        code = generate_mapping(ep, api_type="aiqum")
        assert 'api_endpoint="/datacenter/cluster/clusters"' in code
        assert "?fields=*" not in code

    def test_occm_no_fields_suffix(self) -> None:
        ep = _make_endpoint(path="/occm/accounts", schema_name="account")
        code = generate_mapping(ep, api_type="occm")
        assert 'api_endpoint="/occm/accounts"' in code
        assert "?fields=*" not in code


class TestEnsureInitFilesSeedsCacheTree:
    """Gap 3: ``_ensure_init_files`` must seed the cache api-type root.

    Previously only intermediate dirs got ``__init__.py``; the
    api-type root and the leaf cache package were skipped, which left
    a freshly generated tree un-discoverable by ``pkgutil.walk_packages``.
    """

    def test_api_root_init_created(self, tmp_path: Path) -> None:
        """The base ``<api_type>/__init__.py`` is seeded."""
        ep = _make_endpoint(
            path="/assets/storages/count",
            schema_name="Count",
            fields=[ParsedField(name="value", api_path="value", python_type="int", default=0)],
        )
        cache_dir = tmp_path / "cache"
        models_dir = tmp_path / "models"
        write_endpoint_files(ep, cache_dir, api_type="dii", models_dir=models_dir)

        # Both trees must have an api-type root init
        assert (cache_dir / "dii" / "__init__.py").exists()
        assert (models_dir / "dii" / "__init__.py").exists()

    def test_cache_leaf_init_created(self, tmp_path: Path) -> None:
        """The cache leaf dir gets a placeholder ``__init__.py``.

        The model leaf is overwritten by ``generate_init``; the cache
        leaf only gets the placeholder, but both let
        ``pkgutil.walk_packages`` discover ``mapping.py`` modules.
        """
        ep = _make_endpoint(
            path="/assets/fabrics",
            schema_name="Fabric",
            fields=[ParsedField(name="id", api_path="id", python_type="int", default=0)],
        )
        cache_dir = tmp_path / "cache"
        models_dir = tmp_path / "models"
        write_endpoint_files(ep, cache_dir, api_type="dii", models_dir=models_dir)

        # Leaf init for the cache side
        assert (cache_dir / "dii" / "assets" / "fabrics" / "__init__.py").exists()


class TestParentMappingResolvability:
    """Gap 4: ``parent_mapping`` should only emit for resolvable parents.

    For orphan child endpoints (no sibling collection that registers
    under the same class name), ``parent_mapping`` was previously
    hallucinated.  The fix omits it entirely.
    """

    def test_parent_mapping_omitted_when_no_parent_in_lookup(self) -> None:
        """No schema_lookup at all → no parent_mapping."""
        ep = _make_endpoint(
            path="/orphan/{id}/sub",
            has_parent=True,
            parent_path="/orphan",
            schema_name="Sub",
            fields=[ParsedField(name="x", api_path="x", python_type="int", default=0)],
        )
        code = generate_mapping(ep, api_type="dii")
        assert "parent_mapping=" not in code
        assert "parent_id_field=" not in code

    def test_parent_mapping_omitted_when_parent_not_in_schema_lookup(self) -> None:
        """Parent path missing from schema_lookup → no parent_mapping."""
        ep = _make_endpoint(
            path="/orphan/{id}/sub",
            has_parent=True,
            parent_path="/orphan",
            schema_name="Sub",
            fields=[ParsedField(name="x", api_path="x", python_type="int", default=0)],
        )
        # schema_lookup lacks /orphan
        code = generate_mapping(ep, api_type="dii", schema_lookup={"/unrelated": "Whatever"})
        assert "parent_mapping=" not in code

    def test_parent_mapping_emitted_when_parent_resolves(self) -> None:
        """Parent path registered under the expected class name → emit."""
        ep = _make_endpoint(
            path="/svm/svms/{svm.uuid}/web",
            has_parent=True,
            parent_path="/svm/svms",
            schema_name="web",
            fields=[ParsedField(name="enabled", api_path="enabled", python_type="bool")],
        )
        # /svm/svms has schema 'svm' → parent_class = OntapSvm
        schema_lookup = {"/svm/svms": "svm"}
        code = generate_mapping(ep, api_type="ontap", schema_lookup=schema_lookup)
        assert 'parent_mapping="OntapSvm"' in code


class TestParentIdFieldByApiType:
    """Gap 5: ``parent_id_field`` dispatches on api_type."""

    def test_ontap_parent_id_field_uuid(self) -> None:
        ep = _make_endpoint(
            path="/svm/svms/{svm.uuid}/web",
            has_parent=True,
            parent_path="/svm/svms",
            schema_name="web",
            fields=[ParsedField(name="enabled", api_path="enabled", python_type="bool")],
        )
        schema_lookup = {"/svm/svms": "svm"}
        code = generate_mapping(ep, api_type="ontap", schema_lookup=schema_lookup)
        assert 'parent_id_field="uuid"' in code

    def test_dii_parent_id_field_id(self) -> None:
        ep = _make_endpoint(
            path="/a/b/{id}/c",
            has_parent=True,
            parent_path="/a/b",
            schema_name="C",
            fields=[ParsedField(name="x", api_path="x", python_type="int", default=0)],
        )
        schema_lookup = {"/a/b": "B"}
        code = generate_mapping(ep, api_type="dii", schema_lookup=schema_lookup)
        assert 'parent_id_field="id"' in code


class TestMappingNoqaN802:
    """Gap 6: camelCase transform names emit a ``# ruff: noqa: N802`` header.

    DII field names like ``applicationRoles`` produce
    ``_transform_applicationRoles`` which violates ruff N802.  The
    header covers the generated code without requiring per-line noqa.
    """

    def test_camelcase_array_transform_emits_n802(self) -> None:
        """A camelCase array-of-objects field triggers N802 suppression."""
        ep = ParsedEndpoint(
            path="/some/path",
            schema_name="",
            fields=[
                ParsedField(
                    name="applicationRoles",
                    api_path="applicationRoles",
                    python_type="list[dict[str, Any]]",
                    is_list=True,
                    is_object=True,
                    default=[],
                    sub_fields=[
                        ParsedField(name="name", api_path="applicationRoles.name"),
                    ],
                ),
            ],
        )
        code = generate_mapping(ep, api_type="dii")
        assert "N802" not in code
        assert "def _transform_" not in code
        assert "item_model=" in code

    def test_snake_case_transform_no_n802(self) -> None:
        """ONTAP's snake_case fields never trigger N802."""
        ep = _make_endpoint_with_sub_model()
        code = generate_mapping(ep, api_type="ontap")
        # No N802 in the noqa header
        assert "N802" not in code


def _au_endpoints() -> list[ParsedEndpoint]:
    fields = [ParsedField(name="id", api_path="id", python_type="str")]
    return [
        _make_endpoint(
            path="/au/acquisitionUnit/{auUuid}",
            schema_name="AcquisitionUnit",
            fields=fields,
        ),
        _make_endpoint(path="/au/acquisitionUnits", schema_name="", fields=fields),
        _make_endpoint(path="/assets/storages", schema_name="Storage", fields=fields),
    ]


_AU_OVERRIDES: dict[tuple[str, ...], str] = {
    ("au", "acquisitionUnit"): "DiiAuAcquisitionUnit",
    ("au", "acquisitionUnits"): "DiiAuAcquisitionUnits",
}


class TestResolveClassNameCollisions:
    """Collision resolution renames only the colliding classes (#894)."""

    def test_collision_gets_exact_path_names(self) -> None:
        shared = {"AcquisitionUnit"}
        eps = _au_endpoints()
        # Precondition: the normal algorithm collides.
        assert (
            _path_to_class_name(eps[0].path, eps[0].schema_name, "dii", shared_schemas=shared)
            == _path_to_class_name(eps[1].path, eps[1].schema_name, "dii", shared_schemas=shared)
            == "DiiAuAcquisitionunit"
        )
        assert resolve_class_name_collisions(eps, "dii", shared_schemas=shared) == _AU_OVERRIDES

    def test_non_colliding_returns_empty(self) -> None:
        eps = [
            _make_endpoint(path="/storage/volumes", schema_name="volume"),
            _make_endpoint(path="/svm/peers", schema_name="peer"),
        ]
        assert resolve_class_name_collisions(eps, "ontap") == {}

    def test_unresolvable_collision_raises(self) -> None:
        # Same module parts after hyphen/underscore normalization -> identical exact names.
        eps = [
            _make_endpoint(path="/foo/bar-baz", schema_name=""),
            _make_endpoint(path="/foo/bar_baz", schema_name=""),
        ]
        with pytest.raises(ValueError, match="_CLASS_NAME_OVERRIDES"):
            resolve_class_name_collisions(eps, "dii")

    def test_member_in_manual_overrides_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A manual override that still collides cannot be auto-resolved.
        monkeypatch.setitem(_CLASS_NAME_OVERRIDES, "/au/acquisitionUnits", "DiiAuAcquisitionunit")
        with pytest.raises(ValueError, match="_CLASS_NAME_OVERRIDES"):
            resolve_class_name_collisions(
                _au_endpoints(), "dii", shared_schemas={"AcquisitionUnit"}
            )

    def test_case_only_collision_raises_when_exact_names_equal(self) -> None:
        # Names differ only in case (same cache table) and exact names are identical (#923).
        eps = [
            _make_endpoint(path="/x/fooTypes", schema_name=""),
            _make_endpoint(path="/x/foo_types", schema_name=""),
        ]
        with pytest.raises(ValueError, match="_CLASS_NAME_OVERRIDES"):
            resolve_class_name_collisions(eps, "dii")

    def test_case_only_collision_resolved_by_manual_override(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(_CLASS_NAME_OVERRIDES, "/x/fooTypes", "DiiXFooTypesPlural")
        eps = [
            _make_endpoint(path="/x/fooTypes", schema_name=""),
            _make_endpoint(path="/x/foo_types", schema_name=""),
        ]
        assert resolve_class_name_collisions(eps, "dii") == {}


class TestPathToClassNameOverrides:
    """``class_name_overrides`` precedence in ``_path_to_class_name`` (#894)."""

    def test_override_applies_by_module_parts(self) -> None:
        name = _path_to_class_name(
            "/au/acquisitionUnits", "", "dii", class_name_overrides=_AU_OVERRIDES
        )
        assert name == "DiiAuAcquisitionUnits"

    def test_manual_override_wins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(_CLASS_NAME_OVERRIDES, "/au/acquisitionUnits", "DiiManual")
        name = _path_to_class_name(
            "/au/acquisitionUnits", "", "dii", class_name_overrides=_AU_OVERRIDES
        )
        assert name == "DiiManual"

    def test_unlisted_path_unchanged(self) -> None:
        name = _path_to_class_name(
            "/assets/storages", "Storage", "dii", class_name_overrides=_AU_OVERRIDES
        )
        assert name == "DiiStorage"


class TestClassNameOverridesThreading:
    """Overrides reach every generator output (#894)."""

    def test_overrides_reach_all_outputs(self, tmp_path: Path) -> None:
        shared = {"AcquisitionUnit"}
        ep = _au_endpoints()[0]
        model = generate_model(ep, "dii", shared_schemas=shared, class_name_overrides=_AU_OVERRIDES)
        init = generate_init(ep, "dii", shared_schemas=shared, class_name_overrides=_AU_OVERRIDES)
        mapping = generate_mapping(
            ep, "dii", shared_schemas=shared, class_name_overrides=_AU_OVERRIDES
        )
        toml = generate_toml_overlay(
            ep, None, "dii", shared_schemas=shared, class_name_overrides=_AU_OVERRIDES
        )
        assert "class DiiAuAcquisitionUnit(" in model
        assert "import DiiAuAcquisitionUnit" in init
        assert 'name="DiiAuAcquisitionUnit"' in mapping
        assert 'register_mapping("DiiAuAcquisitionUnit"' in mapping
        assert "DiiAuAcquisitionUnit" in toml
        assert "DiiAuAcquisitionunit" not in model + init + mapping + toml

    def test_parent_mapping_uses_override(self) -> None:
        child = _make_endpoint(
            path="/au/acquisitionUnit/{auUuid}/sub",
            has_parent=True,
            parent_path="/au/acquisitionUnit/{auUuid}",
            schema_name="Sub",
            fields=[ParsedField(name="x", api_path="x", python_type="int", default=0)],
        )
        lookup = {"/au/acquisitionUnit/{auUuid}": "AcquisitionUnit"}
        code = generate_mapping(
            child,
            "dii",
            schema_lookup=lookup,
            shared_schemas={"AcquisitionUnit"},
            class_name_overrides=_AU_OVERRIDES,
        )
        assert 'parent_mapping="DiiAuAcquisitionUnit"' in code


class TestPlaceholderFetchability:
    """#952: the runtime fills one placeholder with a parent, none without."""

    @pytest.mark.parametrize(
        ("path", "count"),
        [
            ("/storage/volumes", 0),
            ("/svm/svms/{svm.uuid}/web", 1),
            ("/a/{x}/b/{y}/c", 2),
        ],
    )
    def test_count_path_placeholders(self, path: str, count: int) -> None:
        assert count_path_placeholders(path) == count

    def test_no_placeholder_is_fetchable(self) -> None:
        assert is_fetchable_endpoint(_make_endpoint(path="/storage/volumes"), None)

    def test_one_placeholder_needs_a_parent(self) -> None:
        ep = _make_endpoint(path="/svm/svms/{svm.uuid}/web")
        assert not is_fetchable_endpoint(ep, None)
        assert is_fetchable_endpoint(ep, ("OntapSvm", "uuid"))

    def test_two_placeholders_unfetchable_even_with_parent(self) -> None:
        ep = _make_endpoint(path="/a/{x}/b/{y}/c")
        assert not is_fetchable_endpoint(ep, ("OntapA", "uuid"))


class TestResolveParentLink:
    def _child(self) -> ParsedEndpoint:
        return _make_endpoint(
            path="/svm/svms/{svm.uuid}/web",
            has_parent=True,
            parent_path="/svm/svms",
            schema_name="web",
            fields=[ParsedField(name="enabled", api_path="enabled", python_type="bool")],
        )

    def test_resolves_parent(self) -> None:
        link = resolve_parent_link(self._child(), "ontap", {"/svm/svms": "svm"})
        assert link is not None
        assert link[0] == "OntapSvm"

    def test_none_without_schema_lookup(self) -> None:
        assert resolve_parent_link(self._child(), "ontap", None) is None

    def test_none_without_parent(self) -> None:
        assert resolve_parent_link(_make_endpoint(), "ontap", {"/svm/svms": "svm"}) is None

    def test_matches_generate_mapping_output(self) -> None:
        lookup = {"/svm/svms": "svm"}
        link = resolve_parent_link(self._child(), "ontap", lookup)
        assert link is not None
        code = generate_mapping(self._child(), api_type="ontap", schema_lookup=lookup)
        assert f'parent_mapping="{link[0]}"' in code
        assert f'parent_id_field="{link[1]}"' in code


class TestMultiPlaceholderFetchability:
    """#955: a tuple of parent fields fills one placeholder each."""

    def test_tuple_matching_count_is_fetchable(self) -> None:
        ep = _make_endpoint(path="/a/{x}/b/{y}/c")
        assert is_fetchable_endpoint(ep, ("OntapA", ("x", "y")))

    def test_tuple_wrong_count_is_not_fetchable(self) -> None:
        ep = _make_endpoint(path="/a/{x}/b/{y}/c")
        assert not is_fetchable_endpoint(ep, ("OntapA", ("x",)))

    def test_single_str_still_one_placeholder_only(self) -> None:
        assert is_fetchable_endpoint(_make_endpoint(path="/a/{x}/c"), ("OntapA", "uuid"))


_CIFS_LOOKUP = {
    "/protocols/cifs/shares": "cifs_share",
    "/protocols/cifs/shares/{svm.uuid}/{name}": "cifs_share",
    "/protocols/cifs/shares/{svm.uuid}/{share}/acls": "cifs_share_acl",
}
_CIFS_FIELDS = {"/protocols/cifs/shares": {"svm", "name"}}
_S3_LOOKUP = {
    "/protocols/s3/services/{svm.uuid}/buckets": "s3_bucket",
    "/protocols/s3/services/{svm.uuid}/buckets/{uuid}": "s3_bucket",
    "/protocols/s3/services/{svm.uuid}/buckets/{s3_bucket.uuid}/rules": "rule",
}
_S3_FIELDS = {"/protocols/s3/services/{svm.uuid}/buckets": {"svm", "uuid"}}


class TestResolveMultiParentLink:
    def _ep(self, path: str) -> ParsedEndpoint:
        return _make_endpoint(path=path)

    def test_cifs_acls_style(self) -> None:
        link = resolve_multi_parent_link(
            self._ep("/protocols/cifs/shares/{svm.uuid}/{share}/acls"),
            "ontap",
            _CIFS_LOOKUP,
            parent_field_names=_CIFS_FIELDS,
        )
        assert link == ("OntapCifsShare", ("svm.uuid", "name"))

    def test_s3_rules_style_non_contiguous(self) -> None:
        link = resolve_multi_parent_link(
            self._ep("/protocols/s3/services/{svm.uuid}/buckets/{s3_bucket.uuid}/rules"),
            "ontap",
            _S3_LOOKUP,
            parent_field_names=_S3_FIELDS,
        )
        assert link is not None
        assert link[1] == ("svm.uuid", "uuid")

    def test_terminal_placeholder_is_none(self) -> None:
        lookup = {**_CIFS_LOOKUP, "/protocols/cifs/shares/{svm.uuid}/{share}/x/{y}": "z"}
        assert (
            resolve_multi_parent_link(
                self._ep("/protocols/cifs/shares/{svm.uuid}/{share}/x/{y}"),
                "ontap",
                lookup,
                parent_field_names=_CIFS_FIELDS,
            )
            is None
        )

    def test_single_placeholder_is_none(self) -> None:
        assert (
            resolve_multi_parent_link(
                self._ep("/svm/svms/{svm.uuid}/web"),
                "ontap",
                {"/svm/svms": "svm"},
                parent_field_names={"/svm/svms": {"uuid"}},
            )
            is None
        )

    def test_missing_collection_is_none(self) -> None:
        assert (
            resolve_multi_parent_link(
                self._ep("/protocols/cifs/shares/{svm.uuid}/{share}/acls"),
                "ontap",
                _CIFS_LOOKUP,
                parent_field_names={},
            )
            is None
        )

    def test_missing_field_root_is_none(self) -> None:
        assert (
            resolve_multi_parent_link(
                self._ep("/protocols/cifs/shares/{svm.uuid}/{share}/acls"),
                "ontap",
                _CIFS_LOOKUP,
                parent_field_names={"/protocols/cifs/shares": {"svm"}},
            )
            is None
        )

    def test_non_ontap_is_none(self) -> None:
        assert (
            resolve_multi_parent_link(
                self._ep("/protocols/cifs/shares/{svm.uuid}/{share}/acls"),
                "dii",
                _CIFS_LOOKUP,
                parent_field_names=_CIFS_FIELDS,
            )
            is None
        )

    def test_ambiguous_item_path_is_none(self) -> None:
        lookup = {**_CIFS_LOOKUP, "/protocols/cifs/shares/{a.uuid}/{b}": "other"}
        assert (
            resolve_multi_parent_link(
                self._ep("/protocols/cifs/shares/{svm.uuid}/{share}/acls"),
                "ontap",
                lookup,
                parent_field_names=_CIFS_FIELDS,
            )
            is None
        )

    def test_dispatcher_falls_back_to_single_link(self) -> None:
        ep = _make_endpoint(
            path="/svm/svms/{svm.uuid}/web", has_parent=True, parent_path="/svm/svms"
        )
        link = resolve_parent_fields(ep, "ontap", {"/svm/svms": "svm"})
        assert link is not None
        assert isinstance(link[1], str)

    def test_generate_mapping_emits_parent_id_fields(self) -> None:
        ep = _make_endpoint(
            path="/protocols/cifs/shares/{svm.uuid}/{share}/acls",
            has_parent=True,
            parent_path="/protocols/cifs/shares",
        )
        code = generate_mapping(
            ep, api_type="ontap", schema_lookup=_CIFS_LOOKUP, parent_field_names=_CIFS_FIELDS
        )
        assert 'parent_mapping="OntapCifsShare"' in code
        assert 'parent_id_fields=("svm.uuid", "name",),' in code
        assert "parent_id_field=" not in code


class TestIdentifierFieldOverrides:
    """#933: spec-path identifier overrides applied in generate_mapping."""

    def test_table_pinned(self) -> None:
        assert _IDENTIFIER_FIELD_OVERRIDES == {
            "/application/consistency-groups/{consistency_group.uuid}/snapshots": "uuid",
            "/snapmirror/relationships/{relationship.uuid}/transfers": "uuid",
            "/storage/volumes/{volume.uuid}/snapshots": "uuid",
            "/svm/migrations/{svm_migration.uuid}/volumes": "volume.uuid",
            "/collector/datasources": "id",
            "/collector/datasource_types": "id",
            "/collector/datasourceTypes": "id",
            "/users": "id",
            "/users/invites": "id",
            "/storage/snaplock/event-retention/policies": "name",
        }

    def test_override_emitted(self) -> None:
        ep = _make_endpoint(path="/storage/volumes/{volume.uuid}/snapshots")
        code = generate_mapping(ep, api_type="ontap")
        assert 'identifier_field="uuid"' in code

    def test_override_wins_over_inferred(self) -> None:
        ep = _make_endpoint(path="/svm/migrations/{svm_migration.uuid}/volumes")
        ep.identifier_field = "inferred"
        code = generate_mapping(ep, api_type="ontap")
        assert 'identifier_field="volume.uuid"' in code
        assert "inferred" not in code

    def test_absent_path_unaffected(self) -> None:
        ep = _make_endpoint(path="/storage/volumes")
        assert "identifier_field" not in generate_mapping(ep, api_type="ontap")
        ep.identifier_field = "name"
        assert 'identifier_field="name"' in generate_mapping(ep, api_type="ontap")


class TestExcludedEndpointsTable:
    def test_no_endpoint_excluded(self) -> None:
        """``/cluster`` is generated as ``OntapCluster`` since #967."""
        assert _EXCLUDED_ENDPOINTS == {}


class TestTomlRemovedFields:
    """#933: ``_removed_fields`` persists across regeneration."""

    def _ep(self, *names: str) -> ParsedEndpoint:
        return _make_endpoint(fields=[ParsedField(name=n, api_path=n) for n in names])

    def _write(self, tmp_path: Path, body: str) -> Path:
        p = tmp_path / "overlay.toml"
        p.write_text(body)
        return p

    def test_preserved(self, tmp_path: Path) -> None:
        import tomllib

        existing = self._write(
            tmp_path, '_removed_fields = ["old"]\n\n[fields.name]\ncache_strategy = "cache"\n'
        )
        out = tomllib.loads(generate_toml_overlay(self._ep("name"), existing))
        assert out["_removed_fields"] == ["old"]

    def test_union_with_newly_removed(self, tmp_path: Path) -> None:
        import tomllib

        existing = self._write(
            tmp_path,
            '_removed_fields = ["old"]\n\n[fields.name]\ncache_strategy = "cache"\n'
            '\n[fields.gone]\ncache_strategy = "cache"\n',
        )
        out = tomllib.loads(generate_toml_overlay(self._ep("name"), existing))
        assert out["_removed_fields"] == ["gone", "old"]

    def test_dropped_when_field_returns(self, tmp_path: Path) -> None:
        import tomllib

        existing = self._write(
            tmp_path, '_removed_fields = ["old"]\n\n[fields.name]\ncache_strategy = "cache"\n'
        )
        out = tomllib.loads(generate_toml_overlay(self._ep("name", "old"), existing))
        assert "_removed_fields" not in out

    def test_idempotent(self, tmp_path: Path) -> None:
        existing = self._write(
            tmp_path, '_removed_fields = ["old"]\n\n[fields.name]\ncache_strategy = "cache"\n'
        )
        first = generate_toml_overlay(self._ep("name"), existing)
        existing.write_text(first)
        assert generate_toml_overlay(self._ep("name"), existing) == first

    def test_non_string_entries_ignored(self, tmp_path: Path) -> None:
        import tomllib

        existing = self._write(
            tmp_path, '_removed_fields = ["old", 3]\n\n[fields.name]\ncache_strategy = "cache"\n'
        )
        out = tomllib.loads(generate_toml_overlay(self._ep("name"), existing))
        assert out["_removed_fields"] == ["old"]


class TestGeneratedHeader:
    """#901: generated model and init files start with the generated header."""

    def test_model_starts_with_header(self) -> None:
        assert generate_model(_make_endpoint()).startswith(GENERATED_HEADER + "\n")

    def test_header_precedes_noqa(self) -> None:
        ep = _make_endpoint(
            fields=[ParsedField(name="isDnsTTLEnabled", api_path="isDnsTTLEnabled")]
        )
        lines = generate_model(ep).splitlines()
        assert lines[0] == GENERATED_HEADER
        assert lines[1].startswith("# ruff: noqa:")

    def test_init_starts_with_header(self) -> None:
        assert generate_init(_make_endpoint()).startswith(GENERATED_HEADER + "\n")

    def test_mapping_has_no_header(self) -> None:
        assert GENERATED_HEADER not in generate_mapping(_make_endpoint())
