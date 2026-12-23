"""One address in front of two nodes' consoles: what the console and the proxy agree on (2.7.0.20).

Two nodes are two containers on one host, each serving its own console, and people keep one address:
a small reverse proxy holds the host's port and sends them to the node that holds the scheduler lease
(the operator's D6, 2026-12-22). Two things must then be true of the console itself, and this module is
the part of both with no socket, no store and no file in it:

**The console says whether its node schedules** - :data:`HEALTH_PATH`, one word and a status, with no
login: ``200`` for the lease holder, ``503`` for a node that stands by or cannot read the store. It is
what the proxy asks each node, so a proxy that follows it never sends a person to a node that stands
by. Nothing else is in the answer: it is asked without a session, by anything that reaches the port.

**The client's address is the proxy's word, and only the proxy's.** Behind a proxy every TCP peer is
the proxy, and the console's per-address login limit (``web_login_attempts``) would refuse the whole
office after one person's wrong passwords. So the proxy states the client's address in
:data:`FORWARDED_HEADER` - and that header is believed **from the proxy's own address alone**
(:func:`client_address`). The address is a stated field, ``web.proxy_address`` of
``webhost_config.json``; the code holds no value for it, and a console that states none never reads
the header. Anybody else who sends it is asking to be counted as somebody else: a way round the
limit, and a way to have a colleague's address refused. Their header is ignored, not refused - the
request is theirs, under the address they really came from.
"""

from __future__ import annotations

import ipaddress
from typing import Any, Iterable

from dbabrain.lib import errors

#: Where the console answers whether its node holds the scheduler lease. Outside the console's own
#: mount on purpose: the proxy's check is written on another machine, from another file, and must not
#: depend on what a node calls its console (``web.mount``).
HEALTH_PATH = "/health"

#: The three answers of the health path, each the whole body. Only the first is a 200.
HOLDER, STANDBY, UNKNOWN = "holder", "standby", "unknown"

#: The header the proxy states the client's address in. The proxy *sets* it - whatever a client sent
#: under that name is replaced - and the console reads its last value only, so neither side depends on
#: the other getting it right.
FORWARDED_HEADER = "X-Forwarded-For"

#: The field of the ``web`` block of ``webhost_config.json`` that states the proxy's address.
PROXY_ADDRESS_FIELD = "proxy_address"


class ProxyAddressInvalid(errors.InvalidConfig):
    """``web.proxy_address`` states something that is not one address."""


def _address(value: Any) -> str | None:
    """``value`` as one IP address in its plain form; ``None`` when it is not one.

    An IPv4 address a dual-stack socket reports as ``::ffff:a.b.c.d`` is that IPv4 address: the two
    spellings of one peer must compare equal, or a listener's address family decides who is believed."""
    try:
        parsed = ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return None
    mapped = getattr(parsed, "ipv4_mapped", None)
    return str(mapped or parsed)


def parse_proxy_address(value: Any, *, source: str) -> str:
    """The proxy's address as the ``web`` block states it; ``""`` when it states none.

    One address, written as an address. A host name would be believed for whatever it resolves to
    today, and a network (``172.30.240.0/24``) for every container on it - each is a wider trust than
    "the proxy alone", so each is refused by name rather than read as something narrower."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return ""
    found = _address(value) if isinstance(value, str) else None
    if found is None:
        raise ProxyAddressInvalid(
            f"{source}: web.{PROXY_ADDRESS_FIELD} must be one IP address - the reverse proxy's own, the only "
            f"address a forwarded client address ({FORWARDED_HEADER}) is believed from; got {value!r}. A host "
            "name or a network is a wider trust than one proxy and is not read as one.")
    return found


def client_address(peer: Any, forwarded: Iterable[str] | str | None, proxy_address: str) -> str:
    """The address a request is counted under: its TCP peer, unless that peer is the proxy.

    ``forwarded`` is every value of :data:`FORWARDED_HEADER` the request carried, in order. It is read
    only when ``peer`` is ``proxy_address`` - and then only its **last** address, the one the proxy
    itself wrote: anything before it came with the request and is a client's claim. A header that ends
    in something that is no address is not believed either; the request then counts under the peer,
    which is the proxy - the safe side, never a guess.
    """
    peer_text = str(peer or "").strip()
    if not proxy_address or _address(peer_text) != proxy_address:
        return peer_text
    values = [forwarded] if isinstance(forwarded, str) else list(forwarded or ())
    last = ",".join(str(one) for one in values).rsplit(",", 1)[-1]
    return _address(last) or peer_text


__all__ = ["FORWARDED_HEADER", "HEALTH_PATH", "HOLDER", "PROXY_ADDRESS_FIELD", "ProxyAddressInvalid", "STANDBY",
           "UNKNOWN", "client_address", "parse_proxy_address"]
