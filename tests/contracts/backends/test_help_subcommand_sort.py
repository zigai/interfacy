from typing import Literal

import pytest

from interfacy import CommandGroup, Interfacy
from interfacy.common.terminal import strip_ansi
from interfacy.help import InterfacyLayout
from tests.fixtures.classes import TextTools
from tests.fixtures.commands import attach, greet, pow
from tests.fixtures.help import render_help


class TodoCommands:
    def remove(self) -> str:
        return "remove"

    def add(self) -> str:
        return "add"


def _command_rows(help_text: str) -> list[str]:
    lines = strip_ansi(help_text).splitlines()
    heading = next(index for index, line in enumerate(lines) if line.lower() == "commands:")
    rows: list[str] = []
    for line in lines[heading + 1 :]:
        if not line.strip() or not line.startswith(" "):
            break

        rows.append(line)

    assert rows, "The commands section must contain listing rows"
    indent = min(len(line) - len(line.lstrip()) for line in rows)
    return [
        line.strip().split(maxsplit=1)[0]
        for line in rows
        if len(line) - len(line.lstrip()) == indent
    ]


def test_argparse_help_subcommand_sort_default_insert_order() -> None:
    parser = Interfacy(
        backend="argparse",
    )
    parser.add_command(pow)
    parser.add_command(greet)
    parser.add_command(attach)
    help_text = parser.build_parser().format_help()

    assert help_text.index("pow") < help_text.index("greet") < help_text.index("attach")


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_help_subcommand_sort_alphabetical(backend: Literal["argparse", "click"]) -> None:
    parser = Interfacy(
        backend=backend,
        help_subcommand_sort=["alphabetical"],
    )
    parser.add_command(pow)
    parser.add_command(greet)
    parser.add_command(attach)
    help_text = render_help(parser)

    assert help_text.index("attach") < help_text.index("greet") < help_text.index("pow")


def test_argparse_help_subcommand_sort_layout_default_used_when_user_unset() -> None:
    parser = Interfacy(
        backend="argparse",
        help_layout=InterfacyLayout(help_subcommand_sort_default=["name_length_desc"]),
    )
    parser.add_command(pow, name="run")
    parser.add_command(greet, name="status")
    parser.add_command(attach, name="deploy-service")
    help_text = parser.build_parser().format_help()

    assert help_text.index("deploy-service") < help_text.index("status") < help_text.index("run")


def test_argparse_help_subcommand_sort_user_rules_override_layout_default() -> None:
    parser = Interfacy(
        backend="argparse",
        help_layout=InterfacyLayout(help_subcommand_sort_default=["alphabetical"]),
        help_subcommand_sort=["insert_order"],
    )
    parser.add_command(pow)
    parser.add_command(greet)
    parser.add_command(attach)
    help_text = parser.build_parser().format_help()

    assert help_text.index("pow") < help_text.index("greet") < help_text.index("attach")


def test_argparse_help_subcommand_sort_nested_name_length_desc() -> None:
    parser = Interfacy(
        backend="argparse",
        help_subcommand_sort=["name_length_desc"],
    )
    parser.add_command(TextTools, name="tools")
    root = parser.build_parser()
    help_text = root.format_help()

    assert _command_rows(help_text) == ["prefix-text", "repeat", "join"]
    usage = help_text.split("\n\n", maxsplit=1)[0]
    assert usage.index("prefix-text") < usage.index("repeat") < usage.index("join")


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_help_subcommand_sort_per_command_override(backend: Literal["argparse", "click"]) -> None:
    parser = Interfacy(
        backend=backend,
        help_subcommand_sort=["insert_order"],
    )
    parser.add_command(TodoCommands, help_subcommand_sort=["alphabetical"])
    help_text = render_help(parser)

    assert _command_rows(help_text) == ["add", "remove"]
    usage = help_text.split("\n\n", maxsplit=1)[0]
    assert usage.index("add") < usage.index("remove")


def test_click_help_subcommand_sort_nested_name_length_asc() -> None:
    pytest.importorskip("click")

    parser = Interfacy(
        backend="click",
        help_subcommand_sort=["name_length_asc"],
    )
    parser.add_command(TextTools, name="tools")
    help_text = render_help(parser)

    assert _command_rows(help_text) == ["join", "repeat", "prefix-text"]
    usage = help_text.split("\n\n", maxsplit=1)[0]
    assert usage.index("join") < usage.index("repeat") < usage.index("prefix-text")


@pytest.mark.parametrize("backend", ["argparse", "click"])
@pytest.mark.parametrize("instance", [False, True])
def test_class_subcommands_preserve_declaration_order_by_default(
    backend: Literal["argparse", "click"],
    instance: bool,
) -> None:
    if backend == "click":
        pytest.importorskip("click")

    class Workflow:
        def zebra(self) -> str:
            return "z"

        def alpha(self) -> str:
            return "a"

        def middle(self) -> str:
            return "m"

        repeat_value = middle

    parser = Interfacy(backend=backend)
    parser.add_command(Workflow() if instance else Workflow)
    help_text = render_help(parser)

    assert _command_rows(help_text) == ["zebra", "alpha", "middle", "repeat-value"]
    assert parser.invoke(args=["repeat-value"]) == "m"


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_command_group_preserves_interleaved_command_and_subgroup_insert_order(
    backend: Literal["argparse", "click"],
) -> None:
    if backend == "click":
        pytest.importorskip("click")

    def attach() -> None:
        """Attach files."""

    def doctor() -> None:
        """Check setup."""

    settings = CommandGroup("config", description="Manage configuration.")
    settings.add_command(lambda: None, name="init")

    root = CommandGroup("tool", description="Tool root.")
    root.add_command(attach)
    root.add_group(settings)
    root.add_command(doctor)

    parser = Interfacy(backend=backend, help_subcommand_sort=["insert_order"])
    parser.add_group(root)
    help_text = render_help(parser)

    assert _command_rows(help_text) == ["attach", "config", "doctor"]
