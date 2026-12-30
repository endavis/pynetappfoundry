---
title: Installation Guide
description: How to install and set up your project
audience:
  - users
  - contributors
tags:
  - getting-started
  - setup
---

# Installation Guide

> **Setting up from the template?** See the [New Project Setup](../template/new-project.md) guide instead.

## Requirements

- Python 3.15 or higher
- pip or uv

Python 3.13 and 3.14 users: 0.4.0 is the last release that supports them (`pip install "pynetappfoundry==0.4.0"`). Later releases need Python 3.15. `uv` can install it for you (`uv python install 3.15`).

## Install from PyPI

### Using pip

```bash
pip install pynetappfoundry
```

### Using uv (recommended)

```bash
uv pip install pynetappfoundry
```

## Install from Source

### Clone the Repository

```bash
git clone https://github.com/endavis/pynetappfoundry.git
cd pynetappfoundry
```

### Install in Development Mode

```bash
# Using uv (recommended)
uv venv
source .venv/bin/activate
uv pip install -e ".[dev]"

# Using pip
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Optional Dependencies

### Security Auditing

Install security audit tools:

```bash
uv pip install -e ".[security]"
```

This adds:
- `pip-audit` - Security vulnerability scanner
- `bandit` - Security issue detector in Python code

### All Optional Dependencies

```bash
uv pip install -e ".[dev,security]"
```

## Verify Installation

Check that the package is installed correctly:

```python
import pynetappfoundry
print(pynetappfoundry.__version__)
```

Or from the command line:

```bash
nf --version
```

## Upgrading

### From PyPI

```bash
pip install --upgrade pynetappfoundry
```

### From Source

```bash
cd pynetappfoundry
git pull
uv pip install -e ".[dev]"
```

## Uninstallation

```bash
pip uninstall pynetappfoundry
```

## Troubleshooting

### Python Version Issues

Ensure you're using Python 3.15 or higher (on 3.13 or 3.14, install 0.4.0, the last release that supports them, or let `uv` fetch 3.15 with `uv python install 3.15`):

```bash
python --version
```

If you have multiple Python versions:

```bash
python3.15 -m pip install pynetappfoundry
```

### Virtual Environment Issues

If you encounter issues, try creating a fresh virtual environment:

```bash
rm -rf .venv
uv venv
source .venv/bin/activate
uv pip install pynetappfoundry
```

### Permission Errors

If you get permission errors, use a virtual environment instead of installing globally:

```bash
uv venv
source .venv/bin/activate
uv pip install pynetappfoundry
```

## Next Steps

- Follow the [Configuration Guide](configuration.md) to set up your config directory and each API
- Read the [Usage Guide](../usage/basics.md) to learn how to use the package
- Check the [API Reference](../reference/api.md) for detailed documentation
- See [API Examples](../examples/api.md) for usage examples
