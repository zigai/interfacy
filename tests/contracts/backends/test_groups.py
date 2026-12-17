from dataclasses import dataclass

import pytest

from interfacy import CommandGroup, ExitCode, Interfacy
from interfacy.exceptions import ConfigurationError, DuplicateCommandError, UsageError
from tests.fixtures.classes import Container, DerivedOperation, Math, TextTools
from tests.fixtures.commands import attach, detach, greet, pow


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_root_help_lists_the_group_required_before_its_subcommands(
    backend: str, capsys: pytest.CaptureFixture[str]
) -> None:
    group = CommandGroup("tools")
    group.add_command(lambda: "ok", name="show")
    parser = Interfacy(backend=backend)
    parser.add_group(group)

    with pytest.raises(SystemExit) as exit_info:
        parser.run(args=["--help"])

    assert exit_info.value.code == 0
    usage = " ".join(capsys.readouterr().out.split("\n\n", maxsplit=1)[0].split())

    assert " tools " in usage
    assert "{show}" in usage
    assert parser.invoke(args=["tools", "show"]) == "ok"


class TestBasicGroupConstruction:
    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_add_command_with_callable_instance_behaves_like_instance_group(
        self, parser: Interfacy
    ) -> None:
        """Callable instances added to groups should behave like instance subcommand groups."""

        class CallableTool:
            def __call__(self, name: str) -> str:
                return f"call {name}"

            def extra(self, name: str) -> str:
                return f"extra {name}"

        group = CommandGroup("cli")
        group.add_command(CallableTool(), name="tool")

        parser.add_command(group)

        assert parser.invoke(args=["cli", "tool", "extra", "Ada"]) == "extra Ada"

    def test_is_empty_property(self):
        """Verify is_empty is True when no commands or subgroups."""
        group = CommandGroup("cli")
        assert group.is_empty
        group.add_command(attach)
        assert not group.is_empty

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_fluent_api_chaining(self, parser: Interfacy):
        """Verify chained group construction produces a runnable command tree."""

        def cli_options(verbose: bool = False) -> None:
            return None

        group = (
            CommandGroup("cli")
            .with_args(cli_options)
            .add_command(attach)
            .add_command(detach)
            .add_group(CommandGroup("sub").add_command(greet))
        )
        parser.add_command(group)

        assert parser.invoke(args=["cli", "--verbose", "attach", "web"]) == "Attached to web"
        assert parser.invoke(args=["cli", "detach", "web"]) == "Detached from web"
        assert parser.invoke(args=["cli", "sub", "greet", "Ada"]) == "Hello, Ada!"


class TestGroupKeyCollisions:
    def test_add_command_same_key_rejected(self) -> None:
        """Duplicate command keys should be rejected immediately."""
        group = CommandGroup("cli")
        group.add_command(attach, name="task")

        with pytest.raises(DuplicateCommandError):
            group.add_command(detach, name="task")

    def test_add_group_same_key_rejected(self) -> None:
        """Duplicate subgroup keys should be rejected immediately."""
        parent = CommandGroup("workspace")
        first = CommandGroup("module")
        second = CommandGroup("module")

        parent.add_group(first)

        with pytest.raises(DuplicateCommandError):
            parent.add_group(second)

    def test_translated_group_child_name_collision_raises_duplicate_command_error(
        self, schema_parser: Interfacy
    ) -> None:
        """Translated child names that collapse to the same CLI name should be rejected."""

        def first() -> None:
            return None

        def second() -> None:
            return None

        group = CommandGroup("workspace")
        group.add_command(first, name="foo_bar")
        group.add_command(second, name="foo-bar")

        with pytest.raises(DuplicateCommandError):
            schema_parser.add_command(group)

    def test_command_key_cannot_match_same_name_subgroup(self) -> None:
        """Command/subgroup key collisions should be rejected."""
        workspace = CommandGroup("workspace")
        subgroup = CommandGroup("task")
        subgroup.add_command(attach)
        workspace.add_group(subgroup)

        with pytest.raises(DuplicateCommandError):
            workspace.add_command(greet, name="task")


