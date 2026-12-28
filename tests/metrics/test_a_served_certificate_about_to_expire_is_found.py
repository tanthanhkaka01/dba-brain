"""A TLS certificate a listener serves, expired or about to, is found before its clients refuse it.

The operator, 2026-12-10: compare dbabrain with the well-known DB and OS metrics and SRE practice and
build what is missing. "Certificate expired" is among the commonest outages there is: on the day, every
TLS client of the endpoint - the database's encrypted connections, WinRM over HTTPS, an application's
front door - refuses it at once. OS_TCP_PORT_STATUS already shook hands with a `/tls` or `/https` port
and printed the certificate's end date; nothing compared it with today.

Both variants now grade it: expired, or within OS_CERT_WARN_DAYS (30), WARNING - never CRITICAL, as
every finding of the deeper probe. These tests stand a real TLS listener on 127.0.0.1 with a
certificate openssl makes, and run the bash and the PowerShell script against it. A certificate made
this second reads 10 days left in bash (whole seconds) and 9 in PowerShell (a fraction of a day
less): either is right.
"""

from __future__ import annotations

import datetime
import json
import re
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
OS_DIR = ROOT / "dbabrain" / "metrics" / "collectors" / "os"
LINUX = OS_DIR / "linux" / "009_os_tcp_port_status.sh"
WINDOWS = OS_DIR / "windows" / "009_os_tcp_port_status.ps1"
BASH = shutil.which("bash")
OPENSSL = shutil.which("openssl")
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")


@pytest.fixture
def listener(tmp_path):
    """A TLS listener on 127.0.0.1 whose certificate lasts `days`; yields a factory returning the port."""
    if not OPENSSL:
        pytest.skip("needs openssl")
    servers: list[socket.socket] = []

    def serve(days: int) -> int:
        key, cert = tmp_path / f"k{days}.pem", tmp_path / f"c{days}.pem"
        subprocess.run([OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
                        "-out", str(cert), "-days", str(days), "-subj", "/CN=localhost"],
                       check=True, capture_output=True, timeout=60)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(cert), str(key))
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(16)
        servers.append(server)

        def accept() -> None:
            while True:
                try:
                    connection, _ = server.accept()
                except OSError:
                    return
                threading.Thread(target=_shake, args=(context, connection), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        return server.getsockname()[1]

    yield serve
    for server in servers:
        server.close()


def _shake(context: ssl.SSLContext, connection: socket.socket) -> None:
    # The plain TCP probe connects and leaves without a handshake: that is not an error here.
    try:
        with context.wrap_socket(connection, server_side=True) as tls:
            tls.settimeout(5)
            tls.recv(1)
    except (OSError, ssl.SSLError):
        connection.close()


def _bash(port: int, **env: str) -> dict:
    if not BASH:
        pytest.skip("needs bash")
    environment = {**os.environ, "OS_TCP_PORTS": f"127.0.0.1:{port}/tls", "DBABRAIN_TARGET_HOST": "127.0.0.1", **env}
    done = subprocess.run([BASH, LINUX.as_posix()], capture_output=True, text=True, timeout=90, env=environment)
    return json.loads(done.stdout)[0]


def _powershell(port: int, **env: str) -> dict:
    if not POWERSHELL or sys.platform != "win32":
        pytest.skip("the Windows script reads a served certificate as Windows PowerShell does, on Windows")
    environment = {**os.environ, "OS_TCP_PORTS": f"127.0.0.1:{port}/tls", "DBABRAIN_TARGET_HOST": "127.0.0.1", **env}
    done = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                           str(WINDOWS)], capture_output=True, text=True, timeout=120, env=environment)
    rows = json.loads(done.stdout)
    return rows[0] if isinstance(rows, list) else rows


RUNNERS = {"linux": _bash, "windows": _powershell}


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_a_certificate_expiring_within_30_days_is_a_warning_and_says_how_many_are_left(listener, platform):
    row = RUNNERS[platform](listener(10))
    assert (row["metric_value"], row["status"]) == ("OPEN", "WARNING")
    assert re.search(r"cert_days_left=(9|10) \(under 30 days: renew it\)", row["message"]), row["message"]


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_a_certificate_with_a_year_left_is_ok(listener, platform):
    row = RUNNERS[platform](listener(400))
    assert row["status"] == "OK" and re.search(r"cert_days_left=(399|400)\b", row["message"]), row["message"]


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_an_expired_certificate_is_a_warning_and_says_since_when(listener, platform):
    later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=20)
    clock = {"linux": {"OS_NOW_EPOCH": str(int(later.timestamp()))},
             "windows": {"OS_NOW": later.strftime("%Y-%m-%dT%H:%M:%SZ")}}[platform]
    row = RUNNERS[platform](listener(10), **clock)
    assert row["status"] == "WARNING" and re.search(r"cert_expired (9|10) days ago", row["message"]), row["message"]


