"""Where each stored password is sent: the addresses a ``password_ref`` serves, and those it did not serve before.

A record names a login by its ``password_ref``, and the node signs in with what the store holds under that name at whatever
address the record gives. So one record with a new ``ip`` and an old ``password_ref`` has the node hand a stored password to
another machine at its next metric pass, and no command runs that anybody would see. Sharing one login between
servers is ordinary, so nothing is refused; that it now goes somewhere new is said (2.9).

**An address is what the password meets on its way**, not the machine's alone: the port,
for another program answers there; the route a database is reached by - its host's own client, a bridge; and whether the
machine's certificate is checked, for without it whoever answers is given the password.

Pure: the two documents in, names out - never a value.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

#: ref -> address -> the servers it is used for there.
Served = dict[str, dict[str, set[str]]]


def _records(document: Any, section: str) -> list[dict[str, Any]]:
    rows = document.get(section) if isinstance(document, Mapping) else None
    return [row for row in rows or [] if isinstance(row, dict)]


def _block(record: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    block = record.get(name)
    return block if isinstance(block, Mapping) else {}


def _word(value: Any) -> str:
    return str(value if value is not None else "").strip().lower()


def _machine(host: Any, port: Any) -> str:
    return f"{_word(host)}:{_word(port)}" if _word(host) and _word(port) else _word(host)


def _database_address(record: Mapping[str, Any]) -> str:
    """Where a database login of this server goes: its machine and port, the route, the certificate where it is checked."""
    at = _machine(record.get("ip"), record.get("port"))
    route = _block(record, "sql_access")
    if at and _word(route.get("method")) == "host":
        at += f" through its host {_word(_block(record, 'cmd_access').get('host')) or _word(record.get('ip'))}"
    elif at and _word(route.get("bridge_url")):
        at += f" by the bridge {_word(route.get('bridge_url'))}"
    return at + (", its certificate checked" if at and record.get("sqlserver_tls_verify") is True
                 else ", never unencrypted" if at and record.get("sqlserver_encrypt") == "require" else "")


def _host_address(group: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    """Where a host login goes: the ``host`` its group states, with the port and the certificate of that host's block."""
    access = _block(record, "cmd_access")
    if _word(access.get("host")) != _word(group.get("host")):
        return _word(group.get("host"))  # a login is looked up by the block's host: this block does not send it
    at = _machine(group.get("host"), access.get("port"))
    checked = access.get("ssl") is True and access.get("cert_validation") is True
    return at + (", its certificate checked" if at and checked else "")


def served(instances: Any, users: Any) -> Served:
    """Every ``password_ref`` of ``users.json`` with the addresses it is sent to, by the server's record in the inventory."""
    record_of = {str(row.get("server_id") or ""): row for row in _records(instances, "db_instances")}
    found: Served = {}
    for section, where in (("database_credentials", lambda group, record: _database_address(record)),
                           ("remote_credentials", _host_address)):
        for group in _records(users, section):
            server_id = str(group.get("server_id") or "")
            address = where(group, record_of.get(server_id) or {})
            for login in _records(group, "credentials"):
                ref = str(login.get("password_ref") or "").strip()
                if ref and address:
                    found.setdefault(ref, {}).setdefault(address, set()).add(server_id)
    return found


def at_new_addresses(before: Served, after: Served, *, typed: Iterable[str] = ()) -> list[dict[str, str]]:
    """Each stored password that is now sent where it was not: ``password_ref``, ``server_id``, ``address`` and
    ``served_before`` (the servers and addresses it had, '' for a secret that served no server until now).

    ``typed``: the refs whose password came with the change itself - it was given for that address."""
    known = set(typed)
    return [{"password_ref": ref, "server_id": ", ".join(sorted(servers)), "address": address,
             "served_before": ", ".join(f"{server} ({at})" for at, names in sorted(before.get(ref, {}).items())
                                        for server in sorted(names))}
            for ref, addresses in sorted(after.items()) if ref not in known
            for address, servers in sorted(addresses.items()) if address not in before.get(ref, {})]


__all__ = ["Served", "at_new_addresses", "served"]
