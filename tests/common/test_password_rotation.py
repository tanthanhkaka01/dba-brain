"""Why password rotation is one operation instead of two.

A password lives in two places — the server and the secret store — and a rotation that updates one
without the other is worse than no rotation at all: dbabrain keeps authenticating with a value the
server has forgotten, and the failure surfaces hours later as a metric that stopped collecting. The
tests below pin the ordering that keeps the two together, and the refusals that stop a half-applied
change from being recorded as done.
"""

import base64
import hashlib
import json

import pytest

from dbabrain.common import password_rotation as rot


# ---------------------------------------------------------------------------
# Generated passwords have to survive the places they get pasted into
# ---------------------------------------------------------------------------
def test_a_generated_password_avoids_the_characters_that_break_connection_strings():
    """A quote or semicolon in a generated password truncates an ODBC connection string or ends a
    SQL literal early - weeks later, on one unlucky draw, on one host."""
    for _ in range(200):
        password = rot.generate_password()
        assert not set(password) & set("'\";\\{}[]`")


def test_a_generated_password_satisfies_four_class_complexity():
    for _ in range(200):
        password = rot.generate_password()
        assert any(c.islower() for c in password)
        assert any(c.isupper() for c in password)
        assert any(c.isdigit() for c in password)
        assert any(c in rot.PASSWORD_SYMBOLS for c in password)


def test_a_generated_password_never_starts_with_a_digit():
    # Some ODBC parsers mis-handle an unquoted leading digit.
    assert all(not rot.generate_password()[0].isdigit() for _ in range(200))


def test_two_generated_passwords_are_never_the_same():
    assert len({rot.generate_password() for _ in range(500)}) == 500


def test_a_password_shorter_than_the_floor_is_refused():
    with pytest.raises(rot.PasswordRotationError, match="at least"):
        rot.generate_password(8)


# ---------------------------------------------------------------------------
# The change statement is DDL, and DDL takes literals
# ---------------------------------------------------------------------------
def test_sqlserver_gets_the_self_service_form_with_the_old_password():
    """ALTER LOGIN ... OLD_PASSWORD is what lets a login change its own password without being
    granted ALTER ANY LOGIN - the grant a rotation account should not need."""
    statement = rot.build_change_statement("sqlserver", "dba_user", "NewPass1!", "OldPass1!")

    assert statement.startswith("ALTER LOGIN [dba_user]")
    assert "OLD_PASSWORD = N'OldPass1!'" in statement
    assert "?" not in statement          # DDL rejects parameter markers
    assert "@P1" not in statement


def test_oracle_uses_replace_and_postgres_does_not_need_the_old_password():
    oracle = rot.build_change_statement("oracle", "system", "NewPass1!", "OldPass1!")
    postgres = rot.build_change_statement("postgresql", "postgres", "NewPass1!", "OldPass1!")

    assert "REPLACE" in oracle
    assert "ALTER USER" in postgres and "OldPass1!" not in postgres


def test_an_embedded_quote_is_doubled_rather_than_ending_the_literal():
    """The generated alphabet has no quote, but an operator-supplied password may; the quoting has
    to hold anyway, or a chosen password becomes a syntax error at best."""
    statement = rot.build_change_statement("sqlserver", "dba", "a'b", "c'd")

    assert "N'a''b'" in statement and "N'c''d'" in statement


def test_an_identifier_quote_cannot_escape_the_identifier():
    statement = rot.build_change_statement("sqlserver", "we]ird", "NewPass1!", "OldPass1!")

    assert "[we]]ird]" in statement


def test_an_unsupported_engine_is_refused_rather_than_guessed_at():
    with pytest.raises(rot.PasswordRotationError, match="not implemented"):
        rot.build_change_statement("mongodb", "u", "n", "o")


# ---------------------------------------------------------------------------
# Selecting what to rotate never touches a value
# ---------------------------------------------------------------------------
def test_match_selects_on_ref_names_so_no_secret_is_decrypted_to_choose(monkeypatch):
    monkeypatch.setattr(rot.data_sources, "load_secret_text",
                        lambda *a, **k: {"MSSQL_1_1_1_1_DBA_USER": "x",
                                         "MSSQL_1_1_1_2_DBA_USER": "y",
                                         "REMOTE_1_1_1_3_ADMIN": "z"})

    assert rot.select_refs(match="DBA_USER") == [
        "MSSQL_1_1_1_1_DBA_USER", "MSSQL_1_1_1_2_DBA_USER"]


