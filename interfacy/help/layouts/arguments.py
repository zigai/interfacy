"""Argument row building for help layouts."""

from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from enum import Enum
from pathlib import PurePath
from typing import TYPE_CHECKING, Annotated, Any

from objinspect.typing import type_args, type_origin
from stdl.st import ansi_len

from interfacy.help.formatting import format_default_for_help, format_type_for_help
from interfacy.help.layouts.columns import format_templated_help_line
from interfacy.help.style import apply_style
from interfacy.introspection.annotations import resolve_type_alias
from interfacy.introspection.choices import enum_choice_token, get_annotation_choices
from interfacy.models import unwrap_optional
from interfacy.schema.nodes import ArgumentKind, ValueShape
from interfacy.schema.values import (
    ArgumentValue,
    FixedTupleValue,
    ObjectValue,
    RepeatedValue,
    ScalarValue,
)

if TYPE_CHECKING:  # pragma: no cover
    from interfacy.help.layouts.base import HelpLayout
    from interfacy.help.style import HelpStyle
    from interfacy.schema import Argument

TERMINAL_PUNCTUATION = (".", "?", "!")
_MAX_INLINE_CHOICES = 4
_MAX_INLINE_CHOICES_LEN = 24


def argument_help_text(arg: "Argument") -> str:
    """Return an argument's help on one line; docstring continuation lines are reflowed text."""
    return " ".join((arg.help or "").split())


def enum_matches(value: Any, member_name: str) -> bool:
    """Return whether ``value`` equals the member ``member_name`` of its own type."""
    member = getattr(type(value), member_name, None)
    return value == member


def is_boolean_argument(arg: "Argument") -> bool:
    """Return whether an argument is rendered as a boolean flag."""
    return enum_matches(arg.value_shape, "FLAG")


def is_option_argument(arg: "Argument") -> bool:
    """Return whether an argument is an option rather than a positional."""
    return enum_matches(arg.kind, "OPTION")


def has_help_default(arg: "Argument") -> bool:
    """Return whether an argument has a meaningful default value that help should show."""
    default = arg.argument_default
    if arg.is_help_action or arg.required or not default.appears_in_help:
        return False

    if default.display is not None:
        return True

    if default.value is None or isinstance(default.value, bool):
        return False

    return not (isinstance(default.value, str) and default.value == "")


def format_argument_default(arg: "Argument") -> str:
    """Return the rendered default text for an argument in help output."""
    if arg.argument_default.display is not None:
        return arg.argument_default.display

    return format_default_for_help(arg.argument_default.value)


def is_varargs_positional(arg: "Argument") -> bool:
    """Return whether an argument is a positional that accepts a list of values."""
    return enum_matches(arg.value_shape, "LIST") and not is_option_argument(arg)


def format_choice(value: Any) -> str:
    """Return the CLI spelling of a choice."""
    return enum_choice_token(value) if isinstance(value, Enum) else str(value)


def styled_choices(arg: "Argument", style: "HelpStyle") -> str:
    """Return an argument's choices as a comma-separated, styled list."""
    return ", ".join(
        [apply_style(format_choice(choice), style.string) for choice in arg.choices or ()]
    )


def type_for_argument_help(arg: "Argument") -> Any | None:
    """Return the annotation shown for an argument, widened for list and tuple values."""
    if arg.type is None:
        return None

    if enum_matches(arg.value_shape, "LIST"):
        try:
            return list[arg.type]
        except TypeError:
            return arg.type

    if enum_matches(arg.value_shape, "TUPLE") and arg.cardinality.group_size > 1:
        try:
            return tuple.__class_getitem__(tuple([arg.type] * arg.cardinality.group_size))
        except TypeError:
            return arg.type

    return arg.type


def _help_default_text(arg: "Argument") -> str:
    return format_argument_default(arg) if has_help_default(arg) else ""


def default_column_texts(arguments: list["Argument"]) -> list[str]:
    """Return the default-column text of every argument in one help section."""
    return [_help_default_text(argument) for argument in arguments]


def primary_boolean_flag(arg: "Argument") -> str:
    """Return the first long flag a boolean option exposes, or its first flag."""
    behavior = arg.boolean_behavior
    exposed_flags = (
        (*behavior.positive_flags, *behavior.negative_flags) if behavior is not None else arg.flags
    )
    longs = [flag for flag in exposed_flags if flag.startswith("--")]
    if not longs:
        return exposed_flags[0] if exposed_flags else ""

    return longs[0]


