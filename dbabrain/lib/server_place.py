"""Where a server runs, in the words of the pages: its host's name, what the machine is, and where the database engine runs.

A page named the operating system of a server and nothing under it. Whether a slow disk is a disk of this machine or of the
physical host five other servers share, whom to ask for more memory, whether ``docker logs`` or the services' console is the place to
look: each begins with *is it a virtual machine, what is it called on its host, is the database in a container*.

Said from what was read, and by whom, never from a name or an address:

* the machine from its firmware's own words (``OS_INFO``'s ``machine`` row) - a physical host with the Hyper-V role answers SQL Server's
  ``virtual_machine_type`` as a virtual machine does, so that is not asked;
* the engine from who holds its port on the host (``SECURITY_HOST_LISTENERS``) and from SQL Server's own word on containers
  (``SQL_BUILD_SUPPORT``, 2019 and later);
* what the inventory states is marked as stated, and what nobody could read says so.

Pure: facts in, sentences out.
"""

from __future__ import annotations

from typing import Mapping, NamedTuple, Sequence

UNREAD_HOST = "not read: this server's entry has no login to its host"
UNREAD_YET = "not read yet: OS_INFO reads it once a night"
ON_THE_OS = "installed on the operating system"


def machine_text(facts: Mapping[str, str]) -> str:
    """The ``machine`` row of ``OS_INFO`` in one line; ``""`` for no such row."""
    kind = str(facts.get("kind") or "")
    if not kind:
        return ""
    made = " ".join(word for word in (facts.get("manufacturer"), facts.get("model")) if word and word != "not read")
    if kind == "physical":
        return " · ".join(part for part in ("Physical server", made) if part)
    if kind != "virtual":
        return "not known: the firmware names no manufacturer and no model"
    head = f"Virtual machine · {facts.get('hypervisor') or 'hypervisor not known'}"
    name, host = facts.get("vm_name"), facts.get("vm_host")
    if name:
        return f"{head} · {name}" + (f" on the physical host {host}" if host else ", its physical host not read")
    return f"{head} · its name on the physical host is not readable from inside" + (f": {facts['names']}" if facts.get("names") else "")


class Port(NamedTuple):
    """Who holds the engine's port on its host, as ``SECURITY_HOST_LISTENERS`` read it."""

    number: str
    container: str = ""     # the container Docker publishes it for
    program: str = ""       # the program or the service that holds it


def engine_text(*, engine_says: str, port: Port, sharing: Sequence[str], stated: str, host_read: bool = True) -> tuple[str, bool]:
    """Where the engine runs, and whether that is only what the inventory states.

    ``engine_says`` is SQL Server's own ``container_type_desc`` (``""`` where it has none or may not be read); ``sharing`` the running
    containers that share the host's network: such a one holds a port as a program of the host would, and Docker publishes nothing."""
    said = engine_says.strip().upper()
    if port.container:
        return f"in the container {port.container}: port {port.number} of the host is published for it", False
    if said and said != "NONE":
        name = f": {sharing[0]}, which shares the host's network" if len(sharing) == 1 else ""
        return f"in a {'Linux ' if 'LINUX' in said else ''}container, by SQL Server's own word{name}", False
    held = f"{port.program} holds port {port.number}" if port.program else ""
    if said == "NONE":
        return ON_THE_OS + (f": {held}" if held else ", by SQL Server's own word"), False
    if held and not sharing:
        return f"{ON_THE_OS}: {held}", False
    if stated:
        return f"in the container {stated}", True
    if held:
        return (f"not certain: {held}, and it may be inside a container that shares the host's network ({', '.join(sharing)})"), False
    if not host_read:
        return UNREAD_HOST, False
    return f"not read: who holds port {port.number or '(none stated)'} on the host is not known", False
