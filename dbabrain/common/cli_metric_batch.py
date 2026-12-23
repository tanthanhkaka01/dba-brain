"""``metric-batch`` - plumbing only: :mod:`dbabrain.common.metric_batch` does the work."""

from __future__ import annotations

import sys
import time
from typing import Any

from dbabrain.lib import response, standing_form

USAGE = """\
Usage: python -m dbabrain.common.cli metric-batch -

Run one target's metric items, one after another, and answer for each. The request arrives on
stdin (-): it carries the target's resolved password and the secret refs it names. Reads no
config - the metrics app decides what is due, builds the items and grades the answers.

  {"target": {"target_id": "ACME-192-0-2-10-MSSQL", "db_type": "sqlserver",
              "host": "192.0.2.10", "port": 1433,
              "database": "",                    // "" = the engine's default (master)
              "service_name": "", "sqlserver_driver": "",
              "username": "monitor", "password": "...",
              "sql_access": {"method": "direct"},  // or the legacy bridge block
              "credential": {...}},              // the bridge builds its connect string from it
   "secrets": {"<ref>": "<value>"},              // only the refs this target names
   "items": [
     {"id": "INSTANCE_STATUS", "kind": "sql", "sql": "SELECT ...", "timeout_seconds": 5,
      "max_rows": 0, "per_database": false, "max_databases": 50},
     {"id": "OS_CPU", "kind": "script", "script": "...", "shell": "bash",
      "access": {"method": "ssh", "host": "...", ...}, "credential": {...},
      "env": {"NAME": "value"}, "timeout_seconds": 10},
     {"id": "DOCKER_STATE", "kind": "local", "path": "/app/.../docker_stats.sh",
      "env": {...}, "timeout_seconds": 10, "require_local_host": false, "host": ""}]}

  data: {"target_id", "items": [{"id", "kind", "started_at",
          "rows" | "databases"+"database_count"+"skipped" | "exit_code"+"stdout"+"stderr"+"duration_seconds",
          "truncated", "error": {"message", "failure_phase", "kind", "stdout", "stderr",
                                 "exit_code", "duration_seconds"}}]}

An item that fails answers with "error"; the batch still succeeds. Only a request that cannot be
read at all fails the command.

       python -m dbabrain.common.cli metric-batch - --standing

The same command, staying (2.7.0.34): one request a line on stdin, each answered with the same
response on one line of stdout, followed by a line about the process itself
({"standing": {"pid", "served", "retire", "detail"}} - its first line is one too, when it is
ready). It ends when stdin ends. A collect pass keeps a few of these and hands them its batches
one after another (dbabrain.transport.standing); by hand, the form above is the one to use.
"""

OPERATION = "metric-batch"


def run(argv: list[str], *, read_request: Any) -> int:
    operation = OPERATION
    if argv and argv[0] in {"-h", "--help"}:
        print(USAGE)
        return 0
    if not argv or argv[0] != "-":
        print(USAGE, file=sys.stderr)
        return response.emit(response.fail(
            operation, "the request must arrive on stdin (-): it carries a target's password and "
                       "secret values, which inline are visible on the command line"))
    if argv[1:2] == [standing_form.FLAG]:
        # Imported before the process says it is ready: its first request then costs what every
        # later one does, and a batch's deadline is not spent on this process's imports.
        from dbabrain.common import cli_standing, metric_batch  # noqa: F401
        from dbabrain.lib import models  # noqa: F401 - what holds every request and every answer

        return cli_standing.serve(operation, _answer)
    request, code = read_request("-", USAGE)
    if request is None:
        return code
    return response.emit(_answer(request))


def _answer(request: dict[str, Any]) -> dict[str, Any]:
    """One batch, run, as the response both forms of the command send - printed whole by the
    one-shot, on one line by the standing form."""
    from dbabrain.common import metric_batch
    from dbabrain.common.cli_docker_db import _stdout_is_stderr

    operation = OPERATION
    started = time.monotonic()
    try:
        # A driver, the bridge or a library that prints must not land inside the JSON answer.
        with _stdout_is_stderr():
            data = metric_batch.run(request)
    except ValueError as exc:
        return response.fail(operation, str(exc))
    except Exception as exc:  # noqa: BLE001 - the caller parses an answer; a traceback is none
        return response.fail(operation, f"{type(exc).__name__}: {exc}")
    failed = sum(1 for item in data["items"] if item.get("error"))
    return response.ok(
        operation, message=f"{data['target_id']}: {len(data['items'])} item(s), {failed} failed",
        data=data, metrics={"duration_ms": int((time.monotonic() - started) * 1000),
                            "items": len(data["items"]), "failed": failed})
