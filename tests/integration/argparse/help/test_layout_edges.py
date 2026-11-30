from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from enum import Enum, StrEnum
from pathlib import Path, PurePath
from typing import Annotated, Literal, Optional

import pytest

from interfacy import BooleanMode, Interfacy, Param, params
from interfacy.common.terminal import strip_ansi
from interfacy.help import (
    Aligned,
    AlignedTyped,
    ArgparseLayout,
    ClapLayout,
    HelpLayout,
    InterfacyLayout,
    StandardLayout,
)
from interfacy.schema.nodes import (
    Argument,
    ArgumentDefault,
    ArgumentKind,
    BooleanBehavior,
    ValueShape,
)
from interfacy.schema.values import ValueCardinality
from tests.fixtures.help import render_help
from tests.fixtures.terminal import freeze_terminal


def make_argument(
    *,
    name: str,
    flags: tuple[str, ...],
    kind: ArgumentKind = ArgumentKind.OPTION,
    value_shape: ValueShape = ValueShape.SINGLE,
    required: bool = False,
    default: object = None,
    help_text: str | None = None,
    type_: type | None = str,
    choices: tuple[object, ...] | None = None,
    boolean_behavior: BooleanBehavior | None = None,
    is_help_action: bool = False,
) -> Argument:
    if value_shape is ValueShape.FLAG:
        cardinality = ValueCardinality(0, 0, 0)
    else:
        cardinality = ValueCardinality(1 if required else 0, 1, 1)

    return Argument(
        name=name,
        display_name=name,
        kind=kind,
        value_shape=value_shape,
        flags=flags,
        required=required,
        cardinality=cardinality,
        argument_default=ArgumentDefault.present(default),
        help=help_text,
        type=type_,
        parser=None,
        choices=choices,
        boolean_behavior=boolean_behavior,
        is_help_action=is_help_action,
    )


def test_schema_argument_legacy_required_untyped_positional_has_no_help() -> None:
    layout = HelpLayout(format_positional=None, format_option=None)
    arg = make_argument(
        name="path",
        flags=("path",),
        kind=ArgumentKind.POSITIONAL,
        required=True,
        type_=None,
        help_text="Path value.",
    )

    assert layout.format_argument(arg) == ""


def test_schema_argument_legacy_bool_adds_sentence_punctuation() -> None:
    layout = HelpLayout(format_positional=None, format_option=None)
    arg = make_argument(
        name="verbose",
        flags=("--verbose",),
        value_shape=ValueShape.FLAG,
        default=False,
        help_text="Enable verbose mode",
        type_=None,
        boolean_behavior=BooleanBehavior(
            positive_flags=("--verbose",),
            negative_flags=("--no-verbose",),
            default=False,
            mode=BooleanMode.DUAL,
        ),
    )

    assert strip_ansi(layout.format_argument(arg)).endswith("Enable verbose mode.")


def test_schema_argument_choices_with_default_render_once() -> None:
    layout = InterfacyLayout()
    arg = make_argument(
        name="mode",
        flags=("--mode",),
        required=False,
        default="safe",
        help_text="Execution mode.",
        type_=str,
        choices=("fast", "safe"),
    )

    rendered = strip_ansi(layout.format_argument(arg))

    assert "choices:" in rendered
    assert "fast, safe" in rendered
    assert rendered.count("default=safe") == 1


class Color(Enum):
    RED = "red"
    BLUE = "blue"


def test_schema_argument_enum_choice_uses_value_for_argparse_layout() -> None:
    layout = ArgparseLayout()
    arg = make_argument(
        name="color",
        flags=("--color",),
        default=Color.RED,
        type_=Color,
        choices=(Color.RED, Color.BLUE),
    )

    rendered = strip_ansi(layout.format_argument(arg))

    assert "red" in rendered
    assert "blue" in rendered
    assert "Color.RED" not in rendered


def test_schema_help_action_suppresses_bool_default() -> None:
    layout = InterfacyLayout()
    arg = make_argument(
        name="help",
        flags=("-h", "--help"),
        value_shape=ValueShape.FLAG,
        default=argparse.SUPPRESS,
        help_text="Show help.",
        type_=None,
        boolean_behavior=BooleanBehavior(
            positive_flags=("-h", "--help"),
            negative_flags=(),
            default=argparse.SUPPRESS,
            mode=BooleanMode.POSITIVE_ONLY,
        ),
        is_help_action=True,
    )

    rendered = strip_ansi(layout.format_argument(arg))

    assert "Show help." in rendered
    assert "default" not in rendered


