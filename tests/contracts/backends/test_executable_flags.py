from __future__ import annotations

import pytest

from interfacy import CommandGroup, ExecutableFlag, Interfacy
from interfacy.exceptions import ConfigurationError, ReservedFlagError
from tests.fixtures.commands import greet, pow


def _version_flag(text: str = "interfacy 1.2.3") -> ExecutableFlag:
    return ExecutableFlag(
        flags=("-V", "--version"),
        handler=lambda: text,
        help="Show version and exit.",
    )


@pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
def test_root_executable_flag_runs_before_command_dispatch(parser, capsys) -> None:
    parser.apply_setup(executable_flags=[_version_flag()])
    parser.add_command(greet)

    result = parser.invoke(args=["--version"])

    assert result is None

    captured = capsys.readouterr()
    assert "interfacy 1.2.3" in captured.out + captured.err


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_executable_flag_uses_configured_result_printer(
    backend: str, capsys: pytest.CaptureFixture[str]
) -> None:
    printed: list[object] = []
    parser = Interfacy(
        backend=backend,
        print_result=True,
        print_result_func=printed.append,
        executable_flags=[_version_flag("version output")],
    )
    parser.add_command(greet)

    with pytest.raises(SystemExit) as exit_info:
        parser.run(args=["--version"])

    assert exit_info.value.code == 0
    assert printed == ["version output"]
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_embedded_run_only_prints_the_executable_flag_result(
    backend: str, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = Interfacy(
        backend=backend,
        print_result=True,
        sys_exit_enabled=False,
        executable_flags=[_version_flag("version output")],
    )
    parser.add_command(lambda: "command output")

    assert parser.run(args=["--version"]) is None
    assert capsys.readouterr().out == "version output\n"

    assert parser.run(args=[]) == "command output"
    assert capsys.readouterr().out == "command output\n"


@pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
def test_leaf_command_executable_flag_runs_on_command_level(parser, capsys) -> None:
    about_flag = ExecutableFlag(
        flags=("--about",),
        handler=lambda: "friendly greeter",
        help="Show command metadata and exit.",
    )
    parser.add_command(greet, executable_flags=[about_flag])
    parser.add_command(pow)

    result = parser.invoke(args=["greet", "--about"])

    assert result is None

    captured = capsys.readouterr()
    assert "friendly greeter" in captured.out + captured.err


@pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
def test_group_executable_flag_short_circuits_before_missing_subcommand(parser, capsys) -> None:
    tools = CommandGroup("tools")
    tools.add_command(greet)
    parser.add_command(
        tools,
        executable_flags=[
            ExecutableFlag(
                flags=("--about",),
                handler=lambda: "tool suite",
                help="Show tool suite metadata and exit.",
            )
        ],
    )

    result = parser.invoke(args=["tools", "--about"])

    assert result is None

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "tool suite" in combined
    assert "commands:" not in combined.lower()


@pytest.mark.parametrize("parser", ["argparse_req_pos", "click_req_pos"], indirect=True)
def test_single_root_help_merges_parser_and_command_executable_flags(parser) -> None:
    parser.apply_setup(executable_flags=[_version_flag()])
    parser.add_command(
        greet,
        executable_flags=[
            ExecutableFlag(
                flags=("--about",),
                handler=lambda: None,
                help="Show command metadata and exit.",
            )
        ],
    )

    native_parser = parser.build_parser()
    if parser.backend == "argparse":
        help_text = native_parser.format_help()
    else:
        import click

        help_text = native_parser.get_help(click.Context(native_parser))

    assert "--help" in help_text
    assert "--version" in help_text
    assert "--about" in help_text


@pytest.mark.parametrize("parser", ["argparse_kw_only", "click_kw_only"], indirect=True)
def test_executable_flag_collision_with_generated_option_is_rejected(parser) -> None:
    def versioned(*, version: int = 1) -> int:
        return version

    parser.add_command(versioned, executable_flags=[ExecutableFlag(("--version",), lambda: None)])

    with pytest.raises(ReservedFlagError):
        parser.build_parser()


def test_handler_without_inspectable_signature_is_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="signature"):
        ExecutableFlag("--show", dict)


def test_root_executable_flag_cannot_reuse_native_help() -> None:
    with pytest.raises(ReservedFlagError):
        Interfacy(backend="argparse", executable_flags=[ExecutableFlag(("--help",), lambda: None)])
