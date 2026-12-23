"""A node's compose file, written from what the node states - for two containers on one host (2.7.0.20).

The estate's two nodes are two containers on one host (the operator, 2026-12-22). The runtime compose
file was written for one: it names the container, publishes the console on a host port, mounts the
host's unlock folder and creates the Docker network with its subnet - and a second file with the same
four would collide on each of them at ``docker compose up``, or worse, not collide: two daemons on one
``/run/dbabrain`` take each other's passphrase file and overwrite each other's secret broker.

So each of them is a field of the node's ``worker[]`` entry in ``config.json``, and this module writes
the node's compose file from the runtime file with exactly those lines changed:

==================== ==========================================================================
``container``        ``container_name:`` - and what every control command names the node by
``web_publish``      the host side of the console's port, e.g. ``8080`` or ``127.0.0.1:8081``
``unlock_dir``       the host folder mounted at ``/run/dbabrain`` (a tmpfs: the unlock file, the broker)
``network``          the Docker network's name
``network_external`` ``true``: the node joins a network that exists; ``false``: it creates it,
                     with ``network_subnet``
``remote_dir``       the node's tool root on the host - where the file goes, and its own ``runtime/``
==================== ==========================================================================

**No value of these is in the code.** A node that leaves one out gets no file, and is told which. Two
nodes on one host that state the same container, folder, port or unlock folder are refused before
any command acts on either (:func:`collisions`).

**One address for people, one set of pages** (the proxy step of 2.7.0.20). A host with two nodes may
put a reverse proxy in front of them (``worker_proxy[]``, written by :mod:`dbabrain.control.proxy_compose`),
and then three more fields are a node's:

==================== ==========================================================================
``web_address``      the node's console as the proxy reaches it: its own address on the Docker
                     network and the console's port, ``172.30.240.11:8080``. The compose file pins
                     the container to it - the two nodes' files share one service name, so a proxy
                     that looked a node up by name would be handed both
``reports_dir``      the host folder mounted as ``runtime/reports`` - the built report pages
``sla_dir``          the host folder mounted as ``runtime/sla`` - the SLA pages' closed months
==================== ==========================================================================

The two folders are **the only thing two nodes of a host may both state** (:data:`SHARED_BY_NODES`):
pages are built by the node that schedules and served by the node the proxy sends people to, and one
address in front of two folders is two different sets of pages. Nothing else of ``runtime/`` may be
reached through them - a folder that holds, or is held by, a node's tool root or its unlock folder
is refused, except the one place of a tool root that *is* its pages folder. Behind a proxy a node
publishes no host port unless it states ``web_publish``: its console is reached over the network.

What this does not do is put the file on the host or start anything: standing a second node up is its
own step. ``deploy-code`` then keeps every line of the file but the image.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any, Iterable

from dbabrain.control.worker_unlock import NODE_ADDRESS_VARIABLE, UNLOCK_DIR

#: The node fields a compose file is written from, in the order they are asked for.
FIELDS = ("container", "remote_dir", "web_publish", "unlock_dir", "network", "network_external")

#: The folder the unlock file and the broker's socket are at **inside** every container. The host side
#: is the node's; this side is the same in each, so nothing in the image differs between two nodes. One
#: name for it in the control app: the one ``unlock-worker`` and ``deploy-code`` write and read.
UNLOCK_MOUNT = UNLOCK_DIR

#: What two nodes on one host must each have their own of, and why - the sentence a refusal ends with.
OWN_PER_NODE = {
    "container": "Docker has one container of a name",
    "remote_dir": "a tool root is one node's: its runtime/ holds the node's identity, its logs and its claims",
    "web_publish": "a host port is published once",
    "unlock_dir": "the unlock file and the secret broker's socket of one daemon would be taken by the other",
}


#: What two nodes on one host may both state, and where each is in a node's tool root: the folders of
#: built pages. One writer at a time - the node that holds the scheduler lease builds them - and both
#: nodes serve them.
SHARED_BY_NODES = {"reports_dir": "runtime/reports", "sla_dir": "runtime/sla"}

#: What a node behind its host's reverse proxy states besides :data:`FIELDS` - and need not state.
BEHIND_PROXY = ("web_address",)
PROXY_REPLACES = ("web_publish",)


class NodeComposeRefused(SystemExit):
    def __init__(self, message: str) -> None:
        super().__init__(f"ERROR: {message}")


def _stated(holder: Any, name: str) -> str:
    return str(getattr(holder, name, "") or "").strip()


def missing(node: Any, *, behind_proxy: bool = False) -> list[str]:
    """The fields *node* leaves out of those its compose file is written from.

    Behind its host's proxy a node states ``web_address`` and may leave ``web_publish`` out: its console
    is then reached over the Docker network only, and no host port is published for it."""
    asked = [name for name in FIELDS if name != "network_external"
             and not (behind_proxy and name in PROXY_REPLACES)]
    if behind_proxy:
        asked += list(BEHIND_PROXY)
    left = [name for name in asked if not _stated(node, name)]
    if getattr(node, "network_external", None) is None:
        left.append("network_external")
    elif node.network_external is False and not _stated(node, "network_subnet"):
        left.append("network_subnet")
    return left


def split_web_address(value: str) -> tuple[str, int] | None:
    """``172.30.240.11:8080`` as ``(address, port)``; ``None`` for anything that is not one IPv4 address
    and one port. A name is not an address here: the compose file pins the container to it."""
    address, colon, port = str(value or "").strip().rpartition(":")
    if not colon or not port.isdigit() or not 1 <= int(port) <= 65535:
        return None
    try:
        return str(ipaddress.IPv4Address(address)), int(port)
    except ValueError:
        return None


def _network_of(value: str) -> Any:
    try:
        return ipaddress.ip_network(str(value or "").strip(), strict=False)
    except ValueError:
        return None


def _holds(folder: str, other: str) -> bool:
    """Is *other* the folder *folder* or somewhere inside it? By path, as the host reads them."""
    folder, other = folder.rstrip("/") or "/", other.rstrip("/") or "/"
    return other == folder or other.startswith(folder.rstrip("/") + "/")


def _pages_refusals(owner: str, name: str, folder: str, nodes: Iterable[Any]) -> list[str]:
    """Why *folder*, stated as *name* by *owner*, cannot be a pages folder beside *nodes* - empty when it can.

    A pages folder is mounted into a container - into two, where two nodes state the same one. So it
    must reach nothing that is one node's own: not a tool root (its ``runtime/`` is the node's identity,
    its ``data/`` the node's configuration), not an unlock folder (a passphrase file, a broker socket).
    The one place of a tool root it may be is that root's own pages folder, which is what the first node
    of a host has had all along."""
    if not folder.startswith("/") or ".." in folder.split("/"):
        return [f"node {owner} states {name} {folder!r}: a pages folder is a full path on the host, with no .. in it"]
    found: list[str] = []
    place = SHARED_BY_NODES[name]
    for node in nodes:
        root, unlock = _stated(node, "remote_dir").rstrip("/"), _stated(node, "unlock_dir").rstrip("/")
        if root and _holds(folder, root):
            found.append(f"node {owner} states {name} {folder!r}, which holds node {node.node_id}'s tool root "
                         f"{root}: mounted as a pages folder it would hand that node's whole tree to a container")
        elif root and _holds(root, folder) and folder != f"{root}/{place}":
            found.append(f"node {owner} states {name} {folder!r}, inside node {node.node_id}'s tool root {root}: "
                         f"the only folder of a tool root that is a pages folder is {root}/{place} - the rest of "
                         "runtime/ and the root is that node's own")
        if unlock and (_holds(folder, unlock) or _holds(unlock, folder)):
            found.append(f"node {owner} states {name} {folder!r}, which is node {node.node_id}'s unlock folder "
                         f"{unlock} or reaches it: a passphrase file and a secret broker's socket are there")
    return found


def node_refusals(node: Any, *, published_port: int | None = None) -> list[str]:
    """What is wrong with what *node* states of the proxy step's fields, by itself - empty when nothing is.

    *published_port* is the console's port inside the container, as the runtime compose file publishes
    it: a ``web_address`` that names another port is an address nothing listens on."""
    found: list[str] = []
    address = _stated(node, "web_address")
    if address:
        parts = split_web_address(address)
        if parts is None:
            found.append(f"node {node.node_id} states web_address {address!r}: it is the node's own IPv4 address "
                         "on the Docker network and the console's port, like 172.30.240.11:8080")
        else:
            subnet = _network_of(_stated(node, "network_subnet"))
            if node.network_external is False and subnet is not None \
                    and ipaddress.ip_address(parts[0]) not in subnet:
                found.append(f"node {node.node_id} states web_address {address!r}, outside the network_subnet "
                             f"{subnet} it creates: Docker gives a container no address outside its network")
            if published_port is not None and parts[1] != published_port:
                found.append(f"node {node.node_id} states web_address {address!r}, and the runtime compose file's "
                             f"console listens on port {published_port} inside the container: state that port")
    for name in SHARED_BY_NODES:
        if _stated(node, name):
            found += _pages_refusals(node.node_id, name, _stated(node, name).rstrip("/"), (node,))
    return found + _pages_apart((node,))


def collisions(nodes: Iterable[Any], proxies: Iterable[Any] = ()) -> list[str]:
    """What two nodes on one host both claim - one sentence each; empty when every pair is apart.

    Only nodes that share a ``host`` are compared, and a host with one node is never asked for a field:
    an estate of one node states none of these and loses nothing.

    *proxies* are the ``worker_proxy[]`` entries. A host that has one puts one address in front of its
    nodes, and that changes three things: a node need not publish a host port; each states the address
    the proxy reaches it at; and the nodes state **one** folder of report pages and one of SLA pages
    between them - the only fields two nodes may state the same value of, held here to exactly that.
    """
    found: list[str] = []
    by_host: dict[str, list[Any]] = {}
    for node in nodes:
        if getattr(node, "host", ""):
            by_host.setdefault(node.host, []).append(node)
    proxy_of = {str(getattr(proxy, "host", "") or ""): proxy for proxy in proxies}
    for host, group in by_host.items():
        if len(group) < 2:
            continue
        proxy = proxy_of.get(host)
        for name, why in OWN_PER_NODE.items():
            seen: dict[str, str] = {}
            for node in group:
                value = _stated(node, name)
                if not value:
                    if proxy is not None and name in PROXY_REPLACES:
                        continue   # reached through the proxy: it publishes no host port of its own
                    found.append(f"node {node.node_id} on {host} states no {name}: with {len(group)} nodes on that "
                                 f"host each states its own ({why})")
                elif value in seen:
                    found.append(f"nodes {seen[value]} and {node.node_id} on {host} both state {name} {value!r}: "
                                 f"{why}")
                else:
                    seen[value] = node.node_id
        found += _pages_between(host, group, behind_proxy=proxy is not None)
        found += _addresses_between(host, group, behind_proxy=proxy is not None)
        if proxy is not None:
            found += _proxy_beside(host, group, proxy)
    return found


def _pages_between(host: str, group: list[Any], *, behind_proxy: bool) -> list[str]:
    """The pages folders of the nodes of one host, held to what may be shared and to nothing more."""
    found: list[str] = []
    for name, place in SHARED_BY_NODES.items():
        stated = {node.node_id: _stated(node, name).rstrip("/") for node in group if _stated(node, name)}
        for owner, folder in stated.items():
            found += _pages_refusals(owner, name, folder, group)
        if not behind_proxy:
            continue
        silent = [node.node_id for node in group if node.node_id not in stated]
        if silent:
            found.append(f"node {', '.join(silent)} on {host} states no {name}: behind one proxy the "
                         f"{len(group)} nodes of that host state the same folder for {place} - one address is "
                         "one set of pages, built by the node that schedules and served by either")
        elif len(set(stated.values())) > 1:
            said = ", ".join(f"{owner} {folder!r}" for owner, folder in stated.items())
            found.append(f"the nodes on {host} state different {name} ({said}): behind one proxy they state the "
                         f"same folder for {place}, or the address people open shows another set of pages each "
                         "time the scheduler lease moves")
    return found + _pages_apart(group, where=f" on {host}")


def _pages_apart(group: Iterable[Any], *, where: str = "") -> list[str]:
    """Two pages folders are one folder of one kind, or two folders neither of which holds the other.

    One folder stated as report pages and as SLA months would serve the months as report pages; one
    pages folder inside another would be served, and sealed, as part of it."""
    found: list[str] = []
    stated = [(name, node.node_id, _stated(node, name).rstrip("/"))
              for name in SHARED_BY_NODES for node in group if _stated(node, name)]
    for index, (name, owner, folder) in enumerate(stated):
        for other_name, other_owner, other in stated[index + 1:]:
            if folder == other and name != other_name:
                found.append(f"{folder!r}{where} is {name} of node {owner} and {other_name} of node {other_owner}: "
                             "the report pages and the SLA months are two folders")
            elif folder != other and (_holds(folder, other) or _holds(other, folder)):
                found.append(f"{name} {folder!r} of node {owner} and {other_name} {other!r} of node {other_owner}"
                             f"{where}: one is inside the other, and would be served and sealed as part of it")
    return found


def _addresses_between(host: str, group: list[Any], *, behind_proxy: bool) -> list[str]:
    """Each node's ``web_address``: its own, and on the network the host's nodes share."""
    found: list[str] = []
    seen: dict[str, str] = {}
    creators = [node for node in group if node.network_external is False and _network_of(_stated(node, "network_subnet"))]
    for node in group:
        address = _stated(node, "web_address")
        if not address:
            if behind_proxy:
                found.append(f"node {node.node_id} on {host} states no web_address: the proxy of that host reaches "
                             "each node's console at an address the node states, and none has a value in the code")
            continue
        parts = split_web_address(address)
        if parts is None:
            continue   # said by the node's own file (node_refusals): not two nodes' matter
        if parts[0] in seen:
            found.append(f"nodes {seen[parts[0]]} and {node.node_id} on {host} both state the address {parts[0]} "
                         "(web_address): Docker gives one address of a network to one container")
        seen.setdefault(parts[0], node.node_id)
        for creator in creators:
            if _stated(creator, "network") == _stated(node, "network") \
                    and ipaddress.ip_address(parts[0]) not in _network_of(creator.network_subnet):
                found.append(f"node {node.node_id} on {host} states web_address {address!r}, outside the subnet "
                             f"{creator.network_subnet} of the network {creator.network} node {creator.node_id} "
                             "creates and this one joins")
    return found


def compose_project(folder: str) -> str:
    """The Compose project a folder is when its file states no ``name:`` - its base name, as Compose
    writes one: lower case, and nothing but letters, digits, ``-`` and ``_``."""
    return re.sub(r"[^a-z0-9_-]", "", folder.rstrip("/").rsplit("/", 1)[-1].lower())


def _proxy_beside(host: str, group: list[Any], proxy: Any) -> list[str]:
    """What the proxy of a host must not share with the nodes it fronts."""
    found: list[str] = []
    for name, why in (("container", OWN_PER_NODE["container"]),
                      ("remote_dir", "the proxy's folder holds its own compose file and configuration")):
        value = _stated(proxy, name).rstrip("/")
        for node in group:
            if value and value == _stated(node, name).rstrip("/"):
                found.append(f"the proxy of {host} and node {node.node_id} both state {name} {value!r}: {why}")
    publish = _stated(proxy, "publish")
    for node in group:
        if publish and publish == _stated(node, "web_publish"):
            found.append(f"the proxy of {host} and node {node.node_id} both publish {publish!r} "
                         f"(publish, web_publish): {OWN_PER_NODE['web_publish']}")
        # The proxy's file names its project after its container; a node's file names none and is its
        # folder's base name. One name is one project: `docker compose stop` in either would stop both.
        if _stated(proxy, "container") and compose_project(_stated(node, "remote_dir")) == \
                compose_project(_stated(proxy, "container")):
            found.append(f"the proxy of {host} is the Compose project {compose_project(proxy.container)!r} (its "
                         f"container's name), and so is node {node.node_id}'s folder {node.remote_dir}: "
                         "`docker compose stop` in one would stop both - give the proxy's container another name")
    networks = {_stated(node, "network") for node in group}
    if len(networks) > 1:
        found.append(f"the nodes on {host} state different networks ({', '.join(sorted(networks))}): the proxy "
                     "joins the one Docker network its nodes share, and reaches each at its web_address there")
    return found


def _one_line(lines: list[str], pattern: str, what: str, *, start: int = 0) -> tuple[int, re.Match]:
    hits = [(index, match) for index in range(start, len(lines))
            if (match := re.match(pattern, lines[index].rstrip("\r\n")))]
    if len(hits) != 1:
        raise NodeComposeRefused(f"the runtime compose file has {len(hits)} {what}; a node's file is written by "
                                 "changing exactly one. Nothing was written.")
    return hits[0]


def render(template: str, node: Any, *, behind_proxy: bool = False) -> str:
    """*template* (the runtime compose file) with the lines that are a node's own set from *node*.

    Every other line is kept as it is, comments included. Refused, naming them, when the node leaves a
    field out - and when the template does not have exactly one of a line this changes: a template that
    moved on is not guessed at.

    *behind_proxy*: the node's host has a reverse proxy (``worker_proxy[]``). The node then states
    ``web_address`` and its container is pinned to it; a node that states no ``web_publish`` publishes
    no host port. ``reports_dir`` / ``sla_dir``, where stated, are mounted over the node's own
    ``runtime/reports`` and ``runtime/sla`` - with a proxy or without one.
    """
    left = missing(node, behind_proxy=behind_proxy)
    if left:
        raise NodeComposeRefused(f"node {node.node_id} states no {', '.join(left)} in config.json (worker[]): its "
                                 "compose file is written from them, and none has a value in the code. Nothing "
                                 "was written.")
    lines = template.splitlines(keepends=True)

    def ending(index: int) -> str:
        return lines[index][len(lines[index].rstrip("\r\n")):] or "\n"

    at, match = _one_line(lines, r"^(\s*container_name:\s*)\S+\s*$", "container_name: lines")
    lines[at] = f"{match[1]}{node.container}{ending(at)}"

    ports, ports_match = _one_line(lines, r"^(\s*)ports:\s*$", "ports: keys")
    at, match = _one_line(lines, r"""^(\s*-\s*)["']?(?:[\d.]+:)?\d+:(\d+)["']?\s*$""", "published ports",
                          start=ports + 1)
    wrong = node_refusals(node, published_port=int(match[2]))
    if wrong:
        raise NodeComposeRefused("config.json (worker[]): " + "; ".join(wrong) + ". Nothing was written.")
    if _stated(node, "web_publish"):
        lines[at] = f'{match[1]}"{node.web_publish}:{match[2]}"{ending(at)}'
    else:
        # Behind the proxy, and no web_publish stated: the console is reached over the Docker network.
        lines[ports:at + 1] = [f"{ports_match[1]}# No host port: this node states no web_publish, and its console is "
                               f"reached through the host's proxy at {node.web_address}.{ending(ports)}"]

    at, match = _one_line(lines, rf"^(\s*-\s*)\S+:{re.escape(UNLOCK_MOUNT)}\s*$", f"mounts at {UNLOCK_MOUNT}")
    lines[at] = f"{match[1]}{node.unlock_dir}:{UNLOCK_MOUNT}{ending(at)}"

    pages = [(name, place) for name, place in SHARED_BY_NODES.items() if _stated(node, name)]
    if pages:
        # Over the node's own runtime/: Docker mounts the deeper path last, so these two folders are the
        # stated ones and every other file of runtime/ stays this node's.
        at, match = _one_line(lines, r"^(\s*-\s*)\./runtime:(/\S+)/runtime\s*$", "binds of ./runtime")
        lines[at + 1:at + 1] = [f"{match[1]}{_stated(node, name).rstrip('/')}:{match[2]}/{place}{ending(at)}"
                                for name, place in pages]

    if _stated(node, "web_address"):
        at, match = _one_line(lines, r"^(\s*)volumes:\s*$", "volumes: keys")
        # One level of the file's own indent: what the first line under `volumes:` is in by.
        below = re.match(r"^(\s*)", lines[at + 1])[1] if at + 1 < len(lines) else ""
        step = below[len(match[1]):] if len(below) > len(match[1]) else "  "
        address = split_web_address(node.web_address)[0]
        # `${NAME-address}`, not `${NAME:-address}`: the address stands while the variable is unset, and a
        # one-off run of this service - which sets it to nothing - gets no pinned address at all
        # (``worker_unlock.NODE_ADDRESS_VARIABLE``). With `:-` nothing would read as unset, and the one-off
        # would ask for the address its own node's container holds.
        lines[at:at] = [f"{match[1]}# Pinned: the host's proxy reaches this node's console at this address.{ending(at)}",
                        f"{match[1]}networks:{ending(at)}",
                        f"{match[1]}{step}default:{ending(at)}",
                        f"{match[1]}{step}{step}ipv4_address: ${{{NODE_ADDRESS_VARIABLE}-{address}}}{ending(at)}"]

    networks, _ = _one_line(lines, r"^networks:\s*$", "top-level networks: keys")
    at, match = _one_line(lines, r"^(\s+name:\s*)\S+\s*$", "network name: lines", start=networks + 1)
    lines[at] = f"{match[1]}{node.network}{ending(at)}"
    if any(re.match(r"^\s+external:\s*true\s*$", line.rstrip("\r\n")) for line in lines[networks + 1:]):
        # A template that is a node's file already - the estate's worker, sealed, on a network Docker holds
        # (2026-12-22): it joins its network, and there is no subnet in it to set or take out.
        if not node.network_external:
            raise NodeComposeRefused(f"node {node.node_id} states network_external false - its file creates the "
                                     f"network {node.network} - and the compose file it is written from joins a "
                                     "network that exists (external: true). Nothing was written.")
        return "".join(lines)
    ipam, ipam_match = _one_line(lines, r"^(\s+)ipam:\s*$", "ipam: keys", start=networks + 1)
    subnet, subnet_match = _one_line(lines, r"^(\s+-\s*subnet:\s*)\S+\s*$", "subnet: lines", start=ipam + 1)
    if node.network_external:
        # A network another node's file creates: joined, never created a second time with the same subnet.
        lines[ipam:subnet + 1] = [f"{ipam_match[1]}external: true{ending(ipam)}"]
    else:
        lines[subnet] = f"{subnet_match[1]}{node.network_subnet}{ending(subnet)}"
    return "".join(lines)


__all__ = ["BEHIND_PROXY", "FIELDS", "NodeComposeRefused", "OWN_PER_NODE", "PROXY_REPLACES", "SHARED_BY_NODES",
           "UNLOCK_MOUNT", "collisions", "compose_project", "missing", "node_refusals", "render",
           "split_web_address"]
