"""What an agent is sent for an MCP tool says what every field holds - at every depth, for every operation.

An agent builds a call from the tool's ``inputSchema`` and nothing else. Three fixes before 2.7.0.38 counted only a
request's outer fields, and each was called done: ``run-restore`` read well while ``copy-files`` still offered
``target`` as "an object", ``files`` as "a list" and ``read-store``'s ``sql`` with no word of what it is for. An
agent then guesses the inside, and a wrong guess ran: the command ignored a key it did not know. So the count is
taken here as an agent reads it - down through every object, every list's items and every map's values, over every
operation of every tool and over the joined schema the tool is listed with - and each of the four numbers is nought.

A field whose keys are truly the caller's (a script's variables, a statement's named values) cannot name them: it
says the type of a value instead, and is named in ``OPEN_MAPS`` below, so a new one is a decision and not a slip.

The schema sent is the pydantic model's own - ``model_json_schema()`` of the class that holds the call. A second
builder beside the model was how the two came to say different things.
"""

from __future__ import annotations

import functools
from collections.abc import Iterator
from typing import Any

import pytest

pytest.importorskip("mcp.server")

from pydantic.json_schema import GenerateJsonSchema  # noqa: E402

from dbabrain.lib import mcp_requests, mcp_schema, shared_objects  # noqa: E402
from dbabrain.lib import mcp_tools as M  # noqa: E402
from dbabrain.mcp import server as S  # noqa: E402

#: Every field that takes any key, by its path in the request, and why its keys cannot be named. Counted apart: each
#: says its values' type.
OPEN_MAPS: dict[str, str] = {
    "read-node status: last_runs": "each is an app command's code, of this node's own configuration",
    "run-select: named_params": "the names a statement binds are the statement's own",
    "run-sql-write: named_params": "the names a statement binds are the statement's own",
    "run-sql-write: define": "the names a script substitutes are the script's own",
    "run-sql-write: defines": "the names a script substitutes are the script's own",
    "run-backup start: env": "a backup script's variables are the script's own",
    "run-backup stop: env": "the environment the run was started with, whole",
    "manage-credential rotate-password: host_overrides": "each is a password reference of the estate's own",
    "manage-metric set-severity: severity_map": "each is a status the metric answers",
    "manage-metric set-severity: items[].severity_map": "each is a status the metric answers",
    "manage-metric set-env: env": "the variables are the metric scripts' own",
    "manage-config remove-entry: match": "the fields of whichever file's record is taken out",
    "copy-schema: map_filegroups": "each is a filegroup of the source database",
    "build-showcase: extra_terms": "each is a name of the estate's own to replace",
}

#: The four ways a field leaves an agent guessing.
UNSAID_OBJECT, UNSAID_ITEMS, NO_TYPE, NO_PURPOSE = "object", "array", "type", "purpose"


@functools.cache
def _document() -> dict[str, Any]:
    return S.catalogue_document()


