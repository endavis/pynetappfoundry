"""Tests for cache show CLI command."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner
from pydantic import BaseModel, ConfigDict, Field

from pynetappfoundry.cache import CachedClusterMetadata
from pynetappfoundry.cache._metadata import RelationshipsInfo
from pynetappfoundry.cache.completeness import CollectionStatus
from pynetappfoundry.cache.db import all_realtime_attrs, realtime_attrs
from pynetappfoundry.cli.commands.cache.cluster.show import SECTION_CHOICES, strip_realtime_fields
from pynetappfoundry.cli.main import nf
from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
from pynetappfoundry.models.ontap.network.http_proxy.model import OntapNetworkHttpProxy
from pynetappfoundry.models.ontap.snapmirror.relationships.model import (
    OntapSnapmirrorRelationship,
    OntapSnapmirrorRelationshipTransfer,
)
from pynetappfoundry.models.ontap.storage.model import StorageInfo
from pynetappfoundry.models.ontap.storage.volumes.model import (
    OntapVolume,
    OntapVolumeMetric,
    OntapVolumeMetricIops,
)


class TestCacheShowCommand:
    """Tests for nf cache cluster show command."""

    @pytest.fixture
    def runner(self) -> CliRunner:
        """Create a CLI runner."""
        return CliRunner()

    @pytest.fixture
    def mock_config_dir(self, tmp_path: Path) -> Path:
        """Create a mock config directory."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        (config_dir / "settings.toml").write_text(
            """
[ontapapi]
[ontapapi.general]
base_api_path = "/api"
"""
        )
        return config_dir

    @pytest.fixture
    def sample_metadata(self) -> CachedClusterMetadata:
        """Create sample metadata for testing."""
        return CachedClusterMetadata(
            cluster_name="test-cluster",
            cached_at=datetime(2024, 1, 15, 10, 30, 0, tzinfo=UTC),
            cloud=[CloudMetadata(provider="AWS", region="us-east-1")],
        )

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    def test_show_list_clusters(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test showing list of cached clusters."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = [
            {
                "cluster_name": "cluster1",
                "cached_at": "2024-01-15T10:30:00+00:00",
                "cache_version": "1.0",
            },
            {
                "cluster_name": "cluster2",
                "cached_at": "2024-01-14T10:30:00+00:00",
                "cache_version": "1.0",
            },
        ]
        mock_db_class.return_value = mock_db

        result = runner.invoke(nf, ["-c", str(mock_config_dir), "cache", "cluster", "show"])

        assert result.exit_code == 0
        assert "cluster1" in result.output
        assert "cluster2" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    def test_show_empty_cache(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test showing empty cache."""
        mock_db = MagicMock()
        mock_db.list_clusters.return_value = []
        mock_db_class.return_value = mock_db

        result = runner.invoke(nf, ["-c", str(mock_config_dir), "cache", "cluster", "show"])

        assert result.exit_code == 0
        assert "No cached clusters" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    def test_show_specific_cluster(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test showing specific cluster."""
        mock_db = MagicMock()
        mock_db.get.return_value = sample_metadata
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf, ["-c", str(mock_config_dir), "cache", "cluster", "show", "test-cluster"]
        )

        assert result.exit_code == 0
        assert "test-cluster" in result.output
        assert "AWS" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    def test_show_nonexistent_cluster(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test showing nonexistent cluster."""
        mock_db = MagicMock()
        mock_db.get.return_value = None
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf, ["-c", str(mock_config_dir), "cache", "cluster", "show", "nonexistent"]
        )

        assert result.exit_code != 0
        assert "No cached data found" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    def test_show_specific_section(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test showing specific section."""
        mock_db = MagicMock()
        mock_db.get.return_value = sample_metadata
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "show", "test-cluster", "-s", "cloud"],
        )

        assert result.exit_code == 0
        assert "cloud" in result.output.lower()

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    def test_show_json_output(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """Test JSON output."""
        mock_db = MagicMock()
        mock_db.get.return_value = sample_metadata
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "cache",
                "cluster",
                "show",
                "test-cluster",
                "--format",
                "json",
            ],
        )

        assert result.exit_code == 0
        assert '"cluster_name"' in result.output
        assert '"AWS"' in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    def test_show_json_section_only(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        """--section limits JSON output to that section's data."""
        mock_db_class.return_value.get.return_value = sample_metadata
        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "cache",
                "cluster",
                "show",
                "test-cluster",
                "-s",
                "cloud",
                "--format",
                "json",
            ],
        )
        assert result.exit_code == 0
        data = json.loads(result.stdout)
        assert isinstance(data, list)
        assert data[0]["provider"] == "AWS"

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    def test_show_json_without_section_is_full_dump(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        mock_db_class.return_value.get.return_value = sample_metadata
        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "cache",
                "cluster",
                "show",
                "test-cluster",
                "--format",
                "json",
            ],
        )
        assert json.loads(result.stdout)["cluster_name"] == "test-cluster"

    def test_section_choices_are_stored_fields(self) -> None:
        """Choices are the stored sections: no licenses/ha, but license_packages etc."""
        assert "licenses" not in SECTION_CHOICES
        assert "ha" not in SECTION_CHOICES
        for name in ("license_packages", "mediator", "protocols", "cloud"):
            assert name in SECTION_CHOICES
        for name in ("cluster_name", "cached_at", "cache_version"):
            assert name not in SECTION_CHOICES

    def test_section_choices_match_model_fields(self) -> None:
        """The literal choices stay in step with the cached model."""
        metadata = {"cluster_name", "cached_at", "cache_version"}
        assert set(SECTION_CHOICES) == set(CachedClusterMetadata.model_fields) - metadata

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    @pytest.mark.parametrize("section", ["licenses", "ha", "console"])
    def test_removed_section_is_rejected(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        section: str,
    ) -> None:
        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "show", "c", "-s", section],
        )
        assert result.exit_code == 2

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    def test_show_license_packages_section(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
        sample_metadata: CachedClusterMetadata,
    ) -> None:
        mock_db_class.return_value.get.return_value = sample_metadata
        result = runner.invoke(
            nf,
            [
                "-c",
                str(mock_config_dir),
                "cache",
                "cluster",
                "show",
                "test-cluster",
                "-s",
                "license_packages",
                "--format",
                "json",
            ],
        )
        assert result.exit_code == 0

    def test_show_config_not_found(self, runner: CliRunner, tmp_path: Path) -> None:
        """Test show with missing config directory."""
        result = runner.invoke(
            nf,
            ["-c", str(tmp_path / "nonexistent"), "cache", "cluster", "show"],
        )
        assert result.exit_code != 0
        assert "not found" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    def test_show_invalid_cluster_name(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test showing invalid cluster name gives user-friendly error."""
        mock_db = MagicMock()
        mock_db.get.side_effect = ValueError("Invalid cluster name")
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "show", "cloud[*].account_id"],
        )

        assert result.exit_code != 0
        assert "Invalid cluster name" in result.output
        # Should suggest using data query instead
        assert "nf data query" in result.output

    @patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB")
    def test_show_invalid_cluster_name_no_query_suggestion(
        self,
        mock_db_class: MagicMock,
        runner: CliRunner,
        mock_config_dir: Path,
    ) -> None:
        """Test invalid cluster name without dots doesn't suggest query."""
        mock_db = MagicMock()
        mock_db.get.side_effect = ValueError("Invalid cluster name")
        mock_db_class.return_value = mock_db

        result = runner.invoke(
            nf,
            ["-c", str(mock_config_dir), "cache", "cluster", "show", "invalid@name!"],
        )

        assert result.exit_code != 0
        assert "Invalid cluster name" in result.output
        # Should NOT suggest data query for names without dots/brackets
        assert "nf data query" not in result.output


class _Leaf(BaseModel):
    """Unregistered nested model."""

    state: str = ""
    keep: str = ""


class _Holder(BaseModel):
    """Unregistered model holding nested models in every container shape."""

    model_config = ConfigDict(extra="allow")

    name: str = ""
    leaf: _Leaf = Field(default_factory=_Leaf)
    leaves: list[_Leaf] = Field(default_factory=list)
    by_name: dict[str, _Leaf] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)