def test_an_unknown_ref_is_named_rather_than_silently_skipped(monkeypatch):
    monkeypatch.setattr(rot.data_sources, "load_secret_text", lambda *a, **k: {"KNOWN": "x"})

    with pytest.raises(rot.PasswordRotationError, match="MISSING"):
        rot.select_refs(refs=["KNOWN", "MISSING"])


def test_selecting_nothing_is_an_error_not_a_silent_no_op(monkeypatch):
    monkeypatch.setattr(rot.data_sources, "load_secret_text", lambda *a, **k: {"A": "x"})

    with pytest.raises(rot.PasswordRotationError, match="No password_ref selected"):
        rot.select_refs(match="nothing-matches-this")


# ---------------------------------------------------------------------------
# The ordering that keeps the server and the store together
# ---------------------------------------------------------------------------
class _Cursor:
    def __init__(self, log, fail_on_execute=False):
        self._log = log
        self._fail = fail_on_execute

    #: What each of its two questions answers: PostgreSQL 15 (no scram_iterations yet), and MySQL's other accounts of the name.
    ANSWERS = {"password_encryption": (("encryption", "iterations"), [("scram-sha-256", None)]), "mysql.user": (("account",), [("dba@10.%",)])}
    description = None

    def execute(self, statement, *args):
        self._log.append(statement)
        if self._fail:
            raise RuntimeError("rejected by the server")
        columns, self._rows = next((answer for asked, answer in self.ANSWERS.items() if asked in statement), ((), []))
        self.description = [(name, None, None, None, None, None, None) for name in columns] or None

    def fetchall(self):
        return self._rows

    def fetchmany(self, _count):
        rows, self._rows = self._rows, []
        return rows

    def nextset(self):
        return None


class _Connection:
    def __init__(self, log, fail_on_execute=False):
        self._log = log
        self._fail = fail_on_execute
        self.closed = False

    def cursor(self):
        return _Cursor(self._log, self._fail)

    def commit(self):
        self._log.append("COMMIT")

    def close(self):
        self.closed = True


def _target(**over):
    base = {"server_id": "S1", "db_type": "sqlserver", "ip": "10.0.0.1", "port": 1433,
            "username": "dba", "password": "OldPass1!", "database_name": "master",
            "service_name": "", "sqlserver_driver": "", "credential_name": "c"}
    base.update(over)
    return base


def _patch(monkeypatch, *, connect):
    monkeypatch.setattr(rot, "resolve_ref_target", lambda ref, **k: _target(password_ref=ref))
    monkeypatch.setattr(rot.sql_run, "connect_target", connect)


def test_the_new_password_is_verified_on_a_second_connection_not_the_one_that_changed_it(monkeypatch):
    """The session that issued the change stays authenticated, so re-running a query on it proves
    nothing about the new password. Only a fresh connect does."""
    log, opened = [], []

    def connect(target, **kwargs):
        opened.append(target["password"])
        return _Connection(log)

    _patch(monkeypatch, connect=connect)
    result = rot.rotate_ref("REF")

    assert result["status"] == "SUCCESS"
    # opened twice: once with the old password to change it, once with the new one to prove it
    assert len(opened) == 2
    assert opened[0] == "OldPass1!"
    assert opened[1] == result["_new_password"] != "OldPass1!"


