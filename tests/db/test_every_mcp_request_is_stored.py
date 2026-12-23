"""Every MCP request is stored whole, with its user, before it is decided - and kept (UC-441, 2.3.0.1).

The operator, 2026-12-17: *each time dbabrain receives an MCP request it must store the whole request: the user
calling, the moment, from which app, which client ...; after it runs, store its result too; each request with a
primary key entirely its own, a foreign key to the users table*. A request that cannot be recorded does not run, so
the store's write is the gate, not a log line: it either holds the row or raises, and the caller refuses the call.
A frame whose email belongs to no user has no user to point at, so it is kept apart rather than with an empty user.
"""

from __future__ import annotations

import sqlite3

import pytest

from dbabrain.db import backend
from dbabrain.db import mcp_requests as M
from dbabrain.db.read_only_query import store_query
from dbabrain.db.store import SCHEMA_OWNER, SCHEMA_ROW, DbaBrainStore
from dbabrain.db.store_base import SCHEMA_VERSION
from dbabrain.db.store_schema import MCP_TABLES, RELAY_REQUEST_COLUMNS, RELAY_REQUEST_INDEXES, mcp_schema_sql
from dbabrain.lib import mcp_tools

ADMIN = 100
DAY = "2026-12-17T08:00:00Z"
OWNER = "owner@example.com"


def _user(user_id, level=50, **extra):
    return {"user_id": user_id, "level": level, "roles": [], "grants": [], "allowed_apps": ["claude.ai"],
            "tunnel_key_seconds": None, "active": True, "added_by": "owner", "note": f"{user_id} for a test", **extra}


@pytest.fixture
def store(tmp_path):
    store = DbaBrainStore(tmp_path / "store.sqlite")
    store.initialize()
    for user, account in ((_user("owner", ADMIN), OWNER), (_user("lan"), "lan@example.com")):
        M.user_upsert(store, user, by="test")
        M.tie_account(store, user["user_id"], account, by="test", now="2026-12-15T00:00:00Z")
    assert M.key_seen(store, user_id="lan", account="lan@example.com", key_id="key-lan", oauth_client_id="claude.ai",
                      issued_at="2026-12-16T00:00:00Z", expires_at="2026-12-30T00:00:00Z",
                      lifetime_seconds=1209600, clock_slack_seconds=300, now=DAY) == M.KEY_OK
    return store


def _received(store, **overrides):
    fields = dict(user_id="lan", account="Lan@Example.com", via="relay", security_level="account",
                  tool_sent="run-select", tool="run-select", operation="run-select", command="run-sql",
                  server_ids=["SQL-1"], request_json={"server_id": "SQL-1", "sql_text": "SELECT 1"},
                  received_at=DAY, pass_issued_at="2026-12-17T07:59:59Z", frame_id="frame-1",
                  oauth_client_id="claude.ai", oauth_client_name="Claude", client_ip="203.0.113.9",
                  client_country="VN", client_user_agent="claude-ai/1.0", key_id="key-lan", host_name="node-a")
    fields.update(overrides)
    return M.request_received(store, **fields)


def _row(store, request_id):
    with store.connect() as conn:
        return dict(conn.execute("SELECT * FROM mcp_requests WHERE request_id = ?", (request_id,)).fetchone())


def _count(store, table):
    with store.connect() as conn:
        return conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]


# --------------------------------------------------------------------------- #
# UC-441-TC01 .. TC07
# --------------------------------------------------------------------------- #
def test_an_allowed_call_is_stored_with_its_result(store):
    request_id = _received(store)
    row = _row(store, request_id)
    assert (row["status"], row["verdict"], row["started_at"]) == ("received", M.PENDING, None), \
        "the row is there before anything is decided"
    M.request_verdict(store, request_id, verdict=M.ALLOWED)
    M.request_running(store, request_id, now="2026-12-17T08:00:01Z")
    M.request_finished(store, request_id, status="done", result_json={"rows": [[1]]}, job_run_id=42,
                       now="2026-12-17T08:00:03.250Z")
    row = _row(store, request_id)
    assert len(request_id) == 36 and row["user_id"] == "lan" and row["account"] == "Lan@Example.com"
    assert row["binding_id"] == M.live_binding(store, "lan")["binding_id"]
    assert (row["oauth_client_name"], row["client_ip"], row["client_country"], row["client_user_agent"]) == (
        "Claude", "203.0.113.9", "VN", "claude-ai/1.0")
    assert (row["tool"], row["command"], row["server_ids"], row["key_id"]) == (
        "run-select", "run-sql", '["SQL-1"]', "key-lan")
    assert row["request_json"] == '{"server_id": "SQL-1", "sql_text": "SELECT 1"}'
    assert (row["status"], row["verdict"], row["result_json"], row["result_chars"]) == (
        "done", "allowed", '{"rows": [[1]]}', len('{"rows": [[1]]}'))
    assert (row["duration_ms"], row["job_run_id"]) == (2250, 42)
    assert row["received_at"].startswith("2026-12-17T08:00:00") and row["finished_at"].startswith("2026-12-17T08:00:03")


