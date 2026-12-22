---
title: "ADR-0025: Pin ONTAP SSH host keys and TLS certificate fingerprints on first use"
description: The ONTAP SSH and REST clients record each host's SSH host key and TLS certificate fingerprint on first use and require it to match afterwards.
date: 2026-11-11
audience:
  - contributors
tags:
  - adr
---

# ADR-0025: Pin ONTAP SSH host keys and TLS certificate fingerprints on first use

## Status

Accepted

## Context

The ONTAP clients connect to clusters that usually present self-signed TLS certificates and SSH host keys that nobody has distributed in advance. Until now `ONTAPCLI` accepted any SSH host key and kept it only in memory, and `ONTAPAPIClient` turned certificate validation off (`verify_ssl=False`). Neither client remembered which identity a cluster had presented, so a cluster whose identity changed looked the same as one seen for the first time. Issue [#980](https://github.com/endavis/pynetappfoundry/issues/980) asks for the identity to be recorded on first use and checked from then on. The behaviour is described in [Host identity](../usage/basics.md#host-identity-ssh-host-keys-and-tls-certificates).

## Decision

1. **Trust on first use.** The first connection to an ONTAP host records its identity. Later connections must present the same identity, otherwise `HostIdentityChangedError` is raised before credentials are sent. DII and OCCM clients are unchanged.
2. **Records live under `<config_dir>/.trust/`.** `known_hosts` holds SSH host keys in OpenSSH format, so `ssh-keygen -R` works on it. `tls_fingerprints.json` holds SHA-256 certificate fingerprints keyed `host:port`. The folder is not `.cache`: [ADR-0018](0018-cache-schema-versioning-and-backward-compatibility-policy.md) treats the cache as deletable and rebuildable, and trust records are not.
3. **One trust store per `Config`, injected.** `Config.get_trust_store()` builds and caches a `HostTrustStore`. `ONTAPCLI` takes an optional keyword `trust_store`; leaving it out keeps the previous in-memory behaviour. `ONTAPAPIClient` resolves the store from its `config`.
4. **SSH uses a custom `paramiko.MissingHostKeyPolicy`.** Paramiko checks the host key after key exchange and before authentication. The policy re-reads the file under a lock, compares, appends and writes atomically. `paramiko.BadHostKeyException` becomes `HostIdentityChangedError`, which names the host, the file and the reset command. Keys in the system `known_hosts` are still honoured.
5. **REST uses `FingerprintPinningAdapter`**, a `requests.HTTPAdapter` that sets urllib3's `assert_fingerprint` per host. Chain validation stays off so self-signed certificates keep working. urllib3 compares the fingerprint at connect time, before the request is written. `HostIdentityChangedError` does not inherit from `requests.ConnectionError`, so it is not retried. `APIWrapper` accepts an optional `https_adapter`. `ONTAPCLI.run_command_python_api` mounts the same adapter on its `HostConnection` session.
6. **First-use capture is one unauthenticated TLS handshake** that reads the peer certificate and saves its SHA-256 fingerprint. That fingerprint is then asserted on the authenticated connection, so a certificate that differs between the two connections is refused before credentials are sent. The capture ignores `HTTPS_PROXY`.
7. **Writes are serialised per file and across processes** (issue [#1344](https://github.com/endavis/pynetappfoundry/issues/1344)). A `threading.Lock` per resolved path covers threads, and an exclusive lock on a `<name>.lock` file beside the record covers other processes (`fcntl.flock` on POSIX, `msvcrt.locking` on Windows, standard library only). Acquisition polls for 30 seconds and then raises `TimeoutError`; it never proceeds unlocked. Under the lock a writer re-reads the file, merges only its own entry and writes a temp file, `fsync` and `os.replace`. The TLS store reads without the lock first, so a known entry never creates the lock file or directory. On Windows only, `os.replace` and reads of the trust files retry a transient `PermissionError` a bounded number of times. The directory has mode 0o700 and the files 0o600.
8. **The `requests` floor is raised to `>=2.32.3`**, the first release with `build_connection_pool_key_attributes`.
9. **Optional CA validation replaces the TLS pin for a cluster that opts in** (issue [#982](https://github.com/endavis/pynetappfoundry/issues/982)). `verify_ssl` and `ca_bundle` can be set per cluster and as a global default in `ontapapi.toml`; `Config.get_tls_verify()` resolves them to a requests-style `verify` value. `FingerprintPinningAdapter` pins only when `verify` is `False`, so with validation on nothing is pinned or recorded. SSH host keys are unchanged. See [CA validation](../usage/basics.md#ca-validation-optional) and [Host identity](../usage/basics.md#host-identity-ssh-host-keys-and-tls-certificates).
10. **`AIQUMAPIClient` pins by default and can opt into CA validation** (issues [#1002](https://github.com/endavis/pynetappfoundry/issues/1002), [#1044](https://github.com/endavis/pynetappfoundry/issues/1044)). It mounts the same `FingerprintPinningAdapter`, and pins unless the instance opts in with `verify_ssl` / `ca_bundle`, per `aiqums` entry or in `aiqumapi.toml` `[general]`. It uses the same resolver and precedence as item 9 (`resolve_tls_verify`, with `data_type="aiqums"` and `settings_key="aiqumapi"`). See [AIQUM API](../usage/aiqum-api.md#tls) and [CA validation](../usage/basics.md#ca-validation-optional).
11. **The pin is checked at run time and fails closed** (issue [#1344](https://github.com/endavis/pynetappfoundry/issues/1344)). The pin is applied by `build_connection_pool_key_attributes`, which requests calls only from 2.32 on; an older requests would silently never call it. After an unverified https request, `FingerprintPinningAdapter.send` requires the response's connection to carry the recorded fingerprint as `assert_fingerprint`. Otherwise it closes the response and raises `PinNotAppliedError`, a `HostIdentityChangedError` subclass that is not a `requests.ConnectionError`.

## Rationale

- Trust on first use needs no distribution step, which fits clusters with self-signed certificates.
- Pinning at connect time keeps credentials from being sent to a host whose identity differs from the recorded one.
- A standard OpenSSH file lets administrators reset one entry with a tool they already know.
- Injecting the store keeps tests free of sockets. An `ONTAPCLI` built without a store uses paramiko's `RejectPolicy`, so it connects only to hosts already in the system `known_hosts`.
- A per-file thread lock, an inter-process lock file and atomic replace keep concurrent first connections from losing entries.
- CA validation drops the pin because urllib3 skips hostname matching whenever `assert_fingerprint` is set: a kept pin would validate the chain but never the hostname. A pin would also refuse a certificate legitimately renewed under the same CA.

## Consequences

- The first contact with a host is trusted; the usual trust-on-first-use limitation applies to that moment.
- After a legitimate change (a replaced certificate, a rebuilt cluster) the user resets the entry once. The error message gives the command.
- Writers in other processes take the `<name>.lock` file lock, so concurrent first connections keep every entry. A holder that does not release it within 30 seconds makes the waiting writer fail with `TimeoutError` rather than write unlocked.
- The TLS capture does not go through a proxy, so it needs a direct route to the cluster.
- Code that builds `ONTAPCLI` itself without `trust_store=` now refuses hosts missing from the system `known_hosts`; it passes `trust_store=config.get_trust_store()` to record hosts on first use. Every caller in this package passes a store.
- `.trust/` is ignored by git and is not rebuilt by cache refresh.
- For a cluster with CA validation on, a leaf certificate replaced under the same CA is accepted silently; that is the normal PKI trust model. `verify_ssl = true` trusts the `requests` default bundle (certifi) or `REQUESTS_CA_BUNDLE`, not the operating system store; internal CAs use `ca_bundle`.
- Pinned connections count as verified to urllib3, so the ONTAP client needs no `InsecureRequestWarning` suppression, and netapp_ontap's own process-wide suppression is contained to `HostConnection` construction (#983).
