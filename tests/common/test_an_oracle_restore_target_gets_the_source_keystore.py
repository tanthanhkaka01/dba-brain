"""An Oracle backup of encrypted data is read back only where the source's TDE keystore is (ORD 516, E7).

Without the keystore, a duplicate stops deep inside RMAN with ORA-19913 or ORA-28365, and neither error
names the keystore or where it should be. ``restore-key`` with ``db_type: oracle`` places the source's
keystore where the target instance looks for it (``<WALLET_ROOT>/tde``) and opens it.

What the the lab host lab taught, 2026-12-08:

* ``TDE_CONFIGURATION`` is checked against the ``WALLET_ROOT`` in effect. Set in the spfile ahead of
  the start, it fails with ORA-46693.
* ``OPEN_NO_MASTER_KEY`` is the normal state of a restore target before its restore: the keys are the
  source's. Judged by that status alone, every correct placement read as a failure.
* The target's own keystore is never replaced.
"""

from __future__ import annotations

import base64
import re

import pytest

from dbabrain.common import restorekey
from dbabrain.common import restorekey_oracle as K

NO_ROOT = {"status": "OPEN", "params": {"wallet_root": "", "tde_configuration": "",
                                         "enable_pluggable_database": "TRUE"}, "spfile": {}}
ROOT = {"status": "OPEN", "params": {"wallet_root": "/u01/wallet", "tde_configuration": "KEYSTORE_CONFIGURATION=FILE",
                                      "enable_pluggable_database": "TRUE"}, "spfile": {}}


def test_the_state_is_read_from_the_markers_sqlplus_prints():
    output = ("DBBK|status|OPEN\nDBBK|param|wallet_root|/u01/wallet\nDBBK|param|tde_configuration|"
              "KEYSTORE_CONFIGURATION=FILE\nDBBK|wallet|1|OPEN_NO_MASTER_KEY|AUTOLOGIN|/u01/wallet/tde/\n"
              "DBBK|wallet|3|OPEN_NO_MASTER_KEY|AUTOLOGIN|\nDBBK|key|1|AUA5C9uDWk3G\nSP2-0734: noise\n")
    state = K.read_state(output)
    assert state["status"] == "OPEN"
    assert state["params"] == {"wallet_root": "/u01/wallet", "tde_configuration": "KEYSTORE_CONFIGURATION=FILE"}
    assert [w["con_id"] for w in state["wallets"]] == [1, 3] and state["key_ids"] == ["AUA5C9uDWk3G"]


def test_a_target_with_no_wallet_root_gets_one_in_its_spfile_and_tde_configuration_after_the_start():
    """TDE_CONFIGURATION in the spfile ahead of the start was ORA-46693 on the lab."""
    steps = K.plan({}, NO_ROOT, default_root="/opt/oracle/admin/FREE/wallet")
    assert steps["statements"] == ["ALTER SYSTEM SET WALLET_ROOT='/opt/oracle/admin/FREE/wallet' SCOPE=SPFILE;"]
    assert steps["after_start"] == ["ALTER SYSTEM SET TDE_CONFIGURATION='KEYSTORE_CONFIGURATION=FILE' SCOPE=BOTH;"]
    assert steps["pending_restart"] and steps["keystore_location"] == "/opt/oracle/admin/FREE/wallet/tde"


def test_a_wallet_root_in_effect_is_where_the_keystore_goes():
    steps = K.plan({}, ROOT, default_root="/elsewhere")
    assert steps["keystore_location"] == "/u01/wallet/tde" and not steps["pending_restart"]
    assert steps["statements"] == [] and steps["after_start"] == []


def test_a_wallet_root_other_than_the_one_in_effect_is_refused():
    with pytest.raises(K.OracleKeyError, match="where the instance looks"):
        K.plan({"wallet_root": "/somewhere/else"}, ROOT, default_root="/x")


def test_a_quote_in_a_path_or_password_is_refused_before_it_reaches_sql():
    with pytest.raises(K.OracleKeyError, match="must not contain '"):
        K.plan({"wallet_root": "/a'b"}, NO_ROOT, default_root="/x")
    with pytest.raises(K.OracleKeyError, match='must not contain "'):
        K.open_statements({"keystore_password": 'p"w'}, cdb=True, location="/x/tde", sent=["ewallet.p12"])


