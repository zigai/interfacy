from typing import Protocol, TextIO

from stdl.st import TextStyle, with_style


class HelpStyle(Protocol):
    """Structural contract for semantic styling of rendered help tokens."""

    type: TextStyle
    type_keyword: TextStyle
    type_bracket: TextStyle
    type_punctuation: TextStyle
    type_operator: TextStyle
    type_literal: TextStyle
    default: TextStyle
    description: TextStyle
    string: TextStyle
    extra_data: TextStyle
    flag_short: TextStyle
    flag_long: TextStyle
    flag_positional: TextStyle
    usage_style: TextStyle | None
    usage_text_style: TextStyle | None
    section_heading_style: TextStyle | None
    placeholder_style: TextStyle | None
    command_name_style: TextStyle | None


def has_style(style: TextStyle | None) -> bool:
    """Return whether a text style sets any color, background, or attribute."""
    return style is not None and (
        style.color is not None or style.background is not None or style.style is not None
    )


def apply_style(text: str, style: TextStyle | None, *, stream: TextIO | None = None) -> str:
    """Apply a text style only when it sets at least one ANSI attribute."""
    if not has_style(style) or style is None:
        return text

    return with_style(text, style, stream=stream)


__all__ = ["HelpStyle", "apply_style", "has_style"]
