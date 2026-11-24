import functools
import operator
import typing
from collections.abc import Callable, Iterator
from types import GenericAlias, NoneType
from typing import Any

from objinspect import Class, Function, Method, Parameter
from objinspect.typing import is_union_type, type_args, type_origin

_MISSING = object()


def simplified_type_name(name: str) -> str:
    """
    Make a readable type name for help output.

    - Drops module paths (e.g. typing.Optional -> Optional)
    - Removes surrounding quotes if present
    - Collapses Optional/Union with None into a trailing '?' (e.g. "str | None" -> "str?")
    """
    tokens = list(_type_name_tokens(name.strip().strip("'\"")))
    optional_suffix = False

    optional_args = _generic_type_arguments(tokens, "Optional")
    if optional_args is not None and len(optional_args) == 1:
        tokens = optional_args[0]
        optional_suffix = True

    union_args = _generic_type_arguments(tokens, "Union")
    if union_args is not None and len(union_args) == 2:
        for index, argument in enumerate(union_args):
            if "".join(argument).strip() == "None":
                tokens = union_args[1 - index]
                optional_suffix = True
                break

    name = "".join(tokens).strip()
    union_parts = _split_type_tokens(tokens, "|")
    if union_parts is not None and len(union_parts) > 1:
        parts = ["".join(part) for part in union_parts]
        if any(part.strip() == "None" for part in parts):
            name = "|".join(part for part in parts if part.strip() != "None").strip()
            optional_suffix = True

    if optional_suffix and not name.endswith("?"):
        name += "?"

    return name


def is_list_or_list_alias(t: Any) -> bool:
    """
    Return True if the annotation represents a list type.

    Args:
        t (type): Type annotation to inspect.
    """
    if t is list:
        return True

    t_origin = type_origin(t)

    return t_origin is list


def optional_list_annotation(t: Any) -> Any | None:
    """
    Return the list annotation of `list[T]`, `list[T] | None`, or `Optional[list[T]]`.

    Returns None for every other annotation.
    """
    if is_list_or_list_alias(t):
        return t

    optional_list = extract_optional_union_list(t)

    return optional_list[0] if optional_list is not None else None


def list_element_type(list_annotation: Any) -> Any:
    """Return the element type of a list annotation; bare `list` and `List` hold `str`."""
    args = type_args(list_annotation)

    return args[0] if args else str


def is_fixed_tuple(t: Any) -> bool:
    """
    Check if the type annotation is a fixed-length tuple (e.g., tuple[str, str]).

    Returns False for:
    - Variable-length tuples: tuple[int, ...]
    - Bare tuple without type args
    - Non-tuple types
    """
    t_origin = type_origin(t)
    if t_origin is not tuple:
        return False

    args = type_args(t)
    if not args:
        return False

    return not (len(args) == 2 and args[1] is Ellipsis)  # Variable-length tuple: tuple[T, ...]


def get_fixed_tuple_info(t: Any) -> tuple[int, tuple[Any, ...]] | None:
    """
    Extract information from a fixed-length tuple type annotation.

    Returns:
        A tuple of (element_count, element_types) for fixed-length tuples,
        or None if not a fixed-length tuple.

    Example:
        tuple[str, str] -> (2, (str, str))
        tuple[int, str, float] -> (3, (int, str, float))
    """
    if not is_fixed_tuple(t):
        return None

    args = type_args(t)

    return len(args), tuple(args)


def is_bool_annotation(t: Any) -> bool:
    """Return whether the annotation is `bool`, `bool | None`, or `Optional[bool]`."""
    t = resolve_type_alias(t)
    if t is bool:
        return True
    if not is_union_type(t):
        return False

    union_args = type_args(t)

    return len(union_args) == 2 and NoneType in union_args and bool in union_args


def extract_optional_union_list(t: Any) -> tuple[Any, Any | None] | None:
    """Return a shared list shape from a union of lists and None, otherwise None."""
    if not is_union_type(t):
        return None

    union_args = type_args(t)
    if NoneType not in union_args:
        return None

    return _list_union_shape(tuple(arg for arg in union_args if arg is not NoneType))


def extract_optional_union_tuple(t: Any) -> Any | None:
    """Return the tuple annotation from `tuple[...] | None`, otherwise None."""
    if not is_union_type(t):
        return None

    union_args = type_args(t)
    if len(union_args) != 2 or not any(arg is NoneType for arg in union_args):
        return None

    for arg in union_args:
        if is_fixed_tuple(arg):
            return arg

    return None


def extract_union_list(t: Any) -> tuple[Any, Any | None] | None:
    """Return a shared list shape from `list[T] | list[U]`, otherwise None."""
    if not is_union_type(t):
        return None

    return _list_union_shape(type_args(t))


def _list_union_shape(list_args: tuple[Any, ...]) -> tuple[Any, Any | None] | None:
    if not list_args or not all(is_list_or_list_alias(arg) for arg in list_args):
        return None

    element_types = []
    for arg in list_args:
        args = type_args(arg)
        if not args:
            return arg, None

        element_types.append(args[0])

    if len(element_types) == 1:
        return list_args[0], element_types[0]

    return list_args[0], functools.reduce(operator.or_, element_types)


def _consume_quoted_segment(text: str, start: int) -> int:
    quote = text[start]
    index = start + 1
    escaped = False
    while index < len(text):
        current = text[index]

        if escaped:
            escaped = False
        elif current == "\\":
            escaped = True
        elif current == quote:
            return index + 1

        index += 1

    return index


def _consume_dotted_identifier(text: str, start: int) -> int:
    index = start + 1
    while index < len(text) and (text[index].isalnum() or text[index] in {"_", "."}):
        index += 1

    return index


