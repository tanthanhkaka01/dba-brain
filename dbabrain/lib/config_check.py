"""A configuration file is read through its models: a record that breaks its model is left out (2.2, plan P4).

The operator, 2026-12-16: *every input and output a strict model, no fallback* - and, asked how a broken record is
refused: *only the record that is wrong is left out; the others run* (CLAUDE.md: one bad target never aborts a
scan). So every ``data/*.json`` file the reference's ``used_in`` names is walked at those paths when it is loaded
(``json_io.load_json_file``), and each record is validated by its strict model (``lib.models``):

- a record in a list or a map that breaks its model is removed from what the reader gets, and said on stderr - the
  file, the record, every field and why. The others load. The file on disk is not touched;
- a record that is not one of many - the file's root, a block such as ``backup_policy`` - cannot be left out alone,
  so the file is refused (:class:`~dbabrain.lib.errors.InvalidConfig`, naming the file and the fields);
- deeper records are judged first, so a backup entry is not refused for a job that was already left out;
- keys beginning with ``_`` are the estate's comments (``_note``), as the reference has always read them - left out
  of what the model judges, kept in the record.

A writer reads raw (``load_json_file(path, raw=True)``): it must see, and keep, what a reader leaves out.
``refused(path)`` answers what a reader would leave out, for a check before a file is shipped (``control``).
"""

from __future__ import annotations

import copy
import functools
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from dbabrain.lib import errors

#: The reference itself is held by its own models' tests, and reading it is how the walk knows its sites.
_NOT_WALKED = frozenset({"shared_config_objects.json"})

#: Each file's judgement, under ``(the file, a hash of what was read)`` - one per file, the newest content's. It was keyed
#: on the file's ``st_mtime_ns`` and size until 2.4.0.5: a file rewritten within one clock tick at the same size (a
#: ``12`` written over by a ``-3``, a hand edit of one character) was served the judgement of what it held before.
_JUDGED: dict[str, tuple[str, tuple[dict[str, Any], list[dict[str, Any]]]]] = {}


@functools.lru_cache(maxsize=1)
def _sites() -> dict[str, list[tuple[dict[str, Any], dict[str, Any]]]]:
    """File name -> ``(entry, site)`` for every ``used_in`` site of the packaged reference (the one the models are)."""
    from dbabrain.lib import shared_objects
    from dbabrain.lib.paths import PACKAGED_CATALOGUE

    found: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for entry in shared_objects.load(PACKAGED_CATALOGUE):
        for site in entry.get("used_in") or []:
            name = str(site.get("file") or "")
            if name and name not in _NOT_WALKED:
                found.setdefault(name, []).append((entry, site))
    return found


def is_config_file(path: Path) -> bool:
    return path.name not in _NOT_WALKED and path.name in _sites()


def _segments(path: str) -> list[tuple[str, str]]:
    """``backup_restore.backups[].jobs[]`` -> ``[("backup_restore", ""), ("backups", "[]"), ("jobs", "[]")]``."""
    out = []
    for part in path.split(".") if path else []:
        mark = part[-2:] if part.endswith(("[]", "{}")) else ""
        out.append((part[: len(part) - len(mark)], mark))
    return out


def _places(document: Any, path: str) -> list[tuple[Any, Any, Any, str, bool]]:
    """Each record at ``path``: ``(container, key, record, label, one_of_many)``."""
    return [place[:5] for place in _owned_places(document, path)]


def _owned_places(document: Any, path: str) -> list[tuple[Any, Any, Any, str, bool, Any]]:
    """:func:`_places`, each with its owner: the nearest record of a list or a map it is part of - itself when it is
    one of many - as ``(container, key, record, label)``, or ``None`` when no list or map holds it. A block inside a
    backup entry (``space_check``) that breaks its model leaves that entry out, not its file."""
    places: list[tuple[Any, Any, Any, str, bool, Any]] = [(None, None, document, "", False, None)]
    for name, mark in _segments(path):
        following = []
        for _container, _key, record, label, _many, owner in places:
            if not isinstance(record, dict) or name not in record:
                continue
            child, at = record[name], f"{label}.{name}" if label else name
            if mark == "[]" and isinstance(child, list):
                following += [(child, index, item, f"{at}[{index}]", True, (child, index, item, f"{at}[{index}]"))
                              for index, item in enumerate(child)]
            elif mark == "{}" and isinstance(child, dict):
                following += [(child, key, item, f"{at}.{key}", True, (child, key, item, f"{at}.{key}"))
                              for key, item in child.items()]
            elif not mark:
                following.append((record, name, child, at, False, owner))
        places = following
    return places


