"""The assistant walks a new install through the same steps `init` prints (ORD 535 P04, P05, P11, P12).

A brand-new session (tanthanhkaka02, 2026-12-14) asked the assistant what to set up next and how to add PostgreSQL,
and followed what it said:

* P04 - on a node still on init's UTC it skipped the clock: "timezone UTC" read as a choice. It is said now as what
  init writes, with the step that sets it.
* P11 - its list after instance-add left out check-secret, the real collect and summary-latest: the guide it reads
  had only the record. The guide now lists the checks in order.
* P12 - its record put the login in `default_credential_name` with no password ("it will ask for the password"):
  a target with no login. The guide now says the login is `username` + `password`, and that nothing asks.
* P05 - it called read-file with `data/db_instances.json` four times and met "path must be absolute"; a relative
  path on this node is read from the tool root.

Run 2 (2026-12-15), skills and MCP not blocked:

* P08 - asked "what do I set up next?" it proposed `metrics collect --test-run`, a bare `dbabrain daemon`, and left
  out check-secret and summary-latest: the guide in its system prompt (`ai_assist_guide.md`) still listed the steps
  of 1.x. It now lists init's steps in init's order, and the daemon's `--once` first.
* P06 - its read-file on a Windows node, taken as Linux, is held in
  `tests/common/test_a_small_file_is_read_whole_and_proven_on_arrival.py`. (Its grep_files and store_query, which
  P06 also found, went with the assistant's own tools in 2.6.0.5.)
"""

from __future__ import annotations

from pathlib import Path

from dbabrain.telegram import ai_assist
from dbabrain.telegram import ai_tools

GUIDE = (Path(__file__).resolve().parents[2] / "dbabrain/common/agents_guide.md").read_text(encoding="utf-8")


def test_inits_utc_is_said_with_the_step_that_sets_the_clock():
    said = ai_assist._timezone_said("UTC")
    assert "what init writes" in said and "timezone --set" in said
    assert ai_assist._timezone_said("Asia/Ho_Chi_Minh") == "Asia/Ho_Chi_Minh"


def test_the_guide_lists_the_checks_after_instance_add_in_order():
    section = GUIDE[GUIDE.index("## 4. Add a database to monitor"):]
    order = ["instance-add @instance.json", "check-credentials", "check-secret '{}'", "metrics collect --dry-run",
             "metrics collect   ", "metrics summary-latest"]
    places = [section.index(step) for step in order]
    assert places == sorted(places), dict(zip(order, places))


def test_the_guide_says_the_login_is_username_and_password_and_nothing_asks():
    section = " ".join(GUIDE[GUIDE.index("## 4. Add a database to monitor"):GUIDE.index("Least privilege")].split())
    assert '"username"' in section and '"password"' in section
    assert "never asks for a password" in section and "default_credential_name" in section
    assert "is not guessed" in section and "major_version" in section


def test_a_relative_path_on_this_node_is_read_from_the_tool_root(tmp_path):
    data = tmp_path / "data"
    rooted = ai_tools._rooted({"path": "data/db_instances.json"}, data)
    assert rooted["path"].replace("\\", "/") == f"{tmp_path.as_posix()}/data/db_instances.json"
    # A server's or a host's path is that machine's, and an absolute one is left alone.
    assert ai_tools._rooted({"path": "logs/x.log", "server_id": "S"}, data) == {"path": "logs/x.log", "server_id": "S"}
    assert ai_tools._rooted({"folder": "/var/log"}, data) == {"folder": "/var/log"}
    assert ai_tools._rooted({"path": "C:/x/y.txt"}, data) == {"path": "C:/x/y.txt"}


ASSISTANT_GUIDE = ai_assist.GUIDE_PATH.read_text(encoding="utf-8")
#: init's steps after the passphrase, in the order `init` prints them; each as the assistant's guide writes it.
INIT_ORDER = ["key-request", "telegram ai-ask", "timezone --set", "instance-add --help", "instance-add @instance.json",
              "check-credentials", "check-secret '{}'", "metrics collect --dry-run", "metrics collect`",
              "metrics summary-latest", "daemon --config config.json --once", "daemon --config config.json` under"]


def test_the_assistants_setup_steps_are_inits_in_inits_order(tmp_path):
    from dbabrain.common import scaffold

    printed = scaffold.next_steps(tmp_path)
    in_init = ["key-request", "telegram ai-ask", "timezone --set", "instance-add --help", "instance-add @instance.json",
               "check-credentials", "check-secret '{}'", "metrics collect --dry-run", "metrics collect\n",
               "metrics summary-latest", "--once", "daemon --config config.json\n"]
    places = [printed.index(step) for step in in_init]
    assert places == sorted(places), dict(zip(in_init, places))

    setup = ASSISTANT_GUIDE[ASSISTANT_GUIDE.index("## A new install"):]
    places = [setup.index(step) for step in INIT_ORDER]
    assert places == sorted(places), dict(zip(INIT_ORDER, places))


def test_the_assistant_is_not_given_a_setup_step_init_does_not_print():
    setup = ASSISTANT_GUIDE[ASSISTANT_GUIDE.index("## A new install"):]
    assert "--test-run" not in setup.split("Propose no other")[1].split("1. ")[1]
    assert "Never the second before the first" in setup


def test_an_instance_add_example_carries_its_login_and_every_sql_server_version():
    """ORD 535 P09: its example for SQL Server had no username / password (it read the record's reference only) and
    its versions began at 13 - a 2008 server (10) had none."""
    step = ASSISTANT_GUIDE[ASSISTANT_GUIDE.index("5. The first database"):ASSISTANT_GUIDE.index("6. Check it")]
    assert '"username"' in step and '"password"' in step and "read-config-reference" in step
    assert "10 = 2008" in step and "17 = 2025" in step


def test_every_place_the_assistant_reads_a_version_from_has_the_whole_table():
    """ORD 535 P09, re-run (2026-12-15): its guide had 10-17, and the model still answered 13-17 - it also read
    AGENTS.md section 4 ("16=2022, 17=2025") and instance-add --help ("16 = 2022"). Every source says the same now;
    10 is 2008 and 2008 R2 both (1.245 is 10.50)."""
    from dbabrain.common import instance_admin

    section = " ".join(GUIDE[GUIDE.index("## 4. Add a database to monitor"):GUIDE.index("Least privilege")].split())
    help_text = " ".join(instance_admin.USAGE.split())
    for source in (section, help_text):
        assert "10 = 2008 / 2008 R2" in source and "13 = 2016" in source and "17 = 2025" in source


def test_the_assistant_names_the_guide_as_the_user_sees_it():
    """ORD 535 (2026-12-15): the assistant sent the user to `agents_guide.md`, the package's file; the user
    has AGENTS.md. Its guide names the package path once, as where it reads, and tells it to say AGENTS.md."""
    text = ASSISTANT_GUIDE

    assert "never `agents_guide.md`" in text
    assert text.count("agents_guide.md") == 2  # the path it reads, and the name it must not say
