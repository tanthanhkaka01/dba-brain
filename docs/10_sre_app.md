# dbabrain SRE

## Overview

> **Needs the node's registration certificate.** Every `sre` command (`run-cmd-adhoc` and `run-filled` included) starts only on a node that holds one: its admin runs `dbabrain mcp register` once the node is linked, and again before each certificate's term ends, 14 days at most ([16](./16_mcp_app.md#the-certificate-opens-the-premium-features)). Without one, or once it has expired, is revoked or superseded, the scheduler does not start them and a run by hand says how to get one and exits 3. [03](./03_app_command_daemon.md#the-gate-what-starts-without-the-nodes-certificate-and-the-warnings-23) has the gate.

`dbabrain.sre` does three things: it builds a VMware Workstation lab (clone and provision VMs, deploy database clusters with Ansible, check them, run commands through a bastion host); it builds and moves lab database **containers** (`create-db-docker`, `move-db-docker`); and it runs one shell command (`run-cmd-adhoc`) or one `common.cli` command (`run-filled`) against a server of the inventory named by its `server_id`.

**Working directory for all commands:** the tool root, where `config.json` and `data/` are.

**The addresses and names below are examples**, in the documentation range `data/sre_config.example.json` uses. The lab's own are `sre.inventory` of `sre_config.json`. The shipped Ansible files carry a lab network of their own: `run-bastion-script bootstrap-bastion-ansible` rewrites the node names and addresses of the bastion's copy of `inventory/<group>/hosts.yml` from `sre.inventory`, and nothing rewrites the networks in `automation/ansible/group_vars/*.yml` (`mysql_replication_allowed_host`, `postgresql_client_network`, `postgresql_replication_network`, `mssql_replication_network`, Oracle RAC's `oracle_public_network`, `oracle_scan_ips` and `oracle_priv_ips`, `monitoring_node_targets`) - set those to the lab's network before the first playbook.

---

## Passwords of the playbooks

The passwords in `automation/ansible/group_vars/*.yml` are the lab's own to set. **A playbook stops before it does anything while one it
uses is still the `ChangeMe_...` that ships**, naming the variable, and so does `recover-mysql-cluster-after-outage.sh`. None of them is
an argument or an environment a task states, which a node's `ps` shows: each tool reads its own from standard input.

## Passwords in `sre_config.json`

Every `<name>_password` in this config can be written three ways. A literal is taken first; `_env` and `_ref` are one ref, and the two naming different keys is refused:

| Written as | Where the value comes from |
| --- | --- |
| `"sa_password": "..."` | the literal in the file |
| `"sa_password_env": "LAB_SA"` | the key `LAB_SA` in the encrypted secret store - the old spelling of `_password_ref`. Until 0.26.0 the environment variable `LAB_SA`; no password is read from the environment now |
| `"sa_password_ref": "LAB_SA"` | the key `LAB_SA` in the encrypted secret store |

**The ref is the form to use, and it is what `data/sre_config.example.json` now shows.** Put the
value in the store once and the config file stops being a place secrets live:

```bash
printf '%s' '{"ref": "LAB_SA", "value": "<password>"}' | dbabrain common secret-set -    # stdin only
```

The literal stays supported because it is genuinely defensible here: these values configure a
machine that is created from a template, rehearsed on, and destroyed. The case it does not cover
is **the lab that gets kept** — at which point a password typed into a config file has become a
stored credential living outside the store, outside `check-secret`, and inside a file that gets
copied between machines.

A ref is resolved **at the point of use, not at load time**. `sre` serialises whole config
sections into a base64 payload for PowerShell and hands them to Ansible, and those consumers
cannot look a ref up — they need the value. Resolving on load would put the secret into every dump
of the config; not resolving at all would ship a ref to a script that cannot use it. So the raw
section keeps the ref and `resolved_credentials()` / `resolved_database_defaults()` produce the
values, with the `_ref` and `_env` keys dropped so the payload carries the password and not the
name of where the password is kept.

## Supported Lab Database Versions

This SRE lab is opinionated: the database version, OS template, topology, ports, and verification target are part of the runbook. The active values below come from `data/sre_config.json`, Ansible `group_vars`, and the inventory files under `dbabrain/sre/inventory`.

| Stack | Version / package source | Nodes | Topology | Main ports | Verification |
|---|---|---|---|---|---|
| MySQL | MySQL 8.4 LTS via Oracle MySQL APT repo component `mysql-8.4-lts`; installs `mysql-server` and `mysql-shell` | `mysql-01` `198.51.100.11`, `mysql-02` `.12`, `mysql-03` `.13` | 3-node MySQL InnoDB Cluster; first inventory host bootstraps the cluster | 3306 classic SQL, 33061 group replication | `check-mysql-cluster` expects cluster `status=OK`, 1 PRIMARY, 2 SECONDARY |
| PostgreSQL | PostgreSQL 16 from Ubuntu packages; installs `postgresql-16`, `postgresql-client-16`, `postgresql-contrib` | `pg-01` `198.51.100.21`, `pg-02` `.22`, `pg-03` `.23` | 1 primary + 2 physical streaming replicas seeded by `pg_basebackup` | 5432 | `check-postgresql-ha` expects 1 primary not in recovery and 2 streaming replicas |
| SQL Server | SQL Server 2025 Developer via Microsoft Ubuntu 24.04 APT repo; installs `mssql-server`, `mssql-tools18`, `unixodbc-dev` | `mssql-01` `198.51.100.31`, `mssql-02` `.32`, `mssql-03` `.33` | 3-node Always On Availability Group, `CLUSTER_TYPE = NONE`, synchronous commit, manual failover | 1433 SQL, 5022 HADR endpoint | query AG DMV state; expected 1 PRIMARY and 2 SECONDARY replicas |

Shared infrastructure:

- Default Linux DB template for MySQL/PostgreSQL/SQL Server: `tpl-ubuntu-2404`.
- Shared bastion: `bastion-01` at `198.51.100.3`.
- SSH model: Windows host key reaches only bastion; bastion key reaches database nodes.
- Default VM sizing used by this runbook: bastion 2 vCPU / 2 GB RAM, database nodes 2 vCPU / 4 GB RAM.

---

## MySQL + bastion-01: Complete Setup Sequence

This is the end-to-end sequence to bring up bastion-01 and the MySQL InnoDB Cluster from scratch.

### MySQL Lab Definition

| Item | Value |
|---|---|
| Database version | MySQL 8.4 LTS (`mysql_apt_repo_components: mysql-8.4-lts`, plus `mysql-tools`) |
| Packages | `mysql-server`, `mysql-shell` |
| Cluster name | `mysql-lab` |
| Nodes | `mysql-01` `198.51.100.11`, `mysql-02` `198.51.100.12`, `mysql-03` `198.51.100.13` |
| Role model | First inventory host is the bootstrap/primary node; the other two join as replicas/secondaries |
| Ports | `3306` classic SQL, `33061` group replication seed/local address |
| Cluster admin | `clusteradmin` from `sre.database_defaults.mysql` / `group_vars/mysql.yml` |
| Network allowed for replication | `198.51.100.0/24` |
| Idempotency marker | `/var/lib/mysql/.innodb-cluster-ready` on the primary |

The playbook installs MySQL from the Oracle APT repo, deploys `/etc/mysql/conf.d/z99-cluster.cnf`, creates the cluster admin on every node, renders `/tmp/bootstrap-mysql-cluster.js` on the first node, and runs `mysqlsh --js` to create or verify the InnoDB Cluster.

### Prerequisites

- VMware Workstation template exists and has been bootstrapped (see [Template Bootstrap](#template-bootstrap-one-time)).
- Windows SSH key pair exists at the path configured in `sre_config.json → sre.credentials.ssh_identity_file`.

---

### Step 1 — Clone VMs

```powershell
python -m dbabrain.sre.cli run-powershell 01-clone-vms -- -Group shared
python -m dbabrain.sre.cli run-powershell 01-clone-vms -- -Group mysql
```

Clones bastion-01 (shared) and mysql-01/02/03 from the template snapshot. VMs are off after this step.

---

### Step 2 — Set CPU and Memory

```powershell
python -m dbabrain.sre.cli run-powershell 02-set-vm-resources -- -Group shared -CpuCount 2 -MemoryGB 2
python -m dbabrain.sre.cli run-powershell 02-set-vm-resources -- -Group mysql  -CpuCount 2 -MemoryGB 4
```

VMs must be off. Adjust CPU/RAM to match your host capacity.

---

### Step 3 — Start VMs

```powershell
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -Group shared
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -Group mysql
```

---

### Step 4 — Fix Guest Identity

```powershell
python -m dbabrain.sre.cli run-powershell 04-fix-guest-identity -- -Group shared
python -m dbabrain.sre.cli run-powershell 04-fix-guest-identity -- -Group mysql
```

Sets the correct hostname, regenerates machine-id, and assigns the static IP defined in `sre_config.json → sre.inventory`. VMs reboot automatically after this step.

---

### Step 5 — Deploy Windows Host SSH Key to Bastion

```powershell
python -m dbabrain.sre.cli run-powershell 08-deploy-host-ssh-key -- -Group shared
```

Pushes the Windows host public key into `~/.ssh/authorized_keys` on **bastion-01 only** (and other shared VMs like mon-01 if present). MySQL nodes are **not** targeted here.

**Why only bastion?**
- All SSH-based commands (`run-bastion-script`, `run-bastion-playbook`, `check-*`) use bastion as the entry point.
- `check-mysql-cluster` and `check-postgresql-ha` route through bastion, which runs a second `ssh` to the node with its own key — the Windows host never connects directly to MySQL/PostgreSQL nodes.
- bastion's own key is deployed to MySQL nodes in Step 6 — that is the only key MySQL nodes need.

Every SSH call is a key login with no password prompt, so the Windows host needs key-based auth on bastion. This is the only node that requires the host key.

**How `sre` reaches the lab (0.24.0).** `sre` starts no `ssh` of its own: every call above hands a request to **`common.cli run-cmd`** through `transport` (rules R10) - `access` names the bastion, the login (`guest_user`) and the key (`sre.credentials.ssh_identity_file`, or the agent's keys when it is unset), and a hop to a node rides inside `command` as a nested `ssh` run on the bastion. The request goes in on stdin, so the MySQL admin and guest passwords a check carries no longer show on this machine's process list. Two consequences: the lab needs the `ssh` extra (paramiko) - `pip install '<package>[ssh]'` - and the connect timeout is still 10 seconds while a command stays unbounded, as `ssh` had it. A step that could not reach the bastion at all exits **255**, the code `ssh` used, which is what the wait-for-bastion retry keys on.

---

### Step 6a — Sync Repo and Deploy Bastion Key (VMware Tools)

```powershell
python -m dbabrain.sre.cli run-powershell 07-bootstrap-bastion-ansible -- -TargetGroup mysql
```

Runs via VMware Tools (no SSH from host required yet). Does three things:
1. Packages `dbabrain/sre/` and copies it to bastion-01 at `/opt/db-sre/repo`.
2. Generates an ed25519 SSH key pair on bastion-01 (`~/.ssh/id_ed25519`).
3. Appends bastion-01's public key to `~/.ssh/authorized_keys` on every MySQL node — so Ansible can reach them from bastion.

---

### Step 6b — Install Ansible on Bastion

```powershell
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- mysql
```

SSHes from Windows host to bastion-01 and runs `automation/bash/bootstrap-bastion-ansible.sh mysql`. This script:
1. Installs `ansible`, `openssh-client`, `python3`, and other control-node packages via apt.
2. Writes `~/.ssh/config` with hostname→IP mappings for mysql-01/02/03.
3. Seeds `~/.ssh/known_hosts` via `ssh-keyscan`.
4. **Configures NOPASSWD sudo** on each MySQL node (SSHes from bastion → mysql-0x and runs `sudo bash`). Required for Ansible `become: yes`.
5. Validates passwordless SSH: `ssh mysql-01 hostname`, etc.
6. Runs `ansible -m ping` to confirm Ansible connectivity.

The `guest_password` from `sre_config.json` is injected automatically by the Python CLI as `GUEST_BECOME_PASS` env var — the script uses it once to bootstrap NOPASSWD sudo on MySQL nodes, then never needs it again.

Requires: Step 5 (host key on bastion) and Step 6a (repo on bastion, bastion key on MySQL nodes).

---

### Step 7 — Deploy MySQL InnoDB Cluster

```powershell
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/mysql-cluster.yml `
    -i inventory/mysql/hosts.yml
```

SSHes to bastion-01 and runs `ansible-playbook` from `/opt/db-sre/repo`. Requires Step 5 (host key on bastion) and Step 6 (repo synced, bastion key on MySQL nodes).

---

### Step 8 — Verify

```powershell
python -m dbabrain.sre.cli check-shared-vms --vm-name bastion-01
python -m dbabrain.sre.cli check-mysql-cluster
```

`check-shared-vms` verifies hostname, IP, and systemd state via SSH.
`check-mysql-cluster` runs `mysqlsh` on the primary and requires: `status=OK`, 1 PRIMARY, 2 SECONDARY.

---

## PostgreSQL HA: Complete Setup Sequence

### PostgreSQL Lab Definition

| Item | Value |
|---|---|
| Database version | PostgreSQL 16 (`postgresql_major_version: 16`) |
| Packages | `postgresql-16`, `postgresql-client-16`, `postgresql-contrib` |
| Cluster name | `postgresql-lab` |
| Nodes | `pg-01` `198.51.100.21` primary, `pg-02` `198.51.100.22` replica, `pg-03` `198.51.100.23` replica |
| Port | `5432` |
| Data directory | `/var/lib/postgresql/16/main` |
| Config directory | `/etc/postgresql/16/main` |
| PostgreSQL bin directory | `/usr/lib/postgresql/16/bin` |
| Admin user | `postgres` |
| Replication user | `replicator` |
| Client network | `198.51.100.0/24` via `scram-sha-256` |
| Replication network | `198.51.100.0/24` via `scram-sha-256` |

### PostgreSQL HA Architecture

Current architecture: **native PostgreSQL physical streaming replication only**.

It does **not** currently use:

- Patroni
- etcd / Consul / ZooKeeper distributed consensus
- HAProxy / PgBouncer / VIP listener
- Pacemaker / Corosync
- repmgr
- automatic leader election
- automatic application connection failover

`pg-01` is the fixed primary chosen from the first host in `inventory/postgresql/hosts.yml`; `pg-02` and `pg-03` are seeded from `pg-01` with `pg_basebackup -R`, which writes standby connection metadata for automatic replica startup.

What this means operationally:

- The cluster has replicated standby copies for HA/DR lab validation.
- If `pg-01` fails, PostgreSQL will not automatically promote `pg-02` or `pg-03`.
- Failover is manual until a failover manager is added.
- Applications must connect directly to the active primary IP, or an external routing layer must be added later.
- The current check validates replication health, not automatic failover capability.

Recommended future HA target: **Patroni + etcd + HAProxy/PgBouncer or VIP** if the lab needs production-like automatic failover. In that model, etcd stores cluster state, Patroni manages leader election and promotion, and HAProxy/PgBouncer/VIP gives clients a stable endpoint.

Important behavior:

- `wal_level = replica`, `max_wal_senders = 10`, `max_replication_slots = 10`, `hot_standby = on`, and `wal_log_hints = on` are deployed through `conf.d/99-db-sre-ha.conf`.
- `listen_addresses = '*'` and `port = 5432` are set in the same managed config file.
- Password encryption is `scram-sha-256`.
- Replicas store `/var/lib/postgresql/.pgpass` for reconnecting to the primary as `replicator`.
- The primary is the one host whose inventory entry says `postgresql_role: primary`; none or two, and the playbook stops before a node is changed. The order of the list decides nothing.
- Replicas are reseeded only when `postgresql_force_reseed: true` or when the marker `/var/lib/postgresql/16/main/.db-sre-replica-ready` is missing.
- A reseed empties the node's data directory. Without `postgresql_force_reseed: true` a node that is no standby and holds a database, a role or a table of its own is not emptied: the playbook stops there and names what it holds. That is the old primary after a failover, or a role written on the wrong host.
- Synchronous replication is currently disabled (`postgresql_synchronous_replication: false`), so this is asynchronous streaming replication unless that variable is changed.
- The built-in health check should show `pg-01` as primary (`pg_is_in_recovery() = false`) and both replicas streaming from it.

End-to-end sequence to bring up the PostgreSQL HA cluster (pg-01/02/03). bastion-01 must already be up and the Windows host key must already be on it (Steps 1–5 of the MySQL sequence, or just shared VMs if MySQL was deployed first).

> If MySQL is already running, skip the shared-VM steps — bastion-01 is reused as-is.

### Step 1 — Clone VMs

```powershell
python -m dbabrain.sre.cli run-powershell 01-clone-vms -- -Group postgresql
```

### Step 2 — Set CPU and Memory

```powershell
python -m dbabrain.sre.cli run-powershell 02-set-vm-resources -- -Group postgresql -CpuCount 2 -MemoryGB 4
```

### Step 3 — Start VMs

```powershell
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -Group postgresql
```

### Step 4 — Fix Guest Identity

```powershell
python -m dbabrain.sre.cli run-powershell 04-fix-guest-identity -- -Group postgresql
```

Assigns static IPs (198.51.100.21–23), sets hostnames pg-01/02/03, reboots.

### Step 5 — Sync Repo and Deploy Bastion Key

```powershell
python -m dbabrain.sre.cli run-powershell 07-bootstrap-bastion-ansible -- -TargetGroup postgresql
```

Copies `dbabrain/sre/` to bastion-01 again (`/opt/db-sre/repo`) and deploys bastion's ed25519 public key to pg-01/02/03.

### Step 6 — Bootstrap Ansible on Bastion

```powershell
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- postgresql
```

Installs Ansible (if not present), writes SSH config for pg-01/02/03, seeds known_hosts, configures NOPASSWD sudo on each PostgreSQL node, and validates `ansible -m ping`.

### Step 7 — Deploy PostgreSQL HA

```powershell
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/postgresql-ha.yml `
    -i inventory/postgresql/hosts.yml
```

### Step 8 — Verify

```powershell
python -m dbabrain.sre.cli check-postgresql-ha
```

Requires: 1 primary (not in recovery) + 2 streaming replicas.

The playbook stages are:

1. **Install and configure all PostgreSQL nodes** - installs PostgreSQL 16 packages, deploys `99-db-sre-ha.conf` and `pg_hba.conf`, starts the service, sets the `postgres` password on the primary, and creates or updates the `replicator` role.
2. **Seed replicas from the primary** - stops each replica when reseed is needed, clears its data directory, runs `pg_basebackup` from `pg-01`, writes the replica-ready marker, and starts PostgreSQL again.

Useful manual checks through the CLI:

```powershell
# Primary should return f
python -m dbabrain.sre.cli ssh 198.51.100.21 -- "sudo -u postgres psql -tAc \"SELECT pg_is_in_recovery();\""

# Primary should show both replicas as streaming
python -m dbabrain.sre.cli ssh 198.51.100.21 -- "sudo -u postgres psql -x -c \"SELECT application_name, client_addr, state, sync_state, replay_lag FROM pg_stat_replication;\""

# Each replica should return t
python -m dbabrain.sre.cli ssh 198.51.100.22 -- "sudo -u postgres psql -tAc \"SELECT pg_is_in_recovery();\""
python -m dbabrain.sre.cli ssh 198.51.100.23 -- "sudo -u postgres psql -tAc \"SELECT pg_is_in_recovery();\""
```

---

## SQL Server 2025 AG: Complete Setup Sequence

End-to-end sequence to bring up a 3-node SQL Server 2025 Always On Availability Group (mssql-01/02/03, CLUSTER_TYPE = NONE). bastion-01 must already be up with the Windows host key deployed.

### SQL Server Lab Definition

| Item | Value |
|---|---|
| Database version | SQL Server 2025 |
| Edition / PID | Developer (`mssql_pid: developer`) |
| Package source | Microsoft Ubuntu 24.04 repo `https://packages.microsoft.com/ubuntu/24.04/mssql-server-2025` |
| Packages | `mssql-server`, `mssql-tools18`, `unixodbc-dev` |
| Nodes | `mssql-01` `198.51.100.31`, `mssql-02` `198.51.100.32`, `mssql-03` `198.51.100.33` |
| Port | `1433` |
| HADR endpoint | `Hadr_endpoint` on TCP `5022` |
| Availability Group | `AG_SQL2025_LAB` |
| AG mode | `CLUSTER_TYPE = NONE`, `DB_FAILOVER = ON`, synchronous commit, manual failover, automatic seeding |
| SQL Agent | Enabled in `mssql.conf` |
| sqlcmd | `/opt/mssql-tools18/bin/sqlcmd -C` because sqlcmd 18 requires certificate trust handling |

This is a Linux SQL Server Always On lab without Windows Server Failover Cluster or Pacemaker. The playbook creates certificate-based database mirroring endpoints, creates the AG on the first inventory host, and joins the two secondary replicas.

### Step 1 — Clone VMs

```powershell
python -m dbabrain.sre.cli run-powershell 01-clone-vms -- -Group sqlserver
```

### Step 2 — Set CPU and Memory

```powershell
python -m dbabrain.sre.cli run-powershell 02-set-vm-resources -- -Group sqlserver -CpuCount 2 -MemoryGB 4
```

SQL Server requires at least 2 GB RAM per node. 4 GB is recommended.

### Step 3 — Start VMs

```powershell
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -Group sqlserver
```

### Step 4 — Fix Guest Identity

```powershell
python -m dbabrain.sre.cli run-powershell 04-fix-guest-identity -- -Group sqlserver
```

Assigns static IPs (198.51.100.31–33), sets hostnames mssql-01/02/03, reboots.

### Step 5 — Sync Repo and Deploy Bastion Key

```powershell
python -m dbabrain.sre.cli run-powershell 07-bootstrap-bastion-ansible -- -TargetGroup sqlserver
```

Copies `dbabrain/sre/` to bastion-01 again (`/opt/db-sre/repo`) and deploys bastion's ed25519 public key to mssql-01/02/03.

### Step 6 — Bootstrap Ansible on Bastion

```powershell
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- sqlserver
```

Installs Ansible, writes SSH config for mssql-01/02/03, seeds known_hosts, configures NOPASSWD sudo on each SQL Server node, and validates `ansible -m ping`.

### Step 7 — Deploy SQL Server 2025 AG

```powershell
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/sqlserver-ag.yml `
    -i inventory/sqlserver/hosts.yml
```

The playbook runs three plays in sequence:
1. **Install SQL Server** — Adds Microsoft APT repo, installs `mssql-server` + `mssql-tools18`, runs `mssql-conf setup` (SA password + EULA), deploys `mssql.conf` (HA + SQL Agent enabled), starts the service.
2. **Certificates and endpoints** — Creates a master key and DBM certificate on the primary, distributes the cert files to secondaries, creates and starts the `Hadr_endpoint` (port 5022) on all nodes.
3. **Bootstrap AG** — Creates the `AG_SQL2025_LAB` Availability Group with `CLUSTER_TYPE = NONE` (no Windows/Pacemaker cluster required), joins secondaries, writes an idempotency marker.

### Step 8 — Verify

```bash
# in Git Bash: the command on standard input, so the password is in no process list
cat <<'EOS' | python -m dbabrain.sre.cli ssh --stdin 198.51.100.31
SQLCMDPASSWORD='<mssql_sa_password>' /opt/mssql-tools18/bin/sqlcmd -C -S localhost -U SA -Q "SELECT ag.name, ar.replica_server_name, ars.role_desc FROM sys.availability_groups ag JOIN sys.availability_replicas ar ON ag.group_id=ar.group_id LEFT JOIN sys.dm_hadr_availability_replica_states ars ON ar.replica_id=ars.replica_id;"
EOS
```

Expected output: mssql-01 = PRIMARY, mssql-02 = SECONDARY, mssql-03 = SECONDARY.

---

## Oracle RAC 26ai: Complete Setup Sequence

End-to-end sequence to bring up a 2-node Oracle 23ai RAC on Oracle Linux R9U6 (rac01/rac02). bastion-01 must already be up with the Windows host key deployed.

> Oracle RAC VMs are cloned from the Oracle Linux R9U6 template (`tpl-oraclelinux-r9u6`), not the Ubuntu template. Ensure the Oracle Linux template is bootstrapped first (`00-bootstrap-template-remote-access -- -Template oraclelinux`).
>
> Set `oracle.grid_installer_path` and `oracle.db_installer_path` in `sre_config.json` before Step 9.

### Step 1 — Clone VMs

```powershell
python -m dbabrain.sre.cli run-powershell 01-clone-vms -- -Group oracle_rac
```

Clones rac01 and rac02 from the Oracle Linux template snapshot.

### Step 2 — Set CPU and Memory

```powershell
python -m dbabrain.sre.cli run-powershell 02-set-vm-resources -- -Group oracle_rac -CpuCount 4 -MemoryGB 12
```

Oracle 26ai RAC requires significant resources: 12 GB SGA + 4 GB PGA per node. 4 vCPU / 12 GB RAM per node is the recommended minimum for a 32 GB lab host (26 GB total for both nodes).

### Step 3 — Start VMs

```powershell
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -Group oracle_rac
```

### Step 4 — Fix Guest Identity

```powershell
python -m dbabrain.sre.cli run-powershell 04-fix-guest-identity -- -Group oracle_rac
```

Assigns static IPs (198.51.100.41–42), sets hostnames rac01/rac02, reboots.

### Step 5 — Stop VMs and Add Shared ASM Disks

Oracle ASM requires multi-writer shared VMDKs that must be attached while VMs are off.

```powershell
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group oracle_rac
python -m dbabrain.sre.cli run-powershell 08-add-oracle-shared-disks
```

Creates and attaches 5 shared VMDKs in `C:\VMs\oracle_rac_shared\`:

| Disk | Size | Use |
|---|---|---|
| ocr01/02/03 | 10 GB × 3 | OCR — Oracle Cluster Registry (ASM diskgroup) |
| data01 | 50 GB | DATA diskgroup |
| fra01 | 30 GB | FRA diskgroup |

The disks are attached to SCSI controller 1 as `independent-persistent` (not snapshotted). Default sizes can be overridden: `08-add-oracle-shared-disks -- -OcrDiskGb 15 -DataDiskGb 80`. Use `-Force` to recreate existing disks.

### Step 6 — Start VMs

```powershell
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -Group oracle_rac
```

Verify the 5 shared disks appear in the guest as `/dev/sdb` through `/dev/sdf` before running Ansible.

### Step 7 — Sync Repo and Deploy Bastion Key

```powershell
python -m dbabrain.sre.cli run-powershell 07-bootstrap-bastion-ansible -- -TargetGroup oracle_rac
```

Copies `dbabrain/sre/` to bastion-01 again (`/opt/db-sre/repo`) and deploys bastion's ed25519 public key to rac01/rac02.

### Step 8 — Bootstrap Ansible on Bastion

```powershell
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- oracle_rac
```

Installs Ansible, writes SSH config for rac01/rac02, seeds known_hosts, configures NOPASSWD sudo on each RAC node, and validates `ansible -m ping`. The next hint printed by the script will reference `oracle-rac-os-prep.yml` as the next playbook.

### Step 9 — OS Preparation

```powershell
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-rac-os-prep.yml `
    -i inventory/oracle/rac/hosts.yml
```

Runs on both nodes. Installs Oracle prerequisite packages (binutils, libaio, ksh, unzip, etc.), creates OS groups (`oinstall`, `dba`, `asmadmin`, …), creates `grid` and `oracle` users, sets kernel parameters (`shmmax`, `sem`, `hugepages`), configures `/etc/hosts` with public/VIP/SCAN/private entries, labels ASM disks via udev rules, and prepares the Oracle directory tree under `/u01/`.

**Must run before staging installers** — `09-stage-oracle-installer` sets `chown grid:oinstall` on the Grid ZIP, which requires the `grid` user and `oinstall` group to exist.

### Step 10 — Stage Oracle Installer ZIPs

Before running this step, set the installer paths in `sre_config.json`:

```json
"oracle": {
  "grid_installer_path": "D:/softwares/LINUX.X64_2326100_grid_home.zip",
  "db_installer_path":   "D:/softwares/LINUX.X64_2326100_db_home.zip",
  "install_stage": "/u01/app/stage"
}
```

Then run:

```powershell
python -m dbabrain.sre.cli run-powershell 09-stage-oracle-installer
```

Transfer path: **Windows host → bastion-01 → rac01, rac02**

1. SCPs both ZIPs to bastion `/tmp/oracle-installer-stage/`.
2. From bastion, SCPs each ZIP to `/u01/app/stage/` on rac01 and rac02.
3. Sets ownership: `grid:oinstall` for the Grid ZIP, `oracle:oinstall` for the DB ZIP.
4. Cleans up the bastion temp directory.

### Step 10b — Install Grid Infrastructure

```powershell
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-rac-grid.yml `
    -i inventory/oracle/rac/hosts.yml
```

Unzips the Grid Home ZIP, runs `gridSetup.sh` in silent mode using a response file, runs `root.sh` on both nodes (sequentially: rac01 first, then rac02), and starts the GI stack. OCR and VOTE disks are formatted into the OCR diskgroup, DATA and FRA diskgroups are created.

This play takes 20–40 minutes depending on storage speed.

### Step 10c — Install Oracle Database

```powershell
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-rac-db.yml `
    -i inventory/oracle/rac/hosts.yml
```

Installs the Oracle DB Home, creates the RAC database (`pridb`) via `dbca` in silent mode with the PDB `pridbpdb1`. Both nodes join as RAC instances.

### Step 11 — Verify

```powershell
# Check ASM and CRS from rac01
python -m dbabrain.sre.cli ssh 198.51.100.41 -- "sudo -u grid /u01/app/23c/grid/bin/crsctl stat res -t"

# Check RAC instances
python -m dbabrain.sre.cli ssh 198.51.100.41 -- "sudo -u oracle /u01/app/product/db23c/bin/srvctl status database -d pridb"
```

Expected: GI stack online, pridb running on both rac01 and rac02.

---

## Oracle DataGuard 26ai: Complete Setup Sequence

End-to-end sequence to bring up a 2-node Oracle 23ai DataGuard configuration (orapri / orastb) on Oracle Linux R9U6. bastion-01 must already be up with the Windows host key deployed.

> DG uses only the Oracle DB Home installer (no Grid Infrastructure). Only `oracle.db_installer_path` needs to be set in `sre_config.json`.
>
> DG nodes use local filesystem storage — no shared VMDKs are required.

### Step 1 — Clone VMs

```powershell
python -m dbabrain.sre.cli run-powershell 01-clone-vms -- -Group oracle_dg
```

Clones orapri and orastb from the Oracle Linux template snapshot.

### Step 2 — Set CPU and Memory

```powershell
python -m dbabrain.sre.cli run-powershell 02-set-vm-resources -- -Group oracle_dg -CpuCount 2 -MemoryGB 8
```

DG is lighter than RAC: SGA 4 GB + PGA 1 GB per node. 2 vCPU / 8 GB RAM is sufficient for a lab.

### Step 3 — Start VMs

```powershell
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -Group oracle_dg
```

### Step 4 — Fix Guest Identity

```powershell
python -m dbabrain.sre.cli run-powershell 04-fix-guest-identity -- -Group oracle_dg
```

Assigns static IPs (198.51.100.51 → orapri, 198.51.100.52 → orastb), sets hostnames, reboots.

### Step 5 — Sync Repo and Deploy Bastion Key

```powershell
python -m dbabrain.sre.cli run-powershell 07-bootstrap-bastion-ansible -- -TargetGroup oracle_dg
```

Copies `dbabrain/sre/` to bastion-01 again (`/opt/db-sre/repo`) and deploys bastion's ed25519 public key to orapri/orastb.

### Step 6 — Bootstrap Ansible on Bastion

```powershell
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- oracle_dg
```

Installs Ansible (if not present), writes SSH config for orapri/orastb, seeds known_hosts, configures NOPASSWD sudo, and validates `ansible -m ping`.

### Step 7 — OS Preparation

```powershell
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-dg-os-prep.yml `
    -i inventory/oracle/dataguard/hosts.yml
```

Runs on both nodes. Installs Oracle prerequisite packages, creates OS groups (`oinstall`, `dba`, `dgdba`, …), creates `oracle` user, sets kernel parameters, creates Oracle directory tree (`/u01/app/oracle/`, `/u01/app/product/db23c/`, `/u01/app/stage/`, redo log and FRA dirs), deploys `.setenv.sh` env script, disables transparent hugepages, disables firewalld and sets SELinux to permissive.

### Step 8 — Stage DB Installer

Set the DB installer path in `sre_config.json` if not done already:

```json
"oracle": {
  "grid_installer_path": null,
  "db_installer_path": "D:/softwares/LINUX.X64_2326100_db_home.zip",
  "install_stage": "/u01/app/stage"
}
```

Then run:

```powershell
python -m dbabrain.sre.cli run-powershell 09-stage-oracle-installer -- -Group oracle_dg
```

Transfer path: **Windows host → bastion-01 → orapri, orastb**

Only the DB Home ZIP is transferred. Ownership is set to `oracle:oinstall`. The Grid installer is not required for DataGuard.

### Step 9 — Install Oracle DB and Create Primary Database

```powershell
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-dg-primary.yml `
    -i inventory/oracle/dataguard/hosts.yml
```

Two plays run sequentially:

1. **Install Oracle DB software on all nodes** — Unzips DB Home on both orapri and orastb, runs `runInstaller` in silent software-only mode, runs `root.sh`, deploys `listener.ora` and `tnsnames.ora`, starts the listener on both nodes.
2. **Create primary database** — Runs `dbca` in silent mode on orapri only to create `dgpri` (SID), enables archivelog mode, enables `dg_broker_start=TRUE`.

This play takes 20–40 minutes. An idempotency marker (`.db-sre-dg-primary-ready`) is written to skip DB creation on re-runs. A re-run signs in with the stated `oracle_system_password` first and stops when the database has another: it changes no password (MySQL and RAC the same; Grafana's is set at every run).

### Step 10 — Create Standby and Configure DG Broker

```powershell
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-dg-standby.yml `
    -i inventory/oracle/dataguard/hosts.yml
```

Runs from orastb (standby) perspective:
1. Creates standby directories and password file on orastb.
2. Creates a minimal pfile and starts orastb in `NOMOUNT` mode.
3. Runs `RMAN DUPLICATE TARGET DATABASE FOR STANDBY FROM ACTIVE DATABASE` — copies the entire primary database over the network to orastb.
4. Starts Managed Recovery Process (MRP) on orastb: `ALTER DATABASE RECOVER MANAGED STANDBY DATABASE DISCONNECT FROM SESSION`.
5. Enables `dg_broker_start=TRUE` on orastb.
6. Configures the DG broker via `DGMGRL` on orapri: creates configuration `dg-lab`, adds `dg_standby` as physical standby, enables the configuration, sets protection mode (`MaxAvailability`) and log transport (`SYNC`).

An idempotency marker (`.db-sre-dg-ready`) is written to skip re-configuration on re-runs. To force reseed the standby: set `oracle_standby_force_reseed: true` in `group_vars/oracle_dg.yml`.

### Step 11 — Verify

```powershell
# Check DG broker status from primary
python -m dbabrain.sre.cli ssh 198.51.100.51 -- "sudo -u oracle ORACLE_SID=dgpri ORACLE_HOME=/u01/app/product/db23c /u01/app/product/db23c/bin/dgmgrl / 'show configuration'"

# Check apply lag on standby
python -m dbabrain.sre.cli ssh 198.51.100.52 -- "sudo -u oracle ORACLE_SID=dgstby ORACLE_HOME=/u01/app/product/db23c /u01/app/product/db23c/bin/sqlplus -S / as sysdba <<'EOF'
SELECT DEST_ID, STATUS, TARGET, ARCHIVER, SCHEDULE, DESTINATION FROM V\$ARCHIVE_DEST WHERE TARGET='STANDBY';
EOF"
```

Expected: `show configuration` returns `SUCCESS`, configuration protection mode `MaxAvailability`, both databases status `SUCCESS`.

---

## setup-sequence — Run a complete cluster setup with one command

`setup-sequence` calls individual SRE sub-commands as child Python processes in sequence. It never invokes PowerShell or SSH directly — each step is a subprocess of `python -m dbabrain.sre.cli`.

```powershell
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence <db_type> [options]
```

### Supported db_type values

| db_type | Steps | Equivalent manual sequence |
|---|---|---|
| `shared` | 5 | Provision bastion-01 / mon-01 / log-01 only |
| `mysql` | 14 | MySQL + bastion-01: Complete Setup Sequence |
| `postgresql` | 14 | PostgreSQL HA: Complete Setup Sequence |
| `mssql` | 14 | SQL Server 2025 AG: Complete Setup Sequence |
| `oracle-rac` | 20 | Oracle RAC 26ai: Complete Setup Sequence |
| `oracle-dg` | 19 | Oracle DataGuard 26ai: Complete Setup Sequence |

### Options

| Flag | Description |
|---|---|
| `--dry-run` | Print each step's command without executing |
| `--from-step N` | Skip steps before N and resume from step N (1-based) |
| `--continue-on-error` | Continue to the next step even if a step fails |

### Examples

```powershell
# Provision a full cluster from scratch
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence mssql
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence mysql
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence postgresql
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence oracle-rac
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence oracle-dg

# Preview all commands without executing
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence mssql --dry-run

# Resume from step 5 after a previous failure
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence oracle-rac --from-step 5

# Continue past failures instead of aborting
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence oracle-dg --continue-on-error
```

### Steps per db_type

**shared** — 5 steps:

| Step | Sub-command | Args |
|---|---|---|
| 1 | `run-powershell 01-clone-vms` | `-Group shared` |
| 2 | `run-powershell 02-set-vm-resources` | `-Group shared -CpuCount 2 -MemoryGB 2` |
| 3 | `run-powershell 03-start-vms` | `-Group shared` |
| 4 | `run-powershell 04-fix-guest-identity` | `-Group shared` |
| 5 | `run-powershell 08-deploy-host-ssh-key` | `-Group shared` |

**mysql / postgresql / mssql** — 14 steps, same structure; only the `-Group` and final playbook differ:

| Step | Sub-command | Args | ~Time |
|---|---|---|---|
| 1 | `run-powershell 01-clone-vms` | `-Group shared` | 25s |
| 2 | `run-powershell 02-set-vm-resources` | `-Group shared -CpuCount 2 -MemoryGB 2` | 1s |
| 3 | `run-powershell 03-start-vms` | `-Group shared` | 50s |
| 4 | `run-powershell 04-fix-guest-identity` | `-Group shared` | 3m |
| 5 | `run-powershell stop-vms` | `-VmName mon-01` | 7s |
| 6 | `run-powershell stop-vms` | `-VmName log-01` | 7s |
| 7 | `run-powershell 01-clone-vms` | `-Group <db_group>` | 20s |
| 8 | `run-powershell 02-set-vm-resources` | `-Group <db_group> -CpuCount 2 -MemoryGB 4` | 1s |
| 9 | `run-powershell 03-start-vms` | `-Group <db_group>` | 50s |
| 10 | `run-powershell 04-fix-guest-identity` | `-Group <db_group>` | 2–3m |
| 11 | `run-powershell 07-bootstrap-bastion-ansible` | `-TargetGroup <db_group>` | 10s |
| 12 | `run-powershell 08-deploy-host-ssh-key` | `-VmName bastion-01` | 5s |
| 13 | `run-bastion-script bootstrap-bastion-ansible` | `<db_group>` | 2–3m |
| 14 | `run-bastion-playbook <playbook>.yml` | `-i inventory/<db_group>/hosts.yml` | mysql ~12m / pg ~12m / mssql ~6m |

Group → playbook: `mysql` → `mysql-cluster.yml`, `postgresql` → `postgresql-ha.yml`, `mssql` (group `sqlserver`) → `sqlserver-ag.yml`.

Actual total time: **mysql/postgresql ~25–30m** · **mssql ~15–20m** from scratch.

**Note on `01-clone-vms`:** Skips if the VM directory already exists (no overwrite). To re-clone from scratch: delete the VM directory first, or run with `-Force`. If the VM is deleted in VMware but the directory remains → clone is skipped but `02-set-vm-resources` will fail (VM still running).

**oracle-rac** — 20 steps:

| Step | Sub-command | Args | ~Time |
|---|---|---|---|
| 1 | `run-powershell 01-clone-vms` | `-Group shared` | 25s |
| 2 | `run-powershell 02-set-vm-resources` | `-Group shared -CpuCount 2 -MemoryGB 2` | 1s |
| 3 | `run-powershell 03-start-vms` | `-Group shared` | 50s |
| 4 | `run-powershell 04-fix-guest-identity` | `-Group shared` | 3m |
| 5 | `run-powershell stop-vms` | `-VmName mon-01` | 7s |
| 6 | `run-powershell stop-vms` | `-VmName log-01` | 7s |
| 7 | `run-powershell 00-bootstrap-template-remote-access` | `-Template oraclelinux` | - |
| 8 | `run-powershell stop-vms` | `-Group oracle_rac` | - |
| 9 | `run-powershell 01-clone-vms` | `-Group oracle_rac -Force` | 20s |
| 10 | `run-powershell 02-set-vm-resources` | `-Group oracle_rac -CpuCount 4 -MemoryGB 12` | 1s |
| 11 | `run-powershell 08-add-oracle-shared-disks` | *(shared disks must be attached before power on)* | 1m |
| 12 | `run-powershell 03-start-vms` | `-Group oracle_rac` | 1m |
| 13 | `run-powershell 04-fix-guest-identity` | `-Group oracle_rac` | 3m |
| 14 | `run-powershell 07-bootstrap-bastion-ansible` | `-TargetGroup oracle_rac` | 10s |
| 15 | `run-powershell 08-deploy-host-ssh-key` | `-VmName bastion-01` | 5s |
| 16 | `run-bastion-script bootstrap-bastion-ansible` | `oracle_rac` | 3m |
| 17 | `run-bastion-playbook oracle-rac-os-prep.yml` | `-i inventory/oracle/rac/hosts.yml` | 20m |
| 18 | `run-powershell 09-stage-oracle-installer` | `-Group oracle_rac` | 10–20m |
| 19 | `run-bastion-playbook oracle-rac-grid.yml` | `-i inventory/oracle/rac/hosts.yml` | 40m |
| 20 | `run-bastion-playbook oracle-rac-db.yml` | `-i inventory/oracle/rac/hosts.yml` | 30m |

Actual total time: **oracle-rac ~90–120m** from scratch (mostly grid + db install).

**oracle-dg** — 19 steps:

| Step | Sub-command | Args | ~Time |
|---|---|---|---|
| 1 | `run-powershell 01-clone-vms` | `-Group shared` | 25s |
| 2 | `run-powershell 02-set-vm-resources` | `-Group shared -CpuCount 2 -MemoryGB 2` | 1s |
| 3 | `run-powershell 03-start-vms` | `-Group shared` | 50s |
| 4 | `run-powershell 04-fix-guest-identity` | `-Group shared` | 3m |
| 5 | `run-powershell stop-vms` | `-VmName mon-01` | 7s |
| 6 | `run-powershell stop-vms` | `-VmName log-01` | 7s |
| 7 | `run-powershell 00-bootstrap-template-remote-access` | `-Template oraclelinux` | - |
| 8 | `run-powershell stop-vms` | `-Group oracle_dg` | - |
| 9 | `run-powershell 01-clone-vms` | `-Group oracle_dg -Force` | 20s |
| 10 | `run-powershell 02-set-vm-resources` | `-Group oracle_dg -CpuCount 2 -MemoryGB 8` | 1s |
| 11 | `run-powershell 03-start-vms` | `-Group oracle_dg` | 50s |
| 12 | `run-powershell 04-fix-guest-identity` | `-Group oracle_dg` | 2–3m |
| 13 | `run-powershell 07-bootstrap-bastion-ansible` | `-TargetGroup oracle_dg` | 10s |
| 14 | `run-powershell 08-deploy-host-ssh-key` | `-VmName bastion-01` | 5s |
| 15 | `run-bastion-script bootstrap-bastion-ansible` | `oracle_dg` | 3m |
| 16 | `run-bastion-playbook oracle-dg-os-prep.yml` | `-i inventory/oracle/dataguard/hosts.yml` | 20m |
| 17 | `run-powershell 09-stage-oracle-installer` | `-Group oracle_dg` | 10–20m |
| 18 | `run-bastion-playbook oracle-dg-primary.yml` | `-i inventory/oracle/dataguard/hosts.yml` | 30m |
| 19 | `run-bastion-playbook oracle-dg-standby.yml` | `-i inventory/oracle/dataguard/hosts.yml` | 20m |

Actual total time: **oracle-dg ~75–100m** from scratch.

> **Note:** `setup-sequence` provisions from scratch: shared VMs first (steps 1–4), stops mon-01/log-01 (steps 5–6), then DB VMs (steps 7+) - for the Oracle sequences, steps 7–9 bootstrap the Oracle Linux template, stop the group's VMs and re-clone them with `-Force` (`dbabrain/sre/cli.py` `_SEQUENCE_STEPS`). If VMs already exist, use manual commands in "Deploy to Pre-Existing VMs" or `--from-step N` to skip completed steps.

---

## Deploy to Pre-Existing VMs (No VMware Access on DB Nodes)

Use this flow when the DB VMs already exist and are reachable on the network but you do **not** have VMware Tools access to them — physical hosts, non-VMware hypervisor, cloud instances, or security policy prohibits vmrun on those VMs.

**Rule:** vmrun is only ever used for **bastion-01** (start + fix identity + deploy Windows host key). All DB nodes are reached exclusively via SSH from bastion using key-based auth bootstrapped with `sshpass`.

---

### vmrun Usage Audit — SQL Server 2025 AG Orchestrator

`deploy_sqlserver_ag.py` makes the following SRE CLI calls. Every `run-powershell` invocation names `-VmName bastion-01` only. The 3 SQL nodes are never passed to any vmrun command.

| Step | SRE CLI call | VMware target | Touches SQL nodes? |
|---|---|---|---|
| start-bastion | `run-powershell 03-start-vms -- -VmName bastion-01` | bastion-01 | No |
| fix-bastion-identity | `run-powershell 04-fix-guest-identity -- -VmName bastion-01` | bastion-01 | No |
| deploy-host-key-bastion | `run-powershell 08-deploy-host-ssh-key -- -VmName bastion-01` | bastion-01 | No |
| repo-sync-bastion | `common push-file` to bastion IP (sha256 checked on both ends) + `ssh bastion-IP` extract | None (SFTP/SSH only) | No |
| bastion-key-to-sql-nodes | `ssh bastion-IP` → `sshpass ssh <sql-ip>` | None (SSH only) | SSH+password only |
| bootstrap-bastion-ansible | `run-bastion-script bootstrap-bastion-ansible -- sqlserver` | None (SSH only) | Via Ansible key-auth |
| playbook-sqlserver-ag | `run-bastion-playbook sqlserver-ag.yml` | None (SSH only) | Via Ansible key-auth |
| verify-always-on | `ssh <primary_node>` (a second `ssh` run on the bastion) | None (SSH only) | Via the bastion's key |

---

### SQL Server 2025 AG — Pre-Existing VMs

**Orchestrator:** `dbabrain/sre/data_folder/deploy_sqlserver_ag.py`, run from a source checkout. It reads
`data/sre_config.json` for the bastion and the SSH key, and its own input file for the nodes.

#### Input JSON

Copy `dbabrain/sre/data_folder/install_sql_server.example.json` to `<date>_install_sql_server.json` beside it and
put your own hosts in. `ssh.sudo_user` is the login on the bastion and on the nodes, and the `ansible_user` the tool writes
into the inventory: an input without it is refused before a file is rewritten.

```json
{
  "cluster_name": "sql2025-ag-lab",
  "engine": "sqlserver",
  "version": "2025",
  "deployment_type": "always_on",
  "ssh": {
    "sudo_user": "dba_user",
    "sudo_password_ref": "LAB_SQLSERVER_SUDO_PASSWORD"
  },
  "nodes": [
    {"name": "sql-01", "host": "198.51.100.31", "role": "primary",   "is_primary": true},
    {"name": "sql-02", "host": "198.51.100.32", "role": "secondary", "is_primary": false},
    {"name": "sql-03", "host": "198.51.100.33", "role": "secondary", "is_primary": false}
  ],
  "availability_group": {
    "name": "AG_SQL2025_LAB",
    "primary_node": "198.51.100.31",
    "replicas": ["198.51.100.31", "198.51.100.32", "198.51.100.33"]
  }
}
```

`sudo_password_ref` names a key of the encrypted secret store ([above](#passwords-in-sre_configjson)); a literal
`sudo_password` is read too.

#### Run

```powershell
# from the repository root; the input file is the first argument
$env:PYTHONIOENCODING = "utf-8"
.venv\Scripts\python.exe dbabrain/sre/data_folder/deploy_sqlserver_ag.py dbabrain/sre/data_folder/<date>_install_sql_server.json
```

With no argument it reads the shipped example, whose addresses are not routable. **Before the first step it
rewrites two files of the tree from the input**: `dbabrain/sre/inventory/sqlserver/hosts.yml` (the three nodes,
the primary first) and `mssql_ag_name` in `automation/ansible/group_vars/sqlserver.yml`. Results are written to
`dbabrain/sre/data_folder/<date>_result_install_sql_server.json` (`result_<its name>` for an input not named
`<date>_install_...`), never over the input; the exit code is 1 when a step but the last
failed, and the steps after it are recorded as skipped.

`bootstrap-bastion-ansible` takes the nodes of `sre.inventory.groups.sqlserver` in `data/sre_config.json` when
that group is stated, over the input file's: state the same nodes there, or leave the group out.

#### Pipeline steps (in order)

| Step | Command | vmrun? |
|---|---|---|
| ensure-ssh-key | Verifies/generates `~/.ssh/db_sre_id_ed25519` on Windows host | No |
| start-bastion | `run-powershell 03-start-vms -- -VmName bastion-01` (waits 30s) | bastion-01 only |
| fix-bastion-identity | `run-powershell 04-fix-guest-identity -- -VmName bastion-01` (waits 40s) | bastion-01 only |
| deploy-host-key-bastion | `run-powershell 08-deploy-host-ssh-key -- -VmName bastion-01` | bastion-01 only |
| repo-sync-bastion | Tarballs `dbabrain/sre/`, sends it to the bastion with `common push-file` (hashed on both ends), extracts it to `/opt/db-sre/repo/`, fixes CRLF | No |
| bastion-key-to-sql-nodes | SSH→bastion → `sshpass` pushes bastion pubkey to each SQL node | No |
| bootstrap-bastion-ansible | `run-bastion-script bootstrap-bastion-ansible -- sqlserver` | No |
| playbook-sqlserver-ag | `run-bastion-playbook sqlserver-ag.yml -i inventory/sqlserver/hosts.yml` | No |
| verify-always-on | `ssh <primary_node>` → `sqlcmd -Q "SELECT ... FROM sys.availability_groups ..."` with `mssql_sa_password` of `group_vars/sqlserver.yml`, the one the playbook installed (non-critical) | No |

---

### The other four engines: the bastion, the repository, the keys

MySQL, PostgreSQL, Oracle RAC and Oracle Data Guard have no orchestrator: these four steps come first for each,
then the engine's own below.

- **State the nodes twice**: in `sre.inventory.groups.<group>` of `data/sre_config.json` (`mysql`, `postgresql`,
  `oracle_rac`, `oracle_dg`) and in the group's `hosts.yml` under `dbabrain/sre/inventory/`. `run-bastion-script`
  hands the bootstrap the nodes of `sre_config.json`, and the bootstrap **replaces** the bastion's copy of
  `hosts.yml` with one of names and addresses only.
- `dba_user` below is `sre.credentials.guest_user`: one login, with one password, on the bastion and on every node.
- `07-bootstrap-bastion-ansible` is not used: it hands the keys out through VMware Tools.

```powershell
# 1. Bastion only — vmrun
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -VmName bastion-01
python -m dbabrain.sre.cli run-powershell 04-fix-guest-identity -- -VmName bastion-01
# Wait ~40s for bastion reboot
python -m dbabrain.sre.cli run-powershell 08-deploy-host-ssh-key -- -VmName bastion-01

# 2. The repository on the bastion, at /opt/db-sre/repo: run-bastion-script and run-bastion-playbook run from it
tar --exclude=__pycache__ -cf db-sre-repo.tar -C dbabrain/sre .
python -m dbabrain.common.cli push-file "@push.json"
# push.json: {"local_path": "db-sre-repo.tar", "remote_path": "/tmp/db-sre-repo.tar",
#             "host": {"runtime": "linux", "host": "198.51.100.3", "username": "dba_user", "key_file": "<full path of the host key>"}}
python -m dbabrain.sre.cli ssh 198.51.100.3 -- "echo '123456' | sudo -S bash -c 'rm -rf /opt/db-sre/repo && install -d -m755 /opt/db-sre/repo && tar -xf /tmp/db-sre-repo.tar -C /opt/db-sre/repo && chown -R dba_user:dba_user /opt/db-sre' && find /opt/db-sre/repo/automation \( -name '*.sh' -o -name '*.yml' -o -name '*.cfg' -o -name '*.j2' \) -exec sed -i 's/\r//' {} \;"

# 3. Install sshpass + generate bastion SSH key (SSH only — no vmrun)
python -m dbabrain.sre.cli ssh 198.51.100.3 -- "echo '123456' | sudo -S apt-get install -y -q sshpass 2>&1 | tail -3; [ ! -f ~/.ssh/id_ed25519 ] && ssh-keygen -t ed25519 -N '' -f ~/.ssh/id_ed25519 -q || true"

# 4. Push bastion pubkey to the nodes via sshpass (no vmrun) - the addresses are the group's
python -m dbabrain.sre.cli ssh 198.51.100.3 -- "PUBKEY=\$(cat ~/.ssh/id_ed25519.pub); for IP in 198.51.100.11 198.51.100.12 198.51.100.13; do SSHPASS='123456' sshpass -e ssh -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 dba_user@\$IP \"mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys && grep -qxF \\\"\$PUBKEY\\\" ~/.ssh/authorized_keys || echo \\\"\$PUBKEY\\\" >> ~/.ssh/authorized_keys && echo \$IP: key deployed\"; done"
```

---

### MySQL InnoDB Cluster — Pre-Existing VMs

```powershell
# After the four steps above: bootstrap Ansible + run playbook (SSH only)
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- mysql
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/mysql-cluster.yml `
    -i inventory/mysql/hosts.yml

# Verify
python -m dbabrain.sre.cli check-mysql-cluster
```

---

### PostgreSQL HA — Pre-Existing VMs

```powershell
# After the four steps above: bootstrap Ansible + run playbook (SSH only)
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- postgresql
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/postgresql-ha.yml `
    -i inventory/postgresql/hosts.yml

# Verify
python -m dbabrain.sre.cli check-postgresql-ha
```

---

### Oracle RAC — Pre-Existing VMs

For pre-existing Oracle Linux nodes with shared ASM disks already attached. No `add-oracle-shared-disks` step needed. Set `oracle.grid_installer_path` and `oracle.db_installer_path` in `sre_config.json` before the installers are staged.

```powershell
# After the four steps above: bootstrap Ansible (SSH only)
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- oracle_rac

# OS prep (SSH only)
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-rac-os-prep.yml `
    -i inventory/oracle/rac/hosts.yml

# Stage Oracle installers: Windows → bastion SCP → RAC nodes SCP (no vmrun)
python -m dbabrain.sre.cli run-powershell 09-stage-oracle-installer -- -Group oracle_rac

# Install Grid Infrastructure (SSH only, 20–40 min)
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-rac-grid.yml `
    -i inventory/oracle/rac/hosts.yml

# Install Oracle Database (SSH only, 20–40 min)
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-rac-db.yml `
    -i inventory/oracle/rac/hosts.yml

# Verify
python -m dbabrain.sre.cli ssh 198.51.100.41 -- "sudo -u grid /u01/app/23c/grid/bin/crsctl stat res -t"
python -m dbabrain.sre.cli ssh 198.51.100.41 -- "sudo -u oracle /u01/app/product/db23c/bin/srvctl status database -d pridb"
```

---

### Oracle DataGuard — Pre-Existing VMs

For pre-existing Oracle Linux nodes. DB installer only — no Grid, no shared disks. The playbooks read each node's
`oracle_dg_role`, `oracle_db_sid` and `oracle_db_unique_name` from `hosts.yml`, which the bootstrap replaces with
names and addresses only: push the repository again (step 2 above) after the bootstrap.

```powershell
# After the four steps above: bootstrap Ansible (SSH only)
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- oracle_dg
# Step 2 above once more: hosts.yml with its roles and SIDs back on the bastion

# OS prep (SSH only)
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-dg-os-prep.yml `
    -i inventory/oracle/dataguard/hosts.yml

# Stage DB installer: Windows → bastion SCP → DG nodes SCP (no vmrun)
python -m dbabrain.sre.cli run-powershell 09-stage-oracle-installer -- -Group oracle_dg

# Install Oracle DB + create primary database (SSH only, 20–40 min)
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-dg-primary.yml `
    -i inventory/oracle/dataguard/hosts.yml

# Create standby + configure DG broker (SSH only, 20–40 min)
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-dg-standby.yml `
    -i inventory/oracle/dataguard/hosts.yml

# Verify
python -m dbabrain.sre.cli ssh 198.51.100.51 -- "sudo -u oracle ORACLE_SID=dgpri ORACLE_HOME=/u01/app/product/db23c /u01/app/product/db23c/bin/dgmgrl / 'show configuration'"
```

---

## Stop VMs

```powershell
# Stop a specific group (graceful soft stop → hard stop if timeout)
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group mysql
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group postgresql
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group sqlserver
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group oracle_rac
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group oracle_dg
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group shared
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group all

# Stop specific VMs by name
python -m dbabrain.sre.cli run-powershell stop-vms -- -VmName mssql-01,mssql-02

# Stop every VM that is running, of the lab or not (soft stop, hard stop after 120 s)
python -m dbabrain.sre.cli run-powershell stop-all-running-vms
```

`stop-vms` sends a soft (ACPI) shutdown first, waits up to 120 seconds, then force-stops any remaining VMs. Add `-SkipHardStop` to skip the force step.

---

## E2E Test Runner

`tests/sre_e2e_runner.py` runs the full provisioning → verify → teardown sequence for each cluster group. Each group is a self-contained test case executed by the Python runner — no manual step-by-step needed.

**Working directory:** the repository root.

### Usage

```powershell
# Run all groups
python tests/sre_e2e_runner.py

# Run specific groups: shared mysql postgresql sqlserver oracle_rac oracle_dg
python tests/sre_e2e_runner.py --groups shared mysql
python tests/sre_e2e_runner.py --groups oracle_rac oracle_dg

# Dry-run: print commands without executing
python tests/sre_e2e_runner.py --groups all --dry-run

# Skip teardown after test (keep VMs for debugging)
python tests/sre_e2e_runner.py --groups mysql --no-cleanup

# Another config
python tests/sre_e2e_runner.py --config data/my_config.json --groups mysql
```

### Config

The runner passes its config to every `sre` command (`--config`). The default is `sre_test_config.json` in `data/`,
which is yours to write - without it the runner ends *config not found*: a copy of `sre_config.json` with its own
`vmware.vm_root` and its own addresses in `sre.inventory`, so a test run cannot touch the real lab.

Templates directory junction (create once, from the test config's VM root to the lab's):
```powershell
cmd /c mklink /J C:\VMs_test\templates C:\VMs\templates
```

### Steps per test case

A group's cleanup is `stop-vms -Group <group>` then `delete-vms -Group <group>`, also after a failed step, and not
with `--no-cleanup`.

**shared** — provisions bastion-01 only; mon-01/log-01 skipped to conserve RAM. Runs first, whatever groups are
asked; if it fails no database group runs.

| Step | Command |
|---|---|
| clone-vms | `01-clone-vms -VmName bastion-01` |
| set-resources | `02-set-vm-resources -VmName bastion-01 -CpuCount 2 -MemoryGB 2` |
| start-vms | `03-start-vms -VmName bastion-01` |
| fix-identity | `04-fix-guest-identity -VmName bastion-01` |
| deploy-key | `08-deploy-host-ssh-key -VmName bastion-01` |

Its cleanup - the whole `shared` group, stopped and deleted - runs after all database groups.

---

**mysql**

| Step | Command |
|---|---|
| clone-vms | `01-clone-vms -Group mysql` |
| set-resources | `02-set-vm-resources -Group mysql -CpuCount 2 -MemoryGB 4` |
| start-vms | `03-start-vms -Group mysql` |
| fix-identity | `04-fix-guest-identity -Group mysql` |
| bootstrap-bastion | `07-bootstrap-bastion-ansible -TargetGroup mysql` |
| bootstrap-ansible | `run-bastion-script bootstrap-bastion-ansible -- mysql` |
| playbook:mysql-cluster | `run-bastion-playbook automation/ansible/playbooks/mysql-cluster.yml` |
| verify:check-mysql-cluster | `check-mysql-cluster` (non-critical) |

---

**sqlserver**

| Step | Command |
|---|---|
| clone-vms | `01-clone-vms -Group sqlserver` |
| set-resources | `02-set-vm-resources -Group sqlserver -CpuCount 4 -MemoryGB 8` |
| start-vms | `03-start-vms -Group sqlserver` |
| fix-identity | `04-fix-guest-identity -Group sqlserver` |
| bootstrap-bastion | `07-bootstrap-bastion-ansible -TargetGroup sqlserver` |
| bootstrap-ansible | `run-bastion-script bootstrap-bastion-ansible -- sqlserver` |
| playbook:sqlserver-ag | `run-bastion-playbook automation/ansible/playbooks/sqlserver-ag.yml -i inventory/sqlserver/hosts.yml` (90 min) |

---

**postgresql**

| Step | Command |
|---|---|
| clone-vms | `01-clone-vms -Group postgresql` |
| set-resources | `02-set-vm-resources -Group postgresql -CpuCount 2 -MemoryGB 4` |
| start-vms | `03-start-vms -Group postgresql` |
| fix-identity | `04-fix-guest-identity -Group postgresql` |
| bootstrap-bastion | `07-bootstrap-bastion-ansible -TargetGroup postgresql` |
| bootstrap-ansible | `run-bastion-script bootstrap-bastion-ansible -- postgresql` |
| playbook:postgresql-ha | `run-bastion-playbook automation/ansible/playbooks/postgresql-ha.yml -i inventory/postgresql/hosts.yml` |
| verify:check-postgresql-ha | `check-postgresql-ha` (non-critical) |

---

**oracle_rac** — two phases: the Oracle Linux VMs answer no VMware Tools, so their DHCP addresses are found
first. The shared ASM disks go on only after the identity is fixed.

| Phase | Step | Command |
|---|---|---|
| 1 | clone-vms | `01-clone-vms -Group oracle_rac -Template tpl-oraclelinux-r9u6` |
| 1 | set-resources | `02-set-vm-resources -Group oracle_rac -CpuCount 4 -MemoryGB 12` |
| 1 | start-vms | `03-start-vms -Group oracle_rac` (no shared disks yet) |
| — | IP discovery | the VMX files' MAC addresses matched to the ARP table after a ping sweep, up to 180 s → the map for fix-identity |
| 2 | fix-identity | `04-fix-guest-identity -Group oracle_rac -CurrentIpMapJson ... -DisableKdumpMultipath` (40 min) |
| 2 | stop-pre-disk | `stop-vms -Group oracle_rac` |
| 2 | add-shared-disks | `08-add-oracle-shared-disks` |
| 2 | start-vms-2 | `03-start-vms -Group oracle_rac` |
| 2 | deploy-key | `08-deploy-host-ssh-key -Group oracle_rac` |
| 2 | bootstrap-bastion | `07-bootstrap-bastion-ansible -TargetGroup oracle_rac` |
| 2 | bootstrap-ansible | `run-bastion-script bootstrap-bastion-ansible -- oracle_rac` |
| 2 | playbook:oracle-rac-os-prep | `run-bastion-playbook automation/ansible/playbooks/oracle-rac-os-prep.yml -i inventory/oracle/rac/hosts.yml` |
| 2 | stage-installer | `09-stage-oracle-installer -Group oracle_rac` (90 min) |
| 2 | playbook:oracle-rac-grid | `run-bastion-playbook oracle-rac-grid.yml` (90 min) |
| 2 | playbook:oracle-rac-db | `run-bastion-playbook oracle-rac-db.yml` (90 min) |
| cleanup | stop + delete | `stop-vms`, `delete-vms`, then the folder `oracle_rac_shared` under the VM root is removed |

The ping sweep reads `.100`–`.199` of the subnet written in the runner's `_discover_ips`: set it to the network
the Oracle VMs take their DHCP addresses from.

---

**oracle_dg** — the same two phases, no shared disks. DB installer only.

| Phase | Step | Command |
|---|---|---|
| 1 | clone-vms | `01-clone-vms -Group oracle_dg -Template tpl-oraclelinux-r9u6` |
| 1 | set-resources | `02-set-vm-resources -Group oracle_dg -CpuCount 4 -MemoryGB 16` |
| 1 | start-vms | `03-start-vms -Group oracle_dg` |
| — | IP discovery | as for `oracle_rac` |
| 2 | fix-identity | `04-fix-guest-identity -Group oracle_dg -CurrentIpMapJson ...` |
| 2 | deploy-key | `08-deploy-host-ssh-key -Group oracle_dg` |
| 2 | bootstrap-bastion | `07-bootstrap-bastion-ansible -TargetGroup oracle_dg` |
| 2 | bootstrap-ansible | `run-bastion-script bootstrap-bastion-ansible -- oracle_dg` |
| 2 | playbook:oracle-dg-os-prep | `run-bastion-playbook automation/ansible/playbooks/oracle-dg-os-prep.yml -i inventory/oracle/dataguard/hosts.yml` |
| 2 | stage-installer | `09-stage-oracle-installer -Group oracle_dg` (90 min) |
| 2 | playbook:oracle-dg-primary | `run-bastion-playbook oracle-dg-primary.yml` (90 min) |
| 2 | playbook:oracle-dg-standby | `run-bastion-playbook oracle-dg-standby.yml` (90 min) |
| cleanup | stop + delete | `stop-vms`, `delete-vms` |

### Timeouts

| Category | Value | Steps |
|---|---|---|
| Short | 5 min | clone, start, stop, delete |
| Medium | 30 min | set-resources, fix-identity, deploy-key, bootstrap, the MySQL, PostgreSQL and OS-prep playbooks |
| Long | 90 min | the SQL Server playbook, Oracle installer staging, Grid, DB, the Data Guard primary and standby |

Critical step failure aborts the group immediately and triggers cleanup. Non-critical steps (verify checks) report failure but do not abort.

### Output

```
================================================================
  E2E TEST SUMMARY
================================================================

  [PASS] SHARED           5 steps   12s
  [PASS] MYSQL            8 steps  1823s
  [FAIL] POSTGRESQL       6 steps   640s
    XX  playbook:postgresql-ha             600.0s  rc=1
```

Exit code `0` = all groups passed, `1` = at least one group failed.

---

## Template Bootstrap (One-Time)

Before the first clone. `00-bootstrap-template-remote-access` starts each template under `<vm_root>\templates\`
(`tpl-ubuntu-2404`, `tpl-oraclelinux-r9u6`, `tpl-win2025`) and works **inside it through VMware Tools**, which must
already answer there with the guest login of `sre.credentials`: it turns on SSH (on Windows OpenSSH, RDP and WinRM)
and sets the network - DHCP, or `-IpMode Static -IpAddress <ip>` for one template at a time.

```powershell
# Bootstrap all templates (ubuntu + oraclelinux + windows)
python -m dbabrain.sre.cli run-powershell 00-bootstrap-template-remote-access

# Or a specific template
python -m dbabrain.sre.cli run-powershell 00-bootstrap-template-remote-access -- -Template ubuntu
python -m dbabrain.sre.cli run-powershell 00-bootstrap-template-remote-access -- -Template oraclelinux
```

**It takes the Linux templates' snapshot itself**: each is shut down and the snapshot named by
`vmware.template_snapshot_name` - the one `01-clone-vms` clones from - is deleted and taken again. The Windows
template's snapshot is yours to take. The Windows guest login is `-WindowsGuestUser` / `-WindowsGuestPassword`:
state your template's own. (`06-snapshot-vms` snapshots the lab's VMs, not a template.)

---

## CLI Reference

### Read-Only

```powershell
python -m dbabrain.sre.cli list-workflows        # registered workflows
python -m dbabrain.sre.cli inventory-assets      # nodes from config (no SSH)
python -m dbabrain.sre.cli vmware-list           # available PowerShell wrapper scripts
```

### VMware / PowerShell

All `run-powershell` commands pass the full SRE config to the script via `-DbSrePayloadJsonBase64`. Arguments after `--` are forwarded as-is to the PowerShell script.

```powershell
python -m dbabrain.sre.cli run-powershell 00-bootstrap-template-remote-access
python -m dbabrain.sre.cli run-powershell 00-bootstrap-template-remote-access -- -Template ubuntu

python -m dbabrain.sre.cli run-powershell 01-clone-vms
python -m dbabrain.sre.cli run-powershell 01-clone-vms -- -Group mysql
python -m dbabrain.sre.cli run-powershell 01-clone-vms -- -VmName mysql-02

python -m dbabrain.sre.cli run-powershell 02-set-vm-resources -- -Group mysql -CpuCount 2 -MemoryGB 4
python -m dbabrain.sre.cli run-powershell 02-set-vm-resources -- -VmName mysql-01 -CpuCount 4 -MemoryGB 8

python -m dbabrain.sre.cli run-powershell 03-start-vms
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -Group shared
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -VmName bastion-01

python -m dbabrain.sre.cli run-powershell 04-fix-guest-identity
python -m dbabrain.sre.cli run-powershell 04-fix-guest-identity -- -Group mysql
python -m dbabrain.sre.cli run-powershell 04-fix-guest-identity -- -VmName mysql-01 -SkipReboot

python -m dbabrain.sre.cli run-powershell 05-get-vm-info

python -m dbabrain.sre.cli run-powershell 06-snapshot-vms

python -m dbabrain.sre.cli run-powershell 07-bootstrap-bastion-ansible -- -TargetGroup mysql
python -m dbabrain.sre.cli run-powershell 07-bootstrap-bastion-ansible -- -TargetGroup postgresql
python -m dbabrain.sre.cli run-powershell 07-bootstrap-bastion-ansible -- -TargetGroup sqlserver
python -m dbabrain.sre.cli run-powershell 07-bootstrap-bastion-ansible -- -TargetGroup oracle_rac
python -m dbabrain.sre.cli run-powershell 07-bootstrap-bastion-ansible -- -TargetGroup oracle_dg

# Deploy to shared VMs only (bastion-01, mon-01, ...) — NOT database nodes
python -m dbabrain.sre.cli run-powershell 08-deploy-host-ssh-key -- -Group shared
python -m dbabrain.sre.cli run-powershell 08-deploy-host-ssh-key -- -VmName bastion-01

# Oracle RAC shared ASM disks (VMs must be stopped)
python -m dbabrain.sre.cli run-powershell 08-add-oracle-shared-disks
python -m dbabrain.sre.cli run-powershell 08-add-oracle-shared-disks -- -OcrDiskGb 15 -DataDiskGb 80 -FraDiskGb 50
python -m dbabrain.sre.cli run-powershell 08-add-oracle-shared-disks -- -Force

# Oracle installer staging (Windows → bastion → nodes via SCP)
# RAC: requires oracle.grid_installer_path + oracle.db_installer_path
# DG:  requires oracle.db_installer_path only
python -m dbabrain.sre.cli run-powershell 09-stage-oracle-installer -- -Group oracle_rac
python -m dbabrain.sre.cli run-powershell 09-stage-oracle-installer -- -Group oracle_dg

# Stop VMs by group (soft → hard)
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group mysql
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group postgresql
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group sqlserver
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group oracle_rac
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group oracle_dg
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group shared
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group all
python -m dbabrain.sre.cli run-powershell stop-vms -- -VmName mssql-01,mssql-02

python -m dbabrain.sre.cli run-powershell list-running-vms
python -m dbabrain.sre.cli run-powershell stop-all-running-vms
```

Add `--dry-run` to any command to print the resolved PowerShell invocation without executing:

```powershell
python -m dbabrain.sre.cli run-powershell 01-clone-vms --dry-run
```

### Bastion SSH Commands

Requires: Step 5 (host key deployed) and Step 6 (repo synced on bastion).

```powershell
# Run Ansible playbook from bastion
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/mysql-cluster.yml `
    -i inventory/mysql/hosts.yml
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/postgresql-ha.yml `
    -i inventory/postgresql/hosts.yml
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/sqlserver-ag.yml `
    -i inventory/sqlserver/hosts.yml
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/observability.yml `
    -i inventory/monitoring/hosts.yml

# Run a bash script on bastion
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- mysql
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- postgresql
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- sqlserver
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- oracle_rac
python -m dbabrain.sre.cli run-bastion-script bootstrap-bastion-ansible -- oracle_dg
python -m dbabrain.sre.cli run-bastion-script recover-mysql-cluster-after-outage.sh

# Oracle RAC Ansible playbooks
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-rac-os-prep.yml `
    -i inventory/oracle/rac/hosts.yml
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-rac-grid.yml `
    -i inventory/oracle/rac/hosts.yml
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-rac-db.yml `
    -i inventory/oracle/rac/hosts.yml

# Oracle DataGuard Ansible playbooks
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-dg-os-prep.yml `
    -i inventory/oracle/dataguard/hosts.yml
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-dg-primary.yml `
    -i inventory/oracle/dataguard/hosts.yml
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/oracle-dg-standby.yml `
    -i inventory/oracle/dataguard/hosts.yml

# Ansible ad-hoc
python -m dbabrain.sre.cli run-bastion-ansible mysql -m ping
python -m dbabrain.sre.cli run-bastion-ansible mysql -m shell -a "systemctl is-active mysql"
python -m dbabrain.sre.cli run-bastion-ansible sqlserver -m ping
python -m dbabrain.sre.cli run-bastion-ansible sqlserver -m shell -a "systemctl is-active mssql-server"
```

### setup-sequence

```powershell
# Provision a full cluster end-to-end
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence mysql
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence postgresql
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence mssql
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence oracle-rac
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence oracle-dg

# Print each step's command without executing
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence mssql --dry-run

# Resume from step N (skip earlier steps)
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence oracle-rac --from-step 5

# Continue past step failures
python -m dbabrain.sre.cli --config data/sre_config.json setup-sequence oracle-dg --continue-on-error
```

### Health Checks

```powershell
# Shared VMs: hostname, IP, systemd state
python -m dbabrain.sre.cli check-shared-vms
python -m dbabrain.sre.cli check-shared-vms --vm-name bastion-01
python -m dbabrain.sre.cli check-shared-vms --vm-name bastion-01 mon-01

# MySQL: 1 PRIMARY + 2 SECONDARY via mysqlsh
python -m dbabrain.sre.cli check-mysql-cluster

# PostgreSQL: 1 primary + 2 streaming replicas via psql
python -m dbabrain.sre.cli check-postgresql-ha

# Dry-run: print the run-cmd request each check would send, passwords masked as ***
python -m dbabrain.sre.cli check-mysql-cluster --dry-run
python -m dbabrain.sre.cli check-shared-vms --dry-run
```

### Direct SSH

```powershell
python -m dbabrain.sre.cli ssh 198.51.100.3  -- uptime
python -m dbabrain.sre.cli ssh 198.51.100.11 -- systemctl status mysql
# a command that carries a secret: on stdin, sent as a script - never an argument here or on the bastion
'<command>' | python -m dbabrain.sre.cli ssh --stdin 198.51.100.11
```

### run-cmd-adhoc

Run one shell command on a host named by `server_id`, with the host's login resolved from `data/db_instances.json` (`cmd_access`).

`common.cli run-cmd` runs a shell command from its request alone and reads no configuration (rules R09); `sre ssh` connects through a bastion host that is not reachable from every node. `run-cmd-adhoc` is the host twin of `sql_tasks run-sql-adhoc`: it resolves the target host's OS credentials from configuration and invokes `run-cmd` over the transport, passing the credentials on stdin.

A shell command cannot be classified as read-only: what it does is what it says. Authorization is asked on every run via `common.cli authorize` (operation `run-cmd-adhoc`, level 50 on the emergency operations ladder), and the question names the command (and notes sudo if requested). A ladder that does not price `run-cmd-adhoc` prices it strictest - two answers - and the second is `"confirm_target": "<server_id>"` in the request (0.41.0). Once authorized, `run-cmd` is invoked with `confirm: true` and `assume_yes: true`. The command's output is the answer and is not copied into the runtime log.

#### Request Format

The request is written to a file and passed as `@req.json` (on Windows single-quoted inline JSON breaks; stdin can be passed as `-`):

```json
{
  "server_id": "LAB-192-0-2-10-HOST",
  "command": "systemctl restart mysql",
  "sudo": true,
  "format": "json",
  "timeout_seconds": 60,
  "confirm": "yes",
  "reason": "restarting lab container"
}
```

Fields:
- `server_id` (required, string): the target host instance in `db_instances.json`.
- `command` or `script` (exactly one, string): the shell command line or script text to run.
- `runtime` (optional, `host` | `docker` | `k8s`): where the command runs. **Omitted, an instance with a `container_name` runs it inside that container** (as root, with no `docker` binary) - `"runtime": "host"` runs it on the machine itself, e.g. to restart that container. The rehearsal's `runs` and the authorization question say which.
- `sudo` (optional, boolean): `true` to run through sudo, the password on stdin (run-cmd's own).
- `format` (optional, string): run-cmd output format (`json` default, `txt` or `raw`).
- `timeout_seconds` (optional, positive integer): maximum execution time.
- `confirm` (optional, string or boolean): `"yes"` provides the typed answer; `true` declares intent only (prompting at the terminal).
- `assume_yes` (optional, boolean): proceed unattended without terminal confirmation.
- `reason` (optional, string): operator reason recorded in the authorization gate.

Any unexpected field is refused before authorization or execution.

Flags:
- `--key` / `--key-base64`: secret passphrase to resolve the host login.
- `--data-dir`: override the `data/` directory.
- `--dry-run`: prints the request `run-cmd` would receive with the password masked; asks nothing, runs nothing.

#### Examples

```powershell
# Rehearsal: resolve credentials and inspect the run-cmd payload without executing
python -m dbabrain.sre.cli run-cmd-adhoc "@req.json" --dry-run

# Run it: the question names the command and where it runs; "confirm": "yes" in the
# request answers it when no terminal is attached
python -m dbabrain.sre.cli run-cmd-adhoc "@req.json" --key-base64 <base64 passphrase>
```

Prefer `@file` to `-` from PowerShell 5.1: its pipe prepends a byte-order mark to what it sends.

### run-filled

`sre run-filled <command> <request>` runs one `common.cli` command from a terminal with only a `target` /
`server_id` in its request: the login, connection, policy and emergency-operation rules are filled from this
node's inventory and secret store by `lib.data_sources.request_fill` - the same fill the MCP does: a terminal's
door for `host-restart`, `host-service`, `shrink-log` ... by server_id (R09: the command reads only its request).

Nothing is decided by the door: the request reaches the command as written plus the fill, and the command's own
gate (`confirm`, `reason`, `assume_yes`, the typed yes at a terminal) is the gate. `run-cmd` and `run-sql` are
refused and pointed at their own doors (`run-cmd-adhoc`, `sql_tasks run-sql-adhoc`), which ask what the bare
command does not; a command the node fills nothing for is refused with the list it runs.

```powershell
# which login and policy the server_id resolves to; runs nothing
python -m dbabrain.sre.cli run-filled host-restart "@restart.json" --dry-run --key-base64 <base64 passphrase>
# restart and prove the host back: {"target": "<server_id>", "confirm": true, "reason": "..."}
python -m dbabrain.sre.cli run-filled host-restart "@restart.json" --key-base64 <base64 passphrase>
```

### Lab Database Docker Instances

`create-db-docker` provisions a single or HA-lab database **container** (distinct from the VMware cluster flows above), writes its compose + `.env` under `/opt/db_ops/containers/<name>/`, brings it up with `docker compose`, waits for health, and registers the connection in `data/docker_db_connections.json`.

**Where the work runs (0.23.0).** `sre.cli create-db-docker` (and so `/spbot_create_db_docker`) no longer builds anything itself. It validates the spec, stores `--password-text` under its ref, resolves the database password and the SSH login (`--remote-password-ref`, `--remote-key`), and hands them to **`common.cli create-db-docker`** on stdin - which builds the instance and reads no configuration - then registers the record the answer describes. `move-db-docker` is split the same way: `sre` resolves both targets into logins and the engine from the registry, `common.cli move-db-docker` moves, `sre` repoints the entry. The work is `dbabrain/common/docker_db/` (templates, compose, health, provisioner, mover, the SSH host); what an instance *is* - `DockerDbSpec`, `ENGINE_META` - is `dbabrain/lib/docker_db_spec.py`, because both sides need it. The command line, the flags and the Telegram parameters did not change. Progress streams to stderr as it happens (an Oracle first start takes many minutes); stdout carries the summary. A dry run connects to nothing and never installs Docker - `--install-docker --dry-run` used to install it. Request and answer: `docs/13_common.md`.

It can run three ways:

1. **inside the worker container** from the master via the control app's `worker-run` — the original path, still fully supported and **unchanged**. Example:
   `python -m dbabrain.control.cli worker-run --key-base64 "<KEY>" -- python -m dbabrain.sre.cli create-db-docker --name ora_lab --engine oracle --version 23.26.2 --mode ha-lab`.
   Here docker runs on the worker host and the post-start step (Oracle Data Guard / SQL Server AG) executes **synchronously inside the container** using the local filesystem — the `--remote-host` machinery below is not involved. All four engines and their HA labs work this way. (See `docs/11_control_app.md`.)
2. **locally** on any Docker-equipped host (run the CLI directly, no `--remote-host`);
3. **directly against a remote Ubuntu host over SSH** with `--remote-host <ip> --remote-user <user>` — the CLI runs on the master (no intermediate hop, no worker involved): instance files are written over SFTP and every `docker`/`docker compose`/health command executes on that machine. The connection entry is registered in the **master's** `data/docker_db_connections.json` with the remote IP as host.

   **What you need for a one-command remote install** — nothing pre-seeded:
   - `--remote-host <ip> --remote-user <user>` and SSH auth, in one of three forms: **`--remote-key <path>`** (an SSH private key file — how key-auth VMs such as Oracle Cloud connect; no password), **`--remote-password '<pass>'`** (inline value), or **`--remote-password-ref <REF>`** (a ref in the encrypted secret store). A key-auth VM with passwordless sudo needs no password at all.
   - the DB password with `--password-text '<db-pass>'` (stored under `<NAME>_PASSWORD` in the master secret store, which needs `--key-base64 "<KEY>"`); or set an env var and pass `--password-ref`. The store is checked before the build, and the password is stored only **after** the build succeeds. A `{worker_host}` placeholder that nothing filled in is never recorded as the lab's host.
   - on the VM: **docker + the compose plugin installed**, and **both folders a lab writes** owned by the SSH user - the containers dir and the backup bind mount (one-time: `sudo mkdir -p /opt/db_ops/containers /opt/db_ops/backup && sudo chown <user>: /opt/db_ops/containers /opt/db_ops/backup`) — **or pass `--install-docker`** (`install_docker = yes` in `/spbot_create_db_docker`) to have the CLI do all of that over SSH for a bare Ubuntu VM (installs docker via `get.docker.com`, and falls back to the distro packages `docker.io` + `docker-compose-v2` whenever that script cannot be fetched or fails - a host behind a proxy often reaches its apt mirror and not Docker's site; until 0.26.0 the download was piped into `sh` without `pipefail`, so a failed download read as a finished install and the command then called Docker *installed but not usable* on a host that had none, which it now reports as *NOT installed*; adds the SSH user to the docker group, creates **both** folders and hands them to the SSH user; needs the SSH user to have sudo). `--install-docker` is idempotent: a host that already has Docker gets only the group and the folders. Until 2026-09-24 it prepared only the containers dir, and the backup mount - created later over SFTP, without sudo - failed with *Permission denied* for a user with full sudo rights; a failed preparation now says so instead of surfacing as that SFTP error. **The backup mount is handed over at its top only, never recursively**: the engines write their backups beneath it as their own users (SQL Server as uid 10001), and a `chown -R` there - which the first version of this fix ran on every lab created on the host - took every existing backup folder away from its engine, whose next LOG and FULL backups then failed *Access is denied*. The SQL Server backup job takes its own folder over when it has to (`docs/08_backup_restore_app.md`).

   **`--timezone` (0.40.0).** A single instance in a stated time zone (`--timezone Asia/Ho_Chi_Minh`):
   the container's `TZ`, so the database's own clock is off UTC - the lab a point in time from such a source
   is drilled on. Recorded with the connection; empty keeps the image's UTC.

   **Where a lab's two folders come from (0.29.0).** A lab lives in two folders on its host: the containers folder, where each instance's compose file sits, and the backup folder mounted into the container. They are the node's facts, stated in `data/sre_config.json` as `"sre": {"docker_db": {"containers_dir": "/opt/db_ops/containers", "backup_mount": "/opt/db_ops/backup"}}` (the shipped file's values). `create-db-docker`, `move-db-docker` and `control.cli worker-create-db-docker` take a flag, else this block, and nothing else: the code held both as constants until 0.29.0 and holds neither now, so a node that states none and gives no flag is refused by name. The folder matters most for a lab that already exists - a move and a forced re-create find it under the containers folder and its name, not by the `compose_path` its record carries. `upgrade-config` writes the two folders into a node that states none (`lib.lab_folders` reads the block for the apps; the command that builds a lab reads no configuration).

   **`--backup-mount`, and a lab that is backup-ready as built (0.23.0).** SQL Server mounts the node's backup folder (`sre.docker_db.backup_mount` in `sre_config.json` - `/opt/db_ops/backup` in the shipped file) unless the flag says otherwise, and is refused when neither says; PostgreSQL, Oracle (Free and XE) and MySQL mount the folder only when it is passed. With a mount a lab's backups go under **`<mount>/<lab name>`** - `create-db-docker` prints it as *Backup folder*; it is the backup entry's `backup_dir` and a restore's `source_backup_host_dir` - and the lab is ready to be backed up with no work by hand:
   - **PostgreSQL** (single, and the HA primary): the container makes that folder as root on start and hands it to postgres, and runs with `archive_mode=on`, `archive_command` into its `wal/` and `summarize_wal=on` (incrementals need WAL summaries). The command writes beside the segment's name, syncs and renames, and syncs the folder before it answers (2.11): a copy cut off half way is written again, and a segment is not answered for before the disk holds it.
   - **Oracle Free single**: `initdb/10-archivelog.sql` runs once, after the image creates the database, and turns ARCHIVELOG on - the image has no switch for it (read from its entrypoint, 23.26.3). The Data Guard lab runs ARCHIVELOG already.
   - **Oracle XE single**: the same first-start script, mounted into `/container-entrypoint-initdb.d`. XE 11 is a non-CDB, so the script has no pluggable step.
   - **HA labs**: the Oracle and PostgreSQL primaries mount the folder, and every SQL Server replica does (a backup may run on any).

   **A lab asked for in a chat sees its own folder alone** (`--stored-login-of-its-host`, `own_backup_folder` in the request): `<mount>/<lab name>` at the same path, and neither the mount nor the SQL Server HA lab's restore stage. Whoever asks for it holds its superuser and can read and write all that is mounted: the backups of the host's other labs, and what a restore stages there, decrypted. The name is theirs to choose, so one whose folder already holds something on the host, or is a folder of `restore_config.json`, is refused. A restore into such a lab stages below its own folder. A lab built at a shell has the whole mount, as before.

   A mount added to a lab that already exists changes only its compose file: PostgreSQL's settings and Oracle's ARCHIVELOG are made when the container (for Oracle, the database) is first created - rebuild with `--force` to have them.

   Long post-start steps (the Oracle Data Guard RMAN duplicate, ~3–4 min) run **detached on the remote host and are polled**, so a blip in the control SSH connection does not interrupt them — the one command runs to completion on its own.

   **Every generated lab pins its own network subnet.** The compose file carries

   ```yaml
   networks:
     default:
       ipam:
         config:
           - subnet: 172.30.<n>.0/24
   ```

   where `<n>` is derived from `--name` (`dbabrain/lib/docker_db_spec.py::lab_network_subnet`), or
   whatever `--network-subnet` says. It is never left to Docker, whose default pool spans
   `172.17.0.0/16`–`172.31.0.0/16` — private ranges that plenty of networks already route real
   databases on: the host route then sends a real instance inside that range into the new bridge instead of the LAN,
   and a healthy server fails to connect. Two lab names can hash to the same `/24`; that is a loud `docker compose up` error
   ("Pool overlaps…"), settled with `--network-subnet 172.30.42.0/24`. The host-side half of the
   guard is `dbabrain/sre/host_config/docker-daemon.json`, which also moves `docker0` off `172.17.0.0/16`.

   **`oracle` vs `oracle-xe` — two engines, not one with different tags.**
   `--engine oracle` is Oracle Database **Free** (`gvenzl/oracle-free`, 23ai/26ai);
   `--engine oracle-xe` is Oracle Database **Express Edition** (`gvenzl/oracle-xe`), which is
   the only way to get **11g R2** in a container — tag `11` is 11.2.0.2. They are separate
   entries because almost nothing about them matches:

   | | `oracle` | `oracle-xe` |
   | --- | --- | --- |
   | Image | `gvenzl/oracle-free` | `gvenzl/oracle-xe` |
   | Service to connect to | `FREEPDB1` (pluggable) | **`XE`** — non-CDB, there is no PDB |
   | `--mode ha-lab` | Data Guard 1+1 | **not supported** (Data Guard is an Enterprise feature; XE is the most cut-down edition) |
   | Limits | Free edition limits | 11 GB user data, 1 GB SGA+PGA, 1 CPU |

   Sharing one entry would put a service name that does not exist into every connection string
   the registry writes, and the failure would arrive at first login rather than at provisioning.
   On 18c/21c XE the pluggable database is `XEPDB1`, so `--version 21` is *not* interchangeable
   with `11` in a connect string — `11` is what this engine is documented for.

   **There is no 32-bit option.** Oracle never shipped a Linux x86 (32-bit) build of 11.2 XE (the
   32-bit Express Edition was 10.2), and the image manifest is `architecture: amd64`. A 32-bit
   11g R2 container would mean building an image from an Oracle installer you supply yourself;
   it is not something this command can grow.

   The registry records `engine: "oracle-xe"`, and `db_connect.normalize_db_type` maps it to
   `oracle` — the distinction matters when creating the container, never when connecting to it.

   **Password characters the engine cannot carry.** Oracle sets the password with
   `ALTER USER SYS IDENTIFIED BY "<pw>"` through SQL\*Plus, which expands `&name` as a
   **substitution variable** — a password containing `&` is silently replaced by whatever
   text follows in the image's own script, so the database comes up *healthy* with a password
   nobody knows and every later login fails `ORA-01017`. On an ha-lab that surfaces only at
   the Data Guard `connect target`, after the whole database has been copied. `"` breaks the
   same statement's quoting. Both are refused up front by `provisioner.validate_password()`
   (`ENGINE_META[...].forbidden_password_chars`), before the password reaches the `.env` file
   and before a container exists. Letters, digits and `_ - . # ! %` are safe.

   **How long the provisioner waits** — two separate budgets, both engine facts rather than
   caller decisions (`ENGINE_META` in `lib/docker_db_spec.py`):

   | | health (first start) | post-start step | + pull allowance | total |
   | --- | --- | --- | --- | --- |
   | postgres / mysql / mssql | 180 s | 900 s | 600 s | 1680 s |
   | oracle-xe | 600 s | 900 s | 600 s | 2100 s |
   | **oracle** | **1500 s** | **1500 s** | 600 s | **3600 s** |

   Oracle is the outlier because its first start on an empty volume *creates the database* —
   and an ha-lab creates two at once on one host. The 180 s that is plenty for "has postgres
   opened its port" timed both Data Guard nodes out before either finished initialising, so
   `setup_dataguard.sh` was never reached. The health wait is a **ceiling, not a delay**: the
   poll returns the moment every node reports healthy, so a generous value costs nothing on a
   healthy run. `--health-timeout <seconds>` still overrides it for a slower host, or to fail
   fast.

   **The totals are not free-floating.** The tightest caller is the Telegram
   `spbot_create_db_docker` command, whose poller **SIGKILLs** the process at its own
   `timeout_seconds` (60 min). Every engine's budget must finish inside that with room for
   the image pull, or the run is killed mid-step and the operator gets a blunt "timed out"
   instead of the provisioner's message naming the failed step and how to resume. The two
   numbers live in `dbabrain/lib/docker_db_spec.py` (`CALLER_BUDGET_SECONDS`) and in the command config; a test
   (`tests/common/test_docker_db_oracle_remote.py`) fails if they drift apart. Raising one means
   raising the other.

```powershell
# PostgreSQL single instance
python -m dbabrain.sre.cli create-db-docker `
    --name pg_lab_01 --engine postgres --version 16 --mode single `
    --host-port 5433 --password-ref POSTGRES_PASSWORD

# MySQL single instance
python -m dbabrain.sre.cli create-db-docker `
    --name mysql_lab_01 --engine mysql --version 8.4 --mode single `
    --host-port 3307 --password-ref MYSQL_ROOT_PASSWORD

# SQL Server single instance. --host-port and --password-ref may be omitted: the port defaults
# to the engine's own (1433) and the secret ref to <NAME>_PASSWORD.
python -m dbabrain.sre.cli create-db-docker `
    --name mssql_lab_01 --engine mssql --version 2022-latest --mode single

# PostgreSQL HA lab: 1 primary + N standbys via native streaming replication
# (official postgres image; standbys seeded with pg_basebackup); each node on its own port
python -m dbabrain.sre.cli create-db-docker `
    --name pg_ha_lab_01 --engine postgres --version 18 --mode ha-lab `
    --replicas 2 --host-port 5433 --password-ref POSTGRES_PASSWORD

# SQL Server Always On lab: 3 nodes, AG with CLUSTER_TYPE = NONE (see the note below).
# Also stores the password in the encrypted secret store under MSSQL_AG_LAB_PASSWORD.
python -m dbabrain.sre.cli create-db-docker `
    --name mssql_ag_lab --engine mssql --version 2022-latest --mode ha-lab `
    --replicas 2 --host-port 15433 --password-text '<StrongPassw0rd!>'

# Oracle Database Free 26ai single instance (gvenzl/oracle-free image; the tag is the major
# version — 26 = 26ai, 23 = 23ai; there is no '26ai' tag). For 11g R2 see `oracle-xe` below.
python -m dbabrain.sre.cli create-db-docker `
    --name ora_lab_01 --engine oracle --version 23.26.2 --mode single

# Oracle Data Guard lab: 1 primary + 1 physical standby (replicas fixed at 1)
python -m dbabrain.sre.cli create-db-docker `
    --name ora_dg_lab --engine oracle --version 23.26.2 --mode ha-lab --host-port 15210 `
    --password-text '<StrongPassw0rd!>' --key-base64 "<KEY>"

# Oracle 11g R2 — engine `oracle-xe`, NOT a tag of `oracle`. See the note below.
python -m dbabrain.sre.cli create-db-docker `
    --name ora11g_lab --engine oracle-xe --version 11 --mode single --host-port 1521 `
    --password-text '<StrongPassw0rd!>' --key-base64 "<KEY>"

# Provision DIRECTLY on a remote Ubuntu host from the master (no worker hop), nothing
# pre-seeded — just ip + SSH user + SSH password. docker runs on that machine.
# Oracle Data Guard (1 primary + 1 standby) on the VM in a single command:
python -m dbabrain.sre.cli create-db-docker `
    --name ora_dg_lab --engine oracle --version 23.26.2 --mode ha-lab --host-port 15210 `
    --remote-host 198.51.100.146 --remote-user dba_user --remote-password '<SSH-PASSWORD>' `
    --password-text '<DB-PASSWORD>' --key-base64 "<KEY>"

# ... or single instance, same idea:
python -m dbabrain.sre.cli create-db-docker `
    --name ora_lab_01 --engine oracle --version 23.26.2 --mode single `
    --remote-host 198.51.100.146 --remote-user dba_user --remote-password '<SSH-PASSWORD>' `
    --password-text '<DB-PASSWORD>' --key-base64 "<KEY>"

# Key-auth VM (e.g. Oracle Cloud), bare Ubuntu — install docker over SSH then deploy, one command:
python -m dbabrain.sre.cli create-db-docker `
    --name pg_cloud --engine postgres --version 18 --mode single --host-port 5433 `
    --remote-host 203.0.113.188 --remote-user ubuntu --remote-key C:\path\to\oracle-cloud.key `
    --install-docker --password-text '<DB-PASSWORD>' --key-base64 "<KEY>"

# Preview everything (compose, .env, connection entry, commands) — changes nothing
python -m dbabrain.sre.cli create-db-docker --name pg_lab_01 --engine postgres `
    --version 16 --mode single --host-port 5433 --password-ref POSTGRES_PASSWORD --dry-run

# Register a connection only (no container created)
python -m dbabrain.sre.cli register-db-connection `
    --name pg_lab_01 --engine postgres --host 198.51.100.129 --port 5433 `
    --database postgres --username postgres --password-ref POSTGRES_PASSWORD
```

Options for `create-db-docker`:

| Flag | Description |
|---|---|
| `--name` | Instance name — letters, numbers, `_`, `-` only. |
| `--engine` | `postgres` \| `mysql` \| `mssql` \| `oracle` \| `oracle-xe`. |
| `--version` | Image tag, checked against the registry **before** anything is created. postgres: `18`/`17`/`16`. mysql: `8.4`/`8.0`. mssql: `2022-latest`, `2025-latest`, or a full tag such as `2025-CU6-ubuntu-24.04` — **there is no bare-year tag: `2025` does not exist** ([tag list](https://mcr.microsoft.com/v2/mssql/server/tags/list)). oracle: `23.26.3` (the newest 26ai, 2026-09) or `latest` - **Oracle AI Database 26ai kept the 23.26.x version numbers: there is no `26` / `26-slim` tag** (Docker Hub answers 404) - or `23`/`23-slim` (23ai); gvenzl/oracle-free tags, **no `ai` suffix**. The check says *Image not found* only when the registry says the tag is not there; a registry that does not answer (rate limit, timeout, DNS) is reported as that, with docker's own message - not as a wrong `--version`. The check covers **every image the compose file pulls**, not only the engine's own. It used to ask only about the single-mode image, so a MySQL ha-lab passed the check and then failed on a `bitnami/mysql` that no longer exists. An image of the template's own that is gone is named as such. |
| `--mode` | `single` \| `ha-lab`. **`ha-lab` is each engine's own replication, not one product** — see below. `oracle` ha-lab is Data Guard, fixed at 1 primary + 1 standby. |
| `--replicas` | Standby count for `ha-lab` (default 2); rejected with `--mode single`. |
| `--host-port` | Host port for the (primary) instance; HA standbys take the next ports. Default: the engine's own port (postgres 5432, mysql 3306, mssql 1433). |
| `--password-ref` | The secret ref holding the password (`--password-env` is the old spelling, still taken); an environment variable of the same name wins when set. **Never hardcoded**; it lands only in the instance `.env`. Default: `<NAME>_PASSWORD`, so each instance has its own ref. |
| `--password-text` | The password value. Stored under `--password-ref` in the encrypted secret store, then used to provision. Visible in the process list while it runs. |
| `--password-text-env` | Name of an env var holding the password instead — how the Telegram command passes it, so nothing sensitive reaches argv. |
| `--worker-host` | DB host/IP recorded in the connection entry and connection hint. |
| `--containers-dir` | Base dir for instance folders. Without the flag: what the node states in `sre_config.json` (`sre.docker_db.containers_dir` - `/opt/db_ops/containers` in the shipped file). **The code holds no folder** (0.29.0): a node that states none must give the flag, or the command is refused by name. **A backup bind mount must not live under this default** — it is inside the `control deploy` tree; see [Backups and the container must be kept separate](#backups-and-the-container-must-be-kept-separate). |
| `--no-register` | Create the instance but skip the connection registration. |
| `--force` | Clean-recreate an existing instance: `docker compose down -v` (removes its containers **and data volumes**) before rebuilding. Required to change an instance's engine version. |
| `--dry-run` | Print generated compose/`.env`/connection/commands without changing anything. |
| `--key` / `--key-base64` | Passphrase to resolve the password from the secret store when the env var is unset. |
| `--remote-host` / `--remote-user` / `--remote-port` | Provision on that Ubuntu host over SSH instead of locally (CLI on the master, docker on the remote machine). |
| `--remote-password-ref` / `--remote-password` | SSH password: a secret-store ref decrypted with `--key`/`--key-base64` (preferred), or the literal value. |
| `--remote-password-env` | The environment variable that holds the SSH password - how the bot hands over one typed in a chat, so that it is on no command line. An empty one, one given beside `--remote-password` or `--remote-password-ref`, or one of the node's own keys is refused by name. |
| `--stored-login-of-its-host` | With `--remote-password-ref`: the stored password is sent only to the host whose inventory record names it as its login, at the address the inventory reaches it by, and a stored key (`--remote-key`) is refused. The lab sees its own backup folder alone, and `--force` builds again only a lab this node has a record of on that host. The shipped `/spbot_create_db_docker` runs with it: whoever may run that command names the host, the lab and the ref. |
| `--remote-key` | SSH private key for a key-auth host, instead of a password; a bare file name is looked up in `data/ssh_keys/`. |
| `--install-docker` | With `--remote-host`: install docker + compose over SSH if missing and prepare the two folders (above). |
| `--overwrite-secret` | Allow `--password-text-env` to replace an existing value for that ref. |
| `--backup-mount` | Host folder bind-mounted at the same path (above); empty or `-` creates none. |
| `--network-subnet` | CIDR for the instance's compose network; default a `/24` derived from `--name` (above). |
| `--timezone` | Single instance: the container's `TZ` (above). |
| `--data-host-dir` / `--run-as` | (0.37.0) Keep the data in a host folder instead of a named volume (PostgreSQL single only), and the `uid:gid` the container runs as, for a folder only one uid can own. |
| `--health-timeout` | Seconds to wait for every node to become healthy; default the engine's own ceiling (above). |
| `--data-dir` / `--registry` | Override the data dir / the connection registry file. |

The password is resolved from an environment variable named like the `--password-ref` first, then the encrypted secret store (ref == the env-var name) if a key is available. `--password-text` / `--password-text-env` write it into that store first, so the ref exists on the next run too. Validation rules: safe `--name`; `--engine`/`--mode` whitelists; `--replicas` only with `ha-lab`; host port(s) must be free; the instance folder must not exist unless `--force`.

**What `ha-lab` actually builds** — it is *not* one HA product, it is each engine's own replication:

| Engine | `ha-lab` = | Failover |
|---|---|---|
| `postgres` | Physical **streaming replication**: 1 primary + N standbys, seeded with `pg_basebackup`, replication role provisioned by an initdb hook. | Manual (promote a standby). |
| `mysql` | **Asynchronous** primary/replica (`bitnamilegacy/mysql`, `MYSQL_REPLICATION_MODE`). `bitnami/mysql` has left Docker Hub; the single lab runs the official `mysql` image. | Manual. |
| `mssql` | An **Always On availability group** with `CLUSTER_TYPE = NONE`: `MSSQL_ENABLE_HADR=1` on each node, one shared certificate, mirroring endpoints on 5022, `SEEDING_MODE = AUTOMATIC`, and a database (`<name>_db`) added to the group. Built by `setup/setup_ag.sh`, which the provisioner runs once the nodes are healthy — compose cannot express it and the image has no init hook. | **Manual, and there is no listener.** A container lab has no WSFC or Pacemaker, so this is a read-scale AG: `ALTER AVAILABILITY GROUP [ag_<name>] FAILOVER` on the target replica while the primary is alive, `FORCE_FAILOVER_ALLOW_DATA_LOSS` once it is gone. Clients connect to a replica by port. Enough to exercise replication, seeding, AG DMVs and monitoring — **not** automatic HA. |
| `oracle` | **Data Guard, exactly 1 primary + 1 physical standby** (`--replicas` fixed at 1). Both nodes first start as normal databases; `setup/setup_dataguard.sh` (run by the provisioner once both are healthy) enables ARCHIVELOG/FORCE LOGGING + standby redo logs on the primary, copies the SYS password file, rebuilds the standby as a physical standby via `RMAN DUPLICATE ... FOR STANDBY FROM ACTIVE DATABASE` (aux pfile generated from the standby's own spfile — a minimal pfile dies with ORA-00443; aux reached via a static listener SID entry + `DGSB_AUX` alias present on **both** nodes) and starts managed recovery (MRP). **Redo transport: Oracle Free blocks every live mode with ORA-00439 (ASYNC, SYNC and FAL gap fetch — verified on 23.26.2), so redo moves Standard-Edition style**: the `<name>-shipper` sidecar (docker:cli + socket) forces a log switch and copies+registers each new archived log every 2 minutes; MRP applies them. RPO ≈ that interval. The standby stays **MOUNTED**. Once converted it starts through its own `dg/standby_entrypoint.sh` - listener up, `STARTUP MOUNT`, never opened, `SHUTDOWN IMMEDIATE` on stop - so a container restart or a host reboot brings it back a mounted standby the shipper keeps applying to; `dg/standby_healthcheck.sh` reports a mounted physical standby as *healthy*. Until 2026-09-24 it ran under the image's own start, which opens every database as a primary: after one host reboot the standby crash-looped (*DATABASE STARTUP FAILED!*, `restart: unless-stopped`) and the shipper refused every cycle (ORA-01034); its healthcheck also read *unhealthy* for as long as the lab lived. The shipper reads the standby's `resetlogs_id` and `log_archive_format` at the start of **every** cycle: until 2026-09-24 it read them once, when the sidecar started - before the setup had converted the standby - and skipped every cycle after (*no valid RLID/FMT*); only the setup's own one-off cycle had ever shipped a log. | **Failover only** (no live transport → no clean switchover): on the standby `RECOVER MANAGED STANDBY DATABASE CANCEL;` then `ALTER DATABASE ACTIVATE STANDBY DATABASE;` — data current to the last shipped log. |

SQL Server needs ~2 GB of RAM per node: a 3-node AG wants ~6 GB free on the worker before it will start.

**Data storage.** Each instance's data lives in Docker **named volumes** (`<name>[-<node>]_data`), not host bind mounts, unless a PostgreSQL single instance is given `--data-host-dir` — a bind mount inherits the host uid and breaks the DB image's own user. The compose file + `.env` live on the worker under `/opt/db_ops/containers/<name>/`. To run **two separate clusters**, give each a distinct `--name` and non-overlapping ports; reusing a name with `--force` **overwrites** (and wipes) the existing instance rather than creating a second one.

> HA-lab mode is only an HA *simulation* — all containers run on one worker, so a worker failure stops the whole cluster. The generated compose and the command summary both print this warning.

---

## move-db-docker — Move a lab instance to another host, with its data

`create-db-docker` builds an instance from a template. `move-db-docker` relocates one that
already exists — its image, its compose file and `.env`, the contents of its named volumes, and
(with `--commit-container`) the container's own filesystem — onto a second host, starts it there,
waits for health, and repoints the connection entry.

Re-provisioning is not moving. By the time anyone wants to move a lab database it is not
disposable: `ora11g_lab` carries a restored 11g R2 estate, and provisioning it again on the new
host produces an **empty database with the same name**.

```powershell
# What would move, without touching anything
python -m dbabrain.sre.cli move-db-docker --name ora11g_lab `
    --from-target ACME-192-0-2-249-HOST `
    --to-target   ACME-192-0-2-11-LABSQL-1433 `
    --dry-run --key-base64 "<KEY>"

# The move itself: container filesystem included, source stopped once the destination is healthy
python -m dbabrain.sre.cli move-db-docker --name ora11g_lab `
    --from-target ACME-192-0-2-249-HOST `
    --to-target   ACME-192-0-2-11-LABSQL-1433 `
    --commit-container --stop-source --key-base64 "<KEY>"
```

Both hosts are named as dbabrain **targets** — a `server_id` or ip from `db_instances.json` — not
as host/user/password: a machine that already runs dbabrain containers is already in the inventory
with a credential the secret store resolves, and retyping it is how two spellings of one host end
up in two runbooks. `sre` resolves each into an SSH login - the same three steps
`common.host_ops.resolve_host` takes, out of the same files - and the engine from
`data/docker_db_connections.json` (or `--engine`); `common.cli move-db-docker` is handed those
values and reads nothing.

### A named volume is not proof of where the data is

`gvenzl/oracle-xe:11` mounts `/opt/oracle/oradata` and keeps XE 11.2's datafiles at
`/u01/app/oracle/oradata`. Those are not the same place: `ora11g_lab`'s declared volume was
**empty** and its 15.2 GB database lived in the container's writable layer. A move that ships the
image and the volumes therefore shipped nothing — the destination started the stock image, came
up **healthy**, and answered as an empty database with the right name, the right port and the
right password. Nothing about the result said it was wrong.

So the mover checks instead of trusting: if every declared volume is empty while the container
has written more than 256 MB into its own filesystem, the move is **refused** and names
`--commit-container`, which `docker commit`s the stopped container into an image so the data
travels as an image layer. The moved instance then gets a `docker-compose.override.yml` pinning
that image — an override rather than an edit, so the compose file that travelled stays the one
the operator wrote, and `docker compose up` in that directory still does the right thing.

> **Do not delete `docker-compose.override.yml`** on a committed move. Without it compose starts
> the stock image again — the empty-but-healthy database described above.

### What it does, in order

1. **Reads the source from Docker, not from the compose file** — containers, images, volumes,
   published ports, pinned subnet, compose service names, writable-layer size. Asked by compose
   **project**, which is the directory name lower-cased: asking by the name as typed found nothing
   for a lab named in capitals until 0.23.0. The file describes
   intent; the daemon describes what is running. Ports come from `HostConfig.PortBindings`, which
   survives the container being stopped (`NetworkSettings.Ports` does not, and the container is
   stopped when the answer is needed).
2. **Every guard, before a byte is packed** — docker + compose usable on the destination, the
   data-travels check above, the instance dir free (or `--force`), the published ports free, and
   the pinned subnet not overlapping one the destination's Docker already routes. Each of these
   otherwise fails *after* the transfer, and a lab bundle is gigabytes.
3. **Exports into one staging directory on the source** (`/tmp/dbabrain_move.<random>`, made for this move on each
   host, open to the SSH login alone, and removed from both whether the move ends well or not): the image(s)
   as `docker save | gzip -1`, the instance directory, and each volume as a tar. The containers
   are stopped for that with `docker stop -t 180` — Docker's default of 10 s SIGKILLs Oracle
   mid-checkpoint, and a datafile copied in that state restores to a database that opens and is
   wrong — and started again immediately, even if the packing failed.
4. **Relays each artifact host-to-host** through the two SSH sessions the move already holds
   (`common/ssh_relay.py`, the stream `relay-file` uses too): through the master without touching
   its disk, one sha256 across the whole trip. It used to launch `common.cli relay-file`, which
   resolved both hosts again out of `db_instances.json` - a CLI launched from `common`, reading
   config. `bytes_transferred` is real now; it read a key the relay never answered and was 0.
5. **Imports on the destination**, each archive's sha256 compared with the transfer's again just before it is unpacked, in an
   order that matters: `docker load`, extract the instance
   dir, `docker compose create` — *this* is what creates the named volumes **with compose's own
   labels**; creating them with `docker volume create` leaves them unlabelled and compose then
   refuses the stack with "volume already exists but was not created by Docker Compose", after
   the data is already inside — restore the volumes, `docker compose up -d`, wait for health.
6. **Only then**, with `--stop-source`, stops the source containers; and `sre`, once the answer
   is back, repoints `data/docker_db_connections.json` (host, worker_host, compose_path — nothing
   else). Stopped, never removed:
   they and their volumes are the only other copy until a person has looked at the new host. The
   summary prints the `docker start` that undoes it.

### Root comes from Docker, not from sudo

The instance directory is root-owned (`.env` is 0600 — it holds the database password) and a
volume's contents belong to the engine's uid (54321 for the Oracle images), so the SSH user can
read neither. Rather than require sudo on both hosts, every privileged read and write runs in a
throwaway `docker run --rm --user 0 --entrypoint /bin/sh` container using **the instance's own
image** — already present on the source, just loaded on the destination, so nothing is pulled.
No new privilege is granted either: the SSH user is in the `docker` group, which is what lets it
manage the instance at all.

On the destination the extracted instance directory is then **chowned to the SSH user**. That is
not tidiness: compose reads `.env` before every verb, and root-owned 0600 makes every compose
command fail with `open …/.env: permission denied` — including the `compose create` two steps
later. It is the same ownership `create-db-docker --remote-host` produces, so a moved instance
ends up indistinguishable from a provisioned one.

Options for `move-db-docker`:

| Flag | Description |
|---|---|
| `--name` | Instance name — the directory under the containers dir, which is also the compose project name. The destination must use the same name: volumes are `<project>_<volume>`, so a different one restores the data into volumes nothing mounts. |
| `--from-target` / `--to-target` | Source and destination hosts, as `server_id` or ip from `db_instances.json`. |
| `--containers-dir` / `--to-containers-dir` | Instance folders on the source / destination. Without the flag the source's is what the node states (`sre.docker_db.containers_dir`), and the destination's is the same as the source's; there is no folder in the code to fall back to. |
| `--stage-dir` | The folder the bundle's private one is made in, on both hosts (default `/tmp`). Another one must be the SSH login's own with mode 700, or the move is refused. The private one is removed afterwards, also after a failure, unless `--keep-stage`. |
| `--commit-container` | Move the container's filesystem too, via `docker commit`. Required whenever the engine writes outside its declared volumes; the mover refuses and names this flag rather than shipping an empty database. |
| `--no-volumes` | Image and compose files only — the destination initialises an **empty** database. Say it deliberately. |
| `--stop-source` | A move rather than a clone: stop the source containers once the destination is healthy. Files and volumes are kept. |
| `--force` | Replace an instance of the same name on the destination: `docker compose down -v` (**destroys its volumes**) and removes the directory first. The teardown runs *before* the port check, so a retry of the same move is not refused on the ports of the stack it is about to remove. |
| `--engine` | Engine, for the health probe. Default: whatever `data/docker_db_connections.json` records for the instance. |
| `--health-timeout` | Seconds to wait for the moved stack. Default: the engine's own ceiling. |
| `--no-register` | Leave the connection entry pointing at the old host. |
| `--dry-run` | Read the source and print the plan (including the writable-layer size and whether it travels). Touches nothing. |
| `--key` / `--key-base64` | Passphrase that decrypts both hosts' SSH credentials. |

If the destination never becomes healthy the command fails with the containers' own last log
lines and **the source is left exactly as it was** — running, and never stopped. Fix the
destination and re-run with `--force`.

---

## Configuration

**File:** `data/sre_config.json`

Override: `--config <path>` or `DBABRAIN_SRE_CONFIG` env var.

### `sre.vmware`

| Key | Purpose |
|---|---|
| `vmrun_path` | Absolute path to `vmrun.exe` |
| `vm_root` | Root directory where VM folders are created |
| `template_name` | Default template VM folder name (e.g. `tpl-ubuntu-2404`). Used for shared/mysql/postgresql/sqlserver groups. |
| `template_snapshot_name` | Snapshot to clone from (e.g. `base-os`) |
| `net_interface` | Guest network interface (e.g. `ens33`) |
| `cidr` | Subnet prefix length (e.g. `24`) |
| `gateway` | Default gateway IP |
| `dns_servers` | Array of DNS IPs |

### `sre.automation`

| Key | Purpose |
|---|---|
| `powershell_dir` | Folder of the scripts `run-powershell` runs. Empty as `init` writes it, and `run-powershell` refuses until it is stated |
| `bash_dir` | Folder of the scripts `run-bastion-script` runs. The same |

A relative path starts at the folder the config file is in. The scripts ship inside the package, under
`dbabrain/sre/automation/`: from `data/` of a source checkout that is `../dbabrain/sre/automation/powershell` and
`../dbabrain/sre/automation/bash`, as `data/sre_config.example.json` has them; beside an installed package, state
the absolute path.

### `sre.credentials`

| Key | Purpose |
|---|---|
| `guest_user` | SSH user on all lab VMs (also used for `vmrun -gu`), and who is given sudo without a password there. No default: a Linux login's form, else the scripts refuse to start |
| `guest_password` | Guest password (used by `vmrun -gp` and `sudo`). A script that holds it goes to the guest on standard input, or as a file in a folder of that login alone: never in a command, which the guest's process list shows |
| `ssh_identity_file` | Path to Windows host private key (e.g. `~/.ssh/id_ed25519`) |

### `sre.inventory`

```json
"inventory": {
  "groups": {
    "shared": [
      {"name": "bastion-01", "ip": "198.51.100.3", "role": "bastion"}
    ],
    "mysql": [
      {"name": "mysql-01", "ip": "198.51.100.11", "role": "mysql"},
      {"name": "mysql-02", "ip": "198.51.100.12", "role": "mysql"},
      {"name": "mysql-03", "ip": "198.51.100.13", "role": "mysql"}
    ]
  }
}
```

The bastion host is the first node in `shared` with `name == "bastion-01"` or `role == "bastion"`.

### `sre.oracle`

| Key | Purpose |
|---|---|
| `rac_template_name` | VM template for oracle_rac clones (e.g. `tpl-oraclelinux-r9u6`). Injected automatically into the `01-clone-vms` step of `setup-sequence oracle-rac`. |
| `dg_template_name` | VM template for oracle_dg clones (e.g. `tpl-oraclelinux-r9u6`). Injected automatically into the `01-clone-vms` step of `setup-sequence oracle-dg`. |
| `grid_installer_path` | Absolute Windows path to the Grid Infrastructure ZIP (oracle_rac only). |
| `db_installer_path` | Absolute Windows path to the Oracle DB Home ZIP. |
| `install_stage` | Target directory on RAC/DG nodes for staged installers (default `/u01/app/stage`). |

Oracle and DataGuard sequences clone from `rac_template_name`/`dg_template_name` rather than the shared `vmware.template_name`. If either key is absent or empty, the shared template is used as fallback.

### `sre.database_defaults.mysql`

```json
"mysql": {
  "cluster_name": "mysql-lab",
  "cluster_admin_user": "clusteradmin",
  "cluster_admin_password": "...",
  "classic_port": 3306
}
```

### `sre.database_defaults.postgresql`

```json
"postgresql": {
  "cluster_name": "postgresql-lab",
  "version": 16,
  "port": 5432,
  "superuser": "postgres",
  "superuser_password": "...",
  "replication_user": "replicator",
  "replication_password": "..."
}
```

Runtime deployment details are currently controlled by `automation/ansible/group_vars/postgresql.yml`. Keep `sre_config.json` and the Ansible group vars aligned if the PostgreSQL major version, port, users, or passwords change.

### `sre.database_defaults.sqlserver`

```json
"sqlserver": {
  "port": 1433,
  "instance_name": "MSSQLSERVER",
  "sa_user": "sa",
  "sa_password": "...",
  "ha_mode": "always_on_ag",
  "ag_name": "AG_SQL2025_LAB",
  "ag_listener_port": 1433
}
```

Runtime deployment details are currently controlled by `automation/ansible/group_vars/sqlserver.yml`. The active Ansible defaults are SQL Server `2025`, Developer edition, endpoint port `5022`, and AG name `AG_SQL2025_LAB`.

---

## Backups and the container must be kept separate

Every lab instance this app provisions is a **Docker container**, so its backups belong on a host
path that has nothing to do with the container. Three separations, none optional:

1. **Not inside the container** — `--force` runs `docker compose down -v` by design, so a backup
   on the container's own filesystem is destroyed by the normal recreate path.
2. **Not under the engine's data volume** — the postgres image declares
   `VOLUME /var/lib/postgresql`, so a backup mounted at `/var/lib/postgresql/backup` lives inside
   the data volume. If that bind mount ever goes missing the path still works, and backups land in
   the database's own volume to be deleted with it.
3. **Not under `/opt/db_ops`** — the instance folders are under `/opt/db_ops/containers` (the shipped `sre.docker_db.containers_dir`), inside
   the tree `control deploy` manages. The deploy re-owns that tree to the SSH user, which takes
   write access away from the database user inside the container (PostgreSQL is uid 999, the
   deploy user is uid 1000).

Broken, rule 3 leaves the database healthy and serving while `archive_command` fails on every segment, and only
`failed_count` in `pg_stat_archiver` says so. `control deploy` skips `containers/`.

When provisioning a new instance, give its backup its own host path and pass `--containers-dir`
if the instance directory itself should live outside the deploy root too.

Full rationale, the current layout table, the audit one-liner, and the relocation procedure:
[`docs/08_backup_restore_app.md`](./08_backup_restore_app.md#dockerized-engines-backups-and-the-container-must-be-kept-separate).

## Architecture

```
dbabrain.sre.cli
  │
  ├── run-powershell <script>
  │     powershell -File <ps1> -DbSrePayloadJsonBase64 <config> [args]
  │     → VMware Workstation via vmrun.exe (no SSH required)
  │     → Output streamed line-by-line to terminal
  │
  ├── run-bastion-playbook / run-bastion-script / run-bastion-ansible
  │     SSH Windows → bastion-01 → ansible-playbook / bash / ansible
  │
  ├── check-shared-vms
  │     SSH Windows → shared node IP (bastion, mon, log)
  │
  ├── check-mysql-cluster / check-postgresql-ha
  │     SSH Windows → bastion-01 → nested ssh → primary node → mysqlsh / psql
  │     Windows host never connects directly to MySQL/PostgreSQL nodes
  │
  └── ssh <host>
        SSH Windows → bastion-01 → nested ssh → target host
```

### SSH Access Model

```
Windows host ──(key)──► bastion-01 ──(bastion key)──► mysql-01/02/03
                                   ├──(bastion key)──► pg-01/02/03
                                   ├──(bastion key)──► mssql-01/02/03
                                   ├──(bastion key)──► rac01/rac02
                                   └──(bastion key)──► orapri/orastb
```

- **Windows host key** is deployed only to bastion-01 (`08-deploy-host-ssh-key -Group shared`).
- **bastion key** is deployed to all database nodes (`07-bootstrap-bastion-ansible -TargetGroup <group>`).
- For any SSH target that is not bastion, the Python CLI routes via bastion as a hop — bastion runs the inner `ssh` to the final node using its own key.
- Database nodes (MySQL, PostgreSQL, SQL Server, Oracle RAC) never need the Windows host key.
- For Oracle RAC installer staging, files are transferred Windows → bastion via SCP, then bastion → RAC nodes via SCP (not vmrun). This is because Oracle Linux VMs are treated as pre-existing infrastructure.

### Why VMware Tools for Steps 1–6

`vmrun runScriptInGuest` (VMware Tools daemon) is used instead of SSH for early provisioning because:
- VMs have no static IP yet after clone.
- No host key has been deployed yet.

Once Step 5 is complete (host key on bastion), all SSH-based commands work.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Permission denied (publickey,password)` connecting to bastion | Host SSH key not on bastion-01 | Run Step 5: `08-deploy-host-ssh-key -Group shared` |
| `Permission denied` on MySQL/PostgreSQL node | bastion key not deployed to that node | Run Step 6: `07-bootstrap-bastion-ansible -TargetGroup mysql` |
| `VMware Tools did not respond` | open-vm-tools not installed or VM still booting | Open VM console: `sudo apt install -y open-vm-tools` |
| `Script not found` | Wrong `bash_dir` or `powershell_dir` in config | Verify `sre.automation` paths in `sre_config.json` |
| `fix-guest-identity` fails | Wrong password or missing sudo access | Check guest log printed after the command |
| MySQL cluster check: `cluster is not healthy` | Cluster not yet deployed or a node is down | Run Step 7 first; then `check-mysql-cluster` |
| `Missing sudo password` on Ansible tasks | NOPASSWD sudo not configured on database nodes | Re-run `run-bastion-script bootstrap-bastion-ansible -- <group>` |
| SQL Server: `mssql-server` start-limit-hit | `mssql-conf setup` and systemd restart collided | `ssh` into the node and run `sudo systemctl reset-failed mssql-server && sudo systemctl start mssql-server`; the playbook adds `reset-failed` automatically on next run |
| SQL Server: `Login failed for user 'SA'` | Missing `-C` flag (sqlcmd18 requires cert trust) | Already fixed in `group_vars/sqlserver.yml` (`mssql_sqlcmd_path: "/opt/mssql-tools18/bin/sqlcmd -C"`) |
| `tar: Cannot connect to C: resolve failed` | Git Bash's `tar` in PATH, not Windows System32 tar | Already fixed in `07-bootstrap-bastion-ansible.ps1` (uses `$env:SystemRoot\System32\tar.exe`) |
| `bastion-01 not found in inventory` | Missing entry in `sre.inventory.groups.shared` | Add `{"name": "bastion-01", "role": "bastion", "ip": "..."}` |
| `[dbabrain.config] source=shared_fallback` | `data/sre_config.json` not found | Create it or set `DBABRAIN_SRE_CONFIG` |
| `stage-oracle-installer`: `Grid installer not found` | Path in `oracle.grid_installer_path` is wrong or null | Set the full path in `sre_config.json` (e.g. `D:/softwares/LINUX.X64_2326100_grid_home.zip`) |
| `stage-oracle-installer`: `SCP of Grid installer to bastion failed` | bastion SSH key not deployed or bastion not reachable | Run Step 5 (host SSH key) and Step 7 (bootstrap-bastion) first |
| `stage-oracle-installer`: `chown: invalid group: grid:oinstall` | Oracle users not yet created on RAC nodes | Run `oracle-rac-os-prep.yml` first, then re-run `stage-oracle-installer` |
| `add-oracle-shared-disks`: `VM must be powered off` | RAC VMs still running | Run `stop-vms -Group oracle_rac` first |
| `add-oracle-shared-disks`: `vmware-vdiskmanager.exe not found` | VMware Workstation not installed at default path | Check `sre.vmware.vmrun_path` — vdiskmanager is in the same directory as vmrun |
| Grid install fails: `INS-32025 The chosen installation conflicts` | Grid home already partially installed | Set `oracle_grid_force_reinstall: true` in `group_vars/oracle_rac.yml` and re-run `oracle-rac-grid.yml` |
| ASM disks not visible (`/dev/RAC_*` missing) | udev rules not applied or shared disks not attached | Check `lsblk` on RAC node; re-run `oracle-rac-os-prep.yml`; verify Step 5 shared disk attachment |
| DG: RMAN duplicate fails: `ORA-12543 TNS:destination host unreachable` | tnsnames.ora on orastb can't reach orapri | Verify `/etc/hosts` on both nodes has correct entries; re-run `oracle-dg-os-prep.yml` |
| DG: RMAN duplicate fails: `ORA-01017 invalid username/password` | sys password mismatch between primary and standby | Verify `oracle_sys_password` in `group_vars/oracle_dg.yml`; re-run with `oracle_standby_force_reseed: true` |
| DG: `show configuration` returns `ORA-16532 DG broker config does not exist` | Broker not yet configured | Re-run `oracle-dg-standby.yml` with `oracle_dg_force_reconfigure: true` |
| DG: `stage-oracle-installer -Group oracle_dg` error: `grid_installer_path is not set` | Grid path null triggers validation | This is expected — DG does not need grid. The `-Group oracle_dg` flag skips grid validation automatically (check script version) |

---

## Logging

| File | Content |
|---|---|
| `logs/sre.log` | Structured events: `DATE\|LEVEL\|APP\|HOST\|FUNCTION\|TEXT` |
| `logs/sre_runtime.log` | All stdout/stderr output |
| `logs/errors.log` | ERROR-level events across all dbabrain components |
