import typing
from collections.abc import Callable
from enum import Enum
from typing import Literal

import pytest

from interfacy import CommandGroup, Interfacy
from interfacy.declarations.pipes import PipeTargets
from interfacy.exceptions import ConfigurationError, PipeInputError, UsageError
from interfacy.naming import DefaultFlagStrategy, NameMapping


# We define dummy functions here to use as command targets
def fn_single_arg(msg: str):
    return msg


def fn_multi_arg(a: str, b: str):
    return (a, b)


def fn_typed_arg(val: int):
    return val


def fn_dict_arg(data: dict):
    return data


def fn_partial(a: str, b: str | None = None):
    return (a, b)


def fn_default_msg(msg: str = "default"):
    return msg


class Greeter:
    def greet(self, msg: str = "default"):
        return msg


class TestPipeExecution:
    @pytest.mark.parametrize("backend", ["argparse", "click"])
    def test_pipe_to_scopes_required_group_subcommand(self, backend: str, pipe_stdin):
        def send(message: str) -> str:
            return message

        app = Interfacy(backend=backend)
        app.pipe_to("message", command="outbox", subcommand="send")
        for name in ("outbox", "archive"):
            group = CommandGroup(name)
            group.add_command(send, name="send")
            app.add_group(group)

        pipe_stdin("piped")
        assert app.invoke(args=["outbox", "send"]) == "piped"
        assert app.invoke(args=["archive", "send", "cli"]) == "cli"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    @pytest.mark.parametrize("nested", [False, True])
    @pytest.mark.parametrize(
        ("args", "priority", "expected"),
        [
            (["--value", "default"], "cli", "default"),
            ([], "cli", "piped"),
            (["--value", "default"], "pipe", "piped"),
        ],
    )
    def test_group_pipe_priority_tracks_explicit_defaults(
        self,
        parser: Interfacy,
        pipe_stdin: Callable[[str], None],
        nested: bool,
        args: list[str],
        priority: str,
        expected: str,
    ):
        def consume(value: str = "default"):
            return value

        root = CommandGroup("root")
        owner = root
        if nested:
            owner = CommandGroup("sub")
            root.add_group(owner)

        owner.add_command(consume, pipe_targets={"bindings": "value", "priority": priority})
        parser.add_command(root)
        pipe_stdin("piped")

        path = ["root", "sub"] if nested else ["root"]
        assert parser.invoke(args=[*path, "consume", *args]) == expected

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_single_target_pipe(self, parser: Interfacy, pipe_stdin):
        """Verify that a single argument receives piped input."""
        parser.add_command(fn_single_arg, pipe_targets="msg")
        pipe_stdin("hello world")

        assert parser.invoke(args=[]) == "hello world"

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_multi_target_newline(self, parser: Interfacy, pipe_stdin):
        """Verify checking splitting on newline."""
        parser.add_command(fn_multi_arg, pipe_targets=("a", "b"))

        pipe_stdin("foo\nbar")

        assert parser.invoke(args=[]) == ("foo", "bar")

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_required_pipe_target_errors_without_cli_or_stdin(
        self,
        parser: Interfacy,
        terminal_stdin: None,
    ):
        """Required pipe targets remain required when stdin is absent."""
        parser.add_command(fn_single_arg, pipe_targets="msg")

        with pytest.raises(PipeInputError):
            parser.invoke(args=[])

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_required_pipe_targets_accept_cli_without_stdin(
        self,
        parser: Interfacy,
        terminal_stdin: None,
    ):
        """CLI values satisfy required pipe targets when no stdin is present."""
        parser.add_command(fn_multi_arg, pipe_targets=("a", "b"))

        assert parser.invoke(args=["foo", "bar"]) == ("foo", "bar")

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_custom_delimiter(self, parser: Interfacy, pipe_stdin):
        """Verify custom delimiter."""
        # Use delimiter in pipe config
        parser.add_command(fn_multi_arg, pipe_targets={"bindings": ("a", "b"), "delimiter": ","})

        pipe_stdin("foo,bar")

        assert parser.invoke(args=[]) == ("foo", "bar")

    @pytest.mark.parametrize(
        ("parser", "args"),
        [
            ("argparse_req_pos", ["cli_value"]),
            ("argparse_kw_only", ["--msg", "cli_value"]),
        ],
        indirect=["parser"],
    )
    def test_priority_cli_overrides_pipe(self, parser: Interfacy, args: list[str], pipe_stdin):
        """Verify CLI args take precedence by default."""
        parser.add_command(fn_single_arg, pipe_targets="msg")

        pipe_stdin("piped")

        assert parser.invoke(args=args) == "cli_value"

    @pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
    def test_priority_pipe_overrides_cli(self, parser: Interfacy, pipe_stdin):
        """Verify pipe overrides CLI when configured."""
        # Note: priority='pipe' means pipe wins.
        parser.add_command(fn_single_arg, pipe_targets={"bindings": "msg", "priority": "pipe"})

        pipe_stdin("piped_value")

        # Even if CLI provided, priority=pipe should overwrite
        # We pass a CLI value "cli_value". If pipe works, result is "piped_value"
        args = ["--msg", "cli_value"]
        assert parser.invoke(args=args) == "piped_value"

    @pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
    def test_priority_cli_keeps_explicit_value_equal_to_default(
        self,
        parser: Interfacy,
        pipe_stdin,
    ):
        """Explicit CLI values win even when they equal the callable default."""
        parser.add_command(fn_default_msg, pipe_targets="msg")
        pipe_stdin("piped")

        assert parser.invoke(args=["--msg", "default"]) == "default"

    @pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
    @pytest.mark.parametrize(
        ("args", "expected"), [(["--msg", "default"], "default"), ([], "piped")]
    )
    def test_priority_cli_tracks_explicit_values_per_command(
        self,
        parser: Interfacy,
        pipe_stdin,
        args: list[str],
        expected: str,
    ):
        """Explicit CLI values are tracked for the selected command among several."""
        parser.add_command(fn_default_msg, pipe_targets="msg")
        parser.add_command(fn_single_arg)
        pipe_stdin("piped")

        assert parser.invoke(args=["fn-default-msg", *args]) == expected

    @pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
    @pytest.mark.parametrize(
        ("args", "expected"), [(["--msg", "default"], "default"), ([], "piped")]
    )
    def test_priority_cli_tracks_explicit_values_for_methods(
        self,
        parser: Interfacy,
        pipe_stdin,
        args: list[str],
        expected: str,
    ):
        """Explicit CLI values are tracked for a class method subcommand."""
        parser.add_command(Greeter)
        parser.pipe_to("msg", command="greeter", subcommand="greet")
        pipe_stdin("piped")

        assert parser.invoke(args=["greet", *args]) == expected

    @pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
    def test_priority_cli_does_not_convert_unused_invalid_pipe_value(
        self,
        parser: Interfacy,
        pipe_stdin,
    ) -> None:
        def command(value: int = 3) -> int:
            return value

        parser.add_command(command, pipe_targets="value")
        pipe_stdin("not-an-integer")

        assert parser.invoke(args=["--value", "3"]) == 3

    @pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
    def test_priority_pipe_converts_and_rejects_invalid_value(
        self,
        parser: Interfacy,
        pipe_stdin,
    ) -> None:
        def command(value: int = 3) -> int:
            return value

        parser.add_command(
            command,
            pipe_targets={"bindings": "value", "priority": "pipe"},
        )
        pipe_stdin("not-an-integer")

        with pytest.raises(PipeInputError, match="failed to convert piped input"):
            parser.invoke(args=["--value", "3"])

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_typed_conversion(self, parser: Interfacy, pipe_stdin):
        """Verify piped string is converted to target type (int)."""
        parser.add_command(fn_typed_arg, pipe_targets="val")

        pipe_stdin("42")

        assert parser.invoke(args=[]) == 42

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_partial_chunk_error(self, parser: Interfacy, pipe_stdin):
        """Verify error raised when fewer chunks than targets provided."""
        parser.add_command(fn_multi_arg, pipe_targets=("a", "b"))

        # Only one chunk provided for 2 targets
        pipe_stdin("one")

        with pytest.raises(PipeInputError):
            parser.invoke(args=[])

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_partial_chunk_allowed(self, parser: Interfacy, pipe_stdin):
        """Verify None filling when allow_partial is True."""
        # Use fn_partial which allows b=None
        parser.add_command(fn_partial, pipe_targets={"bindings": ("a", "b"), "allow_partial": True})

        # Only one chunk provided, second should be None
        pipe_stdin("one")

        assert parser.invoke(args=[]) == ("one", None)

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    @pytest.mark.parametrize("targets", [("a", "b"), PipeTargets(targets=("a", "b"))])
    def test_excess_chunk_merged(self, parser: Interfacy, pipe_stdin, targets):
        """Verify excess chunks are merged into the last target."""
        parser.add_command(fn_multi_arg, pipe_targets=targets)

        # 3 lines for 2 targets -> last target gets remainder
        pipe_stdin("one\ntwo\nthree")

        assert parser.invoke(args=[]) == ("one", "two\nthree")

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_required_boolean_pipe_uses_only_explicit_cli_flags(
        self, parser: Interfacy, pipe_stdin
    ):
        def command(enabled: bool) -> bool:
            return enabled

        parser.add_command(command, pipe_targets="enabled")

        pipe_stdin("true")
        assert parser.invoke(args=[]) is True
        pipe_stdin("false")
        assert parser.invoke(args=[]) is False
        pipe_stdin("false")
        assert parser.invoke(args=["--enabled"]) is True
        pipe_stdin("")

        with pytest.raises(PipeInputError, match="no piped value"):
            parser.invoke(args=[])

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_piped_fixed_tuple(self, parser: Interfacy, pipe_stdin):
        def collect(pair: tuple[int, str]) -> tuple[int, str]:
            return pair

        parser.add_command(collect, pipe_targets="pair")
        pipe_stdin("5\ntext")

        assert parser.invoke(args=[]) == (5, "text")
        assert parser.invoke(args=["7", "cli"]) == (7, "cli")

        with pytest.raises(UsageError):
            parser.invoke(args=["7"])

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_piped_variadic_arguments(self, parser: Interfacy, pipe_stdin):
        def collect(*values: int) -> tuple[int, ...]:
            return values

        parser.add_command(collect, pipe_targets="values")
        pipe_stdin("1\n2\n3")

        assert parser.invoke(args=[]) == (1, 2, 3)

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_piped_variadic_keywords(self, parser: Interfacy, pipe_stdin):
        def collect(**values: int) -> dict[str, int]:
            return values

        parser.add_command(collect, pipe_targets="values")
        pipe_stdin('{"count": "4"}')

        assert parser.invoke(args=[]) == {"count": 4}

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_complex_type_dict(self, parser: Interfacy, pipe_stdin):
        """Verify piped JSON string conversion to dict."""
        parser.add_command(fn_dict_arg, pipe_targets="data")

        pipe_stdin('{"key": 123}')

        assert parser.invoke(args=[]) == {"key": 123}

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    def test_global_pipe_targets_relax_required_positional_before_parse(
        self,
        backend: str,
        pipe_stdin,
    ):
        parser = Interfacy(backend=backend, pipe_targets="msg")
        pipe_stdin("hello")

        assert parser.invoke(fn_single_arg, args=[]) == "hello"


