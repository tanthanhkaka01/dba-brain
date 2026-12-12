"""Which right a login lacks, read off the error a metric got (G-13, 2.1).

100.197 was switched on and seven WARNINGs followed that were all rights its login lacked there - no user in
one database, no EXECUTE on ``xp_readerrorlog``, no SELECT in ``msdb``, no permission for Query Store - read one
by one off the alerts. A trial of every metric on the target before it is switched on (``metrics collect
--test-run``) gets the same errors with nothing stored and nothing alerted; this turns each into the right to
grant, so the trial ends with one list instead of seven alerts.

Only what the engine's own message says is named. An error that is not about rights is not a gap - a connection
refused, a timeout, a syntax error are other faults, and naming them rights would send the DBA to grant
something that changes nothing.
"""

from __future__ import annotations

import re

#: (pattern, how the right is said) - the engine's own words, newest first where two overlap.
_GAPS: tuple[tuple[re.Pattern[str], str], ...] = (
    # SQL Server
    (re.compile(r"The (\w+) permission was denied on the object '([^']+)', database '([^']+)'", re.I),
     "{0} on {2}.{1}"),
    (re.compile(r'The server principal "[^"]+" is not able to access the database "([^"]+)"', re.I),
     "a user in database {0}"),
    (re.compile(r"(VIEW (?:SERVER|DATABASE) (?:PERFORMANCE )?STATE) permission (?:was )?denied", re.I), "{0}"),
    (re.compile(r"Cannot open database \"([^\"]+)\" requested by the login", re.I), "a user in database {0}"),
    (re.compile(r"The user does not have permission to perform this action\. \(297\)", re.I),
     "a permission this statement needs (297 - VIEW SERVER STATE, or VIEW DATABASE STATE for Query Store)"),
    (re.compile(r"You do not have permission to run '([^']+)'", re.I), "EXECUTE on {0}"),
    # PostgreSQL
    (re.compile(r"permission denied for (table|relation|view|function|schema|sequence|database) \"?([\w.]+)\"?",
                re.I), "{0} {1}"),
    (re.compile(r"must be (?:a )?superuser or (?:a member|have privileges) of (?:the )?\"?(pg_\w+)\"?", re.I),
     "membership in {0}"),
    (re.compile(r"only superuser(?:s)? (?:and|or) [^.]*?(pg_\w+)", re.I), "membership in {0}"),
    # Oracle
    (re.compile(r"ORA-01031", re.I), "a privilege this view needs (ORA-01031 insufficient privileges)"),
    (re.compile(r"ORA-00942", re.I), "SELECT on a view the statement reads (ORA-00942: not granted, or not there)"),
    # MySQL
    (re.compile(r"Access denied; you need \(at least one of\) the ([\w ,]+?) privilege", re.I), "{0}"),
    (re.compile(r"(\w+) command denied to user '[^']*'@'[^']*' for table [`']?([\w.]+)", re.I), "{0} on {1}"),
)


def rights_gap(message: str) -> str:
    """The right the error says is missing, in the engine's terms; ``""`` when the error is not about rights."""
    text = str(message or "")
    for pattern, said in _GAPS:
        found = pattern.search(text)
        if found:
            return said.format(*found.groups())
    return ""


__all__ = ["rights_gap"]
