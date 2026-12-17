from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from inspect import Parameter as InspectParameter
from typing import Any

from objinspect import Parameter

from interfacy.common.sentinels import MODEL_DEFAULT_UNSET
from interfacy.declarations.params import BooleanMode, Param
from interfacy.exceptions import ArgumentValidationError, ConfigurationError
from interfacy.introspection.annotations import (
    is_bool_annotation,
    resolve_type_alias,
    simplified_type_name,
    var_keyword_mapping_parameter,
)
from interfacy.introspection.type_parsers import callable_type_name
from interfacy.models import unwrap_optional
from interfacy.naming.abbreviations import NoAbbreviations
from interfacy.naming.flag_strategy import FlagAllocationState
from interfacy.schema.builder.argument_shapes import (
    configure_typed_state,
    configure_var_positional_state,
    initial_argument_state,
)
from interfacy.schema.builder.context import (
    ArgumentBuildState,
    EffectiveCommandSettings,
    ParamSpec,
    SchemaBuildContext,
)
from interfacy.schema.builder.expansion import (
    ModelExpansionBuilder,
    ModelExpansionPredicate,
    should_expand_model_parameter,
)
from interfacy.schema.builder.flags import (
    AvoidingAbbreviations,
    declared_flag_keys,
    flags_for_parameter,
)
from interfacy.schema.builder.settings import base_build_settings
from interfacy.schema.nodes import Argument, ArgumentDefault, ArgumentKind, ValueShape
from interfacy.schema.validation import validate_optional_positional_shape
from interfacy.schema.values import ValueCardinality

BUILTIN_TYPE_NAMES: dict[str, type] = {"bool": bool, "int": int, "float": float, "str": str}


