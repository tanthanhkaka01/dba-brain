"""Keep the daemon's memory - and with it the passphrase - from reaching a disk (2.0.0).

The rule: *the key in RAM so the worker can run is fine; once dbabrain is stopped nothing shows the
key, and while it runs it is in RAM only.* The worker's daemon holds the passphrase in its memory
(``secret_text.hold_key``) and serves it to no one; three ways that memory still reaches a disk,
and what is done about each:

- **A core dump.** A crash writes the process's memory to a file - Ubuntu's ``apport`` catches a
  container's crash too and keeps it under ``/var/crash`` on the host. The daemon sets its core
  limit to 0 (inherited by every child: they hold opened passwords) and marks itself not dumpable
  (``prctl(PR_SET_DUMPABLE, 0)``), which also stops a process of the same user - not root - from
  reading its memory or its ``/proc/<pid>/environ``.
- **Swap.** Memory paged out is on the swap device after the daemon stops. That is the host's: a
  swap device in use is said at unlock (``app.daemon.swap_on``), for the operator to turn off. Not to
  encrypt: a worker's host hung on an encrypted swap, and ``control.host_swap`` refuses one. Nothing
  here can lock a Python string into RAM.
- **A file.** The unlock file is removed on read and swept at stop (``jobs.unlock.discard``); a
  secret that must be a file goes to a ``tmpfs`` (``lib.secret_temp``).

Root on the host can still read the running daemon's memory: that is RAM, and accepted.
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

#: ``prctl`` option, ``<linux/prctl.h>``.
PR_SET_DUMPABLE = 4

#: Where Linux lists the swap devices in use.
PROC_SWAPS = "/proc/swaps"


def keep_memory_off_disk(*, platform: str | None = None) -> dict[str, str]:
    """No core dump of this process or its children, and its memory unreadable to its own user.

    Linux only; elsewhere (a Windows master) nothing is done and that is said. Each step that fails
    is said and the other still applies - the daemon runs either way.
    """
    if not (platform or sys.platform).startswith("linux"):
        return {"applied": "no", "reason": "not Linux"}
    done: dict[str, str] = {"applied": "yes"}
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        done["core_dumps"] = "off"
    except (ImportError, ValueError, OSError) as exc:
        done["core_dumps"] = f"left on: {exc}"
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_DUMPABLE, 0) failed")
        done["dumpable"] = "no"
    except (AttributeError, OSError) as exc:
        done["dumpable"] = f"left: {exc}"
    return done


def swap_devices(proc_swaps: str | Path = PROC_SWAPS) -> list[str]:
    """The swap devices in use on this host (a container sees the host's); empty when none or unknown."""
    try:
        lines = Path(proc_swaps).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [line.split()[0] for line in lines[1:] if line.split()]
