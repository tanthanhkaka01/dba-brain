"""CLI for the shared ``common`` layer: config-write admin + shared lookups.

Every dbabrain app has a CLI entrypoint; this is the one for the shared layer. It is a
thin facade — all logic stays in the common modules it fronts:

* ``add-sql`` / ``metric-toggle``  -> :mod:`dbabrain.common.config_admin` (atomic config writes)
* ``list-targets``                 -> :mod:`dbabrain.lib.data_sources` (the same listing
                                      the Telegram ``/spbot_list_server_id`` command replies with)
* ``run-sql``                      -> :mod:`dbabrain.common.sql_run` (run SQL on one database
                                      target from a JSON request object)
* ``copy-schema``                  -> :mod:`dbabrain.common.schema_copy` (reproduce one SQL
                                      Server schema from instance A on instance B,
                                      planning before it writes)
* ``rotate-password``              -> :mod:`dbabrain.common.password_rotation` (change a login's
                                      password on the server and in the secret store together)
* ``check-secret``                 -> :mod:`dbabrain.common.secret_check` (prove each secret still
                                      logs in, and say precisely why any cannot be checked)
* ``inventory-summary``            -> :mod:`dbabrain.lib.inventory_render` (merge a health
                                      overlay and render the inventory summary)

Every command here takes a **JSON object** — inline, ``@path/to/request.json``, or on stdin
(``-``) — parsed by the shared :func:`_read_json_request`. Never flags for the payload: it is the
shape ``data/*.json`` already has, so config, a Telegram action and a shell caller pass the same
object through untranslated, and a new field never breaks an existing caller.
``tests/common/test_common_cli_json_contract.py`` holds every command to that, including new ones.

Three commands — ``add-sql``, ``metric-toggle`` and ``list-targets`` — predate the rule and
still accept their original flag/word arguments, so pasted runbook lines keep working. The object
is the contract; the old form is compatibility. :func:`_optional_json_request` tells them apart.

``check-credentials`` used to be a fourth. It moved to ``dbabrain/cli.py`` on 2026-08-15: answering
it needs the metrics and Telegram resolvers, and this layer may not import an app. It was the only
reason ``common`` ever did.

Usage::

    python -m dbabrain.common.cli add-sql '{"db_type": "sqlserver", "server_id": "...", "display_name": "...", "sql_file": "..."}'
    python -m dbabrain.common.cli metric-toggle '{"server_id": "...", "state": "off", "scope": "collector:cmd"}'
    python -m dbabrain.common.cli list-targets
    python -m dbabrain.common.cli run-sql "@request.json"  # {"connection": {...}, "sql_text": "SELECT 1 AS x"}
"""

from __future__ import annotations

from dbabrain.lib.secret_text import resolve_key as resolve_store_key
import json
import re
import sys
from pathlib import Path
from typing import Any
from dbabrain.common import config_admin
from dbabrain.common.cli_catalog import STATED_CONNECTION
from dbabrain.lib import errors, hidden_input
from dbabrain.lib.json_io import looks_like_json_request
from dbabrain.lib.paths import DEFAULT_DATA_DIR
from dbabrain.common.cli_usage import (  # noqa: F401 - re-exported: every name kept its address
    ASK_USAGE,
    CREDENTIAL_REMOVE_USAGE,
    ENTRY_REMOVE_USAGE,
    INSTANCE_REMOVE_USAGE,
    REPORT_SERVER_REMOVE_USAGE,
    RETIRE_USAGE,
    AUTHORIZE_USAGE,
    CHECK_IDENTIFIERS_USAGE,
    CHECK_SECRET_LITERALS_USAGE,
    CHECK_SECRET_USAGE,
    DB_STATUS_USAGE,
    EMERGENCY_USAGE,
    FILE_TRANSFER_USAGE,
    HOST_FACTS_USAGE,
    HOST_RESTART_USAGE,
    HOST_UPDATES_USAGE,
    HOST_SERVICE_USAGE,
    INSTANCE_ACTIVE_USAGE,
    INVENTORY_SUMMARY_USAGE,
    LIFT_EXAMPLE_USAGE,
    LIST_TARGETS_USAGE,
    METRIC_ENV_USAGE,
    METRIC_SEVERITY_USAGE,
    PROBE_HOST_USAGE,
    ROTATE_PASSWORD_USAGE,
    RUN_CMD_USAGE,
    RUN_SQL_USAGE,
    SECRET_SET_USAGE,
    SECRET_REMOVE_USAGE,
    SEAL_SSH_KEY_USAGE,
    SEALED_FILE_USAGE,
    AI_KEY_USAGE,
    SELF_STATUS_USAGE,
    SQLSERVER_INSTANCE_USAGE,
    SQLSERVER_PATCH_USAGE,
    STATED_ACCESS,
    STATED_POLICY,
    STATED_RULES,
    TRACE_SESSION_USAGE,
    USAGE,
    USAGE_APP_COMMAND_SET,
)
from dbabrain.common.cli_request import COMMAND
from dbabrain.common.cli_request import (  # noqa: F401 - re-exported: every name kept its address
    _checked,
    _optional_json_request,
    _read_json_request,
    _read_key_flags,
    _unreadable_config,
)
from dbabrain.common.cli_sql import (  # noqa: F401 - re-exported: every name kept its address
    _db_status_command,
    _run_sql_command,
    _trace_session_command,
)
from dbabrain.common.cli_host import (  # noqa: F401 - re-exported: every name kept its address
    _file_transfer_command,
    _probe_host_command,
    _run_cmd_command,
)
from dbabrain.common.cli_gate import (  # noqa: F401 - re-exported: every name kept its address
    _ask_command,
    _gate_command,
)


#: A secret's name typed as one word, where its value is asked for on the terminal.
_SECRET_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def _secret_set_command(argv: list[str]) -> int:
    """``secret-set`` — one secret into the encrypted store, with no plaintext file on the way.

    Missing until 2026-09-11. Moving one bot token onto a new node meant writing it into a
    plaintext source, running `encrypt-secret`, and deleting the file — while
    `lib.secret_text.set_secret_text`, which does exactly the single-entry write, already existed
    and `instance-add` was already using it for database passwords.
    """
    import os
    from pathlib import Path

    from dbabrain.lib import response
    from dbabrain.lib import secret_text as _secret_text
    from dbabrain.lib.paths import DEFAULT_DATA_DIR, TOOL_ROOT, is_installed_package_root

    if argv and argv[0] in {"-h", "--help"}:
        print(SECRET_SET_USAGE)
        return 0
    typed = len(argv) == 1 and _SECRET_REF.fullmatch(argv[0]) is not None and hidden_input.stdin_is_a_console()
    if not typed and (not argv or argv[0] != "-"):
        print(SECRET_SET_USAGE, file=sys.stderr)
        return response.emit(response.fail(
            "secret-set", "name the secret on a terminal (secret-set <REF>) and its value is asked for, or send the request on stdin (-): a "
                          "secret given inline is visible on the command line, and one in a file is the plaintext this avoids"))
    request, code = (_checked({"ref": argv[0], "value": hidden_input.hidden(f"Value of {argv[0]}")}) if typed
                     else _read_json_request("-", SECRET_SET_USAGE))
    if request is None:
        return code
    ref = str(request.get("ref") or "").strip()
    value = str(request.get("value") or "")
    if not ref or not value:
        return response.emit(response.fail("secret-set", "both 'ref' and 'value' are required"))

    if is_installed_package_root(TOOL_ROOT):
        # A store where pip put the package is one no estate reads: it answered "stored" and the next command found nothing.
        return response.emit(response.fail(
            "secret-set", f"no tool root here: the store would be written into {Path(TOOL_ROOT).resolve()}, where pip installed the "
                          "package. Stand in the tool root's folder, or make one with `dbabrain init`. Nothing was stored."))
    source = Path(TOOL_ROOT) / "secrets" / "secret_text.json"
    key = resolve_store_key() or None
    try:
        hidden_input.first_passphrase_again(DEFAULT_DATA_DIR, key)
        if request.get("also_plaintext"):
            written = _secret_text.set_secret_everywhere(
                DEFAULT_DATA_DIR, ref, value, key=key, plaintext_store=source,
                overwrite=bool(request.get("overwrite")))
        else:
            written = _secret_text.set_secret_text(
                DEFAULT_DATA_DIR, ref, value, key=key, overwrite=bool(request.get("overwrite")))
    except Exception as exc:  # noqa: BLE001 - reported as a response like every other command.
        return response.emit(response.fail("secret-set", hidden_input.said_without(value, exc)))

    plaintext: dict = {"path": str(source), "exists": source.exists()}
    if source.exists():
        try:
            refs = {name for name in json.loads(source.read_text(encoding="utf-8-sig"))
                    if not str(name).startswith("_")}
        except (ValueError, AttributeError):
            refs = set()
        plaintext["holds_ref"] = ref in refs
        if ref not in refs:
            plaintext["warning"] = (
                f"{source} exists and does not hold {ref}. encrypt-secret REPLACES the store with "
                "that file, so running it would drop this secret"
                + (" - and every other secret, since the file holds none." if not refs else ".")
                + " Keep adding secrets with secret-set, or add this ref there before encrypt-secret.")
    return response.emit(response.ok(
        "secret-set",
        message=(f"stored {ref} in the encrypted store" if written
                 else f"{ref} already holds that value; nothing written"),
        data={"ref": ref, "written": bool(written),
              "store": str(Path(DEFAULT_DATA_DIR) / "encrypted_secret_text.json"),
              "plaintext_source": plaintext}))