def _inline_choice_metavar(choices: Sequence[Any]) -> str:
    if not 2 <= len(choices) <= _MAX_INLINE_CHOICES:
        return "choice"

    tokens = [format_choice(choice) for choice in choices]
    if len(set(tokens)) != len(tokens) or any(
        not token or any(char.isspace() or char in "<>|" for char in token) for token in tokens
    ):
        return "choice"

    joined = "|".join(tokens)

    return joined if len(joined) <= _MAX_INLINE_CHOICES_LEN else "choice"


_SCALAR_METAVARS: dict[type[Any], str] = {
    bool: "bool",
    int: "int",
    float: "float",
    str: "string",
}


def _special_type_metavar(inner: type[Any]) -> str | None:
    if issubclass(inner, PurePath):
        return "path"

    if issubclass(inner, timedelta):
        return "duration"

    if issubclass(inner, datetime):
        return "timestamp"

    if issubclass(inner, date):
        return "date"

    return _SCALAR_METAVARS.get(inner)


def _semantic_value_metavar(annotation: Any) -> str:
    inner = resolve_type_alias(unwrap_optional(annotation)[0])
    while (supertype := getattr(inner, "__supertype__", None)) is not None:
        inner = resolve_type_alias(unwrap_optional(supertype)[0])

    origin = type_origin(inner)
    if origin is Annotated:
        return _semantic_value_metavar(type_args(inner)[0])

    choices = get_annotation_choices(inner)
    if choices:
        return _inline_choice_metavar(choices)

    if isinstance(inner, type) and (special := _special_type_metavar(inner)) is not None:
        return special

    args = type_args(inner)
    if args and origin in (list, set, frozenset, tuple):
        if origin is not tuple or len(args) == 1 or args[-1] is Ellipsis:
            return f"{_semantic_value_metavar(args[0])},..."

        return ",".join(_semantic_value_metavar(item) for item in args)

    return "value"


def _plan_metavars(plan: ArgumentValue) -> tuple[str, ...]:
    if isinstance(plan, ScalarValue):
        return (_semantic_value_metavar(plan.annotation),)

    if isinstance(plan, FixedTupleValue):
        return tuple(token for item in plan.items for token in _plan_metavars(item))

    if isinstance(plan, ObjectValue):
        return tuple(token for field in plan.fields for token in _plan_metavars(field.value))

    return ("value",)


def _explicit_metavar(arg: "Argument") -> str | None:
    if arg.metavar and "\b" not in arg.metavar:
        return arg.metavar

    return None


def positional_metavar(arg: "Argument", *, dashify: bool = False) -> str:
    """Use the positional's name unless a metavar was explicitly provided."""
    if (explicit := _explicit_metavar(arg)) is not None:
        return explicit

    name = (arg.display_name or arg.name or "arg").upper()

    return name.replace("_", "-") if dashify else name


def format_metavar_token(name: str, *, variadic: bool = False) -> str:
    if name.startswith("<") and name.endswith(">"):
        name = name[1:-1]

    if variadic and not name.endswith("..."):
        name += "..."

    return f"<{name}>"


def _range_metavar_atom(min_value: int | float | None, max_value: int | float | None) -> str | None:
    if min_value is not None and max_value is not None:
        return f"{min_value}-{max_value}"

    if min_value is not None:
        return f">={min_value}"

    if max_value is not None:
        return f"<={max_value}"

    return None


def argument_metavar(
    arg: "Argument",
    *,
    format_token: Callable[[str], str] | None = None,
) -> str:
    """Return the full display placeholder for an argument's value tokens."""
    if arg.kind is ArgumentKind.POSITIONAL:
        return " ".join([positional_metavar(arg)] * max(1, arg.cardinality.group_size))

    if arg.value_shape is ValueShape.FLAG:
        return ""

    group_size = arg.cardinality.group_size
    plan = arg.value_plan
    if isinstance(plan, RepeatedValue):
        plan = plan.item

    if (explicit := _explicit_metavar(arg)) is not None:
        atoms = (explicit,) * group_size
    elif arg.choices:
        atoms = (_inline_choice_metavar(arg.choices),) * group_size
    elif (range_atom := _range_metavar_atom(arg.min_value, arg.max_value)) is not None:
        atoms = (range_atom,) * group_size
    elif isinstance(plan, (FixedTupleValue, ObjectValue)):
        atoms = _plan_metavars(plan)
    else:
        atoms = (_semantic_value_metavar(arg.type),) * group_size

    if arg.value_shape is ValueShape.LIST and len(atoms) == 1:
        text = format_metavar_token(atoms[0], variadic=True)

        return format_token(text) if format_token is not None else text

    tokens = (format_metavar_token(atom) for atom in atoms)
    text = " ".join(map(format_token, tokens) if format_token is not None else tokens)

    if arg.value_shape is ValueShape.LIST:
        return f"({text})..."

    return text


