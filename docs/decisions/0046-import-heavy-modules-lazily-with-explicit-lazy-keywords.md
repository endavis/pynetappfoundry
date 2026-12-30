---
title: "ADR-0046: Import heavy modules lazily with explicit lazy keywords"
description: Module-level imports used only inside functions are marked with the lazy keyword, with no global lazy mode.
date: 2026-12-30
audience:
  - contributors
tags:
  - adr
---

# ADR-0046: Import heavy modules lazily with explicit lazy keywords

## Status

Accepted

## Decision

Module-level imports in `src/pynetappfoundry/__init__.py` and in `cli/`, `clients/`, `core/`, `db/`, `reports/` and `utils/` use the `lazy` keyword (Python 3.15, PEP 810) when the name is used only inside functions. The keyword is written on each import. The package does not set a global lazy mode, and no code under `src/` calls `sys.set_lazy_imports*`.

These imports stay eager:

- `_perf_patches`. It patches pydantic when it is imported, so it stays the first import in `src/pynetappfoundry/__init__.py`.
- All of `src/pynetappfoundry/cli/commands/__init__.py`, and any package `__init__` import whose bound name equals a submodule name. Importing the submodule sets the package attribute to the module, which replaces the lazy name.
- Click groups and commands passed to `add_command`.
- Names used while the module is imported: decorators, base classes, default arguments, module constants and pydantic field annotations.
- Standard library imports and `_version`.

Generated code, `models/`, `cache/`, `data/`, `query/`, `doctor/`, `compliance/`, `console/` and `units/` are not changed. Function-level imports and `TYPE_CHECKING` blocks are not changed.

Forcing `-X lazy_imports=all` is not supported. It would also make `_perf_patches` lazy.

## Rationale

`nf --help` took a median of 365 ms before the change and 97 ms after, and loaded far fewer modules. An explicit keyword gives the same times as a package-wide filter. A filter set in the CLI entry point would run after `src/pynetappfoundry/__init__.py` had already run, and it would make tests and library use behave differently from `nf`. A global switch would also change the importing application.

## Consequences

- A missing dependency now fails when the name is first used, not at start-up. `nf --help` works without `xlsxwriter`. `nf utils sqlite-to-excel` reports the missing module and exits 1.
- After a bare `import pynetappfoundry`, the attributes `pynetappfoundry.utils` and `pynetappfoundry.models` do not exist until something imports them. Explicit imports are unaffected.
- A test must patch a name where it is used, not where it is defined. If the consumer's lazy name is first used while a patch on the source module is active, the consumer keeps the mock.
- `tests/unit/test_lazy_imports.py` guards the rules above.

## Related Issues

- Issue #1454: start nf faster with lazy imports
- Issue #728: pydantic perf patches

## Related Documentation

- [Coding Standards: Lazy imports](../development/coding-standards.md#lazy-imports)
- [ADR-0023](0023-register-cache-mappings-lazily-from-a-generated-index.md)
