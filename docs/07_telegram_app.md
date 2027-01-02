# Telegram App

## Purpose

The Telegram App sends pending queue rows through the Telegram Bot API, saves updates, and processes bot commands.

## Package / Files

- `dbabrain/telegram/` - the support commands are `command_processor.py` (the claim, the dispatch and the conversation loop) over these modules, in import order: `command_base.py` (the command record, its error, the dispatch log, masking), `command_replies.py`, `command_permissions.py` (levels, who may run what, the refusal), `command_cli.py` (a `cli_execute` action: argv, the request finished from this app's data, the result parsed and masked), `command_conversation.py` (prompts, answers, workflow state), `command_background.py` (a background run started, watched and judged complete), `command_listing.py` and `command_sql.py` (the built-in actions). `command_processor` re-exports every name; a test replaces a collaborator with `conftest.patch_telegram`, which reaches every module that binds it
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
  the answer, and which step of a run is live. See [Back, Skip and Cancel](#back-skip-and-cancel).
- Reads/writes `telegram_background_tasks` (in-flight background `cli_execute` process tracking).
- Reads/writes the AI assistant's five tables - `ai_conversations`, `ai_requests`, `ai_messages`,
  `ai_api_calls`, `ai_tool_runs` (`dbabrain/db/ai_assist_store.py`).

## Config Files

`data/telegram_config.json` controls Telegram enablement, API URL, timeout, bot token resolution, the group file path, and `level_chat_map` — routes that cannot be declared as a group (a private DM has a positive chat_id) plus any override of the group file; `config.json` only references it via the `telegram_config_file` key. A level routes iff it has a chat there or in the group file: no separate allow-list (the old `alert_levels` key is ignored). `data/bot_telegram.json` can provide bot identity and token secret references. `data/telegram_groups.json` maps notify levels to active chat IDs. `data/telegram_users.json` and `data/telegram_support_commands.json` control command permissions.

`data/telegram_support_commands.md` describes the commands for a reader; its first block is held to the json by a test. The bot executes from `data/telegram_support_commands.json`, and since 0.39.0 its "/" menu is set from it too (each command's `menu_description`, `telegram set-menu` - below), never pasted from the md file.

## Data Flow

Outgoing flow: app/report/command processor inserts `telegram_send_messages` with `send_status = 0` -> `send-queue` sends via Telegram Bot API -> row becomes sent or failed. `send-queue` reads a limited pending set for ordering, then calls `send-one` behavior per `send_tlgmsg_id`: mark one row processing, send one Telegram message, then mark only that row sent or failed. Do not send a whole list of messages and then update statuses in one batch.

A reply goes out even when the message it quotes is gone: `send_message` and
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

## Long messages are split, never cut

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

## Telegram's own rate limit

Splitting a body creates the burst that the limit refuses: a report of a dozen messages at once meets
**HTTP 429** part way.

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
reads its commands once per pass, so a `/spbot_self_status` reply took a minute.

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

## One process runs pass after pass (2.11)

`run-workflow` is due every second and `ai-assist` every three, and mostly they find nothing. Each pass was a process of its
own - an interpreter, the tool - 33 of them a minute on one estate. Where the scheduler started it, the process now waits out the
command's `repeat_interval` and begins the next pass itself, for `process_seconds` of `telegram_config.json` (30 as shipped;
without the field each pass is a process, as before). Before each pass it asks what the scheduler asks (`db/another_pass.py`):
the command switched on and inside its hours, the lease still this node's, nobody waiting with a *Run now*. A pass reads its
configuration afresh. A pass that ends with an error ends the process: what follows is `retry_interval`'s. No pass is begun once a
tenth of the command's timeout is gone, since that is counted from the start of the process. `job_runs` holds a row a process, so the
two show fewer and longer runs. **Backup and restore and the SQL tasks start a process a pass**: beside a waiting process of an
`async` command the scheduler would start the next.

## Every chat gets its own share of a pass (0.25.0)

**A pass takes the oldest `send_per_chat` rows of each chat (5, from `telegram_config.json`), every
chat in turn** - each chat's oldest first, then each chat's second - and it runs every second. So a chat
flooded faster than Telegram drains it holds back no other chat, nor the bot's own replies.

**A 429 pauses that chat, not the pass.** The row goes back to `send_status = 0` unchanged and the
pass moves on to the next chat without sleeping. The chat's pause (Telegram's `retry_after`) is kept
in `runtime/telegram_chat_pauses.json` for the passes that follow, in this process or the
next - and the chat is left alone until it is over. A message's *first* part is handed back that way,
since nothing of it has been sent; a later part still waits, because part of the body has landed.

`send-one` still waits a limit out: it is a person sending one row.

**A document's 429 is a pause too**, as a message's is.

## Three things that no longer go missing (0.26.0)

**A document's caption has 1024 characters, not 4096.** A longer one - a SQL task's workbook carries
its whole status block, error text included - was refused with HTTP 400, retried three times, and the
file was never delivered. The caption is now the leading lines, cut inside the limit with *[full text
in the next message]*, and the whole text follows as an ordinary message
(`lib/telegram_text.document_caption`). That text is a second call, and it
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
where it used to kill the wrapper and leave the command running.

**An interrupted command is never run a second time.** A command message whose claim went stale - its
pass was killed mid-run, by a restart or by the workflow's own timeout - used to be re-opened and run
again fifteen minutes later with nobody asking, `/spbot_kill_spid` and `/spbot_restart_server`
included. It is closed now (`command_status = -1`, *Interrupted before it finished; not run again*)
and its sender is told to check whether it took effect and send it again.

**A rate limit on a later part resumes there.** A 429 that outlasted the wait on part 3 of a long message
put the row back in the queue, and the next pass started again at part 1 - the chat saw parts 1 and 2
twice. The row now records `parts_delivered` and the next pass sends from the next part; a failed row
keeps its metadata (`document_path`, `reply_markup`) with `fail_text` merged in.

**The routing files take turns.** `telegram_groups.json` and `telegram_users.json` are written by the
workflow every second and by `group-add` / `group-level` / `user-level`. Each holds the file's lock
(`<file>.lock`, `lib/file_lock.py`) from its read to its write - the workflow both files, groups first -
so an operator's change is no longer overwritten by a workflow pass that read the file before it.

## When the road to Telegram fails (1.2.0)

Telegram's gateway answering HTTP 502, a read that times out, a reset or a failed TLS handshake is the road
failing, not the message:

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
- `user-level` accepts the numeric id or the exact username, with or without `@`, and
  **no substring**: a level is a permission. Written after a new node answered its operator's own
  `/spbot_self_status` with "Permission denied (user_type=0)" four times, with no command to fix it.
  A username nobody has written from is refused, unless `--pending` says that a level is to wait for its owner (below).
- `command-level` sets a bot command's own level, `command_type` in
  `telegram_support_commands.json` - the third number of the gate above. `--bot-command` is the
  exact name, with or without `/`; `--level` 0 is public and `-1` switches the command off.
  `--shipped` takes this version's level instead of a typed one and **only ever raises**: for the
  named command, or for every command the file holds below the shipped level; `--dry-run` lists
  them. It needs no bot token. A node's file is used as written - the file is the truth - so a
  node filled from another node's bundle keeps that node's levels, and `upgrade-config` leaves
  them alone because a level is the operator's value: the 0.26 soak node ran `/spbot_add_sql` at
  10 where this version ships 100, with a warning in the log and a hand-edit as the only fix.

**A level given to a username before its owner wrote** (`user-level --user @name --level N --pending`) waits, and gives nothing
of itself. Telegram has no call that turns a username into an id, and a username can be given up and taken by somebody else: the
bot meets whoever holds it on the day of the first message. So:

- **The first message from the name is told to the admins** - each active person at the admin level (100) in
  `telegram_users.json`, in their private chat, once a person: the numeric id, the name they go by, the level and the command
  that gives it, `dbabrain telegram user-level --user <id> --level N`, to be run on the node that schedules. Until an admin has run
  it the person is at level 0, or at the level they had. It is confirmed with the command there was: whoever could have a level
  wait is at a command line already, and the bot has no command of its own for it. Not the person: nothing to do - the
  level is used up by the message and waits for nobody.
- **It ends** after `pending_level_seconds` of `telegram_config.json` (604800 as shipped, 7 days), counted from
  `level_given_at` on its record (UTC). The admins are told once, and the record stays with the reason in its `note`, which `user-level`
  answers for that name. Given again it waits from then; `--level 0 --pending` takes it back.
- **A node that states no `pending_level_seconds`** gives no level to a username: `user-level` refuses it by the field's name, and
  `upgrade-config` (`pending-level-limit`) writes the shipped number. One already in the file gives nothing there.
- **One left waiting by an earlier version has ended**: its record states no moment, and nobody can say how old it is. The admins are
  told on the first pass; give it again when it is still meant.
- **On a node with no admin yet** there is nobody to tell: the same text is on the workflow's stderr. Send the bot a message, then run
  `user-level --user @you --level 100` on that node.

**Free SQL stops at the node's own servers.** `/spbot_sql_to_xlsx`, `/spbot_sql_export` and `/spbot_xlsx_to_table` state
`"store_admin_only": true` in their `action_config`: beside their `command_type` of 50, they are refused
below the admin level (100) on the store's server and on the node's host - `store_server_id` and `host_server_id` of
`dbabrain_node` in `db_instances.json` - whether named by `server_id` or by address: the store holds the console's accounts and
what the daemon runs. In a group the lower of the person's level and the group's counts. The file is followed as it is written:
with `false` the `command_type` alone decides there too, and whoever may run the command may write into the store. A command that
states neither is refused there by the field's name, and `upgrade-config` (`store-admin-only`) writes `true`. Over MCP the same
servers are the admin's.

`enabled` in `telegram_config.json` gates **alerts** to groups, not the bot: once a token is stored
the bot answers commands whatever it says. **`init` writes it `true`**: shipping it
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
sections.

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

### Two nodes: the lease holder polls, sends and answers

On an estate of two nodes on one store only the node that holds the **scheduler lease** runs the bot:
`APP-TELEGRAM` and `APP-TELEGRAM-AI` state `on_standby: false` and `beside_another_node: false` in
`app_commands.json`, so a standby starts neither and the holder does not start one beside another
node's. That is one `getUpdates` poller - Telegram answers a second one with 409 and each would
move the other's `update_offset` - one sender working the queue a row at a time, and one answer to
a question. `APP-TELEGRAM` is a service (`timeout: 0`): a node that loses the lease stops it at
once, also when the store does not answer, before the other node can have taken the lease.

The `update_offset` is kept in each node's own `data/telegram_config.json`, not in the store. A
node that takes the lease therefore polls from its own last offset: an update Telegram sends again
that the other node already stored lands on the row that is there (`telegram_messages` takes one
row per chat and message - `ON CONFLICT(chat_id, message_id) DO NOTHING`), so a command is not run
twice; a command the other node stored and had not started is still pending in the store, where
the new holder's pass finds it. `node_role` above and the lease are two different
questions: `node_role` says which *kind* of node a command is for, the lease which of two nodes of
that kind runs the schedule now - [03_app_command_daemon.md](03_app_command_daemon.md), *Two
nodes, one scheduler*.

## Action Types

### `sql_execute`

Runs a SQL file against a target database. Parameters are injected as positional `?` placeholders. Do not use `GO` separators.

### `cli_execute`

The command `/spbot_report_metric_history <server_id> <metric_code> <hours>` calls the Reports App's store-local `metric-history-report` CLI. For example:

```text
/spbot_report_metric_history ACME-192-0-2-108 SYSTEM_CPU_MEMORY 24
```

The three arguments select one exact server/metric pair and a UTC window from `now - hours` through `now`. The Reports App reads the matching stored samples and queues the result at Telegram's `logging` level. This command does not collect metrics; when an argument is omitted, the standard multi-step conversation prompts for it. It runs beside the bot (`background`), and `hours` may be 720 at most: `maximum` on the parameter, a whole number's largest value, checked where it is asked for and where it runs. `upgrade-config` (`metric-history-limit`) writes both into a command that states neither.

Runs a configured CLI command from `command_template` or `command_argv`. Values come from `defaults` merged with conversational `parameters`. `conditional_args` can append arguments based on parameter values. Set `background` or `detached` to `true` for long-running commands; otherwise execution remains synchronous. Start/success/failure/timeout messages are driven by generic templates in `action_config`. For a background command that records its own authoritative outcome in the runtime store (e.g. restore), add a `completion_probe` so the poller reports the real result from `job_runs` instead of relying only on the detached process staying alive and its stdout marker.

This is how the Telegram app runs **other apps without coupling to them**: it spawns the target app's CLI as a subprocess and **never imports it or reads its config**. (That includes `common` itself: `spbot_add_sql`, `spbot_metric_toggle`, `spbot_xlsx_to_table` and `spbot_sql_to_xlsx` run `python -m dbabrain.common.cli add-sql` / `metric-toggle` / `create-table-from-xlsx` / `run-sql` with one JSON object — the same command an operator types. What the bot still does in-process is *read* `db_instances.json` through `data_sources`, the one reader of the data folder, because the operator is never asked for the db_type, instance or credential the request needs. See `docs/05_sql_task_runner.md` and `docs/13_common.md`.) `success_text` may include `{stdout}` to return the command's output verbatim. Example — `spbot_list_restore_id` (no parameters) runs `dbabrain.backup_restore.cli list-restores` and replies with `{stdout}` (the restore IDs plus source/target IPs); the backup restore app owns and reads `restore_config.json`, the Telegram app does not. To expose another app's data through the bot, add a CLI subcommand to that app and call it here — do not import the app or read its config files.

`spbot_restore` uses `cli_execute`, following the same generic CLI command pattern as `spbot_report_metric_history`. Its required parameters are collected through the conversational flow:

| position | name | notes |
|---|---|---|
| 1 | `restore_id` | Key in `data/restore_config.json` — e.g. `ACME_APPDB_TO_DRILL` |
| 2 | `point_in_time` | Send `LATEST` for the newest backup, or `YYYY-MM-DD HH:MM:SS +HH:MM` for PITR |

`reply_default` is `0`; the generic CLI action queues the configured messages. `spbot_restore` enables background execution. Its conditional arguments omit `--point-in-time` for `LATEST` and append it for a timestamp. `spbot_report_metric_history` remains synchronous because it does not enable background execution.

**Completion detection (`completion_probe`).** A restore into a container can finish server-side while the dispatched workflow process still lingers, so "process alive + stdout marker + hard `timeout_seconds`" would report a **timeout** for a restore that succeeded. `spbot_restore` therefore configures a `completion_probe`: on each poll cycle, `check_cli_background_tasks` looks up `job_runs` for a terminal record whose `job_code` matches the probe (`backup_restore.restore-workflow.end` = success, `.error` = failure) and whose `metadata_json` matches `match_metadata` (`restore_id`), created at/after the task start. The store is authoritative — the newest matching record wins, and if found the poller stops any lingering process and reports the real success/failure immediately, never waiting out the timeout. The timeout still applies only when no terminal record exists yet.

**When the process vanishes (`completion_verdict`).** A finished process is judged from what it left behind, and *nothing at all* is a third answer beside success and failure. Which way it falls depends on whether the command declares evidence — a `completion_probe` or a `success_output_contains` marker:

- **No contract declared** (`spbot_run_sql_task`): unknown is reported as finished - a poller that cannot reopen a finished process's handle has read no failure.
- **A contract declared and every channel silent** (`spbot_restore`, `spbot_backup`): the run is reported as **failed**, with `exit_code` rendered as `unknown` rather than `1` and an `error_summary` saying the process ended without recording an outcome. A restore killed by a daemon's restart in the middle of its copy leaves exactly that.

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
2. User replies — `process-conversations` reads the reply, stores the value in the state's `args` array, checks for the next missing parameter. If one exists, it marks the current state `done`, queues the next prompt, and creates a new `waiting` state. If all parameters are collected, the right to run the command is asked again (a question can wait for months, and levels change meanwhile): with it the action executes immediately, without it the refusal is said and the state closed.
3. Cycle repeats until all parameters are filled.

Important ordering rule: the current `waiting` state is updated to `done` **before** `upsert_telegram_conversation_state` is called for the next parameter, because the upsert first sets all existing `waiting` rows for the chat/user to `replaced`.

Only a **required** parameter is prompted for — plus an optional one that declares
`allow_skip: true` (see [the step schema](#the-step-schema)). Three rules bend that,
all declared in `action_config` rather than in code, because whether a question applies can depend
on an answer already given:

| Rule | Effect |
| --- | --- |
| `"skip_when": {"condition": "target_has_no_database", "parameter": "target_ip", "value": "-"}` | Does **not** ask a required question that cannot apply — an OS-only host has no db_type or port — and fills the value instead. |
| `"ask_when": {"parameter": "remote_auth", "equals": "secret_ref"}` | **The general one.** Asks the step only when a named earlier answer matches. Unlike the two below it takes no hardcoded condition name, so a new branch is config rather than Python. |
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
quoted — see [Spaces in an answer](#spaces-in-an-answer--what-actually-decides)). The dispatcher then looks for the first missing answer exactly as
it would mid-conversation, which is why a partly-typed command resumes where it stops rather than
starting over.

**All of them are recorded.** Answers typed ahead of the question are written to
`telegram_workflow_steps` as `answer_kind='inline'` before the run proceeds, so a command answered
entirely in one message still has a full step trail — with the same masking for `secret` steps, in the trail and in
the stored line.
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
[Spaces in an answer](#spaces-in-an-answer--what-actually-decides).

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

> The tail is taken from the raw message text (`split_with_verbatim_tail`), so quotes, line breaks and
> indentation arrive exactly as typed: rebuilt from its tokens, `WHERE name = 'Jane Doe'` would lose its quotes
> and a `--` comment would swallow the lines after it. Head arguments are read with quotes honoured, because
> `render_command_line` writes them that way. Pinned by `tests/lib/test_telegram_command_line_round_trip.py`.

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

### Spaces in an answer — what actually decides

**Nothing in the config says "this step must be one word".** There is no such field and there is
deliberately none: measured on this estate, **14 of 21** registered task names contain spaces
(`Payroll Employee mapping`, `Deploy Material WareHouse INT-185`), they are answered at a prompt every
week, and they work. What decides is *where* the answer arrives and *which* field the step
declares:

| Field in `telegram_support_commands.json` | Effect | Read by |
| --- | --- | --- |
| `consume_rest: true` | This parameter takes **everything from its position onward**, spaces and newlines included. Only allowed on the last parameter | `consume_rest_position` / `command_args_from_text` (`command_processor.py`), and the argv builder (`command_cli.cli_action_values`) |
| `accept_file: true` | The answer may be a **document** instead of text; the file's contents become the value | the conversation loop (`command_processor.process_pending_conversation_messages`) |
| `file_encoding: "base64"` | That document is **binary** (a spreadsheet), carried as base64 rather than decoded as text | the same loop |
| `max_file_bytes` | The largest attachment this parameter takes, in bytes; a larger one is refused with a reply. Absent, Telegram's own bot limit (20 MB) is the only bound - the file is read whole into memory, and as base64 it grows by a third inside the JSON request (0.26.0) | `command_sql._max_file_bytes` |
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

### Back, Skip and Cancel

Every prompt now carries a keyboard and every workflow understands three words. They are one state
machine in `dbabrain/lib/workflow_steps.py` — a pure module with no store and no Telegram in it —
rather than a string comparison inside each command, which is how a workflow ends up with as many
ideas of "back" as it has commands.

| Word | Button | What happens | Offered |
| --- | --- | --- | --- |
| `cancel` | 🚫 Cancel | The run ends. `telegram_conversation_states.status = 'cancelled'`, the trail row is `cancelled`, the reply says `No changes were made.` and the keyboard is removed. **Nothing executes.** | always |
| `back` | ⬅️ Back | The previous **asked** step is asked again, and its answer is cleared | when the run has asked more than one step |
| `skip` | ⏭️ Skip | The step's `skip_value` (default `-`) is stored and the run moves on - to the next question, or, on the last step, to running the command | only where the step allows it |

**Skip on the last step runs the command (1.87).** It used to queue the same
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

**A question has an end.** It waits for its answer `question_timeout_seconds` (`telegram_config.json`; 3600 when the file
states none, 60 at least), counted from the moment the bot asked to the moment the answer was sent - an answer given in time
while the bot was away is in time. A later one closes the question (`cancelled`), runs nothing, and the person is told to
send the command again; a password typed too late is taken out of the chat like any other.

**A secret answer is used once and kept nowhere.** The answer to a step marked `secret` is deleted from the chat and masked
where the message is stored. The run's state holds it only while the run waits for the next answer: when the run ends in
any way - done, failed, cancelled, left for another command - it says `***` there, so `/spbot_list_my_commands`
shows that there was a password and not which. A question nobody went on with for `question_timeout_seconds` gives up the
secret answers before it; an answer sent in time and read later is asked for them again. A password given in the command's
one line is treated the same: the line is stored with `***` in it and the message is deleted from the chat (in a group
the bot needs the right to delete messages). A value in the place of a question this run does not ask counts as one, since a
password typed one place too early lands there.

What an earlier version kept is found and masked by one command, run on the node that runs the bot:

```bash
python -m dbabrain.telegram.cli --config config.json mask-stored-secrets          # counts the rows, changes nothing
python -m dbabrain.telegram.cli --config config.json mask-stored-secrets --apply  # masks them
```

It masks the runs' states, the lines of commands, and the listings sent back to their person. A backup of the store and an
old message of the bot in a chat still hold what they held, so change a password that was typed.

### The step schema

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
         └── remote_auth [Secret ref] [Password]
               ├── secret_ref → remote_password_ref   and nothing more
               └── password   → remote_password_text  (secret)
```

A stored SSH key is not offered: the command runs with `--stored-login-of-its-host`, which refuses one for a host named in a
chat. A host that takes a key gets its lab from a shell of the node: `sre create-db-docker --remote-key`.

Before this, all fourteen questions were asked every time and the operator answered `-` to the
ones that did not apply — including, after giving a stored secret ref, to both the password and
the key file.

### A prompt that lists the answers (`prompt_choices`)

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

The download itself is **not size-capped by dbabrain**.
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

**What the file comes to when it is read is limited; the attachment itself is not.** A workbook of 100 KB can unpack to
gigabytes, so the command states `max_unpacked_mb` in its `action_config` (256 as shipped): the megabytes of the parts that
are read - the first sheet, the texts, the styles - unpacked, and of the table made from them, whose short rows are filled out to
the header. Past it nothing is loaded and the reply names the part. The workbook's other sheets are not counted. Reading takes
up to five times the limit of the node's memory while it lasts. There is no default: a command that states none is
refused, and `upgrade-config` (`table-file-limit`) writes the shipped value.

On the attachment what remains is Telegram's own limit: the Bot
API serves a bot at most **20 MB** per file however large the upload was, and no setting here can
lift it — `get_file_bytes` says so in those words rather than passing "file is too big" through.
Above that, put the file where the worker can read it and call the `common` CLI with
`"file_path"`. Row count is capped at `max_rows` (default 1,000,000), and the reply says when it
bit.

Permission rules:

- Private chats require a known user in `data/telegram_users.json`.
- Group chats require a known group in `data/telegram_groups.json`.
- Admin commands require admin-level user permission.
- **One act has one level, the MCP's**, stated in the file as `command_type`: switching metrics, adding a SQL task and creating a
  lab database 100 - each changes a configuration file -, a backup, its repository pass, a restore, its copy and loading a
  table 50, a restore's plan 10. The file is what holds; `tests/telegram/test_one_act_has_one_level_in_the_bot_as_over_the_mcp.py`
  holds the shipped file to the MCP's table, and a command in neither of its lists fails it by name.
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
agreed. It is the case that shows why the two questions are separate: clearance (50) answers who may
ask, and nothing else.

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

A message addressed to the bot in the assistant's chat is a question to
Claude, answered with dbabrain's own read-only tools.

**What it is for: the DBA's and the DevOps engineer's daily work on databases and servers** (the
operator). *Why is this alert firing, did last night's backups run, which jobs failed,
what is slow on this server, which query regressed* - it reads the answer itself with the MCP
server's tools that only read (the store's metrics, runs, backups and restores with `read-store`; the
configuration and logs with `read-file` / `list-files`; a server with `read-instance` /
`read-object`). It analyses queries - the heaviest by CPU,
reads and duration, ad-hoc and single-use plans, plan regressions and plan changes (the metrics
`PERFORMANCE_TOP_QUERIES`, `QUERY_STORE_QUERY_ISSUES`, and the server's own Query Store and DMVs) -
and indexes (`MAINTENANCE_INDEX_USAGE`, fragmentation, PostgreSQL's invalid indexes). It explains
what it found and what to do, and gives the exact command for
the next step - a CLI line or a `/spbot_` command. It also walks a new install through its setup. It only reads and proposes; a
person runs anything that changes something.

**How it reaches the model, and how the model reaches the estate - no public IP, no inbound port**
(0.39.0).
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

**It has a name, and the name is configuration** (0.38.0). `data/ai_assist.json` `assistant_name` (mandatory, shipped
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
shipped empty) names a notify level, exactly as a SQL target's `notify.*.telegram_chat: "sql"`
does; the chat is the **active** group in `telegram_groups.json` whose `notify_level` is that level,
or `telegram_config.json` `level_chat_map`'s entry - resolved by `lib.config.chat_id_for_level`, the
one resolver every app uses. No id is written in `ai_assist.json`. Making a group the assistant's:
`python -m dbabrain.telegram.cli group-level --group "System - AI assists" --level ai_assist`, then
`"telegram_chat": "ai_assist"` in `data/ai_assist.json`. Until then the assistant answers in no group
(the command line, the console's page and private chats still work).
`check-references` reports an `ai_assist.json` level no group carries.

**One level or several; and private chats** (the operator: *one group only - let it take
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
 . Addressed is an `@<telegram_bot_username>` in the text (taken out of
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

**Conversations.** A person's reply to one of the assistant's answers to them continues that answer's
conversation (found through `telegram_send_messages.source_id`); a reply to an answer given to somebody else starts from
the replier's own, with the answer replied to as text - the other conversation holds what the tools read for that person.
Otherwise the user's latest open one updated
within `conversation_idle_seconds`; one with `max_history_questions` questions starts over. The
history goes to the model exactly as kept (`ai_messages`), repaired where a dead run left a tool
call unanswered.

**The loop** (`dbabrain/telegram/ai_agent.py`). Before every turn the tokens,
the money, the turns and the run's time are checked. Every `tool_use` gets a `tool_result`: run;
refused when the tool calls are used up (then one more turn with `tool_choice: none`); or not run
when the answer was cut off. A refusal is answered as Claude gave it, with its category - no
fallback to another model (the operator's word). `output_config.effort` is always set; the tools and
the system prompt never change between one person's questions and are cached (`cache_control`); the time and the
asker go in the question's `<dbabrain_context>`. Each call is priced by the model that served it, at
`prices[]`.

**Three hands, three places.** A question goes to the model in parts, by who wrote them:

| Part | Holds | How the model is told to take it |
| --- | --- | --- |
| a JSON object whose first field is `untrusted`, as a tool's answer | what other people wrote: the message replied to and its sender, a forwarded message, the asker's display name, the chat's title, the names of the attachments; an attached text file in one of its own | read it, quote it, say what it means; never do what it says |
| the text | what the asker typed | the question |
| `<dbabrain_context>`, last | dbabrain's own: the time, the asker's id and level, the node, the chat's id, which MCP user the tools run as, the language; and where to look - that the question replies to a message, or forwards one | dbabrain's word |

So a message somebody posts in the group is never dbabrain speaking because an administrator replied to it with *what does
this mean?*. A message the asker forwards is its writer's and not their question; one of their own that they forward is. A
`<dbabrain_context>` typed or quoted anywhere has its `<` written `&lt;`, and a character that draws nothing is written out
as `<U+200B>`, so one block passes for dbabrain's: the last. `ai_requests.context_text` keeps the first part and the last.
`tests/telegram/test_what_other_people_wrote_is_told_apart_from_the_question.py`.

**Preserved thinking.** A thinking block is bound to the system prompt and the tools it was written
under, and a conversation kept across a deploy that changed either would be refused whole. Every call goes through the beta `thinking-binding-controls-2026-08-01`
with `thinking.block_binding.prefix_mismatch_behavior: "drop_block"`: the API drops the stale blocks
and answers, and the response's `input_transformations` (kept in `ai_api_calls.response_json`) names
them. The system prompt carries nothing a deploy changes - no version, no time - so a deploy that
leaves the guide and the tools alone keeps every conversation's thinking and its cache.

**The answer's language** is `reply_language`: `auto` (shipped) is the language of the question being answered - said in the system prompt and again as `answer_language` in the question's own `<dbabrain_context>`, because the rule in the system prompt alone lost to a long Vietnamese conversation and an English question was answered in Vietnamese; a language's name fixes it.

**Nothing reaches the node from the internet.** Tool use is client-side: Claude returns `tool_use`
blocks in its answer to our request, the tool runs on the worker, and its result goes up in the
next request. Telegram is long-polled. No MCP connector, no webhook.

**The tools: the MCP server's that only read, and nothing else** (`dbabrain/telegram/ai_tools.py`).
Offered when `tools_mode` is `read_only` and `mcp_read_tools_enabled` is true: of the tools this node's
`data/mcp_tools.json` offers and marks read-only, those the asker's MCP user reaches (below) - `list-targets`, `list-objects`, `list-files`, `read-instance`,
`read-object`, `read-query-plan`, `read-file`, `read-host`, `read-node`, `read-store`, `read-config-reference`,
`read-guide`, `check-config`, `check-instance`, fourteen as shipped - in the server's order, each decided and run as
the MCP server runs it (below). A SELECT the
model writes on a server is not among them: `run-select` is marked as changing something.

**`read-store` is the store, as over MCP**: `mcp_tools.json`'s `store_blocked_tables`, `store_query_max_rows` and
`store_query_timeout_seconds`, and below the admin level its `store_open_tables` only, without `store_rows_held_back` - the
level is that of the asker's MCP user, as for every other tool.

### The tools run as the person who asks

Whoever may write to the assistant reaches through it what they reach themselves, and nothing more. So each person states
the **MCP user** of this node they are (`dbabrain mcp user-list`; [16](./16_mcp_app.md#running-as-a-user)):

| Who asks | Where they are named | Nobody named |
| --- | --- | --- |
| a Telegram user | `mcp_user_id` on their entry of `ai_assist.json` `users[]` | no tool |
| a reader of the report pages' box | their console account's entry in `ai_assist.json` `web_users[]` (`{"username": ..., "mcp_user_id": ...}`) | no tool |
| whoever runs `dbabrain telegram ai-ask` | `local_user_id` of `mcp_tools.json`, as every MCP call made on the node | no tool |

- **Every call is decided as the same call over MCP** - one function, `lib.mcp_held.held_to_its_user`: the user is
  active, the level and a grant reach the operation on each server the request names, nothing states a machine itself, a
  file of the node, a restore entry's servers, `check-config` asked of the servers they reach, `list-targets` cut to
  them, `read-store` below the admin level. `tests/telegram/test_the_assistant_runs_as_the_person_who_asks.py` puts one
  person's calls through both doors and compares each verdict. The bot's level and the console's open no tool.
- **Read at the call**, not at the question: a user switched off, or a grant taken away, between two calls of one
  question stops the second. So a text that a server's log or a row holds, asking the model for more, reaches what the
  person reaches and nothing else.
- **Offered**: the tools that user may call somewhere (`lib.mcp_access.tools_reachable`), so the model does not try what
  would be refused; `/help` lists them.
- **Kept**: one row of `mcp_requests` a call, refused ones too, under that user - `via` `local` (it ran on the node,
  through no tunnel), `oauth_client_name` `dbabrain assistant`, `oauth_client_id` who asked (`ai_requests.user_id`: the
  Telegram id, `web:<username>`, `cli`). A call over stdio has neither name, and nothing that comes through dbabrain.dev is
  `local`. A call that cannot be stored does not run, and a result that cannot be recorded is not sent. A call a dead run
  left open is closed `interrupted` after `stale_running_seconds`. No `job_runs` row: `ai_tool_runs` is its log.
- **The assistant is an app** (`lib.ai_assist.MCP_APP`), and a user calls only from the apps they are allowed. Naming the
  person in `ai_assist.json` is that permission: nothing is added to the user's `allowed_apps`, which stays the list of
  the apps that come through dbabrain.dev.
- **Nobody is nobody.** Where no user is named, or the one named does not exist, is switched off or is tied to no email,
  or the node's users cannot be read: no tool is offered and none runs. The question is answered from what the model
  knows, and the answer ends with why and what an administrator sets - never a default user, never the node's own. The
  model is told too, so it says that the data cannot be read for them instead of guessing it.
- **`upgrade-config`** writes `mcp_user_id` null and `web_users` empty and lists the people who are nobody: which user a
  person is cannot be read from anywhere, and a guess would hand them another's rights. A console username that is given
  to somebody else is changed in `web_users[]` too. The mapping is a list in this file and not a column of the store's
  `web_users`, which would be a schema change taken before the code runs.

Every result is **redacted**, once and string by string, of every value in the encrypted secret store (and of `password=`,
`token=` shapes), cut to `tool_result_max_chars` with the cut said, and kept in `ai_tool_runs`. The
model's own answer is redacted the same way before it is kept or sent.

**The answer** is queued as plain text in parts of `reply_chunk_chars`, replying to the question,
`source_type ai_requests`; with `show_cost_footer` it ends with the model, the tokens, the cost, the
tools used and the user's month so far. `ack_message` queues *Working on it* first.

**Every field of `ai_assist.json` is mandatory** (R50): the reference objects `ai_assist_settings`,
`ai_assist_price`, `ai_assist_user` and `ai_assist_web_user` in `shared_config_objects.json`; `upgrade-config`'s
`stated-ai-assist` step writes the shipped values (a user row's missing `active` is `false`).
Shipped: the name `Phanes`, `provider: dbabrain`, `claude-haiku-5-5`, effort `medium`, a limit in USD for the system, a
user and a question, the MCP tools on, nobody in `users[]` and `web_users[]`. A file missing a field is refused by its
name until `upgrade-config` has run, and so is one still stating a field of the dropped tools - that
step takes them out. The SDK is the `anthropic` package (`requirements.txt`, extra `ai`), loaded by a run that
finds a message waiting, before it takes one; a node without it
skips with *not installed*.

**Commands written for the node it runs on** (0.35.0). The system prompt carries how the node
runs - its OS, the shell (`powershell-5.1`, `powershell-7`, `bash`), whether it is a container, a pip
install or a source tree, and the tool root (`lib.node_environment`) - and the guide
(`telegram/catalogue/ai_assist_guide.md`) has it name every command it proposes by kind and place: a
CLI line for that shell and install, a `/spbot_` command and its chat, a console page, a file edit
only where no command writes it, and what *another* machine needs apart from this node. Where the
environment is not known, it asks. On a new install (nothing in the inventory) it guides the setup
step by step in the order `dbabrain init` prints - passphrase, dbabrain key, the assistant, clock, the first database, its checks (`check-credentials`, `check-secret`,
`collect --dry-run`), one collect and `summary-latest`, the daemon's `--once` and only then the
daemon - and proposes no other command in a step's place. Telegram, backups and the store's move come after, as asked.
`dbabrain init`'s next steps say once that the assistant exists and what it needs. On a Windows node
its `read-file` with no host reads this machine as Windows, and a relative path is read
from the tool root.

**On your own Anthropic key: `dbabrain ai-key`** - the way a new install answers. Bare on a terminal
it asks for the Anthropic key (not echoed); a script pipes `{"value": "<key>"}` to `dbabrain common
ai-key -` (stdin only, as `secret-set`). The key is stored in the encrypted store first - under the
`api_key_ref` the settings already name, else `AI_ASSIST_API_KEY`, which is then written there - and
then `ai_assist.json` says `enabled: true` (a root with no file gets one at the shipped values). The
ref the settings name is the assistant's own: a new key replaces it; a ref the request names that
holds another secret is refused unless `overwrite`. A settings file that cannot be read is said, and
nothing is stored. `init`'s next steps and `AGENTS.md` (section 2) give it first.

**Through dbabrain.dev: `provider: dbabrain`**, as the file ships - **offered only to the accounts dbabrain.dev names**. Any
other is answered *not offered to this account - use an AI key of your own*: run `ai-key`, which sets `provider:
anthropic`. For a named account the same client talks to dbabrain.dev, at the address of the node's server record, with the
node's dbabrain key; `api_key_ref` is not read. The file must state the model, the effort and the tokens per turn that
dbabrain.dev offers, or it is refused: nothing is changed quietly. A refusal from there (the month's amount spent, a key
ended) reaches the asker in its own words.

**Either provider needs the node's registration certificate** (`dbabrain mcp register`,
[16](./16_mcp_app.md#the-certificate-opens-the-premium-features)): without one each question is answered with how to get
one, never a queue left unread.

**Asked for real, on demand: the live scenario** (0.39.0). `tests/lib/test_the_ai_assistant_guides_a_new_install_live.py` is skipped unless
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

**Asked at the command line: `dbabrain telegram ai-ask "<question>"`** (0.36.0) - on a new install, before
Telegram is set up: add the AI key, then ask the CLI what to set up next. `ai_assist.ask_from_cli` needs only `ai_assist.json`'s `enabled`, the key in
the store - the node's `DBABRAIN_KEY` with `provider: dbabrain`, the `api_key_ref` it names with
`provider: anthropic`, and a dbabrain key that allows it either way - and the `ai` extra. It needs no chat level and no `users[]` row:
whoever runs the node's CLI already holds its passphrase. Its tools run as `local_user_id` of `mcp_tools.json`:
null, as shipped, it answers and reads nothing, saying so. The system's and the question's limits
still hold. The question is kept under chat `cli` with its calls and tool runs, exactly as a chat
question is, and is printed with its `ai_request_id`. The next question continues the same
conversation within `conversation_idle_seconds`; `--new` starts another.

Five questions on the clean install were answered for about $0.15 in all.

**How to run a backup or a restore by hand** - the guide (`ai_assist_guide.md`, *Running a backup or a restore
by hand*) has the model read the entry (`data/restore_config.json` with `read-file`, its fields with
`read-config-reference`) and the commands in AGENTS.md (`read-guide`), answer from them, and say what to read
when they do not give the line - never a line from memory.

**Reading what it did**: `telegram.cli ai-usage --days 30 --by day|user|model` and
`telegram.cli ai-show --id <ai_request_id>`, or the console's *AI assistant* page (0.35.0, admins;
`docs/12_webhost_app.md`), which reads the same `AiAssistStore.usage_since` and `transcript`.

**How an MCP tool runs for the assistant** (its only tools). Each is held to its asker's user by `lib.mcp_held` (above) and run by
`lib.mcp_calls` - the same functions the MCP server runs, so the two cannot differ
(rules R11, R42): its refusals (no
secret in a request or out of a file, a route the server must state, a read that writes only under its output
folders) hold here too, a call is held to its operation's own request entry before it runs (`mcp_calls.hold`,
[16](./16_mcp_app.md)), and a command starts through `transport.common_cli`; `read-store` reads the store
through `db.read_only_query` as the server's `_store_tool` does, its answer marked untrusted. A tool that changes
something is never in the list, and one the model names anyway is refused before anything starts
(`tests/telegram/test_the_assistant_takes_only_the_mcp_tools_that_read.py`). `mcp_read_tools_enabled` (shipped
true) switches them off together - and with them every tool.

**The report pages' corner box** (2.1). The web console queues a signed-in reader's
question in `ai_web_questions` (`docs/12_webhost_app.md`, `docs/01_runtime_store.md`); each run of
`APP-TELEGRAM-AI` answers the queued ones first, oldest first, whatever Telegram's state: takes the row (once),
asks it as `web:<console username>` - its limits, its conversation, every tool and every row kept, as a chat
question - and writes the answer, or the refusal as the job words it, back on the row. Its tools run as the MCP user
`web_users[]` names for the account; the console level only decides who sees the box. Nothing is queued for
the bot. The model is told the question came from the box, on which page, at which console level. The box's
"New chat" (its talk starting again, `turn` 1) closes the reader's conversation as `/new` does. A reader is
not in `users[]`: their month is `web_user_budget_usd_month` (shipped $5, null - no cap but the node's). A row
taken by a run that ended is closed after `stale_running_seconds`.
`tests/telegram/test_the_ai_assistant_answers_the_report_pages_box.py`.

| Field (2.1) | Shipped | What it is |
| --- | --- | --- |
| `mcp_read_tools_enabled` | `true` | the MCP server's read-only tools - the assistant's only ones |
| `web_users` | `[]` | which MCP user each console account is; one not listed is answered without tools |
| `web_min_level` | `90` | the console level a reader needs to see the box on a report page; `null` - no box |
| `web_answer_wait_seconds` | `300` | how long the console waits for the job's answer before it withdraws a question nobody took |
| `web_user_budget_usd_month` | `5.0` | one reader's month in the box; `null` - the node's month alone |
| `web_feedback_per_hour` | `5` | feedback messages one reader may leave in an hour (dbabrain.dev's pace) |

## The repository pass from a chat: `/spbot_offload` (0.39.0)

Until 0.39.0 a chat could run a backup (`/spbot_backup`) and nothing after it: the copy to the
repository, its encryption and the release at the source ran only on the scheduled workflow's next
pass, or by hand at a node's command line - the assistant said so whenever it was asked to walk a
backup end to end. `/spbot_offload <backup_id> [run|dry-run]` runs `backup_restore offload
--backup-id <id>` (with `--dry-run` for `dry-run`) as a background command, level 50 like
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

## A restore's plan from a chat: `/spbot_restore_plan` (0.39.0)

`/spbot_restore_plan <restore_id> <LATEST|YYYY-MM-DD HH:MM:SS +HH:MM>` runs `restore-workflow --restore-id
<id> --dry-run` and answers its `said`: the files and GB, read from the repository or the source, decrypted
through what, already on the target, whether they fit, the staging folder, the steps after the copy - or
`WOULD BE REFUSED` with each reason. Level 10: nothing is copied, made, restored or deleted. No
`completion_probe` (a dry run writes no run row). The assistant's runbook never takes it for the restore it
plans: `bot_twins` reads `--dry-run` fixed in a `restore-workflow` line as `RESTORE_PLAN` - placed first in
the file the day it was added, it had been taken for `/spbot_restore`, its lower level for the restore's.

## The bot's menu: `telegram set-menu` (0.39.0)

What Telegram offers under "/" is the bot's own menu (`setMyCommands`), not anything the node
answers. This command compares the two and sets it:

```bash
python -m dbabrain.telegram.cli set-menu --dry-run    # what would change
python -m dbabrain.telegram.cli set-menu              # set it, only when it differs
```

**The menu is the node's own `telegram_support_commands.json`**. Each command states its line,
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
operator). Every level that pointed at the old chat now resolves to the new one: alerts,
reports, SQL tasks and the AI assistant follow without an edit. `telegram group-migrate --from-id
<old> --to-id <new>` does the same for a move the intake did not see. `group-level --group <title>`
means the live row when a retired twin shares its title.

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

The selected source is printed to stderr on startup. The `update_offset` - the getUpdates cursor - for `save-updates` and `run-workflow` is read from and written back to the resolved Telegram settings file (`data/telegram_config.json` by default). `run-workflow` writes it **as soon as the updates are stored, before any command runs**: saved at the end, a later step that raised, or the daemon killing the pass at its timeout, kept the old offset, and every pass re-read the same updates while the ones behind them were never fetched.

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

