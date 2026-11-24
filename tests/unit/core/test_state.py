from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from interfacy import CommandGroup, Interfacy
from interfacy.core.settings import CoreSettings
from interfacy.declarations.options import CommandOverrides
from interfacy.exceptions import ConfigurationError, DuplicateCommandError
from interfacy.plugins import InterfacyPlugin
from tests.fixtures.help import render_help

BOOLEAN_SETTINGS = (
    "print_result",
    "tab_completion",
    "full_error_traceback",
    "allow_args_from_file",
    "allow_option_prefixes",
    "include_inherited_methods",
    "include_protected_methods",
    "include_private_methods",
    "include_staticmethods",
    "include_classmethods",
    "silent_interrupt",
    "expand_model_params",
)
BOOLEAN_OVERRIDES = (
    "include_inherited_methods",
    "include_protected_methods",
    "include_private_methods",
    "include_staticmethods",
    "include_classmethods",
    "expand_model_params",
)


@pytest.mark.parametrize("name", BOOLEAN_SETTINGS)
@pytest.mark.parametrize("value", ["false", "true", 0, 1, None])
def test_boolean_settings_reject_invalid_construction(name: str, value: Any) -> None:
    with pytest.raises(ConfigurationError, match=rf"{name} must be a bool"):
        CoreSettings(**{name: value})

    with pytest.raises(ConfigurationError, match=rf"{name} must be a bool"):
        Interfacy(**{name: value})


@pytest.mark.parametrize("name", BOOLEAN_SETTINGS)
@pytest.mark.parametrize("value", [True, False])
def test_boolean_settings_preserve_values(name: str, value: bool) -> None:
    settings = CoreSettings(**{name: value})
    assert getattr(settings, name) is value

    parser = Interfacy(**{name: not value})
    parser.apply_setup(**{name: value})
    assert getattr(parser._core.settings, name) is value


@pytest.mark.parametrize("name", BOOLEAN_OVERRIDES)
@pytest.mark.parametrize("value", ["false", "true", 0, 1])
def test_boolean_command_overrides_reject_invalid_construction(name: str, value: Any) -> None:
    with pytest.raises(ConfigurationError, match=rf"{name} must be a bool"):
        CommandOverrides(**{name: value})


@pytest.mark.parametrize("name", BOOLEAN_OVERRIDES)
@pytest.mark.parametrize("value", [True, False, None])
def test_boolean_command_overrides_preserve_values(name: str, value: bool | None) -> None:
    assert getattr(CommandOverrides(**{name: value}), name) is value


@pytest.mark.parametrize("name", BOOLEAN_SETTINGS)
@pytest.mark.parametrize("value", ["false", "true", 0, 1, None])
def test_invalid_boolean_update_leaves_state_unchanged(name: str, value: Any) -> None:
    def command() -> str:
        return "result"

    parser = Interfacy(**{name: False})
    parser.add_command(command)
    parser.build_parser()
    settings = parser._core.settings
    snapshot = vars(settings).copy()
    type_parser = parser.type_parser

    with pytest.raises(ConfigurationError, match=name):
        parser.apply_setup(**{name: value, "help_position": 5})

    assert parser._core.settings is settings
    assert vars(settings) == snapshot
    assert parser.type_parser is type_parser
    assert parser.invoke(args=[]) == "result"


@pytest.fixture(params=["argparse", "click"])
def parser(request: pytest.FixtureRequest) -> Interfacy:
    if request.param == "click":
        pytest.importorskip("click")

    return Interfacy(backend=request.param)


def test_rebuilt_group_replaces_compiled_parser_and_executes_new_command(parser: Interfacy) -> None:
    def first() -> str:
        return "first"

    def second() -> str:
        return "second"

    group = CommandGroup("tools").add_command(first)
    parser.add_group(group)
    parser.build_parser()

    group.add_command(second)

    assert parser.invoke(args=["tools", "second"]) == "second"


def test_schema_plugin_change_invalidates_cached_backend(parser: Interfacy) -> None:
    class DescriptionPlugin(InterfacyPlugin):
        description = "first description"

        def transform_schema(self, context, schema):
            schema.raw_description = self.description
            return schema

    def command() -> None:
        return None

    plugin = DescriptionPlugin()
    parser.add_plugin(plugin)
    parser.add_command(command)
    assert "first description" in render_help(parser)

    plugin.description = "second description"

    assert "second description" in render_help(parser)


