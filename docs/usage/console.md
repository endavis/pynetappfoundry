---
title: Console
description: Call the NetApp Console (BlueXP) SaaS API with ConsoleAPIClient and the org-scoped Console facade
audience:
  - users
tags:
  - console
  - api
---

# Console

The Console (BlueXP) SaaS API is reached through two classes:

- `ConsoleAPIClient` (`pynetappfoundry.clients.console`) is the low-level client. It holds one wrapper per token type and routes each operation to the right one.
- `Console` (`pynetappfoundry.console`) is the org-scoped facade most code should use. It binds one organization and builds the client for you.

The design is in [ADR-0019](../decisions/0019-console-runtime-client-architecture-org-scoped-access-and-per-token-type-wrapper-isolation.md). To set up an account, follow [How-to: Set up Console and its agents](../how-to/setup-console.md). The settings are in [Config schema: consoleapi.toml](../reference/config-schema.md#consoleapitoml).

## Token types

Console endpoints take one of two kinds of token, and the client keeps a separate wrapper for each:

| Slot | Source, first match wins | Refreshed |
|------|--------------------------|-----------|
| User | a refresh token in `users.toml` `[console]`, then `user_token` in `consoleapi.toml` | The refresh token: yes, through the OAuth refresh-token grant |
| Service | `client_id` with `client_secret`, then `service_token` | Client credentials: yes, through the OAuth client-credentials grant |

- A refresh token or client credentials are exchanged when the client is built, so a bad one raises `ConsoleAuthError` at construction rather than on the first call.
- A refreshed token that the server rejects with a 401 is refreshed once and the call retried.
- A static `user_token` or `service_token` is sent as is.
- Each operation carries a token type in the spec. A user-only operation without a user slot raises `ConsoleUserTokenMissingError`; a service-only one without a service slot raises `ConsoleServiceTokenMissingError`. An operation that accepts either uses the user token when there is one.

## ConsoleAPIClient

```python
from pynetappfoundry.clients.console import ConsoleAPIClient
from pynetappfoundry.core.config import Config

client = ConsoleAPIClient(Config(config_dir="config"))
client = ConsoleAPIClient(config, scope="Org1")  # a scope's own Console account
```

The client reads the OpenAPI spec from `<config>/apis/console/console_openapi.yaml`; download it with `nf config download --api console`.

| Method | Endpoint |
|--------|----------|
| `list_organizations()` | `GET /v1/management/organizations` |
| `get_organization(organization_id)` | `GET /v1/management/organizations/{organization_id}` |
| `list_organization_resources(organization_id)` | `GET /v1/management/organizations/{organization_id}/resources`, every page |
| `get_folder(folder_id)` | `GET /v1/management/folders/{folder_id}` |
| `get_project(project_id)` | `GET /v1/management/projects/{project_id}` |
| `list_agents(organization_id)` | `GET /agents-mgmt/list-connectors/{organization_id}` |
| `get_agent(agent_id)` | `GET /agents-mgmt/agent/{agent_id}` |
| `list_preferred_subscriptions(account_id, cloud_provider=None)` | `GET /license/account/{accountId}/subscriptions/preferred` |

The methods return compact models from `pynetappfoundry.models.console_types`, except `list_organization_resources`, which returns the generated tenancy resource models. `client.ops` exposes the generated operations behind them.

`user_token_provider` and `service_token_provider` return the slot's token provider, or `None` for a static or absent token. Pass one to `ConsoleAgentClient` to share the token cache; see [Console Agent: Construction](console-agent.md#construction).

## Console facade

```python
from pynetappfoundry.console import Console

console = Console(config)                     # org_id from consoleapi.toml, or the only org
console = Console(config, "your-org-id")      # an explicit organization
console = Console(config, scope="Org1")       # a scope's own Console account
```

The organization comes from the `org_id` argument, then `org_id` in `consoleapi.toml` `[general]`, then the account's only organization (one live `list_organizations()` call). No organization, or several, raises `ValueError`.

- `get_organization()`, `list_organizations()`, `get_folder(folder_id)` and `get_project(project_id)` call the client.
- `list_preferred_subscriptions()` defaults the account id to the facade's organization id; see [Account subscriptions](console-agent.md#account-subscriptions).
- `get_connector(agent_id)`, `find_connector(cluster_uuid, agent_ids=None)` and `list_marketplace_subscriptions(agent_id)` go through a Console agent; see [Console Agent](console-agent.md).

## Related

- [Console Agent](console-agent.md): `ConsoleAgentClient`, the OCCM `DataSource` backend and its cache, marketplace subscriptions, and `ConsoleDiscovery`.
- [How-to: Set up Console and its agents](../how-to/setup-console.md): settings, credentials and the doctor check.
