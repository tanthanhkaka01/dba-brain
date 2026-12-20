"""``db.cli node-status`` says the build this node runs and what dbabrain.dev recorded of it (2.4.0.1, layer 3).

The operator, 2026-12-18: *record the build only* - dbabrain.dev compares the build a node states with the published
release and refuses nothing for it. Recorded and never shown, that word would reach nobody: the node's admin learns a
changed build only from the status report. So the report says three things, each with why when it is not known - the
build measured here, the build the certificate states, dbabrain.dev's verdict on the measured one (and the files that
differ) - and a report that cannot measure, or holds no certificate, says so rather than failing.
"""

from __future__ import annotations

import pytest

from dbabrain.db import data_keys as D
from dbabrain.db import mcp_requests
from dbabrain.db import node_certificate as nc
from dbabrain.db import node_status
from dbabrain.db.store import DbaBrainStore
from dbabrain.lib import build_digest
from dbabrain.lib import node_registration as nr

from tests.lib.test_a_node_certificate_opens_the_premium_features import CertSigner

PASSPHRASE = "the node-status test's passphrase"
MEASURED = build_digest.BuildDigest(digest="c" * 64, version="2.90.02", files=(("dbabrain/a.py", 1, "d" * 64),))


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(build_digest, "_RUNNING", MEASURED)
    made = DbaBrainStore(tmp_path / "store.sqlite")
    mcp_requests.node_id(made)
    return made


def _report(build: dict) -> str:
    return node_status.render({"node_role": "master", "generated_at": "2026-12-18T00:00:00Z", "store": {},
                               "sqlite_path": "-", "apps": [], "build": build}, as_json=False)


def test_a_node_never_registered_says_its_build_and_that_nothing_is_recorded_yet(store):
    build = D.build_report(store, key=PASSPHRASE)

    assert build["measured"] == {"digest": "c" * 64, "version": "2.90.02", "file_count": 1}
    assert build["certificate"] is None and "holds no registration certificate" in build["certificate_why"]
    assert build["recorded"] is None and "said nothing of this build yet" in build["recorded_why"]
    assert "build: cccccccccccc... (2.90.02, 1 files)" in _report(build)


def test_a_changed_build_is_said_with_the_files_that_differ(store, monkeypatch):
    signer = CertSigner()
    monkeypatch.setattr(nr, "SIGNING_PUBLIC_KEYS", signer.keys)
    stated = {"digest": "c" * 64, "version": "2.90.02"}
    nc.hold(store, key=PASSPHRASE, certificate=signer.certificate(node_id=mcp_requests.node_id(store), build=stated))
    D.record_build_answer(store, {**stated, "state": "changed", "why": "2 files differ from dbabrain 2.90.02",
                                  "differing": ["dbabrain/a.py", "dbabrain/b.py"], "differing_count": 2},
                          cert_id="cert-1")

    build = D.build_report(store, key=PASSPHRASE)
    text = _report(build)

    assert build["certificate"] == stated and build["recorded"]["state"] == "changed"
    assert "certificate states: cccccccccccc... (2.90.02)" in text
    assert "dbabrain.dev recorded: changed - 2 files differ" in text
    assert "differing files: dbabrain/a.py, dbabrain/b.py" in text


def test_a_build_not_compared_yet_is_said_as_stated_with_why(store):
    """The Worker records a build as stated; the operator's master compares it later. Until then the report says so -
    never a verdict it does not have."""
    D.record_build_answer(store, {"digest": "c" * 64, "version": "2.90.02", "state": "stated",
                                  "why": "recorded as stated - dbabrain.dev's operator compares it"}, cert_id="cert-1")

    text = _report(D.build_report(store, key=PASSPHRASE))

    assert "dbabrain.dev recorded: stated - recorded as stated - dbabrain.dev's operator compares it" in text


def test_a_build_that_cannot_be_measured_is_said_not_a_failed_report(store, monkeypatch):
    def unmeasurable():
        raise build_digest.BuildDigestError("dbabrain/lib/link.py is a symbolic link")
    monkeypatch.setattr(build_digest, "running", unmeasurable)

    build = D.build_report(store, key=PASSPHRASE)

    assert build["measured"] is None and "recorded" not in build
    assert "build: not measured - dbabrain/lib/link.py is a symbolic link" in _report(build)


def test_a_registration_that_does_not_open_is_said_as_why_the_certificate_is_unknown(store):
    nc.hold(store, key="another passphrase", certificate="dbbr1.x.y")

    build = D.build_report(store, key=PASSPHRASE)

    assert build["certificate"] is None and "does not open with this passphrase" in build["certificate_why"]
