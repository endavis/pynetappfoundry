"""Tests for the completeness problems the data layer reports (#1353)."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from pynetappfoundry.cache._registry import model_registry
from pynetappfoundry.cache.completeness import (
    CollectionGap,
    Completeness,
    FetchProblem,
)
from pynetappfoundry.cache.field_mapping import FieldMapping, TypeMapping
from pynetappfoundry.cache.occm_collector import OccmAgentSnapshot, OccmSnapshot
from pynetappfoundry.cache.occm_db import OccmCacheDB
from pynetappfoundry.console.discovery import ConsoleInventory
from pynetappfoundry.data._per_parent import fetch_per_parent
from pynetappfoundry.data._routing import RoutingDecision
from pynetappfoundry.data.aiqum_backend import AiqumBackend, _records_at_path
from pynetappfoundry.data.backends import Backend, OntapBackend
from pynetappfoundry.data.dii_backend import DiiBackend, _records_from_response
from pynetappfoundry.data.occm_backend import OccmBackend
from pynetappfoundry.data.source import DataSource
from pynetappfoundry.models.console.cvo.get_onprem_working_environments import ResponseBody

from .conftest import FakeVolume
from .test_per_parent import PerParentChild, PerParentParent, _http_error

_SECRET_HOST = "https://secret-host.example.com"


def _mapping(api_type: str = "dii", **overrides: Any) -> TypeMapping:
    kwargs: dict[str, Any] = {
        "name": "ProblemThing",
        "model_class": PerParentChild,
        "api_endpoint": "/things",
        "api_type": api_type,
        "identifier_field": "key",
        "records_path": "records",
        "fields": (FieldMapping(cache_attr="key"),),
    }
    kwargs.update(overrides)
    return TypeMapping(**kwargs)


# --- Backend base -----------------------------------------------------------


class _Plain(Backend):
    def query(self, *args: Any, **kwargs: Any) -> list[Any]:
        return []


def test_take_problems_returns_and_clears() -> None:
    backend = _Plain(MagicMock())
    problem = FetchProblem(mapping="m", reason="failed")
    backend._problems.append(problem)

    assert backend.take_problems() == [problem]
    assert backend.take_problems() == []


def test_default_cache_gaps_is_empty() -> None:
    assert _Plain(MagicMock()).cache_gaps(_mapping(), "c1") == []


# --- fetch_per_parent -------------------------------------------------------


@pytest.fixture
def parent_registered() -> Iterator[None]:
    m = TypeMapping(
        name="PerParentParent",
        model_class=PerParentParent,
        api_endpoint="/parents",
        api_type="aiqum",
        identifier_field="key",
        fields=(FieldMapping(cache_attr="key"), FieldMapping(cache_attr="name")),
    )
    model_registry.register_mapping("PerParentParent", m)
    try:
        yield
    finally:
        model_registry._mappings.pop("PerParentParent", None)
        model_registry._mappings_by_class.pop(PerParentParent, None)


@pytest.mark.usefixtures("parent_registered")
class TestFetchPerParentProblems:
    def _run(
        self, parents: list[PerParentParent], problems: list[FetchProblem], gone: str = ""
    ) -> list[Any]:
        child = _mapping(
            api_type="aiqum",
            api_endpoint="/parents/{key}/children",
            parent_mapping="PerParentParent",
            parent_id_field="key",
        )

        def fetch_child(path_params: dict[str, str]) -> list[Any]:
            if path_params["key"] == gone:
                raise _http_error(404, f"{_SECRET_HOST} body")
            return [{"key": path_params["key"]}]

        return fetch_per_parent(
            child,
            ["key"],
            query_parents=lambda _m, _d: parents,
            fetch_child=fetch_child,
            log_prefix="T",
            problems=problems,
        )

    def test_parent_without_id_is_reported_and_skipped(self) -> None:
        problems: list[FetchProblem] = []

        out = self._run([PerParentParent(key=None, name="p0"), PerParentParent(key="a")], problems)

        assert out == [{"key": "a"}]
        assert [(p.reason, p.parent, p.mapping) for p in problems] == [
            ("skipped_parent", "p0", "ProblemThing")
        ]
        assert problems[0].affects_completeness

    def test_vanished_parent_is_reported_but_not_completeness_affecting(self) -> None:
        problems: list[FetchProblem] = []

        self._run([PerParentParent(key="a", name="pa"), PerParentParent(key="b")], problems, "a")

        assert [(p.reason, p.parent) for p in problems] == [("parent_gone", "pa")]
        assert not problems[0].affects_completeness
        assert _SECRET_HOST not in repr(problems)

    def test_no_sink_still_works(self) -> None:
        assert self._run([PerParentParent(key="a")], []) == [{"key": "a"}]


# --- DII --------------------------------------------------------------------


class TestDiiProblems:
    def test_missing_records_path_is_reported(self) -> None:
        problems: list[FetchProblem] = []

        assert _records_from_response(_mapping(), {"other": []}, problems) == []

        assert [(p.reason, p.mapping, p.request) for p in problems] == [
            ("missing_records", "ProblemThing", "/things")
        ]

    def test_non_list_records_is_reported(self) -> None:
        problems: list[FetchProblem] = []

        _records_from_response(_mapping(), {"records": {"a": 1}}, problems)

        assert [p.reason for p in problems] == ["bad_response"]

    def test_unexpected_type_is_reported(self) -> None:
        problems: list[FetchProblem] = []

        _records_from_response(_mapping(records_path=""), "text", problems)

        assert [p.reason for p in problems] == ["bad_response"]

    def test_good_response_reports_nothing(self) -> None:
        problems: list[FetchProblem] = []

        assert _records_from_response(_mapping(), {"records": [{"key": "a"}]}, problems) == [
            {"key": "a"}
        ]
        assert problems == []

    def test_backend_query_collects_the_problem(self) -> None:
        backend = DiiBackend(MagicMock())
        mapping = _mapping()
        client = MagicMock()
        client.get_all_pages.return_value = {"other": []}
        decision = RoutingDecision(cache_fields=(), live_fields=("key",))

        with patch.object(backend, "_get_api_client", return_value=client):
            assert backend.query(PerParentChild, mapping, decision, "t", {}) == []

        assert [p.reason for p in backend.take_problems()] == ["missing_records"]
        assert backend.take_problems() == []


# --- AIQUM ------------------------------------------------------------------


class TestAiqumProblems:
    def test_records_at_path_reports_missing_and_non_list(self) -> None:
        mapping = _mapping(api_type="aiqum")
        problems: list[FetchProblem] = []

        assert _records_at_path(mapping, {"x": 1}, problems) == []
        assert _records_at_path(mapping, {"records": 3}, problems) == []

        assert [p.reason for p in problems] == ["missing_records", "bad_response"]

    def test_backend_reports_a_bad_singleton(self) -> None:
        backend = AiqumBackend(MagicMock())
        mapping = _mapping(api_type="aiqum", response_shape="singleton")
        client = MagicMock()
        client.call_endpoint.return_value = ["not", "a", "dict"]
        decision = RoutingDecision(cache_fields=(), live_fields=("key",))

        with patch.object(backend, "_get_api_client", return_value=client):
            assert backend.query(PerParentChild, mapping, decision, "a1", {}) == []

        problems = backend.take_problems()
        assert [p.reason for p in problems] == ["bad_response"]
        assert "list" in problems[0].detail
        assert "not" not in problems[0].detail.replace("expected", "")

    def test_a_callers_max_records_is_not_a_problem(self) -> None:
        backend = AiqumBackend(MagicMock())
        mapping = _mapping(api_type="aiqum")
        client = MagicMock()
        client.get_all_records.return_value = {"records": [{"key": "a"}]}
        decision = RoutingDecision(cache_fields=(), live_fields=("key",))

        with patch.object(backend, "_get_api_client", return_value=client):
            backend.query(PerParentChild, mapping, decision, "a1", {"max_records": 1})

        assert backend.take_problems() == []


# --- ONTAP ------------------------------------------------------------------


class TestOntapProblems:
    def test_unexpected_singleton_is_reported(self, fake_volume_mapping: TypeMapping) -> None:
        backend = OntapBackend(MagicMock())
        mapping = dataclasses.replace(fake_volume_mapping, response_shape="singleton")
        client = MagicMock()
        client.call_endpoint.return_value = ["bad"]
        with (
            patch.object(backend, "_get_api_client", return_value=client),
            patch("pynetappfoundry.data.backends.call_singleton_endpoint", return_value=["bad"]),
        ):
            assert backend._fetch_singleton_raw(mapping, "c1", {}, ()) is None

        assert [p.reason for p in backend.take_problems()] == ["bad_response"]

    def test_filtered_live_read_without_records_is_reported(
        self, fake_volume_mapping: TypeMapping
    ) -> None:
        backend = OntapBackend(MagicMock())
        client = MagicMock()
        client.get_all_records.return_value = {"num_records": 0, "unexpected": True}
        with patch.object(backend, "_get_api_client", return_value=client):
            assert (
                backend._fetch_live_filtered(
                    FakeVolume, fake_volume_mapping, "c1", {"name": "x"}, ("name",)
                )
                == []
            )

        assert [p.reason for p in backend.take_problems()] == ["missing_records"]

    def test_orphan_children_are_reported(self) -> None:
        backend = OntapBackend(MagicMock())
        mapping = TypeMapping(
            name="Multi",
            model_class=FakeVolume,
            api_endpoint="/a/{svm.uuid}/b",
            api_type="ontap",
            fields=(FieldMapping(cache_attr="uuid"),),
        )
        good = MagicMock(svm=MagicMock(uuid="s1"))
        bad = MagicMock(svm=MagicMock(uuid=""))

        backend._resolve_parent_uuids(mapping, [good, bad], "c1", ("svm.uuid",))

        problems = backend.take_problems()
        assert [(p.reason, p.mapping) for p in problems] == [("skipped_parent", "Multi")]

    def test_fetch_receives_the_sink(self, fake_volume_mapping: TypeMapping) -> None:
        backend = OntapBackend(MagicMock())
        live = tuple(
            f.cache_attr for f in fake_volume_mapping.fields if f.cache_strategy != "derived"
        )
        with (
            patch.object(backend, "_get_api_client", return_value=MagicMock()),
            patch("pynetappfoundry.data.backends.fetch", return_value=[]) as fetch_mock,
        ):
            backend.query(
                FakeVolume,
                fake_volume_mapping,
                RoutingDecision(cache_fields=(), live_fields=live),
                "c1",
                {},
            )

        assert fetch_mock.call_args.kwargs["problems"] is backend._problems

    def test_cache_gaps_reads_the_models_cache_path(self, fake_volume_mapping: TypeMapping) -> None:
        backend = OntapBackend(MagicMock())
        gap = CollectionGap("c1", "storage.volumes", Completeness.UNKNOWN)
        db = MagicMock()
        db.collection_gaps.return_value = [gap]
        with (
            patch.object(OntapBackend, "_cache_db", db),
            patch.object(backend, "_resolve_metadata_path", return_value="storage.volumes"),
        ):
            assert backend.cache_gaps(fake_volume_mapping, "c1") == [gap]

        db.collection_gaps.assert_called_once_with("c1", ["storage.volumes"])

    def test_cache_gaps_for_a_model_without_a_cache_path_is_empty(
        self, fake_volume_mapping: TypeMapping
    ) -> None:
        backend = OntapBackend(MagicMock())
        with patch.object(backend, "_resolve_metadata_path", side_effect=ValueError("none")):
            assert backend.cache_gaps(fake_volume_mapping, "c1") == []


# --- OCCM -------------------------------------------------------------------

_OCCM_MAPPING = "OccmOnpremWorkingEnvironment"


@pytest.fixture
def occm_db(tmp_path: Path) -> Iterator[OccmCacheDB]:
    with (
        OccmCacheDB(db_path=tmp_path / "occm_cache.db") as db,
        patch.object(OccmBackend, "_cache_db", db),
        patch.object(OccmBackend, "_cache_exists", return_value=True),
    ):
        yield db


def _occm_set(db: OccmCacheDB, **kwargs: Any) -> None:
    agent = OccmAgentSnapshot(
        agent_id="agent-1",
        scope=None,
        organization_id=None,
        cached_at=datetime.now(UTC),
        records={_OCCM_MAPPING: [ResponseBody(publicId="p1", name="n").model_dump(mode="json")]},
    )
    db.set(
        OccmSnapshot(
            cached_at=datetime.now(UTC),
            inventory=ConsoleInventory(),
            agents=(agent,),
            **kwargs,
        )
    )


def _occm_backend() -> OccmBackend:
    config = MagicMock()
    config.data = {"connectors": {"c1": {"agent_id": "agent-1"}}}
    return OccmBackend(config)


class TestOccmCacheGaps:
    def _mapping(self) -> TypeMapping:
        mapping = model_registry.get_mapping(_OCCM_MAPPING)
        assert mapping is not None
        return mapping

    def test_complete_has_no_gap(self, occm_db: OccmCacheDB) -> None:
        _occm_set(occm_db)

        assert _occm_backend().cache_gaps(self._mapping(), "c1") == []

    def test_never_collected_is_unknown(self, occm_db: OccmCacheDB) -> None:
        gaps = _occm_backend().cache_gaps(self._mapping(), "c1")

        assert [(g.path, g.state) for g in gaps] == [(_OCCM_MAPPING, Completeness.UNKNOWN)]

    def test_failed_mapping_is_incomplete_with_its_reason(self, occm_db: OccmCacheDB) -> None:
        _occm_set(occm_db)
        _occm_set(
            occm_db,
            failed_mappings=(("agent-1", _OCCM_MAPPING),),
            mapping_errors={("agent-1", _OCCM_MAPPING): "ValidationError: name"},
        )

        gaps = _occm_backend().cache_gaps(self._mapping(), "c1")

        assert [(g.state, g.problems[0].detail) for g in gaps] == [
            (Completeness.INCOMPLETE, "ValidationError: name")
        ]

    def test_uncached_mapping_has_no_gap(self, occm_db: OccmCacheDB) -> None:
        other = _mapping(api_type="occm", name="OccmNotCached")

        assert _occm_backend().cache_gaps(other, "c1") == []


# --- DataSource / QueryBuilder ---------------------------------------------


def _fake_backend(
    results: list[Any],
    problems: list[FetchProblem] | None = None,
    gaps: list[CollectionGap] | None = None,
) -> MagicMock:
    backend = MagicMock()
    backend.live_only = False
    backend.is_live_only.return_value = False
    backend.query.return_value = results
    backend.take_problems.side_effect = lambda: list(problems or [])
    backend.cache_gaps.return_value = list(gaps or [])
    return backend


class TestQueryBuilderProblems:
    def test_live_problems_are_reported(
        self, fake_volume_mapping: TypeMapping, mock_config: Any
    ) -> None:
        problem = FetchProblem(mapping="FakeVolume", reason="skipped_parent")
        ds = DataSource(mock_config)
        backend = _fake_backend([FakeVolume(uuid="u1")], problems=[problem])
        ds._backends["ontap"] = backend
        builder = ds.query(FakeVolume, cluster="c1", source="live").fields("name")

        assert builder.problems == []
        list(builder)

        assert builder.problems == [problem]
        backend.cache_gaps.assert_not_called()
        assert ds.problems_for("c1") == [problem]
        assert ds.problems_for("other") == []

    def test_cache_gaps_are_reported_when_the_cache_answered(
        self, fake_volume_mapping: TypeMapping, mock_config: Any
    ) -> None:
        gap = CollectionGap("c1", "storage.volumes", Completeness.INCOMPLETE)
        ds = DataSource(mock_config)
        ds._backends["ontap"] = _fake_backend([FakeVolume(uuid="u1")], gaps=[gap])
        builder = ds.query(FakeVolume, cluster="c1", source="cache")

        list(builder)

        assert builder.problems == [gap]

    def test_complete_query_has_no_problems(
        self, fake_volume_mapping: TypeMapping, mock_config: Any
    ) -> None:
        ds = DataSource(mock_config)
        ds._backends["ontap"] = _fake_backend([FakeVolume(uuid="u1")])
        builder = ds.query(FakeVolume, cluster="c1", source="cache")

        list(builder)

        assert builder.problems == []
        assert ds.problems_for("c1") == []

    def test_auto_fallback_to_live_does_not_report_cache_gaps(
        self, fake_volume_mapping: TypeMapping, mock_config: Any
    ) -> None:
        gap = CollectionGap("c1", "storage.volumes", Completeness.UNKNOWN)
        ds = DataSource(mock_config)
        backend = _fake_backend([], gaps=[gap])
        backend.has_cache_entry.return_value = False
        ds._backends["ontap"] = backend
        builder = ds.query(FakeVolume, cluster="c1", source="auto")

        list(builder)

        assert backend.query.call_count == 2
        assert builder.problems == []

    def test_problems_accumulate_without_duplicates(
        self, fake_volume_mapping: TypeMapping, mock_config: Any
    ) -> None:
        problem = FetchProblem(mapping="FakeVolume", reason="failed")
        ds = DataSource(mock_config)
        ds._backends["ontap"] = _fake_backend([], problems=[problem])

        list(ds.query(FakeVolume, cluster="c1", source="live").fields("name"))
        list(ds.query(FakeVolume, cluster="c1", source="live").fields("name"))

        assert ds.problems_for("c1") == [problem]

    def test_stale_backend_problems_are_dropped_before_a_query(
        self, fake_volume_mapping: TypeMapping, mock_config: Any
    ) -> None:
        stale = FetchProblem(mapping="Other", reason="failed")
        backend = OntapBackend(mock_config)
        backend._problems.append(stale)
        ds = DataSource(mock_config)
        ds._backends["ontap"] = backend
        with patch.object(OntapBackend, "query", return_value=[]):
            builder = ds.query(FakeVolume, cluster="c1", source="live").fields("name")
            list(builder)

        assert builder.problems == []