def fn_cat_text(text: str = "") -> str:
    return f"cat:{text}"


def fn_list_nothing() -> str:
    return "listed"


class SourceTool:
    def __init__(self, src: str) -> None:
        self.src = src

    def show(self) -> str:
        return f"show:{self.src}"

    def run_it(self, text_val: str = "") -> str:
        return f"run:{self.src}:{text_val}"


class TestParserWidePipeTargets:
    @pytest.mark.parametrize("backend", ["argparse", "click"])
    @pytest.mark.parametrize("piped", [False, True])
    def test_default_target_skips_commands_without_the_parameter(
        self,
        backend: str,
        piped: bool,
        pipe_stdin,
        terminal_stdin: None,
    ) -> None:
        if piped:
            pipe_stdin("piped")
        parser = Interfacy(backend=backend, pipe_targets="text")
        parser.add_command(fn_cat_text)
        parser.add_command(fn_list_nothing)

        assert parser.invoke(args=["fn-list-nothing"]) == "listed"

        if piped:
            pipe_stdin("piped")

        assert parser.invoke(args=["fn-cat-text"]) == ("cat:piped" if piped else "cat:")

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    def test_default_target_on_initializer_applies_to_every_method(
        self,
        backend: str,
        pipe_stdin,
    ) -> None:
        parser = Interfacy(backend=backend, pipe_targets="src")
        parser.add_command(SourceTool)

        pipe_stdin("piped")
        assert parser.invoke(args=["show"]) == "show:piped"
        pipe_stdin("piped")
        assert parser.invoke(args=["run-it", "--text-val", "t"]) == "run:piped:t"

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    def test_default_target_without_any_command_is_configuration_error(
        self,
        backend: str,
        terminal_stdin: None,
    ) -> None:
        parser = Interfacy(backend=backend, pipe_targets="txt")
        parser.add_command(fn_cat_text)
        parser.add_command(fn_list_nothing)

        with pytest.raises(ConfigurationError, match="txt"):
            parser.invoke(args=["fn-list-nothing"])

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    def test_default_target_present_on_a_command_with_its_own_override(
        self,
        backend: str,
        pipe_stdin,
    ) -> None:
        def text_and_other(text: str = "", other: str = "") -> tuple[str, str]:
            return text, other

        parser = Interfacy(backend=backend, pipe_targets="text")
        parser.add_command(text_and_other, pipe_targets="other")
        pipe_stdin("piped")

        assert parser.invoke(args=[]) == ("", "piped")

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    @pytest.mark.parametrize("subcommand", ["run-it", "run_it"])
    def test_pipe_to_subcommand_accepts_cli_and_python_spelling(
        self,
        backend: str,
        subcommand: str,
        pipe_stdin,
    ) -> None:
        parser = Interfacy(backend=backend)
        parser.add_command(SourceTool, name="tool")
        parser.pipe_to("text_val", command="tool", subcommand=subcommand)
        pipe_stdin("piped")

        assert parser.invoke(args=["X", "run-it"]) == "run:X:piped"

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    def test_default_target_on_unbound_method_initializer_counts_as_known(
        self,
        backend: str,
        pipe_stdin,
    ) -> None:
        parser = Interfacy(backend=backend, pipe_targets="src")
        parser.add_command(SourceTool.show)
        parser.add_command(fn_list_nothing)
        pipe_stdin("piped")

        assert parser.invoke(args=["fn-list-nothing"]) == "listed"

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    @pytest.mark.parametrize("subcommand", ["cmd-run_it", "run_it"])
    def test_pipe_to_subcommand_with_non_idempotent_command_names(
        self,
        backend: str,
        subcommand: str,
        pipe_stdin,
    ) -> None:
        flag_strategy = DefaultFlagStrategy()
        flag_strategy.command_translator = NameMapping(lambda name: f"cmd-{name}")
        parser = Interfacy(backend=backend, flag_strategy=flag_strategy)
        parser.add_command(SourceTool, name="tool")
        parser.pipe_to("text_val", command="tool", subcommand=subcommand)
        pipe_stdin("piped")

        assert parser.invoke(args=["X", "cmd-run_it"]) == "run:X:piped"


