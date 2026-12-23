# Logging Engine

## Purpose

The Logging Engine provides consistent file logging for every `dbabrain` app. It writes per-`log_scope` app logs, runtime stdout/stderr logs, a shared `errors.log`, and daily archives.

## Reading the logs from the console

The web console's Logging Engine page shows the current log for this node — newest line first, a
hundred at a time, older lines as you scroll — with a picker for which log. It reads the files
under `log_dir` directly; nothing ships them anywhere. The format this app writes
(`timestamp|LEVEL|app|host|function|message`) is what lets the console show level and function as
their own columns; a `*_runtime.log` line has the same prefix; one that does not start with a timestamp is shown whole.

See [12_webhost_app.md](12_webhost_app.md).


## Package / Files

- `dbabrain/logging_ops/`
- `logs/`
- `data/app_commands.json` field `log_scope`
- `config.json` fields `log_dir`, `console_level`, `file_level`

## Runtime Tables

The Logging Engine itself writes files, not tables. CLI modules and the App Command Daemon can also write operational rows to `job_runs`.

## Config Files

`config.json` controls log directory and levels. `data/app_commands.json` controls daemon-launched app log names through `log_scope`.

For `log_scope = "metrics"`, the app writes:

```text
logs/metrics.log
logs/metrics_runtime.log
```

The scopes in the shipped catalogue (`dbabrain/jobs/catalogue/app_commands.json`, which `init` writes as `data/app_commands.json`) are `sql_tasks`, `metrics`, `reports_create`, `sla_validate`, `telegram` (the bot and its assistant share it), `webhost`, `backup` and `control`. The daemon coordinator writes `jobs.log` and `jobs_runtime.log`.

## Data Flow

Input events come from app logger calls, stdout, stderr, and exception handlers. `logging_ops` formats each line, writes the app log, writes runtime output when stdout is patched, and duplicates error-level events into the shared error log.

Log line shape:

```text
DATE|LOGTYPE|APP|HOST|FUNCTION|TEXT
```

## How to Run

Show this node's app commands and their last `job_runs` rows:

```powershell
python -m dbabrain.db.cli --config config.json node-status
```

Run the daemon once to exercise per-command log scopes:

```powershell
python -m dbabrain.jobs.daemon --config config.json --once
```

## Useful Manual Queries

```sql
SELECT log_id, created_at, job_code, level, status, message
FROM job_runs
ORDER BY created_at DESC, log_id DESC
LIMIT 50;
```

## Common Issues

- Missing or invalid `log_scope` on one entry of `data/app_commands.json`: **the daemon stops with exit 1 and starts no command at all**. Read `jobs.log`, correct the entry, start it again.
- A refused request (`error_kind` `request`) is logged at LOGGING, not ERROR: it is not in `errors.log`.
- On a node sealed at rest an archived day under `logs/` is sealed too ([03](./03_app_command_daemon.md)).
- Logs appear under an unexpected filename: check the command's `log_scope`, not the Python module name.
- Runtime output is missing: confirm the entrypoint calls `patch_stdout(...)` or is launched by the daemon.
- Old logs are growing: daily archive exists, but retention cleanup is not implemented in the logging engine.

## Which day an archived log is named after

A live log is archived as `<name>_<YYYYMMDD>.log` under the day it was **last written**, on the
display clock - not under "yesterday". A file last written today is today's log and is left alone.


## Rotation on a Windows master, and one line per record

**Windows cannot rename a file another process holds open.** So on Windows `DailyArchiveFileHandler` opens, appends and closes
for each record, no handle outlives one write, and the archive check runs before each record: a rename that lost a race is retried on the next line, not the next day. POSIX renames an open file
and keeps its stream.

**A record is one line in the file.** A message carrying a newline - remote stderr, a driver error,
a traceback - would become lines with no `DATE|LOGTYPE|APP|HOST` prefix, so the file handlers write each
line break as the two characters `\n` (`handlers.one_line`); the console keeps real line breaks.

