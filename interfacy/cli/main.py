from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from types import ModuleType
from typing import Any

from interfacy.app import Interfacy
from interfacy.backends.argparse.parser import ArgumentParser
from interfacy.cli.config import apply_config_defaults, get_default_config_paths, load_config
from interfacy.common.console import error, warn
from interfacy.common.terminal import get_terminal_width
from interfacy.declarations.groups import CommandGroup
from interfacy.exceptions import ConfigurationError, InterfacyExit, ParseDiagnostic, UsageError
from interfacy.help import HelpLayout, StandardLayout
from interfacy.help.diagnostics import build_diagnostic_content, diagnostic_output
from interfacy.introspection.targets import resolve_target_with_module
from interfacy.runtime.exit_codes import ExitCode


def _is_supported_entrypoint_target(target: Any) -> bool:
    if isinstance(target, (Interfacy, CommandGroup)):
        return False

    if callable(target) or isinstance(target, type):
        return True

    return type(target).__module__ != "builtins"


def resolve_entrypoint_settings() -> dict[str, Any]:
    """Return config-derived defaults for the CLI entrypoint."""
    return apply_config_defaults(load_config(), {})


def _resolve_help_layout(settings: dict[str, Any]) -> HelpLayout:
    help_layout = settings.get("help_layout") or StandardLayout()
    help_colors = settings.get("help_colors")
    if help_colors is not None:
        help_layout.style = help_colors

    return help_layout


def build_parser(settings: dict[str, Any]) -> ArgumentParser:
    """
    Build the entrypoint ArgumentParser for the Interfacy CLI.

    Args:
        settings (dict[str, Any]): Resolved configuration settings.
    """
    description = "Interfacy is a framework for building CLIs from Python callables."
    epilog = "Use 'interfacy TARGET --help' to display the help text for the target.\n\n"

    parser = ArgumentParser(
        prog="interfacy",
        description=description,
        epilog=epilog,
        help_layout=_resolve_help_layout(settings),
        diagnostic_layout=settings.get("diagnostic_layout"),
        help_flags=settings.get("help_flags") or ("--help",),
        sys_exit_enabled=False,
    )
    parser.add_argument(
        "target",
        nargs="?",
        help=(
            "Python file or module with a function/class/instance symbol "
            "(e.g. main.py:main, pkg.cli:App, pkg.cli:service)."
        ),
    )
    parser.add_argument(
        "ARGS",
        nargs=argparse.REMAINDER,
        help="Arguments passed through to the target command.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"interfacy {version('interfacy')}",
        help="Show version and exit.",
    )
    parser.add_argument(
        "--config-paths",
        action="store_true",
        help="Print config file search paths and exit.",
    )

    if settings.get("tab_completion"):
        try:
            import argcomplete
        except ImportError:
            warn(
                "argcomplete not installed. Tab completion not available."
                " Install with 'pip install argcomplete'"
            )
        else:
            argcomplete.autocomplete(parser)

    return parser


def build_runner_kwargs(settings: dict[str, Any]) -> dict[str, Any]:
    """
    Build keyword arguments for Interfacy based on settings.

    Args:
        settings (dict[str, Any]): Resolved configuration settings.
    """
    kwargs: dict[str, Any] = {}
    help_layout = settings.get("help_layout")
    help_colors = settings.get("help_colors")

    if help_layout is not None:
        kwargs["help_layout"] = help_layout

    if help_colors is not None:
        kwargs["help_colors"] = help_colors

    for key in (
        "diagnostic_layout",
        "flag_strategy",
        "auto_short_flags",
        "abbreviation_gen",
        "abbreviation_max_generated_len",
        "abbreviation_scope",
        "help_option_sort",
        "help_subcommand_sort",
        "print_result",
        "full_error_traceback",
        "tab_completion",
        "allow_args_from_file",
        "include_inherited_methods",
        "include_protected_methods",
        "include_private_methods",
        "include_staticmethods",
        "include_classmethods",
        "method_skips",
        "silent_interrupt",
        "expand_model_params",
        "model_expansion_max_depth",
        "parse_recovery_max_attempts",
        "bool_negative_prefix",
        "help_flags",
        "plugins",
        "backend",
    ):
        value = settings.get(key)
        if value is not None:
            kwargs[key] = value

    return kwargs


