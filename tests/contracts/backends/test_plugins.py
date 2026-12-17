from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from interfacy import CommandGroup, Interfacy
from interfacy.exceptions import ConfigurationError, DuplicatePluginError, UsageError
from interfacy.help import DiagnosticContent, DiagnosticResult, HelpContent, HelpSection
from interfacy.naming import DefaultFlagStrategy
from interfacy.plugins import (
    AfterParseContext,
    BeforeParseContext,
    DiagnosticHookContext,
    HelpHookContext,
    InterfacyPlugin,
    ParseFailureKind,
    ProvideArgumentValues,
    SchemaDescriptor,
)
from tests.fixtures.plugins import (
    ArgparseAccessPlugin,
    ImmutableContextPlugin,
    MarkerPlugin,
    SchemaMetadataPlugin,
)


def _keyword_only_name(*, name: str) -> str:
    return name


def _two_keyword_only_values(*, first: str, second: str) -> tuple[str, str]:
    return first, second


class Worker:
    def ping(self) -> str:
        return "pong"


def test_constructor_and_apply_setup_register_plugins() -> None:
    plugin = MarkerPlugin()
    parser = Interfacy(
        backend="argparse",
        print_result=False,
        plugins=[plugin],
    )

    assert plugin.configured is True

    with pytest.raises(DuplicatePluginError):
        parser.add_plugin(MarkerPlugin())


def test_apply_setup_adds_plugins_after_construction() -> None:
    parser = Interfacy(backend="argparse", print_result=False)
    plugin = MarkerPlugin()

    parser.apply_setup(plugins=[plugin])

    assert plugin.configured is True


def test_plugin_context_metadata_is_immutable() -> None:
    parser = Interfacy(
        backend="argparse",
    )
    parser.metadata["nested"] = {"values": ["original"]}

    parser.add_plugin(ImmutableContextPlugin())

    assert parser.metadata == {"nested": {"values": ["original"]}}


def test_backend_plugin_receives_native_parser_context() -> None:
    parser = Interfacy(backend="argparse")
    parser.add_command(_keyword_only_name)
    native_parser = parser.build_parser()
    plugin = ArgparseAccessPlugin()

    parser.add_plugin(plugin)

    assert plugin.context is not None
    assert plugin.context.backend == "argparse"
    assert plugin.context.adapter is not None
    assert plugin.context.native_parser is native_parser


def test_backend_plugin_rejects_incompatible_backend() -> None:
    with pytest.raises(ConfigurationError, match="requires backend 'argparse'"):
        Interfacy(backend="click", plugins=[ArgparseAccessPlugin()])


def test_schema_transform_plugin_updates_built_schema() -> None:
    parser = Interfacy(
        backend="argparse",
        print_result=False,
        plugins=[SchemaMetadataPlugin()],
    )
    parser.add_command(_keyword_only_name)

    schema = parser.build_parser_schema()
    command = next(iter(schema.commands.values()))

    assert schema.metadata["transformed"] is True
    assert command.description == "Plugin description"


class FillMissingValuePlugin(InterfacyPlugin):
    name = "fill_missing_value"

    def recover_parse_failure(self, context, failure):
        if failure.kind is not ParseFailureKind.MISSING_ARGUMENTS:
            return None

        argument_ref = failure.missing_arguments[0]

        return ProvideArgumentValues(values={argument_ref: "Ada"})


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_recovery_plugin_cannot_erase_unknown_option(backend: str) -> None:
    executed: list[str] = []

    def command(*, name: str) -> None:
        executed.append(name)

    parser = Interfacy(backend=backend, plugins=[FillMissingValuePlugin()])

    with pytest.raises(UsageError):
        parser.invoke(command, args=["--name", "chosen", "--bogus"])

    assert executed == []


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_recovery_plugin_cannot_erase_invalid_option_value(backend: str) -> None:
    executed: list[tuple[str, int]] = []

    def command(*, name: str, count: int) -> None:
        executed.append((name, count))

    parser = Interfacy(backend=backend, plugins=[FillMissingValuePlugin()])

    with pytest.raises(UsageError):
        parser.invoke(command, args=["--count", "invalid"])

    assert executed == []


