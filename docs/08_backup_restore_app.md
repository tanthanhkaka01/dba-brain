# Backup Restore App

## Purpose

> **Needs the node's registration certificate (2.3; a dbabrain key 1.0.0 - 2.2).** Backups, offloads, prunes and scheduled restores start only on a node holding the node's registration certificate (2.3 - whatever dbabrain key the node holds; its admin runs `dbabrain mcp register` once the node is linked, and again before each certificate's term ends, 14 days at most - [16](./16_mcp_app.md#the-certificate-opens-the-premium-features-23)). Without one the scheduler does not start them and a run by hand says how to get one and exits 0; once it expires, is revoked or superseded, every run stops (no grace) - a restore a person asks for too (the operator, 2026-12-17; 1.0.0 - 2.2 let it go on, said CRITICAL): the admin runs `dbabrain mcp register`, then restores. What was backed up stays where it is, readable once the node is registered again. A command that only reads - `list-backups`, `list-restores`, `certificates`, `restore-candidates`, `catalog-verify-chain` - is not held at the key's door at all (1.5.0, `READ_ONLY_COMMANDS`: `list-backups` printed "CRITICAL: no valid dbabrain key ... this asked-for run goes on" before a list). [03](./03_app_command_daemon.md#the-gate-what-starts-without-the-nodes-certificate-and-the-warnings-23) has the gate.

The Backup Restore App copies backup files, restores SQL Server FULL (and optionally DIFF + LOG) backups into a DR database, verifies restore health, and records restore history. Point-in-time restore (PITR) is supported wherever the logs cover the moment: SQL Server transaction log backups, PostgreSQL WAL and Oracle archived logs. See *Point in time, drilled on every engine*.

## The model: Proven Backup

dbabrain's backup and restore model is called **Proven Backup** (the operator, 2026-12-07): a backup
counts only once it has been proven - its bytes measured where it was written, copied off the database
host and measured again, sealed, re-read while it is kept, and restored and checked by the engine. It is
five stages, each a part of this app, each with its own fields and its own record in the runtime store:

| Stage | What it does | How it is proven | Where |
| --- | --- | --- | --- |
| **1. Backup** | the entry's job writes FULL / DIFF / LOG (or the engine's own kinds) on its server, by schedule | each file catalogued with its bytes and SHA-256 measured on the source; the first checksum and size can never be changed (an `UPDATE` trigger, `trg_backup_files_first_checksum`); every catalog row chained to the one before (`row_hash`, `catalog-verify-chain`) | [Every backup run in the catalog](#every-backup-run-in-the-catalog-0340) |
| **2. Offload** | `offload_enabled`: every file copied off the database host to the repository (`offload_server_id`, `offload_folder`); `offload_delete_source` then releases the source | the copy hashed on the repository and held to the source's bytes and SHA-256, copied again up to `offload_copy_max_retry`; the source deleted only after the repository copy is hashed **again**, never the newest chain, never an RMAN piece (an export's dump is released); a certificate or key never goes there (the vault) | [the offload](#where-a-backup-goes-after-it-is-written-the-offload_-fields-0340) |
| **3. Seal** | `offload_encrypt`: each file lands as `<file>.age` (age, X25519) for the PUBLIC half of its server's key only, so the repository cannot read what it holds | `verify-encrypted-file` streams the `.age` back and decrypts it: the plaintext must be the backup's bytes and SHA-256; only then is the plain file deleted, one file per command. Keys: one ring per server_id, each key's private half sealed for dbabrain and the recovery key, a key never encrypts after its end and is never deleted | [Encrypted on the way](#the-repository-copy-1240-1246-1247---dbabrainbackup_restoreoffloadpy) |
| **4. Scrub** | after every successful run: older files re-hashed (`scrub_files_per_run`), ransomware markers looked for (`lib.integrity.RANSOM_MARKERS`), sizes held to their history; `verify-backup-files` on demand | a file changed after it was written or gone is CRITICAL; three or more, or one marker, engage the **lockdown**: no prune, delete or overwrite anywhere until a person ends it (`control.cli lockdown off`); `restore-candidates` picks a chain from before the first signal | [Is the file still there](#is-the-file-still-there-and-still-the-same-verify-backup-files) |
| **5. Restore drill** | a restore entry restores the chain - latest or a point in time - onto a target named by server_id (`restore_from`: the server or the repository's proven copies) | every file held to its catalogued bytes and SHA-256 before the restore; the databases must open and answer; the engine checks them (`DBCC CHECKDB`, `pg_amcheck --heapallindexed`, RMAN `VALIDATE CHECK LOGICAL`); the run is recorded and its staging cleaned | [A restore is not done until the databases open](#a-restore-is-not-done-until-the-databases-open) |

Stage 1 and 5 are on for every entry; 2, 3 and 4 are each stated on the entry (R50: no default
decides a run), so an install says which of them it runs.

### Against the published standards

Written so a reader can hold dbabrain to a yardstick it did not choose - and see what is not there yet.

**CIS Critical Security Controls v8, Control 11 (Data Recovery):**

| Safeguard | dbabrain |
| --- | --- |
| 11.1 Establish and maintain a data recovery process | met: every backup and restore is an entry whose deciding fields are stated (R50), its runs and their proof in the store |
| 11.2 Perform automated backups | met: the daemon runs each entry on its schedule |
| 11.3 Protect recovery data | met with Seal (`offload_encrypt`): the repository holds only `.age`; SQL Server's own backup encryption keeps its certificate in the vault, never on the repository |
| 11.4 Establish and maintain an isolated instance of recovery data | **partly**: the repository is another machine and cannot decrypt what it holds, but dbabrain writes to it over SSH with a login that may delete there (the Seal's plain files, retention), nothing on it is immutable, and it is not off-site |
| 11.5 Test data recovery | met: the restore drill, on a schedule, checked by the engine |

**The 3-2-1-1-0 rule** (3 copies, 2 media, 1 off-site, 1 offline or immutable, 0 errors after a
verified recovery):

| Part | dbabrain |
| --- | --- |
| 3 copies | **not met**: the source and the repository - two; one once `offload_delete_source` releases the source |
| 2 media | met with Offload: the database server's disks and the repository's |
| 1 off-site | **not built**: the repository is a machine of the same estate |
| 1 offline or immutable | **not built** |
| 0 errors | met: the Scrub and the restore drill, each file held to the hash written at backup time |

**Not built yet** (each named where it is planned): the repository pulling its copies, so that neither
the database hosts nor dbabrain hold a login that can delete there, with a retention the storage itself
enforces (immutable / object lock); a virus scan of each copy (`offload_scan: clamav` is accepted but
nothing scans yet); a canary file with a known hash in each backup folder; a copy of each catalog
chain's head off the estate (`catalog-verify-chain`'s "Not yet"). Until they are, dbabrain's copies
are **off-host and sealed**, not **isolated** - a page or an answer that calls them isolated, air-gapped
or immutable is wrong.

## Before a restore copies anything: does it fit?

The restore preflight now asks one question first, on every platform, before a share is prepared or
a byte is moved:

```
free >= bytes_to_copy x factor
```

`bytes_to_copy` is the same file selection the copy will make — the chain the plan read by LSN —
**less the files the target already holds at their size** (0.26.0: the copy leaves those alone, so
they take no room; a forced copy to a Linux target writes each again beside itself, and is counted
the largest of them). `free` is read where the files will land (a UNC share or local path with
`disk_usage`; a Linux target with `df -Pk` over the SSH session the copy itself uses). The rule is
`dbabrain/lib/restore_space.py`; the measuring is the copy's own plan (`common.cli prepare-staging`, `space_check`).

**That is the whole rule, on every engine: the copy, at x2** (the operator, 2026-10-02). The factor
defaults to **2.0** for SQL Server, PostgreSQL and Oracle alike (1.5 until 0.26.0), and the database
a backup restores to is not measured: the engineer who sets up a restore knows the disk has to hold
it. A compressed backup's size is not the size of the database inside it - a 56.8 GiB chain restored
to 366.6 GB on 2026-10-01 - so an entry whose target is tight can ask for more:

**`"measure_restore": true` - once more before each database's first RESTORE: does the database
fit?** (0.26.0, off unless the entry says so)

```
free >= (files_the_backup_holds - files_of_the_database_it_overwrites) x factor
```

Read in one read-only batch on the target's own SQL Server, through the `sqlcmd` the restore is about
to use: `RESTORE FILELISTONLY` of the FULL (and of the DIFF, when one is applied - its files are the
later size) for what is created, `sys.master_files` for the database's files at the two paths the
restore moves to, and `sys.dm_os_volume_stats` for the free space of the volume the data path is on.
It is asked of the instance because the path is the instance's - in a container it is not a path on
the host. A drill run again over its own last restore therefore needs only what the database grew by.

**A Linux instance names no mount point.** A Windows instance lists each volume with its mount point
and the data path is matched to the longest one. SQL Server on Linux answers the free bytes with
`volume_mount_point` NULL (read on the lab's SQL Server 2025, 2026-10-03), so matched that way the
free space was never read and every measured restore onto a Linux target was *could not be measured*
- until 0.26.0 took the volume, there, from a file the instance already keeps in the folder the
restore writes to. On that lab the batch now answers 146.8 GiB free on `/var/opt/mssql/data/`. A
folder that holds no file of the instance is still unread: which volume it is on cannot be told.

```
restore-db restore_id=DRILL database=Payroll_Main restore room: 366.6 GiB of database files to
  create, x2 = 733.2 GiB needed, 394.0 GiB free - SHORT BY 339.2 GiB on /var/opt/mssql
```

A measured shortfall fails that database before any `RESTORE` is sent, like any other step of it; the
other databases of the entry are still tried, and the staged backups are kept. **A measurement that
could not be made is held to `on_unknown`**, as the copy's is: the entry asked for it by name, so it
is refused unless the entry also says `proceed`. An instance older than 2008 R2 SP1 has no volume
view, a login without `VIEW SERVER STATE` may not read it, and a data path on a volume that holds no
database file yet is not listed - an entry for such a target leaves `measure_restore` out.

**No restore can be measured yet.** The share-driven SQL Server restore that could went in 2.2.0 (1.596); a
script-driven entry cannot be asked what a backup holds yet, so `measure_restore: true` on one is
refused when the configuration is read (*not supported for a script-driven restore yet*), rather
than accepted and not kept.

**A script-driven restore onto another machine is checked in its copy (0.26.0).** The entries that
hand their backup to another host and restore it there (`restore-by-id`: PostgreSQL, Oracle, SQL
Server in a container) carried the same `space_check` in the reference - *absent means on* - and
nothing read it: the copy took whatever the chain held. The rule (the operator, 2026-10-02): the
restore script checks nothing itself; the tool has checked before the script runs. So
`common.cli prepare-staging` (`copy-backup-dir` until 0.38.0) takes the entry's `space_check` and, once
it knows which files have to travel and before the first one moves, asks the target `df`: `free >= bytes still to copy x factor`.
A file the target already holds is not counted, so a drill run again is asked about its new
increment. A shortfall fails the restore at its copy (*will not fit ... No file was copied*); a
target that cannot be measured is refused unless the entry says `on_unknown: proceed`. Not measured:
what the engine's own restore then builds from those files, and an in-place drill, which copies
nothing - that is the engineer's to size, as on every engine.

Per entry, in `restore_config.json`:

```json
"space_check": {"enabled": true, "factor": 2.0, "on_unknown": "refuse", "measure_restore": false}
```

These are the values an entry that said nothing ran on. Since 1.366 every restore entry states
`enabled`, and `factor` and `on_unknown` while it is on (*Every field that decides a backup or
restore run is stated*, below); `upgrade-config` writes these values into an entry that lacks them.

| Field | Written as | Meaning |
| --- | --- | --- |
| `enabled` | `true` | **Stated on every entry.** A check that has to be switched on protects only the entries somebody remembered |
| `factor` | `2.0` | Must be >= 1.0. `free >= bytes still to copy x factor`, the same for every engine (1.5 until 0.26.0). `1.0` asks only that it fits. Also the margin of the restore's measurement, when the entry asks for one |
| `on_unknown` | `refuse` | What to do when a number could not be read. `proceed` is allowed and says so in the log on every run |
| `measure_restore` | `false` | `true`: also measure the database each restore builds, before its first `RESTORE` (above). Share-driven SQL Server only; refused on a script-driven entry |

**The copy's check reads the source the way the copy does (0.26.0).** A copy reads its source one of
four ways (`copy_backup.copy_engine`): a Linux node through `smb-list` (`smbclient`), a Windows node
copying share to share through `smb-list` too, and the other two as a path. The check used to walk
the source as a path whatever the copy did - and to a Linux node a UNC path is no folder at all: it
found nothing, counted **0 bytes** and said *fits*, on every restore the container worker ran. It now
asks the copy's own engine for the selection and its sizes (`copy_backup.selected_backup_sizes`), and
a source that cannot be read - a share that refuses the login, a folder that is not there, a listing
with no sizes - is **unmeasured, not empty**: held to `on_unknown`, with the reason in the log line.
On a Windows node the share's login is stored before the look, as the copy stores it.

**A Linux node also needs room for what it fetches.** It cannot hand a share to the target: it
downloads what it will transfer into its own temp folder, sends it on and removes it - on a container
worker, the disk the runtime store shares. Before the copy the check says how much passes through
that folder and how much is free there, and refuses a fetch that cannot fit (*will not fit on this
node ... Nothing was copied*). Only whether it fits, without the factor: the bytes are there for the
length of the copy. `TMPDIR` names another folder.

A refusal names both numbers and what can be changed, and nothing has been copied when it fires:

```
restore_id=DRILL will not fit: 115.0 GiB to copy, x2 = 230.0 GiB needed, 92.0 GiB free
  - SHORT BY 138.0 GiB. Free 138.0 GiB on //target/import, lower space_check.factor (now 2),
  or restore somewhere else. Nothing was copied.
```

**Why it refuses rather than warns.** A warning in a scheduled run is read after the outage, when it
is evidence and not a brake. On 2026-09-17 a drill copied about 115 GB onto the host that also
carries the runtime store: `/` reached 42 MB free, PostgreSQL could not write, and the daemon went
with it 26 minutes into a soak that then had to be abandoned.

**An entry may carry its own copy settings.** `copy_recent_hours` and `copy_file_patterns` on the
`backup_restore` block are the defaults; the same keys on a restore entry override them for that
entry, and `space_check` is the entry's own. All three are described on `restore_entry` in the
reference (and `space_check`'s fields as `restore_space_check`), so `check-objects` reports a wrong
value in them - until 0.25.0 they were read on the entry and described nowhere there. A source whose
FULL is weekly needs a window that reaches it: `copy_recent_hours: 192` (a week and a day), with a
`cleanup_retention` no shorter, or the staging cleanup removes what the next copy brings back.
`--copy-hours` on `workflow` / `restore-workflow` overrides it for one run; unset, each entry copies
by its own. `0` (or less) is "every matching file", and for a point-in-time restore that means every
file up to the moment. Until 0.25.0 the flag defaulted to 24 and always won, so `copy_recent_hours` was parsed
and never used by a scheduled, manual or `/spbot_restore` run.

**A SQL Server restore copies its chain, not its window (0.26.0).** Before the copy, each mapped
database's backups on the source are listed and the restore's own rule picks the chain: the newest
FULL at or before the moment (now, or the point in time), the newest DIFF after it and at or before
the moment, and the LOGs after that - for a point in time, up to and including the first LOG that
reaches it, which is written after the moment. Since 2.2.0 (1.592) the copy to another machine reads that chain by
LSN from the backup catalog (`lib.restore.position_chain.choose_sqlserver`), never from the files' names or times;
the share copy that read names went with the SMB route (1.596). Only those
files are copied, and the space check counts the same list. On 2026-10-01 the window copy of the
100.250 drill was **527.9 GiB** - eight days of daily DIFFs and hourly LOGs, because the window had to
reach a weekly FULL - for a chain of **56.8 GiB**, and the space check refused it. All three copy
paths take the chain: the Windows node's listing of the share, the Windows target's share listing,
and the Linux node's `smbclient` listing. `copy_recent_hours` is now the fallback for a database the
chain cannot be settled for (no FULL at or before the moment, or no `FULL` / `DIFF` / `LOG` folders),
and still how old a staged FULL the restore step takes - so keep it reaching the newest FULL.

**`copy_selection` chooses which of the two the copy takes** (the operator, 2026-10-01), on the
`backup_restore` block and, overriding it, on a restore entry: `"chain"` (what an entry that said
nothing ran on; stated since 1.366) or
`"window"` - for a target that must hold every restore point of the range and has the room. The
space check counts whichever list is copied, so a `window` entry that will not fit is refused before
the first byte. Any other value is refused when the configuration is read (`config.COPY_SELECTIONS`).

**Every engine, both ways to a target, the same two choices (2026-10-03, the operator: *check window
and chain for SQL Server, PostgreSQL and Oracle - all three, both kinds of copy*).** Until then only
the share-driven SQL Server restore read `copy_selection`; a copy to another machine ignored it -
PostgreSQL and Oracle always took their chain, SQL Server the whole directory.

| | `chain` | `window` |
| --- | --- | --- |
| SQL Server | each database's newest FULL, its newest DIFF, the LOGs after them - never `_cert/` (0.37.0) - from `<database>/FULL|DIFF|LOG/` and the time in each name | the chain **and** every file written in `copy_recent_hours` |
| PostgreSQL | the newest `base/<stamp>_FULL`, the `_INCR`s after it, `wal/` | the chain and every file of the window |
| Oracle | the pieces RMAN names from the level 0 the restore can recover to the newest log backup | the chain and every piece of the window |
| a point in time | everything, in either mode | everything |

A window never holds fewer backups than the chain: a window shorter than the FULL interval still
stages the FULL the restore applies (on the share copy too, since the same day - it took the window
alone). A SQL Server database with no FULL, or a layout with no `FULL` / `DIFF` / `LOG` folders, is
copied whole to another machine, by its window from a share. `copy_recent_hours: 0` with `window`
is the whole directory. Each cell is a test that names the files:
`tests/backup_restore/test_every_engine_copies_its_chain_or_its_window.py`.

**The free space is read where the staged files will land, even before that folder exists.** The
copy makes the staging folder, and it runs after this check - so on a target never restored to,
the folder is not there yet. Both sides measure the nearest folder above it that exists: the local
one always did, and a Linux target's `df` does since 0.25.0 (`space.linux_free_space_command`). Until
then every first restore onto a rebuilt lab was refused as *could not read the target's free
space*.

## Package / Files

- `dbabrain/backup_restore/` - a restore is `restore_by_id.py` (the steps, through `common.cli`) and `restore_script.py` (the entries, the copy and the script), its chain read by LSN in `lib/restore/position_chain.py`. The share-driven SQL Server restore (`restore_database.py` and the modules split out of it, `copy_backup.py`, `delete_backup.py`, `preflight.py`, `space.py`, `certificate.py`, `lib/sqlserver_backup_chain.py`) went in 2.2.0 (1.596, *An SMB entry, restated*)
- `dbabrain/backup_restore/sql/sqlserver/`
- `data/restore_config.json`
- `data/backup_policy.json` — owned here (`app_code: backup_restore`), read by `reports`
- the runtime store declared in `data/store_config.json` (PostgreSQL in this tree; `runtime/dbabrain.sqlite` when the backend is `sqlite`)

## Runtime Tables

- `backup_restore_history` keeps the rows the share-driven restore wrote until 2.2.0; nothing writes it since.
- Workflow-level events may also be written to `job_runs`.
- The backup catalog (`backup_runs`, `backup_files`, `backup_file_checks`, `restore_runs`,
  `restore_run_files`, `copy_attempts` and, since 0.39.0, `restore_chain_files` - the files a
  restore applied, in order).

## Config Files

`data/restore_config.json` defines source/target paths, SQL Server connection metadata, database mapping, certificate import settings, copy/delete windows, and restore verification behavior. Secrets are resolved through the same local secret pattern as other database connections.

**Nothing configured is a state, not a failure.** `dbabrain init` writes the file from
`dbabrain/backup_restore/catalogue/restore_config.json`: `{"backups": [], "restores": []}` plus
`notes` giving the shape and the `cleanup_retention` contract. It ships empty because a restore
target is an estate fact and has no sensible default. An empty list, an absent `restores` key and
an absent file all load as **no entries**: the scheduled `workflow` has nothing due, reports
`configured: 0` and exits 0, while a manual command that needs one restore (`restore-workflow`,
`restore-by-id`) fails with a message naming `data/restore_config.json`. Before
2026-09-11 they did not: `init` wrote no file at all, the loader parsed its own empty defaults as one
malformed entry, and the only thing the operator saw was `ERROR: 'prod_backup_share'` on every cycle.
`restores: []` was also refused outright, which would have made the shipped empty file fail too.

### An SMB entry, restated (2.2.0, 1.596)

**One restore route.** Until 2.2 a SQL Server restore entry could take a second shape - `source.backup_share`
and a `target` block, run by `restore-workflow` as `copy-backup` -> `restore-latest` -> `delete-backup` - which
chose its files by the stamp in each file's name and the files' times on the share, in the copy and again in the
restore. The operator, 2026-12-14: *every backup and restore by LSN*, and *drop the SMB route*. Since 2.2 a
restore entry is a script entry: its chain is read by LSN from the backup catalog
(`lib.restore.position_chain`), and the commands `copy-backup`, `restore-latest`, `delete-backup` and
`import-certificate` are gone, with the modules that ran them.

**An SMB entry still in a node's file** is read, never run:

- the loaders keep it out and say why (`config.retired_smb_entries`, the sentence `lib.restore.kind.SMB_RETIRED`);
- `restore-workflow --restore-id <it>` and `restore-by-id` refuse it with that sentence, and nothing runs;
- the scheduled pass lists every one under `not_run_smb` and logs the active ones as a warning each pass, and
  goes on with the script entries;
- `restore-add` refuses to write one;
- `upgrade-config` names each as a conflict (step `smb-entries`) and writes nothing.

**Restating one** is the operator's: the folder on the source host that the share served is not in the entry,
and a guess at it would copy from the wrong place. The script entry says:

| SMB entry | script entry |
| --- | --- |
| `source.backup_share` (`\\host\SQLBK\APP`) | `server_id` (the source) and `source_backup_host_dir` - the folder on the source host where dbabrain's own backup entry writes, the one its files are catalogued under; `backup_dir` the same |
| `target.credential_target`, `target.sql_container` | `target_server_id`, `target_container` (empty for an instance on the host itself) |
| `target.vm_import_linux_path` | `target_backup_dir`, `target_visible_dir` |
| `target.sql_password_ref` | `sql_runs_as` `{"login": "sql", "username": "sa", "password_ref": ...}`, and `env_secrets.MSSQL_PASSWORD` |
| `source.backup_certificate` | `env.BACKUP_CERT_NAME`, `env_secrets.BACKUP_ENCRYPTION_PASSWORD` |
| - | `script` `assets/restore/sqlserver/mssql_restore.sh`, `restore_from` `server`, `copy_selection` `chain`, `copy_mode`, `restore_onto_source` `false`, `staging_marker` |

`database_mappings`, `server_metadata`, `integrity`, `checkdb`, `cleanup_retention`, `time_window`, `notify`,
`tier` and the timeouts keep their meaning. Write it inactive first, run `restore-workflow --restore-id <it>
--dry-run` (the chain it would copy, the room on the target, where each database lands), then switch it on
with `entry-active`. An entry that read backups dbabrain did not take (a SQL Agent job's or a maintenance
plan's folder) has no catalogued chain to read: it is removed, not restated - the estate's three such were
(2026-12-14). Held by `tests/backup_restore/test_one_restore_route_an_smb_entry_is_named_never_run.py`.

## Registering an entry: `backup-add` / `restore-add`

Both halves of `restore_config.json` were a hand-edit until 2026-09-14 — a nested object with an
array of jobs inside it, a `time_window` and a `cleanup_retention` per job, and one field
(`env_secrets`) that could only be filled by writing a password into `secrets/secret_text.json` in
the clear and running `encrypt-secret`. That last step is the one deleting the file afterwards does
not undo.

```bash
python -m dbabrain.backup_restore.cli backup-add @data/new_backup.json --key-base64 "<KEY>"
python -m dbabrain.backup_restore.cli restore-add @data/new_restore.json --key-base64 "<KEY>"
```

One JSON object in — inline, `@file` or `-` — the same contract `instance-add` takes. On Windows,
prefer `@file`: a single-quoted JSON argument does not survive the shell.

* **What the inventory says is not asked again** (1.5.0, 1.480). A restore entry's `db_type` comes from
  its `server_id`'s record, a PostgreSQL / Oracle entry's `script` is the engine's shipped one, and
  `target_container` is the target record's `container_name` - each only when the request leaves it out,
  and each named in the answer's `taken_from_inventory`. A new install's walk registered a PostgreSQL
  drill from the help and the refusals, and the restore then ran on the target *host* (permission denied):
  the container the record named had not reached the entry. `restore-add` with no request prints the
  script-driven shape and a worked PostgreSQL entry.

* **The secret never reaches the disk in the clear.** `env_secret_values: {ENV_NAME: value}` on a
  backup, and `password` / `sql_password` inside a restore's `source` and `target`, are encrypted
  into the store and replaced by the derived ref (`BACKUP_<ID>_<ENV>`, `RESTORE_<ID>_<BLOCK>_<FIELD>`).
  Give the value or the existing ref, never both.
* **What is written is validated by this app's own loader.** The candidate document goes to a
  temporary file, `load_backup_jobs` / `load_restore_configs` is pointed at *that*, and only a
  document that loads is committed. A restore is also checked by `load_script_restores`, the
  loader the scheduler and `restore-workflow` run for a script-driven entry. `load_restore_configs`
  steps over that shape, so until 2026-09-25 such an entry was checked by nothing: one routed to
  a notify level no group defines was written, and from then on `list-restores` and every
  `restore-workflow` failed on it, for every entry on the node. The check covers both shapes now — so a refusal is the exact sentence the daemon would have
  failed with at 01:00, and there is no second schema in the registration code to drift from the
  first. A bare `KeyError` from `parse_restore_config` is turned into `missing required field:
  <name>`; `'prod_backup_share'` as an entire error message cost a day in September 2026.
* **Validation runs before any secret is stored.** A document the loader rejects leaves nothing
  behind — otherwise a secret sits in the store under a ref no config mentions, invisible and
  indistinguishable from a live one.
* **`cleanup_retention` is required**, in seconds, on every job and every restore entry. Neither
  command supplies a default: it was made mandatory on 2026-09-11 because six of fourteen restore
  entries silently carried none, and an absent field reads exactly like a considered one.
* **`time_window` is required** — on a restore entry, and on every job of a backup entry. Both go
  through the same `schedule.is_due`, where a unit of work carrying no window gets an always-open
  window and `DEFAULT_REPEAT_SECONDS`. Absent is therefore not "unscheduled": it is **every 300
  seconds**. Measured 2026-09-14 on a restore entry registered without one — it restored a 183 GB
  database for 36 minutes, finished, and started again four seconds later; the target lost about
  5 GB of free disk per cycle and every run reported success, so nothing in the log read as wrong.
  A nightly full is `{"from_hour": 1, "to_hour": 4, "repeat_interval": 72000,
  "retry_interval": 1800, "timeout": 7200}`; a log backup every quarter hour is
  `{"repeat_interval": 900, "retry_interval": 300, "timeout": 1800}`. The refusal names the job
  that lacks one, because an entry carries several.
* **The app's own interval is a floor under every job in it.** A job's `time_window` is read when
  `APP-BACKUP-RESTORE` runs, and that app runs every `app_commands.json` `repeat_interval`. With the
  app at 300 s, a log backup declared at 900 s waited up to 300 s more for the app's next pass and
  ran every ~1,200 s (measured 2026-09-19). Keep the app's interval short against the shortest job:
  **the shipped default is 1 s since 0.24.0**, as `APP-SQL_TASKS` - down from 30 (2026-09-21) and 300
  before that. It shipped at 300 for two releases after this estate had already corrected it on one
  node — a fix that reached the node and not the catalogue, which is the drift a shipped default
  hides. The app exits at once when nothing is due, so a short interval costs a process start, not a
  backup, and it is safe only because `run_mode: async` is paired with the claim
  (`ux_job_runs_claim`, one `running` row per backup job). It is the same rule as the SQL task app
  ([05](05_sql_task_runner.md), *The three clocks*). A node made before 0.24.0 keeps what it has;
  `common.cli app-command-set '{"app_code": "APP-BACKUP-RESTORE", "time_window": {"repeat_interval": 1}}'`
  moves it.
* **What "at the same time" means.** One run works through its due list **in order**: all due
  backups, then all due restores. Overlap comes from the next async run, which takes what is due and
  not yet started - **so the interval decides how many due jobs run at once.** At 30 s the second
  run started 30 s after the first, and three restores due together reached two at once on the
  0.23.0 soak (1.58); at 1 s the next run starts a second later and takes the next job, up to
  `max_parallel` (4). The option weighed and not taken: running one run's jobs in parallel - more
  code in the path every backup takes, for what the interval already gives. Measured on the labs on 2026-09-25, with three single-instance
  full backups due at 13:40 +08 and their restores to the second VM at 13:43:
  - the backups ran one after another inside one run (SQL Server 3 s, PostgreSQL 2 s, Oracle
    32 s), and the next run found nothing left;
  - the restores did overlap: the first run restored SQL Server then PostgreSQL, and the next run
    took the Oracle restore at 05:44:15Z while PostgreSQL was still restoring, until 05:44:24Z.

  A job the next run has **finished** is not run again when the first run reaches it: before each
  claim, the run checks whether one started since it read its list (`schedule.taken_since`). The
  claim alone allowed that until 2026-09-25 ([03](03_app_command_daemon.md)).
* **Two shapes, and the difference is the engine, not untidiness.** A backup entry holds `jobs[]`
  and each job carries its own `time_window`; a restore entry carries one directly. All three shapes
  are described field by field in `data/shared_config_objects.json` as `backup_entry`, `backup_job`
  and `restore_entry`, so where a `weekdays` goes is answerable rather than inferred.

  **A PostgreSQL base backup is TAR, compressed on the server** (0.37.0, the operator 2026-11-10:
  *switch to tar, compressed*): `pg_basebackup -Ft --compress=server-zstd`, from PostgreSQL 15 (the
  first with server-side compression; an older server still gets the plain format, said in the
  output). Each `base/<stamp>_FULL|INCR/` holds `base.tar.zst`, `pg_wal.tar` (the WAL streamed during
  it) and `backup_manifest` - a few files instead of the whole data directory: the store's cluster
  was 5,904 files and 65 GB uncompressed, its data compresses five to thirteen times. The catalog,
  the copy, the offload and the encryption read the directory and its manifest as before. What read
  a file INSIDE the data directory now reads the manifest or unpacks: the start WAL (the WAL sweep's
  cut line, a restore's WAL-hole check) comes from the manifest's `WAL-Ranges`
  (`lib.integrity.postgresql_start_wal_from_manifest`), named by the cluster's own segment size - the
  listing measures a segment in the backup's `pg_wal.tar`, the WAL sweep asks the cluster's
  `wal_segment_size` (1.518, 2.89.19: 16 MB was assumed; no segment to measure names no start, and an
  answer the sweep cannot read stops it); `pg_verifybackup` checks a tar backup from
  PostgreSQL 18 with `-n` (the WAL inside `pg_wal.tar` is not parsed - said in the verdict's note;
  older ones say "not verified here"); a restore unpacks a tar member - `base` into the data
  directory, `pg_wal` into `pg_wal/`, its manifest beside it for `pg_combinebackup`, which reads plain
  directories only - after testing each archive whole; an extra tablespace's archive, a damaged
  archive or a missing decompressor stops it by name. A plain member is read as it always was, so a
  chain that began plain restores across the switch.

  **PostgreSQL's `database_full` and `database` stay in ONE entry.** `pg_basebackup --incremental`
  chains onto the newest backup in *that entry's* `backup_dir/base/`, so one entry is what makes them
  share a directory. Split across two, `backup_dir` becomes a copy-paste invariant and getting it
  wrong raises nothing: `latest` comes back empty, the script takes a FULL baseline by the rule that
  stops a first run being an error, reports success, and does that for ever — no incremental again,
  every run `done`. `list-backups` warns when an entry has an incremental with no baseline beside it.

  SQL Server is different and its `full`/`diff`/`log` **are** separate entries here: a diff needs its
  full in the same database history, not the same directory. The WAL and archivelog streams are their
  own entries too, on every PostgreSQL and Oracle registration — they are not part of a chain and run
  on a 15-minute cadence rather than nightly.

* **PostgreSQL and Oracle backups run in a container or on the host.** `DOCKER_CONTAINER` is optional
  since 0.21.0: set, every command in both engine scripts goes through `docker exec` into that
  container; unset, the same commands run on the database host itself, which then needs the
  engine's client tools on its `PATH` - a host without them is refused by name (`psql is not on
  PATH and DOCKER_CONTAINER is not set`). The container path is the one exercised most.
  The source is on the host when its `db_instances.json` record states no `container_name` - on Linux
  as on Windows. Until 2.2 (1.606) a Linux source without one was refused at resolution (`<server_id>
  has no container_name`), so rac01's Oracle, installed on the host, could not be backed up. An Oracle
  source on the host hands its instance's `oracle_home` (rules R59) to the RMAN scripts as
  `ORACLE_HOME`, which they export with its `bin` first on `PATH` after the login profile - as they
  export the SID - so RMAN and sqlplus are the instance's own whatever the profile says. A record with
  no `oracle_home` is refused before anything is shipped, and a job whose `env` names another home too.

* **What else a job's `env` can say to an engine script.** All optional, all defaulting to the
  behaviour every entry in this estate already has:

  | Var | Engine | What it is for |
  | --- | --- | --- |
  | `PG_PORT` | PostgreSQL | The cluster's port inside the container. Unset means the image default. It travels as a `-p` argument, not as `PGPORT`: `docker exec` does not carry the calling script's environment in, so an exported `PGPORT` would reach the container host and never reach `psql`. |
  | `ORACLE_SID` | Oracle | Which instance `rman target /` connects to. Unset leaves the container login profile's own choice. Exported *inside* the container after the profile has run, because a profile that sets `ORACLE_SID` would overwrite a `docker exec -e`. |
  | `ORACLE_OS_USER` | Oracle | The OS user inside the container. Unset means the image's own, which is what both Oracle containers here run as and the only behaviour exercised. The PostgreSQL script pins `-u postgres` because a backup written by the wrong user is owned `root:root` and `0700`, which `pg_verifybackup` cannot read and PostgreSQL will not start on a restore of. |
  | `RMAN_COMPRESSION` | Oracle RMAN | `basic` or `none`, **required** - the entry's `oracle_rman_compression` (2.2, 1.607), set by the loader on every job; a job env naming another is refused, and the script stops before RMAN runs without it. `basic` writes every backup set `AS COMPRESSED BACKUPSET` after `SET COMPRESSION ALGORITHM 'BASIC'` for the session - the algorithm licensed with the database, smaller pieces for more CPU while the backup runs; a restore needs nothing, RMAN decompresses by itself. rac01's first level 0 (2026-12-15) wrote 21 GB plain. The first compressed runs are much smaller than the ones before them: the size-anomaly check compares a run with the entry's earlier ones, so its warning on those runs is expected and passes once `size_history_min` compressed runs are catalogued. `upgrade-config` writes `none` - what every RMAN entry wrote before. |
  | `RMAN_CONFIGURE` | Oracle | `apply` (default) or `skip`. The `CONFIGURE` statements are **persistent** database settings, not options for the run: RMAN stores them in the controlfile, they govern every later connection, and they decide what this script's own `DELETE NOPROMPT OBSOLETE` removes. `skip` is for a database whose retention policy is somebody else's to set. Either way `SHOW ALL` runs first, so the values as they were are in `stdout_tail`. |

  `skip` is not free on the **archivelog** job. Its deletes name an age, but RMAN still consults the
  archivelog deletion policy before removing anything: under the policy the script sets
  (`BACKED UP 1 TIMES TO DISK`) a log that has not been backed up survives its age, and under
  `TO NONE` — the default on a fresh database — the same statement deletes it.

* **An incremental that cannot chain takes a baseline instead of failing.** Three things are asked
  before `pg_basebackup --incremental` is attempted: that a parent exists, that `summarize_wal` is
  on, and that the parent's `System-Identifier` is this cluster's. A parent from a restored or
  rebuilt cluster is refused by the server **permanently** — no retry changes which cluster it came
  from — so it is caught first and the run takes a FULL. Without that, the job answered `error`
  every night and left `base/` without a single directory, which is what five nights from
  2026-09-19 actually looked like from the other cause.

* **The level is configuration, not a weekday inside the script.** `BACKUP_LEVEL` in a job's `env`
  says which backup the script takes — `full`/`incr` for PostgreSQL, `0`/`1` for Oracle, and
  `full`/`diff`/`log` for SQL Server — and **which days that job may run on is
  `time_window.weekdays`** (ISO 1-7, read on the node's configured clock). So a weekly baseline plus
  daily incrementals is **two jobs on one entry**:

  ```jsonc
  {"job": "database_full", "env": {"BACKUP_LEVEL": "full"},
   "time_window": {"weekdays": [7], "from_hour": 1, "to_hour": 5, "repeat_interval": 72000}},
  {"job": "database",      "env": {"BACKUP_LEVEL": "incr"},
   "time_window": {"weekdays": [1,2,3,4,5,6], "from_hour": 1, "to_hour": 5, "repeat_interval": 72000}}
  ```

  Until 2026-09-21 the PostgreSQL and Oracle scripts chose the level themselves, comparing
  `${DBABRAIN_WEEKDAY:-$(date +%u)}` against `7`. dbabrain only began passing `DBABRAIN_WEEKDAY` in
  0.20.0, so every older node fell through to the container **host's** clock — a different day from
  the one the daemon read the same job's `from_hour` on. On 2026-09-19 the host said Saturday while
  the node's own +07 said Sunday, and five incrementals ran and failed on the night the weekly full
  was due. **Keep `repeat_interval` under a day on a weekday-gated job**: `weekdays` decides which
  day and the interval decides whether it is due, so a multi-day interval lets the due moment walk
  past the window and skip whole weeks.
* **Which cluster or instance a script reaches is the entry's env.** `psql` and `pg_basebackup`
  land on the default socket unless `PG_PORT` names the port, and RMAN connects to the
  `ORACLE_SID` the entry states (required since 1.387); the `port` in `db_instances.json` is the
  published host port, which these scripts never use. Different containers on one host, and
  different hosts, are fine.
* **An incremental that cannot chain takes a baseline instead, in the same run.** PostgreSQL's
  `pg_basebackup --incremental` needs WAL summaries covering the parent's LSN range, and a baseline
  taken before `summarize_wal` was enabled can never be chained onto — no retry can produce
  summaries for WAL that has been recycled. The script now asks `show summarize_wal` first, and
  classifies the server's refusal: a *"WAL summaries"* error on an incremental takes a FULL instead
  and the night still has a backup, while every other failure is still fatal. It never creates the
  backup directory itself — a directory the script made so the run looked successful would be a
  backup that does not restore.
* **`notify` is required too**, and for a reason that looks like the opposite of a missing
  notification. An entry without one still notifies — `BACKUP_RESTORE_NOTIFY_DEFAULTS` turns both
  rules on — but at the *neutral* levels, `logging` and `error`, rather than the entry's own chat.
  So the messages are queued, delivered, and land somewhere nobody is looking: on 2026-09-15 a
  restore reported its start and its copy phase into the Logs group while the operator watched the
  Restore group and reported that nothing had been sent. One object on a backup entry covers all of
  its jobs.
* **`replace` or nothing.** An existing `backup_id`/`restore_id` is refused rather than
  overwritten, and registering a restore leaves the backups in the same file untouched.

Verify with `list-backups` / `list-restores`, then `backup --dry-run`.

### Switching entries off and on: `entry-active`

```bash
python -m dbabrain.backup_restore.cli entry-active @request.json
# {"backup_ids": ["ACME_APPDB_FULL", "ACME_APPDB_LOG"], "restore_ids": ["ACME_APPDB_TO_LAB"],
#  "active": false, "note": "Off since 2026-10-22: the lab VM is switched off."}
```

It writes each named entry's `active` flag and nothing else - the jobs, windows, notify routes
and secret refs stay as written, so switching an entry back on is the same call with `true`.
Until 2026-10-22 the only command that could do it was `backup-add` / `restore-add` with
`replace`, which restates the whole entry; that day two lab VMs were switched off and eleven
entries (seven backups from one, four restores into the other) needed stopping.

* **Every entry named, or none.** An id that is not in the file is refused before anything is
  written; so is a field it does not take (`server_id` would read as "every entry of that server",
  which it does not do).
* **`note` is appended** to the note of each entry that changes, so the file says why it is off.
  An entry already in the asked state is not rewritten.
* **Switching on is held to the loader**, the way a new entry is: the candidate document is loaded
  by `load_backup_jobs` and, per restore, both restore loaders - an entry that could never run is
  not switched on. Switching off needs no check; an inactive entry is skipped.

## Data Flow

Restore config -> copy recent backup files into import location -> optionally import certificate -> locate latest FULL backup -> generate/execute SQL Server restore SQL -> verify restored database -> write `backup_restore_history` and logs -> delete old copied files when requested.

### A restore is not `done` until the databases open

Two rules, both added 2026-09-16 after a drill reported `status=done` over a database `Msg 5149`
had left mid-restore and nobody could open:

1. **The verdict is computed from the per-database outcomes, never asserted beside them.** The
   workflow used to set `status: SUCCESS` next to the `failed` count it had already calculated, so
   only an exception could make a run fail. A non-success on any database now fails the run and
   **names the databases** — a message reading "1 database failed" sends its reader to the store,
   which is where this hid for two releases. A status the code does not recognise counts against
   the run: the engines do not agree on a word for failure, and "unknown" is not evidence that a
   database is usable.
2. **A `verify-restore` phase runs last**, before retention cleanup. It opens each restored
   database with a real query rather than reading a state column, because a database can read
   ONLINE and still refuse one while it finishes an upgrade step. It asks about the name on the
   **target** (`restore_database_name`), not the source's — a drill that restores `SALES` as
   `SALES_STG` would otherwise be asked about a database it was never told to create. **It asks
   about what the entry states** (0.27.0, the operator, 2026-10-06): its `database_mappings`, or -
   with **`restore_all_databases: true`**, every database whose FULL is on the share, each under its
   backup's own name - the databases that run restored. A SQL Server entry states one of the two
   (rules R50): an empty list alone restored whatever FULL it found, and a production restore of 13
   databases read *0 database(s) checked, 1 entry(ies) skipped* every night, under a reason that
   blamed a configured login. Not both, and not `restore_all_databases` with `restore_database_name`
   (every database under one name). PostgreSQL and Oracle restores are script-driven and restore
   the instance: they state neither.

**Both stop before the retention cleanup, deliberately.** A restore drill is what proves the
backups are restorable; pruning them in the same run that failed to restore one is exactly
backwards.

**An entry this node cannot check is `SKIPPED`, with the reason that applies** — no target host,
no target login, no database to ask about, a secret the store does not hold, an instance with no
port — not failed. "Not
configured" is a state, and a check that cannot run is not evidence of a broken restore. The same
applies when the secret store cannot be read at all: the restore itself got its credentials some
other way, and this check must not be more fragile than the work it is checking.

Where each engine is verified:

| Path | Engines | Verified by |
| --- | --- | --- |
| `restore-workflow` — the SMB engine flow | SQL Server | the phase above, added 2026-09-16 |
| `restore-by-id` — script-driven drills | Oracle, PostgreSQL, and SQL Server in a container or (0.39.0) native on Windows; a MySQL entry has no plan and is refused (`restore_by_id._PLANNERS`) | `verify-restore` has been the planner's last step for all three engines since it was written; a failure raises, and the scheduled runner records `status=error` with the text and notifies |

So the check already existed and was already planned for every engine. What was missing was the
nightly SQL Server path calling it.

**The depth differs by engine, on purpose.** SQL Server restores one database at a time, so each
can fail on its own and the check takes a list of database names. PostgreSQL (`pg_basebackup` plus
WAL replay) and Oracle (RMAN `DUPLICATE`) restore **the whole instance**, so the instance coming up
*is* the answer and `verify-restore` takes only a host for them. An engine that restores an instance
is verified at the instance; only SQL Server needs the per-database list.

## How to Run

These commands read encrypted secrets (SQL and host logins, the backup encryption passphrase),
so supply the passphrase with `--key_base64 "<base64>"` (or `--key "<passphrase>"`,
or export `DBABRAIN_SECRET_KEY`). It is omitted from the examples below for brevity.

```powershell
# List configured restore IDs with their source/target IPs (no secrets needed).
# This is the CLI the Telegram bot invokes for spbot_list_restore_id.
python -m dbabrain.backup_restore.cli list-restores --config config.json

# Restore one entry, as the schedule runs it: its chain read by LSN from the backup catalog, copied,
# restored, checked. The entry is named; `workflow` is the pass over every due entry.
python -m dbabrain.backup_restore.cli restore-workflow --config config.json --restore-id ACME_APPDB_TO_DRILL
# Rehearse without writing: the chain it would copy, the room on the target, where each database lands.
python -m dbabrain.backup_restore.cli restore-workflow --config config.json --restore-id ACME_APPDB_TO_DRILL --dry-run

# Point-in-time restore (PITR) — requires FULL + LOG backups covering the target time
python -m dbabrain.backup_restore.cli restore-workflow --config config.json --restore-id ACME_APPDB_TO_DRILL --point-in-time "2026-06-13 21:00:00 +07:00"

# Verify the restored databases open - common's check, the one the workflow's last phase runs
# (the app's own `verify-restore` went in 0.24.0, rules R43). The request carries a password: @file.
python -m dbabrain.common.cli verify-restore @verify.json
#   {"db_type": "sqlserver", "database_names": ["APPDB_Prod_DR"],
#    "target": {"host": "...", "port": 1453, "username": "...", "password": "..."}}

# Copy only (1.216): the entry's copy from server_id to its target, proven, nothing restored
python -m dbabrain.backup_restore.cli restore-workflow --config config.json --restore-id ACME_APPDB_TO_DRILL --copy-only

# Stop a running backup (1.238): its script's process tree on the host FIRST, then (SQL Server)
# every session the run opened; the run's row says "stopped by the operator". Never KILL the
# session alone - the script then starts the next database (a production SQL Server, 2026-10-29).
python -m dbabrain.backup_restore.cli backup-stop --config config.json --backup-id ACME_MSSQL_SALES_FULL
```

**Stopping a backup (1.238).** `backup-stop --backup-id` works through every RUNNING row of that
entry:

1. It rebuilds the run's tag (`<backup_id>_<job_runs id>`) and the run's own `backup-database`
   request (`_backup_request`, the one builder): the same host, the same login.
2. It asks `common.cli backup-stop` to end the run (`docs/13_common.md`).
3. It closes the row, only while it is still RUNNING, as *Backup X stopped by the operator - N
   process(es), M session(s) ended*. The row's metadata `stopped_by_operator` holds the pids and
   sessions, and a `warning` event is sent.

When the killed script's call returns, the runner finds that mark (`_stopped_by_operator`) and leaves
the row and the alert as the stop wrote them. A run started before 0.34.0 has no pid file: its
sessions are still ended, and the answer says `pid_file: missing`.

**A run cut off at its timeout is stopped the same way (2026-12-10).** A timeout only stops the
*waiting*: the script goes on where it runs. 50.253's first LOG backup was cut at 1800 s and its
script backed up eight more databases beside the next run, so the server held files no catalog did.
`backup-database` now answers `timed_out: true` for a script cut off at its deadline (not for a host
it never reached), and the runner then asks `common.cli backup-stop` for that run, with the run's tag
and login (`_stop_on_host`, shared with the operator's stop). The run's error says what was ended and
that the files written before the stop are not catalogued - `catalog-backfill --backup-id <id>`
records them; its metadata `timeout_stop` holds the pids and sessions. A run that could not be
stopped is **CRITICAL**: the next run would start beside it.

**What a run's row is closed with** is the declared `output_backup_run_metadata` (2.2, 1.630): `catalog`
(`output_backup_catalogued`, with its `chain_coordinates`), `timeout_stop` (`backup-stop`'s own answer,
`output_backup_stop`), `adopted` (`output_backup_adopt`), `ransom_check` (`output_ransom_check`), `scrub`
(`output_backup_scrub_counted`: `checked`, `match` and each list counted as `mismatch_count`, `missing_count`,
`pruned_count`, `unreadable_count`, `unhashed_count`, `hashed_late_count`, `discarded_count` (2.2.0.1) - until 1.630 the counts carried the
names `output_backup_scrub` gives its lists), `server_metadata` (`output_server_metadata_summary`), `lockdown`
(`output_lockdown_engaged`). Every backup run of the suite is held to it (`tests/conftest.py`).

## CLI as the cross-app boundary

The backup restore app owns `restore_config.json` and exposes everything other
apps need through its **own CLI** — including `list-restores`. Other apps (for
example the Telegram bot's `spbot_list_restore_id`) **invoke this CLI as a
subprocess**; they do **not** import `dbabrain.backup_restore` and do **not** read
`restore_config.json` themselves. The caller only knows which command to run; the
backup restore app resolves its own config and secrets. New "expose restore data
to another app" features must follow the same rule: add a CLI subcommand here, not
a cross-app import or a second reader of `restore_config.json`.

That is the rule for **running** an entry, and for the bot's configured command templates. An
app's own code never starts another app's CLI (rules R42), so the two readers that only *describe*
an entry read the file as written, through `lib`, and run nothing: the backup & restore page lists
the configured drills (`lib.data_sources.load_restore_entries`), and `lib.backup_runbook` (0.38.0) builds the
lines that run an entry by hand - the commands of the *How to Run* section above, with the entry's own
`backup_id`, jobs and `restore_id` in them; the AI assistant's tool that answered them went in 2.6.0.5
(`docs/07_telegram_app.md`). What they share with this app is a rule in `lib`, in one place: which kind a
restore entry is (`lib.restore.kind.is_script_restore`, exported here as
`config.is_script_restore`) and which jobs have no full / diff level
(`lib.backup_runbook.LOG_STREAM_JOBS`, read by `list-backups`).

## The copy gate: every staged file proven, `copy_max_retry` (0.34.0)

**The operator, 2026-10-29:** *a restore stores the checksum before the copy and after it; only when
they match does the restore run; when they differ, copy again over it, with a copy max retry in the
restore config* - mandatory, 3 by default, declared in full in the shared object reference.

Every restore entry states an **`integrity`** block (`dbabrain/lib/integrity.py`; the reference's
`integrity` object, required on `restore_entry`):

```jsonc
"integrity": {
  "copy_max_retry": 3,                   // REQUIRED, 0-10: copies after the first
  "copy_retry_interval_seconds": 30,     // the pause before the next copy
  "verify_source_before_copy": true,     // the source is held to what its backup recorded
  "uncatalogued": "compare_copy",        // a file no backup recorded: compare | refuse
  "engine_verify_before_restore": false, // true is refused: not built (1.4.0) - see below
  "algorithm": "sha256"
}
```

`engine_verify_before_restore: true` is **refused** when the entry is read (1.4.0, 1.445): it was
accepted and read by nothing, so an entry stating it promised a check no run made. A restore already
holds each staged file to the bytes and SHA-256 taken when it was backed up, restores `WITH CHECKSUM`
and runs the consistency check after.

It is never left to the code: `upgrade-config`'s `stated-integrity` step writes it into every entry
that has none (24 on the master on 2026-10-29, at the next deploy on the worker), `restore-add` writes
it into every new entry (what was given, the rest from the defaults), `check-objects` names an entry
without it, and the gate refuses one (rules R50).

**A drill states its tier** (0.35.0, 1.248 - gap G8): `"tier": "daily" | "weekly" | "monthly"` on
a restore entry, or `null` for an untiered drill - stated, not left out, since 1.366. Each run records it (`restore_runs.tier`), and the
backup & restore page calls the drill OVERDUE past its tier's deadline (`lib.drill_tiers`). The
schedule stays the entry's `time_window`, which already says it: monthly on the 1st is
`from_day: 1, to_day: 1`; the first Sunday is `from_day: 1, to_day: 7, weekdays: [7]`.

**A new entry refuses a file no backup catalogued** (0.35.0, 1.249 - gap G9, *never drill an
unverified file*): `restore-add` writes `uncatalogued: refuse` unless the request says otherwise.
`upgrade-config` keeps writing `compare_copy` into an existing entry - what it always did; an upgrade
states behaviour and never changes it. To move an existing entry, run `catalog-backfill --apply` for
the backups it restores (below), then set its `uncatalogued` to `refuse` (the console's record editor,
or the file).

`backup_restore/copy_gate.py::copy_verified` is the rule for one file, in this order:

| Step | Result | Copied? |
| --- | --- | --- |
| The source, hashed on its own server, is not there | `source_missing` | no |
| The source differs from the backup's `checksum_after_backup` | `source_mismatch` - the backup changed after it was written; copying again cannot fix that | no |
| No backup recorded the file, and the entry says `refuse` | `uncatalogued_refused` | no |
| The target already holds the same bytes | `match` | no |
| A copy, then the target hashed on its own server: equal | `copied` (first attempt) / `recopied` (a later one) | yes |
| Different, or the copy failed on the way (a network error, a vanished file) | an attempt spent: wait, copy again **over** it | yes |
| `copy_max_retry + 1` attempts, none equal | `copy_failed_after_retries` - the file is not used | yes |

**"Equal" is the checksum and the size in bytes** (1.245, the operator's scenario of 2026-10-30).
A size is read by a different call than the hash, so two readings that disagree about one file are
never proof, and the attempt names both sizes. A size nobody read is no difference. A file confirmed
against the catalog alone (`confirm_on_target`) is held to the size its backup recorded. The store
holds the same rule as `ck_restore_run_files_size`.

Only `match`, `copied` and `recopied` are **proven**, and only a run whose every file is proven may
restore. A source server that cannot be asked at all raises: that is a run that cannot go on, not a
verdict about one file. Each step is written to the catalog as it happens - `restore_run_files`
(both `server_id`s, file name and type, the checksums before and after the copy) and `copy_attempts`
(one row per attempt, with the hash it produced) - so a run that dies on attempt 2 leaves attempt 1
behind (`docs/01_runtime_store.md`, *Backup Catalog*).

**Where it runs (1.213).** Every file a restore copies between two hosts goes through it, in batches
(`copy_verified_batch`, below). The share copies of the share-driven SQL Server restore (smbclient + SFTP on the
worker, a share or a path on a Windows node) went with that restore in 2.2.0 (1.596). Then:

| Before 0.34.0 | From 0.34.0 |
| --- | --- |
| a file the target held at the source's size was never downloaded | it is skipped only when its hash on the target IS the one its backup recorded (`confirm_on_target` - the stronger proof, and the source is not read again); otherwise it is downloaded and copied through the gate |
| a copied file was trusted when its size matched | its hash on the target must equal the source's, or it is copied again over itself, up to `copy_max_retry` |
| the copy's answer: copied / skipped / failed counts | the same, plus `restore_run_id` and the gate's `integrity` summary (verdict counts, `proven`, the reasons a file is not) |

A file not proven makes the copy `FAILED`, so the workflow stops before any `RESTORE`. The catalog's
`restore_runs` row goes `copying` -> `verified` (or `refused`, with the reasons), and the workflow
closes it `done` or `error` with the restore's own outcome. An entry with no `integrity` block is
refused before anything is copied (R50). Until a source's backups are catalogued - the backups taken
from 0.34.0 on - a file already staged is downloaded again on each run: correct, and slower for a
while.

**A script-driven restore's copy between two hosts (1.213b)** - PostgreSQL, Oracle, container SQL
Server, everything `restore_by_id` and `run_script_restore` stage - goes through the same gate
(`restore_script._copy_gated_between_hosts`):

1. `prepare-staging` with `plan_only` names the files the request selects, read from the source
   (and reads the chain there, once).
2. `copy_verified_batch` hashes them with `file-checksum`: the sources on the source host, the targets
   on the target host, one call each per round.
3. Each round is `prepare-staging` - the request as asked, plus `replace` naming the files the gate
   wants copied again, so a same-size copy with other bytes travels - then ONE `copy-files` for what it
   answers as pending, every file with the size and sha256 its source was just hashed to and written
   over the staged name only when they hold, then `finish-staging` (each landed file given its
   source's time; the folder opened for the engine). A file `copy-files` could not land is that
   file's attempt spent - the gate finds its target not proven - never the round's failure, and
   `copy-files`' own word on the file is the attempt's text in the catalog and in the refusal. A
   round that could not run at all (a session that closed) is an attempt spent for each file it
   was sending, with its error. A round that was **refused** - the room check's "will not fit", a
   folder that is not dbabrain's - ends the run with that sentence at once: it was retried
   `copy_max_retry` times, a retry interval apart, and then reported as "is not on the target
   after the copy".
4. Only the plan's files travel. `prepare-staging` reads the source again each round, and the
   request's patterns can match a file written since the plan (a WAL segment archived meanwhile, an
   offload that landed). The gate holds the plan's files, so that one is left at the source - never
   staged unproven - and the answer and the `COPY_DONE` line name it (`written_after_the_plan`).

Until 0.38.0 (1.329) steps 1 and 3 were `copy-backup-dir`, which streamed the round as one `tar` and
held no file to anything on the way; the catalog's `copy_engine` for these runs is `copy-files` now.

A run with nothing to copy still makes one round, for the marker, the engine's read
access, and the copy's word on what the staging holds that the source no longer has (deleted by
verified commands since 0.38.0 - *The copy names what the source no longer has*, below). A stored checksum is used only at the path the backup recorded it (a rebuilt
PostgreSQL cluster names its WAL from `...0001` again, and every base backup has a
`backup_manifest`); a file no backup recorded follows the entry's `uncatalogued`. The file type is
the catalog's when the backup recorded the file, else read from the layout (`base/`, `wal/`, RMAN
piece names). A copy not proven raises `CopyNotProvenError` - no restore runs - and its run row ends
`refused`. `restore_by_id` takes the `catalog` (the scheduled workflow and `restore-by-id` open it)
and closes the row `done` / `error` with the restore, through `copy_gate.close_restore_runs`. `run_script_restore` gates without a catalog: it decides, and
records nothing.

**A SQL Server chain is held to its LSNs before anything is restored** (0.35.0, 1.250 - gap G10).
`restore-by-id`'s SQL Server planner reads every piece's LSNs from the `RESTORE HEADERONLY` the
listing already runs (`list-backup-files` answers `first_lsn`, `last_lsn`, `checkpoint_lsn`,
`differential_base_lsn`), and `lib.integrity.sqlserver_chain_break` refuses the drill, naming the
piece, when a DIFF was taken after another FULL, when the first log starts after the FULL / DIFF
ends, or when a log does not start where the one before it ended. Before, the gap surfaced at
`RESTORE LOG`, after the FULL and DIFF were applied, as an LSN in an error. A log that ends before
the FULL is not a break, and an LSN the header did not give is not judged.

The share-driven workflow's own header check over `sqlcmd` (`restore_chain_check`, 0.36.0) went with that
workflow in 2.2.0 (1.596).

**A PostgreSQL restore's WAL is held to its names the same way** (0.35.0). `list-backup-files` answers
each base backup's `start_wal` (its `backup_label`'s START WAL LOCATION, or for a tar backup its
manifest's `WAL-Ranges`) and, asked with
`wal_segments: true`, every segment name under `wal/`. `lib.integrity.postgresql_wal_break` refuses
the drill when the newest chain member's start segment is not archived, or - to latest - when a
segment between it and the newest is missing: recovery would stop there and open on an older state,
and the drill would report done. A point-in-time restore is held to the start only; another
timeline after the start and a segment size other than 16 MB are not judged.

**A script-driven drill checks the restored data's consistency too** (0.35.0, 1.251 - gap G11).
`verify-restore` with `consistency: true` - which `restore-by-id` sets from the entry's `checkdb`,
stated on every entry since 1.366 - runs the engine's own check on
what opened and answered:

| Engine | Check | Not consistent |
| --- | --- | --- |
| SQL Server (container) | `DBCC CHECKDB(<db>) WITH NO_INFOMSGS` per database | any error it raises |
| PostgreSQL | `pg_amcheck --all --install-missing --heapallindexed` (14+; creates `amcheck` on the drill's target, never the source) | a non-zero exit; no `pg_amcheck` is *not checked* - not clean |
| Oracle | RMAN `VALIDATE CHECK LOGICAL DATABASE`, then `v$database_block_corruption` | RMAN failing, or any corrupt block |

A SQL Server container that cannot create CHECKDB's snapshot (Msg 1823 / 7928) is the reason
`checkdb: false` exists; the answer says when the check was switched off.

**How long, and on how many connections** (0.37.0): `checkdb_timeout_seconds` (60-86400; `3600`
written by `upgrade-config`) and `checkdb_jobs` (1-16; `1` written, PostgreSQL's `pg_amcheck --jobs`), stated on the entry since 1.366, read by
`lib.consistency_check` for both entry kinds and passed by `restore-by-id` to `verify-restore` as
`consistency_timeout_seconds` / `consistency_jobs` - **required by `verify-restore` with `consistency`
since 1.518** (`consistency_jobs` on PostgreSQL only, where it is read): an hour and one connection were
its default when a request said nothing. The limit used to be a fixed hour: the runtime
store's 60 GB drill (2026-11-10, restored from the encrypted repository copy onto NFS) ran a
single-job `pg_amcheck` past it and was reported failed with clean data; on four jobs the same check
took 47 minutes and passed. PostgreSQL's limit is kept **on the host** (`timeout`), the call waits a
minute longer, and a check stopped there is *not checked* with the field to raise named - a check
that outlives its call is left running with nobody to read its verdict. RMAN `VALIDATE` waits as
long; SQL Server's `DBCC CHECKDB` runs on a connection of its own bounded by the same number (1.4.0,
1.443 - it had none: the limit was read by the Oracle and PostgreSQL branches only), the driver cancels it
there, and the database is *not checked*, `stopped at its limit of N s (checkdb_timeout_seconds)`.

**Every restore has a run row (1.214)**, to the end.

- `restore_by_id` moves each `restore_runs` row
  `verified` -> `restoring` -> `verifying_db` -> `done` (or `error`).
- The row gets `job_run_id` (the scheduler's row), `point_in_time` (`LATEST` or the moment) and
  `databases_ok` / `databases_failed` from `verify-restore`. The counts are written before a failed
  check raises.
- A script restore in place copies nothing and has no gate, so it starts its own row
  (`_start_unstaged_run`, no files).
- Every write goes through `copy_gate.record_run`, which never fails a restore for its record.
- `backup_restore_history` (per database, read by drill status and the SLA) is written as before;
  turning it into a view over `restore_runs` is left to the operator.

## Copy only: from `server_id` to the target, proven, nothing restored (0.34.0, 1.216)

A restore entry keeps its format and gains one field, **`action`**: `restore` (copy, gate, RESTORE,
verify, cleanup - what every entry always did) or `copy_only` (the same copy from the entry's
`server_id` to its target, the same checksum gate, then stop). It is required, like `integrity`:
`upgrade-config` (`stated-integrity`) and `restore-add` write `"restore"`, check-objects counts an
entry without it, and the scheduler refuses such an entry inside its own run rather than read it as
a restore (R50).

| Way | What runs |
| --- | --- |
| Schedule | an entry with `"action": "copy_only"`, on its own `time_window` |
| By hand, one run of any entry | `restore-workflow --restore-id <id> --copy-only` - whatever the entry states |
| By hand, an entry that says so | `restore-workflow --restore-id <id>` - an entry stating `copy_only` copies only |
| Bot | `/spbot_copy_backup <restore_id> <LATEST\|moment>` - `/spbot_restore` with `--copy-only`, the same clearance |

What a copy-only run does (`restore_by_id`, every engine):

- the preflight and its room check as the entry states them, then the copy through the gate;
- **nothing on the target instance**: no RESTORE, no verify, no instance metadata replayed before or
  after;
- **no staging cleanup** - the staged chain is the product (the keep-the-newest-chain rule, plan D8,
  is not built yet, so a scheduled copy-only entry keeps everything it was given);
- the catalog's `restore_runs` row has `action = copy_only` and ends `copied`;
- the messages say *Copy only <id> started.* and *... finished: done. Nothing restored - the files
  are staged and proven on the target.*
- `restore-by-id` answers the declared `output_restore_by_id`, as a restore run does: the copy is its
  `transferred` (`output_restore_transferred`), `copy_only` true and `steps` empty (2.2, 1.627 - a copy-only
  answer said `transfer`, a run `transferred`; a decrypted copy also said `files_decrypted`, `bytes` and
  `transfer` beside `copied`, `bytes_copied` and `copy_mode`: one name per fact now).

**It never counts as a drill.** Drill status and the SLA read `backup_restore_history`, which only
the RESTORE step writes, and a copy-only run returns before it.

A script entry that restores in place (no `target_server_id` other than the source) is refused: the
target reads the source's own folder, so nothing travels. On the command line, one run either
restores or it does not: entries that disagree on `action` are refused together - run them one at a
time.

## Which databases a backup job takes: `databases` (0.34.0)

Every backup job states, as a restore entry does (`database_mappings` / `restore_all_databases`):
`"databases": ["HR", "SALESDB"]` with `"all_databases": false`, or `"databases": []` with
`"all_databases": true` for every user database. Both are mandatory (`dbabrain/lib/backup_scope.py`).
The app hands the list to the script (`MSSQL_DATABASES`, the script's own input), so naming it in
`env` as well is refused - until 0.34.0 the names were a comma string there, which the operator
ruled out on 2026-10-30. `upgrade-config` (`stated-integrity`) moves an existing
`env.MSSQL_DATABASES` into the list; a job that named none takes every user database, as its script
did. A PostgreSQL, Oracle or MySQL backup takes the whole cluster / instance:
`all_databases: true`, and `backup-add` states that for them.

## Where a backup goes after it is written: the `offload_*` fields (0.34.0)

The operator, 2026-10-30: each run's files go to a repository (a shared folder or another VM),
proven by checksum + bytes there as a restore's copy is, optionally scanned, and only then deleted
on the database server; a restore may read from the repository. Every field is **mandatory on every
entry** (R50) - `upgrade-config` (`stated-integrity`) and `backup-add` / `restore-add` write the
values that keep today's flow - and the rules are `dbabrain/lib/offload.py`.

| Field (backup entry) | Written as | Meaning |
| --- | --- | --- |
| `offload_enabled` | `false` | copy every run's files to the repository |
| `offload_server_id`, `offload_folder` | `""` | the repository by `server_id`, and its folder - required when enabled |
| `offload_copy_max_retry` | `3` | copies again on a checksum or size difference, 0 - 10 |
| `offload_scan` | `"none"` | `none` / `clamav` on the repository |
| `offload_delete_source` | `false` | delete on the server only after the copy is proven (and clean); refused on an RMAN Oracle entry (an `exp` / `expdp` entry releases its dumps) and without `offload_enabled`. Rule R57: every active entry states `true` - a plain backup never stays at its source |
| `offload_copy_overwrite` | `false` | 0.37.0: whether a copy may replace a file already at its name on the repository (`copy-files` `overwrite`); `false` leaves it as it is |
| `offload_source_share`, `_username`, `_password_ref` | `""` | a Windows source read over SMB; the three together |
| `offload_retention` | `{}` | how long the repository keeps a copy, in seconds, by its own file type: `{"FULL": 4320000, "LOG": 8640000, "default": "keep"}`. A type not named takes `default`; without one it is kept for good, so `{}` deletes nothing. Replaced `offload_retention_full` / `_diff` / `_log` in 0.37.0 (upgrade-config moves them) |
| `offload_files_per_pass` | `100` | catalog rows one pass takes per entry, 1 - 10000 (`offload --limit N`, when given, overrides it for that run; without the flag a run started by hand takes the entry's own number - until 0.38.0 the flag's default of 100 replaced it on every hand run) |
| `offload_copy_retry_interval_seconds` | `30` | the pause between two copies of one file inside a run, 0 - 3600 |
| `offload_retry_interval_seconds` | `3600` | a `failed` copy waits this long before a later pass tries it again, 0 and up |
| `offload_run_timeout_seconds` | `86400` | a run's `RUNNING` row is reaped as dead after this, 60 and up (a live process on this host keeps its claim) |
| `offload_copy_timeout_seconds` | `86400` | one `copy-files` call - one round of copies - 60 and up |
| `offload_hash_timeout_seconds` | `21600` | one `file-checksum` call on the source or the repository, 60 and up |
| `offload_stall_seconds` | `300` | a read or write of one file that stops moving this long fails that file, 10 - 86400 |
| `offload_smb_timeout_seconds` | `20` | how long `smbclient` waits for **each SMB request** when the source is read over `offload_source_share` (its `-t`), 5 - 3600. 20 is smbclient's own; a slow link fails a large file with `NT_STATUS_IO_TIMEOUT` when one read outwaits it - 50.253's 14 GB FULL failed eight copies so over ~3.6 MB/s, and its three entries state 120 (1.532). Not the copy's whole time nor a stalled stream |

The seven run fields came on 2026-10-31 (the operator: *every config complete and usable, dynamic,
nothing hard-coded*): the pass has no number of its own left. A value out of its range is refused by
name when the entry is read; `upgrade-config` writes the seven into an entry that lacks them.

A restore entry states **`restore_from`**: `server` (written; the source's own folder, as before)
or `repository` (only the offload's proven copies - see *Restoring from the repository* below).

### The repository copy (1.240, 1.246, 1.247 - `dbabrain/backup_restore/offload.py`)

**Where a copy goes** (0.37.0, the operator 2026-11-10: *tell server_id and database apart*):
`<offload_folder>/<server_id>/<db_name>/<the engine's own folders>/<file>` - SQL Server
`<DB>/FULL|DIFF|LOG/`, PostgreSQL's whole-cluster `base/` and `wal/` under `cluster/` (the database name its receipts
give every PostgreSQL row; `_instance/` only for a row that names no database), Oracle's
flat RMAN pieces under their database. The engine's folders are kept below the database so a restore
from the repository reads the layout its script expects. **A certificate or key (`CERT`) is never
copied there** (`lib.integrity.NEVER_ON_REPOSITORY`) - it goes to the vault (below). The estate's
repository is a Linux VM's `/mnt/nas` (2026-11-10); each server_id was tested and switched on one
at a time.

**Encrypted on the way** (0.38.0, 1.330 - the operator, 2026-11-11: *ok, this way is fine*). A pass
of an entry with `offload_encrypt` takes its key before the copy (`repository_encryption.sealing_for`)
and copies with `copy-files`' `encrypt` block: each file lands only as `<file>.age`, the plain bytes
held to the backup's size and sha256 as they stream. The gate's target hash is then
`verify-encrypted-file` - the `.age` streamed back and decrypted, its plaintext's bytes and sha256 are
the copy's - so a row is verified only when its copy decrypts to the backup; a verified row is recorded
encrypted, proven and with no plain file on the repository (`Sealing.record`) in the same pass. A whole
`.age` an earlier pass left is measured and held to the same proof, and adopted without copying again.
A 52.8 GB FULL was read about eight times on its way to release (source hash, copy, the repository's
re-hash, `encrypt-file`'s hash + encryption + `.age` hash, decrypt-back, the source's re-hash before
its delete) and took three hours on 2026-11-11; on the way it is read four times. A key that cannot be
had at copy time (the vault not set up) leaves the copy plain, and the after-copy encryption below
names why - it also takes every copy made before 1.330.

**Encrypted at the repository** (0.37.0, `offload_encrypt`, required, `false` written; the operator
2026-11-10: *one encryption for every database type, done at the shared repository: copy, compare
checksum and bytes, encrypt there, and once that is proven delete the old file*). After a pass has
proven its copies, `repository_encryption.encrypt_rows` takes each proven row not yet encrypted, file
by file:

1. **the key** - one ring per server_id (`repository_keys`): the newest key whose lifetime is open
   (`offload_encrypt_key_days`, required, `90` written - fixed on the key when it is made) and whose
   private half is sealed as a file for dbabrain and the recovery key
   (`<vault file_folder>/_repository_keys/<server_id>/key_<n>.vault.age`, proven). None open: a new
   key is made, stored encrypted in the runtime store, sealed, and used only once the sealed file
   proves. **A key never encrypts at or after its end** (`lib.repository_keys.may_encrypt`, and
   `encrypt-file` refuses it again on its own clock); it decrypts for ever; no key is deleted;
2. `common.cli encrypt-file` on the repository host - the plain file held to its bytes and sha256,
   `<file>.age` written with the `age` tool for the key's PUBLIC half only (the repository cannot
   decrypt what it holds), never replacing one already there;
3. `common.cli verify-encrypted-file` - the `.age` streamed back, its bytes and sha256 measured,
   decrypted on the way with the key's private half (pyrage), the plaintext held to the plain file's
   bytes and sha256;
4. only then `delete-verified-file` removes the plain file on the repository - one file per command.

Every file is recorded in `repository_encrypted_files` (plain and encrypted bytes + sha256, key,
age version, encrypted / proven / plain deleted), a wholly encrypted row in
`repository_encrypted_rows`. A failed step stops that row only; the next pass proves and finishes
what was left, never encrypting a file twice. The repository host needs `age` (`apt install age`).

**An `.age` with no record is adopted, only once it proves** (0.38.0, 1.331 b). An encryption killed after
its `.age` was moved into place and before the store recorded it - a deploy, an out-of-memory, a lost
connection - left a file `encrypt-file` refuses (`EXISTS`, never replaced), so the row failed on every
later pass. Before encrypting, one `file-checksum` per row asks the repository for the `.age` of each
plain file the store does not know; one found is held to `verify-encrypted-file` with this pass's key
against the catalog's bytes and sha256, and recorded as proven only then. One that does not decrypt to
the catalog's file is never adopted and never deleted: the row stops with it named, for the operator.

**A file still being encrypted waits** (1.331 c). Killing the pass does not stop the script on the
repository, and a pass started meanwhile found no `.age` yet and encrypted the same file a second time.
So a row's folder is listed (`list-files`, no hashing) for a `<file>.age.<pid>.partial`; one found is
listed again the entry's `partial_settle_seconds` (15 written) later, and a partial that grew makes the row wait - `waiting`,
not `failed`; its message reads `⏳ 3. Encrypt: waiting`. Sizes are compared, not times: the two hosts'
clocks need not agree. A partial that stopped growing is a dead one: the pass encrypts, and the
leftover is never deleted here - the repository check names it, and an unknown file on the
repository is the operator's to remove (the operator, 2026-11-11).

**A restore decrypts** (0.37.0): a script restore with `restore_from: repository` whose files are
proven `.age` copies (`store.proven_under`) stages them decrypted - `common.cli decrypt-on-host` when
the restore target IS the repository host (`age -d` there, the key on stdin, the bytes never leave
it), otherwise `fetch-decrypted-file` (the `.age` streamed through this node, decrypted on the way,
written to the target through a partial name). Both hold the `.age` to the bytes and sha256 measured
when it was written and the plaintext to the plain file's; anything else leaves nothing at the name.
Proven on 2026-11-10: the store's 65 GB cluster restored on the repository VM, recovered, and
`pg_amcheck --heapallindexed` clean.

**A point in time copies the chain that reaches the moment** (0.39.0, 1.360). It copied the whole
directory - from the repository, every file of every chain, and one newest log not yet sealed there
refused the run. The copy takes the moment: SQL Server per database the full with the newest checkpoint at or
before it, the differential that names it, and the logs walked by LSN up to the first that ended after the moment;
a database the entry names with no full before the moment is refused by name (in every-database mode it is said
and left out). Since 2.2.0 neither SQL Server's nor PostgreSQL's chain is chosen in `common`: the restore reads it
by LSN from the catalog (`lib.restore.position_chain`) and states it as `include`, and a `chain` asked for either
is refused. Oracle still copies the whole directory - RMAN decides. An encryption's
partial on the repository (`<file>.age.<pid>.partial`) is never selected.

**A dry run plans on a target nothing was restored to** (0.39.0, 1.356). `restore-by-id` with `dry_run`
used to skip the copy and plan from what was already staged - an empty folder on a fresh target, so it
failed - and `restore-workflow --dry-run` answered `dry-run` alone. Onto another machine the dry run is
now `restore_script.plan_transfer`: the chain read where the copy would read it (`prepare-staging`
`plan_only`, `make_readable` off - no `chmod` at the source), each file with the bytes it will have on the
target (a `.age` by the plain size the store recorded; a file no offload proved named as what the restore
would refuse), and the target asked read only (`prepare-staging` `incoming` + `dry_run`: whether the
staging folder is there and whose, which files are there, whether the rest fit - verdicts, not
exceptions). The answer adds step 0's rows of the entry's kind, each named from its plan (2.5.0, 2.2.0.5:
`restore_flow.dry_rows`; an instance metadata step with what it replays and from where), and `would_refuse` -
a row step 0 refuses among them. Nothing is written: no run row, no `run_steps`.
`restore-workflow --restore-id <id> --dry-run` answers it per entry with one sentence (`said`) - or the
refusal its entry action gives - and claims no run; `/spbot_restore_plan <restore_id> <LATEST|moment>`
asks it from a chat (level 2: it changes nothing).

**The staging is prepared as a plain copy's is** (0.39.0, 1.355). Until then the encrypted path read the
chain at the repository and decrypted straight into the folder: no room checked, no staging marker (its
cleanup kept the folder and said why), and no `finish-staging` - the engine's own uid (10001 in a SQL
Server container) could be left unable to read the files. Before the first `.age` is decrypted,
`prepare-staging` is given `incoming` - each file's plain name and bytes from the store - and makes,
marks and measures the folder; after the last, `finish-staging` opens it to the engine - and gives each
decrypted file its backup's finish from the catalog (`backup_ended_at_of`, by the encrypted row's
`file_id`), as a plain copy keeps its source's time. Dated by the decryption, a PostgreSQL base backup
(dated by its manifest) read as finished after any moment before the restore, and a point in time
found no base backup (0.39.0, the PIT test on the lab host).

**The source is released once the copy is wholly encrypted** (0.37.0, 2026-11-11; the operator: *once
encrypted ok, delete the old file - on the server_id too*). With `offload_delete_source` on, a row whose
every `.age` file is proven and whose plain files are gone from the repository
(`repository_encryption.sealed_rows`) is released like a plain copy - the newest chain still kept -
after each `.age` file is hashed again on the repository and held to the bytes and sha256 recorded
when it was made; one of other bytes, or gone, keeps the source and says which file. A row encrypted
only in part, or not yet proven, stays at its source. An encrypted copy expires on the repository like
a plain one, by its `.age` files (the repository's retention, below). Which rows are sealed is read for
the whole entry in two queries each pass (`files_of_backup`, 1.0.0): read one row at a time it cost
13 minutes a pass on a 15-minute LOG entry of ~10,000 encrypted rows and held its sources ~2 hours.

**A Windows server** is read over its share (`offload_source_share`, `_username`, `_password_ref` -
an administrative share such as `\\host\D$\SQLBK_DBOPS` serves when its login may use it), or,
since 2026-11-11, **over the SSH it already answers** (Windows' OpenSSH): hashed in PowerShell,
copied over SFTP (a drive path served as `/D:/...`, `common.filecopy.sftp_path`), deleted by
`delete-verified-file` there. Such an entry states `offload_transfer: sftp` - over SSH Windows
answers in PowerShell, where `cat` is Get-Content, text and not the file's bytes - and is refused
otherwise. A server whose `D$` refuses its local account is read this way.

**Only from a moment** (`offload_files_since`, required, `""` written): a UTC moment
`YYYY-MM-DDTHH:MM:SSZ` before which no file of the entry is copied - set to the start of the FULL
that begins the new flow (the operator, 2026-11-11: *only from the new FULL; the old backups keep
the old behaviour and fade out*). Older files stay their server's own: never copied, never released,
removed by the script's retention as before.

**How the bytes travel** (`offload_transfer`, required, `cat` written): `cat` - a plain cat channel
with a 64 MB window, the source read by a process of its own and read ahead - or `sftp`, for a
login that allows SFTP and no command. One file at a time. Measured on the store's 6 GB FULL: copy
24.6 MB/s, the encrypted copy's proof 52 MB/s. A backup inside a container's Docker volume is
listed, hashed, copied and deleted from inside the container (the volume is root-only on the host).

**The repository check** (`offload_repository_check`, required, `true` written; the operator
2026-11-10: *a stray file in /mnt/nas/<server_id> - one not in the backup tables - fails the
backup/restore run, reported to the group set for backup/restore*). Last in every pass that runs,
`check_repository` lists `<offload_folder>/<server_id>/` (`common.cli list-files`: kind and bytes,
**no hash** - the folder is read every pass) against what the catalog proved there
(`lib.repository_check`): every proven copy at its bytes (`repository_proofs`, a base backup's
members included), an encrypted copy as its `.age` - and its plain file no longer once the
encryption recorded the delete. A **stray** file (left by hand, a copy's leftover partial, an expired
copy whose delete did not happen), a proven copy **missing** or of **other bytes**, or a **link** fails
the run; its error event reaches the entry's `notify` - the backup/restore group, not a critical. A
listing truncated is not a check and fails too. Each entry of a server checks the same folder, so
two entries of one server each say it. It runs when the pass has something to do - every backup
gives it some. **It never judges a folder another entry of the server is writing into**: an offload of
the server running when the check starts skips it (2026-11-11), and when the listing found anything,
the run table is asked again - an offload of the server running then, or started since the check
began, skips it too, its findings kept as `found` (1.3.0, 1.438: on 2026-11-26 a DIFF pass listed
~7000 files while its server's LOG offload started and sealed four `.age` files there). The next
pass checks it.

**A sealed instance bundle the configuration puts there is not a stray** (0.40.0, 1.384; the operator,
2026-11-16: *anywhere, and the check knows it*): `instance_bundle.json` and `instance_bundle.tar.age` at
the `server_metadata.repository_path` of any backup entry of the server with its metadata on
(`offload.instance_bundle_paths`) are neither stray nor required; anything else beside them still
is, and a link at their names is still a finding. A configuration that does not load allows none.
The 1.376 drill put a bundle in `/mnt/nas/<server_id>/_instance` before this, and the server's next
LOG offload failed on the two files.

**An offload is claimed on every node** (0.40.0, 1.383): its run row is the claim of
`offload_job.<backup_id>` across the master and the worker - `host_name` written `""`, the host that
runs it in the claim's metadata - where a backup job and a restore claim on their own host. On
2026-11-16 a FULL run by hand on the master and the worker's pass both offloaded that backup (each
claim on its host); the repository was not harmed, the chat read steps 4-10 twice.

**A pass of its own.** The scheduled `workflow` runs the backups, then the restores, then
`run_offloads` (`--skip-offload` leaves it for the next pass; `backup_restore.cli offload
[--backup-id] [--dry-run] [--limit N]` runs it alone). It is not a step inside the backup run. A
500 GB FULL takes hours to cross the network: inside the run it would hold the backup job's claim,
and so the next LOG backup, for all of them. And a repository that is down would turn every backup
red. An entry with nothing to copy, release or expire writes nothing at all, so a pass every second
costs a few catalog reads per entry.

**One run per entry at a time.** Each entry has its own claim, `backup_restore.offload_job.<backup_id>`
in `job_runs`, and a run that dies is reaped like a backup's, after `offload_run_timeout_seconds`. Each run is also an **`offload` run in the catalog** (`restore_runs.action`,
with its `restore_run_files` and `copy_attempts`). That run is never a restore, never a drill, and
never marks a file as used.

**What it copies.** Every catalogued file of the entry still on its server with verdict `ok` and no
verified copy yet. That includes files written before the offload was turned on, because a
repository holding tonight's LOGs without the FULL under them restores nothing. The oldest go first,
a full before what depends on it, at most `offload_files_per_pass` per pass. A backup written while
the entry offloads is recorded `offload_state = pending`. A `failed` copy is tried again only after
`offload_retry_interval_seconds` - filtered in the query, so failures waiting out their pause never
fill the batch.

**Where a copy goes.** `<offload_folder>/<server_id>/<path under backup_dir>`, put under
`<db_name>/` when that path does not start with it (`offload.repository_path`, *Where a copy goes*
above) - the server's own layout below the database, so a restore from the repository reads what it would read on the server. A file outside
the backup folder goes under `<db_name>/<file_type>/`.

**How it is proven - the copy gate, as a restore's copy is:**
1. The source is hashed on its own server (a Windows server through WinRM, at its own path) and held
   to the checksum its backup recorded. A changed backup is never copied.
2. The copy travels by `common.cli copy-files`: over SSH the way `offload_transfer` states (`cat` or
   `sftp`, above), or from the `offload_source_share` of a Windows server that states one. Each line carries the file's name, size and sha256 as
   just measured on the source, and the copier lands it only when the bytes it streamed match
   (0.37.0). `offload_copy_overwrite` (required, written `false`) is passed as `overwrite`: with
   `false` a file already at its name on the repository is left as it is, and step 3 then proves it
   the backup or fails the row with the reason - nothing on the repository is replaced.
3. It is hashed on the repository and held to the source's checksum **and size** (1.245).
4. A copy that is not equal is copied again, up to `offload_copy_max_retry` times, after
   `offload_copy_retry_interval_seconds`.

A base backup is catalogued file by file since 0.40.0 (1.386, below), and each of its files is copied
as any other file, held to the checksum its backup recorded. One catalogued before as its directory is
copied file by file: its `backup_manifest` is held to the checksum the backup recorded; the other files
are compared against the source as it is now.

**`verified`** (1.247) means all of that held. The row then names the copy - `offload_server_id`,
`offload_path`, the `offload_run_id` that proved it, `offload_verified_at` - and a
`backup_file_checks` row (`checked_by offload`, `location repository`) keeps the repository's hash.
A repository check never rewrites the source's own latest-check columns. A copy that cannot be proven
is `failed`, with `offload_error`, and its source is untouched. A file gone from its server before
its copy is marked `missing` and is not tried again.

**A file the release deletes is never the age window's as well** (0.39.0, 1.373). The operator,
2026-11-14 (translated): *a backup that follows the repository is not cleaned the old way any more -
unless it does not go to the repository, and then by a cleanup retention stated at the source*; and
*keep the windows per file type, because some backups are not copied to the repository*. Until then
an entry with `offload_delete_source` kept its script's own age window too (14 days here), and that
window asked nothing of the repository: an offload stuck longer than it, and the script deleted a file
no copy had reached. `lib.offload.source_age_cut_before`, applied where the script's request is built
(`spec_builder`):

- releasing at the source, on SQL Server, with `offload_files_since`: the script is handed
  `RETENTION_ONLY_BEFORE` (epoch seconds, UTC) - that moment - and its age window, per type as
  `cleanup_retention` states it, cuts only the files written before it (both scripts: `find !
  -newermt @...`, `LastWriteTimeUtc -lt ...`; the run's line says so). Every later file goes only by
  the release, after its copy is proven;
- releasing with no `offload_files_since`, or on an engine whose script cannot bound its cut
  (PostgreSQL cuts whole chains): `cleanup_retention` states `keep` for every type, or the job is
  refused by name before anything is shipped;
- not releasing (no repository, or a copy that leaves the source as it is): the entry's own windows,
  per type, are the only deleter - as before.

On this estate (2026-11-14): the 15 SQL Server entries that release are handed their
`offload_files_since` (2026-11-11 04:16Z / 2026-11-12 04:30Z) - their 14 days now cut only the files
from before the repository; the PostgreSQL store's two entries state `keep`.

**The source is released only on proof** (1.246, with `offload_delete_source`):
- the repository copy is hashed **again** right before the delete; a copy that changed or vanished
  since it was proven turns `failed`, and its source is kept and copied again;
- the **newest chain of each database stays on the server** - everything from the START of its
  newest full's run, so a LOG or WAL written while that full ran stays with it - and the server can
  still restore its latest point by itself, and an incremental keeps its base (plan D8's proposed
  answer). **The newest chain is the database's on its server, across its entries** (2026-11-11): a
  WAL or LOG stream is an entry of its own beside the one that takes the fulls, and read per entry it
  had no full, so none of it was ever released. A database with no full on the server releases
  nothing. The rule is in the catalog's query (`files_to_release`), so a file that may never be
  released is never offered, and a pass with nothing to release writes nothing;
- **a base backup recorded file by file (1.386)** goes as every other file, each by its own row, and its
  folder (`base/<stamp>_<level>/`) once none of its files is left (`delete-empty-folder`). With
  `offload_source_keeps_newest_chain` false, the newest base's `backup_manifest` stays - the next
  incremental chains onto it - and is never offered (`files_to_release`, `newest_base_manifest`);
- **a base backup directory (catalogued before 1.386) goes file by file, its folder only once empty** (2026-11-11, the
  operator: *delete at the server_id once verified on the repository; one file per delete, a folder
  only when empty*): each of its files by the path, bytes and sha256 its offload measured on the
  server (`offload_members`), in one `delete-verified-files`, then `delete-empty-folder`. A file of
  other bytes stops the list and keeps the folder; a file left in the folder keeps the folder and the
  row. Its repository copy is proven again first - each member, or each `.age` file when encrypted;
- **`offload_source_keeps_newest_chain`** (required, written `true` - the newest chain stays, as
  above). `false` (the operator, 2026-11-11: *a running server never restores - no backup needs to
  stay on the server_id*): every file goes once its repository copy is verified (and encrypted, when
  the entry encrypts) - the newest chain and its WAL / LOG too - except the newest base backup's
  `backup_manifest`, which the next incremental chains onto. That base is marked `MANIFEST_KEPT`
  and offered again only once a newer base is there; then its manifest goes, then its empty folder.
  The server then holds no restorable backup: every restore reads the repository;
- **an entry that releases states `cleanup_retention: {"default": "keep"}`**, so its scripts never
  delete: the PostgreSQL sweep removed whole chains with `rm -rf` and the WAL script cut the archive
  itself. dbabrain alone deletes at the source, by the rules above. **An entry that also states
  `offload_files_since` may keep a window instead**: the files written before that moment are never
  copied to the repository and never released, so the script's own retention is what removes them
  (a SQL Server entry's 14 days, say) - and it is then also what would remove a file the offload
  has not reached within that window, so the window must be longer than any time the repository
  can be out of reach;
- the delete is `common.cli delete-verified-file`, **one file per command** (0.37.0): it states the
  file's name, path, size and sha256 as its backup recorded them, fenced (`must_be_under`) to the
  entry's backup folder as the host names it, and the host deletes it only when all of them are still
  true there (a file changed since its backup is refused and kept). A row without a recorded sha256
  or size is never sent. The row turns `pruned` with `source_deleted_at`.

The store holds three rules itself. A `verified` copy must name its place, run and time. An
`expired` copy must have been verified and say when it expired. And `source_deleted_at` is accepted
**only for a copy that was verified** (`verified`, or later `expired`). They are enforced on every
backend by the store class, and on PostgreSQL also as constraints.

### The repository's retention (`offload_retention`)

The operator, 2026-10-31: *each file type's retention in the repository comes from config*;
2026-11-11: *one array - the file type and how long it is kept*, in seconds like the rest of
dbabrain:

```json
"offload_retention": {"FULL": 4320000, "LOG": 8640000, "default": "keep"}
```

A key is a file type the entry's engine writes - `FULL`, `DIFF`, `LOG` (SQL Server); `FULL_BASE`,
`INCR_BASE`, `WAL` (PostgreSQL); `RMAN_L0`, `RMAN_L1`, `ARCHIVELOG` (Oracle) - or `default`; a value
is whole seconds above 0 or `"keep"`. A type not named takes `default`; with no `default` it is kept
for good, so `{}` (the value written) deletes nothing. Refused by name (`lib.offload.
parse_repository_retention`): a type the engine never writes (a typo would keep that type for good
in silence), `CERT` (never on the repository), `MANIFEST` / `CONTROLFILE` / `SPFILE` (they go with
the full of their run, by its window), `0` (in `cleanup_retention` it means *the chain rule alone*;
on the repository that leaves only the newest chain - say the seconds), and an incremental that
needs its whole chain (`INCR_BASE`, `RMAN_L1`) kept other than its base. The three level fields it
replaced (`offload_retention_full` / `_diff` / `_log`) are refused with *run upgrade-config*, which
writes the same windows per type and drops them.

Every pass asks `expiry_plan` which verified copies have outlived it - only when some type has a
window - and `prune_repository` deletes them. Before it reads the server's copies, the pass asks the catalog
one question, `has_expirable_copy`: a copy past its OWN type's window and older than its database's newest chain
on the repository (rules 1, 2 and 4 below; a certificate never). Until 2.2 it asked "older than the shortest
window", which the newest chain's full always was - every pass, about one a second, read the store server's
17,554 copies and planned nothing (ORD 559). A yes still plans as before: a copy that holds up one that stays
is kept by the plan, not by the question. The late encryption takes its difference in the store the same way
(`repository_copies_to_encrypt`): it read every copy and every encrypted row of the entry. Per database:
1. **A copy goes by its own type's age** - `retention_of(file_type)` seconds after its backup
   ended; a type kept for good never goes.
2. **Never the newest chain** - nothing from the start of the newest full's run on, so the
   repository can always restore its latest point, whatever the numbers say.
3. **A full is the floor of its chain** - it expires only when every DIFF and LOG that depends on it
   (after it, before the next full) expires too; otherwise it is kept, and the run says why. For
   PostgreSQL and Oracle; SQL Server reads it by LSN (rule 6).
4. **A certificate never expires there** - every encrypted backup made with it needs it.
5. **An incremental that needs every link back to its base goes with its chain** (0.39.0, 1.373) -
   PostgreSQL's `INCR_BASE` and Oracle's `RMAN_L1` (`cleanup_retention.CHAIN_MEMBERS`) expire
   together, once the newest of them in that chain is past its window. By rule 1 alone the oldest
   link went first, and for as many days as the chain was long the incrementals after it - inside
   their window, still listed - restored nothing; found reading the estate's retention on
   2026-11-13, before any copy was old enough for it to happen. A SQL Server DIFF is cumulative and
   needs only its full: it still goes by its own age. The run says which links it is holding.
6. **SQL Server: what depends on what is read by LSN** (2.2.0, 1.597; the operator, 2026-12-14:
   *SQL Server by LSN too*), from the catalog's `chain_*` columns, not by which full came before a
   copy in time. A full never breaks the log chain: a DIFF restores onto the one full its
   differential base LSN names, and a LOG rolls forward from whichever base its range holds. Of what
   rules 1 and 2 would expire, a copy stays while a copy that stays needs it - the full a staying DIFF
   names; the logs and the base a staying LOG rolls forward from (walked back log by log to the first
   base a log holds - a staying one ends the walk, else the newest there stays); every stripe of a
   staying backup; and, while the newest base (the newest last LSN) stays, the logs that show nothing
   was written where its chain ends - each ending at its last LSN, or at the end of the logs after it -
   with the logs walked to them (2.3): never applied, they are how far the restore page and the planner
   read that base as restorable, and without them its reach falls back to the base's own time. An
   older base's such logs go once a newer base is listed (`lib.chain_coordinates.still_needed`; the
   same rule in `prune-backups`). A copy whose LSNs the catalog does not hold
   is kept and said, never expired on a guess (every SQL Server copy on the repository had them on
   2026-12-14). The run names each copy it holds and why.

So `FULL: 50 days, LOG: 100 days` keeps a full until the logs after it go - about 100 days - and the
run says why.

**The delete is one verified file per item** (0.37.0): one `delete-verified-files` per copy, fenced
to `<offload_folder>/<server_id>`, each file with its path, name, bytes and sha256 - the repository
deletes it only while it is still the file proven. A plain copy is held to its backup's facts; a
base backup directory to the proofs its offload recorded for each of its files, and its emptied
folder goes after (`delete-empty-folder` - a stray left in it keeps the folder, and the repository
check names it); an **encrypted** copy to its `.age` files' facts as measured when each was made. A
copy encrypted only in part is kept until the encryption finishes. One copy refused - other bytes,
a fact not recorded - is its own; the others go on. The row turns `expired` with
`offload_expired_at`: it proves nothing any more, is never copied again, a restore from the
repository no longer uses it, and the repository check no longer expects its files. The server's
own copy is not the repository's to touch.

**How full the repository is, and whether it will still fit** (2.1, 1.564) is read from these same rows: the
backup and restore pages lead with one line per repository - its size as its host's `OS_DISK_USAGE` read it, and a
forecast where each entry's file type settles at its rate times its `offload_retention` (an `expired` copy counted
as what went out, never as room used). `docs/06_reports_app.md`, *Backup repositories*.

**Refused by name, not half-done** (the run fails and says why):
- `offload_scan: clamav` - the scanner is 1.242 / V-3, so no copy can be called scanned;
- a repository that is the backup's own server, or that is not an SSH (Linux) host;
- a Windows source reached neither over its share (`offload_source_share`) nor over SSH, and one
  read over SSH without `offload_transfer: sftp` (`offload.open_hosts`).

### Restoring from the repository (`restore_from: repository`)

For the script-driven PostgreSQL, SQL Server and (0.40.0) Oracle restores onto another server
(`lib.restore.kind.REPOSITORY_ENGINES`):
- **The folder is found from the catalog.** The repository keeps the server's layout, so a verified
  copy's path and its file's path on the server end the same way. `repository_source` translates the
  entry's `source_backup_host_dir` through that common ending. No entry is looked up. A server whose
  copies went to two repositories, or that has none under that folder, is refused by name.
- **The repository host is the copy's source**: `prepare-staging` reads the chain there, and
  `copy-files` carries from there to the target's staging, through the copy gate.
- **Every file is held to what its offload proved.** `repository_proofs` takes the offload runs' own
  file rows - each repository path, the checksum and size it was proven at - so a member of a base
  backup has its proof too. Only copies still `verified` count; an expired one proves nothing.
- **Anything else on the repository is refused**: the entry's `integrity.uncatalogued` is `refuse`
  for this run, whatever it states for its server. A file that changed since its offload is
  `source_mismatch`. Nothing is restored from an unproven copy.
- `prepare-staging` never selects a `<name>.dbabrain_partial` - a copy that died half way is not a
  backup, on a repository or anywhere.
- The run's file rows name the repository as their source server. The backup files they came from
  are marked as used, as from the server.

**Refused by name:** MySQL, and an in-place entry (it copies nothing, so it would read the server's own
folder).

#### Oracle: the chain its RMAN named at backup time (0.40.0, 1.380)

An RMAN folder is flat and its names are RMAN's, so Oracle's chain cannot be read from the names on
the repository; from the server the copy asks the source's RMAN (`oracle_chain_include`). The operator,
2026-11-16: the chain is **recorded at backup time**, a **point in time** is built too, and a backup
whose chain could not be asked **stands** while a restore that finds no recorded chain **refuses**.

- **`record_chain`** (required on every Oracle backup entry, `true` / `false`): after each run of the
  entry, `workflow._record_rman_chain` asks the source the same question a copy from the server asks
  (`prepare-staging`, plan only, with the Oracle `chain`) and keeps the piece names on the run -
  `backup_runs.rman_chain_json`, catalog **schema 10**. Step 3 says `✅ RMAN chain recorded: N
  piece(s)`, or `⚠ RMAN chain not recorded - why` at warning level; the backup itself stands either way.
  The row has one form since 2.2 (1.633), the declared `output_rman_chain_record`: `pieces` (empty when
  the source could not be asked), `error` (null when it was), `clock_offset_minutes`, `recorded_at`; the
  step's own answer is `output_rman_chain_asked` (`piece_count`, which it called `pieces` before). A
  restore from the repository reads the rows recorded before it as well.
  `upgrade-config` writes `true` where the entry offloads (`offload_enabled`), `false` elsewhere.
  **An Oracle installed on its host itself** (no `container_name`, 2.2, 1.608) is asked there: the
  `chain` carries the instance's `oracle_home` and the entry's `oracle_sid`, and RMAN / sqlplus run under
  the SSH user's login shell with that home's `bin` first on `PATH` - as the backup scripts export them.
  rac01's first level 0 sent `ChainUnknownError: the Oracle source names no container` to the errors
  group: the question knew only `docker exec`. With neither a container nor a home it is still refused.
- **Which pieces** (`lib.restore.oracle_chain.choose`): for a moment M (the newest: the newest run's
  end) - E, the first run that ended at or after M; L, the newest level 0 that ended at or before M;
  B, the newest run from L to E whose recorded chain holds L's pieces. The copy takes B's recorded
  chain and every file of the runs after B up to E; RMAN's `UNTIL TIME` decides what of them a moment
  needs. A run whose question failed is still reached through an earlier run's record.
- **Refused before anything is copied**, by name: no finished run, no level 0 before M, no run past M
  yet (its logs are not backed up), no chain recorded from L on, and any recorded piece the
  repository does not hold (a `.age` answers its plain name). Never the whole folder instead
  (review 0.25.0, G2.9).
- **The folder is the chain's** (0.41.0, 1.402): the repository keeps a copy under
  `<server_id>/<database>/`, and an Oracle backup named its database `database` until its SID was
  stated (0.40.0, 1.387) - by the SID since. An entry offloaded across that change has copies in two
  folders, and reading every copy of the entry refused each restore (*in 2 places*). Only the copies of
  the chosen pieces decide the folder (`offload.repository_source(..., names=)`); a chain begun before
  the change and continued after it is the one still refused, by name: take a level 0 and restore from it.
- The restore's dry run says which (`transfer_plan.chain_said`) and names a missing piece among what
  it `would_refuse`.
- Held by `tests/backup_restore/test_an_oracle_restore_from_the_repository_copies_the_chain_recorded_at_backup.py`.
- **Each redo thread's state is read after the run** (2.6.0.4): right after an Oracle run's chain coordinates the
  source is asked `V$THREAD` (`chain_coordinates.redo_threads_after_run`, `lib.chain_coordinates.THREAD_STATES_SQL`,
  read only, the inventory's login) and the answer kept on the run (`backup_runs.redo_threads_json`,
  `BackupCatalogStore.record_redo_threads`) - or why it could not be asked; never able to change the run's verdict.
  A thread it states `CLOSED`, whose logs the catalog reaches to its last sequence, holds back no moment up to then
  in the planner, the calendar and the RPO (`closed_until`): with a RAC node off, a restore to any later moment was
  refused. Never guessed from silence - an open thread that is late, or one no run read, holds the chain back.
- **Each piece's SCNs come with the receipt** (2.2.0, 1.592): since 2.2 the chain is read by SCN from the catalog (`lib.restore.position_chain.choose_oracle` - a level 0 / 1 by the smallest checkpoint of its datafile pieces). `oracle_rman_database.sh` and `oracle_rman_archivelog.sh` read every piece of the run from `V$BACKUP_PIECE`, `V$BACKUP_DATAFILE` and `V$BACKUP_REDOLOG` as `/ as sysdba` - in a CDB the root, which sees every container - and write them on its receipt line as `chain` (`output_receipt_chain`, each of `lib.chain_coordinates.COLUMNS` digits as text or null; six comma-separated numbers on a `FILE` line until 1.620). Asked afterwards over the inventory's service, a PDB's, the datafile view held that PDB's files only: the lab's level 0 of 2026-12-14 had a checkpoint on one piece of three, CDB$ROOT's and PDB$SEED's none. A controlfile or SPFILE piece carries none. On the host the exports come before the piped script (`export ...; printf ... | rman`), and each RMAN / sqlplus query is bounded (`ORACLE_QUERY_TIMEOUT_SECONDS`, 600 s silent): 2.89.83 piped the script into `export`, rman waited on an empty stdin and held rac01's first run until it was stopped by hand (2.2, 1.611); a query past the bound leaves the chain unknown and the run goes on. **A read-only datafile gives no checkpoint** (2.2, 1.610): PDB$SEED (`con_id` 2) and a READ ONLY tablespace keep the checkpoint of the moment they went read only, and recovery applies no redo to them - taken as the smallest, rac01's seed (SCN 2084622, beside 4406371) put the level 0's roll-forward point where no archived log is, and the restore page said *no archivelog chain*. The receipt and `catalog-chain-coordinates` read a set's SCNs from its read-write datafiles only; a set of read-only files only is restored with its level, its piece carrying no checkpoint. **A RAC database** (2.2, 1.608): RMAN wrote each archivelog set with both instances' logs, and a set of two redo threads has no one range - every rac01 log was unplaced. Each archived log is now its own set (`FILESPERSET 1`), its thread in `chain_base`, and the chain is walked per thread (`lib.chain_coordinates.walk`): every thread from the checkpoint, **each next log by its thread's sequence** (2.6.0.4: the receipt's `chain_sequence_first` / `chain_sequence_last`, read from `V$BACKUP_REDOLOG`'s `sequence#` - an SCN may jump between two logs of a thread, and the RAC source's eleven such jumps of 2026-12-19 refused *now*; a set with no sequence is never joined by SCN), a hole in any one refuses the restore naming the thread, and the newest moment is the earliest any thread reaches. Older pieces are not filled again (the operator, 2026-12-14: *no backfill - new backups must have it all*). The run's pieces are read in a window measured when the query runs, after VALIDATE (2.2, 1.613): measured before it, a VALIDATE of 3.5 minutes on rac01's level 0 of 2026-12-15 slid the window past the first piece, done 2 minutes in, and its PDB set was catalogued with no checkpoint. Held by `tests/backup_restore/test_an_oracle_backup_records_every_pieces_scn_where_rman_ran.py`.

#### A PostgreSQL base backup is catalogued file by file (0.40.0, 1.386)

The operator, 2026-11-16: *the catalog records every file*, and *the design as 3NF - no two fields holding
the same value*. A base backup was ONE row for its directory, the sha256 of its manifest standing for
every file in it: a restore read from the server found `base.tar.zst` in no row, and an entry with
`integrity.uncatalogued: refuse` could never restore PostgreSQL from its server (the 1.385 drill).

- **One row per file of the backup's run** - `base.tar.zst`, `pg_wal.tar`, each tablespace's
  `<oid>.tar.zst` (in the plain format of a PostgreSQL before 15, every file of the data directory),
  and `backup_manifest` - each with its own size and sha256, all of the backup's level (`FULL_BASE` /
  `INCR_BASE`: the manifest is a file of its backup, and retention and the chain hold it with the rest).
  The backup itself is the run (`backup_runs`); no row stands for the directory.
- **A name is still one file on its server** (`integrity.catalog_name`): a base backup's file is named
  from its directory on - `20261116T093216Z_FULL/base.tar.zst` - and every lookup by name (the copy
  gate, a restore's chain record, the release, prune, the backfill) asks by that name. The release
  hands `delete-verified-file` the path's own last part, holding the catalog's name to the path first.
- **The WAL job records the backup-history file** (`<segment>.<offset>.backup`) beside the segments: a
  restore copies it.
- A file's size is held to the same part of earlier backups (`earlier_sizes`): a manifest beside
  manifests, a `base.tar.zst` beside `base.tar.zst`.
- **The shape before stays readable** (`integrity.is_base_directory`): a row named as a base directory
  (`<stamp>_<level>`) is copied, released, expired and scrubbed as before, by its offload's member
  proofs and its manifest, until its retention removes it. The backfill leaves such a backup in that
  shape - one backup, one shape.
- Held by `tests/backup_restore/test_a_base_backup_is_catalogued_file_by_file.py`.

#### The SID an Oracle entry backs up: `oracle_sid` (0.40.0, 1.387)

The operator, 2026-11-16: *Oracle must have its SID; missing is wrong*. Every Oracle backup entry states
`oracle_sid` once (an entry backs up one instance, so it is the entry's, not each job's); the loader hands
it to each job's script as `ORACLE_SID`, and a job whose own `env.ORACLE_SID` names another is refused.
`upgrade-config` writes nothing for it - an entry without one is refused inside its run, naming the field.
Both RMAN scripts refuse to run without it, and hold it to the instance that answers (`v$instance` through
the login RMAN uses) before a piece is written - an instance that answers an error instead (down, not open) is
said as that, with Oracle's first `ORA-` / `SP2-` line, never as a wrong SID (2.2, 1.651); the receipt names each piece's database by it, where it
used to say `database`. Before 0.40.0 no entry stated one, and a run backed up whatever the container's
profile exported.

#### How an Oracle entry backs up: `oracle_backup_method` (2.88.28)

The operator, 2026-12-07, after the first 8i exports were catalogued as `FULL`: *the config tells an RMAN
backup from an export, dbabrain reads it and runs the right one, and the result file is another type -
not FULL, DIFF or LOG*. Every Oracle backup entry states `oracle_backup_method`:

| Method | What runs | Its files' types (catalog and retention) |
| --- | --- | --- |
| `rman` | `oracle_rman_database.sh` / `oracle_rman_archivelog.sh` | `RMAN_L0`, `RMAN_L1`, `ARCHIVELOG`, `CONTROLFILE`, `SPFILE` |
| `exp` | `oracle_exp_windows.cmd` (8i on, read back by `imp`) | `EXP_DUMP` |
| `expdp` | a Data Pump export (10g on, read by `impdp`) - no script ships yet | `EXPDP_DUMP` |

The loader hands it to each job's script as `ORACLE_BACKUP_METHOD` (a job whose own `env` names another
is refused), and **each script refuses a method it does not carry out**: an entry that says `exp` is never
backed up by RMAN because a job named the wrong script. `record_chain` `true` needs `rman` - an export has
no RMAN chain. `cleanup_retention` and `offload_retention` in the per-type form name the method's types
only (`EXP_DUMP` on an `exp` entry, never `RMAN_L0`). An export's dump is a whole backup, level `full`
(`lib.integrity.LEVEL_OF_FILE_TYPE`): it restores alone. `upgrade-config` writes `rman` on an entry that
leaves it out - every Oracle entry before the field ran RMAN. The catalog's `file_type` CHECKs took the two
dump types in catalog version 13. Held by
`tests/tree/test_an_oracle_entry_states_rman_or_export_and_its_files_carry_that_type.py`.

#### How an Oracle entry restores: `oracle_restore_method` (2.1, G-26)

The operator, 2026-12-09: *restore Oracle from the dump files*. An export's dump has no RMAN piece and no
controlfile - nothing a `DUPLICATE` reads - so every Oracle restore entry states how it restores, and
`upgrade-config` writes `rman` on one that leaves it out (every Oracle entry before the field ran RMAN):

| Method | What the restore copies | What runs on the target |
| --- | --- | --- |
| `rman` | the chain RMAN named at backup time (above) | `DUPLICATE ... BACKUP LOCATION`, then the open check |
| `imp` | the newest `EXP_DUMP` the catalog holds - with a point in time, the newest that had ended by then - decrypted from the repository | `restore-full` `mode: import`: `imp` of the named schemas into a pluggable database, every table counted after |

An `imp` entry states `restore_from: repository` (the dump is released at its source once its encrypted copy
is proven - rules R57) and in its `env`: `IMP_PDB` (the PDB imported into), `IMP_SCHEMAS` (the dump's owners -
`fromuser`; never `full=y`, which would recreate the source's tablespaces, users and roles in a database that
is not its copy), `NLS_LANG` (the character set the dump was exported in - the backup job's - or `imp`
converts from the wrong one); optionally `IMP_INTO` (the target schema for each), `IMP_PARAMS` (further
`key=value` options; `userid`, `file`, `log`, `fromuser`, `touser`, `full`, `show` are the step's and
refused). An entry missing any of those is refused when it loads. **Since 1.518 it also states**
`IMP_DEFAULT_TABLESPACE` (each created schema's default tablespace), `IMP_LENGTH_SEMANTICS` (`BYTE` or `CHAR`)
and `IMP_TIMEOUT_SECONDS` (how long `imp` may run) - `USERS`, `BYTE` and two hours were the step's own when
its request said nothing. Left out, the entry's runs are refused by name (`lib.restore.stated`);
`upgrade-config` writes those three values; the step refuses a request without them.

What the step does (`common/restorestep/oracle_import.py`):

1. **Check** the PDB is open READ WRITE, that its temp files open (`dba_temp_files` read - one that fails
   Oracle's verification, ORA-01187, is refused here, before the dump is copied), and whether each target
   schema exists - one that does is refused unless `overwrite_existing` is true, which drops it first. A
   schema that is there but holds no object (a run that stopped after making it) is taken as it is - nothing
   in it to keep or to drop.
2. **Prepare** each schema `NO AUTHENTICATION` (an owner nobody logs in as), quota on its tablespace.
3. **Import.** `imp` connects `/ as sysdba` with `ORACLE_PDB_SID` naming the PDB - the `DBMS_SET_PDB`
   logon trigger moves the session there - so no password is made or handed on (rules R56). Its verdict
   is its own words: `Import terminated unsuccessfully` fails; any `IMP-00019` (a row rejected - most often
   ORA-12899, a value grown past its column when WE8ISO8859P1 is converted to AL32UTF8) fails, because rows of
   the backup did not arrive; `with warnings` is done, each code counted in the answer. A failure says every
   error code with its count, and keeps imp's whole log inside the target at `/tmp/dbabrain_import.log` (the
   next import writes over it); a done import removes it.
   **`IMP_LENGTH_SEMANTICS: CHAR`** (2.88.75): a dump from before Oracle 9i states no BYTE or CHAR in its
   `CREATE TABLE`, and imp makes every column BYTE-length whatever `NLS_LENGTH_SEMANTICS` says (tried on the
   lab with the variable set: the columns still `B`). Into AL32UTF8 a Vietnamese value of 30 characters is more
   than 30 bytes, ORA-12899. With CHAR the import runs twice: the objects without rows or constraints
   (`rows=n constraints=n indexes=n`, replacing the entry's own value of those keys - imp refuses a key
   given twice, IMP-00022); every `VARCHAR2` / `CHAR`
   column of the schemas' tables made `(n CHAR)` and each enabled trigger disabled, named; the rows with
   `ignore=y` and the constraints after them; the named triggers enabled again whatever happened. Nothing is
   deleted between the passes. The answer says how many columns were changed and triggers held.
4. **Verify.** `COUNT(*)` of every table imp reported, against its rows (partitions summed); one that
   differs fails. The schemas are compiled (`UTL_RECOMP`) before INVALID is counted - imp leaves views
   and triggers uncompiled. Each schema must have been created by this run (`dba_users.created`), or a leftover
   could pass for it. Objects and INVALID objects are counted and said.

The dump is copied into the container when no volume serves it, and that copy is removed when the step
ends, whatever its outcome; the host's staging is cleared by the workflow's step 10. Steps 6 and 7 are
said as not applying (an export is one whole dump, one point in time), step 8 as done by the import's own
count. Read on the restore lab before it was built (2026-12-09): `imp` 23.26.3 is there
(`/opt/oracle/product/26ai/dbhomeFree/bin/imp`), `DBMS_SET_PDB` is enabled, FREEPDB1 is open READ WRITE in
AL32UTF8.

**The first live drill, 2026-12-09** (the 8i host's import entry onto the restore lab, run from the master):
the newest export of LBR (3.5 GiB, 2026-12-07) chosen, decrypted from the repository, staged and imported
- schema LTR, `indexes=n` (the operator: *without the indexes is enough*; a primary or unique key still
builds its own). It failed on the target, not on the dump: FREEPDB1's `temp01.dbf`, left by an earlier
DUPLICATE, fails Oracle's verification (ORA-01187), so 72 rows were rejected; 173 tables and their code
arrived. The temp-file check in step 1, the kept log and the dry run's import steps came from it. The rerun,
on a clean PDB, read the kept log: the 72 rows were ORA-12899 all along - 4 columns of 2 tables
(`SUPPLIERCUSTORMER.ADDRESS1` 49, `.NAME` 14, `.ADDRESS2` 3, `PP_STYLE_COMBO.COMBO_DESC` 6), Vietnamese text
one byte past its BYTE column - so the 8i entry states `IMP_LENGTH_SEMANTICS: CHAR`. **Done on the fourth
run** (restore run 16627, 2.88.76): two passes, 173 tables with every row imp reported counted back, all
914 character columns CHAR-length (`SUPPLIERCUSTORMER` 644 rows, an `ADDRESS1` of 50 characters in 91
bytes), 87 primary and 87 foreign keys enabled, no other index, 11 triggers back on; compiled, 2 objects
INVALID, both in the source (`TESTVIEW` names a missing table, `PP_PROCESS_DATE` a missing column); the
plain dump deleted on the target by its hash. Held by
`tests/tree/test_an_oracle_export_dump_is_restored_with_imp.py`.

#### A point in time in the source's clock (0.40.0, 1.385)

Oracle's `UNTIL TIME` is read against the times the source's archived logs carry; PostgreSQL's
`recovery_target_time` without an offset in the cluster's own `timezone`. The restore took the
database's clock to be UTC - from a source on +07 an Oracle restore would have stopped seven hours off
and said it was done. The operator, 2026-11-16: *build it in 0.40.0*.

- `restore_by_id.prepare` asks the source database its offset (`backup_restore.source_clock`: `run-sql`,
  read only, Oracle `SYSTIMESTAMP`, PostgreSQL `now()`, the login the inventory names). An Oracle backup
  that records its chain records the offset beside it (`clock_offset_minutes` in `rman_chain_json`), and
  stands in when the source does not answer.
- The moment is carried in UTC with its offset stated (`lib.restore.moment.utc_moment_text`,
  `YYYY-MM-DD HH:MM:SS +00:00`): one with an offset is converted; one without is in the source's clock.
  The chain is chosen by it, PostgreSQL's `recovery_target_time` honours the offset, and Oracle's `UNTIL
  TIME` is turned back into the source's clock (`_plan_oracle`).
- **Refused before a file is copied**: a moment without an offset whose source clock could not be had,
  and any Oracle point in time without the clock - each with why. Never assumed UTC.
- Held by `tests/backup_restore/test_a_point_in_time_is_read_in_the_sources_clock.py`; the suite never asks a real
  database (`conftest`'s `_no_source_database_is_asked_its_clock`, marker `real_source_clock`).

**Catalog schema 2** adds the columns above to `backup_files`, the `offload` run action, the
`repository` check location, and a proven copy's size held to its source's. **Schema 3** adds
`expired`, `offload_expired_at` and `ck_backup_files_offload_expired`, and makes `offload_state`'s
list CHECK a named one. An older catalog is brought up in place by `_migrate`:
- on PostgreSQL, everything is added; each list CHECK and each added rule is dropped and added again
  with today's text. The size rule is added `NOT VALID`, so it is held for new rows and not
  re-proven over old ones. Schema 2 was tried on the live store inside a transaction and rolled back
  (2026-10-31), then reached for real at 2.87.56's first backup;
- on SQLite, only the columns are added; no older SQLite catalog exists outside a test.

## A restore onto SQL Server running natively on Windows (0.39.0)

The operator, 2026-11-14: test restores into SQL Server installed on Windows (the lab host, SQL Server 2025
Developer, the named instance `MSSQL2025` on the static TCP port 14330), from the repository's encrypted
copies, to the newest point and to a point in time. Until then the script-driven restore
(`restore_by_id`) knew two targets - a Linux host, and a container on one - and a Windows record fell
through as `linux`: `df` and `chmod` reached cmd.exe, a staging path was refused for not starting with
`/`, and a `cat` channel was opened into a host that has none.

**How the target is chosen - from the record, never from a path.** The target's inventory record
says `platform: windows` and the entry names no `target_container`: the host block is then
`runtime: windows` (PowerShell over Windows OpenSSH, never `sudo`), and every login handed to `common`
says `"platform": "windows"`. What that shape cannot do is refused by `_host_block`, before anything
is copied, each by name (`dbabrain/lib/restore/windows.py`):

| Refused | Why |
| --- | --- |
| a PostgreSQL or Oracle entry | they lay down a data directory (`pg_combinebackup`) or run an RMAN `DUPLICATE` through bash; neither is built for Windows |
| a `target_container` | SQL Server runs natively there; a container on a Windows host is not built |
| a target reached by WinRM, restoring from the server (`restore_from: server`) | a copy from the server reads both hosts over SFTP, which WinRM does not have - from the repository it is taken (below) |
| a target reached by anything but `ssh` or `winrm` (`wmi`) | the staging is written and cleaned through Windows OpenSSH or PowerShell remoting |
| a `target_backup_dir` / `target_visible_dir` that is not a drive path | the staging is a folder on the Windows host |
| a drive path on a target whose record does not say `platform: windows` | it would be made as a folder called `C:` in the login's home |

**What the entry states.** A script-driven SQL Server entry like any other; the staging is a drive
path, with either separator - it is carried with forward slashes (`C:\x` is read as `C:/x` when the
entry loads) and handed to SQL Server with backslashes, the form it names its own files in.
`target_visible_dir` may be left out: on a native instance the folder SQL Server reads is the folder
staged.

```jsonc
{"restore_id": "ACME_SQL01_TO_WINLAB_NATIVE", "active": false, "db_type": "sqlserver",
 "server_id": "ACME-SQL01", "target_server_id": "ACME-WINLAB-MSSQL2025-14330",
 "backup_dir": "C:\\SQLBK_DBOPS", "source_backup_host_dir": "C:\\SQLBK_DBOPS",
 "target_backup_dir": "C:/dbabrain_restore/ACME_SQL01_TO_WINLAB_NATIVE",
 "script": "assets/restore/sqlserver/mssql_restore.sh",
 "env": {"MSSQL_USER": "sa", "BACKUP_CERT_NAME": "db_ops_backup_cert"},
 "env_secrets": {"MSSQL_PASSWORD": "<the target instance's sa password ref>"},
 "action": "restore", "restore_from": "repository", "overwrite_existing": true,
 "database_mappings": [{"source_database": "APP", "target_database": "APP"},
                       {"source_database": "SALESDB_STG", "target_database": "SALESDB_STG"}],
 "copy_mode": "auto", "copy_selection": "chain", "staging_marker": ".dbops-staging",
 "space_check": {"enabled": true, "factor": 2.0, "on_unknown": "refuse"}, "cleanup_retention": 86400,
 ... every other field a run decides, stated (1.366) }
```

**What the target's inventory record states** - `platform` on the instance, `cmd_access` an SSH login
(the credential's password ref resolved by the app), and the SQL port the restore connects to:

```jsonc
{"server_id": "ACME-WINLAB-MSSQL2025-14330", "db_type": "sqlserver", "platform": "windows",
 "environment": "lab", "ip": "192.0.2.140", "port": 14330, "instance_name": "MSSQL2025",
 "cmd_access": {"enabled": true, "method": "ssh", "host": "winlab.example.com", "port": 22,
                "shell": "powershell", "auth_type": "password",
                "credential_name": "remote_winlab_dba"}}
```

**What runs, step by step.** The `.age` copies are streamed from the repository through this node
and decrypted on the way (`fetch-decrypted-file`) - the target is never the repository host, so
`decrypt-on-host` does not apply:

| Step | On a Windows target |
| --- | --- |
| `prepare-staging` (`incoming`, and the dry run's read-only form) | the folder made over SFTP (`/C:/...` - the drive itself is never made), proven writable, marked; the free space asked of the drive in PowerShell (`DriveInfo.AvailableFreeSpace`: the room this login has) and held to `space_check` |
| `fetch-decrypted-file` | the plaintext written over SFTP through its partial name and put in place by `posix-rename` only when both sets of facts hold; `transfer` still says how the `.age` is read from the repository - a Windows host has no `cat` to write a channel into |
| `copy-files` (a repository copy kept plain) | the same: SFTP on the target, whatever `copy_mode` says |
| `finish-staging` | each file given its source's time over SFTP; **nothing is opened for the engine** - `opened_for_engine: false` (below) |
| `file-checksum` (a continued run's staged files) | PowerShell through .NET, as on any Windows host |
| `list-backup-files`, `restore-full` / `-diff` / `-log`, `verify-restore` | over TCP from this node to the instance's port; the staging in SQL Server's own form (`C:\dbabrain_restore\<id>`); `relocate: {}` moves every file to the instance's `InstanceDefaultDataPath` / `InstanceDefaultLogPath` |
| `restore-key` (a certificate-encrypted backup) | the vault's pair pushed (`push-file`) into `<staging>/__dbabrain_cert`, read by SQL Server by its backslash path, removed by `delete-verified-file` |
| the clean-up (1.371) and the retention sweep | `list-files` answers Windows paths (`C:\...`); they are read in the staging's stated form (`C:/dbabrain_restore/<id>/...`), so the marker is found, the catalog knows each file, and each is deleted by `delete-verified-files` with its recorded bytes and sha256 - never by pattern |

**What the operator sets up once on the Windows host** - nothing of it is done by dbabrain:

- **Windows OpenSSH Server** running (service Automatic, port 22), and the login's password in the
  secret store under the credential's ref.
- **The staging folder's ACL.** `finish-staging` changes no access on Windows: SQL Server's service
  account reads the staging through the folder's ACL, and every file written under it inherits it.
  Grant it once on the staging root, for example
  `icacls C:\dbabrain_restore /grant "NT SERVICE\MSSQL$MSSQL2025:(OI)(CI)RX"` (the virtual account of
  the named instance; a domain service account by its own name). Without it the first RESTORE fails
  with operating system error 5 (Access is denied) on the backup file.
- **The firewall**: the instance's TCP port (14330 here) open inbound from the node that runs the
  restore (the worker, or this PC); port 22 from the same.
- **The instance**: TCP/IP enabled on its static port, and a login the entry's `env.MSSQL_USER` names
  with the rights to restore - sysadmin: the restore creates the databases, and imports the backup's
  certificate when the backup is encrypted with one.

**Measured on the lab host, 2026-11-14** (a probe folder, removed after): Windows OpenSSH's SFTP takes
`C:/x`, `/C:/x` and `C:\x` alike and lists the drives under `/`; `posix-rename` replaces a file and a
plain `rename` refuses an existing name (so `overwrite: false` holds there too); `utime` sets a time;
a command reaches cmd.exe, which is why every one is sent as `powershell -EncodedCommand`. The staging
commands ran end to end against it: the dry run, `prepare-staging`, `fetch-decrypted-file`,
`file-checksum`, `finish-staging`, `list-files`, `push-file`, `delete-verified-file(s)`,
`delete-empty-folder(s)`. The RESTORE itself waits for the instance (being installed that day).

**A Windows target reached by WinRM alone (1.510, 2026-12-08).** Every Windows SQL Server of this estate
answers WinRM (5985) and not SSH - a production staging database was restored by hand for that reason (ORD 504).
The target's `cmd_access.method: winrm` is taken for a restore **from the repository**: the host block
says `access: winrm` (its password from the credential), and every login handed to `common` says
`"method": "winrm"`, `"platform": "windows"`. Then, each step over PowerShell remoting:

| Step | Over WinRM |
| --- | --- |
| `prepare-staging` (`incoming`) / its dry run | the folder listed, made, marked and probed by `remote_exec.WinrmFiles` (one PowerShell command per SFTP call the staging makes); the free space read by the same script as over SSH |
| `fetch-decrypted-file` | the plaintext streamed from the decryption over the remoting pipeline into the partial name (`WinrmSession.put_stream`), the host's own count while writing and a read-back both held to the plain facts, then `Move-Item` - nothing written on this machine or in the host's %TEMP% |
| `finish-staging` | each file given its backup's time (`LastWriteTimeUtc`) |
| `restore-key` | the vault's pair streamed to `<staging>/__dbabrain_cert` the same way (`push-file`), never through %TEMP%; removed by `delete-verified-file` |
| `file-checksum`, `delete-verified-file(s)`, `delete-empty-folder(s)`, `list-files` | PowerShell over WinRM, as for a backup on that host |
| `list-backup-files`, `restore-key`, `restore-full` / `-diff` / `-log`, `verify-restore` | as the entry's `sql_runs_as` says (below): over TCP as its SQL Server login, or on the host as its OS account |

A WinRM login is a target's only: `copy-files` and a `prepare-staging` that reads a source still need SFTP.

**Who the SQL runs as - `sql_runs_as` (1.510, 2026-12-08).** The operator: *the config must say whether a
restore's SQL runs as an OS user or a SQL Server user, and as which user.* The server of ORD 504 has no SQL Server login
with the rights to restore, only its Windows administrator. Every script-driven SQL Server restore entry states
it, and it covers every statement of the restore - the listing and `RESTORE HEADERONLY`, the certificate, each
`RESTORE`, the check of what landed, `DBCC CHECKDB`:

```jsonc
"sql_runs_as": {"login": "sql", "username": "sa", "password_ref": "MSSQL_..._SA"}
"sql_runs_as": {"login": "os",  "username": "Administrator", "credential_name": "remote_winos_..."}
```

| `login` | Runs as | Fields, all required, no other |
| --- | --- | --- |
| `sql` | the SQL Server login, over TCP from the node to the instance's port | `username`, `password_ref` - held to `env.MSSQL_USER` / `env_secrets.MSSQL_PASSWORD` where the entry states them: two different answers are refused, not reconciled |
| `os` | the target host's OS account, by Windows authentication: each statement run on the host by .NET `SqlClient` to `localhost,<port>` with Integrated Security, through a WinRM session (`common.hostsql`) | `username`, `credential_name` - the remote credential the session logs in with; its user must be `username` (a domain prefix aside), and it must state a `password_ref` |

`os` is taken only on a Windows target whose `cmd_access.method` is `winrm`: over SSH a statement - a
certificate's password in `CREATE CERTIFICATE` among them - would reach PowerShell on the host's command
line (rules R56). An `os` entry states no `env.MSSQL_USER` (G2.11 is not asked of it). `upgrade-config`
writes `{"login": "sql", ...}` from `env.MSSQL_USER` / `env_secrets.MSSQL_PASSWORD`, the login the entry
ran as; an entry that names neither is left unstated and refused in its own run - never given `sa`.
**Not run against a real host yet** - the first is a dry run of an inactive entry, then a live run onto a
scratch name at the operator's word (plan `audits/20261205_plan_restore_onto_winrm_windows.md`).

**Not built:** a PostgreSQL or Oracle target on Windows; a container on a Windows host; a Windows
target reached by WinRM restoring from the server. A copy straight from a Windows source server's own folder over SSH
(`restore_from: server`) is not tried - the repository is a Linux host.

## Onto its source instance, under new names - `restore_onto_source` (1.510)

ORD 504 (2026-12-05): a production server needed its staging database as it was at 09:25, beside the live one on the same instance
under another name - restored by hand, because every restore whose target is its source instance was refused
(`assert_target_is_not_source`: *would overwrite production*). The operator, 2026-12-08: **only when the entry
states it, with guards; and an incident restore is an entry of its own** - `restore-by-id` takes no databases or
names in its request.

```jsonc
"server_id": "ACME-192-0-2-197", "target_server_id": "ACME-192-0-2-197",
"restore_onto_source": true, "overwrite_existing": false, "allow_production_target": true,
"database_mappings": [{"source_database": "SALESDB_STG", "target_database": "SALESDB_STG_20261204_0925"}]
```

Every script-driven entry states `restore_onto_source` (`upgrade-config` writes `false`, what every entry ran
on). With `true` (`lib.restore.onto_source`), all of it before a file is copied:

| Held | Why |
| --- | --- |
| SQL Server only | it lands database by database; PostgreSQL and Oracle lay the whole instance down - production replaced |
| `overwrite_existing: false` | nothing on the source instance is ever replaced by this restore |
| every database named in `database_mappings`, no `restore_all_databases` | that lands each under its source name - the live one |
| no landing name is a name it restores from (case aside) | that name is the live database |
| no landing name is on the instance now, in any state | read from the instance by `verify-restore` (no check) before the copy; a name it does not answer for is refused (`assert_landing_names_are_free`); the restore step's own guard holds it again |

The loader takes such an entry with no `target_container` or `MSSQL_PORT` - there is one instance - and
asks it for `target_backup_dir`, as onto another machine. The files land under the instance's default folders as `<landing name>_<file>` (`relocate`, as on every
SQL Server full), so none is the live database's. The chain is copied into the entry's own staging
(`is_remote` is true for such an entry), and from the repository like any other. `allow_production_target`
still has to say `true` for a production instance. `restore_onto_source: true` on an entry whose target is
another instance is refused - it says something untrue. Without it the source instance stays refused, and the
refusal names the field.

**The request names the entry, nothing more** (G-02): `restore-by-id` reads `restore_id`, `point_in_time`,
`dry_run`, `copy_only`, `skip_transfer`, `config` (`REQUEST_KEYS`) and refuses any other key by name. Until
2.88.35 an unread key was ignored: `"databases"` there restored every database the entry names while its writer
believed otherwise.

## Where a restore lands, and what it may replace (0.39.0)

The operator, 2026-11-13: *restore must be guarded very carefully - into an existing DB, into a new
DB, under another name (SQL Server, PostgreSQL, Oracle)*; *overwriting a DB must be a required field,
set explicitly, off by default*; *`overwrite_existing: true` still overwrites*; *these fields must be
required - a mistake can ruin the whole production*; and *keep the full chain of files a restore
used, so it can be shown which file went into which restore*.

### Which databases, under which names - stated on the entry

A script-driven SQL Server entry (every restore of the repository flow) states:

```json
"database_mappings": [
  {"source_database": "APPDB", "target_database": "APPDB"},
  {"source_database": "HR",    "target_database": "HR_COPY"}
]
```

- `source_database` is the name the **backup** carries; `target_database` the name it is restored
  **as**. The same name twice is the plain restore; another name restores it beside whatever the
  target holds - its files land as `<target_database>_<the backup's file name>`, so a copy never
  asks for the original's files.
- `"restore_all_databases": true` instead: every database whose FULL is in the staged folder, each
  under its own name.
- Exactly one of the two. An entry stating neither is **refused inside its own run** (and by
  `restore-by-id`, before anything is copied); two databases landing under one name, a database
  named twice, or the list also in `env.MSSQL_DATABASES` is refused when the file loads.
  `upgrade-config` (`stated-integrity`) moves an existing `env.MSSQL_DATABASES` into
  `database_mappings`, each name mapped to itself, and states `restore_all_databases: true` where
  the entry named none - what it had been doing. Until 0.39.0 an entry naming none restored
  **whatever FULL the folder held**.
- A PostgreSQL or Oracle entry states neither: a base backup and an RMAN duplicate bring a whole
  cluster / instance, whose databases come under the names they had. A mapping there is refused by
  name (restoring one of those under another name is not built).

The copy follows the statement: `prepare-staging` is handed the named databases
(`chain.databases`) and chooses only their chains. It used to take every database of the folder -
copied, and from an encrypted repository decrypted, for nothing - and a point in time refused the
whole copy when a database nobody asked for had no full before the moment.

### `overwrite_existing`, per engine

Required on every entry, `true` or `false` (`1` is not a statement); `upgrade-config` writes `false`.

| Engine | `false` - the restore stops when ... | `true` |
| --- | --- | --- |
| SQL Server | the target holds a database under the name it lands as, **in any state** (ONLINE, OFFLINE, RESTORING, a standby ...). Asked twice: of the target before anything is copied (`restore-by-id`, one read-only query), and by the RESTORE batch's own first lines, which raise before the database is touched. The statement carries no `REPLACE` either | the database is replaced, as before |
| PostgreSQL | the target's data directory holds a cluster with a database of its own, a relation of its own in the databases `initdb` made, or a tablespace - or files that are not a cluster. Read from the directory through the target's own volumes (objects made after `initdb` have an OID of 16384 or more), so a target that is stopped or crash-looping answers too; asked **before the target is stopped** | the data directory's contents are replaced, as before |
| Oracle | the target database holds a segment owned by a schema Oracle does not maintain (`cdb_segments` / `cdb_users.oracle_maintained = 'N'`) - or is not open, and so cannot say. Asked before anything is staged into the container or the instance is shut down | the duplicate rebuilds the database, as before |

What cannot be read is **refused, never assumed empty**. A database left RESTORING by an unfinished
run is a database that exists: drop it, or state `true` - a drill run again over its own last
restore states `true`. Never onto a production target, never while a lockdown is on (both as before).

**`true` under a lockdown is refused before the copy, as the lockdown** (0.39.0). The lockdown holds
every replace, so the restore step itself runs as if the entry said `false` - and used to answer
after the whole copy, in words that told the entry to state the `true` it states. Now `restore-by-id`
asks first: SQL Server when a name it lands as exists on the target (the same read-only query);
PostgreSQL and Oracle always, since their restore lays down the whole instance. The refusal names
the lockdown (`... a lockdown is on: nothing is replaced until it is turned off ...`) and nothing is
copied. A `true` entry onto a free SQL Server name goes on - it replaces nothing.

Until 0.39.0 only a SQL Server database that was ONLINE stopped a restore, and the PostgreSQL and
Oracle steps did not read the field at all.

### The four fields that decided a run from a default (1.366)

`action`, `restore_from`, `integrity`, `overwrite_existing` and a SQL Server entry's databases are
stated on every entry. Four more decided what a run did from a default nobody could read in the
entry, and are required too:

| Field | An entry that said nothing ran on | What it decides |
| --- | --- | --- |
| `allow_production_target` | `false` | whether it may restore onto an instance the inventory calls production |
| `checkdb` | `true` | whether the engine's consistency check runs on what was restored |
| `copy_selection` | `chain` | what the copy takes: the chain the restore applies, or every file of a window |
| `space_check` | `{"enabled": true, "factor": 2.0, "on_unknown": "refuse"}` | whether the copy must fit the target's free space first |

An entry that leaves one out still loads - it cannot stop the other restores of its file - and is
refused inside its own run and by `restore-by-id` before anything is copied, naming each field and
what it decides. `upgrade-config` (`stated-integrity`) writes the value each entry had been running
on; `restore-add` writes them into a new entry, with `overwrite_existing: false` unless the
registration says `true`, and refuses a script-driven SQL Server registration that names no
databases. The next section made the
rest of a record's fields required the same way.

### Every field that decides a backup or restore run is stated (1.366, 2026-11-14)

The operator, 2026-11-14: *time_window and active must be required; backup and restore are very
important in production, so nearly every field must be required, and there is no fallback
anywhere.* A backup job with no `timeout`, a restore with no `notify`, a share-driven target with no
`sql_instance` loaded and ran on a value in the code - and the file could not tell a decision from
an omission. Each kind of record now states every field below, at the value it decides on; the rule
is `lib.restore.stated`, one table per kind, and it works exactly as the four above: the record
**loads** on what it had been running on, its **run refuses it** by name with what each field
decides (a restore in `_entry_action` and `restore-by-id`; a backup job in `run_backup` before
anything reaches its host - a dry run lists it as `refused` - and a backup entry's own fields in its
jobs' runs and its offload pass), and **`upgrade-config`
(`stated-integrity`) writes the value it ran on**, so an upgraded node runs as it did. `restore-add`
and `backup-add` write every one into a new record (a new staging folder gets this version's marker).

| Record | Field | An unstated record ran on |
| --- | --- | --- |
| backup job, restore entry | `active` | `true` |
| backup job, restore entry | `time_window.repeat_interval` | `300` (`schedule.DEFAULT_REPEAT_SECONDS`) |
| backup job, restore entry | `time_window.retry_interval` | the window's `repeat_interval`; `60` with none |
| restore entry | `time_window.timeout` | `0` - no limit, never reaped |
| backup job | `time_window.timeout` | `3600` - the bound its script ran under (see below) |
| backup job, restore entry | `notify.logging_on_run` / `notify.alert_on_error`: `enabled`, `telegram_chat` | `true`, `""` (the event's severity); a job its entry's rule, chat included |
| backup job, script-driven restore | `env` | `{}` |
| backup entry, script-driven restore | `env_secrets` | `{}` |
| backup entry | `active`, `scrub_files_per_run` | `true`, `20` |
| backup entry (SQL Server), restore entry (every engine; PostgreSQL / Oracle only `false`) | `server_metadata.enabled` | `false` |
| restore entry replaying metadata | `server_metadata.source` (`node` / `server` / `repository`); `server_id` for `server`; `path` for `server` and `repository` | `node` (what it ran on); none for `server_id` / `path` |
| backup entry exporting metadata | `server_metadata.repository_path` - where the offload carries the bundle (`""`: not carried) | `""` |
| restore entry reading its bundle from a `server` | `server_metadata.listing_timeout_seconds` - how long listing that folder may take (1.518 phase 4; a literal in `instance_bundle_store` until then) | `600` |
| backup or restore entry with metadata on | `server_metadata.on_unsupported` - an artifact the instance cannot carry: `skip` it or `fail` the run (1.518 phase 4) | `skip` |
| restore entry | `space_check.enabled`; `factor`, `on_unknown` while it is on | `true`; `2.0`, `refuse` |
| restore entry | `checkdb_timeout_seconds`, `checkdb_jobs` | `3600`, `1` |
| restore entry | `tier` | `null` - stated null is a drill nobody tiered |
| restore entry with an `integrity` block | `algorithm`, `copy_retry_interval_seconds`, `verify_source_before_copy`, `uncatalogued`, `engine_verify_before_restore` | `sha256`, `30`, `true`, `compare_copy`, `false` |
| script-driven restore | `target_container` | `""` - the engine on the target host itself |
| script-driven restore onto another machine | `target_visible_dir`, `copy_mode` | its `target_backup_dir`, `auto` |
| script-driven restore that stages | `staging_marker` | `.dbops-staging` (`earlier-defaults` writes it first) |
| script-driven restore copying a `window` | `copy_recent_hours` | `24` |

**`time_window`.** The object stays shared, parsed one way for every app; the requirement is on
these records only. Three of its fields are required here, because their `null` meant *the
caller's default*: `repeat_interval` (300 s), `retry_interval` (the repeat interval, else the due
rule's 60 s) and `timeout`. `null` timeout meant three things in three readers - the reaper never
closed the run, a restore script's SSH run had no limit, a backup's spec bounded the script at
3600 s - and `0` means exactly those three. The one reader that tells them apart is the due verdict
on a run still RUNNING (with `0` it turns due after `retry_interval` instead of 300 s); there the
store's claim on that row refuses a second start either way. The master's and the worker's records
all state a timeout, so the upgrade writes none. **Since 1.518 the ten bounds and `weekdays` are
stated too** (the operator 2026-12-09, *state it explicitly*): each bound a value or `null` (no
restriction on that dimension), `weekdays` a list - all seven, `[1, 2, 3, 4, 5, 6, 7]`, for every day.
Left out, a bound read as `null`, and a reader could not tell *no restriction* from an omission.
`upgrade-config` writes `null` and all seven days where a window left them out - what it ran on, in
a form every version reads (a word such as `"all"` would stop an older node's loader the moment the
file reached it before the code). On the master's data (2026-12-09): 72 records.

**Each field in one place** (1.518, the operator 2026-12-09). A backup field has one home, and it
is read there only: `backup_dir`, `cleanup_retention`, `env_secrets`, `server_metadata`,
`scrub_files_per_run`, `record_chain`, `oracle_sid` and `oracle_backup_method` on the **entry**;
`notify`, `env`, `time_window`, `script`, `databases` and `all_databases` on the **job**. Until then a
job fell back to its entry's folder, retention, secrets, server metadata and notify rules, and
preferred its own where it stated one. Two places for one value were two answers for one run: the
1.247 entries stated `cleanup_retention` on both, and the 2.88.85 deploy stopped on it with the
worker's container already removed (1.517). Now:

- a field on the wrong kind of record loads and is refused inside that job's run, naming where it goes
  (`lib.restore.stated.HOME`, `misplaced`, `require_in_place`); `check-objects` names a job's copy;
- a retention stated on the jobs and not on the entry stops the load, naming it;
- `upgrade-config` step `one-place`, before `stated-integrity`, puts each value in its home: a job's
  copy equal to its entry's is removed, a value every job states alike moves to an entry that states
  none (the retention through its own fold when the jobs differ), and an entry's `notify` is written
  into each job, rule by rule, as the job ran on it. Two different values for one field are a
  conflict, named, and the file is not written;
- `backup-add` writes the record in that form and refuses two values for one field;
- every backup entry states `server_metadata.enabled`, `false` on PostgreSQL and Oracle, as a restore
  entry has since 0.40.0;
- a job's `notify` is parsed alone - no entry's rules under it. `BACKUP_RESTORE_NOTIFY_DEFAULTS`
  remains only as the chat of a failure no record owns (an unknown `restore_id`).

On the master's configuration (2026-12-09) the step removed the entry `notify` of the two store
backups, whose jobs already stated both rules, wrote the block's `copy_file_patterns` /
`copy_recent_hours` onto the six share-driven entries (the block's values were the parser's own), and
`stated-integrity` wrote `server_metadata.enabled: false` on the twelve PostgreSQL and Oracle backup
entries; the example's `ACME_APPDB_FULL` states its retention per file type on the entry.

**What stays optional, and why** (one line each):

- `note` - free text; it decides nothing.
- `backup_certificate`, `certificate_api_url`, `certificate_api_token_ref`, `certificate_api_ca_file`
  - one certificate source for an encrypted backup, chosen by which one is given (a token ref is
  already required with an API).
- `vm_import_linux_log_path` - a Linux target writes no copy log (the copy is `cp`, not robocopy).
- `restore_all_databases` with `database_mappings` stated - the entry names its databases one way.

**Stated since 1.518:** every backup entry states `server_metadata.enabled`, and
`catalog-backfill` refuses an Oracle entry that states no `oracle_sid` instead of cataloguing its
pieces under the word `database`.

**One spelling for the databases (1.518 phase 4).** A restore entry names its databases by `database_mappings` of
`{"source_database": ..., "target_database": ...}` objects, or by `restore_all_databases`; the single-database
spellings the share-driven entry read (retired in 2.2.0, 1.596) are gone with it.

**No literal default in the code (1.518 phase 4).** The metadata parser loads an
entry that leaves a field out on the stated table's own value (`lib.restore.stated`), never on a word of
their own, and the run is refused by name. The backup / restore code reads no configuration value
through `.get(field) or <literal>` or `.get(field, <literal>)`:
`tests/backup_restore/test_no_backup_or_restore_value_is_left_to_a_literal_default.py` lists every
remaining site - a count or status read off an answer, a message's wording - and the debt (`prune.py`'s
`sa`, which the SQL Server backup script defaults the same way), and fails on a new one. A SQL Server
job whose instance states no `port` is skipped by `prune-backups` naming it, never listed on 1433. How long a listing of the entry's directory may run is
`listing_timeout_seconds` on an Oracle or PostgreSQL backup entry (`600` / `300`, what it ran on) and
on a PostgreSQL script-driven restore (`300`); `list-backup-files` refuses such a request without it.
A restore step's copy into a container (a WAL archive, an RMAN location, an imp dump's folder) and the
PostgreSQL swap of the combined cluster run under the step's stated `timeout_seconds` - the entry's
`restore_timeout_seconds` (or `IMP_TIMEOUT_SECONDS`) - not an hour and half an hour of their own; the
short probes around them (`docker inspect`, stop, start, a state read) keep their bounds.

**Tuning values, stated on each entry since 1.518 phase 3** (the operator 2026-12-09, *tuning values in
each entry*): what the code decided the same way for a 200 MB lab database and a 2 TB production one,
invisible in the configuration that ran it. Each is now a field; left out, the entry loads on the value
below and its runs are refused by name; `upgrade-config` writes it (the master, 2026-12-09: 58 records).

| Field | On | Written at | Was |
| --- | --- | --- | --- |
| `size_anomaly_factor` | every backup entry | `3.0` | `lib.integrity.SIZE_ANOMALY_FACTOR` |
| `size_history_min` | every backup entry | `5` | `SIZE_HISTORY_MIN` |
| `backfill_settle_seconds` | every backup entry | `600` | `backup.BACKFILL_SETTLE_SECONDS` |
| `partial_settle_seconds` | a backup entry that offloads | `15` | `repository_encryption.PARTIAL_SETTLE_SECONDS` |
| `staging_copy_timeout_seconds` | a script-driven restore that stages | `86400` | `restore_script.STAGING_COPY_TIMEOUT_SECONDS` |
| `listing_timeout_seconds` | an Oracle or PostgreSQL backup entry; a PostgreSQL script-driven restore (phase 4) | `600` Oracle, `300` PostgreSQL | `list-backup-files`' own wait - `prune` and `restore-by-id` hand it on |
| `stop_timeout_seconds` | every backup entry (phase 4, 2.1) | `120` | `common.cli backup-stop`'s own default; the request now requires `timeout_seconds` |
| `staging_stall_seconds` | a script-driven restore that stages (phase 4, 2.1) | `300` | `common.cli copy-files`' own stall, each staged file's read or write (copy-files, fetch-decrypted-file) |
| `staging_listing_timeout_seconds` | a script-driven restore that stages (phase 4, 2.1) | `600` | `common.cli list-files`' own default, the staging prune's listing |
| `hash_timeout_seconds` | every backup entry; a script-driven restore that stages (phase 4, 2.1) | `3600` | `common.cli file-checksum`'s and `backup-database`'s own hashing default; both requests now require it |
| `late_hash_window_seconds` | every backup entry (2.2.0.1) | `1500`, the operator's value of 2026-12-17 | no limit (2.2, 1.621): a file its run could not hash was hashed by whichever later scrub read it; `0` now means never late |
| `unrecorded_recover_window_seconds` | every backup entry (2.5.0) | `86400`, the operator's value of 2026-12-17 | a run the catalog could not be written for was never recorded |

A script-driven Oracle (RMAN) or PostgreSQL restore also states its steps' limits (1.518 phase 3b) -
the `common` steps had defaulted them when `restore-by-id` passed none:

| Field | On | Written at | Goes to |
| --- | --- | --- | --- |
| `restore_timeout_seconds` | Oracle RMAN, PostgreSQL | `7200` | `restore-full` / `-diff` / `-log`'s `timeout_seconds` (RMAN, the rebuild, the combine) |
| `recovery_timeout_seconds` | PostgreSQL | `1800` | their `recovery_timeout_seconds` (the WAL replay into a container) |
| `verify_timeout_seconds` | Oracle RMAN, PostgreSQL | `300` | `verify-restore`'s `timeout_seconds` (the state query) |
| `env.IMP_TIMEOUT_SECONDS` | Oracle `imp` (2.88.94) | `7200` | the import step's `timeout_seconds` (and its copy into a container) |
| `env.IMP_LENGTH_SEMANTICS` | Oracle `imp` | `BYTE` | its `length_semantics` (`CHAR`: a pre-9i single-byte dump loaded in two passes) |
| `env.IMP_DEFAULT_TABLESPACE` | Oracle `imp` | `USERS` | its `default_tablespace` |
| `checkdb_timeout_seconds`, `checkdb_jobs` | every restore entry (stated since 0.39.0) | `3600`, `1` | `verify-restore`'s `consistency_timeout_seconds` / `consistency_jobs`, now required there |

The steps now refuse a request without them, so a restore continued from a plan written before 1.518
is refused by name - start it again. The master's six such entries were written on 2026-12-09.

**And the values `restore-by-id` read when the env said nothing** (1.518 phase 4): an Oracle entry
states `env.ORACLE_SID` (it had taken `FREE`; every master entry states it), a PostgreSQL one
`env.PGDATA` (`/var/lib/postgresql/18/docker`) and `env.PG_STAGING`
(`/var/lib/postgresql/dbabrain_staging`) - written onto the master's three on 2026-12-09, and by
`restore-add` onto a new entry, where the operator sees and corrects them.

**Since 2.2 (1.604, rules R59) the SID and the folders are the target's, not the entry's.** Oracle's home and
SID, PostgreSQL's data directory, binaries and port are facts of the machine a restore lands on: they are the
target's `db_instances.json` fields `oracle_home`, `instance_name` (or `sid`), `pg_data_dir`, `pg_bin_dir` and
`port`, and the restore reads them there and nowhere else. `oracle_home` and `pg_bin_dir` are required of an
engine on the host itself and read only there - in a container the image's own are used. An entry whose `env`
still states `ORACLE_HOME`, `ORACLE_SID`, `PGDATA`, `PG_BIN_DIR` or `PGPORT` is refused in its run and named by
`check-objects`; `upgrade-config` step `instance-facts` moves each onto the target instance, and names a
conflict - nothing of that entry moved - where the target states it otherwise. `env.PG_STAGING` stays the
entry's: where the combine happens is the entry's choice. A target that does not state one is refused by name
before anything is copied (an `imp` onto an Oracle RAC node on 2026-12-15 found no `sqlplus`: nothing had asked
the instance for its home).

The constants stay in `lib.integrity` as the value `upgrade-config` writes, never read by a run. A Linux
restore target whose `target.remote_command_timeout_seconds` is `0` is refused when the SSH session opens
(it had fallen back to 30 s written in the code); every record states 60.

**No fallback for a backup's timeout either** (the operator, 2026-11-14: *remove it*). The request
builder handed a backup script `timeout or 3600`, so a job whose window stated `0` ran under an hour
written nowhere in its configuration, and `backup-database` took 3600 when a request stated none. Now
`backup-database` requires `timeout` in its request (`0` = no limit), the builder hands the job's own
stated value (an unstated one is refused with the job), and `upgrade-config` writes `3600` into a backup
job that stated none - the bound it actually ran under - so nothing it does changes. Every backup job
of this estate already states one (900 to 14,400 s).

### A failed restore is continued (1.372)

The operator, 2026-11-13: *like backup - can a failed restore go on?* It could not. A SQL Server
restore that failed after its full left the database RESTORING, and the next run - which replaces
nothing that exists - was refused by that very database; with `overwrite_existing: true` it started
again from the full; and a chain from the encrypted repository was decrypted again whole.

Now a run goes on from where the last one stopped:

- **The copy.** A plain copy has always skipped a file already staged at its size. A decryption
  does too now: the staging says which plain files it holds at their plain size, each is hashed
  where it lies (`file-checksum`) and kept only when its sha256 is the plaintext's the store
  recorded - the proof a fresh decryption ends with. Anything else is decrypted over
  (`restore_script._already_decrypted`). The copy's message says *N already there and proven*.
- **The chain.** A database this entry's own unfinished run left RESTORING is continued after the
  last backup the **target** says it applied. Two records are held to each other
  (`restore_by_id.continuation`): the chain rows of this entry's runs onto this target since its
  last finished restore (`BackupCatalogStore.unfinished_chain` - a run that failed, or one that was
  killed and never closed its row), which is what makes the database *this entry's*; and the
  target's own `restorehistory` (`verify-restore`'s `restored_to`), which is the truth about where
  it stopped - one command carries a step's files, so a log step that failed on its seventeenth
  file is recorded failed whole and has applied sixteen. Only where they agree: the full is never
  restored again, the plan starts at the file after that one, and its last step still recovers.
- **A database that run had finished** - restored to its end and open - is kept as it is, held to
  the stop point *that* run was given, and checked with the others; so in an entry of several
  databases the ones that were done stay and the rest go on.
- **What is not taken up.** A RESTORING database no run of this entry recorded is somebody's
  standby: refused, like any name that exists, and the refusal says it is not an unfinished restore
  of this entry. A chain that has moved on (a newer full or differential since) or has nothing left
  to apply is refused by name after the copy - *drop the unfinished database, or state
  `overwrite_existing: true`* - never guessed. With `overwrite_existing: true` nothing is asked and
  the restore goes over what is there from the full, as before.

The dry run says it per database (*CONTINUED after <file> - run N of this entry stopped there* /
*KEPT - run N restored it to its end*), the restore's start message and its END carry
`continued`. **SQL Server only, an entry that names its databases** (`database_mappings`): an entry
with `restore_all_databases` learns its names from the folder and is still refused by the step's
guard; PostgreSQL and Oracle lay down a whole instance and start over.

Since 2.5.0 (2.2.0.5 S4) this is the apply steps' half of a rerun read from `run_steps` - which steps are carried
over and which run again is the next section's.

### A failed restore is recovered by its `restore_id` (2.5.0, 2.2.0.5 S4)

Step 0 reads what the last earlier run of the `restore_id` that did work left in `run_steps`
(`restore_flow.recovery`; a run refused at step 0 or 1 did nothing and is passed over, and one from before 2.5.0
holds no rows and is not read). The operator's answers (the plan's Q11):

| The earlier run | This run |
| --- | --- |
| failed at a step that mends by running again (`recoverable: yes`), the same chain | **carried on** from that step: the copy runs again (it matches the files already proven, and the clean-up reads what it staged); every other step that run did is written `done` with `carried_from`, said *carried over*, and never sent again. Once this run is past the step the earlier one stopped at, that run's open rows - and those of each run it carried on - are `recovered` by it, each keeping its own error |
| failed anywhere, and the chain differs (a newer backup) | **afresh** from step 0; the earlier run's open rows `abandoned`, each with *not carried on: run N planned another chain* beside its own error |
| failed at a step no rerun mends (`recoverable: no` - a sha256 mismatch, a corrupt check), the same chain | **refused at step 0**, naming the run, its step and its error, until the chain changes |
| did every step and its record was refused (run 21577), or its last step failed | **refused at step 0**, naming the run and `catalog-correct-run`, over any chain, until its phase is corrected to `done` |
| ended `done` | afresh |
| still open - going, or ended and not yet closed by the sweep (1.506) | **refused at step 0**, naming it: one run of an entry at a time, and the later one gives way |

*The same chain* is the files each apply row's plan names (`run_steps.plan_json`; a row switched off is `off`): no
table of its own. The planner's continuation above still decides, from the target, which files of a carried-on
apply step are left (`R.plan_chain(prep, resume=...)`).

### The dry run says where it lands

`restore-workflow --restore-id <id> --dry-run` (and `/spbot_restore_plan`) adds, per database, the
name it lands under and what the target holds there now, asked read only: *created*, *REPLACES the
database there now (ONLINE)*, or *REFUSED* - which is also listed with the other things that would
refuse the restore. A PostgreSQL / Oracle entry says it lands as the whole instance, and that its
step reads the target when it runs.

### A restore is held to where it was asked to stop

Open and consistent is not the same as *where it was asked to be*: 1.363's restore stopped seven
hours early and passed every check. After the consistency check, `verify-restore` reads what the
target's own `msdb.dbo.restorehistory` recorded of each database (`restored_to`: the STOPAT it was
given, when the last backup applied ended) and the restore compares it with its plan:

- a moment carried by a STOPAT: the target's `stop_at` is that moment;
- the newest backup, a moment at or past the newest log, a chain with no log: the last backup the
  target applied ended when the last file of the plan's chain ended.

Both sides are in the **source's** clock. A difference fails the restore by name (*restored and
checked, but not to what was asked*); a record that could not be read is said (`not read`) and fails
nothing. What was read is kept on the run (`restore_runs.landed_json`) and in the END message
(`landed=APP: stopped at 2026-11-13 13:10:00 (stopped at the moment asked)`). SQL Server only:
PostgreSQL and Oracle have no such reading yet.

### Every file a restore applied, in order

`restore_chain_files` (catalog schema 8; `skipped` since 9): one row per backup file the restore **applied**, numbered
in the order they went in - the full, the differential, each log; for PostgreSQL each base backup and
then the WAL folder; for Oracle the folder RMAN was given (which pieces it read is RMAN's to say).
Each row carries the database the backup holds, the name it was restored as, the step
(`restore-full` / `restore-diff` / `restore-log`), the backup file it is (`file_id`, when the catalog
knows the file by its server and name), the backup's own end, whether it carried the recovery and
the STOPAT, and what came of it. The whole chain is written `planned` **before the first step
runs**, so a restore that dies leaves the chain it meant to apply; each step then marks its files
`applied`, or `failed` with the step's error (files after it stay `planned`). `restore_run_files`
keeps saying what was **copied**; a file decrypted from the repository is now tied to its backup
file too, so the backup's own row says which restore last used it.

```sql
-- which restores applied one backup file
SELECT rr.restore_id, rr.point_in_time, rr.started_at, rr.phase, cf.position, cf.restored_as, cf.result
FROM restore_chain_files cf JOIN restore_runs rr ON rr.restore_run_id = cf.restore_run_id
WHERE cf.file_id = 27068 ORDER BY rr.started_at DESC;
-- the chain one restore applied
SELECT position, step, database_name, restored_as, file_name, backup_ended_at, stopat, result
FROM restore_chain_files WHERE restore_run_id = 1097 ORDER BY position;
```

A chain that could not be recorded (no catalog, a store that is down) does not fail the restore - the
record is not the restore - but the run ends *done with a warning* saying its files are not recorded.

## Where a backup actually runs (since 2026-08-07)

Executing a backup moved down to `dbabrain/common/backup/` and the `backup-database` command
(`docs/13_common.md`). This app kept the half that reads data and remembers things:

| Stays here | Moved to `common` |
| --- | --- |
| `load_backup_jobs` — `restore_config.json` → `BackupJob` | shipping the script and running it |
| `select_due_backup_jobs` / `schedule` — is it due, has it timed out | judging the result (the script's `{"result": ...}` receipt) |
| `resolve_backup_target` — `server_id` → host, transport + container | translating `full`/`diff`/`log` into the engine's own level |
| reading the secret store for **everything the spec carries** | nothing about config, scheduling or the store |
| `job_runs` rows, events, Telegram notify | |

`spec_builder.backup_request_from_job` is the seam: it turns a configured job plus its resolved
target and decrypted secrets into a self-contained `backup-database` request, and
`execute_backup_job` now does nothing but build one, run it and translate the answer back into the
`BackupRunResult` the scheduler already speaks. `backup_level_for` is one rule in
`lib.backup_level`, read by this app and re-exported by `common.backup.spec`, so the CLI, the spec
and this app cannot disagree about what "full" means for Oracle.

The point of the split is that a one-off recovery gets identical behaviour: a level 0 baseline
against a machine that is in no inventory at all is the same call the scheduler makes, minus the
lookups. Verified on 2026-08-07 — the same Oracle archivelog backup ran in 16s through
`common.cli backup-database` and 17s through `backup_restore.cli backup --force`.

**The SSH password is one of the values the app must resolve.** `spec.host.password` is a value like
any other, so `execute_backup_job` reads the secret store whenever the *spec* will need it — when the
job declares `env_secrets` **or** when the target authenticates by password (`password_ref` set, no
`key_file`). Keying that off `env_secrets` alone was right only while `execute_over_ssh` resolved
`password_ref` itself, lazily; once the transport moved down, every password-auth job that decrypted
nothing else built its spec against an empty store and failed on
`backup.host.password_ref ... is not in the secret store`. On 2026-08-08 that was 79 of 87 failures
in six hours — every `ACME_*` job, while the key-auth `CLOUD_*` ones kept running because a key needs
nothing decrypted. The condition is still a condition: a key-auth job with no `env_secrets` never
touches the store, so it keeps working on a node without the passphrase.

### SSH **or** WinRM (since 2026-08-10)

`resolve_ssh_target` accepted only `cmd_access.method = ssh` and refused everything else at config
resolution, before anything was attempted. That read as a statement about the transport and was
really a statement about what nobody had needed yet: `hostcmd.run_script` has dispatched WinRM the
whole time, delegating to the same `dbabrain.common.remote_exec` the metrics collectors use against
these hosts every cycle. What it cost was a Windows SQL Server with no OpenSSH server —
192.0.2.248, like most of the Windows estate — which could not be backed up at all, and whose
only workaround was installing an SSH server to satisfy a check rather than a limitation.

`BackupTarget` now carries `access` and `ssl`, and `spec_builder` puts both on the `hostcmd.Host`:

| `cmd_access.method` | Default port | Key file |
| --- | --- | --- |
| `ssh` | 22 | honoured |
| `winrm` | 5985, or 5986 with `ssl: true` | dropped — a key is an SSH idea, and carrying one would make `spec_builder._ssh_password` suppress the password WinRM needs |
| `wmi` (2026-12-07) | 135 | dropped, as for WinRM - see *An Oracle 8i export over WMI* below |
| anything else, incl. `local` | — | refused: `local` would back up the dbabrain container under the target's name |

An explicit `cmd_access.port` still wins. Defaulting to 22 regardless of method was harmless while
only SSH was allowed and is not now — a WinRM target with no stated port would speak WinRM at an SSH
port and report the host unreachable, which is the least informative way to be wrong.

Nothing about the SSH path moved. The fourteen entries running when this changed were re-resolved
side by side against the old rule: same access, same port, same key file for every one.

### An Oracle 8i export over WMI (2026-12-07)

The Oracle 8i databases run on Windows Server 2003 with no SSH, no WinRM and no PowerShell, and in
NOARCHIVELOG mode, where RMAN backs a database up only while it is mounted - closed. They are
backed up open, by `oracle_exp_windows.cmd` (`oracle_backup_method` `exp`): `exp` with the job's
`EXP_PARAMS` (here `full=y consistent=y ...`, one point in time), then `imp` with `IMP_VERIFY_PARAMS`
(`full=y show=y ...`), which reads the whole dump back and writes nothing to the database. The dump is
catalogued `EXP_DUMP`. The entry reaches the host over `cmd_access` `wmi`, so the script runs under cmd.exe.

| What the host lacks | What the run does instead |
| --- | --- |
| an exit code `exp` means | the verdict is the last line of `exp`'s own log, `Export terminated successfully`; it exited 0 after a failed login |
| Windows credentials to hand on (a process started over WMI) | Oracle's NTS adapter fails (ORA-12640) for every login while the host's `sqlnet.ora` asks for it, so with `EXP_SQLNET_AUTHENTICATION_SERVICES` `(NONE)` the script points `TNS_ADMIN` at its own folder holding that value, removed when it ends; the host's files are untouched (`host` keeps the host's own). `exp` logs in as `EXP_USER` / `EXP_PASSWORD` (`env_secrets`), `as sysdba` when `EXP_CONNECT_AS` says so, through a parameter file deleted on every way out |
| an answer to a prompt | stdin is `nul`: a refused login made `exp` ask for a username again and wait for ever |
| SHA-256 | the `backup_file` line leaves `sha256` empty; `run_backup` reads the dump over the drive's administrative share (`file-checksum`), checks the size against the line's, and fails the run when they differ or the file is not there |
| SMB2 | the share is read with `smbclient` at the instance's `cmd_access.smb_min_protocol` (`NT1`); the offload sets it on the source share. A host reached over `wmi` that states none is refused by name - the dialect is never assumed from the transport |
| a script to delete a file with its facts held | the dump is released at the source once its encrypted repository copy is proven (`offload_delete_source` `true`, rule R57 - 2.88.31): `delete-verified-file` looks at it, hashes it and deletes ONE file over the same share, every fact held as the PowerShell script holds it |

Every setting is required on the job's `env` - the script holds no `exp` or `imp` option of its own:
`ORACLE_HOME`, `ORACLE_SID`, `NLS_LANG` (the database's own character set, or `exp` converts the data),
`EXP_PARAMS` (must hold `full=y`; `userid`, `file`, `log` and `parfile` are the script's and refused),
`EXP_SQLNET_AUTHENTICATION_SERVICES` (`(NONE)` or `host`), `EXP_USER`, `EXP_CONNECT_AS`
(`sysdba` | `normal`), `EXP_VERIFY` (`imp_show` | `none`) and `IMP_VERIFY_PARAMS` with `imp_show`,
`BACKUP_LEVEL` `0` (an export is always whole); `ORACLE_BACKUP_METHOD` is the entry's, handed by the
loader; `EXP_PASSWORD` comes from `env_secrets`. `RETENTION_DAYS` comes from `cleanup_retention`,
in whole days - `keep` on an entry that releases its dumps (the release is then their only deleter, and
the repository's `offload_retention` is how long a dump is kept: 15 days for the two 8i hosts, exported every 4 days,
the operator, 2026-12-08). One dump and its log per run, `<SID>_FULL_<YYYYMMDD_HHMMSS>Z.dmp` / `.log`, UTC.

**Export as a login other than SYS.** Oracle gives SYS no read-only transaction, so `consistent=y`
holds no point in time for SYS (from 9i `exp` refuses it, EXP-00105; 8i says nothing). A run as SYS (or as any login AS SYSDBA, which is a SYS session)
that asked for `consistent=y` says so in the catalog note (`as SYS - consistent=y is not honoured for
SYS`); the fix is a login with `EXP_FULL_DATABASE`. Step 3's message names what the backup holds as the
script says it, in its result's `instance_metadata` (users, roles, grants and tablespace definitions; an `INSTANCE_METADATA=` line until 1.620) - never
RMAN's controlfile and spfile; an `exp` / `expdp` entry whose script says nothing gets an export's line.

While the script runs, its text - the password among its environment - is a `.cmd` in
`%SystemRoot%\Temp`, which only its owner reads; the runner takes it out of the registry before the
command starts.

## Retention cleanup: two commands, two conditions

### `prune-backups` — the backup side

```bash
python -m dbabrain.backup_restore.cli prune-backups --config config.json          # report only
python -m dbabrain.backup_restore.cli prune-backups --config config.json --apply  # delete what the catalog recorded
python -m dbabrain.backup_restore.cli prune-backups --config config.json --apply --force  # ... and the stray files
```

Its own step, not part of `backup`. Taking a backup and deleting one are different risks — a backup
that fails costs a run, a prune that is wrong costs what the run produced — and they want different
cadences. Reporting is the default and `--apply` is what deletes, the opposite default from
`backup`: reporting a backup that did not happen is a wasted run, reporting a deletion that did not
happen is not.

Each entry is judged with **its own `cleanup_retention`** — the same number its own script prunes
with, so the two cannot drift — through `common`'s `prune-backup-files` (`docs/13_common.md`),
`mode=age` by default. `--retention-seconds` and `--mode` override for one run (`--retention-days`
is the deprecated spelling and is multiplied on the way in). Oracle and PostgreSQL entries are
listed from the host; a SQL Server entry is listed **through the instance, with the job's own
login** (`MSSQL_USER`, `env_secrets.MSSQL_PASSWORD`) since 0.26.0, and skipped by name only when
the job states none. **`sa` is never assumed** (1.518, 2.89.19 - the operator, 2026-12-10: *sa must not be the
default*): a job whose entry hands `MSSQL_PASSWORD` states `env.MSSQL_USER` (stated table, `BACKUP_JOB`), and
one that does not is refused in its own run and named by the prune; the Linux backup and drill scripts refuse an
empty `MSSQL_USER` instead of `${MSSQL_USER:-sa}`. `upgrade-config` writes the `sa` such a job ran as, where a
reader sees it and can name a login of its own. **A PostgreSQL entry is reported on and never deleted from**, `--apply` or
not: a base backup is a directory in a chain, and the backup script removes whole chains itself.
Each run writes its own `job_runs` row under `backup_restore.prune_job.<backup_id>.<job>`, so "did
the cleanup run" is a different question from "did the backup run".

**Each file is deleted by its own verified command** (0.38.0, 1.329 - see *One way to delete a
backup file*, below). `--apply` deletes the obsolete files **the catalog recorded**, each held to
the path, bytes and sha256 its backup run measured (`delete-verified-files`). An obsolete file the
catalog does not know - an operator's own copy, a backup no run recorded - is **kept and named** in
the answer (`kept_unknown`) and in the run's message; `--force` deletes each of those too, by its
own forced command, and the answer records the bytes and sha256 of what went. A file that should
have gone and did not (other bytes than recorded, held open) makes the entry's run an ERROR.

**Never most of a folder at once** (0.35.0, 1.221). A window removes the oldest few files each run;
more than half of an entry's files (of ten or more) in one run is a window cut by mistake, a clock
gone wrong, or a folder ransomware rewrote. `--apply` then deletes **nothing**, the entry is
`refused` in the answer, and an ERROR names it (`lib.backupfiles_retention.mass_delete_refusal`).
`--allow-mass-delete` says it is meant. The newest chain is kept either way.

Measured on 2026-08-07 across the 9 active jobs: 6 pruned, 3 skipped, 10 obsolete WAL files found
on `CLOUD_PG_WAL` at its 7-day window, nothing deleted (report mode).

**Each database's newest full, and everything after it, is always kept** (0.25.0 review), in both
modes, with the reason `the newest full of this database - kept regardless of age`. Under `age`, a
database whose backups had been failing for longer than the window lost every backup it had left on
the next `--apply`.

### One way to delete a backup file (0.38.0, 1.329)

Until 0.38.0 this app deleted backup files five ways, none holding a file to anything: a list of
paths to `delete-files` (the prune), one `find -delete` and one `rm -rf` on a staging folder
(`prune-staged-backups`), `rm -f` over SSH, a list through a share (`smb-delete`) and `unlink` on a
local folder (the three engines of `delete-backup`, gone with the SMB route in 2.2.0). The operator, 2026-11-10: *deleting this file
is very dangerous*; and 2026-11-11 (translated): *the old delete commands refuse to run; but with
force a file can still be deleted, to clear junk too - one file at a time: two files or more fail
outright, a folder that still holds a file fails, and to delete many, make an array and call the
delete once per file.*

Every cleanup now goes through `backup_restore.verified_cleanup` (the rules are
`lib.verified_cleanup`):

| What | How it goes |
| --- | --- |
| a file the catalog knows | one item of `delete-verified-files`: its name, path, bytes and sha256 stated, deleted on the host only when all are true there. The facts are the catalog's - a backup's own row (`backup_files`) for a prune, the proven copy's run file (`restore_run_files`: what the copy gate measured ON the target) for a staged file - never the listing being cleaned |
| a file the catalog does not know | **kept and named**, with the reason. `--force` (`prune-backups` - an operator, by hand; a scheduled run never forces) deletes each by its own `common.cli delete-file` with `"force": true`: measured on the host, deleted, its bytes and sha256 answered |
| a file that is not what was recorded | not deleted, never forced: reported `refused` with what the host found |
| an emptied backup set | its folders by `delete-empty-folders`, deepest first; a folder that still holds anything is refused by the command. A folder empty by design inside a set that still holds a file (`pg_tblspc`) stays |

| Cleanup | Lists with | Facts from |
| --- | --- | --- |
| `prune-backups --apply` | `prune-backup-files` (the plan; it deletes nothing) | `backup_files` by file name, at the path the backup recorded |
| a script restore's staging (the DELETE step, `restore_script.prune_staged_backups`) | `list-files` with its folders; only a folder carrying the staging marker; a listing cut short deletes nothing | `restore_run_files` with verdict `match` at that path on that target |

A staging filled by decrypting repository copies (0.37.0) is recorded since 0.38.0 as a restore run
with one proven run file per decrypted file, so its files have facts too. A staged file kept as
unknown is a warning on a restore that worked, never a failed restore.

### The plain files of an encrypted restore go as soon as it has worked (1.371)

The operator, 2026-11-13: *a successful restore must delete the plain files too (both at the
repository and on the target server_id)*. The repository keeps a backup encrypted; a restore lays
its chain down in the clear in the target's staging - on the repository host itself when the drill
runs there (`decrypt-on-host`), on the target server otherwise (`fetch-decrypted-file`, which
streams and leaves no plain file on the node). Until 0.39.0 those copies stayed for the entry's
whole `cleanup_retention`: days of a backup anyone who can read the folder can read, beside the
encrypted one.

Now, in the restore's DELETE step and before the retention sweep, `delete_decrypted_staging`
deletes every file **this run** laid down from the encrypted repository - the ones it decrypted and
the ones it found already proven (1.372) - each by `delete-verified-files` held to the bytes and
sha256 its decryption proved, only under the staging folder; the run's own `restore_run_files` rows
then say `target_on_disk` 0.

- **Only after a success**: the databases restored, opened and checked, where each stopped held to
  the plan. A failed restore keeps what it staged - it is what a continued run reads - and so does
  a copy-only run, whose staging is the product.
- **Never the restore's failure.** A file that could not be deleted is named - *still in the clear
  on <target>* - as a warning on a restore that worked, and stays for the retention sweep.
- **Nothing encrypted is touched** - the repository's `.age` copies and the backups at their source
  are the backup's to keep; what goes is the restore's own staged copy on its target.

**Every copy the entry staged, plain or decrypted, this run's or an earlier one's** (0.39.0; the
operator, 2026-11-14 - asked whether a failed restore's plain files should go after a time limit:
*each restore checks, and deletes them once it has restored the DB successfully*; asked whether the
copies from a source that was never encrypted go the same way: *delete them too*). A failed run keeps
what it staged, and a later run that succeeds needed only part of it, or none (another moment, a
newer full); a plain copy from the server or a plain repository waited for the whole retention. So
the DELETE step asks the catalog (`BackupCatalogStore.staged_by_entry`) for every copy **this entry's**
runs put in its staging on this target that no row records as gone - `restore_script.staged_copies_of_entry`
- and deletes them with this run's decrypted chain, each by the verified delete held to the bytes and
sha256 its copy measured on the target; their rows say `target_on_disk` 0. A copy is every proven
verdict - `match`, and `copied` / `recopied` for a file the run copied fresh (read as `match` alone,
a plain copy from the server was never listed and stayed); and the newest row of a path decides,
so a file deleted once is not listed again from an older run's row of the same path. Never by folder alone:
another entry's files in a shared staging and a file nobody recorded stay for the retention sweep. A
catalog that cannot be read is a warning; this run's decrypted files are deleted all the same.
Nothing is looked for after a restore that failed, or after a copy-only run (its staging is the
product).

The END message says `plain files deleted: N of M staged copy(ies), B bytes`; the clean-up's message
adds *K of them left by an earlier run*.

**Each file's outcome on its row, by what the delete checked** (1.510, G-04, catalog version 14). After
ORD 504 the plain copies of the restored database sat on three machines and nothing said which were gone; the
operator: *file by file, fully verified before each is cleaned*. A decrypted copy is deleted by the
catalog's own facts - the plaintext's `plain_size_bytes` / `plain_sha256` recorded when it was encrypted
(the decryption already refused any other bytes). Then each `restore_run_files` row says:

| Outcome | Row |
| --- | --- |
| deleted - its size and sha256 matched where it lay, removed, its absence read back | `target_deleted_at` and `target_checked_at` now, `target_on_disk` false, `target_checksum_matches` true |
| already gone | `target_on_disk` false, `target_checked_at` now - no `target_deleted_at`: dbabrain did not delete it |
| still there, its bytes read by the host | `target_on_disk` true, `target_checksum_matches` by the hash the host took (never by the reason's words) |
| still there, not read (refused before the hash, no answer) | nothing written - a row is never written from a guess |

The store holds the first by a constraint (`ck_restore_run_files_target_deleted`: a row with
`target_deleted_at` is gone and matched). A row the store would not take, or a staged file with no row,
is a warning on the restore (`record_error`), never swallowed. Every file left in the clear is named in
the warning and the step 10 message with its status and reason (five, then a count); the count line
says what *deleted* was proven by.

## Useful Manual Queries

```sql
SELECT restore_id, database_name, backup_file, restore_start, restore_end, duration_seconds, status, error_message
FROM backup_restore_history
ORDER BY restore_start DESC, restore_id DESC
LIMIT 50;

SELECT log_id, created_at, job_code, level, status, message, error_text
FROM job_runs
WHERE job_code LIKE '%RESTORE%' OR job_code = 'APP-BACKUP-RESTORE'
ORDER BY created_at DESC, log_id DESC
LIMIT 50;
```

## Dockerized engines: backups and the container must be kept separate

**The rule: when a database runs in Docker, its backups live on a host path that has nothing to
do with the container — not inside the container, not inside the container's own directory, and
not inside any tree another tool manages.** A backup shares a fate with whatever it is stored
next to, and the whole point of a backup is to *not* share a fate with the database.

Three separations, each of which has already failed here once:

**1. Separate from the container filesystem.** A backup on the container's writable layer dies
when the container is recreated — and these are recreated routinely: an engine upgrade, a compose
edit, `sre create-db-docker --force` (which runs `docker compose down -v`). The host path is the
real location; the container path is only a window onto it.

**2. Separate from the database's own data volume.** Do not mount the backup *underneath* the
data volume's path. The postgres image declares `VOLUME /var/lib/postgresql`, so a backup mounted
at `/var/lib/postgresql/backup` sits **inside** the data volume — and if that bind mount is ever
missing, the path still exists and is still writable, so backups silently land in the database's
own volume. Backups and data then die together, in one `docker compose down -v`. Mount somewhere
the data volume does not reach: `pg_ha_01` now uses `/opt/pgbackup`, which is why a missing mount
would fail loudly instead of quietly writing to the wrong place.

**3. Separate from the dbabrain deploy root (`/opt/db_ops`).** `sre create-db-docker` defaults
`--containers-dir` to `/opt/db_ops/containers/<name>/`, which is inside the tree `control deploy`
manages, and the deploy prepares that tree by re-owning it to the SSH user. A backup mount under
it gets re-owned along with everything else — taking write access away from the **database** user
inside the container. PostgreSQL runs as uid 999; the deploy user is uid 1000.

That third one failed on 2026-07-31 and is the reason this section exists. A deploy re-owned
`/opt/db_ops/containers/pg_ha_01/backup`, PostgreSQL could no longer create files in its own
archive destination, and `archive_command` failed on every WAL segment from that moment on. The
database stayed **healthy and fully available** — only recoverability was gone, and nothing said
so. The signature:

```sql
SELECT archived_count, last_archived_time, failed_count, last_failed_time FROM pg_stat_archiver;
-- archived_count frozen, failed_count climbing into the thousands, last_archived_time hours old
```

Both the trigger and the layout are now fixed: `control deploy` no longer recurses into
`containers/` (see the note in `control.deploy.copy_bundle`), and `pg_ha_01` was relocated to
`/opt/db_backups/pg_ha_01` → `/opt/pgbackup`.

### The current layout

| Host path (the real location) | Container path | Engine |
| --- | --- | --- |
| `/opt/db_backups/pg_ha_01` | `/opt/pgbackup` | postgres (`pg_ha_01-primary`) |
| `/opt/mssql2025/backup` | `/opt/mssql2025/backup` | sqlserver (`mssql2025`) |

Neither is under `/opt/db_ops`, and neither is under the engine's data directory.

### Auditing a host

```bash
for c in $(docker ps -a --format '{{.Names}}'); do
  docker inspect -f '{{range .Mounts}}{{if eq .Type "bind"}}'"$c"' {{.Source}} -> {{.Destination}}
{{end}}{{end}}' "$c"
done | grep -i backup
```

A line needs fixing if its **source** is under `/opt/db_ops`, or its **destination** is under the
engine's data directory (`/var/lib/postgresql`, `/var/opt/mssql`, `/opt/oracle/oradata`).

### Relocating one

A bind mount is fixed for a container's lifetime, so this recreates the container — plan it as a
maintenance action, and check first whether anything else lives in that container (the dbabrain
runtime store itself runs in `pg_ha_01-primary`). Keep the host path on the same filesystem and
the move is an instant rename rather than a copy of the whole archive.

```bash
docker compose stop <service>
sudo mv /opt/db_ops/containers/<name>/backup /opt/db_backups/<name>
sudo chown -R 999:999 /opt/db_backups/<name>      # the DB user inside the container, by uid
# edit docker-compose.yml: - /opt/db_backups/<name>:/opt/pgbackup
docker compose up -d <service>
```

Then repoint everything that names the **container-side** path, or archiving breaks again in the
same silent way:

* `archive_command` (PostgreSQL) — `ALTER SYSTEM SET archive_command = '...'` then
  `SELECT pg_reload_conf()`. Verify with `SHOW archive_command` in a **new** session: the session
  that ran the reload still reports the old value and will fool you.
* `data/restore_config.json` — the `backup_dir` of that entry and its nested jobs. This is the
  container-side path, and entries for *other* hosts share the same string, so change only the
  ones whose `server_id` matches.

Confirm it worked by forcing a switch and watching the counters move:

```sql
SELECT pg_switch_wal();
SELECT archived_count, last_archived_time, failed_count, last_failed_time FROM pg_stat_archiver;
-- archived_count rising, and last_archived_time NEWER than last_failed_time
```

That last comparison is the same one `dbabrain/common/backup_scripts/postgresql/pg_archive_wal.sh` uses to decide
whether archiving is healthy, so it is what the alert will report too.

## Backup-Encryption Certificate and the Database Master Key

Importing the backup-encryption certificate with its private key requires a
Database Master Key (DMK) in `master`. A freshly provisioned target has none, so
`build_add_certificate_sql` now creates the DMK automatically (`CREATE MASTER KEY`)
when it is missing, before `CREATE CERTIFICATE ... WITH PRIVATE KEY`. Existing
targets that already have a DMK are unaffected.

### By thumbprint, never by name (0.24.1)

SQL Server reads an encrypted backup with whichever certificate has the right **thumbprint**. Every
import - `common.cli restore-key` for the script path and the shell restore (and the SMB restore until 2.2.0) -
sends one batch (`lib.sqlserver_certificate`): the thumbprint is the SHA-1 of the `.cer`,
read by the instance; one already there is left alone; a requested name that belongs to a different
certificate becomes `<name>_<first 8 hex digits>`; nothing is dropped. Before, the SMB restore
skipped the import when the name existed and the other two dropped the name and recreated it - and
one default name served every server (`db_ops_backup_cert` then), so a target dbabrain also backs
up either never received the source's certificate or lost its own (2026-09-27, a lab VM).

**The name of the certificate is the record's to state.** A SQL Server backup job states it in its
`env` (`BACKUP_CERT_NAME`), a script-driven restore the same way. A record that states none takes `dbabrain_backup_cert`. Until
0.29.0 that default was `db_ops_backup_cert`, and a certificate is an object on a server that the
backups already taken are encrypted with - so `upgrade-config` (step `earlier-defaults`) writes
that name into every record that had been running on it, and only a record made afterwards takes
the new one.

### The certificate vault: `take-certificate` (0.37.0)

The operator, 2026-11-10 (translated): *certificates and keys are not kept where the backups are, nor
on the server_id being backed up: run once, copy them to dbabrain, then delete them on the server_id -
but keep them carefully, never lose them*; kept in the runtime store only.

```bash
dbabrain backup_restore take-certificate --backup-id ID                       # read and report only
dbabrain backup_restore take-certificate --backup-id ID --apply               # keep + prove
dbabrain backup_restore take-certificate --backup-id ID --apply --delete-at-source
dbabrain backup_restore certificates                                          # what the vault holds
```

Run by hand, per SQL Server entry that encrypts (`env_secrets.BACKUP_ENCRYPTION_PASSWORD`), never
scheduled. The pair is `<backup_dir>/_cert/<BACKUP_CERT_NAME or dbabrain_backup_cert>.cer` and `.pvk`.

1. Each file is hashed on its server (`file-checksum`) and read (`common.cli read-file`, which holds
   the bytes to the host's own size and sha256); the two reads must agree, or nothing is kept.
2. `--apply` keeps the pair in `backup_certificates`, encrypted, and proves it: read back on a new
   connection, decrypted, both files held to the sha256, the bytes and the thumbprint. The same pair
   again is the row already there; the same thumbprint with other bytes is refused, never overwritten.
3. `--delete-at-source`, only after that proof and never during a lockdown: the `.cer`, then the
   `.pvk`, each by `delete-verified-file` with the facts the vault proved, then the `_cert` folder by
   `delete-empty-folder` (refused, and said, while anything else is in it). A refusal stops before
   the next file. The catalog's rows for the two files turn `pruned`.

**The backup does not export it again.** A run of an encrypting SQL Server entry passes
`BACKUP_CERT_HELD_THUMBPRINTS` (the vault's verified thumbprints for that certificate name); both
scripts compare it with the certificate's thumbprint in `sys.certificates` and skip the export of a
held one. A thumbprint the vault does not hold (a new certificate) is exported as before with a
warning to take it. A vault that cannot be read passes nothing, so the script exports as it always
did.

**A restore reads the vault only** (0.37.0, the operator 2026-11-10: *kept in dbabrain, copied by its
own command, never with the backups*). No copy carries a certificate or key - `prepare-staging`,
the chain and a whole-directory copy alike drop `_cert/`, `.cer` and `.pvk`
(`lib.integrity.is_certificate_file`). `restore-by-id` places the vault's newest proven pair on the
target (`push-file`, proven on arrival, into `<visible dir>/__dbabrain_cert/`), imports it
(`restore-key`), and removes it - each file by `delete-verified-file` with its own bytes and sha256,
then the empty folder - whether the import worked or not. The SMB path (`read_backup_certificate_pair`)
reads the vault alone too. A pair the vault does not hold fails the restore, naming
`take-certificate`; the share and the source host are not read any more.

**The vault also stands as files** (0.37.0, the operator: *in the vault AND as a physical file*;
*what if the passphrase is lost?*). Each proven row is ONE file,
`<file_folder>/<server_id>/<certificate name>_<thumbprint>.vault.age`, holding everything a restore
needs - the `.cer` and `.pvk` bytes, the `.pvk` password, the thumbprint, each file's bytes and
sha256 - sealed with [age](https://age-encryption.org) (`pyrage`, X25519) for **dbabrain's own
identity AND every recovery key**. A recovery key's private half is kept by the operator OFF every
machine dbabrain runs on; with the passphrase lost, `age -d -i recovery.key FILE` opens a file with
the standard age tool, no dbabrain and no secret store needed.

```bash
dbabrain backup_restore vault-key --recovery --out E:\recovery.key   # private half to FILE, public half printed
dbabrain backup_restore vault-key --dbabrain                         # dbabrain's identity, into the secret store, once
dbabrain backup_restore certificate-files                            # each verified row's file: proven / missing
dbabrain backup_restore certificate-files --apply                    # write the missing ones, read back, proven
```

Configured in `store_config.json` `certificate_vault` (`store_certificate_vault` in the reference):
`file_folder` (never `data/` - a deploy overwrites the worker's), `identity_ref`,
`recovery_recipients` (at least one `age1...`). The store is shared, so the same command on the
worker and on the master leaves a copy on each. A file there is opened and proven, **never
rewritten**; one that does not prove is a stop. `take-certificate --apply` writes its row's file;
`--delete-at-source` refuses until that file stands and proves on this node. Without the block, or
with no recovery key yet, no file is written and nothing is deleted at its source - said by name.
Opening is held for the right key only: an old key opens what was sealed for it and nothing after,
a wrong key, no key, a damaged file or a missing age library each refuse by name.

**Never lost** is the store's to keep: once the server's copy is deleted, the vault row is the only
one. The store's own backups were switched off on 2026-11-09 (0.37.0 sheet §1.4) - turn them back on
before deleting a pair at its source.

## The step functions (2.5.0, item 2.2.0.5)

*Read by the pages and MCP (S7, 2.6):* the Restores table says the step a restore failed at and whether running its
`restore_id` again recovers it, and folds its `run_steps`; a server's backup section lists the backup steps left
open for the next backup of their kind ([06](./06_reports_app.md)); MCP `read-store` reads `run_steps` (an open table
of the `backup_restore` group since 2.6.0.2).

**The steps of every backup and restore kind are rows of the store; the code holds only the functions** (the
operator, 2026-12-17: *each backup and each restore has its list of steps, kept in the DB*). The lists - which kind
runs which steps, at which number, under which name, which can be recovered and which entry field switches a step
off - are the backup catalog's (`flow_kinds`, `flow_kind_match`, `flow_kind_steps`, `flow_steps`, loaded from
`dbabrain/db/catalogue/flow_steps_seed.json`, changed by `db flow-steps`; [01](./01_runtime_store.md)). The code's
side is one registry, `dbabrain/backup_restore/steps.py`:

- `STEP_FUNCTIONS` maps each name of the reference's `flow_step.step_function` enum to a `StepFunction`: `run`, the
  function that does the step's work, and `plan`, its plan form. Nothing in it says a step's number or title (rules
  [R60](./rules.md#r60): the registry, the reference and the seed are held to each other).
- **A plan form is read only.** Asked at step 0 with a `StepContext` (the entry, its stated fields, the catalog, a
  restore's `Prepared` and chain), it answers the declared `output_step_plan`: `planned` with its `facts`
  (`output_step_plan_facts` - what it acts on: the repository, the target, the files and their types ...), `off`
  with the entry's field and its value, or `refused` with why. It writes no row and sends no command to a host
  (`tests/backup_restore/test_each_step_function_answers_its_plan.py`).
- **`plan_kind`** is step 0: each step of the kind's list in order - `off` where the entry states one of the step's
  `off_by` fields false (`stated_off`; the first one false is said, with its value as JSON text), else its plan
  form. A field the entry does not state, or a switch that is not true or false, is refused by name - never a
  default. A plan form may itself answer `off` where a field of the entry decides it (a metadata phase the entry's
  `server_metadata.phases` does not list).
- `backup_fields(job)` is a backup job's `offload_*` record as its entry states it (`lib.offload`), refused by name
  for an entry `upgrade-config` has not reached; `restore_fields(job)` is a restore entry's `server_metadata`
  (`enabled`, `phases`).
- **A restore's apply steps** read the chain as `chain_of_planner` gives it: each `restore-full` / `-diff` / `-log`
  step with its database and its files (name, file type). One step over several types is named by all of them, in
  the order they go in (`RMAN_L0 + RMAN_L1 + ARCHIVELOG`); a base the chain lacks is refused, an incremental or a
  log it lacks is a step that applies nothing.
- **A recover step** (`backup_recover_full`, `_diff`, `_log`) lists the open steps of earlier runs of its level on
  the same server: `run_steps` rows `failed` and `recoverable: yes` (`db.flow_steps.open_backup_steps`).
- `step_name(template, facts)` fills a step's name (`Copy to {repository} started`) from its plan's facts; a field
  the plan does not answer is refused by name. `runnable(function)` is the function that does a step's work,
  refused by name where this version holds none.

### A restore runs from the store (S3)

`dbabrain/backup_restore/restore_flow.py` is a restore's run; `workflow.run_restore_by_id` calls it with the
`_RestoreSay` that says each row.

- **Step 0** (`plan`) finds the entry's kind - the one live kind whose every match the entry holds (`db_type`,
  `action`, `oracle_restore_method`; none or two refused by name, `db.flow_steps.kind_of`) - and reads the chain
  ahead (`chain_ahead`: onto another machine the chain the copy would bring, `plan_transfer` with the catalog's
  types, `steps.chain_of_files`; in place the planner's dry run). It opens the run row (phase `planning`), asks
  every row's plan form (`plan_kind`), and writes the rows into `run_steps`: row 0 `done` with its facts, the
  others `planned` or `off` with the entry's field and value. A refused plan is row 0 `failed` and the run
  `refused`: nothing copied or restored.
- **Each row** then runs through the registry (`runnable`): `running`, then `done` with the facts its run answers
  (`output_run_step`), or `failed` with why. Its `recoverable` is the step's, `no` where running it again cannot
  mend it - a copy whose file differs from its catalog (`CopyNotProvenError`), a check that found a database
  corrupt. A step the plan said has nothing to act on (a copy in place, no certificate, a chain with no
  differential) is said with the plan's reason and recorded `done`.
- **The apply steps** take the chain's operations by the operation (`restore_flow.APPLIES`): SQL Server's full,
  diff and log each their own row, a PostgreSQL or RMAN chain one row, an `imp` import one. The plan holding an
  operation no row runs is refused by name.
- **A killed run** leaves its row `running`; the sweep that closes the run (`close_ended_restore_run`) closes it
  `failed` with why (`close_running_steps`).
- **A rerun** (S4) carries a failed run on, starts afresh over a newer chain, or is refused at step 0 - *A failed
  restore is recovered by its `restore_id`*, above.

### A backup runs from the store (S5)

`dbabrain/backup_restore/backup_flow.py` is a backup's run; `workflow.run_backup` calls it per due job, and
`workflow._offload` marks the repository rows of the run it copies.

- **Step 0** (`backup_flow.plan`) finds the job's kind on its `db_type`, its stated `level` and an Oracle entry's
  `oracle_backup_method` - never the job's name (Q10; a job stating no level, no kind or two is refused by name). It
  opens the catalog's run (`backup_runs`, `RUNNING`, `job_run_id` the claim) before anything reaches the host, asks
  every row's plan form and writes the rows: row 0 `done` with the kind and its number of steps, an off row with
  the entry's field and value and its name said by the field's own name (`Copy to repository started`). A row whose
  plan is refused - a function with no run in this version, a step that cannot run and is not switched off (its
  reason names the field that would switch it off) - is row 0 `failed`, the run `ERROR`, and nothing reaches the
  host. A dry run is this step alone (`dry_rows`): nothing opened, written or said.
- **Steps 1-3 and the recover steps** run through `run_own_rows`: each row `running`, then `done` with its facts or
  `failed` with why. The backup's end (`backup_done`) is `recoverable: yes` where its files are on disk and only
  their proof or their record is missing (a hash cut short, a catalog that could not be written), `no` where the
  engine wrote nothing usable (section 5.2 of the plan). An operator's stop or a host nothing ran on fails
  `backup_started`, `no`. The catalog's row step 0 opened is the one `record_backup` writes (`backup_run_id`):
  one run, one row.
- **A recover step** (a DIFF or LOG kind's `backup_recover_full`, `_diff`, `_log`, before its backup) reads the open
  steps of earlier runs of its level on the same server, says them, and carries them on before tonight's own backup
  (S6, *A later backup carries on an earlier run*, below).
- **Steps 4-10** are the repository's (`_offload`): each row `running` / `done` / `failed`, or left `off`; the pass
  for an earlier run reads that run's rows (`steps_of_run`). A run from before 2.5.0 has none: its messages are
  named from its entry's kind, its rows not written. A refused end fails only the last row.
- **A run killed between steps** leaves its row `running`; the offload pass closes it `failed` with why once no
  process of the entry runs - its backup jobs and its offload (`close_orphans`). The adoption of a run that died
  (`adopt.py`) writes the catalog row its step 0 opened (`open_backup_run`).

The tests: `tests/backup_restore/test_a_backup_runs_the_steps_of_its_kind.py`,
`tests/backup_restore/test_a_backup_fails_at_each_step.py` (one failure at each step).

### A later backup carries on an earlier run (S6)

`dbabrain/backup_restore/backup_recover.py` (`carry_on`) is what a recover step does with the rows earlier runs left
`failed` and `recoverable: yes` on its server (`db.flow_steps.open_backup_steps`): a DIFF those of FULL and DIFF runs,
a LOG those of all three, a FULL none. Each run in turn, the oldest first:

- **Its hash was not finished** (`backup_done`): the step is claimed (`claim_failed_step`, so two runs never take
  it both) and the run's unhashed files are read by the scrub (`verify_backup_files`, `unhashed_of_run`), within its
  own entry's `late_hash_window_seconds`. Past it the file is deleted at its source unproven, as the scrub does, and
  the row is `abandoned`, the run that stands in for the file named; the run's proven files still go on.
- **The catalog could not be written** (`backup_done`, no file of the run in the catalog): the run kept its whole
  receipt, in `runtime/receipts/<job_run_id>.json` and on its `backup_done` row, and is recorded by the seconds since
  its backup ended (`unrecorded.carry_on`). Up to `late_hash_window_seconds` each file is hashed now and held to the
  receipt; up to `unrecorded_recover_window_seconds` every file must be the size and sha256 its receipt names. Neither
  takes a file last written after the backup ended. One file that differs, or a run past both windows, is abandoned:
  its files are written to the catalog as never proven and deleted at their source, the run that replaces it named.
  With no receipt nothing says what the run wrote: past the first window it is abandoned and no file is touched. A run
  whose process died is left to its entry's next run, which takes in what it wrote (`adopt.py`).
- **A repository step failed**: that run's offload, by its own entry, claimed as any offload is. It is not tried
  again before the entry's `offload_retry_interval_seconds` has passed since it failed.
- **A row is `recovered`** (`recovered_by_backup_run_id`) only on evidence: the offload closed it, or every file of
  the run is where the step brings it (`proven_steps`: copied and verified, encrypted, gone from the source).
- **Abandoned**, with why on its row: a run whose entry is no longer in the configuration, or whose files were gone
  from their server before they were copied. An entry switched off, or one the loader refuses, keeps its runs open.

What became of each run is one message, after one naming what was found - both only when something is done for one of
them: a LOG runs every few minutes, and a run that only waits is named by step 1 and on the recover step's row. A
recovery that fails leaves the earlier run's row open, fails the recover step's own row (`recoverable: no`: the next one reads the earlier rows itself) and never
holds tonight's backup back (Q4). **The offload pass** does the same for a run with a repository step failed and no file
left to copy - the whole recovery of an entry no DIFF or LOG follows; the rows it closes are `done`, no backup did it.

**The two windows are the entry's**, never the code's: an entry that states neither holds none and what needs one
refuses by name, `unrecorded_recover_window_seconds` below `late_hash_window_seconds` refuses the entry, and what
`upgrade-config` writes is the field's `upgrade_writes` in the reference (`shared_objects.upgrade_writes`).

**A full that is lost** (Q5, `lost_full.py`; SQL Server - PostgreSQL's script and RMAN take a full by themselves where an
incremental has no base). Before a differential is claimed, two records are held to each other, per database it takes:
the catalog's fulls of the server, and the engine's own - the base its next differential stands on
(`sys.master_files.differential_base_lsn`, a full's checkpoint LSN) and its newest full in `msdb`. By the numbers only.

| State | When | What is done |
| --- | --- | --- |
| `whole` | the engine's base is a full the catalog holds, proven, at its source or on the repository | the differential |
| `lost` | the base is a full the catalog knows and holds nowhere proven; or the engine has no base and neither record holds a full | the server's active full job that takes the database runs first, for those databases only, then the differential |
| `unsure` | one record not read, a full the catalog does not know, one that waits for its hash, one with no checkpoint LSN | said in step 1, no full run; the differential runs as before |

The full is a run of its own, with its own steps and messages, and its step 1 says for whom it is taken and the
evidence; the differential's step 1 says it was taken. It is not due by its schedule, and is not run again within its own
`retry_interval` of its last start. With no active full job that takes the database, step 1 says so. Each database's state
is kept on the differential's `backup_recover_full` row (`bases`).

The test: `tests/backup_restore/test_a_later_backup_recovers_an_earlier_run.py`.

### A backup job states its level (2.5.0, Q10)

Every backup job states a required `level` - `full`, `diff` or `log` - declared in the reference: the kind of backup
it is, whose list of steps its run follows. It is read with `env.BACKUP_LEVEL`, never in its place: a level the job's
`BACKUP_LEVEL` contradicts refuses the entry when the file is read (one run, one level). A job of
`restore_config.json` stating none breaks its model and is left out by name; one loaded from elsewhere is refused
inside its own run.

`upgrade-config` step `backup-level` writes each job's level from what it states (`lib.backup_level.level_of_job`):
its `BACKUP_LEVEL` in its engine's word (SQL Server `FULL` / `DIFF` / `LOG`, PostgreSQL `full` / `incr`, Oracle `0` /
`1`), else the files its script writes when they are of one level (`pg_archive_wal` and the archivelog script write
logs: `log`). A job neither tells, or whose stated level its `BACKUP_LEVEL` contradicts, is named as a conflict, and
its file is not written. `backup-add` writes a level the same way and refuses a job it cannot tell. On the master's
configuration (read 2026-12-18, read only) every one of the 40 backup jobs gets a level and none is a conflict.

## Event Shape: One Bracket Per Run, Steps Are Phases

Every run emits **exactly one `START` and exactly one terminal event** (`END`, `ERROR` or
`TIMEOUT`), under the command that names the operation. Everything inside it is a *phase* of that
same command, never a command of its own:

```
▶️  restore-workflow START
    restore-workflow COPY_START      <- plain: a step, not a run
    restore-workflow COPY_DONE       <- plain
✅  restore-workflow END
```

`START` maps to `started` and `END` to `success` in `message_type_for`; a step phase like
`COPY_START` is deliberately **not** in `_PHASE_TYPES`, so it falls through to the level and
renders plain. That is the whole mechanism — a step is quiet because it is unregistered, and a run
is loud because it is registered. Adding a step needs no change to the type map.

Four conventions used to coexist, and the same copy step appeared three different ways depending
on how it was invoked:

| Was | Now |
| --- | --- |
| `command="restore-latest.certificate"`, `phase="START"/"END"` — a step wearing ▶️/✅ like a run | `command="restore-latest"`, `phase="CERT_START"/"CERT_DONE"/"CERT_ERROR"` (the command went with the SMB route in 2.2.0) |
| `command="backup.timeout"` / `"restore-workflow.timeout"`, `phase="ERROR"` | the run's own command, `phase="TIMEOUT"` |
| `prune` emitted only `END` — "how many prunes ran" was unanswerable | `START` … `END`/`ERROR` |
| `restore-by-id` emitted **nothing at all** | brackets itself, like every other entry point |

**The two that were silent are the ones that mattered.** `restore-by-id` returns before the block
that brackets every other subcommand, so a restore driven by an operator or a Telegram command
reported nothing while the same restore through the scheduler reported four events. And
`COPY_START`/`COPY_DONE` lived in `run_script_restore`, which the scheduler stopped calling in
2.69.52 when it moved to `restore_by_id` — the transfer came across, the announcements did not, so
a remote drill went quiet for 41 minutes between `START` and `END`. Both are exactly the failure
these events exist to prevent: silence that cannot be told apart from a hang.

**A dry run is bracketed too, in its own words** (0.38.0, 1.341). `restore-by-id` with
`"dry_run": true` said *Restore X started.* and *Restore X finished: done.* to the entry's group -
a database restored, to whoever read it, when nothing had been touched. It now says *Restore X dry
run started. Nothing will be restored.* and *Restore X dry run finished: the plan was read, nothing
restored.* (a failure: *Restore X dry run FAILED.*), its events carry `dry_run: true`, and the
command's own answer says the same.

`restore_by_id` takes an optional `on_phase(phase, message, extra)`. It decides *what happened*;
the caller decides *who hears about it*. An emit that raises is swallowed — reporting is not the
restore.

## A Restore Verdict Can Never Be Greener Than Its Databases

A per-database failure is caught on purpose so one broken chain does not cost the other five
databases their restore. That deliberate tolerance is exactly what made the reporting lie: the
verdict was hardcoded.

```python
success_count = sum(...)          # computed
failed_count  = sum(...)          # computed, logged
...
"status": "DRY_RUN" if dry_run else "SUCCESS",   # and then ignored
```

On 2026-08-08 the 02:00 `ACME_TO_MSSQL2025_DOCKER` drill restored five of six databases, never
restored `APPDB_Prod`, and sent `✅ Restore workflow finished. status=done`. The database was left
in RESTORING and unreachable, and the only record of the failure was inside
`per_database_restore_status`, which nothing read. Fixed at all three layers that had the same
shape, because fixing one still left the next one green:

| Layer | Rule now |
| --- | --- |
| `run_scheduled_restores` (`workflow.py`) | "did not raise" is not success — the engine verdict **and** the per-database map are both checked, and the ERROR names the databases |

Per-database status is only ever `SUCCESS`, `SUCCESS_RESUMED`, `FAILED` or `DRY_RUN` (`SKIPPED` is
a *step* status, never a database one), so this cannot turn a healthy run red.

## Restore SQL Behaviour: RESTORING State Guard

When `common.restorestep.sqlserver` writes the RESTORE DATABASE SQL, it first checks whether the target database needs to be switched to single-user mode. The generated guard is:

```sql
IF DB_ID(N'<db>') IS NOT NULL
    AND DATABASEPROPERTYEX(N'<db>', N'Status') != N'RESTORING'
BEGIN
    ALTER DATABASE [<db>] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
END;
```

The `DATABASEPROPERTYEX` check was added to handle the case where a previous run left the database in RESTORING state (i.e. `RESTORE DATABASE … WITH NORECOVERY` completed but `RESTORE WITH RECOVERY` never ran). A database in RESTORING state has no active connections, so skipping `SET SINGLE_USER` is safe. Without this guard, `ALTER DATABASE` raises an error and the restore is aborted.

The container-to-container drill (`dbabrain/common/restore_scripts/sqlserver/mssql_restore.sh`) needs the same guard
and now carries it, written against `sys.databases.state` (`0` = ONLINE) since that script drops and
rebuilds each database rather than restoring over it:

```sql
IF DB_ID('<db>') IS NOT NULL
BEGIN
    IF (SELECT state FROM sys.databases WHERE name = '<db>') = 0
        ALTER DATABASE [<db>] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
    DROP DATABASE [<db>];
END
```

Without it the drill could not recover from its own failures: a run that died between NORECOVERY and
RECOVERY left the database in RESTORING, and because `run_sql` uses `sqlcmd -b`, the rejected
`ALTER DATABASE` failed the *next* run too — so every later drill inherited the wreckage of the first.

## Which Backup File the Drill Picks (`pieces()`)

The shell drill (`mssql_restore.sh`) has no backup catalog: it finds each database's FULL/DIFF/LOG chain by listing
`<backup_dir>/<db>/<LEVEL>/` and ordering the names, so **the naming convention is the chain
metadata**. A piece is therefore eligible only when its name is exactly what the backup job writes,
`<db>_<LEVEL>_<YYYYMMDD>_<HHMMSS>.<bak|trn>`; `pieces()` enforces that with a single regex and
everything downstream consumes its output.

The rule is narrow because both ways of loosening it silently restored the wrong thing, and both were
live on the CLOUD lab at once:

- **A file belonging to another database.** A stray `test_db_01_FULL_01.bak` left in
  `mssql_ha_db/FULL/` sorted after every `mssql_ha_db_FULL_2026*.bak`, so `sort | tail -1` handed
  RESTORE a *different database's* backup. It restored happily — as `mssql_ha_db`, with data files
  named `test_db_01.mdf` — and the genuine `test_db_01` restore then failed with
  `Msg 1834: the file '/var/opt/mssql/data/test_db_01.mdf' cannot be overwritten. It is being used
  by database 'mssql_ha_db'`.
- **A file with the right prefix but no timestamp.** `test_db_01_LOG_01.trn` survived the
  stamp-extracting `sed` unchanged, so the "is this log newer than the FULL?" comparison tested the
  literal filename against `20260805_085205` — which any letter wins — and a pre-FULL log was always
  selected, failing with `Msg 4326` ("the log in this backup set terminates at LSN …, which is too
  early to apply").

Note what the script does *not* do: it never asks SQL Server what is inside a file (`RESTORE
HEADERONLY` / `FILELISTONLY`), so a file that does not follow the convention is ignored rather than
guessed at. The scheduled drill runs through `restore_by_id`, whose SQL Server planner does read the
headers - `list-backup-files` answers each piece's LSNs, and the chain is held to them (*A SQL
Server chain is held to its LSNs before anything is restored*, above).

## Where a Restore Reads the Instance's Metadata Bundle (0.40.0, 1.376)

The operator, 2026-11-15: *restoring metadata must be a field of its own, required ... and when yes,
from the repository or from a server_id, and from which path - it can be another folder than the one
holding the backup files*. Decided 2026-11-16, the existing `server_metadata` block:

```json
"server_metadata": {"enabled": true, "source": "repository", "path": "/mnt/nas/SRV-01/_instance",
                    "artifacts": [...], "phases": [...]}
```

- `enabled` is required on every restore entry - `false` on PostgreSQL and Oracle, whose logins are
  inside the physical backup the restore lays down.
- `source` (required when on): `node` - the dbabrain node's own export, `runtime/instance_bundles/<server_id>`;
  `server` - a folder (`path`) on a `server_id`, every file pulled to the node; `repository` - `path` on
  the source's repository (its backup entries' `offload_server_id`), the sealed bundle pulled and
  decrypted on the node.
- A backup entry's `repository_path` is where its offload carries the bundle after each backup that
  exported one: the bundle folder packed into one tar, **sealed with age for the server's repository
  key on the node** (the repository never holds it in the clear - it holds login password hashes and
  credentials), pushed with a manifest (`instance_bundle.tar.age`, `instance_bundle.json`: sizes,
  sha256, the key) - each push proven on arrival. Step 5 of the backup says it; a bundle that could not
  be carried is a `❌` line there and the backup stands. A bundle exported with no `repository_path`
  is a `⚠` line at step 5 (`kept on this node only`, 1.5.0, 1.451): it is lost with the node, and a
  restore elsewhere reading `source: "repository"` finds nothing.
- **Step 3 always says the instance's metadata** (1.5.0, 1.451; the operator, 2026-11-15: metadata
  steps are always said) - one line, whatever the entry: `✅ instance metadata exported · kept on this
  node` or `· carried to <path> at step 5`, with `· WARN: <gates>` when the export warned (the gate
  names to read in its evidence file); `⚠ instance metadata export failed: ...`; `- not exported by this
  entry (server_metadata off)`; `- not exported - the backup did not finish`; and for PostgreSQL and
  Oracle `- inside the backup` (`pg_basebackup` copies the cluster's roles, RMAN the controlfile and
  spfile). Until 1.5.0 it named only a failed export, so an exported bundle, an entry with it off and a
  backup that needs none read the same.
- **A failed export is a warning on the run, on step 3 and on step 10** (2.5.0, 2.2.0.3). It never fails
  the backup - it runs only after a good one - but the run row's `level` is `warning` (status `DONE`), step 3
  is sent at `warning`, and step 10 names it: `⚠ instance metadata not exported - <why> (the backup stands;
  step 3 says it)`, at `warning` when nothing failed. Step 10 reads it off the backup's own run row
  (`backup_runs.job_run_id`), so a later pass that ends the process says it too. Until 2.5.0 the two SQL
  Server FULLs of 2026-12-16/17 sent a green step 3, a *Backup process done* with no word of it, and a
  `logging` run.
- **What crosses from the block into the export's or the replay's request is what that request declares**
  (2.5.0, 2.2.0.2): `input_sqlserver_instance`, read from the reference (`lib.models`, the object
  `COMMAND_REQUESTS` names for `sqlserver-export-instance` / `sqlserver-replay-instance`). The block's own
  fields are `ServerMetadataPlan`'s (`enabled`, `artifacts`, `target`, `phases`, `on_unsupported`, `source`,
  `server_id`, `path`, `listing_timeout_seconds`, `repository_path`, `note`) and never cross; a field the
  request declares (`credential_name` ...) is carried; a key neither declares is refused by name when the
  entry is read - a block switched off too - never carried and never dropped. Until 2.5.0 every key the
  parser did not name itself was carried, so the block's `note` crossed and 1.635's strict request refused
  the export of every SQL Server FULL with one (`request.note: Extra inputs are not permitted`); a restore's
  replay would have been refused the same way. `server_metadata.block_fields` / `request_fields`; held by
  `tests/backup_restore/test_backup_server_metadata.py`.
- A restore that fetched a bundle replays from a folder of its own and removes it when the phase is
  done; a bundle that cannot be had skips the phase with why (step 3 / 9 FAILED, a warning) and never
  loses a restore.
- `upgrade-config` (`stated-integrity`) writes `enabled: false` where an entry said nothing, `source:
  "node"` where one replayed metadata (the export it read), and `repository_path: ""` on backup entries
  that export it.
- `dbabrain.backup_restore.instance_bundle_store`; held by
  `tests/backup_restore/test_a_restores_metadata_comes_from_where_its_entry_says.py`.

## A Physical Restore Brings the Source's Logins With It

Oracle RMAN duplicate and PostgreSQL `pg_basebackup` restores are *byte* copies, so the restored
instance carries the **source's** users and passwords — for PostgreSQL, `pg_authid` and everything in
it. Two consequences bite immediately after a drill and neither is a failure of the restore:

- **The target's own credential in the secret store goes stale.** After `CLOUD_PG_TO_CLOUD2`, the
  restored `pg_ha_cloud2-primary` no longer answers to `POSTGRE_203_0_113_121_POSTGRES`; it answers
  to `POSTGRE_203_0_113_188_POSTGRES`, the source's. Verified by comparing `md5(rolpassword)` from
  `pg_authid` on both hosts — identical for `postgres` and for `replicator`.
- **Replication on the target stops.** The target's standbys still present *their* old `replicator`
  password to a primary that now expects the source's, so the log fills with
  `FATAL: password authentication failed for user "replicator"`. The cluster is a single restored
  node until it is rebuilt, which is what the `restore_config.json` note for these entries means by
  "losing its replication is acceptable".

So a drill is verified against the *source's* credentials, and "cannot log in to the target with the
target's stored password" after a restore is the expected outcome, not a finding.

## Every backup run in the catalog (0.34.0)

The scheduled `backup` pass writes each run - a failed one too - into the backup catalog
(`backup_runs` + `backup_files`, `docs/01_runtime_store.md`) from the files `backup-database`
answered (`docs/13_common.md`, *`files`*): the server, the database, the file's name, type, path and
size, `checksum_after_backup`, the engine's verdict, and the FULL a DIFF or LOG belongs to.
`record_in_catalog` in `backup.py`.

Two outcomes are new, both on the operator's rule (2026-10-29: *every run is saved and verified*):

- **A file left unverified makes the run an error** - no hash, or the engine's check failed. The
  message names it: `written but not verified: APPDB_FULL_...bak (hash_failed)`.
- **A catalog that cannot be written makes the run an error**, the reason on the run row. A backup
  that ran and was not recorded is not one a restore can find.

### Is the file still there, and still the same? `verify-backup-files`

```bash
python -m dbabrain.backup_restore.cli verify-backup-files [--backup-id ID] [--server-id ID] [--limit 500]
```

Read-only on the servers. The catalogued files checked longest ago (or never) come first; each is
hashed on its own server at its `host_path` - the server's own path, so a stopped container does not
stop the check - through `common.cli file-checksum` (a PostgreSQL base backup through its
`backup_manifest`, whose hash is the one stored), and the catalog holds the answer to the checksum it
stored: `on_disk`, `checksum_matches`, `state`. The answer lists `mismatch` - a backup changed after
it was written - and `missing`, and exits 1 when there is either; a file in no mount of its
container, or an entry no longer configured, is `skipped` with the reason.

**The rolling scrub** (0.35.0, 1.218) is this, after every successful backup run, for that entry:
its `scrub_files_per_run` older files (stated on the entry since 1.366, `20` written by
`upgrade-config`; 0 off), checked longest ago first, so within days
every file on disk has been re-read - ransomware encrypts last week's backups, not tonight's. A file
changed after it was written, or gone, makes the run's alert **CRITICAL** and names it
(`SCRUB: 1 stored backup file(s) changed after they were written ...`); the backup itself stands
DONE. Otherwise the message ends `- 20 older file(s) re-hashed, all unchanged`, and the run row's
metadata carries `scrub` (`checked`, `match`, `mismatch`, `missing`, `error`). Three or more changed
or gone engage the lockdown (1.220).

**A backup script's receipt is JSON lines, each held to its declaration** (2.2, 1.620; the operator, 2026-12-15:
*JSON in, JSON out, declared - where the tool has no JSON, print a compact JSON string and load it in Python*).
The seven backup scripts (`mssql_backup_database.sh` / `.ps1`, `pg_basebackup_database.sh`, `pg_archive_wal.sh`,
`oracle_rman_database.sh`, `oracle_rman_archivelog.sh`, `oracle_exp_windows.cmd`) print one
`{"backup_file": ...}` line per file (`output_receipt_backup_file`, its `chain` an `output_receipt_chain`) and end
with one `{"result": ...}` line (`output_script_result`: `status`, `level`, `databases`, `encrypted`,
`archived_wal`, `retention_days`, `instance_metadata` ...); a refusal is `{"result": {"status": "error",
"reason": ...}}` on stderr. Each line is built by the script's own helpers (bash `json_text` / `json_int` /
`json_bool`, PowerShell 2 `Get-JsonText` / `Get-JsonInt`, the 8i host's JScript `jt` / `jn`), which escape
any text - a quote, a backslash, a tab, a newline - so a value never breaks its line. `lib.script_receipt`
loads each line and checks it against `output_script_line`: a line that is no JSON but names a receipt key,
a line that breaks its object, or two objects on one line is a problem, and a run with a problem is not
`ok` even when its last result says so. Only the last result speaks for the run. Until then the receipt was
`FILE<TAB>k=v...<TAB>path=...`, `RESULT=ok k=v` and `INSTANCE_METADATA=` text split back in Python: a size
of `12G` was read as a size, and a note with a tab moved every field after it.

**One entry that cannot be read stops only itself** (2.2, 1.622). `load_backup_jobs` keeps such an entry
out of its answer with its reason - `refused`, each an `output_refused_backup_entry` (`backup_id`, `index`,
`active`, `reason`) - and loads every other entry. It was refused for the whole file: on 2026-12-15 one
entry (`offload_delete_source` true on an RMAN entry, which `lib.offload` refuses) stopped every backup
pass on the worker for 18 minutes. A scheduled pass says each active one kept out as an ERROR of
`backup_restore.entry_refused.<backup_id>` - once per reason, not on every pass - and an END when it loads
again (`say_refused_entries`, items `output_refused_entry_said`); `backup --backup-id` of one answers why;
`list-backups` names them first. Registering (`backup-add`, `entry-active`) still loads the candidate
document with `strict=True`: a document with an entry kept out is never written. A guard holds the
estate's own `restore_config.json` to keeping none out.

**A hash step its run could not finish is finished by the next scrub** (2.2, 1.621). A run whose hash
failed - an SMB1 read of a 6 GB Oracle 8i dump reset half way, 2026-12-14 - records its file
`verdict: hash_failed` with no checksum: never offloaded (a copy is proven against that checksum), never
encrypted, never released at its source. The scrub that reads such a file finishes the step: when it is
read at the size its script stated and was last written no later than its backup ended, the hash becomes
its first checksum - once, `checksum_taken_late_at` saying it was late (catalog schema 18), the row hash
still the row as written - its `verdict` is `ok`, and the next offload takes it. Otherwise it stays
`unhashed` with the reason, a WARNING line - never "changed", which it cannot be with nothing stored.
The answer is declared: `output_backup_scrub`, its lists `output_scrub_file`, `output_scrub_skipped`,
`output_scrub_pruned`, `output_scrub_unhashed`, `output_scrub_hashed_late`; the catalog's step
`output_late_checksum`.

**Only within the entry's `late_hash_window_seconds`, and how late is kept** (2.2.0.1). The 8i dump above
was hashed 48 hours after its backup, then copied, encrypted and released: what that read proved was its
size and an older modified time, not that nothing touched it while it lay unproven on its share (the
operator, 2026-12-17: *why hash a file of unknown origin late?* - and then: *keep it within a stated
window, e.g. 1500 s: a LOG chain whose hash failed is lost without it*). The window is counted from the
file's `backup_ended_at`. Within it the late hash is taken as above and the row records the seconds from
the backup's end to the hash, `checksum_late_gap_seconds` (catalog schema 19, which fills it for the rows
hashed late before it - on the estate one, 172164 s). Past it the scrub deletes the file where it lies
(`delete-verified-file`, held to the bytes and sha256 it just read), prunes the row with why and leaves
its verdict `hash_failed`, so no copy, encryption or restore ever takes it, and names the run standing
in for it: the first run of the entry at its level that started after the file's own and ended `DONE`
(`replacing_run`). Never while a lockdown is on, never a base backup directory, never a file outside its
entry's backup folder: each is said, and the file waits for the next scrub. A failed run does not scrub,
so it is the next run that reads its file: a daily FULL's retry an hour later is past 1500 s and the
FULL is deleted (the retry stands in for it); a LOG every 15 minutes is read inside it and hashed late.
Step 3 says each such file on its own line, the run's row is a WARNING, its metadata counts
`discarded_count`, and the scrub's answer lists them as `output_scrub_discarded`.

**The repository folder check allows the instance bundle from the jobs its pass loaded** (2.2, 1.621):
`output_repository_check`. It loaded the configuration again mid-check; a configuration the loader refused,
pushed then, allowed nothing and failed a clean folder on its server's own `instance_bundle.*`.

**A file in a docker volume is read inside its container.** Some backups sit in a docker
*volume*, under `/var/lib/docker`, which the SSH user may not read; the runtime store's own backups
are one example. There, every scrub said `checked 0` and the run looked clean. Now, when the host
cannot hash a file and the engine runs in a container, the scrub hashes it inside the container,
by its own path. The ransom-marker listing falls back the same way. A scrub that still reads
nothing is a WARNING, `SCRUB could not read N stored file(s): <why>` (`scrub.unreadable`); it is
not a clean pass.

**A stored file its server cannot read is damaged, and a lost log is a broken chain** (2026-12-18). A
USB backup disk with bad blocks took one LOG file; every later scrub of that host failed whole on its CRC
error and WARNED 46 times that 13 files could not be read. Now the host hashes each file on its own
(`file-checksum`'s `unreadable`), and a file its server opened and could not read is:

- marked `state = 'damaged'` in the catalog, with `damaged_why` (the host's words) and `damaged_at`
  (catalog schema 20) - nothing is deleted, and later scrubs neither read it again nor say it again
  (`files_to_check`);
- a CRITICAL, said once, naming the file, its database and its type (`scrub.damaged`,
  `output_scrub_damaged`; `damaged_count` in the run's metadata);
- for a LOG, WAL segment or archivelog with no proven repository copy, a broken chain: the message says
  that no point in time from the end of the log it follows is restorable up to the next full or
  differential that needs nothing of it, or that the chain stays broken until one is taken (`chain_gap`,
  `output_chain_gap`, `lib.integrity.chain_gap`). One whose repository copy is proven says the copy
  carries it. Read by LSN / WAL position / SCN only, never by time (2.5.0.4): a SQL Server log whose first
  and last LSN are the same held no change, and one whose range other sound logs carry loses none - the
  file is still DAMAGED and CRITICAL, and the message says why its chain is whole (`chain_whole`). A file
  with no numbers in the catalog (`placed` false) is said as not known, never as broken;
- never used by a restore: the chain is chosen by position, and a damaged file is not held, so a plan
  that would need it is refused, its refusal and its plan naming the damage and the window it breaks
  (`position_chain.choose`).

A server the scrub cannot reach at all is unchanged: a WARNING, `scrub.unreadable`.

**A failed log run that leaves its file breaks the chain too.** A LOG, WAL or archivelog run that ends
in error with a file it wrote unproven (its verdict not `ok`) is CRITICAL and says the chain it breaks -
unless a later pass hashes the file within `late_hash_window_seconds`. The run's metadata carries
`chain_broken` (each an `output_chain_gap`). A run that wrote no log, or proved each, is said as before.

**Upgrading to schema 20 on PostgreSQL:** `backup_files.state` takes `damaged`, so the named CHECK
`backup_files_state_check` grows - a store built before it stops the start with `StoreTableNotAsBuilt`
until `db.cli widen-catalog-check --name backup_files_state_check --apply` (docs/01_runtime_store.md).

**A file its retention removed is pruned, not gone** (1.233). The backup scripts prune their own
folders (`find`, RMAN, the chain sweep) and tell the catalog nothing. So a stored file the scrub
finds gone is first held to the windows of every job that writes its folder. FULL, DIFF and LOG
are often three entries in one directory, and a LOG entry's shorter window cuts the FULL entry's
files. Past its type's window, it was the
window's: it is marked `state = 'pruned'`, with `pruned_by` naming the window, and it is neither
an alert nor a lockdown. Only a file gone while still inside its window, or one that is kept,
counts as gone. Without this, three ordinary retention removals engaged the lockdown on a
correct install. The run's metadata counts them (`scrub.pruned`). **A gone file's age is held to
the start of its backup** (`backup_started_at`, else its run's `started_at`; the end and the row's
own time only where neither is held - 0.39.0). A script cuts by the file's write time on the
server, which lies between the backup's start and end; held to the end, files cut on the window's
last seconds read as a few seconds inside it - gone. That engaged the lockdown of 2026-11-13 12:08Z
(five LOG files, cut at 14 days by the script at 12:07:39, their run ended 12:07:46). A PostgreSQL WAL segment is cut
by position, not by age: `pg_archivecleanup` removes everything before the oldest kept base
backup's START WAL. So a gone WAL segment that ended before the oldest present full base began
is the cleanup's (`pg_archivecleanup: before the oldest base backup kept`). On 2026-11-03,
twenty such segments, well inside their 7-day window, engaged the lockdown before this rule
existed.

**A file the offload released while the scrub ran is the offload's** (2.1.0, 1.508). The scrub lists
its rows, then hashes them; the offload deletes a file at source once its repository copy is verified
and marks the row pruned - possibly in between. So before a missing file counts as gone, its row is
read again (`BackupCatalogStore.pruned_now`): pruned by then, it is reported as pruned with the row's
own `pruned_by`, and no check is recorded against it. On 2026-12-03 three of the store's WAL segments,
released at 17:29:36-40Z and hashed at 17:29:42Z, engaged the lockdown for 34 hours.

**What ransomware leaves is looked for too** (0.35.0, 1.219). After each successful run the entry's
backup folder is listed by `lib.integrity.RANSOM_MARKERS` only - `read-me*.txt`, `*.L0CK3D`,
`*README*`, `*DECRYPT*`, `*RESTORE_FILES*`, `*HOW_TO_RECOVER*`, `*.locked`, `*.encrypted`, `*.crypt`,
`*.crypted` - through `file-checksum`'s folder form, so a clean folder costs one listing. A hit is
not a backup: the alert is CRITICAL (`RANSOM MARKERS in <folder>: ...`), the names are in the run's
metadata, and the lockdown is engaged. And each file the run wrote is held to the sizes of the same
database's and type's earlier backups: the entry's `size_anomaly_factor` times the median or that
fraction of it (3 written) is a WARNING (`SIZE far from its history: ...`, `size_anomalies`) - encrypted
data does not compress. Fewer earlier files than its `size_history_min` (5 written) is no history to
judge by. **Not yet**: a canary file with a known hash in each
folder (it has to be written onto every host first).

A verified run says so: `... finished: done - 3/3 file(s) hashed and verified`, and the run row's
metadata carries `catalog` (`backup_run_id`, `files`, `verified`, `unverified`, `level`). A
PostgreSQL job is handed `CATALOG_AFTER`, the newest WAL segment the catalog holds for that entry,
so the WAL job lists exactly what is new.

### The catalog's facts are signed with the node's data key (2.4.0.1)

The operator, 2026-12-18: *this is only to stop others changing the code and using it without registering with
dbabrain.dev*. Every registered node holds a data key only dbabrain.dev hands out ([16](./16_mcp_app.md)); since
phase 2.3 every writer of a fact a restore, a prune or a release acts on signs it in the transaction that writes it
(`db.data_signing`, catalog schema 26):

| Fact | Signed by | Column |
| --- | --- | --- |
| a backup file's row as written and its row hash | `record_backup`, `record_backup_file` | `backup_files.row_sig` |
| a first checksum a later pass took | `take_late_checksum` | `backup_files.late_sig` |
| where the repository copy is, the source's release | `set_backup_file` when it changes them | `backup_files.offload_sig` |
| a proven copy (`match`, `copied`, `recopied`) | `add_run_file`, `set_run_file` | `restore_run_files.proof_sig` |
| the RMAN chain named after a run | `record_rman_chain` | `backup_runs.chain_sig` |
| a correction | `correct_file`, `correct_backup_times` | `catalog_corrections.sig` |
| a restore's ordered chain | `plan_chain`, `append_chain` (signed again whole) | `restore_runs.plan_sig` |

The key is the one the certificate the node holds now names, opened from the node's store
(`data_signing.signer_here`); it is asked before a writer opens its transaction, and the `backup_restore` door asks
it right after the gate - so a node that cannot sign refuses by name (*register the node again*) before a file is
written on any server, never half way. Each signature covers the node's id, so a catalog copied to another node does
not verify there.

**The rows written before are signed once** (phase 2.4): `backup_restore catalog-sign-existing '{"by": "<admin>",
"apply": true}'` (`input_catalog_sign_existing`; a dry run without `apply`), on the admin's word. It reads the highest id
of each signed table first - a later row was signed by its writer - and walks each entry as `catalog-verify-chain`
does: a row whose hash holds is signed; a row from before the chain began is signed *as found*, counted apart; a row
whose hash does not hold, and every row of its entry after it, is **refused** and named in `data_signing_refusals` -
for ever (the operator, 2026-12-18, Q3): it reads `refused_at_migration` whatever it is signed with later, and its
file is restorable with the engine's own tools only. Late checksums, repository copies, proven copies (their hashes
must prove the copy), RMAN chains (must read as one), corrections and plans follow, each refused when it names a
refused file. The run is recorded once (`data_signing_runs`, catalog schema 27: who, the snapshot, every count); a
second is refused naming it. **Until it has run, the `backup_restore` door refuses every changing command**, naming
it (`data_signing.require_signed`). Not built: `dbabrain mcp register` does not run it at a node's first key, and the
watch says nothing daily - each refused command says it.

**The readers act only on a row that verifies** (phase 2.5, rule R61). `BackupCatalogStore.file_verdicts` is the one
reading of a file: its row as written, its late checksum, its repository copy when the file is read from the
repository (`repository`, or `read_from` naming the server it is read from), each correction; a row refused by
`catalog-sign-existing` reads `refused_at_migration` whatever it carries. `plan_verdicts` reads a restore's plan.
- **The copy gate** (every restore's staging copy and every offload): `copy_gate.refuse_unsigned` before the first
  file is hashed - `CatalogRowRefused` names up to five files and why, counts the rest, and nothing is copied or
  recorded for the run. A whole run, not file by file: a restore that applied the files around a refused one would
  restore a chain with a hole.
- **Continuing an unfinished restore**: a run whose plan does not verify is not gone on from; its database is refused
  as any other name the target holds, the refusal naming the run and why - a new run plans again.
- **Prune** (`prune.unsigned_paths` -> `verified_cleanup.delete_files(withheld=)`), **the source release** and **the
  repository's retention** keep a file whose row does not verify - prune not even when forced - and say it as kept,
  `signature: <state> - <why>`.
- `catalog-verify-chain` answers each entry's `signatures` (a count per verdict), or `signatures_unread` naming why a
  node without its key could not read them; the chain itself is still judged without a key.
- **The pages say it first** (phase 2.6): the server and fleet pages count the rows a restore would refuse above the
  file table and mark each `NOT SIGNED` ([06](./06_reports_app.md)).

### Proving the catalog was not rewritten: `catalog-verify-chain` (0.35.0, 1.224)

```bash
python -m dbabrain.backup_restore.cli catalog-verify-chain [--backup-id ACME_MSSQL_SALES_FULL]
```

The catalog is what every later check and restore trusts, so an attacker who wants a changed file
to pass rewrites its row. Each `backup_files` row carries `row_hash`, chained per entry to the row
before it (docs/01, schema version 5). This recomputes every chain and names, per entry, the first
row that is not what was written. An edited row breaks itself and every row after it, and so does
a removed row. It exits 1 when a chain is broken. Rows from before 0.35.0 have no hash and are
counted (`before_chain`), not judged. A check, a state change or an offload is not an edit: those
fields are outside the hash. **Not yet**: the copy of each chain's head off the estate. Without it,
someone who rewrites every hash from the start goes unseen. It needs the vault (V-1, D2).

### Correcting a file's type: `catalog-correct` (2.1, G-25)

```bash
python -m dbabrain.backup_restore.cli catalog-correct @correct.json
# {"file_id": 4711, "was": "FULL", "value": "EXP_DUMP", "reason": "an export catalogued before EXP_DUMP existed",
#  "by": "<operator>", "apply": true}
```

The two first Oracle 8i dumps were catalogued `FULL` before `EXP_DUMP` existed, and were retyped by a
scratch script that wrote the live store - and `file_type` is in the row hash, so the honest retype read
as tampering. The command takes the type the row holds (`was`) and the one it should hold (`value`), never
guessing either:

- the row holds `was`: the new type goes to the file and to every row that copies it (checks, restore files,
  copy attempts, chain files), recorded `how: applied` with the tables and row counts;
- the row already holds `value` (changed outside dbabrain): only the record is written, `how: recorded`, and
  only when the row's own hash proves it was written as `was`;
- a hashed row whose hash no longer holds as it stands is refused - something else changed it, and a
  correction would bury that.

Without `apply` the answer says what would be written. `reason` and `by` are required. Each correction is a
row of `catalog_corrections` (docs/01, schema 15); `catalog-verify-chain` hashes a corrected row as it was
written and counts it under `corrected`. Only `file_type` can be corrected by this command; a file's
`backup_started_at` / `backup_ended_at` are given to a row written without them by `catalog-chain-coordinates`,
from the source's own record, as corrections of the same table (2.5.0.3, [below](#chain-coordinates-catalog-chain-coordinates-1570)).

The request is the declared `input_catalog_correct` and the answer `output_catalog_correct` (its `rows`, table by
table, `output_catalog_correct_rows`). Since 2.2 (1.628) the request is held to its declaration, with its JSON types,
before the store is opened: an unknown key, `"file_id": "1"`, `"apply": "yes"`, a type nobody knows, or an empty
`reason` / `by` is refused by the field, and nothing is written (`backup_restore/catalog_correct.py`).

### A run's end is measured on the clock it started on (2.5.0, 2.2.0.13)

`backup_runs` 25517 (`ACME_MSSQL_192_0_2_53_LOG`, started 2026-12-16T12:00:39Z, ended 11:59:56Z) and 1378
(`ACME_MSSQL_0_2_50_SALES_NONPROD_LOG`, 2026-11-02 12:00:45Z / 12:00:23Z) ended before they started. Both moments were
the worker's `utc_now_text()`, and the worker host's clock is set back about a minute every day at ~12:00Z (Hyper-V
TimeSync; chrony: *Backward time jump detected!*, then *System clock wrong by 67.3 seconds*). A run's start is now
read once, and its end is that start plus its length on `time.monotonic()` (`lib/run_clock.py`, `RunClock`):

- a backup: `claim_backup_job` answers the run's clock; `run_claimed_backup_job(clock=...)` ends on it - the catalog's
  `ended_at`, each file's `backup_ended_at`, the job row's `finished_at`;
- a restore, a copy-only, an offload: the catalog holds the clock of each run it started in this process (an offload
  starts it to the microsecond, `start_restore_run(clock=RunClock.start(microseconds=True))`), and each run is ended
  with `set_restore_run(end=True)` - `copy_gate.close_restore_runs`, the offload, a refused copy. A run this process
  did not start is not ended on a clock it does not hold: refused by name. A restore's step-11 row is on the same
  clock (`_RestoreSay`).

Every writer refuses an end before the row's start by name, before it reaches the store: `record_backup`,
`finish_backup_run`, `set_restore_run(ended_at=...)`, and the sweep's `close_ended_restore_run` (its `now` is when it
found the run ended; set back below the start, it is refused and the next sweep closes the run). The two rows
already stored are corrected by `catalog-correct-run` (below).

### Correcting a run row's record: `catalog-correct-run` (2.5.0)

```bash
python -m dbabrain.backup_restore.cli catalog-correct-run @correct_run.json
# {"table": "restore_runs", "run_id": 21577, "column": "phase", "value": "done",
#  "reason": "its answer was refused by output_restore_by_id before 1.653 declared plain_deleted.recorded",
#  "by": "<operator>", "apply": true}
```

`catalog-correct` corrects a catalogued file; this corrects a **run row**, only where the store proves the new value,
and records it in `run_corrections` (docs/01, catalog schema 22): the value the row held, the proof, who and why. The
run row takes the value, so the pages and reports read it where they always read it. Two columns:

- **`restore_runs.phase`, `error` -> `done`** (2.2.0.11). Run 21577 (`A1A_PG_115_STORE_NOW_TO_ITDB01_NATIVE`)
  restored, checked its database, deleted its 409 plain files, and was then refused by its own answer's declaration
  (`plain_deleted.recorded`, declared since by 1.653): the pages counted a failed drill. Corrected only for a
  `restore` that says `error`, has ended, whose check says `databases_ok` >= 1 and `databases_failed` 0, whose every
  chain file is `applied` or `skipped`, whose every copied file is proven, and whose `error_text` is a
  `DeclarationError` naming only fields the reference declares now (`lib.model_rules.refusal_said` / `declares`). A
  run that really failed - a database, a chain file, a copy, any other error, a refusal the reference still makes -
  is refused, naming what failed. Each backup file the run used takes its result again (`last_restore_result`). The
  run's `error_text` stays as it was said.
- **`backup_runs.ended_at`** (2.2.0.13). Only a run whose end is before its start, and only to the end the store
  proves: its `started_at` plus its job's `duration_ms` (the `backup-database` script's length on the monotonic
  clock), read from `job_runs` or, once archived, `job_runs_history`. Any other value is refused, naming the proven
  one - a dry run first says it. It is the script's length, not the whole run's: the catalog and metadata steps after
  it are not in it, so the end corrected is the earliest the run can have ended.

Without `apply` nothing is written. The request is the declared `input_catalog_correct_run`, held before the store is
opened; the answer is `output_catalog_correct_run` (`backup_restore/catalog_correct_run.py`).

### Choosing a clean restore point after an attack: `restore-candidates` (0.35.0, 1.244)

```bash
python -m dbabrain.backup_restore.cli restore-candidates --backup-id ACME_MSSQL_SALES_FULL
```

An attacker sits in the network before the encryption starts, so the newest chain may already be
theirs. This lists each chain of the entry - a full and the files that need it - newest first, with
`verified` (every member `present`, hashed ok when written, unchanged when last checked; a member
found changed, gone or pruned makes it not), `ended_at`, the copies off the host, the last restore,
`before_first_signal` (it ended before the entry's first file found changed or gone, or before the
lockdown) and `candidate` - both. `first_signal` and where it came from head the answer. Read-only:
it lists, the operator chooses; a point-in-time restore inside a candidate is `restore-by-id` as
always.

**The new flow** (0.39.0, 1.358): a server's FULL, DIFF and LOG are three entries there, so the chains are
read across every entry of the backup_id's server (`backup_ids` names them) - one entry alone held only
fulls. A member released at its source counts as sound when its repository copy is proven
(`offload_state` verified; `on_the_server` beside `offloaded` says where each chain is) - read as before,
every offloaded chain was *not verified*. A chain is read by time - a full, then its database's files
until the next full - since `chain_parent_file_id` named an older full, or none, for a file written after
its full had left the server.

### The backups taken before the catalog: `catalog-backfill` (1.215)

```bash
python -m dbabrain.backup_restore.cli catalog-backfill --backup-id ACME_MSSQL_SALES_FULL            # dry run
python -m dbabrain.backup_restore.cli catalog-backfill --backup-id ACME_MSSQL_SALES_FULL --apply
```

A backup taken before 0.34.0 has no catalog row, so a restore's gate has nothing to hold it to: it
compares the copy with the source (`uncatalogued: compare_copy`), or refuses it (`refuse`). The
backfill does three things:

1. It hashes every file in each folder the entry's jobs write to, **on the server itself**, with one
   `file-checksum` call per folder in its `folder` form, through the container's mounts when there
   is one.
2. It leaves out what the catalog already holds, and any file modified within the entry's
   `backfill_settle_seconds` (600 written), which may be a backup still being written.
3. It records the rest with `baseline = 'backfill'` and `engine_verify = 'not_run'`. Each file's
   type and database come from the scripts' layout `<DB>/FULL|DIFF|LOG/`, and `_cert/` is CERT.

A backfilled checksum proves the file has not changed since the backfill, not that it was good when
written; the row says which it is. The command is a dry run unless `--apply`, and a second pass
writes nothing new.

**Each row is written whole** (2.5.0.3). On 100.250 two LOG runs cut by deploys (2026-12-17 03:47Z and 15:35Z)
left ten `.trn` files that a backfill took in with no `backup_started_at` / `backup_ended_at`, and every page placed
them on the day they were catalogued. Before a SQL Server or Oracle file is recorded, its source is now asked - read
only, the same `run-sql` as [`catalog-chain-coordinates`](#chain-coordinates-catalog-chain-coordinates-1570) - for its
chain coordinates and, on SQL Server, its start and end: `msdb.dbo.backupset.backup_start_date` /
`backup_finish_date` are the instance's local time and `time_zone` that backup's own offset in 15-minute units, so
UTC = local - 15 x `time_zone` minutes (`lib.chain_coordinates.msdb_moment_to_utc`; `time_zone` 28 on 100.250:
10:47:04 local = 03:47:04Z). The row is inserted - and hashed - with them. A file msdb does not hold, a `time_zone`
of 127 (msdb's *unknown*) and every Oracle piece keep NULL: `V$BACKUP_PIECE`'s `START_TIME` / `COMPLETION_TIME` are
DATEs in the host's clock with no offset recorded, and today's offset is no proof of theirs - never a guessed
moment. The answer's `chain_coordinates` (the declared `output_chain_coordinates_fill`) counts what was given -
`written`, `times_found`, `times_written` (a dry run: `would_write`, `times_would_write`), `times_not_known` - and its
`notes` say why a file got none; each of the first 50 `files` lists its `backup_started_at` / `backup_ended_at`.

### What a run that died wrote: catalogued by the entry's next run (2.2, 1.609)

100.250, 2026-12-15 07:47 (+07): the LOG run was running when the worker's container was replaced. SQL
Server finished the five `.trn` files and msdb recorded them, but the process that would have
catalogued them was gone; the reaper closed its row `TIMEOUT`, the 07:52 run catalogued its own, and
the log chain had a hole - every database's RPO read from 07:45 on, six hours red, while the files sat
on the disk. **Each run of an entry now first catalogues what its dead runs wrote**
(`backup_restore/adopt.py`, before the backup, never able to stop or change it; its answer is the
run's `metadata.adopted`):

- **A dead run**: a `job_runs` row of one of the entry's jobs closed `TIMEOUT` that no `backup_runs`
  row names, started within the entry's retention.
- **Its window**: from its start to the earliest of its reaping plus `backfill_settle_seconds`, the
  next run of the same job, and this run - two minutes either side for the host's clock.
- **Its files**: those the catalog does not hold in the entry's folders (one `file-checksum` per
  folder, as `catalog-backfill`), **of a type its script writes** (SQL Server's level: FULL + CERT,
  DIFF, LOG; a base backup; WAL; RMAN's levels, archived logs and controlfile; the archivelog job's
  archived logs and controlfile), modified in the window and settled. An `exp` dump is not adopted.
- **A folder shared with another entry**: another entry writing a type both write, **running** in that
  window, makes it wait for the next run; **dead** in it too, that type's files go to neither and are
  named (`catalog-backfill` takes them in by hand).
- **Recorded as the dead run's own backup run** (its `job_run_id`): `DONE` with the files, `ERROR`
  *nothing it wrote was found* with none - read once. Each file `baseline='backfill'`,
  `engine_verify='not_run'`, waiting for its repository copy when the entry offloads.
- **Its place in the chain**: SQL Server's LSNs and Oracle's SCNs (and RAC thread) asked of the source
  **before the rows are recorded** (2.5.0.3), with SQL Server's start and end in UTC from msdb - each row written
  whole, as `catalog-backfill` writes it; a file msdb does not hold, and every Oracle piece, keeps its moments NULL
  (never the file's time on its host, which the row took until 2.5.0.3); a WAL segment's from its name; a base backup's from its `backup_manifest`
  (`read-file`) and, for an incremental, from the base before it in the folder - the parent the
  script chains onto. A manifest that cannot be read leaves the base with no position, and a restore
  names it as such.

The answer is the declared `output_backup_adopt` (each run `output_backup_adopted_run`, its coordinates
`output_chain_coordinates_fill` - the same object a run's `catalog.chain_coordinates` is). Since 2.2 (1.629) an
adoption or a coordinates read that fails answers the same object, empty, with its `error` - never a lone
`{"error": ...}`.

Held by `tests/backup_restore/test_a_run_that_died_has_what_it_wrote_catalogued_by_the_next_run.py`.

**PostgreSQL and Oracle (0.35.0).** Each engine is read by the layout its scripts write
(`lib.integrity.script_file_type`, the reading a restore uses for a file no backup recorded):

| Engine | What is catalogued | Type | Database |
| --- | --- | --- | --- |
| SQL Server | `<DB>/FULL|DIFF|LOG/<file>`, `_cert/` | FULL / DIFF / LOG / CERT | the folder's `<DB>` |
| PostgreSQL | **every file under each `base/<stamp>_<level>/`** (1.386), named `<stamp>_<level>/<file>`, its `backup_manifest` too - as its receipt does; each `wal/` segment (24 hex digits) and backup-history file (`<segment>.<offset>.backup`); not `.partial` or `.history`; a base catalogued before as its directory is left in that shape | FULL_BASE / INCR_BASE, WAL | `cluster` |
| Oracle | every `*.bkp`, `autobackup_*` and `c-*` piece, typed by the names the scripts give it (`_L0_`, `_L1_`, `arch_`, `ctl_`, `spfile_`, the autobackup) | RMAN_L0 / RMAN_L1 / ARCHIVELOG / CONTROLFILE / SPFILE | the entry's `ORACLE_SID` |

One thing a listing cannot give, said rather than guessed: a level run's controlfile piece is written
under the level's FORMAT, so its name reads as that level. A listed file the layout does not catalogue is counted in `not_a_backup`.
A WAL segment backfilled here carries its chain coordinates from its name and size (1.570).

### Chain coordinates: `catalog-chain-coordinates` (1.570)

The operator, 2026-12-11: *store first_lsn, last_lsn, checkpoint_lsn, database_backup_lsn, differential_base_lsn
when a backup file is catalogued, and compute the log chain by LSN instead of by date; for PostgreSQL and Oracle
too*. Each catalogued full, diff and log carries its place in its engine's log sequence - the six `chain_*`
columns of `backup_files` ([`01_runtime_store.md`](./01_runtime_store.md), schema 17) - which the restore page
reads its chains by ([`06_reports_app.md`](./06_reports_app.md), *Restore points*). Where each comes from:

| Engine | When the file is catalogued | Asked of the source |
| --- | --- | --- |
| SQL Server | - | right after the run, `msdb.dbo.backupset` joined to `backupmediafamily` by `physical_device_name` (the path the engine wrote): `first_lsn`, `last_lsn`, `checkpoint_lsn`, `database_backup_lsn`, `differential_base_lsn`, each turned to text by the instance |
| PostgreSQL | a WAL segment's from its name and size; a base backup's from its manifest's `WAL-Ranges` and, for an incremental, its parent's - `pg_basebackup_database.sh` prints them on its receipt (`wal_ranges=`, `parent_wal_ranges=`) | nothing |
| Oracle | - | right after the run, `V$BACKUP_PIECE` by handle and its set's `V$BACKUP_DATAFILE` (min `checkpoint_change#`; a level 1's min `incremental_change#`, a datafile created since its parent left out; `resetlogs_change#`) and `V$BACKUP_REDOLOG` (min `first_change#`, max `next_change#`, its `thread#`, min and max `sequence#` since 2.6.0.4; one redo thread only) - an archivelog set holding its SCNs but no sequence is asked again |

A receipt line may carry `chain=` - the six numbers comma-separated, empty where unknown - for a script that
knows them itself; none prints it yet. The source is asked through **`run-sql`, read only**, with the login the
inventory names for the instance (`request_fill.sql_connection`, as `source_clock` reads a clock), 200 paths a
statement (`backup_restore.chain_coordinates`). **It never changes the run's verdict**: an answer it could not
get - no login, a refused view, the source down - is said on the run's catalog summary (`chain_coordinates`) and
the files keep NULL: a row with no coordinates has no place in a chain - a chain that needs it stops there and
names it until `catalog-chain-coordinates` fills it (2.5.0.1; never read by the order the backups ended in).

The rows catalogued before 2.1.0 are filled by the same reading:

```bash
python -m dbabrain.backup_restore.cli catalog-chain-coordinates --backup-id ACME_MSSQL_SALES_LOG            # dry run
python -m dbabrain.backup_restore.cli catalog-chain-coordinates --backup-id ACME_MSSQL_SALES_LOG --apply
```

It reads the entry's fulls, diffs and logs that have no coordinate at all (`files_without_coordinates`, oldest
first - all of them; `--max-files` caps a run, which then answers `truncated` and, in `left`, how many it left out), whatever their state:
a file pruned from its server is still on the page, and its source may still know it. msdb keeps a file's history
until its own cleanup (`sp_delete_backuphistory`), an Oracle controlfile its pieces for
`CONTROL_FILE_RECORD_KEEP_TIME` - older files are answered `not_known` and stay as they are. A PostgreSQL WAL
segment needs no source; a base backup catalogued before 2.1.0 keeps none (its manifest was not printed then)
and has no place in a chain - a chain that needs it stops there and names it (2.5.0.1). A dry run unless
`--apply`; a coordinate already written is never rewritten
(`fill_chain_coordinates`), so a second pass writes nothing new. Exit 1 when a row could not be written.

**A start or end the row was written without** (2.5.0.3). On SQL Server it also reads the rows with no
`backup_started_at` or `backup_ended_at` (`files_without_coordinates(missing_times=True)`) and the same msdb rows'
`backup_start_date`, `backup_finish_date` and `time_zone` - in UTC as `catalog-backfill` reads them. Both moments are
in the row's hash (`CHAIN_FIELDS`): written later without a record, the row would read as tampered. So each moment
given is a **recorded correction** (`BackupCatalogStore.correct_backup_times`, G-25's path): a row of
`catalog_corrections` with `column_name` `backup_started_at` / `backup_ended_at`, `old_value` NULL (the row was
written with none), `new_value` the UTC moment, `how` `applied`, `reason` *read from msdb.dbo.backupset (time_zone
28) by catalog-chain-coordinates*, `corrected_by` the command - `backup` when it is the read after a run.
`catalog-verify-chain` hashes the row with the NULL it was written with and counts it `corrected`. A moment the row
holds is never changed, whatever the source says now (`times_kept`); a row whose hash does not hold as it stands is
refused; a `time_zone` of 127, a file msdb no longer holds and Oracle (no offset recorded) are counted
`times_not_known` and said in `notes`. The answer adds `times_found`, `times_not_known`, `times_written`,
`times_would_write`, `times_kept` to `output_chain_coordinates_fill`. A SQLite catalog made before catalog schema 21
keeps the `catalog_corrections` it was made with (docs/01): there each such row is in `failed`, saying why, and its
moments stay NULL. Held by `tests/backup_restore/test_a_file_found_on_its_server_is_given_its_sources_start_and_end.py`,
`tests/db/test_a_backup_moment_given_later_is_a_recorded_correction.py` and
`tests/lib/test_a_backups_start_and_end_are_read_in_utc_from_msdb.py`.

**The SQL Server planner reads its chain by LSN since 1.571** (the operator, 2026-12-11: *the backup page's file
chains and the restore planner itself also read chains by these coordinates*). `restore-by-id`'s SQL Server plan
lists the staged files' headers as before (`list-backup-files`: `first_lsn`, `last_lsn`, `checkpoint_lsn`,
`differential_base_lsn` - the numbers `msdb.backupset` holds and the catalog keeps as `chain_*`). When every file
the chain needs gave them (`_read_by_lsn`, `lib.chain_coordinates.restore_set` - the rule the restore page and
the backup page read by):

* the full is the one with the newest **checkpoint LSN** at or before the moment (2.2.0, 1.592 - not the last to
  finish, not the newest name) - with fulls A, B, C and one log L after them that holds all three, a moment after L
  restores C + L, a moment between A and B restores A + L with STOPAT inside L;
* the diff is the newest that **names** that full (`DifferentialBaseLSN` = its `CheckpointLSN`); a newer one of
  another full is not applied and the run says so (*the DIFF ... is not restored - it names a base (LSN ...) that
  is not this chain's (read by LSN)*) - in the order the plan applied it and the header check refused the whole
  restore; the diffs and logs since the full are then listed once more;
* the logs are walked from the base's last LSN while each begins where the one before ended, up to the first that
  ends after the moment (to the latest: to the newest) - a log copied twice is applied once. A log whose last LSN
  IS the base's last holds nothing past it (SQL Server refuses it, *too early to apply*) and is never chosen; nor
  is a log that begins and ends at the same LSN (2.2.0, drill 5 of ORD 531);
* **such a log shows the database idle** (2.3; the live case of 2026-12-18, ACME-192-0-2-53 RPA - a diff, then
  every log ending at its last LSN): a log backup's last LSN is the next record to be written, so a log ending
  where the chain ends says nothing was written there until it was taken (`chain_coordinates.still`). A moment
  before such a log - or the latest, while every log after the base is one - restores the full and the diff WITH
  RECOVERY, no log and no STOPAT; after the last walked log, the walked logs. The plan line says why: *(read by
  LSN - no log applied: the N log backup(s) after X end at its LSN ... - nothing was written after it until ...)*.
  A moment after the first log holding the point applies it with STOPAT, as before; a log going past the point
  while none holds it is still a gap. The copy to another machine (`position_chain.choose_sqlserver`) reads the
  same: its window reaches the newest such log and its plan says *the N log(s) after X end at its LSN ...: nothing
  was written after it until ... - not applied*. A moment after the last log applied but at or before the newest
  such log is in a backup: no STOPAT (it would lie past the last log applied - Msg 4326) and no warning; only a
  moment past the newest such log is warned of (*the moment ... is at or after its newest log backup (finished
  ...) - restored to that log's end; what came after it is in no backup yet*), with or without a log applied;
* **a gap before the moment refuses the restore**, naming the file after it (*the backup chain is broken - a log
  backup is missing before X: it starts at LSN ..., the chain read by LSN ends at LSN ...*) - never a restore
  quietly stopped short. A gap after the moment does not matter.

**A file the chain needs that gave no LSN refuses the restore by name** (2.2.0, 1.592; the operator, 2026-12-14:
*never a fallback in dbabrain*). Until then the plan fell back to the order the backups finished in and said
*(read by catalog order)*; it now always says *(read by LSN)*. Since 2.5.0.1 (the operator, 2026-12-18: *read by
LSN only, never fall back*) the shared reading itself has no order rule left: `restore_set` names every file handed
that carries none of the numbers its place needs (`RestoreSet.unplaced` - the base with no roll-forward point, a
diff naming no base, a log with no range) and the planner refuses when any is named, a log after the moment
included. The copy to another machine leaves such a file out and names it on its plan line (*... with no position
in the catalog left out ... - catalog-chain-coordinates fills them*) - a log, a WAL segment or an archivelog piece
too: the logs stop where the numbers stop. The header check (`lib.integrity.sqlserver_chain_break`,
1.250) still runs on the set chosen: the engine's own proof. **The copy to another machine reads the same chain
from the backup catalog** (2.2.0, 1.592 - `lib.restore.position_chain.choose_sqlserver`, below): the rule by the
files' names, stamps and times in `common` is gone. The share-driven workflow that chose by time (`restore_database`)
went in 2.2.0 (1.596).

## What a Restore Script's Ok Proves — Liveness Is Not Enough

A script restore (Oracle, PostgreSQL, SQL Server) is only reported `done` when the script exits 0 **and** its
last `{"result": ...}` line says `"status": "ok"`; `run_script_restore` requires both. Since 2.2 (1.625) every
line a restore script answers is a declared JSON object checked by `lib.script_receipt`: each phase a
`{"restore_phase": {"phase", "note"}}` line (`output_receipt_restore_phase`: restore-key, copy-backup,
restore-data, verify), the end `{"result": {"status": "ok", "phase": "verify", "restore_id", "target",
"restored": {...}}}` - `restored` an `output_restore_script_verified`, what verify read (Oracle `open_mode`,
`database_name`, `dbid`, `object_count`, `fresh`, `age_minutes`, `allowed_minutes`; PostgreSQL `server_version`,
`database_count`, `relation_count`, `system_identifier`, `checkpoint`, `fresh`; SQL Server `database_count`) - and
a refusal `{"result": {"status": "error", "phase", "reason"}}` on stderr, whose phase and reason open the run's
error (`phase copy-backup: no FULL backup for ...`). Until then it was `PHASE=` / `RESULT=ok k=v` /
`RESULT=error phase= reason=` text, and `"RESULT=ok" in out` passed a run whose ok sat inside another line. What
that ok is allowed to mean has been tightened, because the original checks were satisfied by a target that had
not been restored at all:

| Check | What it rules out | What it does **not** rule out |
| --- | --- | --- |
| engine answers a query | a dead instance | yesterday's restore still running |
| Oracle `open_mode = READ WRITE`, `dba_objects > 0` | an unopened or empty database | a DUPLICATE that silently did nothing |
| PostgreSQL `relations > 0`, not in recovery | a cluster stuck in recovery | an empty cluster — `initdb` alone reports 415 relations |

On a lab whose source cluster holds no user tables, `databases=1 relations=415` was printed by every
successful drill *and* would have been printed by a restore that did nothing. The drill could not
tell the two apart, and would have reported success every day either way.

Each script now also has to prove the database in front of it **was produced by this run**:

- **Oracle** — RMAN DUPLICATE ends in OPEN RESETLOGS, so `v$database.resetlogs_time` is the moment
  this run created the database. It must fall inside this run's own window (elapsed seconds plus a
  15-minute margin). The arithmetic is done inside Oracle against `SYSDATE`, never against the host
  clock: the container's timezone is not the host's, and comparing the two drifts the check by hours.
- **PostgreSQL** — two facts from `pg_controldata`. The **system identifier** of the running cluster
  must equal the one in the chain's FULL backup directory (a base backup is a byte copy, so it
  carries the source's identifier, and `initdb` mints a new one) — read from the backup itself, so no
  access to the source host is needed. And **`Time of latest checkpoint`** must be at or after the
  newest piece in the restored chain.

Both failures are hard: a drill that cannot prove freshness reports `error`, never a pass. If the
control file or `resetlogs_time` cannot be read, that is also an error — "unproven" must not render
as "proven".

Note the asymmetry with the SQL Server (non-script) path: there `status = "done"` means
`run_restore_workflow` did not raise, and the engine's own verdict is carried separately as
`output_status`. The two are not the same thing.

**What a scheduled restore run's row is closed with** is the declared `output_restore_run_metadata` (2.2, 1.631,
`workflow.restore_run_row`): who and where, `restore_mode` and the moment, `action`, then `exit_code`,
`duration_ms`, `status`, the lines the END message says (`restored`, `verified`, `landed`, `continued`,
`plain_deleted`) and `outcome` - the restore's own answer, `output_restore_by_id`, as it is (`null` when it
failed). Until 1.631 the answer was kept as `stdout_tail`: its JSON dumped to text and cut mid-object.

## Every Message Names Its Run (`backup_id` / `restore_id`)

Every backup/restore message — file log, `job_runs` row, and Telegram — carries the id of
the run it belongs to. Without it an alert cannot be tied back to a config entry, a run row
or a log file, which is the difference between an actionable message and noise.

This is enforced in one place, `emit_backup_restore_event` in `backup_restore/events.py`,
so no call site can publish a message without one:

- **Which id.** `backup` and `offload` commands (`events.BACKUP_FLOW_COMMANDS`) are keyed by
  `backup_id` - an offload is a step of its backup's flow; before 2026-11-11 its messages read
  `restore_id=<unknown>`; everything restore-side
  (`restore-workflow`, `restore-by-id`, `verify-restore`)
  by `restore_id` — `events.run_id_key(command)`.
- **Where it looks.** `restore_id` → `restore_ids` → inside the per-entry lists a
  multi-entry workflow carries (`mappings`, `per_restore_results`). De-duplicated, joined
  with commas for a multi-entry run.
- **Where it appears.** In the message text itself (so the `job_runs` row and the log line
  carry it), then on its **own line** in the Telegram body — an id living only inside the
  JSON payload would land in whichever part of a long message it fell into.
- **What the payload carries.** The run's *result*, not its work (`events.telegram_metadata`):
  each source's verdict and per-database statuses and errors, and the file lists as counts -
  never the statements or the files themselves, and never more than
  `MAX_TELEGRAM_PAYLOAD_CHARS`. The whole output stays on the run's `job_runs` row. A
  13-database `restore-latest` END once carried everything, 181,174 characters in 49 parts,
  and the Telegram workflow timed out sending it (2026-09-26). `telegram_send_messages.source_id` is
  `<command>:<id>`, so a queued row is traceable without parsing the text.
- **When it is missing.** The event says `restore_id=<unknown>` rather than omitting it.
  Silence is what let this go unnoticed: a message with no id looked perfectly normal.

## A Backup's Messages: Its Kind's Steps, Said by the Workflow (1.374, 2.5.0)

The operator, 2026-11-15, reading a night's DIFF: *these messages are not quite right* - no start or
end of the process, the repository's copy told before the backup's own end, step numbers that were
ranges. Decided 2026-11-16: ten steps, one message each, for every level alike (*full, diff, log
share one code path* - no rule in the code picks which level's start reaches a chat), and said by
`run_workflow`, never by the procs under it (*the messages are handled in the outermost code*):

Since 2.5.0 (item 2.2.0.5) each message is its run's row - `<number>. <name>` as step 0 wrote it, the outcome after
`: ` (`FAILED`, `waiting`, `again`) - and step 1 lists every later row, an off one with its field and value. No list
or title is written in the code (`plan_line` is gone; rules [R60](./rules.md#r60)). A FULL of SQL Server:

```
SRV01_MSSQL_FULL · 1. Backup process started
SRV-01 · full · started 2026-11-16 03:00:16 +07
steps: 2 Backup on SRV-01 started · 3 Backup on SRV-01 done · 4 Copy to REPO-01 started · ... · 10 Backup process done
SRV01_MSSQL_FULL · 2. Backup on SRV-01 started
SRV01_MSSQL_FULL · 3. Backup on SRV-01 done
SRV01_MSSQL_FULL · 4. Copy to REPO-01 started        · 6. Encrypt started
SRV01_MSSQL_FULL · 5. Copy to REPO-01 done           · 7. Encrypt done
SRV01_MSSQL_FULL · 8. Plain files cleared            (this backup's, at the source and on the repository)
SRV01_MSSQL_FULL · 9. Repository upkeep done         (earlier backups released, retention, late encryption, the check)
SRV01_MSSQL_FULL · 10. Backup process done
```

- **Who does what.** `backup.py` answers (`plan_backup_pass`, `claim_backup_job`,
  `run_claimed_backup_job`, `close_backup_job`) and `offload.py` answers (`plan_entry`, `open_hosts`,
  `offload_entry`, `encrypt_copies`, `release_sources`, `prune_repository`, `check_folder`); neither
  says a step. `workflow.run_backup` runs each due job through its whole process: 1 and 2, the backup,
  3, then the backup's files copied right there and 4-10. `workflow.run_offloads` is the pass for what
  a process left (a copy to try again, files past `offload_files_per_pass`, an encryption still
  running, the upkeep) - its messages are said there too. The command-line `backup` and `offload`
  and `/spbot_offload` go through the same two functions.
- **Order.** Step 3 is said before the backup's run row closes, and the offload is claimed before it
  closes: no pass can copy a backup that is still running or tell its copy first. A pass works one
  backup after another, so their messages never interleave.
- **What each step says is read, not assumed.** 8 counts this backup's files deleted and kept at the
  source and the ones not sealed on the repository; 9 says each part's work, `nothing`, or `off` as
  its config has it (`offload_delete_source`, `offload_retention`, `offload_encrypt`,
  `offload_repository_check`). A step the entry has off is said `off` in step 1's list, and sends nothing.
- **An earlier run's copy** (2.2.0.12): a message of an offload about a run that is not the run just ended opens with
  `- backup run N, taken <when> (level)`, read from the catalog; and no copy of an entry is said while one of its
  backup jobs runs (`plan_entry`'s `backing_up`) - run 24272's file was said copied a second before run 25772's
  own end (2026-12-17).
- **A failure** ends the process at its step: `10. Backup process done: FAILED at step N`, with why. A
  backup that failed on its server but wrote good files still has them copied; its 10 says step 3.
- **An encryption still running** (an earlier pass's `age` still writing a file) is not a failure:
  the pass says `7. Encrypt done: waiting`, `8. Plain files cleared: waiting`, 9 and 10, and the pass that finishes
  the encryption says that backup's 7, 8 and 10 again (the operator, 2026-11-16). The waiting backup
  is read back from the offload's own run rows (`encrypt_waiting`, `encrypt_finished_runs`) - all those written since
  the oldest backup of the entry whose encryption is still open in its `run_steps`, none when no backup is (2.5.0.14;
  until then the newest 500 rows, about two and a half days of a log backup). A read that fails fails the pass by name.
- **A backup with nothing for a repository** (its entry offloads nothing, or it wrote no file to copy)
  says 1, 2, 3 and its own 10. `--skip-offload` stops at 3; a later pass says 4-10.
- **Which chat** is the job's `notify`: a step that worked is `logging_on_run`'s, a step with a `❌`
  or `FAILED` is an error and `alert_on_error`'s. A LOG job that should say only its errors states
  `logging_on_run.enabled: false` - a config, not a rule here.
- **A file known lost is said once.** The scrub no longer re-checks a file it already found
  `missing` or `damaged` (`files_to_check`), so the next runs of its entry are not CRITICAL for the same loss.
- **A warning is `alert_on_warning`'s** (2026-12-18): a scrub that could not reach its server, a size far from
  its history - not the chat that carries the failures.
- Held by `tests/backup_restore/test_a_backups_messages_follow_the_steps_of_its_flow.py`: each config (no repository,
  every step on, encryption off, the delete off, the check off, no retention, the offload skipped), each
  failure and wait, every level, and every message through the real `notify` rules (logging and alert
  each on and off).

## A Restore's Messages: Its Kind's Steps, Called and Said by the Workflow (1.375, 2.5.0)

The operator, 2026-11-15: *a restore's messages step by step, concrete, like the backup's* - full and
diff a start and a done per database, each log its own message numbered under its step, the instance
metadata and the certificate always said, also when there is none. Since 2.5.0 (2.2.0.5) **each message is its
row's**: the number and the name step 0 gave the row of the entry's kind (`restore_messages._head`), the phase
the row's step function and the event (`RESTORE_COPY_START`, `RESTORE_LOG_DONE`, `RESTORE_METADATA_BEFORE_SKIP`).
No number or title is written in code (`tests/tree/test_no_step_list_is_written_in_code.py`, [R60](./rules.md#r60)).
An SQL Server restore (`restore.sqlserver`):

```
APP_TO_DRILL · 1. Restore process started            (when, with its zone, and a line of the steps it runs)
APP_TO_DRILL · 2. Copy to DRILL-01 started / done     (decrypted on the way from the repository)
APP_TO_DRILL · 3. Instance metadata before the restore[: not restored - why]
APP_TO_DRILL · 4. Encryption key restored | 4. Encryption key: none - why
APP_TO_DRILL · 5.1 Restore FULL APPDB started / done  (5.2 ... per database)
APP_TO_DRILL · 6.1 Restore DIFF APPDB started / done  | 6. Restore DIFF: none - why
APP_TO_DRILL · 7.1 Restore LOG APPDB_LOG_0001.trn done (one per file; skipped / FAILED with why)
APP_TO_DRILL · 8. Check started / done
APP_TO_DRILL · 9. Instance metadata after the restore
APP_TO_DRILL · 10. Plain files cleared
APP_TO_DRILL · 11. Restore process done | 11. Restore process FAILED at / after step N   (when, with its zone)
```

- **Each kind its own list** (2.5.0, 2.2.0.5): PostgreSQL and an RMAN duplicate are 1 started, 2 copy, 3 metadata
  before, 4 the chain, 5 check, 6 metadata after, 7 plain files, 8 done; an `imp` import 1, 2, 3, 4 the import, 5
  metadata after, 6 plain files, 7 done; a copy-only run 1, 2 and 3 done. Step 1 lists every row after it, an `off`
  one with its field (`3 Instance metadata before the restore (off: server_metadata.enabled is false)`), one with
  nothing to act on with the plan's reason.
- **An apply step is named by the file types it applies** (2.2, 1.654; 2.5.0, 2.2.0.4 - the operator,
  2026-12-16: *don't hard code, take it from the file types used*): the catalog's `file_type` of each file
  where the backup recorded it, else `integrity.script_file_type` by its name. An SQL Server restore says
  `5.1 Restore FULL`, `7.3 Restore LOG ...`; a PostgreSQL chain `4.1 Restore FULL_BASE + INCR_BASE + WAL`; an RMAN
  duplicate `4.1 Restore RMAN_L0 + RMAN_L1 + ARCHIVELOG` - all three in the one step that applies them (run 21724's
  step 1 promised *5 RMAN_L0, 6 RMAN_L1, 7 ARCHIVELOG*). A step with nothing in the chain is named by its
  operation's types on the engine (`lib.cleanup_retention.ENGINE_FILE_TYPES`): `6. Restore DIFF: none - the chain
  holds no DIFF - nothing to apply`.
- **When** (2.2, 1.654): step 1 says when it started and 11 the span, each with its zone
  (`2026-12-16 16:19:16 +07 → 18:39:33 +07 · 8416 s`) - the last message said only `8416 s`. **After a step**:
  a failure once a step has said itself done is *FAILED after step N* - run 21577 deleted its 409 plain files
  in 10, said so, and was said *FAILED at step 10*.

- **Who does what** (the operator, 2026-11-16: *the workflow calls each step*). `restore_by_id` is a
  set of steps that only answer (`prepare`, `copy`, `metadata`, `certificate`, `plan_chain`, `apply`,
  `cleanup`); `restore_flow.run_restore` calls them row by row of the kind's list, and `workflow._RestoreSay` says
  each (since 2.5.0 - `workflow.run_restore_by_id` called them in an order of its own).
  `restore_by_id.restore_by_id(...)` remains as a door onto the same run, saying nothing. The share-driven path
  (`restore_database`, `workflow.run_share_restore`) went in 2.2.0 (1.596, *An SMB entry, restated*).
- **Engines.** A PostgreSQL step's *backups finished* times are UTC with `+00:00`, as its *stopped at* (2.2: they
  were the repository host's own clock with no zone). PostgreSQL and Oracle have no certificate step, and their
  metadata steps, switched on, say the logins are inside the physical backup. In place: the copy and the plain
  files are said with why they act on nothing.
- **Metadata** between the copy and the certificate (3), after the check (9); a phase asked for and
  not replayed is a warning, and the restore still ends done with it.
- **A failure** ends the restore at the row it was in - `11. Restore process FAILED at step N` with
  the engine's words; *FAILED after step N* once row N is done (read off the row, not off a message: a log said done
  is not its step done). A refusal before the rows were written is `FAILED at step 0`. **A failure names the plain
  files it left** (2.5.0, 2.2.0.8): `⚠ 101 plain file(s) left on LAB-01:/stage/APP/FULL (2.8 GB) - the next run of
  APP_TO_LAB that works deletes them`, read from the run's own file rows (`restore_flow.left_behind`) - run 21724
  failed at step 5 with 101 copied files on its target and said nothing of them. **The line says the failure once** (2.5.0, 2.2.0.7): it
  carried the entry's name (the header's), a count of `restore_by_id`'s own chain steps (*step 1 of 1 failed*, not
  the flow's number) and the step again - *A1A_ORA_RAC01_PRIDB_NOW_TO_ITDB01_DOCKER: step 1 of 1 failed - RMAN
  DUPLICATE of ...: restore-full failed: ...* under *FAILED at step 5*. Now it is the step's error alone
  (`restore-full failed: oracle duplicate failed: ...`); a log, said only once applied, is named in its line
  (`restore_by_id.apply(name_it=True)`): `APP: log APP_LOG_07.trn (1 of 1 logs) ...: Msg 3201 ...`.
- **An RMAN duplicate is said of its source onto its target** (2.5.0, 2.2.0.10): `RMAN DUPLICATE of pridb1 on
  ACME-198-51-100-139-RAC01-1521 onto FREE on ACME-198-51-100-4-ORALAB-1521 from <folder> (...)`. It said *RMAN
  DUPLICATE of FREE* - the target's SID, the database the duplicate replaces. The plan's `restore-full` step
  carries `duplicated` beside its request (`{"of": {server_id, oracle_sid}, "onto": {server_id, oracle_sid}}`):
  the source's SID as its `db_instances.json` record states it (`instance_fields.oracle_sid`, the target's rule),
  or why none is said (*not in db_instances.json* / *its db_instances.json record states no instance_name*).
- **A failed RMAN step says why** (2.5.0, 2.2.0.6). `common.restorestep.oracle` said the last 800 characters of
  RMAN's output: run 21724's were cut mid-path and ended in *RMAN-00567: Recovery Manager could not print some
  error messages*, with no ORA- line. A failed `duplicate` / `restore` / `recover` now says the command RMAN was
  running (the last memory script it printed, else the one RMAN-03002 names) and the ORA- / RMAN- lines that give
  the cause, RMAN's banner (00571, 00569, 00567) left out - from the output; else from the client trace it names
  (`RMAN Client Diagnostic Trace file : ...`, read on the target with `tail`); else from the alert log, found where
  the instance says (`v$diag_info` *Diag Trace*, `alert_<SID>.log`) and read only from the moment the step started
  on the host (the step prints `date -u` first). When none says, it names where it looked and only then the
  output's last 300 characters: `oracle duplicate failed: RMAN was running: Alter clone database open resetlogs; -
  the cause, from the client trace /opt/oracle/diag/.../ora_rman_1328_0.trc: ORA-00603: ...`.
- **Which chat** is the entry's `notify`, as for a backup.
- Held by `tests/lib/test_a_restores_messages_follow_its_steps_and_its_notify.py` (each engine, in place
  and remote, server and repository, metadata on and off, encrypted or not, copy only, a failure at each
  step, and every message through the real `notify` rules) and `test_a_restores_messages_follow_its_flow.py`
  (the words); the failure line by `tests/backup_restore/test_a_restores_failure_is_said_once_in_its_flows_step.py`,
  the duplicate's words by `test_an_rman_duplicate_is_said_of_its_source_onto_its_target.py`, and why RMAN stopped
  by `tests/common/test_a_failed_rman_step_says_why_it_stopped.py`.

## Per-Job Telegram Routing (`notify`)

`notify` is a **shared config object**, not a backup_restore invention: the same shape SQL
targets have always used, owned by `dbabrain.lib.notify` the way `time_window` is owned by
`dbabrain.lib.time_window`. The full contract is in
[`docs/13_common.md`](./13_common.md); this section covers
where backup_restore puts it.

```jsonc
"notify": {
  "logging_on_run": { "enabled": true, "telegram_chat": "", "chat_id": "" },
  "alert_on_error": { "enabled": true, "telegram_chat": "", "chat_id": "" }
}
```

| Placed on | Applies to |
| --- | --- |
| a `backups[]` entry | every sub-job of that entry (the default) |
| a `backups[].jobs[]` sub-job | that job only — **merged rule by rule over the entry's object**, so a job overrides one rule without restating the other |
| a `restores[]` entry (SQL Server or script-driven) | that restore entry's events |

Severity picks the rule: `warning`/`error`/`critical` → `alert_on_error`, everything else →
`logging_on_run`. `telegram_chat: ""` (the default) means "follow the event's own severity",
so adding the object changes no destination until a rule is actually set.

Rules worth repeating here:

- **The node gates, the entry narrows.** A `notify` object can silence or redirect; it can
  never switch on a level the node switched off (`common/notify_route.notify_chat_id`).
- **Silence is an alerting choice, not a logging one.** The file log and the `job_runs` row
  are always written. A silenced job is still fully recorded and still shows up in reports.
- **A multi-entry `restore-workflow` event** switches a rule off only when every selected
  entry switches it off — one entry's preference must not delete a message another entry is
  waiting for (`config.merge_notify_configs`).

**As shipped:** the object sits on each backup **sub-job**, because the right answer differs
between jobs of the same entry. A `database` job (base/full backup) runs once a day and
reports every run; the `archivelog` / `wal` job beside it runs every 15 minutes and has
`logging_on_run.enabled = false` so it does not drown the group. `alert_on_error` stays on
everywhere, so a failed backup — and a timeout — still alerts.

## The Oracle Drill Aborts Its Target Instead of Shutting It Down Politely

`DUPLICATE ... BACKUP LOCATION` needs the auxiliary instance in NOMOUNT, so the drill takes the
target down first — with `SHUTDOWN ABORT`, deliberately:

- **A restore target is the one instance whose clean shutdown buys nothing.** The next statement
  rebuilds the whole database from the backup set.
- **`SHUTDOWN IMMEDIATE` is not bounded.** It waits for the PDBs to close, and on 2026-08-05 that
  wait never ended: the alert log reached `alter pluggable database all close immediate` and went
  silent, `sqlplus` sat at 0 s of CPU for half an hour, and the run moved again only after an
  operator issued `shutdown abort` from a second session.
- **Nothing would have rescued it unattended.** The `|| true` on that line covers a shutdown that
  *fails*, not one that *hangs*; and `time_window.timeout` marks the `job_runs` row TIMEOUT without
  killing the shell running the script (measured: a hung transfer was reaped at 7243 s and kept
  running regardless). On the entry's own 02:00–05:00 window that is a drill that hangs until
  morning, every time the target lands in that state.

`tests/lib/test_oracle_restore_shutdown.py` guards it, including a regression test that fails if
`SHUTDOWN IMMEDIATE` is reintroduced anywhere in the script.

## The Drill's Own Machines Must Be in the Monitoring Estate

A restore drill depends on two hosts having disk, and neither is a database the estate was watching.
Until 2026-08-05 both were invisible: `CLOUD2-203-0-113-121-HOST` had `metrics.enabled: false`, and
the source host had **no `*-HOST` record at all** while every CLOUD database instance sets
`disabled_collector_types: ["cmd"]`. So `OS_DISK_USAGE` had never run on either machine. The target's
disk reached 100 % with nobody informed, and the backup directory on the source grew to 90 GB the
same way.

Both now carry a host record with OS collectors on, modelled on `ACME-192-0-2-249-HOST`. That is
the whole fix — the estate already had the machinery (`OS_DISK_USAGE` hourly at WARN 85 % /
CRITICAL 95 %, plus `capacity_policy.json` `days_to_full` forecasting at 90/30 days). Nothing was
built; the drill's hosts were simply outside it.

**Do not "clean up" these records by turning metrics off again.** A drill whose hosts are unmonitored
fails at 3 a.m. as a hung transfer, which is the most expensive shape a failure can take here.

### A restore names both machines by `server_id` (since 0.22.0)

Every restore entry carries `server_id` (the machine the backup is read from) and
`target_server_id` (the instance it is restored onto), on the entry itself. The script-driven
entries always did; the SQL Server engine entries put an `id` inside `source` and `target`, and
three of those `target.id` values were labels with an address baked in (`LABSQL-DOCKER-…`) that
matched nothing in `db_instances.json`. `source` and `target` now hold connection details only;
`source.id` (and `source.server_id`) / `target.id` are refused by name since 2.1 (1.518, one spelling), with
every other old spelling of the two blocks (`password_env`, `sql_password_env`, `api_link_get_cer`,
`restore_sql_*`: `config.OLD_BLOCK_SPELLINGS`); `common.cli upgrade-config` writes them in the one read
(field-names and restore-machine-ids, the `sources[]` form included). The flat `source_id` / `target_id` of
the `sources[]` form are still read.

`check-references` holds both ids to the inventory (`restore source -> instance`,
`restore target -> instance`). A target nobody monitors is registered **inactive** —
`instance-add` with `"active": false` — rather than named by a label: the restore then points at a
record that says what the machine is, and switching it on later is one field.

### Nothing about the target is taken from the source (0.25.0 review)

A script-driven entry states its target in full, or it does not load:

| Entry | Required |
| --- | --- |
| every entry | `server_id`, `db_type`, `target_server_id`, `backup_dir`, `script` |
| target on another machine | `target_backup_dir` (its own, ≥ 3 levels deep, not shared or nested with another entry on that **machine** - whichever instance of it each entry restores onto; the machine is the inventory's `cmd_access.host`, else `ip`), `source_backup_host_dir` |
| target on the source's machine (`target_server_id` = `server_id`) | `target_container`, `target_visible_dir`; SQL Server also `env.MSSQL_PORT` |

**"On that machine", not "on that target" (0.26.0).** The staging is held to its source: what is in
the folder and not at the source is removed as *gone at the source* (by the copy itself until
0.38.0, by verified deletes since). The check compared
`target_server_id`, and one machine carries several instances - the soak's three lab restores,
onto the SQL Server, the PostgreSQL and the Oracle of one VM, shared one folder and passed. Every
hour the Oracle copy removed the 2,700 files the PostgreSQL copy had staged thirty seconds earlier
and `pg_combinebackup` lost its base backup in mid-run: 21 failures in 24 cycles (read off the
soak's logs, 2026-10-02). Now two entries on one machine are refused whichever instances they name.

**An entry that cannot be read does not stop the others (0.26.0, active ones since 2.2).** An entry
with `"active": false` runs nothing, so one that fails the table is kept out of the list instead
(`ScriptRestores.unusable`): `list-restores` shows it under *Kept out* with what it lacks, asking for it by id (`restore-workflow --restore-id`, `/spbot_restore`) answers with
that reason, and every other entry loads. Until then one retired drill with no `target_server_id`,
or a two-level staging folder, stopped every script-driven restore on the node - the scheduled
pass, the listing, and registering a new entry. Where an active entry and an inactive one share a
staging folder, the inactive one yields. An entry being registered (`restore-add`) is held to the
table whether it is active or not. Since 2.2 (1.623) an **active** entry that fails the table is kept
out the same way, and so are two active entries staging into one folder (both), one `restore_id` on two
entries (both) and an entry with no `restore_id` (as `backup_restore.restores[index]`) - each in
`ScriptRestores.refused`, an `output_refused_restore_entry`; the rest load. Until then one such active
entry refused the whole file, and every drill of the node with it - the shape that stopped every backup
pass for 18 minutes on 2026-12-15 (1.622). The restore pass says each active one as an ERROR of
`backup_restore.restore_entry_refused.<restore_id>` once per reason and an END when it loads
(`say_refused_entries` with `id_key` `restore_id`, items `output_refused_restore_said`); its summary
carries `refused`. Registering (`restore-add`) reads the file with `strict=True`: a file that keeps an
active entry out is never written. And none leaves this master: before `deploy --type config`, a full
`deploy` or `build-image` ships a configuration file, `control` reads it as a node's reader will -
`lib.config_check.refused`, every record against its strict model (2.2, 1.637; until then it ran
`backup_restore check-entries`, which rules R42 does not let an app do) - and stops when an active record is
left out (`--dry-run` says so and stops nothing). What a restore entry restores, from where and onto what
(`server_id`, `target_server_id`, `db_type`, `script`, `backup_dir`) is required in `restore_entry`, so an entry
without its target is the push this stops. `backup_restore check-entries` still answers both loaders' verdict
(`output_check_entries`) by hand: their rules across entries (one staging folder twice, one restore_id twice)
are the loaders', not a model's.
**The SMB entries follow the same rule since 0.27.0** (`RestoreConfigs.unusable`): an inactive one
missing a required field (`source.backup_share`, the target's import path, `restore_data_dir`) is
kept out with its reason, listed, and named when asked for by id - it refused the whole file until
then, and with it every SQL Server restore on the node.

**An entry states its login, its container's `sqlcmd` and its certificate token (rules R50, 0.27.0).**
A script-driven SQL Server entry with no `env.MSSQL_USER` (it logged in as `sa`), an SMB entry into a
container with no `target.sqlcmd_path` (it was inferred) and one with a `certificate_api_url` but no
`certificate_api_token_ref` (a built-in ref answered) are refused like an entry missing a required
field - with the file when active, kept out with the reason when not. The rule reads the file as
written: the parser's own defaults (`sqlcmd_path: "sqlcmd"`) never answer for an entry. **`target.
sqlcmd_path` is where it is stated** (`/opt/mssql-tools18/bin/sqlcmd` in Microsoft's image) - a
`restore_target` field since 0.27.0; until then the loader dropped it silently, because it passes an
unmapped target key through only when the entry has no value yet and the parser's default always was
one.
`restore-add` writes no such entry.

Stated on an entry whose target is another machine (since 1.366; `auto` written where it said
nothing): **`copy_mode`** - how the bytes cross. Since
0.38.0 it names `copy-files`' transfer: `cat` pins one cat stream per file, `sftp` pins SFTP, and
`auto` is the cat stream - the one `tar` stream of the whole round went with
`copy-backup-dir`, and nothing steps down any more: a way that fails is tried again as itself. The
copy's answer says which way ran (`copy_mode`: `cat` / `sftp` / `none`). **`tar` is refused by
name** when the entry is read - a pinned way that cannot be used is an error, never served by
another - and so is any other value (0.26.0, owner decision G4 - `docs/13_common.md`, *A fallback
in how*). `upgrade-config` does not rewrite it: which way replaces a pin is its owner's choice.

The SMB-path drill (`restore-workflow`, `restore_config.json`) compares its hosts the same way
since 0.26.0: the source's `credential_target` and share host against the target's
`credential_target`, import share and `restore_sql_instance_on_vm` are one machine when the strings
match **or** a resolved address is shared - `\\PRODSQL\...` against `192.0.2.50,1433` passed while
both were the production server (review 0.25.0, B4.6). Loopback never counts (`localhost` is the
target VM), and a name that does not resolve is compared as a string, as before.

Before any step, `restore_by_id` refuses a target that is the source instance: the same machine
(by name or resolved address) with the same container or none, or - for SQL Server - the source's
port. An entry with only `target_container` used to mean "a container on the source host", and the
SQL Server plan then connected to the source's own port and ran `RESTORE ... REPLACE` there.

**The staging directory is marked.** The copy names what the source no longer has for deletion and
the cleanup deletes by age, so both act only on a directory holding the marker file. An empty directory is marked on first use, and
a staging folder from before 0.25.0 is adopted by itself: it shares files with its source, so the
copy marks it and goes on. Only a directory holding files the source does not have, with no marker,
is refused (nothing copied, nothing deleted), with the `touch` command that marks it.

**The marker's name is the entry's to state** (`staging_marker`), and `.dbabrain-staging` when it
states none. An entry that staged before 0.29.0 states `.dbops-staging`, the name its folder on the
target carries - `upgrade-config` (step `earlier-defaults`) wrote it in. The default could not
simply change under those folders: retention prunes every staged file and never the marker, so
between two runs a folder holds the marker alone, and a marker under a name the copy does not look
for is one unknown file in a folder that shares nothing with the source - refused. The entry hands
the same name to the copy and to the prune.

**An unknown chain is not copied whole.** A PostgreSQL source with no `_FULL`, or an Oracle source
whose RMAN preview names no piece, fails the transfer with the reason.

## The Transfer Copies the Chain, Not the Backup History

A drill needs the pieces it will actually restore from, and nothing else. How that set is decided
differs per engine, because the engines state it differently — and the difference is deliberate:

| Engine | How the chain is decided | Implemented in |
| --- | --- | --- |
| PostgreSQL | **By position since 2.2.0 (1.592)**: the catalog's coordinates name the bases (newest full by start LSN, incrementals joined by `INCREMENTAL FROM LSN`) and the WAL segments from the last base's start to the first one certainly archived after the moment - the app reads the catalog and states the files in `include`. Before 2.2.0: the newest `<stamp>_FULL`, every `_INCR` sorting after it, and `wal/` whole (the store's drill #2 of ORD 531: 17,058 segments, 286 GB, where 64 segments and 12 GB are the chain) - `common`'s layout rule, still answered to a request that asks it for a `chain`, never used by a restore | `lib.restore.position_chain` |
| Oracle | **By asking RMAN**: `RESTORE DATABASE UNTIL SCN <the newest archived-log backup in the directory> PREVIEW` names the datafile pieces, then the catalog returns every piece recorded from that level 0 onward. The UNTIL is where the DUPLICATE stops: it recovers through the newest log backup and no further, so a level 0 taken after that log is one it cannot use - cutting the chain there failed every run with RMAN-06023 until the next archivelog job (0.26.0 lab, 2026-10-04). With no log backup the preview has no UNTIL. **And the database backup now ends with its own logs** (`oracle_rman_database.sh`: `ALTER SYSTEM ARCHIVE LOG CURRENT`, then `BACKUP ARCHIVELOG ALL NOT BACKED UP 1 TIMES` into the same directory, before the controlfile), so a level 0 or 1 is usable the moment it finishes and the restore reaches it; the UNTIL still covers a backup taken without them | `oracle_chain_include` |
| SQL Server | **By position since 2.2.0 (1.592)**: per database the full with the newest checkpoint LSN ended by the moment, the differential whose `DifferentialBaseLSN` is that checkpoint, and the logs walked by LSN from the last of them - a log that ends where the base ends, or begins and ends at one LSN, holds nothing and is not taken - up to the first log that ended after the moment; each file by its recorded host path under the entry's `source_backup_host_dir`. Before 2.2.0: the layout `<database>/FULL\|DIFF\|LOG/` and the time in each name (or the file's mtime), and the whole folder for a layout it could not read - drill 5 of ORD 531 (2026-12-13) copied APP's log named after its differential whose LSNs ended where the differential ended, SQL Server did not apply it, and the run counted it restored | `lib.restore.position_chain` |

RMAN is asked in `dbabrain/common/backup_copy.py` (`chain_include`, Oracle only). **Since 2.2.0 a PostgreSQL, Oracle RMAN or SQL Server restore first reads its chain by position** (`lib.restore.position_chain`, from `BackupCatalogStore.position_rows`): the copy takes exactly the files it names - on the plan line, `the copy takes the chain read by position - ...` - and the PostgreSQL planner combines exactly those bases, in that order. A chain with a hole, with nothing held to start from, or with a file it could need that carries no position (a base catalogued before 2.1.0 whose coordinates were not filled, an RMAN run with no SCN) is refused before anything is copied, naming the files - **never a fallback** to names, times or the layout (the operator, 2026-12-14): their coordinates are filled by `catalog-chain-coordinates`. **A run counts as restored only the files it applied**: each copied file's `restore_run_files.chain_position` is its place in the chain read by position, and a file a `window` copy added - copied, never applied - has none; the backup pages' *restored ok* and *last restored* count only files with one (2.2.0; the operator, 2026-12-14). An Oracle `imp` dump is not an RMAN chain and keeps its own recorded rule. A restore onto the host itself states `env.PG_BIN_DIR` / `env.ORACLE_HOME` - no binary is looked for.

**The backups a chain is built from, and the window they restore to** (2.2, 1.605; the operator, 2026-12-15: *only
the backups with their position count, and the point in time is chosen from the valid files*; *a point in time in
2000 must be told, saying the range from which point in time to which - for Oracle, PostgreSQL and SQL Server*).
Only the backups that carry their position are read: a base, an RMAN run or a SQL Server file with none is left out
and named on the plan line with `catalog-chain-coordinates`, never placed by its name or time. Until 2.2 one such file
anywhere in what was kept refused every restore of the server - on 2026-12-15 the store's PostgreSQL had 25 fulls and
71 incrementals catalogued before positions were recorded. The chain is proven by its positions: an incremental joins
by its parent's position, an Oracle level 1 applies only where its incremental SCN lies between the level 0's
checkpoint and the chain's last (a differential one after a level 1 left out is left out too), and the logs follow one
another - a log left out leaves a hole the walk refuses. Every plan then says the window the valid backups restore
to, `from <moment> to <moment> UTC`: from the end of the earliest placed full (or incremental, differential, level 1)
whose logs certainly pass it, to the latest moment the logs walked from a chain certainly pass - for SQL Server per
database, the end of its last log, or with no log backup at all (simple recovery) its newest full or differential.
A moment outside it - one in 2000, or one the logs have not reached yet - is refused with *<moment> is outside what
the valid backups restore to - from ... to ... UTC*, the same sentence for the three engines.

**A restore onto the engine running on the host itself** (2.2.0, the operator 2026-12-14: *Oracle and PostgreSQL must restore OS native, Docker and to a point in time*): the entry states `target_container: ""` and its target's `cmd_access` logs in as the OS user that owns the engine (`postgres`, `oracle`). PostgreSQL: the target instance's `port` is the cluster's port and its `pg_bin_dir` the binaries that run it; the step stops the cluster, rebuilds the data directory with its recovery configuration and port in it, swaps it in, starts it with `pg_ctl` and waits for recovery to end - one step, as into a container (until 2.2.0 a separate log step wrote the configuration after the start and started nothing). Oracle: the target instance's `oracle_home` is exported, with its `bin` on `PATH`, before every `sqlplus`, `rman` and `imp` - an SSH command reads no profile.

**Oracle must never be narrowed by reading file names.** An RMAN directory is flat and its chain is
a property of the catalog, not of `FREE_L0_<date>_...`; deriving it from names is a second, weaker
copy of logic RMAN owns, and being wrong does not fail loudly — `DUPLICATE` restores to whatever
point the pieces present allow, so a chain missing its incrementals still reports success, just at
an older point than the operator believes. So no name stands in for RMAN's answer: a preview that
names no piece, or a source with neither a container nor an `oracle_home` to ask RMAN in (2.2, 1.608),
fails the copy (`ChainUnknownError`)
and nothing is copied - it used to copy the whole directory instead (review 0.25.0, G2.9, the owner's
decision of 2026-10-01: a set nobody chose is not copied).

Measured on the CLOUD lab (2026-08-05): 453 files / 17 GB in the directory, **61 pieces / ~5 GB**
in the chain. Before an RMAN retention sweep that same directory was 90 GB, of which ~10 GB was
controlfile autobackups alone — one every 15 minutes at ~45 MB, for a database whose data is 3.5 GB.
Since the restore script also `docker cp`s the staged directory *into* the target container, the
drill needed roughly twice the directory in free space, and at 90 GB it stopped fitting on a 193 GB
disk at all.

**One run's control file and spfile pieces, not every run's** (2.2.0.9). Every run - the archivelog job's every 15
minutes - writes an autobackup, a `ctl_*` piece and an `spfile_*` piece; the chain copied all of them from the level
0's start (restore 21724: 57 control file and 21 spfile pieces, nearly half of its 2.8 GB; 7.0 of 9.05 GB on the chain
to 2026-12-18 03:11Z). `DUPLICATE ... BACKUP LOCATION` restores one control file written at or before its `UNTIL
TIME` (a newer one alone is RMAN-06024), catalogs every other piece in the location, and names no spfile. So
`position_chain` copies the pieces of the newest run of the chain that had ended by the point (the newest run,
restoring to the newest) - read from the runs' recorded ends, never from a name; that run's pieces not all held is
refused by name, never replaced by an older run's, and a chain with none by the point is refused.

### The container has to be able to open the path, not just the host

The chain is **listed on the target host** and **read inside the target container** — two namespaces
for one directory. When a volume serves the staging path the two are the same directory and there is
nothing to do; when none does, the pieces must be copied in (`docker cp`) before anything reads them.

The shell script has always done this (`stage_into_target`). `dbabrain.common.restorestep.postgresql`
did not when the scheduled restore moved onto the common primitives in 2.69.52, and the failure was
a quiet one: `pg_ha_cloud2-primary` still held a copy an older script-driven run had left behind, so
the combine read the stale pieces happily and died only on the one that was new —
`pg_combinebackup: could not open file ".../20260807T180432Z_INCR/PG_VERSION"` for a directory
sitting on the host in plain sight. Four nights of `CLOUD_PG_TO_CLOUD2` failed that way before
2.69.67. Two rules make it safe:

- **A path a volume already serves is never copied and never deleted.** The "previous copy" that
  would be cleared first is the source backups themselves.
- **A previous copy is replaced, not reused.** `docker cp` into an existing directory *nests* it, and
  keeping the old one pins the restore to whatever was staged first — pieces deleted at the source
  stay and get read hours later.

The WAL directory has the same need: `restore_command` is run by the *server*, inside the
container, so a configuration pointing at a host path produces a cluster that starts and silently
replays nothing.

**Since 0.23.0 a PostgreSQL restore into a container copies nothing in.** The throwaway container
that combines the chain (see the drill below) mounts every path no volume serves **read-only at the
same path**, and copies the WAL into the target's data volume itself - no copy to go stale, nothing
that can write to the backups. `docker cp` staging, under the two rules above, remains for an Oracle
duplicate's backup location and for a separate LOG step into a running container.

### A SQL Server drill onto a fresh machine (0.23.0)

The first cross-machine SQL Server drill between two labs (2026-09-24: encrypted FULL/DIFF/LOG
from one lab host restored into another) failed six ways before any data arrived. What holds now, each measured on that drill:

- **The target folder is created before it is read.** The transfer lists what the target already
  has; a folder a first run had not made yet counted as "could not be read by the SSH user", so
  every new cross-machine drill failed its first run.
- **A source folder that is not there is said to be missing, not unreadable (0.25.0).** A restore
  scheduled before its lab's first backup was told the SSH user could not read
  `/opt/db_ops/backup/<lab>` - a folder no backup had created yet. The copy now answers *does not
  exist on that host - no backup has been written there yet*; a folder removed while it is being
  listed (retention) is named as such; only a folder the SSH user really cannot read is a
  permission error. All three still stop the copy.
- **The staged pieces are opened to the engine** (`chmod -R a+rX`, no sudo - the SSH user owns what
  it just wrote). SQL Server reads them as its own user (uid 10001 in the image), and a copy left at
  the source's `0660` gave `Operating system error 5` (Msg 3201) on every piece.
- **The backup certificate is imported before the backups are listed.** `RESTORE HEADERONLY` cannot
  read an encrypted backup without it (Msg 33111), and the import used to be queued behind the
  listing that needed it. It is idempotent (drop and recreate), so every run does it; a dry run
  does not, and may fail its listing for that reason.
- **A backup that cannot be read is named, not skipped.** Only a file SQL Server says is not a
  backup (Msg 3241-3243 - the exported certificate beside the set) is skipped; anything else fails
  the listing with the file's path. Both faults above used to read *no databases found*.
- **The plan connects to the target's own port** - `env.MSSQL_PORT`, or the target's own
  `db_instances.json` record. It was always 1433, which on a host running a 1433 and an 11433 lab is
  the other instance. Since the 0.25.0 review there is no default at all: a target whose port is not
  stated is refused, and so is the source's own port on the source's machine.
- **A failed restore says why.** The reason is appended to the event message and shown as
  `error_text=` under *Restore workflow FAILED.*; before, it was only in `job_runs.error_text`.

The source side needs two things of the backup job, both now in `mssql_backup_database.sh`: the
backup folder writable **by the engine** (taken over as root inside the container when it is not -
a lab's bind mount belongs to the SSH user), and the pieces relaxed to `a+rX` after every run, as the
Oracle and PostgreSQL jobs always did, because the transfer reads them as the SSH user and its
`sudo chmod` is silent where sudo wants a password. Every backup script also checks that its
container is **running**, not only that it exists: a stopped one used to read *no sqlcmd found;
install mssql-tools*.

A cross-machine drill needs its source's backups on a host path (`source_backup_host_dir`). A lab
built by `create-db-docker` has one when it was given `--backup-mount` (SQL Server by default), HA
labs included, and is then backup-ready as built: its folder is `<mount>/<lab name>` - see
`docs/10_sre_app.md`.

**A piece that cannot be read as a backup** - a `.bak` / `.trn` SQL Server calls *not a backup*
(3241-3243), such as a truncated newest FULL - is passed over and the restore uses the newest chain
it can read, but it finishes **done with a warning** naming the file, at `warning` level; it used to
say nothing and go back in time silently.

### A PostgreSQL drill onto a lab machine (0.23.0)

The same drill for PostgreSQL, onto a host reached as a docker-group user whose sudo asks for a
password, found five more; each is fixed and was measured on it:

- **The WAL is replayed.** The recovery configuration (`restore_command`, `recovery.signal`) is
  written into the combined directory **before the container's first start**, the WAL is copied
  into the data volume (`<staging parent>/dbabrain_wal`) by the same step, and the step waits until
  `pg_is_in_recovery()` is false. It used to be a separate step run after the server had already started on the combined
  data: no WAL was replayed, every PostgreSQL drill stopped at its last base or incremental backup
  and reported verified, and the `recovery.signal` left behind would have replayed the source's WAL
  onto the diverged cluster at its next restart. A container target has no separate LOG step now.
- **The target's SSH password travels** in the host block when it logs in by password (the
  key-login cloud hosts never showed the gap).
- **`sudo` is a fallback, not a prefix**: plain `docker` when the SSH user may run it,
  `sudo docker` only when it may not (`dbabrain.lib.shell.docker_cli`) - a sudo that asks for a
  password cannot be answered.
- **The target need not be running.** It is stopped first, and the combine and the data swap run
  in throwaway containers (`docker run --rm -u postgres --volumes-from <target>`, the target's own
  image, its own paths) - never `docker exec` into it, never as root on the host against Docker's
  volume folders. The combine used to run inside the live target, so a drill that failed once and
  left it crash-looping made every later restore fail on *Container ... is restarting* until it
  was repaired by hand. The target is started again whether or not a step failed, and a failed
  step swaps nothing.
- **The backup jobs take their folder over**: when the folder a PostgreSQL or Oracle job writes is
  not writable by the database's user, it is made as root where the database runs and handed over,
  recursively - as the SQL Server job does.

A PostgreSQL or Oracle lab built with `--backup-mount` is backup-ready as built - `archive_mode`,
`archive_command` into `<backup_dir>/wal` and `summarize_wal` for PostgreSQL, ARCHIVELOG for Oracle
(`docs/10_sre_app.md`). One built without it, or before 0.23.0, is not: those are the DBA's to set,
and the WAL job says so (*archive_mode is 'off'*) until they are.

**Oracle, the same drill:** RMAN reads the `BACKUP LOCATION` inside the target container, and a
location copied to the host and served by no volume was invisible to it - *RMAN-05579: CONTROLFILE
backup not found*. The duplicate now stages it in first, by the PostgreSQL step's rule (a path a
volume serves is left alone; otherwise it is copied in, replacing a previous copy). Measured: the
duplicate restores everything up to the last archived-log backup, and nothing after it.

### Point in time, drilled on every engine (0.23.0)

`/spbot_restore <id> "<moment>"` (`restore-workflow --point-in-time`) was drilled on the labs for each
engine: a marker row written, the moment noted, a second row written, a log / WAL / archived-log
backup taken, then the restore. Every engine now keeps the first row and not the second. Before
this, none of them reached the moment:

- **The moment is read once, into the server's clock**: `dbabrain.lib.restore.moment.server_clock_text`,
  naive `YYYY-MM-DD HH:MM:SS`, UTC unless the server's offset is stated. Every container target runs
  on UTC. A server on another clock needs the moment without an offset, in its own clock. The reasons:
  - SQL Server's `STOPAT` refuses an offset (Msg 3217), and so does Oracle's `TO_DATE`.
  - The backup listings cut every stamp to 19 characters and dropped its offset with it. A moment
    in +08:00 chose backups eight hours off. PostgreSQL's finish times come from `stat`, in the
    host's clock (+07:00 on the labs), and they were seven hours off even against a UTC moment.
- **SQL Server: the log that holds the moment is in the chain.** The chain used to stop at the last
  log finished *before* the moment, which leaves out the one containing it. With `STOPAT` on the
  previous log, the restore reached that log's end and reported success.
  `restore_by_id._logs_through` keeps every log up to and including the first one that finishes
  after the moment.
- **PostgreSQL's chain is read by position, never by name or time** (2.2.0, 1.592; the operator,
  2026-12-14). The bases are the ones the catalog's LSNs join - the full by its start LSN, each
  incremental by its `INCREMENTAL FROM LSN` - and the planner combines exactly those staged folders,
  whatever else the staging holds. A base with no LSN in the catalog refuses the restore by name. A
  listed backup's time is still its `backup_manifest`'s mtime, which pg_basebackup writes last and
  the copy keeps. The listing gives it in the host's clock (`finished_at`, which retention reads)
  and in UTC (`finished_at_utc`). A point in time is compared with the UTC one; against the
  host's +07 clock it chose an older full than it needed.
- **PostgreSQL promotes at the target.** `recovery_target_action` defaults to `pause`, which left the
  data right but the server still in recovery. The step waits for `pg_is_in_recovery()` to turn
  false, so it ran its 30 minutes and then failed. The configuration now says `promote`, and a
  replay that pauses anyway (`pg_is_wal_replay_paused()`) fails the wait at once.
- **The recovery state is the server's JSON object, never a letter** (2.2, 1.614). The wait and the
  verification ask `lib.pg_recovery.SQL`, which answers `output_postgresql_recovery` (declared in
  `shared_config_objects.json`: `in_recovery`, `replay_paused` booleans, `databases` a count) with
  `json_build_object`; the reader takes the line that matches that declaration (`shared_objects.check_record`)
  and returns it as built - the restore step's `recovery` and each verified row's `recovery` are that object,
  with `server_warning`; the server's stderr is kept apart. A bare `f` / `t` read off psql's merged output failed on 2026-12-15:
  100.115's store restored onto Ubuntu 24.04 warned on every connection of a collation version mismatch
  (glibc 2.41 -> 2.39), the answer read `WARNING: ... f`, and two restores whose recovery had ended waited
  their 1800 s and failed (restore runs 20810, 20912); the verification would have called a cluster still
  recovering ACCEPTING. A warning on connecting is now said beside the result, not taken as the answer.
- **No step's verdict is read off text it can mistake** (2.2, 1.615 - the operator, 2026-12-15: *JSON in,
  JSON out, declared, every function and every step*). Eleven places, each with a test that failed before:
  - the archivelog script judges RMAN's return code and error stack before *no archived logs to backup*, and
    still catalogues the controlfile / SPFILE pieces of that run;
  - a backup's receipt is the script's **last** `RESULT=` line (`RESULT=ok` alone or with fields), not the
    string anywhere in stdout;
  - a `verify=` word the reader does not know is `failed`, with the word in `engine_verify_text`, never `not_run`;
  - `backup_stop.sh` reads `sqlcmd`'s exit code: a login that failed stops the stop (exit 2), instead of an
    empty listing that said every session was gone; a session row is read whole (a database name with a space);
  - Oracle restore steps ask the instance after each step (`lib.oracle_state.SCRIPT`, built by concatenation so
    11g answers too) for `output_oracle_instance_state` / `output_oracle_database_state`; nomount must leave
    `STARTED`, mount / restore / recover `MOUNTED`, duplicate / open a `READ WRITE` database of the asked SID.
    Each step's `state` is in `steps[]`; RMAN's banner decides nothing;
  - the restore check reads the same objects: `state` is `open_mode` or null, `oracle_state` beside it;
  - a PostgreSQL restore watches its container through `output_container_state` (`docker inspect` with
    `lib.container_state.FORMAT`): an inspect that answered nothing is no state, not a restart count of `""`;
  - the newest log backup's SCN is `output_oracle_newest_log_scn` (`TO_CHAR(..., 'TM9')`); an answer that is not
    the object leaves the chain unknown (`ChainUnknownError`) instead of "no log";
  - `Get-SqlRows` in `mssql_backup_database.ps1` keeps stderr out of the rows;
  - a repository check not run because another offload writes there is `clean: null` with `offloads_running`;
  - a ransom-marker listing not taken is `ransom_check {"checked": false, "error": ...}` on the run, and said.
  Every such answer is read by `lib.shared_objects.declared_lines`: the lines that parse as JSON and match their
  declaration, nothing else.
- **Every step's answer is its declared object, its lists item by item** (2.2, 1.616). `backup-database`'s
  `files[]` items are `output_backup_file` (`encrypted` a boolean, as the catalog's column is - it was 1 / 0),
  `list-backup-files` `output_backup_file_listing`, `copy-files` `output_copied_file`, `file-checksum`
  `output_hashed_file`, `list-files` `output_listed_file`, `backup-stop` `output_backup_stop_session`,
  `verify-restore` `output_verified_database` (with `output_restored_to`, `output_oracle_state`), a restore
  step's `steps[]` `output_restore_step_run` - a dry run's too, `{"step": name}` where it was a bare name.
  `receipt` is declared the boolean it is; `staged_into_container` and `read_from_host` lists of paths;
  `scripts` and `plan` maps of step name to command; a native PostgreSQL restore's `port` an integer (it
  answered "5442").
- **A field says one fact, never a label in a value's place** (2.2, 1.617). `active` is read by
  `lib.coerce.as_bool` everywhere an entry is loaded (`bool("false")` is True: an entry written `"active": "false"`
  ran); a whole-instance restore's `target_held` is `output_target_held` `{read, empty, what, replaced}`;
  `restore-by-id --dry-run` answers `point_in_time` (a moment or null) and `latest` (`restore_by_id.asked_moment`),
  and the run row is stored with `point_in_time` null for the newest - the store records it as `latest` with the
  moment it was asked; `plan_backup`'s `level` is null when the request names none; an adopted orphan `.age`
  answers the store's row (`proven_at` the moment) and `adopted: true`; `prune_staged_backups` answers
  `output_staging_prune` - `ran`, and `reason` when it did not; `imp_verdict` is one of its four declared words.
- **A prune's answer is declared whole** (2.2, 1.618). `plan_retention` (`prune-backup-files`) is
  `output_backup_prune` with `windows`, `level_cutoffs`, and its `keep` / `obsolete` items
  `output_judged_backup_file` (the listing's row, `verdict` keep / obsolete, `reason`); a configured entry's
  prune adds `deleted` (`output_verified_cleanup`: `deleted`, `already_gone`, `would_delete` paths, items
  `output_cleanup_not_deleted`, `output_cleanup_kept`, `output_cleanup_forced`) or `refused`.
  `prune-backups` answers `output_prune_backups`, each entry `output_prune_backups_job`; an engine that only
  reports says `report_only: true` and `reason`. The four are held by the suite's session guard.
- **`prepare-staging`'s `chain` is declared** (2.2, 1.619): `input_staging_chain` - `db_type`, `backup_dir`,
  `container`, `oracle_home`, `oracle_sid`, `point_in_time`, `databases` (a list of names). It was free_form
  while `cli_backup_copy._chain` read those seven keys, so a misspelt one went through unread.
- **Oracle: `SET UNTIL TIME` goes in a `RUN` block with the duplicate.** Outside one, RMAN refuses
  it (RMAN-03031). Every gvenzl lab carries the image's DBID and incarnation, so RMAN cannot tell
  two labs' pieces apart. Three things keep the duplicate to its own source's backups:
  - **`BACKUP LOCATION` ends in `/`.** Without the slash RMAN reads the path as a prefix:
    `.../ora_restore_from_249` also read `.../ora_restore_from_249ha`, the Data Guard lab's staging.
    The point-in-time duplicate then recovered through that lab's logs and asked for a sequence its
    own source never reached (RMAN-06054). The newest-point duplicate had got away with it.
  - **`NORESUME`.** RMAN otherwise resumes onto any datafile a failed earlier duplicate left, if it
    carries the right DBID.
  - **The nomount step removes `$ORACLE_HOME/dbs/arch*.dbf`.** Those are archived logs an earlier
    duplicate restored there. Media recovery would otherwise take a same-named file for this
    source's.
- **RMAN's log is a private file of the step, never the session's stdout** (2.6.0.1). `log=/dev/stdout`
  opened the SSH session's pipe once more, and a DUPLICATE restarts the instance inside the session: its
  background processes inherited that descriptor and kept the channel open after RMAN had ended. Restore
  runs 23605 and 23628 (the first duplicates on a host itself, no container) waited until the session was
  killed by hand, the database long open. The step now runs RMAN with `log=` a `mktemp` file (umask 077),
  its stdin `/dev/null` and its stdout and stderr in a second file, then prints both, removes them and
  ends with RMAN's exit code. `remote_exec` also ends an SSH command at its exit status
  (`docs/13_common.md`), so a process that still holds a channel no longer holds a step.
- **The staging is held to its source** (next section): a piece from the source's previous life no
  longer sits beside the new ones.

## What a restore reports, step by step (0.23.0)

Every restore reports each step as it starts and ends - since 0.40.0 (1.375) as the eleven steps of
*A Restore's Messages* below, said by the workflow that calls them (`workflow._RestoreSay`). That
covers PostgreSQL, Oracle and SQL Server, whether the scheduler, `/spbot_restore` or
`restore-by-id` started it. Each step is its own `common.cli` command:

| Event | Step | `common.cli` |
| --- | --- | --- |
| `START` | 1, the run, with a line of the steps it runs | - |
| `COPY_START` / `COPY_DONE` | 2, the staging copy, remote restores only: files, bytes, already there and proven, removed as gone at the source | `prepare-staging`, `copy-files`, `finish-staging` (0.38.0; `backup-chain`, `copy-backup-dir` until then) |
| `METADATA_DONE` | 3, instance logins, roles and Agent jobs before the databases, or why they are not restored. The app states the instance's `connection`, the instance `policy` and the bundle's `secrets` (`lib.data_sources.request_fill`) - `common.cli` reads no configuration | `sqlserver-replay-instance` |
| `CERT_DONE` | 4, the certificate, or why there is none | `restore-key` |
| `FULL_START` / `FULL_DONE`, `DIFF_START` / `DIFF_DONE` | 5.N and 6.N, per database: the backup it applied, whether the database is left open, the seconds it took | `restore-full` / `-diff` |
| `LOG_DONE` | 7.N, one per SQL Server log file: applied, skipped or failed, with why | `restore-log` |
| `CHECK_START` / `CHECK_DONE` | 8, whether the restored databases open: *N checked, M unusable* | `verify-restore` |
| `METADATA_DONE` | 9, the post-database phase, only after a restore that worked | `sqlserver-replay-instance` |
| `PLAIN_DONE` | 10, the plain files this entry staged, and the staging past the entry's retention, only after a check that passed | `list-files`, then `delete-verified-files` / `delete-empty-folders` (0.38.0; `prune-staged-backups` until then) |
| `STEP_SKIP` | a step that does not apply to this run, said with why | - |
| `END` / `ERROR` | 11: what went in, whether it opened, where it stopped - or the step it failed at - and every warning | - |

A `_DONE` whose lines carry a `❌` is sent as `_ERROR`.

**Metadata asked for and not replayed is a warning on the restore (2026-10-03, 1.88).** A phase
of an entry with `server_metadata` on that was SKIPPED or FAILED used to be an event only, and
the run ended `done` with no word of it - the 100.250 drill left 23 users orphaned behind a clean
result. It is now in the answer's `warnings`, so the run ends *done with a warning* and its alert
is `warning`. Never a failure: the databases are the deliverable.

The bundle a restore replays is written beside a backup by **the node that runs that backup**. A
node restoring a source whose backup another node runs (a soak node beside the worker) has none,
and the skip says so - it used to ask for `server_metadata.enabled`, which was already on.
`python -m dbabrain.backup_restore.cli export-instance-bundle --backup-id <id>` exports it on this
node, for any backup entry, active here or not (read-only on the source; refused as
`not_configured` for an entry with `server_metadata` off). **Since 1.5.0 it also carries the bundle,
sealed for the server's repository key, to the entry's `server_metadata.repository_path`** - the
call step 5 of a FULL makes - so a restore from the repository need not wait for the server's next
FULL; the answer names where it went (`--no-carry` keeps it on the node).

**What a replay applies, and what it says (1.5.0, 1.486-1.489)** - from a lab drill of 2026-12-01
that restored one database of a SQL Server 2008 R2 instance onto SQL Server 2025 with its logins:

- The restore entry's `server_metadata.artifacts` is what comes back. It travels to
  `sqlserver-replay-instance` as `include`; the artifacts of the bundle left out are named
  (`replay.include`). Until 1.5.0 the replay ran everything in the bundle - and since 1.452 that
  bundle is the source FULL's, every artifact - so a lab that asked for logins, server roles and
  permissions got `sp_configure`, credentials and endpoints too.
- A login whose default database the target does not hold is created with `master`, and the
  gate `replay.logins.default_database` names it and its database. The pre-database phase runs
  before any database is restored, so until 1.5.0 such a login failed with 15010 and its users
  stayed orphaned (9 of 37 in the drill). A login already on the target with another SID is left
  alone and named (`replay.logins.sid`) - its users stay orphaned; `ALTER USER ... WITH LOGIN` maps
  them.
- **A login already on the target is the target's own** (2.0.0, 1.497-1.499 - the drill of 2026-12-02).
  The replay reads the target's logins before it runs anything; for a login already there the bundle's
  `CREATE LOGIN`, `ALTER LOGIN ... DISABLE`, server role memberships (sysadmin included) and server
  `GRANT` / `DENY` are left out, and `replay.logins.existing` (WARN) names those logins. Until 2.0.0 only the
  `CREATE` was guarded: the rest landed on the target's login. Its default database is neither changed nor
  counted as *created with default database master*, and `replay.logins` reads *N created, M already on
  the target, F failed* - a rerun no longer reads like a first run. Unreadable logins: said
  (`replay.logins.target`), the bundle runs as written.
- Step 3 (and 9) says each artifact replayed with its counts, each failure once per distinct error
  with the logins it hit, each warning (up to 400 characters, so the names and the fix are not cut),
  and the evidence file - not only *blocked by replay.logins*. A Windows login local to the source
  machine (15401 on the target) is skipped and said as that, by name - it was counted as
  *unsupported on this edition*.
- A dry run lists `metadata-pre-database` / `metadata-post-database` with the artifacts and the
  bundle it would read, where they run.

Every one of these messages carries `restore_mode`: `LATEST`, or `POINT_IN_TIME` with
`point_in_time=` (as typed) and `point_in_time_utc=`. Until the .251 drill (2026-09-25) a
point-in-time run's messages all said `LATEST`, and only RESTORE_START named the moment.

A failure stops at the step it happened in, and the ERROR follows it: nothing is verified after a
failed restore step, and nothing is deleted or replayed after a failed verify.

Until 2026-09-25 a PostgreSQL drill in Telegram read *started*, *copy started*, *copy finished*,
*finished status=done*, and nothing between or after:
- no restore or verify event;
- the staging cleanup ran inside the copy, before the restore, and even for a drill that then failed;
- no instance metadata was replayed on this path at all;
- END never showed what was restored, or the warning a *done with a warning* was raised for.

The same day also changed two refusals. A refused unknown id used to be named `backup_id=<unknown>`;
it now carries the id that was typed.

## Host-to-Host Transfer: Failures Must Surface, Not Stall

The copy from source host to target host goes through the orchestrator, one file at a time
(`common.cli copy-files`; the staging itself is `prepare-staging` / `finish-staging`,
`dbabrain/common/backup_copy.py` - `transfer.py` in this app until 0.23.0). Until 0.38.0 it was one
`tar` stream (`copy-backup-dir`), fast and quiet in its failures - a run hung for its full two-hour
timeout with nothing to show for it, and the stderr of both ends had to be drained by a thread to
stop a complaining `tar` seizing the pipe. A copy per file has a round trip in which an error
surfaces, and `copy-files` gives up on one read or write that stops moving (`stall_seconds`). What
remains from then:

- **The target directory is probed for writability before anything travels** (`_assert_writable`,
  in `prepare-staging`). A staging directory the SSH user cannot write is invisible to every other
  check: it lists fine and simply refuses every file. Observed on CLOUD2 when
  `/opt/db_ops/ora_restore_stage` was recreated with `sudo` and came back `root:root` while the SSH
  user is `ubuntu` — the source pushed 8.25 GB into the pipe, the target extracted **zero** files,
  and neither end reported anything.
  **When clearing a staging directory by hand, restore its ownership** (`chown ubuntu:ubuntu`), or
  the next transfer fails the preflight.
- **The copy names what the source no longer has (0.23.0 as a mirror; 0.38.0, 1.329, as it is).** A
  source rebuilt under the same name left its previous life's pieces beside the new ones, and a
  restore could not tell them apart: the lab images repeat WAL names and Oracle DBIDs. So from 0.23.0
  the copy mirrored - each staged file the source no longer had removed over SFTP, each such folder
  by `rmdir` - which was a delete of backup files held to nothing. Since 0.38.0 the copy removes
  nothing: `prepare-staging` answers `absent_at_source` and `folders_absent_at_source` (deepest first), and
  the restore (`restore_script._clear_absent_at_source`) deletes each file by `delete-verified-files`
  with the bytes and sha256 the copy that staged it measured on that target, then each emptied folder
  by `delete-empty-folders`. **One left behind stops the restore** (`StagingNotClearError`, naming
  it and the command that clears it): a file no proven copy recorded is not this restore's to
  delete, and is not restored over either - the two things the mirror existed to prevent (an old
  life's RMAN pieces, the husk of a removed PostgreSQL base backup read as the newest full) never
  reach a restore. What counts is the whole source listing, not the part `include` limits one run
  to, because an older point in time needs pieces a newest-chain copy skips. The run's
  `removed_absent_at_source` is the number of files so deleted.

**On duration.** Every byte crosses the orchestrator twice (SFTP down, SFTP up) because the two
database hosts are not assumed to reach each other. Measured on the CLOUD → CLOUD2 pair:
**~1.5 MB/s**, so a full 17 GB RMAN set takes ~3.3 hours. A repeat drill is minutes because
same-size files are skipped — the long run is the one that follows a wiped staging directory.
Note the transfer itself is **not** bounded by the entry's `time_window.timeout`; that timeout
governs the script step. A run longer than the timeout still completes, but the reaper will mark
its `job_runs` row `TIMEOUT` in the meantime.

## Retention (`cleanup_retention`)

**One field, one unit, both halves.** `cleanup_retention` is **seconds**, it is **mandatory** on
every restore entry and every backup job, and each side acts on it differently:

| Side | Where | What it prunes, and when |
| --- | --- | --- |
| backup | `backups[].jobs[].cleanup_retention` | the directory that job **wrote to**, after the backup |
| restore | `restores[].cleanup_retention` | what the restore **staged on the target**, after the restore |

It was two fields in two units until 2026-09-11 — `retention_days` on a backup job and
`target_retention_seconds` on a restore entry — which an operator asked about directly: *"why
both?"* One idea wearing two costumes reads as an inconsistency because it is one. Both old
spellings still load (days are converted, not guessed at) so a config written before this does not
stop working, but nothing writes them any more.

Seconds also removed a rounding nobody could see: the delete engine spoke hours and the configured
seconds were converted with `max(1, seconds // 3600)` on the way in, so any retention under an hour
silently became one hour. A setting the tool quietly replaces is worse than one it refuses.

`0` is a real value and means **no age gate** — not "keep everything". Every file becomes a
candidate and the chain rule alone decides: never the newest full, nor anything at or after it.

The restore side is the *target's* retention and has nothing to do with the source's: the source
decides how far back it can recover from, the target only needs enough to run its next restore.
Without it a staging directory holds everything the source still keeps that a restore ever copied.
The transfer removes what the source dropped (it did not before 0.23.0), but the source's own
retention can be far longer than the target needs, and the extra copies can fill the disk the
target restores onto.

| Entry | Value | Why |
| --- | --- | --- |
| `ACME_TO_MSSQL2025_DOCKER` | `86400` (1 day) | Daily FULL at the source; the copy step already takes a 24h window, so the import folder holds exactly what this run copied. |
| `CLOUD_*_TO_CLOUD2` | `691200` (8 days) | Default. |

**Why 8 days is the default, and why one number is enough.** The full backup is weekly, so the
newest full is never more than 7 days old and an 8-day cutoff always keeps it *together with every
incremental chained to it*. A shorter per-level rule (say full 8 days, diff 2, log 1) breaks
Oracle and PostgreSQL: their incrementals are **differential** — `BACKUP INCREMENTAL LEVEL 1`
without `CUMULATIVE`, and `pg_basebackup --incremental` against the most recent backup — so each
one needs every link back to the full. Deleting mid-chain leaves a set that looks present and
restores nothing. (SQL Server differentials are cumulative, so per-level ages would be safe there
— but one rule that is correct everywhere beats three that need per-engine reasoning.)

### Per file type (0.35.0, 1.227)

The integer stays legal and means what it did: every type, one window. An object names the types
in the catalog's words, and `default` for the rest:

```jsonc
"cleanup_retention": {"FULL": 1209600, "DIFF": 1209600, "LOG": 604800, "CERT": "keep", "default": 1209600}
```

Parsed once, in `lib.cleanup_retention.parse_per_type`. Each value is seconds, `0` (no age gate)
or `"keep"` (never by age). A type the entry's engine never writes is refused. A CERT the object
does not name is kept: a backup encrypted with a certificate nobody kept cannot be restored. The
registrars (`backup-add`, `restore-add`) refuse two shapes. One is a DIFF / LOG / WAL / ARCHIVELOG
kept longer than its base: `LOG: 14 days, FULL: 7 days` reads as 14 days of point-in-time and
gives 7. The other is a window of its own for the incrementals that need their whole chain,
`INCR_BASE` and `RMAN_L1`: they go with their chain, for the reason above.
`point_in_time_reach` is the shorter of the base and the log window.

**SQL Server applies it per folder** (1.228). A job whose object names types hands its script
`RETENTION_FULL_SECONDS`, `RETENTION_DIFF_SECONDS` and `RETENTION_LOG_SECONDS` (seconds, or
`keep`). Both scripts (`.sh`, `.ps1`) then cut `FULL/*.bak`, `DIFF/*.bak` and `LOG/*.trn` each by
its own window, never touching the newest FULL or anything after it. All three or none: a
partial set, or a window under 60 seconds, stops the script. A per-type `0` is refused when the
job is built: a window says how long, or the folder is kept. `RETENTION_DAYS` still carries the
longest window, so a script from before 1.228 removes nothing early. Fixed on the way: the
Linux script's `find ! -newer <newest full>` matched the newest full itself, so in the one-window
form a database whose backups stopped for longer than the window lost its last FULL. It is now
excluded by path. The Windows script compared strictly and never had the bug.

**PostgreSQL applies it per type** (1.229): `RETENTION_FULL_BASE_SECONDS` sweeps the base chains
(an INCR goes with its chain), and `RETENTION_WAL_SECONDS` sets the WAL archive's own window. The
WAL cut line is the START WAL of the oldest full base that began inside the WAL window, or the
newest full base when none did. So point-in-time reaches back the WAL window, and never less
than from the newest base. An older base still restores to its own end, because `-X stream` put
its WAL inside it. `keep` on WAL runs no cleanup, and `keep` on FULL_BASE runs no sweep. With
neither stated, the cut is the oldest base's START WAL, as before.

**Oracle applies it per type** (1.230). `RETENTION_RMAN_L0_SECONDS` is RMAN's recovery window: whole
days, at least one, and under a day the sweep after a level 0 applies it exactly. It replaces
`RETENTION_DAYS`, which such a job sends as its *longest* window. `RETENTION_ARCHIVELOG_SECONDS`
is how long a backed-up log stays **on disk**. The **backups** of the logs follow the level 0's
window, not ARCHIVELOG's: a level 0 is a hot backup and needs the logs written during it, so
cutting their backups shorter would leave every older level 0 present and unrestorable. (The
plan said ARCHIVELOG's window, and this is why it does not.) `RETENTION_CONTROLFILE_SECONDS` /
`_SPFILE_` delete those backups by their own window, after a run that succeeded and never reaching
into it. `keep` is refused for RMAN_L0 and ARCHIVELOG, because RMAN's policy is a window and logs
kept for ever fill the archive destination. Oracle's point-in-time reach is the level 0's window.

**`prune-backup-files` and `prune-backups` judge each level by its own window** (1.231). A
retention that names types reaches the planner as one window per listing level
(`full` / `diff` / `log`, from `lib.cleanup_retention.windows_by_level`). `prune-backups` sends the
job's object. Under `age`, each file is cut by its own level's cutoff, and `keep` keeps that
level. Under `recovery_window`, the anchor is the full's window, because a chain is anchored on
its full. The floor (each database's newest full and everything after it) is unchanged, and the
plan answers `windows` and `level_cutoffs`. Oracle's log level is its archivelog backups, which
follow the level 0.

**On SQL Server the plan then keeps what a kept file needs, by LSN** (2.2.0, 1.597) - the same rule
as the repository's (rule 6 above), read from the LSNs each file's `RESTORE HEADERONLY` gave the
listing: the full a kept diff names, the logs and the base a kept log rolls forward from, every
stripe of a kept backup. A file whose header gave none is kept, and its reason says so. The backup
script's own sweep at the source stays by age below the newest full: the estate's SQL Server
entries release their source files once the repository holds them (`offload_delete_source`).

**Stated once, on the backup entry** (1.232). The window belongs to the directory, and one entry is
one directory. `backups[].cleanup_retention` (the integer or the object) applies to every job of
the entry; since 1.518 a job never states one (each field in one place, above). `upgrade-config`
step `retention-per-type` moves the jobs' values onto the entry: jobs that agree become the
integer and nothing changes. Jobs that differ become the object, each job's value on the types it
writes and the longest as `default`, and the change is named, because until then the shortest
job's window cut every type. On the master's configuration (2026-11-03) all 40 entries fold into
the integer. **Run it with the deploy that carries 0.35.0, not before:** a worker on 0.34 reads
the retention from the jobs only.
The reference's site is the entry (`backup_restore.backups[]`) since 1.518. The first 0.35 deploy
(2.87.64) reported 49 jobs as missing the field before the jobs' site inherited it from the entry.

`list-backups` prints each job's windows, and with the per-type form its point-in-time reach
(T3, 1.233). Every backup run records both in the catalog (`backup_runs.retention_json`,
`pitr_reach_seconds`). The backup & restore page's Recoverability section has a table of every
entry's, and each server page prints its entries' above the backup files. Not yet in the SLA:
its results are records with fixed fields.

`retention_json` is one typed form since 2.2 (1.632), the declared `output_retention_record`:
`default_seconds`, `uniform` (every type at the default, CERT included - the config's integer form) and
`by_type` (`{file_type, seconds}`), each window seconds or `null` for keep. A run before it recorded the config's
own value - the integer, or the object with `"keep"` words - and the page still reads those rows
(`cleanup_retention.describe_record`).

**Not yet per type:** restore staging (a script restore's DELETE step
`restore_script.prune_staged_backups`) (1.231) take the object's **longest** window, so nothing is removed earlier than any type asked
for (a `keep` other than CERT reads as a hundred years). The fold of each job's number into its
entry (1.232) comes after them.

Over-deleting is recoverable rather than destructive: the next transfer compares against the
source and re-copies whatever is missing. A restore in between would fail loudly, which is why the
margin is deliberate rather than tight.

Pruning runs **after** the copy, never before — pruning first would delete files the run is about
to need and the copy would fetch them again over the same slow link.

`prune-backups --retention-seconds` overrides a backup job's window for one run; a restore's staging
keeps to its entry's own `cleanup_retention` (the `--delete-*` flags of `workflow` / `restore-workflow`
went with the SMB route in 2.2.0). Unset means "use each entry's own value", which is now always
something.

### How the window reaches the engine

A backup job's window is applied **by its own script, the way its engine does it** (the owner,
2026-10-02: *Oracle and PostgreSQL follow Oracle's and PostgreSQL's own way*). The script is handed
two environment variables, neither a second setting — both are read-only views of
`cleanup_retention` (`BackupJob.retention_days`, `BackupJob.retention_seconds`):

| Variable | Value | When |
| --- | --- | --- |
| `RETENTION_DAYS` | whole days, **at least 1** | always, unless the window is 0 (no age gate) |
| `RETENTION_SECONDS` | the window exactly | only when it is **under a day** |

| Engine | Its own way | Under a day |
| --- | --- | --- |
| SQL Server | file age, and never past the newest FULL of that database (`find … ! -newer <newest full>`; the PowerShell twin on Windows); each run prints `retention: <db> removed N file(s) past the window (<window>), below its newest full <file>` | the age is counted in minutes (`-mmin`) on the host's own clock |
| PostgreSQL | **whole chains**: a `_FULL` and the `_INCR`s after it go together, once the newest member is past the cutoff, judged on the UTC stamps in their names. The WAL archive is trimmed by `pg_archivecleanup` against the oldest base backup that remains, its backup-history files (`<segment>.<offset>.backup`) with it - `-b` from PostgreSQL 17, the same name-ordered cut by hand before - and the run prints `backup_history_removed=` | the same sweep with a nearer cutoff; the WAL follows on the WAL job's next run |
| Oracle | RMAN: `CONFIGURE RETENTION POLICY TO RECOVERY WINDOW OF n DAYS` and `DELETE OBSOLETE` | RMAN's window is whole days, so the policy is **1 day** and the window itself is applied by `DELETE BACKUP COMPLETED BEFORE 'SYSDATE-<RETENTION_SECONDS>/86400-<this run so far>/86400'` - the configured window, never a literal - whole backup sets and their catalogue records together. **Only after a level 0 that succeeded in the same run**, and counted back from the start of that run: the newest level 0 is always newer than what is removed, and a level 0 that takes longer than the window keeps its own first sets; a level 1 run removes nothing. Archived logs leave the disk on the same window once backed up; their *backups* wait for that level 0 sweep |

Until 0.26.0 a window under a day reached no script at all: handed nothing, each kept its own
default of fourteen days (seven for WAL and archivelogs). The lab jobs of the soak declare 7200
seconds and kept every backup they took - 77 GB on one host in 31 hours - while the configuration
said two hours. Read off the soak's logs on 2026-10-02 and proven on the rebuilt lab the same day:
after a pass at 12:39Z the oldest SQL Server file was 12:32, the PostgreSQL chain of 09:52 was
removed whole, and RMAN reported `Deleted 20 objects`.

Why not delete the files from outside, with one rule for all three: an RMAN level 0 is several
backup sets finishing seconds apart, and a PostgreSQL base backup is a directory in a chain. A
file-by-file rule cuts the first in half at the cutoff and cannot remove the second at all.

The prune planner (`dbabrain/lib/backupfiles_retention.py`) takes the seconds as they are since
0.26.0: converted to whole days, anything under a day became 0 and 0 became the 14-day default
(review 0.25.0, B4.4). Its answer names the window in the unit it was given (`window`: `"8-day"`,
`"7200-second"`), and it judges each file **on the clock of the machine that stamped it**: every
listing also asks that machine the time (`age_seconds`), because `finished_at` carries no zone and
a node at +08 read a backup one minute old on a UTC host as eight hours old.

Each cleanup says what it did: a restore's step 10 (`PLAIN_DONE`) says how many staged backups past retention it
removed. Until 2026-09-11 the cleanup wrote nothing at all: across
254 recorded workflow runs there was no row saying whether retention had ever pruned anything, and
`SUCCESS` covered both "pruned thirteen files" and "scanned nothing".

---

## A SQL Server Backup Is Never Restored onto an Older Version (1.4.0, 1.446)

SQL Server restores a backup only onto the same major version or a newer one; an older instance refuses it at
the first RESTORE (Msg 3169) - for an entry restoring from the repository, after the whole chain was streamed,
decrypted and proven on the target (the 2026-11-28 restore of a production server's five databases spent 50
minutes copying before its first RESTORE). `restore_by_id.refuse_before_copy` now reads the inventory's
`major_version` of the source and the target first and refuses an older target by name: `the target X is SQL
Server major version 16 and the backups come from Y, major version 17 ... Nothing was copied or restored.` A
version not stated on either record is not a refusal - the engine still refuses what it cannot read.

---

## A Restore Started by Hand Takes Its Run Claim (0.39.0, 1.342)

Every restore claims its entry's RUNNING row (`job_runs`, the claim key is the job code
`backup_restore.restore_job.<restore_id>`) before it touches anything: the scheduler's `workflow`
does, and so does `restore-workflow --restore-id` on a script-driven entry, which runs through the
same runner. One door did not: `restore-workflow` on a **share-driven** entry - what
`/spbot_restore` runs for one. Started by hand it ran beside the scheduled restore of the same
entry (two restores into one database, the failure of 2026-09-14), the next due check did not see
it, and a run that died left no row for the reaper to close.

It claims now (`cli._claim_hand_started`), before the START is said and before the instance
metadata is replayed:

- **An entry already running is not started.** `NOT STARTED: restore_id=<id> is already running`
  on stderr, exit code 1, a warning in the log - no START, no ERROR event: it is not a failure and
  is not reported as one. Asked of every selected entry before any is claimed; a claim lost in a
  race releases the ones taken.
- **Closed with what the restore came to** (`_close_hand_started`), by the scheduled run's rule:
  `done` only when the engine said so and no database was left unrestored or unclean; a restore
  that raised closes its rows with the error. The catalog's run row points at the claimed row
  (`job_run_id`) when one entry runs.
- **A dry run claims nothing**, and an entry with no `restore_id` has nothing to be claimed under.
- **A store that cannot be reached is not a refusal**: a restore by hand is what is run when things
  are broken, so it goes on unclaimed and the log says so.
- **`restore-by-id` claims too** (1.4.0, 1.444; `cli._claim_restore_by_id`): it took none, so a script-driven
  entry started by hand could run beside its scheduled restore or `/spbot_restore`, and its
  `time_window.timeout` meant nothing - the reaper closes only a claimed row. An entry already running
  answers `restore_id=<id> is already running ... Nothing was started.` before step 1 is said; the row is
  closed `done` or `error` and the catalog's run row points at it. `active` does not stop a hand run:
  running an inactive entry on demand is what such an entry is for.

The same door now makes the refusals the scheduled run makes for an entry
(`workflow._entry_action`): `overwrite_existing` stated, and the fields that decide a run (1.366).
It asked for `restore_from` and `action` only.

## Timeout: an Abandoned Run Is Closed and Reported

`time_window.timeout` on a backup job or restore entry does two things:

1. **Stale grace for the next due check** — `schedule.is_due` → `time_window.job_due`: a
   run still marked RUNNING is not restarted until its timeout has elapsed, so a live run
   is never doubled up against the same database.
2. **Reaping** — `schedule.reap_stale_runs`, called at the top of `run_backup` and
   `run_scheduled_restores` before the due check. Any row still RUNNING past its timeout is
   closed as `status=TIMEOUT` and pushed as a CRITICAL Telegram alert naming the run.

(2) exists because a run that dies *without raising* never reaches the code that reports its
own failure — the daemon killing the process at its own timeout, a container restart, an
OOM. Before it, the row stayed RUNNING forever and the operator saw the last step that
succeeded followed by silence. All entries are considered, not only the due ones, and a
stale row is still reaped after a newer run has overtaken it (it is no longer the latest row
for its `job_code`, but it is still open).

**It writes only a row that still says RUNNING (0.34.0).** The pass reads the open rows first and
decides about each one afterwards; a run that finished in between has written its own verdict and
exited, and its pid being gone is then the end of the run, not its death. The write was
unconditional until 0.34.0, and twice a restore that had finished and verified was left `TIMEOUT`,
with a timeout alert, by a pass that wrote in the same second (a lab Oracle restore on 2026-10-18,
a lab PostgreSQL one on 2026-10-19). `update_job_run(..., only_if_running=True)` is a compare-and-set;
a row it did not write is neither reported nor alerted.

**The catalog's own row is closed only when its process has ended (2.1.0, 1.506).** The reaping above
closes the `job_runs` row; nothing closed a `restore_runs` row (a restore, a copy-only, an offload),
which stayed `copying` for ever when its process died: 14 offloads of containers a deploy replaced
(2026-11-14 to 2026-12-03) showed in flight on the backup page, and the deploy's wait-until-quiet
never saw the worker quiet. Each run now records the process that owns it (`claim_pid`, `claim_node`,
`claim_started`, catalog version 12), and `schedule.close_ended_restore_runs` - at the top of each
restore scan and each offload pass - closes a run **on proof only, never on age**
(`run_claim.ended_verdict`):

| The open run | |
| --- | --- |
| This host, pid alive (and the same process by its start marker) | **left, whatever its age** - a run past its time is its job's timeout to stop |
| This host, pid gone or held by a later process | closed |
| A host name this node no longer has - its `claim_node`, or for a row made before 2.1.0 the claims `job_runs` / `job_runs_history` wrote under that host (`hosts_claimed_by_node`) | closed: its processes ended with the container |
| Another node's run, or a row with nothing to check | left |

A closed run gets `phase = error`, `ended_at`, and an `error_text` naming the proof; its files still
`copying` become `interrupted` (a SQLite catalog made before version 12 refuses that verdict: the run
is closed and its files stay `copying`, said in the log line). One log line per run, no alert - the
failure it records was the run's own.

The reaper **does not stop anything**. Process control belongs to the daemon, which already
kills a command that overruns its own timeout; stopping a restore mid-`RESTORE DATABASE`
would leave the database in RESTORING and require manual recovery.

> **Keep the timeouts consistent.** A restore entry cannot outlive the app command that
> runs it. If `APP-BACKUP-RESTORE` in `app_commands.json` has `timeout: 7200`, an entry in
> `restore_config.json` with `timeout: 21600` never gets its 6 hours — the daemon kills the
> parent process at 2. The app command's timeout must be ≥ the longest entry timeout.

`timeout: 0` means never time out, the same convention `time_window` uses everywhere else.

## Restore Workflow Telegram Notifications

`restore-workflow` run by hand says the eleven steps of *A Restore's Messages* (0.40.0, 1.375), the
same as a scheduled run: `START` (step 1), each step's own event, and `END` or `ERROR` (step 11). The
app's other commands keep their single `START` and `END` / `ERROR` (`cli.py`). Every event's metadata carries `restore_id` and `restore_mode` (`LATEST` or
`POINT_IN_TIME`, with `point_in_time_original` and `point_in_time_utc` -
`workflow.restore_mode_metadata`), taken from the command line before the workflow starts, so they
are there even when the run fails before a database is touched. Step 11 says what went in, whether
it opened and where it stopped, or the step it failed at.

### A drill onto another machine says its copy, because the copy is long

A remote drill (`target_server_id` set) says step 2 at both ends of the transfer -
`COPY_START` (*2. Copy to <target> started*) and `COPY_DONE` (*2. Copy to <target> done*, with the
files, the bytes, and how many were already there and proven).

The copy is the long half — measured at ~1.5 MB/s across the orchestrator, so a full RMAN chain runs
into hours — and with only START and END the run was silent for all of it. "Still copying" and "hung"
then look identical from Telegram until the timeout reaper speaks, which it does only after the
entry's whole `timeout` has elapsed (7200 s on these entries). That is how a transfer that had
extracted *zero files* went unnoticed for two hours.

`COPY_DONE` states what actually moved (`copied` / `bytes_copied` / `skipped`). Those numbers are the
cheap check on the chain narrowing: a copy that skipped everything and moved nothing is what a
wrongly narrowed chain looks like from the outside.

Two properties are deliberate:

- **An in-place drill says step 2 as not applying.** It shares the backup directory through a mount,
  so there is no copy; announcing one would report work that never ran.
- **Announcing never fails a restore.** `events.announce` swallows what the callback raises: a
  Telegram queue that is down is a bad reason to fail a restore that worked, and `job_runs` plus the
  file log still hold the record either way.

## Common Issues

- No backup file found: check source path, file age filter, source ID, and database name mapping in `restore_config.json`.
- Restore plan is wrong: run `restore-workflow --restore-id <id> --dry-run` first - the chain it would copy by LSN, and what would refuse it.
- Certificate problem: `certificates` lists what the vault holds; `take-certificate` stores an entry's pair.
- Restore succeeded but verification failed: the workflow's `verify-restore` phase names each
  database that does not open; rerun `common.cli verify-restore` against it to see why.
- *N database(s) restored and recovered, but the integrity check (DBCC CHECKDB) failed*: the data was
  restored; the `DBCC CHECKDB` run on each database afterwards failed, and the database is recorded
  `CHECK_FAILED` (not `FAILED`). It still fails the run and holds back retention cleanup. Msg 1823 /
  7928 on a SQL Server container means the check could not create its internal snapshot on that
  volume. **`"checkdb": false` on the restore entry skips the check** (stated on every entry since 1.366); the run then
  logs `dbcc-checkdb skipped … reason=checkdb_false_on_the_entry` and its step says so. Until
  2026-09-24 the check had no switch and a failed one was reported as *restore failed*.
- *[DB] exists on this server (state ...); a full restore would replace it* (0.26.0, any state since
  0.39.0): the target holds a database under that name - ONLINE, OFFLINE, RESTORING or any other
  state - and the entry states `"overwrite_existing": false`. A full
  restore `REPLACE`s the database after setting it `SINGLE_USER WITH ROLLBACK IMMEDIATE`, so an entry
  aimed at the wrong server threw out its users and overwrote their data with nothing asked (owner
  decision G2.10). The check runs inside the restore's own batch, before anything else
  (`common/restorestep/sqlserver.py`, `existing_guard`); only a name the target does not hold is
  restored. A drill that runs again over its own last restore states `"overwrite_existing": true` -
  SMB and script entries alike (*`overwrite_existing`, per engine*, above).
- *the target ... is a production instance ... Refused* (0.35.0, 1.223): the target's
  `environment` in `db_instances.json` is `prod` / `production` and the entry does not say
  `"allow_production_target": true`. Checked by both paths before anything is copied. The existing
  guard only caught a target that is the entry's own source; this one catches an id typed for
  another. Only a real recovery onto production states it, never a drill.
- *the target ... is not in db_instances.json* / *has no environment in db_instances.json ...
  Refused* (0.39.0, D-39.6): nothing says whether the target is production, and unknown is not
  "not production" - until 0.39.0 such a target passed the check above as if it were known to be
  safe. State `"environment"` on the target's record in `db_instances.json` (or register it there:
  `instance-add` requires `site` and `environment`); `"allow_production_target": true` lets it
  through as it lets a production target. `upgrade-config` writes nothing for this - only the
  machine's owner knows its environment. Both paths (`assert_target_is_allowed`) and the runbook's
  `will_be_refused` read it from `lib.integrity.production_target_refusal`.
- *env.MSSQL_USER is not stated - the restore would log in as sa* (refused since 0.27.0, rules R50,
  G2.11; a warning in the answer in 0.26.0): a script-driven SQL Server entry that names no login is
  refused, with the file when active and kept out with the reason when not (above). State
  `"env": {"MSSQL_USER": "..."}`.
- PITR fails with "no log backups found": log backups are required in the import folder covering the target point in time; the catalog's chain must reach the moment (`restore-workflow --dry-run --point-in-time ...` names the last file it reaches).
- PITR fails with "cannot parse point-in-time": use the exact format `YYYY-MM-DD HH:MM:SS +HH:MM` (space before the timezone offset, not a colon-less `+HHMM`).
- `--restore-id` not found: the value must match the `restore_id` key exactly (case-sensitive) in `restore_config.json`.
- `APP-BACKUP-RESTORE` fails with the whole error text `'prod_backup_share'`: the node runs a build from before 2026-09-11 and has no restore configured. Nothing is broken in the config; an upgrade reports it as "nothing configured" instead. Until then, copy the shipped empty `restore_config.json` into `data/`, or set the command `active: false` on that node. From 2026-09-11 the command ships **active**: with both lists empty it finishes `status=done` and does nothing.
- `[WinError 53] The network path was not found: \\host\SQLBK_IMPORT\`: the SMB share does not exist on the target Windows VM. The preflight will attempt auto-create via WinRM. If auto-create fails, see the `SQLBK_IMPORT` section above for manual fix steps and WinRM setup instructions.
- Ubuntu/Linux target gets `[WinError 53]` or UNC error: check `vm_platform` is `"linux"` in `restore_config.json`; Linux targets must not have a UNC `vm_import_unc` — use `vm_import_linux_path` instead.
- Database left in RESTORING state by a failed run: with `"overwrite_existing": true` the next run replaces it from the full — the RESTORING state guard skips `SET SINGLE_USER` and `RESTORE DATABASE WITH REPLACE` overwrites the stale database. With `false` (0.39.0) the restore is refused like any name that exists: drop it, or state `true`. A script-driven SQL Server entry that names its databases continues its own unfinished run instead (*A failed restore is continued*, above).

## Config Priority

The backup restore app resolves its config file using this chain:

1. `--config <path>` CLI argument.
2. `DBABRAIN_BACKUP_RESTORE_CONFIG` environment variable.
3. `config.backup_restore.json` next to `config.json`, or in the current working directory.
4. `config.json` shared fallback.

The selected source is printed to stderr on startup. The restore source definitions (`backup_restore` section) are read from the same resolved config file.

App-specific config file: `config.backup_restore.json`

## Standalone Mode vs Full-Suite Mode

**Full-suite mode** (default): the app reads `config.json`, writes to the shared runtime store, and emits structured job events visible to the jobs daemon.

**Standalone mode**: copy `config.backup_restore.json` into the folder the app is started from. The file must contain both the shared config keys and the `backup_restore` source definitions. Point the store at a local path - a standalone layout is the one where `sqlite_path` is still the natural setting, because it has no shared server. No other app needs to be running.

Required config keys: `log_dir` and a resolvable runtime store. The `backup_restore` section may be empty: `workflow` then has nothing due and exits 0, and a manual restore command says that no entry is configured.

## Optional Integrations

The backup restore app has no optional integrations. It writes `backup_restore_history` and `job_runs` events to the runtime store and exits. No other sub-app is called or depended upon.

## Running Outside the Repository

- Network share paths (`prod_backup_share`, `vm_import_unc`) must be accessible from the machine running the app.
- `sqlcmd` must be on `PATH` for restore and verify commands.
- Certificate API calls require network access to the configured certificate endpoint.
