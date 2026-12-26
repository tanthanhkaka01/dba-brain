"""``manage-credential`` over MCP - change one login this node keeps.

What a client may count on from this tool, held without a server: each operation runs its own command (rotate-
password, credential-remove, remote-credential-add, smb-credential, seal-ssh-key) with the fields it states; its
description and every field say plainly what they are; its request and its answer are held to their models; a wrong
request is refused before anything runs; a node without a registration certificate refuses it and says how to
register; and a node that switched it off neither lists nor runs it. What its command then does on each engine is
held by that command's own tests.
"""

from __future__ import annotations

import mcp_tool_case as H
import pytest

TOOL = "manage-credential"
#: A request each operation runs with.
REQUESTS = {'rotate-password': {'match': 'x', 'confirm': 'yes', 'reason': "the test's reason"},
            'remove': {'credential_name': 'x'},
            'add-host-login': {'server_id': 'x', 'username': 'x'},
            'add-share-login': {},
            'seal-ssh-key': {'key_file': 'x', 'passphrase_ref': 'x'}}


@pytest.fixture
def node(tmp_path):
    return H.make_node(tmp_path / "data")


@pytest.fixture
def commands(monkeypatch):
    return H.record_commands(monkeypatch)


def test_each_operation_runs_its_own_command_and_answers_success(node, commands):
    H.runs_each_operation(node, commands, TOOL, REQUESTS)


def test_it_says_plainly_what_it_does_and_what_each_field_is():
    H.says_plainly(TOOL)


def test_its_request_and_its_answer_are_each_held_to_a_model():
    H.held_to_models(TOOL, list(REQUESTS))


def test_an_answer_that_breaks_its_model_is_a_failure_and_not_sent_on():
    H.a_broken_answer_fails(TOOL, list(REQUESTS))


def test_a_request_missing_a_required_field_is_refused_naming_it(node, commands):
    H.refuses_a_missing_required_field(node, commands, TOOL, REQUESTS)


def test_a_field_it_does_not_take_is_refused_naming_it(node, commands):
    H.refuses_an_unknown_field(node, commands, TOOL, REQUESTS)


def test_an_operation_it_does_not_have_is_refused(node, commands):
    H.refuses_an_operation_it_does_not_have(node, commands, TOOL)


def test_a_field_of_another_operation_is_refused(node, commands):
    H.refuses_a_field_of_another_operation(node, commands, TOOL, REQUESTS)


@pytest.mark.real_key_gate
def test_without_a_registration_certificate_it_is_refused_saying_how_to_register(node, commands):
    H.refused_without_a_certificate(node, commands, TOOL, REQUESTS)


def test_switched_off_on_the_node_it_is_neither_listed_nor_run(tmp_path, monkeypatch):
    H.refused_when_switched_off(tmp_path, monkeypatch, TOOL, REQUESTS)
