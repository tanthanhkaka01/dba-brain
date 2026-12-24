"""The opt-in that lets a SQL Server backup or restore also carry its instance metadata.

A SQL Server backup covers user databases only — ``mssql_backup_database.sh`` selects
``WHERE database_id > 4``, so ``master``, ``msdb`` and ``model`` are excluded and every login,
server role, permission, credential, linked server, Agent job and ``sp_configure`` value is
absent after a restore. Oracle and PostgreSQL need no equivalent: RMAN ``DUPLICATE`` and
``pg_basebackup`` are physical, whole-instance, and carry that state inside the data itself.

:mod:`dbabrain.common.sqlserver_instance` closes the gap. This module is only the **switch**, and
it is deliberately a small one:

* A backup or restore entry with **no** ``server_metadata`` block behaves exactly as it did
  before this existed. That is the whole design constraint — the scheduled MSSQL flows have been
  running for months and must not change because a capability was added next to them.
* ``"enabled": false`` is the same as absent.
* ``artifacts`` is an **array naming what to include**, so an operator turns on logins and Agent
  jobs without also taking ``sp_configure`` — the setting most likely to be unwanted on a
  different machine. Omitted or empty means every artifact the policy declares.

The block, on a backup entry::

    "server_metadata": {
        "enabled": true,
        "artifacts": ["logins", "server_roles", "permissions", "agent_jobs"]
    }

and on a restore entry::

    "server_metadata": {
        "enabled": true,
        "artifacts": ["logins", "server_roles", "permissions"],
        "phases": ["pre-database", "post-database"]
    }

**No target is stated.** The entry already says where it restores to - ``target_server_id`` names
the host and ``target_container`` names the container on it - and ``db_instances.json`` already
says which SQL Server instance that container is. :func:`resolve_replay_target` follows that
chain. A third field repeating the answer would be a second place for the same fact to live, and
the two would drift the first time a container was renamed. ``"target": "<server_id>"`` remains
available as an override for the one case the chain cannot answer: an instance that is not in the
inventory at all.

``phases`` exists because the two halves are not interchangeable: ``pre-database`` must run
before the databases are restored or their users are orphaned, and ``post-database`` after,
because Agent job steps name databases that have to exist. Listing only one is a legitimate
choice (restore the logins now, the jobs later); listing neither means both.
"""

from __future__ import annotations

from dbabrain.lib import errors
import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from dbabrain.backup_restore import events
from dbabrain.lib import instance_bundle
from dbabrain.lib.paths import TOOL_ROOT
from dbabrain.lib.declared import declared

#: A restore that names no phases runs both, in this order.
DEFAULT_PHASES = (instance_bundle.PRE_DATABASE, instance_bundle.POST_DATABASE)

#: Where a bundle lives on the dbabrain node, under the SOURCE instance's ``server_id``.
BUNDLE_ROOT = TOOL_ROOT / "runtime" / "instance_bundles"


def instance_bundle_dir(server_id: str) -> Path:
    """The bundle directory for one source instance, on the machine dbabrain runs on.

    **Not** ``<backup_dir>/server``, which is what the config's ``note`` fields promised and what
    the first cut of this assumed. ``backup_dir`` is a path *inside the database container on the
    remote host* - ``/var/opt/mssql/backup/dbops`` on 203.0.113.188 - reachable only over SSH by
    the backup script. The export is not a shell step: it is a TDS connection made from the dbabrain
    node, so :func:`sqlserver_instance.export_instance` writes with a local ``Path.write_text``
    and can only write where dbabrain itself runs. Pointing it at the container path would have
    silently created ``/var/opt/mssql/backup/dbops/server`` **on the worker**, next to nothing.

    Keying on the source ``server_id`` is what lets the two halves meet without another config
    field: the backup entry exports under its ``server_id``, and the restore entry's ``server_id``
    *is* that same source instance, so the restore finds the bundle by asking the same question.
    ``runtime/`` is a bind mount on the worker, so a bundle outlives the container.
    """
    name = str(server_id or "").strip() or "unknown"
    return BUNDLE_ROOT / name


class ServerMetadataConfigError(errors.ConfigError):
    """The ``server_metadata`` block is present but cannot be honoured as written."""


#: A plan field the parser derives from the block rather than reads as one of its keys.
_READ_OFF_THE_BLOCK = "read_off_the_block"