def _strip(model: BaseModel) -> dict[str, object]:
    return strip_realtime_fields(model, model.model_dump())


class TestStripRealtimeFields:
    """Tests for strip_realtime_fields: only a model's own realtime fields go."""

    def test_empty_model_returns_its_dump(self) -> None:
        """A model with nothing hidden is returned unchanged."""
        holder = _Holder()

        assert _strip(holder) == holder.model_dump()

    def test_nested_models_keep_names_not_realtime_on_them(self) -> None:
        """An unregistered nested model keeps a name realtime elsewhere."""
        holder = _Holder(name="h", leaf=_Leaf(state="up", keep="x"))

        assert _strip(holder)["leaf"] == {"state": "up", "keep": "x"}

    def test_lists_and_dicts_of_models_and_scalar_lists(self) -> None:
        """Containers keep every field; scalar lists and extras survive."""
        holder = _Holder(
            leaves=[_Leaf(state="a"), _Leaf(state="b")],
            by_name={"state": _Leaf(state="c")},
            tags=["x", "y"],
        )
        holder.extra_field = 5  # type: ignore[attr-defined]
        result = _strip(holder)

        assert result["leaves"] == [{"state": "a", "keep": ""}, {"state": "b", "keep": ""}]
        assert result["by_name"] == {"state": {"state": "c", "keep": ""}}
        assert result["tags"] == ["x", "y"]
        assert result["extra_field"] == 5

    def test_password_is_left_out_on_every_model(self) -> None:
        """A password field goes even where no model marks it realtime."""
        proxy = OntapNetworkHttpProxy(password="secret")
        assert "password" not in realtime_attrs(OntapNetworkHttpProxy)

        result = strip_realtime_fields(proxy, proxy.model_dump())

        assert "password" not in result
        assert "secret" not in json.dumps(result)

    def test_password_is_left_out_of_unmodelled_data(self) -> None:
        """A password inside an extra field, which arrives as a plain dict, goes too."""
        proxy = OntapNetworkHttpProxy.model_validate(
            {"new_field": {"user": "u1", "password": "secret", "more": [{"password": "secret"}]}}
        )
        result = strip_realtime_fields(proxy, proxy.model_dump())

        new_field = result["new_field"]
        assert isinstance(new_field, dict)
        assert new_field["user"] == "u1"
        assert "secret" not in json.dumps(result)

    def test_dotted_realtime_field_is_left_out_below_its_parent(self) -> None:
        """``transfer.state`` hides ``state`` inside ``transfer`` only."""
        rel = OntapSnapmirrorRelationship(
            state="snapmirrored",
            transfer=OntapSnapmirrorRelationshipTransfer(state="idle", type_="scheduled"),
        )
        result = strip_realtime_fields(rel, rel.model_dump())

        assert result["state"] == "snapmirrored"
        transfer = result["transfer"]
        assert isinstance(transfer, dict)
        assert "state" not in transfer
        assert transfer["type_"] == "scheduled"
        assert "lag_time" not in result

    def test_inherited_names_pass_through_lists_and_dicts(self) -> None:
        """A dotted entry hides its leaf name in every model of a list or dict below it."""
        holder = _Holder(
            leaves=[_Leaf(state="a", keep="k")],
            by_name={"x": _Leaf(state="b", keep="k")},
        )
        with patch(
            "pynetappfoundry.cli.commands.cache.cluster.show.realtime_attrs",
            side_effect=lambda cls: (
                frozenset({"leaves.state", "by_name.state"}) if cls is _Holder else frozenset()
            ),
        ):
            result = _strip(holder)

        assert result["leaves"] == [{"keep": "k"}]
        assert result["by_name"] == {"x": {"keep": "k"}}
        assert result["leaf"] == {"state": "", "keep": ""}

    def test_emptied_sub_dict_is_dropped_but_empty_one_stays(self) -> None:
        """A sub-dict that stripping empties goes; an originally empty one stays."""
        vol = OntapVolume(name="v", metric=OntapVolumeMetric(iops=OntapVolumeMetricIops(read=1)))
        result = strip_realtime_fields(vol, vol.model_dump())

        assert "metric" not in result
        assert _strip(_Holder())["by_name"] == {}


