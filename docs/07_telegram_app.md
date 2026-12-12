# Telegram App

## Purpose

The Telegram App sends pending queue rows through the Telegram Bot API, saves updates, and processes bot commands.

## Package / Files

- `dbabrain/telegram/` - the support commands are `command_processor.py` (the claim, the dispatch and the conversation loop) over modules split out of it on 2026-10-03, in import order: `command_base.py` (the command record, its error, the dispatch log, masking), `command_replies.py`, `command_permissions.py` (levels, who may run what, the refusal), `command_cli.py` (a `cli_execute` action: argv, the request finished from this app's data, the result parsed and masked), `command_conversation.py` (prompts, answers, workflow state), `command_background.py` (a background run started, watched and judged complete), `command_listing.py` and `command_sql.py` (the built-in actions). `command_processor` re-exports every name; a test replaces a collaborator with `conftest.patch_telegram`, which reaches every module that binds it
- `data/telegram_groups.json`
- `data/telegram_users.json`
- `data/bot_telegram.json`
- `data/telegram_support_commands.json`
- `data/telegram_support_commands.md`
- `assets/sql_telegram_commands/`
- `data/telegram_config.json` (Telegram settings; `config.json` points to it via `telegram_config_file`)
- `data/ai_assist.json` (the AI assistant - [below](#the-ai-assistant-0340))

## Runtime Tables

- Reads/writes `telegram_send_messages`.
- Writes `telegram_messages`.
- Writes/updates `telegram_command_messages`.
- Reads/writes `telegram_conversation_states`.
- Writes `telegram_workflow_steps` — one row per **asked** step: the prompt, the options offered,
  the answer, and which step of a run is live. See [Back, Skip and Cancel](#back-skip-and-cancel-2026-09-09).
- Reads/writes `telegram_background_tasks` (in-flight background `cli_execute` process tracking).
- Reads/writes the AI assistant's five tables - `ai_conversations`, `ai_requests`, `ai_messages`,
  `ai_api_calls`, `ai_tool_runs` (`dbabrain/db/ai_assist_store.py`).

## Config Files

`data/telegram_config.json` controls Telegram enablement, API URL, timeout, bot token resolution, the group file path, and `level_chat_map` — routes that cannot be declared as a group (a private DM has a positive chat_id) plus any override of the group file; `config.json` only references it via the `telegram_config_file` key. A level routes iff it has a chat there or in the group file: no separate allow-list (the old `alert_levels` key is ignored). `data/bot_telegram.json` can provide bot identity and token secret references. `data/telegram_groups.json` maps notify levels to active chat IDs. `data/telegram_users.json` and `data/telegram_support_commands.json` control command permissions.

`data/telegram_support_commands.md` describes the commands for a reader; its first block is held to the json by a test. The bot executes from `data/telegram_support_commands.json`, and since 0.39.0 its "/" menu is set from it too (each command's `menu_description`, `telegram set-menu` - below), never pasted from the md file.

## Data Flow

Outgoing flow: app/report/command processor inserts `telegram_send_messages` with `send_status = 0` -> `send-queue` sends via Telegram Bot API -> row becomes sent or failed. `send-queue` reads a limited pending set for ordering, then calls `send-one` behavior per `send_tlgmsg_id`: mark one row processing, send one Telegram message, then mark only that row sent or failed. Do not send a whole list of messages and then update statuses in one batch.

A reply goes out even when the message it quotes is gone (2026-10-03): `send_message` and
`send_document` set `allow_sending_without_reply` beside `reply_to_message_id`. The bot deletes a
typed password from the chat and a member may delete their own command; Telegram then refused
the whole reply (*400: message to be replied not found*) and the next question or the result
never arrived - 64 replies on the 0.26 soak store.

Severity emoji: `dbabrain.telegram.api.send_message` prefixes every outgoing body with one symbol so an alert is not missed in a wall of text - `▶️` started, `✅` success, `❌` failed, `⚠️` warning, `⏳` running, `🚨` critical/aborted. Producers never write the emoji into the text; they declare **what the message is** and the symbol is applied once at send time (`dbabrain/telegram/severity.py`). A message that already leads with a status emoji (the SLA report writes its own) keeps it - tagging never stacks.

**`telegram_send_messages.message_type`** is that declaration: `started`, `success`, `failed`, `warning`, `running`, `critical`, or `plain`. Three states, and the difference between the last two matters:

| Stored | Meaning | Send layer |
| --- | --- | --- |
| one of the six | the producer says what this is | that emoji |
| `plain` | the producer says it carries **no** status (a command reply, a listing, a prompt) | no emoji, **and the header guess is switched off** |
| `NULL` | nobody said | falls back to reading the header |

`plain` is a statement, not an absence. A listing whose body happens to contain "error" or "running" would otherwise be tagged ❌ or ⏳ by a header rule that was never meant to judge it.

> **The column has to be in the SELECT.** `insert_telegram_send_message` wrote `message_type`, but
> `fetch_telegram_send_message` / `fetch_pending_telegram_send_messages` did not list it, so every
> row arrived at the send layer declaring nothing and silently fell back to the header guess — the
> whole table above was dead. It surfaced as the `/spbot_add_sql` schedule prompt going out as
> "❌ Schedule? ..." merely because its text contains the word "timeout", and it also meant the
> `[part 2/2]` report continuations this mechanism exists to tag were still going out bare.
> `row_value()` returns `None` for a missing column instead of raising (so an un-migrated store
> still delivers), which is why nothing failed loudly. Regression test:
> `tests/telegram/test_telegram_severity_emoji.py::test_a_queued_row_keeps_its_declared_message_type_when_it_is_read_back`.

Every app queues through **`dbabrain.db.queue_message.queue_message`**, which writes the row in the app's own process (0.25.0: it no longer starts `db.cli` for it) - one entry point, so the vocabulary cannot fork per app. It and the CLI below take **one path from a request to a row**, `dbabrain.db.telegram_queue.queue_from_request`: the store (the caller's, the request's `store` block, or `config.json`'s), the eleven fields, and the type through `queue_telegram_message` - so a script's message is stored exactly as an app's. Callers rarely hold a display type; they hold a `level` (`logging`/`warning`/`error`/`critical`) and often a `phase` (`START`/`END`/`ERROR`) or a status, and `message_type_for()` maps those once. `DbaBrainStore.insert_telegram_send_message` stays public for the store's own use and for tests; application code should not call it directly.

Two rules decide the mapping, and both exist because of a way it went wrong:

* **Phase before level**, because level cannot separate a start from a success - both are `logging`.
* **A loud level still overrules an optimistic phase.** `phase=END, level=error` is a run that finished by failing: it reports ❌, never ✅.

`logging` maps to **`plain`**, not to nothing. A producer routing at logging level has *said* this is routine; leaving it unset would mean "nobody knows" and send the layer back to guessing. That gap is why every routine report initially stored `NULL`.

The status words each app actually concludes with are mapped centrally - `done`/`OK`/`PASSED` → success, `error`/`FAILED` → failed, `AT_RISK` → warning, `NO_DATA` → warning (an SLI that could not be computed is not a pass), `ABORTED` → critical. Adding a producer means adding its vocabulary to `_PHASE_TYPES`, not inventing a private mapping in that app. The notify-level words are also accepted as declared types (`error`→failed, `warn`→warning, `logging`→plain), since that is the vocabulary the rest of the config uses.

**CLI** - for a shell script, a scheduled command, or another language. The request is a JSON object, inline, as `@file`, or on stdin, matching `run-sql`:

```bash
python -m dbabrain.db.cli queue-telegram-message \
  '{"chat_id": "-1001234567890", "text": "RESTORE FAILED on ACME-...", "message_type": "failed"}'

echo '{"chat_id": "-100...", "text": "Daily summary", "level": "logging"}' \
  | python -m dbabrain.db.cli queue-telegram-message -
# -> {"ok": true, "send_tlgmsg_id": 14426, "message_type": "plain"}
```

It echoes the type that was **stored**, so a caller passing a level or a status sees what it resolved to instead of reading the row back. Fields: `chat_id` and `text` (required), then `message_type` or any of `level`/`phase`/`status`, plus `note`, `source_type`, `source_id`, `reply_message_id`, `metadata`. A JSON object rather than flags because a message body carrying quotes, newlines or a leading dash survives it without shell quoting games.

The column is nullable and was never backfilled, so existing rows and any not-yet-migrated producer keep the header heuristic. That heuristic remains the fallback only - it is why a report's `[part 2/n]` continuation chunks used to go out untagged (they start mid-body with no header), which storing the level for every chunk fixes.

Incoming flow: Telegram `getUpdates` -> `telegram_messages` -> command prefix sync into `telegram_command_messages` -> permission/action processing -> optional SQL/CLI execution -> reply rows in `telegram_send_messages`. Command processing follows the same per-row rule: `process-commands` reads pending rows for ordering, then calls `process-one-command` per `telegram_command_message_id` and updates `command_status` for that single command message only.

## Long messages are split, never cut (2026-08-13)

Telegram rejects a body over 4096 characters, and dbabrain used to answer that by clipping in four
different places: the SQL task table stopped at 20 rows with `… N more row(s)`, `ops_status` cut at
3880 with `... (truncated)`, `backup_restore.events` cut its JSON payload at 3900, and
`send_message` chopped whatever was still too long. Only the metrics reports split properly, into
`[part i/n]` chunks.

All of it is now one implementation, `dbabrain/lib/telegram_text.py`, and it **splits**:

- `send_message` applies it to every outgoing body, so **every producer inherits it** — nothing has
  to know about the limit.
- Clipping is the wrong trade because the reader cannot tell whether what they needed was in the
  part that got dropped, and usually it was: the rows falling off a `/spbot_run_sql_task` result
  were the rows somebody ran the task to see.
- How much output is reasonable is **the query's** business (`TOP` / `LIMIT` in the SQL), not the
  transport's — it cannot know which half matters.

Two details that are load-bearing:

- **Split happens before decoration.** The severity emoji goes in front of the `[part i/n]` marker,
  and `telegram_severity` reads that marker to tell a first chunk from a continuation — a
  continuation starts mid-body where "running" is a column in a lock dump, not a status.
- **The reply quote goes on the first part, buttons on the last**, and the queue row records the
  *first* part's `message_id`, so a reply quotes where the output starts rather than its tail.

A producer that needs the seams in specific places still calls `split_telegram_message` itself —
the metrics reports do, because each chunk is queued as its own row and so carries its own level.
If a later part fails to send, `send_queue` retries the whole row and re-sends the parts that
already landed; duplicated output on a rare failure beats a result with a silent hole in it.

## Telegram's own rate limit (2026-09-16)

Splitting a body creates the burst that the limit refuses. On 2026-09-09 the hourly warning report
went out as a dozen-plus messages at once, Telegram answered **HTTP 429**, and the parts that met
it ended at `send_status = -1`. Nothing was wedged and nothing retried for ever, so every pass
condition read clean — and the failure reached **no log file at all**. The only record was
`metadata_json` on the row.

A 429 is Telegram asking for a pause, not refusing the message, and it says for how long in
`parameters.retry_after`. Three things follow from that:

- **It is its own error.** `TelegramRateLimited` carries the interval. As an ordinary
  `RuntimeError` it went through the queue's retry loop — immediate, three times — which spent
  every attempt inside one second and then marked the row failed, over a limit that had asked for
  a two-second pause.
- **The parts of one body are paced** (`PART_PAUSE_SECONDS`), because the limit is roughly 20
  messages a minute to one group and an unpaced dozen is over it before the first is read. A part
  that is still refused waits the interval and is retried, up to `MAX_RATE_LIMIT_WAIT_SECONDS` —
  past that it goes back to the queue, since a send layer asleep longer than the daemon's cycle
  is indistinguishable from a hang.
- **A rate-limited row returns to `send_status = 0`**, not to a terminal `-1`, and it comes back
  *as itself*: `reset_telegram_send_message_pending` merges its failure note into the row's
  metadata instead of replacing it, or a re-queued document row would lose `document_path` and go
  out next cycle as a plain message.

Either way it is **logged** — a warning for a deferral, an error for a refusal. A message nobody
received is a message that did not happen, and it belongs where an operator reads failures.

**Chats are sent side by side, a chat's own rows in order (0.25.0).** A pass sends to up to
`send_threads` chats at once (10, from `telegram_config.json`); within a chat each row is marked,
sent and updated before the next is touched (rules R29), so a chat's messages arrive in the order
they were written. One chat at a time, a pass through a backlog in six chats sent 30 rows at
~1.3 s each - a fresh HTTPS call to Telegram and three store round trips - and took ~40 s; the bot
reads its commands once per pass, so a `/spbot_self_status` reply took a minute (2026-09-29).

**A pass stops starting messages at half of the workflow's own timeout.** The daemon kills the
Telegram workflow at its `time_window.timeout` in `app_commands.json` (300 s) and states that number
to the process in `DBABRAIN_APP_TIMEOUT_SECONDS` (`dbabrain/lib/app_timeout.py`); the pass takes
`SEND_BUDGET_RATIO` (0.5) of it, counted from the process start, so the commands the workflow ran
first count too. Past it no chat starts another row, and the rest stay at `send_status = 0` for the
next pass, in order. Run by hand there is no timeout and no budget. The fixed 180 s
`SEND_BUDGET_SECONDS` of 0.24.0 was dropped in 0.25.0's first candidate, and with it the margin: the
daemon then killed passes mid-row.

**A row a killed pass left in flight comes back.** `send_status = 2` means a pass holds the row, and
nothing else ever moved it on - so a pass killed mid-row lost that message without a word. Each pass
first puts back rows in flight for longer than `STALE_IN_FLIGHT_SECONDS` (900 s) or twice the
timeout, whichever is longer. Telegram may already have had such a row: one possible duplicate,
much later, is the price of never losing one. `send_date` on a row in flight is when it went in.

**Recording a delivered message is never a reason to send it again.** The store write that marks a
row sent is outside the send's retry: it is retried on its own, and if the store still refuses, the
row is left in flight and logged at error level.

**A chat that fails a pass costs only itself.** Its error is logged and counted (`errors`); every
other chat's counts and any pause Telegram imposed are kept.

## Every chat gets its own share of a pass (0.25.0)

**A pass takes the oldest `send_per_chat` rows of each chat (5, from `telegram_config.json`), every
chat in turn** - each chat's oldest first, then each chat's second - and it runs every second. Until
0.25.0 it took the oldest 50 rows of the whole queue. On 2026-09-28 six failing lab drills sent
~3,600 messages an hour into one group, which Telegram drains at ~1,250 an hour. Every other chat
waited behind that group's backlog, the bot's replies to `/spbot_self_status` included: they were
created, then queued behind ~46,000 lab alerts.

**A 429 pauses that chat, not the pass.** The row goes back to `send_status = 0` unchanged and the
pass moves on to the next chat without sleeping. The chat's pause (Telegram's `retry_after`) is kept
in `runtime/telegram_chat_pauses.json` for the passes that follow - each pass is a process of its
own - and the chat is left alone until it is over. A message's *first* part is handed back that way,
since nothing of it has been sent; a later part still waits, because part of the body has landed.
Sleeping out a 429 inside the pass is what grew it from 11.5 s to 143.5 s on average during that
flood, and the bot reads its commands once per pass.

`send-one` still waits a limit out: it is a person sending one row.

**A document's 429 is a pause too.** `sendDocument` answered it as a plain error until 0.25.0, so a
report file met three immediate retries and a terminal `send_status = -1` - the fault messages lost
on 2026-09-09, never fixed for documents.

## Three things that no longer go missing (0.26.0)

**A document's caption has 1024 characters, not 4096.** A longer one - a SQL task's workbook carries
its whole status block, error text included - was refused with HTTP 400, retried three times, and the
file was never delivered. The caption is now the leading lines, cut inside the limit with *[full text
in the next message]*, and the whole text follows as an ordinary message
(`lib/telegram_text.document_caption`, review 0.25.0 B1.1). That text is a second call, and it
failing never sends the file again: the row remembers the document (`document_delivered`,
`document_message_id` in its metadata), a rate limit hands the row back to the send pass like any
other, and the next pass sends only the text, from the part the limit stopped. A text that fails
outright leaves the row failed with *the document was delivered; the text that follows it was not*.

**A background task is known by its PID and its start time.** The poller looked at a detached command
by PID alone, and a PID is reused once its process ends - soon, in a container whose PIDs restart
low. It waited out the timeout on a stranger and then killed it. Now the exit-code file is read first
(it exists: the task finished), the process start time recorded at launch (`pid_started`,
`lib/process_liveness.process_start_marker`) must match before the PID is believed or killed, and a
timeout stops the wrapper **and** the command under it - `killpg` on POSIX, `taskkill /T` on Windows -
where it used to kill the wrapper and leave the command running (review 0.25.0 B1.6).

**An interrupted command is never run a second time.** A command message whose claim went stale - its
pass was killed mid-run, by a restart or by the workflow's own timeout - used to be re-opened and run
again fifteen minutes later with nobody asking, `/spbot_kill_spid` and `/spbot_restart_server`
included. It is closed now (`command_status = -1`, *Interrupted before it finished; not run again*)
and its sender is told to check whether it took effect and send it again (review 0.25.0 B3.1).

**A rate limit on a later part resumes there.** A 429 that outlasted the wait on part 3 of a long message
put the row back in the queue, and the next pass started again at part 1 - the chat saw parts 1 and 2
twice. The row now records `parts_delivered` and the next pass sends from the next part; a failed row
keeps its metadata (`document_path`, `reply_markup`) with `fail_text` merged in (review 0.25.0 B1.2, B3.2).

**The routing files take turns.** `telegram_groups.json` and `telegram_users.json` are written by the
workflow every second and by `group-add` / `group-level` / `user-level`. Each holds the file's lock
(`<file>.lock`, `lib/file_lock.py`) from its read to its write - the workflow both files, groups first -
so an operator's change is no longer overwritten by a workflow pass that read the file before it
(review 0.25.0 F8.2).

## When the road to Telegram fails (1.2.0)

Read on the worker on 2026-11-26: in 14 days the bot's run failed 835 times because Telegram could not be
reached - its gateway answered HTTP 502 (484), a read timed out (184), a connection was reset (95), a TLS
handshake timed out (61) - and in 30 days 69 queued messages were marked `send_status = -1` for it and never
sent. A read timing out and a connection closed without a response were not even wrapped: they came out of
`response.read()` as bare errors.

- **`api.TelegramUnreachable`** (an `errors.Unreachable`) is what a 5xx, a timeout, a reset, a TLS failure or a
  connection closed mid-response raises, around the request only - a document missing on disk is not one. A
  4xx is still a refusal (`OperationFailed`), a 429 still `TelegramRateLimited`.
- **The row goes back to the queue** at the first such failure, with `last_fail_text` and the parts it had
  delivered, as a 429 does - no further attempt against the same road, never `-1`. A read that timed out may
  have reached the chat, so the message can arrive twice: the price of never losing an alert.
- **The pass starts no other row** once one chat met it (they share the one way out); the counts say
  `unreachable`.
- **`getUpdates` failing does not stop the pass**: the commands already stored are answered and the queue is
  sent, and the offset stays where it was, so the next pass fetches the same updates.
- **`run-workflow` / `save-updates` end as a state** (`skipped`, *Telegram not reached this pass*, exit 0) when
  the road or a rate limit stops them - an error cost the bot the daemon's retry interval each time.

Held by `tests/telegram/test_a_message_outlives_telegram_being_unreachable.py`.

## How to Run

```powershell
python -m dbabrain.telegram.cli --config config.json get-updates --limit 20
python -m dbabrain.telegram.cli --config config.json save-updates --limit 20
python -m dbabrain.telegram.cli --config config.json save-commands
python -m dbabrain.telegram.cli --config config.json process-commands --limit 50
python -m dbabrain.telegram.cli --config config.json process-conversations --limit 50
python -m dbabrain.telegram.cli --config config.json send-queue
python -m dbabrain.telegram.cli --config config.json send-one --send-tlgmsg-id 1
python -m dbabrain.telegram.cli --config config.json run-workflow
python -m dbabrain.telegram.cli --config config.json bot-info
python -m dbabrain.telegram.cli --config config.json group-level --group "<title or id>" --level warning --allow-command 1
python -m dbabrain.telegram.cli --config config.json user-level --user @someone --level 100
python -m dbabrain.telegram.cli --config config.json command-level --bot-command spbot_add_sql --level 100
python -m dbabrain.telegram.cli --config config.json command-level --shipped --dry-run
```

**Discovering is not deciding.** Intake records every group and every sender it sees, and records
each one inert: a group with no `notify_level` and `allow_command: 0`, a user at `user_type: 0`. The
two `*-level` commands are the step that decides what each is for, instead of hand-editing files the
running intake rewrites every second. A command with `command_type` N runs in a private chat for a
user at level N or above, and in a group only when the group's `allow_command` *and* the user are at
N or above (`commands.can_run_command`); 0 is the public tier.

- `group-level` accepts a title substring when it names exactly one group — "Errors" matching both
  "Errors" and "SQL Errors" is refused rather than resolved to the first.
- `user-level` (2026-09-11) accepts the numeric id or the exact username, with or without `@`, and
  **no substring**: a level is a permission. Written after a new node answered its operator's own
  `/spbot_self_status` with "Permission denied (user_type=0)" four times, with no command to fix it.
- `command-level` (2026-10-03) sets a bot command's own level, `command_type` in
  `telegram_support_commands.json` - the third number of the gate above. `--bot-command` is the
  exact name, with or without `/`; `--level` 0 is public and `-1` switches the command off.
  `--shipped` takes this version's level instead of a typed one and **only ever raises**: for the
  named command, or for every command the file holds below the shipped level; `--dry-run` lists
  them. It needs no bot token. A node's file is used as written - the file is the truth - so a
  node filled from another node's bundle keeps that node's levels, and `upgrade-config` leaves
  them alone because a level is the operator's value: the 0.26 soak node ran `/spbot_add_sql` at
  10 where this version ships 100, with a warning in the log and a hand-edit as the only fix.

`enabled` in `telegram_config.json` gates **alerts** to groups, not the bot: once a token is stored
the bot answers commands whatever it says. **`init` writes it `true`** (since 2026-09-11): shipping it
false made storing the token and turning alerts on two steps, and a node that had done only the first
answered commands while sending no alert — which read as broken. It cannot send early: with no token
the app skips, and with no group level nothing routes. Set it `false` to mute alerts.

Validate command JSON and run focused tests:

```powershell
python -m json.tool data/telegram_support_commands.json
pytest tests/telegram/test_telegram_command_permissions.py
```

## Useful Manual Queries

```sql
SELECT send_tlgmsg_id, row_ins_date, tlgchat_id, send_status, send_date, message_id, note
FROM telegram_send_messages
ORDER BY row_ins_date DESC, send_tlgmsg_id DESC
LIMIT 50;

SELECT telegram_command_message_id, message_date, chat_id, user_id, command_payload, command_status, process_note
FROM telegram_command_messages
ORDER BY message_date DESC, telegram_command_message_id DESC
LIMIT 50;

SELECT state_id, chat_id, user_id, command_text, state_key, status, created_at, updated_at
FROM telegram_conversation_states
ORDER BY created_at DESC, state_id DESC
LIMIT 50;

SELECT task_id, chat_id, user_id, pid, status, created_at, completed_at, stdout_path, stderr_path
FROM telegram_background_tasks
ORDER BY created_at DESC, task_id DESC
LIMIT 20;
```

## Manual Command Setup

Add or change commands in this order:

1. Add or update runtime command metadata in `data/telegram_support_commands.json`, with its `menu_description` - the line the bot's "/" menu shows.
2. Update `data/telegram_support_commands.md`: its first block (`spbot_status - Get bot status` lines) describes the commands and is held to the json by a test.
3. If `action_type = "sql_execute"`, place the SQL file under `assets/sql_telegram_commands/` and use `?` placeholders. Do not use `GO` in these SQL files.
4. Validate JSON and run the command tests.
5. Run `telegram set-menu` ([below](#the-bots-menu-telegram-set-menu-0390)) - the menu is set from the json; nothing is pasted into BotFather.

A chat in `telegram_groups.json` and a person in `telegram_users.json` are switched on by `active` (the string `status: "active"` until 0.22.0, still read; absent means on). Important command fields include `command_id`, `sort_order`, `command_text`, `command_type`, `is_group`, `is_private`, `reply_default`, `reply_text`, `action_type`, `action_config`, and `node_role`.

**`telegram group-add` registers a chat nobody has posted in.** `save-updates` learns a group from
`getUpdates`, which only reports a chat somebody has **written in** — so a chat created *for* alerts
could not be configured at all, and `group-level` refuses until a group exists. `group-add` takes
the numeric chat id and **confirms it with `getChat`** rather than trusting it: a digit typed wrong
routes every alert of that level to a chat that does not exist, or to somebody else's. Telegram's
own title is what gets written, so the operator reads back the chat they actually configured. With
no token the command refuses rather than writing an unchecked route; `--no-verify` is for a node
that has no token yet and marks the entry accordingly. Registering a chat grants **no** command
permission — where alerts go and who may drive the node from a chat are two decisions.

**`route` takes a level, and refuses a JSON request rather than looking one up.** It and `groups`
are the two commands here that are *not* on the JSON-request contract: they answer from config
alone, before this app sets up logging, so a caller can parse their single line of stdout. An
operator reaching for the shape every `common.cli` command takes typed
`route '{"level":"critical"}'` — and the lookup obliged, searching for a notify level named
`{"level":"critical"}`, finding none, and answering `chat_id: ""` for it. That answer is
indistinguishable from broken routing, and the routing was fine. The three shapes of the contract
(`{...}`, `@file`, `-`) are now refused with the form that works.

**`sort_order` decides where a command is listed, and it is a float.** (It was `menu_order`
until 0.22.0; the old name is still read.) One order, used everywhere the
commands are listed: `/spbot_list_all_command`, and all three listings in
`data/telegram_support_commands.md` — the BotFather block, the Command Details table and the Usage
sections. Before 2026-09-16 those were four different hand-made orders that had drifted apart
independently, and the bot followed whichever order entries happened to be appended in.

The order is: **`spbot_status` first, `spbot_self_status` second, everything that only *lists*
before everything that *runs***, and within the runnable half ascending by what a command can break
— so the last line of the menu is the one that restarts a host. `tests/telegram/test_the_command_menu_has_one_order.py`
holds the document and the config to it.

It is a **float** so a new command can be slotted between two that exist — `2.5` between `2` and `3`
— rather than renumbering every entry below it, which makes the diff unreadable and hides whether
anything else moved. A command with no `sort_order` sorts **last**, not first: something nobody
placed should be visible, not the first thing an operator sees. `command_id` is unchanged and stays
the identity key the dispatcher and the store look rows up by.

### Cluster routing — `node_role`

Like `app_commands.json`, each support command carries a `node_role`: `master`, `worker`, or `all`. The processing node handles only commands for its role — a **master** node runs `master`/`all`, a **worker** node runs `worker`/`all`. A command tagged for the other node is skipped (status `skipped_wrong_node_role`, left for that node), not replied to as "unknown". The node's own role comes from the `DBABRAIN_NODE_ROLE` env and **defaults to `worker`** when unset (the Telegram workflow `APP-TELEGRAM` runs worker-side with `DBABRAIN_NODE_ROLE=worker`), so a command with **no** `node_role` defaults to `worker` and keeps being handled exactly as before. Truly undefined `spbot_*` commands (not in the JSON) still get the normal "unknown command" reply.

## Action Types

### `sql_execute`

Runs a SQL file against a target database. Parameters are injected as positional `?` placeholders. Do not use `GO` separators.

### `cli_execute`

The command `/spbot_report_metric_history <server_id> <metric_code> <hours>` calls the Reports App's store-local `metric-history-report` CLI. For example:

```text
/spbot_report_metric_history ACME-192-0-2-108 SYSTEM_CPU_MEMORY 24
```

The three arguments select one exact server/metric pair and a UTC window from `now - hours` through `now`. The Reports App reads the matching stored samples and queues the result at Telegram's `logging` level. This command does not collect metrics; when an argument is omitted, the standard multi-step conversation prompts for it.

Runs a configured CLI command from `command_template` or `command_argv`. Values come from `defaults` merged with conversational `parameters`. `conditional_args` can append arguments based on parameter values. Set `background` or `detached` to `true` for long-running commands; otherwise execution remains synchronous. Start/success/failure/timeout messages are driven by generic templates in `action_config`. For a background command that records its own authoritative outcome in the runtime store (e.g. restore), add a `completion_probe` so the poller reports the real result from `job_runs` instead of relying only on the detached process staying alive and its stdout marker.

This is how the Telegram app runs **other apps without coupling to them**: it spawns the target app's CLI as a subprocess and **never imports it or reads its config**. (Since 2026-08-15 that includes `common` itself: `spbot_add_sql`, `spbot_metric_toggle`, `spbot_xlsx_to_table` and `spbot_sql_to_xlsx` used to import their engine and call it in-process, and now run `python -m dbabrain.common.cli add-sql` / `metric-toggle` / `create-table-from-xlsx` / `run-sql` with one JSON object — the same command an operator types. What the bot still does in-process is *read* `db_instances.json` through `data_sources`, the one reader of the data folder, because the operator is never asked for the db_type, instance or credential the request needs. See `docs/05_sql_task_runner.md` and `docs/13_common.md`.) `success_text` may include `{stdout}` to return the command's output verbatim. Example — `spbot_list_restore_id` (no parameters) runs `dbabrain.backup_restore.cli list-restores` and replies with `{stdout}` (the restore IDs plus source/target IPs); the backup restore app owns and reads `restore_config.json`, the Telegram app does not. To expose another app's data through the bot, add a CLI subcommand to that app and call it here — do not import the app or read its config files.

`spbot_restore` uses `cli_execute`, following the same generic CLI command pattern as `spbot_report_metric_history`. Its required parameters are collected through the conversational flow:

| position | name | notes |
|---|---|---|
| 1 | `restore_id` | Key in `data/restore_config.json` — e.g. `ACME_TO_SQLSERVER_192_168_18_31` |
| 2 | `point_in_time` | Send `LATEST` for the newest backup, or `YYYY-MM-DD HH:MM:SS +HH:MM` for PITR |

`reply_default` is `0`; the generic CLI action queues the configured messages. `spbot_restore` enables background execution. Its conditional arguments omit `--point-in-time` for `LATEST` and append it for a timestamp. `spbot_report_metric_history` remains synchronous because it does not enable background execution.

**Completion detection (`completion_probe`).** A restore into a container can finish server-side while the dispatched workflow process still lingers, so relying on "process alive + stdout marker + hard `timeout_seconds`" wrongly reported a **timeout** for restores that actually succeeded. `spbot_restore` therefore configures a `completion_probe`: on each poll cycle, `check_cli_background_tasks` looks up `job_runs` for a terminal record whose `job_code` matches the probe (`backup_restore.restore-workflow.end` = success, `.error` = failure) and whose `metadata_json` matches `match_metadata` (`restore_id`), created at/after the task start. The store is authoritative — the newest matching record wins, and if found the poller stops any lingering process and reports the real success/failure immediately, never waiting out the timeout. The timeout still applies only when no terminal record exists yet.

**When the process vanishes (`completion_verdict`).** A finished process is judged from what it left behind, and *nothing at all* is a third answer beside success and failure. Which way it falls depends on whether the command declares evidence — a `completion_probe` or a `success_output_contains` marker:

- **No contract declared** (`spbot_run_sql_task`): unknown is reported as finished. Reading it as failure is what reported a successful run as `Exit code: 1` on 2026-08-26, when the poller simply could not reopen the finished process's handle.
- **A contract declared and every channel silent** (`spbot_restore`, `spbot_backup`): the run is reported as **failed**, with `exit_code` rendered as `unknown` rather than `1` and an `error_summary` saying the process ended without recording an outcome. On 2026-09-15 a restore killed by a daemon restart 14 minutes into a 33 GB copy wrote no `.end` job run, no marker and no exit code, and the chat said `Restore workflow completed` for a restore that never reached the target.

Example JSON entry:

```json
{
  "command_id": 14,
  "command_text": "spbot_restore",
  "reply_default": 0,
  "command_type": 10,
  "is_group": 1,
  "is_private": 1,
  "action_type": "cli_execute",
  "action_config": {
    "working_dir": "tools/dbabrain",
    "command_argv": ["{python}", "-m", "dbabrain.backup_restore.cli", "restore-workflow", "--config", "{config_path}", "--restore-id", "{restore_id}"],
    "conditional_args": [
      {"parameter": "point_in_time", "not_equals": "LATEST", "argv": ["--point-in-time", "{point_in_time}"]}
    ],
    "background": true,
    "detached": true,
    "start_text": "Restore workflow started for {restore_id}. point_in_time={point_in_time}",
    "success_text": "Restore workflow completed for {restore_id}. point_in_time={point_in_time}",
    "failure_text": "Restore workflow failed for {restore_id}. point_in_time={point_in_time}\nExit code: {exit_code}\nError: {error_summary}",
    "timeout_text": "Restore workflow timed out for {restore_id}. point_in_time={point_in_time}. Exceeded {timeout_seconds}s.",
    "success_output_contains": "restore-workflow completed status=SUCCESS",
    "completion_probe": {
      "table": "job_runs",
      "success_job_code": "backup_restore.restore-workflow.end",
      "failure_job_code": "backup_restore.restore-workflow.error",
      "match_metadata": {"restore_id": "{restore_id}"}
    },
    "timeout_seconds": 86400,
    "parameters": [
      {"name": "restore_id", "source": "arg", "position": 1, "required": true, "prompt_text": "Please input restore_id"},
      {"name": "point_in_time", "source": "arg", "position": 2, "required": true, "consume_rest": true, "validator": "regex", "pattern": "^(LATEST|\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2} [+-]\\d{2}:\\d{2})$", "prompt_text": "Please input point_in_time: LATEST or YYYY-MM-DD HH:MM:SS +HH:MM"}
    ]
  }
}
```

### The caller's own identity — `{chat_id}` and `{user_id}`

Besides the parameters a person types, `command_argv` can name two values nobody supplies: the
chat that asked and the person who asked. `{chat_id}` exists so a command whose result is a
*deliverable* — an xlsx from a SQL task — can send the file back where it was requested instead of
to the target's configured notify chat. `{user_id}` exists for the opposite kind of command, one
whose answer is *about the caller*: `/spbot_list_my_commands` reads that person's own history, and
taking the person as an argument would let anyone read anyone's by typing a number.

Both are set from the message being processed, never from `defaults` and never from an argument.
`{user_id}` is always set, empty when the message carries no sender (a channel post): an absent
key would leave the literal `{user_id}` standing in the argv, and a CLI handed that would search
for a person by that name and report an empty history rather than saying it does not know who is
asking.

### `/spbot_list_my_commands`

One person's own last 10 distinct commands, each written back as the single line that runs it
again. Runs `dbabrain db telegram-command-history` like any other `cli_execute` command, and the
work — the join, the rebuild, the rendering — is `dbabrain.db.telegram_command_history`, which
does not know what a bot is.

The reason it is not simply "the last ten messages" is the [prompt
chain](#multi-step-conversation-parameter-chaining) below: a command answered one question at a
time leaves a message saying `/spbot_run_sql_task` and nothing else, with `18` and `0 30` as
separate messages further down that look like ordinary conversation. The arguments live in
`telegram_conversation_states`, positionally, and joining them back in that order produces
`/spbot_run_sql_task 18 0 30` — one line to copy.

**An uploaded file is shown by name, not by content.** A command that takes a file (e.g.
`/spbot_xlsx_to_table`) receives it as a base64 argument, and printed verbatim one entry ran to
111 messages. When the file arrives the processor records its name beside the arguments
(`state.arg_files`), and the listing shows `<uploaded file: Maintenance.xlsx, 19.5 KB>`. An
upload recorded before names were kept shows `<uploaded file, 19.5 KB>`, and any other argument
over 120 characters is cut to its first 60. The line cannot re-send a file anyway; attach it again.

**Private chat only** (`is_group: 0`). The history spans every chat this person has used the bot
in, so answering it in a group would read a private command out loud there.

`"working_dir": "tools/dbabrain"` is the **logical alias for the tool root**, not a folder in
this repository — it resolves to the repository root locally and to `/app/tools/dbabrain` in the
worker container, so the same config works on both. See
[03_app_command_daemon.md](03_app_command_daemon.md#working_dir-and-the-toolsdbabrain-alias).

## Multi-Step Conversation (Parameter Chaining)

When `action_type` requires more than one parameter and the initial command message does not include all arguments, the bot collects them one at a time across multiple messages:

1. Command message arrives (`/spbot_restore`) — processor detects first missing parameter, queues prompt, creates `telegram_conversation_states` row with `status = 'waiting'`.
2. User replies — `process-conversations` reads the reply, stores the value in the state's `args` array, checks for the next missing parameter. If one exists, it marks the current state `done`, queues the next prompt, and creates a new `waiting` state. If all parameters are collected, the action executes immediately.
3. Cycle repeats until all parameters are filled.

Important ordering rule: the current `waiting` state is updated to `done` **before** `upsert_telegram_conversation_state` is called for the next parameter, because the upsert first sets all existing `waiting` rows for the chat/user to `replaced`.

Only a **required** parameter is prompted for — plus an optional one that declares
`allow_skip: true` (see [the step schema](#the-step-schema-2026-09-09)). Three rules bend that,
all declared in `action_config` rather than in code, because whether a question applies can depend
on an answer already given:

| Rule | Effect |
| --- | --- |
| `"skip_when": {"condition": "target_has_no_database", "parameter": "target_ip", "value": "-"}` | Does **not** ask a required question that cannot apply — an OS-only host has no db_type or port — and fills the value instead. |
| `"ask_when": {"parameter": "remote_auth", "equals": "secret_ref"}` | **The general one (2026-09-09).** Asks the step only when a named earlier answer matches. Unlike the two below it takes no hardcoded condition name, so a new branch is config rather than Python. |
| `"prompt_when": {"condition": "sql_task_has_parameters", "parameter": "sql_id"}` | **Does** ask an optional question that this run needs. `/spbot_run_sql_task`'s `task_params` is optional because most tasks declare none; a task that *requires* one was therefore run with none and failed telling the operator to pass a `--param` they were never asked for. The condition holds when the sql_id already answered names a task declaring parameters — asked of the sql_tasks app through `python -m dbabrain.sql_tasks.cli list-tasks --sql-id N`, never by reading its config. |

A prompt may contain `{sql_task_parameters}`, replaced with the names that task declares — the
operator picked a task by number, so "the parameters this task declares" is not something they
can answer without being told. Answering `-` means "no values": Telegram cannot send an empty
message, and `-` is the same sentinel `skip_when` fills in.

### Answering everything in one message (the inline form)

The conversation is a **fallback, not a toll gate**. Every parameterised command can be run in one
message, and only what is still missing is asked:

```
/spbot_run_sql_task 18 0 30      -> nothing missing, runs immediately, no prompt at all
/spbot_run_sql_task 18           -> position 1 filled, the bot asks the rest
/spbot_run_sql_task              -> asks from the first question
```

Arguments fill **positions**, in order, split with `shlex.split` (so a value with a space must be
quoted — see [Spaces in an answer](#spaces-in-an-answer--what-actually-decides-2026-09-09)). The dispatcher then looks for the first missing answer exactly as
it would mid-conversation, which is why a partly-typed command resumes where it stops rather than
starting over.

**All of them are recorded.** Answers typed ahead of the question are written to
`telegram_workflow_steps` as `answer_kind='inline'` before the run proceeds, so a command answered
entirely in one message still has a full step trail — with the same masking for `secret` steps.
Without that, the trail would begin at the first *prompted* step and silently drop everything the
operator had already supplied.

#### Copy-paste a whole command: one step, one word

This is the case the no-space rule is really about. Answering the prompts one by one, a space is
harmless — the reply is taken whole. **Pasting the whole command in one message is where a space
becomes a second argument**, and every later parameter shifts by one:

```
/spbot_add_sql SRV my daily report ...     -> "my", "daily", "report" are three arguments
/spbot_add_sql SRV "my daily report" ...   -> one argument, but nobody types quotes in a chat
```

So a command meant to be copy-pasted should answer every step with an id, a code or a `choice`
value. A step that legitimately needs free text with spaces goes **last** and is declared
`consume_rest: true`; a multi-word answer anywhere else still works when it is *answered at the
prompt* (it is quoted when the command is written back), and only breaks when someone types the
command inline without quotes. The full table is in
[Spaces in an answer](#spaces-in-an-answer--what-actually-decides-2026-09-09).

#### A long SQL body, and anything else full of spaces

Three ways, and the first two are the ones to use:

| How | What happens |
| --- | --- |
| **Answer the prompt** with the SQL as one message | The reply is stored **verbatim** — newlines, quotes, indentation. Nothing splits it. This is the normal path for `/spbot_add_sql` and `/spbot_sql_to_xlsx` |
| **Attach a `.sql` file** in reply to the prompt | The parameter declares `accept_file: true`; the document is downloaded and its text becomes the value. Best for anything long, and it survives Telegram's 4096-character message limit |
| Paste it inline after the command | Works, because the parameter is `consume_rest: true` — see the note below on what that had to be taught |

`consume_rest` means the parameter takes **everything from its position onward**, which is why it
may only be the last one. It is how `sql_text` (`/spbot_add_sql` position 5, `/spbot_sql_to_xlsx`
position 2) and `task_params` (`/spbot_run_sql_task` position 3) are declared.

> **Fixed 2026-09-09.** That tail used to be rebuilt by joining the `shlex` tokens with single
> spaces, which mangled pasted SQL twice over and said nothing either time:
>
> | Pasted | Reached the CLI as |
> | --- | --- |
> | `WHERE name = 'Tan Thanh'` | `WHERE name = Tan Thanh` — shlex ate the quotes |
> | `SELECT id`<br>`-- only the active ones`<br>`FROM users WHERE ok = 1` | `SELECT id -- only the active ones FROM users WHERE ok = 1` — flattened to one line, so the comment swallowed the query and it ran as `SELECT id` |
>
> A `consume_rest` tail is now taken from the raw message text
> (`split_with_verbatim_tail`), so quotes, line breaks and indentation arrive exactly as typed.
> Head arguments are still read with quotes honoured, because `render_command_line` writes them
> that way. Pinned by `tests/lib/test_telegram_command_line_round_trip.py`.

**A binary body cannot go inline at all.** `/spbot_xlsx_to_table`'s `xlsx_base64` declares
`accept_file: true` with `file_encoding: "base64"`: a spreadsheet is a zip, and decoding it as
text either raises or silently corrupts it. Attach the file.

#### Positions count the steps a branch will not ask

This is the one thing `ask_when` does **not** simplify, and it is worth knowing before typing a
long command:

| | |
| --- | --- |
| In a conversation | only the questions this run needs are asked — `remote_auth: password` is followed straight by the password |
| On the command line | every parameter still occupies its **defined** position, including the branches this run skips |

```
/spbot_demo_flow lab01 password hunter2-hunter2      ❌ the password lands in the skipped
                                                        password_ref slot, is discarded with it,
                                                        and the bot asks for the password again
/spbot_demo_flow lab01 password - hunter2-hunter2    ✅ the placeholder holds the skipped position
```

The failure is quiet — a value that went into a slot the branch discards looks exactly like a
value nobody gave — so for a branched command with many steps, **answering the prompts is the
reliable form** and the inline form is for short, familiar commands.

> `/spbot_create_db_docker` was renumbered on 2026-09-09 when `remote_auth` was inserted at
> position 10. Any inline invocation of it written before that date has its later arguments
> shifted by one and must be retyped — or, better, answered through the prompts.

### Spaces in an answer — what actually decides (2026-09-09)

**Nothing in the config says "this step must be one word".** There is no such field and there is
deliberately none: measured on this estate, **14 of 21** registered task names contain spaces
(`TANS Employee mapping`, `Deploy Material WareHouse INT-185`), they are answered at a prompt every
week, and they work. What decides is *where* the answer arrives and *which* field the step
declares:

| Field in `telegram_support_commands.json` | Effect | Read by |
| --- | --- | --- |
| `consume_rest: true` | This parameter takes **everything from its position onward**, spaces and newlines included. Only allowed on the last parameter | `consume_rest_position` / `command_args_from_text` (`command_processor.py`), and the argv builder (`command_cli.cli_action_values`) |
| `accept_file: true` | The answer may be a **document** instead of text; the file's contents become the value | the conversation loop (`command_processor.process_pending_conversation_messages`) |
| `file_encoding: "base64"` | That document is **binary** (a spreadsheet), carried as base64 rather than decoded as text | the same loop |
| `max_file_bytes` | The largest attachment this parameter takes, in bytes; a larger one is refused with a reply. Absent, Telegram's own bot limit (20 MB) is the only bound - the file is read whole into memory, and as base64 it grows by a third inside the JSON request (0.26.0, review 0.25.0 F8.3) | `command_sql._max_file_bytes` |
| `options` + `allow_text_input: false` | A closed list, so the answer is one of the values — which are themselves single tokens, guarded by a test | `dbabrain/lib/workflow_steps.py` |

All four are data. Nothing about any particular command is hard-coded.

**Where a space is harmless, and where it is not:**

| | Multi-word answer |
| --- | --- |
| Answering a **prompt** | ✅ kept verbatim — the reply is one message and is stored whole |
| A **middle** argument, replayed from `/spbot_list_my_commands` | ✅ `render_command_line` quotes it, and the reader honours quotes |
| The **last** argument when it is `consume_rest` | ✅ taken verbatim from the raw message |
| The **last** argument when it is **not** `consume_rest` | ❌ written unquoted, so the replay parses it as several arguments |
| Typed **inline** without quotes | ❌ `shlex.split` makes it several arguments, shifting every later parameter |

So the rule to design against is narrower than "one word everywhere":

> **A step whose answer may contain spaces must either be the `consume_rest` tail, or must not be
> the last answer of the run.** For the copy-paste form to work at all, prefer ids, codes and
> `choice` values for everything else.

What enforces it: `options[].value` must be a single token and `consume_rest` may only be the last
parameter — both in `tests/lib/test_telegram_commands_are_shippable.py`. The rest is the shape of the
command you write, which is why it is written down here.

### Back, Skip and Cancel (2026-09-09)

Every prompt now carries a keyboard and every workflow understands three words. They are one state
machine in `dbabrain/lib/workflow_steps.py` — a pure module with no store and no Telegram in it —
rather than a string comparison inside each command, which is how a workflow ends up with as many
ideas of "back" as it has commands.

| Word | Button | What happens | Offered |
| --- | --- | --- | --- |
| `cancel` | 🚫 Cancel | The run ends. `telegram_conversation_states.status = 'cancelled'`, the trail row is `cancelled`, the reply says `No changes were made.` and the keyboard is removed. **Nothing executes.** | always |
| `back` | ⬅️ Back | The previous **asked** step is asked again, and its answer is cleared | when the run has asked more than one step |
| `skip` | ⏭️ Skip | The step's `skip_value` (default `-`) is stored and the run moves on - to the next question, or, on the last step, to running the command | only where the step allows it |

**Skip on the last step runs the command (2026-10-03, 1.87).** It used to queue the same
question again "for the next cycle to execute", and waited for an answer to it: `/spbot_backup <id>`
asked for its level a second time after Skip, for ever. `apply_conversation_control` answers
`SKIPPED_LAST_STEP` and the loop runs the command exactly as after the last answer.

**Back walks the ask history, not `position - 1`.** With `ask_when` branching some positions are
never asked, so counting backwards would re-ask a question the run excluded and then treat its
answer as meaningful. The history lives in `state_json.history`.

**Re-choosing a branch forgets the one abandoned.** Answer `password`, type one, go Back, choose
`key_file`: the password is cleared, because a value belonging to a branch this run no longer
reaches would otherwise still be handed to the CLI.

Buttons are a **reply keyboard**, not an inline one: a tap arrives as an ordinary text message
through the intake that already works, and typing the word by hand is exactly as valid. The cost
is that the store cannot tell a tap from typing — `answer_kind` therefore says `option` when the
answer matched one of the offered values and `text` when it did not, and claims nothing about
which finger produced it. Inline keyboards need `callback_query`, which `updates.py` does not
store; that is a later change.

### The step schema (2026-09-09)

Additive — a parameter that declares none of these behaves exactly as before.

| Key | Default | Meaning |
| --- | --- | --- |
| `input_type` | `text` | `choice` puts `options` on buttons; `secret` keeps the answer out of the trail |
| `options` | `[]` | `[{"label": "Yes", "value": "yes"}]`, or the short form `["yes", "no"]`. The **label** is shown, the **value** is stored |
| `allow_text_input` | `true` | `false` refuses anything that is not one of the options, **at that step** |
| `allow_skip` | `not required` | Whether ⏭️ Skip appears. On an **optional** step, declaring it `true` is also what makes the step get asked at all — an optional parameter is otherwise never prompted for, which is why Skip could not exist before |
| `skip_value` | `"-"` | What a skip stores. `-` is the sentinel every CLI here already reads as "not given" |
| `ask_when` | — | `{"parameter": "remote_auth", "equals": "secret_ref"}` — the step is asked only when an earlier answer matches. Also accepts `not_equals`, `in`, `not_in` |

A step whose `ask_when` does not hold resolves to its `skip_value` when the argv is built, so the
`conditional_args` rules that test `not_equals: "-"` keep working unchanged. Leaving it empty would
pass that test and produce a flag with no value.

**Answers are validated at the step**, not when the command finally runs. A value mistyped at step
2 of a 14-step workflow used to be reported after step 14, by which point it could not be fixed.

#### The branch, as `/spbot_create_db_docker` uses it

```
deploy_target
   ├── worker            → 9 questions, no SSH question at all
   └── <ip>              → remote_user
         └── remote_auth [Secret ref] [Password] [SSH key file]
               ├── secret_ref → remote_password_ref   and nothing more
               ├── password   → remote_password_text  (secret)
               └── key_file   → remote_key_name
```

Before this, all fourteen questions were asked every time and the operator answered `-` to the
ones that did not apply — including, after giving a stored secret ref, to both the password and
the key file.

### A prompt that lists the answers (`prompt_choices`, 2026-08-17)

A parameter may declare `prompt_choices`, and the prompt then arrives with the values that
parameter will actually accept listed under it:

```json
"prompt_choices": {"command": "list-schemas", "data_key": "schemas",
                   "request": {"target": "{server_id}", "database_name": "{database}"}}
```

`command` is a `common` CLI command, `data_key` names the list inside its `data`, and each entry's
`name` is what gets shown. `{parameter_name}` in the request is filled from the answer **already
given** for that parameter — which is what lets the steps chain: `/spbot_xlsx_to_table` asks for a
server, then lists that server's databases, then lists the chosen database's schemas.

| Prompt | Runs |
| --- | --- |
| Database name? | `list-databases {"target": "<server_id>"}` |
| Schema? | `list-schemas {"target": "<server_id>", "database_name": "<database>"}` |

Two properties are deliberate and both are held by `tests/lib/test_telegram_prompt_choices.py`:

* **The listing is an aid, never a gate.** Every way of failing to produce one — unreachable
  instance, wrong credential, an engine `list-schemas` does not know, a timeout, a response
  without the key — sends the **bare prompt** instead. A prompt is the only thing that keeps the
  conversation moving, and typing the name has always worked. A listing feature that can leave the
  flow with no question asked would be worse than no listing.
* **The list is capped at 40** (`lib.listing.MAX_PROMPT_CHOICES`) and says how many it left out.
  The estate has instances with well over a hundred databases against a 4096-character message
  limit; a list that silently stopped would tell the operator their database does not exist.

The command runs with a 25 s deadline of its own, because it opens a connection to the server
while the operator is waiting.

### Answering a prompt with a file

A parameter may declare `"accept_file": true`, and a reply that carries a document instead of
text is then downloaded and used as the value. `"file_encoding"` says how to turn the bytes into
one:

| `file_encoding` | Used by | What the action receives |
| --- | --- | --- |
| absent (default) | `/spbot_add_sql`, `/spbot_sql_to_xlsx` — a `.sql` body | the file decoded as `utf-8-sig`, stripped |
| `"base64"` | `/spbot_xlsx_to_table` — a workbook or a text file | the raw bytes, base64-encoded |

The distinction is not cosmetic. A `.xlsx` is a zip; decoding it as text either raises or, on a
lenient codec, *succeeds* and hands the action something that is no longer the file. base64 is
also exactly what a JSON request can carry, so the value drops straight into the `common` CLI
payload and the Telegram path and the shell path cannot drift. It is also why
`/spbot_xlsx_to_table` can take a text file without a second parameter: the action gets bytes and
decides for itself what they are.

The download itself is **not size-capped by dbabrain** (the 1 MB cap was removed on 2026-08-15).
Telegram's own 20 MB ceiling on what a bot may fetch still applies and is reported as Telegram's.

### `/spbot_xlsx_to_table`

`action_type = "create_table_from_xlsx"`. Four prompts — **server_id → database → schema → the
file** — then `dbabrain.common.table_load.create_table_from_xlsx` runs with the same JSON object
`python -m dbabrain.common.cli create-table-from-xlsx` takes.

Two decisions are worth knowing because they are deliberate and easy to "fix" wrongly:

- **`table_name` is not prompted for.** Blank generates `temp_<random>`, and the reply names it.
  The common case is "I need this queryable now", and one more prompt between an operator and
  the thing they wanted is a step at which people give up. A fifth word on the command line
  chooses a name.
- **`if_exists` is left at the module default `error`.** It is *not* pinned to `drop` in
  `action_config`, so re-sending a corrected file cannot destroy the previous table from a chat
  message with no confirmation. A deployment that wants otherwise sets it in `action_config` —
  the config is the one place that decides.

Every column is created `NVARCHAR(4000)` (or the engine's equivalent); see
`dbabrain/common/table_load.py` for why a guessed type is worse. Private chat only.

**The attachment does not have to be a workbook.** An `.xlsx` *or* a delimited text file —
`.txt`, `.csv`, `.tsv`, a block selected in Excel and pasted into Notepad — is accepted, and
which one it is comes from the file's first bytes, never from its name (a workbook is a zip and
starts `PK\x03\x04`; a renamed file is routine). For a text file the encoding and the delimiter
are guessed — UTF-16 with or without a BOM, UTF-8, the Windows codepage; tab, semicolon, comma or
pipe counted on the header line — and the reply says which was used, because a wrong delimiter
still produces plausible-looking columns. A row carrying *more* values than the header names is
refused with its line number rather than clipped. `dbabrain/lib/delimited_import.py` has the
detail; `"delimiter"` in `action_config` overrides the guess.

**There is no dbabrain size limit on the attachment.** There was a 1 MB cap until 2026-08-15, which
refused the ordinary 5 MB export this command exists for. What remains is Telegram's own: the Bot
API serves a bot at most **20 MB** per file however large the upload was, and no setting here can
lift it — `get_file_bytes` says so in those words rather than passing "file is too big" through.
Above that, put the file where the worker can read it and call the `common` CLI with
`"file_path"`. Row count is capped at `max_rows` (default 1,000,000), and the reply says when it
bit.

Permission rules:

- Private chats require a known user in `data/telegram_users.json`.
- Group chats require a known group in `data/telegram_groups.json`.
- Admin commands require admin-level user permission.
- Newly discovered groups/users default to no command permission.

## Commands that are confirmed (clearance 50 and 100)

Five of these exist so an incident can be handled from a phone rather than from a workstation;
`/spbot_run_sql_task` is not an incident command and is confirmed for its own reason, below; and
`/spbot_lockdown` asks its `yes` only to turn the lockdown on or off (`status` asks nothing):

| Command | Operation | Clearance | Confirmation |
| --- | --- | --- | --- |
| `/spbot_shrink_log` | `shrink-log` | 50 | one `yes` |
| `/spbot_kill_spid` | `kill-spid` | 50 | one `yes` |
| `/spbot_start_job` | `start-job` | 50 | one `yes` |
| `/spbot_disable_job` | `disable-job` | 50 | one `yes` |
| `/spbot_run_sql_task` | `run-sql-task` | 50 | one `yes` |
| `/spbot_lockdown` | `control.cli lockdown on` / `off` | 50 | why, then one `yes` |
| `/spbot_restart_server` | `host-restart` | 100 | `yes`, then the **server id typed out** |

`/spbot_run_sql_task` is not an incident command, and it is on this list anyway: a forced run
skips the schedule *and the active flag*, so it writes to production outside every window that was
agreed. It is the case that shows why the two questions are separate — it was raised to clearance
50 on 2026-09-04 and still cost nothing to run, because clearance answers who may ask and nothing
else.

Where its `yes` sits is worth reading before adding a confirmation to any other command. The
command already had a `consume_rest` parameter (`task_params`, the values the task itself
declares), and a `consume_rest` value is `" ".join(args[position - 1:])` — everything from its slot
to the end of the message. So a confirmation **behind** it is also *inside* it: the word `yes`
would be appended to the parameters the task runs with. In front of it, both readings are
unambiguous:

```text
/spbot_run_sql_task 24 yes 2026-09-01 2026-09-02     one line: <sql_id> yes <the task's own values>
/spbot_run_sql_task 24                               or one question at a time: values, then yes
```

An answer that is not `yes` is refused before anything starts, so the old habit —
`/spbot_run_sql_task 24 2026-09-01` — stops rather than running with a date where the confirmation
belongs. This is the same collision that made an earlier attempt at a confirmation here get
removed; the note on `sql_id` 24 in `sql_commands.json` records it.

They are ordinary `cli_execute` commands: the parameter chaining above collects the arguments *and*
the confirmation answers, one prompt at a time, then passes them to the CLI that performs the
operation — as a JSON object for the five `common` commands, as `--confirm yes` for the SQL task
runner and the lockdown. Nothing about the safety model is specific to Telegram: every one of them
but the lockdown reads its answer through `dbabrain.common.confirm` (the lockdown's `--confirm yes`
is checked by `control.cli lockdown` itself), so a shell caller pays exactly the same price.

**The confirmation is enforced in the CLI, not here.** `data/telegram_support_commands.json`
decides who may ask (`command_type`) and what the prompts say;
[`data/emergency_operations.json`](../data/emergency_operations.example.json) decides what the answers must
be, and `dbabrain/common/confirm.py` checks them. Running
`python -m dbabrain.common.cli host-restart -` from a shell with the same request costs exactly the
same two answers. An operation that is missing from `emergency_operations.json` gets the strictest
treatment, not the weakest — a command added to the CLI and forgotten in the config becomes harder
to run, never easier.

**The bot finishes the request before it runs it (0.24.0).** `common.cli` reads no configuration
(rules R09), so an action whose argv names `dbabrain.common.cli` with an inline request - the five
`common` commands above among them - is recognised (`dbabrain.lib.common_cli.common_invocation`) and completed from this
node's `data/` by `dbabrain.lib.data_sources.request_fill`: the SQL login as `connection`, the host
login as `access`, the address `probe-host` knocks on, an 8i bridge's `secrets`, the maintenance
`policy`, and the operation's `rules` - this node's
`emergency_operations.json` entry, read here and sent, because `common` prices a request without
`rules` from the ladder the package ships. The finished request carries a password, so the request
argument becomes `-` and the JSON goes on the child's stdin: through `dbabrain.transport` for a
foreground action, and into the detached wrapper's stdin for `host-restart`. A `server_id` this
node cannot finish is refused in the chat before anything starts.

`/spbot_self_status` is finished the same way, from the store rather than from `data/`: it runs
`common.cli self-status` (one command since 0.24.0 - `db.cli self-status` went, rules R43), and the
last-run column is in `job_runs`, which `common` may not open. The bot reads each app command's
newest run of the last day (`with_last_runs`) and states it as `last_runs`; a store it cannot read
costs that column, as `store_error`, never the reply.

The answers travel in the request rather than being typed at a terminal, because there is no
terminal on a phone:

```json
{"target": "ACME-192-0-2-115", "confirm": "yes",
 "confirm_target": "ACME-192-0-2-115",
 "authorized_by": {"channel": "telegram"}}
```

That is not a bypass of the prompt — it *is* the prompt, asked over Telegram. It is also distinct
from `"assume_yes": true`, which stays available for genuinely unattended automation and is recorded
in the evidence as such, so a run nobody watched never reads afterwards like a run somebody
approved.

Why the second answer at level 100 is not a second `yes`: two identical answers in a row are one
answer typed twice. Reproducing the target's own id has to be read off the prompt, and it makes a
message written for one host fail against another.

Each command reports what it found **before** it asks — the log file's size and `log_reuse_wait`,
the session's login and transaction age and how many sessions are blocked behind it, the job's
current run state. A prompt that says "kill 723?" when 723 is already gone teaches an operator that
the prompt is noise.

## The AI assistant (0.34.0)

The operator, 2026-10-31: *the group System - AI assists is special - an AI agent that supports me
directly, like petweb; keep what was asked, what the AI answered and which dbabrain tools it used,
with a quota in $.* A message addressed to the bot in the assistant's chat is a question to
Claude, answered with dbabrain's own read-only tools.

**What it is for: the DBA's and the DevOps engineer's daily work on databases and servers** (the
operator, 2026-11-14). *Why is this alert firing, did last night's backups run, which jobs failed,
what is slow on this server, which query regressed* - it reads the answer itself (the store's
metrics, runs, backups and restores with `store_query`; the configuration and logs with the file
tools; a read-only query on the server with `run_sql`). It analyses queries - the heaviest by CPU,
reads and duration, ad-hoc and single-use plans, plan regressions and plan changes (the metrics
`PERFORMANCE_TOP_QUERIES`, `QUERY_STORE_QUERY_ISSUES`, and the server's own Query Store and DMVs) -
and indexes (`MAINTENANCE_INDEX_USAGE`, fragmentation, PostgreSQL's invalid indexes). It explains
what it found and what to do, and gives the exact command for
the next step - a CLI line or a `/spbot_` command (`bot_commands`), a backup or a restore by hand
(`backup_runbook`). It also walks a new install through its setup. It only reads and proposes; a
person runs anything that changes something.

**How it reaches the model, and how the model reaches the estate - no public IP, no inbound port**
(0.39.0; the operator, 2026-11-14: *which path, does it need a public IP or a server - say it clearly*).
The node opens every connection, outward. A question goes to `mcp.dbabrain.dev:443` over HTTPS -
dbabrain.dev's relay, which passes it to Anthropic (1.0.0, `provider: dbabrain`) - or, on the node's
own key (`provider: anthropic`), to `api.anthropic.com:443` (the SDK; `http_proxy` in
`ai_assist.json` when the network needs one), with the tool definitions; the model
answers with the tools it wants run; the node runs them itself - read-only, through the same commands
a person runs, with this node's credentials - and sends the results in the next request, until the
model answers in words. Nothing on the internet connects to the node, and no server is needed beside
it. Telegram is the same shape: the job polls `api.telegram.org` (`getUpdates`) and sends replies; no
webhook. MCP (`docs/16_mcp_app.md`) is a stdio child process on the same machine, or one WebSocket the
node opens to `mcp.dbabrain.dev`.

**Each install names its own assistant.** The package ships `Phanes`; set `assistant_name` to any
name. A node whose file already states a name keeps it through every upgrade.

**It has a name, and the name is configuration** (0.38.0, 1.326 - the operator, 2026-11-11: *name
dbabrain's AI, set in the config json*). `data/ai_assist.json` `assistant_name` (mandatory, shipped
`Phanes`; one line of 1 to 40 characters, not starting with `/` or `@`) is read wherever the
assistant speaks or is addressed, and no name is written in code - `lib/ai_assist.py` holds the
shipped value, the one `upgrade-config` writes into a file that states none, and nothing reads it
as a fallback (`tests/lib/test_the_ai_assistant_answers_to_the_name_its_config_states.py` scans for a
second place):

| Where | What reads the field |
| --- | --- |
| the system prompt | `ai_assist.name_rule`: *Your name is ...*, first in the prompt; the rules after it are unchanged |
| the replies the job writes itself | *`<name>` is working on it*, the footer (`-- <name> · <model> · ...`), `/help`, `/usage`, *`<name>` failed: ...*, *you are not switched on for `<name>`*; the queued row's `note` |
| being addressed | `lib.ai_assist.called_by_name`: a message that **starts** with the name (`<name>, ...`, `@<name> ...`) or carries `@<name>` anywhere is for the assistant, beside the bot's own `@mention`; the name is taken out of the question. In the middle of a sentence it is people talking about the assistant: neither answered nor kept |
| the console | the page, its title and its sidebar link (`docs/12_webhost_app.md`) |

A node renames its assistant by editing the field: the next question, and the next console request,
use the new name. The worker and the PC read the same field of their own `data/ai_assist.json`.

**Its chat is a level, as every app's is.** `data/ai_assist.json` `telegram_chat` (mandatory,
shipped `ai_assist`) names a notify level, exactly as a SQL target's `notify.*.telegram_chat: "sql"`
does; the chat is the **active** group in `telegram_groups.json` whose `notify_level` is that level,
or `telegram_config.json` `level_chat_map`'s entry - resolved by `lib.config.chat_id_for_level`, the
one resolver every app uses. No id is written in `ai_assist.json` (the operator, 2026-10-31: *a
list of group ids is hard-coding*). Making a group the assistant's:
`python -m dbabrain.telegram.cli group-level --group "System - AI assists" --level ai_assist`.
`check-references` reports an `ai_assist.json` level no group carries.

**One level or several; and private chats** (2026-11-04, the operator: *one group only - let it take
one or many, and private chats for the users switched on*). `telegram_chat` is a level or a list of
levels; each resolves on its own, a level with no group is named in the run's answer
(`levels_without_chat`) and the others still answer, and every answer goes back to the chat its
question came from. `private_chat_enabled` (mandatory, shipped `false`) adds the private chat of each
user in `users[]` with `"active": true` - Telegram gives a user's private chat with the bot the
user's own id, so those ids are the only private chats read; anyone else writing to the bot privately
is left to the bot, neither answered nor refused nor kept. In a private chat every message is
addressed to the assistant (`require_mention` does not apply; nobody else is there). `telegram_chat:
[]` with private chats on is a configuration; no level and private chats off is *not configured*.
`check-references` follows each level of a list.

**Its own job.** `APP-TELEGRAM-AI` runs `python -m dbabrain.telegram.cli --config config.json
ai-assist` every 3 s, one at a time, timeout 900 (above `run_budget_seconds`). `run-workflow` keeps
receiving and sending as before - it saves the chat's messages into `telegram_messages` and sends
whatever the assistant queues - so a question that takes a minute never holds up an alert. Off, no
file, no key or no chat is *not configured*: said in the run's answer and skipped.

**One run** (`dbabrain/telegram/ai_assist.py`) closes a question a dead run left `running` after
`stale_running_seconds`, takes up to `questions_per_run` messages it has not read (newer than
`max_message_age_seconds`), oldest first, and **claims** each one (`ai_requests`' unique
`(chat_id, message_id)` - a message is answered once). Then:

- a `/spbot_*` command, a bot's message, or a message with no text, photo or document: kept as
  `stopped` and left to the bot;
- the user's answer to a bot command that is asking them something (a `waiting` conversation state
  for that user in that chat - what the bot reads answers through; a workflow step's own `active`
  does not count, an abandoned command keeps it for ever - or the message a state or step already took):
  kept as `stopped` **without its text** and never sent to the model - it is often a password, and in
  a private chat every message would otherwise be a question;
- a message **not addressed to the assistant**, with `require_mention` on (shipped): kept as
  `stopped` **without its text** - people talking to each other are neither answered nor recorded
  (the operator, 2026-10-31). Addressed is an `@<telegram_bot_username>` in the text (taken out of
  the question), a `text_mention` of the bot's id, the assistant called by its name
  (`assistant_name` at the start of the message, or `@<name>` anywhere - above), a reply to one of
  the bot's own messages when `reply_to_assistant_is_mention`, or a group word; `@bot` or the name
  alone answers with `/help`. A node
  that does not know its bot's username or id skips the run and says so;
- a user who is not in `users[]` with `"active": true`: refused by name (the reply carries the
  `telegram_user_id` to add) and kept as `blocked`;
- `/new` (closes the user's conversation), `/usage` (today and this month against every limit),
  `/help`;
- a question: checked by `lib.ai_assist.decide` - a duplicate (the same text from the same user
  within `duplicate_window_seconds`), `cooldown_seconds`, `rate_window_max_requests` per
  `rate_window_seconds`, then the system's and the user's questions, tokens and USD per day and per
  month (the config timezone's) - and refused before any call, with the limit and when it frees. A
  question that goes **holds its place** (`est_tokens`, `est_cost_usd`) before the first call.

**Conversations.** A reply to one of the assistant's answers continues that answer's conversation
(found through `telegram_send_messages.source_id`); otherwise the user's latest open one updated
within `conversation_idle_seconds`; one with `max_history_questions` questions starts over. The
history goes to the model exactly as kept (`ai_messages`), repaired where a dead run left a tool
call unanswered.

**The loop** (`dbabrain/telegram/ai_agent.py`, petweb's `runAgent`). Before every turn the tokens,
the money, the turns and the run's time are checked. Every `tool_use` gets a `tool_result`: run;
refused when the tool calls are used up (then one more turn with `tool_choice: none`); or not run
when the answer was cut off. A refusal is answered as Claude gave it, with its category - no
fallback to another model (the operator's word). `output_config.effort` is always set; the tools and
the system prompt never change between questions and are cached (`cache_control`); the time and the
asker go in the question's `<dbabrain_context>`. Each call is priced by the model that served it, at
`prices[]`.

**Preserved thinking.** A thinking block is bound to the system prompt and the tools it was written
under; a conversation kept across a deploy that changed either was refused whole (the first question
after 2.87.59, 2026-10-31). Every call goes through the beta `thinking-binding-controls-2026-08-01`
with `thinking.block_binding.prefix_mismatch_behavior: "drop_block"`: the API drops the stale blocks
and answers, and the response's `input_transformations` (kept in `ai_api_calls.response_json`) names
them. The system prompt carries nothing a deploy changes - no version, no time - so a deploy that
leaves the guide and the tools alone keeps every conversation's thinking and its cache.

**The answer's language** is `reply_language`: `auto` (shipped) is the language of the question being answered - said in the system prompt and again as `answer_language` in the question's own `<dbabrain_context>`, because the rule in the system prompt alone lost to a long Vietnamese conversation and an English question was answered in Vietnamese (2026-10-31); a language's name fixes it.

**Nothing reaches the node from the internet.** Tool use is client-side: Claude returns `tool_use`
blocks in its answer to our request, the tool runs on the worker, and its result goes up in the
next request. Telegram is long-polled. No MCP connector, no webhook.

**The tools** (`dbabrain/telegram/ai_tools.py`), offered when `tools_mode` is `read_only` and each
one's switch is on:

| Tool | Reads | Held by |
| --- | --- | --- |
| `store_schema`, `store_query` | the runtime store | one `SELECT` / `WITH`, a refusal of every word and function that writes (`read_only_sql`), `store_query_blocked_tables`; PostgreSQL `SET TRANSACTION READ ONLY` + `statement_timeout`, SQLite `query_only`; always rolled back; `store_query_max_rows` |
| `list_files`, `read_file`, `grep_files` | the tool root's `file_roots` (`data`, `assets`, `logs`, `runtime/output`, `dbabrain`, `config.json`) | `file_denied` (the encrypted store, `secrets/`, `ssh_keys/`, keys, sqlite files); no path outside the root |
| `run_sql` | a monitored server, by `server_id` | the same read-only check, then `sql_commands.run_sql_to_xlsx` -> `common.cli run-sql` (never committed); `run_sql_server_ids`, `run_sql_credential_name`, `run_sql_max_rows`, `run_sql_timeout_seconds` |
| `bot_commands` | `telegram_support_commands.json` and the BotFather menu | which `/spbot_*` command the asker may run, so an answer proposes one exactly - the user runs it |
| `backup_runbook` (0.38.0) | `restore_config.json`, `telegram_support_commands.json`, the inventory's `environment`, this node's install | `backup_runbook_enabled`; builds lines and runs none; a step that changes something keeps its lines only for an asker whose Telegram level may run it (below) |

Every result is **redacted** of every value in the encrypted secret store (and of `password=`,
`token=` shapes), cut to `tool_result_max_chars` with the cut said, and kept in `ai_tool_runs`. The
model's own answer is redacted the same way before it is kept or sent.

**The answer** is queued as plain text in parts of `reply_chunk_chars`, replying to the question,
`source_type ai_requests`; with `show_cost_footer` it ends with the model, the tokens, the cost, the
tools used and the user's month so far. `ack_message` queues *Working on it* first.

**Every field of `ai_assist.json` is mandatory** (R50): the reference objects `ai_assist_settings`,
`ai_assist_price` and `ai_assist_user` in `shared_config_objects.json`; `upgrade-config`'s
`stated-ai-assist` step writes the shipped values (a user row's missing `active` is `false`).
Shipped: the name `Phanes`, `provider: dbabrain`, `claude-haiku-5-5`, effort `medium`, $10 a month for the system, $5 for
a user, $0.50 a question, every tool's switch on. 0.38.0 added `assistant_name` and
`backup_runbook_enabled`: a file from before it is refused by the name of the missing field until
`upgrade-config` has run. The SDK is the `anthropic` package (`requirements.txt`, extra `ai`); a node without it
skips with *not installed*.

**Commands written for the node it runs on** (0.35.0, 1.267). The system prompt carries how the node
runs - its OS, the shell (`powershell-5.1`, `powershell-7`, `bash`), whether it is a container, a pip
install or a source tree, and the tool root (`lib.node_environment`) - and the guide
(`telegram/catalogue/ai_assist_guide.md`) has it name every command it proposes by kind and place: a
CLI line for that shell and install, a `/spbot_` command and its chat, a console page, a file edit
only where no command writes it, and what *another* machine needs apart from this node. Where the
environment is not known, it asks. On a new install (nothing in the inventory) it guides the setup
step by step in `agents_guide.md`'s order - passphrase, clock, store, the first database, the
schedule, Telegram, backups, the assistant itself - and `dbabrain init`'s next steps say once that
the assistant exists and what it needs.

**On the node's own Anthropic key: `dbabrain ai-key`** (0.39.0; the operator, 2026-11-14: *a node just
installed, the AI key added by a CLI command - written in the full guide, first*). Since 1.0.0 a new
install needs no Anthropic key - it answers through dbabrain.dev once it has a dbabrain key (below) -
and `ai-key` is the way to use your own instead. Bare on a terminal
it asks for the Anthropic key (not echoed); a script pipes `{"value": "<key>"}` to `dbabrain common
ai-key -` (stdin only, as `secret-set`). The key is stored in the encrypted store first - under the
`api_key_ref` the settings already name, else `AI_ASSIST_API_KEY`, which is then written there - and
then `ai_assist.json` says `enabled: true` (a root with no file gets one at the shipped values). The
ref the settings name is the assistant's own: a new key replaces it; a ref the request names that
holds another secret is refused unless `overwrite`. A settings file that cannot be read is said, and
nothing is stored. `init`'s next steps and `AGENTS.md` (section 2) give it first.

**Or no Anthropic key at all: `provider: dbabrain`** (1.0.0, plan A2; D-36.1 - no Claude key is ever
handed to a user). The same SDK client talks to dbabrain.dev's relay (`lib.ai_assist.RELAY_BASE_URL`,
docs/16) with the node's dbabrain key (`DBABRAIN_KEY`, `dbabrain key-request`); `api_key_ref` is not
read. The free plan is $1 a month per account, `claude-haiku-5-5` at effort `medium`, 8,000 tokens a
turn - and the file states exactly that (`model`, `effort`, `max_output_tokens_turn`) or it is refused:
the node never sends what dbabrain.dev would refuse, and nothing is changed quietly. A refusal from the
relay (the month's dollar spent, a key ended) reaches the asker in its own words. **Either provider
needs a valid dbabrain key** (D3 - `assistant` for the own key, `ai_relay` for the relay): without one
each question is answered with how to get one, never a queue left unread. `provider` ships
**`dbabrain`, with the assistant on** (the operator, 2026-11-21: *anyone who wants it signs in and uses it
through dbabrain.dev*) - a new install answers once it has a dbabrain key; `upgrade-config` writes
`anthropic` into a file from before 1.0.0, which answered with its own key all along. `ai-key` sets
`provider: anthropic`.

**Asked for real, on demand: the live scenario** (0.39.0; the operator, 2026-11-14: *a fresh 0.39
install, the AI key added by the CLI; the assistant asked at the command line how to set up Telegram -
the token, the groups, the users' permissions; a Telegram user asking how to build the install, add
an instance ...; and about backup and restore - add a backup, add a restore, run by hand, on a
schedule, the repository; all in English - as test cases to run each time, switched on or off since
they spend tokens*). `tests/lib/test_the_ai_assistant_guides_a_new_install_live.py` is skipped unless
`DBABRAIN_LIVE_AI=1`, and then needs the Anthropic key in `DBABRAIN_LIVE_AI_KEY` (switched on without
one it fails, never skips):

```bash
DBABRAIN_LIVE_AI=1 DBABRAIN_LIVE_AI_KEY=<key> python -m pytest tests/lib/test_the_ai_assistant_guides_a_new_install_live.py -v
```

On a tool root `init` writes, `ai-key` stores the key (scenario 1); two questions go through
`dbabrain telegram ai-ask` (scenario 2) and nine through the bot's own job as messages from a user in
the assistant's chat - the replies queued, nothing sent to Telegram (scenarios 3 and 4). Each answer
must be in English, name what its question needs, and name only `dbabrain <app> <command>` and
`/spbot_` commands this version has. Eleven questions with the shipped model; every answer with its
tokens and cost lands in `runtime/live_ai/<stamp>.md` for a person to read.

**Asked at the command line: `dbabrain telegram ai-ask "<question>"`** (0.36.0, 1.267). On a new
install the assistant could be reached only through Telegram, which is step 6 of the setup it
guides. The operator's test on 2026-11-06 was: a clean install, the AI key added, then ask the CLI
what to set up next. `ai_assist.ask_from_cli` needs only `ai_assist.json`'s `enabled`, the key in
the store - the node's `DBABRAIN_KEY` with `provider: dbabrain`, the `api_key_ref` it names with
`provider: anthropic`, and a dbabrain key that allows it either way - and the `ai` extra. It needs no chat level and no `users[]` row:
whoever runs the node's CLI already holds its passphrase. The system's and the question's limits
still hold. The question is kept under chat `cli` with its calls and tool runs, exactly as a chat
question is, and is printed with its `ai_request_id`. The next question continues the same
conversation within `conversation_idle_seconds`; `--new` starts another.

The same test found two faults in the file tools, both fixed:
- **A pip install's package was unreadable.** A wheel puts `dbabrain/` in site-packages, not in the
  tool root, so the `dbabrain` readable root pointed at nothing and the guide the assistant is told
  to follow could not be opened. `ai_tools` now reads `dbabrain/...` from the installed package when
  the tool root has none, and never anything beside it.
- **A missing path read as a negative answer.** `grep_files` on a path that does not exist answered
  "no match", and the model said the guide did not contain the commands. It now says the path does
  not exist.

Five questions on the clean install were answered for about $0.15 in all.

**How to run a backup or a restore by hand: `backup_runbook`** (0.38.0, 1.327 - the operator,
2026-11-11: *backup and restore are complex; asked over Telegram, the AI answers how to run one by
hand - from the CLI, from a Telegram command - thoroughly*). Everything the assistant did before
stays: the seven tools above in their order, every rule of the prompt, every section of the guide,
every setting at its shipped value, who is answered and who is refused
(`tests/telegram/test_the_ai_assistant_still_does_everything_it_did.py` records them). On top, one more
read-only tool. Asked for a `backup_id`, a `restore_id` or a `server_id` (every backup entry of the
server, every restore that reads from it or restores onto it), it answers the entry's runbook; asked
for nothing, every entry by id, so "the store's FULL" is found, not guessed.

The runbook is built by `lib.backup_runbook` (pure - `docs/14_lib.md`) from what the entry states,
never from a general description:

| In the answer | Built from |
| --- | --- |
| the entry: engine, server and its `environment`, each job's level, scope, schedule (and whether its window is open now, on the node's clock), retention, notify chats | `restore_config.json` `backups[]` / `restores[]`, `db_instances.json`, `lib.time_window` |
| `flow`: backup -> copy to the repository -> verify -> encrypt -> verify -> delete at the source -> repository check, each **on or off for this entry**, with the step number its Telegram message carries (`1-3. Backup` ... `10. Backup process done`, 0.40.0) | the entry's `offload_*` fields: the repository, how the server is read (SSH `cat`, SFTP, or its share), `offload_encrypt`, `offload_delete_source`, `offload_source_keeps_newest_chain`; a restore's `restore_from`, `server_metadata`, `cleanup_retention` |
| `steps`: the dry run first, then the run - each with `cli` (this node) and `from_master` (the master's `control.cli worker-run -- ...`, when the estate has a worker) | the entry's own `backup_id` / `restore_id` and job names; the node's install (`lib.node_environment`): `dbabrain backup-restore ...` when pip-installed, `<that Python> -m dbabrain.backup_restore.cli ...` in a source tree; every line states `--config config.json` |
| `telegram`: the command that does the same, its level, where it may be typed, whether it asks anything | this node's `telegram_support_commands.json` - the command is found by what it **runs** (`command_argv`), so a renamed or switched-off command is read as it is here |
| `touches`, `guards`, `will_not_run`, `will_be_refused` | the entry: an inactive job (`backup --force` leaves it out), `overwrite_existing`, `allow_production_target` held to the target's `environment` (`lib.integrity.production_target_refusal`), the lockdown rule |
| `watch` | the entry's `notify`, `reports_config.json`'s published address for `backup.html` (a backup) or `restore.html` (a restore), the store's tables, the log files |

Which commands an entry is given depends on its kind - the reason a line from memory is a guess:

| Entry | Dry run | Run |
| --- | --- | --- |
| a backup entry, per job | `backup --backup-id <id> --job <job> --force --dry-run` | `backup --backup-id <id> --job <job> --force`; `--backup-type` offered only where the script derives the level (never for a job that states `BACKUP_LEVEL` or ships the log stream - `lib.backup_runbook.LOG_STREAM_JOBS`, which `list-backups` reads too) |
| its repository pass, when `offload_enabled` | `offload --backup-id <id> --dry-run` | `offload --backup-id <id>` |
| its files | - | `verify-backup-files --backup-id <id>` (a check: reads, changes nothing on the server); `backup-stop --backup-id <id>` |
| a script-driven restore (`lib.restore.kind.is_script_restore`) | `restore-by-id '{"restore_id": ..., "dry_run": true}'` (the plan; bash only - inline JSON does not survive PowerShell, and the answer says so instead of writing the line); `restore-workflow --restore-id <id> --dry-run` | `restore-workflow --restore-id <id>` (`--point-in-time "..."`, `--copy-only`); `restore-by-id` as the same restore without the entry's run claim |
| a share-driven SQL Server restore | `restore-workflow --restore-id <id> --dry-run`; `restore-latest --restore-id <id> --dry-run` | `restore-workflow --restore-id <id>` (`--point-in-time`, `--copy-only`); `restore-latest --restore-id <id>` (what is staged, no copy) |

`/spbot_backup` names no job, so on an entry with two it runs both - said beside the CLI line that
runs one. None of these commands asks a confirmation: each step says so, and `guards` lists what can
refuse it instead. **No line carries the passphrase, or a placeholder for it**: each reads
`DBABRAIN_SECRET_KEY` - the worker's container holds it, and `worker-run` opens the worker's SSH
login with the master's - and the answer says so once. A tool result passes through the secret
redactor, which takes whatever follows a key flag for a key: a placeholder after `--key-base64` came
out as a line nobody could type, so what the model is given is, character for character, what was
built (held by a test). An answer for a
server with more entries than one tool result holds is given by id (a runbook cut in the middle is a
line without its warning); the model asks again for one entry. The guide
(`ai_assist_guide.md`, *Running a backup or a restore by hand*) tells the model to answer from the
runbook in a fixed order, to copy a line character for character, and never to write one itself.

Every line is held to the parser that will read it
(`tests/backup_restore/test_the_ai_assistant_says_how_to_run_a_backup_or_a_restore_by_hand.py`): `backup_restore.cli`
for the command, `control.cli` for the master's `worker-run`, the bot's own parameter patterns for
the Telegram line - for the store's FULL, a SQL Server FULL, DIFF and LOG, a Windows server read
over SSH and over a share, and a restore from the server and from the repository.

**The answer is the asker's level** (0.38.0, 1.328). A step that changes something - a forced
backup, a repository pass (it deletes at the source), a restore, a copy, a stop - is held to the
level of the bot command that does the same thing **on this node**: its `command_type` in
`telegram_support_commands.json` (shipped: 10 for `/spbot_backup`, `/spbot_offload`, `/spbot_restore`
and `/spbot_copy_backup`). The repository pass is held to `/spbot_offload`'s level; a node whose
configuration has no command running `offload` holds it to the backup command's, as before 0.39.0. `lib.backup_runbook.for_asker` is given the asker's level from
`telegram_users.json` and the bot's own rule (`commands.can_run_command`, with the asker's level as
the chat's - what `bot_commands` answers `asker_may_run_in_private_chat` by):

- an asker at or above the level gets the step with its lines, what it touches and that nothing asks
  for a confirmation;
- an asker below it gets the step **without** `cli`, `from_master` and the Telegram line: `withheld`
  says the level it takes and the asker's own, and `touches` still says what it would change. The
  dry runs, the check and the listing stay theirs;
- a command switched off on this node (level below 0), or a node with no bot command for the step,
  has no level to hold it to: the step is given in no chat, only at the node's command line;
- the node's operator at its command line (`telegram ai-ask`) has no Telegram level and holds the
  passphrase already: every line.

The level is held where the line is made - in the tool's result, which is also what `ai_tool_runs`
keeps - not in the prompt (`tests/telegram/test_a_changing_command_is_handed_only_to_a_level_that_may_run_it.py`).

**Reading what it did**: `telegram.cli ai-usage --days 30 --by day|user|model` and
`telegram.cli ai-show --id <ai_request_id>`, or the console's *AI assistant* page (0.35.0, admins;
`docs/12_webhost_app.md`), which reads the same `AiAssistStore.usage_since` and `transcript`.

**The MCP server's tools that only read** (2.1, 1.569 - the operator, 2026-12-11: *give it the full set of
tools, read-only*). After its own eight, the assistant is offered every tool this node's MCP server offers and
marks read-only (`data/mcp_tools.json`, its `read_only` hint): `list-targets`, `list-objects`, `list-files`,
`read-instance`, `read-object`, `read-query-plan`, `read-file`, `read-host`, `read-node`,
`read-config-reference`, `read-guide`, `check-config`, `check-instance` - thirteen as shipped. `read-store` is
left out: `store_query` is that read, held to `store_query_blocked_tables`. Each is decided and run by
`lib.mcp_calls` - the same functions the MCP server runs, moved down from `mcp/server.py` so the two cannot
differ (rules R11, R42): its refusals (no secret in a request or out of a file, a route the server must state,
a read that writes only under its output folders) hold here too, and the command starts through
`transport.common_cli`. A tool that changes something is never in the list, and one the model names anyway is
refused before anything starts (`tests/telegram/test_the_assistant_takes_only_the_mcp_tools_that_read.py`).
`mcp_read_tools_enabled` (shipped true) switches them off together.

**The report pages' corner box** (2.1, 1.569 - the operator, 2026-12-11: *attach petweb's AI Q&A and feedback
box to the report pages; keep the name; full logs like petweb*). The web console queues a signed-in reader's
question in `ai_web_questions` (`docs/12_webhost_app.md`, `docs/01_runtime_store.md`); each run of
`APP-TELEGRAM-AI` answers the queued ones first, oldest first, whatever Telegram's state: takes the row (once),
asks it as `web:<console username>` - its limits, its conversation, every tool and every row kept, as a chat
question - and writes the answer, or the refusal as the job words it, back on the row. Nothing is queued for
the bot. The model is told the question came from the box, on which page, at which console level. The box's
"New chat" (its talk starting again, `turn` 1) closes the reader's conversation as `/new` does. A reader is
not in `users[]`: their month is `web_user_budget_usd_month` (shipped $5, null - no cap but the node's). A row
taken by a run that ended is closed after `stale_running_seconds`.
`tests/telegram/test_the_ai_assistant_answers_the_report_pages_box.py`.

| Field (2.1) | Shipped | What it is |
| --- | --- | --- |
| `mcp_read_tools_enabled` | `true` | the MCP server's read-only tools, offered after the assistant's own |
| `web_min_level` | `90` | the console level a reader needs to see the box on a report page; `null` - no box |
| `web_answer_wait_seconds` | `300` | how long the console waits for the job's answer before it withdraws a question nobody took |
| `web_user_budget_usd_month` | `5.0` | one reader's month in the box; `null` - the node's month alone |
| `web_feedback_per_hour` | `5` | feedback messages one reader may leave in an hour (dbabrain.dev's pace) |

## The repository pass from a chat: `/spbot_offload` (0.39.0)

Until 0.39.0 a chat could run a backup (`/spbot_backup`) and nothing after it: the copy to the
repository, its encryption and the release at the source ran only on the scheduled workflow's next
pass, or by hand at a node's command line - the assistant said so whenever it was asked to walk a
backup end to end. `/spbot_offload <backup_id> [run|dry-run]` runs `backup_restore offload
--backup-id <id>` (with `--dry-run` for `dry-run`) as a background command, level 10 like
`/spbot_backup`, in a group or a private chat.

- **No `completion_probe`.** A scheduled pass of the same entry writes the same
  `backup_restore.offload.end` row, and the poller stops a task whose probe answered - a hand pass
  copying a FULL would have been killed by the scheduler's pass of the next quarter hour. The outcome
  is the exit code (`offload` exits 1 when a pass failed).
- **One sentence back**: the chat gets `offload`'s `said` - what was done, the dry run's counts, or
  that there was nothing to do (an id with no repository, a pass with nothing pending). Each step's
  message goes to the entry's backup group, as a scheduled pass's does.
- The timeout is 6 hours, past which the task is stopped; the next pass starts at the first step not
  done (`docs/08`, *resume*).

The runbook (`backup_runbook`) gives the command beside the CLI line (`telegram_offload`), held to its
own level.

## A restore's plan from a chat: `/spbot_restore_plan` (0.39.0)

`/spbot_restore_plan <restore_id> <LATEST|YYYY-MM-DD HH:MM:SS +HH:MM>` runs `restore-workflow --restore-id
<id> --dry-run` and answers its `said`: the files and GB, read from the repository or the source, decrypted
through what, already on the target, whether they fit, the staging folder, the steps after the copy - or
`WOULD BE REFUSED` with each reason. Level 2: nothing is copied, made, restored or deleted. No
`completion_probe` (a dry run writes no run row). The assistant's runbook never takes it for the restore it
plans: `bot_twins` reads `--dry-run` fixed in a `restore-workflow` line as `RESTORE_PLAN` - placed first in
the file the day it was added, it had been taken for `/spbot_restore`, its level 2 for the restore's.

## The bot's menu: `telegram set-menu` (0.39.0)

What Telegram offers under "/" is the bot's own menu (`setMyCommands`), not anything the node
answers. It used to be pasted into BotFather's `/setcommands` from the block at the top of
`data/telegram_support_commands.md`, and nothing compared the two: on 2026-11-13 the menu had 29
commands while the node ran 31 (`/spbot_copy_backup` and `/spbot_lockdown` were never pasted).

```bash
python -m dbabrain.telegram.cli set-menu --dry-run    # what would change
python -m dbabrain.telegram.cli set-menu              # set it, only when it differs
```

**The menu is the node's own `telegram_support_commands.json`** (the operator, 2026-11-14: *set-menu
should take it straight from the json, not from the md file*). Each command states its line,
`menu_description` (1-256 characters); `set-menu` reads the live menu (`getMyCommands`) and sets
those lines, in `sort_order`, for the commands this node may run (a level below 0 is switched off
here, and not offered) - `dbabrain.lib.bot_menu`. It answers what it added and removed, a command
switched off here, and a command that states no line (`not_described` - named, never given an
invented line). A line Telegram would refuse stops it by name; a file in which no command states a
line is refused rather than set to an empty menu. **To do on upgrade:** `upgrade-config`
(`menu-descriptions`) gives each command that states no line the shipped catalogue's. The md
document's block still describes the shipped commands, and
`tests/telegram/test_the_bot_menu_is_the_nodes_own_commands.py` holds it to the json; nothing reads it to set
the menu. Run it after a deploy that adds or removes a command - one bot has one menu, so it is set
from the node that runs the commands.

## A group that becomes a supergroup (0.34.0)

Telegram gives a group a new id when it becomes a supergroup - an admin change or the chat-history
setting is enough - and every message after it arrives under that id. The intake (`save-updates`,
`run-workflow`) sees the move in either of its two messages (`migrate_to_chat_id` in the old chat,
`migrate_from_chat_id` in the new one) and `updates.migrate_group` **carries the old row's settings to
the new id** - `notify_level`, `source_notify_level`, `allow_command`, every field but the id, title,
type and note - and **sets the old row `active: false`**, with a note naming its successor (the
operator, 2026-10-31). Every level that pointed at the old chat now resolves to the new one: alerts,
reports, SQL tasks and the AI assistant follow without an edit. `telegram group-migrate --from-id
<old> --to-id <new>` does the same for a move the intake did not see. `group-level --group <title>`
means the live row when a retired twin shares its title.

Found 2026-10-31: *System - AI assists* became a supergroup with a new id; the new chat was discovered as an
inert row and a question waited under it, unread. Before this, an alert group that moved would have
lost its alerts the same way.

## Common Issues

- Pending queue is not sending: check `telegram.enabled`, bot token resolution, `tlgchat_id`, and `send_status`.
- Commands are saved but not processed: inspect `command_status` and `process_note`.
- Command not found: keep the `/spbot...` text and `telegram_support_commands.json` aligned, and run `telegram set-menu` so the bot's menu offers what the node runs.
- SQL command fails: confirm SQL file path, target credentials, placeholder count, and no `GO` batch separators.

## Config Priority

The Telegram app resolves its config file using this chain:

1. `--config <path>` CLI argument.
2. `DBABRAIN_TELEGRAM_CONFIG` environment variable.
3. `config.telegram.json` next to `config.json`, or in the current working directory.
4. `config.json` shared fallback.

The selected source is printed to stderr on startup. The `update_offset` - the getUpdates cursor - for `save-updates` and `run-workflow` is read from and written back to the resolved Telegram settings file (`data/telegram_config.json` by default). `run-workflow` writes it **as soon as the updates are stored, before any command runs**: saved at the end, a later step that raised, or the daemon killing the pass at its timeout, kept the old offset, and every pass re-read the same updates while the ones behind them were never fetched (review 0.25.0, B1.3).

App-specific config file: `config.telegram.json`

## Standalone Mode vs Full-Suite Mode

**Full-suite mode** (default): the bot reads `config.json`, shares the runtime store with all other apps, and picks up `telegram_send_messages` rows written by any of them.

**Standalone mode**: copy `config.telegram.json` and `data/telegram_config.json`, `data/bot_telegram.json`, `data/telegram_groups.json`, `data/telegram_users.json`, `data/telegram_support_commands.json` into the folder the bot is started from. Point the store at the shared database. The `send-queue` command only delivers rows from apps that write to that same store.

Required keys: in `data/telegram_config.json` — `enabled` and the bot token (via `bot_token`, env var `TELEGRAM_BOT_TOKEN`, or the encrypted secret file); in the config — `log_dir`, a resolvable runtime store, and `telegram_config_file` pointing at the Telegram settings.

## Optional Integrations

**`telegram_send_messages` rows from other apps**: `send-queue` delivers any row in the table regardless of which app wrote it. If no other apps are running, the queue is simply empty and `send-queue` exits cleanly.

**Bot command SQL execution**: `process-commands` for `action_type = "sql_execute"` requires database credentials accessible from `data/telegram_support_commands.json`. If credentials or SQL files are missing, the individual command fails with an error reply; the bot continues processing other commands.

## Running Outside the Repository

- The `update_offset` is written back to the Telegram settings file by each `save-updates` or `run-workflow` run - by `run-workflow` as soon as the updates are stored. The file must be writable.
- SQL telegram command files must be co-located or reachable; a relative `sql_file` in `telegram_support_commands.json` is looked up under the tool root, then among the `sql_telegram_commands` assets (`sql_commands.resolve_telegram_sql_file`).

