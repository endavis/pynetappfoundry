"""Regression guard: every model directory must have a mapping or a stated reason.

Runs the same audit as ``doit mapping_audit`` over every API with a
``models/<api>/**/model.py`` and ``cache/<api>/**/mapping.py`` layout (#1346).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.doit.audit_models import AUDITED_APIS, audit_api


@pytest.mark.parametrize("api", AUDITED_APIS)
def test_every_model_directory_has_mapping_or_reason(api: str) -> None:
    """A model directory needs a mapping.py or an ``_UNMAPPED_REASON`` in its model.py."""
    audit = audit_api(api)

    assert audit.mapped, f"{api}: no mapped model directories found; is the layout still audited?"
    assert audit.gaps == frozenset(), (
        f"{api}: model directories without a mapping.py or _UNMAPPED_REASON: "
        f"{sorted(audit.gaps)}. Add cache/{api}/<path>/mapping.py or set "
        "_UNMAPPED_REASON in the model.py."
    )


def test_audit_reports_gap_and_intentional_reason(tmp_path: Path) -> None:
    """A model.py with no mapping is a gap unless it names an ``_UNMAPPED_REASON``."""
    models = tmp_path / "models" / "x"
    for name, text in (("gap", "class M: ...\n"), ("ok", '_UNMAPPED_REASON = "container"\n')):
        (models / name).mkdir(parents=True)
        (models / name / "model.py").write_text(text)
    (tmp_path / "cache" / "x").mkdir(parents=True)

    audit = audit_api("x", tmp_path)

    assert audit.gaps == frozenset({"gap"})
    assert audit.intentional == {"ok": "container"}