@dataclass(frozen=True)
class ServerMetadataPlan:
    """What one backup or restore entry asked for. ``enabled=False`` means do nothing."""

    enabled: bool = False
    artifacts: tuple[str, ...] = ()
    target: str = ""
    phases: tuple[str, ...] = DEFAULT_PHASES
    on_unsupported: str = "skip"
    #: The keys of the block its command's request declares (``credential_name`` ...), carried into it. Read
    #: off the block, never a key of it - so not one of the block's own fields (:func:`block_fields`).
    extras: dict[str, Any] = field(default_factory=dict, metadata={_READ_OFF_THE_BLOCK: True})
    #: Why the block is as it is - the operator's words, read back through Telegram. The block's own: it was
    #: carried into the export's request as an extra until 2.5.0 and refused there.
    note: str = ""
    #: A restore's bundle (0.40.0): ``node`` (where the export writes it), ``server`` (``server_id`` and
    #: ``path``) or ``repository`` (``path`` on the source's repository, sealed with age).
    source: str = "node"
    server_id: str = ""
    path: str = ""
    #: How long listing a ``server`` source's folder may take - stated with that source.
    listing_timeout_seconds: int = 0
    #: A backup's: where its offload carries the bundle on the repository - ``""``: not carried.
    repository_path: str = ""
    #: A restore's: the Agent jobs it replays are created enabled (``True``) or disabled (``False``) - stated whenever
    #: its post-database phase replays them, never a default: the 14 jobs of one restore came enabled on their source
    #: schedules, some reaching the source's linked servers. ``None``: not stated, and the run is refused by name
    #: (lib.restore.stated).
    agent_jobs_enabled: bool | None = None

    def request(self, **overrides: Any) -> dict[str, Any]:
        """The JSON object handed to ``dbabrain.common.cli sqlserver-*-instance``.

        Built here rather than by each caller so the two sides cannot drift into passing
        different shapes for the same configured intent.
        """
        payload: dict[str, Any] = dict(self.extras)
        if self.artifacts:
            payload["include"] = list(self.artifacts)
        payload.update(overrides)
        return payload


#: Where a restore reads its bundle (``instance_bundle_store.SOURCES``) - repeated here: this module is
#: read while a config entry is validated, before anything that fetches is imported.
_SOURCES = ("node", "server", "repository")


def block_fields() -> frozenset[str]:
    """The keys the block declares itself: the plan's fields, each read off the block by its own name.

    The plan IS the block's declaration - a field added to it is a key the block takes, with nothing else
    to keep in step. ``extras`` is not one: it is what the parser carries for the request."""
    return frozenset(item.name for item in fields(ServerMetadataPlan) if not item.metadata.get(_READ_OFF_THE_BLOCK))


def request_fields(command: str) -> frozenset[str]:
    """The fields the request of ``command`` declares, as the reference has them (``lib.models``, rendered from
    it): what may cross from the block into that request.

    Read from the reference and never listed here: ``input_sqlserver_instance`` was made strict, and the block's
    ``note``, carried as an extra, then refused every SQL Server FULL's export - the list of what not to carry
    was the parser's own, and a key it did not name crossed."""
    from dbabrain.lib import models

    model = models.MODELS[models.COMMAND_REQUESTS[command]]
    return frozenset(info.alias or name for name, info in model.model_fields.items())


def _command_of(for_restore: bool) -> str:
    """The command the block's request goes to: a restore replays, a backup exports."""
    from dbabrain.backup_restore import instance_metadata

    return instance_metadata.REPLAY_COMMAND if for_restore else instance_metadata.EXPORT_COMMAND


def _refuse_undeclared(raw: dict[str, Any], *, label: str, for_restore: bool) -> None:
    """A key neither the block nor its request declares is refused by name, never carried and never dropped.

    Carried, the command refuses it at the run (``Extra inputs are not permitted``) - after a good backup, its
    export lost; dropped, a misspelled field is silently not applied. Either is found only at the restore
    that needed it, so it is found here, when the entry is read."""
    command = _command_of(for_restore)
    own, carried = block_fields(), request_fields(command)
    undeclared = sorted(str(key) for key in raw if key not in own and key not in carried)
    if undeclared:
        from dbabrain.lib import models

        raise ServerMetadataConfigError(
            f"{label}: server_metadata.{', server_metadata.'.join(undeclared)} - declared neither by the block "
            f"({', '.join(sorted(own))}) nor by {models.COMMAND_REQUESTS[command]}, the request of {command} it "
            "is carried into. Remove it, or correct its name.")


