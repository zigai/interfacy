from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from interfacy.help.colors import NoColor
from interfacy.help.formatting import format_default_for_help
from interfacy.help.layouts.arguments import argument_help_text
from interfacy.help.layouts.base import HelpLayout
from interfacy.help.style import HelpStyle

if TYPE_CHECKING:  # pragma: no cover
    from interfacy.schema import Argument


@dataclass(kw_only=True)
class StandardLayout(HelpLayout):
    """Default layout that follows the standard ``argparse`` help output."""

    style: HelpStyle = field(default_factory=NoColor)

    include_metavar_in_flag_display: bool = True
    required_indicator: str = ""
    clear_metavar: bool = False

    help_position: int | None = 24
    layout_mode: Literal["auto", "adaptive", "template"] = "adaptive"

    @staticmethod
    def _normalize_whitespace(text: str) -> str:
        return " ".join(text.split())

    @classmethod
    def _description_mentions_same_default(cls, description: str, default_text: str) -> bool:
        if not description or not default_text:
            return False

        normalized_description = cls._normalize_whitespace(description).lower()
        normalized_default = cls._normalize_whitespace(default_text).lower()
        if not normalized_default:
            return False

        return f"[default: {normalized_default}]" in normalized_description

    @classmethod
    def _description_mentions_same_choices(
        cls,
        description: str,
        choices_text: str,
    ) -> bool:
        if not description or not choices_text:
            return False

        normalized_description = cls._normalize_whitespace(description).lower()
        normalized_choices = cls._normalize_whitespace(choices_text).lower()
        return f"[choices: {normalized_choices}]" in normalized_description

    @classmethod
    def _with_default_sentence(
        cls,
        description: str,
        has_default: bool,
        default: Any,
        *,
        default_text: str | None = None,
    ) -> str:
        if not has_default:
            return description

        rendered_default = (
            default_text if default_text is not None else format_default_for_help(default)
        )

        if cls._description_mentions_same_default(description, rendered_default):
            return description

        default_block = f"[default: {rendered_default}]"
        if not description:
            return default_block

        return f"{description.rstrip()} {default_block}"

    @classmethod
    def _with_choices_block(
        cls,
        description: str,
        choices: Sequence[Any] | None,
    ) -> str:
        if not choices:
            return description

        choices_text = ", ".join(str(choice) for choice in choices)
        if cls._description_mentions_same_choices(description, choices_text):
            return description

        choices_block = f"[choices: {choices_text}]"
        if not description:
            return choices_block

        return f"{description.rstrip()} {choices_block}"

    @classmethod
    def _with_env_block(
        cls,
        description: str,
        env: str | None,
    ) -> str:
        if not env:
            return description

        if f"[env: {env.lower()}]" in cls._normalize_whitespace(description).lower():
            return description

        env_block = f"[env: {env}]"
        if not description:
            return env_block

        return f"{description.rstrip()} {env_block}"

    def format_argument(
        self,
        arg: "Argument",
        indent: int = 2,  # noqa: ARG002 - API compatibility
    ) -> str:
        description = self.format_description(argument_help_text(arg))
        choices = (
            [self._format_choice_for_help(choice) for choice in arg.choices]
            if arg.choices
            else None
        )
        description = self._with_choices_block(description, choices)
        description = self._with_env_block(description, arg.env)
        has_default = self._arg_has_default(arg)
        default_value = arg.argument_default.value

        return self._with_default_sentence(
            description,
            has_default,
            default_value,
            default_text=self._format_default_for_help(arg) if has_default else None,
        )


__all__ = [
    "StandardLayout",
]
