"""Static types for every ``common.cli`` request and answer, rendered from the reference.

The reference (``shared_config_objects.json``, rules R16) already describes every request and answer
field by field, with a machine-readable kind for each. A hand-written class per command would be a
second description of the same fields, and the 2026-10-02 assessment
(``audits/20261002_audit_typed_requests_and_errors.md`` section 2) chose one description: the types
are *rendered* from the reference into ``lib/cli_types.py``, and a guard renders them again and
fails when the committed file differs - so they cannot drift from the reference any more than the
reference can drift from the parsers.

What they are for: a reader of an answer annotated with its type gets a static check of the keys it
reads. The class of defect that motivated it - 0.22.0 renamed an answer key and every script-driven
restore failed after its first step, reading ``'engine'`` - is a key read under a name the answer no
longer carries. Run-time checking of requests is :func:`dbabrain.lib.shared_objects.check_record`'s,
against the same entries; these types add nothing at run time.

Pure: ``render(reference)`` and ``render_transport_stub(reference)`` take the loaded reference and
return text. The command that writes both files is master-side tooling (``control.cli
request-types --write``), like ``bump-version``: ``lib`` never starts a process or writes (R07).

``render_transport_stub`` is the half that makes the types reach the code: one overload of
``transport.common_cli.run`` per command, so ``run("restore-full", ...)`` *returns*
``RestoreStepAnswer`` without a caller annotating anything.
"""

from __future__ import annotations

import re
from typing import Any

#: The reference's field kind -> the Python type a ``TypedDict`` value has.
_PY_TYPE = {"string": "str", "boolean": "bool", "integer": "int", "number": "float",
            "object": "dict[str, Any]", "array": "list[Any]"}
_ITEM_TYPE = {"string": "str", "integer": "int", "object": "dict[str, Any]", "number": "float",
              "boolean": "bool"}

HEADER = '''"""Every ``common.cli`` request and answer as a ``TypedDict`` - GENERATED, do not edit.

Rendered from ``shared_config_objects.json`` by ``dbabrain.lib.request_types.render`` and held to it by
``tests/control/test_cli_types_match_the_reference.py``. Change the reference, then write this file again
with ``python -m dbabrain.control.cli request-types --write``.

``<Command>Request`` is a command's request (an ``input_*`` entry), ``<Command>Answer`` what it
answers under ``data`` (an ``output_*`` entry). Every key is optional unless the reference says the
field is required; a field the reference says may be null is ``... | None``.
"""

from __future__ import annotations

from typing import Any, Required, TypedDict
'''


def type_name(object_name: str) -> str:
    """``input_run_sql`` -> ``RunSqlRequest``; ``output_run_sql`` -> ``RunSqlAnswer``."""
    kind, _, rest = object_name.partition("_")
    base = "".join(part.capitalize() for part in re.split(r"[^A-Za-z0-9]+", rest) if part)
    return base + ("Request" if kind == "input" else "Answer")


def _value_type(field: dict[str, Any]) -> str:
    constraint = field.get("constraint") or {}
    kind = str(constraint.get("kind") or field.get("type") or "")
    text = _PY_TYPE.get(kind, "Any")
    if kind == "array" and constraint.get("item_kind") in _ITEM_TYPE:
        text = f"list[{_ITEM_TYPE[str(constraint['item_kind'])]}]"
    if constraint.get("nullable", True) and text != "Any":
        text += " | None"
    return text


def render(reference: list[dict[str, Any]]) -> str:
    """The module text for every ``input_*`` / ``output_*`` entry, in the reference's order."""
    blocks: list[str] = [HEADER]
    names: list[str] = []
    for entry in reference:
        name = str(entry.get("object") or "")
        if entry.get("kind") not in ("input", "output") or not name.startswith(("input_", "output_")):
            continue
        type_ = type_name(name)
        names.append(type_)
        fields = entry.get("fields") or []
        commands = ", ".join(str(c) for c in entry.get("commands") or [])
        # The functional form: some field names are not identifiers (``from``, ``class``), and one
        # form for all keeps the file regular.
        lines = [f"#: {entry.get('one_line') or name}" + (f" ({commands})" if commands else ""),
                 f"{type_} = TypedDict({type_!r}, {{"]
        for field in fields:
            value = _value_type(field)
            if field.get("required"):
                value = f"Required[{value}]"
            lines.append(f"    {str(field['field'])!r}: {value},")
        lines.append("}, total=False)")
        blocks.append("\n".join(lines))
    blocks.append("__all__ = [\n" + "".join(f"    {n!r},\n" for n in names) + "]")
    return "\n\n\n".join(blocks) + "\n"


