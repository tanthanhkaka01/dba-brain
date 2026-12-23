# Bash Automation

Shell scripts that run on the bastion (`python -m dbabrain.sre.cli run-bastion-script <name> -- <args>`):

- `bootstrap-bastion-ansible.sh <group>` - installs Ansible, writes the SSH config and known hosts for the group's nodes, and checks `ansible -m ping`
- `recover-mysql-cluster-after-outage.sh` - brings the MySQL InnoDB Cluster back after an outage of all its nodes (`rebootClusterFromCompleteOutage`)
- `reload-prometheus-config.sh` - checks the Prometheus configuration with `promtool`, restarts the service and waits until it is healthy
