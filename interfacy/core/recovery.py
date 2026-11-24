from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from interfacy.backends.base import BackendParseFailure, BackendSession, NativePresentation
from interfacy.core.ancestor_options import InvocationState, bucket_for_command_path
from interfacy.core.plugins import PluginManager
from interfacy.declarations.settings import BackendName
from interfacy.exceptions import ConfigurationError, ParseDiagnostic
from interfacy.plugins import (
    AbortRecovery,
    ArgumentDescriptor,
    ArgumentRef,
    ParseFailure,
    ParseFailureContext,
    ParseFailureKind,
    ProvideArgumentValues,
    SchemaDescriptor,
)
from interfacy.schema.nodes import COMMAND_KEY, Command, ParserSchema, find_command


def usage_presentation(
    message: str, exit_code: int = 2, *, diagnostic: ParseDiagnostic | None = None
) -> NativePresentation:
    """Return a usage-error presentation for ``message``."""
    return NativePresentation(
        kind="usage",
        message=message,
        diagnostic=diagnostic,
        command_path=diagnostic.command_path if diagnostic is not None else (),
        exit_code=exit_code,
    )


def recover_parse_failure(
    session: BackendSession[object],
    schema: ParserSchema,
    state: InvocationState,
    initial: BackendParseFailure,
    *,
    backend: BackendName,
    metadata: Mapping[str, Any],
    plugin_manager: PluginManager,
    max_attempts: int,
    build_with_command: Callable[[str], ParserSchema],
) -> tuple[dict[str, Any], ParserSchema]:
    """
    Let recovery plugins complete a partial namespace after a backend parse failure.

    When a plugin selects a top-level command that ``schema`` only lists as deferred,
    ``build_with_command`` rebuilds the schema with that command built.

    Returns the recovered namespace and its schema once no required argument is missing.
    Otherwise the backend presents the original failure, which does not return.
    """
    failure = initial
    if failure.partial_namespace is None:
        return session.present_error(failure.presentation)

    namespace = dict(failure.partial_namespace)
    while state.recovery_attempts < max_attempts:
        state.recovery_attempts += 1
        descriptor = parse_failure(schema, namespace, failure.presentation.message)
        action = plugin_manager.recover(
            ParseFailureContext(
                backend=backend,
                metadata=metadata,
                schema=SchemaDescriptor.from_schema(schema),
                args=state.args,
                namespace=namespace,
            ),
            descriptor,
        )
        if action is None:
            break

        if isinstance(action, AbortRecovery):
            message = action.message or failure.presentation.message
            session.present_error(
                replace(
                    failure.presentation,
                    message=message,
                    exit_code=action.exit_code,
                    diagnostic=ParseDiagnostic(
                        kind="usage",
                        command_path=failure.presentation.command_path,
                        message=message,
                    ),
                )
            )

        apply_recovery_action(schema, namespace, descriptor, action)
        selected = namespace.get(COMMAND_KEY)
        if (
            isinstance(selected, str)
            and selected in schema.commands
            and schema.commands[selected].command_type == "deferred"
        ):
            schema = build_with_command(selected)

        remaining_missing, missing_subcommand_path = _inspect_recovery_state(schema, namespace)
        if not remaining_missing and missing_subcommand_path is None:
            return namespace, schema

    return session.present_error(failure.presentation)


def apply_recovery_action(
    schema: ParserSchema,
    namespace: dict[str, Any],
    failure: ParseFailure,
    action: ProvideArgumentValues,
) -> None:
    """Write recovered argument values and subcommand selections into ``namespace``."""
    missing = set(failure.missing_arguments)
    for ref, value in action.values.items():
        if ref not in missing:
            raise ConfigurationError(
                f"Recovery provided value for non-missing argument '{ref.name}'"
            )

        bucket = bucket_for_command_path(
            namespace,
            ref.command_path,
            create=True,
        )
        if bucket is not None:
            bucket[ref.name] = value

    for path, command_name in action.subcommands.items():
        subcommands = subcommands_at_path(schema, path)
        selected = find_command(subcommands, command_name)
        if selected is None:
            raise ConfigurationError(f"Recovery selected invalid subcommand '{command_name}'")

        bucket = bucket_for_command_path(
            namespace,
            path,
            create=True,
        )
        if bucket is not None:
            bucket[COMMAND_KEY] = selected.canonical_name
            bucket.setdefault(selected.canonical_name, {})