STUB_HEADER = '''"""Types for ``dbabrain.transport.common_cli`` - GENERATED, do not edit.

One overload per ``common.cli`` command the reference describes, so ``run("run-sql", ...)`` is typed
as returning ``RunSqlAnswer`` and a key read from it that the answer does not carry is a type error.
Rendered by ``dbabrain.lib.request_types.render_transport_stub``; held by
``tests/control/test_cli_types_match_the_reference.py``; written by ``control.cli request-types --write``.
The module itself is ``common_cli.py`` beside this file - a stub changes no behaviour.
"""

from typing import Any, Literal, overload

from dbabrain.lib import cli_types as t
from dbabrain.lib.common_cli import DEFAULT_MODULE as DEFAULT_MODULE
from dbabrain.lib.common_cli import CommonCliError as CommonCliError
from dbabrain.lib.common_cli import build_command as build_command
from dbabrain.lib.common_cli import data_or_raise as data_or_raise
from dbabrain.lib.common_cli import read_answer as read_answer
from dbabrain.transport.process import ProcessResult as ProcessResult
from dbabrain.transport.process import execute as execute


def spawn(command: str, request: dict[str, Any], *, module: str = ...,
          timeout_seconds: int | None = ...,
          stream_stderr: bool = ...) -> tuple[ProcessResult | None, str]: ...
'''


