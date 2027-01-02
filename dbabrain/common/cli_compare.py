"""``compare-databases`` - plumbing only (2.1).

:mod:`dbabrain.common.database_compare` does the work; this reads the request, runs it and answers in the
envelope of :mod:`dbabrain.lib.response`.
"""

from __future__ import annotations

import sys
from typing import Callable

from dbabrain.lib import response

USAGE = (
    "usage: python -m dbabrain.common.cli compare-databases '<json>'|@<file>|-\n\n"
    "Two databases side by side, read only: rows per table and the tables only one side has - an\n"
    "incident restore's copy against the live database. One instance (two databases of it) or two;\n"
    "SQL Server, PostgreSQL, MySQL, Oracle (one engine on both sides).\n\n"
    '  {"source": {"connection": {...}, "target": "ACME-192-0-2-10", "database_name": "SALES"},\n'
    '   "destination": {"database_name": "SALES_restored"},   // no connection: the source\'s instance\n'
    '   "tables": ["dbo.Order*"],                              // globs on schema.table or table\n'
    '   "exact": false,                                         // true: COUNT(*) per table, both sides\n'
    '   "run_source_code": false,                               // true: count also a table whose count runs its owner\'s code\n'
    '   "timeout_seconds": 300}\n\n'
    "Each side's connection is the login, complete - an app fills it from a server_id (target).\n"
    "Without exact the rows are the engine's catalog: SQL Server's sys.partitions (current), the\n"
    "others' statistics (estimates) - rows_from in the answer says which.\n"
)
COMMANDS = ("compare-databases",)


def run(command: str, argv: list[str], *, read_request: Callable[[str, str], tuple[dict | None, int]]) -> int:
    if not argv or argv[0] in {"-h", "--help"}:
        print(USAGE, file=sys.stderr)
        return 0 if argv else 2
    if len(argv) != 1:
        return response.emit(response.fail(command, f"{command} takes one JSON payload; got {len(argv)} arguments."))
    request, code = read_request(argv[0], USAGE)
    if request is None:
        return code
    from dbabrain.common import database_compare

    try:
        data = database_compare.compare_databases(request)
    except database_compare.CompareError as exc:
        return response.emit(response.fail(command, str(exc)))
    except Exception as exc:  # noqa: BLE001 - an answer, never a traceback (rules R15)
        return response.emit(response.fail(command, f"{type(exc).__name__}: {exc}"))
    message = (f"{data['source']['target']}.{data['source']['database']} vs "
               f"{data['destination']['target']}.{data['destination']['database']}: {len(data['tables'])} table(s) on "
               f"both, {data['differing_count']} differing; {len(data['only_in_source'])} only in the source, "
               f"{len(data['only_in_destination'])} only in the destination ({data['rows_from']})."
               + (f" {len(data['not_counted'])} not counted, each would run code of its owner: "
                  f"{', '.join(item['side'] + ' ' + item['table'] for item in data['not_counted'][:5])}." if data["not_counted"] else ""))
    return response.emit(response.ok(command, message=message, data=data))