def _secret_remove_command(argv: list[str]) -> int:
    """``secret-remove`` - one secret out of the encrypted store, the twin of ``secret-set`` (0.40.0).

    Missing until 2026-11-17: taking the master's dead MCP node token out meant comparing decrypted
    stores by hand. The operator: *one secret at a time, and the value must match* - the request names
    the ref AND its value, a different value is refused, and nothing is written.
    """
    import os
    from pathlib import Path

    from dbabrain.lib import response
    from dbabrain.lib import secret_text as _secret_text
    from dbabrain.lib.paths import DEFAULT_DATA_DIR, TOOL_ROOT

    if argv and argv[0] in {"-h", "--help"}:
        print(SECRET_REMOVE_USAGE)
        return 0
    if not argv or argv[0] != "-":
        print(SECRET_REMOVE_USAGE, file=sys.stderr)
        return response.emit(response.fail(
            "secret-remove", "the request must arrive on stdin (-): it carries the secret's value, which "
                             "inline is visible on the command line and in a file is the plaintext this avoids"))
    request, code = _read_json_request("-", SECRET_REMOVE_USAGE)
    if request is None:
        return code
    ref = str(request.get("ref") or "").strip()
    value = str(request.get("value") or "")
    if not ref or not value:
        return response.emit(response.fail("secret-remove", "both 'ref' and 'value' are required: one secret, "
                                                            "named and proven by its value"))
    source = Path(TOOL_ROOT) / "secrets" / "secret_text.json"
    # Step 3 of retiring a server (0.41.0): a ref a login, an entry or a setting still names is
    # not removed - each said, so the step before is named. A ref nothing names goes as before.
    from dbabrain.common import config_retire

    named = config_retire.pointers(DEFAULT_DATA_DIR, ref)
    if named:
        return response.emit(response.fail("secret-remove", f"{ref} is still named in {len(named)} place(s) - "
                                           f"remove those first: {config_retire.said(named)}. Nothing was removed."))
    try:
        done = _secret_text.remove_secret_text(DEFAULT_DATA_DIR, ref, value,
                                               key=resolve_store_key() or None,
                                               plaintext_store=source)
    except Exception as exc:  # noqa: BLE001 - reported as a response like every other command.
        return response.emit(response.fail("secret-remove", hidden_input.said_without(value, exc)))
    places = [name for name, flag in (("the encrypted store", done["removed"]),
                                      (f"the plaintext source {source}", done["plaintext_removed"])) if flag]
    return response.emit(response.ok(
        "secret-remove",
        message=f"removed {ref} from {' and '.join(places)}",
        data={"ref": ref, "removed": done["removed"], "plaintext_removed": done["plaintext_removed"],
              "store": str(Path(DEFAULT_DATA_DIR) / "encrypted_secret_text.json")}))



def _seal_ssh_key_command(argv: list[str]) -> int:
    """``seal-ssh-key`` - one SSH private key encrypted, its passphrase into the store."""
    import os
    from pathlib import Path

    from dbabrain.common import ssh_key_seal
    from dbabrain.lib import response
    from dbabrain.lib.paths import DEFAULT_DATA_DIR, TOOL_ROOT

    if not argv or argv[0] in {"-h", "--help"}:
        print(SEAL_SSH_KEY_USAGE)
        return 0 if argv else 2
    request, code = _read_json_request(argv[0], SEAL_SSH_KEY_USAGE)
    if request is None:
        return code
    plaintext = (Path(TOOL_ROOT) / "secrets" / "secret_text.json") if request.get("also_plaintext") else None
    try:
        data = ssh_key_seal.seal(request, data_dir=DEFAULT_DATA_DIR,
                                 store_key=resolve_store_key() or "",
                                 plaintext_store=plaintext)
    except Exception as exc:  # noqa: BLE001 - every refusal is an answer, never a traceback.
        return response.emit(response.fail("seal-ssh-key", str(exc)))
    return response.emit(response.ok(
        "seal-ssh-key",
        message=(f"{'generated and ' if data['generated'] else ''}sealed {data['key_file']}; "
                 f"its passphrase is {data['passphrase_ref']} in the store"),
        data=data))


def _sealed_file_command(argv: list[str]) -> int:
    """``sealed-file`` - a tool root's files sealed with age one by one, and opened (2.0.0)."""
    from dbabrain.common import sealed_file
    from dbabrain.lib import response
    from dbabrain.lib.paths import DEFAULT_DATA_DIR

    if not argv or argv[0] in {"-h", "--help"}:
        print(SEALED_FILE_USAGE)
        return 0 if argv else 2
    request, code = _read_json_request(argv[0], SEALED_FILE_USAGE)
    if request is None:
        return code
    try:
        data = sealed_file.run(request, data_dir=DEFAULT_DATA_DIR, store_key=resolve_store_key() or "")
    except Exception as exc:  # noqa: BLE001 - every refusal is an answer, never a traceback.
        return response.emit(response.fail("sealed-file", str(exc)))
    said = {"init": f"made the sealed tree at {data.get('manifest')}; its identity is {data.get('identity_ref')} "
                    "in the store",
            "seal": f"sealed {data.get('path')} into {data.get('sealed_path')}",
            "seal-tree": f"sealed {data.get('files')} file(s) into {data.get('tree')}, each opened again whole",
        "seal-in-place": (f"sealed {data.get('sealed')} file(s) in place ({data.get('size_bytes')} bytes), "
                          f"{data.get('already_sealed')} already sealed, {data.get('left')} left, "
                          f"{data.get('proved')} opened again, {data.get('failed_count')} failed"),
            "open": f"opened {data.get('path')} into {data.get('out')}",
            "check": f"{data.get('path')} opens whole"}[data["action"]]
    return response.emit(response.ok("sealed-file", message=said, data=data))


def _retire_command(command: str, argv: list[str]) -> int:
    """``entry-remove`` / ``credential-remove`` / ``instance-remove`` / ``report-server-remove`` -
    the CLI face of :mod:`dbabrain.common.config_retire`. A plan unless the request says ``apply``."""
    from dbabrain.common import config_retire
    from dbabrain.lib import response

    usage = RETIRE_USAGE[command]
    if argv and argv[0] in {"-h", "--help"}:
        print(usage)
        return 0
    if not argv:
        print(usage, file=sys.stderr)
        return response.emit(response.fail(command, "no request given; see --help"))
    request, code = _read_json_request(argv[0], usage)
    if request is None:
        return code
    if not isinstance(request, dict):
        return response.emit(response.fail(command, "the request must be a JSON object"))
    run = {"entry-remove": config_retire.remove_entry, "credential-remove": config_retire.remove_credential,
           "instance-remove": config_retire.remove_instance,
           "report-server-remove": config_retire.remove_report_server}[command]
    try:
        outcome = run(request)
    except config_retire.RetireError as exc:
        return response.emit(response.fail(command, str(exc)))
    except (OSError, ValueError) as exc:
        return response.emit(response.fail(command, f"{type(exc).__name__}: {exc}"))
    message = (f"removed {outcome['record']}" if outcome["removed"]
               else f"would remove {outcome['record']} - nothing names it; a plan, nothing written: "
                    '"apply": true removes it')
    return response.emit(response.ok(command, message=message, data=outcome))


#: The secret's name when neither the request nor data/ai_assist.json names one (``ai-key``).
AI_KEY_REF = "AI_ASSIST_API_KEY"


