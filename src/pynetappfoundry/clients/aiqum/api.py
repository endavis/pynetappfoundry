"""Active IQ Unified Manager (AIQUM) API client."""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Any

from pynetappfoundry.clients.openapi import APIWrapper
lazy from pynetappfoundry.clients.trust import FingerprintPinningAdapter
lazy from pynetappfoundry.core.config import ConfigurationError, resolve_tls_verify
lazy from pynetappfoundry.core.models import AIQUMConfig

if TYPE_CHECKING:
    from pynetappfoundry.core.config import Config


class AIQUMAPIClient(APIWrapper):
    """API client for an Active IQ Unified Manager instance.

    The target is ``config.data["aiqums"][name]``. The credentials come from
    ``Config.get_user("aiqums", name)``: ``NF_<NAME>_USER``/``NF_<NAME>_PASSWORD``,
    then the instance's own ``user``/``enc``, then ``users.toml [aiqums]``. By
    default TLS is pinned on first use (chain validation is off). An instance can
    opt into CA validation with ``verify_ssl`` / ``ca_bundle``, on its entry or in
    ``aiqumapi.toml [general]`` (entry wins).

    Paging needs no AIQUM-specific code: the inherited ``get_all_records``
    follows the HAL ``_links.next.href`` links and merges ``records``. It raises
    ``PaginationLimitError`` if ``max_pages`` is reached with more data left.

    POST, PATCH, PUT and DELETE are not repeated after a failure whose outcome is
    unknown (5xx, read timeout, reset); only a 429 or a failure to connect is
    retried. Pass ``retry_config=RetryConfig(enabled=False)`` to send a write once,
    or ``RetryConfig(retry_ambiguous_writes=True)`` to opt in to repeating it.
    """

    def __init__(self, name: str, config: Config, **kwargs: Any) -> None:
        """Initialize the AIQUM API client.

        Args:
            name: Key of the instance in the ``[aiqums]`` inventory.
            config: Configuration object.
            **kwargs: Additional arguments passed to APIWrapper.

        Raises:
            ConfigurationError: If the instance is unknown or has no ``ip``, or
                ``aiqumapi.toml`` has no ``[general]`` section, or the TLS
                settings (``verify_ssl`` / ``ca_bundle``) are invalid.
        """
        entry = config.data.get("aiqums", {}).get(name)
        if not isinstance(entry, dict):
            raise ConfigurationError(f"No AIQUM named {name!r} in the [aiqums] inventory.")
        # Resolve before model validation so a bad value is a ConfigurationError.
        tls_verify = resolve_tls_verify(config, name, data_type="aiqums", settings_key="aiqumapi")
        aiqum = AIQUMConfig.model_validate({**entry, "name": name})
        if not aiqum.ip:
            raise ConfigurationError(f"AIQUM {name!r} has no ip; set aiqums.{name}.ip.")

        settings = config.get_aiqum_api_settings()

        user, password = config.get_user("aiqums", name)
        b64string = base64.b64encode(f"{user}:{password}".encode("ascii"))
        auth_header = {"authorization": f"Basic {b64string.decode()}"}

        self.aiqum = aiqum
        self.config = config
        super().__init__(
            api_json_file=str(config.get_schema_location("aiqum") / "all.json"),
            base_url=f"https://{aiqum.ip}",
            auth_header=auth_header,
            base_api_path=settings.base_api_path,
            timeout=settings.timeout,
            # False (default) pins the fingerprint; True or a bundle path validates the chain.
            verify_ssl=tls_verify,
            https_adapter=FingerprintPinningAdapter(
                config.get_trust_store().tls, pool_connections=20, pool_maxsize=20
            ),
            name=name,
            **kwargs,
        )
