"""An SSH hop dbabrain runs pins the host key it meets, and refuses one that changes (1.223, 2026-11-11).

Why it matters: the operator, 2026-11-11 - *1.223: do it*. The SRE app's hop through the bastion and
the lab AG helper ran ``ssh -o StrictHostKeyChecking=no`` (the hop also with ``/dev/null`` as its
known hosts): any key, every time, so a machine answering in a node's place was trusted. They now
pin the key on first use in the bastion's known_hosts and refuse a changed one (``accept-new``).

Ansible's own files were not read by this until 2.11 (R5-04): ``ansible.cfg`` checked no key and the RAC playbook wrote
``StrictHostKeyChecking no`` for every host. No place is left that turns it off.
"""

from __future__ import annotations

import re
from pathlib import Path

from dbabrain.sre import service

ROOT = Path(service.__file__).resolve().parents[1]
def test_the_bastion_hop_pins_the_host_key_on_first_use():
    assert service.HOP_HOST_KEY_OPTIONS == "-o StrictHostKeyChecking=accept-new"
    source = Path(service.__file__).read_text(encoding="utf-8")
    hop = source[source.index("hop = ("):source.index("if target_host != bastion")]
    assert "HOP_HOST_KEY_OPTIONS" in hop and "/dev/null" not in hop


def test_nothing_turns_host_key_checking_off():
    found = []
    for path in ROOT.rglob("*"):
        if path.suffix not in (".py", ".sh", ".ps1", ".yml", ".yaml", ".cfg", ".j2") or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            code = line.split("#", 1)[0] if path.suffix != ".py" else line
            if (re.search(r"StrictHostKeyChecking[= ]no\b", code) and "It was StrictHostKeyChecking=no" not in line
                    or re.search(r"host_key_checking\s*[=:]\s*(?:false|no|0)\b", code, re.IGNORECASE)):
                found.append(path.relative_to(ROOT).as_posix())
    assert not found, sorted(set(found))
