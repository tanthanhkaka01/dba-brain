"""Resolve how ``sre`` reaches an Ubuntu host - never reach it here.

``create-db-docker`` and ``move-db-docker`` run in ``common.cli`` since 0.23.0 and read nothing:
they take a host, a port, a username and a resolved password or key path. This module is the
``sre`` half that turns what the operator named - a ``--remote-password-ref``, or a target in
``db_instances.json`` - into that login. The SSH password is resolved like every other dbabrain
secret: an explicit value wins, otherwise a ``password_ref`` decrypted from the encrypted secret
store with ``--key``/``--key-base64`` (or ``DBABRAIN_SECRET_KEY``). The SSH connection itself is
:mod:`dbabrain.common.docker_db.remote_host`.
"""

from __future__ import annotations

from dbabrain.lib import errors
from pathlib import Path

from dbabrain.lib.data_sources import resolve_ssh_key, resolve_ssh_password, ssh_login
from dbabrain.lib.secret_value import SecretValueError
from dbabrain.lib.ssh_errors import SshError


class RemoteHostError(errors.OperationFailed):
    """The login for a host could not be resolved from what the operator gave."""


__all__ = ["RemoteHostError", "require_ref_of_host", "resolve_remote_ssh_password", "resolve_ssh_key", "resolve_ubuntu_login"]


def resolve_remote_ssh_password(
    *,
    password: str | None,
    password_ref: str | None,
    password_env: str | None = None,
    key: str | None = None,
    key_base64: str | None = None,
    data_dir: str | Path | None = None,
) -> str:
    """Thin wrapper over :func:`dbabrain.lib.data_sources.resolve_ssh_password` (kept for callers that
    import it from here). Password resolution is a read of the encrypted store, so it lives with the data folder's
    one reader and every app shares it."""
    try:
        return resolve_ssh_password(
            password=password, password_ref=password_ref, password_env=password_env,
            key=key, key_base64=key_base64, data_dir=data_dir,
        )
    except SshError as exc:
        raise RemoteHostError(str(exc)) from exc


def require_ref_of_host(host: str, password_ref: str | None, *, data_dir=None, by_key: bool = False) -> None:
    """Refuse to send a stored login to a host it is not the login of (2.7.0.63, ORD 572 N-13).

    ``create-db-docker`` signs in where it is told with the secret it is told - right for an operator at a shell, who
    holds the store anyway. Over Telegram it is asked by anybody at the command's level: a host of their own and the
    ref of the estate's most powerful login, and that password was sent to them. A password typed for the occasion
    goes wherever it is meant to; a stored one goes to the host whose inventory record names its login."""
    ref = str(password_ref or "").strip()
    if by_key:
        raise RemoteHostError("a stored SSH key is not used for a host named in a chat - run this on the master.")
    if not ref:
        return
    from dbabrain.lib.cmd_access import resolve_cmd_access, resolve_cmd_credential, resolve_platform
    from dbabrain.lib.data_sources import load_remote_credentials, resolve_target_instance

    try:
        instance = resolve_target_instance(str(host or "").strip(), data_dir=data_dir)
        block = resolve_cmd_access(instance, platform=resolve_platform(instance), host=str(instance.get("ip") or ""))
        credential = resolve_cmd_credential(block, load_remote_credentials(data_dir)) or {}
    except Exception as exc:  # noqa: BLE001 - whatever the record lacks, the ref is not shown to be this host's
        raise RemoteHostError(f"a stored password is sent only to a host of the inventory: {host} ({exc}). Type the "
                              "password for a host that is not in it.") from None
    address = str(block.get("host") or instance.get("ip") or "").strip().lower()
    if str(host).strip().lower() not in {address, str(instance.get("ip") or "").strip().lower(),
                                         str(instance.get("server_id") or "").strip().lower()}:
        raise RemoteHostError(f"{host} is not the address the inventory reaches that host at ({address}).")
    if ref not in {str(value) for name, value in credential.items() if name.endswith("password_ref")}:
        raise RemoteHostError(f"the stored password named is not the login of {host} in the inventory - it is not sent there.")


def resolve_ubuntu_login(target: str, *, data_dir=None) -> dict:
    """The ``ssh_login`` object for a machine ``db_instances.json`` already describes.

    The ``--remote-host/--remote-user/--remote-password-ref`` triple exists for a host that is
    not in the inventory yet — which is the normal case when *creating* an instance on a fresh
    VM. Operating on a host that already runs dbabrain containers is the opposite case: the
    ``cmd_access`` block and its credential are there, and asking an operator to retype them is
    how two spellings of the same host end up in two runbooks.

    Resolution is the same three steps ``host_ops.resolve_host`` takes, out of the same files —
    ``data_sources`` for the record and the credentials, ``lib.cmd_access`` for what the block
    means — rather than a call into ``host_ops``, because an app does not import ``common``.
    Nothing here is a second interpretation of the block: the rules live in ``lib``, and both
    callers ask them. The password or the key path is resolved by ``lib.data_sources.ssh_login``,
    the same resolution a session would make (held to it by a test), and the result goes to
    ``common.cli move-db-docker`` in its request: that command reads nothing (0.23.0).
    """
    from dbabrain.lib.data_sources import load_remote_credentials, resolve_target_instance
    from dbabrain.lib.cmd_access import resolve_cmd_access, resolve_cmd_credential, resolve_platform
    from dbabrain.lib import stated_facts

    text = str(target or "").strip()
    if not text:
        raise RemoteHostError("a target is required (a server_id or an ip from db_instances.json).")
    try:
        instance = resolve_target_instance(text, data_dir=data_dir)
        # Its platform and SSH's auth_type are stated, never guessed (rules R50).
        stated_facts.require_instance_facts(instance, facts=stated_facts.HOST_FACTS)
        platform = resolve_platform(instance)
        block = resolve_cmd_access(instance, platform=platform, host=str(instance.get("ip") or ""))
        credential = resolve_cmd_credential(block, load_remote_credentials(data_dir))
    except Exception as exc:  # noqa: BLE001 - every failure here is "cannot reach that host"
        raise RemoteHostError(f"{text}: {exc}") from exc

    if not block or not block.get("enabled", True):
        raise RemoteHostError(
            f"{text} has no usable cmd_access block in db_instances.json, so there is no way to "
            "reach the host. Add one (method ssh plus a credential_name)."
        )
    if platform == "windows" or str(block.get("method") or "") != "ssh":
        method = block.get("method") or "nothing"
        raise RemoteHostError(
            f"{text} is reached by {method} on {platform or 'an unknown platform'}; this needs an "
            "SSH-reachable Linux host, because docker and compose run there."
        )
    try:
        login = ssh_login(block, credential, data_dir=data_dir, default_host=text)
    except (SshError, SecretValueError) as exc:
        raise RemoteHostError(f"{text}: {exc}") from exc
    return {**login, "host": login["host"] or text}
