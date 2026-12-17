from typing import Annotated, Any, Literal

import pytest
from pydantic import BaseModel, Field

from interfacy import (
    CommandGroup,
    ConfigurationError,
    DiagnosticLayout,
    ExitCode,
    Interfacy,
    InterfacyError,
    UsageError,
)
from interfacy.naming import DefaultFlagStrategy
from interfacy.plugins import AfterParseContext, InterfacyPlugin


@pytest.fixture(params=["argparse", "click"])
def parser(request: pytest.FixtureRequest) -> Interfacy:
    parser_kwargs: dict[str, Any] = {
        "flag_strategy": DefaultFlagStrategy(style="required_positional"),
        "full_error_traceback": True,
        "help_layout": None,
        "print_result": False,
    }
    if request.param == "argparse":
        return Interfacy(backend="argparse", **parser_kwargs)

    pytest.importorskip("click")

    return Interfacy(backend="click", **parser_kwargs)


def test_invoke_returns_integer_command_data(parser: Interfacy) -> None:
    def count() -> int:
        return 7

    assert parser.invoke(count, args=[]) == 7


def test_invoke_raises_usage_error_without_rendering(
    parser: Interfacy,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def greet(name: str) -> str:
        return f"hello {name}"

    with pytest.raises(UsageError):
        parser.invoke(greet, args=[])

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_invoke_raises_configuration_error(parser: Interfacy) -> None:
    with pytest.raises(ConfigurationError, match="No commands were provided"):
        parser.invoke(args=[])


def test_invoke_propagates_command_exception(parser: Interfacy) -> None:
    def fail() -> None:
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        parser.invoke(fail, args=[])


def test_invoke_propagates_interrupt_without_cli_callback(parser: Interfacy) -> None:

    def interrupt() -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        parser.invoke(interrupt, args=[])


def test_invoke_propagates_explicit_system_exit(parser: Interfacy) -> None:
    def abort() -> None:
        raise SystemExit(7)

    with pytest.raises(SystemExit) as error:
        parser.invoke(abort, args=[])

    assert error.value.code == 7


def test_run_prints_integer_data_then_exits_successfully(
    parser: Interfacy,
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser.apply_setup(print_result=True)

    def count() -> int:
        return 7

    with pytest.raises(SystemExit) as error:
        parser.run(count, args=[])

    assert error.value.code == ExitCode.SUCCESS
    assert capsys.readouterr().out == "7\n"


def test_run_maps_usage_failure_and_renders_usage(
    parser: Interfacy,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def greet(name: str) -> str:
        return f"hello {name}"

    with pytest.raises(SystemExit) as error:
        parser.run(greet, args=[])

    assert error.value.code == ExitCode.USAGE
    assert "usage:" in capsys.readouterr().err.lower()


def test_run_maps_configuration_failure(parser: Interfacy) -> None:
    with pytest.raises(SystemExit) as error:
        parser.run(args=[])

    assert error.value.code == ExitCode.CONFIGURATION


def test_run_maps_command_failure(parser: Interfacy) -> None:
    def fail() -> None:
        raise ValueError("boom")

    with pytest.raises(SystemExit) as error:
        parser.run(fail, args=[])

    assert error.value.code == ExitCode.COMMAND_FAILED


def test_run_maps_internal_framework_failure(parser: Interfacy) -> None:
    class BrokenPlugin(InterfacyPlugin):
        def after_parse(
            self,
            context: AfterParseContext,
            namespace: dict[str, Any],
        ) -> dict[str, Any]:
            del context, namespace
            raise InterfacyError("broken plugin")

    def command() -> None:
        return None

    parser.add_plugin(BrokenPlugin())
    with pytest.raises(SystemExit) as error:
        parser.run(command, args=[])

    assert error.value.code == ExitCode.INTERNAL


def test_run_maps_interrupt_and_calls_handler(parser: Interfacy) -> None:
    callbacks: list[str] = []
    runner = Interfacy(
        backend=parser.backend,
        flag_strategy=DefaultFlagStrategy(style="required_positional"),
        on_interrupt=lambda error: callbacks.append(type(error).__name__),
        silent_interrupt=True,
    )

    def interrupt() -> None:
        raise KeyboardInterrupt

    with pytest.raises(SystemExit) as error:
        runner.run(interrupt, args=[])

    assert error.value.code == ExitCode.INTERRUPTED
    assert callbacks == ["KeyboardInterrupt"]


def test_run_maps_help_to_success(parser: Interfacy) -> None:
    def command() -> None:
        return None

    with pytest.raises(SystemExit) as error:
        parser.run(command, args=["--help"])

    assert error.value.code == ExitCode.SUCCESS


@pytest.mark.parametrize("annotated", [False, True])
def test_invoke_raises_usage_error_on_invalid_enum(parser: Interfacy, annotated: bool) -> None:
    from enum import Enum

    class Color(Enum):
        RED = "red"
        BLUE = "blue"

    def set_color(c: Color) -> Color:
        return c

    if annotated:
        set_color.__annotations__["c"] = Annotated[Color, "metadata"]

    with pytest.raises(UsageError, match="invalid choice"):
        parser.invoke(set_color, args=["yellow"])


@pytest.mark.parametrize("value", ["[1]", '"text"'])
def test_invoke_raises_usage_error_on_wrong_json_shape_for_mapping(
    parser: Interfacy, value: str
) -> None:
    def configure(cfg: dict[str, int] | None = None) -> dict[str, int] | None:
        return cfg

    with pytest.raises(UsageError) as failure:
        parser.invoke(configure, args=["--cfg", value])

    assert failure.value.diagnostic is not None
    assert failure.value.diagnostic.kind == "invalid_type"
    assert failure.value.diagnostic.argument == "--cfg"
    assert str(failure.value) == "'--cfg' requires a valid value"


class Credentials(BaseModel):
    token: str = Field(min_length=32)


@pytest.mark.parametrize("full_traceback", [False, True])
def test_run_reports_rejected_model_flag_without_its_value(
    parser: Interfacy,
    full_traceback: bool,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def command(credentials: Credentials) -> str:
        return credentials.token

    parser.apply_setup(full_error_traceback=full_traceback)
    rejected = "synthetic-credential"

    with pytest.raises(SystemExit) as e:
        parser.run(command, args=["--credentials.token", rejected])

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--credentials.token" in captured.err
    assert "at least 32 characters" in captured.err
    assert rejected not in captured.err
    assert "ValidationError" not in captured.err
    assert e.value.code == ExitCode.USAGE


@pytest.mark.parametrize("full_traceback", [False, True])
def test_run_hides_input_of_validation_error_raised_by_command(
    parser: Interfacy,
    full_traceback: bool,
    capsys: pytest.CaptureFixture[str],
) -> None:
    rejected = "synthetic-response-body"

    def command() -> None:
        Credentials(token=rejected)

    parser.apply_setup(full_error_traceback=full_traceback)

    with pytest.raises(SystemExit) as e:
        parser.run(command, args=[])

    captured = capsys.readouterr()
    assert "ValidationError: token: String should have at least 32 characters" in captured.err
    assert rejected not in captured.err
    assert e.value.code == ExitCode.COMMAND_FAILED


@pytest.mark.parametrize("full_traceback", [False, True])
def test_run_prints_command_exception_message_without_its_chain(
    parser: Interfacy,
    full_traceback: bool,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def command() -> None:
        cause = ValueError("chained detail")
        raise RuntimeError("disk is full") from cause

    parser.apply_setup(full_error_traceback=full_traceback)

    with pytest.raises(SystemExit) as e:
        parser.run(command, args=[])

    captured = capsys.readouterr()
    assert "RuntimeError: disk is full" in captured.err
    assert "chained detail" not in captured.err
    assert e.value.code == ExitCode.COMMAND_FAILED
    assert e.value.__cause__ is None
    assert e.value.__context__ is None


@pytest.mark.parametrize(
    ("args", "kind", "argument"),
    [
        ([], "missing_argument", "--workers"),
        (["--workers"], "missing_value", "--workers"),
        (["--workers", "private-input"], "invalid_type", "--workers"),
        (["--workers", "2", "--mode", "private-input"], "invalid_choice", "--mode"),
        (["--workers", "2", "--unknown"], "unknown_option", "--unknown"),
        (["--workers", "2", "private-input"], "unexpected_argument", None),
    ],
)
def test_parse_diagnostic_classifies_input_without_exposing_values(
    parser: Interfacy,
    args: list[str],
    kind: str,
    argument: str | None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser.apply_setup(flag_strategy=DefaultFlagStrategy(style="keyword_only"))

    def command(*, workers: int, mode: Literal["fast", "slow"] = "fast") -> None:
        pytest.fail("Rejected input must not execute the command")

    with pytest.raises(UsageError) as failure:
        parser.invoke(command, args=args)

    diagnostic = failure.value.diagnostic
    assert diagnostic is not None
    assert diagnostic.kind == kind
    assert diagnostic.argument == argument
    assert "private-input" not in str(failure.value)
    assert capsys.readouterr() == ("", "")


def test_positional_diagnostic_uses_the_displayed_metavar(
    parser: Interfacy,
) -> None:
    def command(count: int) -> None:
        pytest.fail("Rejected input must not execute")

    with pytest.raises(UsageError) as failure:
        parser.invoke(command, args=["private-input"])

    assert failure.value.diagnostic.argument == "COUNT"
    assert failure.value.diagnostic.kind == "invalid_type"
    assert "private-input" not in str(failure.value)


@pytest.mark.parametrize(
    ("style", "values", "argument"),
    [
        ("required_positional", ["rejected-value", "label"], "PAIR"),
        ("keyword_only", ["--pair", "rejected-value", "label"], "--pair"),
    ],
)
def test_nested_structured_conversion_reports_leaf_diagnostic(
    parser: Interfacy,
    style: str,
    values: list[str],
    argument: str,
    capsys: pytest.CaptureFixture[str],
    script_invocation: None,
) -> None:
    parser.apply_setup(flag_strategy=DefaultFlagStrategy(style=style))

    def upload_item(pair: tuple[int, str]) -> None:
        pytest.fail("Rejected input must not execute")

    project = CommandGroup("project")
    project.add_command(upload_item)
    parser.add_command(project)
    args = ["project", "upload-item", *values]

    with pytest.raises(UsageError) as failure:
        parser.invoke(args=args)

    diagnostic = failure.value.diagnostic
    assert diagnostic is not None
    assert diagnostic.kind == "invalid_type"
    assert diagnostic.command_path == ("project", "upload-item")
    assert diagnostic.argument == argument
    assert "rejected-value" not in str(failure.value)
    assert "tool project upload-item" in failure.value.usage
    assert capsys.readouterr() == ("", "")

    with pytest.raises(SystemExit) as failure:
        parser.run(args=args)

    captured = capsys.readouterr()
    assert failure.value.code == 2
    assert captured.out == ""
    assert f"error: {argument!r} requires a valid value" in captured.err
    assert "usage: tool project upload-item" in captured.err
    assert "Run 'tool project upload-item --help'" in captured.err
    assert "rejected-value" not in captured.err


def test_unknown_command_is_concise_and_suggests_without_executing(
    parser: Interfacy,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    script_invocation: None,
) -> None:
    monkeypatch.setenv("NO_COLOR", "1")

    def command() -> None:
        pytest.fail("A spelling suggestion must not execute the command")

    parser.add_command(command, name="publish")
    parser.add_command(command, name="inspect")
    with pytest.raises(SystemExit) as failure:
        parser.run(args=["insect"])

    captured = capsys.readouterr()
    assert failure.value.code == 2
    assert captured.out == ""
    assert captured.err == (
        "error: unknown command 'insect'\n\n"
        "Did you mean 'inspect'?\n\n"
        "Run 'tool --help' for usage.\n"
    )


def test_distant_unknown_command_lists_available_commands(
    parser: Interfacy,
    capsys: pytest.CaptureFixture[str],
    script_invocation: None,
) -> None:
    parser.add_command(lambda: None, name="publish")
    parser.add_command(lambda: None, name="inspect")

    with pytest.raises(SystemExit):
        parser.run(args=["xyz"])

    captured = capsys.readouterr()
    assert "Available commands: publish, inspect" in captured.err
    assert "Did you mean" not in captured.err
    assert "usage:" not in captured.err.lower()


@pytest.mark.parametrize("help_flags", [("--assist",), ("-?", "--assist")])
def test_error_hint_uses_only_configured_help_flags(
    parser: Interfacy,
    help_flags: tuple[str, ...],
    capsys: pytest.CaptureFixture[str],
    script_invocation: None,
) -> None:
    parser.apply_setup(help_flags=help_flags)
    parser.add_command(lambda: None, name="publish")
    parser.add_command(lambda: None, name="inspect")

    with pytest.raises(SystemExit):
        parser.run(args=["xyz"])

    output = capsys.readouterr().err
    assert "--help" not in output
    assert f"Run 'tool {help_flags[0]}'" in output


def test_unknown_option_does_not_echo_attached_value(
    parser: Interfacy,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        parser.run(lambda: None, args=["--unknown=private-input"])

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "unknown option '--unknown'" in captured.err
    assert "private-input" not in captured.err


def test_diagnostic_layout_changes_presentation_not_failure(
    parser: Interfacy,
    capsys: pytest.CaptureFixture[str],
    script_invocation: None,
) -> None:
    parser.apply_setup(
        diagnostic_layout=DiagnosticLayout(
            error_prefix="invalid:", sections=("message",), indent="  "
        )
    )
    parser.add_command(lambda: None, name="publish")
    parser.add_command(lambda: None, name="inspect")

    with pytest.raises(SystemExit) as failure:
        parser.run(args=["xyz"])

    assert failure.value.code == 2
    assert capsys.readouterr() == ("", "  invalid: unknown command 'xyz'\n")


@pytest.mark.parametrize("environment", [{"NO_COLOR": "1"}, {"TERM": "dumb"}, {}])
def test_redirected_diagnostics_are_plain_and_wrap_at_terminal_width(
    parser: Interfacy,
    environment: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    script_invocation: None,
) -> None:
    monkeypatch.setenv("COLUMNS", "38")
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    parser.add_command(lambda: None, name="publish")
    parser.add_command(lambda: None, name="inspect")
    parser.add_command(lambda: None, name="synchronize")

    with pytest.raises(SystemExit):
        parser.run(args=["xyz"])

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "\x1b[" not in captured.err
    assert max(map(len, captured.err.splitlines())) <= 38


def test_param_bounds_validator_secret_env_hide_default_and_temporal_metavars(
    parser: Interfacy,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from datetime import date, datetime, timedelta
    from typing import NewType

    from interfacy import Param, params

    UserId = NewType("UserId", int)

    def check_token(val: str) -> str:
        if len(val) < 8:
            raise ValueError("token too short")

        return val

    def check_host(val: str) -> str:
        if " " in val:
            raise ValueError("host must not contain spaces")

        return val

    @params(
        port=Param(min=1, max=65535, env="APP_PORT"),
        host=Param(validator=check_host, hide_default=True),
        token=Param(validator=check_token, secret=True),
    )
    def serve(
        port: int = 8080,
        host: str = "127.0.0.1",
        token: str = "default-token",
        timeout: timedelta = timedelta(seconds=30),
        since: datetime | None = None,
        day: date | None = None,
        uid: UserId = UserId(1),
    ) -> tuple[int, str, str]:
        del timeout, since, day, uid
        return port, host, token

    parser.add_command(serve)

    # Bounds failure surfaces safe range reason without echoing raw input
    with pytest.raises(UsageError) as err:
        parser.invoke(args=["--port", "70000"])

    assert err.value.exit_code == 2
    assert "must be between 1 and 65535" in str(err.value)
    assert "70000" not in str(err.value)

    # Custom validator surfaces safe reason on non-secret parameter
    with pytest.raises(UsageError) as host_err:
        parser.invoke(args=["--host", "bad host"])

    assert "host must not contain spaces" in str(host_err.value)
    assert "bad host" not in str(host_err.value)

    # Secret parameter suppresses both raw input AND validator detail
    with pytest.raises(UsageError) as secret_err:
        parser.invoke(args=["--token", "abc"])

    assert "abc" not in str(secret_err.value)
    assert "token too short" not in str(secret_err.value)

    # Help renders <1-65535>, [env: APP_PORT] before [default: 8080], hides host default,
    # and uses semantic temporal/NewType metavars
    with pytest.raises(SystemExit) as help_exit:
        parser.run(args=["--help"])

    assert help_exit.value.code == 0
    help_text = capsys.readouterr().out
    assert "<1-65535>" in help_text
    assert "[env: APP_PORT] [default: 8080]" in help_text
    assert "127.0.0.1" not in help_text
    assert "<duration>" in help_text
    assert "<timestamp>" in help_text
    assert "<date>" in help_text
    assert "<int>" in help_text

    # Boolean parameter rejects min/max
    @params(flag=Param(min=0))
    def bad_bool(flag: bool = False) -> bool:
        return flag

    with pytest.raises(ConfigurationError, match="cannot configure boolean parameter"):
        Interfacy(backend="argparse", print_result=False).invoke(bad_bool, args=[])
