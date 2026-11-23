from typing import Any

import pytest

from interfacy import CommandGroup, Interfacy, Param, params
from interfacy.exceptions import ConfigurationError, UsageError
from interfacy.naming import DefaultFlagStrategy
from tests.fixtures.classes import Math
from tests.fixtures.commands import (
    fn_literal_arg,
    pow,
)


@pytest.mark.parametrize("backend", ["argparse", "click"])
@pytest.mark.parametrize(("value", "expected"), [("0", [(0, "a")]), ("-1", [(-1, "a")])])
def test_late_initializer_structured_list_is_converted(
    backend: str, value: str, expected: list[tuple[int, str]]
) -> None:
    class Tool:
        def __init__(self, pairs: list[tuple[int, str]] | None = None) -> None:
            self.pairs = pairs

        def show(self) -> list[tuple[int, str]] | None:
            return self.pairs

    parser = Interfacy(backend=backend)

    assert parser.invoke(Tool, args=["show", "--pairs", value, "a"]) == expected


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_late_initializer_incomplete_tuple_does_not_execute(backend: str) -> None:
    executed: list[str] = []

    class Tool:
        def __init__(self, pairs: list[tuple[int, str]] | None = None) -> None:
            executed.append("constructed")

        def show(self) -> None:
            executed.append("called")

    parser = Interfacy(backend=backend)

    with pytest.raises(UsageError):
        parser.invoke(Tool, args=["show", "--pairs", "0"])

    assert executed == []


def _prefix_app(**settings: Any) -> Interfacy:
    def report(*, verbose: bool = False, limit: int = 1) -> tuple[bool, int]:
        return verbose, limit

    def publish(*, dry_run: bool = False) -> bool:
        return dry_run

    remote = CommandGroup("remote")
    remote.add_command(publish)
    parser = Interfacy(**settings)
    parser.add_command(report)
    parser.add_group(remote)

    return parser