def record_name(record: Any, label: str) -> str:
    """What a record of a list calls itself, for a reader: ``restores[0]`` is ``restore_id`` - its list's name made
    singular, then ``id``, ``name``, ``code`` and its first ``*_id``; ``""`` when it states none (a map's key is its
    name already)."""
    if not isinstance(record, dict) or not label.endswith("]"):
        return ""
    plural = label.rsplit(".", 1)[-1].split("[", 1)[0]
    single = plural[:-1] if plural.endswith("s") else plural
    for key in (f"{single}_id", "id", "name", "code", *(key for key in record if str(key).endswith("_id"))):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _named(item: dict) -> str:
    return f" ({item['name']})" if item.get("name") else ""


def _bare(value: Any) -> Any:
    """``value`` without the estate's ``_`` comment keys, at every depth."""
    if isinstance(value, dict):
        return {key: _bare(item) for key, item in value.items() if not str(key).startswith("_")}
    if isinstance(value, list):
        return [_bare(item) for item in value]
    return value


def _judged(entry: dict[str, Any], record: Any, parent: Any, where: str) -> list[dict[str, str]] | None:
    """The findings of one record against its entry's model; ``None`` when the entry does not apply to it."""
    from dbabrain.lib import model_rules

    name = str(entry["object"])
    if str(entry.get("kind")) != "field":
        if not isinstance(record, dict) or record.get(name) is None:
            # Absent or null: whether the record may leave it out is its own model's to say, not this block's.
            return None
        return model_rules.problems(name, _bare(record[name]), where=f"{where}.{name}")
    if not isinstance(record, dict):
        return model_rules.problems(name, record, where=where)
    if entry.get("whole_record"):
        return model_rules.problems(name, _bare(record), where=where)
    # A shared FIELD on a record of another schema (cleanup_retention on a backup job): only its own names are its.
    own = {str(field.get("field")) for field in entry.get("fields") or []}
    found = model_rules.problems(name, _bare({key: value for key, value in record.items() if key in own}),
                                 where=where)
    if isinstance(parent, dict) and any(parent.get(key) is not None for key in own):
        # The parent states it for all its children (a backup entry's cleanup_retention).
        found = [item for item in found if item["kind"] != "missing"]
    return found


