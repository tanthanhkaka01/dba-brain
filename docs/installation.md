# Installation


## What you need

| | |
| --- | --- |
| Python | **3.12 or newer.** Measured, not chosen: the CSV writer uses `csv.QUOTE_STRINGS`, which arrived in 3.12 and is what keeps a NULL and an empty string apart in an export. The floor was 3.11 until the test matrix ran on it and disagreed. |
| A database to point it at | Any supported engine you can reach and log in to. Nothing else has to be installed on the monitored machine — there is no agent. |
| A database driver | One extra per engine you monitor. See [Engine extras](#engine-extras). |
| Disk | Small. The toolkit's own store is a SQLite file until you move it to PostgreSQL. |

The toolkit runs on Linux, Windows and macOS. It reaches Windows targets from Linux and Linux
targets from Windows; the transport is a per-target setting, not a property of where you installed
it.

## Install with pip

```bash
python -m venv .venv                             # Windows: py -m venv .venv
.venv/bin/pip install 'dbabrain[postgres]'       # Windows: .venv\Scripts\pip
. .venv/bin/activate                             # Windows PowerShell: .venv\Scripts\Activate.ps1
```

The `dbabrain` commands below run in that activated venv. Without it `dbabrain` is not on the PATH -
or another install's is, and runs instead: `dbabrain --version` (and `where dbabrain` / `which
dbabrain`) says which one answers. A venv's full path works too: `.venv/bin/dbabrain`,
`.venv\Scripts\dbabrain.exe`.

From a checkout:

```bash
git clone https://github.com/tanthanhkaka01/dba-brain.git
cd dba-brain
python -m venv .venv
.venv/bin/pip install -e '.[postgres,dev]'
```

Check it:

```bash
dbabrain --version
.venv/bin/python -m dbabrain.db.cli --help
```

### Engine extras

The core install pulls seven libraries and no database driver at all: `cryptography` for the
encrypted secret store, `pyrage` for the age-sealed files of the certificate vault, `PyNaCl` and `base58` for signatures and
keys, `pydantic` for the strict models every request and answer is held to, `PyYAML` for reading legacy inventory files, and
`tzdata` so that an IANA `timezone` resolves on Windows too. **A DBA who runs only
PostgreSQL must not be made to install an ODBC driver and an Oracle client to start**, which is
why every driver is an extra.

| Extra | Installs | For |
| --- | --- | --- |
| `[postgres]` | `pg8000` | PostgreSQL. Pure Python — nothing else to install. |
| `[mysql]` | `PyMySQL` | MySQL and MariaDB. Pure Python. |
| `[oracle]` | `oracledb` | Oracle. Needs no client library for Oracle Database 12.1 and newer. |
| `[mssql]` | `pyodbc`, `pymssql` | SQL Server. **Also needs a system ODBC driver** — see below. |
| `[ssh]` | `paramiko` | OS-level metrics and backup scripts on Linux targets. |
| `[winrm]` | `pypsrp` | OS-level metrics and maintenance on Windows targets. |
| `[wmi]` | `impacket` | Old Windows hosts with neither SSH nor WinRM (Windows Server 2003), over WMI: `cmd_access.method: "wmi"`. A Linux node only - a Windows node drives WMI through its own PowerShell, and `[all]` leaves it out. |
| `[ai]` | `anthropic` | The AI assistant. |
| `[mcp]` | `mcp`, `websockets` | `dbabrain mcp serve` and `dbabrain mcp connect`. |
| `[all]` | all of the above but `[wmi]` | |
| `[dev]` | `pytest`, `mypy` | Running the test suite. |

Combine them: `pip install 'dbabrain[postgres,mssql,ssh,winrm]'`.

**Name every transport your estate uses, not just its databases.** Leaving `[winrm]` out
does not disable WinRM — it falls back to driving `Invoke-Command` through a local
PowerShell, which cannot authenticate to some hosts (a WORKGROUP target answers
`0x8009030e ... A specified logon session does not exist`, wording that points at the host
rather than at the install). On 2026-09-05 that cost one estate two days of backups on a
Windows instance, while its OS metrics recorded `Command exited with code 1` every cycle
and nobody read that as a broken transport. `[all]` avoids the question entirely.

## The two prerequisites that bite

Everything else installs from PyPI. These two do not.

### SQL Server: the ODBC driver is a system package

`pyodbc` is a binding, not a driver. Without Microsoft's ODBC Driver for SQL Server installed on
the machine running the toolkit, every SQL Server connection fails with a driver-not-found error
that reads like a Python problem and is not one.

- **Debian / Ubuntu** — add Microsoft's package repository, then
  `apt-get install msodbcsql18 unixodbc`.
- **RHEL / Oracle Linux** — the same repository, `dnf install msodbcsql18 unixODBC`.
- **Windows** — the *ODBC Driver 18 for SQL Server* installer from Microsoft.
- **macOS** — `brew install msodbcsql18` from Microsoft's tap.

**Keep driver 17 alongside 18 if you monitor SQL Server 2008 R2 or older.** Driver 18 defaults to
requiring an encrypted connection with a verifiable certificate; instances that old offer neither,
and refuse. The shipped container image installs both for exactly this reason.

#### Old instances also need OpenSSL told to allow TLS 1.0

OpenSSL 3 refuses anything below TLS 1.2 by default, and SQL Server 2008 R2 and 2012 offer nothing
above TLS 1.0. Every connection to one then fails with:

```
SSL Provider: [error:0A000102:SSL routines::unsupported protocol]
```

which names neither the instance's age nor the setting that causes it. The container image lowers
the minimum protocol when it is built; **a pip install inherits the host's OpenSSL and does not**.
Nothing in the toolkit can do this for you — it is a property of the process's TLS library, decided
before any of this code runs.

If you cannot edit `/etc/ssl/openssl.cnf`, point `OPENSSL_CONF` at your own copy:

```bash
cp /etc/ssl/openssl.cnf ./openssl.cnf
sed -i '/^\[openssl_init\]/a ssl_conf = ssl_sect' ./openssl.cnf
cat >> ./openssl.cnf <<'EOF'

[ssl_sect]
system_default = system_default_sect

[system_default_sect]
MinProtocol = TLSv1
CipherString = DEFAULT@SECLEVEL=0
EOF
export OPENSSL_CONF="$PWD/openssl.cnf"     # must be set on the daemon process too
```

**The value is `TLSv1`, not `TLSv1.0`.** OpenSSL 3.0 accepted the second spelling; OpenSSL 3.5
rejects it with `bad value:cmd=MinProtocol, value=TLSv1.0` — and because that is a config error
rather than a policy, it then breaks *every* connection, including the modern ones.

This lowers the TLS floor for the whole process. That is the trade for monitoring instances of that
age at all; scope it to this process's `OPENSSL_CONF` rather than the machine's, as above.

### Oracle: a client library, but only for old servers

`oracledb` runs in **thin mode** by default and speaks to Oracle Database 12.1 and newer with no
Oracle software installed. That covers most estates and needs nothing on this page.

You need **Oracle Instant Client** (thick mode) only for a server older than 12.1, or for the few
features thin mode does not implement. Install it, and make sure the process can find it —
`LD_LIBRARY_PATH` on Linux, `PATH` on Windows.

Oracle **8i** and other releases no modern client can connect to at all are handled differently:
the target declares `sql_access.method: "api"` in `data/db_instances.json` and the query is
forwarded to a small bridge process running beside a client that can. See
[`docs/13_common.md`](./13_common.md).

## Run from a container

The shipped image is Ubuntu with everything the awkward targets need already in it: both ODBC
drivers, PowerShell for Windows targets, `openssh-client`, `rsync` and `smbclient` for copying
backups, and the Docker client for provisioning lab databases.

Microsoft's ODBC Driver 17 and 18 are in it under **Microsoft's license terms** - using the image
means accepting them; their text is in `/usr/share/doc/msodbcsql*/LICENSE.txt` inside the image.
`sqlcmd` is Microsoft's MIT-licensed [go-sqlcmd](https://github.com/microsoft/go-sqlcmd) since 1.5.0,
not `mssql-tools18`, whose license allows it to be distributed for Windows only. Every other
component and its license: [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).

From 2.0.0 the image carries a machine-readable inventory of itself - an SPDX SBOM of every OS package and
Python library at the version built, and a SLSA provenance of the build - read with
`docker buildx imagetools inspect ghcr.io/tanthanhkaka01/dbabrain:<version> --format '{{ json .SBOM }}'`
(`.Provenance` for the other). The GitHub Release carries the same SBOM as a file,
`dbabrain-<version>-image.spdx.json`.

**Every release publishes it** as `ghcr.io/tanthanhkaka01/dbabrain:<version>`, and as `latest`.
Installing it, running it under `docker compose` and upgrading it to the next release is
[`examples/docker-node/`](../examples/docker-node) — a walkthrough rehearsed on a lab host, and the
compose file it runs. What follows here is what the image is and how to build one yourself.

```bash
docker build -t dbabrain:local .
```

Configuration and secrets are **not** baked in. The image carries the code; `config.json`, `data/`
and `assets/` are mounted at run time, and the secret passphrase is handed over once the container runs, through an
unlock file in memory. That is what lets one image serve several estates, and it is why an image
someone else built is not a copy of your credentials.

```bash
# the shipped docker-compose.yml; a worker of a master states it first: DBABRAIN_NODE_ROLE: worker, under environment
docker compose up -d
read -rs KEY && printf '%s\n' "$KEY" | docker exec -i dbabrain_daemon sh -c \
    'umask 077; f="$DBABRAIN_UNLOCK_FILE"; cat > "$f.new" && mv "$f.new" "$f"'; unset KEY
```

The daemon starts **locked** and runs nothing; the second line types the passphrase where nothing echoes it and writes it to
`DBABRAIN_UNLOCK_FILE`, a path in a `tmpfs`. The daemon reads the file, removes it, and holds the passphrase in memory
only - so every start of the container waits for it again, a reboot included (`control unlock-worker` does it from a
master). It is not given in the environment or as an argument: Docker keeps both in the container's configuration, in clear
on the host's disk, and `docker inspect` prints them. A one-off command runs in the same container
(`docker exec dbabrain_daemon python -m dbabrain.metrics.cli ...`) and gets its secrets from the unlocked daemon. See [`docs/03_app_command_daemon.md`](./03_app_command_daemon.md).

**It runs as uid 10001, not root.** A monitoring daemon reads databases over the network and
writes logs; it needs no privilege in the container. The one thing that follows is the mounts: they
arrive owned by whoever created them on the host, so either give that user the directories or run
as root —

```bash
chown -R 10001:10001 data logs runtime     # the directories the container writes to
docker run --user 0:0 ...                  # or keep the old behaviour, in one flag
```

An unwritable mount is reported by name before anything starts, rather than surfacing later as a
traceback from whichever component wrote first.

**`dbabrain` is on the PATH inside the image**, and the package is installed rather than only copied,
so every command in this documentation works from any directory in the container — not only from
the one the daemon happens to start in.

The image lays the project out under `/app/tools/dbabrain`, which is why `working_dir` in
`data/app_commands.json` is the string `tools/dbabrain` — a logical alias for the tool root that
resolves to the checkout on a workstation and to that path in the container, so one configuration
file works in both.

## First run

The five-minute version, against a throwaway PostgreSQL container, is
[`examples/postgres-quickstart/`](../examples/postgres-quickstart). Against your own estate:

1. **Create a tool root.** In an empty directory, `dbabrain` on its own proves the venv's install runs
   - it says there is no tool root here yet and names `init` - then `dbabrain init` writes the root — `config.json`,
   `AGENTS.md`, `secrets/secret_text.json` and every `data/*.json` the toolkit reads — and prints the
   next steps. Four files arrive
   complete because they are product data rather than your estate: the whole metric catalogue, the
   report definitions, the bot commands, and the daemon's schedule. A directory holding `data/` or
   `config.json` *is* a tool root: stand in it, or point `DBABRAIN_HOME` at it. Do not build one by
   hand.

   ```bash
   dbabrain
   dbabrain init
   ```
2. **Register the node with dbabrain.dev** - free, with your own email; now, or after the databases are in. Reports, the
   metric alerts, backup / restore, the SRE commands, the MCP tools that change something and the AI assistant run only on
   a registered node; collecting metrics, SQL tasks, SLA checks and the web console need no registration:

   ```bash
   read -rsp 'Passphrase: ' DBABRAIN_SECRET_KEY; echo; export DBABRAIN_SECRET_KEY
   # PowerShell: $env:DBABRAIN_SECRET_KEY = [Net.NetworkCredential]::new('', (Read-Host 'Passphrase' -AsSecureString)).Password
   dbabrain key-request '{"server": "https://mcp.dbabrain.dev"}'   # dbabrain.dev's address - no default;
                                                      # open the link it prints, sign in, approve
                                                      # then Telegram on, with a chat for the `critical` level:
                                                      # without one the registration is refused
   dbabrain mcp connect                               # links the node with that key, then ends
   dbabrain mcp register "@admin.json"                  # the certificate: the node and its admin - again every 14 days
   dbabrain ai-key                                    # optional: the assistant, on your own Anthropic key
   dbabrain telegram ai-ask "What do I set up next?"
   ```

   The passphrase is yours to choose and keep - it opens the encrypted store, and nothing can recover it.
   `dbabrain key-status` says how long the key has left, `dbabrain key-renew` gets the next. **One key and one linked node
   per email.** Set `local_user_id` of `data/mcp_tools.json` to the `user_id` you register: the assistant and the local MCP
   calls run as it. To let an AI app in, keep `dbabrain mcp connect` running and add `https://mcp.dbabrain.dev/mcp` there
   ([16](./16_mcp_app.md#link-and-register-your-node)). [`first_run.md`](./first_run.md) has the whole walk.
3. **Set the clock, before anything is scheduled.** `init` writes UTC:
   `dbabrain db --config config.json timezone --set <Area/City>`.
4. **Add one database - one command.** `dbabrain common instance-add "@instance.json"` writes the
   inventory record, the login and the encrypted password together (`dbabrain common instance-add
   --help` lists every field, per engine); it asks for the login's password on the terminal, not shown. Do not
   hand-edit `data/db_instances.json`, `data/users.json` and `secrets/secret_text.json` and then run
   `encrypt-secret`: that command replaces the whole store with the plaintext file, so once
   `key-request`, `instance-add` or `secret-set` has put a secret in the store it refuses - the file
   does not hold that secret.
5. **Check it before trusting it.** `dbabrain check-credentials` (every target has a login; connects
   to nothing), `dbabrain common check-secret '{}'` (each login really signs in), then
   `dbabrain metrics collect --dry-run` (what would run; connects to nothing).
6. **Collect, and read the result.** `dbabrain metrics collect`, then `dbabrain metrics
   summary-latest` - both read the passphrase from `DBABRAIN_SECRET_KEY`, never from the command line.
7. **Only then schedule anything.** `data/app_commands.json` is already written; trim it to the
   apps you actually run, then start the daemon. It runs the same commands you just ran by hand,
   with its own interpreter — so a venv install schedules the Python it was installed into.

**Step by step, with what to assert after each one: [`first_run.md`](./first_run.md).**

Steps 4 to 6 are the loop worth repeating per target. A scheduler started before a manual run has
succeeded turns a configuration mistake into an intermittent one.

### If another machine already runs this estate

Do not repeat steps 3 and 4 by hand. On the machine that already works,
`dbabrain export-data '{"bundle": "prod-bundle.json"}'` writes its whole configuration to one file;
here, `dbabrain import-data '{"bundle": "prod-bundle.json", "plan_only": true}'` says what would change,
and `dbabrain import-data '{"bundle": "prod-bundle.json", "force": true}'` applies it, and this machine
runs the same estate (both take one JSON object since 0.24.0 - in PowerShell, put it in a file and pass
`@request.json`). The secret store crosses as
ciphertext, so the only thing you still have to supply is the passphrase — set `DBABRAIN_SECRET_KEY`
and confirm with `dbabrain check-credentials`. Full detail, and what import refuses to do, in
[`docs/configuration.md` §9](./configuration.md#9-moving-a-whole-estate-to-another-machine).

See [`docs/configuration.md`](./configuration.md) for what each file decides, and
[`docs/security.md`](./security.md) for what the toolkit needs on a monitored instance and what it
sends anywhere.

## Upgrading

```bash
dbabrain db backup-store --folder /srv/copies               # by the version that runs now (from 2.11): the way back
pip install --upgrade dbabrain
python -m dbabrain.db.cli --config config.json init      # idempotent; applies any schema change
python -m dbabrain.common.cli upgrade-config '{}'        # what the new version would move in data/
python -m dbabrain.common.cli upgrade-config '{"dry_run": false}'   # move it; each file copied first
```

`init` is safe to run against an existing store: it creates what is missing and upgrades what is
out of date. It never rewrites your `data/*.json`; **`upgrade-config`** is the one command that
does, and only when asked. It moves your files to the field names and shapes the new version
writes. A field that was only renamed is still read by its old name and reported `deprecated` by `check-objects`; one the new
version requires is never made up, so what needs it - an entry, or the daemon itself - refuses by the field's name until
the files are moved. It shows the plan first, copies every file
it changes to `runtime/config_upgrade/<UTC stamp>/`, and a second run changes nothing. Run it
**before starting the daemon** on an upgraded node: some moves (the 0.22.0 inventory report, for
one) replace an app command, and the old one left beside the new would run the same work twice.

**Every node that reads the same files must run the new version** before the files move - an older
node does not know the new names and reads, for instance, an instance switched off as switched on.

## Uninstalling

`pip uninstall dbabrain` removes the code. Your tool root — configuration, logs, the store — is a
directory you created and is left alone; delete it if you want it gone. Nothing is installed on
the monitored databases, so there is nothing to remove there.