def _ai_key_command(argv: list[str]) -> int:
    """``ai-key`` - the AI assistant's API key stored and the assistant switched on, in one command (0.39.0).

    The rule: *a node just installed, the AI key added by a CLI command - write that command, and
    write it in the full guide, first*. Until then it was two steps nobody was told in one place:
    ``secret-set`` for the key, then ``data/ai_assist.json`` edited by hand - ``enabled`` and
    ``api_key_ref`` - while the assistant that could have said so was the thing being set up.

    Bare on a terminal it asks for the key (``getpass``: not echoed, not in the shell's history); a
    request is stdin only, as ``secret-set``'s - inline puts the key on the command line and ``@file``
    is the plaintext this avoids. The key is stored first, then the settings point at it, so an
    assistant switched on never names a key the store does not hold.
    """
    from dbabrain.lib import ai_assist as ai_rules
    from dbabrain.lib import response
    from dbabrain.lib import secret_text as _secret_text
    from dbabrain.lib.json_io import atomic_write_text, dump_json_text, indent_of, load_json_file
    from dbabrain.lib.paths import DEFAULT_DATA_DIR

    if argv and argv[0] in {"-h", "--help"}:
        print(AI_KEY_USAGE)
        return 0
    if not argv:
        if not hidden_input.stdin_is_a_console():
            print(AI_KEY_USAGE, file=sys.stderr)
            return response.emit(response.fail(
                "ai-key", "no terminal to ask the key on: pipe the request on stdin with '-'"))
        request: dict[str, Any] = {"value": hidden_input.hidden("Anthropic API key")}
    elif argv[0] != "-":
        print(AI_KEY_USAGE, file=sys.stderr)
        return response.emit(response.fail(
            "ai-key", "the key must arrive on stdin (-) or at the prompt: a key given inline is visible on "
                      "the command line, and one in a file is the plaintext this avoids"))
    else:
        read, code = _read_json_request("-", AI_KEY_USAGE)
        if read is None:
            return code
        request = read
    value = str(request.get("value") or "").strip()
    if not value:
        return response.emit(response.fail("ai-key", "'value' is required: the Anthropic API key"))

    data_dir = Path(DEFAULT_DATA_DIR)
    settings_path = data_dir / ai_rules.FILE_NAME
    try:
        document = load_json_file(settings_path, raw=True) if settings_path.is_file() else ai_rules.shipped_document()
    except Exception as exc:  # noqa: BLE001 - a broken file is said, never replaced
        return response.emit(response.fail(
            "ai-key", f"{settings_path} cannot be read ({exc}); fix or remove it and run ai-key again - "
                      "nothing was stored"))
    own_ref = str(document.get("api_key_ref") or "").strip()
    named = str(request.get("ref") or "").strip()
    ref = named or own_ref or AI_KEY_REF
    # The ref the settings already name is the assistant's own: a new key there is the point (a key
    # rotated). A ref the request names may be another secret's - refused unless it says overwrite.
    overwrite = bool(request.get("overwrite")) or ref == own_ref or (not named and ref == AI_KEY_REF)
    key = resolve_store_key() or None
    try:
        held = _secret_text.load_secret_text(data_dir, key=key).get(ref)
    except Exception:  # noqa: BLE001 - an empty node has no store yet; set_secret_text says what is wrong
        held = None
    try:
        hidden_input.first_passphrase_again(data_dir, key)
        written = _secret_text.set_secret_text(data_dir, ref, value, key=key, overwrite=overwrite)
    except Exception as exc:  # noqa: BLE001 - reported as a response like every other command
        return response.emit(response.fail("ai-key", hidden_input.said_without(value, exc)))

    warnings: list[str] = []
    if not value.startswith("sk-ant-"):
        warnings.append("the key does not begin with sk-ant- - an Anthropic API key does; it was stored as given")
    document["enabled"] = True
    document["api_key_ref"] = ref
    # The node's own Anthropic key: the assistant stops answering through dbabrain.dev (1.0.0).
    document["provider"] = "anthropic"
    try:
        atomic_write_text(settings_path, dump_json_text(document, indent=indent_of(settings_path, 4)))
    except Exception as exc:  # noqa: BLE001
        return response.emit(response.fail(
            "ai-key", f"the key is stored as {ref}, but {settings_path} could not be written ({exc}): set "
                      f"enabled true and api_key_ref {ref} there"))
    try:
        ai_rules.parse_ai_assist(document)
    except Exception as exc:  # noqa: BLE001 - a file from before a field was added: said, not fixed here
        warnings.append(f"{ai_rules.FILE_NAME} is not complete ({exc}) - run: dbabrain common upgrade-config")
    replaced = bool(written) and held is not None
    return response.emit(response.ok(
        "ai-key",
        message=(f"{'replaced' if replaced else 'stored'} the AI key as {ref} and switched the assistant on"
                 if written else f"{ref} already holds that key; the assistant is switched on"),
        data={"ref": ref, "written": bool(written), "replaced": replaced, "enabled": True,
              "settings_file": str(settings_path),
              "store": str(data_dir / "encrypted_secret_text.json"),
              "next": 'dbabrain telegram ai-ask "What do I set up next?"',
              "warnings": warnings}))


def _instance_add_command(argv: list[str]) -> int:
    """``instance-add`` — the CLI face of :mod:`dbabrain.common.instance_admin`.

    Its own usage line has advertised ``--key-base64`` since the day it was written and this
    function read only ``DBABRAIN_SECRET_KEY``, so the flag was accepted and silently ignored: an
    operator who passed it got "a password was given but no passphrase is available to encrypt
    it" while looking straight at the passphrase they had typed. It is parsed now, the same way
    ``run-sql`` and every other key-taking command here parses it.
    """
    import os

    from dbabrain.common import instance_admin
    from dbabrain.lib import response
    from dbabrain.lib.secret_text import set_key_env

    if argv and argv[0] in {"-h", "--help"}:
        print(instance_admin.USAGE)
        return 0
    if not argv:
        print(instance_admin.USAGE, file=sys.stderr)
        return response.emit(response.fail("instance-add", "no request given; see --help"))
    key, key_base64, code = _read_key_flags(argv[1:], instance_admin.USAGE, "instance-add")
    if code:
        return code
    try:
        set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    request, code = _read_json_request(argv[0], instance_admin.USAGE)
    if request is None:
        return code
    key = resolve_store_key() or None
    try:
        if (request.get("username") and request.get("password") is None and not request.get("password_ref") and hidden_input.stdin_is_a_console()):
            request = {**request, "password": hidden_input.hidden(f"Password of {request['username']} on {request.get('server_id')}")}
        if request.get("password") is not None:
            hidden_input.first_passphrase_again(DEFAULT_DATA_DIR, key)
        outcome = instance_admin.add_instance(request, key=key)
    except (instance_admin.InstanceAdminError, errors.Refused) as exc:
        return response.emit(response.fail("instance-add", str(exc)))
    if isinstance(request, dict) and request.get("keep_default"):
        # Nothing was registered: a login was filed beside the default, and `replaced` is that login.
        verb = "replaced" if outcome["replaced"] else "added"
        what = (f"login {outcome['credential_name']} on {outcome['server_id']}, beside its "
                "default")
    else:
        verb = "replaced" if outcome["replaced"] else "registered"
        what = f"{outcome['server_id']} ({outcome['db_type']})"
    return response.emit(response.ok(
        "instance-add",
        message=f"{verb} {what} - wrote {', '.join(outcome['files_written'])}",
        data=outcome))


def _app_command_set_command(argv: list[str]) -> int:
    """``app-command-set`` — the CLI face of :mod:`dbabrain.common.app_command_admin`."""
    from dbabrain.common import app_command_admin
    from dbabrain.lib import response

    if argv and argv[0] in {"-h", "--help"}:
        print(USAGE_APP_COMMAND_SET)
        return 0
    if not argv:
        print(USAGE_APP_COMMAND_SET, file=sys.stderr)
        return response.emit(response.fail("app-command-set", "no request given; see --help"))
    request, code = _read_json_request(argv[0], USAGE_APP_COMMAND_SET)
    if request is None:
        return code
    try:
        outcome = app_command_admin.set_app_command(request)
    except app_command_admin.AppCommandAdminError as exc:
        return response.emit(response.fail("app-command-set", str(exc)))
    return response.emit(response.ok(
        "app-command-set", message=outcome["message"], data=outcome))


def _sql_command_add_command(argv: list[str]) -> int:
    """``sql-command-add`` — the CLI face of :mod:`dbabrain.common.sql_task_admin`."""
    from dbabrain.common import sql_task_admin
    from dbabrain.lib import response

    if argv and argv[0] in {"-h", "--help"}:
        print(sql_task_admin.USAGE_COMMAND)
        return 0
    if not argv:
        print(sql_task_admin.USAGE_COMMAND, file=sys.stderr)
        return response.emit(response.fail("sql-command-add", "no request given; see --help"))
    request, code = _read_json_request(argv[0], sql_task_admin.USAGE_COMMAND)
    if request is None:
        return code
    try:
        outcome = sql_task_admin.add_sql_command(request)
    except sql_task_admin.SqlTaskAdminError as exc:
        return response.emit(response.fail("sql-command-add", str(exc)))
    verb = "replaced" if outcome["replaced"] else "registered"
    return response.emit(response.ok(
        "sql-command-add",
        message=f"{verb} sql_id {outcome['sql_id']} ({outcome['sql_code']}) - wrote "
                f"{', '.join(outcome['files_written'])}",
        data=outcome))


def _sql_target_add_command(argv: list[str]) -> int:
    """``sql-target-add`` — the CLI face of :mod:`dbabrain.common.sql_task_admin`."""
    from dbabrain.common import sql_task_admin
    from dbabrain.lib import response

    if argv and argv[0] in {"-h", "--help"}:
        print(sql_task_admin.USAGE_TARGET)
        return 0
    if not argv:
        print(sql_task_admin.USAGE_TARGET, file=sys.stderr)
        return response.emit(response.fail("sql-target-add", "no request given; see --help"))
    request, code = _read_json_request(argv[0], sql_task_admin.USAGE_TARGET)
    if request is None:
        return code
    try:
        outcome = sql_task_admin.add_sql_target(request)
    except sql_task_admin.SqlTaskAdminError as exc:
        return response.emit(response.fail("sql-target-add", str(exc)))
    verb = "replaced" if outcome["replaced"] else "registered"
    return response.emit(response.ok(
        "sql-target-add",
        message=f"{verb} target {outcome['target_no']} of sql_id {outcome['sql_id']} on "
                f"{outcome['server_id']} - wrote {', '.join(outcome['files_written'])}"
                + "".join(f" WARNING: {w}" for w in outcome["warnings"]),
        data=outcome))