# --- Piped List Tests ---


def fn_list_pipe(items: list[str]):
    """Function accepting a list for pipe testing."""
    return items


def fn_list_int_pipe(values: list[int]):
    """Function accepting a list of ints for pipe testing."""
    return values


class TestPipedListInput:
    """Tests for piping input to list parameters.

    With the improved is_cli_supplied logic, empty lists from argparse are
    treated as 'not supplied', so default priority='cli' works correctly.
    """

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_piped_list_newline_split(self, parser: Interfacy, pipe_stdin):
        """Verify piped newline data splits into list elements."""
        parser.add_command(fn_list_pipe, pipe_targets="items")

        pipe_stdin("alpha\nbeta\ngamma")

        result = parser.invoke(args=[])
        assert result == ["alpha", "beta", "gamma"]

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_piped_list_custom_delimiter(self, parser: Interfacy, pipe_stdin):
        """Verify custom delimiter splits into list elements."""
        parser.add_command(fn_list_pipe, pipe_targets={"bindings": "items", "delimiter": ","})

        pipe_stdin("x,y,z")

        result = parser.invoke(args=[])
        assert result == ["x", "y", "z"]

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_piped_list_int_conversion(self, parser: Interfacy, pipe_stdin):
        """Verify piped list elements are converted to target type."""
        parser.add_command(fn_list_int_pipe, pipe_targets="values")

        pipe_stdin("1\n2\n3")

        result = parser.invoke(args=[])
        assert result == [1, 2, 3]

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    @pytest.mark.parametrize(
        ("annotation", "expected"),
        [
            (list[str] | None, ["1", "2"]),
            (list[int] | None, [1, 2]),
            (typing.Optional[list[int]], [1, 2]),  # noqa: UP045
            (typing.List, ["1", "2"]),  # noqa: UP006
            (list, ["1", "2"]),
        ],
    )
    def test_piped_list_splits_for_optional_and_bare_list_targets(
        self,
        parser: Interfacy,
        pipe_stdin,
        annotation: object,
        expected: list[object],
    ) -> None:
        def collect(items=None):
            return items

        collect.__annotations__ = {"items": annotation}
        parser.add_command(collect, pipe_targets="items")
        pipe_stdin("1\n2")

        assert parser.invoke(args=[]) == expected

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_piped_literal_list_rejects_invalid_values_before_execution(
        self,
        parser: Interfacy,
        pipe_stdin,
    ) -> None:
        executed = False

        def command(values: list[Literal["red", "blue"]]) -> list[str]:
            nonlocal executed
            executed = True

            return values

        parser.add_command(command, pipe_targets="values")
        pipe_stdin("green")

        with pytest.raises(PipeInputError, match="failed to convert piped input"):
            parser.invoke(args=[])

        assert executed is False

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_piped_literal_list_preserves_valid_values(
        self,
        parser: Interfacy,
        pipe_stdin,
    ) -> None:
        def command(values: list[Literal["red", "blue"]]) -> list[str]:
            return values

        parser.add_command(command, pipe_targets="values")
        pipe_stdin("red\nblue\nred")

        assert parser.invoke(args=[]) == ["red", "blue", "red"]

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_piped_enum_list_converts_each_value(
        self,
        parser: Interfacy,
        pipe_stdin,
    ) -> None:
        class Color(Enum):
            RED = "red"
            BLUE = "blue"

        def command(values: list[Color]) -> list[Color]:
            return values

        parser.add_command(command, pipe_targets="values")
        pipe_stdin("red\nblue")

        assert parser.invoke(args=[]) == [Color.RED, Color.BLUE]

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_piped_generic_and_union_types_conversion(self, parser: Interfacy, pipe_stdin):
        """Verify piped data converts to generic types (dict[str, int]) and unions (int | None)."""

        def fn_complex_pipe(data: dict[str, int], num: int | None):
            return data, num

        parser.add_command(fn_complex_pipe, pipe_targets=("data", "num"))
        pipe_stdin('{"a": 1}\n42')

        res_data, res_num = parser.invoke(args=[])
        assert isinstance(res_data, dict)
        assert res_data == {"a": 1}
        assert isinstance(res_num, int)
        assert res_num == 42