def test_a_password_keystore_is_opened_for_every_container_and_made_auto_login_when_asked():
    statements = K.open_statements({"keystore_password": "pw", "auto_login": True}, cdb=True,
                                   location="/u01/wallet/tde", sent=["ewallet.p12"])
    assert statements == ['ADMINISTER KEY MANAGEMENT SET KEYSTORE OPEN IDENTIFIED BY "pw" CONTAINER=ALL;',
                          "ADMINISTER KEY MANAGEMENT CREATE AUTO_LOGIN KEYSTORE FROM KEYSTORE '/u01/wallet/tde' "
                          'IDENTIFIED BY "pw";']
    assert K.open_statements({"keystore_password": "pw"}, cdb=False, location="/x", sent=[]) == [
        'ADMINISTER KEY MANAGEMENT SET KEYSTORE OPEN IDENTIFIED BY "pw";']


def test_auto_login_without_the_password_is_refused():
    with pytest.raises(K.OracleKeyError, match="auto_login needs keystore_password"):
        K.open_statements({"auto_login": True}, cdb=True, location="/x", sent=["ewallet.p12"])


def test_open_with_the_sources_keys_is_a_pass_even_with_no_master_key_of_its_own():
    assert K.verdict("OPEN_NO_MASTER_KEY", ["AUA5C9"]) is True
    assert K.verdict("OPEN", ["AUA5C9"]) is True
    assert K.verdict("OPEN_NO_MASTER_KEY", []) is False
    assert K.verdict("CLOSED", ["AUA5C9"]) is False


# --------------------------------------------------------------------------- #
# The whole step, against a fake host
# --------------------------------------------------------------------------- #
class FakeHost:
    def __init__(self, *, sent, there, state, after):
        self.sent, self.there, self.state, self.after = sent, there, state, after
        self.sql: list[str] = []
        self.shell: list[str] = []

    def __call__(self, host, command, timeout=300):
        encoded = re.search(r"printf %s '?([A-Za-z0-9+/=]+)'? \| base64 -d", command)
        if encoded and "sqlplus" in command:
            script = base64.b64decode(encoded.group(1)).decode()
            if "v$instance" in script:
                return {"exit_code": 0, "stdout": self.after if self.sql else self.state, "stderr": ""}
            self.sql.append(script)
            return {"exit_code": 0, "stdout": "System altered.\n", "stderr": ""}
        if "sha256sum" in command:
            files = self.there if host.container else self.sent
            return {"exit_code": 0, "stdout": "".join(f"{digest}  /d/{name}\n" for name, digest in files.items()),
                    "stderr": ""}
        if "ORACLE_BASE" in command:
            return {"exit_code": 0, "stdout": "/opt/oracle", "stderr": ""}
        self.shell.append(command)
        return {"exit_code": 0, "stdout": "", "stderr": ""}


STATE_NO_ROOT = ("DBBK|status|OPEN\nDBBK|param|enable_pluggable_database|TRUE\n"
                 "DBBK|wallet|1|NOT_AVAILABLE|UNKNOWN|\n")
STATE_OPEN = ("DBBK|status|OPEN\nDBBK|param|wallet_root|/opt/oracle/admin/FREE/wallet\n"
              "DBBK|param|tde_configuration|KEYSTORE_CONFIGURATION=FILE\n"
              "DBBK|param|enable_pluggable_database|TRUE\n"
              "DBBK|wallet|1|OPEN_NO_MASTER_KEY|PASSWORD|/opt/oracle/admin/FREE/wallet/tde/\n"
              "DBBK|key|1|AUA5C9uDWk3G\n")
REQUEST = {"db_type": "oracle", "host": {"runtime": "docker", "container": "ora-target"}, "oracle_sid": "FREE",
           "keystore_dir": "/backup/_keystore", "keystore_password": "s3cret"}


def test_the_keystore_is_copied_into_the_container_owned_like_its_folder_and_opened(monkeypatch):
    fake = FakeHost(sent={"ewallet.p12": "aa"}, there={}, state=STATE_OPEN, after=STATE_OPEN)
    monkeypatch.setattr(K, "run", fake)
    answer = restorekey.import_key(dict(REQUEST))
    assert answer["copied"] == ["ewallet.p12"] and answer["ok"] is True
    [copy] = [c for c in fake.shell if "docker cp" in c]
    assert "docker cp /backup/_keystore/ewallet.p12 ora-target:/opt/oracle/admin/FREE/wallet/tde/ewallet.p12" in copy
    assert "chown --reference=/opt/oracle/admin/FREE/wallet/tde" in copy and "chmod 600" in copy
    assert "s3cret" not in str(answer["statements"])


