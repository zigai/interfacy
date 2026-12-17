from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from interfacy.common.terminal import get_terminal_width
from interfacy.core.help import command_for_path, render_help
from interfacy.core.plugins import PluginManager
from interfacy.core.recovery import subcommands_at_path
from interfacy.declarations.settings import BackendName
from interfacy.exceptions import ParseDiagnostic, UsageError
from interfacy.help.content import HelpRenderer
from interfacy.help.diagnostics import (
    DiagnosticLayout,
    DiagnosticOutput,
    build_diagnostic_content,
    diagnostic_output,
)
from interfacy.help.layouts import HelpLayout
from interfacy.help.renderer import SchemaHelpRenderer
from interfacy.plugins import DiagnosticHookContext, SchemaDescriptor
from interfacy.schema.nodes import ArgumentKind, Command, ParserSchema, find_command


def render_diagnostic(
    failure: UsageError,
    schema: ParserSchema,
    *,
    backend: BackendName,
    metadata: Mapping[str, Any],
    plugin_manager: PluginManager,
    layout: DiagnosticLayout,
    help_layout: HelpLayout,
    help_renderer: HelpRenderer | None,
    program_name: str | None,
) -> DiagnosticOutput:
    diagnostic = failure.diagnostic or ParseDiagnostic(kind="usage", message=str(failure))
    commands = subcommands_at_path(schema, diagnostic.command_path)
    if diagnostic.kind == "unknown_command":
        diagnostic = replace(
            diagnostic,
            choices=tuple(
                name
                for command in commands.values()
                for name in (command.cli_name, *command.aliases)
            ),
        )
    elif diagnostic.kind == "unknown_option":
        diagnostic = replace(diagnostic, choices=option_flags(schema, diagnostic.command_path))

    program = failure.program or program_name or Path(sys.argv[0]).name
    width = get_terminal_width()
    context = DiagnosticHookContext(
        backend=backend,
        metadata=metadata,
        program=program,
        terminal_width=width,
        diagnostic=diagnostic,
        schema=SchemaDescriptor.from_schema(schema),
    )

    if diagnostic.kind == "missing_subcommand":
        usage = render_help(
            schema,
            diagnostic.command_path,
            width,
            backend=backend,
            metadata=metadata,
            plugin_manager=plugin_manager,
            help_layout=help_layout,
            help_renderer=help_renderer,
            program=program,
        )
    else:
        usage = SchemaHelpRenderer(
            help_layout, terminal_width=width, help_flags=schema.help_flags
        ).render_usage(
            schema,
            program,
            command=command_for_path(schema, diagnostic.command_path),
            stream=sys.stderr,
            concise=True,
        )
    content = build_diagnostic_content(
        diagnostic,
        program=program,
        help_flags=schema.help_flags,
        usage=usage,
    )
    if diagnostic.kind == "unknown_command" and not content.suggestions:
        content = replace(content, choices=tuple(command.cli_name for command in commands.values()))
    transformed = plugin_manager.transform_diagnostic(context, content)
    result = plugin_manager.render_diagnostic(context, transformed)
    if result is not None:
        return diagnostic_output(result.text)

    return diagnostic_output(
        layout.render(transformed, terminal_width=width), is_help=bool(transformed.help_text)
    )


def _argument_option_tokens(argument: Any) -> list[str]:
    if argument.kind is not ArgumentKind.OPTION:
        return []

    tokens = list(argument.flags)
    if argument.boolean_behavior is not None:
        tokens.extend(argument.boolean_behavior.positive_flags)
        tokens.extend(argument.boolean_behavior.negative_flags)

    return tokens


def option_flags(schema: ParserSchema, command_path: tuple[str, ...]) -> tuple[str, ...]:
    flags = [*schema.help_flags]
    flags.extend(flag for action in schema.executable_flags for flag in action.flags)
    for argument in schema.global_options:
        flags.extend(_argument_option_tokens(argument))

    chain: list[Command] = []
    commands = schema.commands
    if len(commands) == 1 and not schema.is_multi_command:
        command = next(iter(commands.values()))
        if command.command_type != "group":
            chain.append(command)
            commands = command.subcommands or {}

    for segment in command_path:
        command = find_command(commands, segment)
        if command is None:
            break

        chain.append(command)
        commands = command.subcommands or {}

    for command in chain:
        for argument in (*command.initializer, *command.arguments):
            flags.extend(_argument_option_tokens(argument))

        flags.extend(flag for action in command.executable_flags for flag in action.flags)

    return tuple(dict.fromkeys(flags))


__all__ = ["option_flags", "render_diagnostic"]