@dataclass
class ArgumentBuilder:
    """Convert inspected parameters into schema arguments."""

    context: SchemaBuildContext

    def from_parameters(
        self,
        parameters: Sequence[Parameter],
        taken_flags: list[str],
        pipe_param_names: set[str] | None,
        *,
        settings: EffectiveCommandSettings,
        params: dict[str, Param],
        descriptions: dict[str, str] | None = None,
        reserved_ahead: Sequence[str] = (),
    ) -> list[Argument]:
        """
        Build the arguments of one parameter list sharing a flag allocation state.

        Generated short flags never take a flag key claimed by a parameter built later.

        Args:
            parameters (Sequence[Parameter]): Inspected parameters in declaration order.
            taken_flags (list[str]): Reserved flag keys, updated in place.
            pipe_param_names (set[str] | None): Parameters that accept piped input.
            settings (EffectiveCommandSettings): Effective command settings.
            params (dict[str, Param]): Param declarations by parameter name.
            descriptions (dict[str, str] | None): Fallback descriptions by parameter name.
            reserved_ahead (Sequence[str]): Flag keys claimed by parameters built afterwards
                into the same `taken_flags`.
        """
        flag_state = FlagAllocationState()
        fallback_descriptions = descriptions or {}
        claimed_keys = [
            []
            if _is_injected_parameter(param, self.context.injected_types)
            else declared_flag_keys(
                self.translate_parameter_name(param.name), params.get(param.name)
            )
            for param in parameters
        ]
        arguments: list[Argument] = []

        for index, param in enumerate(parameters):
            avoided = [key for keys in claimed_keys[index + 1 :] for key in keys]
            arguments.extend(
                self.from_parameter(
                    param,
                    taken_flags,
                    pipe_param_names,
                    settings=settings,
                    flag_allocation_state=flag_state,
                    description_override=fallback_descriptions.get(param.name),
                    declared_param=params.get(param.name),
                    reserved_ahead=[*avoided, *reserved_ahead],
                )
            )

        return arguments

    def claimed_flag_keys(
        self,
        parameters: Sequence[Parameter],
        params: dict[str, Param],
    ) -> list[str]:
        """
        Return the flag keys a parameter list reserves regardless of generated short flags.

        Args:
            parameters (Sequence[Parameter]): Inspected parameters.
            params (dict[str, Param]): Param declarations by parameter name.
        """
        return [
            key
            for param in parameters
            if not _is_injected_parameter(param, self.context.injected_types)
            for key in declared_flag_keys(
                self.translate_parameter_name(param.name), params.get(param.name)
            )
        ]

    def translate_parameter_name(self, name: str) -> str:
        """
        Return the CLI spelling of a parameter name.

        Args:
            name (str): Python parameter name.
        """
        return self.context.flag_strategy.argument_translator.translate(name) or name

    def from_parameter(
        self,
        param: Parameter,
        taken_flags: list[str],
        pipe_param_names: set[str] | None = None,
        *,
        settings: EffectiveCommandSettings | None = None,
        flag_allocation_state: FlagAllocationState | None = None,
        description_override: str | None = None,
        declared_param: Param | None = None,
        reserved_ahead: Sequence[str] = (),
    ) -> list[Argument]:
        """
        Build the arguments of one parameter; expanded models yield one per field.

        Args:
            param (Parameter): Inspected parameter.
            taken_flags (list[str]): Reserved flag keys, updated in place.
            pipe_param_names (set[str] | None): Parameters that accept piped input.
            settings (EffectiveCommandSettings | None): Effective command settings.
            flag_allocation_state (FlagAllocationState | None): Strategy allocation state.
            description_override (str | None): Description used when the parameter has none.
            declared_param (Param | None): Param declared for the parameter.
            reserved_ahead (Sequence[str]): Flag keys generated short flags must not take.
        """
        resolved_settings = settings or base_build_settings(self.context)

        if param.kind == InspectParameter.VAR_KEYWORD:
            param = var_keyword_mapping_parameter(param)

        annotation = normalize_parameter_annotation(param.type)

        if _is_injected_parameter(param, self.context.injected_types):
            return []

        if declared_param is not None:
            if annotation is bool:
                if declared_param.min is not None or declared_param.max is not None:
                    raise ConfigurationError(
                        f"Param.min and Param.max cannot configure boolean parameter '{param.name}'"
                    )
            else:
                validate_non_boolean_setting(param.name, declared_param)

        if param.is_typed:
            model_type, is_optional_model = unwrap_optional(annotation)
            if self.should_expand_model(model_type, settings=resolved_settings):
                return self._expand_model_parameter(
                    param=param,
                    model_type=model_type,
                    is_optional_model=is_optional_model,
                    taken_flags=taken_flags,
                    settings=resolved_settings,
                    pipe_param_names=pipe_param_names,
                    reserved_ahead=reserved_ahead,
                )

        translated_name = self.translate_parameter_name(param.name)
        flags = flags_for_parameter(
            translated_name=translated_name,
            param=param,
            taken_flags=taken_flags,
            flag_allocation_state=flag_allocation_state,
            declared_param=declared_param,
            flag_strategy=self.context.flag_strategy,
            abbreviation_gen=AvoidingAbbreviations(self.context.abbreviation_gen, reserved_ahead),
            auto_short_flags=self.context.auto_short_flags,
        )

        spec = ParamSpec(
            name=param.name,
            type=annotation,
            is_typed=param.is_typed,
            has_default=param.has_default,
            default=param.default if param.has_default else None,
            is_required=param.is_required,
            is_optional=param.is_optional,
            kind=param.kind,
            description=(
                declared_param.help
                if declared_param is not None and declared_param.help is not None
                else param.description or description_override
            ),
        )

        return [
            self.from_spec(
                spec=spec,
                translated_name=translated_name,
                flags=flags,
                taken_flags=taken_flags,
                pipe_param_names=pipe_param_names,
                allow_optional_union_list=True,
                suppress_parse_default=False,
                settings=resolved_settings,
                declared_param=declared_param,
            )
        ]

    def should_expand_model(self, param_type: Any, *, settings: EffectiveCommandSettings) -> bool:
        """
        Return whether a parameter type is expanded into per-field arguments.

        Args:
            param_type (Any): Parameter annotation.
            settings (EffectiveCommandSettings): Effective command settings.
        """
        return should_expand_model_parameter(
            param_type,
            type_parser=self.context.type_parser,
            expand_model_params=settings.expand_model_params,
        )

    def from_spec(
        self,
        *,
        spec: ParamSpec,
        translated_name: str,
        flags: tuple[str, ...],
        taken_flags: list[str],
        pipe_param_names: set[str] | None,
        allow_optional_union_list: bool,
        suppress_parse_default: bool,
        force_optional: bool = False,
        help_text: str | None = None,
        is_expanded_from: str | None = None,
        expansion_path: tuple[str, ...] = (),
        original_model_type: type | None = None,
        parent_is_optional: bool = False,
        model_default: Any = MODEL_DEFAULT_UNSET,
        settings: EffectiveCommandSettings,
        declared_param: Param | None = None,
    ) -> Argument:
        """
        Build one argument from a normalized parameter spec and its allocated flags.

        Args:
            spec (ParamSpec): Normalized parameter description.
            translated_name (str): CLI display name.
            flags (tuple[str, ...]): Allocated flags; no dash prefix means positional.
            taken_flags (list[str]): Reserved flag keys, updated in place.
            pipe_param_names (set[str] | None): Parameters that accept piped input.
            allow_optional_union_list (bool): Whether `list[T] | None` makes it optional.
            suppress_parse_default (bool): Whether optional defaults are hidden from the parser.
            force_optional (bool): Whether the argument is never required.
            help_text (str | None): Help text overriding the spec description.
            is_expanded_from (str | None): Model parameter this argument was expanded from.
            expansion_path (tuple[str, ...]): Field path within the expanded model.
            original_model_type (type | None): Root model type of an expanded argument.
            parent_is_optional (bool): Whether the root model parameter is optional.
            model_default (Any): Default instance of the root model parameter.
            settings (EffectiveCommandSettings): Effective command settings.
            declared_param (Param | None): Param declared for the parameter.
        """
        state = initial_argument_state(spec)
        should_expand_model = self._model_predicate(settings)
        if spec.kind == InspectParameter.VAR_POSITIONAL:
            configure_var_positional_state(
                spec,
                state,
                type_parser=self.context.type_parser,
                should_expand_model=should_expand_model,
            )
        elif spec.is_typed:
            configure_typed_state(
                spec=spec,
                flags=flags,
                taken_flags=taken_flags,
                allow_optional_union_list=allow_optional_union_list,
                state=state,
                declared_param=declared_param,
                type_parser=self.context.type_parser,
                should_expand_model=should_expand_model,
                bool_negative_prefix=self.context.bool_negative_prefix,
            )

        if not spec.is_required and spec.is_typed and spec.type is not bool:
            state.argument_default = ArgumentDefault.present(spec.default)

        kind = argument_kind_from_flags(flags)
        accepts_stdin = pipe_param_names is not None and (
            spec.name in pipe_param_names
            or (is_expanded_from is not None and is_expanded_from in pipe_param_names)
        )
        required = required_for_spec(
            spec=spec,
            allow_optional_union_list=allow_optional_union_list,
            accepts_stdin=accepts_stdin,
            kind=kind,
            state=state,
        )
        if force_optional:
            required = False

        argument_default = state.argument_default
        if suppress_parse_default and not required and argument_default.is_set:
            argument_default = ArgumentDefault.present(
                argument_default.value,
                suppress_parse_default=True,
                suppress_help_default=True,
            )

        if declared_param is not None and declared_param.default_text is not None and not required:
            display = declared_param.default_text.strip()
            argument_default = ArgumentDefault.present(
                argument_default.value if argument_default.is_set else None,
                suppress_parse_default=(
                    argument_default.suppress_parse_default if argument_default.is_set else True
                ),
                suppress_help_default=False,
                display=display,
            )

        if declared_param is not None and declared_param.hide_default and argument_default.is_set:
            argument_default = ArgumentDefault.present(
                argument_default.value,
                suppress_parse_default=argument_default.suppress_parse_default,
                suppress_help_default=True,
                display=argument_default.display,
            )

        parser_func = state.parser_func
        if declared_param is not None and (
            declared_param.min is not None
            or declared_param.max is not None
            or declared_param.validator is not None
        ):
            parser_func = _wrap_validated_parser(
                parser_func,
                min_value=declared_param.min,
                max_value=declared_param.max,
                validator=declared_param.validator,
            )

        return Argument(
            name=spec.name,
            display_name=translated_name,
            kind=kind,
            value_shape=state.value_shape,
            flags=flags,
            required=required,
            cardinality=argument_cardinality(spec, state, kind=kind, required=required),
            argument_default=argument_default,
            help=help_text if help_text is not None else spec.description,
            type=state.parsed_type,
            parser=parser_func,
            metavar=declared_param.metavar if declared_param is not None else None,
            boolean_behavior=state.boolean_behavior,
            choices=state.choices,
            accepts_stdin=accepts_stdin,
            pipe_required=accepts_stdin and spec.is_required,
            tuple_element_parsers=state.tuple_element_parsers,
            is_expanded_from=is_expanded_from,
            expansion_path=expansion_path,
            original_model_type=original_model_type,
            parent_is_optional=parent_is_optional,
            model_default=model_default,
            env=declared_param.env if declared_param is not None else None,
            min_value=declared_param.min if declared_param is not None else None,
            max_value=declared_param.max if declared_param is not None else None,
            secret=declared_param.secret if declared_param is not None else False,
            value_plan=state.value_plan,
        )

    def _model_predicate(self, settings: EffectiveCommandSettings) -> ModelExpansionPredicate:
        return lambda model: self.should_expand_model(model, settings=settings)

    def _expand_model_parameter(
        self,
        *,
        param: Parameter,
        model_type: type,
        is_optional_model: bool,
        taken_flags: list[str],
        settings: EffectiveCommandSettings,
        pipe_param_names: set[str] | None = None,
        reserved_ahead: Sequence[str] = (),
    ) -> list[Argument]:
        abbreviation_gen = (
            self.context.abbreviation_gen if self.context.auto_short_flags else NoAbbreviations()
        )
        return ModelExpansionBuilder(
            flag_strategy=self.context.flag_strategy,
            abbreviation_gen=AvoidingAbbreviations(abbreviation_gen, reserved_ahead),
            nested_separator=getattr(self.context.flag_strategy, "nested_separator", "."),
            should_expand_model=self._model_predicate(settings),
            argument_factory=self.from_spec,
            param=param,
            taken_flags=taken_flags,
            settings=settings,
            pipe_param_names=pipe_param_names,
        ).build(model_type=model_type, is_optional_model=is_optional_model)


