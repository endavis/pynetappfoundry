"""ClusterEntry: lazy per-namespace cache wrapper for cluster config data.

Wraps a cluster's TOML config dict with a dict-like interface for backward
compatibility, and provides lazy ``@cached_property`` accessors for
per-namespace cached metadata (e.g. ``.ontap``, ``.occm``).

The cache database is never opened until a namespace property is accessed.

When a :class:`~pynetappfoundry.core.config.Config` reference is available,
accessing ``.ontap`` on a cluster with no cached snapshot (or with
``no_cache=True``) returns a
:class:`~pynetappfoundry.cache._lazy.LazyClusterMetadata` whose field groups
are fetched live, one ``MetadataCollector`` phase per group (#869).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, MutableMapping
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pynetappfoundry.cache._lazy import LazyClusterMetadata

if TYPE_CHECKING:
    from pynetappfoundry.cache.collector import MetadataCollector
    from pynetappfoundry.core.config import Config

_file_name = Path(__file__).name

_MASK = "***"
_SENSITIVE_SUFFIXES = ("password", "secret", "token")


def _is_sensitive_key(key: object) -> bool:
    """Return True if ``key`` names a credential-style config field."""
    if not isinstance(key, str):
        return False
    lowered = key.lower()
    return lowered == "enc" or lowered.endswith(_SENSITIVE_SUFFIXES)


def _mask_sensitive(value: Any) -> Any:
    """Return a copy of ``value`` with credential-style values replaced by ``'***'``.

    Recurses into dicts, lists and tuples; the input is never mutated.
    """
    if isinstance(value, dict):
        return {k: _MASK if _is_sensitive_key(k) else _mask_sensitive(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_sensitive(v) for v in value]
    if isinstance(value, tuple):
        return tuple(_mask_sensitive(v) for v in value)
    return value


class ClusterEntry(MutableMapping[str, Any]):
    """Dict-like wrapper around a cluster's TOML config with lazy cache accessors.

    Provides full dict-interface compatibility (``__getitem__``, ``get``,
    ``keys``, ``items``, etc.) so existing code that treats cluster data
    as a plain dict continues to work unchanged.

    Namespace accessors (``.ontap``, ``.occm``, ``.aiqum``, ``.dii``)
    are ``@cached_property`` attributes that lazily load cached metadata
    on first access.

    Args:
        name: Cluster name (key in the clusters dict).
        config_data: The raw TOML config dict for this cluster.
        cache_db_path: Path to the cluster metadata cache database file.
        config: Optional Config instance for live API/CLI fetching.
        no_cache: When True, ``.ontap`` bypasses the cache database entirely
            and returns a fetcher-only proxy that fetches every field group
            live from the ONTAP API/CLI. Requires ``config`` to be set.
    """

    __slots__ = (
        "__dict__",
        "_cache_db_path",
        "_config",
        "_data",
        "_name",
        "_no_cache",
    )

    def __init__(
        self,
        name: str,
        config_data: dict[str, Any],
        cache_db_path: Path,
        config: Config | None = None,
        *,
        no_cache: bool = False,
    ) -> None:
        self._name = name
        self._data = config_data
        self._cache_db_path = cache_db_path
        self._config = config
        self._no_cache = no_cache

    # ------------------------------------------------------------------
    # Dict-like interface
    # ------------------------------------------------------------------

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self._data[key] = value

    def __delitem__(self, key: str) -> None:
        del self._data[key]

    def __contains__(self, key: object) -> bool:
        return key in self._data

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def get(self, key: str, default: Any = None) -> Any:
        """Get a value by key with an optional default."""
        return self._data.get(key, default)

    def keys(self) -> Any:
        """Return the keys of the underlying config dict."""
        return self._data.keys()

    def values(self) -> Any:
        """Return the values of the underlying config dict."""
        return self._data.values()

    def items(self) -> Any:
        """Return the items of the underlying config dict."""
        return self._data.items()

    def copy(self) -> dict[str, Any]:
        """Return a shallow copy of the underlying config dict."""
        return self._data.copy()

    # ------------------------------------------------------------------
    # Attribute access fallback
    # ------------------------------------------------------------------

    def __getattr__(self, name: str) -> Any:
        # Only called when normal attribute lookup fails.
        # Delegate to the underlying data dict.
        try:
            return self._data[name]
        except KeyError:
            raise AttributeError(
                f"'{type(self).__name__}' object has no attribute {name!r}"
            ) from None

    # ------------------------------------------------------------------
    # Repr
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return f"ClusterEntry({self._name!r}, {_mask_sensitive(self._data)!r})"

    # ------------------------------------------------------------------
    # Lazy namespace accessors
    # ------------------------------------------------------------------

    @cached_property
    def ontap(self) -> LazyClusterMetadata | None:
        """Lazily load ONTAP metadata for this cluster.

        Opens the cache database on first access, retrieves a lazy-loading
        proxy that defers per-field-group queries until attribute access,
        closes the database, and caches the result.

        When ``no_cache=True`` was passed to the constructor (typically via
        :class:`~pynetappfoundry.core.config.Config`), this returns a
        fetcher-only proxy that bypasses the cache database entirely and
        fetches every field group live from the ONTAP API/CLI.

        Returns:
            LazyClusterMetadata proxy if cache data exists or a live fetcher
            can be built, None otherwise.
        """
        if self._no_cache:
            return self._build_live_metadata()
        return self._load_cached_metadata()

    @cached_property
    def occm(self) -> None:
        """Reserved for future BlueXP/OCCM data."""
        return None

    @cached_property
    def aiqum(self) -> None:
        """Reserved for future AIQUM data."""
        return None

    @cached_property
    def dii(self) -> None:
        """Reserved for future Data Infrastructure Insights data."""
        return None

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _load_cached_metadata(self) -> LazyClusterMetadata | None:
        """Open the cache DB, fetch lazy metadata for this cluster, close, return.

        Fallback order:

        1. **Cache DB exists** — load from DB; field-group access is routed
           through :class:`DataSource`.
        2. **No cache DB, Config available** — return a DB-less
           ``LazyClusterMetadata`` backed by :class:`DataSource`.
        3. **No cache DB, no Config** — return ``None`` (original behaviour).
        """
        if self._cache_db_path.exists():
            from pynetappfoundry.cache.db import ClusterMetadataDB

            db: ClusterMetadataDB | None = None
            result: LazyClusterMetadata | None = None
            try:
                db = ClusterMetadataDB(db_path=self._cache_db_path, config=self._config)
                result = db.get_lazy(self._name)
            except Exception as e:
                if db is not None:
                    db.close()
                logging.debug(f"{_file_name} : could not load cache for {self._name}: {e}")
                result = None
            else:
                logging.debug(
                    f"{_file_name} : loaded cache for {self._name}: "
                    f"{'found' if result else 'not found'}"
                )
            if result is not None:
                return result  # caller owns the db via the shim
            # No shim — close the db before falling through.
            if db is not None:
                db.close()
            # Fall through to live path below.

        # No cache DB (or DB load failed) — try live mode.
        live = self._build_live_metadata()
        if live is not None:
            logging.debug(f"{_file_name} : no cache DB for {self._name}, using live DataSource")
            return live

        logging.debug(f"{_file_name} : no cache DB at {self._cache_db_path} for {self._name}")
        return None

    def _build_live_metadata(self) -> LazyClusterMetadata | None:
        """Construct a :class:`LazyClusterMetadata` that fetches every field group live.

        Each field group loads through :meth:`MetadataCollector.collect_group`,
        the same phases ``nf cache cluster refresh`` runs, so the cache database is
        never opened (#869). The collector and its clients are built on the
        first field-group access, not here.

        Returns:
            A live LazyClusterMetadata, or None when no Config is set.
        """
        if self._config is None:
            return None

        from pynetappfoundry.cache._base import METADATA_SCHEMA_VERSION, _utcnow

        collectors: list[MetadataCollector] = []

        def load_group(group: str) -> Any:
            if not collectors:
                collectors.append(self._build_live_collector())
            return collectors[0].collect_group(self._name, group)

        return LazyClusterMetadata(
            cluster_name=self._name,
            cached_at=_utcnow().isoformat(),
            cache_version=METADATA_SCHEMA_VERSION,
            config=self._config,
            live_loader=load_group,
        )

    def _build_live_collector(self) -> MetadataCollector:
        """Build a :class:`MetadataCollector` with this cluster's API and CLI clients.

        The clients are built as ``nf cache cluster refresh`` builds them; either may
        be unavailable (the CLI client is only needed for cloud metadata).

        Raises:
            ConfigurationError: If neither client can be built, for example
                because credentials are missing.
        """
        from pynetappfoundry.cache.collector import MetadataCollector
        from pynetappfoundry.clients.ontap.api import ONTAPAPIClient
        from pynetappfoundry.clients.ontap.cli import ONTAPCLI
        from pynetappfoundry.core.config import ConfigurationError
        from pynetappfoundry.core.models import ClusterConfig

        assert self._config is not None  # checked by _build_live_metadata
        ip = str(self._data.get("ip", ""))
        api_client: ONTAPAPIClient | None = None
        cli_client: ONTAPCLI | None = None
        errors: list[str] = []
        try:
            api_client = ONTAPAPIClient(
                cluster=ClusterConfig(name=self._name, ip=ip), config=self._config
            )
        except Exception as e:
            errors.append(f"API client: {e}")
            logging.warning(f"{_file_name} : API client unavailable for {self._name}: {e}")
        try:
            user, password = self._config.get_user("clusters", self._name)
            cli_client = ONTAPCLI(
                name=self._name,
                host_or_ip=ip,
                username=user,
                password=password,
                trust_store=self._config.get_trust_store(),
            )
        except Exception as e:
            errors.append(f"CLI client: {e}")
            logging.warning(f"{_file_name} : CLI client unavailable for {self._name}: {e}")
        if api_client is None and cli_client is None:
            raise ConfigurationError(
                f"Cannot fetch live ONTAP data for {self._name}: " + "; ".join(errors)
            )

        return MetadataCollector(
            api_client=api_client,
            cli_client=cli_client,
            aws_sso_config=self._config.settings.get("aws", {}).get("sso"),
        )
