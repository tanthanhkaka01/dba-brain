"""Which login a SQL target ran with before it had to name one (2.7.0.28).

Pure: the targets' document and the inventory's records are handed over. It stood in ``lib.sql_task_catalog``, which
reads the data folder, and ``common.config_upgrade`` imported it from there (rule R09: a common module takes each fact as
a parameter). Read by the ``upgrade-config`` step ``stated-sql-target-login`` only - never to run a target.
"""

from __future__ import annotations

from typing import Any


# Marks "this server_id alone does not identify one instance". Stored in the loose credential
# index instead of a name, so the failure is reported as the ambiguity it is rather than as a
# missing credential the operator would go looking for.
_AMBIGUOUS_CREDENTIAL = "\x00ambiguous"


def _opt_str(value: Any) -> str:
    """JSON ``null`` -> ``""``, not the literal ``"None"``.

    ``str(item.get(key, ""))`` returns ``"None"`` when the key is present and null, which is
    what a bot-created target has for the fields the operator skipped. A target then carried
    ``instance_name == "None"``, and because that string is truthy,
    :func:`find_database_inventory` compared it against every real instance and matched none —
    the task failed at run time with "Target database not found ... /None" while its config
    looked fine. An absent value must stay absent.
    """
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"none", "null"} else text


def _server_id_from_instance(item: dict[str, Any]) -> str:
    ip = str(item.get("ip", "")).strip()
    if not ip:
        return ""
    return f"{str(item.get('site', '') or 'DB')}-{ip.replace('.', '-')}"


def state_target_logins(document: dict[str, Any], instances: list[dict[str, Any]]
                        ) -> tuple[list[dict[str, Any]], list[str]]:
    """Each ``sql_targets`` entry of ``document`` that names no ``credential_name`` given the login it ran with until
    2.7.0.28 - its instance's ``default_credential_name`` - written on the entry, where it is read from now on.
    ``(changes, conflicts)``: an entry whose instance names no login, or whose server_id runs several instances and
    the entry says not which, is a conflict, named - its login is the operator's to state."""
    defaults = load_default_credential_names(instances)
    changes: list[dict[str, Any]] = []
    conflicts: list[str] = []
    for item in document.get("sql_targets") or []:
        if not isinstance(item, dict) or _opt_str(item.get("credential_name")):
            continue
        where = f"sql_targets sql_id={item.get('sql_id')} target_no={item.get('target_no')}"
        login = defaults.get(_target_default_key(
            server_id=_opt_str(item.get("server_id")), db_type=_opt_str(item.get("db_type")),
            service_name=_opt_str(item.get("service_name")), instance_name=_opt_str(item.get("instance_name"))), "")
        if login == _AMBIGUOUS_CREDENTIAL:
            conflicts.append(f"{where}: {item.get('server_id')} runs more than one {item.get('db_type')} instance - "
                             "state instance_name and credential_name on the entry")
        elif not login:
            conflicts.append(f"{where}: names no credential_name and its instance states no "
                             "default_credential_name - state the login on the entry")
        else:
            item["credential_name"] = login
            changes.append({"where": where, "field": "credential_name",
                            "value": f"{login} (its instance's default_credential_name, the login it ran with)"})
    return changes, conflicts


def load_default_credential_names(instances: list[dict[str, Any]]) -> dict[tuple[str, str, str, str], str]:
    """Takes the already-read records: reading db_instances.json is common.data_sources' job. Read only to state
    each target's login once (:func:`state_target_logins`, 2.7.0.28) - never to run a target."""
    defaults: dict[tuple[str, str, str, str], str] = {}
    for item in instances or []:
        default_credential_name = str(item.get("default_credential_name") or "").strip()
        if not default_credential_name:
            continue
        key = _target_default_key(
            server_id=str(item.get("server_id") or _server_id_from_instance(item)),
            db_type=str(item.get("db_type", "")),
            service_name=str(item.get("service_name") or ""),
            instance_name=str(item.get("instance_name", "")),
        )
        defaults[key] = default_credential_name
        # A target that names only its server_id (everything /spbot_add_sql no longer asks for)
        # still has to find its credential. Index it a second time under an empty
        # service/instance, but only while that stays unambiguous: on a server running two
        # instances the operator has to say which one, and a guess would silently run the SQL
        # against the wrong database.
        loose = _target_default_key(
            server_id=key[0], db_type=key[1], service_name="", instance_name="",
        )
        if loose in defaults and defaults[loose] != default_credential_name:
            defaults[loose] = _AMBIGUOUS_CREDENTIAL
        else:
            defaults.setdefault(loose, default_credential_name)
    return defaults


def _target_default_key(*, server_id: str, db_type: str, service_name: str, instance_name: str) -> tuple[str, str, str, str]:
    return (
        server_id.strip(),
        db_type.strip().lower(),
        service_name.strip().lower(),
        instance_name.strip().lower(),
    )