def test_a_refused_call_is_stored_with_why(store):
    request_id = _received(store, tool_sent="run-cmd", tool="run-cmd", command="run-cmd")
    M.request_verdict(store, request_id, verdict="refused_level", detail="lan's level 50 is below run-cmd's 80")
    row = _row(store, request_id)
    assert (row["status"], row["verdict"], row["verdict_detail"]) == (
        "refused", "refused_level", "lan's level 50 is below run-cmd's 80")
    assert (row["started_at"], row["finished_at"], row["result_json"]) == (None, None, None)
    with pytest.raises(M.McpRequestNotStored):
        M.request_running(store, request_id)
    with pytest.raises(M.McpRequestNotStored):
        M.request_verdict(store, request_id, verdict=M.ALLOWED)


def test_an_unknown_account_is_recorded_apart_and_every_request_has_its_user(store):
    frame_key = M.unknown_account_frame(store, account="stranger@example.com", request_json={"server_id": "X"},
                                        verdict="refused_unknown_account", frame_id="frame-9", received_at=DAY,
                                        oauth_client_id="claude.ai", client_ip="198.51.100.1", host_name="node-a")
    assert len(frame_key) == 36
    assert _count(store, "mcp_unknown_account_frames") == 1 and _count(store, "mcp_requests") == 0
    with pytest.raises(M.McpRequestNotStored):
        _received(store, user_id="stranger", account="stranger@example.com")
    binding = M.live_binding(store, "lan")["binding_id"]
    with store.connect() as conn:
        for user_id in (None, "nobody"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO mcp_requests (request_id, user_id, account, binding_id, host_name, "
                             "received_at, via, security_level, key_id, tool_sent, server_ids, request_json, verdict, "
                             "status) VALUES (?, ?, 'a', ?, 'h', ?, 'relay', 'account', 'key-lan', 't', '[]', '{}', "
                             "'pending', 'received')", (f"r-{user_id}", user_id, binding, DAY))
    assert _count(store, "mcp_requests") == 0


def test_every_request_has_its_own_key(store):
    first = _received(store, frame_id="frame-7")
    second = _received(store, frame_id="frame-7")
    assert first != second
    with store.connect() as conn:
        rows = conn.execute("SELECT request_id FROM mcp_requests WHERE frame_id = 'frame-7'").fetchall()
    assert len(rows) == 2, "a frame seen twice is kept twice, so the replay can be seen"


class _StoreThatCannotWrite:
    def initialize(self):
        pass

    def connect(self):
        raise sqlite3.OperationalError("database or disk is full")


def test_a_request_that_cannot_be_stored_does_not_run(store):
    ran = []

    def call(target):
        # The caller's order: stored first, run only after.
        request_id = _received(target)
        ran.append(request_id)

    with pytest.raises(M.McpRequestNotStored, match="disk is full.*refused"):
        call(_StoreThatCannotWrite())
    assert ran == []
    with pytest.raises(M.McpRequestNotStored, match="no live tie"):
        _received(store, user_id="nobody")


def test_no_secret_is_stored(store):
    request_id = _received(store, request_json={"server_id": "SQL-1", "connection": {"host": "h", "password": "pw1"},
                                                "sql_text": "SELECT 1"})
    stored = _row(store, request_id)["request_json"]
    assert "pw1" not in stored and M.REDACTED in stored and "SELECT 1" in stored
    frame = M.unknown_account_frame(store, account="x@example.com", verdict="refused_unknown_account",
                                    request_json={"password": "pw2"})
    with store.connect() as conn:
        assert "pw2" not in conn.execute("SELECT request_json FROM mcp_unknown_account_frames WHERE frame_key = ?",
                                         (frame,)).fetchone()["request_json"]


def test_a_call_cut_by_a_restart_is_closed_interrupted(store):
    waiting = _received(store)
    running = _received(store)
    M.request_verdict(store, running, verdict=M.ALLOWED)
    M.request_running(store, running)
    finished = _received(store)
    M.request_verdict(store, finished, verdict=M.ALLOWED)
    M.request_running(store, finished)
    M.request_finished(store, finished, status="failed", result_json="timed out", error_text="timed out")
    elsewhere = _received(store, host_name="node-b")
    assert M.close_interrupted(store, host_name="node-a") == 2
    assert [_row(store, rid)["status"] for rid in (waiting, running, finished, elsewhere)] == [
        "interrupted", "interrupted", "failed", "received"], "only this host's open rows: the other node's still runs"
    assert _row(store, finished)["result_json"] == '"timed out"', "an answer that is not JSON is kept as a JSON string"


# --------------------------------------------------------------------------- #
# What the table holds by itself
# --------------------------------------------------------------------------- #
def test_only_the_local_caller_comes_without_a_tunnel_key(store):
    with pytest.raises(M.McpRequestNotStored, match="IntegrityError"):
        _received(store, key_id=None)
    local = _received(store, user_id="owner", account=OWNER, via="local", key_id=None,
                      oauth_client_id=None, client_ip=None)
    assert _row(store, local)["via"] == "local"


def test_a_relayed_request_names_the_email_its_user_is_tied_to(store):
    with pytest.raises(M.McpRequestNotStored, match="not the one user lan is tied to"):
        _received(store, account=OWNER)


def test_a_request_names_a_key_the_node_has_seen(store):
    with pytest.raises(M.McpRequestNotStored, match="IntegrityError"):
        _received(store, key_id="never-seen")


def test_read_store_reads_the_requests_and_marks_them_untrusted(store):
    _received(store)
    blocked = mcp_tools.DEFAULTS["store_blocked_tables"]
    assert not set(MCP_TABLES) & set(blocked)
    answer = store_query(store.target, "SELECT user_id, request_json FROM mcp_requests", max_rows=10,
                         timeout_seconds=5, blocked_tables=blocked)
    assert answer["rows"][0][0] == "lan"
    assert "store-query" not in mcp_tools.OWN_WORDS_COMMANDS, "the estate's text in request_json is marked"


# --------------------------------------------------------------------------- #
# The migration
# --------------------------------------------------------------------------- #
def test_a_store_at_schema_7_gets_the_mcp_tables_from_its_own_initialize(tmp_path):
    store = DbaBrainStore(tmp_path / "old.sqlite")
    store.initialize()
    with store.connect() as conn:
        for table in reversed(MCP_TABLES):
            conn.execute(f"DROP TABLE {table}")
        conn.execute("UPDATE schema_meta SET schema_version = 7 WHERE schema_name IN (?, ?)", (SCHEMA_OWNER, SCHEMA_ROW))
    backend.reset_schema_ready()
    store.initialize()
    with store.connect() as conn:
        assert all(backend.table_exists(conn, table) for table in MCP_TABLES)
        versions = {row["schema_name"]: row["schema_version"] for row in conn.execute("SELECT * FROM schema_meta")}
    assert versions[SCHEMA_OWNER] == versions[SCHEMA_ROW] == SCHEMA_VERSION >= 8


def _schema_9_store(path):
    """A store file as schema 9 left it: the MCP tables without relay_request_id, one request row in them."""
    conn = sqlite3.connect(path)
    conn.executescript(mcp_schema_sql("sqlite"))
    conn.execute("INSERT INTO mcp_requests (request_id, user_id, account, binding_id, host_name, received_at, via, "
                 "security_level, tool_sent, server_ids, request_json, verdict, status) VALUES ('kept-1', 'owner', "
                 "'owner@example.com', 'b-1', 'host', ?, 'local', 'account', 'read-store', '[]', '{}', 'pending', "
                 "'received')", (DAY,))
    conn.commit()
    conn.close()


def test_schema_10_adds_dbabrain_devs_request_id_to_a_schema_9_store_and_rebuilds_nothing(tmp_path):
    """oracle/0005 (the operator, 2026-12-17: *store both ids in both places*; *never drop anything*): the column is
    ADDed to the two tables of a store that has them - every row before kept, with NULL - never a copy and a rename."""
    path = tmp_path / "schema9.sqlite"
    _schema_9_store(path)

    store = DbaBrainStore(path)
    store.initialize()

    with store.connect() as conn:
        for table, column, _sql in RELAY_REQUEST_COLUMNS:
            assert column in {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}, table
        kept = [dict(row) for row in conn.execute("SELECT request_id, relay_request_id FROM mcp_requests")]
        indexes = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        versions = {row["schema_name"]: row["schema_version"] for row in conn.execute("SELECT * FROM schema_meta")}
        leftovers = [row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'mcp_%' "
                                                          "AND (name LIKE '%_new' OR name LIKE '%_old')")]
    assert kept == [{"request_id": "kept-1", "relay_request_id": None}], "the row before is kept, its id unknown"
    assert {"ix_mcp_requests_relay_request", "ix_mcp_unknown_account_frames_relay_request"} <= indexes
    assert versions[SCHEMA_OWNER] == versions[SCHEMA_ROW] == SCHEMA_VERSION >= 10
    assert leftovers == []

    backend.reset_schema_ready()
    store.initialize(force=True)  # again: nothing is added twice