def configure_runner_from_module(parser: Interfacy, module: ModuleType) -> None:
    """Apply an optional module-level setup hook to a parser instance."""
    hook = getattr(module, "configure_interfacy", None)
    if hook is None:
        return

    if not callable(hook):
        raise TypeError("configure_interfacy must be callable")

    hook(parser)


def _handle_config_independent_flag(args: Sequence[str]) -> ExitCode | None:
    arg_tuple = tuple(args)
    if arg_tuple == ("--version",):
        print(f"interfacy {version('interfacy')}")
        return ExitCode.SUCCESS

    if arg_tuple == ("--config-paths",):
        for path in get_default_config_paths():
            print(path)

        return ExitCode.SUCCESS

    return None


def _validate_entrypoint_target(target: Any) -> None:
    if _is_supported_entrypoint_target(target):
        return

    raise UsageError(
        "Target must resolve to a function, class, or class instance. "
        "Parser instances, command groups, and other object types are not supported."
    )


def _render_usage_error(parser: ArgumentParser, exc: UsageError) -> None:
    diagnostic = exc.diagnostic or ParseDiagnostic(kind="usage", message=str(exc))
    content = build_diagnostic_content(
        diagnostic,
        program=exc.program or parser.prog,
        help_flags=parser.help_flags if parser.add_help else (),
        usage=exc.usage or parser.format_usage(),
    )
    output = diagnostic_output(
        parser.diagnostic_layout.render(content, terminal_width=get_terminal_width()),
        is_help=bool(content.help_text),
    )
    print(output.text.rstrip(), file=output.stream)


def main(argv: Sequence[str] | None = None) -> ExitCode:
    """
    Run the Interfacy CLI entrypoint.

    Args:
        argv (Sequence[str] | None): Argument list to parse. Defaults to sys.argv.
    """
    raw_args = list(argv) if argv is not None else sys.argv[1:]
    early_result = _handle_config_independent_flag(raw_args)
    if early_result is not None:
        return early_result

    try:
        return _run_target(raw_args)
    except ConfigurationError as e:
        error(f"interfacy: {e}")
        return ExitCode.CONFIGURATION


def _make_working_directory_importable() -> None:
    # A console script starts with its own directory on sys.path, unlike `python -m`.
    working_directory = str(Path.cwd())
    if "" not in sys.path and working_directory not in sys.path:
        sys.path.insert(0, working_directory)


def _run_target(raw_args: list[str]) -> ExitCode:
    _make_working_directory_importable()
    settings = resolve_entrypoint_settings()
    parser = build_parser(settings)
    try:
        args = parser.parse_args(raw_args)
        if args.target is None:
            _render_usage_error(parser, UsageError("TARGET is required"))
            return ExitCode.USAGE

        module, target = resolve_target_with_module(args.target)
        _validate_entrypoint_target(target)

        target_args = list(args.ARGS)
        if target_args[:1] == ["--"]:
            target_args = target_args[1:]

        runner = Interfacy(
            **build_runner_kwargs(settings),
            program_name=f"{parser.prog} {args.target}",
        )
        configure_runner_from_module(runner, module)
    except InterfacyExit as e:
        return ExitCode(e.code)
    except UsageError as e:
        _render_usage_error(parser, e)
        return ExitCode.USAGE
    except (AttributeError, FileNotFoundError, ImportError, OSError, TypeError, ValueError) as e:
        _render_usage_error(parser, UsageError(str(e)))
        return ExitCode.USAGE

    runner.run(target, args=target_args)

    return ExitCode.SUCCESS