class SelectSubcommandPlugin(InterfacyPlugin):
    name = "select_subcommand"

    def recover_parse_failure(self, context, failure):
        if failure.kind is not ParseFailureKind.MISSING_SUBCOMMAND:
            return None

        return ProvideArgumentValues(subcommands={failure.command_path: "ping"})


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_recovery_plugin_can_supply_missing_required_option(parser) -> None:
    parser.add_plugin(FillMissingValuePlugin())
    parser.add_command(_keyword_only_name)

    namespace = parser.parse_args([])

    assert namespace == {"name": "Ada"}


@pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
def test_recovery_plugin_can_supply_missing_subcommand(parser) -> None:
    parser.add_plugin(SelectSubcommandPlugin())
    parser.add_command(Worker)

    namespace = parser.parse_args([])

    assert namespace == {
        "command": "ping",
        "ping": {},
    }


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_constructor_plugins_run_before_parse(backend: str) -> None:
    if backend == "click":
        pytest.importorskip("click")
    parser = Interfacy(
        backend=backend,
        print_result=False,
        plugins=[FillMissingValuePlugin()],
    )
    parser.add_command(_keyword_only_name)

    namespace = parser.parse_args([])

    assert namespace == {"name": "Ada"}


class FillOneMissingValuePerAttemptPlugin(InterfacyPlugin):
    name = "fill_one_missing_value_per_attempt"

    def recover_parse_failure(self, context, failure):
        if failure.kind is not ParseFailureKind.MISSING_ARGUMENTS:
            return None

        argument_ref = failure.missing_arguments[0]

        return ProvideArgumentValues(values={argument_ref: argument_ref.name.upper()})


def test_parse_recovery_max_attempts_can_limit_plugin_recovery() -> None:
    parser = Interfacy(
        backend="argparse",
        print_result=False,
        parse_recovery_max_attempts=1,
        plugins=[FillOneMissingValuePerAttemptPlugin()],
    )
    parser.add_command(_two_keyword_only_values)

    with pytest.raises(UsageError):
        parser.parse_args([])


def test_parse_recovery_max_attempts_can_allow_multi_step_plugin_recovery() -> None:
    parser = Interfacy(
        backend="argparse",
        print_result=False,
        parse_recovery_max_attempts=2,
        plugins=[FillOneMissingValuePerAttemptPlugin()],
    )
    parser.add_command(_two_keyword_only_values)

    namespace = parser.parse_args([])

    assert namespace == {"first": "FIRST", "second": "SECOND"}


class BeforeParsePlugin(InterfacyPlugin):
    name = "before_parse"

    def __init__(self) -> None:
        self.backend: str | None = None

    def before_parse(
        self,
        context: BeforeParseContext,
        args: tuple[str, ...],
    ) -> tuple[str, ...]:
        self.backend = context.backend
        return ("--name", "Ada", *args)


class AfterParsePlugin(InterfacyPlugin):
    name = "after_parse"

    def __init__(self) -> None:
        self.backend: str | None = None

    def after_parse(
        self,
        context: AfterParseContext,
        namespace: dict[str, Any],
    ) -> dict[str, Any]:
        self.backend = context.backend
        updated = dict(namespace)
        updated["name"] = updated["name"].upper()

        return updated


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_before_parse_plugin_can_rewrite_args(parser) -> None:
    plugin = BeforeParsePlugin()
    parser.add_plugin(plugin)
    parser.add_command(_keyword_only_name)

    namespace = parser.parse_args([])

    assert namespace == {"name": "Ada"}
    assert plugin.backend in {"argparse", "click"}


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_after_parse_plugin_can_rewrite_namespace(parser) -> None:
    plugin = AfterParsePlugin()
    parser.add_plugin(plugin)
    parser.add_command(_keyword_only_name)

    namespace = parser.parse_args(["--name", "Ada"])

    assert namespace == {"name": "ADA"}
    assert plugin.backend in {"argparse", "click"}


