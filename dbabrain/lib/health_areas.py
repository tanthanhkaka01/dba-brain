"""Which metric answers which health area of a server's page: ``reports_config.json`` ``health_areas``.

It was a table in ``reports/server_health.py``: a disk logging bad blocks sat under *Disk latency*, and moving it to
the disk's own tile was a code change (*move the table of which metric belongs to which card out of the code into
reports_config.json*; *later I add, change or remove a card with no code, and the report draws it*). What an area is
called and says is ``page_texts.areas`` in the same file; nothing in the code knows an area by its key, so a card added,
changed or removed here is the page's at its next build.

An area is ``{"key", "selectors", ...}``, the list in the order the page draws it:

* ``selectors`` - the **items** that answer the area's question, not only metric codes. Whole-code membership plus "take
  the largest number" once drew ``53083 KB/s`` of read throughput as Disk space and SQL Server's memory share as CPU.
  Their order is which reading the tile shows when several are equally bad, or none is.
* ``report_judged`` - the page grades some metric of it by its value (``page_rules.judged_metrics``, one with a ``warning``): the
  tile says so while that metric is the one it shows, and of no other - its collector graded that.
* ``engines`` / ``not_engines`` - whose question it is; any other server has no such tile. ``host`` is a server with no
  database: it was asked about blocking, jobs and replicas, and answered *no such metric* seven times.
* ``empty_is_ok`` - its collectors return a row only when something is wrong, so a clean run with no row is OK.
* ``only_when_collected`` - one engine's own question: no tile on a server that has none of its metrics.
* ``lowest_is_worst`` - the metric counts what is left, so among equals the smallest value is shown.
* ``figures`` - the line of figures under the value: ``cpu`` (cores online of total, and the engine's own CPU counters
  where the host's are not read), ``memory`` and ``volumes`` (used of total, free), ``window`` (the last interval and the
  day beside the graded hour). None: the value alone.
* ``policy`` - ``backup``: decided by the per-database backup policy, with no selector.
* ``why`` - the reason for what is in it, for whoever edits it.

A selector is ``{"code", ...}``, narrowed by ``items`` / ``item_suffix`` / ``item_contains`` / ``exclude``, by ``units``
(``percent``, so a rate never stands in for a percentage) and by ``engines`` / ``not_engines``, as an area is. ``only_not_ok`` is
evidence: it joins while it is not OK and is never the area's value or its gap. ``show_message`` prints the collector's
whole finding on the tile - for a row whose number says little without it (500 events).
"""

from __future__ import annotations

from typing import Any

__all__ = ["HEALTH_AREAS", "area_codes", "state_health_areas", "stated_health_areas"]

#: The key of ``reports_config.json`` that holds the table.
HEALTH_AREAS = "health_areas"

_TEXT, _TEXTS, _FLAG = "a text", "a list of texts", "true or false"
_AREA_FIELDS = {"key": _TEXT, "why": _TEXT, "policy": _TEXT, "figures": _TEXT, "report_judged": _FLAG, "empty_is_ok": _FLAG,
                "only_when_collected": _FLAG, "lowest_is_worst": _FLAG, "engines": _TEXTS, "not_engines": _TEXTS}
_SELECTOR_FIELDS = {"code": _TEXT, "items": _TEXTS, "item_suffix": _TEXTS, "item_contains": _TEXT, "exclude": _TEXTS,
                    "units": _TEXT, "engines": _TEXTS, "not_engines": _TEXTS, "only_not_ok": _FLAG,
                    "show_message": _FLAG}
#: What a field that names one of a few words may say.
_WORDS = {"policy": ("backup",), "figures": ("cpu", "memory", "volumes", "window"), "units": ("percent",)}


def _is(kind: str, value: Any) -> bool:
    if kind == _FLAG:
        return isinstance(value, bool)
    if kind == _TEXTS:
        return isinstance(value, list) and bool(value) and all(isinstance(item, str) and item.strip() for item in value)
    return isinstance(value, str) and bool(value.strip())


def _hold(record: Any, fields: dict[str, str], required: str, where: str) -> None:
    if not isinstance(record, dict):
        raise ValueError(f"{where} is not an object")
    if required not in record:
        raise ValueError(f"{where} states no {required}")
    for name, value in record.items():
        if name not in fields:
            raise ValueError(f"{where}.{name} is not a field of it (known: {', '.join(sorted(fields))})")
        if not _is(fields[name], value):
            raise ValueError(f"{where}.{name} must be {fields[name]}")
        if name in _WORDS and value not in _WORDS[name]:
            raise ValueError(f"{where}.{name} must be one of: {', '.join(_WORDS[name])}")


def stated_health_areas(document: Any) -> list[dict[str, Any]]:
    """The areas ``reports_config.json`` states, held to their fields. Raises ``ValueError`` naming what is wrong: a
    misspelt field would otherwise leave a metric out of its tile, and the page would not say so."""
    areas = document.get(HEALTH_AREAS) if isinstance(document, dict) else None
    if areas is None:
        raise ValueError(f"reports_config.json states no {HEALTH_AREAS}: run `dbabrain common upgrade-config` "
                         "(step report-texts), which writes the shipped ones")
    if not isinstance(areas, list) or not areas:
        raise ValueError(f"reports_config.json {HEALTH_AREAS} must be a list with at least one area")
    seen: set[str] = set()
    for index, area in enumerate(areas):
        where = f"reports_config.json {HEALTH_AREAS}[{index}]"
        _hold({k: v for k, v in area.items() if k != "selectors"} if isinstance(area, dict) else area,
              _AREA_FIELDS, "key", where)
        if area["key"] in seen:
            raise ValueError(f"{where}: the area {area['key']} is stated twice")
        seen.add(area["key"])
        selectors = area.get("selectors")
        if not isinstance(selectors, list):
            raise ValueError(f"{where}.selectors must be a list")
        if bool(selectors) == bool(area.get("policy")):
            raise ValueError(f"{where} ({area['key']}) must state either selectors or a policy")
        for number, selector in enumerate(selectors):
            _hold(selector, _SELECTOR_FIELDS, "code", f"{where}.selectors[{number}]")
    return areas


def area_codes(areas: list[dict[str, Any]]) -> dict[str, list[str]]:
    """``{area key: the metric codes it is about}``. An ``only_not_ok`` selector's metric is evidence an area takes in,
    not one it owns: a hardware or service signal of the same metric is no disk's, and its advice is its own."""
    return {area["key"]: sorted({selector["code"] for selector in area["selectors"] if not selector.get("only_not_ok")})
            for area in areas}


def state_health_areas(document: dict[str, Any], shipped: dict[str, Any]) -> list[dict[str, str]]:
    """Write the shipped table into a ``reports_config.json`` that states none; one it states is the node's, whole.
    What ``upgrade-config`` (``report-texts``) runs. Returns the change made, as the step reports it."""
    if not isinstance(document, dict) or HEALTH_AREAS in document or not (shipped or {}).get(HEALTH_AREAS):
        return []
    document[HEALTH_AREAS] = shipped[HEALTH_AREAS]
    return [{"where": HEALTH_AREAS, "field": "(the table)",
             "value": f"the shipped table: {len(shipped[HEALTH_AREAS])} areas"}]
