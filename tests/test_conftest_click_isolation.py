"""The autouse fixture in conftest hides an ambient click context from tests (#1272)."""

import click

from tests.conftest import _isolated_click_stack


def test_ambient_context_hidden_then_restored() -> None:
    ambient = click.Context(click.Command("ambient"))
    with ambient:
        gen = _isolated_click_stack()
        next(gen)
        assert click.get_current_context(silent=True) is None
        with click.Context(click.Command("inner")):
            pass
        assert click.get_current_context(silent=True) is None
        gen.close()
        assert click.get_current_context(silent=True) is ambient


def test_isolation_writes_do_not_reach_ambient_meta() -> None:
    ambient = click.Context(click.Command("ambient"))
    with ambient:
        gen = _isolated_click_stack()
        next(gen)
        # What resolve_output does: write to the current context, if any.
        with click.Context(click.Command("inner")) as inner:
            assert click.get_current_context(silent=True) is inner
            inner.meta["flag"] = True
        gen.close()
    assert "flag" not in ambient.meta


def test_autouse_fixture_active_in_this_test() -> None:
    assert click.get_current_context(silent=True) is None
