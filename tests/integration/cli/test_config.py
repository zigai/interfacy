from __future__ import annotations

from pathlib import Path

import pytest
from platformdirs import user_config_path

from interfacy import UNSET, Interfacy
from interfacy.cli.config import (
    apply_config_defaults,
    get_default_config_paths,
    load_config,
)
from interfacy.cli.main import build_runner_kwargs
from interfacy.exceptions import ConfigurationError, UsageError
from interfacy.help import Aligned, AlignedTyped, InterfacyLayout, Modern
from interfacy.help.colors import Aurora
from interfacy.naming.abbreviations import DefaultAbbreviationGenerator
from interfacy.naming.flag_strategy import DefaultFlagStrategy
from interfacy.plugins import InterfacyPlugin

BOOLEAN_SETTINGS = (
    "print_result",
    "tab_completion",
    "full_error_traceback",
    "allow_args_from_file",
    "include_inherited_methods",
    "include_protected_methods",
    "include_private_methods",
    "include_staticmethods",
    "include_classmethods",
    "silent_interrupt",
    "expand_model_params",
)


@pytest.mark.parametrize("name", BOOLEAN_SETTINGS)
@pytest.mark.parametrize("literal", ['"false"', '"true"', "0", "1", '"null"'])
def test_load_config_rejects_invalid_boolean_values(
    tmp_path: Path,
    name: str,
    literal: str,
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(f"[behavior]\n{name} = {literal}\n", encoding="utf-8")

    with pytest.raises(ConfigurationError, match=rf"{name} must be a bool"):
        apply_config_defaults(load_config(config_path), {})


@pytest.mark.parametrize("name", BOOLEAN_SETTINGS)
@pytest.mark.parametrize("value", [True, False])
def test_load_config_preserves_boolean_values(tmp_path: Path, name: str, value: bool) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(f"[behavior]\n{name} = {str(value).lower()}\n", encoding="utf-8")

    resolved = apply_config_defaults(load_config(config_path), {})

    assert resolved[name] is value
    assert apply_config_defaults(load_config(config_path), {name: not value})[name] is not value


@pytest.mark.parametrize("name", BOOLEAN_SETTINGS)
def test_load_config_rejects_null_boolean_literal(tmp_path: Path, name: str) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(f"[behavior]\n{name} = null\n", encoding="utf-8")

    with pytest.raises(ConfigurationError, match="Invalid TOML"):
        apply_config_defaults(load_config(config_path), {})


def test_load_config_omits_absent_boolean_values(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text("[behavior]\n", encoding="utf-8")

    config = load_config(config_path)
    assert all(getattr(config, name) is None for name in BOOLEAN_SETTINGS)
    assert apply_config_defaults(config, {}) == {"auto_short_flags": True}


@pytest.mark.parametrize("backend", ["argparse", "click"])
def test_config_short_flags_reach_public_invocation(tmp_path: Path, backend: str) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text("[abbreviations]\nauto_short_flags = false\n", encoding="utf-8")
    settings = apply_config_defaults(load_config(config_path), {"backend": backend})
    parser = Interfacy(**build_runner_kwargs(settings))

    def serve(host: str = "local") -> str:
        return host

    parser.add_command(serve)
    assert parser.invoke(args=["--host", "remote"]) == "remote"

    with pytest.raises(UsageError):
        parser.invoke(args=["-h", "remote"])

    parser.apply_setup(auto_short_flags=True)
    assert parser.invoke(args=["-h", "remote"]) == "remote"


@pytest.mark.parametrize("literal", ['"false"', "0", "1"])
def test_config_rejects_non_boolean_auto_short_flags(tmp_path: Path, literal: str) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(f"[abbreviations]\nauto_short_flags = {literal}\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="auto_short_flags must be a bool"):
        apply_config_defaults(load_config(config_path), {})


@pytest.mark.parametrize("layout_type", [Aligned, AlignedTyped])
def test_aligned_presets_resolve_through_shared_base(layout_type: type[Aligned]) -> None:
    resolved = apply_config_defaults({"help_layout": layout_type.__name__}, {})
    assert isinstance(resolved["help_layout"], layout_type)


def test_load_config_and_apply_defaults(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join(
            [
                "[appearance]",
                'layout = "modern"',
                'colors = "aurora"',
                "",
                "[flags]",
                'strategy = "default"',
                'style = "keyword_only"',
                'translation_mode = "snake"',
                'help_option_sort = ["bool_last", "alphabetical"]',
                'help_subcommand_sort = ["name_length_desc"]',
                'bool_negative_prefix = "without-"',
                'help_flags = ["-?", "--help"]',
                "",
                "[abbreviations]",
                'generator = "default"',
                "max_generated_len = 2",
                'scope = "all_options"',
                "",
                "[behavior]",
                'backend = "argparse"',
                "print_result = true",
                "include_protected_methods = true",
                "include_private_methods = true",
                "include_staticmethods = false",
                'method_skips = ["close", "setup", "close"]',
                "expand_model_params = false",
                "model_expansion_max_depth = 2",
                "parse_recovery_max_attempts = 4",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    config = load_config(config_path)
    overrides = apply_config_defaults(config, {})

    assert isinstance(overrides["help_layout"], Modern)
    assert isinstance(overrides["help_colors"], Aurora)
    assert isinstance(overrides["flag_strategy"], DefaultFlagStrategy)
    assert overrides["flag_strategy"].style == "keyword_only"
    assert overrides["flag_strategy"].translation_mode == "snake"
    assert isinstance(overrides["abbreviation_gen"], DefaultAbbreviationGenerator)
    assert overrides["abbreviation_gen"].max_generated_len == 2
    assert overrides["abbreviation_max_generated_len"] == 2
    assert overrides["abbreviation_scope"] == "all_options"
    assert overrides["help_option_sort"] == ["bool_last", "alphabetical"]
    assert overrides["help_subcommand_sort"] == ["name_length_desc"]
    assert overrides["print_result"] is True
    assert overrides["backend"] == "argparse"
    assert overrides["include_protected_methods"] is True
    assert overrides["include_private_methods"] is True
    assert overrides["include_staticmethods"] is False
    assert overrides["method_skips"] == ("close", "setup")
    assert overrides["expand_model_params"] is False
    assert overrides["model_expansion_max_depth"] == 2
    assert overrides["parse_recovery_max_attempts"] == 4
    assert overrides["bool_negative_prefix"] == "without-"
    assert overrides["help_flags"] == ("-?", "--help")


def test_apply_config_defaults_respects_overrides(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text('[appearance]\nlayout = "modern"\n', encoding="utf-8")

    config = load_config(config_path)
    override_layout = InterfacyLayout()
    overrides = apply_config_defaults(
        config,
        {
            "help_layout": override_layout,
            "help_colors": UNSET,
            "flag_strategy": UNSET,
            "abbreviation_gen": UNSET,
            "abbreviation_max_generated_len": UNSET,
            "abbreviation_scope": UNSET,
            "help_option_sort": UNSET,
            "help_subcommand_sort": UNSET,
            "print_result": UNSET,
            "full_error_traceback": UNSET,
            "tab_completion": UNSET,
            "allow_args_from_file": UNSET,
            "include_inherited_methods": UNSET,
            "include_classmethods": UNSET,
            "silent_interrupt": UNSET,
            "expand_model_params": UNSET,
            "model_expansion_max_depth": UNSET,
            "bool_negative_prefix": UNSET,
            "backend": UNSET,
        },
    )

    assert overrides["help_layout"] is override_layout


def test_load_config_rejects_string_help_option_sort(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join(
            [
                "[flags]",
                'help_option_sort = "alphabetical"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = load_config(config_path)
    with pytest.raises(ConfigurationError, match="help_option_sort must be a list"):
        apply_config_defaults(
            config,
            {
                "help_layout": UNSET,
                "help_colors": UNSET,
                "flag_strategy": UNSET,
                "abbreviation_gen": UNSET,
                "abbreviation_max_generated_len": UNSET,
                "abbreviation_scope": UNSET,
                "help_option_sort": UNSET,
                "help_subcommand_sort": UNSET,
                "print_result": UNSET,
                "full_error_traceback": UNSET,
                "tab_completion": UNSET,
                "allow_args_from_file": UNSET,
                "include_inherited_methods": UNSET,
                "include_classmethods": UNSET,
                "silent_interrupt": UNSET,
                "expand_model_params": UNSET,
                "model_expansion_max_depth": UNSET,
                "bool_negative_prefix": UNSET,
                "backend": UNSET,
            },
        )


def test_load_config_rejects_string_help_subcommand_sort(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join(
            [
                "[flags]",
                'help_subcommand_sort = "alphabetical"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = load_config(config_path)
    with pytest.raises(ConfigurationError, match="help_subcommand_sort must be a list"):
        apply_config_defaults(
            config,
            {
                "help_layout": UNSET,
                "help_colors": UNSET,
                "flag_strategy": UNSET,
                "abbreviation_gen": UNSET,
                "abbreviation_max_generated_len": UNSET,
                "abbreviation_scope": UNSET,
                "help_option_sort": UNSET,
                "help_subcommand_sort": UNSET,
                "print_result": UNSET,
                "full_error_traceback": UNSET,
                "tab_completion": UNSET,
                "allow_args_from_file": UNSET,
                "include_inherited_methods": UNSET,
                "include_classmethods": UNSET,
                "silent_interrupt": UNSET,
                "expand_model_params": UNSET,
                "model_expansion_max_depth": UNSET,
                "bool_negative_prefix": UNSET,
                "backend": UNSET,
            },
        )


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("model_expansion_max_depth = 0", "model_expansion_max_depth must be >= 1"),
        ("parse_recovery_max_attempts = -1", "parse_recovery_max_attempts must be >= 0"),
        ('method_skips = "close"', "method_skips must be a sequence of strings"),
    ],
)
def test_load_config_rejects_invalid_behavior_values(
    tmp_path: Path,
    line: str,
    message: str,
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(f"[behavior]\n{line}\n", encoding="utf-8")

    with pytest.raises(ConfigurationError, match=message):
        apply_config_defaults(load_config(config_path), {})


def test_load_config_ignores_top_level_fields(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join(
            [
                'help_layout = "clap"',
                "",
                "[appearance]",
                'layout = "modern"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = load_config(config_path)
    overrides = apply_config_defaults(config, {"help_layout": UNSET})
    assert isinstance(overrides["help_layout"], Modern)


@pytest.mark.parametrize("style", ["invalid", ""])
def test_config_rejects_invalid_flag_style(tmp_path: Path, style: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(f'[flags]\nstyle = "{style}"\n', encoding="utf-8")

    with pytest.raises(ConfigurationError, match=r"flags\.style"):
        apply_config_defaults(load_config(path), {})


def test_load_config_rejects_legacy_layout_value_alias(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text('[appearance]\nlayout = "alignedtype"\n', encoding="utf-8")

    config = load_config(config_path)
    with pytest.raises(ConfigurationError, match="Unknown help_layout value"):
        apply_config_defaults(config, {"help_layout": UNSET})


def test_load_config_rejects_default_color_value_alias(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text('[appearance]\ncolors = "default"\n', encoding="utf-8")

    config = load_config(config_path)
    with pytest.raises(ConfigurationError, match="Unknown help_colors value"):
        apply_config_defaults(config, {"help_colors": UNSET})


def test_load_config_resolves_plugin_import_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin_module = tmp_path / "plugin_config_mod.py"
    plugin_module.write_text(
        "\n".join(
            [
                "from interfacy.plugins import InterfacyPlugin",
                "",
                "class ConfiguredPlugin(InterfacyPlugin):",
                "    name = 'configured'",
                "",
                "class InstancePlugin(InterfacyPlugin):",
                "    name = 'instance'",
                "",
                "plugin_instance = InstancePlugin()",
                "",
            ]
        ),
        encoding="utf-8",
    )
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join(
            [
                "[plugins]",
                (
                    'enabled = ["plugin_config_mod:ConfiguredPlugin", '
                    '"plugin_config_mod:plugin_instance"]'
                ),
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    config = load_config(config_path)
    overrides = apply_config_defaults(config, {"plugins": UNSET})

    assert [plugin.plugin_name for plugin in overrides["plugins"]] == ["configured", "instance"]
    assert all(isinstance(plugin, InterfacyPlugin) for plugin in overrides["plugins"])


def test_load_config_rejects_non_plugin_symbol(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin_module = tmp_path / "plugin_non_plugin_mod.py"
    plugin_module.write_text("not_a_plugin = object()\n", encoding="utf-8")
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join(
            [
                "[plugins]",
                'enabled = ["plugin_non_plugin_mod:not_a_plugin"]',
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    config = load_config(config_path)
    with pytest.raises(ConfigurationError, match="Plugin symbol must resolve"):
        apply_config_defaults(config, {"plugins": UNSET})


def test_get_default_config_paths_with_env_and_xdg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    custom_path = tmp_path / "custom.toml"
    xdg_dir = tmp_path / "xdg"
    monkeypatch.setenv("INTERFACY_CONFIG", str(custom_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_dir))

    paths = get_default_config_paths()
    assert paths == [
        custom_path,
        xdg_dir / "interfacy" / "config.toml",
    ]


def test_get_default_config_paths_macos_defaults_to_dot_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("INTERFACY_CONFIG", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr("sys.platform", "darwin")
    fake_home = tmp_path / "user_home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    paths = get_default_config_paths()
    assert paths == [
        fake_home / ".config" / "interfacy" / "config.toml",
    ]


def test_get_default_config_paths_windows_defaults_to_platformdirs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("INTERFACY_CONFIG", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr("sys.platform", "win32")

    paths = get_default_config_paths()
    assert paths == [
        user_config_path("interfacy", appauthor=False) / "config.toml",
    ]
