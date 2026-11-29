from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from objinspect import Parameter

from interfacy.declarations.params import Param
from interfacy.exceptions import ConfigurationError, ReservedFlagError
from interfacy.naming.abbreviations import AbbreviationGenerator, NoAbbreviations
from interfacy.naming.flag_strategy import (
    FlagAllocationState,
    get_arg_flags_for_parameter,
    inverted_bool_flag_name,
)


def flag_token_key(flag: str) -> str:
    """
    Return the reservation key of a flag spelling (the flag without leading dashes).

    Args:
        flag (str): Flag spelling.
    """
    return flag.lstrip("-")


def reserve_parameter_flags(flags: tuple[str, ...], taken_flags: list[str]) -> None:
    """
    Reserve one parameter's flag spellings, rejecting duplicates and taken names.

    Args:
        flags (tuple[str, ...]): Flag spellings of one parameter.
        taken_flags (list[str]): Reserved flag keys, updated in place.

    Raises:
        ReservedFlagError: A spelling repeats or is already reserved.
    """
    seen_in_param: set[str] = set()
    for flag in flags:
        if flag in seen_in_param:
            raise ReservedFlagError(flag_token_key(flag))

        seen_in_param.add(flag)

        key = flag_token_key(flag)
        if key in taken_flags:
            raise ReservedFlagError(key)

    for flag in flags:
        key = flag_token_key(flag)
        if key not in taken_flags:
            taken_flags.append(key)


def release_short_flags(flags: tuple[str, ...], taken_flags: list[str]) -> None:
    """
    Release the reservations of single-dash flags.

    Args:
        flags (tuple[str, ...]): Flag spellings whose short forms are released.
        taken_flags (list[str]): Reserved flag keys, updated in place.
    """
    for flag in flags:
        if flag.startswith("-") and not flag.startswith("--"):
            short_name = flag_token_key(flag)
            if short_name in taken_flags:
                taken_flags.remove(short_name)


def short_flag_from_setting(
    setting: Param,
    *,
    abbrev_name: str,
    taken_flags: list[str],
    abbreviation_gen: Any,
) -> str | None:
    """
    Return the short flag requested by a Param declaration, generating one if asked.

    Args:
        setting (Param): Param declaration.
        abbrev_name (str): Name used to generate an abbreviation.
        taken_flags (list[str]): Reserved flag keys.
        abbreviation_gen (Any): Abbreviation generator.
    """
    if setting.short is False:
        return None

    if isinstance(setting.short, str):
        return setting.short

    short = abbreviation_gen.generate(abbrev_name, list(taken_flags))

    return f"-{short.strip()}" if short else None


def flags_from_declared_param(
    *,
    translated_name: str,
    setting: Param,
    taken_flags: list[str],
    abbreviation_gen: Any,
) -> tuple[str, ...]:
    """
    Return and reserve option flags configured through a Param declaration.

    Args:
        translated_name (str): CLI-translated parameter name.
        setting (Param): Param declaration.
        taken_flags (list[str]): Reserved flag keys, updated in place.
        abbreviation_gen (Any): Abbreviation generator.
    """
    if setting.flags is not None:
        flags = tuple(setting.flags)
        reserve_parameter_flags(flags, taken_flags)
        return flags

    long_flag = setting.long or f"--{translated_name}"
    flags: tuple[str, ...] = (long_flag,)

    short_flag = short_flag_from_setting(
        setting,
        abbrev_name=long_flag[2:],
        taken_flags=taken_flags,
        abbreviation_gen=abbreviation_gen,
    )
    if short_flag and short_flag not in flags:
        flags = (short_flag, long_flag)

    reserve_parameter_flags(flags, taken_flags)

    return flags


class AvoidingAbbreviations(AbbreviationGenerator):
    """
    Generate abbreviations that avoid keys claimed by parameters built later.

    Args:
        inner (AbbreviationGenerator): Generator producing the candidates.
        avoided (Sequence[str]): Flag keys generated abbreviations must not take.
    """

    def __init__(self, inner: AbbreviationGenerator, avoided: Sequence[str]) -> None:
        self.inner = inner
        self.avoided = tuple(avoided)

    def generate(self, value: str, taken: list[str]) -> str | None:
        """
        Return an abbreviation free in both `taken` and the avoided keys.

        Args:
            value (str): Source value to abbreviate.
            taken (list[str]): Already-reserved abbreviations. Modified in-place.
        """
        short = self.inner.generate(value, [*taken, *self.avoided])
        if short is not None and short not in taken:
            taken.append(short)

        return short


