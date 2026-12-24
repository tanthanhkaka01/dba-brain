"""The assistant's job loads the package that reaches the model when a message waits, and not to find that none does.

Why it matters: the job starts every few seconds and nearly every run finds that nobody wrote. Each of them imported the
``anthropic`` package and made its client first - 1.1 s of CPU of the 1.9 a run took, a third of a CPU of the worker all
day - to use neither. What a run decides must stay what it was: a question is answered in the run that finds it, and a
package that does not load fails the run *before* a message is taken, so it is there for the run after the repair.

A package named ``anthropic`` of the test's own stands on the path: it notes each time it is loaded, and answers.
"""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

from tests.lib.test_the_ai_assistant_answers_in_its_chat_and_keeps_everything import (
    BOT, BOT_ID, CHAT, NOW, OPERATOR, _message, _root, _rows)

from dbabrain.db.ai_assist_store import AiAssistStore
from dbabrain.lib import secret_text
from dbabrain.telegram import ai_assist as job

PACKAGE = '''
import pathlib
with open(pathlib.Path(__file__).parent / "loaded.txt", "a") as said:
    said.write("loaded\\n")
if (pathlib.Path(__file__).parent / "broken").exists():
    raise ImportError("this install of the package is broken")


class APIStatusError(Exception):
    pass


class _Message:
    _request_id = "req_x"

    def to_dict(self):
        return {"model": "claude-sonnet-5-5", "stop_reason": "end_turn", "usage": {"input_tokens": 5, "output_tokens": 5},
                "content": [{"type": "text", "text": "All backups are done."}]}


class Anthropic:
    def __init__(self, **options):
        self.beta = self.messages = self

    def create(self, **params):
        return _Message()
'''


@pytest.fixture
def node(tmp_path, monkeypatch):
    """A node whose assistant answers with its own key, and whose ``anthropic`` package is the test's."""
    sdk = tmp_path / "site" / "anthropic"
    sdk.mkdir(parents=True)
    (sdk / "__init__.py").write_text(PACKAGE, encoding="utf-8")
    monkeypatch.syspath_prepend(str(sdk.parent))
    # Whatever the package's place in this process is, it is put back after the test.
    monkeypatch.setitem(sys.modules, "anthropic", None)
    del sys.modules["anthropic"]
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, "a-throwaway-passphrase-for-this-test-only")
    root = _root(tmp_path / "node", provider="anthropic", model="claude-sonnet-5-5")
    secret_text.set_secret_text(root / "data", "KEY", "sk-ant-secret-value",
                                key="a-throwaway-passphrase-for-this-test-only")
    return SimpleNamespace(root=root, sdk=sdk, loaded=lambda: (sdk / "loaded.txt").exists())


def _run(node):
    sys.modules.pop("anthropic", None)  # each run of the job is a process of its own
    config = SimpleNamespace(store=str(node.root / "store.sqlite"), timezone="+07:00", node_role="worker",
                             telegram=SimpleNamespace(resolved_bot_token="", api_url="", telegram_bot_id=BOT_ID,
                                                      telegram_bot_username=BOT, level_chat_map={"ai_assist": CHAT}))
    return job.run_ai_assist(config=config, config_path=node.root / "config.json", now=NOW)


def test_a_run_that_finds_nobody_wrote_does_not_load_the_package(node):
    answer = _run(node)

    assert (answer["ok"], answer["read"], answer["web_questions"]) == (True, 0, 0)
    assert answer["chat_ids"] == [CHAT], "it asked the assistant's chat, as every run does"
    assert not node.loaded()


def test_a_question_is_answered_in_the_run_that_finds_it(node):
    _message(node.root, 1, OPERATOR, "Which backups are done?")

    answer = _run(node)

    assert node.loaded() and answer["answered"] == 1
    assert _rows(node.root, "SELECT status, answer_text FROM ai_requests") == [
        {"status": "done", "answer_text": "All backups are done."}]


def _ask_in_the_box(node):
    AiAssistStore(str(node.root / "store.sqlite")).ask_on_the_web(
        web_username="lan", web_user_name="Lan", web_user_level=90, page="/report_dba/backup-restore.html", lang="en",
        turn=1, question="Which backups are done?", client_ip="10.0.0.5", user_agent="test",
        asked_at="2026-10-31T05:59:00Z")


def test_a_question_of_the_report_pages_box_is_answered_in_the_run_that_finds_it(node):
    _ask_in_the_box(node)

    answer = _run(node)

    assert node.loaded() and answer["web_questions"] == 1
    assert _rows(node.root, "SELECT status FROM ai_web_questions") == [{"status": "answered"}]


def test_a_package_that_does_not_load_fails_the_run_and_the_question_waits_for_the_next(node):
    """As it did when every run loaded it: the question is not taken, answered as failed, or lost."""
    _message(node.root, 1, OPERATOR, "Which backups are done?")
    (node.sdk / "broken").touch()

    with pytest.raises(ImportError, match="is broken"):
        _run(node)
    assert _rows(node.root, "SELECT * FROM ai_requests") == []

    (node.sdk / "broken").unlink()
    assert _run(node)["answered"] == 1


def test_a_package_that_does_not_load_leaves_the_boxs_question_queued(node):
    _ask_in_the_box(node)
    (node.sdk / "broken").touch()

    with pytest.raises(ImportError, match="is broken"):
        _run(node)

    assert _rows(node.root, "SELECT status FROM ai_web_questions") == [{"status": "queued"}]


def test_a_package_that_does_not_load_takes_no_question_of_the_command_line(node):
    AiAssistStore(str(node.root / "store.sqlite")).initialize()
    (node.sdk / "broken").touch()

    with pytest.raises(ImportError, match="is broken"):
        job.ask_from_cli(config=SimpleNamespace(store=str(node.root / "store.sqlite"), timezone="+07:00",
                                                node_role="worker", telegram=SimpleNamespace(resolved_bot_token="")),
                         config_path=node.root / "config.json", question="What next?", deliver=lambda _text: None)

    assert _rows(node.root, "SELECT * FROM ai_requests") == []


def test_a_node_without_the_package_says_so_whether_or_not_anybody_wrote(node, monkeypatch):
    monkeypatch.setattr(job, "sdk_installed", lambda: False)

    answer = _run(node)

    assert answer["skipped"] is True and "anthropic package is not installed" in answer["reason"]
    json.dumps(answer)
