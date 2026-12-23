"""What every generated model (``lib/models.py``) is built on: strict, closed, and failing by name.

The operator, 2026-12-16: *"every input and output a pydantic model built from the shared object JSON - standard,
no fallback of any kind"*. ``shared_config_objects.json`` stays the one description; ``request_types.render_models``
renders a class per object into ``lib/models.py``, and this module holds what those classes share:

- :class:`Declared`, their base: ``strict`` (``"1"`` is not ``1``, ``"false"`` is not ``False``) and
  ``extra="forbid"`` (a key the object does not declare is an error, never carried along unread).
- The checks pydantic has no word for: text that is not blank, a list that names an item twice, and an object
  whose content its own parser judges (``object_checked_by``: a retention object, file type -> seconds).
- :func:`problems` - every way a record fails its object, in the findings shape ``check_record`` answers
  (``kind``, ``where``, ``field``, ``detail``), so a caller moves from one to the other without reading anew.
- :class:`DeclarationError`, raised by :func:`validated` - what an input or an output that breaks its declaration
  fails with, naming the object, the step and each field.

What a model does NOT do, on purpose: read an older spelling of a field (``legacy_fields``), let another field
stand in for a required one (``satisfied_by``), match an enum without its case (``case_insensitive``), or read the
words ``"yes"`` / ``"true"`` as a boolean. Each was a second reading of a value; a value is written in its declared
form, and an older one is migrated, not read twice.

Pure: imports only pydantic and, for ``object_checked_by``, the parser the reference names.
"""

from __future__ import annotations

import importlib
import re
from collections.abc import Callable, Iterator, Mapping
from typing import Any, ClassVar, get_args, get_origin

from pydantic import AfterValidator, BaseModel, ConfigDict, ValidationError, model_validator

from dbabrain.lib import errors


class Declared(BaseModel):
    """A shared object: every field its declared type, nothing undeclared."""

    model_config = ConfigDict(strict=True, extra="forbid", validate_by_alias=True, validate_by_name=False,
                              serialize_by_alias=True, frozen=False,
                              # 319 classes: each is built the first time it validates, not when the module loads.
                              defer_build=True)

    #: The object's name in the reference (``input_run_sql``) - set on each generated class.
    object_name: ClassVar[str] = ""
    #: The reference's ``one_of`` (2.7.0.25): groups of fields of which a record states exactly one - ``run-select``
    #: takes its statement as ``sql_text`` or as ``sql_file``, never both and never neither. Set on a generated class;
    #: not named ``one_of``, which ``reference_entry`` has as a field of its own.
    exactly_one_of: ClassVar[tuple[tuple[str, ...], ...]] = ()

    @model_validator(mode="after")
    def _exactly_one_of_each_group(self) -> "Declared":
        given = {(field.alias or name) for name, field in type(self).model_fields.items()
                 if name in self.model_fields_set and getattr(self, name) is not None}
        for group in self.exactly_one_of:
            stated = [name for name in group if name in given]
            if len(stated) != 1:
                said = ", ".join(stated) if stated else "none"
                raise ValueError(f"exactly one of {', '.join(group)} - this states {said}")
        return self

    def as_json(self) -> dict[str, Any]:
        """The record as JSON: the reference's own field names, only what was given."""
        return self.model_dump(by_alias=True, exclude_unset=True, mode="json")


class DeclarationError(errors.DbaBrainError, ValueError):
    """An input or an output that breaks its declaration. ``findings`` names each field and why.

    Its kind is the side that broke it: an input is the caller's to fix (``request``), an output is a defect of the
    step that built it (``internal``) - never a run that goes on with it.
    """

    def __init__(self, object_name: str, where: str, findings: list[dict[str, str]], *,
                 side: str = "output") -> None:
        self.object_name, self.where, self.findings, self.side = object_name, where, findings, side
        self.kind = errors.KIND_REQUEST if side == "input" else errors.KIND_INTERNAL
        said = "; ".join(f"{f['field']}: {f['detail']}" for f in findings[:8])
        more = f" (and {len(findings) - 8} more)" if len(findings) > 8 else ""
        super().__init__(f"{where}: not a {object_name} - {said}{more}")


class Models(Mapping[str, type[Declared]]):
    """Object name -> its class, each made the first time it is asked for, with the objects its fields refer to.

    ``factories`` maps a name to ``(class name, factory, child object names)``; a class is put into ``namespace``
    (the generated module's globals) under its own name, where its fields' annotations find it when it builds.
    """

    def __init__(self, factories: dict[str, tuple[str, Any, tuple[str, ...]]], namespace: dict[str, Any]) -> None:
        self._factories, self._namespace, self._built = factories, namespace, {}
        _CLASS_NAMES.update(class_name for class_name, _factory, _children in factories.values())

    def __getitem__(self, name: str) -> type[Declared]:
        if name not in self._built:
            class_name, factory, children = self._factories[name]
            model = factory()
            # In place before its children: an object that refers back to itself finds itself.
            self._namespace[class_name] = self._built[name] = model
            for child in children:
                self[child]
        return self._built[name]

    def __contains__(self, name: object) -> bool:
        # Without building it: a step declared at import names its object, and the class is made at its first call.
        return name in self._factories

    def __iter__(self) -> Any:
        return iter(self._factories)

    def __len__(self) -> int:
        return len(self._factories)


