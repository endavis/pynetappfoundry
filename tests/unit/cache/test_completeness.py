"""Tests for completeness records and gaps (#1353)."""

from __future__ import annotations

import pytest

from pynetappfoundry.cache.completeness import (
    CollectionGap,
    CollectionStatus,
    Completeness,
    FetchProblem,
    complete_statuses,
    gaps_for,
    paths_for_field,
    problem_from_exception,
    request_path,
    worst,
)
from pynetappfoundry.clients.openapi import PaginationLimitError


class TestRequestPath:
    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("/storage/volumes?fields=*&name=x", "/storage/volumes"),
            ("https://host.example.com/api/storage/volumes?fields=*", "/api/storage/volumes"),
            ("", ""),
        ],
    )
    def test_strips_host_and_query(self, url: str, expected: str) -> None:
        assert request_path(url) == expected


class TestFetchProblem:
    def test_only_a_vanished_parent_does_not_affect_completeness(self) -> None:
        assert FetchProblem("m", "parent_gone").affects_completeness is False
        for reason in ("skipped_parent", "not_permitted", "failed", "bad_response"):
            assert FetchProblem("m", reason).affects_completeness is True

    def test_exception_message_and_host_never_reach_the_problem(self) -> None:
        error = ConnectionError("https://secret.example.com failed with token abc123")
        problem = problem_from_exception(
            "Vol", error, request="https://secret.example.com/api/volumes?token=abc123"
        )
        text = repr(problem)
        assert "secret.example.com" not in text
        assert "abc123" not in text
        assert problem.detail == "ConnectionError"
        assert problem.request == "/api/volumes"

    def test_pagination_limit_marks_truncated(self) -> None:
        problem = problem_from_exception("Vol", PaginationLimitError("/v", 5, 500))
        assert problem.truncated is True

    def test_stored_form_round_trips(self) -> None:
        stored = FetchProblem("m", "failed", "/p", "parent1", "X", True).to_model()
        assert (stored.mapping, stored.reason, stored.request, stored.parent) == (
            "m",
            "failed",
            "/p",
            "parent1",
        )
        assert stored.truncated is True


class TestCollectionStatus:
    def test_no_problems_is_complete(self) -> None:
        status = CollectionStatus.from_problems("nodes", [])
        assert status.completeness is Completeness.COMPLETE

    def test_vanished_parent_alone_stays_complete(self) -> None:
        status = CollectionStatus.from_problems("storage.x", [FetchProblem("m", "parent_gone")])
        assert status.completeness is Completeness.COMPLETE
        assert len(status.problems) == 1

    def test_skipped_parent_is_incomplete(self) -> None:
        status = CollectionStatus.from_problems("storage.x", [FetchProblem("m", "skipped_parent")])
        assert status.completeness is Completeness.INCOMPLETE

    def test_unread_is_incomplete_without_problems(self) -> None:
        assert (
            CollectionStatus.from_problems("cloud", [], unread=True).completeness
            is Completeness.INCOMPLETE
        )

    @pytest.mark.parametrize("state", ["", "garbage", "COMPLETE "])
    def test_unrecognised_state_reads_unknown(self, state: str) -> None:
        assert CollectionStatus(metadata_path="x", state=state).completeness is Completeness.UNKNOWN

    def test_json_round_trip(self) -> None:
        status = CollectionStatus.from_problems(
            "storage.x", [FetchProblem("m", "failed", "/p", detail="X", truncated=True)]
        )
        status.rows_kept = True
        again = CollectionStatus.model_validate_json(status.model_dump_json())
        assert again.completeness is Completeness.INCOMPLETE
        assert again.rows_kept is True
        assert again.truncated is True
        assert again.problems[0].request == "/p"


class TestGapsFor:
    def test_complete_paths_are_not_gaps(self) -> None:
        assert gaps_for("c1", complete_statuses(), ["nodes", "storage.volumes"]) == []

    def test_missing_path_is_unknown_gap(self) -> None:
        [gap] = gaps_for("c1", [], ["nodes"])
        assert gap == CollectionGap("c1", "nodes", Completeness.UNKNOWN)
        assert "no completeness recorded" in gap.describe()

    def test_incomplete_gap_names_cluster_path_and_reason(self) -> None:
        status = CollectionStatus.from_problems(
            "storage.volumes", [FetchProblem("OntapVolume", "skipped_parent")]
        )
        [gap] = gaps_for("c1", [status], ["storage.volumes"])
        text = gap.describe()
        assert text.startswith("c1: storage.volumes is incomplete")
        assert "skipped_parent" in text

    def test_only_requested_paths_are_checked(self) -> None:
        bad = CollectionStatus.from_problems("cloud", [], unread=True)
        assert gaps_for("c1", [bad], ["nodes"]) != []  # nodes has no status: unknown
        assert [g.path for g in gaps_for("c1", [*complete_statuses(), bad], ["nodes"])] == []


class TestPaths:
    def test_paths_for_field_covers_children(self) -> None:
        paths = paths_for_field("storage")
        assert "storage.volumes" in paths
        assert all(p.startswith("storage.") for p in paths)

    def test_top_level_list_field_is_its_own_path(self) -> None:
        assert paths_for_field("nodes") == ["nodes"]

    def test_network_includes_container_and_children(self) -> None:
        paths = paths_for_field("network")
        assert "network" in paths
        assert "network.ip_interfaces" in paths

    def test_status_table_is_not_a_data_path(self) -> None:
        assert paths_for_field("collection_status") == []
        assert all(s.metadata_path != "collection_status" for s in complete_statuses())

    def test_complete_statuses_cover_every_data_path(self) -> None:
        covered = {s.metadata_path for s in complete_statuses()}
        assert {"cloud", "mediator", "storage.volumes", "network"} <= covered
        assert all(s.completeness is Completeness.COMPLETE for s in complete_statuses())


class TestWorst:
    def test_ordering(self) -> None:
        c, i, u = Completeness.COMPLETE, Completeness.INCOMPLETE, Completeness.UNKNOWN
        assert worst([c, c]) is c
        assert worst([c, u]) is u
        assert worst([c, u, i]) is i
        assert worst([]) is u
