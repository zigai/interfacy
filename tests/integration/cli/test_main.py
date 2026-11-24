from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from platformdirs import user_config_path

from interfacy.cli.main import ExitCode, build_parser, main
from interfacy.introspection.targets import resolve_target, split_target


@pytest.fixture(autouse=True)
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_path = tmp_path / "empty-config.toml"
    config_path.write_text("", encoding="utf-8")
    monkeypatch.setenv("INTERFACY_CONFIG", str(config_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(sys, "path", list(sys.path))


def _write_module(path: Path, source: str) -> None:
    path.write_text(source, encoding="utf-8")


def test_resolve_target_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module_path = tmp_path / "sample_mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "def hello():",
                "    return 'ok'",
                "",
            ]
        ),
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    target = resolve_target("sample_mod:hello")
    assert callable(target)
    assert target() == "ok"


def test_resolve_target_package_module_when_package_directory_exists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package_path = tmp_path / "sample_pkg"
    package_path.mkdir()
    _write_module(package_path / "__init__.py", "def hello():\n    return 'ok'\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))

    target = resolve_target("sample_pkg:hello")

    assert callable(target)
    assert target() == "ok"


def test_resolve_target_file_path(tmp_path: Path) -> None:
    module_path = tmp_path / "entry.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "def hello():",
                "    return 'ok'",
                "",
            ]
        ),
    )

    target = resolve_target(f"{module_path}:hello")
    assert callable(target)
    assert target() == "ok"


def test_resolve_target_file_path_restores_sys_path(tmp_path: Path) -> None:
    module_path = tmp_path / "entry.py"
    _write_module(module_path, "def hello():\n    return 'ok'\n")
    broken_path = tmp_path / "broken.py"
    _write_module(broken_path, "raise RuntimeError('boom')\n")

    before = list(sys.path)
    assert str(tmp_path) not in before

    resolve_target(f"{module_path}:hello")
    assert sys.path == before

    with pytest.raises(RuntimeError, match="boom"):
        resolve_target(f"{broken_path}:hello")

    assert sys.path == before


def test_split_target_windows_drive_path() -> None:
    module_ref, symbol_ref = split_target(r"C:\tmp\entry.py:hello")
    assert module_ref == r"C:\tmp\entry.py"
    assert symbol_ref == "hello"


def test_main_invalid_target_missing_colon(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["nosuchtarget"]) == ExitCode.USAGE
    captured = capsys.readouterr()
    assert "Target must be in the form" in captured.err


def test_main_invalid_target_file_missing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing_path = tmp_path / "missing.py"
    assert main([f"{missing_path}:main"]) == ExitCode.USAGE
    captured = capsys.readouterr()
    assert "Python file not found" in captured.err


def test_main_invalid_target_attribute_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "def exists():",
                "    return 'ok'",
                "",
            ]
        ),
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    assert main(["mod:missing"]) == ExitCode.USAGE
    captured = capsys.readouterr()
    assert "Symbol 'missing' not found" in captured.err
    assert "interfacy_entry_" not in captured.err


