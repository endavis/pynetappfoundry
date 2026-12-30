"""File loading and merging for :class:`~pynetappfoundry.core.config.Config`.

Holds the settings-file constants and :class:`ConfigLoaderMixin`: the methods that
find the TOML files under the config directory, load them in a fixed order, record
scopes and merge data files into ``Config.data``. ``Config`` inherits the mixin, so
every method is still reached through ``Config``. See the docstring of
:mod:`pynetappfoundry.core.config` for the file layout.
"""

from __future__ import annotations

import logging
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

lazy from pynetappfoundry.core.config_errors import ConfigurationError
lazy from pynetappfoundry.core.models import ScopeSettings

if TYPE_CHECKING:
    from pynetappfoundry.core.config import Config

_file_name = Path(__file__).name

# A top-level directory holding this file is a scope (see the config module docstring).
SCOPE_MARKER = "scope.toml"
# The only settings files (by stem) a scope may contain; others are an error.
SCOPE_OVERRIDABLE_SETTINGS = frozenset({"users", "monitoring", "consoleapi"})


def ensure_unique_setting_file(stem: str, files: Sequence[Path]) -> None:
    """Raise when more than one file provides the settings stem.

    Shared by the loader and the writer (``settings_files.find_setting_file``).

    Raises:
        ConfigurationError: Naming every file, when ``files`` has more than one.
    """
    if len(files) > 1:
        raise ConfigurationError(
            f"More than one file provides {stem}.toml settings: {', '.join(str(f) for f in files)}."
        )


