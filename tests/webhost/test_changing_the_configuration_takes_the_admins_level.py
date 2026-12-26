"""Changing the configuration in the console takes the level its file states, and the shipped file states the admin's.

Whatever changes a configuration file of the node is level 100 over the MCP. The console let level 50 do most of it:
switch a server's metrics off, take a backup entry out of its schedule, move a threshold. The level is one number,
``min_level_edit`` of ``webhost_config.json``, and the file is followed as it is written: nothing in the code raises it,
and nothing stands in for one that is missing. So this holds the shipped number to the
MCP's, and holds every file the console edits to that number - a file with a door of its own would show here. Reading
the configuration has a number of its own, or whoever may not change it could not look at it either.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlencode

import pytest

from dbabrain.db import config_sync
from dbabrain.db.config_store import DOCUMENT_COLLECTION, DOCUMENT_KEY, ConfigStore
from dbabrain.db.web_auth_store import WebAuthStore
from dbabrain.lib import errors, mcp_tools, paths, web_auth
from dbabrain.lib.json_io import load_json_file
from dbabrain.lib.mcp_rights import load_tool_levels, shipped_admin_level
from dbabrain.webhost import cli as webhost_cli
from dbabrain.webhost.app import Request, WebApp, WebSettings

REPO_ROOT = Path(__file__).resolve().parents[2]
SHIPPED = REPO_ROOT / "dbabrain" / "webhost" / "catalogue" / "webhost_config.json"
COPIES = [SHIPPED, REPO_ROOT / "data" / "webhost_config.example.json"]
CATALOGUE = json.loads((REPO_ROOT / "dbabrain" / "db" / "catalogue" / "config_catalog.json").read_text(encoding="utf-8"))
EDITABLE = sorted(source["file"] for source in CATALOGUE["config_sources"])
#: The tools of the MCP that change a configuration file of the node.
CHANGES_THE_CONFIGURATION = ("manage-instance", "manage-metric", "manage-credential", "manage-sql-task", "manage-app-command",
                             "manage-config", "manage-lab-database", "import-config")

LEVELS = ("min_level_view", "min_level_read_config", "min_level_edit", "min_level_run", "min_level_admin")

PASSWORD = "console-password-1"
SETTINGS = f"{DOCUMENT_COLLECTION}/{DOCUMENT_KEY}"
POLICY = {"policy_id": "P1", "display_name": "Up", "objective": 99.9}
BACKUPS = {"backup_restore": {"backups": [{"backup_id": "B1", "server_id": "SALES-01", "active": True}], "restores": []}}
FILES = {"sla_policies.json": {"sla_policies": [POLICY]}, "restore_config.json": BACKUPS,
         "capacity_policy.json": {"warn_percent": 80}}


def _settings(path: Path) -> WebSettings:
    return WebSettings.from_payload(json.loads(path.read_text(encoding="utf-8")))


@pytest.fixture()
def console(tmp_path, monkeypatch) -> WebApp:
    monkeypatch.setattr(web_auth, "PBKDF2_ITERATIONS", 1000)
    data, store = tmp_path / "data", tmp_path / "store.sqlite"
    data.mkdir()
    sources = [source for source in CATALOGUE["config_sources"] if source["file"] in FILES]
    for name, document in {**FILES, "config_catalog.json": {**CATALOGUE, "config_sources": sources}}.items():
        (data / name).write_text(json.dumps(document), encoding="utf-8")
    config_sync.sync(ConfigStore(store), data_dir=data, actor="test")
    return WebApp(auth_store=WebAuthStore(store), config_store=ConfigStore(store), data_dir=data, settings=_settings(SHIPPED))


def ask(console: WebApp, level: int, path: str, fields: dict[str, str] | None = None):
    """A page read, or a form posted, by an account at ``level`` that types its own password."""
    name = f"user-{level}"
    if console.auth.get_user(name) is None:
        console.auth.create_user(username=name, password=PASSWORD, level=level)
    token = console.auth.issue_session(web_user_id=int(console.auth.get_user(name)["web_user_id"]), session_days=1,
                                       client_ip="", user_agent="")["token"]
    headers = {"cookie": f"{console.settings.cookie_name}={token}"}
    if fields is None:
        return console.handle(Request(method="GET", path=f"{console.prefix}/{path}", headers=headers))
    form = {"csrf": str(console.auth.resolve_session(token)["csrf_token"]), "confirm_password": PASSWORD, **fields}
    return console.handle(Request(method="POST", path=f"{console.prefix}/{path}", body=urlencode(form).encode(),
                                  headers={**headers, "content-type": "application/x-www-form-urlencoded"}))


def test_every_tool_of_the_mcp_that_changes_the_configuration_is_the_admins():
    table = load_tool_levels(data_dir=REPO_ROOT / "no such folder")

    assert {(tool, value): table.level(tool, value) for tool in CHANGES_THE_CONFIGURATION for value in mcp_tools.TOOLS[tool].operations
            if table.level(tool, value) != shipped_admin_level()} == {}


@pytest.mark.parametrize("path", COPIES, ids=lambda path: path.name)
def test_the_shipped_console_states_the_levels_the_mcp_gives_the_same_acts(path):
    stated, table = json.loads(path.read_text(encoding="utf-8"))["web"], load_tool_levels(data_dir=REPO_ROOT / "no such folder")

    assert stated["min_level_edit"] == shipped_admin_level()
    assert stated["min_level_run"] >= max(table.level("run-backup", "start"), table.level("run-restore", "entry"))
    assert {name for name in stated if name.startswith("min_level_")} == set(LEVELS)


@pytest.mark.parametrize("name", LEVELS)
@pytest.mark.parametrize("stated", [(), (None,), ("50",), (True,)], ids=["left out", "null", "a text", "a flag"])
def test_a_level_the_file_does_not_state_is_refused_by_name_and_none_is_assumed(name, stated):
    web = {key: value for key, value in json.loads(SHIPPED.read_text(encoding="utf-8"))["web"].items() if key != name}
    web.update(dict.fromkeys([name], stated[0]) if stated else {})

    with pytest.raises(errors.InvalidConfig, match=f"web.{name} states no level .*, and none is assumed.*console-levels"):
        WebSettings.from_payload({"web": web})


def test_only_the_console_refuses_a_file_that_leaves_a_level_out(tmp_path, monkeypatch):
    """Others read the file for its address alone, and are not stopped by what is the console's to ask."""
    path = tmp_path / "webhost_config.json"
    path.write_text(json.dumps({"web": {"mount": "ops"}}), encoding="utf-8")
    monkeypatch.setattr(paths, "DEFAULT_DATA_DIR", tmp_path)

    assert load_json_file(path)["web"] == {"mount": "ops"}
    with pytest.raises(errors.InvalidConfig, match="web.min_level_view states no level"):
        webhost_cli._web_settings()