def _not_blank(text: str) -> str:
    if not text.strip():
        raise ValueError("must not be empty")
    return text


def _unique(items: list[Any]) -> list[Any]:
    # Refused, not de-duplicated: a repeat in a set is a hand-edit that meant something else.
    seen: list[Any] = []
    for item in items:
        if item in seen:
            raise ValueError(f"lists {item!r} twice")
        seen.append(item)
    return items


NOT_BLANK = AfterValidator(_not_blank)
UNIQUE = AfterValidator(_unique)


def checked_by(path: str) -> AfterValidator:
    """``object_checked_by``: the content is judged by the parser that reads it (``module.function``, answering
    a list of problems), so the model and the code judge it one way."""

    def check(value: Any) -> Any:
        module, _, name = path.rpartition(".")
        found = list(getattr(importlib.import_module(module), name)(value))
        if found:
            raise ValueError("; ".join(str(problem) for problem in found))
        return value

    return AfterValidator(check)


def map_of(object_name: str, document_keys: tuple[str, ...] = ()) -> AfterValidator:
    """``map_of``: a map whose every value is ``object_name`` (keyed by the estate's own names), apart from the keys
    that document the map, which are text. Each value is held to its model; every finding is named by its key."""

    def check(value: dict[str, Any]) -> dict[str, Any]:
        found: list[str] = []
        for key, item in value.items():
            if key in document_keys:
                if not isinstance(item, str):
                    found.append(f"{key}: documents the map, so it is text; got {type(item).__name__}")
                continue
            found.extend(f"{key}.{problem['field']}: {problem['detail']}"
                         for problem in problems(object_name, item, where=key))
        if found:
            raise ValueError("; ".join(found))
        return value

    return AfterValidator(check)


#: A part of a pydantic error location that names a union member, not a field: ``bool``, ``literal['yes']``,
#: ``function-after[...]``. Dropped, so a finding names the field as the reference does.
_UNION_TAG = re.compile(r"^(?:bool|int|str|float|none|[a-z-]+\[.*\])$")

#: The generated classes' names - a union member that is a model is named by its class. Only these are dropped:
#: a map's own key in capitals (``types.LOG`` of a backup policy) is a place in the record, and was dropped as a
#: class name until 2.2 (P4, Q4) - the finding then named ``types`` and not the rule that broke.
_CLASS_NAMES: set[str] = set()


def _is_tag(part: Any) -> bool:
    return not isinstance(part, int) and (bool(_UNION_TAG.match(str(part))) or str(part) in _CLASS_NAMES)


def _findings(error: ValidationError, where: str, got: Callable[[Any], str] = repr) -> list[dict[str, str]]:
    merged: dict[tuple[str, str], list[str]] = {}
    for item in error.errors(include_url=False):
        parts = [part for part in item.get("loc") or () if not _is_tag(part)]
        location = ".".join(str(part) for part in parts) or "(record)"
        kind = {"missing": "missing", "extra_forbidden": "unknown"}.get(str(item.get("type")), "value")
        detail = str(item.get("msg") or "")
        # The value of a field, not of the whole record: a rule over the record (one_of) would echo all of it.
        if kind == "value" and "input" in item and parts:
            detail += f"; got {got(item['input'])}"[:300]
        # Each member of a union refuses on its own line; the field gets one finding with every reason.
        merged.setdefault((location, kind), [])
        if detail not in merged[(location, kind)]:
            merged[(location, kind)].append(detail)
    return [{"kind": kind, "where": where, "field": location, "detail": " - or - ".join(details)}
            for (location, kind), details in merged.items()]


def model_of(object_name: str, reference: list[dict[str, Any]] | None = None) -> type[Declared]:
    """The generated class of ``object_name`` - a name the reference does not have is a KeyError.

    ``reference``: a reference other than the packaged one (a test's own entries), rendered the same way."""
    if reference is not None:
        return models_of(reference)[object_name]
    from dbabrain.lib import models

    return models.MODELS[object_name]


def models_of(reference: list[dict[str, Any]]) -> Mapping[str, type[Declared]]:
    """The models of ``reference`` - rendered by the generator that writes ``lib/models.py``, so a reference of a
    test's own is held exactly as the packaged one is."""
    import hashlib
    import sys
    import types

    from dbabrain.lib.request_types import render_models

    text = render_models(reference)
    # A module of its own, in sys.modules: pydantic resolves a field's annotation in its class's module.
    name = "dbabrain.lib._models_of_" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    if name not in sys.modules:
        module = types.ModuleType(name)
        sys.modules[name] = module
        exec(compile(text, f"<{name}>", "exec"), module.__dict__)  # noqa: S102 - our own render of a reference
    return sys.modules[name].MODELS