def test_cache_accepts_cyclic_user_dataclass_default(parser: Interfacy) -> None:
    @dataclass
    class Default:
        child: Any = None

    default = Default()
    default.child = default

    def command(value: Default = default) -> bool:
        return value is default

    parser.apply_setup(expand_model_params=False)
    parser.add_type_parser(Default, lambda value: default)
    parser.add_command(command)

    parser.build_parser()
    assert parser.invoke(args=[]) is True


@pytest.mark.parametrize(
    "invalid_options",
    [{"method_skips": "bad"}, {"model_expansion_max_depth": 0}, {"pipe_targets": []}],
)
def test_failed_registration_restores_names_commands_pipes_and_cache(
    parser: Interfacy,
    invalid_options: dict[str, Any],
) -> None:
    def persistent() -> str:
        return "persistent"

    def new_command() -> str:
        return "new"

    parser.add_command(persistent)
    parser.build_parser()

    with pytest.raises(ConfigurationError):
        parser.add_command(new_command, aliases=["new-alias"], **invalid_options)

    assert [command.canonical_name for command in parser.get_commands()] == ["persistent"]
    assert parser.invoke(args=[]) == "persistent"

    parser.add_command(new_command, aliases=["new-alias"])
    assert parser.invoke(args=["new-alias"]) == "new"
    assert parser.invoke(args=["persistent"]) == "persistent"


def test_failed_group_build_restores_translation_and_group_name(parser: Interfacy) -> None:
    def leaf() -> str:
        return "ok"

    invalid = CommandGroup("new_tools")
    invalid.add_command(leaf, name="foo_bar")
    invalid.add_command(leaf, name="foo-bar")

    with pytest.raises(DuplicateCommandError):
        parser.add_group(invalid, aliases=["tools-alias"])

    assert parser.get_commands() == []

    valid = CommandGroup("new_tools").add_command(leaf)
    parser.add_group(valid, aliases=["tools-alias"])
    assert parser.invoke(args=["tools-alias", "leaf"]) == "ok"


def test_late_ancestor_list_keeps_cli_priority_and_converts_once(
    parser: Interfacy,
    pipe_stdin: Callable[[str], None],
) -> None:
    defaults = [7]
    converted: list[str] = []

    class Tool:
        def __init__(self, values: list[int] = defaults) -> None:
            self.values = values

        def show(self) -> list[int]:
            return self.values

    def convert(value: str) -> int:
        converted.append(value)
        return int(value)

    parser.add_type_parser(int, convert)
    parser.add_command(Tool, pipe_targets="values")
    pipe_stdin("9")
    assert parser.invoke(args=["show", "--values", "7"]) == [7]
    assert converted.count("7") == 1

    pipe_stdin("9")
    assert parser.invoke(args=["show"]) == [9]


def test_variadic_parent_option_before_subcommand_preserves_subcommand(
    parser: Interfacy,
) -> None:
    defaults = [1]

    class Tool:
        def __init__(self, values: list[int] = defaults) -> None:
            self.values = list(values)

        def show(self, other: str = "n") -> tuple[list[int], str]:
            return self.values, other

    parser.add_command(Tool)
    assert parser.invoke(args=["--values", "1", "show"]) == ([1], "n")
    assert parser.invoke(args=["--values", "1", "2", "show"]) == ([1, 2], "n")
    assert parser.invoke(args=["--values=1", "show"]) == ([1], "n")


def test_scoped_invoke_restores_type_parsers_after_inline_plugin_setup(
    parser: Interfacy,
) -> None:
    class Marker:
        def __init__(self, raw: str) -> None:
            self.raw = raw

    class AddTypePlugin(InterfacyPlugin):
        name = "add-type-inline-plugin"

        def configure(self, context) -> None:
            context.register_type_parser(Marker, Marker)

    def trigger(x: int) -> int:
        parser.apply_setup(plugins=[AddTypePlugin()])
        return x

    assert Marker not in parser.type_parser.parsers
    assert parser.invoke(trigger, args=["1"]) == 1
    assert Marker not in parser.type_parser.parsers


@pytest.mark.parametrize("depth", [0, True, "2"])
def test_constructor_rejects_invalid_model_expansion_max_depth(depth: object) -> None:
    with pytest.raises(ConfigurationError, match="model_expansion_max_depth"):
        Interfacy(model_expansion_max_depth=depth)  # type: ignore[arg-type]