def _command_answers(reference: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """``(command, request type, answer type)`` for every command one input and one output name."""
    inputs: dict[str, str] = {}
    outputs: dict[str, str] = {}
    for entry in reference:
        name = str(entry.get("object") or "")
        for command in entry.get("commands") or []:
            if command == "*":
                continue
            if entry.get("kind") == "input" and name.startswith("input_"):
                inputs[str(command)] = type_name(name)
            elif entry.get("kind") == "output" and name.startswith("output_"):
                outputs[str(command)] = type_name(name)
    return [(command, inputs[command], outputs[command])
            for command in sorted(set(inputs) & set(outputs))]


def render_transport_stub(reference: list[dict[str, Any]]) -> str:
    """The ``.pyi`` for ``transport/common_cli.py``: typed ``run`` and ``run_allowing_failure``."""
    keywords = "*, timeout_seconds: int | None = ..., stream_stderr: bool = ..."
    parts = [STUB_HEADER]
    for function, wrap in (("run", "t.{answer}"), ("run_allowing_failure", "tuple[bool, t.{answer}, str]")):
        for command, request, answer in _command_answers(reference):
            parts.append(f"@overload\ndef {function}(command: Literal[{command!r}], "
                         f"request: t.{request} | dict[str, Any], {keywords}) -> "
                         f"{wrap.format(answer=answer)}: ...")
        fallback = "dict[str, Any]" if function == "run" else "tuple[bool, dict[str, Any], str]"
        parts.append(f"@overload\ndef {function}(command: str, request: dict[str, Any], {keywords}) "
                     f"-> {fallback}: ...")
    return "\n\n".join(parts) + "\n"


# --- The run-time half (2.2): one strict pydantic model per object -------------------------------------------------

MODELS_HEADER = '''# A field names the model of its child object, which is built later by its own factory: the name is found in this
# module's namespace when the class builds (model_rules.Models), never at import - so it is undefined to a linter.
# ruff: noqa: F821
"""Every shared object as a strict pydantic model - GENERATED, do not edit.

Rendered from ``shared_config_objects.json`` by ``dbabrain.lib.request_types.render_models`` and held to it by
``tests/lib/test_the_models_are_the_reference_rendered.py``. Change the reference, then write this file again with
``python -m dbabrain.control.cli request-types --write``. What the models share - strict, closed, failing by
name, and the readings they deliberately leave out - is ``dbabrain.lib.model_rules``.

``MODELS`` maps each object's name in the reference to its class, built the first time it is asked for;
``COMMAND_REQUESTS`` / ``COMMAND_ANSWERS`` name each ``common.cli`` command's request and answer objects, and
``MCP_REQUESTS`` / ``MCP_ANSWERS`` each MCP tool's own, where the reference declares one (``mcp_tools``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Annotated, Any, ClassVar, Literal

from pydantic import Field, JsonValue, StrictBool, StrictFloat, StrictInt, StrictStr

from dbabrain.lib.model_rules import NOT_BLANK, UNIQUE, Declared, Models, checked_by, map_of
'''

#: Names a field cannot have as a Python attribute of a model: it is renamed and keeps its name as the alias.
_RESERVED = {"schema", "json", "copy", "dict", "construct", "validate", "fields", "parse_obj", "parse_raw",
             "parse_file", "from_orm", "update_forward_refs", "object_name", "as_json"}

#: The module-level names the rendered annotations use: a field of one of these names would hide it too.
_MODULE_NAMES = {"Annotated", "Any", "ClassVar", "JsonValue", "Literal", "Field", "Callable", "Mapping", "Models", "StrictBool", "StrictFloat", "StrictInt", "StrictStr",
                 "NOT_BLANK", "UNIQUE", "Declared", "checked_by", "map_of", "MODELS"}

_STRICT = {"string": "StrictStr", "integer": "StrictInt", "number": "StrictFloat", "boolean": "StrictBool"}


def model_name(object_name: str) -> str:
    """``input_run_sql`` -> ``RunSqlRequest``, ``output_run_sql`` -> ``RunSqlAnswer``, ``time_window`` ->
    ``TimeWindow``."""
    if object_name.startswith(("input_", "output_")):
        return type_name(object_name)
    return "".join(part.capitalize() for part in re.split(r"[^A-Za-z0-9]+", object_name) if part)


def _attribute(field: str) -> str:
    import keyword

    import builtins

    name = re.sub(r"\W", "_", field)
    # A builtin's name in the class namespace (a field called ``list``) hides it from every annotation after it.
    if (not name.isidentifier() or keyword.iskeyword(name) or name in _RESERVED or name.startswith(("model_", "_"))
            or hasattr(builtins, name) or name in _MODULE_NAMES):
        name = "f_" + name.lstrip("_")
    return name


def _scalar(kind: str, constraint: dict[str, Any], *, item: bool = False) -> str:
    """The annotation of one value of ``kind`` under ``constraint`` (an array item when ``item``)."""
    enum = constraint.get("item_enum" if item else "enum")
    if kind == "string" or (enum and kind in ("", "string")):
        if enum and not constraint.get("open_enum"):
            values = [str(v) for v in enum] + ([""] if constraint.get("allow_empty") and not item else [])
            return "Literal[" + ", ".join(repr(v) for v in values) + "]"
        if not item and not constraint.get("allow_empty", False):
            extra = [f"min_length={int(constraint['min_length'])}"] if constraint.get("min_length") else []
            return "Annotated[StrictStr, NOT_BLANK" + (", Field(" + ", ".join(extra) + ")" if extra else "") + "]"
        return "StrictStr"
    if kind in ("integer", "number"):
        bounds = []
        if not item and constraint.get("min") is not None:
            bounds.append(f"ge={constraint['min']!r}")
        if not item and constraint.get("max") is not None:
            bounds.append(f"le={constraint['max']!r}")
        if enum:
            return "Literal[" + ", ".join(repr(v) for v in enum) + "]"
        base = _STRICT[kind]
        return f"Annotated[{base}, Field({', '.join(bounds)})]" if bounds else base
    if kind == "boolean":
        return "StrictBool"
    if kind == "object":
        return "dict[str, Any]"
    if kind == "json":
        # Any JSON value - a cell of a row, which an engine answers as text, a number, true/false, null, or a json
        # or array column's own list or object (2.7.0.25). Still strict: never a Python object JSON cannot carry.
        return "JsonValue"
    return "Any"


def _annotation(constraint: dict[str, Any], names: set[str]) -> str:
    kind = str(constraint.get("kind") or "")
    if kind == "array":
        item_object = str(constraint.get("item_object") or "")
        item_constraint = constraint.get("item_constraint")
        if item_object and item_object in names:
            inner = model_name(item_object)
        elif isinstance(item_constraint, dict):
            # An item that is itself a list (a row of cells, 2.7.0.25): its own constraint, never null.
            inner = _annotation({"nullable": False, **item_constraint}, names)
        else:
            inner = _scalar(str(constraint.get("item_kind") or ""), constraint, item=True)
        text = f"list[{inner}]"
        if constraint.get("unique_items"):
            text = f"Annotated[{text}, UNIQUE]"
    elif kind == "object":
        target = str(constraint.get("object") or constraint.get("checked_by") or "")
        if constraint.get("map_of") and target in names:
            # A map of the object (P4, Q3: a backup policy's `{FULL|DIFF|LOG: backup_type_rule}`), its keys the
            # estate's own; a key that documents the map (`note`) is text, named in `map_document_keys`.
            document_keys = tuple(str(key) for key in constraint.get("map_document_keys") or ())
            text = (f"Annotated[dict[str, Any], map_of({target!r}, {document_keys!r})]" if document_keys
                    else f"dict[str, {model_name(target)}]")
        elif constraint.get("object_checked_by"):
            text = f"Annotated[dict[str, Any], checked_by({str(constraint['object_checked_by'])!r})]"
        elif target in names and not constraint.get("free_form"):
            text = model_name(target)
        elif isinstance(constraint.get("value_constraint"), dict):
            # The keys are the caller's own, the values are not (2.7.0.38): {NAME: text}, held as a map of texts.
            text = f"dict[str, {_annotation({'nullable': False, **constraint['value_constraint']}, names)}]"
        else:
            # free_form: the keys are the estate's own (a job's env, server_metadata) - a map, not an object.
            text = "dict[str, Any]"
    else:
        text = _scalar(kind, constraint)
    # A declared second form (``also_accepts``): one window or a window per type, one chat or a list of them.
    for other in constraint.get("also_accepts") or []:
        if other == "object" and constraint.get("object_checked_by") and kind != "object":
            text = (f"{text} | Annotated[dict[str, Any], "
                    f"checked_by({str(constraint['object_checked_by'])!r})]")
        elif other == "array":
            # Its own items, where they are not the single value's (copy-schema's partition_boundaries, 2.7.0.38).
            items = constraint.get("item_constraint")
            inner = _annotation({"nullable": False, **items}, names) if isinstance(items, dict) else text
            text = f"{text} | list[{inner}]"
        else:
            # The second form's own closed list (``confirm``: true, or the typed word "yes").
            text = f"{text} | {_scalar(str(other), {'item_enum': constraint.get('enum')}, item=True)}"
    if constraint.get("nullable", True):
        text += " | None"
    return text


def _children(constraint: dict[str, Any], names: set[str]) -> list[str]:
    """The objects a field's model refers to: built with its parent, before it validates."""
    found = [str(constraint.get(key) or "") for key in ("object", "item_object", "checked_by")]
    return [name for name in found if name in names and not constraint.get("free_form")]


def _said_to_agents(reference: list[dict[str, Any]]) -> set[str]:
    """The objects an MCP tool's request is made of - its own entry, and every object below it, at any depth: the
    models that carry each field's purpose (2.7.0.38). Only these: a purpose on every model of the module would be
    read by each ``common.cli`` process and shown to nobody."""
    entries = {str(entry.get("object") or ""): entry for entry in reference}

    def named(constraint: dict[str, Any]) -> set[str]:
        found = {str(constraint.get(key) or "") for key in ("object", "item_object", "checked_by")}
        for key in ("item_constraint", "value_constraint"):
            if isinstance(constraint.get(key), dict):
                found |= named(constraint[key])
        return found

    waiting = [name for name, entry in entries.items() if entry.get("kind") == "input" and entry.get("mcp_tools")]
    said: set[str] = set()
    while waiting:
        name = waiting.pop()
        if name in said or name not in entries:
            continue
        said.add(name)
        entry = entries[name]
        waiting.append(str(entry.get("extends") or ""))
        for field in entry.get("fields") or []:
            waiting.extend(named(field.get("constraint") or {}))
    return said


def render_models(reference: list[dict[str, Any]]) -> str:
    """The module text of ``lib/models.py``: one class per object, each built the first time it is asked for.

    319 classes built at import cost a ``common.cli`` process (155 ms) another 400 ms; a command asks for two -
    its request's and its answer's - and each class is made by a factory of its own, with the objects it refers
    to, when :data:`MODELS` is first asked for it."""
    from dbabrain.lib.mcp_tools import said_to_an_agent

    by_name = {str(entry.get("object") or ""): entry for entry in reference}
    names = set(by_name)
    to_agents = _said_to_agents(reference)
    classes: dict[str, str] = {}
    blocks = [MODELS_HEADER]
    table: list[str] = []
    requests: dict[str, str] = {}
    answers: dict[str, str] = {}
    mcp_requests: dict[str, str] = {}
    mcp_answers: dict[str, list[str]] = {}
    for entry in reference:
        name = str(entry.get("object") or "")
        cls = model_name(name)
        if cls in classes.values():
            raise ValueError(f"two objects render as one class {cls}: {name} and "
                             f"{next(k for k, v in classes.items() if v == cls)}")
        classes[name] = cls
        for command in entry.get("commands") or []:
            if command != "*" and entry.get("kind") == "input" and name.startswith("input_"):
                requests[str(command)] = name
            elif command != "*" and entry.get("kind") == "output" and name.startswith("output_"):
                answers[str(command)] = name
        # An MCP tool's own request or answers, where they are not its command's (2.7.0.25: run-select). One request
        # each; an answer per shape the request can choose (run-select's format: rows as data, or as text).
        for tool in entry.get("mcp_tools") or []:
            if entry.get("kind") == "input":
                mcp_requests[str(tool)] = name
            else:
                mcp_answers.setdefault(str(tool), []).append(name)
        # ``extends``: the object IS another one plus its own fields (instance-add's request is a db_instance
        # record and a login) - the child named, never its fields copied.
        base = f"MODELS[{str(entry['extends'])!r}]" if entry.get("extends") else "Declared"
        lines = [f"def _{cls}() -> type[Declared]:",
                 f"    class {cls}({base}):" + ("  # type: ignore[misc]" if entry.get("extends") else ""),
                 f"        {(str(entry.get('one_line') or name).strip() or name)!r}",
                 "",
                 f"        object_name = {name!r}"]
        if entry.get("one_of"):
            groups = tuple(tuple(str(field) for field in group) for group in entry["one_of"])
            lines.append(f"        exactly_one_of: ClassVar[tuple[tuple[str, ...], ...]] = {groups!r}")
        children: list[str] = []
        for field in entry.get("fields") or []:
            field_name = str(field["field"])
            constraint = field.get("constraint") or {}
            annotation = _annotation(constraint, names)
            children += [child for child in _children(constraint, names) if child not in children]
            attribute = _attribute(field_name)
            options = [] if attribute == field_name else [f"alias={field_name!r}"]
            if not field.get("required"):
                options.insert(0, "default=None")
            if name in to_agents:
                # A purpose speaks of its entry's commands: of the entry narrowed, where the field was taken from it.
                said = said_to_an_agent(field, by_name.get(str(entry.get("narrows") or ""), entry))
                if said:
                    options.append(f"description={said!r}")
            if options == ["default=None"]:
                lines.append(f"        {attribute}: {annotation} = None")
            elif options:
                lines.append(f"        {attribute}: {annotation} = Field({', '.join(options)})")
            else:
                lines.append(f"        {attribute}: {annotation}")
        for key in entry.get("document_keys") or []:
            # A settings file's own documentation at its root (``notes``, ``schema_version``).
            if not any(str(f["field"]) == key for f in entry.get("fields") or []):
                attribute = _attribute(str(key))
                alias = "" if attribute == key else f", alias={str(key)!r}"
                lines.append(f"        {attribute}: Any = Field(default=None{alias})")
        lines.append(f"    return {cls}")
        blocks.append("\n".join(lines))
        table.append(f"    {name!r}: ({cls!r}, _{cls}, {tuple(children)!r}),")
    blocks.append(
        "#: object name -> (class name, its factory, the objects its fields refer to).\n"
        "_FACTORIES: dict[str, tuple[str, Callable[[], type[Declared]], tuple[str, ...]]] = {\n"
        + "\n".join(table) + "\n}\n\n"
        "#: A command's request object and its answer object - what ``common.cli`` holds each call to.\n"
        "COMMAND_REQUESTS: dict[str, str] = {\n"
        + "".join(f"    {command!r}: {requests[command]!r},\n" for command in sorted(requests)) + "}\n"
        "COMMAND_ANSWERS: dict[str, str] = {\n"
        + "".join(f"    {command!r}: {answers[command]!r},\n" for command in sorted(answers)) + "}\n"
        "#: An MCP tool's own request and answer, where the reference declares one (``mcp_tools``).\n"
        "MCP_REQUESTS: dict[str, str] = {\n"
        + "".join(f"    {tool!r}: {mcp_requests[tool]!r},\n" for tool in sorted(mcp_requests)) + "}\n"
        "MCP_ANSWERS: dict[str, tuple[str, ...]] = {\n"
        + "".join(f"    {tool!r}: {tuple(mcp_answers[tool])!r},\n" for tool in sorted(mcp_answers)) + "}\n\n"
        "MODELS: Mapping[str, type[Declared]] = Models(_FACTORIES, globals())")
    return "\n\n\n".join(blocks) + "\n"
