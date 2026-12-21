"""Tests for cache._registry module -- ModelRegistry (mappings only)."""

from __future__ import annotations

import importlib
import logging
import pkgutil
from typing import Any

import pytest
from pydantic import BaseModel

from pynetappfoundry.cache._registry import ModelRegistry, _ensure_bootstrapped


class TestModelRegistry:
    """Tests for ModelRegistry class."""

    def test_register_and_get_mapping(self) -> None:
        from pynetappfoundry.cache.field_mapping import TypeMapping

        registry = ModelRegistry()

        class Bar(BaseModel):
            pass

        mapping = TypeMapping(name="Bar", model_class=Bar, api_endpoint="/test")
        registry.register_mapping("BAR_MAPPING", mapping)
        assert registry.get_mapping("BAR_MAPPING") is mapping

    def test_get_mapping_missing(self) -> None:
        registry = ModelRegistry()
        assert registry.get_mapping("MISSING") is None

    def test_unregister_mapping_removes_from_both_indexes(self) -> None:
        from pynetappfoundry.cache.field_mapping import TypeMapping

        registry = ModelRegistry()

        class Baz(BaseModel):
            pass

        mapping = TypeMapping(name="Baz", model_class=Baz, api_endpoint="/baz")
        registry.register_mapping("BAZ", mapping)
        assert registry.get_mapping("BAZ") is mapping
        assert registry.get_mapping_by_model_class(Baz) is mapping

        registry.unregister_mapping("BAZ")
        assert registry.get_mapping("BAZ") is None
        assert registry.get_mapping_by_model_class(Baz) is None

    def test_unregister_mapping_is_idempotent(self) -> None:
        registry = ModelRegistry()
        # Must not raise on a name that was never registered.
        registry.unregister_mapping("NEVER_REGISTERED")
        registry.unregister_mapping("NEVER_REGISTERED")

    def test_mappings_property_returns_copy(self) -> None:
        from pynetappfoundry.cache.field_mapping import TypeMapping

        registry = ModelRegistry()

        class Qux(BaseModel):
            pass

        mapping = TypeMapping(name="Qux", model_class=Qux, api_endpoint="/q")
        registry.register_mapping("QUX", mapping)
        copy = registry.mappings
        copy["injected"] = mapping
        assert "injected" not in registry.mappings


class TestGlobalRegistryBootstrap:
    """Regression: importing ``pynetappfoundry.cache`` must register every
    TypeMapping under ``cache/ontap/**/mapping.py`` so later lookups via
    ``model_registry.get_mapping_by_model_class(model_class)`` succeed.

    Prior to the fix bundled with #524, importing ``pynetappfoundry.cache``
    only pulled in each sub-package's ``__init__.py`` (which imports the
    **model**, not the ``mapping.py``). As a result, many mapping modules
    never called ``register_mapping()``, and ``nf cache refresh`` failed at
    runtime with "fetch(): no TypeMapping registered for model class
    OntapCifsShare" (and similar) because the collector's phase methods
    pass model classes directly to ``fetchers.fetch()``.

    The fix: ``cache/__init__.py`` walks the ``cache.ontap`` package tree
    and explicitly imports every ``mapping.py`` module on first load.
    """

    def test_cifs_share_mapping_registered_after_cache_import(self) -> None:
        """A model whose mapping was previously missing registers now."""
        # Import the cache package (triggers the walk-packages bootstrap).
        import pynetappfoundry.cache  # noqa: F401  # import registers the hand-written mappings
        from pynetappfoundry.cache._registry import model_registry
        from pynetappfoundry.models.ontap.protocols.cifs.shares.model import (
            OntapCifsShare,
        )

        mapping = model_registry.get_mapping_by_model_class(OntapCifsShare)
        assert mapping is not None
        assert mapping.model_class is OntapCifsShare

    def test_broad_sample_of_mappings_registered(self) -> None:
        """Spot-check a representative sample across cache.ontap sub-trees."""
        import pynetappfoundry.cache  # noqa: F401  # import registers the hand-written mappings
        from pynetappfoundry.cache._registry import model_registry
        from pynetappfoundry.models.ontap.cluster.model import OntapCluster
        from pynetappfoundry.models.ontap.cluster.nodes.model import (
            OntapNodeResponse,
        )
        from pynetappfoundry.models.ontap.network.ip.interfaces.model import (
            OntapIpInterface,
        )
        from pynetappfoundry.models.ontap.protocols.cifs.services.model import (
            OntapCifsService,
        )
        from pynetappfoundry.models.ontap.protocols.cifs.shares.model import (
            OntapCifsShare,
        )
        from pynetappfoundry.models.ontap.storage.volumes.model import OntapVolume
        from pynetappfoundry.models.ontap.svm.svms.model import OntapSvm

        sample_models = (
            OntapCluster,
            OntapNodeResponse,
            OntapSvm,
            OntapCifsService,
            OntapCifsShare,
            OntapIpInterface,
            OntapVolume,
        )
        for model_class in sample_models:
            mapping = model_registry.get_mapping_by_model_class(model_class)
            assert mapping is not None, (
                f"No mapping registered for {model_class.__name__!r} — "
                "check cache/__init__.py mapping-import bootstrap."
            )
            assert mapping.model_class is model_class