def _resolved(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    """``schema`` with a ``$ref`` followed: what stands beside it (a purpose) is kept."""
    while "$ref" in schema:
        name = schema["$ref"].removeprefix("#/$defs/")
        schema = {**root["$defs"][name], **{key: value for key, value in schema.items() if key != "$ref"}}
    return schema


def _kinds(schema: dict[str, Any], root: dict[str, Any]) -> list[dict[str, Any]]:
    """The forms a value may take: a schema itself, or each member of its ``anyOf`` / ``oneOf``."""
    schema = _resolved(schema, root)
    members = schema.get("anyOf") or schema.get("oneOf")
    return [form for member in members for form in _kinds(member, root)] if members else [schema]


def _walk(schema: dict[str, Any], root: dict[str, Any], path: str, found: list[tuple[str, str]],
          maps: set[str]) -> None:
    """Every fault of ``schema``'s value, and of everything inside it, as ``(which, path)``."""
    for form in _kinds(schema, root):
        if "type" not in form and "enum" not in form and "const" not in form:
            found.append((NO_TYPE, path))
        if form.get("type") == "object":
            values = form.get("additionalProperties")
            if form.get("properties"):
                for name, prop in form["properties"].items():
                    inside = f"{path}.{name}" if path else name
                    if not str(_resolved(prop, root).get("description") or "").strip():
                        found.append((NO_PURPOSE, inside))
                    _walk(prop, root, inside, found, maps)
            elif isinstance(values, dict) and values:
                maps.add(path)
                _walk(values, root, f"{path}.*", found, maps)
            else:
                found.append((UNSAID_OBJECT, path))
        elif form.get("type") == "array":
            if form.get("items"):
                _walk(form["items"], root, f"{path}[]", found, maps)
            else:
                found.append((UNSAID_ITEMS, path))


def _schemas() -> Iterator[tuple[str, dict[str, Any]]]:
    """Every operation's own request, and every tool's ``inputSchema`` as a client is sent it."""
    for tool in _document()["tools"]:
        for operation in tool["operations"]:
            if operation["request_schema"] is not None:
                yield f"{tool['name']} {operation['value']}".strip(), operation["request_schema"]
        yield f"{tool['name']} (as listed)", tool["input_schema"]


def _said(which: str) -> list[str]:
    faults = []
    for name, schema in _schemas():
        found: list[tuple[str, str]] = []
        _walk(schema, schema, "", found, set())
        faults += [f"{name}: {path or '(the request)'}" for kind, path in found if kind == which]
    return faults


def _refused(faults: list[str], what: str) -> str:
    return f"{len(faults)} {what}:\n  " + "\n  ".join(faults)


def test_every_operation_of_every_tool_is_counted():
    counted = [name for name, _schema in _schemas()]
    listed = [name for name in counted if name.endswith("(as listed)")]
    assert len(listed) == len(M.TOOLS)
    # The store's two views included: they were in no count, their request being no command's.
    assert len(counted) - len(listed) == sum(len(spec.operations) for spec in M.TOOLS.values())


def test_no_object_leaves_its_inside_unsaid():
    faults = _said(UNSAID_OBJECT)
    assert not faults, _refused(faults, "object(s) whose fields are not said")


def test_no_list_leaves_its_items_unsaid():
    faults = _said(UNSAID_ITEMS)
    assert not faults, _refused(faults, "list(s) whose items are not said")


def test_no_field_is_without_a_type():
    faults = _said(NO_TYPE)
    assert not faults, _refused(faults, "field(s) with no type")


def test_no_field_is_without_a_purpose():
    faults = _said(NO_PURPOSE)
    assert not faults, _refused(faults, "field(s) that do not say what they are for")


# --------------------------------------------------------------------------- #
# The fields that take any key
# --------------------------------------------------------------------------- #
def _operations() -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Each operation: its key, the field that chooses it, and its own request's schema."""
    for tool in _document()["tools"]:
        for operation in tool["operations"]:
            yield (M.operation_key(tool["name"], operation["value"]), tool["field"], operation["request_schema"])


def test_the_fields_that_take_any_key_are_these_and_each_says_why():
    """Counted apart, by name: one more is a decision written here. Each says its values' type (``_walk`` counts one
    that does not as an object left unsaid) and, in the words an agent reads, that any key goes and why."""
    found, unexplained = set(), []
    for key, _field, schema in _operations():
        maps: set[str] = set()
        _walk(schema, schema, "", [], maps)
        found |= {f"{key}: {path}" for path in maps}
        unexplained += [f"{key}: {path}" for path in maps
                        if "Any key: " not in str(_at(schema, path).get("description"))]

    assert found == set(OPEN_MAPS)
    assert unexplained == []


def _at(schema: dict[str, Any], path: str) -> dict[str, Any]:
    """The field at ``path`` (``items[].env``) of a schema with everything written where it is used."""
    for part in path.split("."):
        schema = next(form["properties"][part.removesuffix("[]")] for form in _kinds(schema, schema)
                      if part.removesuffix("[]") in form.get("properties", {}))
        if part.endswith("[]"):
            described = schema
            schema = next(form["items"] for form in _kinds(described, described) if form.get("items"))
    return schema


# --------------------------------------------------------------------------- #
# One builder: the model
# --------------------------------------------------------------------------- #
def _bare(schema: Any, root: dict[str, Any]) -> Any:
    """A schema as what it holds a value to: references followed, and without what only its writer adds - titles,
    defaults, ``null`` beside an optional field, an empty text among a closed list, a list of one value as a const."""
    if isinstance(schema, list):
        return [_bare(item, root) for item in schema]
    if not isinstance(schema, dict):
        return schema
    schema = _resolved(schema, root)
    out = {key: ({name: _bare(prop, root) for name, prop in value.items()} if key == "properties" else
                 _bare(value, root)) for key, value in schema.items() if key not in ("title", "default", "$defs")}
    if "const" in out:
        out["enum"] = [out.pop("const")]
    if "enum" in out:
        out["enum"] = [value for value in out["enum"] if value != ""]
    if "anyOf" in out:
        forms: list[Any] = []
        for form in out["anyOf"]:
            # A form that is itself several stands among them, as pydantic writes some of them.
            forms += form["anyOf"] if set(form) == {"anyOf"} else [form]
        forms = [form for form in forms if form != {"type": "null"}]
        if len(forms) == 1:
            out = {**forms[0], **{key: value for key, value in out.items() if key != "anyOf"}}
        else:
            out["anyOf"] = forms
    return out


def test_what_a_client_is_sent_is_the_models_own_schema():
    """The ``inputSchema`` the SDK sends is ``model_json_schema()`` of the class made of the operations' own models -
    and says what pydantic's own generator says of that class, its references followed."""
    for tool in _document()["tools"]:
        name, values = tool["name"], tuple(operation["value"] for operation in tool["operations"])
        capped = {field for value in values for field in M.SQL_TIME_LIMITS.get(
            M.TOOLS[name].operations[value].command.replace(M.SQL_WRITE_TOOL, "run-sql"), ())}
        limits = tuple((field, _document()["settings"]["timeout_seconds"]) for field in sorted(capped))
        model = mcp_schema.input_model(name, mcp_schema.request_model(name, values, limits=limits))
        assert tool["input_schema"] == model.model_json_schema(), name
        plain = model.model_json_schema(schema_generator=GenerateJsonSchema)
        assert _bare(tool["input_schema"], {}) == _bare(plain, plain), name


def test_the_schema_sent_is_one_object_that_leans_on_nothing_outside_it():
    """The Claude API refuses an input schema whose root is ``anyOf`` / ``oneOf`` / ``allOf``, and clients are reported
    that do not follow ``$ref``: the root is an object, and what it holds is written where it is used."""
    for tool in _document()["tools"]:
        schema = tool["input_schema"]
        assert schema["type"] == "object" and not {"anyOf", "oneOf", "allOf", "$defs"} & set(schema), tool["name"]
        assert "'$ref'" not in repr(schema), tool["name"]


# --------------------------------------------------------------------------- #
# Held at every depth
# --------------------------------------------------------------------------- #
def _places(schema: dict[str, Any], path: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """Every value a request may hold, by its path: ``("files[].sha256", its schema)``, a map's value as ``env.*``."""
    if path:
        yield path, schema
    for form in _kinds(schema, schema):
        for name, prop in (form.get("properties") or {}).items():
            yield from _places(prop, f"{path}.{name}" if path else name)
        if form.get("type") == "array":
            yield from _places(form["items"], f"{path}[]")
        elif isinstance(form.get("additionalProperties"), dict):
            yield from _places(form["additionalProperties"], f"{path}.*")


def _request_with(path: str, value: Any) -> tuple[dict[str, Any], str]:
    """A request holding ``value`` at ``path`` and nothing else, and that path as a refusal says it."""
    parts = path.replace("[]", ".[]").split(".")
    for part in reversed(parts):
        value = [value] if part == "[]" else {("a_key" if part == "*" else part): value}
    return value, ".".join("0" if part == "[]" else "a_key" if part == "*" else part for part in parts)


def test_a_key_an_object_does_not_have_is_refused_at_every_depth_with_those_it_takes():
    tried = 0
    for key, _field, schema in _operations():
        for path, place in _places(schema):
            fields = [name for form in _kinds(place, place) for name in form.get("properties") or {}]
            if not fields:
                continue
            tried += 1
            request, said_as = _request_with(path, {"no_such_key": 1})
            found = {finding["field"]: finding["detail"] for finding in mcp_requests.findings_of(key, request)}
            detail = found.get(f"{said_as}.no_such_key", "")
            assert detail and all(name in detail for name in fields), (key, path, found)
    assert tried > 60, "the objects inside the requests are many"


def test_a_value_of_the_wrong_type_is_refused_at_every_depth_by_its_path():
    """An object no field takes, sent for every value that is not one: refused at its own path, and said as "an
    object" - what it held is never repeated."""
    tried = 0
    for key, field, schema in _operations():
        for path, place in _places(schema):
            if path == field or any(form.get("type") == "object" for form in _kinds(place, place)):
                continue
            tried += 1
            request, said_as = _request_with(path, {"inside": "never-repeated"})
            found = {finding["field"]: finding["detail"] for finding in mcp_requests.findings_of(key, request)}
            assert said_as in found, (key, path, found)
            assert "never-repeated" not in repr(found), (key, path)
    assert tried > 700


def test_no_place_for_a_secret_or_a_login_the_node_fills_is_offered_at_any_depth():
    offered = [f"{key}: {path}" for key, _field, schema in _operations() for path, _place in _places(schema)
               if path.rpartition(".")[2] in M.SECRET_KEYS | set(M.PASSPHRASE_FIELDS) | {"connection", "credential"}]
    assert offered == []


def test_an_argument_beside_the_request_is_refused_and_named():
    """``{"request": {...}, "server_id": "X"}`` ran without the server it named: the SDK drops what a tool does not
    take."""
    spec = M.TOOLS["list-targets"]
    with pytest.raises(S.McpToolError, match="server_id beside it"):
        S.mcp_calls.refuse_beside_its_request(spec, "list-targets", {"request": {}, "server_id": "X"})
    S.mcp_calls.refuse_beside_its_request(spec, "list-targets", {"request": {}})


def test_the_reference_says_why_each_open_field_is_open():
    """The words an agent reads come from the reference: an open field without a reason is not one."""
    without = [f"{key}.{field['field']}" for key, entry in M.tool_entries(shared_objects.load()).items()
               for field in entry["fields"] if (field.get("constraint") or {}).get("free_form")
               and not ((field["constraint"].get("value_constraint")) and field["constraint"].get("free_form_reason"))]
    assert without == []