def problems(object_name: str, record: Any, *, where: str = "",
             reference: list[dict[str, Any]] | None = None, got: Callable[[Any], str] = repr) -> list[dict[str, str]]:
    """Every way ``record`` fails ``object_name``'s model; empty when it holds. ``got``: how a refused value is said
    back - a caller whose records may carry a secret says an object as what it is, not as what it holds."""
    try:
        model_of(object_name, reference).model_validate(record)
    except ValidationError as error:
        return _findings(error, where or object_name, got)
    return []


def validated(object_name: str, record: Any, *, where: str = "", side: str = "output") -> Declared:
    """``record`` as its model, or :class:`DeclarationError` naming every field that breaks it (``side``: whether
    ``record`` came in - ``input`` - or was built - ``output``)."""
    try:
        return model_of(object_name).model_validate(record)
    except ValidationError as error:
        raise DeclarationError(object_name, where or object_name, _findings(error, where or object_name),
                               side=side) from None


#: The words pydantic answers for a key an object does not declare - a finding of kind ``unknown`` (:func:`_findings`).
UNDECLARED = "Extra inputs are not permitted"
#: A :class:`DeclarationError` as a run row keeps it: ``<Type>: <where>: not a <object> - <field>: <detail>; ...``.
_REFUSAL = re.compile(r"^DeclarationError: (?P<where>.+?): not a (?P<object>[a-z0-9_]+) - (?P<said>.+)$", re.S)


def refusal_said(text: Any) -> dict[str, Any] | None:
    """The object and the findings of a :class:`DeclarationError` as a row keeps its text (``error_text`` of a run:
    ``<Type>: <message>``) - ``{"object", "where", "findings": [{"field", "detail"}]}`` - or ``None`` when the text
    is not one, or names more findings than it shows (``(and N more)``): a refusal read in part is not read.

    Read back from its own words because a run row keeps only those (2.2.0.11): run 21577 restored, verified and
    deleted its 409 plain files, and its answer was then refused - *not a output_restore_by_id -
    plain_deleted.recorded: Extra inputs are not permitted* - so its row says error."""
    found = _REFUSAL.match(" ".join(str(text or "").split()))
    if found is None or re.search(r" \(and \d+ more\)$", found["said"]):
        return None
    findings = []
    for part in found["said"].split("; "):
        field, sep, detail = part.partition(": ")
        if not sep or not field:
            return None
        findings.append({"field": field, "detail": detail})
    return {"object": found["object"], "where": found["where"], "findings": findings}


def declares(object_name: str, field: str) -> bool:
    """Whether the reference declares ``field`` (``plain_deleted.recorded``; a list's index, ``steps.0.x``, is
    passed over) on ``object_name`` now - each part a field of the object the part before it holds. A name the
    reference does not have is a KeyError, as :func:`model_of`'s."""
    model: Any = model_of(object_name)
    for part in field.split("."):
        if part.isdigit():
            continue
        if model is None:
            return False
        # The generated classes refer to one another by name: resolved here as a first validation resolves them.
        model.model_rebuild()
        info = next((info for name, info in model.model_fields.items() if (info.alias or name) == part), None)
        if info is None:
            return False
        model = _declared_in(info.annotation)
    return True


def fields_at(object_name: str, path: str) -> list[str]:
    """The fields the object at ``path`` takes (``source``, ``items.0.clock``, ``status.last_runs.metrics``) - of
    every object the place may hold; empty where it holds none."""
    here: list[Any] = [model_of(object_name)]
    for part in path.split(".") if path else []:
        here = [inner for annotation in here for inner in _under(annotation, part)]
    names: dict[str, None] = {}
    for annotation in here:
        for model in _objects_of(annotation):
            names.update(dict.fromkeys(info.alias or name for name, info in model.model_fields.items()))
    return list(names)


def _objects_of(annotation: Any) -> Iterator[type[Declared]]:
    """The objects a value of ``annotation`` may itself be - not those inside a list or a map it may be."""
    if isinstance(annotation, type) and issubclass(annotation, Declared):
        # The generated classes refer to one another by name: resolved here as a first validation resolves them.
        annotation.model_rebuild()
        yield annotation
    elif get_origin(annotation) not in (list, dict):
        for argument in get_args(annotation):
            yield from _objects_of(argument)


def _under(annotation: Any, part: str) -> Iterator[Any]:
    """What ``part`` of a value of ``annotation`` holds: an object's field, a list's item, a map's value."""
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is list:
        if part.isdigit():
            yield args[0]
    elif origin is dict:
        yield args[1]
    elif isinstance(annotation, type) and issubclass(annotation, Declared):
        annotation.model_rebuild()
        yield from (info.annotation for name, info in annotation.model_fields.items() if (info.alias or name) == part)
    else:
        for argument in args:
            yield from _under(argument, part)


def _declared_in(annotation: Any) -> type[Declared] | None:
    """The object a field's annotation holds - itself, or inside a list, an optional, an ``Annotated`` - else
    ``None``."""
    if isinstance(annotation, type) and issubclass(annotation, Declared):
        return annotation
    for argument in get_args(annotation):
        found = _declared_in(argument)
        if found is not None:
            return found
    return None