def build_flag_parts(
    arg: "Argument",
    *,
    include_metavar: bool,
) -> tuple[str, str, str, bool]:
    """
    Build the flag texts shown for an argument.

    Args:
        arg (Argument): Argument schema to render.
        include_metavar (bool): Append the metavar to value-taking option flags.

    Returns:
        tuple[str, str, str, bool]: Joined flag text, short flag text, long flag text, and
        whether the argument is an option.
    """
    exposed_flags = arg.flags
    if arg.boolean_behavior is not None:
        exposed_flags = (
            *arg.boolean_behavior.positive_flags,
            *arg.boolean_behavior.negative_flags,
        )

    shorts = [f for f in exposed_flags if f.startswith("-") and not f.startswith("--")]
    longs = [f for f in exposed_flags if f.startswith("--")]
    is_option = is_option_argument(arg)
    is_bool = is_boolean_argument(arg)

    if is_bool:
        flag_short = ", ".join(shorts)
        flag_long = ", ".join(longs)
        joined = ", ".join(flag for flag in (flag_short, flag_long) if flag)

        return joined, flag_short, flag_long, is_option

    if not is_option:
        return argument_metavar(arg), "", "", False

    flag_short = ", ".join(shorts)
    flag_long = ", ".join(longs)
    if include_metavar:
        metavar = argument_metavar(arg)
        if flag_long:
            flag_long = f"{flag_long} {metavar}"
        elif flag_short:
            flag_short = f"{flag_short} {metavar}"

    joined = ", ".join(flag for flag in (flag_short, flag_long) if flag)

    return joined, flag_short, flag_long, True


def adaptive_argument_flag(layout: "HelpLayout", arg: "Argument") -> str:
    """Return the flag column text for an adaptive-layout row."""
    flag, _, _, _ = layout._build_flag_parts_from_argument(arg)
    return flag


def build_styled_columns(
    layout: "HelpLayout",
    flag_short: str,
    flag_long: str,
    flag: str,
    *,
    is_option: bool,
    pos_width: int,
) -> dict[str, str]:
    """
    Build styled flag strings padded to their columns by visible width.

    Args:
        layout (HelpLayout): Layout providing flag styles and column widths.
        flag_short (str): Short flag text.
        flag_long (str): Long flag text.
        flag (str): Joined flag text.
        is_option (bool): Whether the argument is an option.
        pos_width (int): Width of the combined flag column.
    """
    style = layout.style
    short_styled = layout._style_flag_token(flag_short, style.flag_short) if flag_short else ""
    long_styled = layout._style_flag_token(flag_long, style.flag_long) if flag_long else ""

    if not is_option and flag:
        flag_styled = layout._style_flag_token(flag, style.flag_positional)
    else:
        styled_parts = [part for part in (short_styled, long_styled) if part]
        flag_styled = ", ".join(styled_parts) if styled_parts else flag

    return {
        "flag_short_styled": short_styled,
        "flag_long_styled": long_styled,
        "flag_styled": flag_styled,
        "flag_short_col": pad_visible(short_styled, layout.short_flag_width),
        "flag_long_col": pad_visible(long_styled, layout.long_flag_width),
        "flag_col": pad_visible(flag_styled if flag else "", pos_width),
    }


def pad_visible(text: str, width: int) -> str:
    """Right-pad text to ``width`` visible columns, ignoring ANSI sequences."""
    return f"{text}{' ' * max(0, width - ansi_len(text))}"


def build_extra(layout: "HelpLayout", arg: "Argument") -> str:
    """
    Build the bracketed type, choices, and default metadata for an argument.

    Args:
        layout (HelpLayout): Layout providing labels and styles.
        arg (Argument): Argument schema to render.
    """
    style = layout.style
    parts: list[str] = []
    default_added = False
    is_bool = is_boolean_argument(arg)
    shows_default = not arg.required and has_help_default(arg)

    if arg.type is not None and not is_bool:
        if arg.choices:
            param_info = layout.prefix_choices + styled_choices(arg, style)
            if shows_default:
                default_text = layout.prefix_default + apply_style(
                    format_argument_default(arg), style.default
                )
                param_info += ", " + default_text
                default_added = True
        else:
            type_str = format_type_for_help(type_for_argument_help(arg), style.type, theme=style)
            param_info = layout.prefix_type + type_str
        parts.append(param_info)

    if shows_default and not is_bool and not default_added:
        parts.append(", ")
        parts.append(
            layout.prefix_default + apply_style(format_argument_default(arg), style.default)
        )

    if not parts:
        return ""

    return f"[{''.join(parts)}]"


