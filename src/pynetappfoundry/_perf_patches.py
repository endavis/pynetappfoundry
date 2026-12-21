"""Runtime monkey-patches that compensate for known third-party performance gaps.

Each patch in this module:

1. Targets a specific, profiled hot path.
2. Wraps a deterministic function with a memoizing decorator (or equivalent).
3. Is reversible by deleting the corresponding block once the upstream
   library ships an equivalent fix.
4. Is guarded: when the private internal it touches is missing, the patch is
   skipped (slower, still correct) and the reason is kept in
   ``inactive_reason`` for ``nf doctor``.

This module must be imported **before** any project model is constructed —
``pynetappfoundry/__init__.py`` does that on its first line, and Python
guarantees ``__init__.py`` runs before any submodule import, so importing
any ``pynetappfoundry.*`` module also applies the patches first.

Each patch is idempotent: re-application returns the same wrapped callable.
"""

from __future__ import annotations

import functools
import importlib
import logging
from typing import Any

logger = logging.getLogger(__name__)

#: Why the pydantic patch did not apply, or None when it is active. ``nf doctor``
#: reports it. It is logged at debug level only, so a missing internal never
#: adds a line to every command's stderr.
inactive_reason: str | None = None


def _patch_pydantic_takes_validated_data_argument() -> str | None:
    """Memoize ``pydantic._internal._fields.takes_validated_data_argument``.

    The function asks "does this default_factory callable take a
    ``validated_data`` argument?" via ``inspect.signature``. It is called
    once per ``default_factory`` field per model instance during
    ``model_post_init``. For a model with many default_factory fields
    (e.g., ``OntapVolume`` has ~155 such fields), a batch deserialization
    of 500 instances triggers ~123k ``inspect.signature`` calls and burns
    ~16 of 17.6 seconds total wall time (see issue #728 cProfile data).

    The answer is fully determined by the factory callable identity, so a
    plain ``functools.cache`` wrapper is sound: the cached "yes/no"
    result remains correct as long as the factory function doesn't get
    redefined in place — and Pydantic's own model machinery already
    treats factory identity as a key.

    Speedup measured on a 500-volume cache load: ~17,600 ms -> ~650 ms
    per call (~17-25x faster); cache hit rate 99.7%.

    Remove this patch when Pydantic ships a memoized version of the
    function upstream (track via issue #728's linked upstream issue).

    The module is a private Pydantic internal, so every step is guarded: when
    the module, the function or the assignment is unavailable the patch is
    skipped and Pydantic runs unpatched.

    Returns:
        None when the patch is active, else the reason it was skipped.
    """
    try:
        fields: Any = importlib.import_module("pydantic._internal._fields")
    except Exception as exc:  # ImportError, or whatever a changed internal raises
        return f"pydantic._internal._fields cannot be imported ({type(exc).__name__}: {exc})"
    fn = getattr(fields, "takes_validated_data_argument", None)
    if not callable(fn):
        return "pydantic._internal._fields.takes_validated_data_argument is missing"
    if isinstance(fn, functools._lru_cache_wrapper):  # already patched
        return None
    try:
        fields.takes_validated_data_argument = functools.cache(fn)
    except Exception as exc:
        return f"takes_validated_data_argument cannot be wrapped ({type(exc).__name__}: {exc})"
    return None


def _apply() -> None:
    """Run every patch and record why one did not apply."""
    global inactive_reason
    inactive_reason = _patch_pydantic_takes_validated_data_argument()
    if inactive_reason is not None:
        logger.debug("pydantic perf patch inactive, running unpatched: %s", inactive_reason)


_apply()
