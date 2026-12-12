"""Ask an NTP server what time it is - this node's offset from a reference clock (2.1.0, 1.505).

The node's own clock cannot be the reference: the clock that went wrong on 2026-12-03 was dbabrain's
(Hyper-V set the worker back 58 s at 12:00Z, every day). So every instance's clock is judged against
NTP servers the configuration names (``config.json`` ``clock.reference``), and the node's offset from
them is measured, not assumed.

One SNTP request per server (RFC 4330: a 48-byte client packet, mode 3, version 4), the servers in
order until one answers. The offset is ``((t2 - t1) + (t3 - t4)) / 2`` - what to add to this node's
clock to read the reference's - and the round trip ``(t4 - t1) - (t3 - t2)``; half of it bounds the
error. A server answering "kiss of death" (stratum 0) or "unsynchronised" (leap 3) is not a reference.

Stdlib only; a ``common`` module (rules R04), called by ``metric_batch`` for an item that names its
reference.
"""

from __future__ import annotations

import socket
import struct
import time
from typing import Any

#: Seconds between the NTP era (1900-01-01) and the Unix epoch.
_NTP_EPOCH_DELTA = 2208988800
NTP_PORT = 123
DEFAULT_TIMEOUT_SECONDS = 2.0


def _to_ntp(seconds: float) -> bytes:
    whole = int(seconds) + _NTP_EPOCH_DELTA
    fraction = int((seconds - int(seconds)) * (1 << 32)) & 0xFFFFFFFF
    return struct.pack("!II", whole & 0xFFFFFFFF, fraction)


def _from_ntp(raw: bytes) -> float:
    whole, fraction = struct.unpack("!II", raw)
    return whole - _NTP_EPOCH_DELTA + fraction / float(1 << 32)


def _address(server: str) -> tuple[str, int]:
    text = str(server or "").strip()
    if text.startswith("[") and "]" in text:                       # [v6]:port
        host, _, rest = text[1:].partition("]")
        return host, int(rest.lstrip(":") or NTP_PORT)
    if text.count(":") == 1:
        host, port = text.split(":", 1)
        return host, int(port or NTP_PORT)
    return text, NTP_PORT


def parse_reply(reply: bytes, *, sent: float, received: float) -> dict[str, Any]:
    """The offset and round trip an SNTP reply gives, for a request sent at ``sent`` and its reply
    received at ``received`` (this node's clock, seconds since the epoch). Raises on a reply that is
    no reference."""
    if len(reply) < 48:
        raise ValueError(f"a {len(reply)}-byte reply is not an NTP packet")
    leap, mode, stratum = reply[0] >> 6, reply[0] & 0x07, reply[1]
    if mode not in (4, 5):
        raise ValueError(f"mode {mode} is not a server's answer")
    if stratum == 0:
        raise ValueError(f"kiss of death: {reply[12:16].decode('ascii', 'replace').strip()}")
    if leap == 3:
        raise ValueError("the server says its own clock is not synchronised")
    t2, t3 = _from_ntp(reply[32:40]), _from_ntp(reply[40:48])
    return {"offset_seconds": round(((t2 - sent) + (t3 - received)) / 2, 6),
            "round_trip_seconds": round(max((received - sent) - (t3 - t2), 0.0), 6),
            "stratum": int(stratum)}


def query(server: str, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
    """One SNTP exchange with ``server`` (``host`` or ``host:port``)."""
    host, port = _address(server)
    packet = bytearray(48)
    packet[0] = (0 << 6) | (4 << 3) | 3                      # no leap warning, version 4, client
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(max(0.2, float(timeout)))
        sent = time.time()
        packet[40:48] = _to_ntp(sent)
        sock.sendto(bytes(packet), (host, port))
        reply, _ = sock.recvfrom(512)
        received = time.time()
    if reply[24:32] != bytes(packet[40:48]):
        raise ValueError("the reply does not answer this request (its origin time differs)")
    return {"server": str(server), **parse_reply(reply, sent=sent, received=received)}


def first_answer(servers: list[str], *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
    """The first of ``servers`` that answers, in order - the nearest first, as the configuration lists
    them. ``tried`` names each one that did not and why; ``error`` is set when none answered."""
    tried: list[dict[str, str]] = []
    for server in [str(one).strip() for one in servers or [] if str(one or "").strip()]:
        try:
            return {**query(server, timeout=timeout), "tried": tried}
        except Exception as exc:  # noqa: BLE001 - the next server is asked
            tried.append({"server": server, "error": f"{type(exc).__name__}: {exc}"[:200]})
    return {"error": "no reference server answered" if tried else "no reference server named", "tried": tried}


__all__ = ["DEFAULT_TIMEOUT_SECONDS", "first_answer", "parse_reply", "query"]
