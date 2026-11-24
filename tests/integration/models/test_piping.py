from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

import pytest

from interfacy import Interfacy


@dataclass
class PipedUser:
    name: str
    age: int


def test_piping_into_expanded_dataclass(pipe_stdin: Callable[[str], None]) -> None:
    """Verify piping JSON into a dataclass command with expand_model_params=True populates model."""

    def consume_user(user: PipedUser) -> PipedUser:
        return user

    cli = Interfacy(sys_exit_enabled=False)
    cli.add_command(consume_user, pipe_targets="user")

    payload = json.dumps({"name": "Alice", "age": 30})
    pipe_stdin(payload)

    assert cli.invoke(args=[]) == PipedUser(name="Alice", age=30)


@pytest.mark.parametrize("backend", ["argparse", "click"])
@pytest.mark.parametrize(
    ("priority", "args", "payload", "expected"),
    [
        (
            "pipe",
            ["--user.name", "cli", "--user.age", "18"],
            '{"name": "pipe", "age": 30}',
            PipedUser("pipe", 30),
        ),
        ("cli", ["--user.name", "cli"], '{"name": "pipe", "age": 30}', PipedUser("cli", 30)),
        ("cli", ["--user.name", "cli", "--user.age", "18"], "invalid", PipedUser("cli", 18)),
    ],
)
def test_expanded_model_pipe_priority(
    backend: str, priority: str, args: list[str], payload: str, expected: PipedUser, pipe_stdin
) -> None:
    def command(user: PipedUser) -> PipedUser:
        return user

    app = Interfacy(backend=backend)
    app.add_command(command, pipe_targets={"bindings": "user", "priority": priority})
    pipe_stdin(payload)

    assert app.invoke(args=args) == expected
