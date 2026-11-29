from __future__ import annotations

from collections.abc import Callable
from typing import Any

import strto
from objinspect.typing import type_name
from strto import StrToTypeParser

_EXPECTED_VALUES = {"int": "an integer", "float": "a number", "str": "text"}


def build_default_type_parser(
    from_file: bool = True,
    *,
    allow_class_init: bool = False,
) -> StrToTypeParser:
    """
    Build Interfacy's default ``StrToTypeParser``.

    This mirrors ``strto.get_parser()`` except that ``list`` is intentionally omitted because
    Interfacy handles list-like arguments itself.
    """
    parser = strto.get_parser(from_file=from_file, allow_class_init=allow_class_init)
    _ = parser.parsers.pop(list, None)

    return parser


def _safe_type_name(target: Any) -> str:
    try:
        return type_name(target)
    except (AttributeError, TypeError, ValueError):
        return str(target)


def callable_type_name(value: Any, *, fallback: str = "value") -> str:
    """
    Return a readable type name for a parser callable.

    Args:
        value (Any): Parser callable, type, or partial wrapping a type.
        fallback (str): Name returned when ``value`` is None.
    """
    if value is None:
        return fallback

    name = getattr(value, "__name__", None)
    if isinstance(name, str) and name:
        return name

    parsed_type = getattr(value, "_t", None)
    if parsed_type is not None:
        return _safe_type_name(parsed_type)

    keywords = getattr(value, "keywords", None)
    if isinstance(keywords, dict) and keywords.get("t") is not None:
        return _safe_type_name(keywords["t"])

    return _safe_type_name(value)


def expected_value_description(parse_func: Callable[[str], Any] | None) -> str:
    """
    Describe the value a parser callable accepts, for invalid-value diagnostics.

    Args:
        parse_func (Callable[[str], Any] | None): Parser callable of an argument.
    """
    return _EXPECTED_VALUES.get(callable_type_name(parse_func), "a valid value")


__all__ = ["build_default_type_parser", "callable_type_name", "expected_value_description"]