def parse_server_metadata(
    raw: Any, *, label: str, for_restore: bool = False, db_type: str = "sqlserver"
) -> ServerMetadataPlan:
    """Read the block off a backup/restore entry. Absent or disabled -> an inert plan.

    Validation is strict about what it *does* accept, because the failure mode of a typo here is
    silence: a misspelled artifact name would simply not be exported, and nobody discovers that
    until the restore that needed it.
    """
    if raw in (None, {}, False):
        return ServerMetadataPlan()
    if not isinstance(raw, dict):
        raise ServerMetadataConfigError(
            f"{label}: server_metadata must be an object, got {type(raw).__name__}."
        )
    # Before `enabled` is read: a block switched off by a misspelled `enabled` is the silence this refuses.
    _refuse_undeclared(raw, label=label, for_restore=for_restore)
    if not bool(raw.get("enabled", False)):
        return ServerMetadataPlan()

    if str(db_type or "").lower() != "sqlserver":
        raise ServerMetadataConfigError(
            f"{label}: server_metadata applies to SQL Server only (this entry is "
            f"db_type={db_type!r}). Oracle and PostgreSQL carry server-level state inside their "
            "physical backups already, so there is nothing for it to do."
        )

    # The policy is read through `data_sources` — the one reader of the data folder — and ordered
    # by `lib`. Neither half is an operation, so neither goes through the CLI: this runs while a
    # config entry is being validated, long before anything is connected to.
    from dbabrain.lib import data_sources

    known = set(instance_bundle.artifacts_in_order(
        data_sources.load_sqlserver_instance_policy()))
    artifacts = raw.get("artifacts") or []
    if isinstance(artifacts, str):
        raise ServerMetadataConfigError(
            f"{label}: server_metadata.artifacts must be an array, not a string."
        )
    artifacts = tuple(str(name).strip() for name in artifacts if str(name).strip())
    unknown = sorted(set(artifacts) - known)
    if unknown:
        raise ServerMetadataConfigError(
            f"{label}: unknown server_metadata artifact(s) {', '.join(unknown)}. "
            f"Known: {', '.join(sorted(known))}."
        )

    phases = raw.get("phases") or []
    if isinstance(phases, str):
        phases = [phases]
    phases = tuple(str(item).strip().lower() for item in phases if str(item).strip())
    bad_phase = [item for item in phases if item not in DEFAULT_PHASES]
    if bad_phase:
        raise ServerMetadataConfigError(
            f"{label}: server_metadata.phases may only contain "
            f"{' / '.join(DEFAULT_PHASES)}; got {', '.join(bad_phase)}."
        )

    # Optional. The restore entry plus the inventory already answer this; see
    # resolve_replay_target. Stated only to override a chain that cannot resolve.
    target = str(raw.get("target") or "").strip()

    # Stated since 2.1 (lib.restore.stated); left out, the block loads on what it ran on and its run is
    # refused by name.
    from dbabrain.lib.restore import stated as record_stated

    on_unsupported = str(raw.get("on_unsupported") or record_stated.METADATA_ON_UNSUPPORTED_RAN_ON).strip().lower()
    if on_unsupported not in {"skip", "fail"}:
        raise ServerMetadataConfigError(
            f"{label}: server_metadata.on_unsupported must be 'skip' or 'fail'."
        )

    # Where the bundle is read from, or carried to (0.40.0): stated when the block is on, never a
    # default - a restore that read the wrong bundle replays another instance's logins.
    source, server_id, path, repository_path, listing_timeout = "node", "", "", "", 0
    if for_restore:
        # Left out, the entry still loads - one entry must not stop its file - and is refused inside its
        # own run (lib.restore.stated: source, server_id, path). A value that is not one of them is a typo.
        source = str(raw.get("source") or record_stated.METADATA_SOURCE_RAN_ON).strip().lower()
        if source not in _SOURCES:
            raise ServerMetadataConfigError(
                f"{label}: server_metadata.source must be one of {', '.join(_SOURCES)} "
                f"(where the bundle is read from), got {raw.get('source')!r}.")
        server_id = str(raw.get("server_id") or "").strip()
        path = str(raw.get("path") or "").strip()
        if source == "server":
            from dbabrain.lib import integrity

            listing_timeout = integrity.tuning_value(
                raw, "listing_timeout_seconds", ran_on=integrity.BUNDLE_LISTING_TIMEOUT_SECONDS, low=10,
                high=86400, label=f"{label}: server_metadata")
    else:
        repository_path = str(raw.get("repository_path") or "").strip()
    agent_jobs_enabled = raw.get("agent_jobs_enabled")
    if agent_jobs_enabled is not None and (not for_restore or not isinstance(agent_jobs_enabled, bool)):
        raise ServerMetadataConfigError(
            f"{label}: server_metadata.agent_jobs_enabled is a restore's, true or false (whether the Agent jobs it "
            f"replays are created enabled), got {agent_jobs_enabled!r}"
            + ("" if for_restore else " on a backup entry, which replays nothing") + ".")
    if for_restore and "database_mappings" in raw:
        # The replay's request declares it, so it would cross as an extra: the entry's own database_mappings /
        # restore_all_databases say which databases land under which names, once.
        raise ServerMetadataConfigError(
            f"{label}: server_metadata.database_mappings - the databases a restore lands are its entry's own "
            "database_mappings or restore_all_databases, which its Agent jobs follow. Remove it from the block.")

    # What crosses into the request is what that request declares, and only what the block does not read
    # itself: a restore block's `server_id` names where its bundle is, not the instance the replay goes to.
    own, carried = block_fields(), request_fields(_command_of(for_restore))
    extras = {key: value for key, value in raw.items() if key not in own and key in carried}
    return ServerMetadataPlan(
        enabled=True,
        artifacts=artifacts,
        target=target,
        phases=phases or DEFAULT_PHASES,
        on_unsupported=on_unsupported,
        extras=extras,
        note=str(raw.get("note") or ""),
        source=source,
        server_id=server_id,
        path=path,
        repository_path=repository_path,
        listing_timeout_seconds=listing_timeout,
        agent_jobs_enabled=agent_jobs_enabled,
    )


