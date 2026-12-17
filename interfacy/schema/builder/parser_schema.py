from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from typing import Any

from objinspect import Class, Function, Method

from interfacy.declarations.groups import CommandGroup
from interfacy.declarations.options import DEFAULT_COMMAND_OPTIONS, CommandOptions
from interfacy.exceptions import ConfigurationError, InvalidCommandError
from interfacy.introspection.annotations import resolve_objinspect_annotations
from interfacy.schema.builder.arguments import ArgumentBuilder
from interfacy.schema.builder.classes import ClassCommandBuilder
from interfacy.schema.builder.commands import CommandBuilder
from interfacy.schema.builder.context import EffectiveCommandSettings, SchemaBuildContext
from interfacy.schema.builder.groups import GroupBuilder
from interfacy.schema.builder.settings import (
    finalize_command_settings,
    registered_command_options,
    resolve_effective_command_settings,
)
from interfacy.schema.nodes import Command, ParserSchema
from interfacy.schema.validation import (
    validate_parser_schema,
    validate_schema_executable_flags,
    validate_schema_global_options,
)


@dataclass
class ParserSchemaBuilder:
    """
    Build semantic parser schemas from an explicit neutral context.

    Attributes:
        context (SchemaBuildContext): Source and policy snapshot for the build.
        arguments (ArgumentBuilder): Converts parameters into arguments.
        commands (CommandBuilder): Converts functions and methods into commands.
        classes (ClassCommandBuilder): Converts classes and instances into commands.
        groups (GroupBuilder): Converts command groups into command trees.
    """

    context: SchemaBuildContext
    arguments: ArgumentBuilder = field(init=False)
    commands: CommandBuilder = field(init=False)
    classes: ClassCommandBuilder = field(init=False)
    groups: GroupBuilder = field(init=False)

    def __post_init__(self) -> None:
        self.arguments = ArgumentBuilder(self.context)
        self.commands = CommandBuilder(self.context, self.arguments)
        self.classes = ClassCommandBuilder(self.context, self.arguments, self.commands)
        self.groups = GroupBuilder(self.context, self.arguments, self.commands, self.classes)

    def build_unfinalized(self, selected: Collection[str] | None = None) -> ParserSchema:
        """
        Build raw semantic schema data without plugins or finalization.

        Only commands named in ``selected`` (all when ``None``) are built; the others, and
        commands that are not imported yet, become ``"deferred"`` entries that only carry
        their names, description, and help group.
        """
        commands: dict[str, Command] = {}
        for canonical_name, command in self.context.commands.items():
            if command.deferred is not None or (
                selected is not None and canonical_name not in selected
            ):
                commands[canonical_name] = _deferred_entry(command)
            else:
                commands[canonical_name] = self._rebuild_registered_command(command)

        self._validate_default_pipe_targets(commands)

        return ParserSchema(
            raw_description=self.context.description,
            raw_epilog=self.context.epilog,
            commands=commands,
            command_key=self.context.command_key,
            allow_args_from_file=self.context.allow_args_from_file,
            pipe_targets=self.context.pipe_targets_default,
            metadata=dict(self.context.metadata),
            executable_flags=list(self.context.executable_flags),
            help_option_sort_effective=list(self.context.help_option_sort_effective),
            help_subcommand_sort_effective=list(self.context.help_subcommand_sort_effective),
            help_flags=self.context.help_flags,
        )

    def build(self) -> ParserSchema:
        """Build and finalize a schema when no transform phase is required."""
        return self.finalize(self.build_unfinalized())

    def finalize(self, schema: ParserSchema) -> ParserSchema:
        """
        Finalize and validate a transformed semantic schema.

        Args:
            schema (ParserSchema): Schema returned by the transform phase.
        """
        validate_parser_schema(schema)
        root_option_rules = list(
            schema.help_option_sort_effective or self.context.help_option_sort_effective
        )
        root_subcommand_rules = list(
            schema.help_subcommand_sort_effective or self.context.help_subcommand_sort_effective
        )
        for command in schema.commands.values():
            finalize_command_settings(
                command,
                parent_option_rules=root_option_rules,
                parent_subcommand_rules=root_subcommand_rules,
            )

        validate_schema_executable_flags(schema, help_flags=self.context.help_flags)
        validate_schema_global_options(schema, help_flags=self.context.help_flags)

        return schema

    def _validate_default_pipe_targets(self, commands: dict[str, Command]) -> None:
        default = self.context.pipe_targets_default
        if default is None:
            return

        built = [command for command in commands.values() if command.command_type != "deferred"]
        missing = set(default.targets) - _argument_parameter_names(built)
        for canonical_name, registered in self.context.commands.items():
            if not missing:
                return
            if commands[canonical_name].command_type != "deferred":
                continue
            if registered.deferred is not None:
                # A command that is not imported yet may take the remaining targets.
                return

            names = _parameter_names(registered.obj)
            if names is None:
                names = _argument_parameter_names([self._rebuild_registered_command(registered)])

            missing -= names

        for target in default.targets:
            if target in missing:
                raise ConfigurationError(
                    f"Pipe target references unknown parameter '{target}'; "
                    "no registered command has it"
                )

    def build_command_spec_for(
        self,
        obj: Class | Function | Method,
        *,
        canonical_name: str,
        description: str | None = None,
        aliases: tuple[str, ...] = (),
        parent_settings: EffectiveCommandSettings | None = None,
        options: CommandOptions = DEFAULT_COMMAND_OPTIONS,
    ) -> Command:
        """
        Build a Command schema for a callable or class.

        Args:
            obj (Class | Function | Method): Inspected target to convert.
            canonical_name (str): Canonical command name.
            description (str | None): Optional description override.
            aliases (tuple[str, ...]): Alternate command names.
            parent_settings (EffectiveCommandSettings | None): Parent effective settings.
            options (CommandOptions): Per-command registration options.
        """
        settings = resolve_effective_command_settings(self.context, parent_settings, options)
        resolve_objinspect_annotations(obj)
        kwargs: dict[str, Any] = {
            "canonical_name": canonical_name,
            "description": description,
            "aliases": aliases,
            "settings": settings,
            "options": options,
        }
        if isinstance(obj, Method):
            return self.commands.method_command(obj, **kwargs)
        if isinstance(obj, Function):
            return self.commands.function_command(obj, **kwargs)
        if isinstance(obj, Class):
            return self.classes.class_command(obj, **kwargs)

        raise InvalidCommandError(obj)

    def build_from_group(
        self,
        group: CommandGroup,
        parent_path: tuple[str, ...] = (),
        canonical_name: str | None = None,
        parent_settings: EffectiveCommandSettings | None = None,
        options: CommandOptions = DEFAULT_COMMAND_OPTIONS,
    ) -> Command:
        """Build Command schema from a CommandGroup (manual construction)."""
        return self.groups.group_command(
            group,
            parent_path,
            canonical_name,
            parent_settings=parent_settings,
            options=options,
        )

    def _rebuild_registered_command(self, command: Command) -> Command:
        options = registered_command_options(command)
        if command.group_source is not None:
            rebuilt_group = self.build_from_group(
                command.group_source,
                canonical_name=command.canonical_name,
                options=options,
            )
            rebuilt_group.aliases = command.aliases
            rebuilt_group.raw_description = command.raw_description
            rebuilt_group.group_source = command.group_source

            return rebuilt_group

        if command.command_type in ("group", "instance") or (
            not command.is_leaf and command.obj is None
        ):
            return command
        if command.obj is None:
            raise InvalidCommandError(command.canonical_name)

        return self.build_command_spec_for(
            command.obj,
            canonical_name=command.canonical_name,
            description=command.raw_description,
            aliases=command.aliases,
            options=options,
        )


def _argument_parameter_names(commands: Iterable[Command]) -> set[str]:
    names: set[str] = set()
    for command in commands:
        for argument in (*command.initializer, *command.arguments):
            names.add(argument.is_expanded_from or argument.name)

        names |= _argument_parameter_names((command.subcommands or {}).values())

    return names


def _parameter_names(obj: Any) -> set[str] | None:
    if isinstance(obj, Method):
        names = {param.name for param in obj.params}
        init = None if hasattr(obj.func, "__self__") else Class(obj.cls).init_method
        if init is not None:
            names |= {param.name for param in init.params}

        return names

    if isinstance(obj, Function):
        return {param.name for param in obj.params}
    if not isinstance(obj, Class):
        return None

    callables = [obj.init_method, *obj.methods] if obj.init_method else obj.methods

    return {param.name for method in callables for param in method.params}


def _deferred_entry(command: Command) -> Command:
    return Command(
        obj=None,
        canonical_name=command.canonical_name,
        cli_name=command.cli_name,
        aliases=command.aliases,
        raw_description=command.raw_description,
        help_group=command.help_group,
        command_type="deferred",
        deferred=command.deferred,
    )


__all__ = ["ParserSchemaBuilder"]
