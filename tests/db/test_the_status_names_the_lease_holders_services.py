"""The scheduler status names the lease holder's services - from the node's own configuration.

A rolling deploy moves the scheduler lease to the upgraded node and then has to know one thing before it
replaces the other container: **does the new holder run what only the lease holder runs?** An estate's
link to dbabrain.dev (MCP) is such a service: the old holder's daemon stops it the moment it loses the
lease. Until each is open on the new holder, nobody serves it, and the old container is the one node
that could be handed the lease back.

Which commands those are is not a list in the code: it is every record of the node's
`app_commands.json` that the lease holder alone runs (`on_standby: false`) and that the daemon never
ends by a timeout (`timeout: 0`) - the same test the daemon's keeper uses to stop them at once. So a
service added to the configuration is waited for without a line of code, and none is named here.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from dbabrain.db import scheduler_commands

WINDOW = {name: None for name in ("from_year", "to_year", "from_month", "to_month", "from_day", "to_day",
                                  "from_hour", "to_hour", "from_minute", "to_minute")}


def _command(code, *, timeout, on_standby, active=True, node_role="worker"):
    return {"node_role": node_role, "sort_order": 1, "app_command_id": code, "app_code": code, "app_name": code,
            "display_name": code, "log_scope": "x", "working_dir": "tools/dbabrain", "command_text": "python -V",
            "active": active, "run_mode": "sync", "max_parallel": 1, "on_standby": on_standby,
            "beside_another_node": False, "note": "a test's command",
            "time_window": {**WINDOW, "repeat_interval": 0 if timeout == 0 else 60, "retry_interval": 60,
                            "timeout": timeout}}


def _data(tmp_path, commands):
    (tmp_path / "app_commands.json").write_text(json.dumps({"schema_version": 1, "app_commands": commands}),
                                                encoding="utf-8")
    return tmp_path


CONFIG = SimpleNamespace(node_role="worker")


def test_a_service_is_what_the_holder_alone_runs_with_no_timeout(tmp_path):
    data = _data(tmp_path, [
        _command("APP-MCP-CONNECT", timeout=0, on_standby=False),
        _command("APP-OWN-LISTENER", timeout=0, on_standby=False),
        _command("APP-WEBHOST", timeout=0, on_standby=True),         # every node runs it: not the holder's alone
        _command("APP-METRICS", timeout=600, on_standby=False),      # a job: it ends, and is waited for as a run
        _command("APP-OLD-POLLER", timeout=0, on_standby=False, active=False),
        _command("APP-MASTER-ONLY", timeout=0, on_standby=False, node_role="master"),
    ])
    open_runs = [{"node": "id-here", "code": "APP-MCP-CONNECT"}, {"node": "id-other", "code": "APP-OWN-LISTENER"}]

    services, error = scheduler_commands.lease_services(CONFIG, "id-here", open_runs, data_dir=data)

    assert error == ""
    assert services == [{"code": "APP-MCP-CONNECT", "open_here": True}, {"code": "APP-OWN-LISTENER", "open_here": False}], \
        "the other node's run of a service is not this node's"


def test_a_node_with_no_identity_runs_none_of_them(tmp_path):
    data = _data(tmp_path, [_command("APP-MCP-CONNECT", timeout=0, on_standby=False)])

    services, _error = scheduler_commands.lease_services(CONFIG, "", [{"node": "", "code": "APP-MCP-CONNECT"}],
                                                         data_dir=data)

    assert services == [{"code": "APP-MCP-CONNECT", "open_here": False}]


def test_a_configuration_with_no_service_has_none_to_wait_for(tmp_path):
    data = _data(tmp_path, [_command("APP-METRICS", timeout=600, on_standby=False)])

    assert scheduler_commands.lease_services(CONFIG, "id-here", [], data_dir=data) == ([], "")
    assert scheduler_commands.lease_services(CONFIG, "id-here", [], data_dir=tmp_path / "nowhere") == ([], "")


def test_a_file_that_cannot_be_read_is_said_and_the_status_still_answers(tmp_path):
    """A status report reads; it never refuses. But "no services" and "could not read them" are two
    answers - the deploy stops on the second."""
    (tmp_path / "app_commands.json").write_text("{ not json", encoding="utf-8")

    services, error = scheduler_commands.lease_services(CONFIG, "id-here", [], data_dir=tmp_path)

    assert services == [] and error


def test_the_commands_the_package_ships_have_no_service_of_the_lease_holder():
    """The one shipped command without a timeout is the console, and every node runs it. So a rolling
    deploy of an install that added nothing waits for no service - and one that added its link to
    dbabrain.dev waits for that, without a name in the code."""
    from pathlib import Path

    shipped = Path(scheduler_commands.__file__).resolve().parents[1] / "jobs" / "catalogue"

    assert scheduler_commands.lease_services(SimpleNamespace(node_role="master"), "id-here", [],
                                             data_dir=shipped) == ([], "")