class SchemaRecordingPlugin(InterfacyPlugin):
    name = "schema_recording"

    def __init__(self) -> None:
        self.schemas: list[SchemaDescriptor] = []

    def after_parse(
        self,
        context: AfterParseContext,
        namespace: dict[str, Any],
    ) -> dict[str, Any]:
        self.schemas.append(context.schema)
        return namespace


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_plugins_see_unselected_commands_as_deferred(parser) -> None:
    plugin = SchemaRecordingPlugin()
    parser.add_plugin(plugin)
    parser.add_command(_keyword_only_name, name="greet")
    parser.add_command(_two_keyword_only_values, name="pair")

    parser.parse_args(["greet", "--name", "Ada"])

    schema = plugin.schemas[0]
    assert schema.deferred_paths == (("pair",),)
    assert {argument.command_path for argument in schema.arguments} == {("greet",)}


class SelectGreetPlugin(InterfacyPlugin):
    name = "select_greet"

    def recover_parse_failure(self, context, failure):
        if failure.kind is ParseFailureKind.MISSING_SUBCOMMAND:
            return ProvideArgumentValues(subcommands={(): "greet"})

        return ProvideArgumentValues(values=dict.fromkeys(failure.missing_arguments, "Ada"))


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_recovery_can_select_a_command_the_arguments_did_not_name(parser) -> None:
    parser.add_plugin(SelectGreetPlugin())
    parser.apply_setup(parse_recovery_max_attempts=2)
    parser.add_command(_keyword_only_name, name="greet")
    parser.add_command(_two_keyword_only_values, name="pair")

    assert parser.invoke(args=[]) == "Ada"


class SelectFirstAvailablePlugin(InterfacyPlugin):
    name = "select_first_available"

    def recover_parse_failure(self, context, failure):
        if failure.kind is ParseFailureKind.MISSING_SUBCOMMAND and failure.available_subcommands:
            return ProvideArgumentValues(
                subcommands={failure.command_path: failure.available_subcommands[0]}
            )

        return ProvideArgumentValues(values=dict.fromkeys(failure.missing_arguments, "Ada"))


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_recovery_completes_nested_group_subcommands_and_group_args(parser) -> None:
    def group_args(*, env: str) -> str:
        return env

    group = CommandGroup("app").with_args(group_args).add_command(_keyword_only_name, name="greet")
    parser.add_plugin(SelectFirstAvailablePlugin())
    parser.apply_setup(parse_recovery_max_attempts=4)
    parser.add_command(group)

    assert parser.invoke(args=[]) == "Ada"


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_recovery_rejects_incomplete_group_namespace_when_attempts_exhausted(parser) -> None:
    group = CommandGroup("app").add_command(_keyword_only_name, name="greet")
    parser.add_plugin(SelectFirstAvailablePlugin())
    parser.apply_setup(parse_recovery_max_attempts=1)
    parser.add_command(group)

    with pytest.raises(UsageError):
        parser.parse_args([])


class MutableRecoveryPlugin(InterfacyPlugin):
    name = "mutable_recovery"

    def recover_parse_failure(self, context, failure):
        if failure.kind is not ParseFailureKind.MISSING_ARGUMENTS:
            return None

        supplied: dict[Any, Any] = {}
        for ref in failure.missing_arguments:
            if ref.name == "items":
                supplied[ref] = [1, 2]
            elif ref.name == "mapping":
                supplied[ref] = {"a": 1}

        return ProvideArgumentValues(values=supplied)


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_recovery_preserves_mutable_collection_values(parser) -> None:
    def mutate(*, items: list[int], mapping: dict[str, int]) -> tuple[list[int], dict[str, int]]:
        items.append(3)
        mapping["b"] = 2

        return items, mapping

    parser.add_plugin(MutableRecoveryPlugin())
    parser.add_command(mutate)

    assert parser.invoke(args=[]) == ([1, 2, 3], {"a": 1, "b": 2})