def replays_agent_jobs(plan: Any) -> bool:
    """Whether a restore's block replays Agent jobs: on, with its post-database phase, and ``agent_jobs`` among its
    artifacts (none named: every one)."""
    return (bool(getattr(plan, "enabled", False)) and instance_bundle.POST_DATABASE in tuple(plan.phases)
            and (not plan.artifacts or "agent_jobs" in plan.artifacts))


def resolve_replay_target(
    plan: ServerMetadataPlan,
    *,
    target_server_id: str,
    target_container: str,
    source_server_id: str = "",
    target_host: str = "",
    data_dir: str | Path | None = None,
) -> str:
    """Which SQL Server instance a restore should replay onto.

    Four steps, in order, and each is answering a question the config has already been asked:

    1. ``server_metadata.target`` if the operator stated one - the override.
    2. ``target_server_id`` itself, when it already names a SQL Server instance rather than a
       host. Some entries restore into an instance directly.
    3. The host + container pair: find the inventory's SQL Server instance whose
       ``instance_name`` is ``target_container`` on that host's ip. This is the script path's
       normal route - ``CLOUD2-203-0-113-121-HOST`` + ``mssql_ha_cloud2-primary`` resolves to
       ``CLOUD2-203-0-113-121-MSSQL-1433``.
    4. ``target_host`` alone, an ip, when there is no container to name. The engine path restores
       through an SMB share and a ``sqlcmd`` connection rather than into a container, so its entry
       has no ``target_container`` to match on - what it does have is the target's ip. One SQL
       Server instance at that ip resolves; more than one is ambiguous and raises, exactly as a
       duplicate container name does.

    An ambiguous or absent match raises rather than guessing. Replaying logins onto the wrong
    instance is not an error anyone notices quickly.
    """
    if plan.target:
        return plan.target

    targets = _inventory_instances(data_dir)
    by_id = {str(item.server_id): item for item in targets}

    # The target only - never the source's id (rules R47): replaying logins onto the source
    # would be the one target that is certainly wrong.
    host_id = str(target_server_id or "").strip()
    if not host_id and not str(target_host or "").strip():
        raise ServerMetadataConfigError(
            "server_metadata has nothing to replay onto: the entry names no target_server_id "
            "(and no target host).")
    named = by_id.get(host_id)
    if named is not None and str(getattr(named, "db_type", "")).lower() == "sqlserver":
        return host_id

    host_ip = (str(getattr(named, "ip", "") or "") if named is not None else "") or str(target_host or "").strip()
    container = str(target_container or "").strip()
    if not container:
        # No container to match on. An ip still identifies the instance whenever the host runs
        # exactly one SQL Server, which is what the engine path's targets look like.
        by_ip = [item for item in targets
                 if str(getattr(item, "db_type", "")).lower() == "sqlserver"
                 and host_ip and str(getattr(item, "ip", "")) == host_ip]
        if len(by_ip) == 1:
            return str(by_ip[0].server_id)
        if len(by_ip) > 1:
            raise ServerMetadataConfigError(
                f"{host_ip} runs more than one SQL Server instance "
                f"({', '.join(sorted(str(m.server_id) for m in by_ip))}) and the entry names no "
                "container. Set server_metadata.target to say which one."
            )
        raise ServerMetadataConfigError(
            f"{host_id or host_ip or '<no target>'}: cannot tell which SQL Server instance to "
            "replay onto - the entry names no SQL Server target_server_id, no target_container, "
            "and no registered SQL Server instance sits at its ip. "
            'Set server_metadata.target to the instance\'s server_id.'
        )

    matches = [
        item for item in targets
        if str(getattr(item, "db_type", "")).lower() == "sqlserver"
        and container in (str(getattr(item, "instance_name", "")), str(getattr(item, "container_name", "")))
        and (not host_ip or str(getattr(item, "ip", "")) == host_ip)
    ]
    if len(matches) == 1:
        return str(matches[0].server_id)
    if not matches:
        raise ServerMetadataConfigError(
            f"No SQL Server instance in db_instances.json matches container "
            f"{container!r}{f' on {host_ip}' if host_ip else ''}. Register it, or set "
            "server_metadata.target to its server_id."
        )
    raise ServerMetadataConfigError(
        f"Container {container!r} matches more than one instance "
        f"({', '.join(sorted(str(m.server_id) for m in matches))}). Set server_metadata.target "
        "to say which one."
    )


