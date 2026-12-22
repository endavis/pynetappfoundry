"""Pydantic models for type-safe configuration."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from pynetappfoundry.utils.console_links import CONSOLE_UI_BASE_URL


class BaseResource(BaseModel):
    """Base model for searchable resources.

    All fields are optional with empty string defaults to allow partial
    configuration. The 'name' field is typically set from the TOML key
    after parsing.
    """

    model_config = ConfigDict(extra="allow")

    name: str = ""
    ip: str = ""
    div: str = ""
    bu: str = ""
    env: str = ""


class ClusterConfig(BaseResource):
    """Configuration for an ONTAP cluster."""

    app: str = ""
    subapp: str = ""
    tags: list[str] = Field(default_factory=list)
    region: str = ""
    cloud: str = ""
    # Optional per-cluster credentials (override global)
    user: str | None = None
    enc: str | None = None
    # Optional TLS CA validation for the ONTAP REST client (overrides global)
    verify_ssl: bool | None = None
    ca_bundle: str | None = None


class AIQUMConfig(BaseResource):
    """Configuration for an Active IQ Unified Manager instance."""

    # Optional TLS CA validation for the AIQUM REST client (overrides global)
    verify_ssl: bool | None = None
    ca_bundle: str | None = None


class ConnectorConfig(BaseResource):
    """Configuration for a Cloud Insights connector."""

    pass


class CloudInsightsConfig(BaseResource):
    """Configuration for a Cloud Insights tenant."""

    pass


class AzureConfig(BaseResource):
    """Configuration for Azure resources."""

    subscription_id: str = ""
    resource_group: str = ""


class UserCredentials(BaseModel):
    """Credentials for a resource type."""

    model_config = ConfigDict(extra="allow")

    user: str
    enc: str


class SMTPSettings(BaseModel):
    """SMTP server configuration."""

    # hide_input_in_errors keeps the (possibly decrypted) password out of ValidationError text.
    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)

    server: str
    user: str = ""
    password: SecretStr = SecretStr("")
    auth: str = "False"
    port: int = 25
    # "starttls" (default), "ssl" (implicit TLS, usually port 465) or "none"
    # (plain relay, never with credentials).
    tls: Literal["starttls", "ssl", "none"] = "starttls"
    timeout: float = 30.0


class LicensingSettings(BaseModel):
    """Licensing notification settings."""

    model_config = ConfigDict(extra="allow")

    mailfrom: str
    mailto: str


class ONTAPAPISettings(BaseModel):
    """ONTAP REST API settings."""

    model_config = ConfigDict(extra="allow")

    base_api_path: str = "/api"
    timeout: float = 30.0
    verify_ssl: bool = False
    ca_bundle: str | None = None


class DIIAPISettings(BaseModel):
    """Data Infrastructure Insights API settings."""

    # hide_input_in_errors keeps the (possibly decrypted) token out of ValidationError text.
    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)

    api_ro_token: SecretStr
    # Optional read-write key; only a write client (``DIIAPIClient(read_write=True)``) uses it.
    api_rw_token: SecretStr | None = None
    base_url: str
    base_api_path: str = "/rest/v1"
    timeout: float = 30.0


class AIQUMAPISettings(BaseModel):
    """Active IQ Unified Manager REST API settings."""

    model_config = ConfigDict(extra="allow")

    base_api_path: str = "/api"
    timeout: float = 30.0
    verify_ssl: bool = False
    ca_bundle: str | None = None
    # Cap on per-parent child requests for a {placeholder} mapping queried without
    # path_params (#1057). 0 = unlimited.
    max_parent_requests: int = Field(default=500, ge=0)


class ConsoleAPISettings(BaseModel):
    """Console SaaS API settings.

    At least one credential source is required: ``user_token`` (a user JWT from
    the BlueXP UI), ``service_token`` (a static service token), or OAuth client
    credentials (``client_id`` + ``client_secret``), which back the service slot
    with a token the client fetches and renews itself.  ``service_token`` and
    client credentials are mutually exclusive.  A ``refresh_token`` (resolved
    from ``users.toml [console]``, never ``consoleapi.toml``) backs the user
    slot and is mutually exclusive with ``user_token``; ``user_client_id`` is
    its OAuth client id.  ``token_endpoint`` applies to both grants and
    ``audience`` only to client credentials.  ``agent_ids`` lists the
    Console agent ids ``Console.find_connector`` searches when it gets none.
    ``ui_base_url`` is the Console UI host that link builders use; it is
    separate from ``base_url``, the API host.
    """

    # hide_input_in_errors keeps raw input values (including the client secret)
    # out of ValidationError text.
    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)

    user_token: SecretStr | None = None
    service_token: SecretStr | None = None
    client_id: str | None = None
    client_secret: SecretStr | None = None
    refresh_token: SecretStr | None = None
    user_client_id: str = "Mu0V1ywgYteI6w1MbD15fKfVIUrNXGWC"
    token_endpoint: str = "https://netapp-cloud-account.auth0.com/oauth/token"
    audience: str = "https://api.cloud.netapp.com"
    base_url: str
    ui_base_url: str = CONSOLE_UI_BASE_URL
    org_id: str | None = None
    agent_ids: list[str] = Field(default_factory=list)
    base_api_path: str = "/"
    timeout: float = 30.0

    @property
    def uses_client_credentials(self) -> bool:
        """Whether the service slot is backed by an OAuth client-credentials grant."""
        return self.client_id is not None and self.client_secret is not None

    @property
    def uses_refresh_token(self) -> bool:
        """Whether the user slot is backed by an OAuth refresh-token grant."""
        return self.refresh_token is not None

    @model_validator(mode="after")
    def _validate_credential_sources(self) -> ConsoleAPISettings:
        """Validate the combination of credential fields (names only, never values)."""
        has_id = self.client_id is not None
        has_secret = self.client_secret is not None
        if has_id != has_secret:
            raise ValueError("client_id and client_secret must be set together")
        if has_id and self.service_token:
            raise ValueError(
                "service_token and client credentials (client_id/client_secret) "
                "are mutually exclusive; set only one"
            )
        has_refresh = self.refresh_token is not None
        if has_refresh and self.user_token:
            raise ValueError("user_token and a refresh token are mutually exclusive; set only one")
        if not has_id and (
            "audience" in self.model_fields_set
            or ("token_endpoint" in self.model_fields_set and not has_refresh)
        ):
            raise ValueError("audience and token_endpoint require client_id and client_secret")
        if not has_refresh and "user_client_id" in self.model_fields_set:
            raise ValueError("user_client_id requires a refresh token")
        if not (self.user_token or has_refresh or self.service_token or has_id):
            raise ValueError(
                "one of user_token, a refresh token, service_token or "
                "client_id/client_secret is required"
            )
        return self


class DigitalAdvisorAPISettings(BaseModel):
    """Active IQ Digital Advisor GraphQL API settings (``digitaladvisorapi.toml [general]``).

    At least one credential source is required: ``personal_access_token`` (valid
    1-90 days, no refresh) or ``refresh_token``. With both set the PAT is used
    first and the refresh pair is the fallback when the PAT is rejected. An
    ``access_token`` is optional and only valid with a ``refresh_token``; the
    client keeps both rotated tokens in the file. ``timeout`` is above the server's
    60 s query timeout so the client sees the server's own ``504`` instead of timing out first.
    ``page_size`` is the default ``pageSize`` for ``paginate()``; it is not a
    measured server value.
    """

    # hide_input_in_errors keeps raw input values (the tokens) out of
    # ValidationError text.
    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)

    personal_access_token: SecretStr | None = None
    access_token: SecretStr | None = None
    refresh_token: SecretStr | None = None
    graphql_url: str = "https://gql.aiq.netapp.com/graphql"
    token_url: str = "https://api.activeiq.netapp.com/v1/tokens/accessToken"
    timeout: float = 70.0
    page_size: int = Field(default=100, ge=1)

    @property
    def uses_refresh_token(self) -> bool:
        """Whether a refresh pair is configured alone or as fallback."""
        return self.refresh_token is not None

    @model_validator(mode="after")
    def _validate_credentials(self) -> DigitalAdvisorAPISettings:
        """Validate the combination of credential fields (names only, never values)."""
        has_pat = self.personal_access_token is not None
        has_refresh = self.refresh_token is not None
        if not (has_pat or has_refresh):
            raise ValueError("one of personal_access_token or refresh_token is required")
        if self.access_token is not None and not has_refresh:
            raise ValueError("access_token requires refresh_token")
        return self


class ScopeSettings(BaseModel):
    """The ``scope.toml`` marker of a scope directory.

    ``name`` is optional; when set it must equal the directory name (checked by
    ``Config``).  Unknown keys are rejected.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str = ""
    tags: list[str] = Field(default_factory=list)