def test_main_file_target_missing_symbol_mentions_file_path(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(module_path, "def exists():\n    return 'ok'\n")

    assert main([f"{module_path}:missing"]) == ExitCode.USAGE
    captured = capsys.readouterr()
    assert f"module '{module_path}'" in " ".join(captured.err.split())
    assert "interfacy_entry_" not in captured.err


def test_main_config_paths_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env_path = tmp_path / "custom.toml"
    monkeypatch.setenv("INTERFACY_CONFIG", str(env_path))
    config_home = tmp_path / "config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))

    result = main(["--config-paths"])
    assert result == ExitCode.SUCCESS

    captured = capsys.readouterr()
    lines = [line.strip() for line in captured.out.splitlines() if line.strip()]
    assert lines == [
        str(env_path),
        str(config_home / "interfacy" / "config.toml"),
    ]


def test_main_config_paths_default_without_xdg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("INTERFACY_CONFIG", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

    if sys.platform != "win32":
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
        expected_path = tmp_path / "home" / ".config" / "interfacy" / "config.toml"
    else:
        expected_path = user_config_path("interfacy", appauthor=False) / "config.toml"

    assert main(["--config-paths"]) == ExitCode.SUCCESS
    lines = [line.strip() for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert lines == [str(expected_path)]


def test_main_special_flags_bypass_invalid_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config_path = tmp_path / "bad.toml"
    config_path.write_text(
        "[appearance]\nlayout = 'no-such-layout'\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("INTERFACY_CONFIG", str(config_path))

    assert main(["--config-paths"]) == ExitCode.SUCCESS
    assert str(config_path) in capsys.readouterr().out

    assert main(["--version"]) == ExitCode.SUCCESS
    assert "interfacy" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("config", "detail"),
    [
        ('[appearance]\nlayout = "missing_config_module:Layout"\n', "missing_config_module:Layout"),
        ('[appearance]\nlayout = "datetime:date"\n', "datetime:date"),
        ('[flags]\ntranslation_mode = "invalid"\n', "translation_mode"),
    ],
)
def test_main_reports_config_resolution_failure(
    config: str,
    detail: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(config, encoding="utf-8")
    monkeypatch.setenv("INTERFACY_CONFIG", str(config_path))

    assert main(["--help"]) == ExitCode.CONFIGURATION

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("interfacy:")
    assert detail in captured.err


def test_main_config_import_failure_names_the_failing_dependency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "layout_module_with_broken_import.py").write_text(
        "import dependency_that_is_not_installed\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[appearance]\nlayout = "layout_module_with_broken_import:Layout"\n', encoding="utf-8"
    )
    monkeypatch.setenv("INTERFACY_CONFIG", str(config_path))

    assert main(["--help"]) == ExitCode.CONFIGURATION
    assert "dependency_that_is_not_installed" in capsys.readouterr().err


def test_main_missing_target_is_argparse_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == ExitCode.USAGE
    assert "TARGET is required" in capsys.readouterr().err


def test_main_root_help_is_success(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == ExitCode.SUCCESS

    captured = capsys.readouterr()
    assert "TARGET" in captured.out
    assert captured.err == ""


def test_entrypoint_parser_installs_argcomplete_when_config_enables_completion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Any] = []
    fake_argcomplete = SimpleNamespace(autocomplete=lambda parser: calls.append(parser))
    monkeypatch.setitem(sys.modules, "argcomplete", fake_argcomplete)

    parser = build_parser({"tab_completion": True})

    assert calls == [parser]


def test_main_passthrough_double_dash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "def echo(msg: str) -> str:",
                "    return msg",
                "",
            ]
        ),
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    with pytest.raises(SystemExit) as excinfo:
        main([f"{module_path}:echo", "--", "hi"])

    assert excinfo.value.code == ExitCode.SUCCESS


def test_main_passes_target_version_flag_to_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "def show(version: bool = False) -> bool:",
                "    return version",
                "",
                "def configure_interfacy(parser):",
                "    parser.apply_setup(print_result=True)",
                "",
            ]
        ),
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    with pytest.raises(SystemExit) as excinfo:
        main([f"{module_path}:show", "--version"])

    assert excinfo.value.code == ExitCode.SUCCESS
    captured = capsys.readouterr()
    assert captured.out.strip() == "True"


def test_main_preserves_literal_double_dash_for_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "def echo(value: str) -> str:",
                "    return value",
                "",
            ]
        ),
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    captured: dict[str, list[str]] = {}

    class RecordingInterfacy:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def add_command(self, _target: Any) -> None:
            return None

        def run(self, _target: Any, *, args: list[str]) -> None:
            captured["args"] = args

    monkeypatch.setattr("interfacy.cli.main.Interfacy", RecordingInterfacy)

    result = main([f"{module_path}:echo", "--", "--", "--", "value"])

    assert result == ExitCode.SUCCESS
    assert captured["args"] == ["--", "value"]


def test_main_rejects_parser_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "from interfacy import Interfacy",
                "",
                "def echo(msg: str) -> str:",
                "    return msg",
                "",
                "parser = Interfacy(print_result=False, allow_args_from_file=True)",
                "parser.add_command(echo)",
                "",
            ]
        ),
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    assert main([f"{module_path}:parser", "echo", "hi"]) == ExitCode.USAGE
    captured = capsys.readouterr()
    assert "function, class, or class instance" in captured.err


def test_main_accepts_class_instance_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "class Worker:",
                "    def run(self, name: str) -> str:",
                "        return f'hi {name}'",
                "",
                "worker = Worker()",
                "",
            ]
        ),
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    with pytest.raises(SystemExit) as excinfo:
        main([f"{module_path}:worker", "run", "Ada"])

    assert excinfo.value.code == ExitCode.SUCCESS
    captured = capsys.readouterr()
    assert "hi Ada" not in captured.out


def test_main_rejects_command_group_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "from interfacy import CommandGroup",
                "",
                "def echo(msg: str) -> str:",
                "    return msg",
                "",
                "cli = CommandGroup('app').add_command(echo)",
                "",
            ]
        ),
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    assert main([f"{module_path}:cli", "app", "echo", "hi"]) == ExitCode.USAGE
    captured = capsys.readouterr()
    assert "function, class, or class instance" in captured.err


def test_main_config_print_result_for_function_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "def echo(msg: str) -> str:",
                "    return msg",
                "",
            ]
        ),
    )
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join(
            [
                "[behavior]",
                "print_result = true",
                "",
            ]
        ),
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("INTERFACY_CONFIG", str(config_path))

    with pytest.raises(SystemExit) as excinfo:
        main([f"{module_path}:echo", "hi"])

    assert excinfo.value.code == ExitCode.SUCCESS
    captured = capsys.readouterr()
    assert "hi" in captured.out


