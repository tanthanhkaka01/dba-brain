"""Where a secret that must be a file for a moment is written: memory, never the disk (2.0.0, item 1.501).

The operator, 2026-12-02: *the passphrase in RAM so the worker can run is fine - once dbabrain is
stopped nothing shows the key, and while it runs it is in RAM only.* An opened password, an SSH
key, a certificate pair or an opened instance bundle written to the default temp folder lands on
the worker container's writable layer - the host's disk - and a run killed before its ``finally``
leaves it there after dbabrain has stopped.

So such a file goes to a ``tmpfs``: ``DBABRAIN_SECRET_TMPDIR`` when a node names one, else
``/dev/shm`` (every Linux has it, a container included - its own, private to it), else the default
temp folder. The last is a Windows master, which may run clear (plan
``audits/20261202_plan_worker_sealed_at_rest.md``, section 0). A ``tmpfs`` is gone with the
container and with a reboot; what keeps it off a swap device is the host's swap being off or
encrypted (``jobs.memory_guard`` says so at unlock).
"""

from __future__ import annotations

import os
from pathlib import Path

#: A folder a node names for secret files instead of ``/dev/shm``; it must be a ``tmpfs`` it can write.
SECRET_TMPDIR_ENV_VAR = "DBABRAIN_SECRET_TMPDIR"

#: Linux's shared-memory ``tmpfs``.
SHARED_MEMORY_DIR = "/dev/shm"


def secret_temp_dir(environ: dict[str, str] | None = None, *, shared_memory: str = SHARED_MEMORY_DIR) -> str | None:
    """The folder for a secret file, or ``None`` for the default temp folder (no ``tmpfs`` here).

    Passed as ``dir=`` to ``tempfile.mkstemp`` / ``TemporaryDirectory``; a named folder that does not
    exist is not created, and ``None`` follows - the file is still made 0600 by ``mkstemp``.
    """
    named = str((os.environ if environ is None else environ).get(SECRET_TMPDIR_ENV_VAR, "") or "").strip()
    for folder in (named, shared_memory if os.name == "posix" else ""):
        if folder and Path(folder).is_dir() and os.access(folder, os.W_OK | os.X_OK):
            return folder
    return None
