---
title: "ADR-0019: Console runtime client architecture: org-scoped access and per-token-type wrapper isolation"
description: Define the Console runtime client as org-scoped (not `ClusterEntry`-scoped), with two internal per-token-type `APIWrapper` instances for user vs. service tokens, hand-authored for v1 and codegen-generated at scale.
date: 2026-05-14
audience:
  - contributors
tags:
  - adr
---

# ADR-0019: Console runtime client architecture: org-scoped access and per-token-type wrapper isolation

## Status

Accepted. v1 implementation landed in issue #713.

**Amendment (#1387):** `CachedClusterMetadata.console` (`ConsoleInfo`, the cache table `consoleinfo`) was removed in schema v13 because nothing wrote or read it. The decision here is unchanged: access stays org-scoped through the `Console` facade, and the Console agent data is cached by the OCCM cache ([ADR-0030](0030-occm-cache-is-discovery-driven-and-maps-working-environments-to-agents.md)). Where this ADR below mentions `ConsoleInfo`, it records what #713 and #734 built at the time.

## Context

PR #698 added a parser that produces an OpenAPI 3.0.3 spec for NetApp's BlueXP / Console SaaS (`tools/console_openapi/`), and PR #700 (issue #699) generated Pydantic v2 models from that spec (`src/pynetappfoundry/models/console/`). Both are *static artifacts*: no runtime client has been wired up, so the generated models are unreachable from `pynetappfoundry` callers.

Two design questions arise the moment a runtime client is added:

1. **Where does Console live in the access model?** The existing client APIs (DII, ONTAP, AIQUM) are reached via `ClusterEntry.<api>` (ADR-0010) because their data **is** per-cluster. Console is different — Console SaaS is *organization-scoped*. One Console organization typically owns many clusters. A DII/ONTAP-shaped access pattern (`cluster.console`) would force a per-cluster shape onto an org-scoped resource.

2. **How does the client carry two distinct token types?** Console's OpenAPI spec tags every operation with an `x-token-type` extension: either `user` (a logged-in user's JWT) or `service` (a service account's JWT). A single client process can hold both kinds of tokens, but the existing `APIWrapper` (`src/pynetappfoundry/clients/openapi.py`) takes a *static* `auth_header` dict — there is no built-in way to pick one token vs. another per-call without changing the contract that DII, ONTAP, and AIQUM also depend on.

Both questions appear at v1 (issue #713) and persist through any future expansion of Console surface coverage, so it is worth recording the decisions before code lands.

## Decision

Three coupled decisions:

### 1. Console primary access is org-scoped, not cluster-scoped

Instantiate Console via an org-level entry point:

```python
from pynetappfoundry.console import Console

console = Console(settings, org_id="org-123")
org = console.get_organization()
```

`ClusterEntry.console` (the per-cluster namespace pattern from ADR-0010) is **not** the primary access pattern. A `ClusterEntry.console` view *may* be added later as a thin convenience accessor (pre-filtered to the org that owns that cluster), but only when there is a concrete consumer that benefits from the cluster-scoped framing. It is not part of v1.

### 2. The runtime client wraps two `APIWrapper` instances internally, one per `x-token-type`

`ConsoleAPIClient` constructs two `APIWrapper` instances at init time — one carrying the user-token `Authorization` header, one carrying the service-token header — and stores them as private attributes. The `APIWrapper` contract is preserved unchanged.

Per-operation routing is **owned by the calling code** (hand-authored or generated), not by `APIWrapper` introspection. Each operation method picks the correct internal wrapper based on the operation's `x-token-type`:

```python
class ConsoleAPIClient:
    def __init__(self, settings: ConsoleAPISettings) -> None:
        self._user = APIWrapper(..., auth_header={"Authorization": f"Bearer {user_jwt}"})
        self._service = APIWrapper(..., auth_header={"Authorization": f"Bearer {service_jwt}"})

    def get_organization(self, org_id: str) -> Organization:  # x-token-type: user
        return self._user.request(...)

    def post_service_account(self, body: ServiceAccountBody) -> ServiceAccount:  # x-token-type: service
        return self._service.request(...)
```

Callers never touch `self._user` / `self._service` directly. The two-wrapper internals are private surface; reaching for them is a contract violation and a `ConsoleTokenTypeMismatch` exception may be raised at the wrapper boundary as a guard rail.

### 3. v1 hand-authors only the operation methods actually consumed; future expansion generates them

For issue #713's v1 scope (one concrete consumer: `CloudMetadata.organization`), the small number of operation methods is hand-authored. Each method picks its `_user` or `_service` wrapper based on the spec extension.

When Console surface coverage expands meaningfully (rule of thumb: more than ~10 endpoints, or a meaningful subset of the 222), the dispatch layer **must** be generated, not hand-authored. The natural evolution path: extend the Console codegen pipeline (currently models-only via `datamodel-code-generator` per ADR-0008) to also emit a typed client surface with each operation method's `x-token-type` baked in at codegen time. The two-wrapper internal design is preserved; only the source of the dispatch methods changes (human → generator).

## Rationale

Three decisions, each justified separately. The order matters: the org-scoping decision constrains the wrapper-isolation decision (org-level entry point becomes the natural home for the two-wrapper internals), and the wrapper-isolation decision constrains the codegen path (the generator emits dispatch into two named wrappers, not into a single header-swapping wrapper).

### Why org-scoped, not `ClusterEntry.console`

- **Category match.** Console SaaS's natural domain is the organization (subscriptions, folders, projects, service accounts, partnerships). Forcing it into a per-cluster shape would either duplicate org-level data on every cluster's entry, or build awkward "look up the org from the cluster" indirection at every call site.
- **No false promise of cluster scoping.** A `cluster.console.get_subscription()` call would suggest there is a subscription *per cluster*, when in fact there is one subscription *per org* shared across clusters. Org-scoped access removes that confusion.
- **`ClusterEntry.console` view stays optional.** When and if there is a concrete cluster-scoped attribute that benefits from pre-filtering (e.g., "the org that owns *this* cluster"), it can be added without renegotiating the primary access pattern.

### Why two internal `APIWrapper`s, not one with per-call header swap

The plausible alternatives at decision time were:

- **(a) Two internal wrappers, caller picks (chosen).** Each `APIWrapper` carries a static header. The dispatch lives in the operation methods (hand-authored or generated). `APIWrapper` contract is untouched.
- **(b) One wrapper, per-call `auth_header` override.** Requires `APIWrapper` to gain a per-call header override parameter. That change propagates to every existing client (DII, ONTAP, AIQUM) — even if those clients never use the new parameter, the contract surface grows.
- **(c) One wrapper, mutate `auth_header` in place per call.** Concurrency-unsafe and racy; rejected outright.

(a) wins on blast radius: the only file touched is `src/pynetappfoundry/clients/console/api.py`. The cost of (a) — that operation methods must each know which wrapper to use — is exactly the codegen-time decision that (3) above plans for at scale.

### Why hand-author v1, codegen the rest later

- **Hand-authoring scales poorly past ~10 endpoints.** 222 hand-written wrappers, each repeating the same shape, is a maintenance trap.
- **Codegen preserves the two-wrapper internal design.** The generator emits `self._user.request(...)` vs `self._service.request(...)` based on the spec extension; the runtime contract does not change.
- **v1 doesn't need codegen yet.** The concrete consumer (`CloudMetadata.organization`) needs one or two endpoints. Hand-authored is faster to ship; codegen is the natural next ticket when the second or third consumer arrives.

### Alternatives Considered

- **`ClusterEntry.console` as the only access pattern (DII shape).** Rejected — category mismatch (above).
- **One `APIWrapper` with per-call header swap.** Rejected — propagates contract change to every client. See (b) above.
- **Single token type, push x-token-type concerns to the caller (raw httpx).** Rejected — gives up the `APIWrapper` retry / error handling for Console specifically. Inconsistent with other clients.
- **Auto-attach auxiliary header parameters from spec extensions.** Rejected — couples the client to operation-parameter inspection; out-of-band query/header parameters stay caller-supplied per OpenAPI semantics.

## Scope wording and the `consoleinfo` table ([#1352](https://github.com/endavis/pynetappfoundry/issues/1352), 2026-12)

Amendment. The Context, Decision 1 and the Rationale say Console data is org-scoped and has no cluster-scoped shape, and Decision 3 names `CloudMetadata.organization` as the one v1 consumer. Those words predate the cluster cache's `consoleinfo` table. Checked against the code:

- **The access path is org-scoped, as decided.** `Console` (`src/pynetappfoundry/console/__init__.py`) is the org-level facade, and its docstring still says there is no `ClusterEntry.console` accessor.
- **The cluster cache has a cluster-keyed Console table.** `CachedClusterMetadata.console: ConsoleInfo` (`src/pynetappfoundry/cache/_metadata.py`) holds `organization`, `folder`, `project` and `connector`. Schema v6 created the `consoleinfo` table (#713), v8 added `folder` and `project`, and v12 added `connector` (#734); see [Cache System Reference](../reference/cache.md). Like every per-model table it is keyed by `cluster_name`. It is a cluster-scoped copy of org-level data, which the "No false promise of cluster scoping" rationale warned about. Read the Rationale as: the live client and facade are org-scoped, while the cluster cache may carry a per-cluster record of which org, folder, project and connector own a cluster.
- **Nothing fills it yet.** No code under `src/` assigns `CachedClusterMetadata.console` or builds a `ConsoleInfo`; the OCCM cache ([ADR-0030](0030-occm-cache-is-discovery-driven-and-maps-working-environments-to-agents.md)) and the reports ([ADR-0033](0033-reports-read-cloud-details-from-the-occm-cache-first-with-a-whole-record-cli-fallback.md)) read their own tables.
- **The v1 consumer.** `CloudMetadata` (`src/pynetappfoundry/models/ontap/cloud/metadata/model.py`) has no `organization` field. The v1 consumer is `ConsoleInfo.organization`, not a `CloudMetadata` attribute.
- **`ConsoleTokenTypeMismatch`** (Decision 2) was never defined. Wrong-token cases raise `ConsoleServiceTokenMissingError` and `ConsoleUserTokenMissingError` (`src/pynetappfoundry/clients/console/api.py`).
- **"forthcoming with issue #713"** (Related Documentation): `src/pynetappfoundry/clients/console/api.py` exists.

## Untagged operations and grant-backed tokens (#1000)

Amendment for the OAuth client-credentials grant.

- **Untagged operations.** No operation in the generated spec is tagged `service`, and most are untagged. Routing is three-way: operations tagged `user` require the user token, operations tagged `service` require the service token, and untagged operations use the user token when one is set and the service token otherwise. The four hand-authored operations are untagged, so configurations with a `user_token` behave as before.
- **Grant-backed slots.** A slot backed by an OAuth grant (client credentials fill the `service` slot) does not set `auth_header` on its `APIWrapper`. The client passes the current Bearer token per call through `call_endpoint(additional_headers=...)`. This keeps the `APIWrapper` contract and avoids in-place mutation of session headers (alternative (c) above). Static-token slots keep today's call path.
- **Refresh layer.** A small `TokenProvider` protocol (`get_token`, `invalidate`) sits behind the client. On a 401 the client invalidates the rejected token, fetches a new one and retries once; a second 401 propagates. Issue #736 (user refresh token) adds a provider for the user slot without rework (see "User refresh-token grant (#736)").
- **Logging.** `APIWrapper.call_endpoint` redacts `Authorization` in its debug request log.

Configuration fields and validation rules are in [Config schema: consoleapi.toml](../reference/config-schema.md#consoleapitoml).

## Per-operation servers (#1012)

Amendment for URL building.

- **Problem.** The Console spec routes operations through two servers (`https://api.bluexp.netapp.com/v1/management` and the bare host) using per-operation `servers`. `APIWrapper` built `base_url + base_api_path + path`, so `base_api_path = '/'` produced `//organizations` and a 404.
- **Decision.** `APIWrapper` takes an opt-in `use_operation_servers` flag, and `ConsoleAPIClient` sets it on every wrapper. The path of the operation's (else its path item's) first `servers` entry replaces `base_api_path`; the host always comes from the configured `base_url`. The spec's top-level `servers` are never used. Operations without `servers` fall back to `base_api_path` with its trailing slash removed.
- **Why opt-in.** `APIWrapper` is shared with ONTAP and DII, whose URL building stays unchanged.
- **Since #1015.** The Console spec keys every operation by its full path from the host (for example `/v1/management/organizations`), and every operation's server is the bare host, so the server path is empty. The mechanism stays general, but `base_api_path` no longer affects Console URLs: `'/'` and the old `'/v1/management'` workaround both produce `.../v1/management/organizations`.

Configuration is described in [Config schema: consoleapi.toml](../reference/config-schema.md#consoleapitoml).

## Console agent client (#1001)

Amendment for the agent (`/occm/api`) client.

- **One wrapper per agent.** `ConsoleAgentClient(config, agent_id)` builds a single `APIWrapper` (`use_operation_servers=True`) per Console agent, not the user/service pair of `ConsoleAPIClient`: the cvo operations carry no `x-token-type`, so the untagged rule applies and one credential is used.
- **`x-agent-id` in the static `auth_header`.** The agent id is constant for the instance, so it rides in the wrapper's static `auth_header`, preserving the `APIWrapper` contract.
- **Token routing, first match wins.** An injected `token_provider` (for example `ConsoleAPIClient.service_token_provider`), then `user_token`, then OAuth client credentials, then a static `service_token`. Static tokens go in `auth_header`; provider tokens are sent per call through the shared `call_with_token` (401, invalidate, retry once), extracted from `ConsoleAPIClient._call`.
- **No retry on mutations.** Since #1335 `APIWrapper` itself no longer repeats POST, PATCH, PUT or DELETE after a 5xx, read timeout or reset (only a 429 or a failure to connect is retried, and `RetryConfig(retry_ambiguous_writes=True)` opts in), so this is the default and not only per-operation. `add` and `delete` still disable the wrapper's 5xx and timeout retry so a transient failure cannot create the same working environment twice. The 401 token refresh still applies.

- **Connector (#734).** `Console.find_connector` returns a compact `Connector` built from the agent's `about()`; `privateIp` and `siteIdentifier.host` are not kept. `Console.find_connector(cluster_uuid, agent_ids=None)` matches a cluster on each agent's on-prem working environment list and falls back to the optional `agent_ids` setting in `consoleapi.toml`, raising `ValueError` when neither is given. The setting exists because the tenancy API lists no agents for a service token.

Usage is described in [Console Agent](../usage/console-agent.md).

## User refresh-token grant (#736)

Amendment for the OAuth refresh-token grant, which fills the user slot.

- **`RefreshTokenProvider` in the user slot.** It is a second `TokenProvider` beside the client-credentials one, sharing a private base for the cache, expiry, lock and 401 handling. A long-lived NetApp refresh token is exchanged at `token_endpoint` (with the public `user_client_id`) for a 24-hour user access token. The user wrapper is built with `auth_header=None` and the token travels per call through `call_with_token`. The endpoint returns no new refresh token, and any in the response is ignored.
- **Storage in `users.toml [console]`.** The refresh token is a credential, so it follows the existing credential path: `Config.get_user("console", "console")`, which decrypts SOPS values and honours `NF_CONSOLE_USER` / `NF_CONSOLE_PASSWORD`. `user` is a display label that is never sent. `Config.get_console_api_settings()` injects the resolved token as a `SecretStr` and memoizes it, because each decrypt runs a `sops` subprocess. A `refresh_token` key in `consoleapi.toml` is a `ConfigurationError` that points to `users.toml`.
- **Implicit, exclusive mode.** A configured refresh token selects the grant; there is no `auth_mode`. It is mutually exclusive with a static `user_token`, as `service_token` is with client credentials.
- **Agent client and facade.** `ConsoleAgentClient` token precedence becomes: injected provider, refresh token, `user_token`, client credentials, `service_token`. `Console` hands agent clients the user provider when one is set, else the service provider.
- **`nf config set-credential --type console`** writes the SOPS-encrypted `[console]` entry.

Configuration is described in [Config schema: consoleapi.toml](../reference/config-schema.md#consoleapitoml); usage in [Console Agent](../usage/console-agent.md).

## Generated operation surface (#735)

Amendment that settles the codegen choice left open in decision 3 and in the "Negative" notes below.

- **Hand-rolled generator, no new dependency.** `tools/console_openapi/client_codegen.py` renders plain Python from the committed spec and the `datamodel-code-generator` models, and `ruff format` finishes the output. `openapi-python-client` was rejected: it emits an httpx client with attrs models, which would go around `APIWrapper` (retry, validation, `Authorization` redaction, per-operation servers) and replace the pydantic model tree.
- **A manifest, not the whole spec.** `tools/console_openapi/client_ops.toml` lists the operations that get a generated method. The list shape of a response now comes from the spec: the 150 `cvo` GET operations in `tools/console_openapi/array_responses.toml` are typed `type: array` (#1021; this replaces the earlier note that no `cvo` GET response was an array, which left `get-onprem-working-environments` as `type: object` though the agent returns an array). `response = "list"` remains only as an override for an operation the spec types as an object, and is an error on a spec array. Some query parameter types are also wrong for real use (`fields` is a `$ref` to an object, the agent wants a CSV string). Each operation therefore carries a manifest overlay: `query = { fields = { style = "csv" } }`, `only_query`, `retry`. Phase 1 covers the 9 operations that were hand-authored.
- **The `ops` namespace.** The generator emits `ConsoleTenancyOps` and `ConsoleAgentOps` under `src/pynetappfoundry/clients/console/generated/`. Each takes a `Dispatch` (`src/pynetappfoundry/clients/console/_ops_support.py`) and is exposed as `ConsoleAPIClient.ops` and `ConsoleAgentClient.ops`. The existing public methods keep their signatures and return types and become thin wrappers over `ops`. One public method is added: `ConsoleAgentClient.ops.create_onprem_working_environment(body)`.
- **`x-token-type` is a literal.** It is baked into each call as the first dispatch argument (`"user"`, `"service"` or `None`). `ConsoleAPIClient._dispatch` maps it to `_require_user`, `_require_service` or `_route_any`, then calls `call_with_token`; `ConsoleAgentClient._dispatch` ignores it. The generator fails when an agent operation has an `x-token-type`, because the agent has one credential.
- **`x-agent-id` and the base path.** The synthesized `x-agent-id` header parameter is dropped, since the agent's static `auth_header` supplies it. Any other header parameter is a codegen error, never silently dropped, unless the manifest entry lists it in `drop_headers` (#1034). `path_template` is the spec path as written, which already carries `/occm/api` or `/v1/management` (#1015).
- **Defaults.** Every path parameter is URL-encoded with `quote(..., safe="")`. The tenancy methods did not encode before; an id containing `/` is now encoded instead of changing the path. Every non-GET operation is generated with `RetryConfig(enabled=False)` unless the manifest sets `retry = true`, which keeps add and delete from retrying on 5xx or timeout.
- **Tenancy operations return generated models (#1027).** `tenancy` and `tenancyv4` bodies are hoisted and their responses loosened (`x-documented-required`), so each operation returns its `Response200Body`. The hand-written `Organization`, `Folder` and `Project` cache types and the `ConsoleAPIClient` wrapper signatures are unchanged; the wrappers convert the generated result into them.
- **Array operations return `list[<item>]` (#1032).** They still return `list[<item>]` through `expect_list`. The generated `ResponseList` or `Response200List` model for the whole array body is available in the item's module but the client does not use it; returning it would break the list wrappers' signatures.
- **Drift guards.** `doit console_client` regenerates the tree and `doit console_client_check` fails on any change under it; the `console-models` CI job runs the check. A unit test resolves the real manifest against the committed spec inside `doit code_check`.
- **Follow-ups.** Phase 2 (#1027, done) hoisted and loosened the `tenancy` and `tenancyv4` bodies so tenancy operations return typed models. Phase 3 (#1028) grows the manifest as consumers appear, auditing list cardinality for each operation. Both were filed as issues linked from #735.

See [Console Agent](../usage/console-agent.md) and [Console OpenAPI Generator](../../tools/console_openapi/README.md#generated-client-surface).

## Marketplace subscriptions (#875)

Amendment that applies the "Category match" rule above to subscription data.

- **Source: cvo, not `dw`.** The `cvo` subservice is already parsed (#1009), so the data comes from `GET /occm/api/occm/saas-mp-service/account` (`cvo_get_occm_api_occm_saas_mp_service_account`), generated as `ConsoleAgentOps.get_saas_marketplace_account`. It is reachable only through an agent (`x-agent-id`).
- **Org-scoped facade only.** `Console.list_marketplace_subscriptions(agent_id)` and `ConsoleAgentClient.list_marketplace_subscriptions()` return a flat `list[MarketplaceSubscription]` (`src/pynetappfoundry/models/console_types.py`). There is no cache field and no schema migration: a subscription is shared across clusters, and the one per-cluster endpoint works per CVO working environment, which `find_onprem_working_environment` does not resolve.
- **`dw` was not parsed then.** It is now; see "Account subscriptions (#1034)".

## Account subscriptions (#1034)

Amendment that adds the `dw` ("Licenses and subscriptions") lookup for status, end date, term and entitlements.

- **Source operation.** `GET /license/account/{accountId}/subscriptions/preferred` (`dw_get_license_account_by_accountId_subscriptions_preferred`), generated as `ConsoleTenancyOps.list_preferred_subscriptions`. It documents "Either a NetApp Console user token or service token", so it is untagged and either token works (user preferred).
- **Response shape.** The docs type the body as an object, but a live call returned a JSON array (empty for the probed account), so the op returns `list[AccountSubscription]` and `array_responses.toml` lists it with evidence `live`. The item fields are doc-sourced, not live-verified: the live array was empty.
- **`drop_headers` overlay.** Every `dw` op documents an optional `X-Service-Request-Id` header. A manifest entry may list optional header parameters it does not send in `drop_headers`. Listing a required header, or one the operation does not have, is a `CodegenError`, and any header not listed still is one, so nothing is dropped silently.
- **Compact types.** `AccountSubscription` and `SubscriptionEntitlement` (`src/pynetappfoundry/models/console_types.py`) keep the subscription id, name, status, service name, cloud provider, plan id, product code, `contract`, `auto_renew`, `end_date` (epoch milliseconds, as documented), `term`, `accounts` and the entitlements. `cloudIds` (cloud account ids), `customerIdentifier`, `listingUrl`, `productTitle`, `configuration`, `events`, `dimensions`, `availableDimensions`, `createdAt` and `isPrivate` are dropped.
- **Facade.** `ConsoleAPIClient.list_preferred_subscriptions(account_id, cloud_provider=None)` and `Console.list_preferred_subscriptions(account_id=None, cloud_provider=None)`. The facade defaults `account_id` to its own org id.
- **`accountId` is the org id (measured live).** With a user token on 2026-11-16, the `dw` `accountId` equalled the tenancyv4 organization `id`, the organization's `legacyId` and a v3 `accountPublicId`, with no `account-` prefix. The preferred-subscription call answered 200 with an empty array for each of those three ids. Only statuses, shapes and equality were recorded. The docs' `account-...` example values do not describe this account.
- **Not exposed.** The service-only `GET /license/account/{accountId}/subscriptions` and `GET /license/subscriptions/account/{accountId}` (undocumented 200 body) have no consumer yet; the manifest grows with consumers (#1028).

See [Console Agent](../usage/console-agent.md#account-subscriptions) and [Console OpenAPI Generator](../../tools/console_openapi/README.md#generated-client-surface).

## Spec fragments (#1078)

The `/agents-mgmt` operations that list and read Console agents are not in the NetAppDocs sources, so the builder cannot parse them. Amendment: a hand-written fragment, `tools/console_openapi/fragments/agents_mgmt.yaml`, supplies them, with fields from live probes and `x-evidence: live` on each operation. The builder merges it after the docs paths, and `doit console_openapi_fragments` re-applies it to the committed spec offline. The operations then go through `client_ops.toml`, codegen and the drift checks like any other, and carry no `x-token-type`, so either token works and the user token is preferred. See [ADR-0029](0029-console-discovery-walks-scope-accounts-and-merges-hand-written-spec-fragments.md) and [tools/console_openapi/README.md](../../tools/console_openapi/README.md#spec-fragments).

## Consequences

### Positive

- `APIWrapper` contract preserved; no impact on DII, ONTAP, AIQUM.
- Console's org-scoped natural domain is reflected in its access pattern, not hidden behind a per-cluster veneer.
- The v1 → codegen evolution is continuous: hand-authored methods at v1 become generated methods at scale, with no internal redesign.
- The two-wrapper isolation prevents the "wrong token type" footgun by design: callers cannot accidentally reach for the wrong wrapper because the wrappers are not public surface.

### Negative

- Console is the first API in `pynetappfoundry` not reached via `ClusterEntry.<api>`. Developers familiar with the DII / ONTAP / AIQUM shape must learn that Console is different.
- Two `APIWrapper` instances per `Console` client means double the spec-parsing cost at construction time. Mitigation: share the parsed OpenAPI dict between the two wrappers at construction.
- The codegen dispatch layer is *new* codegen (not the existing `tools/codegen/` cache pipeline, not `datamodel-code-generator`'s built-in output). #735 chose a hand-rolled generator over a tool that emits both models and client (see "Generated operation surface (#735)"); it is custom code to maintain, and its manifest must grow one audited operation at a time.

## Related Issues

- Issue #697 / PR #698: feat: add BlueXP / Console SaaS docs to OpenAPI 3.1 parser (then 3.0.3)
- Issue #699 / PR #700: feat: generate Pydantic models from Console OpenAPI spec
- Issue #713: feat: wire Console SaaS auth and runtime client (the v1 implementation this ADR governs)
- Issue #1000: feat: add an OAuth client-credentials grant to the Console API client (see the amendment above)
- Issue #1012: fix: APIWrapper ignores per-operation servers (see "Per-operation servers (#1012)")
- Issue #1015: refactor: key Console spec operations by their full path from the host (see "Per-operation servers (#1012)")
- Issue #1001: feat: add a console agent (occm) api client (see "Console agent client (#1001)")
- Issue #1080: feat: scope directories in the config dir, each with its own Console account (see ADR-0028)
- Issue #1050: feat: add a Console agent (OCCM) DataSource backend (see [ADR-0027](0027-occm-backend-is-live-only-and-delegates-to-the-typed-console-agent-ops.md))
- Issue #734: feat: extend ConsoleInfo with the cluster-scoped `connector` field (see "Console agent client (#1001)"); the `ConsoleInfo` cache field was removed in #1387
- Issue #1387: fix: remove the unused `console` section (`ConsoleInfo`) from the ONTAP cache; the org-scoped `Console` facade is unchanged
- Issue #736: feat: add OAuth refresh-token grant flow to ConsoleAPIClient (see "User refresh-token grant (#736)")
- Issue #735: feat: generate typed client surface for Console OpenAPI (see "Generated operation surface (#735)")
- Issue #1027: feat: typed request/response models for generated tenancy Console ops (see "Generated operation surface (#735)")
- Issue #875: feat: add Console subscription data (see "Marketplace subscriptions (#875)")
- Issue #1034: feat: parse the `dw` licenses and subscriptions subservice (see "Account subscriptions (#1034)")
- Issue #1032: feat: generated list models for cvo array responses (see "Generated operation surface (#735)")
- Issue #1078: feat: support multiple Console organizations through discovered service accounts (see "Spec fragments (#1078)")

## Related Documentation

- Console parser: `tools/console_openapi/`
- Generated Console models: `src/pynetappfoundry/models/console/`
- `APIWrapper` contract: `src/pynetappfoundry/clients/openapi.py`
- DII per-cluster precedent (intentionally not followed for primary access): `src/pynetappfoundry/clients/dii/api.py`, `src/pynetappfoundry/core/models.py::DIIAPISettings`
- [ADR-0008: OpenAPI codegen for model generation](0008-openapi-codegen-for-model-generation.md) — covers the Console codegen split; this ADR is its runtime counterpart.
- [ADR-0010: ClusterEntry and namespace access pattern](0010-clusterentry-and-namespace-access-pattern.md) — establishes the per-cluster pattern that Console deliberately diverges from.
- Console runtime client implementation (forthcoming with issue #713): `src/pynetappfoundry/clients/console/api.py`
