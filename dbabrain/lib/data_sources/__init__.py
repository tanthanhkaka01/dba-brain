"""The one reader of the ``data/`` folder — a package since 2026-08-15.

It became a package rather than growing to a thousand lines: ``metric_targets_config`` and
``target_resolve`` were separate modules doing the same job this one does — open a file under
``data/`` and answer a question about what is configured — and under the rule "an app does not
import ``common``" they had nowhere else to go. They are the same exemption, so they are the same
package; the alternative was three exemptions that each had to be argued again.

Submodules re-export through here, so ``from dbabrain.lib.data_sources import ...`` reaches
everything and no caller needs to know which file a lookup lives in.

Single entry point for loading dbabrain connection inputs from the local data folder.

Historically these inputs lived outside the tool, at the repository root
(``architecture/*_users.json``, ``architecture/database-inventory.json`` and
``secrets/secret_text.json``), split across one file per db_type plus
``remote_users.json`` and ``monitor_users.json``. They now live next to the rest
of the runtime inputs under ``data/``, consolidated into a single
``users.json`` (``database_credentials`` + ``remote_credentials`` + ``monitor_users``),
so the tool is self-contained and the data folder can be bind-mounted at runtime.

App modules import the loaders here instead of reaching to the repo root:

    from dbabrain.lib import data_sources
    secrets = data_sources.load_secret_text()
    inventory = data_sources.load_inventory()
    credentials = data_sources.load_all_credentials()

The database inventory is now derived
from ``data/db_instances.json``: ``load_inventory()`` reshapes each db instance
into the ``servers -> databases`` structure the SQL/Telegram resolvers expect,
so no architecture YAML file is required.
"""

from __future__ import annotations

from dbabrain.lib import errors
from functools import lru_cache
from pathlib import Path
from typing import Any

from dbabrain.lib.field_names import with_both_names
from dbabrain.lib.paths import DEFAULT_DATA_DIR, TOOL_ROOT  # noqa: F401 - one definition

from dbabrain.lib import secret_text as _secret_text
from dbabrain.lib.secret_text import ENCRYPTED_SECRET_TEXT_FILENAME
from dbabrain.lib.credential_files import load_credentials_file, load_remote_credentials_file
from dbabrain.lib.json_io import load_json_file
from dbabrain.lib.time_window import window_of
from dbabrain.lib.sql_target_logins import _server_id_from_instance  # noqa: F401 - one definition

# tools/dbabrain -> data

DB_INSTANCES_FILENAME = "db_instances.json"
# All user/credential records live in a single consolidated file. Database
# credentials (every db_type), remote OS credentials, and monitor users were
# previously split across "<db_type>_users.json", "remote_users.json" and
# "monitor_users.json"; they are now sections of one "users.json".
USERS_FILENAME = "users.json"
METRIC_DEFINITIONS_FILENAME = "metric_definitions.json"
TELEGRAM_GROUPS_FILENAME = "telegram_groups.json"
TELEGRAM_USERS_FILENAME = "telegram_users.json"
BACKUP_POLICY_FILENAME = "backup_policy.json"
RESTORE_DRILL_POLICY_FILENAME = "restore_drill_policy.json"
CAPACITY_POLICY_FILENAME = "capacity_policy.json"
RESTORE_CONFIG_FILENAME = "restore_config.json"
SQLSERVER_INSTANCE_POLICY_FILENAME = "sqlserver_instance_policy.json"
#: The lab-DB registry the SRE provisioner writes and the deploy merge reads. Spelled here
#: with the other data/ filenames so `control` and `sre` cannot disagree about it — they
#: had a copy each, which briefly made `control` import `sre`.
REGISTRY_FILENAME = "docker_db_connections.json"

# db_types that may appear in the "database_credentials" section. "postgres" is
# an alias for "postgresql".
CREDENTIAL_DB_TYPES: tuple[str, ...] = ("sqlserver", "oracle", "mysql", "postgresql")


def _resolve_data_dir(data_dir: str | Path | None) -> Path:
    return Path(data_dir) if data_dir else DEFAULT_DATA_DIR


def secret_text_path(data_dir: str | Path | None = None) -> Path:
    """Path to the encrypted secret-text file (no plaintext fallback)."""
    return _resolve_data_dir(data_dir) / ENCRYPTED_SECRET_TEXT_FILENAME


def users_path(data_dir: str | Path | None = None) -> Path:
    """Path to the consolidated users file (database + remote + monitor credentials)."""
    return _resolve_data_dir(data_dir) / USERS_FILENAME


def db_instances_path(data_dir: str | Path | None = None) -> Path:
    return _resolve_data_dir(data_dir) / DB_INSTANCES_FILENAME


def metric_definitions_path(data_dir: str | Path | None = None) -> Path:
    return _resolve_data_dir(data_dir) / METRIC_DEFINITIONS_FILENAME


