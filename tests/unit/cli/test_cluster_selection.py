"""Tests for the shared cluster selection rule."""

from __future__ import annotations

from pathlib import Path

import pytest

from pynetappfoundry.cli.cluster_selection import ClusterSelection, resolve_clusters
from pynetappfoundry.cli.errors import CliError
from pynetappfoundry.core.config import Config

NO_SELECTOR = "Select clusters with --cluster/-C, --filter/-f or --all/-a."
CONFLICT = "Use only one of --cluster/-C, --filter/-f and --all/-a."


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    """Return a real Config with three clusters, one in scope Org1."""
    monkeypatch.chdir(tmp_path)
    data = '[settings]\ntype = "data"\n\n[clusters.{name}]\nip = "10.0.0.1"\nenv = "{env}"\n'
    cfg = tmp_path / "cfg"
    (cfg / "Org1").mkdir(parents=True)
    (cfg / "Org1" / "scope.toml").write_text("")
    (cfg / "Org1" / "c.toml").write_text(data.format(name="in-scope", env="Prod"))
    (cfg / "a.toml").write_text(data.format(name="alpha", env="Prod"))
    (cfg / "b.toml").write_text(data.format(name="beta", env="Dev"))
    return Config("cfg", "", script_name="test")


class TestFromParams:
    """Tests for ``ClusterSelection.from_params``."""

    def test_cluster_names(self) -> None:
        sel = ClusterSelection.from_params(("a", "b"), None, False)
        assert sel.names == ("a", "b")
        assert sel.filter is None
        assert sel.select_all is False

    def test_filter(self) -> None:
        sel = ClusterSelection.from_params((), '{"env": "Prod"}', False)
        assert sel.filter == {"env": "Prod"}
        assert sel.filter_text == '{"env": "Prod"}'
        assert sel.names == ()

    def test_all(self) -> None:
        assert ClusterSelection.from_params((), None, True).select_all is True

    def test_duplicates_removed_in_order(self) -> None:
        sel = ClusterSelection.from_params(("b", "a", "b", "a", "c"), None, False)
        assert sel.names == ("b", "a", "c")

    def test_no_selector_exits_2(self) -> None:
        with pytest.raises(CliError, match=NO_SELECTOR) as exc:
            ClusterSelection.from_params((), None, False)
        assert exc.value.exit_code == 2

    @pytest.mark.parametrize(
        ("names", "filter_str", "select_all"),
        [
            (("a",), '{"x": "y"}', False),
            (("a",), None, True),
            ((), '{"x": "y"}', True),
            (("a",), '{"x": "y"}', True),
        ],
    )
    def test_conflicts_exit_2(
        self, names: tuple[str, ...], filter_str: str | None, select_all: bool
    ) -> None:
        with pytest.raises(CliError, match=CONFLICT) as exc:
            ClusterSelection.from_params(names, filter_str, select_all)
        assert exc.value.exit_code == 2

    @pytest.mark.parametrize("text", ["not json", "{bad"])
    def test_invalid_json_exits_2(self, text: str) -> None:
        with pytest.raises(CliError, match="Invalid filter JSON") as exc:
            ClusterSelection.from_params((), text, False)
        assert exc.value.exit_code == 2

    @pytest.mark.parametrize("text", ["[1]", '"x"', "3"])
    def test_non_object_json_exits_2(self, text: str) -> None:
        with pytest.raises(CliError, match="expected a JSON object") as exc:
            ClusterSelection.from_params((), text, False)
        assert exc.value.exit_code == 2

    def test_empty_filter_object_exits_2(self) -> None:
        with pytest.raises(CliError, match="filter object is empty") as exc:
            ClusterSelection.from_params((), "{}", False)
        assert exc.value.exit_code == 2

    @pytest.mark.parametrize("text", ['{"env": 1}', '{"env": null}', '{"env": ["Prod"]}'])
    def test_non_string_filter_value_exits_2(self, text: str) -> None:
        with pytest.raises(CliError, match="must be a string") as exc:
            ClusterSelection.from_params((), text, False)
        assert exc.value.exit_code == 2

    def test_conflict_checked_before_json(self) -> None:
        with pytest.raises(CliError, match=CONFLICT):
            ClusterSelection.from_params(("a",), "not json", False)

    def test_pop_from_removes_the_parameters(self) -> None:
        kwargs: dict[str, object] = {
            "cluster_names": ("a",),
            "filter_str": None,
            "select_all": False,
            "other": 1,
        }
        sel = ClusterSelection.pop_from(kwargs)
        assert sel.names == ("a",)
        assert kwargs == {"other": 1}


class TestResolveConfigured:
    """``resolve_clusters`` for commands that work on configured clusters."""

    def test_names_in_order(self, config: Config) -> None:
        sel = ClusterSelection.from_params(("beta", "alpha"), None, False)
        assert list(resolve_clusters(config, sel)) == ["beta", "alpha"]

    def test_one_unknown_name(self, config: Config) -> None:
        sel = ClusterSelection.from_params(("nope",), None, False)
        with pytest.raises(CliError) as exc:
            resolve_clusters(config, sel)
        assert exc.value.exit_code == 2
        assert exc.value.message == "Cluster 'nope' not found in configuration."
        assert any("Available clusters:" in h and "alpha" in h for h in exc.value.hints)

    def test_several_unknown_names(self, config: Config) -> None:
        sel = ClusterSelection.from_params(("x", "alpha", "y"), None, False)
        with pytest.raises(CliError) as exc:
            resolve_clusters(config, sel)
        assert exc.value.message == "Clusters 'x', 'y' not found in configuration."

    def test_filter(self, config: Config) -> None:
        sel = ClusterSelection.from_params((), '{"env": "Dev"}', False)
        assert list(resolve_clusters(config, sel)) == ["beta"]

    def test_filter_by_scope(self, config: Config) -> None:
        sel = ClusterSelection.from_params((), '{"scope": "Org1"}', False)
        assert list(resolve_clusters(config, sel)) == ["in-scope"]

    def test_all(self, config: Config) -> None:
        sel = ClusterSelection.from_params((), None, True)
        assert sorted(resolve_clusters(config, sel)) == ["alpha", "beta", "in-scope"]

    def test_filter_matching_nothing_exits_2(self, config: Config) -> None:
        sel = ClusterSelection.from_params((), '{"env": "Nowhere"}', False)
        with pytest.raises(CliError, match="matches no configured cluster") as exc:
            resolve_clusters(config, sel)
        assert exc.value.exit_code == 2
        assert 'Filter {"env": "Nowhere"}' in str(exc.value)


class TestResolveCached:
    """``resolve_clusters`` for commands that read the cache."""

    def test_all_uses_cached_names(self, config: Config) -> None:
        sel = ClusterSelection.from_params((), None, True)
        result = resolve_clusters(config, sel, cached_names=["gone", "alpha"])
        assert list(result) == ["gone", "alpha"]

    def test_unconfigured_name_passes_through(self, config: Config) -> None:
        sel = ClusterSelection.from_params(("removed",), None, False)
        assert list(resolve_clusters(config, sel, cached_names=[])) == ["removed"]

    def test_filter_matches_against_config(self, config: Config) -> None:
        sel = ClusterSelection.from_params((), '{"env": "Prod"}', False)
        result = resolve_clusters(config, sel, cached_names=["beta"])
        assert sorted(result) == ["alpha", "in-scope"]