def test_main_config_boolean_negative_prefix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "def enabled(value: bool = True) -> bool:",
                "    return value",
                "",
            ]
        ),
    )
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join(
            [
                "[flags]",
                'bool_negative_prefix = "without-"',
                "",
                "[behavior]",
                'backend = "argparse"',
                "print_result = true",
                "",
            ]
        ),
        encoding="utf-8",
    )

    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("INTERFACY_CONFIG", str(config_path))

    with pytest.raises(SystemExit) as excinfo:
        main([f"{module_path}:enabled", "--without-value"])

    assert excinfo.value.code == ExitCode.SUCCESS
    captured = capsys.readouterr()
    assert "False" in captured.out


def test_main_negative_named_boolean_uses_one_way_flag(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "def run(no_stdio: bool = False) -> bool:",
                "    return no_stdio",
                "",
            ]
        ),
    )

    with pytest.raises(SystemExit) as excinfo:
        main([f"{module_path}:run", "--no-stdio"])

    assert excinfo.value.code == ExitCode.SUCCESS
    capsys.readouterr()

    with pytest.raises(SystemExit) as excinfo:
        main([f"{module_path}:run", "--stdio"])

    assert excinfo.value.code == ExitCode.USAGE


def test_main_configure_interfacy_hook_can_register_plugins(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "from interfacy.plugins import InterfacyPlugin, ParseFailureKind, ProvideArgumentValues",
                "",
                "class FillNamePlugin(InterfacyPlugin):",
                "    name = 'fill_name'",
                "",
                "    def recover_parse_failure(self, context, failure):",
                "        if failure.kind is not ParseFailureKind.MISSING_ARGUMENTS:",
                "            return None",
                "        ref = failure.missing_arguments[0]",
                "        return ProvideArgumentValues(values={ref: 'Ada'})",
                "",
                "def echo(*, name: str) -> str:",
                "    return name",
                "",
                "def configure_interfacy(parser):",
                "    parser.apply_setup(print_result=True)",
                "    parser.add_plugin(FillNamePlugin())",
                "",
            ]
        ),
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    with pytest.raises(SystemExit) as excinfo:
        main([f"{module_path}:echo"])

    assert excinfo.value.code == ExitCode.SUCCESS
    captured = capsys.readouterr()
    assert "Ada" in captured.out


def test_main_config_can_load_plugins_before_module_hook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    plugin_path = tmp_path / "plugin_cli_config_mod.py"
    _write_module(
        plugin_path,
        "\n".join(
            [
                "from interfacy.plugins import InterfacyPlugin, ParseFailureKind, ProvideArgumentValues",
                "",
                "configured = False",
                "",
                "class ConfigPlugin(InterfacyPlugin):",
                "    name = 'config_plugin'",
                "",
                "    def configure(self, context):",
                "        global configured",
                "        configured = True",
                "",
                "    def recover_parse_failure(self, context, failure):",
                "        if failure.kind is not ParseFailureKind.MISSING_ARGUMENTS:",
                "            return None",
                "        ref = failure.missing_arguments[0]",
                "        return ProvideArgumentValues(values={ref: 'Config'})",
                "",
            ]
        ),
    )
    module_path = tmp_path / "mod.py"
    _write_module(
        module_path,
        "\n".join(
            [
                "import plugin_cli_config_mod",
                "",
                "def echo(*, name: str) -> str:",
                "    return name",
                "",
                "def configure_interfacy(parser):",
                "    if not plugin_cli_config_mod.configured:",
                "        raise ValueError('config plugins did not run before module hook')",
                "    parser.apply_setup(print_result=True)",
                "",
            ]
        ),
    )
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join(
            [
                "[plugins]",
                'enabled = ["plugin_cli_config_mod:ConfigPlugin"]',
                "",
            ]
        ),
        encoding="utf-8",
    )

    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("INTERFACY_CONFIG", str(config_path))

    with pytest.raises(SystemExit) as excinfo:
        main([f"{module_path}:echo"])

    assert excinfo.value.code == ExitCode.SUCCESS
    captured = capsys.readouterr()
    assert "Config" in captured.out


def test_main_imports_module_target_from_working_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_module(tmp_path / "cwd_target_mod.py", "def hello(name: str) -> str:\n    return name\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", [entry for entry in sys.path if entry not in ("", ".")])

    with pytest.raises(SystemExit) as excinfo:
        main(["cwd_target_mod:hello", "Bob"])

    assert excinfo.value.code == ExitCode.SUCCESS, capsys.readouterr().err


def test_main_target_usage_error_hint_names_the_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_module(tmp_path / "mod.py", "def hello(name: str) -> str:\n    return name\n")
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as excinfo:
        main(["mod.py:hello"])

    assert excinfo.value.code == ExitCode.USAGE
    err = capsys.readouterr().err
    assert "usage: interfacy mod.py:hello" in err
    assert "Run 'interfacy mod.py:hello --help' for usage." in err


def test_main_unimportable_config_plugin_is_configuration_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[plugins]\nenabled = ["missing_plugin_module:Plugin"]\n', encoding="utf-8"
    )
    monkeypatch.setenv("INTERFACY_CONFIG", str(config_path))

    assert main(["app.py:hello"]) == ExitCode.CONFIGURATION
    assert "missing_plugin_module" in capsys.readouterr().err