@pytest.mark.parametrize(("layout_cls", "show_type"), [(Aligned, False), (AlignedTyped, True)])
def test_aligned_presets_keep_template_and_constructor_customization(
    layout_cls: type[Aligned | AlignedTyped],
    show_type: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    freeze_terminal(monkeypatch, 120)
    layout = layout_cls(short_flag_width=8, long_flag_width=20, default_field_width=9)
    argument = make_argument(
        name="count",
        flags=("-c", "--count"),
        type_=int,
        default=2,
        help_text="Number of items.",
    )

    rendered = strip_ansi(layout.format_argument(argument))

    assert rendered.startswith(f"{'-c':<8}{'--count':<20}[{'2':>9}] Number of items.")
    assert ("[type: int]" in rendered) is show_type


@dataclass
class ExpandableSettings:
    enabled: bool = False


DEFAULT_EXPANDABLE_SETTINGS = ExpandableSettings()


def run_with_expandable_settings(
    settings: ExpandableSettings = DEFAULT_EXPANDABLE_SETTINGS,
) -> None:
    return None


def test_layout_constructor_rejects_unknown_setting_kwargs() -> None:
    with pytest.raises(TypeError, match="unexpected keyword argument 'unknown_layout_setting'"):
        ArgparseLayout(unknown_layout_setting=True)


def test_interfacy_layout_does_not_add_extra_leading_space_for_ansi_only_description() -> None:
    layout = InterfacyLayout()
    values = {
        "description": "\x1b[38;5;15m\x1b[0m",
        "extra": "[default=3, type: int]",
    }
    applied = layout._apply_interfacy_columns(values)
    assert applied["extra"] == "[default=3, type: int]"


@pytest.mark.parametrize("layout_cls", [Aligned, AlignedTyped])
def test_aligned_family_hides_true_default_for_negative_boolean_flags(
    layout_cls: type[Aligned | AlignedTyped],
) -> None:
    def compress_like(*, recursive: bool = True) -> None:
        return None

    parser = Interfacy(backend="argparse", help_layout=layout_cls(), print_result=False)
    parser.add_command(compress_like)
    help_text = re.sub(r"\x1b\[[0-9;]*m", "", parser.build_parser().format_help())

    recursive_line = next(
        line
        for line in help_text.splitlines()
        if line.lstrip().startswith("-") and "--no-recursive" in line
    )
    assert "true" not in recursive_line.lower()
    assert "[" not in recursive_line


@pytest.mark.parametrize("layout_cls", [Aligned, AlignedTyped])
def test_aligned_family_omits_suppressed_boolean_default_for_model_expansion(
    layout_cls: type[Aligned | AlignedTyped],
) -> None:
    parser = Interfacy(backend="argparse", help_layout=layout_cls(), print_result=False)
    parser.add_command(run_with_expandable_settings)
    help_text = re.sub(r"\x1b\[[0-9;]*m", "", parser.build_parser().format_help())
    assert re.search(r"--settings[._-]?enabled", help_text)
    assert re.search(r"--settings[._-]?enabled\s+enabled", help_text)
    assert "true" not in help_text.lower()


@pytest.mark.parametrize("layout_cls", [Aligned, AlignedTyped])
def test_aligned_family_hides_false_default_for_positive_boolean_flags(
    layout_cls: type[Aligned | AlignedTyped],
) -> None:
    def pull_all_like(*, quiet: bool = False) -> None:
        return None

    parser = Interfacy(backend="argparse", help_layout=layout_cls(), print_result=False)
    parser.add_command(pull_all_like)
    help_text = re.sub(r"\x1b\[[0-9;]*m", "", parser.build_parser().format_help())

    quiet_line = next(
        line
        for line in help_text.splitlines()
        if line.lstrip().startswith("-") and "--quiet" in line
    )
    assert "[" not in quiet_line


class ShortFormat(Enum):
    JSON = "json"
    TABLE = "table"


class ManyChoices(Enum):
    ALPHA = "alpha"
    BETA = "beta"
    GAMMA = "gamma"
    DELTA = "delta"
    EPSILON = "epsilon"


class NumericFormat(Enum):
    SMALL = 1
    LARGE = 2


class CollidingFormat(StrEnum):
    FIRST = "SECOND"
    SECOND = "other"


class NameFirstFormat(Enum):
    FIRST = "SECOND"
    SECOND = "other"


class Port(int):
    pass


@pytest.mark.parametrize("layout_cls", [StandardLayout, ClapLayout, ArgparseLayout])
def test_semantic_metavars_and_explicit_casing(
    layout_cls: type[StandardLayout | ClapLayout | ArgparseLayout],
) -> None:
    @params(
        custom_lower=Param(metavar="path"),
        custom_range=Param(metavar="<1-32>"),
        bare_range=Param(metavar="1-32"),
        custom_upper=Param(metavar="HOST:PORT"),
    )
    def run(
        *,
        config: Path | None = None,
        pure: PurePath | None = None,
        annotated: Annotated[Optional[Path], "metadata"] = None,  # noqa: UP045
        count: int = 3,
        ratio: float = 0.5,
        host: str = "localhost",
        fmt: ShortFormat = ShortFormat.TABLE,
        mode: Literal["fast", "safe"] = "fast",
        many: ManyChoices = ManyChoices.ALPHA,
        numbers: NumericFormat = NumericFormat.SMALL,
        literal: Literal[1, True, "off"] = "off",
        files: list[Path] | None = None,
        tags: list[str] | None = None,
        raw=None,
        bare_range: int = 4,
        custom_lower: str = "a",
        custom_range: int = 4,
        custom_upper: str = "127.0.0.1:8080",
        verbose: bool = False,
        color: bool = True,
    ) -> None:
        pass

    parser = Interfacy(backend="argparse", help_layout=layout_cls(), auto_short_flags=False)
    parser.add_command(run)
    help_text = strip_ansi(parser.build_parser().format_help())

    assert "--config <path>" in help_text
    assert "--pure <path>" in help_text
    assert "--annotated <path>" in help_text
    assert "--count <int>" in help_text
    assert "--ratio <float>" in help_text
    assert "--host <string>" in help_text
    assert "--fmt <json|table>" in help_text
    assert "--mode <fast|safe>" in help_text
    assert "--many <choice>" in help_text
    assert "--numbers <SMALL|LARGE>" in help_text
    assert "--literal <1|True|off>" in help_text
    assert "--files <path...>" in help_text
    assert "--tags <string...>" in help_text
    assert "--raw <value>" in help_text
    assert "--custom-lower <path>" in help_text
    assert "--custom-range <1-32>" in help_text
    assert "--bare-range <1-32>" in help_text
    assert "--custom-upper <HOST:PORT>" in help_text
    assert "--host HOST" not in help_text
    assert "--config CONFIG" not in help_text
    assert "--verbose <" not in help_text
    assert "--no-color <" not in help_text


@pytest.mark.parametrize("backend", ["argparse", "click"])
@pytest.mark.parametrize("layout_cls", [StandardLayout, ClapLayout, ArgparseLayout])
def test_metavars_match_value_token_boundaries_and_preserve_authored_positionals(
    backend: Literal["argparse", "click"],
    layout_cls: type[StandardLayout | ClapLayout | ArgparseLayout],
) -> None:
    @params(target=Param(metavar="target_ID"), limits=Param(kind="option"))
    def command(
        target: str,
        *,
        limits: tuple[int, str],
        counts: set[int] | None = None,
        parts: tuple[str, ...] | None = None,
        pairs: list[tuple[int, str]] | None = None,
        port: Port | None = None,
    ) -> tuple[
        str,
        tuple[int, str],
        set[int] | None,
        tuple[str, ...] | None,
        list[tuple[int, str]] | None,
        Port | None,
    ]:
        return target, limits, counts, parts, pairs, port

    app = Interfacy(backend=backend, help_layout=layout_cls(), auto_short_flags=False)
    app.add_type_parser(Port, lambda text: Port(text.removeprefix("p")))
    app.add_command(command)
    help_text = render_help(app)
    expected_target = "<target_ID>" if layout_cls is ClapLayout else "target_ID"
    usage = help_text.split("\n\n", 1)[0]
    assert "--limits <int> <string>" in usage
    assert usage.split()[-1] == expected_target
    assert f"\n  {expected_target}\n" in help_text
    assert "\n  --limits <int> <string>\n" in help_text
    assert "\n  --counts <int,...>\n" in help_text
    assert "\n  --parts <string,...>\n" in help_text
    assert "\n  --pairs (<int> <string>)...\n" in help_text
    assert "\n  --port <value>\n" in help_text
    assert app.invoke(
        args=[
            "example",
            "--limits",
            "4",
            "four",
            "--counts",
            "1,2",
            "--parts",
            "a,b",
            "--pairs",
            "7",
            "seven",
            "8",
            "eight",
            "--port",
            "p8080",
        ]
    ) == ("example", (4, "four"), {1, 2}, ("a", "b"), [(7, "seven"), (8, "eight")], Port(8080))


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_enum_metavars_advertise_tokens_that_select_every_member(
    backend: Literal["argparse", "click"],
) -> None:
    def command(
        *,
        value_first: CollidingFormat = CollidingFormat.FIRST,
        name_first: NameFirstFormat = NameFirstFormat.FIRST,
    ) -> tuple[CollidingFormat, NameFirstFormat]:
        return value_first, name_first

    app = Interfacy(backend=backend, auto_short_flags=False)
    app.add_command(command)
    help_text = render_help(app)
    assert "--value-first <SECOND|other>" in help_text
    assert "--name-first <FIRST|other>" in help_text
    assert app.invoke(args=["--value-first", "SECOND", "--name-first", "FIRST"]) == (
        CollidingFormat.FIRST,
        NameFirstFormat.FIRST,
    )
    assert app.invoke(args=["--value-first", "other", "--name-first", "other"]) == (
        CollidingFormat.SECOND,
        NameFirstFormat.SECOND,
    )


@pytest.mark.parametrize("layout_cls", [StandardLayout, ClapLayout, ArgparseLayout])
def test_suppresses_noisy_defaults_and_renders_meaningful_defaults_last(
    layout_cls: type[StandardLayout | ClapLayout | ArgparseLayout],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    freeze_terminal(monkeypatch, 140)

    def demo(
        *,
        color: bool = True,
        trace: bool | None = None,
        verbose: bool = False,
        prefix: str = "",
        timeout: int = 30,
        retries: int = 0,
        offset: float = 0.0,
        names: list[str] = [],  # noqa: B006
        fmt: Literal["json", "table"] = "table",
    ) -> None:
        """Demo command.

        Args:
            color: Enable color output.
            trace: Enable tracing.
            verbose: Enable verbose logging.
            prefix: Optional label prefix.
            timeout: Request timeout in seconds.
            retries: Retry count.
            offset: Start offset.
            names: Included names.
            fmt: Output format.
        """

    parser = Interfacy(backend="argparse", help_layout=layout_cls(), auto_short_flags=False)
    parser.add_command(demo)
    help_text = strip_ansi(parser.build_parser().format_help())
    lines = help_text.splitlines()

    def option_line(flag: str) -> str:
        return next(line for line in lines if line.lstrip().startswith(flag))

    assert "--trace, --no-trace" in option_line("--trace")

    for flag in ("--no-color", "--verbose", "--trace", "--prefix"):
        assert "default" not in option_line(flag).lower()

    defaults = {
        "--timeout": "30",
        "--retries": "0",
        "--offset": "0.0",
        "--names": "[]",
        "--fmt": "table",
    }
    for flag, default in defaults.items():
        suffix = (
            f"Defaults to {default}." if layout_cls is ArgparseLayout else f"[default: {default}]"
        )
        assert option_line(flag).rstrip().endswith(suffix)

    choices = {
        StandardLayout: "[choices: json, table] [default: table]",
        ClapLayout: "[possible values: json, table] [default: table]",
        ArgparseLayout: "Choices: json, table. Defaults to table.",
    }
    assert option_line("--fmt").rstrip().endswith(choices[layout_cls])


@pytest.mark.parametrize(
    "layout_cls", [StandardLayout, ClapLayout, InterfacyLayout, ArgparseLayout]
)
def test_command_aliases_render_comma_separated_across_layouts(
    layout_cls: type[StandardLayout | ClapLayout | InterfacyLayout | ArgparseLayout],
) -> None:
    def sources() -> None:
        """Manage sources."""

    def sync() -> None:
        """Sync targets."""

    parser = Interfacy(backend="argparse", help_layout=layout_cls())
    parser.add_command(sources, aliases=("source", "src"))
    parser.add_command(sync)
    help_text = strip_ansi(parser.build_parser().format_help())

    assert "sources, source, src" in help_text
    assert "sources (source" not in help_text


@pytest.mark.parametrize("layout_cls", [StandardLayout, ArgparseLayout])
def test_no_color_layouts_emit_no_ansi_for_flags_or_commands_on_tty(
    layout_cls: type[StandardLayout | ArgparseLayout],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import stdl.st

    monkeypatch.setattr(stdl.st, "color_enabled", lambda _stream=None: True)

    def build(*, target: str = "debug") -> None:
        """Build the project.

        Args:
            target: Target build profile.
        """

    def check() -> None:
        """Check project status."""

    parser = Interfacy(backend="argparse", help_layout=layout_cls(), auto_short_flags=False)
    parser.add_command(build)
    parser.add_command(check)
    help_text = parser.build_parser().format_help()

    assert "\x1b[" not in help_text
    assert "\n  build " in help_text
    assert "\n  check " in help_text


@pytest.mark.parametrize(
    ("layout_cls", "expected_default"),
    [
        (StandardLayout, "[default: current directory]"),
        (ClapLayout, "[default: current directory]"),
        (ArgparseLayout, "Defaults to current directory."),
        (InterfacyLayout, "default=current directory"),
        (Aligned, "[current directory]"),
    ],
)
def test_param_default_text_renders_without_changing_parsed_default(
    layout_cls: type[StandardLayout | ClapLayout | ArgparseLayout | InterfacyLayout | Aligned],
    expected_default: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    freeze_terminal(monkeypatch, 140)

    @params(root=Param(short="r", metavar="path", default_text="current directory"))
    def inspect_repo(
        *,
        root: Path | None = None,
        no_config: bool = False,
    ) -> tuple[Path | None, bool]:
        """Inspect a repository.

        Args:
            root: Project directory inside a git repository.
            no_config: Ignore configuration files.
        """
        return root, no_config

    parser = Interfacy(backend="argparse", help_layout=layout_cls(), auto_short_flags=False)
    parser.add_command(inspect_repo)
    help_text = strip_ansi(parser.build_parser().format_help())
    lines = help_text.splitlines()
    root_line = next(line for line in lines if "--root" in line)
    no_config_line = next(line for line in lines if "--no-config" in line)

    assert expected_default in root_line
    assert "default" not in no_config_line.lower()
    assert parser.invoke(args=[]) == (None, False)


def test_param_default_text_validates_value() -> None:
    from interfacy.exceptions import ConfigurationError

    with pytest.raises(ConfigurationError, match=r"Param\.default_text must not be empty"):
        Param(default_text="   ")

    with pytest.raises(ConfigurationError, match=r"Param\.default_text must be a string or None"):
        Param(default_text=123)  # type: ignore[arg-type]


def test_standard_layout_aligns_options_and_commands_to_one_gutter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from interfacy import CommandGroup

    freeze_terminal(monkeypatch, 120)

    def root_args(*, generate_completion: Literal["bash", "zsh", "fish"] | None = None) -> None:
        """Root args.

        Args:
            generate_completion: Print shell completion script.
        """

    def doctor() -> None:
        """Check setup."""

    group = CommandGroup("tool", description="Manage releases.")
    group.with_args(root_args)
    group.add_command(doctor)

    parser = Interfacy(backend="argparse", help_layout=StandardLayout(), auto_short_flags=False)
    parser.add_group(group)
    help_text = strip_ansi(parser.build_parser().format_help())
    lines = help_text.splitlines()
    flag_line = next(line for line in lines if line.lstrip().startswith("--generate-completion"))
    cmd_line = next(line for line in lines if line.lstrip().startswith("doctor"))

    assert flag_line.index("Print shell") == cmd_line.index("Check setup.")
