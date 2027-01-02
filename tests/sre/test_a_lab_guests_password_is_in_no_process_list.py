"""What the lab scripts run on a guest holds its sudo password, and stands in no process list of it.

R5-07, R5-08: the script went to the guest inside the command, as base64, which every login there could read and undo; and it gave root
without a password to the login ``tuser``, whatever the configuration named.

``vmware-common.ps1`` is run here with a made-up plink and a made-up vmrun, which write down what they are handed.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import dbabrain.sre

COMMON = Path(dbabrain.sre.__file__).parent / "automation" / "powershell" / "vmware-common.ps1"
PASSWORD = "Gu3st'pw"

pytestmark = pytest.mark.skipif(os.name != "nt" or not shutil.which("powershell"), reason="the lab scripts run in Windows PowerShell")

#: Stands for plink and vmrun: each call a line of JSON, its arguments and what it read; a file copied to the guest is read too.
FAKE = """import json, sys
from pathlib import Path
args = sys.argv[2:]
said = {"args": args, "stdin": "" if sys.argv[1] == "vmrun" else sys.stdin.read()}
if "copyFileFromHostToGuest" in args:
    said["file"] = Path(args[-2]).read_bytes().decode("utf-8")
with open(Path(__file__).with_name("calls.jsonl"), "a", encoding="utf-8") as out:
    out.write(json.dumps(said) + "\\n")
print("ssh-ok")
"""


def _run(tmp_path, body, user="labuser"):
    (tmp_path / "fake.py").write_text(FAKE, "utf-8")
    for tool in ("plink", "vmrun"):
        (tmp_path / f"{tool}.cmd").write_text(f'@"{sys.executable}" "{tmp_path / "fake.py"}" {tool} %*\r\n', "ascii")
    key = tmp_path / "id_lab"
    key.with_suffix(".pub").write_text("ssh-ed25519 AAAAmade lab\n", "ascii")
    (tmp_path / "guest.vmx").write_text("", "ascii")
    config = {"vmware": {"vmrun_path": str(tmp_path / "vmrun.cmd"), "vm_root": str(tmp_path), "template_name": "t", "net_interface": "ens1", "cidr": 24,
                         "gateway": "192.0.2.1", "dns_servers": ["192.0.2.2"]},
              "credentials": {"guest_user": user, "guest_password": PASSWORD, "ssh_identity_file": str(key), "plink_path": str(tmp_path / "plink.cmd")},
              "database_defaults": {}, "observability": {"ports": {}, "endpoints": {}}, "inventory": {"groups": {}}}
    payload = base64.b64encode(json.dumps(config).encode()).decode()
    script = tmp_path / "run.ps1"
    script.write_text(f"$ErrorActionPreference = 'Stop'\n$DbSrePayloadJsonBase64 = '{payload}'\n. '{COMMON}'\n"
                      f"$Vm = @{{ Name = 'vm1'; ExpectedIp = '192.0.2.9'; VmxPath = '{tmp_path / 'guest.vmx'}' }}\n{body}\n", "utf-8")
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)], capture_output=True, text=True, timeout=120)
    calls = tmp_path / "calls.jsonl"
    return done, [json.loads(line) for line in calls.read_text("utf-8").splitlines()] if calls.exists() else []


def _shown(calls):
    """What a process list shows: the arguments, but for the login vmrun and plink take on this side."""
    out = []
    for call in calls:
        args = list(call["args"])
        for flag in ("-gp", "-pw"):
            if flag in args:
                del args[args.index(flag):args.index(flag) + 2]
        out.append(" ".join(args))
    return out


@pytest.mark.parametrize("body", ["Invoke-SshGuestIdentityFix -Inventory @($Vm) -CurrentIpMap @{ vm1 = '192.0.2.8' } -SkipReboot"], ids=["identity"])
def test_over_ssh_the_script_goes_on_standard_input(tmp_path, body):
    done, calls = _run(tmp_path, body)
    assert done.returncode == 0, done.stderr + done.stdout
    [script] = [call["stdin"] for call in calls if "SUDO_PASSWORD" in call["stdin"]]
    assert script.startswith("{\n") and script.rstrip().endswith("}") and "\r" not in script, "bash has read all of it before it runs any"
    assert not [args for args in _shown(calls) if "Gu3st" in args or "base64" in args]


@pytest.mark.parametrize("function", ["Deploy-HostSshKeyToInventory"])
def test_over_vmware_tools_the_script_goes_as_a_file_in_a_folder_of_its_login_alone(tmp_path, function):
    done, calls = _run(tmp_path, f"{function} -Inventory @($Vm)")
    assert done.returncode == 0, done.stderr + done.stdout
    ran = [" ".join(call["args"]) for call in calls]
    [folder] = {word.split("/run.sh")[0] for line in ran for word in line.split() if word.endswith("/run.sh")}
    order = [next(n for n, line in enumerate(ran) if part in line) for part in (f"mkdir -m 0700 {folder}", f"{folder}/run.sh", f"/bin/bash {folder}/run.sh", f"rm -rf {folder}")]
    assert order == sorted(order)
    [script] = [call["file"] for call in calls if "file" in call]
    assert "Gu3st" in script and "labuser ALL=(ALL) NOPASSWD:ALL" in script and "/etc/sudoers.d/labuser-nopasswd" in script and "tuser" not in script
    assert not [args for args in _shown(calls) if "Gu3st" in args or "base64" in args]


@pytest.mark.parametrize("user", ["", "lab user", "x;id", "Root"])
def test_a_login_that_is_none_is_given_no_root(tmp_path, user):
    done, calls = _run(tmp_path, "Deploy-HostSshKeyToInventory -Inventory @($Vm)", user=user)
    assert done.returncode != 0 and "guest_user" in (done.stderr + done.stdout) and not [call for call in calls if "file" in call]
