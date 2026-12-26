"""What a tool answers on the node's own machine carries no key of that node, and a call that ran is sent as one.

The check of 2026-12-24 (ORD 572, DBB-03): one ``run-cmd`` that lists the environment put the node's passphrase into the
conversation, and with a copy of the encrypted store it opens every password the node holds. ``read-file`` asked only
whether a file holds a value of the store, so a note with the passphrase alone in it was read out.
"""

import base64
import json
from pathlib import Path

import pytest
from conftest import run_locally_as_an_admin, whole

from dbabrain.lib import mcp_calls, shared_objects
from dbabrain.lib import mcp_tools as M
from dbabrain.mcp import server as S

REPO = Path(__file__).resolve().parents[2]
PASSPHRASE = "made-up Pass&phrase #41"


@pytest.fixture
def node(tmp_path, monkeypatch):
    (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {"server_id": "LAB-ON", "ip": "10.0.0.6", "port": 1433, "db_type": "sqlserver",
                              "platform": "linux", "instance_name": "MSSQLSERVER",
                              "default_credential_name": "lab_dba", "active": True})]}), encoding="utf-8")
    catalogue = json.loads((REPO / "dbabrain/common/catalogue/emergency_operations.json").read_text(encoding="utf-8"))
    made = S.Node(data_dir=tmp_path, config_path=None, settings=M.parse_mcp_tools(dict(M.DEFAULTS)),
                  reference=shared_objects.load(REPO / "data"), operations=M.operation_commands(catalogue))
    made._secrets = {"DBA_REF": "a-stored-password"}
    run_locally_as_an_admin(made)
    monkeypatch.setattr(S, "_log", lambda node, **row: None)
    return made


def test_the_passphrase_this_process_holds_is_taken_out_of_every_answer(node, monkeypatch):
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", PASSPHRASE)

    text = node.redactor().json_text({"stdout": f"the key is {PASSPHRASE}, or {base64.b64encode(PASSPHRASE.encode()).decode()}"})

    assert json.loads(text)["stdout"].startswith("the key is ***, or ***")


def test_a_process_with_no_passphrase_still_masks_the_variable_that_holds_it(node, monkeypatch):
    """A worker: the daemon's broker holds it, the MCP server does not."""
    monkeypatch.delenv("DBABRAIN_SECRET_KEY", raising=False)

    text = node.redactor().json_text({"stdout": "PATH=/usr/bin\nDBABRAIN_SECRET_KEY=not-a-key-at-all\nLANG=C\n"})

    assert json.loads(text) == {"stdout": "PATH=/usr/bin\nDBABRAIN_SECRET_KEY=***\nLANG=C\n"}


def test_what_is_sent_after_a_password_was_taken_out_is_the_answer_it_was(node):
    """``_sent`` is the one door out: an answer it broke was sent to the client as an error."""
    sent = S._sent(node, {"success": True, "data": {"stdout": "DB_PASSWORD=abc\nNEXT=1", "exit_code": 0}})

    assert json.loads(sent) == {"success": True, "data": {"stdout": "DB_PASSWORD=***\nNEXT=1", "exit_code": 0}}


@pytest.mark.parametrize("written", [PASSPHRASE, base64.b64encode(PASSPHRASE.encode()).decode()],
                         ids=["as typed", "as the base64 a command line takes"])
def test_a_file_that_holds_the_passphrase_is_not_read(monkeypatch, written):
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", PASSPHRASE)
    answer = {"data": {"base64": base64.b64encode(f"start the node with {written} today".encode()).decode()}}

    assert mcp_calls.answers_a_secret(answer, {})


def test_a_file_without_it_is_read_and_so_is_every_file_where_no_passphrase_is_held(monkeypatch):
    answer = {"data": {"base64": base64.b64encode(b"start the node today").decode()}}
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", PASSPHRASE)
    assert not mcp_calls.answers_a_secret(answer, {})

    monkeypatch.delenv("DBABRAIN_SECRET_KEY")
    assert not mcp_calls.answers_a_secret(answer, {})