@pytest.mark.parametrize("platform", ["linux", "windows"])
def test_the_window_is_the_targets_own(listener, platform):
    row = RUNNERS[platform](listener(10), OS_CERT_WARN_DAYS="7")
    assert row["status"] == "OK" and re.search(r"cert_days_left=(9|10)\b", row["message"]), row["message"]


# -- a port whose protocol asks for TLS inside itself first ------------------------------------------------------------------------- #
# PostgreSQL's and MySQL's ports read `tls_failed` whatever certificate they had: neither answers a TLS hello sent at once.
MYSQL_HELLO = b"\x0a8.4.0\x00" + b"\x01\x00\x00\x00" + b"saltsalt" + b"\x00" + b"\xff\xff" + b"\x21\x02\x00\xff\xdf\x15" + b"\x00" * 23


@pytest.fixture
def database(tmp_path):
    """A listener on 127.0.0.1 that opens as ``kind`` does; every connection is served by itself."""
    if OPENSSL is None:
        pytest.skip("needs openssl")
    key, cert = tmp_path / "k.pem", tmp_path / "c.pem"
    subprocess.run([OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert), "-days", "400",
                    "-subj", "/CN=localhost"], check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert), str(key))
    servers: list[socket.socket] = []

    def one(kind: str, connection: socket.socket) -> None:
        try:
            connection.settimeout(8)
            if kind.startswith("postgres"):
                if connection.recv(8) != bytes([0, 0, 0, 8, 4, 0xD2, 0x16, 0x2F]):
                    connection.close()
                    return
                connection.sendall(b"N" if kind == "postgres off" else b"S")
                if kind == "postgres off":
                    connection.close()
                    return
            elif kind == "mysql":
                connection.sendall(len(MYSQL_HELLO).to_bytes(3, "little") + b"\x00" + MYSQL_HELLO)
                asked = b""
                while len(asked) < 36 and (more := connection.recv(36 - len(asked))):
                    asked += more
                if len(asked) != 36 or asked[3] != 1 or not int.from_bytes(asked[4:8], "little") & 0x0800:
                    connection.close()
                    return
            else:
                connection.recv(8)
                connection.sendall(b"-ERR unknown\r\n")
                connection.close()
                return
            _shake(context, connection)
        except OSError:
            connection.close()

    def serve(kind: str) -> int:
        server = socket.create_server(("127.0.0.1", 0))
        servers.append(server)

        def accept() -> None:
            while True:
                try:
                    connection, _ = server.accept()
                except OSError:
                    return
                threading.Thread(target=one, args=(kind, connection), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        return server.getsockname()[1]

    yield serve
    for server in servers:
        server.close()


@pytest.mark.parametrize("platform", ["bash", "powershell"])
@pytest.mark.parametrize("kind", ["postgres", "mysql"])
def test_a_databases_port_is_asked_as_its_own_clients_ask_and_its_certificate_read(database, kind, platform):
    row = (_bash if platform == "bash" else _powershell)(database(kind))
    assert row["status"] == "OK" and f"tls_ok, asked_as={kind}" in row["message"], row["message"]
    assert re.search(r"cert_days_left=(399|400)\b", row["message"]), row["message"]


@pytest.mark.parametrize("platform", ["bash", "powershell"])
@pytest.mark.parametrize("kind, said", [("postgres off", "not_a_tls_port: PostgreSQL answers that its TLS is off"),
                                        ("another", "answers neither TLS nor the way PostgreSQL and MySQL are asked for it")])
def test_a_port_that_has_no_tls_says_which_it_is_and_never_critical(database, kind, said, platform):
    row = (_bash if platform == "bash" else _powershell)(database(kind))
    assert row["status"] == "WARNING" and said in row["message"], row["message"]
