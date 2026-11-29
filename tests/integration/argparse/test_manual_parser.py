from __future__ import annotations

import argparse
import re
import sys
from io import StringIO

import pytest

from interfacy.backends.argparse import ArgumentParser
from interfacy.common.terminal import strip_ansi
from interfacy.exceptions import InterfacyExit, UsageError
from interfacy.help import DiagnosticLayout, Modern


def build_parser(*, sys_exit_enabled: bool = True) -> ArgumentParser:
    parser = ArgumentParser(prog="deploy", sys_exit_enabled=sys_exit_enabled)
    parser.add_argument("environment", choices=("staging", "production"))
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("status").add_argument("--count", type=int)

    return parser


@pytest.mark.parametrize(
    ("args", "usage"),
    [
        (["--help"], "usage: deploy [--help] ENVIRONMENT {status}"),
        (
            ["staging", "status", "--help"],
            "usage: deploy ENVIRONMENT status [--help] [--count <int>]",
        ),
    ],
)
def test_manual_parser_help_prints_help_and_exits_zero(
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    usage: str,
) -> None:
    parser = build_parser()

    with pytest.raises(SystemExit) as excinfo:
        parser.parse_args(args)

    captured = capsys.readouterr()
    assert excinfo.value.code == 0
    assert captured.out.splitlines()[0] == usage
    assert captured.err == ""


@pytest.mark.parametrize(
    ("args", "usage", "error_prefix"),
    [
        (
            ["qa"],
            "usage: deploy [OPTIONS] ENVIRONMENT {status}",
            "error: invalid choice for 'ENVIRONMENT'",
        ),
        (
            ["staging", "status", "--count", "x"],
            "usage: deploy ENVIRONMENT status [OPTIONS]",
            "error: '--count' requires an integer",
        ),
    ],
)
def test_manual_parser_usage_error_reports_to_stderr_and_exits_two(
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    usage: str,
    error_prefix: str,
) -> None:
    parser = build_parser()

    with pytest.raises(SystemExit) as excinfo:
        parser.parse_args(args)

    captured = capsys.readouterr()
    assert excinfo.value.code == 2
    assert captured.out == ""
    assert usage in captured.err
    assert captured.err.splitlines()[0] == error_prefix
    assert "[interfacy]" not in captured.err


@pytest.mark.parametrize("args", [["--help"], ["staging", "status", "--help"]])
def test_manual_parser_without_sys_exit_raises_interfacy_exit_for_help(
    capsys: pytest.CaptureFixture[str],
    args: list[str],
) -> None:
    parser = build_parser(sys_exit_enabled=False)

    with pytest.raises(InterfacyExit) as excinfo:
        parser.parse_args(args)

    assert excinfo.value.code == 0
    assert capsys.readouterr().out.startswith("usage: deploy")


