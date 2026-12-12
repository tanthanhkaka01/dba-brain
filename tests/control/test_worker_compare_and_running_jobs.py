"""`worker-config-compare` and worker-status's running jobs - two questions asked by hand every day.

Before a push the sessions pulled every data file into a scratch folder and ran `sha256sum` in the container
(the operator, 2026-12-07: *master and worker data/ must not differ*); before touching a backup they ran
`ps | grep` in the container. What is held here: a file is the same, the same in meaning, or named with the
records that differ, or on one side only; the running jobs leave out the container's services and the shell
wrappers, and keep the tools a backup starts.
"""

from __future__ import annotations

import json

from dbabrain.control import worker_data
from dbabrain.control.worker_status import running_jobs


def test_byte_equal_files_are_the_same() -> None:
    assert worker_data.compare_one("a.json", b'{"x": 1}', b'{"x": 1}')["state"] == worker_data.SAME


def test_files_equal_in_meaning_are_said_to_differ_only_in_formatting() -> None:
    assert worker_data.compare_one("a.json", b'{"x": 1}', b'{\n  "x": 1\n}\n')["state"] == worker_data.CONTENT_SAME


def test_a_difference_names_what_differs() -> None:
    master = json.dumps({"x": 1, "offset": 5}).encode()
    worker = json.dumps({"x": 1, "offset": 9}).encode()
    result = worker_data.compare_one("not_catalogued.json", master, worker)
    assert result["state"] == worker_data.DIFFERS and "offset" in result["detail"]


def test_a_file_on_one_side_only_is_named() -> None:
    assert worker_data.compare_one("a.json", b"{}", None)["state"] == worker_data.MASTER_ONLY
    assert worker_data.compare_one("a.json", None, b"{}")["state"] == worker_data.WORKER_ONLY


PS = """\
      1    4348 /sbin/docker-init -- /usr/local/bin/entrypoint.sh daemon
      7    4348 python -m dbabrain.jobs.daemon --config config.json --delay-seconds 2
     44    4345 /opt/venv/bin/python -m dbabrain.webhost.cli --config config.json serve --port 8080
     62    4344 /opt/venv/bin/python -m dbabrain.mcp.cli connect --wait-for-link
 154659      43 /bin/sh -c /opt/venv/bin/python -m dbabrain.backup_restore.cli workflow --config config.json
 154660      43 /opt/venv/bin/python -m dbabrain.backup_restore.cli workflow --config config.json
 155243      23 /opt/venv/bin/python -m dbabrain.common.cli run-sql -
 155300      20 smbclient //192.0.2.5/backup -c put
 155602      12 [sh] <defunct>
"""


def test_running_jobs_leave_out_the_services_and_the_shell_wrappers() -> None:
    jobs = running_jobs(PS)
    assert [seconds for seconds, _ in jobs] == [43, 23, 20]
    assert "backup_restore.cli workflow" in jobs[0][1]
    assert jobs[2][1].startswith("smbclient"), "the tools a backup starts are jobs too"


def test_nothing_running_is_an_empty_list() -> None:
    assert running_jobs(PS.splitlines()[1] + "\n") == []