def _type_name_tokens(name: str) -> Iterator[str]:
    """Normalize identifiers and whitespace while keeping each quoted span opaque."""
    index = 0
    while index < len(name):
        ch = name[index]
        if ch in {"'", '"'}:
            end = _consume_quoted_segment(name, index)
            yield name[index:end]
            index = end
            continue

        if ch.isalpha() or ch == "_":
            end = _consume_dotted_identifier(name, index)
            token = name[index:end]
            yield token.split(".")[-1]
            index = end
            continue

        if ch.isspace():
            yield " "
            index += 1
            while index < len(name) and name[index].isspace():
                index += 1

            continue

        yield ch
        index += 1


def _split_type_tokens(tokens: list[str], separator: str) -> list[list[str]] | None:
    """Split only outside balanced brackets; malformed expressions remain opaque."""
    parts: list[list[str]] = [[]]
    brackets: list[str] = []
    closing = {"[": "]", "(": ")", "{": "}"}
    for token in tokens:
        if token in closing:
            brackets.append(closing[token])
        elif token in closing.values():
            if not brackets or brackets.pop() != token:
                return None
        elif token == separator and not brackets:
            parts.append([])
            continue

        parts[-1].append(token)

    return None if brackets else parts


def _generic_type_arguments(tokens: list[str], name: str) -> list[list[str]] | None:
    if tokens[:2] != [name, "["] or tokens[-1:] != ["]"]:
        return None

    return _split_type_tokens(tokens[2:-1], ",")


def resolve_type_alias(annotation: Any) -> Any:
    """Resolve type aliases and NewType annotations to their underlying values."""
    type_alias_type = getattr(typing, "TypeAliasType", None)
    seen: set[int] = set()
    while True:
        if isinstance(annotation, typing.NewType):
            annotation = annotation.__supertype__
            continue

        alias = typing.get_origin(annotation) or annotation
        if type_alias_type is None or not isinstance(alias, type_alias_type) or id(alias) in seen:
            break

        seen.add(id(alias))
        value = _resolve_type_alias_value(alias)
        if value is _MISSING:
            break

        args = typing.get_args(annotation)
        if args:
            parameters = alias.__type_params__
            if len(args) != len(parameters):
                break

            bindings = dict(zip(parameters, args, strict=True))
            if isinstance(value, typing.TypeVar):
                value = bindings[value]
            elif value_parameters := getattr(value, "__parameters__", ()):
                value = value[tuple(bindings[param] for param in value_parameters)]

        annotation = value

    return annotation


def strip_annotated(annotation: Any) -> Any:
    """Resolve an annotation and discard its Annotated metadata."""
    annotation = resolve_type_alias(annotation)
    while typing.get_origin(annotation) is typing.Annotated:
        annotation = resolve_type_alias(typing.get_args(annotation)[0])

    return annotation


def normalize_basic_annotation(annotation: Any) -> Any:
    """Resolve aliases and the builtin string annotations supported by argument discovery."""
    annotation = resolve_type_alias(annotation)
    if not isinstance(annotation, str):
        return annotation

    simple_name = simplified_type_name(annotation)
    base_name = simple_name.removesuffix("?")
    builtin_map = {"bool": bool, "int": int, "float": float, "str": str}

    return builtin_map.get(base_name, annotation)


def _resolve_type_alias_value(annotation: Any) -> Any:
    try:
        return annotation.__value__
    except (AttributeError, NameError, RecursionError, TypeError):
        return _MISSING


def var_keyword_mapping_parameter(param: Parameter) -> Parameter:
    """
    Describe `**kwargs: T` as an optional `dict[str, T]` value, as Python types it.

    Args:
        param (Parameter): Inspected VAR_KEYWORD parameter.
    """
    annotation: Any = dict
    if param.is_typed and param.type is not Any:
        annotation = GenericAlias(dict, (str, param.type))

    return Parameter(
        name=param.name,
        kind=param.kind,
        annotation=annotation,
        default=None,
        description=param.description,
    )


def resolve_objinspect_annotations(obj: Function | Method | Class) -> None:
    """Resolve string/forward-ref annotations for objinspect objects in-place."""
    if isinstance(obj, Method):
        targets = [(obj.func, obj.params, obj.cls)]
    elif isinstance(obj, Function):
        targets: list[tuple[Callable[..., Any], list[Parameter], type | Any | None]] = [
            (obj.func, obj.params, None)
        ]
    else:
        targets = []
        if obj.init_method is not None:
            targets.append((obj.init_method.func, obj.init_method.params, obj.cls))

        for method in obj.methods:
            targets.append((method.func, method.params, obj.cls))

    for fn, params, owner_cls in targets:
        globalns = getattr(fn, "__globals__", None)
        localns = None
        if owner_cls is not None:
            owner_type = owner_cls if isinstance(owner_cls, type) else type(owner_cls)
            localns = dict(vars(owner_type))
            localns.setdefault(owner_type.__name__, owner_type)

        try:
            hints = typing.get_type_hints(
                fn,
                globalns=globalns,
                localns=localns,
                include_extras=True,
            )
        except (AttributeError, NameError, TypeError, ValueError):
            continue

        for param in params:
            hint = hints.get(param.name, _MISSING)
            if hint is not _MISSING:
                param.type = hint


__all__ = [
    "extract_optional_union_list",
    "extract_optional_union_tuple",
    "extract_union_list",
    "get_fixed_tuple_info",
    "is_fixed_tuple",
    "is_list_or_list_alias",
    "list_element_type",
    "normalize_basic_annotation",
    "optional_list_annotation",
    "resolve_objinspect_annotations",
    "resolve_type_alias",
    "simplified_type_name",
]