def test_a_failed_verify_rolls_the_password_back_and_reports_failed(monkeypatch):
    """This is the one window where a host could end up with a password nothing recorded. The
    rollback uses the value this process still holds, which is why it has to happen inline."""
    log = []
    calls = {"n": 0}

    def connect(target, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:          # the verify attempt
            raise RuntimeError("login failed")
        return _Connection(log)

    _patch(monkeypatch, connect=connect)
    result = rot.rotate_ref("REF")

    assert result["status"] == "FAILED"
    assert "_new_password" not in result          # nothing is offered for storage
    assert result["rollback"] == "rolled back to the previous password"
    assert "OLD_PASSWORD" in log[-2]              # the rollback statement ran
    assert log[-1] == "COMMIT"                    # and was kept


@pytest.mark.parametrize("db_type", ["sqlserver", "oracle", "postgresql", "mysql"])
def test_the_change_is_committed_before_its_connection_is_closed_on_every_engine(monkeypatch, db_type):
    """The change connection opens without autocommit. On SQL Server an ALTER LOGIN left in that
    implicit transaction was rolled back when the connection closed, so the verify met the old
    password and every SQL Server rotation failed (ORD 518, 2026-12-09)."""
    log = []
    monkeypatch.setattr(rot, "resolve_ref_target",
                        lambda ref, **k: _target(password_ref=ref, db_type=db_type))
    monkeypatch.setattr(rot.sql_run, "connect_target", lambda target, **k: _Connection(log))

    result = rot.rotate_ref("REF")

    assert result["status"] == "SUCCESS"
    [change] = [at for at, said in enumerate(log) if said.startswith("ALTER")]
    assert log[change + 1] == "COMMIT"            # the change statement, then its commit
    assert not [said for said in log if "OldPass1!" in said and db_type in ("postgresql", "mysql")]


def test_postgresql_is_sent_what_it_would_keep_of_the_password_and_never_the_password(monkeypatch):
    """2.10.0.14: ``ALTER USER ... PASSWORD 'x'`` is DDL, which a server with ``log_statement = ddl`` writes into its log as it came."""
    log = []
    monkeypatch.setattr(rot, "resolve_ref_target", lambda ref, **k: _target(password_ref=ref, db_type="postgresql"))
    monkeypatch.setattr(rot.sql_run, "connect_target", lambda target, **k: _Connection(log))

    result = rot.rotate_ref("REF", new_password="NewPass1!")

    assert result["status"] == "SUCCESS" and result["_new_password"] == "NewPass1!"
    assert "NewPass1!" not in " ".join(log)
    [change] = [said for said in log if said.startswith("ALTER USER")]
    assert "PASSWORD 'SCRAM-SHA-256$4096:" in change


def test_the_verifier_is_the_one_the_server_would_make():
    """RFC 7677's own example, and PostgreSQL's md5 of ``password || user``."""
    from dbabrain.lib import pg_verifier

    salt = base64.b64decode("W22ZaJ0SNY7soEsUEjb6gQ==")
    assert pg_verifier.scram_sha_256("pencil", salt=salt) == (
        "SCRAM-SHA-256$4096:W22ZaJ0SNY7soEsUEjb6gQ==$WG5d8oPm3OtcPnkdi4Uo7BkeZkBFzpcXkuLmtbsT4qY=:wfPLwcE6nTWhTAmQ7tl2KeoiWGPlZqQxSrmfPwDl2dU=")
    assert pg_verifier.verifier("secret", "app", encryption="md5") == "md5" + hashlib.md5(b"secretapp").hexdigest()
    assert pg_verifier.verifier("secret", "app", encryption="scram-sha-256", iterations="8192").startswith("SCRAM-SHA-256$8192:")


@pytest.mark.parametrize("password, encryption, why", [("m\u1eadt-kh\u1ea9u", "scram-sha-256", "ASCII"), ("secret", "plain", "no form known here")])
def test_a_password_whose_verifier_would_not_be_the_servers_is_refused(password, encryption, why):
    from dbabrain.lib import pg_verifier

    with pytest.raises(pg_verifier.VerifierError, match=why):
        pg_verifier.verifier(password, "app", encryption=encryption)


def test_mysql_changes_the_account_that_signed_in_and_names_the_others_of_its_name(monkeypatch):
    """It changed ``'user'@'%'`` alone: where the login is ``'user'@'10.%'``, no account of that name or another one than it signs in as."""
    log = []
    monkeypatch.setattr(rot, "resolve_ref_target", lambda ref, **k: _target(password_ref=ref, db_type="mysql"))
    monkeypatch.setattr(rot.sql_run, "connect_target", lambda target, **k: _Connection(log))

    result = rot.rotate_ref("REF")

    assert log[0].startswith("ALTER USER CURRENT_USER() IDENTIFIED BY '") and "@'%'" not in log[0]
    assert "dba@10.% keep(s) the old password" in result["detail"]


def test_a_host_whose_current_password_already_fails_is_skipped_not_guessed_at(monkeypatch):
    def connect(target, **kwargs):
        raise RuntimeError("login failed for user")

    _patch(monkeypatch, connect=connect)
    result = rot.rotate_ref("REF")

    assert result["status"] == "SKIPPED"
    assert "not usable" in result["detail"]


def test_a_rejected_change_statement_leaves_the_store_untouched(monkeypatch):
    log = []
    _patch(monkeypatch, connect=lambda target, **k: _Connection(log, fail_on_execute=True))

    result = rot.rotate_ref("REF")

    assert result["status"] == "FAILED"
    assert "_new_password" not in result


def test_dry_run_proves_reachability_without_changing_anything(monkeypatch):
    log = []
    _patch(monkeypatch, connect=lambda target, **k: _Connection(log))

    result = rot.rotate_ref("REF", dry_run=True)

    assert result["status"] == "READY"
    assert log == []                              # no statement was ever issued


def test_an_operator_supplied_password_is_used_instead_of_a_generated_one(monkeypatch):
    log = []
    _patch(monkeypatch, connect=lambda target, **k: _Connection(log))

    result = rot.rotate_ref("REF", new_password="ChosenByPolicy1!")

    assert result["_new_password"] == "ChosenByPolicy1!"


# ---------------------------------------------------------------------------
# Nothing leaks, and each target gets its own value
# ---------------------------------------------------------------------------
def test_every_target_gets_a_different_password(monkeypatch):
    """One shared new password rebuilds the weakness a rotation is run to remove: a leak on any
    host becomes a leak on all of them."""
    log = []
    monkeypatch.setattr(rot.data_sources, "load_secret_text",
                        lambda *a, **k: {"A_DBA": "x", "B_DBA": "y", "C_DBA": "z"})
    monkeypatch.setattr(rot, "resolve_ref_target", lambda ref, **k: _target(password_ref=ref))
    monkeypatch.setattr(rot.sql_run, "connect_target", lambda t, **k: _Connection(log))

    outcome = rot.rotate({"match": "_DBA", "confirm": "yes"})

    values = [item["_new_password"] for item in outcome["results"]]
    assert len(set(values)) == 3
    assert outcome["summary"]["SUCCESS"] == 3


def test_strip_secrets_removes_the_password_before_anything_prints_it(monkeypatch):
    log = []
    monkeypatch.setattr(rot.data_sources, "load_secret_text", lambda *a, **k: {"A_DBA": "x"})
    monkeypatch.setattr(rot, "resolve_ref_target", lambda ref, **k: _target(password_ref=ref))
    monkeypatch.setattr(rot.sql_run, "connect_target", lambda t, **k: _Connection(log))

    outcome = rot.strip_secrets(rot.rotate({"match": "_DBA", "confirm": "yes"}))

    assert "_new_password" not in json.dumps(outcome)


def test_a_ref_no_instance_uses_is_skipped_with_a_reason(monkeypatch):
    monkeypatch.setattr(rot.data_sources, "load_all_credentials", lambda *a, **k: {})
    monkeypatch.setattr(rot.data_sources, "load_db_instances", lambda *a, **k: [])

    result = rot.rotate_ref("ORPHAN_REF")

    assert result["status"] == "SKIPPED"
    assert "not referenced by any credential" in result["detail"]


# ---------------------------------------------------------------------------
# A key name is a label, not configuration
# ---------------------------------------------------------------------------
def test_a_ref_with_no_db_instance_is_refused_and_told_what_to_add(monkeypatch):
    """The standard name carries the IP, which makes guessing tempting. A rotation changes a
    password on a server, so it changes one only where the inventory says the login lives - the
    name-derived host was removed (owner decision G3.4) - and the refusal names what to add."""
    monkeypatch.setattr(rot.data_sources, "load_all_credentials", lambda *a, **k: {})
    monkeypatch.setattr(rot.data_sources, "load_db_instances", lambda *a, **k: [])

    result = rot.rotate_ref("MSSQL_10_1_2_3_DBA_USER")

    assert result["status"] == "SKIPPED"
    assert "db_instances.json" in result["detail"] and "allow_name_host" not in result["detail"]


def test_a_request_still_asking_for_the_name_host_is_refused_not_ignored():
    """Ignored, the caller would believe the ref was rotated on the host its name spells."""
    with pytest.raises(rot.PasswordRotationError, match="G3.4"):
        rot.rotate({"refs": ["MSSQL_10_1_2_3_DBA_USER"], "allow_name_host": True})


# ---------------------------------------------------------------------------
# Both stores move together or the next deploy undoes the rotation
# ---------------------------------------------------------------------------
def test_persist_writes_the_plaintext_source_as_well_as_the_encrypted_blob(tmp_path, monkeypatch):
    """The deploy regenerates encrypted_secret_text.json from the gitignored plaintext source, so a
    rotation that only updated the encrypted blob would be silently reverted on the next deploy."""
    from dbabrain.lib import secret_text

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    key = "passphrase"
    secret_text.encrypt_secret_text_file(
        _write_json(tmp_path / "src.json", {"A_DBA": "old-a", "B_DBA": "old-b"}),
        data_dir / secret_text.ENCRYPTED_SECRET_TEXT_FILENAME, key)
    plain = _write_json(tmp_path / "secret_text.json", {"A_DBA": "old-a", "B_DBA": "old-b"})
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", key)

    outcome = {"results": [
        {"password_ref": "A_DBA", "status": "SUCCESS", "_new_password": "new-a"},
        {"password_ref": "B_DBA", "status": "FAILED", "_new_password": "never-stored"},
    ]}
    written = rot.persist_rotated(outcome, data_dir=data_dir, plaintext_store=plain)

    assert written == 1
    assert json.loads(plain.read_text(encoding="utf-8")) == {"A_DBA": "new-a", "B_DBA": "old-b"}
    assert secret_text.load_secret_text(data_dir, key=key)["A_DBA"] == "new-a"
    assert secret_text.load_secret_text(data_dir, key=key)["B_DBA"] == "old-b"


def test_persist_never_leaves_the_new_password_on_the_result(tmp_path, monkeypatch):
    """The result object is what gets printed and logged next; the value must not survive the write."""
    from dbabrain.lib import secret_text

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    secret_text.encrypt_secret_text_file(
        _write_json(tmp_path / "src.json", {"A_DBA": "old-a"}),
        data_dir / secret_text.ENCRYPTED_SECRET_TEXT_FILENAME, "passphrase")
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", "passphrase")

    outcome = {"results": [{"password_ref": "A_DBA", "status": "SUCCESS", "_new_password": "new-a"}]}
    rot.persist_rotated(outcome, data_dir=data_dir)

    assert "new-a" not in json.dumps(outcome)


def _write_json(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Stored ref by ref, rolled back when storing fails (review 0.25.0, F11.1)
# ---------------------------------------------------------------------------
def _three_refs(monkeypatch, log):
    monkeypatch.setattr(rot.data_sources, "load_secret_text",
                        lambda *a, **k: {"A_DBA": "x", "B_DBA": "y", "C_DBA": "z"})
    monkeypatch.setattr(rot, "resolve_ref_target", lambda ref, **k: _target(password_ref=ref))
    monkeypatch.setattr(rot.sql_run, "connect_target", lambda t, **k: _Connection(log))


def test_each_new_password_is_stored_before_the_next_ref_is_changed(monkeypatch):
    log, order = [], []
    _three_refs(monkeypatch, log)

    def persist(ref, value):
        order.append(("store", ref))

    original = rot.rotate_ref

    def rotate_ref(ref, **kwargs):
        order.append(("change", ref))
        return original(ref, **kwargs)

    monkeypatch.setattr(rot, "rotate_ref", rotate_ref)
    outcome = rot.rotate({"match": "_DBA", "confirm": "yes"}, persist=persist)

    assert order == [("change", "A_DBA"), ("store", "A_DBA"), ("change", "B_DBA"), ("store", "B_DBA"),
                     ("change", "C_DBA"), ("store", "C_DBA")]
    assert all(item["stored"] for item in outcome["results"])
    assert not any("_new_password" in item for item in outcome["results"]), "nothing left to lose"


def test_a_store_failure_rolls_that_change_back_and_stops_the_batch(monkeypatch):
    """Before: every password was changed, then stored one by one; the first store error lost the
    new password of every ref after it - logins nobody could use any more."""
    log = []
    _three_refs(monkeypatch, log)

    def persist(ref, value):
        if ref == "B_DBA":
            raise OSError("No space left on device")

    outcome = rot.rotate({"match": "_DBA", "confirm": "yes"}, persist=persist)
    by_ref = {item["password_ref"]: item for item in outcome["results"]}

    assert by_ref["A_DBA"]["status"] == "SUCCESS" and by_ref["A_DBA"]["stored"]
    assert by_ref["B_DBA"]["status"] == "FAILED" and by_ref["B_DBA"]["store_failed"]
    assert by_ref["B_DBA"]["rollback"] == "rolled back to the previous password"
    assert "OLD_PASSWORD" in log[-2], "the rollback statement ran last"
    assert log[-1] == "COMMIT", "and was kept"
    assert by_ref["C_DBA"]["status"] == "SKIPPED" and "not started" in by_ref["C_DBA"]["detail"]
    assert outcome["ok"] is False


# ---------------------------------------------------------------------------
# A person says yes to the list of logins, before the first of them is changed
# ---------------------------------------------------------------------------
YES = {"confirm": "yes", "reason": "the test's reason"}


def _terminal(monkeypatch, *answers):
    """A person at a terminal who types ``answers`` in order; what they were asked is returned."""
    from dbabrain.common import confirm

    queue, asked = list(answers), []
    monkeypatch.setattr(confirm, "is_interactive", lambda: True)
    monkeypatch.setattr(confirm, "read_answer", lambda prompt, **k: asked.append(prompt) or (queue.pop(0) if queue else ""))
    return asked


def _nobody(monkeypatch):
    from dbabrain.common import confirm

    monkeypatch.setattr(confirm, "is_interactive", lambda: False)


def test_without_the_yes_no_login_is_changed_and_each_is_named(monkeypatch):
    """Before: a ``match`` changed every login it picked at once, and only a dry run said which."""
    log, reached = [], []
    _three_refs(monkeypatch, log)
    monkeypatch.setattr(rot.sql_run, "connect_target", lambda t, **k: reached.append(t) or _Connection(log))

    outcome = rot.rotate({"match": "_DBA"}, persist=lambda ref, value: log.append(ref))

    assert outcome["ok"] is False and "not confirmed" in outcome["error"] and '"dry_run": true' in outcome["error"]
    assert log == [] and reached == [], "no server was reached and nothing was stored"
    assert outcome["selected"] == 3 and outcome["authorization"]["authorized"] is False
    assert [(r["password_ref"], r["server_id"], r["username"], r["status"]) for r in outcome["results"]] == [
        (ref, "S1", "dba", "SKIPPED") for ref in ("A_DBA", "B_DBA", "C_DBA")]


@pytest.mark.parametrize("typed", ["y", "no", ""])
def test_anything_but_the_whole_word_typed_at_the_terminal_changes_nothing(monkeypatch, typed):
    log = []
    _three_refs(monkeypatch, log)
    asked = _terminal(monkeypatch, typed)

    outcome = rot.rotate({"match": "_DBA", "confirm": True})

    assert len(asked) == 1 and log == []
    assert outcome["ok"] is False and outcome["authorization"]["authorized"] is False


def test_the_question_names_every_login_and_its_server_before_it_is_asked(monkeypatch, capsys):
    log = []
    _three_refs(monkeypatch, log)
    asked = _terminal(monkeypatch, "yes")

    outcome = rot.rotate({"match": "_DBA", "confirm": True, "reason": "quarterly rotation"})

    shown = capsys.readouterr().err
    for ref in ("A_DBA", "B_DBA", "C_DBA"):
        assert f"{ref}: dba on S1 gets a new password" in shown
    assert "3 logins" in shown and "quarterly rotation" in shown and "is refused from then on" in shown
    assert len(asked) == 1, "one answer, as kill-spid asks"
    assert outcome["summary"] == {"SUCCESS": 3}
    assert outcome["authorization"]["by"] == "prompt"
    assert not any(item["_new_password"] in shown for item in outcome["results"])


def test_a_yes_carried_in_the_request_needs_no_terminal_and_is_recorded_as_carried(monkeypatch):
    log = []
    _three_refs(monkeypatch, log)
    _nobody(monkeypatch)

    outcome = rot.rotate({"match": "_DBA", **YES})

    assert outcome["summary"] == {"SUCCESS": 3} and outcome["authorization"]["by"] == "request"


def test_with_nobody_to_ask_a_bare_true_changes_nothing_and_an_unattended_run_says_it_is_one(monkeypatch):
    log = []
    _three_refs(monkeypatch, log)
    _nobody(monkeypatch)

    assert rot.rotate({"match": "_DBA", "confirm": True})["ok"] is False and log == []
    outcome = rot.rotate({"match": "_DBA", "confirm": True, "assume_yes": True})
    assert outcome["ok"] and outcome["authorization"]["by"] == "assume_yes"


def test_a_dry_run_is_never_asked(monkeypatch):
    log = []
    _three_refs(monkeypatch, log)
    asked = _terminal(monkeypatch, "yes")

    outcome = rot.rotate({"match": "_DBA", "dry_run": True})

    assert asked == [] and log == [] and "authorization" not in outcome
    assert outcome["summary"] == {"READY": 3}


@pytest.mark.parametrize(("chosen", "second"), [({"match": "_DBA"}, "3 logins"), ({"refs": ["B_DBA"]}, "B_DBA")])
def test_a_node_whose_own_ladder_does_not_price_it_asks_a_second_answer_read_off_the_list(
        monkeypatch, tmp_path, chosen, second):
    """A node set up by an earlier version: its ``emergency_operations.json`` has no such row, and what a ladder does not
    list costs two answers. The second is what the list says, so a request written for two logins fails against three."""
    log = []
    _three_refs(monkeypatch, log)
    _nobody(monkeypatch)
    _write_json(tmp_path / "emergency_operations.json", {"levels": {}, "operations": {}})

    for answer in ({}, {"confirm_target": "2 logins"}):
        outcome = rot.rotate({**chosen, **YES, **answer}, data_dir=tmp_path)
        assert outcome["ok"] is False and log == []
    assert repr(second) in outcome["error"], "the refusal says what was expected"
    assert rot.rotate({**chosen, **YES, "confirm_target": second}, data_dir=tmp_path)["ok"]


def test_a_ref_with_no_server_is_said_in_the_question_and_does_not_stop_the_others(monkeypatch, capsys):
    log = []
    _three_refs(monkeypatch, log)

    def resolve(ref, **k):
        if ref == "B_DBA":
            raise rot.PasswordRotationError("is not referenced by any credential in users.json")
        return _target(password_ref=ref)

    monkeypatch.setattr(rot, "resolve_ref_target", resolve)
    _terminal(monkeypatch, "yes")
    outcome = rot.rotate({"match": "_DBA", "confirm": True})

    assert "B_DBA: skipped, no server to change it on" in capsys.readouterr().err
    assert outcome["summary"] == {"SUCCESS": 2, "SKIPPED": 1}


# ---------------------------------------------------------------------------
# A password SQL Server has expired: changed at login, since no session exists
# ---------------------------------------------------------------------------
EXPIRED = ("Login failed for user 'dba'. Reason: The password of the account has expired. "
           "(18487) (SQLDriverConnect)")


def _expiring_connect(opened, *, change_fails=False, verify_fails=False):
    """Refuses the stored password as expired; takes it only as the old half of a change."""
    def connect(target, **kwargs):
        old = kwargs.get("sqlserver_old_password", "")
        opened.append((target["password"], old))
        if target["password"] == "OldPass1!" and not old:
            raise RuntimeError(EXPIRED)
        if old and change_fails:
            raise RuntimeError("The password does not meet the policy requirements. (18466)")
        if not old and verify_fails:
            raise RuntimeError("TCP Provider: timeout")
        return _Connection([])
    return connect


def test_an_expired_password_is_changed_at_login_not_skipped(monkeypatch):
    """18487 refuses the login, so ALTER LOGIN has no session to run in. The server named the
    reason, which means the stored password is the right one - only expired."""
    opened, stored = [], {}
    _patch(monkeypatch, connect=_expiring_connect(opened))

    result = rot.rotate_ref("REF", persist=lambda ref, value: stored.update({ref: value}))

    assert result["status"] == "SUCCESS"
    assert "changed at login" in result["detail"]
    new = stored["REF"]
    # the refused login, the change (new password, old one beside it), the verify on its own
    assert opened == [("OldPass1!", ""), (new, "OldPass1!"), (new, "")]


def test_a_dry_run_says_the_password_has_expired_and_changes_nothing(monkeypatch):
    opened = []
    _patch(monkeypatch, connect=_expiring_connect(opened))

    result = rot.rotate_ref("REF", dry_run=True)

    assert result["status"] == "READY"
    assert "expired" in result["detail"]
    assert opened == [("OldPass1!", "")]


def test_a_change_the_server_refuses_stores_nothing(monkeypatch):
    opened, stored = [], {}
    _patch(monkeypatch, connect=_expiring_connect(opened, change_fails=True))

    result = rot.rotate_ref("REF", persist=lambda ref, value: stored.update({ref: value}))

    assert result["status"] == "FAILED"
    assert stored == {}
    assert "_new_password" not in result


def test_a_failed_verify_after_the_change_still_stores_the_new_password(monkeypatch):
    """No rollback exists - the old password is expired - so a password the server took must not
    be dropped: it is stored, and the result says the verify did not pass."""
    opened, stored = [], {}
    _patch(monkeypatch, connect=_expiring_connect(opened, verify_fails=True))

    result = rot.rotate_ref("REF", persist=lambda ref, value: stored.update({ref: value}))

    assert result["status"] == "FAILED"
    assert result["stored"] is True
    assert stored["REF"] == opened[1][0]
    assert "verify" in result["detail"]


def test_a_login_refused_for_another_reason_is_still_skipped(monkeypatch):
    _patch(monkeypatch, connect=lambda target, **k: (_ for _ in ()).throw(
        RuntimeError("Login failed for user 'dba'. (18456)")))

    assert rot.rotate_ref("REF")["status"] == "SKIPPED"


def test_the_odbc_login_carries_the_old_password_as_the_change_attribute():
    from dbabrain.common import sql_execution

    calls = []

    class _Odbc:
        @staticmethod
        def drivers():
            return ["ODBC Driver 18 for SQL Server"]

        @staticmethod
        def connect(conn_str, **kwargs):
            calls.append((conn_str, kwargs))
            return _Connection([])

    sql_execution.open_sqlserver_odbc(_Odbc, server="h,1433", database="master", username="dba",
                                      password="NewPass1!", timeout=5, old_password="OldPass1!")

    conn_str, kwargs = calls[0]
    assert "PWD={NewPass1!}" in conn_str
    assert kwargs["attrs_before"] == {sql_execution.SQL_COPT_SS_OLDPWD: "OldPass1!"}


def test_a_change_at_login_never_falls_back_to_pymssql(monkeypatch):
    """pymssql has no change-at-login; falling back would log in with the new password and fail
    for a reason that hides the real one."""
    pytest.importorskip("pyodbc")  # the `mssql` extra: without it nothing is tried at all
    from dbabrain.common import sql_execution

    def refuse(*a, **k):
        raise RuntimeError("refused (18466)")

    monkeypatch.setattr(sql_execution, "open_sqlserver_odbc", refuse)
    monkeypatch.setattr(sql_execution, "_connect_pymssql",
                        lambda **k: pytest.fail("pymssql was tried"))

    with pytest.raises(RuntimeError, match="18466"):
        sql_execution.connect_sqlserver_with_fallback(host="h", username="dba",
                                                      password="NewPass1!",
                                                      old_password="OldPass1!")
