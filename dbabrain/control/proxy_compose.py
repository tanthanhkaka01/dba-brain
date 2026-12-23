"""The reverse proxy in front of two nodes' consoles: its configuration and its compose file (2.7.0.20).

Two nodes are two containers on one host, each serving its own console (:mod:`dbabrain.control.node_compose`).
People keep **one** address: a small reverse proxy (HAProxy) holds the host's port and sends each request
to the node that holds the scheduler lease (the operator's D6, 2026-12-22). This module writes the two
files that proxy is - ``haproxy.cfg`` and its ``docker-compose.yml`` - from what ``config.json`` states,
and does nothing else: no file goes to a host and nothing is started, as with a node's compose file.

**What it is written from, and nothing in the code stands in for any of it:**

* the host's ``worker_proxy[]`` entry - ``container``, ``remote_dir``, ``image`` and ``image_digest``
  (the image pinned twice: a full version tag *and* the digest that version had), ``publish`` (the host
  port people open), ``check_seconds`` / ``check_fall`` / ``check_rise`` (how it asks each node whether
  it schedules), ``connect_timeout_seconds`` / ``idle_timeout_seconds``;
* each node's ``worker[]`` entry - ``web_address`` (where the proxy reaches that node's console) and the
  one ``network`` the nodes share, which the proxy joins;
* ``web.proxy_address`` of ``data/webhost_config.json`` - the proxy's own address on that network. It is
  the same fact the consoles read (:mod:`dbabrain.lib.web_proxy`): the one peer whose forwarded client
  address is believed. Stated once and read from there by both sides, the proxy is pinned to exactly the
  address the consoles trust - two fields for it would be two addresses the day one is edited.

**What the proxy does with it:**

* It asks every node the console's health path and sends people only to a node that answers ``200`` -
  the lease holder. Every server **starts down**: a proxy that has just started knows nothing, and must
  not send its first request to whichever node is listed first.
* **While nobody holds the lease it answers 503 and one plain sentence** (:data:`NOBODY_SCHEDULES`).
  Never a node that stands by: there is no backup server, no "last one standing" and no re-dispatch.
* It **sets** the forwarded header to the address the connection came from, so whatever a client sent
  under that name is gone before a console reads it.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Any, Iterable

from dbabrain.control import node_compose
from dbabrain.control.node_compose import _stated
from dbabrain.lib import web_proxy
from dbabrain.lib.sealed_tree import LOG_CAP

#: The fields of a ``worker_proxy[]`` entry both files are written from, in the order they are asked for.
FIELDS = ("container", "remote_dir", "image", "image_digest", "publish")
NUMBERS = ("check_seconds", "check_fall", "check_rise", "connect_timeout_seconds", "idle_timeout_seconds")

#: What the proxy answers, with a 503, while no node holds the scheduler lease. Plain text, one sentence
#: a person can act on; no node, host or version in it - it is said to whoever reaches the port.
NOBODY_SCHEDULES = ("The dbabrain console is not available right now: no node holds the scheduler lease. "
                    "It comes back by itself when a node takes the lease - try again shortly.")

#: Where the official image reads its configuration, and the name both files use for the proxy.
CONFIG_IN_CONTAINER = "/usr/local/etc/haproxy/haproxy.cfg"
CONFIG_FILE, COMPOSE_FILE = "haproxy.cfg", "docker-compose.yml"

_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
_SERVER_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
_PUBLISH = re.compile(r"^(?:(\d{1,3}(?:\.\d{1,3}){3}):)?(\d{1,5})$")


class ProxyComposeRefused(SystemExit):
    def __init__(self, message: str) -> None:
        super().__init__(f"ERROR: {message}")


def missing(proxy: Any) -> list[str]:
    """The fields the ``worker_proxy[]`` entry leaves out. A number that is no whole number, or is below
    one, is not stated: zero seconds between checks or a node taken after no answer is no setting."""
    left = [name for name in FIELDS if not _stated(proxy, name)]
    for name in NUMBERS:
        value = getattr(proxy, name, None)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            left.append(name)
    return left


def published_port(publish: str) -> int | None:
    """The port of ``publish`` - ``8080`` or ``127.0.0.1:8080``; ``None`` for anything else."""
    match = _PUBLISH.match(str(publish or "").strip())
    if not match or not 1 <= int(match[2]) <= 65535:
        return None
    if match[1]:
        try:
            ipaddress.IPv4Address(match[1])
        except ValueError:
            return None
    return int(match[2])


def refusals(proxy: Any, nodes: Iterable[Any], proxy_address: str) -> list[str]:
    """Everything that stops the proxy of one host being written - one sentence each; empty when nothing does.

    *nodes* are the ``worker[]`` entries on the proxy's host; *proxy_address* is ``web.proxy_address`` as
    the consoles read it (``""`` when the file states none).
    """
    nodes = list(nodes)
    host = _stated(proxy, "host")
    found: list[str] = []
    left = missing(proxy)
    if left:
        found.append(f"the proxy of {host} states no {', '.join(left)} in config.json (worker_proxy[]): its files "
                     "are written from them, each a whole number of one or more where it counts, and none has a "
                     "value in the code")
    image, digest = _stated(proxy, "image"), _stated(proxy, "image_digest")
    tag = image.rsplit(":", 1)[1] if ":" in image.rsplit("/", 1)[-1] else ""
    if image and ("@" in image or not tag or tag == "latest" or not any(char.isdigit() for char in tag)):
        found.append(f"the proxy of {host} states image {image!r}: an image is pinned by a version tag "
                     "(haproxy:3.2.4-alpine) - not latest, not a name alone - and its digest goes in image_digest")
    if digest and not _DIGEST.match(digest):
        found.append(f"the proxy of {host} states image_digest {digest!r}: it is the digest that version of the "
                     "image has, sha256: and 64 hex digits - a tag alone is whatever was last pushed under it")
    publish = _stated(proxy, "publish")
    if publish and published_port(publish) is None:
        found.append(f"the proxy of {host} states publish {publish!r}: it is the host side of the port people "
                     "open, 8080 or 127.0.0.1:8080")
    remote_dir = _stated(proxy, "remote_dir")
    if remote_dir and not remote_dir.startswith("/"):
        found.append(f"the proxy of {host} states remote_dir {remote_dir!r}: a full path on the host")

    if not nodes:
        found.append(f"config.json names no worker node on {host} (worker[]): a proxy fronts the nodes of its host")
    for node in nodes:
        if not _SERVER_NAME.match(_stated(node, "node_id")):
            found.append(f"node {node.node_id!r} on {host} cannot be named in the proxy's configuration: a server "
                         "name there is letters, digits, '.', '-' and '_'")
    stated = {node.node_id: node_compose.split_web_address(_stated(node, "web_address")) for node in nodes}
    for node_id, parts in stated.items():
        if parts is None:
            found.append(f"node {node_id} on {host} states no web_address the proxy can reach (its own IPv4 address "
                         "on the Docker network and the console's port, like 172.30.240.11:8080)")
    networks = sorted({_stated(node, "network") for node in nodes})
    if nodes and networks == [""]:
        found.append(f"the nodes on {host} state no network: the proxy joins the Docker network its nodes share")
    elif len(networks) > 1:
        found.append(f"the nodes on {host} state different networks ({', '.join(name or 'none' for name in networks)}"
                     "): the proxy joins the one Docker network its nodes share")

    if not proxy_address:
        found.append(f"webhost_config.json states no web.{web_proxy.PROXY_ADDRESS_FIELD}: it is the proxy's own "
                     "address on the nodes' Docker network - the proxy is pinned to it, and it is the one peer "
                     "whose forwarded client address the consoles believe. Without it every person behind the "
                     "proxy is counted as one address, and one person's wrong passwords refuse everybody")
    else:
        taken = [node_id for node_id, parts in stated.items() if parts and parts[0] == proxy_address]
        if taken:
            found.append(f"web.{web_proxy.PROXY_ADDRESS_FIELD} {proxy_address} is node {', '.join(taken)}'s own "
                         "address (web_address): that node would be believed about anybody's address")
        for node in nodes:
            subnet = _stated(node, "network_subnet")
            if node.network_external is False and subnet:
                try:
                    inside = ipaddress.ip_address(proxy_address) in ipaddress.ip_network(subnet, strict=False)
                except ValueError:
                    continue
                if not inside:
                    found.append(f"web.{web_proxy.PROXY_ADDRESS_FIELD} {proxy_address} is outside the subnet {subnet} "
                                 f"of the network {node.network} (node {node.node_id} creates it): the proxy joins "
                                 "that network and has no address outside it")
    return found


def _checked(proxy: Any, nodes: Iterable[Any], proxy_address: str) -> list[Any]:
    nodes = list(nodes)
    found = refusals(proxy, nodes, proxy_address)
    if found:
        raise ProxyComposeRefused("; ".join(found) + ". Nothing was written.")
    return nodes


def render_config(proxy: Any, nodes: Iterable[Any], proxy_address: str) -> str:
    """``haproxy.cfg`` for the proxy of one host, from its ``worker_proxy[]`` entry and its nodes."""
    nodes = _checked(proxy, nodes, proxy_address)
    port = published_port(proxy.publish)
    servers = "\n".join(f"    server {node.node_id} {node.web_address}" for node in nodes)
    return f"""# Written by `dbabrain control proxy-compose` from config.json (worker_proxy[], worker[]) - edit the
