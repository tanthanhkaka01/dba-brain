"""What an MCP tool is listed with: the JSON schema of the pydantic model that holds its call (2.7.0.38) - pure.

Two builders said what a tool takes. One wrote the ``inputSchema`` from the reference's entries, one level deep; the
other rendered the same entries as the models a call is held to (``lib.models``, 2.7.0.27). Three times the operator
asked whether every tool was clear and exported from its model, and three times the first builder was corrected: a
nested object still reached an agent as ``{"type": "object"}``, while the model beside it knew - or did not know
either, and let any key through. Now there is one: a tool's request is a model made of its operations' own models
(:func:`request_model`), and what a client is sent is that model's ``model_json_schema()``.

Its shape is the one clients take today: one object at the root, the choosing field first, each other field once. A
field two operations read differently is any of its forms. What only one operation requires is said on the field; the
call itself is held to its operation's own model (``lib.mcp_requests``).

Said for a reader that is an agent (:class:`AgentSchema`), by pydantic's own generator: no ``$ref`` - the objects are
written where they are used, so nothing depends on a client following a reference -, no title that repeats a name, and
no ``null`` beside an optional field, which an agent leaves out.
"""

from __future__ import annotations

import functools
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from annotated_types import Le
from pydantic import Field, create_model
from pydantic.fields import FieldInfo
from pydantic.json_schema import GenerateJsonSchema

from dbabrain.lib import mcp_requests, model_rules
from dbabrain.lib import mcp_tools as M

#: The argument a command tool takes its request in.
REQUEST = "request"
REQUEST_SAID = "The command's request."
CHOOSING_SAID = "Which operation - each is one line of this tool's description."


class AgentSchema(GenerateJsonSchema):
    """pydantic's generator, for a schema an agent reads - see the module."""

    def generate(self, schema: Any, mode: Any = "validation") -> dict[str, Any]:
        whole = super().generate(schema, mode)
        definitions = whole.pop("$defs", {})
        return self._written_out(whole, definitions, ())

    def _written_out(self, schema: dict[str, Any], definitions: dict[str, Any], inside: tuple[str, ...]) -> dict[str, Any]:
        """``schema`` with each ``$ref`` replaced by what it names - its own words (a field's purpose) kept over the
        object's - and the titles, which are class names, left out."""
        if "$ref" in schema:
            name = str(schema["$ref"]).rpartition("/")[2]
            if name in inside:
                raise RecursionError(f"{name} holds itself: a request that nests without end cannot be written out")
            schema = {**definitions[name], **{key: value for key, value in schema.items() if key != "$ref"}}
            inside = (*inside, name)
        out: dict[str, Any] = {}
        for key, value in schema.items():
            if key == "title":
                continue
            if key == "properties":
                out[key] = {name: self._written_out(item, definitions, inside) for name, item in value.items()}
            elif key in ("items", "additionalProperties") and isinstance(value, dict):
                out[key] = self._written_out(value, definitions, inside)
            elif key == "anyOf":
                out[key] = [self._written_out(item, definitions, inside) for item in value]
            else:
                out[key] = value
        return out

    def nullable_schema(self, schema: Any) -> dict[str, Any]:
        return self.generate_inner(schema["schema"])

    def default_schema(self, schema: Any) -> dict[str, Any]:
        return self.generate_inner(schema["schema"])

    def literal_schema(self, schema: Any) -> dict[str, Any]:
        """One allowed value as a list of one: every closed list reads the same way. An empty text among them is
        *nothing stated*, as ``null`` is: accepted, and not offered as a choice."""
        said = super().literal_schema(schema)
        said["enum"] = [value for value in said.get("enum", [said.pop("const", "")]) if value != ""]
        return said


class SentToAnAgent(model_rules.Declared):
    """What the models of this module share: strict and closed as every declared object, and their schema an agent's."""

    @classmethod
    def model_json_schema(cls, by_alias: bool = True, ref_template: str = "#/$defs/{model}",
                          schema_generator: type[GenerateJsonSchema] = AgentSchema, mode: Any = "validation",
                          **more: Any) -> dict[str, Any]:
        return super().model_json_schema(by_alias=by_alias, ref_template=ref_template,
                                         schema_generator=schema_generator, mode=mode, **more)


def _operation_model(key: str) -> type[model_rules.Declared]:
    model = model_rules.model_of(mcp_requests.request_object(key))
    # Its fields name the objects below them: resolved here, as a first validation resolves them.
    model.model_rebuild()
    return model


def _type_of(field: FieldInfo) -> Any:
    """A field's type with its bounds, as it was declared."""
    return Annotated[(field.annotation, *field.metadata)] if field.metadata else field.annotation


def _at_most(annotation: Any, limit: int) -> Any:
    """``annotation`` with every whole number in it no greater than ``limit``."""
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is Annotated:
        if int not in (args[0], *get_args(args[0])):
            return annotation
        least = min([limit, *(bound.le for bound in _bounds(args[1:]) if isinstance(bound, Le))])
        kept = [item for item in args[1:] if not isinstance(item, FieldInfo)]
        kept += [bound for item in args[1:] if isinstance(item, FieldInfo) for bound in item.metadata]
        return Annotated[(args[0], *(item for item in kept if not isinstance(item, Le)), Le(least))]
    if annotation is int:
        return Annotated[int, Le(limit)]
    if args and type(None) in args:
        return Union[tuple(_at_most(arg, limit) for arg in args)]
    return annotation


