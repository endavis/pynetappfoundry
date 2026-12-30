"""Tests for the cache refresh orchestration library."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from pynetappfoundry.cache import CachedClusterMetadata, CacheHistoryDB, ClusterMetadataDB
from pynetappfoundry.cache.refresher import (
    CacheRefresher,
    ClusterProgress,
    ClusterRefreshResult,
    RefreshStatus,
    categorize_failure,
    effective_workers,
)
from pynetappfoundry.models.ontap.cluster.model import OntapCluster, OntapClusterVersion
from pynetappfoundry.models.ontap.private.cli.vserver.services.web.model import (
    OntapSvmWebService,
)

MODULE = "pynetappfoundry.cache.refresher"


def _metadata(name: str, version: str = "9.14.1") -> CachedClusterMetadata:
    return CachedClusterMetadata(
        cluster_name=name,
        cluster=OntapCluster(name=name, version=OntapClusterVersion(full=version)),
    )


class _Observer:
    """Records observer events."""

    def __init__(self) -> None:
        self.started: list[tuple[str, int, int]] = []
        self.finished: list[tuple[ClusterRefreshResult, int, int]] = []
        self.started_threads: list[threading.Thread] = []
        self.finished_threads: list[threading.Thread] = []
        self.sink: MagicMock = MagicMock()

    def cluster_started(self, name: str, index: int, total: int) -> ClusterProgress | None:
        self.started.append((name, index, total))
        self.started_threads.append(threading.current_thread())
        return self.sink

    def cluster_finished(
        self,
        result: ClusterRefreshResult,
        progress: ClusterProgress | None,
        completed: int,
        total: int,
    ) -> None:
        self.finished.append((result, completed, total))
        self.finished_threads.append(threading.current_thread())


@pytest.fixture
def config() -> MagicMock:
    cfg = MagicMock()
    cfg.data = {"clusters": {n: {"ip": f"10.0.0.{i}"} for i, n in enumerate(["c1", "c2", "c3"])}}
    cfg.get_user.return_value = ("admin", "pw")
    cfg.settings = {}
    return cfg


@pytest.fixture
def dbs() -> Iterator[tuple[ClusterMetadataDB, CacheHistoryDB]]:
    db = ClusterMetadataDB(db_path=":memory:")
    history = CacheHistoryDB(db_path=":memory:")
    yield db, history
    history.close()
    db.close()


def _history_count(history: CacheHistoryDB) -> int:
    row = history.conn.execute("SELECT COUNT(*) FROM cache_changes").fetchone()
    return int(row[0])


class TestHelpers:
    def test_effective_workers(self) -> None:
        assert effective_workers(4, 0) == 1
        assert effective_workers(4, 1) == 1
        assert effective_workers(4, 3) == 3
        assert effective_workers(2, 5) == 2
        assert effective_workers(1, 5) == 1

    def test_categorize_failure(self) -> None:
        assert categorize_failure(RuntimeError("CLI_FAILURE: boom")) == ("CLI", "boom")
        assert categorize_failure(RuntimeError("API_FAILURE: bad")) == ("API", "bad")
        assert categorize_failure(RuntimeError("Collection failed for phase x"))[0] == "API"
        assert categorize_failure(ValueError("odd")) == ("API", "ValueError: odd")

    def test_result_failure_text(self) -> None:
        assert ClusterRefreshResult("c", RefreshStatus.OK).failure is None
        assert ClusterRefreshResult("c", RefreshStatus.NO_CLIENTS).failure == "No clients available"
        failed = ClusterRefreshResult(
            "c", RefreshStatus.COLLECT_FAILED, RuntimeError("CLI_FAILURE: x")
        )
        assert failed.failure == "CLI: x"


class TestLoadPrevious:
    def _refresher(self, snapshot: dict[str, Any] | None) -> CacheRefresher:
        history = MagicMock()
        history.get_latest_snapshot.return_value = snapshot
        return CacheRefresher(MagicMock(), MagicMock(), history)

    def test_no_snapshot(self) -> None:
        assert self._refresher(None)._load_previous("c1") is None

    def test_incompatible_schema_returns_none(self) -> None:
        snapshot = {"after_json": '{"cache_version": "0.0.0-nope"}'}
        with patch(f"{MODULE}.is_schema_compatible", return_value=False):
            assert self._refresher(snapshot)._load_previous("c1") is None

    def test_unparseable_returns_none(self) -> None:
        assert self._refresher({"after_json": "not json"})._load_previous("c1") is None

    def test_valid_snapshot_loaded(self) -> None:
        snapshot = {"after_json": _metadata("c1").model_dump_json()}
        loaded = self._refresher(snapshot)._load_previous("c1")
        assert loaded is not None
        assert loaded.cluster_name == "c1"


@pytest.fixture
def patched_clients() -> Iterator[dict[str, MagicMock]]:
    with (
        patch(f"{MODULE}.ONTAPAPIClient") as api,
        patch(f"{MODULE}.ONTAPCLI") as cli,
        patch(f"{MODULE}.MetadataCollector") as collector,
    ):
        collector.return_value.collect_all.side_effect = lambda name: _metadata(name)
        yield {"api": api, "cli": cli, "collector": collector}


class TestRunSequential:
    def test_initial_capture_then_identical_then_changed(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        db, history = dbs
        refresher = CacheRefresher(config, db, history)
        obs = _Observer()

        summary = refresher.run(["c1"], workers=1, observer=obs)
        assert summary.succeeded == 1
        assert summary.failed == 0
        assert _history_count(history) == 1
        assert db.get("c1") is not None
        assert obs.started == [("c1", 1, 1)]

        # Identical second run records no new history.
        refresher.run(["c1"], workers=1, observer=_Observer())
        assert _history_count(history) == 1

        # A changed run records exactly one more entry.
        patched_clients["collector"].return_value.collect_all.side_effect = lambda n: _metadata(
            n, "9.15.1"
        )
        refresher.run(["c1"], workers=1, observer=_Observer())
        assert _history_count(history) == 2

    def test_restricted_fields_keep_previous_rows(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        db, history = dbs
        refresher = CacheRefresher(config, db, history)
        service = OntapSvmWebService(vserver="svm1", name="sysmgr", enabled=True)

        def with_service(name: str) -> CachedClusterMetadata:
            md = _metadata(name)
            md.storage.svm_web_services = [service]
            return md

        collect = patched_clients["collector"].return_value
        collect.collect_all.side_effect = with_service
        refresher.run(["c1"], workers=1, observer=_Observer())
        assert _history_count(history) == 1

        # The role is now refused: the fetch comes back empty and is flagged.
        collect.collect_all.side_effect = lambda n: _metadata(n)
        collect.restricted_fields = ["storage.svm_web_services"]
        obs = _Observer()
        summary = refresher.run(["c1"], workers=1, observer=obs)

        assert summary.succeeded == 1
        cached = db.get("c1")
        assert cached is not None
        assert cached.storage.svm_web_services == [service]
        assert _history_count(history) == 1  # no "removed" change recorded
        result = obs.finished[0][0]
        assert result.warnings == (
            "c1: storage.svm_web_services not permitted for this role; kept the previous rows",
        )

    def test_restricted_fields_without_previous_snapshot(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        patched_clients["collector"].return_value.restricted_fields = ["storage.cloud_targets"]
        obs = _Observer()
        CacheRefresher(config, *dbs).run(["c1"], workers=1, observer=obs)
        assert obs.finished[0][0].warnings == (
            "c1: storage.cloud_targets not permitted for this role; no previous rows to keep",
        )

    def test_no_clients(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        patched_clients["api"].side_effect = RuntimeError("no api")
        patched_clients["cli"].side_effect = RuntimeError("no cli")
        obs = _Observer()
        summary = CacheRefresher(config, *dbs).run(["c1"], workers=1, observer=obs)
        assert summary.results[0].status is RefreshStatus.NO_CLIENTS
        assert summary.failures == {"c1": ["No clients available"]}
        kinds = [c.args[0] for c in obs.sink.on_client_unavailable.call_args_list]
        assert kinds == ["API", "CLI"]
        patched_clients["collector"].assert_not_called()

    def test_collect_failure_still_disconnects_cli(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        patched_clients["collector"].return_value.collect_all.side_effect = RuntimeError(
            "API_FAILURE: nope"
        )
        obs = _Observer()
        summary = CacheRefresher(config, *dbs).run(["c1"], workers=1, observer=obs)
        assert summary.results[0].status is RefreshStatus.COLLECT_FAILED
        assert summary.failures == {"c1": ["API: nope"]}
        patched_clients["cli"].return_value.disconnect.assert_called_once()
        obs.sink.on_collection_finished.assert_called_once_with(False)

    def test_persist_failure(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        db = MagicMock()
        db.set.side_effect = RuntimeError("disk full")
        summary = CacheRefresher(config, db, dbs[1]).run(["c1"], workers=1, observer=_Observer())
        assert summary.results[0].status is RefreshStatus.PERSIST_FAILED

    def test_no_executor_when_single_worker(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        with patch(f"{MODULE}.ThreadPoolExecutor") as executor:
            CacheRefresher(config, *dbs).run(["c1", "c2"], workers=1, observer=_Observer())
        executor.assert_not_called()


class TestRunParallel:
    def test_completion_counters_and_main_thread_persistence(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        db, history = dbs
        obs = _Observer()
        summary = CacheRefresher(config, db, history).run(
            ["c1", "c2", "c3"], workers=3, observer=obs
        )
        assert summary.succeeded == 3
        assert [c for _, c, _ in obs.finished] == [1, 2, 3]
        assert {t for _, _, t in obs.finished} == {3}
        assert sorted(r.cluster_name for r, _, _ in obs.finished) == ["c1", "c2", "c3"]
        main = threading.main_thread()
        assert all(t is main for t in obs.started_threads)
        assert all(t is main for t in obs.finished_threads)
        assert _history_count(history) == 3

    def test_exception_escaping_worker_is_collect_failure(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        with patch(f"{MODULE}._collect_cluster", side_effect=RuntimeError("worker died")):
            summary = CacheRefresher(config, *dbs).run(
                ["c1", "c2"], workers=2, observer=_Observer()
            )
        assert {r.status for r in summary.results} == {RefreshStatus.COLLECT_FAILED}


def _with_status(md: CachedClusterMetadata, *statuses: Any) -> CachedClusterMetadata:
    from pynetappfoundry.cache.completeness import complete_statuses

    named = {s.metadata_path for s in statuses}
    md.collection_status = [
        *(s for s in complete_statuses() if s.metadata_path not in named),
        *statuses,
    ]
    return md


class TestUnreadPathsKeepPreviousRows:
    """A cloud or mediator read that failed keeps the previous rows (#1353)."""

    @staticmethod
    def _unread(path: str) -> Any:
        from pynetappfoundry.cache.completeness import CollectionStatus

        return CollectionStatus.from_problems(path, [], unread=True)

    def test_failed_cloud_and_mediator_keep_previous_rows_and_record_no_removal(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        from pynetappfoundry.models.ontap.cloud.metadata.model import CloudMetadata
        from pynetappfoundry.models.ontap.cluster.mediators.model import OntapMediatorResponse

        db, history = dbs
        refresher = CacheRefresher(config, db, history)
        cloud = CloudMetadata(node="n1", provider="AWS")
        mediator = OntapMediatorResponse(ip_address="10.0.0.1")
        collect = patched_clients["collector"].return_value

        def good(name: str) -> CachedClusterMetadata:
            md = _metadata(name)
            md.cloud = [cloud]
            md.mediator = mediator
            return _with_status(md)

        collect.collect_all.side_effect = good
        collect.restricted_fields = []
        collect.unread_paths = []
        refresher.run(["c1"], workers=1, observer=_Observer())
        assert _history_count(history) == 1

        # Cloud CLI and mediator both failed: empty results, flagged unread.
        collect.collect_all.side_effect = lambda n: _with_status(
            _metadata(n), self._unread("cloud"), self._unread("mediator")
        )
        collect.unread_paths = ["cloud", "mediator"]
        obs = _Observer()
        summary = refresher.run(["c1"], workers=1, observer=obs)

        cached = db.get("c1")
        assert cached is not None
        assert cached.cloud == [cloud]
        assert cached.mediator.ip_address == "10.0.0.1"
        assert _history_count(history) == 1  # no removal recorded
        statuses = {s.metadata_path: s for s in cached.collection_status}
        assert statuses["cloud"].state == "incomplete"
        assert statuses["cloud"].rows_kept is True
        assert statuses["mediator"].rows_kept is True
        result = obs.finished[0][0]
        assert result.incomplete == ("cloud", "mediator")
        assert summary.incomplete == {"c1": ("cloud", "mediator")}
        assert result.warnings == (
            "c1: cloud could not be read; kept the previous rows",
            "c1: mediator could not be read; kept the previous rows",
        )

        # The next good refresh reports a real removal.
        collect.collect_all.side_effect = lambda n: _with_status(_metadata(n))
        collect.unread_paths = []
        obs = _Observer()
        summary = refresher.run(["c1"], workers=1, observer=obs)
        assert _history_count(history) == 2
        assert obs.finished[0][0].incomplete == ()
        assert summary.incomplete == {}
        cached = db.get("c1")
        assert cached is not None
        assert cached.cloud == []

    def test_rows_kept_is_false_when_the_previous_rows_were_incomplete(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        db, history = dbs
        refresher = CacheRefresher(config, db, history)
        collect = patched_clients["collector"].return_value
        collect.restricted_fields = []

        # First ever refresh: cloud unread and nothing to keep.
        collect.collect_all.side_effect = lambda n: _with_status(
            _metadata(n), self._unread("cloud")
        )
        collect.unread_paths = ["cloud"]
        obs = _Observer()
        refresher.run(["c1"], workers=1, observer=obs)
        assert obs.finished[0][0].warnings == (
            "c1: cloud could not be read; no previous rows to keep",
        )
        first = db.get("c1")
        assert first is not None
        assert {s.metadata_path: s.rows_kept for s in first.collection_status}["cloud"] is False

        # Second refresh: the previous rows were themselves not trusted.
        refresher.run(["c1"], workers=1, observer=_Observer())
        second = db.get("c1")
        assert second is not None
        assert {s.metadata_path: s.rows_kept for s in second.collection_status}["cloud"] is False

    def test_refused_path_keeps_the_permission_wording(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
    ) -> None:
        collect = patched_clients["collector"].return_value
        collect.restricted_fields = ["storage.svm_web_services"]
        collect.unread_paths = ["storage.svm_web_services"]
        obs = _Observer()
        CacheRefresher(config, *dbs).run(["c1"], workers=1, observer=obs)
        assert obs.finished[0][0].warnings == (
            "c1: storage.svm_web_services not permitted for this role; no previous rows to keep",
        )


def _status(
    path: str,
    problems: list[tuple[str, str]],
    *,
    state: str = "incomplete",
    truncated: bool = False,
) -> Any:
    from pynetappfoundry.cache.completeness import CollectionProblem, CollectionStatus

    return CollectionStatus(
        metadata_path=path,
        state=state,
        truncated=truncated,
        problems=[CollectionProblem(mapping=m, reason=r) for m, r in problems],
    )


class TestRefusedPrivatePaths:
    """Only a refused private CLI path is a refused-private gap (#1418)."""

    @staticmethod
    def _paths(*statuses: Any) -> tuple[str, ...]:
        from pynetappfoundry.cache.refresher import _refused_private_paths

        md = _metadata("c1")
        md.collection_status = list(statuses)
        return _refused_private_paths(md)

    def test_refused_private_cli_mapping_qualifies(self) -> None:
        status = _status("storage.svm_web_services", [("OntapSvmWebService", "not_permitted")])
        assert self._paths(status) == ("storage.svm_web_services",)

    def test_rows_kept_does_not_matter(self) -> None:
        status = _status("storage.svm_web_services", [("OntapSvmWebService", "not_permitted")])
        status.rows_kept = True
        assert self._paths(status) == ("storage.svm_web_services",)

    @pytest.mark.parametrize(
        "status",
        [
            _status("storage.cloud_targets", [("OntapCloudTarget", "not_permitted")]),
            _status("storage.svm_web_services", [("OntapSvmWebService", "failed")]),
            _status(
                "storage.svm_web_services",
                [("OntapSvmWebService", "not_permitted"), ("OntapSvmWebService", "failed")],
            ),
            _status(
                "storage.svm_web_services",
                [("OntapSvmWebService", "not_permitted"), ("OntapCloudTarget", "not_permitted")],
            ),
            _status(
                "storage.svm_web_services",
                [("OntapSvmWebService", "not_permitted")],
                truncated=True,
            ),
            _status("storage.svm_web_services", []),
            _status("storage.svm_web_services", [("NoSuchMapping", "not_permitted")]),
            _status(
                "storage.svm_web_services",
                [("OntapSvmWebService", "not_permitted")],
                state="unknown",
            ),
            _status(
                "storage.svm_web_services",
                [("OntapSvmWebService", "not_permitted")],
                state="complete",
            ),
        ],
    )
    def test_everything_else_does_not_qualify(self, status: Any) -> None:
        assert self._paths(status) == ()


class TestRefusedPrivateInRun:
    """The refuse is reported in ``refused_private`` and still stored as incomplete."""

    @staticmethod
    def _refused(md: CachedClusterMetadata) -> CachedClusterMetadata:
        return _with_status(
            md,
            _status("storage.svm_web_services", [("OntapSvmWebService", "not_permitted")]),
        )

    @pytest.mark.parametrize("with_previous", [False, True])
    def test_refused_path_is_in_both_lists(
        self,
        config: MagicMock,
        dbs: tuple[ClusterMetadataDB, CacheHistoryDB],
        patched_clients: dict[str, MagicMock],
        with_previous: bool,
    ) -> None:
        db, history = dbs
        refresher = CacheRefresher(config, db, history)
        collect = patched_clients["collector"].return_value
        collect.restricted_fields = []
        collect.unread_paths = []
        if with_previous:
            collect.collect_all.side_effect = lambda n: _with_status(_metadata(n))
            refresher.run(["c1"], workers=1, observer=_Observer())

        collect.collect_all.side_effect = lambda n: self._refused(_metadata(n))
        collect.restricted_fields = ["storage.svm_web_services"]
        collect.unread_paths = ["storage.svm_web_services"]
        obs = _Observer()
        summary = refresher.run(["c1"], workers=1, observer=obs)

        result = obs.finished[0][0]
        assert result.incomplete == ("storage.svm_web_services",)
        assert result.refused_private == ("storage.svm_web_services",)
        assert summary.incomplete == {"c1": ("storage.svm_web_services",)}
        assert summary.refused_private == {"c1": ("storage.svm_web_services",)}
        assert summary.persist_failed == 0
        cached = db.get("c1")
        assert cached is not None
        stored = {s.metadata_path: s for s in cached.collection_status}
        assert stored["storage.svm_web_services"].state == "incomplete"
        assert stored["storage.svm_web_services"].problems[0].reason == "not_permitted"

    def test_summary_counts_persist_failures(self) -> None:
        from pynetappfoundry.cache.refresher import RefreshSummary

        summary = RefreshSummary(
            [
                ClusterRefreshResult("a", RefreshStatus.OK),
                ClusterRefreshResult("b", RefreshStatus.PERSIST_FAILED, RuntimeError("x")),
                ClusterRefreshResult("c", RefreshStatus.COLLECT_FAILED, RuntimeError("y")),
            ]
        )
        assert summary.persist_failed == 1
        assert summary.refused_private == {}
