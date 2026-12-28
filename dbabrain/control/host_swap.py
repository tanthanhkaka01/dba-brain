"""A worker does not run on a host that swaps to an encrypted device.

The advice used to be *turn swap off, or encrypt it*: what the daemon holds in memory - the passphrase,
the files of a sealed worker - can be paged out, and a disk keeps it. The second half of that advice
hung a worker two minutes after a reboot. The host was not out of memory. It was short of *free*
memory, its cache having filled, and to free some it wrote to its swap:

- a process that needs memory pages something out, and waits for the encryption (``dm-crypt``);
- ``dm-crypt`` waits for the file its swap lies in to be written;
- that write waits for the journal of the file system (``jbd2``);
- the journal waits for the processes that hold it open - which wait for memory.

Nothing ran after that: no login, no job, no store. The same swap hung a test machine within ten seconds
under load, with the kernel of before the update and with the one after it; without swap neither did.

So the answer is one word, *off*, and it is held where a passphrase is handed over
(``worker_unlock.unlock_worker``, every way in) and before a deploy stops anything. There is no switch
that lets it through. A swap in clear is not refused here - it hangs nothing - but it is named, by
``worker-status`` and by the daemon at its unlock: it can carry the daemon's memory to a disk.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The last line of a listing that was read to its end. Without it the swap of the host is not known.
READ_TO_THE_END = "swaps-read"

#: What the device mapper calls a device of ``cryptsetup``: ``CRYPT-PLAIN-<name>``, ``CRYPT-LUKS2-...``.
CRYPT_PREFIX = "CRYPT-"


def listing_command(root: str = "") -> str:
    """One shell line for the host: ``swap|<device>|<device mapper id>|<file behind it>`` for each swap in use.

    Reads ``/proc/swaps`` and ``/sys``, which any login may; changes nothing. *root* stands in front of
    both, for a test.
    """
    return (f"while read -r d x; do [ \"$d\" = Filename ] && continue; "
            f"n=$(basename \"$(readlink -f \"$d\")\"); u=$(cat \"{root}/sys/class/block/$n/dm/uuid\" 2>/dev/null); f=; "
            f"for s in \"{root}/sys/class/block/$n\"/slaves/*/loop/backing_file; do "
            "if [ -e \"$s\" ]; then f=$(cat \"$s\"); fi; done; "
            f"printf 'swap|%s|%s|%s\\n' \"$d\" \"$u\" \"$f\"; done < \"{root}/proc/swaps\" && echo {READ_TO_THE_END}")


@dataclass(frozen=True)
class Swap:
    """One swap device in use: what ``/proc/swaps`` names, its device mapper id, the file it lies in."""

    device: str
    mapper_id: str = ""
    file: str = ""

    @property
    def encrypted(self) -> bool:
        return self.mapper_id.startswith(CRYPT_PREFIX)


def parse(listing: str) -> list[Swap] | None:
    """The swaps of a listing, ``[]`` for a host without one, ``None`` when it was not read to its end."""
    lines = [line.strip() for line in (listing or "").splitlines()]
    if READ_TO_THE_END not in lines:
        return None
    swaps = []
    for line in lines:
        if line.startswith("swap|"):
            _, device, mapper_id, file = (line.split("|", 3) + ["", "", ""])[:4]
            swaps.append(Swap(device, mapper_id, file))
    return swaps


def refusal(listing: str) -> str:
    """Why a worker is not to run on the host of *listing*; empty when it may."""
    swaps = parse(listing)
    if swaps is None:
        return ("REFUSED: whether this host swaps to an encrypted device could not be read (/proc/swaps). "
                "Not read is not the same as off.")
    encrypted = [swap for swap in swaps if swap.encrypted]
    if not encrypted:
        return ""
    named = ", ".join(f"{swap.device} ({swap.mapper_id}{f', in the file {swap.file}' if swap.file else ''})"
                      for swap in encrypted)
    return (f"REFUSED: this host swaps to an encrypted device: {named}. A host that frees memory through it can lock "
            "up whole - memory waits for the encryption, the encryption for the disk, the disk for memory. Turn "
            f"swap off on the host: `swapoff {encrypted[0].device}`, and what turns it on at boot (a systemd unit, "
            "/etc/crypttab, /etc/fstab). Then run this again.")
