"""Shared click option decorators for flags repeated across commands.

``--cluster``, ``--filter``, ``--all``, ``--format`` and ``--output`` were declared by hand in many
commands. These factories declare each once so names, flags and help text stay
consistent. Each factory returns ``click.option(...)`` directly, so it sits in a
decorator stack exactly where the hand-written option did.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from pathlib import Path
from typing import Any, TypeVar

lazy import click

lazy from pynetappfoundry.cli.output import resolve_output

_FC = TypeVar("_FC", bound="Callable[..., Any] | click.Command")

FILTER_HELP = 'JSON cluster filter, e.g. \'{"bu":"Business","env":"Prod"}\''
FORMAT_HELP = "Output format (default: {default})."
OUTPUT_HELP = "Write JSON or CSV to FILE instead of stdout. The format follows the extension."
ALL_HELP = "Query all cached clusters."
CLUSTER_HELP = "Cluster name. Repeat to select several clusters."
ALL_CONFIGURED_HELP = "Select every configured cluster."
ALLOW_PARTIAL_HELP = (
    "Exit 0 when some clusters or data could not be read. Gaps are still reported on "
    "stderr; a run in which every cluster failed still fails."
)


def filter_option(param_name: str = "filter") -> Callable[[_FC], _FC]:
    """Declare ``--filter/-f``, the JSON cluster filter.

    Args:
        param_name: Name of the parameter passed to the command function.

    Returns:
        A decorator adding the option.
    """
    return click.option("--filter", "-f", param_name, help=FILTER_HELP)


def allow_partial_option(help_text: str = ALLOW_PARTIAL_HELP) -> Callable[[_FC], _FC]:
    """Declare ``--allow-partial``, which accepts a known partial result.

    The command function receives ``allow_partial: bool`` and passes it to
    ``finish_run`` or ``raise_or_accept`` (ADR-0022).

    Args:
        help_text: Help text, for a command that does not work on clusters.

    Returns:
        A decorator adding the flag.
    """
    return click.option("--allow-partial", "allow_partial", is_flag=True, help=help_text)


def all_option(
    param_name: str = "query_all", help_text: str = ALL_HELP, *, short_flag: bool = False
) -> Callable[[_FC], _FC]:
    """Declare the ``--all`` flag, optionally with the ``-a`` short form.

    Args:
        param_name: Name of the parameter passed to the command function.
        help_text: Help text shown in ``--help``.
        short_flag: Also declare ``-a``.

    Returns:
        A decorator adding the option.
    """
    names = ["--all", "-a", param_name] if short_flag else ["--all", param_name]
    return click.option(*names, is_flag=True, help=help_text)


def cluster_option(param_name: str = "cluster_names") -> Callable[[_FC], _FC]:
    """Declare the repeatable ``--cluster/-C``, the cluster name.

    Args:
        param_name: Name of the parameter passed to the command function.

    Returns:
        A decorator adding the option.
    """
    return click.option("--cluster", "-C", param_name, multiple=True, help=CLUSTER_HELP)


def cluster_selector(all_help: str = ALL_CONFIGURED_HELP) -> Callable[[_FC], _FC]:
    """Declare the cluster selector: ``--cluster/-C``, ``--filter/-f`` and ``--all/-a``.

    Exactly one of the three must be given; see
    ``pynetappfoundry.cli.cluster_selection.ClusterSelection``. The parameters
    are ``cluster_names``, ``filter_str`` and ``select_all``.

    Args:
        all_help: Help text for ``--all``.

    Returns:
        A decorator adding the three options.
    """

    def decorator(func: _FC) -> _FC:
        # Applied bottom-up, so --help lists --cluster, --filter, then --all.
        func = all_option("select_all", all_help, short_flag=True)(func)
        func = filter_option("filter_str")(func)
        func = cluster_option()(func)
        return func

    return decorator


def output_options(*formats: str, default: str = "table") -> Callable[[_FC], _FC]:
    """Declare ``--format`` and ``--output`` and pass the command an ``output`` argument.

    The decorated command receives ``output: OutputSpec``. Place it below
    ``@click.command()`` and above ``@with_config``/``@click.pass_context``, so a
    bad ``--output`` exits 2 before the config loads and stderr routing is on
    before any error is raised. See ``pynetappfoundry.cli.output``.

    Args:
        *formats: The formats the command supports, such as ``"table", "json"``.
        default: The format used when neither option is given.

    Returns:
        A decorator adding the two options.
    """

    def decorator(func: _FC) -> _FC:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            spec = resolve_output(
                kwargs.pop("output_format", None),
                kwargs.pop("output_path", None),
                formats=formats,
                default=default,
            )
            return func(*args, output=spec, **kwargs)

        # Applied bottom-up, so --help lists --format, then --output.
        wrapped: Any = click.option(
            "--output",
            "output_path",
            type=click.Path(dir_okay=False, path_type=Path),
            metavar="FILE",
            help=OUTPUT_HELP,
        )(wrapper)
        wrapped = click.option(
            "--format",
            "output_format",
            type=click.Choice(list(formats)),
            default=None,
            help=FORMAT_HELP.format(default=default),
        )(wrapped)
        return wrapped  # type: ignore[no-any-return]

    return decorator