def _bounds(metadata: tuple[Any, ...]) -> list[Any]:
    return [bound for item in metadata for bound in (item.metadata if isinstance(item, FieldInfo) else (item,))]


def _said(uses: list[tuple[str, FieldInfo]], values: tuple[str, ...], needed_by: list[str]) -> str:
    """A field's purpose where several operations take it. One meaning: said once, led by its operations when not all
    take the field. Several: each on its own line, led by the operations it is for (2.7.0.23). What one operation
    alone requires is said on the field itself, where an agent filling it looks (ORD 526): ``required`` is one list
    for the whole request."""
    meanings: dict[str, list[str]] = {}
    for value, field in uses:
        if field.description:
            meanings.setdefault(field.description, []).append(value)
    if len(meanings) > 1:
        text = "\n".join(f"{', '.join(owners)}: {meaning}" for meaning, owners in meanings.items())
    else:
        text = next(iter(meanings), "")
        if len(uses) < len(values):
            text = f"({', '.join(value for value, _field in uses)}) {text}".strip()
    if needed_by:
        text = f"Required for {', '.join(needed_by)}.{chr(10) if len(meanings) > 1 else ' '}{text}".strip()
    return text


def request_model(tool: str, values: tuple[str, ...], *, limits: tuple[tuple[str, int], ...] = (),
                  tools: dict[str, M.Tool] | None = None, choosing: bool = True) -> type[SentToAnAgent]:
    """The request ``tool`` takes for the operations ``values``, as one model of their own models' fields.

    ``limits``: the most a field of whole seconds may be on this node (its own ``timeout_seconds``, by
    ``M.SQL_TIME_LIMITS``). ``choosing``: with the field that chooses the operation, first and required - without it
    for one operation read on its own (the docs' catalogue)."""
    spec = (M.TOOLS if tools is None else tools)[tool]
    keys = {value: M.operation_key(tool, value, tools) for value in values}
    return _request_model(tool, spec.field, tuple(keys.items()), limits, choosing)


@functools.lru_cache(maxsize=512)
def _request_model(tool: str, field: str, keys: tuple[tuple[str, str], ...], limits: tuple[tuple[str, int], ...],
                   choosing: bool) -> type[SentToAnAgent]:
    models = {value: _operation_model(key) for value, key in keys}
    values = tuple(models)
    gathered: dict[str, list[tuple[str, FieldInfo]]] = {}
    attributes: dict[str, str] = {}
    for value, model in models.items():
        for attribute, info in model.model_fields.items():
            name = info.alias or attribute
            if name != field:
                attributes[name] = attribute
                gathered.setdefault(name, []).append((value, info))
    needed = {name: [value for value, info in uses if info.is_required()] for name, uses in gathered.items()}
    by_all = {name for name, owners in needed.items() if len(owners) == len(values)}
    fields: dict[str, Any] = {}
    if field and choosing:
        alone = {value: [name for name in gathered if name not in by_all and value in needed[name]] for value in values}
        said = "; ".join(f"{value} needs {', '.join(names)}" for value, names in alone.items() if names)
        fields[field] = (Literal[values], Field(description=CHOOSING_SAID + (f" {said}." if said else "")))
    most = dict(limits)
    # The server a call is about leads, as an agent reads and fills it; the rest keep their entries' order.
    for name, uses in sorted(gathered.items(), key=lambda item: item[0] != "server_id"):
        forms: list[Any] = []
        for _value, info in uses:
            form = _type_of(info)
            form = _at_most(form, most[name]) if name in most else form
            if form not in forms:
                forms.append(form)
        required = name in by_all
        text = _said(uses, values, [] if required else needed[name])
        fields[attributes[name]] = (forms[0] if len(forms) == 1 else Union[tuple(forms)], Field(
            **({} if required else {"default": None}), **({"alias": name} if attributes[name] != name else {}),
            description=text or None))
    made = create_model("".join(part.capitalize() for part in tool.split("-")) + "Request", __base__=SentToAnAgent, **fields)
    if len(models) == 1:
        made.exactly_one_of = next(iter(models.values())).exactly_one_of
    return made


@functools.lru_cache(maxsize=512)
def arguments_model(request: type[SentToAnAgent]) -> type[SentToAnAgent]:
    """What a command tool's call carries: its request, under :data:`REQUEST` - left out only where nothing in it is
    required."""
    required = any(info.is_required() for info in request.model_fields.values())
    return create_model(
        request.__name__.removesuffix("Request") + "Arguments", __base__=SentToAnAgent,
        **{REQUEST: ((request, Field(description=REQUEST_SAID)) if required
                     else (request | None, Field(default=None, description=REQUEST_SAID)))})


def input_model(tool: str, request: type[SentToAnAgent], tools: dict[str, M.Tool] | None = None
                ) -> type[SentToAnAgent]:
    """The model whose schema a client is sent as ``tool``'s ``inputSchema``: a command tool's request under one
    argument, a store tool's fields as the arguments themselves."""
    spec = (M.TOOLS if tools is None else tools)[tool]
    return request if spec.kind == "store" else arguments_model(request)