def test_an_invite_from_before_schema_14_is_kept_as_one_made_for_no_email(tmp_path):
    path = tmp_path / "schema13.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(mcp_schema_sql("sqlite"))  # the script alone: mcp_user_invites without expected_account
    conn.execute("INSERT INTO mcp_users (user_id, level, roles_json, grants_json, allowed_apps_json, active, added_by, "
                 "note, created_at, updated_at) VALUES ('lan', 50, '[]', '[]', '[]', TRUE, 'owner', 'n', ?, ?)", (DAY, DAY))
    conn.execute("INSERT INTO mcp_user_invites (invite_id, user_id, token_sha256, created_by, created_at, expires_at) "
                 "VALUES ('kept-1', 'lan', ?, 'owner', '2026-12-17T08:00:00Z', '2026-12-18T08:00:00Z')", ("a" * 64,))
    conn.commit()
    conn.close()

    store = DbaBrainStore(path)
    store.initialize()

    with store.connect() as opened:
        kept = [dict(row) for row in opened.execute("SELECT invite_id, expected_account FROM mcp_user_invites")]
    assert kept == [{"invite_id": "kept-1", "expected_account": None}]


def test_the_relay_request_column_is_one_add_column_on_postgresql_too():
    """PostgreSQL runs the same words: an ADD COLUMN (asked first through PRAGMA table_info, read from its catalog)
    and a CREATE INDEX - no DROP, no RENAME, no copy."""
    for table, _column, column_sql in RELAY_REQUEST_COLUMNS:
        asked = backend.translate_statement(f"PRAGMA table_info({table});")
        assert "information_schema.columns" in asked and f"table_name = '{table}'" in asked
        added = backend.translate_statement(f"ALTER TABLE {table} ADD COLUMN {column_sql};")
        assert added.startswith(f"ALTER TABLE {table} ADD COLUMN relay_request_id VARCHAR(36) NULL CHECK")
    for statement in RELAY_REQUEST_INDEXES:
        assert backend.translate_statement(statement).startswith("CREATE INDEX IF NOT EXISTS")
    words = " ".join(sql for _t, _c, sql in RELAY_REQUEST_COLUMNS) + " ".join(RELAY_REQUEST_INDEXES)
    assert not any(word in words.upper() for word in ("DROP", "RENAME", "INSERT", "DELETE"))


def test_a_relay_request_id_is_a_uuid_or_null(store):
    with pytest.raises(M.McpRequestNotStored):
        _received(store, relay_request_id="not-a-uuid")
    row_id = _received(store, relay_request_id="0f0f0f0f-0f0f-4f0f-8f0f-0f0f0f0f0f0f")
    with store.connect() as conn:
        held = conn.execute("SELECT relay_request_id FROM mcp_requests WHERE request_id = ?", (row_id,)).fetchone()
    assert held["relay_request_id"] == "0f0f0f0f-0f0f-4f0f-8f0f-0f0f0f0f0f0f"


def test_each_backend_states_the_key_lifetime_in_its_own_words():
    assert "extract(epoch FROM expires_at)" in mcp_schema_sql("postgresql")
    assert "julianday(expires_at)" in mcp_schema_sql("sqlite")
    assert all("__KEY_WITHIN_LIFETIME__" not in mcp_schema_sql(name) for name in ("postgresql", "sqlite"))
    with pytest.raises(ValueError):
        mcp_schema_sql("oracle")