def _walk(path: Path, document: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    """``(what a reader gets, the records left out, why the whole file cannot be read)``."""
    held = copy.deepcopy(document)
    left_out: list[dict[str, Any]] = []
    whole: list[str] = []
    sites = sorted(_sites().get(path.name, []), key=lambda pair: -len(_segments(str(pair[1].get("path") or ""))))
    for entry, site in sites:
        inherited = str(site.get("inherited_from") or "")
        parents = {label: record for _c, _k, record, label, _m in _places(held, inherited)} if inherited else {}
        drops: list[tuple[Any, Any]] = []
        for container, key, record, label, many, owner in _owned_places(held, str(site.get("path") or "")):
            if many and isinstance(container, dict) and not isinstance(record, dict):
                # A map's documenting key (`artifacts.note`): text, judged by the model of the map's owner.
                continue
            found = _judged(entry, record, parents.get(label.rsplit(".", 1)[0]) if parents else None,
                            f"{path.name}:{label or '(root)'}")
            if not found:
                continue
            fields = "; ".join(f"{item['field']}: {item['detail']}" for item in found)
            if owner is None:
                whole.append(f"{label or 'the file'} ({entry['object']}) - {fields}")
                continue
            container, key, record, label = owner
            if (id(container), key) in {(id(c), k) for c, k in drops}:
                continue
            drops.append((container, key))
            left_out.append({"file": path.name, "record": label, "name": record_name(record, label),
                             "object": str(entry["object"]),
                             "active": record.get("active") is not False if isinstance(record, dict) else True,
                             "findings": found})
        for container, key in sorted(drops, key=lambda pair: pair[1] if isinstance(pair[1], int) else -1,
                                     reverse=True):
            if isinstance(container, list):
                del container[key]
            else:
                container.pop(key, None)
    return held, left_out, whole


def _content_key(document: Any) -> str:
    """What a judgement is kept under: the document as read, the same whatever its keys' order or the file's clock."""
    text = json.dumps(document, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _checked(path: Path, document: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    try:
        name = str(path.resolve())
    except OSError:
        name = str(path)
    content = _content_key(document)
    kept = _JUDGED.get(name)
    if kept is None or kept[0] != content:
        held, left_out, whole = _walk(path, document)
        _JUDGED[name] = (content, (held, left_out) if not whole else ({}, [{"whole": whole}]))
        for item in left_out:
            print(f"config: {item['file']}:{item['record']}{_named(item)} is left out - it breaks {item['object']}: "
                  + "; ".join(f"{finding['field']}: {finding['detail']}" for finding in item["findings"]),
                  file=sys.stderr, flush=True)
    held, left_out = _JUDGED[name][1]
    if left_out and "whole" in left_out[0]:
        raise errors.InvalidConfig(f"{path.name} cannot be read: " + " | ".join(left_out[0]["whole"]))
    return copy.deepcopy(held), left_out


def held(path: Path, document: dict[str, Any]) -> dict[str, Any]:
    """``document`` as a reader gets it: every record that breaks its model left out (and said), or the file refused."""
    if not is_config_file(path):
        return document
    return _checked(path, document)[0]


def items_of(path: Path, list_path: str) -> tuple[list[tuple[int, Any]], list[tuple[int, Any, str]]] | None:
    """The records of the list at ``list_path`` (``backup_restore.backups``) in ``path``, for a loader that names what it
    leaves out in its own answer (the backup and restore loaders' ``refused``, said once per reason by a pass):
    ``(kept, left_out)`` - ``kept`` each ``(index in the file, record as a reader gets it)``, ``left_out`` each
    ``(index in the file, the record as written, why)``. ``None`` when the file states no such list."""
    from dbabrain.lib.json_io import load_json_file

    document = load_json_file(path, raw=True)
    written = document
    for part in list_path.split("."):
        written = written.get(part) if isinstance(written, dict) else None
    if not isinstance(written, list):
        return None
    if not is_config_file(path):
        return list(enumerate(written)), []
    held, left = _checked(path, document)
    read = held
    for part in list_path.split("."):
        read = read.get(part) if isinstance(read, dict) else None
    why = {int(item["record"][len(list_path) + 1:-1]): f"it breaks {item['object']}: " + "; ".join(
        f"{finding['field']}: {finding['detail']}" for finding in item["findings"])
        for item in left if item["record"].startswith(f"{list_path}[") and item["record"].endswith("]")
        and item["record"][len(list_path) + 1:-1].isdigit()}
    kept = [index for index in range(len(written)) if index not in why]
    return list(zip(kept, read or [])), [(index, written[index], reason) for index, reason in sorted(why.items())]


def refused(path: Path) -> dict[str, Any]:
    """What a reader of ``path`` would leave out, without leaving anything out: ``{ok, left_out, whole}``.

    ``ok`` is false when the file cannot be read at all or an active record would be left out - what ``control``
    refuses to ship."""
    from dbabrain.lib.json_io import load_json_file

    document = load_json_file(path, raw=True)
    if not is_config_file(path):
        return {"ok": True, "left_out": [], "whole": []}
    _held, left_out, whole = _walk(path, document)
    return {"ok": not whole and not any(item["active"] for item in left_out), "left_out": left_out, "whole": whole}
