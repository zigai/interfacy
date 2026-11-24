from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from interfacy.declarations.settings import (
    AbbreviationScope,
    BooleanNegativePrefix,
    HelpFlags,
    HelpOptionSort,
    HelpSubcommandSort,
    MethodSkips,
)
from interfacy.declarations.sorting import (
    normalize_help_option_sort_rules,
    normalize_help_subcommand_sort_rules,
)
from interfacy.exceptions import ConfigurationError

ABBREVIATION_SCOPE_VALUES: tuple[AbbreviationScope, ...] = (
    "top_level_options",
    "all_options",
)


def validate_bool(value: bool, *, value_name: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigurationError(f"{value_name} must be a bool")

    return value


def validate_abbreviation_scope(value: AbbreviationScope) -> AbbreviationScope:
    if value not in ABBREVIATION_SCOPE_VALUES:
        raise ConfigurationError(
            "abbreviation_scope must be one of: " + ", ".join(ABBREVIATION_SCOPE_VALUES)
        )

    return value


def validate_help_option_sort(value: Any) -> HelpOptionSort:
    return normalize_help_option_sort_rules(value, value_name="help_option_sort")


def validate_help_subcommand_sort(value: Any) -> HelpSubcommandSort:
    return normalize_help_subcommand_sort_rules(value, value_name="help_subcommand_sort")


def validate_model_expansion_max_depth(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigurationError("model_expansion_max_depth must be an integer >= 1")
    if value < 1:
        raise ConfigurationError("model_expansion_max_depth must be >= 1")

    return value


def validate_method_skips(value: MethodSkips) -> list[str]:
    if value is None:
        return ["__init__", "__repr__", "repr"]

    if isinstance(value, str) or not isinstance(value, Sequence):
        raise ConfigurationError("method_skips must be a sequence of strings")

    for item in value:
        if not isinstance(item, str):
            raise ConfigurationError("method_skips values must be strings")

    return list(dict.fromkeys(value))


def validate_help_group(
    value: Any,
    *,
    value_name: str = "help_group",
    allow_none: bool = True,
) -> str | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{value_name} must be a non-empty string")

    return value


def validate_abbreviation_max_generated_len(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigurationError("abbreviation_max_generated_len must be an integer >= 1")
    if value < 1:
        raise ConfigurationError("abbreviation_max_generated_len must be >= 1")

    return value


def validate_parse_recovery_max_attempts(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigurationError("parse_recovery_max_attempts must be an integer >= 0")
    if value < 0:
        raise ConfigurationError("parse_recovery_max_attempts must be >= 0")

    return value


def validate_bool_negative_prefix(value: BooleanNegativePrefix) -> BooleanNegativePrefix:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigurationError("bool_negative_prefix must be a string or None")
    if not value:
        raise ConfigurationError("bool_negative_prefix must not be empty")

    return value


def validate_help_flags(value: HelpFlags) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise ConfigurationError("help_flags must be a sequence of flag strings")

    for item in value:
        if not isinstance(item, str) or not item.startswith("-") or not item.lstrip("-"):
            raise ConfigurationError("help_flags values must start with '-' and contain a name")
    result = tuple(dict.fromkeys(value))
    if not result:
        raise ConfigurationError("help_flags must contain at least one flag")

    return result


__all__ = [
    "validate_abbreviation_max_generated_len",
    "validate_abbreviation_scope",
    "validate_bool",
    "validate_bool_negative_prefix",
    "validate_help_flags",
    "validate_help_group",
    "validate_help_option_sort",
    "validate_help_subcommand_sort",
    "validate_method_skips",
    "validate_model_expansion_max_depth",
    "validate_parse_recovery_max_attempts",
]