def _remote_credential_add_command(argv: list[str]) -> int:
    """``remote-credential-add`` — the CLI face of :mod:`dbabrain.common.remote_credential_admin`."""
    import os

    from dbabrain.common import remote_credential_admin
    from dbabrain.lib import response
    from dbabrain.lib.secret_text import set_key_env

    usage = remote_credential_admin.USAGE
    if argv and argv[0] in {"-h", "--help"}:
        print(usage)
        return 0
    if not argv:
        print(usage, file=sys.stderr)
        return response.emit(response.fail("remote-credential-add", "no request given; see --help"))
    key, key_base64, code = _read_key_flags(argv[1:], usage, "remote-credential-add")
    if code:
        return code
    try:
        set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    request, code = _read_json_request(argv[0], usage)
    if request is None:
        return code
    key = resolve_store_key() or None
    try:
        if request.get("password") is not None:
            hidden_input.first_passphrase_again(DEFAULT_DATA_DIR, key)
        outcome = remote_credential_admin.add_remote_credential(request, key=key)
    except (remote_credential_admin.InstanceAdminError, errors.Refused) as exc:
        return response.emit(response.fail("remote-credential-add", str(exc)))
    verb = "replaced" if outcome["replaced"] else "registered"
    tail = (f"and wired cmd_access ({outcome['method']}) on {outcome['server_id']}"
            if outcome["cmd_access_written"]
            else "- no cmd_access block written, so nothing reaches the host yet")
    gone = ", ".join(f"{item['record']}.{item['field']} {item['was']} -> {item['now'] or 'not stated'}"
                     for item in outcome["replaced_fields"])
    return response.emit(response.ok(
        "remote-credential-add",
        message=f"{verb} {outcome['credential_name']} for {outcome['host']} {tail} - wrote "
                f"{', '.join(outcome['files_written'])}" + (f"; replaced: {gone}" if gone else ""),
        data=outcome))


def _build_showcase_command(argv: list[str]) -> int:
    """``build-showcase`` — the CLI face of :mod:`dbabrain.common.showcase`.

    The help text lives in that module beside the behaviour it describes.
    """
    from dbabrain.common import identifier_scan, showcase
    from dbabrain.lib import response

    if argv and argv[0] in {"-h", "--help"}:
        print(showcase.USAGE)
        return 0
    if not argv:
        print(showcase.USAGE, file=sys.stderr)
        return response.emit(response.fail("build-showcase", "no request given; see --help"))
    request, code = _read_json_request(argv[0], showcase.USAGE)
    if request is None:
        return code
    try:
        outcome = showcase.build(request, say=lambda line: print(line, file=sys.stderr, flush=True))
    except (showcase.ShowcaseError, identifier_scan.IdentifierScanError) as exc:
        return response.emit(response.fail("build-showcase", str(exc)))
    return response.emit(response.ok(
        "build-showcase",
        message=(f"{outcome['pages']} page(s) rewritten with {outcome['terms']} term(s) "
                 f"into {outcome['output']}"),
        data=outcome,
        metrics={"pages": outcome["pages"], "terms": outcome["terms"]}))

def _lift_example_command(argv: list[str]) -> int:
    """Refresh one `data/*.example.json` from the operator's own file."""
    from dbabrain.common.example_lift import LiftError, lift_example
    from dbabrain.lib import response

    if not argv:
        print(LIFT_EXAMPLE_USAGE, file=sys.stderr)
        return response.emit(response.fail("lift-example", "no request given; see --help"))
    request, code = _read_json_request(argv[0], LIFT_EXAMPLE_USAGE)
    if request is None:
        return code

    source = str(request.get("source") or "").strip()
    if not source:
        # The envelope, not a usage dump: a caller must not have to parse prose off stderr to
        # learn that its request was wrong. Usage still goes to stderr for the person.
        print(LIFT_EXAMPLE_USAGE, file=sys.stderr)
        return response.emit(response.fail(
            "lift-example", "'source' is required: the file to lift from."))
    default_dest = Path(source).with_suffix("").with_suffix(".example.json")
    dest = str(request.get("destination") or request.get("dest") or default_dest)

    try:
        summary = lift_example(
            source=source,
            dest=dest,
            blank_keys=tuple(request.get("blank_keys") or ()),
            write=bool(request.get("write", True)),
        )
    except LiftError as exc:
        return response.emit(response.fail("lift-example", str(exc)))

    # A finding is a fact about the source, not a failure of the command - the same distinction
    # `check-identifiers` makes. Callers gate on `data.identifier_hits`.
    return response.emit(response.ok(
        "lift-example", message=summary["message"], data=summary,
        metrics={"records": summary["records"], "identifier_hits": summary["identifier_hits"]},
    ))

# The standard notify levels. Routing itself moved to the Telegram app
# (`dbabrain.telegram.cli route|groups`) — `common` reads no Telegram settings; this list is only
# the vocabulary other commands here validate against.
_TELEGRAM_LEVELS = ("logging", "warning", "critical", "error", "test", "private")


def _metric_severity_command(argv: list[str]) -> int:
    """``metric-severity`` — the CLI face of :func:`config_admin.set_metric_severity_map`.

    JSON only, with no legacy flag form: ``severity_map`` is a mapping, and the flag spellings
    that would express one (``--map WARNING=LOGGING``, repeated) are a second syntax to learn for
    the one command that does not need it.
    """
    from dbabrain.lib import response

    if not argv or argv[0] in {"-h", "--help"}:
        print(METRIC_SEVERITY_USAGE, file=sys.stderr)
        return 2
    request, code = _read_json_request(argv[0], METRIC_SEVERITY_USAGE)
    if request is None:
        return code
    if "items" in request:
        # The list form: every remap or none, one write. A single remap's fields beside `items`
        # would say two things at once, so they are refused rather than merged into the list.
        stray = sorted(set(request) - {"items", "data_dir"})
        if stray:
            return response.emit(response.fail(
                "metric-severity", f"with items, a request takes only items and data_dir; also given: {stray}"))
        try:
            answer = config_admin.set_metric_severity_maps(request.get("items"), data_dir=request.get("data_dir"))
        except config_admin.ConfigAdminError as exc:
            return response.emit(response.fail("metric-severity", str(exc)))
        results = answer["items"]
        change_count = sum(len(result.get("changes") or []) for result in results)
        changed_count = sum(1 for result in results if result.get("changed"))
        return response.emit(response.ok(
            "metric-severity",
            message=f"{len(results)} remap(s): {changed_count} changed, {len(results) - changed_count} already so.",
            data={"ok": True, "changed": answer["changed"], "items": results},
            metrics={"change_count": change_count, "item_count": len(results)},
        ))
    try:
        result = config_admin.set_metric_severity_map(
            server_id=str(request.get("server_id") or ""),
            metric_code=str(request.get("metric_code") or ""),
            severity_map=request.get("severity_map"),
            metric_item=str(request.get("metric_item") or ""),
            note=str(request.get("note") or ""),
            data_dir=request.get("data_dir"),
        )
    except config_admin.ConfigAdminError as exc:
        return response.emit(response.fail("metric-severity", str(exc)))
    changes = result.get("changes") or []
    return response.emit(response.ok(
        "metric-severity",
        message=(f"{result.get('server_id')} {result.get('metric_code')}: "
                 + ("; ".join(str(line) for line in changes) if changes else "no change")),
        data=result,
        metrics={"change_count": len(changes)},
    ))


def _metric_env_command(argv: list[str]) -> int:
    """``metric-env`` - the CLI face of :func:`config_admin.set_metric_collector_env`."""
    from dbabrain.lib import response

    if not argv or argv[0] in {"-h", "--help"}:
        print(METRIC_ENV_USAGE, file=sys.stderr)
        return 2
    request, code = _read_json_request(argv[0], METRIC_ENV_USAGE)
    if request is None:
        return code
    try:
        result = config_admin.set_metric_collector_env(
            server_id=str(request.get("server_id") or ""),
            env=request.get("env"),
            metric_code=str(request.get("metric_code") or ""),
            data_dir=request.get("data_dir"),
        )
    except config_admin.ConfigAdminError as exc:
        return response.emit(response.fail("metric-env", str(exc)))
    changes = result.get("changes") or []
    return response.emit(response.ok(
        "metric-env",
        message=(f"{result.get('server_id')}: " + ("; ".join(changes) if changes else "no change")),
        data=result,
        metrics={"change_count": len(changes)},
    ))


