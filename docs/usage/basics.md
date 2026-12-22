---
title: Basic Usage
description: Getting started with pynetappfoundry
audience:
  - users
tags:
  - usage
  - tutorial
---

# Basic Usage

This guide covers the basic usage patterns for pynetappfoundry.

## Configuration

pynetappfoundry uses TOML files for configuration. By default, it looks for a `config/` directory relative to your current working directory.

### Configuration Structure

```
config/
├── settings.toml        # Global settings and searchable keys
├── users.toml           # Credentials for clusters and services
├── .trust/              # Recorded SSH host keys and TLS fingerprints (created on first use)
├── environments/        # Data files for clusters, connectors, etc.
│   ├── prod.toml
│   └── dev.toml
└── apis/                # API specifications
    ├── ontap/
    │   └── all.json     # ONTAP OpenAPI spec
    └── dii/
        └── all.json     # Data Infrastructure Insights spec
```

### Settings File (settings.toml)

Defines searchable keys and global settings:

```toml
[clusters]
searchable_keys = ["div", "bu", "cloud", "app", "env", "subapp", "region"]

[SMTP]
server = "smtp.example.com"
port = 25

[licensing]
mailfrom = "netapp-licensing@example.com"
mailto = "netapp-team@example.com"
```

### Users File (users.toml)

Stores credentials for different resource types:

```toml
[clusters]
user = "admin"
enc = "SOPS[...]"  # or the plain password
```

### Data Files

Data files define clusters, connectors, and other resources. They must include `[settings] type = "data"`:

```toml
[settings]
type = "data"

[clusters.CLUSTER-PROD-01]
ip = "192.168.1.173"
div = "ITS"
bu = "LAR"
app = "Storage"
env = "Prod"
tags = ["active", "nfs"]
region = "USCU"

[clusters.CLUSTER-DEV-01]
ip = "192.168.2.173"
div = "ITS"
bu = "LAR"
app = "Storage"
env = "Dev"
tags = ["active"]
```

## Command Line Interface

The `nf` command provides access to all CLI functionality.

### Global Options

```bash
nf --help                    # Show help
nf --version                 # Show version
nf --config-dir PATH         # Custom config directory
nf --output-dir PATH         # Custom output directory
nf --debug                   # Enable debug logging
```

Debug logging masks the `Authorization` and `X-CloudInsights-ApiKey` header values. It logs response bodies for GET only; other methods log a byte count. Request-body and response validation errors name the field path, not its value.

### Available Commands

```bash
nf cache                     # Cluster metadata cache management
nf licenses                  # License management
nf reports                   # Report generation
nf events                    # Event management
nf metrics                   # Metrics collection
nf utils                     # Utility commands
```

## Python API

### Loading Configuration

```python
from pynetappfoundry import Config

# Load from default config/ directory
config = Config()

# Load from custom directory
config = Config(config_dir="/path/to/config")

# With output directory
config = Config(
    config_dir="config",
    output_dir="output",
    script_name="my_script"
)
```

### Searching for Clusters

The Config class supports flexible searching:

```python
# Get all clusters
all_clusters = config.search("clusters", {})

# Search by environment
prod_clusters = config.search("clusters", {"env": "Prod"})

# Search with multiple criteria
specific = config.search("clusters", {
    "bu": "Engineering",
    "env": "Prod"
})

# Use OR operator
dev_or_test = config.search("clusters", {
    "env": "Dev || Test"
})

# Use AND operator for list fields
active_nfs = config.search("clusters", {
    "tags": "active && nfs"
})
```

### Using the ONTAP API Client

```python
from pynetappfoundry import Config, ONTAPAPIClient

config = Config()

# Get cluster info from config
clusters = config.search("clusters", {"name": "CLUSTER-PROD-01"})
cluster = list(clusters.values())[0]

# Create API client (requires cluster object with 'name' and 'ip')
class ClusterInfo:
    def __init__(self, data):
        self.name = data["name"]
        self.ip = data["ip"]

client = ONTAPAPIClient(ClusterInfo(cluster), config)

# Call API endpoints
result = client.call_endpoint("/storage/volumes", "GET")
```

### CLI Client for SSH Access