def _inventory_instances(data_dir: str | Path | None = None) -> list:
    """Every instance ``db_instances.json`` holds - active or not, collected or not.

    The resolver read the METRIC targets until 0.26.0, and those are the active instances with
    metrics on. A restore target is very often neither: every lab instance is ``active: false``
    with metrics off, so a lab target was never found and the replay refused *No SQL Server instance
    matches container* - though the entry named it exactly. Whether an instance is monitored has
    nothing to do with whether logins can be replayed onto it.

    A lab's container is in ``container_name``; older inventories put it in ``instance_name``.
    Both are matched.
    """
    from types import SimpleNamespace

    from dbabrain.lib import data_sources

    instances = data_sources.load_db_instances(data_dir)
    return [SimpleNamespace(server_id=str(item.get("server_id") or ""),
                            db_type=str(item.get("db_type") or ""),
                            ip=str(item.get("ip") or ""),
                            instance_name=str(item.get("instance_name") or ""),
                            container_name=str(item.get("container_name") or ""))
            for item in instances if str(item.get("server_id") or "").strip()]


@declared(answers="output_server_metadata_summary")
def summarize(result: dict[str, Any] | None) -> dict[str, Any]:
    """The few fields of an export/replay report worth keeping in ``job_runs.metadata_json``.

    The full report carries every gate and every fact it was decided from - hundreds of lines for
    an instance with a real login set. That belongs in the evidence file it already writes, not
    duplicated into a run row that an operator reads through Telegram.
    """
    if not result:
        return {}
    summary: dict[str, Any] = {
        "ok": bool(result.get("ok", False)),
        "status": str(result.get("status") or ""),
    }
    error = str(result.get("error") or "")
    if error:
        summary["error"] = error[:500]
    blockers = result.get("blockers") or []
    if blockers:
        summary["blockers"] = [str(name) for name in blockers][:10]
    evidence = str(result.get("evidence_file") or "")
    if evidence:
        summary["evidence_file"] = evidence
    # What a WARN warned about, gate by gate (the chat once read "replayed · WARN" while a linked
    # server had been skipped for a missing secret and two Windows logins did not exist on the target
    # - the reader could not tell without the evidence file).
    gates = result.get("gates") or []
    # 400: a warning names the logins it is about and what to run - cut at 200 a drill's step 3 ended
    # "ALTER LOGIN ." (1.5.0).
    warned = [f"{gate.get('name')}: {' '.join(str(gate.get('detail') or '').split())[:400]}"
              for gate in (gates if isinstance(gates, list) else [])
              if isinstance(gate, dict) and str(gate.get("status") or "").upper() == "WARN"]
    if warned:
        summary["warnings"] = warned[:5]
    # What FAILED, gate by gate, with why (1.5.0): a drill once said only "blocked by
    # replay.logins", and the 9 logins and their 15010 were in an evidence file on the worker.
    failed = [_failure_said(gate) for gate in (gates if isinstance(gates, list) else [])
              if isinstance(gate, dict) and str(gate.get("status") or "").upper() == "FAIL"]
    if failed:
        summary["failures"] = failed[:5]
    replayed = [f"{str(gate.get('name'))[len('replay.'):]}: {' '.join(str(gate.get('detail') or '').split())[:120]}"
                for gate in (gates if isinstance(gates, list) else [])
                if isinstance(gate, dict) and str(gate.get("name") or "").startswith("replay.")
                and str(gate.get("name")).count(".") == 1 and str(gate.get("status") or "").upper() == "OK"
                and str(gate.get("name")) != "replay.include"]
    if replayed:
        summary["replayed"] = replayed[:10]
    # What the replay left out on purpose, and why: the Agent jobs of databases the restore did not land.
    left_out = [f"{str(gate.get('name'))[len('replay.'):-len('.left_out')]}: "
                f"{' '.join(str(gate.get('detail') or '').split())[:400]}"
                for gate in (gates if isinstance(gates, list) else [])
                if isinstance(gate, dict) and str(gate.get("name") or "").startswith("replay.")
                and str(gate.get("name")).endswith(".left_out")]
    if left_out:
        summary["left_out"] = left_out[:5]
    return summary