def build_argument_values(layout: "HelpLayout", arg: "Argument") -> dict[str, str]:
    """
    Build the template values for one argument row.

    Args:
        layout (HelpLayout): Layout providing flag, extra, and column hooks.
        arg (Argument): Argument schema to render.
    """
    style = layout.style
    flag, flag_short, flag_long, is_option = layout._build_flag_parts_from_argument(arg)

    is_bool = is_boolean_argument(arg)
    description = layout._format_doc_text(argument_help_text(arg))
    if description and not description.endswith(TERMINAL_PUNCTUATION) and is_bool:
        description += "."

    description = apply_style(description, style.description)

    default_raw = _help_default_text(arg)
    styled_default = apply_style(default_raw, style.default) if default_raw else ""
    pad = max(0, layout.default_field_width - ansi_len(styled_default))

    choices_str = styled_choices(arg, style) if arg.choices else ""
    choices_label = "choices:" if choices_str else ""
    choices_block = f" [{choices_label} {choices_str}]" if choices_str else ""

    arg_type_for_help = type_for_argument_help(arg)
    type_str = ""
    if arg_type_for_help is not None and not is_bool and not arg.choices:
        type_str = format_type_for_help(arg_type_for_help, style.type, theme=style)

    is_varargs = enum_matches(arg.value_shape, "LIST") and not is_option
    is_required = arg.required and not is_varargs

    values: dict[str, str] = {
        "flag": flag,
        "flag_short": flag_short,
        "flag_long": flag_long,
        "description": description,
        "type": type_str,
        "default": styled_default,
        "default_padded": f"{' ' * pad}{styled_default}",
        "choices": choices_str,
        "choices_label": choices_label,
        "choices_block": choices_block,
        "extra": layout._build_extra_from_argument(arg),
        "required": layout.required_indicator if is_required else "",
        "metavar": argument_metavar(arg),
    }

    values.update(layout._build_styled_columns(flag_short, flag_long, flag, is_option))

    return values


def format_argument_text(layout: "HelpLayout", arg: "Argument") -> str:
    """
    Render argument help text without a column template.

    Args:
        layout (HelpLayout): Layout providing labels, styles, and the extra hook.
        arg (Argument): Argument schema to render.
    """
    if arg.required and arg.type is None:
        return ""

    style = layout.style
    parts: list[str] = []
    if is_boolean_argument(arg):
        if arg.help:
            description = layout._format_doc_text(argument_help_text(arg))
            if not description.endswith(TERMINAL_PUNCTUATION):
                description += "."
            parts.append(apply_style(description, style.description))
    else:
        if arg.help:
            description = layout._format_doc_text(argument_help_text(arg))
            parts.append(f"{apply_style(description, style.description)} ")

        parts.append(layout._build_extra_from_argument(arg))

    text = "".join(parts)
    if not arg.required:
        return text
    if layout.required_indicator_pos == "left":
        return f"{layout.required_indicator} {text}"

    return f"{text} {layout.required_indicator}"


def format_argument_row(layout: "HelpLayout", arg: "Argument", indent: int) -> str:
    """
    Render one argument using the layout's option or positional template.

    Args:
        layout (HelpLayout): Layout providing templates and row hooks.
        arg (Argument): Argument schema to render.
        indent (int): Leading indent width in spaces.
    """
    template = layout.format_option if is_option_argument(arg) else layout.format_positional
    if not template:
        return format_argument_text(layout, arg)

    return format_templated_help_line(
        layout,
        template=template,
        values=layout._build_values_from_argument(arg),
        raw_description=layout._format_doc_text(argument_help_text(arg)),
        indent=indent,
        is_required=arg.required and not is_varargs_positional(arg),
        is_help_option=arg.is_help_action,
    )


__all__ = [
    "adaptive_argument_flag",
    "argument_metavar",
    "build_argument_values",
    "build_extra",
    "build_flag_parts",
    "build_styled_columns",
    "default_column_texts",
    "enum_matches",
    "format_argument_default",
    "format_argument_row",
    "format_argument_text",
    "format_choice",
    "format_metavar_token",
    "has_help_default",
    "is_boolean_argument",
    "is_option_argument",
    "is_varargs_positional",
    "pad_visible",
    "positional_metavar",
    "primary_boolean_flag",
    "styled_choices",
    "type_for_argument_help",
]