class TestGroupWithFunctions:
    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    @pytest.mark.parametrize("nested", [False, True])
    @pytest.mark.parametrize("multiple", [False, True])
    def test_group_converts_tuple_values(self, parser: Interfacy, nested: bool, multiple: bool):
        def pair(value: tuple[int, str]):
            return value

        root = CommandGroup("root")
        owner = root
        if nested:
            owner = CommandGroup("sub")
            root.add_group(owner)

        owner.add_command(pair)
        parser.add_command(root)
        if multiple:
            parser.add_command(lambda: None, name="other")

        path = ["root", "sub"] if nested else ["root"]
        assert parser.invoke(args=[*path, "pair", "1", "a"]) == (1, "a")

        with pytest.raises(UsageError):
            parser.invoke(args=[*path, "pair", "invalid", "a"])

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_single_group_with_one_function(self, parser: Interfacy):
        """Verify single group with one function can be executed."""
        cli = CommandGroup("cli")
        cli.add_command(greet)

        parser.add_command(cli)
        assert parser.invoke(args=["cli", "greet", "Ada"]) == "Hello, Ada!"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_group_function_command_accepts_pipe_targets(
        self,
        parser: Interfacy,
        pipe_stdin,
    ):
        """Grouped function commands can receive stdin through per-command pipe config."""
        cli = CommandGroup("cli")
        cli.add_command(greet, pipe_targets="name")
        parser.add_command(cli)
        pipe_stdin("Ada")

        assert parser.invoke(args=["cli", "greet"]) == "Hello, Ada!"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_single_group_with_multiple_functions(self, parser: Interfacy):
        """Verify single group with multiple functions works."""
        cli = CommandGroup("cli")
        cli.add_command(attach)
        cli.add_command(detach)

        parser.add_command(cli)
        assert parser.invoke(args=["cli", "attach", "web"]) == "Attached to web"
        assert parser.invoke(args=["cli", "detach", "web"]) == "Detached from web"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_nested_groups_with_function_three_levels(self, parser: Interfacy):
        """Verify nested groups work (3 levels: workspace → module → attach)."""
        workspace = CommandGroup("workspace")
        module = CommandGroup("module")
        workspace.add_group(module)
        module.add_command(attach)

        parser.add_command(workspace)
        assert parser.invoke(args=["workspace", "module", "attach", "web"]) == "Attached to web"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_function_with_custom_name(self, parser: Interfacy):
        """Verify function can have custom name in group."""
        cli = CommandGroup("cli")
        cli.add_command(attach, name="connect")

        parser.add_command(cli)
        assert parser.invoke(args=["cli", "connect", "web"]) == "Attached to web"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_function_with_custom_description(self, parser: Interfacy):
        """Verify function can have custom description."""
        cli = CommandGroup("cli")
        cli.add_command(attach, description="Connect to container")

        parser.add_command(cli)
        schema = parser.build_parser_schema()
        subcommands = schema.commands["cli"].subcommands
        assert subcommands is not None
        assert subcommands["attach"].description == "Connect to container"
        assert parser.invoke(args=["cli", "attach", "web"]) == "Attached to web"


