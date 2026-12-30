"""Value resolution for :class:`~pynetappfoundry.core.config.Config`.

Holds the settings-field constants, the TLS ``verify`` resolver and
:class:`ConfigResolveMixin`: the lookups that turn the loaded settings and data
into typed values (settings getters, scopes, credentials, ``SOPS[...]``
decryption). ``Config`` inherits the mixin, so every method is still reached
through ``Config``.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeVar

lazy from pynetappfoundry.core.config_errors import ConfigurationError
lazy from pynetappfoundry.core.models import (
    AIQUMAPISettings,
    ConsoleAPISettings,
    DigitalAdvisorAPISettings,
    DIIAPISettings,
    LicensingSettings,
    ONTAPAPISettings,
    ScopeSettings,
    SMTPSettings,
)

if TYPE_CHECKING:
    from pynetappfoundry.core.config import Config

T = TypeVar("T")

# Settings fields that accept a ``SOPS[...]`` value (decrypted at read time).
_SMTP_SOPS_FIELDS = ("password",)
_DII_SOPS_FIELDS = ("api_ro_token", "api_rw_token")
_CONSOLE_SOPS_FIELDS = ("client_secret", "service_token", "user_token")
_DIGITAL_ADVISOR_SOPS_FIELDS = ("personal_access_token", "access_token", "refresh_token")

# Every secret ``nf config set-credential --setting`` can store, mapped to
# ``(file stem, table, key)``. Built from the fields the loader decrypts.
SOPS_SETTING_TARGETS: dict[str, tuple[str, str, str]] = {
    **{f"settings.smtp_{field}": ("settings", "SMTP", field) for field in _SMTP_SOPS_FIELDS},
    **{f"diiapi.{field}": ("diiapi", "general", field) for field in _DII_SOPS_FIELDS},
    **{f"consoleapi.{field}": ("consoleapi", "general", field) for field in _CONSOLE_SOPS_FIELDS},
    **{
        f"digitaladvisorapi.{field}": ("digitaladvisorapi", "general", field)
        for field in _DIGITAL_ADVISOR_SOPS_FIELDS
    },
}

# Reserved, built-in search key: matches an object's scope ("" for root objects).
SCOPE_SEARCH_KEY = "scope"
# The only Console [general] keys a scope inherits from the root consoleapi.toml.
_CONSOLE_INHERITED_KEYS = ("base_url", "ui_base_url", "base_api_path", "timeout")


def _read_tls_settings(source: Any, where: str) -> tuple[bool | None, str | None]:
    """Read and type-check ``verify_ssl`` / ``ca_bundle`` from one raw settings dict.

    Args:
        source: The raw dict (cluster entry or ``ontapapi.general``); anything that is
            not a dict counts as empty.
        where: Dotted prefix used in error messages, e.g. ``clusters.NAME``.

    Returns:
        ``(verify_ssl, ca_bundle)``, each ``None`` when unset.

    Raises:
        ConfigurationError: On a wrong type, or ``ca_bundle`` with ``verify_ssl = false``.
    """
    if not isinstance(source, Mapping):
        return None, None
    verify = source.get("verify_ssl")
    bundle = source.get("ca_bundle")
    if verify is not None and not isinstance(verify, bool):
        raise ConfigurationError(f"{where}.verify_ssl must be true or false, got {verify!r}.")
    if bundle is not None and (not isinstance(bundle, str) or not bundle.strip()):
        raise ConfigurationError(f"{where}.ca_bundle must be a non-empty path string.")
    if bundle is not None and verify is False:
        raise ConfigurationError(
            f"{where}.ca_bundle is set together with {where}.verify_ssl = false; "
            "remove one of them."
        )
    return verify, bundle


def _resolve_ca_bundle_path(bundle: str, config_dir: Path, key: str) -> str:
    """Return the absolute path of a CA bundle after checking it is a readable file.

    Raises:
        ConfigurationError: If the path is not an existing, readable regular file.
    """
    path = Path(bundle).expanduser()
    if not path.is_absolute():
        path = config_dir / path
    if not path.is_file():
        raise ConfigurationError(
            f"{key} is {str(path)!r}, which is not an existing CA bundle file."
        )
    if not os.access(path, os.R_OK):
        raise ConfigurationError(f"{key} is {str(path)!r}, which is not readable.")
    return str(path)


def resolve_tls_verify(
    config: Config,
    name: str,
    *,
    data_type: str = "clusters",
    settings_key: str = "ontapapi",
) -> bool | str:
    """Resolve the requests-style ``verify`` value for an API client.

    Precedence, first match wins: entry ``ca_bundle``, entry ``verify_ssl``,
    global ``ca_bundle``, global ``verify_ssl`` (``<settings_key>.toml``
    ``[general]``), then ``False``. Only the effective value is validated. Reads
    the raw dicts, so a missing settings file is not an error. The defaults
    resolve an ONTAP cluster; AIQUM passes ``data_type="aiqums"`` and
    ``settings_key="aiqumapi"``.

    Args:
        config: The loaded configuration. A non-dict ``data`` or ``settings`` counts
            as empty.
        name: Inventory entry to resolve for.
        data_type: Inventory section holding the entry (``clusters`` or ``aiqums``).
        settings_key: Key of the API settings in ``config.settings``.

    Returns:
        ``False`` (no chain validation; the fingerprint is pinned), ``True``
        (validate against requests' default bundle) or an absolute CA bundle path.

    Raises:
        ConfigurationError: On a wrong type, a contradiction, or an unusable bundle.
    """
    data = config.data if isinstance(config.data, dict) else {}
    settings = config.settings if isinstance(config.settings, dict) else {}
    section = data.get(data_type, {})
    cluster = section.get(name) if isinstance(section, Mapping) else None
    api_settings = settings.get(settings_key, {})
    general = api_settings.get("general") if isinstance(api_settings, dict) else None

    c_where = f"{data_type}.{name}"
    g_where = f"{settings_key}.general"
    c_verify, c_bundle = _read_tls_settings(cluster, c_where)
    config_dir = config.config_dir if isinstance(config.config_dir, Path) else Path.cwd()
    if c_bundle is not None:
        return _resolve_ca_bundle_path(c_bundle, config_dir, f"{c_where}.ca_bundle")
    if c_verify is not None:
        return c_verify
    g_verify, g_bundle = _read_tls_settings(general, g_where)
    if g_bundle is not None:
        return _resolve_ca_bundle_path(
            g_bundle,
            config_dir,
            f"{g_where}.ca_bundle ({data_type.removesuffix('s')} {name!r})",
        )
    return g_verify if g_verify is not None else False


class ConfigResolveMixin:
    """Resolves settings, scopes and credentials from a loaded ``Config``."""

    data: dict[str, dict[str, dict[str, Any]]]
    settings: dict[str, Any]
    config_dir: Path
    scopes: dict[str, ScopeSettings]
    scope_settings: dict[str, dict[str, Any]]
    _object_scopes: dict[tuple[str, str], str | None]
    _console_refresh_tokens: dict[str | None, str | None]
    _sops_plaintext: dict[str, str]

    def get_scope(self, data_type: str, name: str) -> str | None:
        """Return the scope an inventory object belongs to.

        Args:
            data_type: Inventory section, e.g. ``clusters`` or ``connectors``.
            name: Object name.

        Returns:
            The scope (directory) name, or None for a root object or an unknown one.
        """
        return self._object_scopes.get((data_type, name))

    def console_account_scopes(self) -> list[str | None]:
        """Return the configured Console accounts (#1078, ADR-0028).

        Each scope with its own ``consoleapi.toml`` ``[general]`` table is a service
        account. The root is the default account, and counts only when it has
        credentials: its ``[general]`` has ``user_token``, ``service_token`` or
        ``client_id``, or a root refresh token resolves. A root that only carries
        the keys scopes inherit (``base_url`` and the like) is not an account.

        Returns:
            ``None`` for the root account when it counts, then the scope names
            that have a Console account, sorted.

        Raises:
            ConfigurationError: If the root refresh token is configured but cannot
                be resolved or decrypted.
        """
        accounts: list[str | None] = []
        root_general = self.settings.get("consoleapi", {}).get("general")
        has_credentials = isinstance(root_general, dict) and any(
            root_general.get(key) for key in ("user_token", "service_token", "client_id")
        )
        if has_credentials or self._resolve_console_refresh_token(None) is not None:
            accounts.append(None)
        accounts.extend(
            scope
            for scope in sorted(self.scopes)
            if self.scope_settings.get(scope, {}).get("consoleapi", {}).get("general") is not None
        )
        return accounts

    def get_scope_settings(self, scope: str) -> dict[str, Any]:
        """Return the settings loaded from a scope's own files.

        Args:
            scope: Scope (top-level directory) name.

        Returns:
            The scope's settings by file stem (``users``, ``monitoring``, ...).

        Raises:
            ConfigurationError: If ``scope`` is not a known scope.
        """
        return self._scope_tree(scope)

    def _scope_tree(self, scope: str) -> dict[str, Any]:
        """Return the settings loaded from a scope's own files.

        Raises:
            ConfigurationError: If ``scope`` is not a known scope.
        """
        if scope not in self.scopes:
            available = ", ".join(sorted(self.scopes)) or "none"
            raise ConfigurationError(f"Unknown scope {scope!r} (available scopes: {available}).")
        return self.scope_settings.get(scope, {})

    @staticmethod
    def _walk(tree: Any, keys: tuple[str, ...]) -> tuple[bool, Any, str]:
        """Walk ``keys`` down ``tree``.

        Returns:
            ``(found, value, error)``; ``error`` describes why the walk failed.
        """
        current: Any = tree
        path_so_far: list[str] = []
        for key in keys:
            path_so_far.append(key)
            if not isinstance(current, dict):
                return (
                    False,
                    None,
                    f"Cannot access '{key}' in non-dict value at "
                    f"'{'.'.join(path_so_far[:-1])}'. "
                    "Check your configuration files.",
                )
            if key not in current:
                return (
                    False,
                    None,
                    f"Missing configuration key '{'.'.join(path_so_far)}'. "
                    f"Available keys at '{'.'.join(path_so_far[:-1]) or 'root'}': "
                    f"{list(current.keys())}. "
                    "Check your configuration files.",
                )
            current = current[key]
        return True, current, ""

    def get_setting(
        self, *keys: str, default: T | None = None, scope: str | None = None
    ) -> Any | T | None:
        """Get a nested setting value with a clear error message if not found.

        This method provides safe access to nested configuration values,
        avoiding KeyError exceptions with unhelpful messages.

        Args:
            *keys: Sequence of keys to traverse (e.g., 'ontapapi', 'general', 'base_api_path').
            default: Value to return if the key path doesn't exist. If None and key is missing,
                     raises ConfigurationError.
            scope: A scope name. The scope's own settings files (``users``,
                ``monitoring``, ``consoleapi``) are checked first; a path the
                scope does not set falls back to the root settings.

        Returns:
            The value at the specified key path, or the default value.

        Raises:
            ConfigurationError: If the key path doesn't exist and no default is provided,
                or ``scope`` is not a known scope.

        Example:
            >>> config.get_setting('ontapapi', 'general', 'base_api_path')
            '/api'
            >>> config.get_setting('missing', 'key', default='/default')
            '/default'
        """
        if scope is not None:
            found, value, _ = self._walk(self._scope_tree(scope), keys)
            if found:
                return value
        found, value, error = self._walk(self.settings, keys)
        if found:
            return value
        if default is not None:
            return default
        raise ConfigurationError(error)

    def update_setting_values(self, stem: str, table: str, values: dict[str, str]) -> None:
        """Set plaintext values in the in-memory settings of one file's table.

        Used after a rotating credential is written back to disk, so a client built
        later from this ``Config`` starts from the current value. Plaintext is fine:
        the decrypting getters pass non-``SOPS[...]`` values through. Nothing is
        written to disk.

        Args:
            stem: Settings file stem (for example ``digitaladvisorapi``).
            table: Table name inside that file (for example ``general``).
            values: Field names and their new plaintext values.
        """
        section = self.settings.setdefault(stem, {})
        target = section.setdefault(table, {})
        target.update(values)

    def get_object_setting(
        self, data_type: str, name: str, *keys: str, default: T | None = None
    ) -> Any | T | None:
        """Get a setting as seen by one inventory object, honouring its scope.

        Equivalent to ``get_setting(*keys, scope=get_scope(data_type, name))``, so
        a root object reads the root settings and a scoped object the scope's
        value first (for example a ``monitoring.toml`` threshold).
        """
        return self.get_setting(*keys, default=default, scope=self.get_scope(data_type, name))

    def get_smtp_settings(self) -> SMTPSettings:
        """Get SMTP settings for sending emails.

        Returns:
            SMTPSettings object with server configuration.

        Raises:
            ConfigurationError: If SMTP settings are not configured, or a
                ``SOPS[...]`` value cannot be decrypted.
        """
        try:
            smtp_data = self._decrypt_setting_fields(
                self.get_setting("settings", "SMTP"),
                _SMTP_SOPS_FIELDS,
                file="settings.toml",
                section="SMTP",
            )
            return SMTPSettings.model_validate(smtp_data)
        except ConfigurationError:
            raise
        except Exception as e:
            raise ConfigurationError(
                f"Invalid SMTP configuration: {e}. "
                "Ensure settings.toml has a valid [settings.SMTP] section with "
                "'server', 'port', 'user', 'password', and 'auth' fields."
            ) from e

    def get_ontap_api_settings(self) -> ONTAPAPISettings:
        """Get ONTAP REST API settings.

        Returns:
            ONTAPAPISettings object with API configuration.

        Raises:
            ConfigurationError: If ONTAP API settings are not configured.
        """
        try:
            ontap_data = self.get_setting("ontapapi", "general")
            return ONTAPAPISettings.model_validate(ontap_data)
        except ConfigurationError:
            raise
        except Exception as e:
            raise ConfigurationError(
                f"Invalid ONTAP API configuration: {e}. "
                "Ensure settings.toml has a valid [ontapapi.general] section "
                "with 'base_api_path' field."
            ) from e

    def get_dii_api_settings(self, name: str | None = None) -> DIIAPISettings:
        """Get Data Infrastructure Insights API settings.

        Args:
            name: Optional ``[cloudinsights.<name>]`` tenant. With a name, the
                tenant's ``base_url`` and token (see :meth:`get_secret`) override
                the ``diiapi.toml [general]`` values; everything else, and any
                value the tenant does not set, comes from ``[general]``. The
                ``[general]`` ``api_rw_token`` belongs to the default tenant: a
                tenant with its own read-only key gets no ``[general]`` read-write
                key, and a tenant without one inherits both ``[general]`` keys. A
                tenant's own ``rw_enc`` (see :meth:`_get_tenant_rw_token`) always
                wins and replaces the ``[general]`` read-write key.

        Returns:
            DIIAPISettings object with API configuration.

        Raises:
            ConfigurationError: If DII API settings are not configured, the tenant
                is unknown, or a ``SOPS[...]`` value cannot be decrypted.
        """
        try:
            general: Any = self.get_setting("diiapi", "general", default={})
            if name is None:
                dii_data = self._decrypt_setting_fields(
                    self.get_setting("diiapi", "general"),
                    _DII_SOPS_FIELDS,
                    file="diiapi.toml",
                    section="general",
                )
                return DIIAPISettings.model_validate(dii_data)

            tenants = self.data.get("cloudinsights", {})
            if name not in tenants:
                available = ", ".join(sorted(tenants)) or "none"
                raise ConfigurationError(
                    f"No Cloud Insights tenant named {name!r} in the [cloudinsights] "
                    f"inventory (available: {available})."
                )
            merged: dict[str, Any] = dict(general) if isinstance(general, dict) else {}
            tenant_url = tenants[name].get("base_url")
            if tenant_url:
                merged["base_url"] = tenant_url
            token = self.get_secret("cloudinsights", name)
            rw = self._get_tenant_rw_token(name)
            if token:
                merged.pop("api_rw_token", None)
                merged["api_ro_token"] = token
            else:
                if rw:
                    merged.pop("api_rw_token", None)
                merged = self._decrypt_setting_fields(
                    merged, _DII_SOPS_FIELDS, file="diiapi.toml", section="general"
                )
            if rw:
                merged["api_rw_token"] = rw
            return DIIAPISettings.model_validate(merged)
        except ConfigurationError:
            raise
        except Exception as e:
            raise ConfigurationError(
                f"Invalid DII API configuration: {e}. "
                "Ensure settings.toml has a valid [diiapi.general] section with "
                "'api_ro_token', 'base_url', and 'base_api_path' fields."
            ) from e

    def get_aiqum_api_settings(self) -> AIQUMAPISettings:
        """Get Active IQ Unified Manager (AIQUM) REST API settings.

        Returns:
            AIQUMAPISettings object with API configuration.

        Raises:
            ConfigurationError: If ``aiqumapi.toml`` has no ``[general]`` section or
                it is invalid.
        """
        try:
            aiqum_data = self.get_setting("aiqumapi", "general")
            return AIQUMAPISettings.model_validate(aiqum_data)
        except ConfigurationError:
            raise
        except Exception as e:
            raise ConfigurationError(
                f"Invalid AIQUM API configuration: {e}. "
                "Ensure aiqumapi.toml has a valid [general] section "
                "(base_api_path, timeout)."
            ) from e

    def get_digital_advisor_api_settings(self) -> DigitalAdvisorAPISettings:
        """Get Active IQ Digital Advisor GraphQL API settings.

        Reads ``<config>/apis/digitaladvisor/digitaladvisorapi.toml [general]``;
        ``SOPS[...]`` token values are decrypted.

        Returns:
            DigitalAdvisorAPISettings object with API configuration.

        Raises:
            ConfigurationError: If the section is missing or invalid (the message
                names the fields, never the values), or a ``SOPS[...]`` value
                cannot be decrypted.
        """
        try:
            data = self._decrypt_setting_fields(
                self.get_setting("digitaladvisorapi", "general"),
                _DIGITAL_ADVISOR_SOPS_FIELDS,
                file="digitaladvisorapi.toml",
                section="general",
            )
            return DigitalAdvisorAPISettings.model_validate(data)
        except ConfigurationError:
            raise
        except Exception as e:
            raise ConfigurationError(
                f"Invalid Digital Advisor API configuration: {e}. "
                "Ensure <config>/apis/digitaladvisor/digitaladvisorapi.toml has a "
                "[general] section with at least one of personal_access_token or "
                "refresh_token (both: the PAT is used first; access_token needs "
                "refresh_token)."
            ) from e

    def get_console_api_settings(self, *, scope: str | None = None) -> ConsoleAPISettings:
        """Get Console SaaS API settings.

        Args:
            scope: A scope name. The scope's Console account is strict: the scope
                needs its own ``consoleapi.toml``; only ``base_url``,
                ``ui_base_url``, ``base_api_path`` and ``timeout`` are inherited
                from the root ``[general]``. Credentials, ``org_id`` and
                ``agent_ids`` come only from the scope, and the refresh token only
                from the scope's ``users.toml [console]``.

        Returns:
            ConsoleAPISettings object with API configuration.

        Raises:
            ConfigurationError: If Console API settings are not configured, if
                ``consoleapi.toml`` carries a ``refresh_token`` (it belongs in
                ``users.toml [console]``), if ``scope`` is unknown or has no
                ``consoleapi.toml``, or if the refresh token or a
                ``SOPS[...]`` setting value cannot be decrypted.
        """
        try:
            console_file = "consoleapi.toml"
            if scope is None:
                console_data: dict[str, Any] = dict(self.get_setting("consoleapi", "general") or {})
            else:
                console_file = f"{scope}/consoleapi.toml"
                scope_general = self._scope_tree(scope).get("consoleapi", {}).get("general")
                if scope_general is None:
                    raise ConfigurationError(
                        f"Scope {scope!r} has no Console account: add {console_file} with a "
                        "[general] table. A scope never falls back to the root Console account."
                    )
                if not isinstance(scope_general, dict):
                    raise ConfigurationError(f"{console_file} [general] must be a table.")
                root_general = self.settings.get("consoleapi", {}).get("general")
                console_data = {}
                if isinstance(root_general, dict):
                    console_data = {
                        key: root_general[key]
                        for key in _CONSOLE_INHERITED_KEYS
                        if key in root_general
                    }
                console_data.update(scope_general)
            if "refresh_token" in console_data:
                raise ConfigurationError(
                    f"{console_file} must not contain 'refresh_token'. Store the Console "
                    "refresh token in users.toml under [console] ('enc'), for example with "
                    "'nf config set-credential --type console'."
                )
            console_data = self._decrypt_setting_fields(
                console_data,
                _CONSOLE_SOPS_FIELDS,
                file=console_file,
                section="general",
            )
            refresh_token = self._resolve_console_refresh_token(scope)
            if refresh_token is not None:
                console_data["refresh_token"] = refresh_token
            return ConsoleAPISettings.model_validate(console_data)
        except ConfigurationError:
            raise
        except Exception as e:
            raise ConfigurationError(
                f"Invalid Console API configuration: {e}. "
                "Ensure consoleapi.toml has a valid [general] section with "
                "'base_url' and one of user_token, a refresh token (users.toml [console]), "
                "service_token or client_id/client_secret."
            ) from e

    def _resolve_console_refresh_token(self, scope: str | None = None) -> str | None:
        """Resolve the Console refresh token from ``users.toml [console]``.

        For the root, ``get_user("console", "console")`` decrypts SOPS values and
        applies the ``NF_CONSOLE_USER`` / ``NF_CONSOLE_PASSWORD`` overrides.  The
        ``user`` key is only a label and is never sent.  For a scope, only the
        scope's own ``users.toml [console]`` is read: there is no root fallback
        and the ``NF_CONSOLE_*`` variables are ignored.  The result is memoized
        per scope because each decrypt runs a ``sops`` subprocess.

        Args:
            scope: A scope name, or None for the root account.

        Returns:
            The decrypted refresh token, or None if none is configured.

        Raises:
            ConfigurationError: If the token cannot be resolved or decrypted.
                The message never includes the token or its ciphertext.
        """
        if scope in self._console_refresh_tokens:
            return self._console_refresh_tokens[scope]
        if scope is not None:
            token = self._resolve_scope_console_refresh_token(scope)
            self._console_refresh_tokens[scope] = token
            return token
        users = self.settings.get("users")
        configured = isinstance(users, dict) and "console" in users
        if not configured and not os.environ.get("NF_CONSOLE_PASSWORD"):
            self._console_refresh_tokens[None] = None
            return None
        try:
            _label, token = self.get_user("console", "console")
        except ConfigurationError as e:
            raise ConfigurationError(
                "Could not resolve the Console refresh token from users.toml [console] "
                "(or NF_CONSOLE_USER/NF_CONSOLE_PASSWORD); check the 'user' and 'enc' "
                "keys and, for a SOPS value, that sops and its key are available."
            ) from e
        self._console_refresh_tokens[None] = token
        return token

    def _resolve_scope_console_refresh_token(self, scope: str) -> str | None:
        """Read a scope's refresh token from its own ``users.toml [console]``.

        Raises:
            ConfigurationError: If the section lacks ``user`` or ``enc`` or the
                value cannot be decrypted. The message never includes the token.
        """
        users = self._scope_tree(scope).get("users")
        section = users.get("console") if isinstance(users, dict) else None
        if section is None:
            return None
        user = section.get("user") if isinstance(section, dict) else None
        enc = section.get("enc") if isinstance(section, dict) else None
        if not user or not enc or not isinstance(enc, str):
            raise ConfigurationError(
                f"Could not resolve the Console refresh token from {scope}/users.toml "
                "[console]; check the 'user' and 'enc' keys."
            )
        decrypted = self._decrypt_setting_fields(
            {"enc": enc}, ("enc",), file=f"{scope}/users.toml", section="console"
        )
        return str(decrypted["enc"])

    def get_licensing_settings(self) -> LicensingSettings | None:
        """Get licensing notification settings.

        Returns:
            LicensingSettings object if configured, None when there is no
            ``[licensing]`` section.

        Raises:
            ConfigurationError: If the ``[licensing]`` section is present but invalid.
        """
        try:
            licensing_data = self.get_setting("settings", "licensing")
        except ConfigurationError:
            return None
        try:
            return LicensingSettings.model_validate(licensing_data)
        except ValueError as e:
            raise ConfigurationError(f"Invalid licensing configuration: {e}") from e

    def _get_env_var_name(self, object_name: str) -> str:
        """Convert object name to environment variable format.

        Args:
            object_name: Name of the object (e.g., 'cluster-prod').

        Returns:
            Environment variable prefix (e.g., 'NF_CLUSTER_PROD').
        """
        # Replace hyphens with underscores and convert to uppercase
        return "NF_" + object_name.replace("-", "_").upper()

    def _credential_env(self, utype: str, uobject: str, suffix: str) -> str | None:
        """Read ``NF_<OBJECT>_<suffix>``, which must stand for one configured object.

        Different objects can share a variable name: names that differ only in
        case or ``-``/``_``, or one name used in two inventory types. The Console
        account always owns ``NF_CONSOLE_*``.

        Args:
            utype: Type of object (e.g., 'clusters').
            uobject: Name of the specific object.
            suffix: ``USER`` or ``PASSWORD``.

        Returns:
            The value, or None when the variable is unset or empty.

        Raises:
            ConfigurationError: If the variable is set and its name also fits
                another object. The message never includes the value.
        """
        prefix = self._get_env_var_name(uobject)
        value = os.environ.get(f"{prefix}_{suffix}")
        if not value:
            return None
        owners = {(utype, uobject), ("console", "console")} | {
            (data_type, name) for data_type, objects in self.data.items() for name in objects
        }
        matches = sorted(o for o in owners if self._get_env_var_name(o[1]) == prefix)
        if len(matches) > 1:
            names = ", ".join(f"[{data_type}.{name}]" for data_type, name in matches)
            raise ConfigurationError(
                f"{prefix}_{suffix} is set, but it could be for any of: {names}. "
                "Unset it and store the credentials in the configuration files, "
                "or rename an object."
            )
        return value

    def _resolve_credential_pair(
        self, utype: str, uobject: str, eff_scope: str | None
    ) -> tuple[str, str]:
        """Pick a user name and password that come from the same source.

        The environment is one source (``NF_<OBJECT>_USER`` and
        ``NF_<OBJECT>_PASSWORD`` must both be set or both unset). Otherwise
        the levels are the object's own entry, the scope's ``users.toml`` and
        the root ``users.toml``; the first level that sets either key
        supplies both. A name and a password are never paired across sources.

        Raises:
            ConfigurationError: If a source supplies only one half, or an
                environment variable fits more than one object. The message
                names the source and never includes a secret.
        """
        env_prefix = self._get_env_var_name(uobject) if uobject else "NF_<OBJECT>"
        if uobject:
            env_user = self._credential_env(utype, uobject, "USER")
            env_password = self._credential_env(utype, uobject, "PASSWORD")
            if env_user and env_password:
                logging.debug(f"Using user from {env_prefix}_USER")
                logging.debug(f"Using password from {env_prefix}_PASSWORD")
                return env_user, env_password
            if env_user or env_password:
                have, missing = ("_USER", "_PASSWORD") if env_user else ("_PASSWORD", "_USER")
                raise ConfigurationError(
                    f"{env_prefix}{have} is set without {env_prefix}{missing}; "
                    "set both, or neither, so a user name and a password from "
                    "different sources are never paired."
                )

        levels: list[tuple[str, Any]] = []
        entry = self.data.get(utype, {}).get(uobject) if uobject else None
        levels.append((f"the {utype} data file, table [{utype}.{uobject}]", entry))
        if eff_scope is not None:
            scope_users = self._scope_tree(eff_scope).get("users", {})
            levels.append((f"{eff_scope}/users.toml, table [{utype}]", scope_users.get(utype)))
        root_users = self.settings.get("users")
        levels.append(
            (
                "users.toml, table [" + utype + "]",
                root_users.get(utype) if isinstance(root_users, dict) else None,
            )
        )
        for label, section in levels:
            if not isinstance(section, Mapping):
                continue
            level_user = section.get("user") or None
            level_enc = section.get("enc") or None
            if level_user and level_enc:
                return str(level_user), str(level_enc)
            if level_user or level_enc:
                missing = "enc" if level_user else "user"
                logging.error(
                    f"Could not find {'password' if level_user else 'user'} "
                    f"for {utype} and {uobject}"
                )
                if label.startswith("users.toml"):
                    raise self._missing_credential_error(utype, uobject, env_prefix, missing)
                raise ConfigurationError(
                    f"Incomplete credentials for type={utype!r}, object={uobject!r}: "
                    f"{label} sets no {missing!r}. A user name and a password must "
                    "come from the same place; set both there."
                )

        logging.error(f"Could not find user for {utype} and {uobject}")
        raise self._missing_credential_error(utype, uobject, env_prefix, "user")

    @staticmethod
    def _missing_credential_error(
        utype: str, uobject: str, env_prefix: str, missing: str
    ) -> ConfigurationError:
        """Build the error for a credential half that no source supplies."""
        if missing == "user":
            return ConfigurationError(
                f"Could not find user for type={utype!r}, object={uobject!r}. "
                f"Set {env_prefix}_USER environment variable, or configure in "
                "users.toml (root or the object's scope) or the object's data file."
            )
        return ConfigurationError(
            f"Could not find password for type={utype!r}, object={uobject!r}. "
            f"Set {env_prefix}_PASSWORD environment variable, "
            "or configure 'enc' in config files."
        )

    def get_user(
        self, utype: str = "clusters", uobject: str = "", *, scope: str | None = None
    ) -> tuple[str, str]:
        """Get user credentials for a given type and object.

        Credentials are resolved in the following order (the first source that sets
        either key supplies both; a user name and a password are never paired
        across sources):
        1. Environment variables: NF_<OBJECT>_USER and NF_<OBJECT>_PASSWORD
        2. Object-specific config in data files (e.g., clusters.toml)
        3. The object's scope's users.toml for the type (scoped objects only)
        4. Default credentials in the root users.toml for the type

        Args:
            utype: Type of object (e.g., 'clusters').
            uobject: Name of the specific object.
            scope: A scope to read defaults from; defaults to the object's own scope.

        Returns:
            Tuple of (username, password). The password is the decrypted ``SOPS[...]``
            value, or the plain string as given; it is never base64-decoded.

        Raises:
            ConfigurationError: If credentials cannot be found, ``scope`` is unknown,
                or a set environment variable fits more than one object.
        """
        eff_scope = scope if scope is not None else self.get_scope(utype, uobject)
        user, enc = self._resolve_credential_pair(utype, uobject, eff_scope)

        # Decrypt SOPS-encrypted passwords
        password = self._decrypt_if_encrypted(enc, object_name=uobject)

        return user, password

    def get_secret(self, utype: str, uobject: str) -> str | None:
        """Get a token-style secret (no username) for a type and object.

        The secret is stored in the same ``enc`` field as a password. Order (first
        found wins):
        1. Environment variable ``NF_<OBJECT>_PASSWORD``
        2. ``enc`` on the object's data entry (``[<type>.<object>]``)
        3. ``enc`` in the object's scope ``users.toml [<type>]`` (scoped objects only)
        4. ``enc`` in the root ``users.toml [<type>]``

        Args:
            utype: Type of object (e.g., 'cloudinsights').
            uobject: Name of the specific object.

        Returns:
            The decrypted secret, or None if none is configured.

        Raises:
            ConfigurationError: If the winning ``enc`` is set but not a string, a
                ``SOPS[...]`` value cannot be decrypted, or the environment variable
                fits more than one object. The message never includes
                the ciphertext or the plaintext.
        """
        value: Any = None
        section = f"{utype}.{uobject}"
        file = "the object's data file"
        env_value = self._credential_env(utype, uobject, "PASSWORD") if uobject else None
        if env_value:
            value = env_value
            file = "environment"
        else:
            entry = self.data.get(utype, {}).get(uobject)
            if isinstance(entry, dict) and entry.get("enc"):
                value = entry["enc"]
            else:
                scope = self.get_scope(utype, uobject)
                scope_users = self._scope_tree(scope).get("users") if scope is not None else None
                scope_default = scope_users.get(utype) if isinstance(scope_users, dict) else None
                users = self.settings.get("users")
                default = users.get(utype) if isinstance(users, dict) else None
                if isinstance(scope_default, dict) and scope_default.get("enc"):
                    value = scope_default["enc"]
                    file = f"{scope}/users.toml"
                    section = utype
                elif isinstance(default, dict) and default.get("enc"):
                    value = default["enc"]
                    file = "users.toml"
                    section = utype
        if value and not isinstance(value, str):
            raise ConfigurationError(
                f"The 'enc' value in {file} [{section}] must be a string, "
                f"not {type(value).__name__}."
            )
        if not value:
            return None
        decrypted = self._decrypt_setting_fields(
            {"enc": value}, ("enc",), file=file, section=section
        )
        return str(decrypted["enc"])

    def _get_tenant_rw_token(self, name: str) -> str | None:
        """Get a Cloud Insights tenant's own read-write key, or None.

        Read only from ``rw_enc`` on the tenant's data entry
        (``[cloudinsights.<name>]``); there is no environment variable and no
        ``users.toml`` fallback.

        Raises:
            ConfigurationError: If ``rw_enc`` is set but not a string, or a
                ``SOPS[...]`` value cannot be decrypted. The message never includes
                the ciphertext or the plaintext.
        """
        entry = self.data.get("cloudinsights", {}).get(name)
        value: Any = entry.get("rw_enc") if isinstance(entry, dict) else None
        if value and not isinstance(value, str):
            raise ConfigurationError(
                "The 'rw_enc' value in the object's data file "
                f"[cloudinsights.{name}] must be a string, not {type(value).__name__}."
            )
        if not value:
            return None
        decrypted = self._decrypt_setting_fields(
            {"rw_enc": value},
            ("rw_enc",),
            file="the object's data file",
            section=f"cloudinsights.{name}",
        )
        return str(decrypted["rw_enc"])

    def _decrypt_setting_fields(
        self, data: Any, fields: tuple[str, ...], *, file: str, section: str
    ) -> Any:
        """Decrypt ``SOPS[...]`` values of the listed fields of one settings section.

        Plaintext values pass through unchanged. Decrypted values are memoized per
        ``Config`` keyed by ciphertext. The raw ``self.settings`` is never modified.

        Args:
            data: The raw section; anything that is not a dict is returned as is.
            fields: Field names that may hold a ``SOPS[...]`` value.
            file: Settings file name, for error context.
            section: Section name, for error context.

        Returns:
            A shallow copy of ``data`` with the encrypted fields replaced by plaintext.

        Raises:
            ConfigurationError: If a value cannot be decrypted. The message never
                includes the ciphertext, the plaintext or the ``sops`` error text.
        """
        from pynetappfoundry.utils.sops import (
            SOPSError,
            SOPSNotInstalledError,
            decrypt_value,
            is_encrypted,
        )

        if not isinstance(data, dict):
            return data
        result = dict(data)
        for field in fields:
            value = result.get(field)
            if not isinstance(value, str) or not is_encrypted(value):
                continue
            cached = self._sops_plaintext.get(value)
            if cached is not None:
                result[field] = cached
                continue
            try:
                plaintext = decrypt_value(value)
            except SOPSError as e:
                logging.error(
                    f"Failed to decrypt SOPS value of {field!r} in {file} [{section}]: "
                    f"{type(e).__name__}"
                )
                reason = (
                    "sops is not installed"
                    if isinstance(e, SOPSNotInstalledError)
                    else "sops could not decrypt it; check that sops and your age key "
                    "(SOPS_AGE_KEY_FILE) are available"
                )
                raise ConfigurationError(
                    f"Failed to decrypt the SOPS value of '{field}' in {file} [{section}]: {reason}"
                ) from e
            self._sops_plaintext[value] = plaintext
            result[field] = plaintext
        return result

    def _decrypt_if_encrypted(self, value: str, object_name: str | None = None) -> str:
        """Decrypt a value if it is SOPS-encrypted.

        Args:
            value: The value to potentially decrypt.
            object_name: Cluster/object the value belongs to, for error context.

        Returns:
            Decrypted value if encrypted, otherwise the original value.

        Raises:
            ConfigurationError: If the value is SOPS-encrypted but decryption fails.
        """
        from pynetappfoundry.utils.sops import SOPSError, decrypt_value, is_encrypted

        if not is_encrypted(value):
            return value

        try:
            return decrypt_value(value)
        except SOPSError as e:
            logging.error(f"Failed to decrypt SOPS value for {object_name!r}: {e}")
            raise ConfigurationError(
                f"Failed to decrypt SOPS-encrypted password for object={object_name!r}: {e}"
            ) from e