# fields and write it again; a line changed here is lost at the next writing.
#
# One address in front of the consoles of the nodes on {proxy.host}. People are sent to the node that
# holds the scheduler lease - the one that answers 200 on {web_proxy.HEALTH_PATH} - and to no other node.

global
    log stdout format raw local0 info

defaults
    mode http
    log global
    option httplog
    timeout connect {proxy.connect_timeout_seconds}s
    timeout client {proxy.idle_timeout_seconds}s
    timeout server {proxy.idle_timeout_seconds}s

frontend console
    bind :{port}
    # The client's address is this proxy's word, and replaces whatever the request carried under that
    # name: the consoles count logins per address and believe this header from this proxy alone.
    http-request set-header {web_proxy.FORWARDED_HEADER} %[src]
    default_backend nodes

backend nodes
    # Asked of every node: 200 is the lease holder, 503 a node that stands by or cannot read the store.
    option httpchk
    http-check send meth GET uri {web_proxy.HEALTH_PATH}
    http-check expect status 200
    # Every server starts down and is taken only once it has answered 200 `rise` times in a row: a
    # proxy that has just started knows nothing, and must not send its first request to a node that
    # stands by. No server is a backup and nothing is re-dispatched - with no holder the answer is
    # the sentence below.
    default-server check inter {proxy.check_seconds}s fall {proxy.check_fall} rise {proxy.check_rise} init-state fully-down
{servers}
    http-error status 503 content-type "text/plain; charset=utf-8" string "{NOBODY_SCHEDULES}"
