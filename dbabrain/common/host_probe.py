"""What is a machine actually listening on — and what that rules in or out.

Written on 2026-08-19 because the same question had been answered three times by three throwaway
socket loops, each of which took its port list and its interpretation away with it. The standing
rule names this exact case: *"probing what a host listens on"* belongs in
``common`` with a CLI command, because a scratch script answers once and the next person rewrites
it and gets a different answer.

The answer that matters is rarely "is 5985 open". It is **what can dbabrain do with this host**, and
the three possible verdicts lead to three different follow-ups:

* ``manageable`` — SSH or WinRM answers, so a command can be run and ``check-secret`` can prove
  the login.
* ``interactive_only`` — RDP answers and neither management port does. The host is up and is
  administered by hand. ``192.0.2.235`` and ``.236`` are the two here: Windows Server 2003 ships
  no WinRM and cannot run the OpenSSH server, so this is not a misconfiguration to fix but a fact
  about the OS, and it is why both carry ``cmd_access: null`` and nine disabled ``OS_*`` codes.
* ``unreachable`` — nothing answered at all. ``192.0.2.136`` and ``.211`` are in this state:
  every port closed, which is what a decommissioned host looks like from here.

The distinction between the last two is the one a scratch script never draws, and it is the
difference between "the host is gone" and "there is no way in from a script".

**A closed port and a filtered one are the same answer here** and deliberately so: this reports
reachability, not a firewall audit. What it *can* tell apart is ``refused`` (the machine answered
"nothing is listening") from ``timeout`` (nothing answered at all), because on a host that is
otherwise up, a refusal means the service is off and a timeout means a filter — see the
``.235``/``.236`` finding, where 5985 was refused rather than dropped and that was the proof the
box itself was reachable.
"""

from __future__ import annotations

from dbabrain.lib import errors
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from dbabrain.lib.cmd_access import PLATFORM_WINDOWS
from dbabrain.lib.coerce import as_optional_int
from dbabrain.lib.target_profile import (
    TargetProfile, windows_management_transport_available,
)

__all__ = [
    "DEFAULT_PORTS",
    "HostProbeError",
    "PORT_NAMES",
    "probe",
    "probe_port",
]


class HostProbeError(errors.OperationFailed):
    """The probe could not be set up — a bad request or an unknown target."""


#: What each port means, so the answer reads as capabilities rather than as numbers. Only ports
#: this tool actually decides something from; a caller wanting others passes them explicitly.
PORT_NAMES: dict[int, str] = {
    22: "ssh",
    135: "msrpc",
    139: "netbios",
    445: "smb",
    1433: "sqlserver",
    1521: "oracle",
    3306: "mysql",
    3389: "rdp",
    5432: "postgresql",
    5985: "winrm",
    5986: "winrm-ssl",
}

#: The default sweep: both management transports, RDP (which separates "administered by hand" from
#: "gone"), the RPC/SMB pair that says a Windows box is alive even without WinRM, and the four
#: database ports. Small on purpose — this is a diagnosis, not a port scanner.
DEFAULT_PORTS: tuple[int, ...] = (22, 135, 445, 1433, 1521, 3306, 3389, 5432, 5985, 5986)

#: Ports that mean "a script can get in".
MANAGEMENT_PORTS = (22, 5985, 5986)

#: DCOM's endpoint mapper: a Windows host that answers here can be reached over WMI (2026-12-07).
WMI_PORT = 135

_MAX_PARALLEL = 16


