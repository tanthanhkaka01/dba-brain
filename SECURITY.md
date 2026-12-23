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
| Latest `2.x` minor | ✅ Fixes land here |
| Older `2.x` minors | ❌ Upgrade to the latest minor |
| `1.x`, `0.x` | ❌ Upgrade to the latest `2.x` - the changelog's *Upgrading* steps say what to run |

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
  once linked and registered, to `mcp.dbabrain.dev` every hour or two to confirm that registration -
  its node_id, version and package digest, nothing about the estate; only if you connect an AI app, for
  the calls that app makes; and only if the assistant is used, to its model. Details:
  [`docs/security.md`](./docs/security.md).
- **What dbabrain.dev keeps if you use its MCP connector**, for security and for the development of
  dbabrain: every request it receives, with the body: the
  SQL text or the command an AI app asks your node to run is stored there, a field named like a secret as
  its SHA-256. Never an answer - no rows, no command output - and never a login or a password of yours.
  Without the connector it holds your email, and your keys and your node's registration by their SHA-256.
- **The MCP connector, `https://mcp.dbabrain.dev/mcp`, is open to everybody, and each account reaches only
  its own node.** dbabrain.dev proves the email and signs a pass for every call; your node checks that
  pass again by itself, then the user, their level and their grants, before anything runs. dbabrain.dev
  is trusted to say who is asking unless you turn on calls signed by each person's own key. The steps and
  the limits: [`docs/16_mcp_app.md`](./docs/16_mcp_app.md#one-call-step-by-step).
- **Secrets are encrypted at rest** and are decrypted with a passphrase supplied at run time - by
  environment variable or CLI flag, or, on a container worker, handed to the running daemon by
  `control unlock-worker` so that no Docker setting carries it. The passphrase itself is never
  written to a config file, a log, or the store.
- **Credentials are named, not embedded.** Configuration refers to a credential by name; the value
  is resolved from the environment or the encrypted store at use time.
- **The tool acts with the rights of the logins you give it.** Metric collection only reads.
  Backups, restores, scheduled SQL, the emergency operations and the MCP tools `run-select` /
  `run-sql-write` run with the rights of the login stored for that server - DML and DDL included
  where the login has them. An approval, a typed `yes` or `commit` stands before what writes, not a
  narrower login.
- **Over MCP, "read only" is a hint to the client, not a security boundary.** Connect only clients
  and accounts you trust, keep the approval prompts on, and switch off the tools you do not need
  (`disabled_tools`).
- **Not all of it runs without internet access.** Collecting metrics, scheduled SQL, the SLA checks and the
  console need no network beyond the systems you point them at. Reports, metric alerts, backup / restore, the
  SRE commands, the assistant and the MCP tools that change something need the node's registration certificate:
  renewed by its admin every 14 days, and confirmed by dbabrain.dev within the last 6 hours. **A node that cannot
  reach dbabrain.dev for longer than that takes no backups** until it can - plan for it.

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