class TestShowKeepsNonRealtimeFields:
    """``cache cluster show`` leaves out only what is realtime on its own model (#1440)."""

    @pytest.fixture
    def config_dir(self, tmp_path: Path) -> Path:
        """Create a config directory."""
        path = tmp_path / "config"
        path.mkdir()
        (path / "settings.toml").write_text(
            '[ontapapi]\n[ontapapi.general]\nbase_api_path = "/api"\n'
        )
        return path

    @pytest.fixture
    def metadata(self) -> CachedClusterMetadata:
        """Metadata with a status, a volume and a SnapMirror relationship."""
        return CachedClusterMetadata(
            cluster_name="c1",
            cached_at=datetime(2024, 1, 15, 10, 30, 0, tzinfo=UTC),
            collection_status=[CollectionStatus(metadata_path="storage.volumes", state="complete")],
            storage=StorageInfo(volumes=[OntapVolume(name="vol1", size=1024, state="online")]),
            relationships=RelationshipsInfo(
                snapmirror_destinations=[
                    OntapSnapmirrorRelationship(
                        state="snapmirrored",
                        transfer=OntapSnapmirrorRelationshipTransfer(
                            state="idle", type_="scheduled"
                        ),
                    )
                ]
            ),
        )

    def _show(
        self, config_dir: Path, metadata: CachedClusterMetadata, *args: str
    ) -> tuple[int, str]:
        with patch("pynetappfoundry.cli.commands.cache.cluster.show.ClusterMetadataDB") as db_class:
            db_class.return_value.get.return_value = metadata
            result = CliRunner().invoke(
                nf, ["-c", str(config_dir), "cache", "cluster", "show", "c1", *args]
            )
        return result.exit_code, result.output

    def test_json_keeps_state_and_size(
        self, config_dir: Path, metadata: CachedClusterMetadata
    ) -> None:
        """JSON keeps collection_status state and a volume's state and size."""
        code, output = self._show(config_dir, metadata, "--format", "json")
        data = json.loads(output)

        assert code == 0
        assert data["collection_status"][0]["state"] == "complete"
        volume = data["storage"]["volumes"][0]
        assert volume["state"] == "online"
        assert volume["size"] == 1024

    def test_json_leaves_out_realtime_fields(
        self, config_dir: Path, metadata: CachedClusterMetadata
    ) -> None:
        """A dotted realtime field and a top-level one stay out; password stays out."""
        code, output = self._show(config_dir, metadata, "--format", "json")
        data = json.loads(output)
        rel = data["relationships"]["snapmirror_destinations"][0]

        assert code == 0
        assert rel["state"] == "snapmirrored"
        assert "state" not in rel["transfer"]
        assert "lag_time" not in rel
        assert "password" not in json.dumps(data)

    def test_table_keeps_state(self, config_dir: Path, metadata: CachedClusterMetadata) -> None:
        """The tree shows the status state and the volume's state."""
        code, output = self._show(config_dir, metadata, "-s", "collection_status")

        assert code == 0
        assert "complete" in output

    def test_table_and_json_agree(self, config_dir: Path, metadata: CachedClusterMetadata) -> None:
        """Both modes hide the same keys."""
        model = metadata
        as_json = strip_realtime_fields(model, model.model_dump(mode="json"))
        as_python = strip_realtime_fields(model, model.model_dump())

        def keys(value: object) -> object:
            if isinstance(value, dict):
                return {k: keys(v) for k, v in value.items()}
            if isinstance(value, list):
                return [keys(v) for v in value]
            return None

        assert keys(as_json) == keys(as_python)


class TestAllRealtimeAttrs:
    """Tests for all_realtime_attrs function."""

    def test_returns_non_empty_frozenset(self) -> None:
        """all_realtime_attrs returns a non-empty frozenset of realtime field names."""
        all_realtime_attrs.cache_clear()
        result = all_realtime_attrs()

        assert isinstance(result, frozenset)
        assert len(result) > 0

    def test_contains_known_realtime_field(self) -> None:
        """all_realtime_attrs includes known realtime cache_attr names."""
        all_realtime_attrs.cache_clear()
        result = all_realtime_attrs()

        # metric.duration is a realtime field on FC ports (and likely others)
        assert "metric.duration" in result