class SearchableKeysConfig(BaseModel):
    """Searchable keys configuration for a resource type."""

    model_config = ConfigDict(extra="allow")

    searchable_keys: list[str] = Field(default_factory=list)


class RetryConfig(BaseModel):
    """Configuration for HTTP retry behavior.

    Attributes:
        enabled: Whether retry is enabled. Default True.
        max_attempts: Maximum number of retry attempts (1-10). Default 3.
        initial_wait: Initial wait time in seconds before first retry. Default 1.0.
        max_wait: Maximum wait time in seconds between retries. Default 60.0.
        exponential_base: Base for exponential backoff calculation. Default 2.
        retryable_status_codes: HTTP status codes that trigger a retry.
        retry_on_connection_error: Whether to retry on connection errors. Default True.
        retry_ambiguous_writes: Opt in to repeating POST, PATCH, PUT and DELETE after
            a failure whose outcome is unknown (a 5xx, a timeout after the request was
            sent, a connection reset). Default False: such a write is only repeated on
            a 429 or when the request provably never reached the server. GET and HEAD
            always keep the full retry policy.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    max_attempts: int = Field(default=3, ge=1, le=10)
    initial_wait: float = Field(default=1.0, ge=0.1)
    max_wait: float = Field(default=60.0, ge=1.0)
    exponential_base: int = Field(default=2, ge=2)
    retryable_status_codes: list[int] = Field(default_factory=lambda: [429, 500, 502, 503, 504])
    retry_on_connection_error: bool = True
    retry_ambiguous_writes: bool = False


class ValidationConfig(BaseModel):
    """Configuration for response validation behavior.

    Attributes:
        enabled: Whether validation is enabled. Default False (opt-in).
        strict: If True, raise exception on validation failure. If False, log warning.
        validate_success_only: Only validate 2xx responses. Default True.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    strict: bool = False
    validate_success_only: bool = True


