"""A host command given a ``password_ref`` is refused where the host is stated, whatever the environment holds.

``common.cli`` reads no secret store and, since the owner's decision G3.5, no environment: a ref looked up there under
the name a request gave would send any variable of this process - the store's passphrase among them - to the host the
request names. The check on the stated host still asked the environment, so a ref that happened to be a variable passed
it and was refused later, in other words, once the session was being opened.
"""

import pytest

from dbabrain.common import host_ops
from dbabrain.lib.connection_spec import ConnectionSpec, ConnectionSpecError

ACCESS = {"method": "ssh", "host": "db.example", "username": "app"}


@pytest.mark.parametrize("held", [False, True])
def test_a_password_ref_is_refused_whether_or_not_a_variable_has_its_name(monkeypatch, held):
    monkeypatch.delenv("REMOTE_DB_APP", raising=False)
    if held:
        monkeypatch.setenv("REMOTE_DB_APP", "made-up-value")

    with pytest.raises(host_ops.HostOpsError, match="reads no secret store and no environment") as refused:
        host_ops.resolve_stated_host({"access": {**ACCESS, "password_ref": "REMOTE_DB_APP"}}, what="run-cmd")

    assert "made-up-value" not in str(refused.value)


def test_a_password_stated_beside_its_ref_is_the_one_used():
    target = host_ops.resolve_stated_host(
        {"access": {**ACCESS, "password": "made-up-value", "password_ref": "REMOTE_DB_APP"}, "platform": "linux"})

    assert target.host == "db.example"


def test_a_connection_with_no_password_is_told_what_to_give_and_nothing_that_is_not_so():
    with pytest.raises(ConnectionSpecError, match='give "password"') as refused:
        ConnectionSpec.from_json({"db_type": "postgresql", "host": "db.example", "username": "app"})

    assert "environment" not in str(refused.value)