def normalize_parameter_annotation(annotation: Any) -> Any:
    """
    Resolve aliases, builtin type names, and `bool | None` to a buildable annotation.

    Args:
        annotation (Any): Raw parameter annotation.
    """
    annotation = resolve_type_alias(annotation)
    if isinstance(annotation, str):
        base_name = simplified_type_name(annotation).removesuffix("?")
        if base_name in BUILTIN_TYPE_NAMES:
            annotation = BUILTIN_TYPE_NAMES[base_name]

    if is_bool_annotation(annotation):
        annotation = bool

    return annotation


def validate_non_boolean_setting(name: str, setting: Param) -> None:
    """
    Reject boolean-only options on a Param declaration for a non-boolean parameter.

    Args:
        name (str): Parameter name used in error messages.
        setting (Param): Param declaration.

    Raises:
        ConfigurationError: The setting configures a boolean mode or negative flags.
    """
    if setting.boolean_mode is not BooleanMode.AUTO:
        raise ConfigurationError(
            f"Param.boolean_mode can only configure boolean parameter '{name}'"
        )
    if setting.negative_flags is not None:
        raise ConfigurationError(
            f"Param.negative_flags can only configure boolean parameter '{name}'"
        )


def argument_kind_from_flags(flags: tuple[str, ...]) -> ArgumentKind:
    """
    Return OPTION when any flag is dash-prefixed, otherwise POSITIONAL.

    Args:
        flags (tuple[str, ...]): Allocated flags.
    """
    if any(flag.startswith("-") for flag in flags):
        return ArgumentKind.OPTION

    return ArgumentKind.POSITIONAL


