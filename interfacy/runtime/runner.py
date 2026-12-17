import inspect
from collections.abc import Awaitable, Mapping
from typing import Any

from objinspect import Class, Function, Method
from objinspect._class import split_init_args

from interfacy.common.debug import get_logger
from interfacy.exceptions import ConfigurationError, InvalidCommandError, UsageError
from interfacy.runtime.context import ExecutionContext
from interfacy.runtime.pipes import apply_pipe_values, validate_required_pipe_targets
from interfacy.runtime.reconstruction import (
    ExpandedModelValidationError,
    group_expanded_arguments,
    reconstruct_expanded_models,
)
from interfacy.schema.nodes import COMMAND_KEY, SUBCOMMANDS_KEY, Argument, Command, find_command

logger = get_logger(__name__)

COMMAND_KEY_BASE = COMMAND_KEY


class SchemaRunner:
    """
    Execute parsed CLI commands against inspected callables.

    Args:
        namespace: Parsed argument namespace.
        context: Explicit command execution dependencies.
        args: Raw CLI arguments.
    """

    def __init__(
        self,
        namespace: dict[str, Any],
        context: ExecutionContext,
        args: list[str],
    ) -> None:
        self.namespace = namespace
        self.args = args
        self.context = context
        self.COMMAND_KEY = context.command_key
        self._async_mode = False

    def run(self) -> Any:
        """Execute commands based on the parsed namespace."""
        commands = self.context.commands
        if len(commands) == 0:
            raise ConfigurationError("No commands were provided")

        if len(commands) == 1:
            command = self.context.get_commands()[0]
            if not command.is_leaf and not isinstance(command.obj, Class):
                group_args = self.namespace.get(command.canonical_name, {})
                return self._run_with_chain(command, group_args, depth=0)

            return self.run_command(command, self.namespace)

        return self.run_multiple()

    async def run_async(self) -> Any:
        """Execute commands and await an asynchronous command result."""
        self._async_mode = True
        try:
            result = self.run()
            if inspect.isawaitable(result):
                return await result

            return result
        finally:
            self._async_mode = False

    def run_command(self, command: Command, args: dict[str, Any]) -> Any:
        """
        Dispatch a command to its underlying callable.

        Args:
            command (Command): Command schema to execute.
            args (dict[str, Any]): Parsed arguments for the command.
        """
        obj = command.obj
        if isinstance(obj, Method):
            args = self._apply_pipe(command, args)
            args = self._reconstruct_expanded_models(
                args, [*self._initializer_for(command), *self._arguments_for(command)]
            )
            return self.run_method(obj, args)

        if isinstance(obj, Function):
            args = self._apply_pipe(command, args)
            args = self._reconstruct_expanded_models(args, self._arguments_for(command))
            return self.run_function(obj, args)

        if isinstance(obj, Class):
            return self.run_class(command, args)

        raise InvalidCommandError(command.canonical_name)

    def run_function(self, func: Function | Method, args: dict[str, Any]) -> Any:
        """
        Invoke a function or method with parsed arguments.

        Args:
            func (Function | Method): Callable to execute.
            args (dict): Parsed argument mapping.
        """
        positional_args, keyword_args = self._build_call_args(func, args)

        logger.info(
            "Calling function '%s' with %d positional arg(s) and %d keyword arg(s)",
            func.name,
            len(positional_args),
            len(keyword_args),
        )
        result = func.call(*positional_args, **keyword_args)
        result = self._resolve_result(result)

        logger.info("Function '%s' completed", func.name)

        return result

    def run_method(self, method: Method, args: dict[str, Any]) -> Any:
        """
        Invoke a method, instantiating its class if needed.

        Args:
            method (Method): Method to execute.
            args (dict): Parsed argument mapping.
        """
        instance = method.class_instance
        if instance is not None:
            method_args, method_kwargs = self._build_call_args(method, args)
            result = method.call(*method_args, **method_kwargs)
            return self._resolve_result(result)

        # The target method was chosen explicitly, so it is callable whatever its visibility.
        instance = Class(method.cls, protected=True, private=True)
        if instance.init_method:
            args_init, args_method = split_init_args(args, instance, method)
            init_args, init_kwargs = self._build_call_args(instance.init_method, args_init)
            logger.info(
                "__init__ received %d positional arg(s) and %d keyword arg(s)",
                len(init_args),
                len(init_kwargs),
            )
            instance.init(*init_args, **init_kwargs)
        else:
            args_method = args

            if not method.is_static:
                instance.init()

        method_args, method_kwargs = self._build_call_args(method, args_method)
        logger.info(
            "Calling method '%s' with %d positional arg(s) and %d keyword arg(s)",
            method.name,
            len(method_args),
            len(method_kwargs),
        )
        result = instance.call_method(method.name, *method_args, **method_kwargs)
        return self._resolve_result(result)

    def run_class(self, command: Command, args: dict[str, Any]) -> Any:
        """
        Execute a class subcommand, instantiating as necessary.

        Args:
            command (Command): Command schema for the class.
            args (dict): Parsed argument mapping containing subcommand data.
        """
        args = dict(args)
        cls = command.obj
        if not isinstance(cls, Class):
            raise TypeError(f"Expected {Class}, got {type(cls)}")

        runtime_cls = cls
        if not cls.is_initialized:
            runtime_cls = Class(cls.cls, skip_self=cls.skip_self, **cls.extractor_kwargs)

        command_name = args[self.COMMAND_KEY]
        command_args = self._subcommand_bucket(args, command_name)
        del args[self.COMMAND_KEY]
        args.pop(command_name, None)
        logger.info("Subcommand namespace keys: %s", sorted(command_args))

        subcommand_spec = self._schema_subcommand_for(command, command_name)
        if subcommand_spec is None or not isinstance(subcommand_spec.obj, Method):
            raise InvalidCommandError(command_name)

        method = subcommand_spec.obj
        command_args = self._apply_pipe(command, command_args, subcommand=command_name)
        command_args = self._reconstruct_expanded_models(command_args, subcommand_spec.arguments)

        if not runtime_cls.is_initialized and not method.is_static:
            if runtime_cls.init_method:
                args = self._apply_pipe(command, args, subcommand="__init__")
                args = self._reconstruct_expanded_models(args, self._initializer_for(command))
                init_args, init_kwargs = self._build_call_args(runtime_cls.init_method, args)
                logger.info(
                    "__init__ received %d positional arg(s) and %d keyword arg(s)",
                    len(init_args),
                    len(init_kwargs),
                )
                runtime_cls.init(*init_args, **init_kwargs)
            else:
                runtime_cls.init()

        method_args, method_kwargs = self._build_call_args(method, command_args)
        logger.info(
            "Calling method '%s' with %d positional arg(s) and %d keyword arg(s)",
            method.name,
            len(method_args),
            len(method_kwargs),
        )
        result = runtime_cls.call_method(method.name, *method_args, **method_kwargs)

        return self._resolve_result(result)

    def run_multiple(self) -> Any:
        """Execute one of multiple registered commands."""
        command_name = self.namespace[self.COMMAND_KEY]
        command = self.context.get_command_by_cli_name(command_name)
        args = self.namespace.get(command.canonical_name, {})

        if not command.is_leaf and not isinstance(command.obj, Class):
            return self._run_with_chain(command, args, depth=0)

        return self.run_command(command, args)

    def _run_awaitable(self, awaitable: Awaitable[Any]) -> Any:
        if self._async_mode:
            return awaitable

        # Imported on first use: asyncio adds about 20 ms to every startup.
        import asyncio

        if isinstance(awaitable, asyncio.Future):
            loop = awaitable.get_loop()
            if loop.is_running():
                raise RuntimeError(
                    "invoke() cannot execute an async command inside a running event loop; "
                    "use 'await invoke_async(...)'"
                )

            return loop.run_until_complete(awaitable)

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop is None:
            return asyncio.run(self._await_result(awaitable))

        if inspect.iscoroutine(awaitable):
            awaitable.close()

        raise RuntimeError(
            "invoke() cannot execute an async command inside a running event loop; "
            "use 'await invoke_async(...)'"
        )

    @staticmethod
    async def _await_result(awaitable: Awaitable[Any]) -> Any:
        return await awaitable

    def _resolve_result(self, value: Any) -> Any:
        if not inspect.isawaitable(value):
            return value

        return self._run_awaitable(value)

    def _apply_pipe(
        self,
        command: Command,
        args: dict[str, Any],
        *,
        subcommand: str | None = None,
    ) -> dict[str, Any]:
        config = self.context.resolve_pipe_targets(command, subcommand)
        if config is None:
            return args

        payload = self.context.read_piped_input()
        parameters = self.context.parameters_for(command, subcommand)
        cli_supplied_parameters = self._supplied_parameters(command, subcommand)
        expanded_fields = self._pipe_expanded_fields(command, subcommand)
        if payload is None:
            return validate_required_pipe_targets(
                config=config,
                arguments=args,
                parameters=parameters,
                cli_supplied_parameters=cli_supplied_parameters,
                expanded_fields=expanded_fields,
            )

        return apply_pipe_values(
            payload,
            config=config,
            arguments=args,
            parameters=parameters,
            type_parser=self.context.type_parser,
            cli_supplied_parameters=cli_supplied_parameters,
            expanded_fields=expanded_fields,
        )

    def _pipe_expanded_fields(
        self, command: Command, subcommand: str | None
    ) -> dict[str, set[str]]:
        if subcommand == "__init__":
            arguments = self._initializer_for(command)
        elif subcommand is not None:
            child = self._schema_subcommand_for(command, subcommand)
            arguments = child.arguments if child is not None else []
        else:
            arguments = [*self._initializer_for(command), *self._arguments_for(command)]

        return {
            name: {arg.name for arg in group}
            for name, group in group_expanded_arguments(arguments).items()
        }

    def _supplied_parameters(self, command: Command, subcommand: str | None) -> set[str] | None:
        """Return the names given on the command line for a command or one of its methods."""
        supplied = self.context.supplied
        if supplied is None:
            return None

        def find_bucket(current: Command, bucket: dict[str, Any]) -> dict[str, Any] | None:
            if current is command:
                return bucket

            for child in (current.subcommands or {}).values():
                child_bucket = self._subcommand_bucket(
                    bucket, child.canonical_name, fallback_name=child.cli_name
                )
                found = find_bucket(child, child_bucket)
                if found is not None:
                    return found

            return None

        bucket: dict[str, Any] = {}
        for root in self.context.commands.values():
            root_bucket = supplied.get(root.canonical_name)
            if not isinstance(root_bucket, dict):
                root_bucket = dict(supplied)

            found = find_bucket(root, root_bucket)
            if found is not None:
                bucket = found
                break

        if subcommand not in (None, "__init__"):
            bucket = self._subcommand_bucket(dict(bucket), subcommand)

        return set(bucket)

    def _run_with_chain(
        self,
        command: Command,
        args: dict[str, Any],
        depth: int,
        parent_instance: Any | None = None,
    ) -> Any:
        """
        Validate a command chain, then instantiate its classes and execute its leaf.

        All model arguments are reconstructed before any class is initialized.
        """
        levels = self._prepare_chain(command, args, depth)
        current_instance = parent_instance
        for current_command, current_args in levels:
            current_instance = self._initialize_chain_level(
                current_command, current_args, current_instance
            )

        leaf, leaf_args = levels[-1]

        return self._execute_leaf(leaf, leaf_args, current_instance)

    def _prepare_chain(
        self,
        command: Command,
        args: dict[str, Any],
        depth: int,
    ) -> list[tuple[Command, dict[str, Any]]]:
        levels: list[tuple[Command, dict[str, Any]]] = []
        while True:
            if command.is_leaf:
                args = self._apply_pipe(command, args)
                args = self._reconstruct_expanded_models(
                    args, [*self._initializer_for(command), *self._arguments_for(command)]
                )
                levels.append((command, args))

                return levels

            if command.command_type == "class" and command.initializer:
                args = self._apply_pipe(command, args, subcommand="__init__")
            args = self._reconstruct_expanded_models(args, self._initializer_for(command))
            levels.append((command, args))
            command, args = self._resolve_chain_subcommand(command, args, depth)
            depth += 1

    def _initialize_chain_level(
        self,
        command: Command,
        args: dict[str, Any],
        parent_instance: Any | None,
    ) -> Any | None:
        if command.is_instance and command.stored_instance is not None:
            return command.stored_instance

        instantiated = self._instantiate_chain_class(command, args)
        if instantiated is None:
            return parent_instance

        self._attach_parent_instance(instantiated, parent_instance)

        return instantiated

    def _instantiate_chain_class(
        self,
        command: Command,
        args: dict[str, Any],
    ) -> Any | None:
        if command.command_type != "class" or command.obj is None:
            return None

        cls = command.obj
        if not isinstance(cls, Class):
            return None

        cls.is_initialized = False
        cls.instance = None

        init_args = self._extract_init_args(args, command.initializer, cls.init_method)
        if init_args:
            assert cls.init_method
            init_a, init_kw = self._build_call_args(cls.init_method, init_args)
            cls.init(*init_a, **init_kw)
        else:
            cls.init()

        return cls.instance

    def _attach_parent_instance(
        self,
        current_instance: Any | None,
        parent_instance: Any | None,
    ) -> None:
        if current_instance is None or parent_instance is None:
            return

        try:
            current_instance._parent = parent_instance
        except (AttributeError, TypeError):
            return

    def _resolve_chain_subcommand(
        self,
        command: Command,
        args: dict[str, Any],
        depth: int,
    ) -> tuple[Command, dict[str, Any]]:
        dest_key = f"{COMMAND_KEY_BASE}_{depth}" if depth > 0 else COMMAND_KEY_BASE
        if dest_key not in args:
            raise ConfigurationError(
                f"No subcommand specified for '{command.cli_name}'. "
                f"Available: {', '.join(command.subcommands.keys()) if command.subcommands else 'none'}"
            )

        subcommand_name = args[dest_key]

        if command.subcommands is None:
            raise ConfigurationError(f"Command '{command.cli_name}' has no subcommands")

        subcommand = self._match_subcommand(command.subcommands, subcommand_name)
        if subcommand is None:
            raise ConfigurationError(f"Unknown subcommand '{subcommand_name}'")

        subcommand_args = self._subcommand_bucket(
            args,
            subcommand.cli_name,
            fallback_name=subcommand_name,
        )

        return subcommand, subcommand_args

    def _subcommand_bucket(
        self,
        args: dict[str, Any],
        subcommand_name: str,
        *,
        fallback_name: str | None = None,
    ) -> dict[str, Any]:
        nested = args.get(SUBCOMMANDS_KEY)
        if isinstance(nested, dict):
            bucket = nested.get(subcommand_name)
            if isinstance(bucket, dict):
                return bucket

            if fallback_name is not None:
                fallback_bucket = nested.get(fallback_name)
                if isinstance(fallback_bucket, dict):
                    return fallback_bucket

        direct_bucket = args.get(subcommand_name)
        if isinstance(direct_bucket, dict):
            return direct_bucket

        if fallback_name is not None:
            fallback_direct_bucket = args.get(fallback_name)
            if isinstance(fallback_direct_bucket, dict):
                return fallback_direct_bucket

        return {}

    def _match_subcommand(
        self,
        subcommands: dict[str, Command],
        subcommand_name: str,
    ) -> Command | None:
        return find_command(subcommands, subcommand_name)

    def _extract_init_args(
        self,
        args: dict[str, Any],
        initializer: list[Argument],
        init_method: Method | None = None,
    ) -> dict[str, Any]:
        """Extract arguments belonging to this level's initializer."""
        param_names = {arg.is_expanded_from or arg.name for arg in initializer}
        if init_method is not None:
            param_names |= {param.name for param in init_method.params}

        return {k: v for k, v in args.items() if k in param_names}

    def _execute_leaf(
        self,
        command: Command,
        args: dict[str, Any],
        instance: Any | None,
    ) -> Any:
        """Execute a leaf command (function or method)."""
        obj = command.obj

        if isinstance(obj, Method):
            if instance is not None:
                method_args, method_kwargs = self._build_call_args(obj, args)
                logger.info(
                    "Calling method '%s' on instance with %d positional arg(s) and %d keyword arg(s)",
                    obj.name,
                    len(method_args),
                    len(method_kwargs),
                )
                if obj.is_static or obj.is_classmethod:
                    result = obj.call(*method_args, **method_kwargs)
                else:
                    result = obj.call(instance, *method_args, **method_kwargs)

                return self._resolve_result(result)

            return self.run_method(obj, args)

        if isinstance(obj, Function):
            return self.run_function(obj, args)

        raise InvalidCommandError(command.canonical_name)

    @staticmethod
    def _append_call_arg(  # noqa: C901
        kind: inspect._ParameterKind,
        name: str,
        args: dict[str, Any],
        positional: list[Any],
        keyword: dict[str, Any],
        positional_names: frozenset[str],
        *,
        force_keyword: bool = False,
    ) -> None:
        if name not in args:
            return

        val = args[name]
        match kind:
            case inspect.Parameter.POSITIONAL_ONLY:
                positional.append(val)
            case inspect.Parameter.POSITIONAL_OR_KEYWORD:
                if force_keyword:
                    keyword[name] = val
                else:
                    positional.append(val)
            case inspect.Parameter.VAR_POSITIONAL:
                if val:
                    positional.extend(val) if isinstance(val, (list, tuple)) else positional.append(
                        val
                    )
            case inspect.Parameter.KEYWORD_ONLY:
                keyword[name] = val
            case inspect.Parameter.VAR_KEYWORD:
                if isinstance(val, Mapping):
                    for key in val:
                        if key in keyword or key in positional_names:
                            raise UsageError(f"multiple values for argument '{key}'")

                    keyword.update(val)

    def _build_call_args(
        self,
        callable_obj: Function | Method,
        args: dict[str, Any],
    ) -> tuple[list[Any], dict[str, Any]]:
        """Build positional and keyword arguments from parsed CLI values."""
        positional_args: list[Any] = []
        keyword_args: dict[str, Any] = {}
        positional_names = frozenset(
            param.name
            for param in callable_obj.params
            if param.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        )

        use_keyword = False
        for param in callable_obj.params:
            if param.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD and param.name not in args:
                use_keyword = True
                continue

            self._append_call_arg(
                param.kind,
                param.name,
                args,
                positional_args,
                keyword_args,
                positional_names,
                force_keyword=use_keyword,
            )

        return positional_args, keyword_args

    def _reconstruct_expanded_models(
        self,
        args: dict[str, Any],
        arguments: list[Argument],
    ) -> dict[str, Any]:
        try:
            return reconstruct_expanded_models(args, arguments)
        except ExpandedModelValidationError as e:
            raise UsageError(e.message) from e

    def _schema_command_for(self, command: Command) -> Command | None:
        schema = self.context.schema
        if schema is None:
            return None

        return schema.commands.get(command.canonical_name)

    def _arguments_for(self, command: Command) -> list[Argument]:
        schema_cmd = self._schema_command_for(command)
        if schema_cmd is None:
            return command.arguments

        return schema_cmd.arguments

    def _initializer_for(self, command: Command) -> list[Argument]:
        schema_cmd = self._schema_command_for(command)
        if schema_cmd is None:
            return command.initializer

        return schema_cmd.initializer

    def _schema_subcommand_for(self, command: Command, name: str) -> Command | None:
        schema_cmd = self._schema_command_for(command)
        if schema_cmd is None or not schema_cmd.subcommands:
            return None

        return find_command(schema_cmd.subcommands, name)


__all__ = [
    "COMMAND_KEY_BASE",
    "SchemaRunner",
]
