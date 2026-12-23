"""Every MCP tool operation's models hold what a real call answered (2.7.0.27, ORD 566).

Before an answer leaves the node, ``lib.mcp_answers.held`` holds it to its operation's models in the reference
(``lib.models.MCP_ANSWERS``): an answer that succeeded and is not one of them is sent as a failure. That is only
right if the models describe what the commands really answer - a model written from the code alone, one field
short, would turn every real success of its operation into a failure the day it ships, and a model too loose would
let an answer the reference never declared go out unchecked.

So the models are held against answers a real node gave: one call to each operation that only reads, made through
the DBA Brain connector on 2026-12-21, its answer saved in ``tests/fixtures/mcp_live_answers/<operation>.json`` (a
space in the operation's name is ``__`` in the file's), the estate's names replaced by the suite's pseudonyms, long
lists cut to three items and long text to a few words - every key, type and null as the node sent it. Each sample:

* is held unchanged - its operation's models take it as it is;
* turns into a failure naming the key, when one key no model declares is added at the top or inside its ``data``.

An operation with no sample is named below with the reason it has none: it changes something, so no call was made
to sample it, or a read the live node could not answer. A new operation is sampled, or named there, in the pass that
adds it.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest

from dbabrain.lib import mcp_answers, models
from dbabrain.lib import mcp_tools as M

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mcp_live_answers"
#: The key the tests add: declared by no model, so every model refuses it.
UNDECLARED = "a_key_no_model_declares"

CHANGES = "changes something (marked destructive): no call was made only to sample its answer"
#: A run that starts work on a server or a host: never started only to sample its answer.
RUNS = "starts work on a server or a host (marked destructive): never started only to sample its answer"

#: Each operation with no live sample, and why it has none.
NOT_SAMPLED: dict[str, str] = {
    **{key: CHANGES for key in (
        "manage-app-command set", "manage-config encrypt-secrets", "manage-config lift-example",
        "manage-config remove-entry", "manage-config standardize-names", "manage-config upgrade",
        "manage-credential add-host-login", "manage-credential add-share-login", "manage-credential remove",
        "manage-credential rotate-password", "manage-credential seal-ssh-key", "manage-host install-updates",
        "manage-host restart-host", "manage-host restart-service", "manage-host start-service",
        "manage-host stop-service", "manage-instance add", "manage-instance remove",
        "manage-instance remove-from-report", "manage-instance set-active", "manage-job disable", "manage-job start",
        "manage-lab-database create", "manage-lab-database move", "manage-metric set-env",
        "manage-metric set-severity", "manage-metric switch", "manage-sql-task add-command",
        "manage-sql-task add-target", "manage-staging finish", "manage-staging prepare", "delete-files empty-folders",
        "delete-files share-file", "delete-files stray-file", "delete-files verified", "kill-session", "shrink-log",
        "apply-patch", "run-sql-write", "import-config", "create-tool-root", "request-key",
        "encrypt-file", "send-file archive", "send-file file", "copy-files direct", "copy-files relay",
        "copy-instance-metadata export", "copy-instance-metadata replay", "copy-schema", "export-config",
        "build-showcase", "build-inventory-summary")},
    **{key: RUNS for key in ("run-backup start", "run-backup stop", "run-restore entry", "run-cmd",
                             "run-sql-script")},
    # Reads the live node could not answer on 2026-12-21.
    # The live command refused its own answer on 2026-12-21; fixed in 2.7.0.27 and held by
    # tests/common/test_an_agent_reads_a_table_and_a_plan_before_it_writes_a_query.py - sampled once it is deployed.
    "read-instance errorlog": "the live node's db-activity answered log_number and search undeclared (fixed in "
                              "2.7.0.27: output_db_activity declares them)",
    "read-object table": "the live node's table-info answered reserved_mb as text ('13.5') (fixed in 2.7.0.27: "
                         "answered as a number)",
    "list-files share-folder": "a share is listed with a login stated in the request, password included - no "
                               "secret is asked for to make a sample",
    "check-config secret-literals": "the live node holds no passphrase (its daemon's broker does), so the scan "
                                    "refuses before it reads a file",
    "check-instance metadata": "it compares an instance with a bundle copy-instance-metadata export writes, and "
                               "no bundle was written to sample it",
    "check-instance patch-precheck": "it answered only as a failure on both instances asked (a Linux host has no "
                                     "cumulative-update path; the Windows one is blocked by stale backups and a "
                                     "pending reboot) - a failure is not held to the models",
}


def _documents() -> dict[str, dict[str, Any]]:
    documents = {}
    for path in sorted(FIXTURES.glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        documents[path.stem] = document
    return documents


DOCUMENTS = _documents()
SAMPLES = [(document["operation"], number, sample)
           for document in DOCUMENTS.values() for number, sample in enumerate(document["samples"])]
SAMPLED = {key for key, _number, _sample in SAMPLES}
IDS = [f"{key}#{number}" for key, number, _sample in SAMPLES]
WITH_DATA = [(key, number, sample) for key, number, sample in SAMPLES if isinstance(sample["answer"].get("data"), dict)]
WITH_DATA_IDS = [f"{key}#{number}" for key, number, _sample in WITH_DATA]


def _refused_naming(key: str, answer: dict[str, Any]) -> None:
    sent = mcp_answers.held(key, answer)
    assert sent["success"] is False
    # read-store's answers carry no operation: the failure names the one that ran.
    assert sent["operation"] == (answer.get("operation") or key)
    assert UNDECLARED in sent["error"]


def test_there_are_live_samples_to_hold():
    assert len(SAMPLED) >= 30


@pytest.mark.parametrize(("stem", "document"), DOCUMENTS.items(), ids=list(DOCUMENTS))
def test_each_sample_file_is_named_for_its_operation(stem, document):
    assert stem == document["operation"].replace(" ", "__")
    assert document["operation"] in models.MCP_ANSWERS


@pytest.mark.parametrize(("key", "number", "sample"), SAMPLES, ids=IDS)
def test_each_sample_says_the_day_and_the_call_that_made_it(key, number, sample):
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", sample["called_on"])
    tool, _, value = key.partition(" ")
    call = sample["call"]
    assert call["tool"] == tool
    spec = M.TOOLS[tool]
    request = call["arguments"] if spec.kind == "store" else call["request"]
    assert isinstance(request, dict)
    if spec.field:
        assert request[spec.field] == value


@pytest.mark.parametrize(("key", "number", "sample"), SAMPLES, ids=IDS)
def test_a_live_answer_is_sent_unchanged_by_its_operations_models(key, number, sample):
    answer = sample["answer"]
    assert answer.get("success") is not False, "a failure is never held - a sample is an answer that succeeded"
    assert mcp_answers.held(key, copy.deepcopy(answer)) == answer


@pytest.mark.parametrize(("key", "number", "sample"), SAMPLES, ids=IDS)
def test_a_live_answer_with_a_key_no_model_declares_is_sent_as_a_failure_naming_it(key, number, sample):
    _refused_naming(key, {**copy.deepcopy(sample["answer"]), UNDECLARED: "x"})


@pytest.mark.parametrize(("key", "number", "sample"), WITH_DATA, ids=WITH_DATA_IDS)
def test_a_live_answer_whose_data_has_a_key_no_model_declares_is_sent_as_a_failure_naming_it(key, number, sample):
    answer = copy.deepcopy(sample["answer"])
    answer["data"][UNDECLARED] = "x"
    _refused_naming(key, answer)


def test_every_operation_has_a_live_sample_or_a_reason_it_has_none():
    assert sorted(set(models.MCP_ANSWERS) - SAMPLED - set(NOT_SAMPLED)) == []


def test_an_operation_is_either_sampled_or_excused_never_both():
    assert sorted(SAMPLED & set(NOT_SAMPLED)) == []


def test_every_operation_excused_from_a_sample_is_one_the_node_has():
    assert sorted(set(NOT_SAMPLED) - set(models.MCP_ANSWERS)) == []
    assert all(reason.strip() for reason in NOT_SAMPLED.values())