#: SQL Server's own sentence in a driver's error text: "[SQL Server]<message> (<number>)".
_SERVER_SAID = re.compile(r"\[SQL Server\](.+?)\s*\((\d+)\)")
_LOGIN_NAMED = re.compile(r"WHERE name = N?'((?:[^']|'')*)'")


def _failure_said(gate: dict[str, Any]) -> str:
    """One FAIL gate as a reader can act on it: its detail, then each distinct error once, with the
    objects it hit - not 9 copies of the same 15010."""
    detail = " ".join(str(gate.get("detail") or "").split())[:160]
    said = f"{gate.get('name')}: {detail}"
    data = gate.get("data")
    if not isinstance(data, list):
        return said
    grouped: dict[str, list[str]] = {}
    for item in data:
        text = str(item)
        error_part, _, statement = text.partition(" | ")
        found = _SERVER_SAID.search(error_part)
        why = f"{found.group(1).strip()} ({found.group(2)})" if found else " ".join(error_part.split())[:160]
        named = _LOGIN_NAMED.search(statement)
        grouped.setdefault(why, []).append(named.group(1).replace("''", "'") if named else "")
    parts = []
    for why, objects in grouped.items():
        names = [name for name in objects if name]
        parts.append(f"{len(objects)} x {why}" + (f" - {', '.join(names[:6])}" + (" ..." if len(names) > 6 else "")
                                                  if names else ""))
    return (said + " - " + "; ".join(parts))[:600]


def replay_said(plan: Any, phase: str) -> str:
    """What a restore's metadata ``phase`` replays and from where - the plan of its step, said by a dry run (1.5.0;
    a step of the kind's list since 2.5.0).

    A drill was run for its metadata, and its dry run listed copy, full, log, check and delete - not a
    word of the logins it was there to replay."""
    what = ", ".join(plan.artifacts) if plan.artifacts else "every artifact of the bundle"
    where = {"repository": f"the repository's sealed bundle {plan.path} (decrypted on this node)",
             "server": f"{plan.server_id}:{plan.path}"}.get(plan.source, "this node's bundle")
    if phase == instance_bundle.PRE_DATABASE:
        return (f"{what} replayed from {where}, before the databases "
                "(logins with their SIDs, so the restored users are not orphaned)")
    said = f"{what} replayed from {where}, after the databases"
    if replays_agent_jobs(plan):
        # What its jobs become on the target.
        state = {True: "enabled", False: "disabled"}.get(plan.agent_jobs_enabled, "enabled or disabled - NOT STATED")
        said += (f"; Agent jobs created {state}, each step's database as the restore lands it, a job naming a "
                 "database it does not restore left out and named")
    return said


# `_announce` is `dbabrain.backup_restore.events.announce` — it was four near-copies in
# this app, one of which had already drifted its parameter names.


