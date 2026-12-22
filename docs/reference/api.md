---
title: API Reference
description: Python API documentation
audience:
  - users
  - contributors
tags:
  - reference
  - api
---

# API Reference

Python API documentation for pynetappfoundry.

## Core Classes

### Config

Configuration management for cluster connections.

::: pynetappfoundry.core.config.Config
    options:
      show_root_heading: true
      show_source: false
      inherited_members: true

### setup_logger

Logging configuration.

::: pynetappfoundry.core.logging.setup_logger
    options:
      show_root_heading: true
      show_source: false

## ONTAP Clients

### ONTAPAPIClient

REST API client for ONTAP clusters.

::: pynetappfoundry.clients.ontap.api.ONTAPAPIClient
    options:
      show_root_heading: true
      show_source: false

### SpiClient

Client for node files served under `/spi`. The URL layout, auth and listing format come from ONTAP documentation and are not yet verified against a live cluster.

::: pynetappfoundry.clients.ontap.spi.SpiClient
    options:
      show_root_heading: true
      show_source: false

### ONTAPCLI

SSH CLI client for ONTAP clusters.

::: pynetappfoundry.clients.ontap.cli.ONTAPCLI
    options:
      show_root_heading: true
      show_source: false

### CLICommandError

Exception raised when CLI commands fail.

::: pynetappfoundry.clients.ontap.cli.CLICommandError
    options:
      show_root_heading: true
      show_source: false

## Console Clients

### ConsoleAgentClient

Client for one Console agent's `/occm/api`. See [Console Agent](../usage/console-agent.md). `ConsoleAgentClient.ops` and
`ConsoleAPIClient.ops` hold the generated operations (`ConsoleAgentOps`,
`ConsoleTenancyOps`).

::: pynetappfoundry.clients.console.agent.ConsoleAgentClient
    options:
      show_root_heading: true
      show_source: false

## Database Classes

### MetricDB

Database for storing cluster metrics.

::: pynetappfoundry.db.metrics.MetricDB
    options:
      show_root_heading: true
      show_source: false

### EmsEventsDB

Database for storing EMS events.

::: pynetappfoundry.db.ems.EmsEventsDB
    options:
      show_root_heading: true
      show_source: false

### AzEventsDB

Database for storing Azure events.

::: pynetappfoundry.db.azevents.AzEventsDB
    options:
      show_root_heading: true
      show_source: false

## Utility Classes

### APIWrapper

Generic OpenAPI wrapper for REST APIs.

::: pynetappfoundry.clients.openapi.APIWrapper
    options:
      show_root_heading: true
      show_source: false

### DIIAPIClient

DII API client.

::: pynetappfoundry.clients.dii.api.DIIAPIClient
    options:
      show_root_heading: true
      show_source: false

### AIQUMAPIClient

AIQUM API client.

::: pynetappfoundry.clients.aiqum.api.AIQUMAPIClient
    options:
      show_root_heading: true
      show_source: false

## Module Structure

```
pynetappfoundry/
├── __init__.py          # Package exports
├── _version.py          # Version (generated)
├── cli.py               # Click CLI entry point
├── core/
│   ├── config.py        # Config facade, search and relaxation
│   ├── config_errors.py # ConfigurationError
│   ├── config_loader.py # File loading and merging (ConfigLoaderMixin)
│   ├── config_resolve.py # Settings, scope and credential lookups (ConfigResolveMixin)
│   └── logging.py       # Logging setup
├── clients/
│   ├── openapi.py       # Generic API wrapper
│   ├── ontap/
│   │   ├── api.py       # REST API client
│   │   └── cli.py       # SSH CLI client
│   ├── console/
│   │   ├── api.py       # Console SaaS API client
│   │   ├── agent.py     # Console agent (occm) client
│   │   └── auth.py      # OAuth client-credentials token provider
│   ├── aiqum/
│   │   └── api.py       # AIQUM API client
│   └── dii/
│       └── api.py       # DII API client
└── db/
    ├── metrics.py       # Metrics database
    ├── ems.py           # EMS events database
    └── azevents.py      # Azure events database
```