def test_manual_parser_without_sys_exit_raises_usage_error_from_subcommand(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = build_parser(sys_exit_enabled=False)

    with pytest.raises(UsageError) as excinfo:
        parser.parse_args(["staging", "status", "--count", "x"])

    assert str(excinfo.value) == "'--count' requires an integer"
    assert excinfo.value.diagnostic.kind == "invalid_type"
    assert excinfo.value.usage == "usage: deploy ENVIRONMENT status [OPTIONS]\n"
    assert capsys.readouterr().err == ""


def build_parser_with_many_flags(*, sys_exit_enabled: bool = True) -> ArgumentParser:
    parser = ArgumentParser(prog="manual", sys_exit_enabled=sys_exit_enabled)
    for index in range(12):
        parser.add_argument(f"--flag-{index}", action="store_true")

    parser.add_argument("--level", type=int)
    parser.add_argument("--name", required=True)
    parser.add_argument("target")

    return parser


@pytest.mark.parametrize(
    ("args", "kind"),
    [
        (["x"], "missing_argument"),
        (["x", "--name", "n", "--level", "bad"], "invalid_type"),
        (["x", "--name", "n", "y"], "unexpected_argument"),
    ],
)
def test_manual_parser_usage_error_collapses_optional_flags(
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    kind: str,
) -> None:
    usage = "usage: manual [OPTIONS] --name <string> TARGET\n"

    with pytest.raises(UsageError) as failure:
        build_parser_with_many_flags(sys_exit_enabled=False).parse_args(args)

    assert failure.value.diagnostic.kind == kind
    assert failure.value.usage == usage

    with pytest.raises(SystemExit) as exit_info:
        build_parser_with_many_flags().parse_args(args)

    assert exit_info.value.code == 2
    assert f"\n\n{usage}\n" in capsys.readouterr().err


def test_manual_parser_usage_omits_options_placeholder_without_optional_flags() -> None:
    parser = ArgumentParser(prog="manual", add_help=False, sys_exit_enabled=False)
    parser.add_argument("target")

    with pytest.raises(UsageError) as failure:
        parser.parse_args([])

    assert failure.value.usage == "usage: manual TARGET\n"


def test_manual_parser_inherits_diagnostic_layout_without_disabled_help_hint(capsys):
    parser = ArgumentParser(
        prog="tool",
        add_help=False,
        diagnostic_layout=DiagnosticLayout(error_prefix="invalid:"),
    )
    child = parser.add_subparsers(dest="command").add_parser("publish", add_help=False)
    child.add_argument("--count", type=int)

    with pytest.raises(SystemExit) as failure:
        parser.parse_args(["publish", "--count", "private-input"])

    captured = capsys.readouterr()
    assert failure.value.code == 2
    assert captured.out == ""
    assert captured.err.startswith("invalid: '--count' requires an integer")
    assert "Run '" not in captured.err
    assert "private-input" not in captured.err


def test_nested_manual_parser_uses_leaf_metavar_for_append_action() -> None:
    parser = ArgumentParser(prog="manual")
    subparsers = parser.add_subparsers(dest="command", required=True)
    deploy = subparsers.add_parser("deploy")
    deploy.add_argument("--tag", action="append", default=None, help="Attach a tag.")

    help_text = deploy.format_help()
    assert "--tag <string...>" in help_text
    assert "DEPLOY__TAG" not in help_text


def test_manual_parser_help_includes_deferred_commands_and_aliases() -> None:
    parser = ArgumentParser(prog="manual")
    subparsers = parser.add_subparsers(dest="command", required=True)
    built: list[str] = []

    def build_clone() -> None:
        built.append("clone")
        subparsers.add_parser("clone", aliases=("cl",), help="Clone a repository.")

    def build_status() -> None:
        built.append("status")
        subparsers.add_parser("status", help="Show current status.")

    subparsers.add_deferred_parser(
        "clone", aliases=("cl",), help="Clone a repository.", build=build_clone
    )
    subparsers.add_deferred_parser("status", help="Show current status.", build=build_status)
    assert built == []

    help_text = parser.format_help()

    assert "{clone,status}" in help_text
    assert "clone, cl" in help_text
    assert "clone (cl)" not in help_text
    assert "Clone a repository." in help_text
    assert "Show current status." in help_text
    assert built == ["clone", "status"]
    assert parser.format_help() == help_text
    assert built == ["clone", "status"]
    assert subparsers.choices["clone"] is subparsers.choices["cl"]
    assert parser.parse_args(["cl"]).command == "cl"


@pytest.mark.parametrize("existing_deferred", [False, True])
@pytest.mark.parametrize(
    ("name", "aliases"),
    [
        ("existing", ()),
        ("alias", ()),
        ("new", ("existing",)),
        ("new", ("free", "alias")),
    ],
)
def test_deferred_parser_rejects_conflicts_without_mutating_registration(
    existing_deferred: bool, name: str, aliases: tuple[str, ...]
) -> None:
    parser = ArgumentParser(prog="manual")
    subparsers = parser.add_subparsers(dest="command")
    built: list[str] = []

    def build_existing() -> None:
        built.append("existing")
        subparsers.add_parser("existing", aliases=("alias",)).set_defaults(marker="original")

    if existing_deferred:
        subparsers.add_deferred_parser("existing", aliases=("alias",), build=build_existing)
    else:
        build_existing()

    original_choices = dict(subparsers.choices)
    original_help = list(subparsers._choices_actions)

    with pytest.raises(ValueError, match="conflicting subparser"):
        subparsers.add_deferred_parser(name, aliases=aliases, build=lambda: built.append("new"))

    assert dict(subparsers.choices) == original_choices
    assert subparsers._choices_actions == original_help
    assert built == ([] if existing_deferred else ["existing"])
    assert parser.parse_args(["alias"]).existing.marker == "original"
    assert built == ["existing"]


def test_argument_parser_defaults_to_standard_layout() -> None:
    parser = ArgumentParser(prog="manual")
    parser.add_argument("--level", type=int, default=2, help="Set output level.")
    parser.add_argument("--hidden", help=argparse.SUPPRESS)
    parser.add_argument("--required", default=7, required=True, metavar="Mixed_Case")

    help_text = parser.format_help()

    usage = help_text.split("\n\n", 1)[0]
    assert "usage: manual" in usage
    assert "--required <Mixed_Case>" in usage
    assert "[--level <int>]" in usage
    assert "--level <int>" in help_text
    assert "--hidden" not in help_text
    assert "[default: 7]" not in help_text
    assert "[default: 2]" in help_text
    assert "Defaults to 2." not in help_text


def test_argument_parser_disables_argparse_usage_colors_when_python_colors_forced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHON_COLORS", "1")
    parser = ArgumentParser(prog="agentctl pi", sys_exit_enabled=False)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("new", "send", "skill", "slash", "steer", "rename"):
        subparsers.add_parser(name)

    with pytest.raises(UsageError) as excinfo:
        parser.parse_args(["status"])

    assert str(excinfo.value) == "unknown command 'status'"
    assert excinfo.value.usage == strip_ansi(excinfo.value.usage or "")


@pytest.mark.skipif(
    sys.version_info < (3, 15), reason="stream-aware formatters require Python 3.15"
)
@pytest.mark.parametrize("color", [False, True])
def test_argument_parser_formatter_preserves_output_stream(color: bool) -> None:
    parser = ArgumentParser(prog="manual", color=color)
    stream = StringIO()

    formatter = parser._get_formatter(file=stream)

    assert formatter._theme_file is stream
    assert formatter._theme_color is color


def test_manual_argument_parser_help_position_keeps_long_option_description_inline() -> None:
    parser = ArgumentParser(prog="manual", help_position=42)
    parser.add_argument(
        "-d",
        "--disable-job-duration-limit",
        action="store_true",
        help="Disable the per-job duration limit.",
    )

    help_text = parser.format_help()

    assert re.search(
        r"^\s*-d, --disable-job-duration-limit\s+Disable the per-job duration limit\.$",
        help_text,
        re.MULTILINE,
    )


def test_manual_modern_layout_renders_template_details_without_attached_schema() -> None:
    parser = ArgumentParser(
        prog="deploy",
        description="Deploy an application build.",
        help_layout=Modern(),
    )
    parser.add_argument(
        "environment",
        choices=("staging", "production"),
        help="Target environment.",
    )
    parser.add_argument("--region", default="us-east-1", help="Cloud region.")
    parser.add_argument(
        "--strategy",
        choices=("rolling", "blue-green", "canary"),
        default="rolling",
        help="Deployment strategy.",
    )
    parser.add_argument(
        "--color",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable color output.",
    )

    help_text = re.sub(r"\x1b\[[0-9;]*m", "", parser.format_help())

    assert "↳ choices: staging, production" in help_text
    assert "↳ type: str | default: us-east-1" in help_text
    assert "↳ choices: rolling, blue-green, canary | default: rolling" in " ".join(
        help_text.split()
    )
    assert "--no-color" in help_text
    assert "↳ default: true" not in help_text


def test_manual_modern_layout_lists_subcommands_without_attached_schema() -> None:
    parser = ArgumentParser(
        prog="manual",
        description="Manual CLI.",
        help_layout=Modern(),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("clone", help="Clone a repository.")
    subparsers.add_parser("status", help="Show current status.")

    help_text = re.sub(r"\x1b\[[0-9;]*m", "", parser.format_help())

    assert "{clone,status}" in help_text
    assert re.search(r"^\s*clone\s+Clone a repository\.$", help_text, re.MULTILINE)
    assert re.search(r"^\s*status\s+Show current status\.$", help_text, re.MULTILINE)
