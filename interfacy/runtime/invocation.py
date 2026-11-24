from __future__ import annotations

import os
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from inspect import isawaitable
from typing import Any, NoReturn

from interfacy.common.console import log_command_error
from interfacy.common.resources import ResourceStack
from interfacy.declarations.executable_flags import ExecutableAction
from interfacy.exceptions import (
    CommandError,
    ConfigurationError,
    DuplicateCommandError,
    InterfacyError,
    InterfacyExit,
    InvalidCommandError,
    PipeInputError,
    ReservedFlagError,
    UnsupportedParameterTypeError,
    UsageError,
)
from interfacy.help.diagnostics import DiagnosticOutput
from interfacy.runtime.executable_flags import (
    ExecutableActionPending,
    execute_executable_flag,
    execute_executable_flag_async,
)
from interfacy.runtime.exit_codes import ExitCode
from interfacy.runtime.policy import RuntimePolicy
from interfacy.runtime.process import set_process_title_from_argv
from interfacy.schema.nodes import ParserSchema

CommandTarget = Callable[..., Any] | type | Any

_CONFIGURATION_ERRORS = (
    ConfigurationError,
    DuplicateCommandError,
    UnsupportedParameterTypeError,
    ReservedFlagError,
    InvalidCommandError,
)


@dataclass(frozen=True, slots=True)
class InvocationInput:
    """
    Parsed arguments together with the schema they were parsed against.

    ``supplied`` is ``namespace`` restricted to the values given on the command line, or
    ``None`` when that is unknown.
    """

    args: tuple[str, ...]
    namespace: dict[str, Any]
    schema: ParserSchema
    supplied: dict[str, Any] | None = None
    resources: ResourceStack = field(default_factory=ResourceStack, repr=False, compare=False)


ParseStep = Callable[[], InvocationInput]
ExecuteStep = Callable[[InvocationInput], Any]
AsyncExecuteStep = Callable[[InvocationInput], Awaitable[Any] | Any]


def resolve_args(args: Sequence[str] | None) -> tuple[str, ...]:
    """Return ``args``, or the process arguments when ``args`` is ``None``."""
    return tuple(sys.argv[1:] if args is None else args)


class InvocationError(Exception):
    def __init__(self, code: int, error: Exception) -> None:
        self.code = code
        self.error = error
        super().__init__(type(error).__name__)


def _execution_error_code(error: Exception) -> int:
    if isinstance(error, PipeInputError):
        return ExitCode.USAGE
    if isinstance(error, UsageError):
        return error.exit_code
    if isinstance(error, _CONFIGURATION_ERRORS):
        return ExitCode.CONFIGURATION
    if isinstance(error, InterfacyError):
        return ExitCode.INTERNAL
    return ExitCode.COMMAND_FAILED


def _is_interrupt(error: BaseException) -> bool:
    if isinstance(error, KeyboardInterrupt):
        return True

    # Only a loaded asyncio can cancel a task; importing it here would slow every startup.
    asyncio = sys.modules.get("asyncio")

    return asyncio is not None and isinstance(error, asyncio.CancelledError)


def _discard_stdout() -> None:
    # The reader closed the pipe; later writes and the interpreter's final flush would fail again.
    try:
        fd = sys.stdout.fileno()
    except (AttributeError, OSError, ValueError):
        return

    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, fd)
    os.close(devnull)


def _parse_error_code(error: Exception) -> int:
    if isinstance(error, CommandError):
        return ExitCode.COMMAND_FAILED
    if isinstance(error, UsageError):
        return error.exit_code
    if isinstance(error, _CONFIGURATION_ERRORS):
        return ExitCode.CONFIGURATION
    return ExitCode.INTERNAL