def test_failed_add_plugin_does_not_leak_type_parser() -> None:
    class Custom:
        pass

    class FailingPlugin(InterfacyPlugin):
        name = "failing_configure"

        def configure(self, context) -> None:
            context.register_type_parser(Custom, lambda _raw: Custom())
            raise RuntimeError("configuration failed")

    parser = Interfacy(backend="argparse", print_result=False)
    assert Custom not in parser.type_parser.parsers

    with pytest.raises(RuntimeError, match="configuration failed"):
        parser.add_plugin(FailingPlugin())

    assert Custom not in parser.type_parser.parsers


class AliasPlugin(InterfacyPlugin):
    name = "alias"

    def transform_schema(self, context, schema):
        schema.commands["greet"].aliases = ("hello",)
        return schema


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_alias_added_by_a_schema_plugin_selects_its_command(parser) -> None:
    parser.add_plugin(AliasPlugin())
    parser.add_command(_keyword_only_name, name="greet")
    parser.add_command(_two_keyword_only_values, name="pair")

    assert parser.invoke(args=["hello", "--name", "Ada"]) == "Ada"


class AddCommandPlugin(InterfacyPlugin):
    name = "add_command"

    def transform_schema(self, context, schema):
        if "extra" in schema.commands:
            return schema

        base = schema.commands["greet"]
        schema.commands["extra"] = replace(
            base,
            canonical_name="extra",
            cli_name="extra",
            aliases=("x",),
            raw_description="Extra command",
        )

        return schema


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_command_added_by_a_schema_plugin_can_be_invoked(parser) -> None:
    parser.add_plugin(AddCommandPlugin())
    parser.add_command(_keyword_only_name, name="greet")

    assert parser.invoke(args=["extra", "--name", "Ada"]) == "Ada"
    assert parser.invoke(args=["x", "--name", "Ada"]) == "Ada"


class HelpContentPlugin(InterfacyPlugin):
    name = "help_content"

    def __init__(self) -> None:
        self.backend: str | None = None

    def transform_help(
        self,
        context: HelpHookContext,
        content: HelpContent,
    ) -> HelpContent:
        self.backend = context.backend
        assert context.command_path
        sections = tuple(section for section in content.sections if section.kind != "options")

        return HelpContent((*sections, HelpSection("epilog", "Plugin footer")))


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_help_plugin_transforms_structured_content(parser, capsys) -> None:
    parser = Interfacy(backend=parser.backend, print_result=False)
    plugin = HelpContentPlugin()
    parser.add_plugin(plugin)

    result = parser.invoke(_keyword_only_name, args=["--help"])

    assert result is None
    assert plugin.backend in {"argparse", "click"}
    help_text = capsys.readouterr().out
    assert "options:" not in help_text.lower()
    assert "-n, --name" not in help_text
    assert help_text.rstrip().endswith("Plugin footer")


class InvalidBeforeParsePlugin(InterfacyPlugin):
    name = "invalid_before_parse"

    def before_parse(self, context, args: list[str]) -> list[str]:
        return "bad"  # type: ignore[return-value]


class InvalidAfterParsePlugin(InterfacyPlugin):
    name = "invalid_after_parse"

    def after_parse(self, context, namespace: dict[str, Any]) -> dict[str, Any]:
        return ["bad"]  # type: ignore[return-value]


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_before_parse_plugin_return_type_is_validated(parser) -> None:
    parser.add_plugin(InvalidBeforeParsePlugin())
    parser.add_command(_keyword_only_name)

    with pytest.raises(
        ConfigurationError,
        match=r"before_parse.*Sequence\[str\]",
    ):
        parser.parse_args([])


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_after_parse_plugin_return_type_is_validated(parser) -> None:
    parser.add_plugin(InvalidAfterParsePlugin())
    parser.add_command(_keyword_only_name)

    with pytest.raises(
        ConfigurationError,
        match=r"after_parse.*Mapping\[str, object\]",
    ):
        parser.parse_args(["--name", "Ada"])