class TestEnsureBootstrapped:
    """Tests for the ``_ensure_bootstrapped`` guard function."""

    def test_noop_when_cache_already_loaded(self) -> None:
        """Calling ``_ensure_bootstrapped`` after the cache package is loaded is a no-op."""
        import pynetappfoundry.cache  # noqa: F401  # loads the cache package first
        from pynetappfoundry.cache._registry import model_registry

        # Mappings register lazily on first lookup (ADR-0023, #960): populate one first.
        model_registry.get_mapping("CloudMetadata")

        # Snapshot current registry state
        before = dict(model_registry._mappings)
        assert len(before) > 0, "Registry should already be populated"

        # Calling the guard again must not raise or alter the registry
        _ensure_bootstrapped()

        after = dict(model_registry._mappings)
        assert before == after


class TestDuplicateRegistrationWarning:
    """Tests for the duplicate-registration warning guard (issue #603).

    When two mappings register under the same class name but target
    different model classes, ``register_mapping`` emits a
    ``logger.warning`` with both api_endpoint contexts.  This surfaces
    codegen regressions in CI/logs without making registry import a
    hard failure (last-wins is preserved for backward compat).
    """

    def test_warns_on_duplicate_with_different_model_class(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        from pynetappfoundry.cache.field_mapping import TypeMapping

        class ModelA(BaseModel):
            pass

        class ModelB(BaseModel):
            pass

        registry = ModelRegistry()
        first = TypeMapping(name="Foo", model_class=ModelA, api_endpoint="/a", api_type="dii")
        second = TypeMapping(name="Foo", model_class=ModelB, api_endpoint="/b", api_type="dii")

        registry.register_mapping("Foo", first)
        with caplog.at_level(logging.WARNING, logger="pynetappfoundry.cache._registry"):
            registry.register_mapping("Foo", second)

        # Warning was emitted with both api_endpoint contexts
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        msg = warnings[0].getMessage()
        assert "Foo" in msg
        assert "'/a'" in msg
        assert "'/b'" in msg
        assert "ModelA" in msg
        assert "ModelB" in msg

        # Last-wins: the second mapping is what the registry now holds
        assert registry.get_mapping("Foo") is second

    def test_no_warning_on_same_instance_reregister(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Re-registering the exact same mapping instance does not warn."""
        from pynetappfoundry.cache.field_mapping import TypeMapping

        class Model(BaseModel):
            pass

        registry = ModelRegistry()
        mapping = TypeMapping(name="Foo", model_class=Model, api_endpoint="/a")

        registry.register_mapping("Foo", mapping)
        with caplog.at_level(logging.WARNING, logger="pynetappfoundry.cache._registry"):
            registry.register_mapping("Foo", mapping)

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert not warnings, "re-registering same instance must not warn"

    def test_no_warning_when_model_class_matches(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Overlay-loader-style updates (same model_class, new instance) do not warn.

        ``overlay_loader.apply_overlay_to_mapping`` returns a new
        ``TypeMapping`` with updated field configs but the same
        ``model_class``.  Treating that as a duplicate would spam the
        log on every package import.
        """
        from pynetappfoundry.cache.field_mapping import TypeMapping

        class Model(BaseModel):
            pass

        registry = ModelRegistry()
        first = TypeMapping(name="Foo", model_class=Model, api_endpoint="/a")
        updated = TypeMapping(name="Foo", model_class=Model, api_endpoint="/a")

        registry.register_mapping("Foo", first)
        with caplog.at_level(logging.WARNING, logger="pynetappfoundry.cache._registry"):
            registry.register_mapping("Foo", updated)

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert not warnings, "same model_class update must not warn"
        assert registry.get_mapping("Foo") is updated


class TestNoDuplicateRegistrations:
    """Every generated mapping module registers a unique name (#894)."""

    def test_no_name_maps_to_multiple_model_classes(self) -> None:
        import pynetappfoundry.cache.aiqum as aiqum_pkg
        import pynetappfoundry.cache.dii as dii_pkg
        import pynetappfoundry.cache.ontap as ontap_pkg
        from pynetappfoundry.cache._registry import model_registry
        from pynetappfoundry.cache.field_mapping import TypeMapping

        _ensure_bootstrapped()
        seen: dict[str, list[type[BaseModel]]] = {}
        count = 0
        for pkg in (ontap_pkg, dii_pkg, aiqum_pkg):
            for info in pkgutil.walk_packages(pkg.__path__, pkg.__name__ + "."):
                if not info.name.endswith(".mapping"):
                    continue
                module = importlib.import_module(info.name)
                for attr, value in vars(module).items():
                    if attr.endswith("_MAPPING") and isinstance(value, TypeMapping):
                        seen.setdefault(value.name, []).append(value.model_class)
                        count += 1
        assert count > 0
        dupes = {n: [c.__module__ for c in cs] for n, cs in seen.items() if len(set(cs)) > 1}
        assert dupes == {}
        for name, classes in seen.items():
            registered = model_registry.get_mapping(name)
            assert registered is not None
            assert registered.model_class is classes[0]
        assert len(seen) == count

    def test_lowercased_model_class_names_are_unique(self) -> None:
        """Table name is ``model_class.__name__.lower()``; it must be unique (#923)."""
        import pynetappfoundry.cache.aiqum as aiqum_pkg
        import pynetappfoundry.cache.dii as dii_pkg
        import pynetappfoundry.cache.ontap as ontap_pkg
        from pynetappfoundry.cache.field_mapping import TypeMapping

        _ensure_bootstrapped()
        by_table: dict[str, set[type[BaseModel]]] = {}
        for pkg in (ontap_pkg, dii_pkg, aiqum_pkg):
            for info in pkgutil.walk_packages(pkg.__path__, pkg.__name__ + "."):
                if not info.name.endswith(".mapping"):
                    continue
                module = importlib.import_module(info.name)
                for attr, value in vars(module).items():
                    if attr.endswith("_MAPPING") and isinstance(value, TypeMapping):
                        by_table.setdefault(value.model_class.__name__.lower(), set()).add(
                            value.model_class
                        )
        assert by_table
        clashes = {t: sorted(c.__name__ for c in cs) for t, cs in by_table.items() if len(cs) > 1}
        assert clashes == {}


class TestSnaplockCollectionMappings:
    """Snaplock litigations / file-fingerprints are fetchable collections (#934)."""

    @pytest.mark.parametrize(
        "model_path",
        [
            ("litigations", "OntapSnaplockLitigation"),
            ("file_fingerprints", "OntapSnaplockFileFingerprint"),
        ],
    )
    def test_collection_mapping_is_envelope_without_parent(
        self, model_path: tuple[str, str]
    ) -> None:
        from pynetappfoundry.cache._registry import model_registry

        module, class_name = model_path
        model_class = getattr(
            importlib.import_module(
                f"pynetappfoundry.models.ontap.storage.snaplock.{module}.model"
            ),
            class_name,
        )
        mapping = model_registry.get_mapping_by_model_class(model_class)
        assert mapping is not None
        assert mapping.name == class_name
        assert mapping.response_shape == "envelope"
        assert "{" not in mapping.build_collection_url()
        assert mapping.parent_mapping is None
        assert mapping.identifier_field == "id"

    @pytest.mark.parametrize(
        "model_path",
        [
            ("files", "OntapSnaplockLitigationFileResponse"),
        ],
    )
    def test_children_resolve_parent_litigation(self, model_path: tuple[str, str]) -> None:
        from pynetappfoundry.cache._registry import model_registry

        module, class_name = model_path
        child_class = getattr(
            importlib.import_module(
                f"pynetappfoundry.models.ontap.storage.snaplock.litigations.{module}.model"
            ),
            class_name,
        )
        child = model_registry.get_mapping_by_model_class(child_class)
        assert child is not None
        assert child.parent_mapping == "OntapSnaplockLitigation"
        parents = [m for m in model_registry.mappings.values() if m.name == child.parent_mapping]
        assert len(parents) == 1
        assert child.parent_id_field in parents[0].model_class.model_fields


class TestCallerInputMappings:
    """Mappings a live query cannot fill by itself are discoverable (#1345)."""

    def test_lists_placeholders_without_parent_and_required_queries(self) -> None:
        from pynetappfoundry.cache.field_mapping import TypeMapping

        registry = ModelRegistry()

        class M(BaseModel):
            pass

        def _register(name: str, **kw: Any) -> None:
            model = type(name, (M,), {})
            registry.register_mapping(name, TypeMapping(name=name, model_class=model, **kw))

        _register("Free", api_endpoint="/a")
        _register("Orphan", api_endpoint="/a/{id}/b")
        _register("Child", api_endpoint="/a/{id}/b", parent_mapping="Free", parent_id_field="id")
        _register("Needs", api_endpoint="/c", required_query_params=("address", "port"))
        assert registry.caller_input_mappings() == {
            "Needs": ("address", "port"),
            "Orphan": ("{id}",),
        }

    def test_aiqum_mappings_with_required_query_parameters(self) -> None:
        from pynetappfoundry.cache._registry import model_registry

        found = {
            name: needs
            for name, needs in model_registry.caller_input_mappings().items()
            if model_registry.get_mapping(name).api_type == "aiqum"  # type: ignore[union-attr]
        }
        assert found == {
            "AiqumAccessEndpoint": ("resource.key",),
            "AiqumCertificateResponse": ("address", "port"),
        }

    def test_every_dii_placeholder_without_parent_is_listed(self) -> None:
        from pynetappfoundry.cache._registry import model_registry
        from pynetappfoundry.data._path_params import placeholders

        listed = model_registry.caller_input_mappings()
        orphans = [
            m.name
            for m in model_registry.mappings.values()
            if m.api_type == "dii" and placeholders(m) and not m.parent_mapping
        ]
        assert orphans
        assert all(name in listed for name in orphans)


def test_depends_on_classes_have_unique_names() -> None:
    """``results_cache`` keys dependencies by ``__name__`` (ADR-0013 section 5, #1345).

    A dependency whose class name another mapped class shares would read the wrong
    entry, so every ``depends_on`` class name must be unique among mapped classes.
    """
    from collections import Counter

    from pynetappfoundry.cache._registry import model_registry

    mappings = model_registry.mappings.values()
    counts = Counter(m.model_class.__name__ for m in mappings)
    deps = {dep.__name__ for m in mappings for f in m.derived_fields() for dep in f.depends_on}
    assert deps
    assert [name for name in deps if counts[name] > 1] == []
