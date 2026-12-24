"""The three time limits of a host session are fields of `cmd_access`, declared as the session reads them.

An instance's ``cmd_access`` says how its host is reached, and the session it opens has always read three limits from it:
how long the session may take to open, how long one command may run, and how long output is still read once a command has
ended. The reference named none of them. So the page that lists the fields did not have the one a slow link needs, and a
block that stated one was called a block with an unknown field.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.common import remote_exec as rx
from dbabrain.lib import model_rules, models

REFERENCE = Path(rx.__file__).parent / "catalogue" / "shared_config_objects.json"
HOST = {"method": "ssh", "host": "192.0.2.10", "username": "u"}
#: The field, the default the reference states, what the session takes, a value of the field, one outside it.
LIMITS = [("timeout_seconds", str(rx.DEFAULT_SESSION_TIMEOUT_SECONDS), 90, 0),
          ("command_timeout_seconds", "none - no limit", 3600, 0),
          ("output_after_exit_seconds", str(rx.DEFAULT_OUTPUT_AFTER_EXIT_SECONDS), 2.5, 601)]


@pytest.mark.parametrize("field, default, value, outside", LIMITS)
def test_a_limit_is_declared_as_the_session_reads_it(field, default, value, outside):
    [block] = [item for item in json.loads(REFERENCE.read_text(encoding="utf-8"))["shared_config_objects"]
               if item["object"] == "cmd_access"]
    [declared] = [item for item in block["fields"] if item["field"] == field]

    assert declared["default"] == default and declared["measured_against"] == "seconds"
    assert getattr(rx.RemoteAccess.from_json({**HOST, field: value}), field) == value
    model_rules.validated("cmd_access", {**HOST, field: value})
    with pytest.raises(Exception, match=field):
        model_rules.validated("cmd_access", {**HOST, field: outside})


def test_every_limit_the_session_has_is_one_of_them():
    limits = {name for name in rx.RemoteAccess.__dataclass_fields__ if name.endswith("_seconds")}

    assert limits == {field for field, *_rest in LIMITS}
    assert limits <= set(models.MODELS["cmd_access"].model_fields)