def required_for_spec(
    *,
    spec: ParamSpec,
    allow_optional_union_list: bool,
    accepts_stdin: bool,
    kind: ArgumentKind,
    state: ArgumentBuildState,
) -> bool:
    """
    Return whether the argument must be given on the command line.

    Args:
        spec (ParamSpec): Normalized parameter description.
        allow_optional_union_list (bool): Whether `list[T] | None` makes it optional.
        accepts_stdin (bool): Whether the argument can be filled from piped input.
        kind (ArgumentKind): Argument kind.
        state (ArgumentBuildState): Configured build state.

    Raises:
        ConfigurationError: An optional positional has an unsupported value shape.
    """
    if accepts_stdin:
        return False

    if allow_optional_union_list:
        required = False if state.is_optional_union_list else spec.is_required
    else:
        required = spec.is_required

    if kind is ArgumentKind.POSITIONAL and not required:
        validate_optional_positional_shape(spec.name, state.value_shape)

    return required


def argument_cardinality(
    spec: ParamSpec,
    state: ArgumentBuildState,
    *,
    kind: ArgumentKind,
    required: bool,
) -> ValueCardinality:
    """
    Return how many command-line tokens the argument consumes.

    Args:
        spec (ParamSpec): Normalized parameter description.
        state (ArgumentBuildState): Configured build state.
        kind (ArgumentKind): Argument kind.
        required (bool): Whether the argument is required.
    """
    if state.value_shape is ValueShape.FLAG:
        return ValueCardinality(0, 0, 0)

    if state.value_shape is ValueShape.LIST:
        item_size = state.cardinality.group_size
        min_count = 0 if spec.kind == InspectParameter.VAR_POSITIONAL or not required else item_size
        return ValueCardinality(min_count, None, item_size)

    if state.value_shape is ValueShape.TUPLE:
        if state.value_plan is not None:
            return state.value_plan.token_consumption(
                required=required or kind is ArgumentKind.OPTION
            )

        return state.cardinality

    minimum = 0 if kind is ArgumentKind.POSITIONAL and not required else 1

    return ValueCardinality(minimum, 1, 1)