def replay_phase(
    plan: ServerMetadataPlan,
    *,
    phase: str,
    label: str,
    source_server_id: str,
    target_server_id: str = "",
    target_container: str = "",
    target_host: str = "",
    data_dir: str | Path | None = None,
    announce: Any = None,
    restored: list[tuple[str, str]] | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Replay one metadata phase around a restore. Returns (a ``PHASE=`` line, summary).

    ``restored``: the databases the restore landed, ``(source, target)`` each - what its Agent jobs are taken
    through in the post-database phase. ``None`` there, when the phase replays Agent jobs, skips the phase and says
    why: a job is never created for a database the restore cannot name.

    Shared by **both** restore paths, which is the point of it living here. The script path
    (Oracle/PostgreSQL/container-to-container SQL Server) and the engine path (the SMB +
    ``sqlcmd`` production flow) run completely different machinery - different languages, even,
    since the script path's chain selection is bash - but the decision *around* the restore is
    identical: same bundle, same two phases, same ordering rule, same failure policy. Two copies
    of that would drift, and the direction it would drift in is silent: a phase quietly not
    running is indistinguishable from a phase that ran and found nothing to do.

    So the callers pass what they have rather than a shared job object, because they genuinely
    have different shapes: one names a container, the other an ip.

    **Never raises, and never changes the restore's verdict.** The user databases are the
    deliverable; logins and Agent jobs are what makes them usable, and losing them is worth a loud
    warning rather than a failed run that reports nothing was restored when in fact everything
    was. Every failure - a bundle that is not there, a target that cannot be resolved, a replay
    that errored - comes back as a ``PHASE=...`` line, which lands in the run row's
    ``stdout_tail`` and in the Telegram message, so it is visible without being fatal.

    The bundle is looked up under the **source** ``server_id``, which is where the backup entry's
    export wrote it (see :func:`instance_bundle_dir`). A missing one almost always means the same
    instance's backup entry has ``server_metadata`` off while the restore has it on - the one
    mismatch this can be configured into - so it is named as exactly that.
    """
    if not plan.enabled or phase not in plan.phases:
        return "", None
    if phase == instance_bundle.POST_DATABASE and replays_agent_jobs(plan):
        # Both stated before a job is made - never a default: the entry's run is refused when the field is left out
        # (lib.restore.stated), and this says it should anything reach here without it.
        why = ("server_metadata.agent_jobs_enabled is not stated - whether the Agent jobs it replays are created "
               "enabled or disabled" if plan.agent_jobs_enabled is None else
               "the databases this restore landed are not known to it, so no Agent job can be taken through them"
               if restored is None else "")
        if why:
            events.announce(announce, "METADATA_SKIP", f"Restore {label}: {phase} instance metadata skipped - {why}.")
            return f"PHASE=metadata-{phase} SKIPPED {why}\n", {"ok": False, "status": "SKIPPED", "error": why}

    # The bundle from where the entry says (0.40.0): the node's own export, a server's folder, or the
    # repository's sealed copy decrypted on the node - fetched for this phase, removed after it.
    from dbabrain.backup_restore import instance_bundle_store

    opened = None
    if str(getattr(plan, "source", "node") or "node") != "node":
        try:
            opened = instance_bundle_store.open_for_restore(
                plan, source_server_id=source_server_id, data_dir=data_dir,
                repository_server_id=repository_of(source_server_id), **_fetch_context(data_dir))
        except Exception as exc:  # noqa: BLE001 - a bundle that cannot be had must not lose a good restore
            why = f"the bundle could not be read from {plan.source} {plan.server_id or ''} {plan.path}: {exc}"
            why = " ".join(why.split())[:500]
            return f"PHASE=metadata-{phase} SKIPPED {why}\n", {"ok": False, "status": "SKIPPED", "error": why}
        bundle_dir = opened.path
    else:
        bundle_dir = instance_bundle_dir(source_server_id)
    try:
        return _replay_from(plan, phase=phase, label=label, bundle_dir=bundle_dir, source_server_id=source_server_id,
                            target_server_id=target_server_id, target_container=target_container,
                            target_host=target_host, data_dir=data_dir, announce=announce, restored=restored)
    finally:
        if opened is not None:
            opened.close()


def repository_of(server_id: str) -> str:
    """The repository the source's backup entries offload to - ``""`` when none does."""
    try:
        from dbabrain.backup_restore.offload import entries_to_offload

        return next((str(entry.offload.server_id) for entry in entries_to_offload(None)
                     if entry.server_id == server_id), "")
    except Exception:  # noqa: BLE001 - said by the fetch that needs it
        return ""


def _fetch_context(data_dir: Any) -> dict[str, Any]:
    """The node's own keys for a fetch: the secret store for the logins, the passphrase for the vault."""
    from dbabrain.backup_restore.backup import _load_secrets
    from dbabrain.lib.config import load_config
    from dbabrain.lib.secret_text import resolve_key

    return {"secrets": _load_secrets(data_dir=data_dir, key=None, key_base64=None),
            "passphrase": resolve_key() or "", "app_config": load_config()}


def _replay_from(plan: ServerMetadataPlan, *, phase: str, label: str, bundle_dir: Path, source_server_id: str,
                 target_server_id: str, target_container: str, target_host: str, data_dir: Any,
                 announce: Any, restored: list[tuple[str, str]] | None = None) -> tuple[str, dict[str, Any] | None]:
    if not (bundle_dir / instance_bundle.SERVER_DIR).is_dir():
        # The bundle is written by the node that RUNS the source's backup entry, with its
        # server_metadata on. Asking for `server_metadata.enabled` was right for one cause and
        # wrong for the other: on one node that entry had it on and was inactive (another node runs
        # it), and the advice sent the reader to a setting that was already set.
        why = (f"no bundle at {bundle_dir}: it is written by the node that runs the backup entry "
               f"of {source_server_id} with server_metadata on - here that entry is inactive, or "
               f"has it off. `python -m dbabrain.backup_restore.cli export-instance-bundle "
               f"--backup-id <id>` exports it on this node (read-only on the source)")
        line = f"PHASE=metadata-{phase} SKIPPED {why}\n"
        events.announce(announce, "METADATA_SKIP",
                  f"Restore {label}: {phase} instance metadata skipped - {why}.")
        return line, {"ok": False, "status": "SKIPPED", "error": why}

    try:
        target = resolve_replay_target(
            plan,
            target_server_id=target_server_id,
            target_container=target_container,
            source_server_id=source_server_id,
            target_host=target_host,
            data_dir=data_dir,
        )
    except Exception as exc:  # noqa: BLE001 - a config problem must not lose a good restore.
        line = f"PHASE=metadata-{phase} SKIPPED cannot resolve replay target: {exc}\n"
        events.announce(announce, "METADATA_SKIP",
                  f"Restore {label}: {phase} instance metadata skipped - {exc}")
        return line, {"ok": False, "status": "SKIPPED", "error": str(exc)[:500]}

    events.announce(announce, "METADATA_START",
              f"Restore {label}: replaying {phase} instance metadata onto {target}.")
    result = replay_for_restore(
        plan, phase=phase, bundle_dir=bundle_dir, target=target, data_dir=data_dir, restored=restored,
    )
    report = {"target": target, **summarize(result)}
    ok = bool((result or {}).get("ok", False))
    line = (f"PHASE=metadata-{phase} {'ok' if ok else 'FAILED'} target={target} "
            f"status={report.get('status', '')}\n")
    events.announce(announce, "METADATA_DONE" if ok else "METADATA_ERROR",
              f"Restore {label}: {phase} instance metadata "
              + (f"replayed onto {target}." if ok
                 else f"FAILED on {target} - the restore itself is unaffected."),
              {"phase": phase, "target": target, **report})
    return line, report


def export_for_backup(
    plan: ServerMetadataPlan,
    *,
    server_id: str,
    bundle_dir: str | Path,
    data_dir: str | Path | None = None,
    echo: Any = None,
) -> dict[str, Any] | None:
    """Export the instance's metadata next to the backup it belongs with. Read-only.

    Returns ``None`` when the plan is off, so a caller can log "not requested" rather than
    inventing a skipped result. A failure here is returned, not raised: the data backup is the
    thing that must not be lost to a metadata step that could not read ``sys.credentials``.
    """
    if not plan.enabled:
        return None
    from dbabrain.backup_restore.instance_metadata import export_instance

    # Across the CLI, not by importing the function: the app supplies a finished request and
    # `common` performs it. `data_dir`/`echo` do not cross - a data directory is a lookup the
    # other side must not do, and there is nobody to echo to on the far side of a process.
    result = export_instance(plan.request(target=server_id, output_dir=str(bundle_dir)))
    if not result.get("ok"):
        return result
    # Signed here, where it is known to be what the export wrote: a copy of it from anywhere else is held to this.
    from dbabrain.backup_restore import instance_bundle_store

    try:
        instance_bundle_store.sign_bundle(Path(bundle_dir), server_id=server_id)
    except Exception as exc:  # noqa: BLE001 - returned as the export's failure, the backup stands
        return {**result, "ok": False, "error": f"the bundle was exported and could not be signed: {exc}"[:500]}
    return result


def replay_for_restore(
    plan: ServerMetadataPlan,
    *,
    phase: str,
    bundle_dir: str | Path,
    target: str,
    data_dir: str | Path | None = None,
    echo: Any = None,
    restored: list[tuple[str, str]] | None = None,
) -> dict[str, Any] | None:
    """Replay one phase onto the configured target instance.

    ``None`` when the plan is off or does not include this phase. Unlike the export, a failure
    here is returned as a failed result the caller decides about: replaying logins is often the
    point of the restore, and swallowing its failure would leave a database nobody can log into
    while the restore reports success.
    """
    if not plan.enabled or phase not in plan.phases:
        return None
    # The post-database phase's Agent jobs, as the entry lands its databases and states them: each step's database
    # taken through what the restore landed, a job naming one it did not left out and named.
    jobs: dict[str, Any] = {}
    if phase == instance_bundle.POST_DATABASE and replays_agent_jobs(plan):
        jobs = {"database_mappings": [{"source_database": source, "target_database": target_name}
                                      for source, target_name in restored or ()],
                "agent_jobs_enabled": plan.agent_jobs_enabled}
    request = plan.request(
        target=target,
        bundle_dir=str(bundle_dir),
        phase=phase,
        on_unsupported=plan.on_unsupported,
        # A scheduled restore has nobody at a keyboard. Intent is declared by the config block
        # existing and saying enabled: true, which is the same authorization model the restore
        # itself runs under.
        confirm=True,
        assume_yes=True,
        reason=f"restore workflow: {phase} instance metadata from {bundle_dir}",
        **jobs,
    )
    # `artifacts` is THIS entry's choice of what comes back (1.5.0), carried as `include`. It was
    # popped here while a restore replayed a bundle it had exported itself; since 1.5 the bundle is the
    # source FULL's - every artifact - and a drill replayed sp_configure, credentials and endpoints
    # onto a lab that asked for logins, server roles and permissions.
    from dbabrain.backup_restore.instance_metadata import replay_instance

    return replay_instance(request)
