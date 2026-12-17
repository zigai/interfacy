from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from strto import StrToTypeParser

from interfacy.exceptions import ArgumentValidationError, ParseDiagnostic
from interfacy.help.diagnostics import diagnostic_message
from interfacy.introspection.type_parsers import expected_value_description
from interfacy.schema.nodes import Argument, Command, ParserSchema
from interfacy.schema.values import plan_requires_post_conversion


class InterspersedOptionValueError(ValueError):
    """Raised when a normalized interspersed option value fails validation or conversion."""

    def __init__(self, diagnostic: ParseDiagnostic) -> None:
        self.diagnostic = diagnostic
        super().__init__(diagnostic_message(diagnostic))


@dataclass(frozen=True, slots=True)
class AncestorOptionValues:
    """One conversion result reused by execution and CLI-provenance projections."""

    values: tuple[tuple[tuple[str, ...], str, Any], ...]

    def apply_to(self, namespace: dict[str, Any]) -> dict[str, Any]:
        for command_path, name, value in self.values:
            bucket = bucket_for_command_path(namespace, command_path, create=True)
            if bucket is not None:
                bucket[name] = value

        return namespace


class AncestorOptions:
    """Normalize late ancestor options and carry values that backends cannot parse directly."""

    def __init__(self, *, allow_option_prefixes: bool) -> None:
        self._allow_option_prefixes = allow_option_prefixes
        self._pending_values: list[tuple[tuple[str, ...], Argument, tuple[str, ...]]] = []

    def normalize_args(
        self,
        schema: ParserSchema,
        args: Sequence[str],
    ) -> list[str]:
        self._pending_values = []
        normalized_args = list(args)
        if not normalized_args:
            return normalized_args

        command_chain, command_token_positions = self._initial_command_chain(schema)
        insertions: dict[int, list[list[str]]] = {}
        removed_indexes: set[int] = set()

        index = 0
        while index < len(normalized_args):
            arg = normalized_args[index]
            if arg == "--":
                break

            arg = self._expand_mixed_short_cluster(normalized_args, index, command_chain)
            option_end = self._queue_late_ancestor_option(
                schema,
                normalized_args,
                index,
                command_chain,
                command_token_positions,
                insertions,
                removed_indexes,
            )
            if option_end is not None:
                index = option_end
                continue

            self._append_matching_command(
                schema,
                arg,
                command_chain,
                command_token_positions,
                index,
            )

            index += 1

        if not insertions and not removed_indexes:
            return normalized_args

        reordered: list[str] = []
        for index, token in enumerate(normalized_args):
            for group in insertions.get(index, []):
                reordered.extend(group)

            if index not in removed_indexes:
                reordered.append(token)

        for group in insertions.get(len(normalized_args), []):
            reordered.extend(group)

        return reordered

    def resolve_values(self, *, type_parser: StrToTypeParser) -> AncestorOptionValues:
        pending = self._pending_values
        self._pending_values = []
        return AncestorOptionValues(
            tuple(
                (
                    command_path,
                    argument.name,
                    self._parse_option_values(
                        argument, raw_values, type_parser=type_parser, command_path=command_path
                    ),
                )
                for command_path, argument, raw_values in pending
            )
        )

    @classmethod
    def _initial_command_chain(
        cls,
        schema: ParserSchema,
    ) -> tuple[list[Command], list[int | None]]:
        implicit_command = cls._single_command_without_root_selection(schema)
        if implicit_command is not None:
            if not schema.global_options:
                return [implicit_command], [None]

            root_owner = Command(
                obj=implicit_command.obj,
                canonical_name="",
                cli_name="",
                aliases=(),
                raw_description=None,
                arguments=[*schema.global_options, *implicit_command.arguments],
                initializer=list(implicit_command.initializer),
                subcommands=implicit_command.subcommands,
                command_type=implicit_command.command_type,
                is_leaf=implicit_command.is_leaf,
            )

            return [root_owner], [None]

        if schema.global_options:
            synthetic_root = Command(
                obj=None,
                canonical_name="",
                cli_name="",
                aliases=(),
                raw_description=None,
                arguments=list(schema.global_options),
                subcommands=schema.commands,
                command_type="group",
                is_leaf=False,
            )
            return [synthetic_root], [None]

        return [], []

    @staticmethod
    def _single_command_without_root_selection(schema: ParserSchema) -> Command | None:
        if len(schema.commands) != 1:
            return None

        command = next(iter(schema.commands.values()))
        if command.command_type == "group":
            return None

        return command

    @staticmethod
    def _match_command_name(
        commands: Mapping[str, Command],
        cli_name: str,
    ) -> Command | None:
        for command in commands.values():
            if command.cli_name == cli_name or cli_name in command.aliases:
                return command

        return None

    @staticmethod
    def _argument_option_flags(argument: Argument) -> tuple[str, ...]:
        boolean_behavior = argument.boolean_behavior
        if boolean_behavior is not None:
            return (*boolean_behavior.positive_flags, *boolean_behavior.negative_flags)

        return argument.flags

    @staticmethod
    def _is_option_token(token: str) -> bool:
        return token not in ("", "-", "--") and token.startswith("-")

    def _match_exact_option_argument(self, token: str, command: Command) -> Argument | None:
        if not self._is_option_token(token):
            return None

        option_token = token.split("=", 1)[0] if token.startswith("--") else token
        for argument in (*command.initializer, *command.arguments):
            if option_token in self._argument_option_flags(argument):
                return argument

        return None

    def _match_option_argument(
        self,
        token: str,
        command: Command,
    ) -> Argument | None:
        if not self._is_option_token(token):
            return None

        exact = self._match_exact_option_argument(token, command)
        if exact is not None:
            return exact

        option_token = token.split("=", 1)[0] if token.startswith("--") else token
        arguments = [*command.initializer, *command.arguments]
        if token.startswith("--"):
            return self._match_option_prefix(option_token, arguments)

        if len(token) > 2:
            short_flag = token[:2]
            for argument in arguments:
                if short_flag in self._argument_option_flags(argument):
                    return argument

        return None

    def _match_option_prefix(
        self,
        option_token: str,
        arguments: Sequence[Argument],
    ) -> Argument | None:
        if not self._allow_option_prefixes:
            return None

        matches = {
            id(argument): argument
            for argument in arguments
            for flag in self._argument_option_flags(argument)
            if flag.startswith("--") and flag.startswith(option_token)
        }
        if len(matches) == 1:
            return next(iter(matches.values()))

        return None

    @staticmethod
    def _takes_no_value(argument: Argument) -> bool:
        return argument.boolean_behavior is not None or argument.cardinality.maximum_values == 0

    def _expand_mixed_short_cluster(
        self,
        args: list[str],
        index: int,
        command_chain: Sequence[Command],
    ) -> str:
        cluster = self._split_mixed_short_cluster(args[index], command_chain)
        if cluster is not None:
            args[index : index + 1] = cluster

        return args[index]

    def _split_mixed_short_cluster(
        self,
        token: str,
        command_chain: Sequence[Command],
    ) -> list[str] | None:
        if token.startswith("--") or not token.startswith("-") or len(token) <= 2:
            return None
        if self._is_declared_option(token, command_chain):
            return None

        parts: list[str] = []
        owner_indexes: set[int] = set()
        for position in range(1, len(token)):
            owner = self._find_nearest_option_owner(f"-{token[position]}", command_chain)
            if owner is None:
                return None

            owner_index, argument = owner
            owner_indexes.add(owner_index)

            if not self._takes_no_value(argument):
                parts.append(f"-{token[position:]}")
                break

            parts.append(f"-{token[position]}")

        return parts if len(owner_indexes) > 1 else None

    def _is_declared_option(self, token: str, command_chain: Sequence[Command]) -> bool:
        return any(
            token in self._argument_option_flags(argument)
            for command in command_chain
            for argument in (*command.initializer, *command.arguments)
        )

    def _find_nearest_option_owner(
        self,
        token: str,
        command_chain: Sequence[Command],
    ) -> tuple[int, Argument] | None:
        # A declared option spelled exactly like the token outranks prefixes and short-flag
        # clusters of nearer commands, as it does when given before the subcommand.
        for index in range(len(command_chain) - 1, -1, -1):
            argument = self._match_exact_option_argument(token, command_chain[index])
            if argument is not None:
                return index, argument

        for index in range(len(command_chain) - 1, -1, -1):
            argument = self._match_option_argument(token, command_chain[index])
            if argument is not None:
                return index, argument

        return None

    def _option_group_end(
        self,
        args: Sequence[str],
        start: int,
        argument: Argument,
        command_chain: Sequence[Command],
    ) -> int:
        token = args[start]
        if token.startswith("--") and "=" in token:
            return start + 1
        if argument.boolean_behavior is not None:
            return start + 1
        if token.startswith("-") and not token.startswith("--") and len(token) > 2:
            return start + 1

        cardinality = argument.cardinality
        if cardinality.maximum_values is not None:
            return min(len(args), start + 1 + cardinality.maximum_values)

        index = start + 1
        while index < len(args):
            value = args[index]
            if self._find_nearest_option_owner(value, command_chain) or (
                value.startswith("-")
                and len(value) > 1
                and re.fullmatch(r"-\d+|-\d*\.\d+", value) is None
            ):
                break

            if (
                command_chain
                and command_chain[-1].subcommands
                and self._match_command_name(command_chain[-1].subcommands, value)
            ):
                break

            index += 1

        return index

    @staticmethod
    def _option_group_raw_values(
        args: Sequence[str],
        start: int,
        end: int,
        argument: Argument,
    ) -> list[str]:
        token = args[start]
        if token.startswith("--") and "=" in token:
            return [token.split("=", 1)[1]]
        if token.startswith("-") and not token.startswith("--") and len(token) > 2:
            return [token[2:]]
        if argument.boolean_behavior is not None:
            return []

        return list(args[start + 1 : end])

    @staticmethod
    def _parse_option_values(  # noqa: C901
        argument: Argument,
        raw_values: Sequence[str],
        *,
        type_parser: StrToTypeParser,
        command_path: tuple[str, ...],
    ) -> Any:
        label = next(
            (flag for flag in argument.flags if flag.startswith("--")), argument.display_name
        )
        if len(raw_values) < argument.cardinality.minimum_values:
            raise InterspersedOptionValueError(
                ParseDiagnostic(kind="missing_value", argument=label, command_path=command_path)
            )

        diagnostic = ParseDiagnostic(
            kind="invalid_choice" if argument.choices is not None else "invalid_type",
            argument=label,
            command_path=command_path,
            choices=tuple(str(choice) for choice in argument.choices or ()),
            expected=expected_value_description(argument.parser),
        )
        plan = argument.value_plan
        if plan is not None and plan_requires_post_conversion(plan, required=argument.required):
            detail: str | None = None
            try:
                return plan.convert(raw_values, type_parser=type_parser)
            except ArgumentValidationError as exc:
                detail = None if argument.secret else (str(exc) or None)
            except (TypeError, ValueError, KeyError, AttributeError):
                pass

            raise InterspersedOptionValueError(
                replace(diagnostic, detail=detail) if detail else diagnostic
            )

        parse = argument.parser
        values: list[Any] = []
        for raw_value in raw_values:
            detail = None
            try:
                value = parse(raw_value) if parse is not None else raw_value
            except ArgumentValidationError as exc:
                detail = None if argument.secret else (str(exc) or None)
            except (TypeError, ValueError, KeyError, AttributeError):
                pass
            else:
                values.append(value)
                continue

            raise InterspersedOptionValueError(
                replace(diagnostic, detail=detail) if detail else diagnostic
            )

        if argument.value_shape.name == "LIST":
            return values
        if argument.value_shape.name == "TUPLE":
            return tuple(values)

        return values[-1] if values else None

    def _command_path_for_option_owner(
        self,
        schema: ParserSchema,
        command_chain: Sequence[Command],
        owner_index: int,
    ) -> tuple[str, ...]:
        root_command = self._single_command_without_root_selection(schema)
        start = (
            1
            if command_chain
            and (command_chain[0] is root_command or command_chain[0].canonical_name == "")
            else 0
        )
        return tuple(command.cli_name for command in command_chain[start : owner_index + 1])

    @staticmethod
    def _ancestor_option_insertion_index(
        owner_index: int,
        command_token_positions: Sequence[int | None],
    ) -> int:
        if owner_index + 1 < len(command_token_positions):
            child_position = command_token_positions[owner_index + 1]
            if child_position is not None:
                return child_position

        owner_position = command_token_positions[owner_index]
        if owner_position is None:
            return 0

        return owner_position + 1

    def _queue_late_ancestor_option(
        self,
        schema: ParserSchema,
        args: Sequence[str],
        index: int,
        command_chain: Sequence[Command],
        command_token_positions: Sequence[int | None],
        insertions: dict[int, list[list[str]]],
        removed_indexes: set[int],
    ) -> int | None:
        owner = self._find_nearest_option_owner(args[index], command_chain)
        if owner is None:
            return None

        owner_index, argument = owner
        end = self._option_group_end(args, index, argument, command_chain)
        if owner_index >= len(command_chain) - 1:
            subcommands = command_chain[owner_index].subcommands
            if (
                argument.value_shape.name == "LIST"
                and end < len(args)
                and subcommands
                and self._match_command_name(subcommands, args[end]) is not None
            ):
                raw_values = self._option_group_raw_values(args, index, end, argument)
                command_path = self._command_path_for_option_owner(
                    schema,
                    command_chain,
                    owner_index,
                )
                self._pending_values.append((command_path, argument, tuple(raw_values)))
                removed_indexes.update(range(index, end))

            return end

        insertion_index = self._ancestor_option_insertion_index(
            owner_index,
            command_token_positions,
        )
        if insertion_index < index:
            option_group = list(args[index:end])
            if argument.value_shape.name == "LIST":
                raw_values = self._option_group_raw_values(args, index, end, argument)
                option_group = []
                command_path = self._command_path_for_option_owner(
                    schema,
                    command_chain,
                    owner_index,
                )
                self._pending_values.append((command_path, argument, tuple(raw_values)))

            if option_group:
                insertions.setdefault(insertion_index, []).append(option_group)

            removed_indexes.update(range(index, end))

        return end

    def _append_matching_command(
        self,
        schema: ParserSchema,
        arg: str,
        command_chain: list[Command],
        command_token_positions: list[int | None],
        index: int,
    ) -> None:
        available_commands = command_chain[-1].subcommands if command_chain else schema.commands
        if not available_commands:
            return

        command = self._match_command_name(available_commands, arg)
        if command is None:
            return

        command_chain.append(command)
        command_token_positions.append(index)


@dataclass(slots=True)
class InvocationState:
    """Per-invocation parse inputs and the recovery attempts spent on them."""

    args: tuple[str, ...]
    ancestor_options: AncestorOptions
    recovery_attempts: int = 0


def bucket_for_command_path(
    namespace: dict[str, Any],
    command_path: tuple[str, ...],
    *,
    create: bool = False,
) -> dict[str, Any] | None:
    if not command_path:
        return namespace

    current: dict[str, Any] = namespace
    for segment in command_path:
        value = current.get(segment)
        if not isinstance(value, dict):
            if not create:
                return None

            value = {}
            current[segment] = value

        current = value

    return current


__all__ = [
    "AncestorOptions",
    "InterspersedOptionValueError",
    "InvocationState",
    "bucket_for_command_path",
]