class InvocationRuntime:
    """
    Run one parse-then-execute cycle under a ``RuntimePolicy``.

    Parse and execute failures are classified into exit codes; executable flags raised during
    parsing are completed in place of execution.
    """

    def __init__(self, policy: RuntimePolicy) -> None:
        self._policy = policy

    def invoke(
        self, parse: ParseStep, execute: ExecuteStep, *, display_result: bool = False
    ) -> Any:
        try:
            result = self._invoke(parse, execute)
        except InterfacyExit:
            return None
        except InvocationError as e:
            raise e.error.with_traceback(e.error.__traceback__) from None

        if display_result:
            self._policy.display(result)

        return result

    async def invoke_async(self, parse: ParseStep, execute: AsyncExecuteStep) -> Any:
        try:
            return await self._invoke_async(parse, execute)
        except InterfacyExit:
            return None
        except InvocationError as e:
            raise e.error.with_traceback(e.error.__traceback__) from None

    def run(self, parse: ParseStep, execute: ExecuteStep) -> NoReturn:
        exit_code: int = ExitCode.SUCCESS
        try:
            result = self._invoke(parse, execute, set_title=True)
        except InterfacyExit as e:
            exit_code = e.code
        except SystemExit:
            raise
        except InvocationError as e:
            exit_code = self._report_failure(e)
        except BaseException as e:
            if not _is_interrupt(e):
                raise

            self._policy.handle_interrupt(e)
            exit_code = ExitCode.INTERRUPTED
        else:
            try:
                self._policy.display(result)
                # Buffered output would otherwise first fail in the interpreter's final flush.
                if sys.stdout is not None:
                    sys.stdout.flush()
            except BrokenPipeError:
                _discard_stdout()

        raise SystemExit(exit_code)

    def _report_failure(self, invocation_error: InvocationError) -> int:
        failure = invocation_error.error
        if isinstance(failure, UsageError):
            try:
                rendered = self._render_diagnostic(failure)
            except InvocationError as rendering_error:
                self._policy.log_exception(rendering_error.error)
                return rendering_error.code

            print(rendered.text.rstrip(), file=rendered.stream)
        elif isinstance(failure, (CommandError, PipeInputError)):
            log_command_error(failure)
        else:
            self._policy.log_exception(failure)

        return invocation_error.code

    def _render_diagnostic(self, failure: UsageError) -> DiagnosticOutput:
        try:
            return self._policy.format_diagnostic(failure)
        except Exception as e:
            raise InvocationError(_parse_error_code(e), e) from e

    def _invoke(self, parse: ParseStep, execute: ExecuteStep, *, set_title: bool = False) -> Any:
        try:
            invocation = self._parse(parse)
        except ExecutableActionPending as e:
            if set_title:
                set_process_title_from_argv()

            self._complete_action(e.action)

        if set_title:
            set_process_title_from_argv()

        return self._execute(execute, invocation)

    async def _invoke_async(self, parse: ParseStep, execute: AsyncExecuteStep) -> Any:
        try:
            invocation = self._parse(parse)
        except ExecutableActionPending as e:
            await self._complete_action_async(e.action)

        return await self._execute_async(execute, invocation)

    def _parse(self, parse: ParseStep) -> InvocationInput:
        try:
            return parse()
        except Exception as e:
            raise InvocationError(_parse_error_code(e), e) from e

    def _complete_action(self, action: ExecutableAction) -> NoReturn:
        try:
            code = execute_executable_flag(
                action.flag,
                display_result_fn=self._policy.result_display_fn,
            )
        except Exception as e:
            raise InvocationError(_parse_error_code(e), e) from e

        raise InterfacyExit(code)

    async def _complete_action_async(self, action: ExecutableAction) -> NoReturn:
        try:
            code = await execute_executable_flag_async(
                action.flag,
                display_result_fn=self._policy.result_display_fn,
            )
        except Exception as e:
            raise InvocationError(_parse_error_code(e), e) from e

        raise InterfacyExit(code)

    def _execute(self, execute: ExecuteStep, invocation: InvocationInput) -> Any:
        try:
            with invocation.resources:
                return execute(invocation)
        except Exception as e:
            raise InvocationError(_execution_error_code(e), e) from e

    async def _execute_async(
        self,
        execute: AsyncExecuteStep,
        invocation: InvocationInput,
    ) -> Any:
        try:
            with invocation.resources:
                result = execute(invocation)
                if isawaitable(result):
                    result = await result
        except Exception as e:
            raise InvocationError(_execution_error_code(e), e) from e
        else:
            return result


__all__ = [
    "CommandTarget",
    "InvocationError",
    "InvocationInput",
    "InvocationRuntime",
    "resolve_args",
]