class TestGroupWithClasses:
    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    @pytest.mark.parametrize("defaulted", [False, True])
    def test_group_class_preserves_expanded_constructor_values(
        self, parser: Interfacy, defaulted: bool
    ):
        @dataclass
        class Config:
            value: int

        default = Config(42)

        class RequiredService:
            def __init__(self, config: Config):
                self.config = config

            def show(self):
                return self.config

        class DefaultService:
            def __init__(self, config: Config = default):
                self.config = config

            def show(self):
                return self.config

        root = CommandGroup("root")
        root.add_command(DefaultService if defaulted else RequiredService, name="service")
        parser.add_command(root)

        assert parser.invoke(args=["root", "service", "--config.value", "7", "show"]) == Config(7)

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_class_in_group_methods_become_subcommands(self, parser: Interfacy):
        """Verify class methods become subcommands when class is added to group."""
        workspace = CommandGroup("workspace")
        workspace.add_command(Container)

        parser.add_command(workspace)
        result = parser.invoke(args=["workspace", "container", "run", "nginx"])
        assert result == "Running nginx with format table"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_class_init_args_become_group_flags(self, parser: Interfacy):
        """Verify class __init__ args become flags at group level."""
        workspace = CommandGroup("workspace")
        workspace.add_command(Container)

        parser.add_command(workspace)
        result = parser.invoke(args=["workspace", "container", "--format", "json", "run", "nginx"])
        assert result == "Running nginx with format json"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_class_pipe_targets_apply_to_initializer(
        self,
        parser: Interfacy,
        pipe_stdin,
    ):
        """Grouped class pipe targets can satisfy initializer parameters."""

        class PrefixTool:
            def __init__(self, prefix: str) -> None:
                self.prefix = prefix

            def run(self, value: str = "x") -> str:
                return f"{self.prefix}{value}"

        workspace = CommandGroup("workspace")
        workspace.add_command(PrefixTool, name="tool", pipe_targets="prefix")
        parser.add_command(workspace)
        pipe_stdin("pre-")

        assert parser.invoke(args=["workspace", "tool", "run"]) == "pre-x"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_class_multiple_methods(self, parser: Interfacy):
        """Verify multiple class methods are accessible."""
        workspace = CommandGroup("workspace")
        workspace.add_command(Container)

        parser.add_command(workspace)
        assert (
            parser.invoke(args=["workspace", "container", "run", "nginx"])
            == "Running nginx with format table"
        )
        assert (
            parser.invoke(args=["workspace", "container", "stop", "mycontainer"])
            == "Stopped mycontainer"
        )

    def test_classmethod_override_applies_to_group_entry(self, schema_parser: Interfacy):
        """Verify group entry can enable classmethods via per-command override."""
        workspace = CommandGroup("workspace")
        workspace.add_command(TextTools, name="tools", include_classmethods=True)

        schema_parser.add_command(workspace)
        schema = schema_parser.build_parser_schema()
        workspace_cmd = schema.commands["workspace"]
        assert workspace_cmd.subcommands is not None
        tools_cmd = workspace_cmd.subcommands["tools"]
        subcommands = tools_cmd.subcommands or {}

        assert "tool-name" in subcommands

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_inherited_override_applies_to_group_entry(self, parser: Interfacy):
        """Verify group entry can include inherited methods via per-command override."""
        workspace = CommandGroup("workspace")
        workspace.add_command(DerivedOperation, name="ops", include_inherited_methods=True)

        parser.add_command(workspace)
        result = parser.invoke(args=["workspace", "ops", "describe"])
        assert result == "base"


