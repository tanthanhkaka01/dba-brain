"""The statuses a metric result is stored with - one vocabulary for every collector and the store.

A metric result is ``OK``, ``LOGGING``, ``WARNING``, ``CRITICAL``, ``ERROR`` or ``NO_DATA``:

- ``OK`` - read, and nothing to say.
- ``LOGGING`` - read and kept for watching, never an alert.
- ``WARNING`` / ``CRITICAL`` - read, and a finding at that level.
- ``ERROR`` - the item could not be read (a database the login cannot open, a script's own error).
- ``NO_DATA`` - the collector answered nothing where an answer was due.

The same six are what a metric's ``connection_error_severity`` / ``execution_error_severity`` and a
target's ``severity_map`` may name. Until 2.1.0 the results were the exception: the OS scripts wrote
``WARN`` (4072 rows of 27 million in the live table on 2026-12-10, beside 66697 ``WARNING``) and the
script contract's ``UNKNOWN``, and the store kept whatever came, so every reader carried its own
aliases and a query for ``status = 'WARNING'`` missed a share of the warnings.

What a collector may still *print* is wider (:data:`ACCEPTED`): ``WARN`` is read as ``WARNING``,
and ``UNKNOWN`` - a script that caught its own failure (docs/04, the script output contract) - is
not a status at all but a failed collection, graded as the metric grades one
(``execution_error_severity``), the same as when the engine catches the failure itself.

Values and rules only: imported by the metrics app and the store, never run.
"""

from __future__ import annotations

#: The statuses stored in ``metric_results.status``, held there by a CHECK.
RESULT_STATUSES: tuple[str, ...] = ("OK", "LOGGING", "WARNING", "CRITICAL", "ERROR", "NO_DATA")

#: Another spelling of a stored status, read as that status.
ALIASES: dict[str, str] = {"WARN": "WARNING"}

#: What a collector script prints when it caught its own failure: a failed collection.
COLLECTION_FAILED = "UNKNOWN"

#: Everything a collector row may carry as its status.
ACCEPTED: frozenset[str] = frozenset(RESULT_STATUSES) | frozenset(ALIASES) | {COLLECTION_FAILED}


def normalize(value: object) -> str:
    """The stored spelling of a status: trimmed, upper case, an alias resolved (``WARN`` -> ``WARNING``).

    Anything else comes back as it is, upper-cased, for the caller to refuse or grade:
    ``UNKNOWN`` stays ``UNKNOWN``, since only the metric knows what its failed collection weighs.
    """
    status = str(value or "").strip().upper()
    return ALIASES.get(status, status)


def is_stored(value: object) -> bool:
    """Whether ``value`` is already one of :data:`RESULT_STATUSES`, spelled as stored."""
    return value in RESULT_STATUSES


def check_sql(column: str = "status") -> str:
    """The CHECK the store holds the column to: never NULL, one of :data:`RESULT_STATUSES`."""
    listed = ", ".join(f"'{status}'" for status in RESULT_STATUSES)
    return f"{column} IS NOT NULL AND {column} IN ({listed})"
