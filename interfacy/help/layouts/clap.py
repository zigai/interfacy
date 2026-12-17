from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from stdl.st import TextStyle, ansi_len, with_style

from interfacy.help.colors import ClapColors
from interfacy.help.layouts.arguments import format_metavar_token, positional_metavar
from interfacy.help.layouts.base import HelpLayout
from interfacy.help.style import HelpStyle, has_style

if TYPE_CHECKING:  # pragma: no cover
    from interfacy.schema import Argument


@dataclass(kw_only=True)
class ClapLayout(HelpLayout):
    """Layout that mimics clap's default help output."""

    style: HelpStyle = field(default_factory=ClapColors)

    usage_prefix: str | None = "Usage: "
    section_title_map: dict[str, str] | None = field(
        default_factory=lambda: {
            "positional arguments": "Arguments",
            "optional arguments": "Options",
            "options": "Options",
            "global options": "Global Options",
            "subcommands": "Commands",
            "commands": "Commands",
            "commands:": "Commands",
        }
    )
    help_option_description: str = "Print help"
    compact_options_usage: bool = True
    parser_command_usage_suffix: str = "[OPTIONS] [COMMAND]"
    subcommand_usage_placeholder: str = "[COMMAND]"
    description_before_usage: bool = True
    choices_label_text: str = "possible values:"
    default_label_text: str = "default:"
    dashify_metavar: bool = True

    commands_title: str = "Commands:"
    required_indicator: str = ""
    include_metavar_in_flag_display: bool = True
    clear_metavar: bool = False
    doc_inline_code_mode: Literal["bold", "strip"] = "strip"

    pos_flag_width: int = 26
    column_gap: str = "  "
    no_description_gap: str = "  "
    collapse_gap_when_no_description: bool = False
    format_option: str | None = "{flag_col}{column_gap}{description}{extra}"
    format_positional: str | None = "{flag_col}{column_gap}{description}{extra}"
    layout_mode: Literal["auto", "adaptive", "template"] = "template"

    def format_usage_metavar(self, name: str, *, is_varargs: bool = False) -> str:
        return format_metavar_token(name, variadic=is_varargs)

    def _positional_metavar(self, arg: "Argument") -> str:
        return positional_metavar(arg, dashify=self.dashify_metavar)

    def _style_token(self, text: str, style: TextStyle | None) -> str:
        if not has_style(style) or style is None:
            return text

        return with_style(text, style)

    def _style_flag_token(self, flag: str, style: TextStyle) -> str:
        if not flag:
            return ""

        if " " not in flag or not flag.startswith("-"):
            return self._style_token(flag, style)

        head, separator, tail = flag.partition(" <")
        if not separator:
            head, separator, tail = flag.partition(" (")

        if not separator:
            return self._style_token(flag, style)

        placeholder_style = self.style.placeholder_style or self.style.flag_long

        return (
            f"{self._style_token(head, style)} "
            f"{self._style_token(separator[1:] + tail, placeholder_style)}"
        )

    def _apply_clap_spacing(self, values: dict[str, str]) -> dict[str, str]:
        desc = values.get("description", "")
        extra = values.get("extra", "")
        has_visible_description = ansi_len(desc) > 0

        if not has_visible_description:
            # Metadata-only rows should align to the standard help-text column.
            extra = extra.lstrip()
            if extra:
                if self.collapse_gap_when_no_description:
                    values["column_gap"] = self.no_description_gap
                else:
                    values["column_gap"] = self.column_gap
            else:
                values["column_gap"] = ""
        else:
            values["column_gap"] = self.column_gap

        values["extra"] = extra

        return values

    def _build_flag_parts_from_argument(self, arg: "Argument") -> tuple[str, str, str, bool]:
        if self._enum_matches(arg.kind, "OPTION"):
            return super()._build_flag_parts_from_argument(arg)

        name = self.format_usage_metavar(
            self._positional_metavar(arg),
            is_varargs=self._enum_matches(arg.value_shape, "LIST"),
        )
        if self._enum_matches(arg.value_shape, "TUPLE"):
            name = " ".join([name] * arg.cardinality.group_size)

        return name, "", "", False

    def _build_extra_from_argument(self, arg: "Argument") -> str:
        parts: list[str] = []
        if arg.choices:
            values = ", ".join(
                self._style_token(self._format_choice_for_help(choice), self.style.string)
                for choice in arg.choices
            )
            parts.append(f"[{self.choices_label_text} {values}]")

        if arg.env:
            env_label = self._style_token("env:", self.style.extra_data)
            env_value = self._style_token(arg.env, self.style.default)
            parts.append(f"[{env_label} {env_value}]")

        if self._arg_has_default(arg):
            label = self._style_token(self.default_label_text, self.style.extra_data)
            value = self._style_token(self._format_default_for_help(arg), self.style.default)
            parts.append(f"[{label} {value}]")

        return " " + " ".join(parts) if parts else ""

    def _build_values_from_argument(self, arg: "Argument") -> dict[str, str]:
        return self._apply_clap_spacing(super()._build_values_from_argument(arg))

    def _format_commands_title(self) -> str:
        return self._style_token(self.commands_title, self.style.section_heading_style)

    def _format_command_name_for_help(self, command_name: str) -> str:
        return self._style_token(
            command_name, self.style.command_name_style or self.style.flag_long
        )


__all__ = [
    "ClapLayout",
]