def declared_flag_keys(translated_name: str, declared_param: Param | None) -> tuple[str, ...]:
    """
    Return the flag keys a parameter reserves regardless of abbreviation generation.

    Args:
        translated_name (str): CLI-translated parameter name.
        declared_param (Param | None): Param declared for the parameter.
    """
    if declared_param is None or declared_param.kind == "positional":
        return (translated_name,)
    if declared_param.kind != "option" and not declared_param.has_flag_overrides:
        return (translated_name,)
    if declared_param.flags is not None:
        return tuple(flag_token_key(flag) for flag in declared_param.flags)

    keys = [flag_token_key(declared_param.long or f"--{translated_name}")]
    if isinstance(declared_param.short, str):
        keys.append(flag_token_key(declared_param.short))

    return tuple(keys)


def flags_for_parameter(
    *,
    translated_name: str,
    param: Parameter,
    taken_flags: list[str],
    flag_allocation_state: FlagAllocationState | None,
    declared_param: Param | None,
    flag_strategy: Any,
    abbreviation_gen: Any,
    auto_short_flags: bool = True,
) -> tuple[str, ...]:
    """
    Allocate and reserve the flags of one parameter.

    Explicit Param declarations take precedence over the flag strategy.

    Args:
        translated_name (str): CLI-translated parameter name.
        param (Parameter): Inspected parameter.
        taken_flags (list[str]): Reserved flag keys, updated in place.
        flag_allocation_state (FlagAllocationState | None): Strategy allocation state.
        declared_param (Param | None): Param declared for the parameter.
        flag_strategy (Any): Flag strategy.
        abbreviation_gen (Any): Abbreviation generator.
        auto_short_flags: Whether to generate short flags without a per-parameter opt-in.

    Raises:
        ReservedFlagError: The parameter name or one of its flags is already reserved.
    """
    if not auto_short_flags and (declared_param is None or declared_param.short is not True):
        abbreviation_gen = NoAbbreviations()

    if declared_param is not None and declared_param.kind == "positional":
        if translated_name in taken_flags:
            raise ReservedFlagError(translated_name)

        taken_flags.append(translated_name)

        return (translated_name,)

    if declared_param is not None and (
        declared_param.kind == "option" or declared_param.has_flag_overrides
    ):
        return flags_from_declared_param(
            translated_name=translated_name,
            setting=declared_param,
            taken_flags=taken_flags,
            abbreviation_gen=abbreviation_gen,
        )

    if translated_name in taken_flags:
        raise ReservedFlagError(translated_name)

    flags = get_arg_flags_for_parameter(
        flag_strategy,
        translated_name,
        param,
        taken_flags,
        abbreviation_gen,
        allocation_state=flag_allocation_state,
    )
    taken_flags.append(translated_name)

    return flags


def generated_negative_flags(
    name: str,
    flags: tuple[str, ...],
    *,
    bool_negative_prefix: str | None,
) -> tuple[str, ...]:
    """
    Return the negative flag generated from a boolean parameter's primary long flag.

    Args:
        name (str): Parameter name used in error messages.
        flags (tuple[str, ...]): Positive flag spellings.
        bool_negative_prefix (str | None): Negative prefix, or None to disable generation.

    Raises:
        ConfigurationError: The positive flags include no long option.
    """
    if bool_negative_prefix is None:
        return ()

    long_flags = [flag for flag in flags if flag.startswith("--")]
    if not long_flags:
        raise ConfigurationError(
            f"Boolean parameter '{name}' requires Param.negative_flags because its "
            "positive flags do not include a long option"
        )

    primary_long_name = long_flags[0][2:]
    negative_name = inverted_bool_flag_name(primary_long_name, prefix=bool_negative_prefix)
    return (f"--{negative_name}",)


__all__ = [
    "AvoidingAbbreviations",
    "declared_flag_keys",
    "flag_token_key",
    "flags_for_parameter",
    "flags_from_declared_param",
    "generated_negative_flags",
    "release_short_flags",
    "reserve_parameter_flags",
    "short_flag_from_setting",
]