def load_metric_definition_records(
    path: str | Path | None = None, *, data_dir: str | Path | None = None
) -> list[dict[str, Any]]:
    """The ``metrics`` list from ``metric_definitions.json`` — the one read of that file.

    Eight call sites across three apps used to read it, each with its own default path and its
    own ``json.loads``: metrics validated it, reports opened it four times for ``report_policy``
    and ``time_window`` fields, telegram opened it once to list metric codes. Four parses of one
    file are four chances to disagree about what a metric is, and two of them silently swallowed
    a decode error and carried on with an empty policy — which reads exactly like a metric with
    no policy configured.

    Missing file returns ``[]``: a report that cannot find the definitions should render without
    per-metric policy, not fail. A **malformed** one raises, because a truncated write is not the
    same fact as an absent file and must not be reported as one.

    ``path`` wins over ``data_dir`` so a caller with an explicit file (tests, a one-off run
    against another checkout) still gets exactly that file.
    """
    return load_metric_catalog(path, data_dir=data_dir)[0]


def load_metric_catalog(
    path: str | Path | None = None, *, data_dir: str | Path | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """``(records, collection)`` of ``metric_definitions.json`` in one read: :func:`load_metric_definition_records`
    and the file's ``collection`` block (``{}`` where it states none), for a reader that needs both."""
    source = Path(path) if path else metric_definitions_path(data_dir)
    if not source.exists():
        return [], {}
    data = load_json_file(source)
    records = data.get("metrics")
    if not isinstance(records, list):
        raise errors.InvalidConfig(f"metric_definitions.json must contain a 'metrics' list: {source}")
    collection = data.get("collection")
    return [item for item in records if isinstance(item, dict)], collection if isinstance(collection, dict) else {}


def telegram_groups_path(data_dir: str | Path | None = None) -> Path:
    return _resolve_data_dir(data_dir) / TELEGRAM_GROUPS_FILENAME


def telegram_users_path(data_dir: str | Path | None = None) -> Path:
    return _resolve_data_dir(data_dir) / TELEGRAM_USERS_FILENAME


def load_telegram_groups(
    path: str | Path | None = None, *, data_dir: str | Path | None = None, raw: bool = False
) -> list[dict[str, Any]]:
    """The ``telegram_groups`` records — the one read of ``telegram_groups.json``.

    The Telegram app owns this file and is the only thing that *writes* it. Reading it is a
    different question, and three components asked it: the app itself (permissions), and
    ``db.cli ops-status`` (which notify level goes to which chat).

    ``ops-status`` genuinely cannot ask the Telegram app: it exists to report that the other apps
    are failing, so shelling out to one of them to find out where to send that report is the
    dependency it was built without. Reading through this module keeps that property — an import
    is not a process — while leaving exactly one place that knows the file's shape. Before
    2026-08-15 the answer was a fourth copy of the parse living in ``common/cli.py``.

    Writes stay with the owner (``telegram/updates.py``): one reader, one writer, and they are
    not the same rule. The writer reads ``raw`` (2.2): a record a reader leaves out for breaking its model
    is still the file's, and a rewrite must keep it.
    """
    return _telegram_records(
        path or telegram_groups_path(data_dir), root_key="telegram_groups", raw=raw)


def load_telegram_users(
    path: str | Path | None = None, *, data_dir: str | Path | None = None, raw: bool = False
) -> list[dict[str, Any]]:
    """The ``telegram_users`` records — the one read of ``telegram_users.json``. See above."""
    return _telegram_records(
        path or telegram_users_path(data_dir), root_key="telegram_users", raw=raw)


def _telegram_records(path: str | Path, *, root_key: str, raw: bool = False) -> list[dict[str, Any]]:
    """Missing file -> ``[]``: an estate with no groups registered yet is not an error.

    Non-dict entries are dropped rather than raising. These files are edited by the bot at
    runtime, so a half-written entry must degrade to "that group is not configured" instead of
    taking down permission checks for every other group in the file.
    """
    source = Path(path)
    if not source.exists():
        return []
    records = load_json_file(source, raw=raw).get(root_key)
    if not isinstance(records, list):
        return []
    return [item for item in records if isinstance(item, dict)]


def load_backup_policy(
    path: str | Path | None = None, *, data_dir: str | Path | None = None
) -> dict[str, Any]:
    """``data/backup_policy.json`` — per-server backup expectations. The one read of that file.

    The judging that used to sit beside this read now lives in :mod:`dbabrain.lib.backup_policy`,
    which takes the document as an argument. The split is the point: a rule about backup ages is
    a pure function and belongs where every component can call it, while finding the file is a
    question about the machine and belongs here.
    """
    return _policy_document(
        path or _resolve_data_dir(data_dir) / BACKUP_POLICY_FILENAME, root_key="backup_policy")


def load_capacity_policy(
    path: str | Path | None = None, *, data_dir: str | Path | None = None
) -> dict[str, Any]:
    """``data/capacity_policy.json`` — growth thresholds and reserves. See above."""
    return _policy_document(
        path or _resolve_data_dir(data_dir) / CAPACITY_POLICY_FILENAME, root_key="capacity_policy")


def load_restore_entries(
    path: str | Path | None = None, *, data_dir: str | Path | None = None
) -> list[dict[str, Any]]:
    """``data/restore_config.json``'s restore entries (``backup_restore.restores``), as written.

    For a reader that must know which drills are configured - the backup & restore page lists a
    tiered drill with no run in its window as OVERDUE instead of leaving it out. ``[]`` when
    there is no file: an install with no restores has no drill to be late.
    """
    source = Path(path) if path else _resolve_data_dir(data_dir) / RESTORE_CONFIG_FILENAME
    if not source.exists():
        return []
    entries = (load_json_file(source).get("backup_restore") or {}).get("restores")
    return [entry for entry in entries or [] if isinstance(entry, dict)]


def load_backup_restore_document(
    path: str | Path | None = None, *, data_dir: str | Path | None = None
) -> dict[str, Any]:
    """``data/restore_config.json`` as written - both lists, ``backup_restore.backups`` and
    ``backup_restore.restores``.

    For a reader that describes an entry rather than runs one: the assistant's runbook
    (``lib.backup_runbook``, 0.38.0) builds the lines that run an entry by hand from what the entry
    states. ``{}`` when there is no file - an install with nothing configured has nothing to run,
    which is an answer.
    """
    source = Path(path) if path else _resolve_data_dir(data_dir) / RESTORE_CONFIG_FILENAME
    if not source.exists():
        return {}
    document = load_json_file(source)
    return document if isinstance(document, dict) else {}


def load_sqlserver_instance_policy(
    path: str | Path | None = None, *, data_dir: str | Path | None = None
) -> dict[str, Any]:
    """``data/sqlserver_instance_policy.json`` — which server settings are portable.

    **A missing file raises**, unlike every other policy read here, and that difference is the
    point. The other policies grade something that exists whether or not a rule was written for
    it; this one *is* the list of what gets copied between instances, so defaulting it would mean
    a replay silently carrying a different set of logins and Agent jobs depending on whether
    anyone noticed the file was gone. There is no built-in answer on purpose.

    The document is not unwrapped under a root key: this file's whole content is the policy.
    """
    source = Path(path) if path else _resolve_data_dir(data_dir) / SQLSERVER_INSTANCE_POLICY_FILENAME
    if not source.exists():
        raise FileNotFoundError(
            f"{source} not found. It declares which server settings are portable between "
            "instances; dbabrain has no built-in answer on purpose."
        )
    return load_json_file(source)


def _policy_document(path: str | Path, *, root_key: str) -> dict[str, Any]:
    """The policy object under ``root_key``, or ``{}`` when there is no such file.

    A file that is not there is "no policy configured", and a report renders with that said. A file that **is**
    there and cannot be used - not JSON, a required field missing, one nobody declared - raises, naming the field:
    it was read as ``{}`` too, so a policy with one misspelt name said "no policy configured" over the
    whole estate and every backup went ungraded. The unwrapping matters as much as the read — the file wraps
    its content in a single named key, and a caller handed the outer document sees every rule as
    absent, which looks exactly like a policy that requires nothing.
    """
    source = Path(path)
    if not source.exists():
        return {}
    document = load_json_file(source)
    policy = document.get(root_key)
    return policy if isinstance(policy, dict) else {}


def load_collection_intervals(
    path: str | Path | None = None, *, data_dir: str | Path | None = None
) -> dict[str, int]:
    """``{metric_code: seconds between two collections}`` from ``metric_definitions.json`` (rules R20).

    How old a stored row may be before it is old evidence is a question every reader of rows asks, the reports
    and the SLA alike; a code whose window repeats at no interval is left out, not given one.
    """
    intervals: dict[str, int] = {}
    for definition in load_metric_definition_records(path, data_dir=data_dir):
        code = str(definition.get("metric_code") or "")
        window = window_of(definition, context=code or "metric_definition")
        if code and window and window.repeat_interval and window.repeat_interval > 0:
            intervals[code] = int(window.repeat_interval)
    return intervals


def group_credentials_by_type(groups: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Group ``database_credentials`` entries by their ``db_type`` field into a
    {db_type: groups} mapping (``postgres`` folded into ``postgresql``, then re-aliased)."""
    by_type: dict[str, list[dict[str, Any]]] = {db_type: [] for db_type in CREDENTIAL_DB_TYPES}
    for group in groups:
        db_type = str(group.get("db_type", "")).strip().lower()
        if db_type == "postgres":
            db_type = "postgresql"
        if db_type in by_type:
            by_type[db_type].append(group)
    by_type["postgres"] = by_type["postgresql"]
    return by_type


class CredentialNotFound(errors.NotConfigured):
    """No credential could be resolved for a target — a refusal, never a guess."""


def find_database_credential(
    groups: list[dict[str, Any]],
    *,
    server_id: str,
    credential_name: str,
    db_type: str = "",
    service_name: str = "",
    instance_name: str = "",
) -> dict[str, Any]:
    """Resolve the one database credential a target runs as. **Single source of truth.**

    Every app used to answer this its own way, and they disagreed on the part that matters:
    what to do when the target names no credential. Metrics picked whichever entry had role
    DBA/SYSDBA, other paths took the first entry in file order — so a config omission silently
    connected as *something*, decided by role or by file order rather than by anyone. That is
    now refused: ``credential_name`` is **required**, and an unnamed or unknown credential
    raises :class:`CredentialNotFound` listing what the server does have.

    Matching narrows only on the keys the caller supplies: ``server_id`` always, then
    ``db_type``/``service_name``/``instance_name`` when given (case-insensitive; an empty value
    on either side is not a constraint, since inventories fill these unevenly).
    """
    wanted = str(credential_name or "").strip()
    if not wanted:
        raise CredentialNotFound(
            f"No credential configured for {server_id or '<unknown server>'}: set "
            "default_credential_name on the instance (db_instances.json) or credential_name "
            "on the target."
        )

    # On SQL Server `service_name` is a label, not something a login belongs to - the rule the task
    # target lookup follows since 0.23.0. Filtering credential groups on it hid a credential that
    # was right there: three worker targets saying SALES-PROD against the server's SALES-DEV group
    # failed "Credential not found" on 2026-09-24. Oracle connects by service, so there it still
    # narrows.
    service_narrows = bool(service_name) and str(db_type or "").strip().lower() not in ("sqlserver", "mssql")
    available: list[str] = []
    passed_over: list[str] = []
    for group in groups:
        if str(group.get("server_id", "")).strip() != str(server_id).strip():
            continue
        names = [str(c.get("credential_name", "")).strip() for c in group.get("credentials", []) or []]
        why = ""
        if db_type and str(group.get("db_type", "")).strip().lower() != db_type.strip().lower():
            why = f"db_type {group.get('db_type')!r}, the target says {db_type!r}"
        elif (service_narrows and str(group.get("service_name", "")).strip()
              and str(group.get("service_name", "")).strip().lower() != service_name.strip().lower()):
            why = f"service_name {group.get('service_name')!r}, the target says {service_name!r}"
        else:
            group_instance = str(group.get("instance_name") or group.get("sid") or "").strip()
            if instance_name and group_instance and group_instance.lower() != instance_name.strip().lower():
                why = f"instance {group_instance!r}, the target says {instance_name!r}"
        if why:
            if wanted in names:
                passed_over.append(why)
            continue
        for credential in group.get("credentials", []) or []:
            name = str(credential.get("credential_name", "")).strip()
            available.append(name)
            if name == wanted:
                return dict(credential)

    known = ", ".join(name for name in available if name) or "none configured"
    # Said when the credential exists but in a group this target did not match: "not found" alone
    # sends the reader to users.json, where it plainly is.
    elsewhere = (f" It is configured on {server_id}, in the group for {passed_over[0]}."
                 if passed_over else "")
    raise CredentialNotFound(
        f"Credential not found for server_id {server_id}: {wanted}.{elsewhere} Available: {known}."
    )



def find_command_credential(config: dict[str, Any], data_dir: str | Path | None = None) -> dict[str, Any]:
    """The credential a Telegram ``sql_execute`` command's ``action_config`` names - required,
    never inferred, by the same rule as every other login (:func:`find_database_credential`).

    ``telegram.sql_commands.find_credential`` until 0.24.0; here so ``common.cli
    check-credentials`` can ask it (rules R04), and asked of the folder being checked rather than
    always of this node's own.
    """
    return find_database_credential(
        load_credentials("sqlserver", data_dir),
        server_id=str(config.get("server_id", "")),
        credential_name=str(config.get("credential_name", "")),
        db_type=str(config.get("db_type", "sqlserver")),
        service_name=str(config.get("service_name", "")),
        instance_name=str(config.get("instance_name", "")),
    )

def load_secret_text(data_dir: str | Path | None = None, *, key: str | None = None) -> dict[str, str]:
    """Load secrets (password_ref -> secret) by decrypting ``encrypted_secret_text.json``.
    Encrypted-only by design — there is NO plaintext fallback (see
    ``secret_text.load_secret_text``). The decryption key comes from ``key`` or the
    ``DBABRAIN_SECRET_KEY`` environment variable. Missing file -> {}."""
    return _secret_text.load_secret_text(_resolve_data_dir(data_dir), key=key)


def resolve_secret_value(
    values: dict[str, Any],
    *,
    secrets: dict[str, str] | None = None,
    data_dir: str | Path | None = None,
    value_key: str = "password",
    env_key: str = "password_env",
    ref_key: str = "password_ref",
) -> str:
    """:func:`dbabrain.lib.secret_value.resolve_secret_value` with this node's store behind it.

    The rule is ``lib.secret_value``'s - the explicit value, else the ref (``password_env`` being
    its old spelling) in ``secrets``, never the environment; the encrypted store is opened
    only for a ref ``secrets`` does not hold, and only here, because
    this package is the one reader of ``data/`` (0.24.0: until then the rule itself opened it, so
    every ``common`` transport that asked it read the store one import away).
    """
    from dbabrain.lib.secret_value import SecretValueError, resolve_secret_value as _resolve

    keys = {"value_key": value_key, "env_key": env_key, "ref_key": ref_key}
    try:
        return _resolve(values, secrets=secrets, **keys)
    except SecretValueError:
        pass  # a ref nothing in hand answers - the one case the store is opened for
    ref = str(values.get(ref_key) or "").strip()
    try:
        stored = load_secret_text(data_dir)
    except Exception as exc:  # noqa: BLE001 - missing key/corrupt store; report the ref.
        raise SecretValueError(f"Password ref '{ref}' could not be resolved: {exc}") from exc
    try:
        return _resolve(values, secrets=stored, **keys)
    except SecretValueError:
        raise SecretValueError(f"Password ref not found in the secret store: {ref}") from None


def load_credentials(db_type: str, data_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Load the credential groups for one db_type from ``users.json`` (filtered by ``db_type``)."""
    return group_credentials_by_type(load_credentials_file(users_path(data_dir))).get(db_type.lower(), [])


def load_all_credentials(data_dir: str | Path | None = None) -> dict[str, list[dict[str, Any]]]:
    """Load ``users.json`` ``database_credentials`` into a {db_type: groups} mapping."""
    return group_credentials_by_type(load_credentials_file(users_path(data_dir)))


def load_remote_credentials(data_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Load remote (OS/cmd) credential groups from ``users.json`` ``remote_credentials``."""
    return load_remote_credentials_file(users_path(data_dir))


def load_db_instances(data_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Load the db instance records from ``db_instances.json``, each under both field spellings.

    ``lib.field_names.with_both_names`` gives every renamed field (0.22.0: ``enabled``/ ``active``,
    ``env``/``environment``, ``ord``/``sort_order``, ``database``/``database_name``) both names on
    the copy returned here, so every reader downstream finds the value whichever spelling the file
    uses. This is a read path only: the writers read the file themselves and keep its own spelling,
    so nothing here is written back.
    """
    path = db_instances_path(data_dir)
    if not path.exists():
        return []
    return [with_both_names(item, "db_instance") if isinstance(item, dict) else item
            for item in load_json_file(path).get("db_instances", [])]


def load_inventory(data_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Build the ``servers`` inventory list from ``db_instances.json``.

    This replaces the old external inventory file. Each db instance becomes a
    server with a single database entry, exposing the same fields the SQL task
    and Telegram resolvers read (``server_id``, ``ip``, ``service_name``,
    ``instance_name``/``sid``, ``database_names``, ``port``, ...).
    """
    servers: list[dict[str, Any]] = []
    for item in load_db_instances(data_dir):
        if not isinstance(item, dict):
            continue
        database = dict(item)
        db_type = str(item.get("db_type", "")).lower()
        # Oracle resolvers match on "sid"; db_instances stores it as instance_name.
        if db_type == "oracle" and not database.get("sid") and item.get("instance_name"):
            database["sid"] = item.get("instance_name")
        server_id = str(item.get("server_id") or _server_id_from_instance(item))
        database["server_id"] = server_id
        servers.append(
            {
                "server_id": server_id,
                "company_code": item.get("site"),
                "ip": item.get("ip"),
                "databases": [database],
            }
        )
    return servers


# Re-exported so the package presents one surface. Callers ask data_sources a question; which
# file answers it is this package's business, not theirs.
from dbabrain.lib.data_sources.metric_targets import (  # noqa: E402,F401
    ConfiguredTarget,
    load_config_metric_targets,
    resolve_config_metric_target,
)
from dbabrain.lib.data_sources.ssh_auth import (  # noqa: E402,F401
    PASSPHRASES_FILENAME,
    SSH_KEYS_DIRNAME,
    key_passphrase,
    resolve_ssh_key,
    resolve_ssh_password,
    ssh_keys_dir,
    ssh_login,
    with_key_passphrase,
)
from dbabrain.lib.data_sources.target_resolve import (  # noqa: E402,F401
    TargetResolveError,
    format_target_list,
    list_target_instances,
    normalize_db_type,
    parse_target_spec,
    resolve_sql_target_fields,
    resolve_target_instance,
)


#: Empty on purpose. This was one estate's internal report host until 2026-08-21 — a real
#: hostname and port compiled in as the default, which did two wrong things at once: it published
#: a private address to anyone reading the source, and it handed every other operator a base URL
#: pointing at a machine they cannot reach. An unconfigured base URL is not a broken one; callers
#: that build a page link fall back to a relative href, and callers that need an absolute URL (the
#: Telegram messages) leave the link out. A link that 404s is worse than no link.
DEFAULT_REPORT_BASE_URL = ""


def report_base_url(data_dir: str | Path | None = None) -> str:
    """The published base URL, from ``data/reports_config.json``.

    Moved here from ``common/report_archive.py`` on 2026-08-15: it was the one part of that
    module that reads the data folder, and the rest — stamping and copying files — is pure and
    now lives in ``dbabrain/lib/report_archive.py``.

    Lives in ``common`` because more than one app needs to link to a published page: the reports
    app builds its own cross-links with it, and the SLA app points Telegram at the SLA page
    instead of pasting 3,900 characters of detail into every message. A second copy would let the
    two disagree about where the reports are, and a link that 404s is worse than no link.
    """
    import json

    path = Path(_resolve_data_dir(data_dir)) / "reports_config.json"
    try:
        data = load_json_file(path)
    except (OSError, ValueError):
        data = {}
    configured = str(data.get("report_base_url") or DEFAULT_REPORT_BASE_URL).strip()
    if configured:
        return configured.rstrip("/") + "/"

    # Nothing configured: derive it rather than leave the node mute. The estate already states the
    # machine that runs the worker - `config.json` -> `worker[].host`, which is what `deploy` and
    # `worker-status` connect to - and the webhost command already states the port and mount. Both
    # move when the estate moves, so a derived answer follows it and a literal does not.
    #
    # This exists because the literal was wrong three times in one day: a retired VM, then a PC,
    # then the worker again. Every one of those was a value somebody had to remember to change, in
    # a file nothing reminds you about.
    derived = derived_report_base_url(data_dir)
    # An empty answer stays empty: appending "/" to nothing would turn "not configured" into a
    # root-relative URL, which is a different claim and a wrong one.
    return derived


def _clear_report_base_url_cache() -> None:
    """Forget the resolved base URL. For tests, which rewrite the config between assertions."""
    _derived_report_base_url_cached.cache_clear()


def derived_report_base_url(data_dir: str | Path | None = None) -> str:
    """Cached wrapper — see :func:`_derive_report_base_url` for what it works out and why.

    **Cached because it is on a hot path.** `index_report` asks for the base URL once per link,
    per line, per page; before the cache one full-suite run went from four minutes to over thirty
    and burned 1,118 seconds of CPU, because each of those calls now opened `config.json` and
    `app_commands.json` and parsed both. A report is rendered by a short-lived process, so a value
    that cannot change under it is the right thing to hold.
    """
    return _derived_report_base_url_cached(str(_resolve_data_dir(data_dir)))


@lru_cache(maxsize=8)
def _derived_report_base_url_cached(data_dir: str) -> str:
    return _derive_report_base_url(data_dir)


def _derive_report_base_url(data_dir: str | Path | None = None) -> str:
    """Where the pages must be reachable, worked out from what the estate already declares.

    Deliberately not a guess at this machine's own address: the node that *renders* a report is
    often not the node that *serves* it, and in a container it cannot see its published address at
    all. The worker host is the one value that means "the machine the estate runs on", it is
    already required for `deploy` to work, and it is edited exactly once when the estate moves.
    """
    import json as _json

    from dbabrain.lib import webhost_endpoints as endpoints_lib

    root = Path(_resolve_data_dir(data_dir)).parent
    try:
        config = _json.loads((root / "config.json").read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return ""
    workers = config.get("worker")
    if isinstance(workers, dict):
        workers = [workers]
    host = ""
    for record in workers or []:
        if isinstance(record, dict) and str(record.get("host") or "").strip():
            host = str(record["host"]).strip()
            break
    if not host:
        return ""

    # Port and mount only - deliberately NOT through `webhost_endpoints`, which asks
    # `report_base_url` for the published base and would call straight back into this.
    options: dict[str, Any] = {}
    try:
        commands = load_json_file((Path(_resolve_data_dir(data_dir)) / "app_commands.json"))
    except (OSError, ValueError):
        commands = {}
    records = commands.get("app_commands") if isinstance(commands, dict) else commands
    for record in records or []:
        if isinstance(record, dict):
            parsed = endpoints_lib.parse_serve_options(str(record.get("command_text") or ""))
            if parsed:
                options = parsed
                break
    return endpoints_lib.base_url(
        host=host,
        port=int(options.get("port") or endpoints_lib.DEFAULT_PORT),
        mount=str(options.get("mount") or endpoints_lib.DEFAULT_REPORTS_MOUNT))


def webhost_endpoints(data_dir: str | Path | None = None, *,
                      host: str | None = None, runtime: str = "host") -> dict[str, Any]:
    """Where *this* node serves its own pages, read from the config that actually starts them.

    The port and the reports mount come from the webhost entry in ``app_commands.json`` - the
    command that is really run - and the console mount from ``webhost_config.json``. Neither is
    retyped here, because a status report that states a port nobody is listening on is worse than
    one that says nothing.

    ``published_base`` is what already-rendered pages and Telegram messages link to
    (``report_base_url``). It is reported beside this node's own base **and compared**, because
    the two silently disagreeing is exactly what happens when the estate moves to another node:
    the pages keep naming the machine they were generated on. ``matches_published`` is False when
    they differ, which is a finding, not a formatting detail.
    """
    import json

    from dbabrain.lib import webhost_endpoints as endpoints_lib

    root = Path(_resolve_data_dir(data_dir))
    options: dict[str, Any] = {}
    try:
        commands = load_json_file((root / "app_commands.json"))
    except (OSError, ValueError):
        commands = {}
    records = commands.get("app_commands") if isinstance(commands, dict) else commands
    for record in records or []:
        if not isinstance(record, dict):
            continue
        parsed = endpoints_lib.parse_serve_options(str(record.get("command_text") or ""))
        if parsed:
            options = parsed
            # An app command is switched off by `active`; it has no `enabled`, so reading that
            # reported a stopped web host as enabled whatever the record said.
            options["enabled"] = bool(record.get("active", True))
            break

    console_mount = endpoints_lib.DEFAULT_CONSOLE_MOUNT
    try:
        web_config = load_json_file((root / "webhost_config.json"))
        console_mount = str((web_config.get("web") or {}).get("mount") or console_mount)
    except (OSError, ValueError, AttributeError):
        pass

    port = int(options.get("port") or endpoints_lib.DEFAULT_PORT)
    reports_mount = str(options.get("mount") or endpoints_lib.DEFAULT_REPORTS_MOUNT)
    # data_dir threaded through: without it a caller that names a root explicitly - every test,
    # and any tool inspecting another install - was told the *default* root's published base.
    published = report_base_url(data_dir)

    # Inside a container the address this process can see is the bridge address on Docker's private
    # pool and the published port is a mapping it cannot see - so the node genuinely does not know
    # how anyone reaches it. Three answers, best first, and the last one is a blank rather than a
    # guess: whoever configured `report_base_url` was stating exactly this fact, so use it; failing
    # that, print a placeholder host the reader fills in.
    contained = str(runtime or "").strip().lower() in endpoints_lib.CONTAINER_RUNTIMES
    address_source = "node"
    scheme = "http"
    if contained:
        parsed = endpoints_lib.parse_base_url(published)
        if parsed:
            host = str(parsed["host"])
            port = int(parsed["port"])
            scheme = str(parsed["scheme"])
            address_source = "published"
        else:
            host = endpoints_lib.PLACEHOLDER_HOST
            address_source = "placeholder"

    urls = endpoints_lib.endpoints(
        host=str(host or ""), port=port, scheme=scheme,
        reports_mount=reports_mount, console_mount=console_mount)
    own_base = urls.get("reports", "")
    return {
        "served_here": bool(options),
        "enabled": bool(options.get("enabled", False)),
        "port": port,
        "reports_mount": reports_mount,
        "console_mount": console_mount,
        "urls": urls,
        "published_base": published,
        "runtime": str(runtime or "host"),
        # Where the host in those URLs came from. A reader who is told this can tell a link that
        # was measured from one that was configured, and one that is a blank to fill in.
        "address_source": address_source,
        # Only comparable when the node actually knows its own published address. In a container
        # the comparison is between a bridge address and a real one, which is always "different"
        # and never means anything - a warning that fires on every containerised node is noise.
        "matches_published": endpoints_lib.same_site(own_base, published)
        if (address_source == "node" and own_base and published) else None,
    }


def console_href(data_dir: str | Path | None = None) -> str:
    """The console as a report page links to it - ``../<console mount>/`` - or ``""`` (2.1).

    Only when this node's own web host serves the pages (its ``webhost serve`` command, active): the console and
    the reports are two mounts on one listener, so the relative link resolves wherever the page is served. A node
    without a web host - and the showcase, which drops the link - offers none: a link that 404s is worse than none.
    """
    try:
        found = webhost_endpoints(data_dir)
    except Exception:  # noqa: BLE001 - a page is still written; it offers no console link
        return ""
    if not (found.get("served_here") and found.get("enabled")):
        return ""
    mount = str(found.get("console_mount") or "").strip("/")
    return f"../{mount}/" if mount else ""


def inventory_exclude_ip_prefixes(data_dir: str | Path | None = None) -> tuple[str, ...]:
    """Server ip prefixes the inventory pages leave out, from ``data/reports_config.json``.

    Empty unless the operator says otherwise. It was a constant in ``lib/inventory_render.py``
    until 2026-08-21 — one estate's management subnet, compiled into the rendering library, so
    every inventory page anyone rendered silently dropped those servers. Hiding a machine is a
    decision about *an* estate, which makes it configuration by definition.

    Lives here rather than in ``lib`` for the usual reason: reading the data folder is an
    operation, and ``lib`` is only ever a function of its arguments.
    """
    import json

    path = Path(_resolve_data_dir(data_dir)) / "reports_config.json"
    try:
        data = load_json_file(path)
    except (OSError, ValueError):
        return ()
    raw = data.get("inventory_exclude_ip_prefixes") or ()
    if isinstance(raw, str):
        raw = [raw]
    return tuple(str(item).strip() for item in raw if str(item).strip())


def repository_capacity_settings(data_dir: str | Path | None = None) -> Any:
    """``data/reports_config.json`` ``repository_capacity`` as written (2.1) - the backup repositories'
    levels and forecast on the backup and restore pages; ``lib.repository_capacity.stated_settings`` holds it
    to its rules. ``None`` when the file or the object is not there: the pages then say it is not stated."""
    import json

    path = Path(_resolve_data_dir(data_dir)) / "reports_config.json"
    try:
        data = load_json_file(path)
    except (OSError, ValueError):
        return None
    return data.get("repository_capacity") if isinstance(data, dict) else None


def dated_pages_retention_seconds(data_dir: str | Path | None = None) -> int | None:
    """How long the dated files of the report folder are kept, from ``data/reports_config.json``
    ``dated_pages_retention_seconds``. ``None``, nothing stated, is every one of them, for good. A file that cannot be read,
    or a number its model refuses, is raised and never read as "nothing stated": this number decides what is deleted."""
    path = Path(_resolve_data_dir(data_dir)) / "reports_config.json"
    return load_json_file(path).get("dated_pages_retention_seconds") if path.exists() else None


def restart_notice_hours(data_dir: str | Path | None = None) -> float:
    """How many hours back a restart is still news, from ``data/reports_config.json``
    ``restart_notice_hours``: the red block every report page leads with lists the hosts and
    instances that restarted in it, and a restart message counts the server's restarts in it.

    By a period, 24 hours or so - and in config json, never in code. Nothing stated, or 0, is no block and a
    message about its own restarts only; a negative number is refused with the file (2.2: the reader holds it
    to its model).
    """
    import json

    from dbabrain.lib.restart_events import stated_notice_hours

    path = Path(_resolve_data_dir(data_dir)) / "reports_config.json"
    try:
        data = load_json_file(path)
    except (OSError, ValueError):
        return 0.0
    return stated_notice_hours(data if isinstance(data, dict) else None)


def restart_notice_quiet_environments(data_dir: str | Path | None = None) -> tuple[str, ...]:
    """``reports_config.json`` ``restart_notice_quiet_environments``: the ``environment`` values, lower case, of the servers
    whose restarts are no red block when each was clean and asked for. None stated: every restart is one."""
    path = Path(_resolve_data_dir(data_dir)) / "reports_config.json"
    if not path.exists():
        return ()
    stated = load_json_file(path).get("restart_notice_quiet_environments") or []
    return tuple(str(name).strip().lower() for name in stated)


def backup_schedules(data_dir: str | Path | None = None) -> dict[str, list[dict[str, Any]]]:
    """``{server_id lowercased: [{"backup_id", "job", "databases": a lowercased set or None for all,
    "window": TimeWindow}, ...]}`` - every active job of every active backup entry in
    ``restore_config.json``, with the schedule it runs on: what the restore page reads a database's RPO from as it
    is configured (2.1: *RPO is the log backup's config, 900s for one database*)."""
    from dbabrain.lib import time_window

    found: dict[str, list[dict[str, Any]]] = {}
    document = load_backup_restore_document(data_dir=data_dir) or {}
    section = document.get("backup_restore") if isinstance(document, dict) else None
    for entry in (section or {}).get("backups") or []:
        if not isinstance(entry, dict) or entry.get("active") is False or not entry.get("server_id"):
            continue
        for job in entry.get("jobs") or []:
            if not isinstance(job, dict) or job.get("active") is False:
                continue
            names = job.get("databases") if isinstance(job.get("databases"), list) else []
            found.setdefault(str(entry["server_id"]).lower(), []).append({
                "backup_id": str(entry.get("backup_id") or ""), "job": str(job.get("job") or ""),
                "databases": None if job.get("all_databases") or not names else {str(n).lower() for n in names},
                # A log job (SQL Server log, PostgreSQL WAL, Oracle archivelog) gives no restore point to a
                # database without logs - one in SIMPLE recovery that an all-databases log job skips.
                "log": str(job.get("job") or "").lower() in {"log", "wal", "archivelog"}
                or str((job.get("env") or {}).get("BACKUP_LEVEL") or "").lower() == "log",
                "window": time_window.window_of(job)})
    return found


def load_restore_drill_policy(
    path: str | Path | None = None, *, data_dir: str | Path | None = None
) -> dict[str, Any]:
    """``data/restore_drill_policy.json`` - how old a proven restore may be. The one read of that file; judged by
    :mod:`dbabrain.db.restore_drill`. ``{}`` when there is no such file, and nothing is judged by it."""
    return _policy_document(path or _resolve_data_dir(data_dir) / RESTORE_DRILL_POLICY_FILENAME,
                            root_key="restore_drill_policy")


def restore_drill_objectives(data_dir: str | Path | None = None) -> dict[str, Any]:
    """What ``data/sla_policies.json`` holds a restore drill to: ``{"by_tier", "tiers", "rto_target_seconds"}``.

    From its active ``restore_drill`` policy - the one the SLA app grades by - so a page and the SLA hold a drill to the
    same numbers. ``by_tier``: each server's tier states them (``objective_from_tier``); else ``rto_target_seconds``, the
    smallest when several policies state one. ``None`` where nothing states an RTO: a page then says there is no target
    rather than inventing one.
    """
    from dbabrain.lib import sla_tiers

    path = Path(_resolve_data_dir(data_dir)) / "sla_policies.json"
    document = load_json_file(path) if path.exists() else {}
    listed = document if isinstance(document, list) else (document.get("policies") or document.get("sla_policies") or [])
    drills = [one for one in listed if isinstance(one, dict) and one.get("policy_model") == "restore_drill"
              and one.get("active") is not False]
    targets = [float(one["rto_target_seconds"]) for one in drills if one.get("rto_target_seconds")]
    return {"by_tier": any(one.get("objective_from_tier") is True for one in drills),
            "tiers": sla_tiers.parse_tiers(document), "rto_target_seconds": min(targets) if targets else None}


def sla_tier_of_server(server_id: str, data_dir: str | Path | None = None) -> dict[str, Any] | None:
    """The SLA tier ``server_id`` is assigned to in ``data/sla_policies.json`` (2.1.0, ``lib.sla_tiers``):
    ``{"tier", "display_name", "availability_objective_percent", "rpo_objective_minutes",
    "rto_objective_seconds", "restore_drill_max_age_hours", "burn_rate_alerts"}``, or ``None`` when the file,
    its tiers or the server's assignment is not there. For a page that shows one unit's objectives beside the
    SLA's grading of it - the restore page's RTO per unit, say; ``None`` is said as "no tier", never guessed."""
    import json

    from dbabrain.lib import sla_tiers

    path = Path(_resolve_data_dir(data_dir)) / "sla_policies.json"
    try:
        config = sla_tiers.parse_tiers(load_json_file(path))
    except (OSError, ValueError):
        return None
    tier = config.tier_of(server_id)
    if tier is None:
        return None
    return {"tier": tier.name, "display_name": tier.display_name,
            "availability_objective_percent": tier.availability_objective_percent,
            "rpo_objective_minutes": tier.rpo_objective_minutes,
            "rto_objective_seconds": tier.rto_objective_seconds,
            "restore_drill_max_age_hours": tier.restore_drill_max_age_hours,
            "burn_rate_alerts": tier.burn_rate_alerts}