def _instance_active_command(argv: list[str]) -> int:
    """``instance-active`` - the CLI face of :func:`config_admin.set_instance_active`."""
    from dbabrain.lib import response

    if not argv or argv[0] in {"-h", "--help"}:
        print(INSTANCE_ACTIVE_USAGE, file=sys.stderr)
        return 2
    request, code = _read_json_request(argv[0], INSTANCE_ACTIVE_USAGE)
    if request is None:
        return code
    try:
        result = config_admin.set_instance_active(
            server_id=str(request.get("server_id") or ""),
            active=request.get("active"),
            data_dir=request.get("data_dir"),
        )
    except config_admin.ConfigAdminError as exc:
        return response.emit(response.fail("instance-active", str(exc)))
    changes = result.get("changes") or []
    return response.emit(response.ok(
        "instance-active",
        message=(f"{result.get('server_id')}: "
                 + ("; ".join(str(line) for line in changes) if changes else f"already active={result['active']}")),
        data=result,
        metrics={"change_count": len(changes)},
    ))



def _config_data_dir(config_path: str, *, named: bool) -> Path | None:
    """The data dir a secret-touching command reads: the named config's own, or this node's.

    These four looked for ``data_dir`` on the loaded config - a field it does not have - and fell
    back to the process's default data dir when the config could not be read: ``rotate-password
    --config D:/other/config.json`` read and rewrote the secret store of whatever root the process
    stood in. A named config must load, and its own ``data/`` is used; with
    none named, ``None``: the node's own data dir, as ``data_sources`` resolves it for every other
    config-file command (``DBABRAIN_HOME`` / ``DBABRAIN_DATA_DIR``).
    """
    from dbabrain.lib.config import load_config
    from dbabrain.lib.paths import resolve_data_dir

    if not named:
        return None
    path = Path(config_path).expanduser()
    load_config(path)
    return resolve_data_dir(tool_root=path.resolve().parent)


def _rotate_password_command(argv: list[str]) -> int:
    """``rotate-password`` — the CLI face of :mod:`dbabrain.common.password_rotation`.

    Kept in the shared CLI rather than an app's: a password change is not owned by metrics, backup
    or Telegram, and every one of them breaks the same way when the store and the server disagree.

    The store write happens here rather than inside the rotation module so the plaintext source and
    the encrypted blob are updated together — the deploy regenerates the blob from the plaintext, so
    writing only one of them is silently undone on the next deploy.
    """
    from dbabrain.common import password_rotation
    from dbabrain.lib import errors, response
    from dbabrain.lib.secret_text import set_key_env

    source = ""
    config_path = "config.json"
    config_named = False
    key = key_base64 = None
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(ROTATE_PASSWORD_USAGE)
            return 0
        if token == "--config":
            config_path = rest.pop(0) if rest else config_path
            config_named = True
        elif token == "--key":
            key = rest.pop(0) if rest else None
        elif token in {"--key-base64", "--key_base64"}:
            key_base64 = rest.pop(0) if rest else None
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}\n\n{ROTATE_PASSWORD_USAGE}", file=sys.stderr)
            return 2

    if not source:
        print(ROTATE_PASSWORD_USAGE, file=sys.stderr)
        return 2
    try:
        set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    request, code = _read_json_request(source, ROTATE_PASSWORD_USAGE)
    if request is None:
        return code


    try:
        data_dir = _config_data_dir(config_path, named=config_named)
    except Exception as exc:  # noqa: BLE001 - every unreadable config is the same refusal.
        from dbabrain.lib import response as _response

        return _response.emit(_response.fail("rotate-password", _unreadable_config(config_path, exc)))

    try:
        # Each new password is stored the moment it is verified, before the next ref is touched,
        # and a store failure rolls that change back. Storing them all after every change had run
        # lost every password after the first store error.
        persist = None
        if not request.get("dry_run"):
            plaintext = request.get("plaintext_store", "secrets/secret_text.json")
            persist = password_rotation.store_writer(data_dir=data_dir,
                                                     plaintext_store=plaintext or None)
        outcome = password_rotation.rotate(request, data_dir=data_dir, persist=persist,
                                           echo=lambda line: print(line, file=sys.stderr, flush=True))
        if persist is not None:
            outcome["stored"] = sum(1 for item in outcome.get("results", []) if item.get("stored"))
            stranded = [item["password_ref"] for item in outcome.get("results", [])
                        if item.get("_new_password")]
            if stranded:
                # Store write AND rollback failed: the database holds a password nobody has.
                outcome["stranded"] = stranded
    except password_rotation.PasswordRotationError as exc:
        return response.emit(response.fail("rotate-password", str(exc)))
    except Exception as exc:  # noqa: BLE001 - report as a response like every other command.
        return response.emit(response.fail("rotate-password", str(exc)))

    # `strip_secrets` first, always: the outcome carries the passwords it just set, and the
    # envelope is printed, logged and forwarded. Redact before building the response, not after.
    safe = password_rotation.strip_secrets(outcome)
    refused = str(safe.pop("error", "") or "")
    if refused:
        return response.emit(response.fail("rotate-password", refused, data=safe, kind=errors.KIND_REFUSED,
                                           metrics={"rotated": 0, "failed": 0}))
    results = safe.get("results") or []
    # By status: a result carries no `ok`, and reading one made a clean rotation print
    # "rotated 0 of 1 login(s)" with failed=1.
    rotated = [item for item in results if item.get("status") == "SUCCESS"]
    failed = [item for item in results if item.get("status") == "FAILED"]
    message = f"rotated {len(rotated)} of {len(results)} login(s)"
    if outcome.get("ok"):
        return response.emit(response.ok(
            "rotate-password", message=message + ".", data=safe,
            metrics={"rotated": len(rotated), "failed": len(failed)}))
    reason = ("; ".join(f"{item.get('password_ref')}: {item.get('detail')}" for item in failed)
              or "rotation did not succeed")
    if outcome.get("stranded"):
        reason = ("LOCKED OUT: the new password of " + ", ".join(outcome["stranded"])
                  + " could not be stored and the rollback failed - reset it on the server by hand. "
                  + reason)
    return response.emit(response.fail(
        "rotate-password", reason, message=message + ".", data=safe,
        metrics={"rotated": len(rotated), "failed": len(failed)}))


def _check_secret_literals_command(argv: list[str]) -> int:
    """``check-secret-literals`` — is a value from the store sitting in a file that ships?

    The one scan here that *must* open the secret store, which is why it is its own command:
    ``check-identifiers`` promises to open nothing, and that promise is worth keeping.
    """
    from dbabrain.common import secret_literals
    from dbabrain.lib import response
    from dbabrain.lib.secret_text import resolve_cli_key

    source = ""
    config_path = "config.json"
    config_named = False
    key = None
    key_base64 = None
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(CHECK_SECRET_LITERALS_USAGE)
            return 0
        if token == "--config":
            config_path = rest.pop(0) if rest else config_path
            config_named = True
        elif token == "--key":
            key = rest.pop(0) if rest else None
        elif token in {"--key-base64", "--key_base64"}:
            key_base64 = rest.pop(0) if rest else None
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}", file=sys.stderr)
            print(CHECK_SECRET_LITERALS_USAGE, file=sys.stderr)
            return 2

    request, code = _read_json_request(source or "{}", CHECK_SECRET_LITERALS_USAGE)
    if request is None:
        return code

    from dbabrain.common import secret_literals as _sl  # noqa: F401 - imported above, kept explicit

    try:
        data_dir = _config_data_dir(config_path, named=config_named)
    except Exception as exc:  # noqa: BLE001 - every unreadable config is the same refusal.
        from dbabrain.lib import response as _response

        return _response.emit(_response.fail("check-secret-literals", _unreadable_config(config_path, exc)))

    try:
        resolved = resolve_cli_key(key, key_base64)
    except ValueError as exc:
        return response.emit(response.fail("check-secret-literals", str(exc)))

    try:
        outcome = secret_literals.scan(request, data_dir=data_dir, key=resolved)
    except Exception as exc:  # noqa: BLE001 - report as a response like every other command.
        return response.emit(response.fail("check-secret-literals", str(exc)))

    # `success` means the scan ran. A finding is a fact about the tree - the same distinction
    # `check-identifiers` and `check-secret` make. Callers gate on `data.hits`.
    print(secret_literals.format_report(outcome), file=sys.stderr)
    hits = int(outcome["hits"])
    return response.emit(response.ok(
        "check-secret-literals",
        message=(f"{hits} shipped file(s) hold a stored secret value; searched "
                 f"{outcome['secrets_searched']} value(s) across "
                 f"{outcome['files_scanned']} file(s)."),
        data=outcome,
        metrics={
            "hits": hits,
            "files_scanned": int(outcome["files_scanned"]),
            "secrets_searched": int(outcome["secrets_searched"]),
        },
    ))