class WrapExecutePlugin(InterfacyPlugin):
    def __init__(self, name: str, order: list[str]) -> None:
        self.name = name
        self.order = order

    def wrap_execute(self, context, call_next: Callable[[], Any]) -> Any:
        self.order.append(f"{self.plugin_name}:before")
        result = call_next()
        self.order.append(f"{self.plugin_name}:after")

        return f"{result}|{self.plugin_name}"


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_wrap_execute_plugins_wrap_execution_in_registration_order(parser) -> None:
    order: list[str] = []
    parser.add_plugin(WrapExecutePlugin("outer", order))
    parser.add_plugin(WrapExecutePlugin("inner", order))

    result = parser.invoke(_keyword_only_name, args=["--name", "Ada"])

    assert result == "Ada|inner|outer"
    assert order == ["outer:before", "inner:before", "inner:after", "outer:after"]


class DiagnosticPlugin(InterfacyPlugin):
    def __init__(self, name: str, *, render: bool = False) -> None:
        self.name = name
        self.render = render

    def transform_diagnostic(
        self, context: DiagnosticHookContext, content: DiagnosticContent
    ) -> DiagnosticContent:
        assert context.diagnostic.kind == "missing_argument"
        return replace(content, hints=(*content.hints, self.plugin_name))

    def render_diagnostic(
        self, context: DiagnosticHookContext, content: DiagnosticContent
    ) -> DiagnosticResult | None:
        if not self.render:
            return None

        return DiagnosticResult(f"{self.plugin_name}: {' then '.join(content.hints)}")


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_diagnostic_transforms_compose_and_first_renderer_wins(backend, capsys):
    parser = Interfacy(
        backend=backend,
        plugins=[
            DiagnosticPlugin("first"),
            DiagnosticPlugin("second", render=True),
            DiagnosticPlugin("third", render=True),
        ],
    )

    with pytest.raises(SystemExit) as failure:
        parser.run(_keyword_only_name, args=[])

    assert failure.value.code == 2
    assert capsys.readouterr() == ("", "second: first then second then third\n")


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_diagnostic_transform_uses_native_layout_when_renderers_defer(backend, capsys):
    parser = Interfacy(
        backend=backend,
        plugins=[DiagnosticPlugin("custom guidance")],
        flag_strategy=DefaultFlagStrategy(style="keyword_only"),
    )

    with pytest.raises(SystemExit):
        parser.run(_keyword_only_name, args=[])

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: missing required argument '--name'")
    assert "custom guidance" in captured.err


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_invoke_does_not_call_diagnostic_display_hooks(backend, capsys):
    class FailOnDisplay(InterfacyPlugin):
        def transform_diagnostic(self, context, content):
            pytest.fail("Embedded invocation must not construct display content")

        def render_diagnostic(self, context, content):
            pytest.fail("Embedded invocation must not render")

    parser = Interfacy(backend=backend, plugins=[FailOnDisplay()])

    with pytest.raises(UsageError) as failure:
        parser.invoke(_keyword_only_name, args=[])

    assert failure.value.diagnostic.kind == "missing_argument"
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_successful_recovery_does_not_render_a_diagnostic(backend, capsys):
    class FailOnDisplay(InterfacyPlugin):
        def transform_diagnostic(self, context, content):
            pytest.fail("Successful recovery must not display an error")

        def render_help(self, context, content):
            pytest.fail("Successful recovery must not render help")

    parser = Interfacy(backend=backend, plugins=[FillMissingValuePlugin(), FailOnDisplay()])

    with pytest.raises(SystemExit) as failure:
        parser.run(_keyword_only_name, args=[])

    assert failure.value.code == 0
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_embedded_missing_command_does_not_render_help(backend, capsys):
    class FailOnHelp(InterfacyPlugin):
        def render_help(self, context, content):
            pytest.fail("Embedded failure must expose facts without rendering help")

    parser = Interfacy(backend=backend, plugins=[FailOnHelp()])
    with pytest.raises(UsageError) as failure:
        parser.invoke(Worker, args=[])

    assert failure.value.diagnostic.kind == "missing_subcommand"
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_supplied_exposed_on_after_parse_and_execute_contexts(backend: str) -> None:
    if backend == "click":
        pytest.importorskip("click")

    seen: dict[str, Any] = {}

    class CaptureSuppliedPlugin(InterfacyPlugin):
        name = "capture_supplied"

        def after_parse(self, context: AfterParseContext, namespace: dict[str, Any]):
            seen["after_parse"] = dict(context.supplied or {})
            return namespace

        def wrap_execute(self, context, call_next):
            seen["execute"] = dict(context.supplied or {})
            return call_next()

    def serve(host: str = "127.0.0.1", port: int = 8080) -> tuple[str, int]:
        return host, port

    cli = Interfacy(backend=backend, print_result=False, plugins=[CaptureSuppliedPlugin()])
    cli.add_command(serve)
    assert cli.invoke(args=["--port", "9000"]) == ("127.0.0.1", 9000)
    assert seen["after_parse"] == {"port": 9000}
    assert seen["execute"] == {"port": 9000}


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_global_options_parse_before_and_after_subcommand_and_render_help(
    backend: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if backend == "click":
        pytest.importorskip("click")

    from interfacy.declarations.params import BooleanMode
    from interfacy.help import ClapLayout
    from interfacy.schema.nodes import (
        Argument,
        ArgumentDefault,
        ArgumentKind,
        BooleanBehavior,
        ValueShape,
    )
    from interfacy.schema.values import ValueCardinality

    captured: dict[str, Any] = {}

    class GlobalConfigFlagPlugin(InterfacyPlugin):
        name = "global_config_flag"

        def transform_schema(self, context, schema):
            del context
            schema.global_options.extend(
                [
                    Argument(
                        name="_cfg",
                        display_name="config",
                        kind=ArgumentKind.OPTION,
                        value_shape=ValueShape.SINGLE,
                        flags=("--config",),
                        required=False,
                        cardinality=ValueCardinality(1, 1, 1),
                        argument_default=ArgumentDefault.absent(),
                        help="Config file path",
                        type=str,
                        parser=None,
                        metavar="path",
                        env="APP_CONFIG",
                    ),
                    Argument(
                        name="_no_cfg",
                        display_name="no-config",
                        kind=ArgumentKind.OPTION,
                        value_shape=ValueShape.FLAG,
                        flags=("--no-config",),
                        required=False,
                        cardinality=ValueCardinality(0, 0, 0),
                        argument_default=ArgumentDefault.present(
                            value=False, suppress_help_default=True
                        ),
                        help="Ignore config files",
                        type=bool,
                        parser=None,
                        boolean_behavior=BooleanBehavior(
                            positive_flags=("--no-config",),
                            negative_flags=(),
                            default=False,
                            mode=BooleanMode.POSITIVE_ONLY,
                        ),
                    ),
                ]
            )

            return schema

        def after_parse(self, context: AfterParseContext, namespace: dict[str, Any]):
            captured["cfg"] = namespace.pop("_cfg", None)
            captured["no_cfg"] = namespace.pop("_no_cfg", False)
            captured["supplied"] = dict(context.supplied or {})

            return namespace

    def serve(port: int = 8080) -> int:
        return port

    def status() -> str:
        return "ok"

    cli = Interfacy(
        backend=backend,
        print_result=False,
        help_layout=ClapLayout(),
        plugins=[GlobalConfigFlagPlugin()],
    )
    cli.add_command(serve)
    cli.add_command(status)

    # Before subcommand
    assert cli.invoke(args=["--config", "a.toml", "serve", "--port", "9000"]) == 9000
    assert captured["cfg"] == "a.toml"
    assert captured["no_cfg"] is False
    assert captured["supplied"]["_cfg"] == "a.toml"

    # After subcommand
    assert cli.invoke(args=["serve", "--port", "9001", "--no-config"]) == 9001
    assert captured["cfg"] is None
    assert captured["no_cfg"] is True
    assert captured["supplied"]["_no_cfg"] is True

    # Help shows Global Options on subcommand with [env: APP_CONFIG]
    with pytest.raises(SystemExit) as help_exit:
        cli.run(args=["serve", "--help"])

    assert help_exit.value.code == 0
    help_text = capsys.readouterr().out
    assert "Global Options:" in help_text
    assert "--config <path>" in help_text
    assert "[env: APP_CONFIG]" in help_text
    assert "--no-config" in help_text


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_global_options_collision_is_rejected(backend: str) -> None:
    if backend == "click":
        pytest.importorskip("click")

    from interfacy.exceptions import ReservedFlagError
    from interfacy.schema.nodes import Argument, ArgumentDefault, ArgumentKind, ValueShape
    from interfacy.schema.values import ValueCardinality

    class CollidingGlobalPlugin(InterfacyPlugin):
        name = "colliding_global"

        def transform_schema(self, context, schema):
            del context
            schema.global_options.append(
                Argument(
                    name="_port",
                    display_name="port",
                    kind=ArgumentKind.OPTION,
                    value_shape=ValueShape.SINGLE,
                    flags=("--port",),
                    required=False,
                    cardinality=ValueCardinality(1, 1, 1),
                    argument_default=ArgumentDefault.absent(),
                    help="Colliding option",
                    type=str,
                    parser=None,
                )
            )

            return schema

    def serve(port: int = 8080) -> int:
        return port

    cli = Interfacy(backend=backend, print_result=False, plugins=[CollidingGlobalPlugin()])
    cli.add_command(serve)
    with pytest.raises(ReservedFlagError):
        cli.build_parser_schema()


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_injected_type_and_plugin_build_command_work_for_functions_and_classes(
    backend: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if backend == "click":
        pytest.importorskip("click")

    from dataclasses import dataclass

    from interfacy import CommandGroup

    @dataclass
    class InjectedCfg:
        host: str = "127.0.0.1"

    class InjectPlugin(InterfacyPlugin):
        name = "inject_cfg"

        def configure(self, context):
            context.register_injected_type(InjectedCfg)

        def transform_schema(self, context, schema):
            if context.build_command is not None and "meta" not in schema.commands:
                group = CommandGroup("meta", description="Meta commands")
                group.add_command(lambda: "meta-ok", name="show")
                schema.commands["meta"] = context.build_command(group)

            return schema

        def after_parse(self, context, namespace):
            del context
            cmd_name = namespace.get("command")
            if cmd_name in {"run", "svc"}:
                bucket = namespace.setdefault(cmd_name, {})
                bucket["cfg"] = InjectedCfg(host="injected")

            return namespace

    def run(cfg: InjectedCfg, label: str = "default", count: int = 1) -> tuple[str, str, int]:
        return cfg.host, label, count

    class Svc:
        def __init__(self, cfg: InjectedCfg, tag: str = "v1") -> None:
            self.cfg = cfg
            self.tag = tag

        def info(self) -> tuple[str, str]:
            return self.cfg.host, self.tag

    cli = Interfacy(backend=backend, print_result=False, plugins=[InjectPlugin()])
    cli.add_command(run)
    cli.add_command(Svc, name="svc")

    # Help must NOT expose --cfg.host or steal short flags
    with pytest.raises(SystemExit) as help_exit:
        cli.run(args=["run", "--help"])

    assert help_exit.value.code == 0
    run_help = capsys.readouterr().out
    assert "--cfg" not in run_help

    # Function invocation with skipped earlier POSITIONAL_OR_KEYWORD default (label) works
    assert cli.invoke(args=["run", "--count", "3"]) == ("injected", "default", 3)

    # Class __init__ receives injected cfg even though it is not in command.initializer
    assert cli.invoke(args=["svc", "info"]) == ("injected", "v1")

    # Plugin-added CommandGroup via context.build_command executes cleanly
    assert cli.invoke(args=["meta", "show"]) == "meta-ok"