```python
from pynetappfoundry import Config, ONTAPCLI

config = Config()

user, password = config.get_user("clusters", "CLUSTER-PROD-01")
cli = ONTAPCLI(
    name="CLUSTER-PROD-01",
    host_or_ip=config.data["clusters"]["CLUSTER-PROD-01"]["ip"],
    username=user,
    password=password,
    trust_store=config.get_trust_store(),  # pin the SSH host key on first use
)

# Without a trust store only hosts already in known_hosts are accepted over SSH, and
# run_command_python_api refuses to run unless tls_verify=True (or a CA bundle path) is
# given. SSH agent and ~/.ssh keys are not offered unless allow_agent / look_for_keys is set.

# Run CLI commands
output = cli.run_command("volume show")
```

### Metrics Database

```python
from pynetappfoundry import Config, MetricDB

config = Config(script_name="metrics_collector")

# Initialize metrics database
db = MetricDB(config)

# Create table and store metrics
db.create_table("cluster_metrics")
db.upsert_data("cluster_metrics", {
    "timestamp": "2024-03-15T10:00:00",
    "read_ops": 100.0,
    "write_ops": 50.0,
    "read_latency": 1.5,
    "write_latency": 2.0,
    "read_throughput": 1000.0,
    "write_throughput": 500.0,
})
```

## Common Workflows

### Cluster Metadata Caching

The cache stores ONTAP cluster metadata that doesn't change frequently (instance IDs, node serials, ONTAP versions, etc.). This reduces API calls and enables quick lookups. Step by step: [Fill the cache and query it](../how-to/fill-and-query-cache.md).

```bash
# Populate the cache for all clusters
nf cache cluster refresh --all

# Check cache status
nf cache cluster status

# View cached data for a cluster
nf cache cluster show cluster1

# View the cache schema to see available fields
nf cache schema --flat

# Query specific fields (useful for scripting)
nf data query -C cluster1 cloud.provider cloud.region
nf data query -C cluster1 cluster.version.full --raw

# Query all clusters at once
nf data query --all cloud.instance_type

# Query with filtering
nf data query -f '{"env":"Prod"}' cluster.version.full

# Bypass cache and fetch live data
nf data query -C cluster1 cloud.provider --live
```

### License Reporting

Step by step: [Find expiring licenses and export them to CSV](../how-to/check-licenses.md).

```bash
# Get license information for all clusters
nf licenses get --all

# Export licenses to CSV
nf licenses get --all --output licenses.csv
```

### Reports

```bash
# Generate space usage report for a specific cluster
nf reports space-usage -f '{"name":"CLUSTER-PROD-01"}'
```

### Event Monitoring

Step by step: [Check recent events by severity](../how-to/check-events.md).

```bash
# Get 100 events (oldest first, the default sort is time ascending)
nf events get --all -l 100

# Get the 100 most recent events
nf events get --all --sort -time -l 100

# Get events by severity
nf events get --all -s error
```

## Host identity (SSH host keys and TLS certificates)

The ONTAP SSH and REST clients trust a host on first use and pin its identity from then on. The first connection records the host's SSH host key or TLS certificate fingerprint. Every later connection must present the same identity, and a different one is refused before credentials are sent.