"""


def render_compose(proxy: Any, nodes: Iterable[Any], proxy_address: str) -> str:
    """The proxy's ``docker-compose.yml``: the pinned image, the host port, its address on the nodes' network."""
    nodes = _checked(proxy, nodes, proxy_address)
    port = published_port(proxy.publish)
    network = sorted({_stated(node, "network") for node in nodes})[0]
    return f"""# Written by `dbabrain control proxy-compose` from config.json (worker_proxy[], worker[]) and
# web.{web_proxy.PROXY_ADDRESS_FIELD} of webhost_config.json - edit the fields and write it again.
#
# The reverse proxy in front of the nodes on {proxy.host}. It joins the network the first node's compose
# file creates, so that node is up before this is.
name: {node_compose.compose_project(proxy.container)}

services:
  proxy:
    # Pinned twice: the version, and the digest that version had when it was chosen.
    image: {proxy.image}@{proxy.image_digest}
    container_name: {proxy.container}
    restart: unless-stopped
    read_only: true
    # A line for every request: Docker keeps the newest of them, never a log that grows until the disk is full.
    logging:
      driver: {LOG_CAP['driver']}
      options:
        max-size: "{LOG_CAP['max-size']}"
        max-file: "{LOG_CAP['max-file']}"
    ports:
      - "{proxy.publish}:{port}"
    volumes:
      - ./{CONFIG_FILE}:{CONFIG_IN_CONTAINER}:ro
    networks:
      default:
        # The one address the consoles believe a forwarded client address from (web.{web_proxy.PROXY_ADDRESS_FIELD}).
        ipv4_address: {proxy_address}

networks:
  default:
    name: {network}
    external: true
"""


__all__ = ["COMPOSE_FILE", "CONFIG_FILE", "CONFIG_IN_CONTAINER", "FIELDS", "NOBODY_SCHEDULES", "NUMBERS",
           "ProxyComposeRefused", "missing", "published_port", "refusals", "render_compose", "render_config"]
