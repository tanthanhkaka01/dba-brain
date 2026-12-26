# 15. Transport (the one client of `common.cli` and `db.cli`)

`dbabrain/transport/` is **the one place that starts `common.cli` or `db.cli`** and hands back what it
answered. It decides nothing and performs no operation of its own: the command is built in `lib`,
the answer is read in `lib`, and `transport` runs the process between the two.

> **`lib` builds the command. `transport` runs it. `lib` reads the answer.**

It is the smallest component in the tree, and that is the point of it. Everything that has to be
*decided* about a call - what the command line is, what goes on stdin, how the bytes are decoded,
what the envelope means - is a pure function and lives in `lib`, where it can be tested without a
process. What is left is the part that cannot be pure: starting the process.

---

## Why it exists

`lib` is the layer everything imports, and it holds values and rules: it starts no process (R07). So `transport` starts exactly two things, the two CLIs every component is
meant to reach: `common.cli` (operations) and `db.cli` (the runtime store's commands).

The places the launch could have gone, and why each was refused:

| Where | Why not |
| --- | --- |
| `lib/process.py` | the same breach under another file name - `lib` would still start processes |
| `common/command_runner.py` | every app would import `common` (R03), and `common` would start a process (R05) |
| a copy in each app | the same function in every app (R11), each free to drift |
| each call site calling `subprocess` itself | every call site repeating the error handling a caller needs, and each one a chance to get the stdin/argv rule wrong |

So the launch got a layer of its own, named for the one thing it does, with its own rules and
guards. It is not an escape hatch: it starts `common.cli` and `db.cli` and nothing else, it imports
only `lib`, and nothing below it may import it.

## Where it sits

```
          python -m dbabrain.common.cli | dbabrain.db.cli   (JSON on stdin, envelope on stdout)
                                   ▲
                                   │ starts
  app ──import──▶ transport ──import──▶ lib ◀──import── common
   │                                    ▲
   └──────────────import────────────────┘      (and db)
```

| Layer | May import | May not |
| --- | --- | --- |
| an app | `lib`, `transport`, `db`, `logging_ops` | `common` (R03), another app (R01) |
| `db` | `lib` | `transport`, `common`, an app |
| `transport` | `lib`, the standard library | `common`, `db`, any app (R39) |
| `common` | `lib` | `transport`, `db`, any app (R04) |
| `lib` | `lib` | anything else (R06), and it starts no process (R07) |

## The rules (in [`rules.md`](./rules.md))

- **R38 - `common.cli` and `db.cli` are started only through `transport`.** No other code starts
  them - not an app, not `lib`, not `db`.
- **R39 - `transport` imports only `lib`; no shared layer (`lib`, `common`, `db`, `logging_ops`) imports `transport`.**
- **R40 - Inside `transport`, one function starts a process**: `transport/process.py::execute`. It
  is the only `subprocess` in the package, so there is one place to read to know how every
  cross-component call behaves. A process that stays (below) is started by that same function.

## What is `transport`'s, and what is not

| Starting | Whose | Why |
| --- | --- | --- |
| `common.cli` / `db.cli` with a JSON request | **`transport.common_cli`** | the API every component reaches operations and the store's commands through |
| another app's CLI from an app's code (the four there were - `reports` -> `metrics.cli collect`, `telegram` -> `reports.cli`, `telegram` -> `sql_tasks.cli list-tasks`, `control` -> `sre.cli create-db-docker` - are gone since 0.24.0) | **nobody - refused (R42)** | what two apps share is a rule (`lib`) or an operation (`common`), not one app driving another's CLI |
| the Telegram routing a notification needs (`route`, `groups`) | **no process at all** - `lib.telegram_route` | it is a function of the configuration (`lib.config`), so it is read in-process; it used to cost a process per level |
| the daemon running `app_commands.json` | **not transport** - `jobs` (named exception to R42) | the command line is configuration the scheduler executes, not a call one component's code makes to another |
| the bot running its configured command templates | **not transport** - `telegram` (named exception to R42) | the same: executing a configured line is the bot's work |
| a component re-launching its own CLI (`sre` steps, the bot's detached exit) | **not transport** - the component | not another component |
| an operator's script (a Python metric collector, a SQL task's Python input) | **not transport** - the app | not a component at all |
| a host tool - `ssh`, `sqlcmd`, `docker`, `ansible` | **not transport** - `common` (R10) | reaching a host is an operation, and operations are `common`'s |

## The pieces

| Module | Holds |
| --- | --- |
| `transport/common_cli.pyi` | **generated** (`lib.request_types.render_transport_stub`): one overload per command, so `run("restore-full", ...)` is typed `RestoreStepAnswer` and a key read from it that the answer does not carry is a mypy error - the class of the 0.22.0 rename that left every script-driven restore RESTORING. Changes no behaviour; `tests/transport/test_answers_are_read_by_the_keys_they_carry.py` runs mypy over the package and fails on that error alone |
| `lib/common_cli.py` | `CommandSpec` - the executable, the arguments, the stdin bytes, the deadline, whether stderr streams; `build_command()`; `read_answer()` and `CommonCliError` - the envelope read back. Pure. `read_answer` returns `(success, data, error)` as before, unpacked as three, with the answer's `error_kind` on `.kind`; `CommonCliError.kind` carries it into the app (`internal` when the command gave no answer at all). For a process that stays: `build_standing_command()` - the command line `<command> - --standing`, which carries no request |
| `lib/standing_form.py` | What the two ends of a standing form spell the same way, and neither may import from the other (`common` never imports the client of its own CLI - `tests/tree/test_import_boundaries.py`): `FLAG` (`--standing`); `request_line()` - one request as one line of strict UTF-8; `state_line()` / `read_state()` - the line a standing process writes about itself, written and read. Pure |
| `transport/process.py` | `execute(spec, *, stay=False)` -> `ProcessResult(returncode, stdout, stderr, error, process)`. The one `subprocess.Popen`. A one-shot is handed its request, waited for and read; a process that could not start or ran past its deadline comes back with `error` set, never as an exception the caller has to know the type of. One past its deadline is ended with everything under it (`lib.process_liveness.stop_and_collect`: the `ssh`, the client or the script it was waiting for), and so is one whose caller is interrupted. `stay=True` returns the process running, in `process`, with nothing written to it and no deadline on it. `reap(process, seconds)` waits for one to end |
| `transport/common_cli.py` | `run()`, `run_allowing_failure()`, `spawn()` - one request to one process of its own |
| `transport/standing.py` | `keep(command, processes=, max_requests=, leave_seconds=)` -> `Standing`; `run()`, `run_allowing_failure()` - one request to one kept process; `kept(command)`; `NothingKept`. Processes that stay, below |
| `lib/telegram_route.py` | `telegram_route()`, `telegram_groups()`, `chat_id_for_level()`, `clear_cache()` - routing read from the configuration in-process, cached for a minute. No process: nothing in it is `transport`'s any more |

## Processes that stay

A batch in a process of its own pays for an interpreter, the tool's imports and a driver, most of the time to run one
statement. `transport.standing` keeps a few processes that take one request after another, for any command that has a
standing form - today `metric-batch` alone (`common/cli_standing.py`, [13](./13_common.md)).

```python
with standing.keep("metric-batch", processes=16, max_requests=200,          # the owner: one collect process,
                   leave_seconds=5) as kept:                                 # with its node's three numbers
    data = standing.run("metric-batch", request, timeout_seconds=132)        # any thread of that owner
```

**The owner keeps them over its three pipes and nothing else.** No socket, no file, no name another
process could open: a kept process is a child of its owner, in its process group, and is reached by
nobody else. `keep()` starts none. **The three numbers are the caller's - there is no default in this
layer, and it holds no number of its own**: how many processes exist at once, how many requests one
serves, and `leave_seconds` - how long a process that was asked to leave, or was ended, is waited for
(and, at most, how long the last words of one that ended without an answer are). The pass reads them
from its node's catalog ([04](./04_metrics_engine.md)). A request's deadline is its caller's, as a
one-shot's is; what a process wrote on stderr since its request is kept whole until the next request,
as a one-shot's is until it ends, and quoted in a failure's sentence by the one function that cuts a
one-shot's (`lib.common_cli.quoted`).

**The protocol** is the one-shot's, a line at a time. The process is started as
`python -m dbabrain.common.cli <command> - --standing` and writes a line about itself when its imports
are done (`{"standing": {"pid", "served", "retire", "detail"}}`, `lib.standing_form`). Then, for each request - one line of
JSON on its stdin - it writes the response the one-shot would have printed, on one line, and a line
about itself again. `read_answer` reads the response line exactly as it reads a one-shot's stdout. The
end of its stdin is its end.

**One request, one process, once.**

- A process is free or held by one request; a caller that finds none free starts one - **one start
  at a time**, and never more than `processes` exist. While one is starting, the other waiting
  callers take whichever comes first: a process a caller gave back, or the turn to start the next.
  So a burst of short requests is served by the few processes that were ready in time (on the
  build PC, a pass of 25 short batches run 16 at once used 5), and a burst of slow ones still gets
  one each.
- The request's deadline runs from the moment it is handed a process - from the start, when it
  started the process itself.
- **A request that got no answer costs only itself, and is said as a one-shot's is**:
  `ran past its deadline of Ns and was stopped, with everything under it on this node; what it started on another host may
  still be running there` (`lib.common_cli.past_deadline`; a pid that could not be ended is named instead), `exited N without a JSON response: <stderr>`,
  `could not run: <why>`; a process still running that wrote something else is
  `answered without a JSON response and was stopped`. The process is ended **with everything it
  started** (`lib.process_liveness.stop_started`, as a one-shot is) and the next caller that finds none free starts another.
- **Nothing is sent twice.** A request that reached a process is never given to a second one,
  whatever happened to the first: the command may have changed something. A process found dead
  while free was sent nothing, so it is replaced and no request fails for it.
- A process is ended after `max_requests` requests (its memory is bounded by that), and at once
  when its state line says `retire` - it changed its environment, its working directory or its
  socket default timeout, or left a thread running: what the end of a one-shot used to clean up.
  The answer it gave is kept.

**No way back to a process a request.** `run()` where nothing is kept raises `NothingKept` - not a
`CommonCliError`, so no caller records it as a command's failure - and a standing process that cannot
be started fails the request that needed it. Nothing here starts a one-shot in its place: a node
would be running the old cost without anyone having decided it.

**When the owner goes.** `close()` (also at interpreter exit) closes every free process's stdin, all
at once, ends what has not left in `leave_seconds`, and ends the ones still at work with what they started.
An owner that is killed closes nothing: each kept process reads the end of its stdin, and one in the
middle of a request ends what it started and itself (exit 3) rather than finish for nobody. Killed
with its tree or group - what the daemon does at a timeout, a stop or a deploy - they go with it as a
one-shot child does.

`report()` says what the processes did - started, requests answered, and why any was ended before
the close - which the pass puts into its run message.

## Decisions carried over

Each was a finding before it was a rule, and each stays exactly where the reader of the call is:

- **The payload goes in on stdin, never argv** (R14). Requests carry resolved passwords, and argv
  is readable by anyone who can list processes.
- **No deadline by default.** A restore can run for hours; the app command that schedules it carries
  the window, and the daemon owns it. `timeout_seconds` is for the caller that knows its own.
- **stderr is captured unless the caller streams it** - a lab build shows its progress live.
- **Bytes, pinned to UTF-8, strict going out and forgiving coming back.** A request that cannot be
  encoded is the caller's bug; one stray byte in a child's output must cost a character, not the
  answer (the em dash that was once reported at a position the script did not have).
- **Two readers.** `run()` raises when the command reports failure; `run_allowing_failure()` hands
  it back as data, because a failed backup is a recorded outcome, not a stop.

## Guards

- `tests/transport/test_transport_is_the_only_client_of_common_and_db.py` - R38, R39, R40.
- `tests/transport/test_one_function_starts_a_process_that_ends_or_one_that_stays.py` - the two
  endings of `execute`.
- `tests/transport/test_standing_processes_take_one_request_at_a_time.py` - processes that stay,
  against real ones: one request one process once, the three failures and their wording, the limit,
  one start at a time, the close, an owner that dies.
- `tests/tree/test_no_app_runs_another_apps_cli.py` - R42.
- `tests/lib/test_lib_is_pure.py::test_a_lib_module_does_not_run_a_cli` - R07, with no exception left.
- `tests/tree/test_import_boundaries.py` - `transport` is a shared layer and imports no app (R02).
- `tests/tree/test_docs_cover_every_component.py` - this page.