@pytest.mark.parametrize("backend", ["argparse", "click"])
@pytest.mark.parametrize(
    ("args", "option"),
    [
        (["report", "--verb"], "--verb"),
        (["report", "--lim", "3"], "--lim"),
        (["report", "--lim=3"], "--lim"),
        (["remote", "publish", "--dry"], "--dry"),
    ],
)
def test_option_prefix_fails_as_unknown_option(
    backend: str, args: list[str], option: str, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = _prefix_app(backend=backend)

    with pytest.raises(SystemExit) as failure:
        parser.run(args=args)

    captured = capsys.readouterr()
    assert failure.value.code == 2
    assert captured.out == ""
    assert f"unknown option {option!r}" in captured.err


def test_allow_option_prefixes_accepts_unique_prefixes_at_every_level() -> None:
    parser = _prefix_app(allow_option_prefixes=True)

    assert parser.invoke(args=["report", "--verb", "--lim", "3"]) == (True, 3)
    assert parser.invoke(args=["remote", "publish", "--dry"]) is True


def test_click_backend_rejects_option_prefixes() -> None:
    pytest.importorskip("click")

    with pytest.raises(ConfigurationError, match="allow_option_prefixes"):
        Interfacy(backend="click", allow_option_prefixes=True)

    parser = Interfacy(backend="click")
    with pytest.raises(ConfigurationError, match="allow_option_prefixes"):
        parser.apply_setup(allow_option_prefixes=True)


@pytest.mark.parametrize("backend", ["argparse", "click"])
@pytest.mark.parametrize("values", [[], ["--bogus"], ["-x"]])
def test_late_initializer_list_rejects_missing_values_and_unknown_options(
    backend: str, values: list[str]
) -> None:
    executed: list[str] = []

    class Tool:
        def __init__(self, *, tags: list[str]) -> None:
            executed.append("constructed")

        def show(self) -> None:
            executed.append("called")

    parser = Interfacy(backend=backend, flag_strategy=DefaultFlagStrategy(style="keyword_only"))

    with pytest.raises(UsageError):
        parser.invoke(Tool, args=["show", "--tags", *values])

    assert executed == []


@pytest.mark.parametrize("backend", ["argparse", "click"])
@pytest.mark.parametrize("option", ["--typo", "-x"])
def test_list_option_rejects_unknown_option(backend: str, option: str) -> None:
    def collect(items: list[str] | None = None) -> list[str] | None:
        return items

    parser = Interfacy(backend=backend)
    parser.add_command(collect)

    with pytest.raises(UsageError, match="unknown option"):
        parser.invoke(args=["--items", "one", option, "two"])


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_separator_routes_tokens_to_positional_after_list_option(backend: str) -> None:
    def collect(name: str, *, items: list[str] | None = None) -> tuple[str, list[str] | None]:
        return name, items

    parser = Interfacy(backend=backend)
    parser.add_command(collect)

    assert parser.invoke(args=["--items", "one", "--", "--literal"]) == ("--literal", ["one"])


class TestPowFunctionParsing:
    @pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
    def test_kw_only_abbrev_collision_skips_second_short(self, parser: Interfacy):
        """Verify that short-flag collisions do not fall back to multi-character aliases."""

        def fn_collision(*, value: int = 1, version: int = 2) -> tuple[int, int]:
            return value, version

        parser.add_command(fn_collision)
        args = parser.parse_args(["-v", "3", "--version", "4"])
        assert args == {"value": 3, "version": 4}


class TestMathClassParsing:
    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_from_class(self, parser: Interfacy):
        """Verify parsing of commands derived from class methods and init parameters."""
        parser.add_command(Math)
        args = parser.parse_args(["pow", "2", "-e", "2"])

        assert args == {
            "command": "pow",
            "rounding": 6,
            "pow": {
                "base": 2,
                "exponent": 2,
            },
        }

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_class_initializer_options_can_follow_subcommand(self, parser: Interfacy):
        """Verify class initializer options are accepted after method arguments."""
        parser.add_command(Math)
        args = parser.parse_args(["pow", "2", "-e", "2", "--rounding", "3"])

        assert args == {
            "command": "pow",
            "rounding": 3,
            "pow": {
                "base": 2,
                "exponent": 2,
            },
        }

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_subcommand_option_takes_precedence_over_initializer_option(
        self,
        parser: Interfacy,
    ):
        """Verify options after a subcommand stay on the nearest command that accepts them."""

        class ModeTool:
            def __init__(self, mode: str = "parent") -> None:
                self.mode = mode

            def run(self, mode: str = "child") -> tuple[str, str]:
                return self.mode, mode

        parser.add_command(ModeTool)
        args = parser.parse_args(["run", "--mode", "leaf"])

        assert args == {
            "command": "run",
            "mode": "parent",
            "run": {"mode": "leaf"},
        }

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_initializer_option_after_subcommand_supports_equals_form(
        self,
        parser: Interfacy,
    ):
        """Verify late initializer options support --option=value syntax."""
        parser.add_command(Math)
        args = parser.parse_args(["pow", "2", "--rounding=3"])

        assert args == {
            "command": "pow",
            "rounding": 3,
            "pow": {
                "base": 2,
                "exponent": 2,
            },
        }

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_initializer_negative_boolean_option_can_follow_subcommand(
        self,
        parser: Interfacy,
    ):
        """Verify late initializer options include generated negative boolean aliases."""

        class ToggleTool:
            def __init__(self, enabled: bool = True) -> None:
                self.enabled = enabled

            def run(self) -> bool:
                return self.enabled

        parser.add_command(ToggleTool)
        args = parser.parse_args(["run", "--no-enabled"])

        assert args == {
            "command": "run",
            "enabled": False,
            "run": {},
        }

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_late_initializer_list_option_stops_before_subcommand_option(
        self,
        parser: Interfacy,
    ):
        """Verify variable-length initializer options do not consume child options."""

        class TagsTool:
            def __init__(self, tags: list[str] | None = None) -> None:
                self.tags = tags

            def run(self, count: int = 1) -> tuple[list[str] | None, int]:
                return self.tags, count

        parser.add_command(TagsTool)
        args = parser.parse_args(["run", "--tags", "a", "b", "--count", "2"])

        assert args == {
            "command": "run",
            "tags": ["a", "b"],
            "run": {"count": 2},
        }

    @pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
    def test_required_late_initializer_list_option_is_applied(
        self,
        parser: Interfacy,
    ):
        """Verify required late list initializer options are applied after parsing."""

        class TagsTool:
            def __init__(self, *, tags: list[str]) -> None:
                self.tags = tags

            def run(self) -> list[str]:
                return self.tags

        parser.add_command(TagsTool)
        args = parser.parse_args(["run", "--tags", "a"])

        assert args == {
            "command": "run",
            "tags": ["a"],
            "run": {},
        }

    @pytest.mark.parametrize("parser", ["argparse_kw_only"], indirect=True)
    def test_typed_late_initializer_list_option_parse_error_uses_argparse(
        self,
        parser: Interfacy,
    ):
        """Verify late list conversion errors use argparse parse handling."""

        class TagsTool:
            def __init__(self, *, tags: list[int] | None = None) -> None:
                self.tags = tags

            def run(self) -> list[int] | None:
                return self.tags

        parser.add_command(TagsTool)

        with pytest.raises(UsageError) as failure:
            parser.parse_args(["run", "--tags", "bad"])

        assert failure.value.diagnostic.kind == "invalid_type"
        assert failure.value.diagnostic.argument == "--tags"
        assert "bad" not in str(failure.value)

    @pytest.mark.parametrize("parser", ["click_kw_only"], indirect=True)
    def test_typed_late_initializer_list_option_parse_error_uses_click(
        self,
        parser: Interfacy,
    ):
        """Verify late list conversion errors use the public usage-error contract."""
        pytest.importorskip("click")

        class TagsTool:
            def __init__(self, *, tags: list[int] | None = None) -> None:
                self.tags = tags

            def run(self) -> list[int] | None:
                return self.tags

        parser.add_command(TagsTool)

        with pytest.raises(UsageError) as failure:
            parser.parse_args(["run", "--tags", "bad"])

        assert failure.value.diagnostic.kind == "invalid_type"
        assert failure.value.diagnostic.argument == "--tags"
        assert "bad" not in str(failure.value)

    @pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
    def test_late_initializer_option_error_matches_early_position(self, parser: Interfacy):
        class LevelTool:
            def __init__(self, *, levels: list[int] | None = None) -> None:
                self.levels = levels

            def run(self) -> list[int] | None:
                return self.levels

        parser.add_command(LevelTool)

        messages = []
        for args in (["--levels", "abc", "run"], ["run", "--levels", "abc"]):
            with pytest.raises(UsageError) as failure:
                parser.parse_args(args)

            messages.append(str(failure.value))

        assert messages[0] == messages[1]
        assert "an integer" in messages[1]

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    @pytest.mark.parametrize("args", [["go", "-vq"], ["go", "-qv"], ["-v", "go", "-q"]])
    def test_short_flag_cluster_mixing_initializer_and_method_flags(
        self,
        backend: str,
        args: list[str],
    ) -> None:
        class Tool:
            def __init__(self, verbose: bool = False) -> None:
                self.verbose = verbose

            def go(self, quiet: bool = False) -> tuple[bool, bool]:
                return self.verbose, quiet

        parser = Interfacy(backend=backend)
        parser.add_command(Tool)

        assert parser.invoke(args=args) == (True, True)

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    def test_declared_option_spelled_like_mixed_cluster_takes_precedence(
        self,
        backend: str,
    ) -> None:
        class Tool:
            def __init__(self, verbose: bool = False) -> None:
                self.verbose = verbose

            @params(special=Param(flags="-vq"))
            def go(self, quiet: bool = False, special: bool = False) -> tuple[bool, bool, bool]:
                return self.verbose, quiet, special

        parser = Interfacy(backend=backend)
        parser.add_command(Tool)

        assert parser.invoke(args=["go", "-vq"]) == (False, False, True)
        assert parser.invoke(args=["go", "-v", "-q"]) == (True, True, False)

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    @pytest.mark.parametrize("args", [["-vq", "go"], ["go", "-vq"]])
    def test_declared_initializer_option_spelled_like_child_cluster_takes_precedence(
        self,
        backend: str,
        args: list[str],
    ) -> None:
        class Tool:
            @params(special=Param(flags="-vq"))
            def __init__(self, special: bool = False) -> None:
                self.special = special

            def go(self, verbose: bool = False, quiet: bool = False) -> tuple[bool, bool, bool]:
                return self.special, verbose, quiet

        parser = Interfacy(backend=backend)
        parser.add_command(Tool)

        assert parser.invoke(args=args) == (True, False, False)

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    @pytest.mark.parametrize("args", [["--entries", "[1]", "run"], ["run", "--entries", "[1]"]])
    def test_malformed_initializer_mapping_value_is_usage_error_in_any_position(
        self,
        backend: str,
        args: list[str],
    ) -> None:
        class EntryTool:
            def __init__(self, entries: list[dict[str, int]] | None = None) -> None:
                self.entries = entries

            def run(self) -> list[dict[str, int]] | None:
                return self.entries

        parser = Interfacy(backend=backend)
        parser.add_command(EntryTool)

        with pytest.raises(UsageError, match="--entries"):
            parser.parse_args(args)

    @pytest.mark.parametrize("backend", ["argparse", "click"])
    @pytest.mark.parametrize("args", [["--it", "a", "run"], ["run", "--it", "a"]])
    def test_initializer_option_prefix_rejected_after_subcommand_by_default(
        self,
        backend: str,
        args: list[str],
    ) -> None:
        class ItemTool:
            def __init__(self, items: list[str] | None = None) -> None:
                self.items = items

            def run(self) -> list[str] | None:
                return self.items

        parser = Interfacy(backend=backend)
        parser.add_command(ItemTool)

        with pytest.raises(UsageError, match="--it"):
            parser.invoke(args=args)

    def test_initializer_option_prefix_accepted_after_subcommand_when_enabled(self) -> None:
        class ItemTool:
            def __init__(self, items: list[str] | None = None) -> None:
                self.items = items

            def run(self) -> list[str] | None:
                return self.items

        parser = Interfacy(backend="argparse", allow_option_prefixes=True)
        parser.add_command(ItemTool)

        assert parser.invoke(args=["run", "--it", "a"]) == ["a"]

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_from_instance(self, parser: Interfacy):
        """Verify parsing of commands derived from instance methods."""
        math = Math(rounding=2)
        parser.add_command(math)  # type: ignore[arg-type]

        args = parser.parse_args(["pow", "2", "-e", "2"])
        assert args == {
            "command": "pow",
            "pow": {
                "base": 2,
                "exponent": 2,
            },
        }


class TestMultipleCommands:
    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_from_multiple(self, parser: Interfacy):
        """Verify parsing when multiple commands are registered (subcommand routing)."""
        parser.add_command(pow)
        parser.add_command(Math)

        args = parser.parse_args(["pow", "2", "-e", "2"])
        assert args == {
            "command": "pow",
            "pow": {
                "base": 2,
                "exponent": 2,
            },
        }

        args = parser.parse_args(["math", "pow", "2", "-e", "2"])
        assert args == {
            "command": "math",
            "math": {
                "command": "pow",
                "rounding": 6,
                "pow": {
                    "base": 2,
                    "exponent": 2,
                },
            },
        }

    @pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
    def test_nested_class_initializer_options_can_follow_subcommand(
        self,
        parser: Interfacy,
    ):
        """Verify nested class initializer options are accepted after method arguments."""
        parser.add_command(pow)
        parser.add_command(Math)

        args = parser.parse_args(["math", "pow", "2", "-e", "2", "--rounding", "3"])
        assert args == {
            "command": "math",
            "math": {
                "command": "pow",
                "rounding": 3,
                "pow": {
                    "base": 2,
                    "exponent": 2,
                },
            },
        }


class TestLiterals:
    @pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
    def test_literal_kwarg(self, parser: Interfacy):
        """Verify parsing of Literal arguments from flag input."""
        parser.add_command(fn_literal_arg)
        args = parser.parse_args(["-c", "RED"])
        assert args["color"] == "RED"