class PaginationConfig(BaseModel):
    """Configuration for API response pagination.

    Attributes:
        enabled: Whether pagination is enabled. Default True.
        max_pages: Maximum number of pages to fetch (1-10000). Default 100.
            Reaching it while a next link is still present raises
            ``PaginationLimitError`` rather than returning a truncated list;
            pass a larger value to fetch more.
        records_key: Key in response dict containing the records list. Default "records".
        max_records: Stop following next links once this many records are
            collected, and truncate the result to it. ``None`` (default)
            fetches every page up to ``max_pages``.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    max_pages: int = Field(default=100, ge=1, le=10000)
    records_key: str = "records"
    max_records: int | None = Field(default=None, ge=1)


class CacheConfig(BaseModel):
    """Configuration for cluster metadata caching.

    Attributes:
        cache_dir: Override cache directory location. If empty, uses default
                   ({config_dir}/.cache).
        cache_ttl_days: Number of days before cache is considered stale.
                        Used for warnings, not automatic refresh.
        auto_warn_stale: Warn when cached data is stale. Default True.
        auto_warn_empty: Warn when cache is empty for a cluster. Default True.
    """

    model_config = ConfigDict(extra="forbid")

    cache_dir: str = ""
    cache_ttl_days: int = Field(default=30, ge=1)
    auto_warn_stale: bool = True
    auto_warn_empty: bool = True


# Type aliases for collections
ClusterCollection = dict[str, ClusterConfig]
AIQUMCollection = dict[str, AIQUMConfig]
ConnectorCollection = dict[str, ConnectorConfig]
CloudInsightsCollection = dict[str, CloudInsightsConfig]
AzureCollection = dict[str, AzureConfig]
