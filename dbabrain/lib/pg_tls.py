"""Whether a PostgreSQL connection is encrypted, and what it costs to ask - one rule for the store and for a target.

``sslmode`` is libpq's. pg8000 takes an ``ssl_context`` instead: ``False`` is a plain socket, ``None`` asks the server
for TLS and goes on without where it offers none, a context insists on it.

Why the answer is kept: with ``None`` pg8000 makes a context of its own for every connection, and making one reads the
machine's whole list of certificate authorities - 20 of the 26 ms of CPU a connection took on a worker that opens thirty
a second, for a context that then checks no certificate, against a server that offered no TLS. So the first connection
of a process asks the driver's way, and the ones after it are opened as that one was.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from dbabrain.lib import errors

DISABLE = "disable"
#: TLS where the server offers it, a plain socket where it does not; nothing is checked either way. ``allow`` differs
#: in libpq by which it tries first, which the driver cannot.
OPPORTUNISTIC = ("allow", "prefer")
REQUIRE = "require"
VERIFIED = ("verify-ca", "verify-full")
SSLMODES = (DISABLE, *OPPORTUNISTIC, REQUIRE, *VERIFIED)

#: Whether the server at (host, port) took TLS when this process first connected to it.
_OFFERED: dict[tuple[str, int], bool] = {}


@lru_cache(maxsize=1)
def _unchecked() -> Any:
    """A context that encrypts and checks nothing, so it reads no list of authorities. One for the process."""
    import ssl

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def context_for(sslmode: str) -> Any:
    """pg8000's ``ssl_context`` for ``sslmode``: ``False``, ``None`` or a context (see the module).

    ``verify-ca`` checks the chain against the system's trust store (``SSL_CERT_FILE`` names another bundle),
    ``verify-full`` the chain and that the name is the host's. Read anew each time: a bundle that was renewed counts
    from the next connection.
    """
    mode = str(sslmode or "prefer").strip().lower()
    if mode not in SSLMODES:
        raise errors.InvalidConfig(f"sslmode {sslmode!r} is not one of {', '.join(SSLMODES)}")
    if mode == DISABLE:
        return False
    if mode in OPPORTUNISTIC:
        return None
    if mode == REQUIRE:
        return _unchecked()
    import ssl

    context = ssl.create_default_context()
    context.check_hostname = mode == "verify-full"
    return context


def connect(dbapi: Any, *, host: str, port: int, sslmode: str = "prefer", **given: Any) -> Any:
    """``dbapi.connect`` as ``sslmode`` says. A server that no longer answers as it first did fails that one connection;
    the next asks again."""
    context = context_for(sslmode)
    if context is not None:
        return dbapi.connect(host=host, port=port, ssl_context=context, **given)
    place = (str(host), int(port))
    offered = _OFFERED.get(place)
    if offered is None:
        conn = dbapi.connect(host=host, port=port, ssl_context=None, **given)
        encrypted = _is_encrypted(conn)
        if encrypted is not None:
            _OFFERED[place] = encrypted
        return conn
    try:
        return dbapi.connect(host=host, port=port, ssl_context=_unchecked() if offered else False, **given)
    except Exception:
        _OFFERED.pop(place, None)
        raise


def _is_encrypted(conn: Any) -> bool | None:
    """Whether ``conn`` runs over TLS; ``None`` when the driver does not show its socket (``_usock``, pg8000 1.31)."""
    import ssl

    raw = getattr(conn, "_usock", None)
    return None if raw is None else isinstance(raw, ssl.SSLSocket)


def forget() -> None:
    """For the tests: a new process, as far as :func:`connect` can tell."""
    _OFFERED.clear()
