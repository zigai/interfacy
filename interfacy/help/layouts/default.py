from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from stdl.st import ansi_len, with_style

from interfacy.help.formatting import format_default_for_help, format_type_for_help
from interfacy.help.layouts.base import HelpLayout

if TYPE_CHECKING:  # pragma: no cover
    from interfacy.schema import Argument


@dataclass(kw_only=True)
class InterfacyLayout(HelpLayout):
    """Interfacy-branded template layout."""

    pos_flag_width: int = 24

    column_gap: str = "    "
    format_option: str | None = "{flag_col}{column_gap}{description}{extra}"
    format_positional: str | None = "{flag_col}{column_gap}{description}{extra}"
    include_metavar_in_flag_display: bool = False
    layout_mode: Literal["auto", "adaptive", "template"] = "template"
    required_indicator: str = "(*)"

    def _apply_interfacy_columns(self, values: dict[str, str]) -> dict[str, str]:
        values["column_gap"] = self.column_gap
        extra = values.get("extra", "")
        description = values.get("description", "")
        has_visible_description = ansi_len(description) > 0
        if extra:
            values["extra"] = f" {extra}" if has_visible_description else extra
        else:
            values["extra"] = ""

        return values

    def _build_values_from_argument(self, arg: "Argument") -> dict[str, str]:
        return self._apply_interfacy_columns(super()._build_values_from_argument(arg))

    def _build_extra_from_argument(self, arg: "Argument") -> str:
        parts: list[str] = []
        if arg.choices:
            choices = ", ".join(
                with_style(self._format_choice_for_help(choice), self.style.string)
                for choice in arg.choices
            )
            parts.append(self.prefix_choices + choices)
        elif arg.type is not None and not self._arg_is_bool(arg):
            type_str = format_type_for_help(
                self._type_for_argument_help(arg), self.style.type, theme=self.style
            )
            parts.append(self.prefix_type + type_str)

        if self._arg_has_default(arg):
            default_text = with_style(
                format_default_for_help(arg.argument_default.value), self.style.default
            )
            parts.append(self.prefix_default + default_text)

        return f"[{', '.join(parts)}]" if parts else ""


__all__ = [
    "InterfacyLayout",
]