def parse_failure(
    schema: ParserSchema,
    namespace: dict[str, Any],
    message: str,
) -> ParseFailure:
    """Describe a recoverable parse failure for the partial ``namespace``."""
    missing_list, missing_subcommand_path = _inspect_recovery_state(schema, namespace)
    missing = tuple(missing_list)
    if missing:
        path = missing[0].command_path
        kind = ParseFailureKind.MISSING_ARGUMENTS
    else:
        path = missing_subcommand_path or ()
        kind = ParseFailureKind.MISSING_SUBCOMMAND

    return ParseFailure(
        kind=kind,
        message=message,
        command_path=path,
        command_depth=len(path),
        missing_arguments=missing,
        available_subcommands=tuple(sorted(available_subcommands(schema, path))),
    )


def missing_required(
    schema: ParserSchema,
    namespace: dict[str, Any],
) -> list[ArgumentRef]:
    """Return references to required arguments absent along the selected command path."""
    missing, _ = _inspect_recovery_state(schema, namespace)
    return missing


def _command_missing_required(
    command: Command,
    path: tuple[str, ...],
    bucket: Mapping[str, Any],
) -> list[ArgumentRef]:
    return [
        ArgumentRef(path, argument.name, ArgumentDescriptor.from_argument(path, argument))
        for argument in (*command.initializer, *command.arguments)
        if argument.required and argument.name not in bucket
    ]


def _inspect_command_chain(
    command: Command,
    path: tuple[str, ...],
    bucket: Mapping[str, Any],
) -> tuple[list[ArgumentRef], tuple[str, ...] | None]:
    missing = _command_missing_required(command, path, bucket)
    if missing:
        return missing, None

    subcommands = command.subcommands
    if command.is_leaf or not subcommands:
        return [], None

    selected_name = bucket.get(COMMAND_KEY)
    if not isinstance(selected_name, str):
        return [], path

    selected = find_command(subcommands, selected_name)
    if selected is None:
        return [], path

    child_path = (*path, selected.canonical_name)
    child_bucket = bucket.get(selected.canonical_name)
    if not isinstance(child_bucket, Mapping):
        child_bucket = {}

    return _inspect_command_chain(selected, child_path, child_bucket)


def _inspect_recovery_state(
    schema: ParserSchema,
    namespace: Mapping[str, Any],
) -> tuple[list[ArgumentRef], tuple[str, ...] | None]:
    if not schema.commands:
        return [], None

    if len(schema.commands) == 1 and not schema.is_multi_command:
        root = next(iter(schema.commands.values()))
        if root.command_type != "group":
            return _inspect_command_chain(root, (), namespace)

    selected_name = namespace.get(COMMAND_KEY)
    if not isinstance(selected_name, str):
        return [], ()

    selected = find_command(schema.commands, selected_name)
    if selected is None:
        return [], ()

    child_path = (selected.canonical_name,)
    child_bucket = namespace.get(selected.canonical_name)
    if not isinstance(child_bucket, Mapping):
        child_bucket = {}

    return _inspect_command_chain(selected, child_path, child_bucket)


def subcommands_at_path(
    schema: ParserSchema,
    path: tuple[str, ...],
) -> dict[str, Command]:
    """Return the subcommands selectable at ``path``, or an empty mapping if it is unknown."""
    commands = schema.commands
    if len(commands) == 1 and not schema.is_multi_command:
        root = next(iter(commands.values()))
        if root.command_type != "group":
            commands = root.subcommands or {}

    if not path:
        return commands

    for segment in path:
        current = find_command(commands, segment)
        if current is None:
            return {}

        commands = current.subcommands or {}

    return commands


def available_subcommands(
    schema: ParserSchema,
    path: tuple[str, ...],
) -> set[str]:
    """Return every name and alias selectable at ``path``."""
    return {
        name
        for item in subcommands_at_path(schema, path).values()
        for name in (item.canonical_name, item.cli_name, *item.aliases)
    }


__all__ = [
    "apply_recovery_action",
    "available_subcommands",
    "missing_required",
    "parse_failure",
    "recover_parse_failure",
    "subcommands_at_path",
    "usage_presentation",
]