- **Where the records live:** `<config_dir>/.trust/known_hosts` holds SSH host keys in OpenSSH format. `<config_dir>/.trust/tls_fingerprints.json` holds SHA-256 certificate fingerprints keyed `host:port`. The directory is created on the first recorded identity, with mode `0700` (files `0600`). Unlike `.cache/`, it is not rebuilt, so keep it out of version control (the repository ignores it).
- **System `known_hosts`:** SSH host keys in your system `known_hosts` are honoured as well.
- **Scope:** ONTAP and AIQUM. DII and OCCM clients are unchanged. `AIQUMAPIClient` pins TLS fingerprints the same way, and can opt into CA validation too (see [CA validation](#ca-validation-optional)).
- **Without a trust store:** `ONTAPCLI` built without `trust_store=` connects only to hosts already in the system `~/.ssh/known_hosts` and refuses any other host. Pass `trust_store=config.get_trust_store()` to record hosts on first use.
- **Concurrent processes:** writes take a `<name>.lock` file beside the record (for example `known_hosts.lock`), re-read the file and add only their own entry, so processes recording hosts at the same time lose nothing. A lock held for over 30 seconds raises `TimeoutError`.
- **Pin check:** after an unverified https request the client confirms the pinned fingerprint was applied to the connection. If it was not (for example an unsupported `requests` version), the request is refused with `PinNotAppliedError`, a `HostIdentityChangedError` subclass whose message says the pin was not applied rather than that the certificate changed.
- **TLS capture:** the first fingerprint is read with one direct, unauthenticated handshake that does not use `HTTPS_PROXY`.

A changed identity raises `HostIdentityChangedError`, naming the host, the record file and the reset command. After you have confirmed the change is expected (for example a replaced certificate), reset the entry:

```bash
# SSH host key
ssh-keygen -R CLUSTER-IP -f config/.trust/known_hosts

# TLS fingerprint: remove the "host:port" entry from config/.trust/tls_fingerprints.json
```

The next connection records the new identity.

### CA validation (optional)

For clusters whose certificate is issued by a CA, the ONTAP REST client can validate the certificate chain and hostname instead of pinning a fingerprint. It is off by default, and a config with neither setting behaves exactly as before.

```toml
# config/environments/clusters.toml, per cluster
[clusters.CLUSTER-PROD-01]
ca_bundle = "certs/internal-ca.pem"   # validate against this CA bundle
# verify_ssl = true                   # or validate against the default CA bundle

# config/apis/ontap/ontapapi.toml, default for every cluster
[general]
# verify_ssl = true
# ca_bundle = "certs/internal-ca.pem"
```

- **Precedence**, first match wins: the cluster's `ca_bundle`, the cluster's `verify_ssl`, the global `ca_bundle`, the global `verify_ssl`, then off. A cluster `verify_ssl = false` therefore turns off a global `ca_bundle`. Setting `ca_bundle` together with `verify_ssl = false` at the same level is an error.
- **Paths:** a relative `ca_bundle` resolves against the config directory, and `~` is expanded. The path must be a readable file; a bad path raises `ConfigurationError` naming the cluster and key when the client is built, not when the config loads.
- **Trust source:** `verify_ssl = true` uses the default CA bundle of `requests` (certifi) or the one named by `REQUESTS_CA_BUNDLE` / `CURL_CA_BUNDLE`, not the operating system trust store. For an internal CA, set `ca_bundle`.
- **No fingerprint pin:** with validation on, the certificate fingerprint is neither pinned nor recorded in `<config_dir>/.trust/tls_fingerprints.json`. urllib3 skips the hostname check whenever a fingerprint is asserted, so keeping the pin would validate the chain but never the hostname. A certificate renewed under the same CA is accepted without a reset. SSH host keys are unaffected.
- **Clusters addressed by IP:** the certificate needs an IP address entry in its subject alternative names, because the hostname check matches the address you connect to.
- **AIQUM:** `AIQUMAPIClient` takes the same `verify_ssl` / `ca_bundle` keys, on an `[aiqums.NAME]` entry and in `aiqumapi.toml` `[general]`, with the same precedence and rules. The ONTAP and AIQUM settings are independent. See [AIQUM API](aiqum-api.md#tls).
- **Python API:** `ONTAPAPIClient` applies the settings itself. `ONTAPCLI.run_command_python_api` does not read the config, so pass `tls_verify=config.get_tls_verify(name)` when you build it.

See [ADR-0025](../decisions/0025-pin-ontap-ssh-host-keys-and-tls-certificate-fingerprints-on-first-use.md) for the design.

## Error Handling

The library uses `ConfigurationError` for configuration-related errors:

```python
from pynetappfoundry import Config, ConfigurationError

config = Config()

try:
    user, password = config.get_user("clusters", "unknown-cluster")
except ConfigurationError as e:
    print(f"Configuration error: {e}")
```

## Next Steps

- [CLI Reference](../reference/cli.md) - Complete CLI documentation
- [API Reference](../reference/api.md) - Python API documentation
- [API Examples](../examples/api.md) - More usage examples