def _check_identifiers_command(argv: list[str]) -> int:
    """``check-identifiers`` — the CLI face of :mod:`dbabrain.common.identifier_scan`.

    Read-only, and the one command here that opens nothing: no host, no database, no secret. It
    reads configuration to learn what to look for and then reads files. That matters because this
    is the check a release gate runs, and a gate that can *do* something is a gate nobody will let
    run unattended.
    """
    from dbabrain.common import identifier_scan

    source = ""
    config_path = "config.json"
    config_named = False
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(CHECK_IDENTIFIERS_USAGE)
            return 0
        if token == "--config":
            config_path = rest.pop(0) if rest else config_path
            config_named = True
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}\n\n{CHECK_IDENTIFIERS_USAGE}", file=sys.stderr)
            return 2

    request, code = _read_json_request(source or "{}", CHECK_IDENTIFIERS_USAGE)
    if request is None:
        return code

    from dbabrain.lib import response

    try:
        data_dir = _config_data_dir(config_path, named=config_named)
    except Exception as exc:  # noqa: BLE001 - every unreadable config is the same refusal.
        from dbabrain.lib import response as _response

        return _response.emit(_response.fail("check-identifiers", _unreadable_config(config_path, exc)))

    try:
        outcome = identifier_scan.scan(request, data_dir=data_dir)
    except identifier_scan.IdentifierScanError as exc:
        # Refused, not broken: nothing to search for, or nothing to read - a scan that would report
        # every tree clean. The export tells the two apart by `refused` (it says SKIPPED for this
        # one, and stops for anything else), which a message's wording cannot carry.
        return response.emit(response.fail("check-identifiers", str(exc), data={"refused": True}))
    except Exception as exc:  # noqa: BLE001 - report as a response like every other command.
        return response.emit(response.fail("check-identifiers", str(exc)))

    # `success` is *the scan ran*. A finding is a fact about the tree, and reporting it as a failed
    # command would make "dbabrain could not look" and "there are 177 identifiers" the same answer -
    # the same distinction `check-secret` makes. Callers gate on `data.hits`.
    print(identifier_scan.format_report(outcome), file=sys.stderr)
    hits = int(outcome["hits"])
    message = (
        f"{hits} hit(s) in {outcome['files_with_findings']} file(s) "
        f"from {outcome['identifiers_searched']} configured identifier(s)"
    )
    return response.emit(response.ok(
        "check-identifiers", message=message + ".", data=outcome,
        metrics={
            "hits": hits,
            "files_with_findings": int(outcome["files_with_findings"]),
            "files_scanned": int(outcome["files_scanned"]),
            "identifiers_searched": int(outcome["identifiers_searched"]),
        },
    ))


def _check_secret_command(argv: list[str]) -> int:
    """``check-secret`` — the CLI face of :mod:`dbabrain.common.secret_check`.

    Read-only sibling of ``rotate-password``: same JSON-object input, same target resolution, but it
    only proves a login rather than changing one. Kept next to it so an audit and a rotation cannot
    disagree about where a secret lives.
    """
    from dbabrain.common import secret_check
    from dbabrain.lib.secret_text import set_key_env

    source = ""
    config_path = "config.json"
    config_named = False
    key = key_base64 = None
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(CHECK_SECRET_USAGE)
            return 0
        if token == "--config":
            config_path = rest.pop(0) if rest else config_path
            config_named = True
        elif token == "--key":
            key = rest.pop(0) if rest else None
        elif token in {"--key-base64", "--key_base64"}:
            key_base64 = rest.pop(0) if rest else None
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}\n\n{CHECK_SECRET_USAGE}", file=sys.stderr)
            return 2

    try:
        set_key_env(key, key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    request, code = _read_json_request(source or "{}", CHECK_SECRET_USAGE)
    if request is None:
        return code


    try:
        data_dir = _config_data_dir(config_path, named=config_named)
    except Exception as exc:  # noqa: BLE001 - every unreadable config is the same refusal.
        from dbabrain.lib import response as _response

        return _response.emit(_response.fail("check-secret", _unreadable_config(config_path, exc)))

    from dbabrain.lib import response

    try:
        outcome = secret_check.check(request, data_dir=data_dir)
    except Exception as exc:  # noqa: BLE001 - report as a response like every other command.
        return response.emit(response.fail("check-secret", str(exc)))

    # `success` is *the audit ran*, the same distinction `check-credentials` makes: a secret that
    # cannot log in is a fact about the estate, and reporting it as a failed command would make
    # "dbabrain could not check" and "the password is wrong" the same answer. The per-secret verdicts
    # are `data.results`, and `data.ok` keeps the module's own meaning — every ref resolved to a
    # target — for callers that were reading it.
    summary = outcome.get("summary") or {}
    unresolved = [item for item in (outcome.get("results") or [])
                  if item.get("status") == "NO_TARGET"]
    counts = ", ".join(f"{status} {count}" for status, count in sorted(summary.items()))
    message = f"checked {outcome.get('selected', 0)} secret(s)" + (f": {counts}" if counts else "")
    if unresolved:
        message += f"; {len(unresolved)} could not be resolved to a target"
    return response.emit(response.ok(
        "check-secret", message=message + ".", data=outcome,
        metrics={"selected": int(outcome.get("selected") or 0), **{
            str(status).lower(): int(count) for status, count in summary.items()}},
    ))


def _inventory_summary_command(argv: list[str]) -> int:
    """``inventory-summary`` — the CLI face of :mod:`dbabrain.lib.inventory_render`.

    Both apps that render this summary now call the same code; this gives it a face of its own so
    the next caller has no reason to copy it a third time.
    """
    from dbabrain.lib import errors, inventory_render, response, sealed_tree as _sealed

    source = ""
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(INVENTORY_SUMMARY_USAGE)
            return 0
        if token == "--config":
            rest.pop(0) if rest else None
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}\n\n{INVENTORY_SUMMARY_USAGE}", file=sys.stderr)
            return 2

    request, code = _read_json_request(source or "{}", INVENTORY_SUMMARY_USAGE)
    if request is None:
        return code

    inventory = str(request.get("inventory") or inventory_render.DEFAULT_INVENTORY)
    if not Path(inventory).is_file():
        # Said, not raised as `[Errno 2]`: on a new install there is no inventory yet, and the
        # request can name one (rules R09).
        return response.emit(response.fail(
            "inventory-summary",
            f"no inventory at {inventory}: pass \"inventory\" (a database-inventory.json), or build "
            "one first with the inventory workflow."))
    date = str(request.get("date") or "").strip()
    if date and not re.fullmatch(r"\d{8}(?:_\d{6})?", date):
        # It becomes the start of a file's name: `../../x` was written outside output_dir.
        return response.emit(response.fail("inventory-summary", "date is a stamp, YYYYMMDD or YYYYMMDD_HHMMSS - nothing was written.",
                                           kind=errors.KIND_REQUEST))
    try:
        overlay = request.get("overlay")
        if overlay:
            # Merged in place, the overlay first; what it returns is how many servers it touched. Until 2.9 the two stood
            # in each other's place and that number was written over the inventory.
            canonical = json.loads(_sealed.read_opened(Path(inventory)).decode("utf-8-sig"))
            inventory_render._merge_overlay(  # noqa: SLF001 - same package
                json.loads(_sealed.read_opened(Path(str(overlay))).decode("utf-8-sig")), canonical)
            inventory_render._write_inventory(Path(inventory), canonical)  # noqa: SLF001
        result = inventory_render.build_inventory_summary(
            inventory=inventory,
            output_dir=str(request.get("output_dir") or "."),
            date=date or None,
        )
    except Exception as exc:  # noqa: BLE001 - report as a response like every other command.
        return response.emit(response.fail("inventory-summary", str(exc)))

    data = {"inventory": inventory}
    data.update(result if isinstance(result, dict) else {"result": result})
    return response.emit(response.ok(
        "inventory-summary",
        message=f"Wrote {data.get('file') or 'the summary'}.",
        data=data,
    ))


def read_app_commands(data_dir: str | Path | None = None) -> list[dict[str, Any]] | None:
    """The records in ``data/app_commands.json``, or ``None`` when the file is not there.

    ``None`` and ``[]`` are different answers: no file is "not configured", an empty list is a node
    configured to run nothing. Read here with the shared JSON reader rather than through
    ``dbabrain.db.ops_status``, because ``common`` may not import ``db``
    (``tests/tree/test_import_boundaries.py``).
    """
    from dbabrain.lib.json_io import load_json_file
    from dbabrain.lib.paths import DEFAULT_DATA_DIR

    path = Path(data_dir or DEFAULT_DATA_DIR) / "app_commands.json"
    if not path.is_file():
        return None
    payload = load_json_file(path)
    items = payload.get("app_commands") if isinstance(payload, dict) else payload
    return [item for item in (items or []) if isinstance(item, dict)]


#: What the last-run column says when the caller stated none - named, so it is not read as
#: "never ran".
LAST_RUNS_NOT_STATED = ("not stated - the store is not opened here; the caller states them "
                        "(/spbot_self_status does)")