def _is_injected_parameter(param: Parameter, injected_types: frozenset[type[Any]]) -> bool:
    if not injected_types or not param.is_typed:
        return False

    annotation = normalize_parameter_annotation(param.type)
    if isinstance(annotation, str):
        base_name = simplified_type_name(annotation).removesuffix("?")
        return any(typ.__name__ == base_name for typ in injected_types)

    unwrapped, _ = unwrap_optional(annotation)

    return isinstance(unwrapped, type) and unwrapped in injected_types


def _wrap_validated_parser(
    base_parser: Callable[[str], Any] | None,
    *,
    min_value: int | float | None,
    max_value: int | float | None,
    validator: Callable[[Any], Any] | None,
) -> Callable[[str], Any]:
    parse: Callable[[str], Any] = base_parser if base_parser is not None else str

    def validated_parser(raw: str) -> Any:
        value: Any = parse(raw)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if min_value is not None and max_value is not None:
                if value < min_value or value > max_value:
                    raise ArgumentValidationError(f"must be between {min_value} and {max_value}")
            elif min_value is not None and value < min_value:
                raise ArgumentValidationError(f"must be >= {min_value}")
            elif max_value is not None and value > max_value:
                raise ArgumentValidationError(f"must be <= {max_value}")

        if validator is not None:
            try:
                value = validator(value)
            except ArgumentValidationError:
                raise
            except ValueError as exc:
                raise ArgumentValidationError(*exc.args) from exc

        return value

    validated_parser.__name__ = callable_type_name(parse)

    return validated_parser


__all__ = [
    "ArgumentBuilder",
    "argument_cardinality",
    "argument_kind_from_flags",
    "normalize_parameter_annotation",
    "required_for_spec",
    "validate_non_boolean_setting",
]
