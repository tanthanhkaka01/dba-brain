# Ansible Automation

This directory stores the Ansible playbooks, templates and variable files of the lab. They run on the bastion,
from the copy `07-bootstrap-bastion-ansible` puts at `/opt/db-sre/repo`; [`docs/10_sre_app.md`](../../../../docs/10_sre_app.md)
has each sequence.

| Playbook | Builds | Variables | Inventory |
| --- | --- | --- | --- |
| `playbooks/mysql-cluster.yml` | MySQL 8.4 LTS on three nodes, a three-node InnoDB Cluster bootstrapped with `mysqlsh` | `group_vars/mysql.yml` | `inventory/mysql/hosts.yml` |
| `playbooks/postgresql-ha.yml` | PostgreSQL 16, one primary and two streaming replicas seeded with `pg_basebackup` | `group_vars/postgresql.yml` | `inventory/postgresql/hosts.yml` |
| `playbooks/sqlserver-ag.yml` | SQL Server 2025, a three-node Always On Availability Group (`CLUSTER_TYPE = NONE`) | `group_vars/sqlserver.yml` | `inventory/sqlserver/hosts.yml` |
| `playbooks/oracle-rac-os-prep.yml`, `oracle-rac-grid.yml`, `oracle-rac-db.yml` | a two-node Oracle RAC: OS preparation, Grid Infrastructure, the database | `group_vars/oracle_rac.yml` | `inventory/oracle/rac/hosts.yml` |
| `playbooks/oracle-dg-os-prep.yml`, `oracle-dg-primary.yml`, `oracle-dg-standby.yml` | Oracle Data Guard: a primary and a physical standby | `group_vars/oracle_dg.yml` | `inventory/oracle/dataguard/hosts.yml` |
| `playbooks/observability.yml` | Prometheus, Alertmanager, Grafana and node exporter on `mon-01` | `group_vars/monitoring.yml` | `inventory/monitoring/hosts.yml` |

Run one from the master through the CLI:

```bash
python -m dbabrain.sre.cli run-bastion-playbook automation/ansible/playbooks/postgresql-ha.yml -i inventory/postgresql/hosts.yml
```

or on the bastion itself:

```bash
cd /opt/db-sre/repo
ANSIBLE_CONFIG=automation/ansible/ansible.cfg \
ansible-playbook -i inventory/postgresql/hosts.yml automation/ansible/playbooks/postgresql-ha.yml
```

The networks and passwords in `group_vars/*.yml` are a lab's own: set them before the first run. A playbook stops while a password it
uses is still the one that ships (`tasks/refuse-shipped-passwords.yml`); a new playbook includes that file first, with its own passwords.
