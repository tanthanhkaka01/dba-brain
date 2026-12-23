"""An instance's ``report_policy``: which of its metrics are kept out of the alerts.

``report_policy.disabled_metric_codes`` on a ``db_instances.json`` record is the one switch that keeps a machine's
metrics out of the warning / critical messages and the restart notice (the operator, 2026-12-21, ORD 552: *remove
the alerts field entirely, since it is not used, and let disabled_metric_codes take ``*``*). A list of codes names
those metrics; ``["*"]`` names every metric - a metric added to the catalogue later included, which a list of every
code today misses.

It is read once, here: the reports apply it (``reports.metrics_reports._report_disabled_metric_codes``) and the
reference judges it (``object_checked_by`` on ``db_instance.report_policy``, :func:`problems`), so both read one
meaning. The SLA does not read it (the operator, 2026-12-21): a machine kept out of the alerts is still graded.

Also here: :func:`retire_alerts`, ``upgrade-config``'s ``retired-alerts`` step - the instance field ``alerts`` this
switch replaced.

Pure: imports nothing from ``dbabrain`` but :mod:`dbabrain.lib.target_flags`.
"""

from __future__ import annotations

import re
from typing import Any

from dbabrain.lib import errors
from dbabrain.lib.target_flags import is_reports_enabled

#: The key of ``report_policy`` this module reads.
FIELD = "disabled_metric_codes"
#: The one element that names every metric.
ALL = "*"
#: The instance field ``disabled_metric_codes: ["*"]`` replaced (2026-12-21, ORD 552).
RETIRED_FIELD = "alerts"


class ReportPolicyError(errors.ConfigError):
    """A ``report_policy`` whose ``disabled_metric_codes`` cannot be read one way."""


def report_policy_codes(policy: Any) -> tuple[bool, frozenset[str]]:
    """``(every_metric, codes)`` from a record's ``report_policy``.

    ``["*"]`` is ``(True, frozenset())``; a list of codes is ``(False, {the codes, upper case})``; a policy that
    states no list - absent, null, no ``report_policy`` - is ``(False, frozenset())``. A list that mixes ``*`` with
    codes, or a value that is not a list of text, raises :class:`ReportPolicyError` naming it: it says two things at
    once, and which one was meant is the operator's to say, never guessed.
    """
    if policy is None:
        return False, frozenset()
    if not isinstance(policy, dict):
        raise ReportPolicyError(f"report_policy must be an object; got {type(policy).__name__}")
    found = problems(policy)
    if found:
        raise ReportPolicyError("; ".join(found))
    codes = policy.get(FIELD) or []
    texts = [str(code).strip() for code in codes if str(code).strip()]
    if texts == [ALL]:
        return True, frozenset()
    return False, frozenset(text.upper() for text in texts)


def problems(policy: Any) -> list[str]:
    """What is wrong with a ``report_policy``'s ``disabled_metric_codes``, for the reference's checker.

    Only that key is judged; the others are free-form, as the reference has always described them."""
    if not isinstance(policy, dict) or policy.get(FIELD) is None:
        return []
    codes = policy[FIELD]
    if not isinstance(codes, list):
        return [f"{FIELD} must be a list of metric codes, or [\"{ALL}\"]; got {type(codes).__name__}"]
    wrong = [code for code in codes if not isinstance(code, str)]
    if wrong:
        return [f"{FIELD} lists metric codes as text; got {wrong!r}"]
    if ALL in (code.strip() for code in codes) and len(codes) != 1:
        others = [code for code in codes if code.strip() != ALL]
        return [f"{FIELD}: \"{ALL}\" (every metric) must be the only element; it is listed with {others!r} - "
                f"state [\"{ALL}\"] alone, or the codes alone"]
    return []


def retire_alerts(document: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``db_instances.json``: each record's ``alerts`` taken out - ``(changes, conflicts)``, the document changed in place.

    ``alerts`` was the last flag of the ``active`` -> ``metrics`` -> ``reports`` -> ``alerts`` cascade, read only by
    a report built for one target, and defaulted to ``reports``. One that says what ``reports`` already says changes
    nothing when it goes, and is removed. One that says otherwise - alerts off on a machine still reported - did
    something, and what replaces it (``report_policy.disabled_metric_codes: ["*"]``, which also leaves the machine out
    of the hourly messages) is the operator's choice: it is a conflict, named, and the caller writes nothing.
    """
    records = document.get("db_instances") if isinstance(document, dict) else None
    if not isinstance(records, list):
        return [], []
    changes: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        if not isinstance(record, dict) or RETIRED_FIELD not in record:
            continue
        where = f"db_instances[{index}] {record.get('server_id') or ''}".strip()
        value = record[RETIRED_FIELD]
        said = value.get("enabled", None) if isinstance(value, dict) else value
        reports = is_reports_enabled(record)
        if said is not None and bool(said) != reports:
            conflicts.append({"where": where, "field": RETIRED_FIELD, "values": {RETIRED_FIELD: value},
                              "reason": f"alerts says {bool(said)} where reports says {reports}; the field is "
                                        f"retired - state report_policy.{FIELD}: [\"{ALL}\"] to keep the machine "
                                        f"out of the alerts, or remove alerts by hand"})
            continue
        del record[RETIRED_FIELD]
        changes.append({"where": where, "field": RETIRED_FIELD,
                        "value": f"removed (it said {value!r}, what reports already says): retired - "
                                 f"report_policy.{FIELD} is the one switch for a machine's alerts"})
    return changes, conflicts


_ALERTS_VALUE = r'(?:true|false|null|\{[^{}]*\})'
#: ``"alerts": ...,`` on its own line(s), followed by another key.
_ALERTS_LINE = re.compile(r'^[ \t]*"alerts"[ \t]*:[ \t]*' + _ALERTS_VALUE + r'[ \t]*,[ \t]*\r?\n', re.M)
#: ``,`` + ``"alerts": ...`` as the last key of its object: the comma before it goes with it.
_ALERTS_LAST = re.compile(r',[ \t]*\r?\n[ \t]*"alerts"[ \t]*:[ \t]*' + _ALERTS_VALUE + r'[ \t]*(?=\r?\n[ \t]*\})')


def without_alerts_lines(raw: str) -> str:
    """``raw`` without its ``"alerts": ...`` lines, the rest of the text exactly as written. The caller trusts it only
    when it parses to the document :func:`retire_alerts` left."""
    return _ALERTS_LAST.sub("", _ALERTS_LINE.sub("", raw))