def test_a_target_with_no_wallet_root_is_restarted_only_when_asked(monkeypatch):
    fake = FakeHost(sent={"ewallet.p12": "aa"}, there={}, state=STATE_NO_ROOT, after=STATE_OPEN)
    monkeypatch.setattr(K, "run", fake)
    answer = K.import_keystore(dict(REQUEST))
    assert answer["pending_restart"] is True and answer["ok"] is True
    assert not any("SHUTDOWN" in s for s in fake.sql) and "in effect from the next start" in answer["notes"][0]

    fake = FakeHost(sent={"ewallet.p12": "aa"}, there={}, state=STATE_NO_ROOT, after=STATE_OPEN)
    monkeypatch.setattr(K, "run", fake)
    answer = K.import_keystore({**REQUEST, "restart": True})
    order = [s for s in fake.sql]
    assert "WALLET_ROOT=" in order[0] and "SHUTDOWN ABORT" in order[1] and "TDE_CONFIGURATION" in order[2]
    assert answer["restarted"] is True and answer["ok"] is True


def test_an_open_keystore_is_left_open_but_still_made_auto_login_when_asked(monkeypatch):
    opened = STATE_OPEN.replace("OPEN_NO_MASTER_KEY", "OPEN")
    fake = FakeHost(sent={"ewallet.p12": "aa"}, there={"ewallet.p12": "aa"}, state=opened, after=opened)
    monkeypatch.setattr(K, "run", fake)
    K.import_keystore(dict(REQUEST))
    assert fake.sql == []
    K.import_keystore({**REQUEST, "auto_login": True})
    assert len(fake.sql) == 1 and "CREATE AUTO_LOGIN KEYSTORE" in fake.sql[0]


def test_the_targets_own_keystore_is_never_replaced(monkeypatch):
    fake = FakeHost(sent={"ewallet.p12": "aa"}, there={"ewallet.p12": "bb"}, state=STATE_OPEN, after=STATE_OPEN)
    monkeypatch.setattr(K, "run", fake)
    with pytest.raises(K.OracleKeyError, match="the target's own keystore"):
        K.import_keystore(dict(REQUEST))
    assert fake.sql == [] and not any("docker cp" in c for c in fake.shell)


def test_the_same_keystore_again_copies_nothing(monkeypatch):
    fake = FakeHost(sent={"ewallet.p12": "aa"}, there={"ewallet.p12": "aa"}, state=STATE_OPEN, after=STATE_OPEN)
    monkeypatch.setattr(K, "run", fake)
    answer = K.import_keystore({**REQUEST, "keystore_password": ""})
    assert answer["copied"] == [] and answer["already_there"] == ["ewallet.p12"]
    assert not any("docker cp" in c for c in fake.shell)


def test_a_dry_run_changes_nothing(monkeypatch):
    fake = FakeHost(sent={"ewallet.p12": "aa"}, there={}, state=STATE_NO_ROOT, after=STATE_OPEN)
    monkeypatch.setattr(K, "run", fake)
    answer = K.import_keystore({**REQUEST, "dry_run": True})
    assert answer["dry_run"] is True and fake.sql == [] and fake.shell == []
    assert answer["statements"][0].startswith("ALTER SYSTEM SET WALLET_ROOT")


def test_a_folder_with_no_keystore_is_refused(monkeypatch):
    monkeypatch.setattr(K, "run", FakeHost(sent={}, there={}, state=STATE_OPEN, after=STATE_OPEN))
    with pytest.raises(K.OracleKeyError, match="nothing to place"):
        K.import_keystore(dict(REQUEST))


def test_a_windows_host_is_not_served():
    with pytest.raises(K.OracleKeyError, match="not served"):
        K.import_keystore({**REQUEST, "host": {"runtime": "windows", "host": "h", "access": "winrm"}})


@pytest.mark.parametrize("db_type", ["postgresql", "postgres", "mysql"])
def test_an_engine_with_no_backup_key_is_told_so_rather_than_tried_as_sql_server(db_type):
    with pytest.raises(restorekey.RestoreKeyError, match="nothing to do on"):
        restorekey.import_key({"db_type": db_type})


def test_an_unknown_engine_is_refused():
    with pytest.raises(restorekey.RestoreKeyError, match="db_type must be sqlserver"):
        restorekey.import_key({"db_type": "db2"})
