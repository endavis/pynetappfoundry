"""A generated field renamed from its API key is filled by every construction path (#1316)."""

from __future__ import annotations

import json
import sys
import types
from typing import Any

import pytest
from pydantic import AliasChoices, Field

from pynetappfoundry.cache.db import _model_to_row, _row_to_model
from pynetappfoundry.models._base import AiqumModel, OntapModel
from pynetappfoundry.models.dii.assets.switches.model import DiiAssetsSwitche
from pynetappfoundry.models.ontap.cluster.nodes.model import OntapNodeResponse
from pynetappfoundry.models.ontap.protocols.cifs.shares.model import OntapCifsShare
from tools.codegen.adapters import ParsedEndpoint, ParsedField
from tools.codegen.generators import generate_model

# (API key, attribute) for every rename the generator makes.
_RENAMES = [
    ("type", "type_"),
    ("model", "model_"),
    ("metadata", "metadata_"),
    ("schema", "schema_"),
    ("copy", "copy_"),
    ("class", "class_"),
    ("config", "config_"),
    ("model_config", "model_config_"),
    ("95th_percentile", "n95th_percentile"),
    ("junction-path", "junction_path"),
]


def _leaf(api_key: str, parent: str = "") -> ParsedField:
    path = f"{parent}.{api_key}" if parent else api_key
    return ParsedField(name=api_key, api_path=path, python_type="str", default="")


def _generated_classes(base: str = "OntapModel") -> dict[str, Any]:
    """Generate a model with every renamed word as a scalar, list-item and nested field."""
    endpoint = ParsedEndpoint(
        path="/storage/widgets",
        schema_name="widget",
        fields=[
            ParsedField(name="name", api_path="name", python_type="str"),
            *[_leaf(key) for key, _ in _RENAMES],
            ParsedField(
                name="items",
                api_path="items",
                python_type="list[dict[str, Any]]",
                is_list=True,
                is_object=True,
                default=[],
                sub_fields=[_leaf(key, "items") for key, _ in _RENAMES],
            ),
            ParsedField(
                name="inner",
                api_path="inner",
                python_type="object",
                is_object=True,
                sub_fields=[
                    ParsedField(
                        name="rows",
                        api_path="inner.rows",
                        python_type="list[dict[str, Any]]",
                        is_list=True,
                        is_object=True,
                        default=[],
                        sub_fields=[_leaf(key, "inner.rows") for key, _ in _RENAMES],
                    ),
                    _leaf("type", "inner"),
                ],
            ),
        ],
    )
    code = generate_model(endpoint)
    module = types.ModuleType("_generated_renamed_widget")
    sys.modules[module.__name__] = module
    exec(compile(code, "generated_model.py", "exec"), module.__dict__)
    return module.__dict__


def _raw_item(suffix: str = "") -> dict[str, Any]:
    return {key: f"{key}-value{suffix}" for key, _ in _RENAMES}


@pytest.fixture(scope="module")
def widget_cls() -> type[OntapModel]:
    cls: type[OntapModel] = _generated_classes()["OntapWidget"]
    return cls


@pytest.mark.parametrize(("key", "attr"), _RENAMES)
def test_list_item_key_fills_renamed_attribute(
    widget_cls: type[OntapModel], key: str, attr: str
) -> None:
    widget = widget_cls.model_validate({"items": [_raw_item()]})
    item = widget.items[0]  # type: ignore[attr-defined]
    assert getattr(item, attr) == f"{key}-value"
    assert item.model_extra == {}


@pytest.mark.parametrize(("key", "attr"), _RENAMES)
def test_top_level_and_nested_keys_fill_renamed_attribute(
    widget_cls: type[OntapModel], key: str, attr: str
) -> None:
    raw = {**_raw_item(), "inner": {"type": "t", "rows": [_raw_item("-r")]}}
    widget = widget_cls.model_validate(raw)
    assert getattr(widget, attr) == f"{key}-value"
    assert widget.inner.type_ == "t"  # type: ignore[attr-defined]
    assert getattr(widget.inner.rows[0], attr) == f"{key}-value-r"  # type: ignore[attr-defined]


def test_attribute_name_still_constructs(widget_cls: type[OntapModel]) -> None:
    widget = widget_cls.model_validate({"type_": "x", "items": [{"type_": "y"}]})
    assert widget.type_ == "x"  # type: ignore[attr-defined]
    assert widget.items[0].type_ == "y"  # type: ignore[attr-defined]


def test_dump_keeps_attribute_names(widget_cls: type[OntapModel]) -> None:
    dumped = widget_cls.model_validate({"items": [_raw_item()]}).model_dump()
    assert dumped["items"][0]["type_"] == "type-value"
    assert "type" not in dumped["items"][0]


def test_cache_round_trip_keeps_renamed_values(widget_cls: type[OntapModel]) -> None:
    original = widget_cls.model_validate(
        {**_raw_item(), "items": [_raw_item("-i")], "inner": {"type": "t", "rows": []}}
    )
    row = _model_to_row(original, widget_cls)
    assert json.loads(row["items"])[0]["type_"] == "type-value-i"
    assert row["type_"] == "type-value"
    assert row["_extra_json"] is None
    restored = _row_to_model(row, widget_cls)
    assert restored.model_dump() == original.model_dump()


def test_cache_row_stored_before_the_fix_reads_the_real_value(
    widget_cls: type[OntapModel],
) -> None:
    """Stored list items kept the API key as an extra and left ``type_`` empty."""
    stored = json.dumps([{"name": "n", "type_": "", "type": "windows"}])
    row = {"items": stored, "name": "w", "_extra_json": None}
    restored = _row_to_model(row, widget_cls)
    assert restored.items[0].type_ == "windows"  # type: ignore[attr-defined]


def test_aiqum_null_for_aliased_field_applies_default() -> None:
    class _Item(AiqumModel):
        type_: str = Field(default="d", validation_alias=AliasChoices("type", "type_"))

    assert _Item.model_validate({"type": None}).type_ == "d"
    assert _Item.model_validate({"type_": None}).type_ == "d"


def test_generated_line_carries_alias() -> None:
    code = generate_model(
        ParsedEndpoint(
            path="/a/b",
            schema_name="b",
            fields=[_leaf("type"), _leaf("name")],
        )
    )
    assert (
        '    type_: str = Field(default="", validation_alias=AliasChoices("type", "type_"))' in code
    )
    assert '    name: str = ""' in code
    assert "from pydantic import AliasChoices, Field" in code


def test_real_cifs_share_acl_type_is_filled() -> None:
    share = OntapCifsShare.model_validate(
        {"acls": [{"permission": "full_control", "type": "windows"}]}
    )
    assert share.acls[0].type_ == "windows"
    assert share.acls[0].model_extra == {}


def test_real_dii_model_attribute_is_filled() -> None:
    switch = DiiAssetsSwitche.model_validate({"model": "M1"})
    assert switch.model_ == "M1"


def test_history_snapshot_round_trip_keeps_renamed_values() -> None:
    """A snapshot is ``model_dump_json`` of the metadata, restored by ``model_validate``."""
    from pynetappfoundry.cache import CachedClusterMetadata

    node = OntapNodeResponse.model_validate({"name": "n1", "model": "AFF-A400"})
    metadata = CachedClusterMetadata(cluster_name="c1", nodes=[node])
    snapshot = json.loads(metadata.model_dump_json())
    assert snapshot["nodes"][0]["model_"] == "AFF-A400"
    restored = CachedClusterMetadata.model_validate(snapshot)
    assert restored.nodes[0].model_ == "AFF-A400"