def collect_self_status(config_path: str | None = None, *,
                        last_runs: dict[str, Any] | None = None,
                        store_error: str = "") -> tuple[dict[str, Any], Any]:
    """Everything ``self-status`` reports, as facts, and the config it was read with (or ``None``).

    One command since 0.24.0 (rules R43; ``db.cli self-status`` was a second door to this report and
    went, the operator's choice). Each app command's last run is in ``job_runs``, which ``common``
    may not open - so ``last_runs`` is the caller's to state (rules R09): the bot reads it from its
    node's store before it asks. ``None`` is "not stated", which the column says in words.
    """
    from dbabrain.common import self_status

    from dbabrain.lib.version import __version__
    from dbabrain.lib.paths import TOOL_ROOT

    public_version = None
    try:
        from dbabrain.lib.distribution import PUBLIC_VERSION as public_version
    except Exception:  # noqa: BLE001 - a build without the public literal still reports itself.
        public_version = None

    # The store is named, never connected to: this command has to keep answering when the store
    # is the thing that is down, which is exactly when someone asks what version is running.
    # An object (output_self_status_store), not a line: the answer is declared as one, and a line of
    # text failed it (2.3 - read-node's status view answered "store: Input should be a valid dictionary").
    store_facts = None
    # Bound before the try, not inside it: when there is no config this command still has to
    # answer - that is the whole point of it - and reading `config` in the call below then raised
    # UnboundLocalError instead. The private tree has a config.json at its root, so only the
    # public suite saw it.
    runtime_dir = None
    config = None
    try:
        from dbabrain.lib.config import load_config, resolve_config_path

        config = load_config(resolve_config_path("common", config_path))
        runtime_dir = getattr(config, "runtime_dir", None)
        store_config = getattr(config, "store", None)
        backend = getattr(store_config, "backend", None)
        if backend == "postgresql":
            postgres = getattr(store_config, "postgresql", None)
            # The SCHEMA is part of the answer, not a detail. On PostgreSQL the database is
            # routinely shared - one estate keeps the production store and every test node in one
            # `dbabrain` database, told apart only by schema - so a line ending at the database name
            # cannot answer "which store is this node on", which is the only reason to read it.
            # Asked on 2026-09-15 by an operator looking at exactly that line, with three schemas in
            # that database and no way to tell from here which one was live.
            port = getattr(postgres, "port", None)
            store_facts = {
                "backend": "postgresql",
                "host": str(getattr(postgres, "host", "") or ""),
                "port": port if isinstance(port, int) and not isinstance(port, bool) else None,
                "database": str(getattr(postgres, "database", "") or ""),
                "schema": str(getattr(postgres, "schema", "") or "").strip(),
                "username": str(getattr(postgres, "username", "") or ""),
            }
        elif backend:
            store_facts = {"backend": str(backend),
                           "path": str(getattr(getattr(store_config, "sqlite", None), "path", "") or "")}
    except Exception:  # noqa: BLE001 - no config is a fact about the install, not an error here.
        store_facts = None
        config = None

    # Resolved here rather than inside self_status: this is the composition root, and everything
    # else that module reports comes from the machine rather than from data/.
    try:
        from dbabrain.lib.data_sources import webhost_endpoints

        web_facts = webhost_endpoints(
            host=self_status.host_addresses().get("ip") or "",
            # Passed in, because whether this node can answer for its own address is a fact about
            # the runtime: in a container the socket's address is a bridge address nobody can
            # reach, and offering it as a link is worse than offering none.
            runtime=self_status.runtime())
    except Exception as exc:  # noqa: BLE001 - an unreadable config costs the links, not the report.
        web_facts = {"served_here": False, "error": str(exc)}

    facts = self_status.collect(
        tool_root=Path(TOOL_ROOT), version=__version__,
        public_version=public_version, store=store_facts,
        runtime_dir=runtime_dir, web=web_facts)

    # What this node schedules, from config; when each last ran, as the caller stated it.
    try:
        commands = read_app_commands()
        facts["apps"] = self_status.summarize_apps(
            commands, node_role=str(facts.get("node_role") or ""), last_runs=last_runs,
            store_error=store_error or ("" if last_runs is not None else LAST_RUNS_NOT_STATED))
    except Exception as exc:  # noqa: BLE001 - an unreadable file is a line, not a lost report.
        facts["apps"] = {"configured": 0, "state": "not configured", "items": [],
                         "error": f"app_commands.json cannot be read: {exc}"}
    return facts, config


def emit_self_status(facts: dict[str, Any], request: dict[str, Any]) -> int:
    """Print the report the way the request asked."""
    from dbabrain.common import self_status
    from dbabrain.lib import response

    listing = self_status.render(facts)
    if str(request.get("format") or "json").strip().lower() == "txt":
        print(listing)
        return 0
    # `format: txt` prints the listing and nothing else; the default prints the envelope and
    # nothing else, carrying the same listing under `data`. stdout is the answer, never both -
    # tests/common/test_common_cli_response_shape.py holds every command in this CLI to that.
    return response.emit(response.ok(
        "self-status",
        message=f"{facts['version']} on {(facts['host'] or {}).get('hostname')}",
        data={"listing": listing, **facts},
        metrics={"cores": (facts.get("cpu") or {}).get("cores")},
    ))


def _self_status_command(argv: list[str]) -> int:
    """``self-status`` - the installation describing itself.

    Distinct from the three status answers that already exist, and the distinction is the point:
    ``ops-status`` reads the store for whether the apps ran, ``host-facts`` reaches a monitored
    host over its cmd_access, ``worker-status`` drives the worker from the master. This one is
    the process reporting on itself and the machine under it, which is what nothing answered.
    """
    source = ""
    config_path = None
    rest = list(argv)
    while rest:
        token = rest.pop(0)
        if token in {"-h", "--help"}:
            print(SELF_STATUS_USAGE)
            return 0
        if token == "--config":
            config_path = rest.pop(0) if rest else None
        elif token in {"--key", "--key-base64", "--key_base64"}:
            # Taken and unused: a command line `upgrade-config` pointed here from `db.cli
            # self-status` (0.24.0) may still carry the key that door wanted for the store.
            rest.pop(0) if rest else None
        elif not source:
            source = token
        else:
            print(f"Unexpected argument: {token}\n\n{SELF_STATUS_USAGE}", file=sys.stderr)
            return 2

    request, code = _read_json_request(source or "{}", SELF_STATUS_USAGE)
    if request is None:
        return code
    from dbabrain.lib import response

    last_runs = request.get("last_runs")
    if last_runs is not None and not (isinstance(last_runs, dict)
                                      and all(isinstance(v, dict) for v in last_runs.values())):
        return response.emit(response.fail(
            "self-status", 'last_runs must be an object: {"<app code>": {"status", "started_at"}}.'))
    facts, _config = collect_self_status(config_path, last_runs=last_runs,
                                         store_error=str(request.get("store_error") or ""))
    return emit_self_status(facts, request)




def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # The reader holds the request to the reference entry of the command it was read for (R49).
    token = COMMAND.set(argv[0] if argv else "")
    try:
        return _dispatch(argv)
    except Exception as exc:  # noqa: BLE001 - every command answers in the envelope (rules R15).
        # A command that raised instead of answering left a traceback on stderr as its only report,
        # and a caller reading stdout could not tell a broken configuration from a crashed process.
        # `list-targets`, `sql-command-add`, `sql-target-add` and `lift-example` all did, given a
        # data folder holding one malformed file - found by the empty-configuration guard (R09).
        from dbabrain.lib import errors, response

        # The exception's kind travels with it (lib.errors): a caller decides by `error_kind`,
        # never by matching the sentence.
        return response.emit(response.fail(argv[0] if argv else "", f"{type(exc).__name__}: {exc}",
                                           kind=errors.kind_of(exc)))
    finally:
        COMMAND.reset(token)


