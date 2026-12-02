# Security Policy

DBA Brain runs against production databases and holds the credentials to reach them. A bug here is
not a broken web page — it is a route into someone's estate. Reports are read seriously and
quickly.

## Reporting a vulnerability

**Do not open a public issue for a security problem.**

1. **Preferred:** GitHub private vulnerability reporting — on the repository, go to
   **Security → Report a vulnerability**. Only the maintainers see it, and it carries a private
   fork for the fix and an advisory when it is done.
2. **Fallback**, if you do not have a GitHub account or the form is unavailable: email
   **tanthanhkaka01@gmail.com** with `DBA BRAIN SECURITY` in the subject.

Please include: the version (`dbabrain --version` or the image tag), what an attacker gains, the
smallest reproduction you have, and — if the report concerns a live system — nothing that
identifies it. A redacted report is more useful than a delayed one.

### What to expect

| | |
| --- | --- |
| Acknowledgement | within 3 working days |
| First assessment | within 10 working days |
| Fix or mitigation | as fast as the severity warrants; you are told the plan and the timing |
| Credit | offered by default; say if you would rather stay anonymous |

This is a small project, developed and maintained by DBA Brain Studio. The timings above are honest commitments, not a
funded SLA — if something slips, you will be told rather than left waiting.

Please give a reasonable window to ship a fix before disclosing publicly, and tell us when you
intend to publish. If a fix is taking too long, say so; a deadline is fair.

## Supported versions

| Version | Supported |
| --- | --- |
| Latest `1.x` minor | ✅ Fixes land here |
| Older `1.x` minors | ❌ Upgrade to the latest minor |
| `0.x` | ❌ Upgrade to the latest `1.x` - the changelog's *Upgrading* steps say what to run |

Only the most recent minor receives security fixes: a fix ships as the next patch or minor release,
not as a backport.

## Scope

**In scope**

- Anything that discloses credentials, secrets, or the contents of the encrypted secret store.
- Anything that lets input — a config file, a Telegram message, a SQL result, a tool call —
  execute code, run unintended SQL, or reach a host it was not authorised to reach.
- Privilege escalation between the tool's own permission levels.
- Bypassing an approval, allow-list, or confirmation gate.
- Anything that writes secret material to logs, reports, or error messages.

**Out of scope**

- Vulnerabilities in a database engine, an OS, or a driver — report those to their vendor. If DBA
  Brain *uses* such a component insecurely, that part is in scope.
- Findings that require a level of access which already lets you do the same damage directly (an
  operator who already holds the secret passphrase, root on the host running the tool).
- Missing hardening that has no exploitable consequence, without a working scenario.
- Automated scanner output with no analysis attached.

## Security model — what you should know before running it

- **DBA Brain sends nothing you did not switch on.** No telemetry, no analytics, no usage
  reporting, no update check. It talks to the databases, hosts and delivery channels you configure;
  with a dbabrain key (1.0.0), once a day to `mcp.dbabrain.dev` to check that key - the key alone,
  nothing about the estate - and when the key is asked for or renewed; and, only if the assistant is
  used, to the AI through dbabrain.dev (or a model's API on your own key). Details:
  [`docs/security.md`](./docs/security.md).
- **dbabrain.dev collects none of your data.** It keeps what a key and the AI relay need - the
  email, the key's SHA-256, its term and state, and per AI turn the model, tokens and cost.
- **Secrets are encrypted at rest** and are decrypted with a passphrase supplied at run time - by
  environment variable or CLI flag, or, on a container worker, handed to the running daemon by
  `control unlock-worker` so that no Docker setting carries it. The passphrase itself is never
  written to a config file, a log, or the store.
- **Credentials are named, not embedded.** Configuration refers to a credential by name; the value
  is resolved from the environment or the encrypted store at use time.
- **The tool acts with the rights of the logins you give it.** Metric collection only reads.
  Backups, restores, scheduled SQL, the emergency operations and the MCP tools `run-sql` /
  `run-sql-write` run with the rights of the login stored for that server - DML and DDL included
  where the login has them. An approval, a typed `yes` or `commit` stands before what writes, not a
  narrower login.
- **Over MCP, "read only" is a hint to the client, not a security boundary.** Connect only clients
  and accounts you trust, keep the approval prompts on, and switch off the tools you do not need
  (`disabled_tools`).
- **Most of it runs without internet access.** Metrics, scheduled SQL, the SLA checks and the
  console need no network beyond the systems you point them at. Reports, backup / restore, the SRE
  commands, the assistant, the MCP tools that change something and `mcp connect` need a dbabrain
  key (the MCP tools that only read answer without one), which is requested and renewed
  (every 14 days) through dbabrain.dev and then checked on the node offline.

## Hardening checklist for operators

- Give the tool its own login on every monitored instance, with the rights the features you use
  need - a monitoring-only node needs no more than reading. Do not reuse a person's account.
- Keep the passphrase out of shell history and out of any file in version control. Supply it
  through the environment or a secret manager.
- Restrict who can read the configuration directory: it names your hosts, your accounts, and your
  targets even when it holds no secret values.
- Pin the image by version, not `latest`, and pin by digest where it matters.
- Run the container as the non-root user it ships with, and mount the configuration read-only
  where your workflow allows it.
- Keep the store's run history (`job_runs`, `job_runs_history`, the backup and restore runs): it is
  what answers "what did this tool do to my database, and when" - [`docs/security.md`](./docs/security.md)
  §4, *The audit trail*.