class ConfigLoaderMixin:
    """Loads and merges the config directory's TOML files into a ``Config``."""

    data: dict[str, dict[str, dict[str, Any]]]
    data_types: list[str]
    settings: dict[str, Any]
    config_dir: Path
    no_cache: bool
    scopes: dict[str, ScopeSettings]
    scope_settings: dict[str, dict[str, Any]]
    _object_scopes: dict[tuple[str, str], str | None]
    _object_sources: dict[tuple[str, str], Path | None]
    _setting_files: dict[tuple[str | None, str], Path]

    def parse_data(self) -> None:
        """Parse all TOML files in the config directory.

        Files load in a fixed order: the root files first, then each scope in name
        order, each level sorted by path. A settings file stem may appear only once
        per level (the root, or one scope); a second file with the same stem is an
        error naming both files.
        """
        all_tomls = sorted(self.config_dir.rglob("*.toml"), key=self._load_order_key)
        self._load_scope_markers(all_tomls)
        loaded_tomls: list[Path] = []
        for file in all_tomls:
            if file.name == SCOPE_MARKER:
                continue
            logging.debug(f"{_file_name} : parsing {file}")
            scope = file.relative_to(self.config_dir).parts[0]
            self.parse_toml(file, scope=scope if scope in self.scopes else None)
            loaded_tomls.append(file)

        logging.debug(
            f"{_file_name} :loaded the"
            f" following files: {', '.join([str(path) for path in loaded_tomls])}"
        )
        self._wrap_clusters()
        self.add_item_names()
        self.add_searchable_keys()

    def _load_order_key(self, file: Path) -> tuple[bool, str, tuple[str, ...]]:
        """Sort key: root files first, then scopes by name, each level by path."""
        parts = file.relative_to(self.config_dir).parts
        in_scope = len(parts) > 1 and (self.config_dir / parts[0] / SCOPE_MARKER).is_file()
        return (in_scope, parts[0] if in_scope else "", parts)

    def _load_scope_markers(self, all_tomls: list[Path]) -> None:
        """Find and validate every ``scope.toml`` marker under the config dir.

        A marker is valid only directly inside a top-level, non-hidden directory
        that is not ``apis``.

        Raises:
            ConfigurationError: If a marker is anywhere else or is invalid.
        """
        for file in all_tomls:
            if file.name != SCOPE_MARKER:
                continue
            parts = file.relative_to(self.config_dir).parts
            if len(parts) != 2 or parts[0].startswith(".") or parts[0] == "apis":
                raise ConfigurationError(
                    f"{file}: {SCOPE_MARKER} is only valid directly inside a top-level "
                    "directory of the config dir (not at the root, nested deeper, or in "
                    "a hidden or 'apis' directory)."
                )
            self.scopes[parts[0]] = self._load_scope_marker(file)

    @staticmethod
    def _load_scope_marker(file: Path) -> ScopeSettings:
        """Validate one ``scope.toml`` marker.

        Raises:
            ConfigurationError: If the file is not valid TOML, has unknown keys or
                a ``name`` that differs from its directory name.
        """
        try:
            with open(file, "rb") as f:
                raw = tomllib.load(f)
            marker = ScopeSettings.model_validate(raw)
        except (tomllib.TOMLDecodeError, ValueError) as e:
            raise ConfigurationError(f"Invalid {file}: {e}") from e
        if marker.name is not None and marker.name != file.parent.name:
            raise ConfigurationError(
                f"{file}: name {marker.name!r} must equal the directory name "
                f"{file.parent.name!r} (or be omitted)."
            )
        return marker

    def _wrap_clusters(self) -> None:
        """Wrap each cluster config dict in a ClusterEntry.

        ClusterEntry provides a dict-like interface for backward compatibility
        and lazy per-namespace cache accessors (e.g. ``.ontap``, ``.occm``).
        """
        from pynetappfoundry.core.cluster_entry import ClusterEntry

        cache_db_path = self.config_dir / ".cache" / "cluster_metadata.db"
        clusters = self.data.get("clusters", {})
        for name, data in clusters.items():
            if not isinstance(data, ClusterEntry):
                clusters[name] = ClusterEntry(  # type: ignore[assignment]  # pyright: ignore[reportArgumentType]
                    name,
                    data,
                    cache_db_path,
                    config=cast("Config", self),
                    no_cache=self.no_cache,
                )

    def parse_toml(self, file: Path, *, scope: str | None = None) -> None:
        """Parse a single TOML file.

        Args:
            file: Path to the TOML file.
            scope: The scope directory the file is in, or None for the root.

        Raises:
            ConfigurationError: If a scoped settings file is not one a scope may
                override, or a scoped ``consoleapi.toml`` has more than ``[general]``.
        """
        with open(file, "rb") as f:
            data = tomllib.load(f)
            if (
                "settings" in data
                and "type" in data["settings"]
                and data["settings"]["type"] == "data"
            ):
                logging.debug(f"{_file_name} : data file: {file.stem}")
                self.load_data(data, source=file, scope=scope)
            elif scope is not None:
                logging.debug(f"{_file_name} : scope {scope} config file: {file.stem}")
                if file.stem not in SCOPE_OVERRIDABLE_SETTINGS:
                    raise ConfigurationError(
                        f"{file}: a scope may only contain the settings files "
                        f"{', '.join(sorted(f'{s}.toml' for s in SCOPE_OVERRIDABLE_SETTINGS))} "
                        f"(plus data files); {file.name!r} is not allowed in scope {scope!r}."
                    )
                if file.stem == "consoleapi" and set(data) - {"general"}:
                    raise ConfigurationError(
                        f"{file}: a scope's consoleapi.toml may only contain a [general] table."
                    )
                store = self.scope_settings.setdefault(scope, {})
                self._claim_setting_file(scope, file)
                store[file.stem] = data
            else:
                logging.debug(f"{_file_name} : config file: {file.stem}")
                self._claim_setting_file(None, file)
                self.settings[file.stem] = data

    def _claim_setting_file(self, scope: str | None, file: Path) -> None:
        """Record ``file`` as the settings file for its stem at one level.

        Raises:
            ConfigurationError: If another file at the same level has the stem.
        """
        key = (scope, file.stem)
        previous = self._setting_files.get(key)
        ensure_unique_setting_file(file.stem, [previous, file] if previous else [file])
        self._setting_files[key] = file

    def add_item_names(self) -> None:
        """Set ``name`` on every data item from its TOML key.

        An explicit ``name`` in the item wins. Independent of ``searchable_keys``.
        """
        for data_type in self.data_types:
            for item in self.data.get(data_type, {}):
                if "name" not in self.data[data_type][item]:
                    self.data[data_type][item]["name"] = item

    def add_searchable_keys(self) -> None:
        """Add default searchable keys to data items."""
        for data_type in self.data_types:
            if (
                data_type in self.settings.get("settings", {})
                and "searchable_keys" in self.settings["settings"][data_type]
            ):
                default_keys = self.settings["settings"][data_type]["searchable_keys"]
                for item in self.data.get(data_type, {}):
                    for key in default_keys:
                        if key not in self.data[data_type][item]:
                            self.data[data_type][item][key] = ""

    def load_data(
        self, data: dict[str, Any], *, source: Path | None = None, scope: str | None = None
    ) -> None:
        """Load data sections from a parsed TOML.

        Args:
            data: Parsed TOML data dictionary.
            source: The file the data came from, for error messages.
            scope: The scope the file is in, or None for the root.

        Raises:
            ConfigurationError: If an object name is already loaded, whether the
                copies are in the root, a scope or both.
        """
        for data_type in self.data_types:
            if data_type not in self.data:
                self.data[data_type] = {}
            if data_type in data:
                logging.debug(f"{_file_name} : adding {len(data[data_type])} {data_type} items")
                for name in data[data_type]:
                    key = (data_type, name)
                    if key in self._object_sources:
                        raise ConfigurationError(
                            f"Duplicate {data_type} name {name!r} in "
                            f"{self._object_sources[key]} and {source}; "
                            "object names must be unique across the config directory"
                        )
                    self._object_scopes[key] = scope
                    self._object_sources[key] = source
                self.data[data_type].update(data[data_type])
