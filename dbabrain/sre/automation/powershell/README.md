# PowerShell Automation

This directory stores the PowerShell scripts of the VMware lab. How they are invoked and what they are for is in
[`docs/10_sre_app.md`](../../../../docs/10_sre_app.md).

Scripts:

- `00-bootstrap-template-remote-access.ps1`
- `01-clone-vms.ps1`
- `02-set-vm-resources.ps1`
- `03-start-vms.ps1`
- `04-fix-guest-identity.ps1`
- `05-get-vm-info.ps1`
- `06-snapshot-vms.ps1`
- `07-bootstrap-bastion-ansible.ps1`
- `08-add-oracle-shared-disks.ps1`
- `08-deploy-host-ssh-key.ps1`
- `09-stage-oracle-installer.ps1`
- `stop-vms.ps1`, `stop-all-running-vms.ps1`, `delete-vms.ps1`, `list-running-vms.ps1`
- `vmware-common.ps1` - what the others share; not run by itself

Inventory and credentials are `sre.inventory` and `sre.credentials` of `data/sre_config.json`. The scripts do not read that file: run them through the Python CLI, which reads the config and hands each script the resolved payload.

`07-bootstrap-bastion-ansible.ps1` copies `dbabrain/sre/` to `/opt/db-sre/repo` on `bastion-01`, makes the bastion's SSH key and puts it on the nodes of `-TargetGroup`. Ansible itself is installed by `run-bastion-script bootstrap-bastion-ansible -- <group>`.

Examples:

```powershell
python -m dbabrain.sre.cli run-powershell 00-bootstrap-template-remote-access -- -Template all
python -m dbabrain.sre.cli run-powershell 00-bootstrap-template-remote-access -- -Template ubuntu
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -Group mysql
python -m dbabrain.sre.cli run-powershell 03-start-vms -- -VmName mysql-01,mysql-03
python -m dbabrain.sre.cli run-powershell 07-bootstrap-bastion-ansible -- -TargetGroup mysql
python -m dbabrain.sre.cli run-powershell stop-vms -- -Group mysql
```
