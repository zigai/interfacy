from collections.abc import Callable
from typing import Annotated, NewType

import pytest

from interfacy import Interfacy, Param, params
from interfacy.exceptions import ReservedFlagError
from interfacy.naming import DefaultFlagStrategy


def reserved(help: int) -> None:
    return None


class NeedsCommandKey:
    def __init__(self, command: int) -> None:
        self.command = command

    def run(self) -> None: ...


def test_parses_new_type_as_its_underlying_type() -> None:
    Count = NewType("Count", int)

    def command(count: Count) -> int:
        return count

    assert Interfacy().invoke(command, args=["7"]) == 7


def test_reserved_flag_name_raises() -> None:
    """Verify that a parameter colliding with the help flag is rejected."""
    parser = Interfacy()
    parser.add_command(reserved)

    with pytest.raises(ReservedFlagError, match="help"):
        parser.build_parser_schema()


def test_command_key_collision_raises() -> None:
    """Verify that an initializer parameter named like the command key is rejected."""
    parser = Interfacy()
    parser.add_command(NeedsCommandKey)

    with pytest.raises(ReservedFlagError):
        parser.build_parser_schema()


def test_optional_list_default_is_fresh_for_each_invocation() -> None:
    """Verify that mutating a generated empty list default does not leak into later runs."""

    def collect(values: list[int] | None) -> list[int] | None:
        assert values is not None
        values.append(1)

        return values

    parser = Interfacy()
    parser.add_command(collect)

    assert parser.invoke(args=[]) == [1]
    assert parser.invoke(args=[]) == [1]


def test_untyped_parameter_receives_raw_string() -> None:
    """Verify that untyped parameters receive the CLI token unchanged."""

    def untyped(value):
        return value

    assert Interfacy().invoke(untyped, args=["7"]) == "7"


def test_callable_and_annotated_unhashable_metadata_do_not_crash() -> None:
    """Verify Callable and Annotated with unhashable metadata do not crash schema building."""

    def cmd(
        callback: Callable[[int], int],
        unhashable: Annotated[int, [1, 2]],
        param: Annotated[int, Param(kind="option")],
    ) -> None:
        pass

    parser = Interfacy()
    parser.add_command(cmd)

    assert len(parser.build_parser_schema().commands["cmd"].arguments) == 3


@params(alpha=Param(short=False), amount=Param(short=False), active=Param(short=False))
def fn_long_only_flags(
    alpha: bool = False,
    amount: bool = False,
    active: bool = False,
    archive: str = "default",
) -> tuple[str, bool, bool, bool]:
    return archive, alpha, amount, active


def fn_custom_output_format(output_format: str = "text") -> str:
    return output_format


def test_param_short_false_keeps_later_short_flags_available() -> None:
    parser = Interfacy(
        backend="argparse",
        flag_strategy=DefaultFlagStrategy(style="required_positional"),
        help_layout=None,
    )
    parser.add_command(fn_long_only_flags)

    schema = parser.build_parser_schema()
    command = schema.commands["fn-long-only-flags"]
    flags = {argument.name: argument.flags for argument in command.arguments}

    assert flags["alpha"] == ("--alpha",)
    assert flags["amount"] == ("--amount",)
    assert flags["active"] == ("--active",)
    assert flags["archive"] == ("-a", "--archive")


def test_param_can_override_help_and_metavar() -> None:
    parser = Interfacy(
        backend="argparse",
        flag_strategy=DefaultFlagStrategy(style="required_positional"),
        help_layout=None,
    )
    parser.add_command(
        fn_custom_output_format,
        params={
            "output_format": Param(help="Output rendering format.", metavar="FORMAT"),
        },
    )

    argument = parser.build_parser_schema().commands["fn-custom-output-format"].arguments[0]

    assert argument.help == "Output rendering format."
    assert argument.metavar == "FORMAT"


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_auto_short_flags_false_disables_generated_shorts_while_keeping_explicit(
    backend: str,
) -> None:
    if backend == "click":
        pytest.importorskip("click")

    @params(
        custom=Param(short="x"),
        explicit=Param(flags=("-e", "--explicit")),
        opted_in=Param(short=True),
    )
    def serve(
        *,
        host: str = "localhost",
        port: int = 8080,
        custom: str = "a",
        explicit: str = "b",
        opted_in: bool = False,
    ) -> tuple[str, int, str, str, bool]:
        return host, port, custom, explicit, opted_in

    default_parser = Interfacy(backend=backend)
    default_parser.add_command(serve)
    default_flags = {
        arg.name: arg.flags
        for arg in default_parser.build_parser_schema().commands["serve"].arguments
    }
    assert default_flags["host"] == ("-h", "--host")
    assert default_flags["port"] == ("-p", "--port")

    parser = Interfacy(backend=backend, auto_short_flags=False)
    parser.add_command(serve)
    flags = {
        arg.name: arg.flags for arg in parser.build_parser_schema().commands["serve"].arguments
    }
    assert flags["host"] == ("--host",)
    assert flags["port"] == ("--port",)
    assert flags["custom"] == ("-x", "--custom")
    assert flags["explicit"] == ("-e", "--explicit")
    assert flags["opted_in"] == ("-o", "--opted-in")

    assert parser.invoke(args=["--host", "0.0.0.0", "-x", "v1", "-e", "v2", "-o"]) == (
        "0.0.0.0",
        8080,
        "v1",
        "v2",
        True,
    )

    parser.apply_setup(auto_short_flags=True)
    reenabled = {
        arg.name: arg.flags for arg in parser.build_parser_schema().commands["serve"].arguments
    }
    assert reenabled["host"] == ("-h", "--host")
    assert reenabled["port"] == ("-p", "--port")


def fn_name_then_n(name: str = "d", n: int = 0) -> str:
    return f"{name} {n}"


class NameInitializer:
    def __init__(self, name: str = "d") -> None:
        self.name = name

    def count(self, n: int = 0) -> str:
        return f"{self.name} {n}"


@pytest.mark.parametrize("command", [fn_name_then_n, NameInitializer.count])
def test_generated_short_flag_leaves_later_single_letter_parameter_its_name(
    command: Callable[..., str],
) -> None:
    parser = Interfacy(print_result=False, sys_exit_enabled=False)

    assert parser.run(command, args=["-n", "3", "--name", "x"]) == "x 3"


def fn_first_then_n(first: str = "", n: int = 0) -> tuple[str, int]:
    return first, n


def test_explicit_flag_may_use_the_name_of_a_later_parameter_with_other_flags() -> None:
    parser = Interfacy()
    parser.add_command(
        fn_first_then_n,
        params={"first": Param(flags=("--n",)), "n": Param(flags=("--count",))},
    )

    assert parser.invoke(args=["--n", "a", "--count", "3"]) == ("a", 3)


def test_explicit_flag_colliding_with_a_later_parameter_flag_is_rejected() -> None:
    parser = Interfacy()
    parser.add_command(fn_first_then_n, params={"first": Param(flags=("--n",))})

    with pytest.raises(ReservedFlagError, match="'n'"):
        parser.build_parser_schema()