class Database:
    """Database connection for testing instances."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port

    def query(self, sql: str) -> str:
        return f"Query on {self.host}:{self.port}: {sql}"

    def ping(self) -> str:
        return f"Pong from {self.host}:{self.port}"


class TestGroupWithInstances:
    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_instance_methods_become_subcommands(self, parser: Interfacy):
        """Verify instance methods become subcommands."""
        db = Database(host="localhost", port=5432)
        workspace = CommandGroup("workspace")
        workspace.add_command(db, name="db")

        parser.add_command(workspace)
        result = parser.invoke(args=["workspace", "db", "query", "SELECT 1"])
        assert result == "Query on localhost:5432: SELECT 1"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_instance_no_init_args_in_cli(self, parser: Interfacy):
        """Verify instance has no __init__ args exposed in CLI."""
        db = Database(host="localhost", port=5432)
        workspace = CommandGroup("workspace")
        workspace.add_command(db, name="db")

        parser.add_command(workspace)
        result = parser.invoke(args=["workspace", "db", "ping"])
        assert result == "Pong from localhost:5432"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_multiple_instances_same_class(self, parser: Interfacy):
        """Verify multiple instances of same class can have different names."""
        local_db = Database(host="localhost", port=5432)
        prod_db = Database(host="prod.example.com", port=5432)

        workspace = CommandGroup("workspace")
        workspace.add_command(local_db, name="db-local")
        workspace.add_command(prod_db, name="db-prod")

        parser.add_command(workspace)
        assert parser.invoke(args=["workspace", "db-local", "ping"]) == "Pong from localhost:5432"
        assert (
            parser.invoke(args=["workspace", "db-prod", "ping"])
            == "Pong from prod.example.com:5432"
        )


class TestDeeplyNestedGroups:
    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_three_levels_deep(self, parser: Interfacy):
        """Verify 3 levels of nesting works."""
        level1 = CommandGroup("level1")
        level2 = CommandGroup("level2")
        level1.add_group(level2)
        level2.add_command(greet)

        parser.add_command(level1)
        assert parser.invoke(args=["level1", "level2", "greet", "Ada"]) == "Hello, Ada!"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_four_levels_deep(self, parser: Interfacy):
        """Verify 4 levels of nesting works."""
        level1 = CommandGroup("level1")
        level2 = CommandGroup("level2")
        level3 = CommandGroup("level3")
        level1.add_group(level2)
        level2.add_group(level3)
        level3.add_command(greet)

        parser.add_command(level1)
        assert parser.invoke(args=["level1", "level2", "level3", "greet", "Ada"]) == "Hello, Ada!"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_mixed_nesting_groups_and_classes(self, parser: Interfacy):
        """Verify mixing groups and classes in nesting works."""
        workspace = CommandGroup("workspace")
        module = CommandGroup("module")
        workspace.add_group(module)
        module.add_command(attach)
        workspace.add_command(Container)

        parser.add_command(workspace)
        assert parser.invoke(args=["workspace", "module", "attach", "web"]) == "Attached to web"
        assert (
            parser.invoke(args=["workspace", "container", "run", "nginx"])
            == "Running nginx with format table"
        )

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_mixed_nesting_groups_functions_instances(self, parser: Interfacy):
        """Verify mixing groups, functions, and instances."""
        workspace = CommandGroup("workspace")
        module = CommandGroup("module")
        db = Database(host="localhost", port=5432)

        workspace.add_group(module)
        workspace.add_command(db, name="db")
        module.add_command(attach)

        parser.add_command(workspace)
        assert parser.invoke(args=["workspace", "module", "attach", "web"]) == "Attached to web"
        assert parser.invoke(args=["workspace", "db", "ping"]) == "Pong from localhost:5432"


class TestGroupErrors:
    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_empty_group_error(self, parser: Interfacy):
        """Verify empty group raises error on run."""
        cli = CommandGroup("cli")
        parser.add_command(cli)
        with pytest.raises(ConfigurationError):
            parser.invoke(args=["cli"])

    @pytest.mark.parametrize("parser", ["argparse_req_pos"], indirect=True)
    def test_missing_subcommand_error(self, parser: Interfacy):
        """Verify missing subcommand produces error."""
        workspace = CommandGroup("workspace")
        module = CommandGroup("module")
        workspace.add_group(module)
        module.add_command(attach)

        parser.add_command(workspace)
        with pytest.raises(UsageError):
            parser.invoke(args=["workspace", "module"])

    @pytest.mark.parametrize("parser", ["argparse_req_pos"], indirect=True)
    def test_missing_subcommand_exits_with_parse_error_code(self, parser: Interfacy):
        """Missing nested subcommands should exit with argparse's parse error status."""
        workspace = CommandGroup("workspace")
        module = CommandGroup("module")
        workspace.add_group(module)
        module.add_command(attach)

        parser.add_command(workspace)
        with pytest.raises(SystemExit) as e:
            parser.run(args=["workspace", "module"])

        assert e.value.code == ExitCode.USAGE

    @pytest.mark.parametrize("parser", ["argparse_req_pos"], indirect=True)
    def test_invalid_subcommand_error(self, parser: Interfacy):
        """Verify invalid subcommand produces error."""
        cli = CommandGroup("cli")
        cli.add_command(attach)

        parser.add_command(cli)
        with pytest.raises(UsageError):
            parser.invoke(args=["cli", "nonexistent"])

    @pytest.mark.parametrize("parser", ["argparse_req_pos"], indirect=True)
    def test_parent_argument_name_can_match_subcommand_name_without_namespace_conflict(
        self, parser: Interfacy
    ) -> None:
        """Parent args and subcommand names should not collide in nested namespaces."""

        def group_args(build: str) -> str:
            return build

        def build(target: str) -> str:
            return f"build:{target}"

        root = CommandGroup("root").with_args(group_args)
        root.add_command(build, name="build")

        parser.add_command(root)

        assert parser.invoke(args=["root", "config", "build", "artifact"]) == "build:artifact"


class TestGroupArguments:
    @pytest.mark.parametrize("parser", ["argparse_req_pos"], indirect=True)
    def test_group_arguments_parse_alongside_subcommands(self, parser: Interfacy) -> None:
        def cloud_options(region: str = "us-east") -> None:
            return None

        def deploy(service: str) -> str:
            return f"deploy:{service}"

        cloud = CommandGroup("cloud").with_args(cloud_options)
        cloud.add_command(deploy)
        parser.add_command(cloud)

        args = ["cloud", "--region", "eu-west", "deploy", "api"]

        assert parser.parse_args(args)["cloud"]["region"] == "eu-west"
        assert parser.invoke(args=args) == "deploy:api"