def _dispatch(argv: list[str]) -> int:
    if not argv:
        print(USAGE, file=sys.stderr)
        return 2
    if argv[0] in {"-h", "--help"}:
        # The whole list, asked for. It fell through to the parser of the two commands that still have one, which
        # answered with those two as if there were no other.
        print(USAGE)
        return 0
    if argv[0] == "list-targets":
        from dbabrain.lib import data_sources as target_resolve
        from dbabrain.lib import response

        request, code = _optional_json_request(argv[1:], LIST_TARGETS_USAGE)
        if request is None and code:
            return code
        # The human listing was the *only* thing this printed until 2026-08-16, which made it one
        # of two commands a program could not consume at all. It is still one line away — behind
        # `format: txt` — because pasted runbook lines and the Telegram reply both want it.
        if str((request or {}).get("format") or "json").strip().lower() == "txt":
            print(target_resolve.format_target_list())
            return 0
        from dbabrain.lib.data_sources.target_resolve import target_count_message

        targets = target_resolve.list_target_instances()
        active = [item for item in targets if item.get("active", True)]
        return response.emit(response.ok(
            "list-targets",
            message=target_count_message(len(targets), len(active)),
            data={"targets": targets},
            metrics={"target_count": len(targets), "active_count": len(active)},
        ))
    if argv[0] == "run-sql":
        return _run_sql_command(argv[1:])
    if argv[0] == "run-cmd":
        return _run_cmd_command(argv[1:])
    if argv[0] == "trace-session":
        return _trace_session_command(argv[1:])
    if argv[0] == "metric-severity":
        return _metric_severity_command(argv[1:])
    if argv[0] == "instance-active":
        return _instance_active_command(argv[1:])
    if argv[0] == "metric-env":
        return _metric_env_command(argv[1:])
    if argv[0] == "rotate-password":
        return _rotate_password_command(argv[1:])
    if argv[0] == "check-secret":
        return _check_secret_command(argv[1:])
    if argv[0] == "check-identifiers":
        return _check_identifiers_command(argv[1:])
    if argv[0] == "check-secret-literals":
        return _check_secret_literals_command(argv[1:])
    if argv[0] == "lift-example":
        return _lift_example_command(argv[1:])
    if argv[0] == "build-showcase":
        return _build_showcase_command(argv[1:])
    if argv[0] == "instance-add":
        return _instance_add_command(argv[1:])
    if argv[0] == "app-command-set":
        return _app_command_set_command(argv[1:])
    if argv[0] == "sql-command-add":
        return _sql_command_add_command(argv[1:])
    if argv[0] == "sql-target-add":
        return _sql_target_add_command(argv[1:])
    if argv[0] == "remote-credential-add":
        return _remote_credential_add_command(argv[1:])
    if argv[0] == "secret-set":
        return _secret_set_command(argv[1:])
    if argv[0] == "secret-remove":
        return _secret_remove_command(argv[1:])
    if argv[0] == "seal-ssh-key":
        return _seal_ssh_key_command(argv[1:])
    if argv[0] == "sealed-file":
        return _sealed_file_command(argv[1:])
    # Retiring a server, one record per call, the leaf first. Spelled out: the listing's
    # guard reads the dispatch's names from this source.
    if argv[0] in {"entry-remove", "credential-remove", "instance-remove", "report-server-remove"}:
        return _retire_command(argv[0], argv[1:])
    if argv[0] == "ai-key":
        return _ai_key_command(argv[1:])
    # 1.0.0: this node's dbabrain key from dbabrain.dev - got (renewed) and read.
    if argv[0] in {"key-request", "key-renew", "key-status"}:
        from dbabrain.common import cli_dbabrain_key

        return cli_dbabrain_key.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] == "probe-host":
        return _probe_host_command(argv[1:])
    if argv[0] == "db-status":
        return _db_status_command(argv[1:])
    if argv[0] == "self-status":
        return _self_status_command(argv[1:])
    if argv[0] in {"restore-full", "restore-diff", "restore-log",
                   "restore-key", "restore-metadata", "verify-restore"}:
        from dbabrain.common import cli_restorestep

        return cli_restorestep.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] in {"describe-object", "due-check", "check-objects", "check-references",
                   "standardize-field-names", "upgrade-config"}:
        from dbabrain.common import cli_config_objects

        return cli_config_objects.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] in {"pack-backup", "pull-file", "push-file"}:
        from dbabrain.common import cli_filetransfer

        return cli_filetransfer.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] == "build-digest":
        from dbabrain.common import cli_build_digest

        return cli_build_digest.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] == "file-checksum":
        from dbabrain.common import cli_filechecksum

        return cli_filechecksum.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] == "copy-files":
        from dbabrain.common import cli_filecopy

        return cli_filecopy.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] in {"list-backup-files", "prune-backup-files"}:
        from dbabrain.common import cli_backup_files

        return cli_backup_files.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] in {"list-databases", "list-schemas", "list-jobs",
                   "create-table-from-xlsx"}:
        from dbabrain.common import cli_catalog

        return cli_catalog.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] in {"table-info", "object-source", "db-activity", "query-plan"}:
        from dbabrain.common import cli_inspect

        return cli_inspect.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] == "compare-databases":
        from dbabrain.common import cli_compare

        return cli_compare.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] == "copy-schema":
        from dbabrain.common import cli_schema

        return cli_schema.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] in {"delete-file", "delete-files"}:
        from dbabrain.common import cli_delete_files

        return cli_delete_files.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] in {"delete-verified-file", "delete-empty-folder", "delete-verified-files", "delete-empty-folders"}:
        # 0.37.0: one file whose every fact is stated and true on the host, or one empty folder - or a
        # list of them, each item checked and removed by its own script, over one connection.
        from dbabrain.common import cli_delete_verified

        return cli_delete_verified.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] == "list-files":
        # 0.37.0: every entry under a folder, its kind and bytes, no hash - the repository check.
        from dbabrain.common import cli_listfiles

        return cli_listfiles.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] == "read-file":
        # 0.37.0: one small file's bytes, proven on arrival - a backup certificate for the vault.
        from dbabrain.common import cli_readfile

        return cli_readfile.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] in {"encrypt-file", "verify-encrypted-file", "fetch-decrypted-file", "decrypt-on-host"}:
        # 0.37.0: one backup file encrypted with age at the repository, then proven by decrypting it.
        from dbabrain.common import cli_repoencrypt

        return cli_repoencrypt.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] in {"prepare-staging", "finish-staging", "backup-chain", "copy-backup-dir",
                   "prune-staged-backups"}:
        from dbabrain.common import cli_backup_copy

        return cli_backup_copy.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] in {"smb-list", "smb-get", "smb-delete", "smb-credential"}:
        # 0.24.0: a Windows share, reached here rather than by each app (rules R10).
        from dbabrain.common import cli_smb

        return cli_smb.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] == "run-sqlcmd":
        from dbabrain.common import cli_sqlcmd

        return cli_sqlcmd.run(argv[1:], read_request=_read_json_request)
    if argv[0] == "metric-batch":
        # 0.24.0: the metrics app's execution, one process per target (rules R03, R10).
        from dbabrain.common import cli_metric_batch

        return cli_metric_batch.run(argv[1:], read_request=_read_json_request)
    if argv[0] in {"create-db-docker", "move-db-docker"}:
        from dbabrain.common import cli_docker_db

        return cli_docker_db.run(argv[0], argv[1:], read_request=_read_json_request)
    if argv[0] == "backup-database":
        from dbabrain.common import cli_backup

        return cli_backup.run(argv[1:], read_request=_read_json_request)
    if argv[0] == "backup-stop":
        # 0.34.0: the run's process tree on its host first, then its sessions.
        from dbabrain.common import cli_backup_stop

        return cli_backup_stop.run(argv[1:], read_request=_read_json_request)
    if argv[0] == "check-credentials":
        # 0.24.0, from the root package (rules R41): its two resolvers are lib's now.
        from dbabrain.common import cli_check_credentials

        return cli_check_credentials.run(argv[1:])
    if argv[0] in {"init", "guide", "encrypt-secret", "export-data", "import-data"}:
        # The tool root's own commands, moved here from the root package in 0.24.0 (rules R41).
        from dbabrain.common import cli_tool_root

        return cli_tool_root.run(argv[0], argv[1:], read_request=_read_json_request,
                                 read_key_flags=_read_key_flags)
    if argv[0] == "inventory-summary":
        return _inventory_summary_command(argv[1:])
    if argv[0] == "fetch-file":
        return _file_transfer_command(argv[1:], "fetch")
    if argv[0] == "send-file":
        return _file_transfer_command(argv[1:], "send")
    if argv[0] == "pack-files":
        return _file_transfer_command(argv[1:], "pack")
    if argv[0] == "relay-file":
        return _file_transfer_command(argv[1:], "relay")
    if argv[0] == "host-facts":
        return _gate_command(argv[1:], HOST_FACTS_USAGE, "host-facts")
    if argv[0] == "host-service":
        return _gate_command(argv[1:], HOST_SERVICE_USAGE, "host-service")
    if argv[0] == "host-restart":
        return _gate_command(argv[1:], HOST_RESTART_USAGE, "host-restart")
    if argv[0] == "host-updates":
        return _gate_command(argv[1:], HOST_UPDATES_USAGE, "host-updates")
    if argv[0] == "ask":
        return _ask_command(argv[1:])
    if argv[0] == "authorize":
        return _gate_command(argv[1:], AUTHORIZE_USAGE, "authorize")
    if argv[0] in {"shrink-log", "kill-spid", "start-job", "disable-job"}:
        return _gate_command(argv[1:], EMERGENCY_USAGE, argv[0])
    if argv[0] in {"sqlserver-precheck", "sqlserver-apply-cu", "sqlserver-verify-build"}:
        return _gate_command(argv[1:], SQLSERVER_PATCH_USAGE, argv[0])
    if argv[0] in {"sqlserver-export-instance", "sqlserver-replay-instance",
                   "sqlserver-verify-instance"}:
        return _gate_command(argv[1:], SQLSERVER_INSTANCE_USAGE, argv[0])
    if argv[0] not in {"add-sql", "metric-toggle"}:
        from dbabrain.lib import errors, response

        why = f"common has no command {argv[0]!r}; dbabrain common --help lists every one it has."
        return response.emit(response.fail(argv[0], why, kind=errors.kind_of(errors.RequestError(why))))
    return config_admin.main(argv)


if __name__ == "__main__":
    # The answer leaves as UTF-8 when stdout is a pipe: transport.common_cli, this CLI's one client,
    # decodes UTF-8, and a Windows pipe defaults to the ANSI code page - so every non-ASCII
    # character in an answer arrived as U+FFFD, the em dash of an "already exists" refusal among
    # them (found testing create-db-docker on the labs). A console keeps its own.
    if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
