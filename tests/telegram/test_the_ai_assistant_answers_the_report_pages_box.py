"""The assistant's job answers the report pages' corner box, and keeps all of it (2.1, 1.569).

The operator, 2026-12-11: *attach the AI Q&A to the report pages, keep the name, keep full
logs.* The console never runs the assistant - it holds no key, no limits, no tools, and never starts a
process - so a question asked in the box is a row (``ai_web_questions``) the job takes and answers like a
Telegram message. What has to hold:

* the answer is written back on the reader's row, where the console waits for it, and nothing is queued
  for Telegram - the reader is not in any chat;
* everything a chat question keeps is kept: the request with its question, answer, tokens and cost, every
  call to the model, every tool run - under the reader's console account, ``web:<username>``;
* the box's "New chat" (its talk starting again) is a new conversation, and its next question continues it;
* a question is taken once, whatever runs the job twice, and one the console withdrew is never answered;
* a reader who has spent the box's month is told so on the row - with no call to the model;
* with the box switched off (``web_min_level`` null) the job leaves the rows alone.
"""

from __future__ import annotations

from tests.lib.test_the_ai_assistant_answers_in_its_chat_and_keeps_everything import NOW, Model, _root, _rows, _run

from dbabrain.db.ai_assist_store import AiAssistStore
from dbabrain.lib import ai_assist as A


def _ask(root, question, *, username="lan", turn=1, page="/report_dba/backup-restore.html"):
    return AiAssistStore(str(root / "store.sqlite")).ask_on_the_web(
        web_username=username, web_user_name=username.title(), web_user_level=90, page=page, lang="en",
        turn=turn, question=question, client_ip="10.0.0.5", user_agent="test", asked_at="2026-10-31T05:59:00Z")


def _question(root, question_id):
    return AiAssistStore(str(root / "store.sqlite")).web_question(question_id)


def test_a_question_in_the_box_is_answered_on_its_row_and_every_step_is_kept(tmp_path):
    root = _root(tmp_path, telegram_chat=[], private_chat_enabled=False)
    asked = _ask(root, "Which backups failed last night?")
    model = Model()
    counts = _run(root, model)

    assert counts["web_questions"] == 1
    row = _question(root, asked)
    assert row["status"] == "answered" and row["answer_text"].startswith("Mọi thứ ổn.")
    assert row["taken_at"] and row["answered_at"]
    request = _rows(root, "SELECT * FROM ai_requests")[0]
    assert row["ai_request_id"] == request["ai_request_id"]
    assert request["chat_id"] == request["user_id"] == A.WEB_PREFIX + "lan"
    assert request["question"] == "Which backups failed last night?" and request["status"] == "done"
    assert request["cost_usd"] > 0 and request["total_tokens"] > 0
    assert len(_rows(root, "SELECT * FROM ai_api_calls")) == 2
    assert _rows(root, "SELECT tool_name FROM ai_tool_runs") == [{"tool_name": "read-store"}]
    # The reader is in no chat: nothing for the bot to send.
    assert _rows(root, "SELECT COUNT(*) AS n FROM telegram_send_messages")[0]["n"] == 0
    # The model is told where the question was asked, and by whose console level.
    context = request["context_text"]
    assert "corner box of dbabrain's report pages" in context and "/report_dba/backup-restore.html" in context
    assert "web console level 90" in context
    assert "<dbabrain_context>" in model.calls[0]["messages"][-1]["content"][-1]["text"]


def test_the_box_starting_again_is_a_new_conversation_and_its_next_question_continues_it(tmp_path):
    root = _root(tmp_path)
    _ask(root, "first?", turn=1)
    _run(root)
    _ask(root, "and then?", turn=2)
    _run(root)
    _ask(root, "a new talk?", turn=1)
    _run(root)
    requests = _rows(root, "SELECT ai_conversation_id FROM ai_requests ORDER BY ai_request_id")
    first, second, third = (row["ai_conversation_id"] for row in requests)
    assert first == second and third != first
    closed = _rows(root, f"SELECT closed_reason FROM ai_conversations WHERE ai_conversation_id = {first}")
    assert closed == [{"closed_reason": "new"}]


def test_a_question_is_answered_once_and_a_withdrawn_one_never(tmp_path):
    root = _root(tmp_path)
    store = AiAssistStore(str(root / "store.sqlite"))
    answered = _ask(root, "once?")
    withdrawn = _ask(root, "too late?", username="minh")
    assert store.withdraw_web_question(withdrawn, reason="not taken within 300 s")
    assert _run(root)["web_questions"] == 1
    assert _run(root)["web_questions"] == 0
    assert len(_rows(root, "SELECT * FROM ai_requests")) == 1
    assert _question(root, answered)["status"] == "answered"
    assert _question(root, withdrawn)["status"] == "expired"
    # Taken is a claim: a second taker is refused.
    third = _ask(root, "mine?", username="hoa")
    assert store.take_web_question(third) and not store.take_web_question(third)


def test_a_reader_past_the_boxs_month_is_told_so_without_a_call_to_the_model(tmp_path):
    root = _root(tmp_path, web_user_budget_usd_month=0.0)
    asked = _ask(root, "anything?")
    model = Model()
    _run(root, model)
    row = _question(root, asked)
    assert model.calls == []
    assert row["status"] == "failed" and row["answer_text"]
    assert _rows(root, "SELECT status FROM ai_requests") == [{"status": "blocked"}]


def test_with_the_box_switched_off_the_job_leaves_its_rows_alone(tmp_path):
    root = _root(tmp_path, web_min_level=None)
    asked = _ask(root, "anyone?")
    counts = _run(root)
    assert "web_questions" not in counts
    assert _question(root, asked)["status"] == "queued"


def test_a_question_a_dead_run_had_taken_is_closed_and_not_left_as_running(tmp_path):
    from datetime import datetime, timedelta, timezone

    root = _root(tmp_path)
    store = AiAssistStore(str(root / "store.sqlite"))
    asked = _ask(root, "how full is the disk?")
    assert store.take_web_question(asked)

    assert _run(root)["web_closed_stale"] == 0, "a run that is still at it is left to answer"
    assert _run(root, now=datetime.now(timezone.utc) + timedelta(days=1))["web_closed_stale"] == 1

    row = _question(root, asked)
    assert row["status"] == "failed" and "ended before it answered" in row["reason"]