def probe_port(host: str, port: int, timeout: float = 3.0) -> dict[str, Any]:
    """One port, with *why* it is not open when it is not.

    ``refused`` and ``timeout`` are kept apart because they mean opposite things about the machine:
    a refusal is the host answering that nothing listens there, a timeout is nothing answering at
    all. On ``192.0.2.236`` that distinction was the evidence — 5985 refused while 3389 accepted
    proved the box was up and simply has no WinRM, rather than being firewalled or down.
    """
    started = time.monotonic()
    result: dict[str, Any] = {"port": int(port), "service": PORT_NAMES.get(int(port), "")}
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            result.update(open=True, state="open")
    except socket.timeout:
        result.update(open=False, state="timeout")
    except ConnectionRefusedError:
        result.update(open=False, state="refused")
    except OSError as exc:  # noqa: BLE001 - unresolvable/unreachable are one answer: not open.
        result.update(open=False, state="error", detail=str(exc)[:120])
    result["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    return result


def probe(request: dict[str, Any]) -> dict[str, Any]:
    """Probe one host and say what dbabrain can do with it.

    The request is a JSON object, like every other command here::

        {"host": "192.0.2.236",         // the machine; nothing is read to find it
         "os": "Windows Server 2003",     // optional, and it changes the verdict — see _verdict
         "ports": [22, 5985, 3389],       // default: DEFAULT_PORTS
         "timeout_seconds": 3}

    **This module reads no file, and since 0.24.0 nothing above it does either** (rules R09). The
    inventory record it used to be handed - resolved from a bare ``target`` by ``common/cli.py`` - is
    gone: an app holding a server_id states the address and the OS in the request
    (``lib.data_sources.request_fill``), so this is a pure function of the request alone.
    """
    if not isinstance(request, dict):
        raise HostProbeError("request must be a JSON object.")

    host = str(request.get("host") or "").strip()
    server_id = str(request.get("target") or "").strip() or host
    profile = TargetProfile.from_json(request)
    if not host:
        raise HostProbeError('give a "host" (an ip or hostname) - the caller states the address.')

    ports = request.get("ports") or DEFAULT_PORTS
    if not isinstance(ports, (list, tuple)):
        raise HostProbeError('"ports" must be a list of port numbers.')
    resolved_ports = []
    for value in ports:
        number = as_optional_int(value)
        if number is None or not 1 <= number <= 65535:
            raise HostProbeError(f"not a port number: {value!r}")
        resolved_ports.append(number)

    timeout = float(request.get("timeout_seconds") or 3.0)
    # Sequentially this is ten timeouts on a dead host — over half a minute to learn nothing.
    with ThreadPoolExecutor(max_workers=min(_MAX_PARALLEL, len(resolved_ports) or 1)) as pool:
        results = list(pool.map(lambda p: probe_port(host, p, timeout), resolved_ports))
    results.sort(key=lambda item: item["port"])

    open_ports = [item["port"] for item in results if item["open"]]
    management = [port for port in MANAGEMENT_PORTS if port in open_ports]
    verdict, detail = _verdict(profile, open_ports, management, results)
    return {
        "server_id": server_id,
        "host": host,
        "profile": profile.to_dict(),
        "verdict": verdict,
        "detail": detail,
        "management_ports": management,
        "open_ports": open_ports,
        "ports": results,
    }


def _verdict(
    profile: TargetProfile,
    open_ports: list[int],
    management: list[int],
    results: list[dict[str, Any]],
) -> tuple[str, str]:
    """What the open ports mean for dbabrain, in words an operator can act on.

    The OS matters to exactly one of these answers and it is the important one: *"WinRM is not
    listening"* invites somebody to go and enable it, which on Windows Server 2003 is an afternoon
    spent discovering it cannot be done. Saying so here is the difference.
    """
    if management:
        names = ", ".join(f"{PORT_NAMES.get(port, port)}:{port}" for port in management)
        return "manageable", f"a script can reach this host over {names}"

    if WMI_PORT in open_ports:
        # Since 2026-12-07 a Windows host with neither SSH nor WinRM - Windows Server 2003 among
        # them - is reached over WMI. 135 is the DCOM endpoint mapper: necessary, not sufficient,
        # because the call then moves to a dynamic RPC port and needs a local administrator.
        return "manageable", (
            "neither SSH nor WinRM answers, but msrpc:135 does: a script can reach this Windows "
            "host over WMI (cmd_access method wmi, cmd.exe, a local administrator named "
            "MACHINE\\user) if its dynamic RPC ports are open too"
        )

    if 3389 in open_ports:
        if profile.platform == PLATFORM_WINDOWS and not windows_management_transport_available(profile):
            return "interactive_only", (
                f"answers on RDP 3389 and no management port, and none is possible: "
                f"{profile.os_text or 'this Windows release'} ships no WinRM and cannot run the "
                "OpenSSH server, and the one transport left - WMI over DCOM 135 (cmd_access method "
                "wmi) - does not answer either. Enabling a service will not change that."
            )
        return "interactive_only", (
            "answers on RDP 3389 but neither SSH nor WinRM is listening — it is administered "
            "interactively, so no command can be run and no OS credential can be proven"
        )

    if open_ports:
        names = ", ".join(f"{PORT_NAMES.get(port, port)}:{port}" for port in open_ports)
        return "service_only", (
            f"reachable on {names} but on no management port, so the service can be used and the "
            "machine behind it cannot be operated on"
        )

    refused = [item["port"] for item in results if item["state"] == "refused"]
    if refused:
        return "unreachable", (
            "nothing is listening on any probed port, but the host answered (refused rather than "
            "dropped), so it is up"
        )
    return "unreachable", "nothing answered on any probed port — host down, filtered, or gone"