class TestGroupAliases:
    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_group_with_aliases(self, parser: Interfacy):
        """Verify group can be invoked via aliases."""
        workspace = CommandGroup("workspace", aliases=["ws"])
        workspace.add_command(attach)

        parser.add_command(workspace)
        assert parser.invoke(args=["ws", "attach", "web"]) == "Attached to web"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_command_in_group_with_aliases(self, parser: Interfacy):
        """Verify command within group can have aliases."""
        workspace = CommandGroup("workspace")
        workspace.add_command(attach, aliases=["a", "conn"])

        parser.add_command(workspace)
        assert parser.invoke(args=["workspace", "a", "web"]) == "Attached to web"
        assert parser.invoke(args=["workspace", "conn", "web"]) == "Attached to web"


class TestGroupMixedWithDirectCommands:
    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_group_alongside_standalone_function(self, parser: Interfacy):
        """Verify group can coexist with standalone function."""
        cli = CommandGroup("cli")
        cli.add_command(attach)
        parser.add_command(cli)
        parser.add_command(greet)

        assert parser.invoke(args=["cli", "attach", "web"]) == "Attached to web"
        assert parser.invoke(args=["greet", "Ada"]) == "Hello, Ada!"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_group_alongside_class(self, parser: Interfacy):
        """Verify group can coexist with class command."""
        cli = CommandGroup("cli")
        cli.add_command(attach)

        parser.add_command(cli)
        parser.add_command(Math)

        assert parser.invoke(args=["cli", "attach", "web"]) == "Attached to web"
        assert parser.invoke(args=["math", "pow", "2", "-e", "3"]) == 8

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_multiple_groups_in_parser(self, parser: Interfacy):
        """Verify multiple groups can be added to same parser."""
        workspace = CommandGroup("workspace")
        task = CommandGroup("task")
        workspace.add_command(attach)
        task.add_command(greet)
        parser.add_command(workspace)
        parser.add_command(task)

        assert parser.invoke(args=["workspace", "attach", "web"]) == "Attached to web"
        assert parser.invoke(args=["task", "greet", "Ada"]) == "Hello, Ada!"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_group_class_function_all_together(self, parser: Interfacy):
        """Verify group, class, and function all work together."""
        cli = CommandGroup("cli")
        cli.add_command(attach)

        parser.add_command(cli)
        parser.add_command(Math)
        parser.add_command(pow)

        assert parser.invoke(args=["cli", "attach", "web"]) == "Attached to web"
        assert parser.invoke(args=["math", "pow", "2", "-e", "2"]) == 4
        assert parser.invoke(args=["pow", "2", "-e", "3"]) == 8


class ParentCommands:
    def inherited(self) -> str:
        return "inherited"


class Commands(ParentCommands):
    def __init__(self, prefix: str = "prefix") -> None:
        self.prefix = prefix

    def show(self) -> str:
        return self.prefix

    @staticmethod
    def static() -> str:
        return "static"

    class Nested:
        def show(self) -> str:
            return "nested"

    def _protected(self) -> str:
        return "protected"


def test_group_settings_inherit_without_overwriting_explicit_false() -> None:
    stored = Commands("stored")
    group = CommandGroup("root")
    group.add_command(Commands, name="inherited")
    group.add_command(
        Commands,
        name="restricted",
        include_inherited_methods=False,
        include_protected_methods=False,
        include_staticmethods=False,
    )
    group.add_command(stored, name="stored", include_inherited_methods=False)
    parser = Interfacy(
        include_inherited_methods=True,
        include_protected_methods=True,
        include_staticmethods=True,
    )
    parser.add_command(group)

    assert parser.invoke(args=["root", "inherited", "inherited"]) == "inherited"
    assert parser.invoke(args=["root", "inherited", "protected"]) == "protected"
    assert parser.invoke(args=["root", "inherited", "static"]) == "static"
    assert parser.invoke(args=["root", "restricted", "show"]) == "prefix"
    assert parser.invoke(args=["root", "restricted", "nested", "show"]) == "nested"
    assert parser.invoke(args=["root", "stored", "show"]) == "stored"

    for args in (
        ["root", "restricted", "inherited"],
        ["root", "restricted", "protected"],
        ["root", "restricted", "static"],
        ["root", "stored", "inherited"],
    ):
        with pytest.raises(UsageError):
            parser.invoke(args=args)
