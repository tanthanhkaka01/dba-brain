"""`dbabrain init` is the first command anybody runs, and until 2026-08-22 it did not exist.

Measured on a real `pip install` into a clean virtualenv, from an empty directory: the toolkit
resolved its configuration to `site-packages` and told the reader to create a file there from an
example that does not ship. **Installable and unstartable** — which made the resolution order in
`dbabrain.lib.paths` correct and useless.

These tests pin the properties that make the scaffold worth having, and every one of them is
something a reader hits in the first five minutes:

- it produces a tree that **actually runs**, not one that merely parses;
- it starts on **SQLite**, because a first run has no PostgreSQL and asking someone to install a
  database to hold the results of monitoring a database is a poor first request;
- it **never overwrites**, because the files it writes are the ones you edit immediately after;
- every file it writes **says what to put in it**, because the supported way in today is an AI
  agent editing JSON, and an agent that has to guess a schema will guess wrong.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dbabrain.common import scaffold
from dbabrain.lib.paths import builtin_asset_root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    scaffold.initialise(tmp_path / "toolroot")
    return tmp_path / "toolroot"


def test_the_scaffold_is_a_tool_root_the_resolver_recognises(root: Path) -> None:
    """`config.json` and `data/` are the markers. Without one, standing here means nothing."""
    from dbabrain.lib.paths import looks_like_tool_root

    assert looks_like_tool_root(root)


def test_every_file_it_writes_is_valid_json(root: Path) -> None:
    """A scaffold that needs fixing before it parses is worse than no scaffold."""
    for path in sorted(root.rglob("*.json")):
        json.loads(path.read_text(encoding="utf-8"))


def test_the_store_starts_on_sqlite(root: Path) -> None:
    """The decision, not a convenience: a first run has nothing else installed."""
    store = json.loads((root / "data" / "store_config.json").read_text(encoding="utf-8"))

    assert store["backend"] == "sqlite"
    assert store["sqlite"]["connection_string"].startswith("sqlite:///")
    assert "runtime/" in store["sqlite"]["path"]


def test_the_postgresql_block_is_present_but_not_live(root: Path) -> None:
    """Moving later must be an edit, not a discovery of which fields exist."""
    store = json.loads((root / "data" / "store_config.json").read_text(encoding="utf-8"))

    assert store["backend"] != "postgresql"
    for field in ("host", "port", "database_name", "schema", "username", "password_ref"):
        assert field in store["postgresql"]
    assert "database" not in store["postgresql"], "the name before 0.22.0; upgrade-config moves it"


def test_the_inventory_starts_empty_and_explains_itself(root: Path) -> None:
    """The empty list is the point: nothing is monitored until somebody says what to monitor."""
    inventory = json.loads((root / "data" / "db_instances.json").read_text(encoding="utf-8"))

    assert inventory["db_instances"] == []
    notes = " ".join(inventory["notes"])
    for field in ("server_id", "db_type", "major_version", "default_credential_name"):
        assert field in notes, f"an agent cannot guess {field}; the file has to say"


def test_the_inventory_warns_that_service_name_is_not_a_database(root: Path) -> None:
    """The mistake that fails *every* SQL Server target at once, with error 4060.

    It is enforced in `metrics/executor.py` rather than left to configuration, and the file a
    person edits is where the warning has to be, because that is where the mistake is made.
    """
    notes = " ".join(json.loads(
        (root / "data" / "db_instances.json").read_text(encoding="utf-8"))["notes"])

    assert "label" in notes.lower() and "master" in notes


def test_the_starter_catalogue_names_queries_that_exist(root: Path) -> None:
    """A catalogue naming a missing file refuses to load, and the first run collects nothing.

    Checked against the *package*, because that is where the queries are once installed — this is
    the same class of error that shipped four invented filenames in `metric_definitions.example.json`
    and was found only when something finally loaded it.
    """
    catalogue = json.loads((root / "data" / "metric_definitions.json").read_text(encoding="utf-8"))
    metrics_root = builtin_asset_root("metrics")

    assert catalogue["metrics"], "a first run with no metrics collects nothing"
    for metric in catalogue["metrics"]:
        # A metric names its collector either per variant (a different query per engine or
        # platform) or once at the top (the docker metrics, where one script serves every
        # target). Both are valid, and a variant without `file` inherits the metric's.
        for variant in metric.get("variants", []):
            # Three valid shapes, and only the first has a file to check. A variant may name its
            # own collector (a different query per engine or platform); it may inherit the
            # metric's single `file` (the docker metrics, one script for every target); or it may
            # be `supported: false`, which is a deliberate record that this engine *cannot* answer
            # this metric, carrying the reason instead of a query. Treating the third as missing
            # would make the catalogue's own documentation look like a packaging bug.
            if variant.get("supported") is False:
                assert variant.get("unsupported_reason"), (
                    f"{metric['metric_code']}/{variant.get('name')} is marked unsupported without "
                    f"saying why, which leaves a reader nowhere to go"
                )
                continue
            named = variant.get("file") or metric.get("file")
            assert named, f"{metric['metric_code']} names no collector at all"
            assert (metrics_root / named).exists(), (
                f"{metric['metric_code']} names {named}, which the package does not ship"
            )


def test_the_starter_catalogue_loads_through_the_real_loader(root: Path) -> None:
    """Parsing is not loading. The loader validates fields the JSON alone cannot."""
    from dbabrain.metrics.definitions import load_metric_definitions

    definitions = load_metric_definitions(root / "data" / "metric_definitions.json")

    assert {d.metric_code for d in definitions} >= {"INSTANCE_STATUS", "BACKUP_AGE"}


def test_telegram_is_written_and_a_first_run_sends_nothing(root: Path) -> None:
    """Present so it can be found and edited; and nothing is sent by a first run.

    A toolkit that delivers somewhere on its first collection is one nobody can try safely. Until
    2026-09-11 that was held by shipping ``enabled: false``, and the operator reversed it: storing
    the token and turning alerts on were two steps, and a node that had done only the first answered
    commands and sent no alert, which read as broken. ``enabled`` now ships true, so the property is
    held where it actually lives — a first run has **no token and no chat to route to** — and this
    asserts that instead of the flag.
    """
    telegram = json.loads((root / "data" / "telegram_config.json").read_text(encoding="utf-8"))
    groups = json.loads((root / "data" / "telegram_groups.json").read_text(encoding="utf-8"))

    assert telegram["enabled"] is True
    assert not telegram.get("bot_token"), "a token in the scaffold would send on the first run"
    assert not telegram.get("level_chat_map"), "a chat in the scaffold would receive the first run"
    assert not [g for g in groups.get("telegram_groups", []) if g.get("notify_level")]
    # The ref is deliberately NOT pinned here. It used to be, and a value in *this* file wins over
    # `bot_telegram.json` — so a fresh node could not change its bot by editing the file its own
    # notes point at, and announced one bot while sending with another's token. What the scaffold
    # carries is the *name* of that file; `telegram use-bot` writes the ref into it.
    assert "telegram_bot_token_ref" not in telegram, (
        "a ref pinned here overrides bot_telegram.json, which is where use-bot writes it")
    assert telegram["bot_config_file"]
    assert telegram["bot_token_env"]


def test_the_agent_guide_is_written_beside_the_json_it_describes(root: Path) -> None:
    """A guide in a repository the agent never cloned is a guide it will not read."""
    guide = (root / "AGENTS.md").read_text(encoding="utf-8")

    assert "db_instances.json" in guide
    # `encrypt-secret` and `encrypt-secret-text` both dispatch to the same handler, so either name
    # works. The guide teaches the canonical one, and used to use both — one in the main flow and
    # the other in the Telegram section, which reads as two different commands to anyone who has
    # not seen the alias table.
    assert "encrypt-secret" in guide
    assert "--dry-run" in guide
    assert "sqlite" in guide.lower()


def test_a_second_init_keeps_what_you_edited(tmp_path: Path) -> None:
    """The files it writes are the ones you edit next, so a silent reset destroys the only work."""
    target = tmp_path / "toolroot"
    scaffold.initialise(target)
    edited = target / "data" / "db_instances.json"
    edited.write_text('{"db_instances": [{"server_id": "MINE"}]}', encoding="utf-8")

    result = scaffold.initialise(target)

    assert "MINE" in edited.read_text(encoding="utf-8")
    assert "data/db_instances.json" in result.skipped
    assert not result.written


def test_force_overwrites_when_asked(tmp_path: Path) -> None:
    target = tmp_path / "toolroot"
    scaffold.initialise(target)
    (target / "data" / "db_instances.json").write_text("{}", encoding="utf-8")

    scaffold.initialise(target, force=True)

    assert json.loads(
        (target / "data" / "db_instances.json").read_text(encoding="utf-8"))["db_instances"] == []


def test_the_directories_a_run_needs_exist(root: Path) -> None:
    """A run that has to create its own log directory fails differently on every platform."""
    for name in ("data", "logs", "runtime", "secrets"):
        assert (root / name).is_dir()


def test_the_secret_source_says_it_is_not_what_the_toolkit_reads(root: Path) -> None:
    """The commonest confusion in the whole setup, and it is silent when wrong."""
    secrets = json.loads((root / "secrets" / "secret_text.json").read_text(encoding="utf-8"))

    # Flat {ref: secret}, with commentary under an underscore key. The first version wrapped the
    # values in a "secrets" object, and encryption produced two secrets named `notes` and
    # `secrets` — after which collection reported "Password ref not found", pointing at the
    # inventory rather than at the file that was wrong.
    assert set(secrets) == {"_notes"}, "anything but _notes here becomes a secret when encrypted"

    notes = " ".join(secrets["_notes"])
    assert "encrypt-secret" in notes
    assert "never" in notes.lower() and "commit" in notes.lower()


def test_the_scaffolded_secret_file_encrypts_to_nothing(root: Path, tmp_path: Path) -> None:
    """An empty scaffold has no secrets, and the commentary must not become one."""
    from dbabrain.lib.secret_text import encrypt_secret_text_file

    count = encrypt_secret_text_file(
        root / "secrets" / "secret_text.json", tmp_path / "out.json", "passphrase")

    assert count == 0


def test_the_next_steps_name_real_commands(root: Path) -> None:
    """Printed to be followed literally, by a person or by an agent reading stdout."""
    steps = scaffold.next_steps(root)

    # `encrypt-secret-text` was a `control` command, and `control` is not in the thin
    # distribution — so the documented first run named a command the release does not have. Found
    # by following the steps against a real SQL Server.
    for command in ("dbabrain common instance-add", "dbabrain metrics collect --dry-run", "timezone --set"):
        assert command in steps
    assert "dbabrain db encrypt-secret-text" not in steps
    # 1.5.0 (1.453): the steps taught the hand edit and `encrypt-secret`, which replaces the whole store -
    # the AGENTS.md written beside them says never after `secret-set`. One path, the registrar's.
    assert "encrypt-secret" not in steps
    assert "secrets/secret_text.json" not in steps
    # Every command line names a word `dbabrain` answers, the way a reader types it.
    from dbabrain import cli as top

    words = set(top.APPS) | set(top.ALIASES)
    for line in steps.splitlines():
        line = line.strip()
        if line.startswith("dbabrain "):
            assert line.split()[1] in words, line


def test_the_logins_file_says_where_a_password_really_goes(root: Path) -> None:
    """ORD 535 P10 (2026-12-15): users.json said a password lives in secrets/secret_text.json and named a command
    that is not one (`encrypt-secret-text`); `instance-add` writes it to the encrypted store only."""
    notes = " ".join(json.loads((root / "data" / "users.json").read_text(encoding="utf-8"))["notes"])
    assert "encrypt-secret-text" not in notes and "lives in secrets/secret_text.json" not in notes
    assert "instance-add" in notes and "encrypted_secret_text.json" in notes
