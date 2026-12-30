"""Module to read configs and setup environment.

# return any items match all 3 tags
-f '{"bu":"Business", "env":"Prod", "tags":"active"}'
# return any item that matches bu and env and has both 'active' and 'workload' as a tag
-f '{"bu":"Business", "env":"Prod", "tags":"active && workload"}'
# return any item that matches bu, env, and tags and
#            app is one of app_name1 or app_name2
-f '{"bu":"Business", "app": "app_name1 || app_name2", "env":"Prod", "tags":"active"}'
# return any items with either name1 or name2
-f '{"name":"name1 || name2"}'

a data toml has the following section:
[settings]
type='data'

the following sections are valid in a data toml:
[aiqums]
[connectors]
[clusters]
[cloudinsights]
[azure]
[ibm]

This data is loaded into the Config.data attribute

And there are several ways to group this data into tomls:
1) A specific toml for each type of data
2) a toml for each distinct unit, like division, or bu

In addition, there are specific tomls
Azure settings (azure.toml)
IBM/Softlayer settings (ibm.toml)
AWS settings (aws.toml)
global settings (settings.toml)

These tomls are loading into the Config.config
    attribute by file name (without the .toml)

Scopes
A top-level directory of the config dir that contains a scope.toml marker is a
scope.  Its data files load into Config.data like any other, and Config.get_scope
records which scope each object came from.  Its users.toml, monitoring.toml and
consoleapi.toml (and no other settings file) load into a per-scope settings store
that lookups consult before the root.  Object names must be unique across the
config directory, in the root and in scopes alike.  A config dir without
scope.toml loads exactly as before.
See docs/reference/config-schema.md.

Module layout: ``Config`` lives here and inherits two mixins.  ``config_loader``
holds file loading and merging (``ConfigLoaderMixin``), ``config_resolve`` holds
settings, scope and credential lookups (``ConfigResolveMixin``) and
``config_errors`` holds ``ConfigurationError``.  Every public name is still
importable from this module.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pynetappfoundry.core.config_loader import (
    SCOPE_MARKER,
    SCOPE_OVERRIDABLE_SETTINGS,
    ConfigLoaderMixin,
    ensure_unique_setting_file,
)
from pynetappfoundry.core.config_resolve import (
    _CONSOLE_SOPS_FIELDS,  # noqa: F401 # re-exported: callers and tests import it here
    _DIGITAL_ADVISOR_SOPS_FIELDS,  # noqa: F401 # re-exported: callers and tests import it here
    _DII_SOPS_FIELDS,  # noqa: F401 # re-exported: callers and tests import it here
    _SMTP_SOPS_FIELDS,  # noqa: F401 # re-exported: callers and tests import it here
    SCOPE_SEARCH_KEY,
    SOPS_SETTING_TARGETS,
    ConfigResolveMixin,
    resolve_tls_verify,
)
lazy from pynetappfoundry.core.config_errors import ConfigurationError
lazy from pynetappfoundry.core.models import ScopeSettings

__all__ = [
    "SCOPE_MARKER",
    "SCOPE_OVERRIDABLE_SETTINGS",
    "SCOPE_SEARCH_KEY",
    "SOPS_SETTING_TARGETS",
    "VALID_DATA_TYPES",
    "Config",
    "ConfigurationError",
    "ensure_unique_setting_file",
    "resolve_tls_verify",
]

_file_name = Path(__file__).name

# Valid data types for config sections (used in data/*.toml files)
VALID_DATA_TYPES = frozenset(
    {
        "aiqums",
        "connectors",
        "clusters",
        "cloudinsights",
        "azure",
        "ibm",
    }
)

if TYPE_CHECKING:
    from pynetappfoundry.clients.trust import HostTrustStore


class Config(ConfigLoaderMixin, ConfigResolveMixin):
    """Configuration manager for TOML-based config files.

    Environment Variables:
        NF_<CLUSTER>_USER: Override username for a specific cluster.
        NF_<CLUSTER>_PASSWORD: Override password for a specific cluster. Used exactly as given:
            a ``SOPS[...]`` value is decrypted, anything else is the password itself
            (never base64-decoded).

    The cluster name in environment variables should be uppercase with hyphens
    replaced by underscores (e.g., cluster-prod -> NF_CLUSTER_PROD_USER).

    Note: The NF_CONFIG_DIR environment variable is handled by the CLI layer,
    not this class. Use `nf --config-dir` or set NF_CONFIG_DIR before running.
    """

    def __init__(
        self,
        config_dir: str | Path = "config",
        output_dir: str | Path = "",
        script_name: str = "",
        args: Any = None,
        *,
        no_cache: bool = False,
    ) -> None:
        """Initialize the configuration manager.

        Args:
            config_dir: Directory containing config files (relative to cwd or absolute).
                        Can be overridden by NF_CONFIG_DIR environment variable.
            output_dir: Directory for output files. If empty, uses data/{script_name}/output.
            script_name: Name of the calling script (used for directory naming).
            args: Optional parsed arguments object.
            no_cache: When True, every wrapped :class:`ClusterEntry` is built
                with ``no_cache=True``, causing ``.ontap`` accesses to bypass
                the cache database and fetch field groups live from the
                ONTAP API/CLI. Typically set via the ``--live`` CLI flag.
        """
        self.data: dict[str, dict[str, dict[str, Any]]] = {}
        self.args = args
        self.no_cache = no_cache
        self._trust_store: HostTrustStore | None = None
        # Memoized Console refresh token per scope (None = root): each SOPS decrypt
        # runs a subprocess.
        self._console_refresh_tokens: dict[str | None, str | None] = {}
        # Memoized SOPS plaintext keyed by ciphertext: each decrypt runs a subprocess.
        self._sops_plaintext: dict[str, str] = {}
        self.config_dir = Path.cwd() / config_dir
        self.data_types = ["aiqums", "connectors", "cloudinsights", "clusters", "azure", "ibm"]
        self.settings: dict[str, Any] = {}
        # Scopes (see the module docstring): markers, per-scope settings files, and
        # the scope and source file of every loaded data object.
        self.scopes: dict[str, ScopeSettings] = {}
        self.scope_settings: dict[str, dict[str, Any]] = {}
        self._object_scopes: dict[tuple[str, str], str | None] = {}
        self._object_sources: dict[tuple[str, str], Path | None] = {}
        # The file that provided each settings stem, per level (None = root).
        self._setting_files: dict[tuple[str | None, str], Path] = {}
        self.parse_data()
        logging.debug(f"Toplevel settings: {list(self.settings.keys())}")
        self.script_name = script_name
        self.data_dir = Path(os.getcwd()) / "data" / script_name

        if output_dir:
            self.output_dir = Path(output_dir)
            self.db_dir = Path(output_dir)
        else:
            self.output_dir = self.data_dir / "output"
            self.db_dir = self.data_dir / "db"

        self.files_dir = self.data_dir / "files"
        self.log_dir = self.data_dir / "logs"
        # The directories are created by the writers (see core.fs.ensure_parent),
        # so building a Config leaves nothing on disk.

    def get_schema_location(self, api_name: str) -> Path:
        """Get the path to API schema files.

        Args:
            api_name: Name of the API (e.g., 'ontap', 'dii').

        Returns:
            Path to the API schema directory.
        """
        return Path(self.config_dir / "apis" / api_name)

    def get_trust_store(self) -> HostTrustStore:
        """Return the trust store for SSH host keys and TLS fingerprints.

        Records live under ``<config_dir>/.trust``. Built once and cached; nothing
        is created on disk until a record is written.
        """
        if self._trust_store is None:
            from pynetappfoundry.clients.trust import HostTrustStore

            self._trust_store = HostTrustStore(self.config_dir / ".trust")
        return self._trust_store

    def get_tls_verify(self, cluster_name: str) -> bool | str:
        """Return the TLS ``verify`` value for a cluster's ONTAP REST client.

        See :func:`resolve_tls_verify` for the precedence and errors.
        """
        return resolve_tls_verify(self, cluster_name)

    def count(self, section: str, id_field: str = "name") -> int:
        """Count unique items in a section.

        Args:
            section: The data section to count.
            id_field: The field to use for uniqueness.

        Returns:
            Number of unique items.
        """
        found: list[Any] = []
        for item in self.data[section]:
            try:
                found.append(getattr(item, id_field))
            except AttributeError:
                found.append(self.data[section][item][id_field])
        return len(set(found))

    def get_relaxation_order(self, data_type: str) -> list[str]:
        """Get the key relaxation order for find_closest searches.

        The relaxation order determines which keys to remove first when
        progressively relaxing search criteria in find_closest().

        Priority:
        1. Explicit 'relaxation_order' in settings for the data type
        2. Reverse of 'searchable_keys' for the data type
        3. Default fallback order

        Args:
            data_type: The data type to get relaxation order for.

        Returns:
            List of keys in order of relaxation (first key removed first).
        """
        default_order = ["region", "subapp", "cloud", "env", "app", "bu", "div"]
        settings = self.settings.get("settings", {}).get(data_type, {})

        # Check for explicit relaxation_order
        if "relaxation_order" in settings:
            return list(settings["relaxation_order"])

        # Fall back to reverse of searchable_keys
        if "searchable_keys" in settings:
            return list(reversed(settings["searchable_keys"]))

        return default_order

    def chk_and(self, search_term: str, values: list[str] | str) -> bool:
        """Check if an && (AND) condition matches.

        Args:
            search_term: Search term with && operators.
            values: Values to check against.

        Returns:
            True if all terms match.
        """
        # && only makes sense for lists
        if not isinstance(values, list):
            return False
        terms = [item.strip() for item in search_term.split(" && ")]
        return set(terms).issubset(values)

    def chk_or(self, search_term: str, value: list[str] | str) -> bool:
        """Check if an || (OR) condition matches.

        Args:
            search_term: Search term with || operators.
            value: Value to check against.

        Returns:
            True if any term matches.
        """
        terms = [item.strip() for item in search_term.split(" || ")]
        if isinstance(value, list):
            return any(item in value for item in terms)
        else:
            return any(item == value for item in terms)

    def check_term(self, term: str, value: list[str] | str) -> bool:
        """Check if a search term matches a value.

        Args:
            term: Search term (may contain && or ||).
            value: Value to check against.

        Returns:
            True if the term matches.
        """
        if " || " in term:
            return self.chk_or(term, value)
        elif " && " in term:
            return self.chk_and(term, value)
        else:
            if isinstance(value, list):
                return term in value
            else:
                return term == value

    def search(self, data_type: str, search_dict: dict[str, str]) -> dict[str, dict[str, Any]]:
        """Search for items that match the given fields.

        Each param should be a dictionary with field and value.
        Matching is case sensitive.

        Value can be {'tags':'active && Workload'} or
                     {'app': 'App1 || App2'}

        Args:
            data_type: Type of data to search (e.g., 'clusters').
            search_dict: Dictionary of field/value pairs to match.

        Returns:
            Dictionary of matching items.
        """
        if data_type not in self.data:
            return {}
        if not search_dict:
            return self.data[data_type].copy()
        logging.debug(f"{_file_name} :    search:")
        logging.debug(f"{_file_name} :     {data_type = }")
        logging.debug(f"{_file_name} :     {search_dict = }")
        results: dict[str, dict[str, Any]] = {}
        for item in self.data[data_type]:
            item_details = self.data[data_type][item]
            logging.debug(f"{_file_name} :      search: item - {item}")
            result_check: list[bool] = []
            for key in search_dict:
                logging.debug(f"{_file_name} :      search: checking {key}")
                if key == SCOPE_SEARCH_KEY:
                    scope_value = self.get_scope(data_type, item) or ""
                    result_check.append(self.check_term(search_dict[key], scope_value))
                    if not result_check[-1]:
                        break
                    continue
                if key not in item_details:
                    result_check.append(False)
                    logging.debug(
                        f"{_file_name} :      search: {key} not in item details, did not match"
                    )
                    break
                logging.debug(
                    f"{_file_name} :      search: check_term {search_dict[key]}, "
                    f"{item_details[key]} returned "
                    f"{self.check_term(search_dict[key], item_details[key])}"
                )
                result_check.append(self.check_term(search_dict[key], item_details[key]))

            if all(result_check):
                logging.debug(f"{_file_name} :      search: item - {item} matched")
                results[item] = item_details
            else:
                logging.debug(f"{_file_name} :      search: item - {item} did not match")

        logging.debug(f"{_file_name} : search returned - {list(results.keys())}")
        return results

    def get_clusters(self, search_terms: dict[str, str]) -> dict[str, Any]:
        """Get clusters matching search terms.

        Args:
            search_terms: Dictionary of field/value pairs to match.

        Returns:
            Dictionary of matching clusters (ClusterEntry instances).
        """
        return self.search("clusters", search_terms)

    def find_closest(self, data_type: str, tree: dict[str, str]) -> dict[str, Any] | None:
        """Find the closest matching item by progressively relaxing search criteria.

        The order in which keys are relaxed (removed) is determined by:
        1. Explicit 'relaxation_order' in settings for the data type
        2. Reverse of 'searchable_keys' for the data type
        3. Default fallback order

        Args:
            data_type: Type of data to search.
            tree: Dictionary of hierarchical search criteria.

        Returns:
            The closest matching item, or None if not found.
        """
        logging.debug(f"{_file_name} :find_closest")
        logging.debug(f"{_file_name} :  {data_type = }")
        logging.debug(f"{_file_name} :  {tree = }")
        tree = tree.copy()
        key_order = self.get_relaxation_order(data_type)
        found: dict[str, Any] | None = None

        # remove empty keys
        for key in key_order:
            if key != SCOPE_SEARCH_KEY and key in tree and tree[key] == "":
                del tree[key]

        logging.debug(f"{_file_name} :  initial search {tree = }")
        # try matching tree as is
        results = self.search(data_type, tree)
        if len(results) == 1:
            found = results.popitem()[1]

        else:
            # go through the key_order and delete keys until something is found
            for key in key_order:
                if key == SCOPE_SEARCH_KEY:
                    continue  # the built-in scope key is never relaxed
                if key in tree:
                    logging.debug(f"{_file_name} :  removing {key} and searching {tree = }")
                    del tree[key]
                else:
                    continue
                if tree:
                    results = self.search(data_type, tree)
                    logging.debug(f"{_file_name} :  search_returned {list(results)}")
                    if len(results) == 1:
                        found = results.popitem()[1]
                        break

        found_name = next((n for n, v in self.data[data_type].items() if v is found), None)
        logging.debug(f"{_file_name} : find_closest - found = {found_name}")
        return found
