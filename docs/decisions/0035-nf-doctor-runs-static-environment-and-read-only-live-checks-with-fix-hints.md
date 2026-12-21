---
title: "ADR-0035: nf doctor runs static, environment and read-only live checks with fix hints"
description: nf doctor adds environment and read-only live checks to the static config checks, each with a fix hint.
date: 2026-11-19
audience:
  - contributors
tags:
  - adr
---

# ADR-0035: nf doctor runs static, environment and read-only live checks with fix hints

## Status

Accepted, amended by [#1352](https://github.com/endavis/pynetappfoundry/issues/1352)

The missing-spec hint now names `nf config download --api <api>`; see [ADR-0044](0044-cli-commands-are-noun-groups-with-verb-subcommands-named-for-what-they-do.md).

## Context

`nf config validate` checks the configuration files offline ([ADR-0034](0034-config-checks-are-shared-static-functions-returning-structured-results.md)). It cannot tell whether `sops` and the age key work, whether the caches are usable, or whether an API answers with the stored credentials. Issue [#1113](https://github.com/endavis/pynetappfoundry/issues/1113) adds `nf doctor`, which checks all three and prints a fix hint for each problem. Issue [#1117](https://github.com/endavis/pynetappfoundry/issues/1117) adds a Digital Advisor live check.

## Decision

1. **Three groups of checks, one result type.** `nf doctor` runs the static checks of ADR-0034 (`run_static_checks`), the environment checks and the live checks. Every check returns `CheckResult` rows in `CheckSection`s, as in ADR-0034. `nf config validate` is unchanged and stays the offline CI check.
2. **A `doctor` package, not `core`.** The checks live in `src/pynetappfoundry/doctor/`: `environment.py` (offline) and `live.py` (live). The live checks use `clients/`, a higher layer than `core`. The modules import neither Rich nor click. The command `src/pynetappfoundry/cli/commands/doctor.py` imports them inside the function so `nf --help` stays lazy.
3. **Environment checks are offline.** They check `sops` on PATH, the age key, that every SOPS value decrypts, that no known secret field holds a plaintext value (a warning, never an error, with the `set-credential` fix command; [#1204](https://github.com/endavis/pynetappfoundry/issues/1204)), each cache by presence, age and schema version, and that config clusters match Console by name (item 11). A cache is opened with a `mode=ro` URI, so doctor never creates, migrates or modifies a cache file ([ADR-0018](0018-cache-schema-versioning-and-backward-compatibility-policy.md)).
4. **Live checks are read-only.** Each request is a `GET`, except the Digital Advisor probe: ONTAP `/cluster`, AIQUM `/datacenter/cluster/clusters?max_records=1`, DII `/assets/storages/count` (a second `GET` sent with the optional read-write key, when one is set), and for Console the organizations, the agents and each active agent's `about`. The Digital Advisor probe is a GraphQL `POST` carrying one `query` document (`query DoctorProbe { clusters(pageSize: 1) { cursor } }`), checked by `ensure_read_only`; a GraphQL query reads only, so it counts as read-only, and it is the only non-`GET` probe. The Console OAuth token request is an exception, a `POST` to the token endpoint that creates and changes no Console resource; accounts with a static token make none. With the opt-in `--ssh`, an "ONTAP SSH" row per selected cluster connects over SSH and runs the read-only `node show` ([#1244](https://github.com/endavis/pynetappfoundry/issues/1244)); a cluster with no `ip` is skipped. A DII 403 is a warning, because tokens are scoped by API category; a 401 is an error.
5. **First-use TLS pinning stays, so doctor is not strictly read-only.** The ONTAP and AIQUM probes go through the pinning adapter, which records a host's fingerprint in the local trust store on first contact. SSH host keys are recorded on first use in the same trust store. The first contact therefore records a TLS fingerprint or an SSH host key locally, and the command help says so. A changed identity is an error that shows the reset hint.
6. **The ONTAP probe is shared.** `src/pynetappfoundry/clients/ontap/probe.py` holds `probe_cluster`, called by `nf doctor`. `nf utils validate` was removed in [#1244](https://github.com/endavis/pynetappfoundry/issues/1244); node and volume counts were dropped as inventory, not health.
7. **Injected clients.** Each live check takes client factories (defaulting to the real classes, imported lazily), so tests build no real client and make no request. The SSH check takes its own factory, called as `factory(name, ip, user, password, trust_store=...)`.
8. **No secrets in results.** No label, error or hint holds a ciphertext, plaintext or token. A live failure is described as `HTTP <status>` or the exception class name; only `ConfigurationError`, `ConsoleAuthError` and Digital Advisor token refresh messages, which are secret-free (built from an HTTP status and fixed text), are shown. A SOPS failure reports the exception class only.
9. **Options.** `--offline` skips the live checks and never imports them. `--api` limits every group to the named APIs, plus the shared `sops` and age-key checks, which run when a selected API has SOPS values ([#1122](https://github.com/endavis/pynetappfoundry/issues/1122)). The tags live in `src/pynetappfoundry/doctor/selection.py`, keyed by result subject and config structure, so `nf config validate` and `core` are unchanged. A static row belongs to the API of its settings file (`ontapapi`, `aiqumapi`, `diiapi`, `consoleapi`, `digitaladvisorapi`), its data type (`clusters` to ONTAP, `aiqums`, `cloudinsights`, `connectors` to Console) or its spec file; `users` belongs to the four APIs that read `users.toml`. Global settings (SMTP, Licensing, Monitoring, Azure, IBM) are hidden under `--api`, and an unrecognised subject is kept. Plaintext-secret rows follow the same `--api` and `--scope` selection as SOPS rows. The exit code counts only the rows shown. `--scope` limits the checks to that scope. `-f/--filter` narrows the ONTAP clusters, and the repeatable `-C/--cluster` narrows them by name (intersection with `-f` and `--scope`; an unknown name exits 2). `--ssh` adds the SSH check; `--offline` skips it, and it runs only when `ontap` is selected. `--json` prints one JSON document. The exit code is 1 when any result is an error; warnings and skipped rows do not fail (item 13). A `-f` or `-C` selection that matches no cluster exits 2.
10. **Digital Advisor refresh mode: probe, refresh only if needed.** A personal access token is only probed. With both credentials the PAT is probed first; a rejected PAT falls back to the refresh pair under the same refresh and write rules, the result is a warning with a PAT renewal hint, and the probe can then take more than one request ([#1120](https://github.com/endavis/pynetappfoundry/issues/1120)). A refresh-token pair is probed with the stored access token while the client counts it as unexpired, with no refresh and no write. The client refreshes, by a `POST` to the token endpoint, and writes the rotated tokens to `digitaladvisorapi.toml`, only when the stored access token is missing, expired or rejected by the server (one refresh and one retry); never otherwise. That write-back is the second exception to read-only, and the result row says so. If the refresh fails, or the retry is still rejected, the result is an error that points to the portal login and a fresh `refresh_token`. A failed write-back is a warning, since the stored refresh token may then be stale. Retries are off, so one probe is one request.
11. **Config clusters match Console by name.** A `[clusters]` key must equal the cluster's real name, which is Console's `clusterName`. A record Console gives no `clusterName` (seen on some Azure working environments) falls back to its working environment name for the name match, and the OK row says how many matched that way. A record with a `clusterName` never matches by working environment name. The check `src/pynetappfoundry/doctor/console_clusters.py` reads the OCCM and ONTAP caches through `mode=ro` URIs (offline, nothing written) and compares per Console account ([#1131](https://github.com/endavis/pynetappfoundry/issues/1131) added the working environment name fallback). A key with no name match gets a counterpart by cluster UUID (the ONTAP cache `uuid`), then by any management IP, node LIFs included; a counterpart is an error with a hint to rename the key. Entries with no counterpart, and Console clusters not in the config, are warnings. A missing, unreadable, newer-schema or stale OCCM cache is a warning with a refresh hint, and nothing is compared. The section runs under `--api ontap` or `console`. `--scope` keeps one account, and `-f` or `-C` also narrows the comparison, so Console-only clusters are not reported under it. The rule is enforced in doctor only, not at config load ([#1127](https://github.com/endavis/pynetappfoundry/issues/1127)).
12. **Missing-spec hint, doctor stays read-only.** The missing-spec row, static or live, gives `nf config download-spec --api <api>` as its fix hint, from one function, `spec_download_hint` in `src/pynetappfoundry/core/config_checks.py`. `nf doctor` does not download the spec itself, so it makes no new write ([#1129](https://github.com/endavis/pynetappfoundry/issues/1129), [ADR-0038](0038-nf-config-download-spec-fetches-the-committed-api-specs-of-the-installed-release.md)).
13. **Status meanings; skipped work is visible.** `ERROR` is a check that should have run, or ran and failed: a missing spec file for a configured API, a cluster with no `ip` under `--ssh`, and Console accounts that cannot be resolved for the cluster-name comparison are errors (configured work the configuration kept from being checked, exit 1), and an explicit `-f` or `-C` selection that matches no cluster exits 2 with nothing checked. `SKIPPED` is optional or not applicable by design (an unset optional DII read-write key, no Console account, `sops` not installed with no SOPS values, no cluster in the selected `--scope`); it never fails, and every skipped row is listed after the table summary and under the JSON `skipped` key. `WARNING` never fails. This follows [ADR-0022](0022-one-cli-error-exit-convention-raise-clierror.md): `CliError` exits 1 by default and 2 for selection or usage errors. An age key file readable by group or others is a warning (POSIX only; the key is never read) ([#1334](https://github.com/endavis/pynetappfoundry/issues/1334)).

## Rationale

Reusing `CheckResult` lets doctor share the checks and the rendering conventions of `nf config validate` and lets tests assert on results. Keeping the live probes read-only, and naming the three exceptions (the Console token `POST`, the Digital Advisor refresh with its write-back, and first-use pinning, which writes only the local trust store), makes the command safe to run against production. Splitting offline and live checks lets `--offline` run anywhere, including CI.

## Amendment ([#1352](https://github.com/endavis/pynetappfoundry/issues/1352), 2026-12): "read-only" means no remote change

The title, Decision item 4 ("Live checks are read-only") and the Rationale call the live checks read-only. They change nothing on the remote system, but `nf doctor` does write locally, and it can write a trust record. This record already says so in item 5 and in the Rationale; this amendment puts it in one place and fixes a stale command name.

- **Local writes `nf doctor` can make**, each checked in the code:
  - **A trust record.** The first TLS contact with an ONTAP or AIQUM host records its SHA-256 fingerprint in the trust store, and with `--ssh` the first SSH contact records the host key (`src/pynetappfoundry/clients/trust.py`: `TlsFingerprintStore` and the host-key store write through `_atomic_write`; `src/pynetappfoundry/doctor/live.py` passes `config.get_trust_store()`). A later change of identity is an error, not a write.
  - **Digital Advisor tokens.** A rotated access and refresh token is written back to `digitaladvisorapi.toml` (item 10).
- **Not written:** the caches. They are opened with a `mode=ro` URI (item 3).
- `nf doctor --help` states the trust-store write. The `--offline` flag makes no network request, so it makes neither write.
- **Item 12 is stale.** The missing-spec hint is `nf config download --api <api>`, from `spec_download_hint` in `src/pynetappfoundry/core/config_checks.py` ([ADR-0044](0044-cli-commands-are-noun-groups-with-verb-subcommands-named-for-what-they-do.md)). `nf config download-spec` and `download-schema` no longer exist. The Status line already notes it; read item 12 and issue #1129's line below with it.
- Read "read-only" in the title as "no remote change", not "writes nothing".

## Related Issues

- Issue #1334: skipped work is visible; a missing spec is an error
- Issue #1244: `nf utils validate` folded into `nf doctor` (`--ssh`, `-C`)
- Issue #1204: plaintext secret warning
- Issue #1186: DII read-write key row
- Issue #1113: `nf doctor`
- Issue #1122: `--api` limits every check
- Issue #1111: shared static config checks
- Issue #1110: configuration guide that sets up each API
- Issue #1117: Digital Advisor live check
- Issue #1051: Digital Advisor API client
- Issue #1120: Digital Advisor refresh token as a fallback for the PAT
- Issue #1127: config clusters match Console by name
- Issue #1129: the missing-spec hint names `nf config download-spec`

## Related Documentation

- [CLI reference: doctor](../reference/cli.md#doctor)
- [Configuration guide: nf doctor or nf config validate](../getting-started/configuration.md#nf-doctor-or-nf-config-validate)
- [Digital Advisor API](../usage/digital-advisor-api.md)