def test_a_console_without_its_file_does_not_start(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DEFAULT_DATA_DIR", tmp_path)

    with pytest.raises(errors.NotConfigured, match="webhost_config.json"):
        webhost_cli._web_settings()


@pytest.mark.parametrize("level", [1, 50])
def test_a_level_below_the_shipped_one_is_followed_as_it_is_written(console, level):
    """The file is the node's to state, a wrong number too: what runs is what somebody reads in it."""
    web = {**json.loads(SHIPPED.read_text(encoding="utf-8"))["web"], "min_level_read_config": 1, "min_level_edit": level}
    console.settings = WebSettings.from_payload({"web": web})

    assert console.settings.min_level_edit == level
    assert ask(console, level, "config/sla_policies.json/sla_policies/P1", {
        "payload": json.dumps({**POLICY, "objective": 95})}).status == 303


@pytest.mark.parametrize("file_name", EDITABLE)
def test_no_file_is_changed_below_the_level_the_console_states(console, file_name):
    below = console.settings.min_level_edit - 1

    for path in (f"{SETTINGS}", "any/new", "any/record", "any/record/delete"):
        refused = ask(console, below, f"config/{file_name}/{path}", {"payload": "{}"})
        assert refused.status == 403 and f"needs level {below + 1}".encode() in refused.body, path


@pytest.mark.parametrize("file_name, path, payload", [
    ("sla_policies.json", "sla_policies/P1", {**POLICY, "objective": 95}),
    ("sla_policies.json", "sla_policies/new", {**POLICY, "policy_id": "P2"}),
    ("sla_policies.json", "sla_policies/P1/delete", None),
    ("restore_config.json", SETTINGS, {"backup_restore": {
        "backups": [{**BACKUPS["backup_restore"]["backups"][0], "active": False}], "restores": []}}),
    ("capacity_policy.json", SETTINGS, {"warn_percent": 99}),
], ids=["an objective", "an objective added", "an objective retired", "a backup switched off", "a threshold"])
def test_a_change_is_refused_one_level_below_and_saved_at_the_level(console, file_name, path, payload):
    fields = {} if payload is None else {"payload": json.dumps(payload)}
    target, level = console.data_dir / file_name, console.settings.min_level_edit
    before = target.read_text(encoding="utf-8")

    assert ask(console, level - 1, f"config/{file_name}/{path}", fields).status == 403
    assert target.read_text(encoding="utf-8") == before
    assert ask(console, level, f"config/{file_name}/{path}", fields).status == 303
    assert target.read_text(encoding="utf-8") != before


def test_who_may_not_change_the_configuration_still_reads_it_and_is_offered_no_button(console):
    record = "config/sla_policies.json/sla_policies/P1"
    for level, offered in ((console.settings.min_level_read_config, False), (console.settings.min_level_edit, True)):
        shown, whole = ask(console, level, record), ask(console, level, "config/sla_policies.json")
        assert shown.status == whole.status == 200
        assert [mark in shown.body for mark in (b"Save</button>", b"Retire this record")] == [offered, offered]
        assert (b"Add a record" in whole.body) is offered
    assert ask(console, console.settings.min_level_read_config - 1, record).status == 403


def test_a_role_is_named_by_what_it_opens(console):
    table = console.role_table()

    assert [web_auth.role_name(level, table) for level in (1, 50, 90, 100)] == ["Viewer", "Editor", "Admin", "Owner"]
