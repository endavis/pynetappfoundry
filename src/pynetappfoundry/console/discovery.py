"""Discover Console organizations, working environments and agents (#1078, ADR-0029).

Each configured Console account (the root and every scope with its own
``consoleapi.toml``, see ``Config.console_account_scopes``) is a service account.
Discovery walks each account to the organizations it can see and, for each
organization, lists its working environments (organization resources of type
``ON_PREM``) and its agents.  Every object is reported under the account that
listed it.  Discovery does not map a working environment to an agent: that mapping
lives in the OCCM cache (``src/pynetappfoundry/cache/occm_db.py``, #1076, ADR-0030).
It does not reconcile agents against ``[connectors]``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import requests
from pydantic import BaseModel, Field
from tenacity import RetryError

from pynetappfoundry.clients.console.api import ConsoleAPIClient
from pynetappfoundry.clients.console.auth import ConsoleAuthError
from pynetappfoundry.core.error_summary import summarize_error
from pynetappfoundry.models.console_types import (
    ConsoleAgentInfo,
    ConsoleWorkingEnvironment,
    Organization,
)

if TYPE_CHECKING:
    from pynetappfoundry.core.config import Config

logger = logging.getLogger(__name__)

#: What one organization's discovery calls can raise without ending the other organizations'.
_ORGANIZATION_ERRORS = (
    requests.RequestException,
    ConsoleAuthError,
    RetryError,
    TypeError,
    ValueError,
)

ON_PREM_RESOURCE_TYPE = "ON_PREM"
"""The organization resource type of a working environment."""


class AccountInventory(BaseModel):
    """What one Console account can see."""

    scope: str | None
    """The account's scope, or None for the root account."""
    organizations: list[Organization] = Field(default_factory=list)
    agents: list[ConsoleAgentInfo] = Field(default_factory=list)
    working_environments: list[ConsoleWorkingEnvironment] = Field(default_factory=list)
    failed_organizations: dict[str, str] = Field(default_factory=dict)
    """Organization id -> what failed (exception type and field names, no values).

    An organization listed here contributed no working environments or agents.
    """
    skipped_items: dict[str, list[str]] = Field(default_factory=dict)
    """Organization id -> the malformed items skipped while listing it (#1353).

    The organization's other agents were kept, but its list is not complete.
    """


class ConsoleInventory(BaseModel):
    """The inventories of every configured Console account."""

    accounts: list[AccountInventory] = Field(default_factory=list)

    def agents(self) -> list[ConsoleAgentInfo]:
        """Return the agents of every account, in account order."""
        return [agent for account in self.accounts for agent in account.agents]

    def working_environments(self) -> list[ConsoleWorkingEnvironment]:
        """Return the working environments of every account, in account order."""
        return [env for account in self.accounts for env in account.working_environments]

    def skipped_organizations(self) -> list[tuple[str | None, str, str]]:
        """Return ``(scope, organization_id, reason)`` for each organization with a skipped item."""
        return [
            (account.scope, org_id, "; ".join(items))
            for account in self.accounts
            for org_id, items in account.skipped_items.items()
        ]

    def failed_organizations(self) -> list[tuple[str | None, str, str]]:
        """Return ``(scope, organization_id, reason)`` for every organization that failed."""
        return [
            (account.scope, org_id, reason)
            for account in self.accounts
            for org_id, reason in account.failed_organizations.items()
        ]


class ConsoleDiscovery:
    """Walk the configured Console accounts and report what each can see.

    Errors from an account's own calls propagate: a failing account is not
    skipped, because a partial inventory would look complete.  An organization whose
    calls fail is skipped and recorded in ``AccountInventory.failed_organizations``,
    which callers must report (#1331).
    """

    def __init__(
        self,
        config: Config,
        *,
        api_client_factory: Callable[..., ConsoleAPIClient] | None = None,
    ) -> None:
        """Initialize discovery.

        Args:
            config: Configuration object.
            api_client_factory: Builds the API client of an account.  It is called
                as ``factory(config)`` for the root account and
                ``factory(config, scope=scope)`` for a scope.  Defaults to
                ``ConsoleAPIClient``.
        """
        self._config = config
        self._factory: Callable[..., ConsoleAPIClient] = api_client_factory or ConsoleAPIClient

    def accounts(self) -> list[str | None]:
        """Return the configured accounts: None for the root, then scope names."""
        return self._config.console_account_scopes()

    def _client(self, scope: str | None) -> ConsoleAPIClient:
        kwargs: dict[str, Any] = {} if scope is None else {"scope": scope}
        return self._factory(self._config, **kwargs)

    def discover_account(self, scope: str | None) -> AccountInventory:
        """Walk one account: its organizations, and each one's resources and agents.

        Args:
            scope: The account's scope, or None for the root account.

        Returns:
            The account's inventory; empty when it sees no organizations.  An
            organization whose own calls fail is skipped, so the others are still
            walked, and is recorded in ``failed_organizations`` (#1331).  A failure
            listing the account's organizations propagates.
        """
        client = self._client(scope)
        inventory = AccountInventory(scope=scope, organizations=client.list_organizations())
        for organization in inventory.organizations:
            try:
                environments = [
                    ConsoleWorkingEnvironment.from_resource(
                        resource, scope=scope, organization_id=organization.id
                    )
                    for resource in client.list_organization_resources(organization.id)
                    if resource.resourceType == ON_PREM_RESOURCE_TYPE
                ]
                skipped: list[str] = []
                agents = client.list_agents(organization.id, skipped=skipped)
            except _ORGANIZATION_ERRORS as exc:
                reason = summarize_error(exc)
                logger.warning(
                    "Console organization %s (scope %s): discovery failed: %s",
                    organization.id,
                    scope or "root",
                    reason,
                )
                inventory.failed_organizations[organization.id] = reason
                continue
            inventory.working_environments.extend(environments)
            inventory.agents.extend(agents)
            if skipped:
                inventory.skipped_items[organization.id] = skipped
        return inventory

    def discover(self) -> ConsoleInventory:
        """Walk every configured account.

        Returns:
            One inventory per account, in ``accounts()`` order.
        """
        return ConsoleInventory(accounts=[self.discover_account(s) for s in self.accounts()])


__all__ = [
    "ON_PREM_RESOURCE_TYPE",
    "AccountInventory",
    "ConsoleDiscovery",
    "ConsoleInventory",
]
