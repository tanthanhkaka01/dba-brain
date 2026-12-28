"""PostgreSQL: the "file" is a directory, the "log" step is a configuration, and it runs itself.

There is no per-file restore here and pretending otherwise would mislead:

* **full** — a base backup directory *becomes* the data directory.
* **diff** — incrementals are not applied one at a time; ``pg_combinebackup`` reads the full and
  every incremental after it **together** and writes one complete data directory. So this takes
  the whole chain in ``backup_paths``, base first. Handing it only the newest would produce a data
  directory missing everything in between, and it would start.
* **log** — WAL is replayed by the server itself at startup, from ``restore_command`` and
  ``recovery.signal``. The log step *writes that configuration* rather than applying anything.

**Everything else is done here too, because doing it by hand is how it goes wrong.** An earlier
cut of this module left three things to the caller and each of them bit on the first real run:

* ``pg_combinebackup`` is **not on PATH** on Debian or the official image — /usr/bin carries
  wrappers for ``psql`` and ``pg_basebackup`` and not this one. It lives in
  ``/usr/lib/postgresql/<major>/bin``.
* Writing as **root** (which is what ``docker exec`` does) leaves a data directory PostgreSQL
  refuses to start on. The fix is not to chown afterwards but to never write as root: the combine
  runs ``-u postgres``.
* ``rm -rf $PGDATA`` cannot work: the *parent* is root-owned, so the database user can neither
  delete nor recreate the directory. Its **contents** are replaced instead.

* **A path the caller listed on the host is not a path the container can open.** The chain is
  found by listing directories on the host; the combine runs in the container's image. Missing this
  was the fourth one: the combine kept reading a previous run's leftover copy and failed on
  whichever piece was newest, reporting `could not open file ".../PG_VERSION"` for a directory that
  was sitting on the host in plain sight. The chain is now mounted read-only into the helper that
  combines it, at the same path.
* **The target need not be running.** Into a container, every step runs in a throwaway container
  from the target's image that shares its volumes, while the target is stopped. A drill that failed
  once used to leave its target crash-looping, and every later restore then died on
  "Container ... is restarting" before touching anything.

None of that is new knowledge - ``assets/restore/postgresql/pg_restore_basebackup.sh`` has done it
correctly for months, and this module was worse than the script it was meant to generalise. These
are its rules, moved into the API.
"""

from __future__ import annotations

import json
import shlex
import time
from pathlib import PurePosixPath
from typing import Any

from dbabrain.common.hostcmd import DOCKER, Host, HostCommandError, parse_host, run
from dbabrain.lib import container_state, pg_names, pg_recovery
from dbabrain.lib.shell import docker_cli
from dbabrain.common.restorestep import DIFF, FULL, LOG, RestoreStepError, stated_seconds

#: Written as this OS user so nothing in the data directory ends up owned by root.
DEFAULT_RUN_AS = "postgres"


def _container_mounts(on_host: Host, container: str, *, sudo: bool) -> list[dict[str, Any]]:
    """``docker inspect``'s ``Mounts``, read once. Both directions of the translation need them."""
    import json as _json

    result = run(on_host, f"{docker_cli(sudo)} inspect {shlex.quote(container)}", timeout=120)
    if result["exit_code"] != 0:
        raise RestoreStepError(f"could not inspect {container}: {result['stderr'][-200:]}")
    try:
        return _json.loads(result["stdout"])[0].get("Mounts") or []
    except Exception as exc:  # noqa: BLE001
        raise RestoreStepError(f"could not read the mounts of {container}: {exc}") from exc


def _to_host_path(mounts: list[dict[str, Any]], container: str, path: str) -> str:
    """Translate a path inside the container into the path the HOST sees.

    The combine runs inside the container and the swap runs on the host - the container is stopped
    by then - so the two halves describe the same directory with different strings. Building the
    swap out of container paths and running it on the host failed with
    `mv: cannot stat '/var/lib/postgresql/dbabrain_staging/*'`, which reads like a missing directory
    rather than the address-space mistake it is. Docker knows the mapping; it is asked.
    """
    # Longest destination first: /var/lib/postgresql/18 must win over /var/lib/postgresql.
    for mount in sorted(mounts, key=lambda m: len(str(m.get("Destination") or "")), reverse=True):
        dest = str(mount.get("Destination") or "").rstrip("/")
        src = str(mount.get("Source") or "").rstrip("/")
        if dest and src and (path == dest or path.startswith(dest + "/")):
            return src + path[len(dest):]
    raise RestoreStepError(
        f"{path} is not inside any volume of {container}, so the host cannot reach it while the "
        "container is stopped. Put the staging directory inside a mounted path."
    )


def _served_by_a_mount(mounts: list[dict[str, Any]], path: str) -> bool:
    """Does the container reach this path through one of its volumes?

    Then host and container are looking at one directory and there is nothing to copy - and
    nothing to delete either, because "the previous copy" would be the source backups themselves.
    """
    target = path.rstrip("/")
    for mount in mounts:
        dest = str(mount.get("Destination") or "").rstrip("/")
        if dest and (target == dest or target.startswith(dest + "/")):
            return True
    return False


def _stage_command(host: Host, path: str) -> str:
    """Put a directory the host has *inside* the container, at the same path.

    The combine and the server's ``restore_command`` both run in the container's namespace, so a
    path the caller listed on the host is only usable there if the container can actually see it.
    When no volume serves it, the files are copied in - which is what
    ``assets/restore/postgresql/pg_restore_basebackup.sh`` has always done and what this module
    failed to bring across when the scheduled restore moved onto these primitives. Without it the
    combine read whatever a previous run had left behind and died on the one piece that was new:
    `pg_combinebackup: could not open file ".../20260807T180432Z_INCR/PG_VERSION"` for a directory
    sitting on the host in plain sight.

    The ``rm -rf`` is not tidiness. ``docker cp`` into an existing directory *nests* the copy, and
    keeping a previous run's copy silently pins the restore to whatever was staged the first time -
    pieces deleted at the source stay here and get read hours later.
    """
    clean = path.rstrip("/")
    docker = docker_cli(host.sudo)
    quoted = shlex.quote(clean)
    parent = shlex.quote(str(PurePosixPath(clean).parent))
    # -u 0: the database user owns its own directories but not /, and the staging path sits
    # outside them. The tree is handed back with a+rX because the database user has to read it.
    exec_as_root = f"{docker} exec -u 0 -i {shlex.quote(host.container)} sh -lc "
    return (
        f'[ -d {quoted} ] || {{ echo "{clean} is not served by a mount inside '
        f'{host.container} and does not exist on this host either - nothing to stage." >&2; '
        f"exit 3; }}; "
        + exec_as_root + shlex.quote(f"rm -rf {quoted} && mkdir -p {parent}") + " && "
        + f"{docker} cp {quoted} {shlex.quote(host.container + ':' + clean)} && "
        + exec_as_root + shlex.quote(f"chmod -R a+rX {quoted}")
    )


def _stage_into_container(on_host: Host, host: Host, paths: list[str],
                          mounts: list[dict[str, Any]], *, timeout: int) -> list[str]:
    """Make every path readable inside the container. Returns the ones that had to be copied.

    Each copy runs under the step's stated ``timeout_seconds``: an hour of this module's
    own cut a large WAL archive's copy short whatever the entry's restore limit said."""
    staged: list[str] = []
    for path in paths:
        clean = path.rstrip("/")
        if not clean or _served_by_a_mount(mounts, clean):
            continue
        result = run(on_host, _stage_command(host, clean), timeout=timeout)
        if result["exit_code"] != 0:
            raise RestoreStepError(
                f"could not stage {clean} into {host.container}: "
                f"{(result['stderr'] or result['stdout']).strip()[-300:]}")
        staged.append(clean)
    return staged


def _host_of(host: Host) -> Host:
    """The same machine, addressed as a plain host.

    Stopping a container cannot be done from inside it, and neither can moving a directory the
    stopped container owns. Those steps are the host's, and the request already said which host.
    """
    from dataclasses import replace

    return replace(host, runtime="linux", container="")


def _native_port(directory: str, port: str) -> str:
    """The port a cluster on the host itself listens on, appended to ``postgresql.auto.conf`` (2.2.0).

    The data directory is the SOURCE's, configuration and all: a container's cluster listens on 5432 inside it,
    and on a host that already serves 5432 (a container's mapped port, another cluster) the restored one could
    not start - or would answer for the other one. The target instance's ``port`` (db_instances.json) is what it
    listens on."""
    conf = f"{directory.rstrip('/')}/postgresql.auto.conf"
    return f"printf '%s\\n' {shlex.quote(f'port = {int(port)}')} >> {shlex.quote(conf)}"


def _pg_ctl(bin_dir: str) -> str:
    """``pg_ctl`` of the stated ``bin_dir`` - never looked for: not on PATH on Debian/Ubuntu, and a host can hold
    two majors (``/usr/lib/postgresql/<major>/bin``); the one that runs the cluster is the entry's word."""
    if not bin_dir.startswith("/"):
        raise RestoreStepError("bin_dir is required for a restore onto the host itself, as an absolute path - the "
                               "PostgreSQL binaries that run its cluster (pg_ctl, pg_combinebackup); none is "
                               f"looked for. Got {bin_dir!r}.")
    return shlex.quote(f"{bin_dir.rstrip('/')}/pg_ctl")


def native_commands(data_dir: str, staging: str, build: str, *, wal_dir: str, target_time: str, port: str,
                    bin_dir: str, source_jobs_off: bool = False) -> dict[str, str]:
    """A cluster running on the host itself (2.2.0) - stopped, rebuilt, configured, started.

    Until 2.2.0 this path only rebuilt and swapped: it replaced the data directory of a cluster that was still
    running, wrote no recovery configuration before the first start (the lesson the container path learnt on
    2026-09-24), and started nothing - a native restore never ran to its check. Every command runs as the login
    the target's ``cmd_access`` states, which must be the OS user that owns the data directory (``postgres``): a
    data directory written by anyone else is one PostgreSQL refuses to start on."""
    data_q = shlex.quote(data_dir.rstrip("/"))
    staging_q = shlex.quote(staging.rstrip("/"))
    log_q = shlex.quote(f"{staging.rstrip('/')}.log")
    ctl = f"PGCTL={_pg_ctl(bin_dir)}; [ -x \"$PGCTL\" ] || {{ echo \"$PGCTL: not there\" >&2; exit 127; }}"
    configure = []
    if wal_dir:
        configure.append(_recovery_config(staging, wal_dir, target_time))
    if port:
        configure.append(_native_port(staging, port))
    if source_jobs_off:
        configure.append(_source_jobs_off(staging))
    return {
        # Stopped only when it runs: a target that was never started, or crashed, has nothing to stop.
        "stop": f"{ctl}; if \"$PGCTL\" -D {data_q} status >/dev/null 2>&1; then \"$PGCTL\" -D {data_q} -m fast -w "
                "-t 300 stop; fi",
        # The data directory is made before the build, not found missing after it: a target that holds none yet is
        # an empty target (``target_holds``: absent), and the swap's ``mv`` into a directory that is not there failed
        # once the whole chain had been copied and combined (the lab's was removed after a drill).
        "build": f"mkdir -p -m 700 {data_q} && {{ {build}; }}" + (" && " + " && ".join(configure) if configure else ""),
        "swap": (f"shopt -s dotglob nullglob 2>/dev/null; rm -rf {data_q}/* && mv {staging_q}/* {data_q}/ && "
                 f"rmdir {staging_q} && chmod 700 {data_q}"),
        # The log beside the data directory, not in it: a start that fails is read from it.
        "start": f"{ctl}; \"$PGCTL\" -D {data_q} -l {log_q} -w -t 300 start || {{ tail -30 {log_q} >&2; exit 1; }}",
    }


#: One question of the recovery wait is given this long; the wait itself is the entry's recovery_timeout_seconds.
_QUESTION_SECONDS = 60


def _asked(host: Host, command: str) -> dict[str, Any]:
    """One read-only question of the recovery wait. A host that did not answer it gave no answer - it is asked again
    until the wait's own deadline, whose error names what the last question met.

    The case: PostgreSQL was replaying its WAL and went on to the moment asked, but the lab VM was busy and one
    ``docker exec psql`` took over 60 s; that one question ended the whole run, 25 minutes before the cluster opened
    exactly where it should. The server recovers whether or not it is watched."""
    try:
        return run(host, command, timeout=_QUESTION_SECONDS)
    except HostCommandError as exc:
        return {"exit_code": None, "stdout": "", "stderr": f"not answered - {exc}"}


def _wait_for_native_recovery(host: Host, *, port: str, timeout: int) -> dict[str, Any]:
    """Until the cluster on the host leaves recovery - what the container path waits for, asked with psql."""
    port_option = f"-p {shlex.quote(port)} " if port else ""
    deadline = time.monotonic() + timeout
    answer = ""
    while time.monotonic() < deadline:
        result = _asked(host, f"{pg_names.PSQL} -U postgres {port_option}-tAXqc {shlex.quote(pg_recovery.SQL)}")
        recovery = pg_recovery.answered(result)
        answer = json.dumps(recovery) if recovery is not None else pg_recovery.unread(result)
        if recovery is not None and recovery["in_recovery"] is False:
            return recovery
        if recovery is not None and recovery["replay_paused"] is True:
            raise RestoreStepError(
                "the cluster on the host reached its recovery target and PAUSED there, read-only. The data is at "
                "the target; promote it with SELECT pg_promote() if it is the one wanted.")
        time.sleep(3)
    raise RestoreStepError(f"the cluster on the host did not finish recovery within {timeout} s "
                           f"(the server answered: {answer or 'nothing'}).")


def _recovery_config(directory: str, wal_dir: str, target_time: str = "") -> str:
    """Shell that makes ``directory`` start in archive recovery from ``wal_dir``.

    ``printf '%s\\n'`` with the format QUOTED: unquoted, the shell ate the backslash and every
    configuration ended in a literal ``n`` - ``recovery_target_timeline = 'latest'n``.
    """
    lines = [f"restore_command = 'cp {wal_dir.rstrip('/')}/%f %p'",
             "recovery_target_timeline = 'latest'"]
    if target_time:
        lines.append(f"recovery_target_time = '{target_time}'")
        # Promote, not the default `pause`: paused at the target the server stays in recovery,
        # read-only, waiting for a pg_wal_replay_resume() nobody sends - the restore then waited
        # its full thirty minutes for recovery to end and reported failure, for data that was
        # right (the point-in-time drill).
        lines.append("recovery_target_action = 'promote'")
    conf = f"{directory.rstrip('/')}/postgresql.auto.conf"
    return (f"printf '%s\\n' {' '.join(shlex.quote(line) for line in lines)} > {shlex.quote(conf)} && "
            f"touch {shlex.quote(directory.rstrip('/') + '/recovery.signal')}")


#: What acts by itself on a cluster that has just been restored, and the setting that keeps it still (2.10.0).
SOURCE_JOBS_OFF = (
    "max_logical_replication_workers = 0",  # a subscription would take the source's changes from its publisher
    "cron.launch_active_jobs = off",        # pg_cron would run the source's jobs a second time
    "archive_mode = off",                   # archive_command would write where the source's own does
)


def _source_jobs_off(directory: str) -> str:
    """Shell that appends :data:`SOURCE_JOBS_OFF` to ``directory``'s ``postgresql.auto.conf``.

    A base backup is the source whole: its subscriptions, its pg_cron jobs and its ``archive_command`` came with the data
    and ran on the copy, against the real servers. Appended after :func:`_recovery_config`, which writes the file anew, and
    before the first start: a cluster that has opened once has run them already. The last line of a setting is the one
    PostgreSQL takes; one given on the server's command line is taken before any of them."""
    conf = f"{directory.rstrip('/')}/postgresql.auto.conf"
    return f"printf '%s\\n' {' '.join(shlex.quote(line) for line in SOURCE_JOBS_OFF)} >> {shlex.quote(conf)}"


def _wait_for_recovery(on_host: Host, host: Host, *, run_as: str, timeout: int) -> dict[str, Any]:
    """Until the restored cluster has replayed what it was given and left recovery.

    A server in archive recovery accepts connections, so a check run straight after the start
    would query a cluster still replaying - or one that stopped early - and call it restored.
    """
    import time

    probe = (f"{docker_cli(host.sudo)} exec -u {shlex.quote(run_as)} {shlex.quote(host.container)} "
             f"{pg_names.PSQL} -tAXqc {shlex.quote(pg_recovery.SQL)}")
    state = (f"{docker_cli(host.sudo)} inspect -f {shlex.quote(container_state.FORMAT)} "
             f"{shlex.quote(host.container)}")
    deadline = time.monotonic() + timeout
    answer = ""
    first_restarts = None
    while time.monotonic() < deadline:
        # A cluster that cannot recover exits, and `restart: unless-stopped` brings it back to
        # fail again - which looked like a long recovery for 30 minutes on 2026-09-24. A restart
        # or a stopped container ends the wait, with the server's own last words. Docker's own JSON
        # (2.2): an inspect that answered nothing is no state, never a restart count of "".
        container = container_state.read(_asked(on_host, state)["stdout"])
        if container is not None:
            if first_restarts is None:
                first_restarts = container["restart_count"]
            if container["status"] in {"restarting", "exited", "dead"} or container["restart_count"] > first_restarts:
                last = _asked(on_host, f"{docker_cli(host.sudo)} logs --tail 8 {shlex.quote(host.container)} 2>&1")
                tail = (last["stdout"] or last["stderr"]).strip()
                raise RestoreStepError(
                    f"{host.container} stopped while recovering ({json.dumps(container)}); its log ends: {tail[-700:]}")
        result = _asked(on_host, probe)
        recovery = pg_recovery.answered(result)
        answer = json.dumps(recovery) if recovery is not None else pg_recovery.unread(result)
        if recovery is not None and recovery["in_recovery"] is False:
            return recovery
        if recovery is not None and recovery["replay_paused"] is True:
            # Paused at a recovery target is not "still recovering": nothing will move it on, and
            # the wait used to run its full thirty minutes. Said at once, with what to do.
            raise RestoreStepError(
                f"{host.container} reached its recovery target and PAUSED there, read-only "
                "(recovery_target_action = 'pause'). The data is at the target; promote it with "
                "SELECT pg_promote() if it is the one wanted.")
        time.sleep(3)
    raise RestoreStepError(
        f"{host.container} did not finish recovery within {timeout} s (the server answered: "
        f"{answer or 'no answer'}); read its log: docker logs {host.container}")


def extract_command(source: str, dest: str, *, with_manifest: bool) -> str:
    """A TAR base backup laid out as a data directory at ``dest`` (0.37.0).

    The backup script writes the tar format, compressed on the server: ``base.tar.zst`` (the data
    directory), ``pg_wal.tar`` (the WAL streamed during it) and ``backup_manifest``. A restore - and
    ``pg_combinebackup``, which reads plain directories only - needs the directory, so each archive
    is unpacked where it belongs: ``base`` into ``dest``, ``pg_wal`` into ``dest/pg_wal``. An extra
    tablespace's ``<oid>.tar`` is refused by name rather than laid down in the wrong place.
    ``with_manifest`` copies the manifest in too - what ``pg_combinebackup`` reads each input by.
    """
    s, d = shlex.quote(source.rstrip("/")), shlex.quote(dest.rstrip("/"))
    return (
        f"mkdir -p {d} && for f in {s}/*.tar {s}/*.tar.*; do [ -e \"$f\" ] || continue; n=${{f##*/}}; "
        f"case \"$n\" in base.tar*) to={d} ;; pg_wal.tar*) to={d}/pg_wal ;; "
        f"*) echo \"$n: a tablespace archive - not restored by this step\" >&2; exit 3 ;; esac; "
        f"case \"$n\" in *.zst) z=zstd ;; *.gz) z=gzip ;; *.lz4) z=lz4 ;; *) z=cat ;; esac; "
        f"type \"$z\" >/dev/null 2>&1 || {{ echo \"$z not found - cannot unpack $n\" >&2; exit 127; }}; "
        # Tested whole first (sh has no pipefail): a damaged archive stops here, before a half unpack.
        f"mkdir -p \"$to\" && if [ \"$z\" = cat ]; then tar -xf \"$f\" -C \"$to\"; "
        f"else \"$z\" -t -q \"$f\" 2>/dev/null || {{ echo \"$n is damaged ($z -t)\" >&2; exit 6; }}; "
        f"\"$z\" -dc \"$f\" | tar -xf - -C \"$to\"; fi || exit 4; done && "
        f"[ -f {d}/PG_VERSION ] || {{ echo 'no PG_VERSION after unpacking {source}' >&2; exit 5; }}"
        + (f" && cp {s}/backup_manifest {d}/backup_manifest" if with_manifest else "")
    )


def _is_tar(path: str) -> str:
    return f"ls {shlex.quote(path.rstrip('/'))}/base.tar* >/dev/null 2>&1"


def _cleared_when_it_fails(*folders: str) -> str:
    """The start of a build: whatever stops it, the folders it was making go with it.

    A restore once ran out of disk while it combined and left 139 GB of unpacked, plain backups on the
    target. Only the next restore would have removed them - of a disk with no room for one."""
    named = "; ".join(f"left{number}={shlex.quote(folder)}" for number, folder in enumerate(folders))
    removed = " ".join(f'"$left{number}"' for number in range(len(folders)))
    return f"{named}; trap 'ended=$?; [ $ended -eq 0 ] || rm -rf {removed}; exit $ended' EXIT; "


def _full_command(path: str, staging: str) -> str:
    """One base backup into ``staging``: unpacked when it is tar, copied when it is plain."""
    src, dst = shlex.quote(path.rstrip("/")), shlex.quote(staging)
    return (_cleared_when_it_fails(staging.rstrip("/")) +
            f"rm -rf {dst} && mkdir -p {dst} && if {_is_tar(path)}; then "
            f"{extract_command(path, staging, with_manifest=False)}; "
            f"else cp -a {src}/. {dst}/; fi")


def _combine_command(paths: list[str], staging: str, bin_dir: str) -> str:
    binary = (f"{bin_dir.rstrip('/')}/pg_combinebackup" if bin_dir else
              "$(command -v pg_combinebackup "
              "|| ls -1 /usr/lib/postgresql/*/bin/pg_combinebackup 2>/dev/null | tail -1)")
    # pg_combinebackup reads plain directories only: a tar member of the chain is unpacked first,
    # with its manifest, into a work folder beside the staging one - removed once combined.
    #
    # The combined cluster takes the files no incremental changed by hard link (--link, PostgreSQL 18) instead of
    # copying them: the store's chain of four was 139 GB unpacked and its 90 GB cluster was written again beside
    # it (the disk filled). Only when every member was unpacked here: those files are this step's own and go with
    # the work folder, while a plain member IS the staged backup, and a cluster started on its files would write
    # into the copy.
    work = staging.rstrip("/") + "_unpacked"
    work_q = shlex.quote(work)
    members = []
    prepare = [f"rm -rf {work_q} && mkdir -p {work_q}",
               '{ if "$BIN" --help | grep -q -e --link; then how=--link; else how=; fi; }']
    for index, path in enumerate(paths):
        unpacked = f"{work}/{index}"
        prepare.append(f"if {_is_tar(path)}; then {extract_command(path, unpacked, with_manifest=True)} "
                       f"&& m{index}={shlex.quote(unpacked)}; else m{index}={shlex.quote(path.rstrip('/'))}; how=; fi")
        members.append(f'"$m{index}"')
    return (_cleared_when_it_fails(staging.rstrip("/"), work) + f"BIN={binary}; "
            f'[ -x "$BIN" ] || {{ echo "pg_combinebackup not found" >&2; exit 127; }}; '
            f"rm -rf {shlex.quote(staging)} && " + " && ".join(prepare) + " && "
            f'"$BIN" $how -o {shlex.quote(staging)} {" ".join(members)} && rm -rf {work_q}')


def _target_holds(ask: Any, data_dir: str, *, overwrite: bool) -> dict[str, Any]:
    """What the data directory holds before it is replaced, in one sentence - or the refusal.

    ``ask(command)`` runs the shell where the directory is and answers as ``run`` does. With
    ``overwrite`` the reading is only said (the entry stated that this target is replaced); without
    it a directory holding user data, or one that cannot be read, stops the restore here - before
    the target is stopped, before a file is moved (0.39.0; :mod:`.target_holds`).
    """
    from dbabrain.common.restorestep import target_holds

    result = ask(target_holds.postgresql_command(data_dir))
    holds = target_holds.read_postgresql(result.get("stdout") or "", data_dir)
    if not overwrite and not (holds.read and holds.empty):
        raise RestoreStepError(target_holds.refusal("postgresql", holds))
    return target_holds.answer(holds, overwrite=overwrite)


def apply(level: str, request: dict[str, Any], paths: list[str]) -> dict[str, Any]:
    host = parse_host(request.get("host"))
    data_dir = str(request.get("data_dir") or "").strip()
    run_as = str(request.get("run_as") or DEFAULT_RUN_AS).strip()
    bin_dir = str(request.get("bin_dir") or "").strip()
    dry_run = bool(request.get("dry_run"))
    # Only a stated false holds them: a request that says nothing starts the copy as it always did.
    source_jobs_off = request.get("source_jobs_enabled") is False

    if level == LOG:
        if not data_dir:
            raise RestoreStepError("data_dir is required to write the recovery configuration.")
        wal_dir = str(request.get("wal_dir") or (paths[0] if paths else "")).strip()
        target_time = str(request.get("stopat") or "").strip()
        conf = f"{data_dir.rstrip('/')}/postgresql.auto.conf"
        # Written where the files are: inside the container when it is up, on the host when the
        # caller is mid-swap and it is down. `run` on the parsed host does the right one. A planned
        # restore into a container does not come here any more: its configuration is written
        # before the first start (see _recovery_config).
        command = _recovery_config(data_dir, wal_dir, target_time)
        if source_jobs_off:
            command += f" && {_source_jobs_off(data_dir)}"
        if dry_run:
            return {"db_type": "postgresql", "level": level, "command": command, "dry_run": True}
        # The WAL directory is read by the *server*, inside the container, through the
        # restore_command written just below - so it has to be reachable there for the same reason
        # the chain does. Writing a configuration that points at a host path the server cannot see
        # produces a cluster that starts and silently replays nothing.
        staged: list[str] = []
        if host.runtime == DOCKER and wal_dir:
            on_host = _host_of(host)
            staged = _stage_into_container(
                on_host, host, [wal_dir],
                _container_mounts(on_host, host.container, sudo=host.sudo),
                timeout=stated_seconds(request, "timeout_seconds", what="how long staging the WAL may run"))
        result = run(host, command)
        if result["exit_code"] != 0:
            raise RestoreStepError(f"writing recovery config failed: {result['stderr'][-300:]}")
        return {"db_type": "postgresql", "level": level, "wrote": conf,
                "recovery_target_time": target_time or None,
                "staged_into_container": staged,
                "note": "WAL is replayed by the server at startup; nothing was applied here"}

    if not data_dir:
        raise RestoreStepError("data_dir is required: where the restored cluster will live.")
    if level == FULL and len(paths) != 1:
        raise RestoreStepError("a full restore takes exactly one base backup directory.")
    if level == DIFF and len(paths) < 2:
        raise RestoreStepError(
            "combining takes the full AND every incremental after it, base first - "
            "pg_combinebackup reads them together, and a chain missing its middle produces a "
            "data directory that starts and is incomplete."
        )

    staging = str(request.get("staging_dir") or (data_dir.rstrip("/") + "_dbabrain_staging"))
    action = ("base backup laid into the data directory (unpacked when tar)" if level == FULL
              else "chain combined with pg_combinebackup (tar members unpacked first)")

    if level == FULL:
        build = _full_command(paths[0], staging)
    else:
        build = _combine_command(paths, staging, bin_dir)
    # The recovery configuration goes into the combined directory BEFORE the first start. Written
    # by a later step, it reached a server that had already started on the combined data, ended
    # recovery at the backup and taken writes: no WAL was ever replayed - every PostgreSQL drill
    # stopped at its last base or incremental backup and reported verified - and the
    # recovery.signal left behind would replay the source's WAL onto that diverged cluster at its
    # next restart (the lab drill).
    wal_dir = str(request.get("wal_dir") or "").strip()
    target_time = str(request.get("stopat") or "").strip()

    # PGDATA's CONTENTS are replaced, never PGDATA itself: its parent is root-owned, so the
    # database user can neither delete nor recreate the directory - but it owns what is inside.
    swap = (f"shopt -s dotglob nullglob 2>/dev/null; rm -rf {shlex.quote(data_dir.rstrip('/'))}/* && "
            f"mv {shlex.quote(staging)}/* {shlex.quote(data_dir.rstrip('/'))}/ && "
            f"rmdir {shlex.quote(staging)} && chmod 700 {shlex.quote(data_dir.rstrip('/'))}")

    # Whether this restore may replace what the target's data directory holds - the entry's word,
    # true or nothing (0.39.0). Until then the step never read it: the contents were removed
    # and the base backup moved in, whatever was there.
    overwrite = request.get("overwrite_existing") is True

    if host.runtime != DOCKER:
        port = str(request.get("port") or "").strip()
        if port and not port.isdigit():
            raise RestoreStepError(f"port must be a number; got {port!r}.")
        plan = native_commands(data_dir, staging, build, wal_dir=wal_dir, target_time=target_time, port=port,
                               bin_dir=bin_dir, source_jobs_off=source_jobs_off)
        if dry_run:
            return {"db_type": "postgresql", "level": level, "plan": plan, "action": action, "dry_run": True}
        held = _target_holds(lambda check: run(host, check, timeout=300), data_dir, overwrite=overwrite)
        limit = stated_seconds(request, "timeout_seconds", what="how long the rebuild may run")
        for name in ("stop", "build", "swap", "start"):
            result = run(host, plan[name], timeout=limit)
            if result["exit_code"] != 0:
                raise RestoreStepError(
                    f"{action}: {name} failed (exit {result['exit_code']}): "
                    f"{(result['stderr'] or result['stdout']).strip()[-400:]}")
        recovery = (_wait_for_native_recovery(host, port=port, timeout=stated_seconds(
            request, "recovery_timeout_seconds", what="how long the WAL replay may take"))
                    if wal_dir else None)  # no WAL given: started at the end of the backup, nothing waited for
        return {"db_type": "postgresql", "level": level, "applied": paths,
                "data_dir": data_dir, "action": action, "target_held": held, "recovery": recovery,
                "recovery_target_time": target_time or None, "port": int(port) if port else None,
                "note": "stopped, rebuilt, recovery configured before the first start, started, waited for "
                        "until recovery ended - on the host itself"}

    # --- container: stop it, rebuild it from a helper, start it, wait for recovery ------------
    #
    # Everything runs in throwaway containers from the target's own image, sharing its volumes,
    # as the database user - never `docker exec` into the target. The target used to have to be
    # RUNNING for the combine and the staging, so a drill that failed once and left it
    # crash-looping (a bad data directory restarting under `restart: unless-stopped`) made every
    # later drill fail too - "Container ... is restarting" - until someone repaired it by hand. A
    # drill target's downtime is not worth that; it is down for the whole restore.
    on_host = _host_of(host)
    docker = docker_cli(host.sudo)
    container_q = shlex.quote(host.container)
    # The WAL is copied INTO the data volume, next to the staging directory: restore_command is run
    # by the server after the start, and a copy there needs no exec, no `docker cp`, no mount.
    wal_copy = f"{PurePosixPath(staging.rstrip('/')).parent}/dbabrain_wal"
    if dry_run:
        # A dry run does not connect. The image and the mounts are read at run time, so the plan
        # names the image by its container and mounts every path as if no volume served it.
        image_name, mounts = f"<image of {host.container}>", []
    else:
        image = run(on_host, f"{docker} inspect -f '{{{{.Config.Image}}}}' {container_q}", timeout=120)
        if image["exit_code"] != 0 or not image["stdout"].strip():
            raise RestoreStepError(
                f"could not read the image of {host.container}: {image['stderr'][-200:]}")
        image_name = image["stdout"].strip()
        mounts = _container_mounts(on_host, host.container, sudo=host.sudo)
        # All three must sit on a volume, or they are lost when the container is recreated - and
        # the helper that writes them sees only the target's volumes.
        for inside in (data_dir, staging, wal_copy):
            _to_host_path(mounts, host.container, inside.rstrip("/"))
    image_q = shlex.quote(image_name)
    # The chain and the WAL, where the helper can read them: a path a volume of the target serves
    # comes through --volumes-from; any other is a host path, mounted read-only at the same place.
    readable = sorted({p.rstrip("/") for p in paths + ([wal_dir] if wal_dir else [])
                       if not _served_by_a_mount(mounts, p)})
    helper = " ".join([f"{docker} run --rm -u {shlex.quote(run_as)} --volumes-from {container_q}",
                       *(f"-v {shlex.quote(p)}:{shlex.quote(p)}:ro" for p in readable),
                       f"--entrypoint sh {image_q} -c "])
    wal_q = shlex.quote(wal_copy)
    rebuild = build
    if wal_dir:
        # A cluster with no WAL archive (archive_command off - the store's) has no wal/ to copy: the
        # copy is then empty and recovery replays only the WAL the base backup carries (-X stream). It
        # used to fail the whole restore after a 65 GB unpack: "cp: cannot stat".
        src_q = shlex.quote(wal_dir.rstrip('/'))
        rebuild += (f" && rm -rf {wal_q} && mkdir -p {wal_q} && if [ -d {src_q} ]; then cp -a {src_q}/. {wal_q}/; "
                    f"else echo 'no WAL archive at '{src_q}' - recovery replays the WAL inside the base backup' >&2; fi"
                    f" && {_recovery_config(staging, wal_copy, target_time)}")
    if source_jobs_off:
        rebuild += f" && {_source_jobs_off(staging)}"
    data_q, staging_q = shlex.quote(data_dir.rstrip("/")), shlex.quote(staging.rstrip("/"))
    # `find -exec`, not a glob: the helper's shell is sh, which has no dotglob. The database user
    # owns the data directory and everything in it, so the swap needs no root either.
    swap_in_helper = (f"find {data_q} -mindepth 1 -maxdepth 1 -exec rm -rf {{}} + && "
                      f"find {staging_q} -mindepth 1 -maxdepth 1 -exec mv -t {data_q} {{}} + && "
                      f"rmdir {staging_q} && chmod 700 {data_q}")
    plan = {
        "stop": f"{docker} stop {container_q}",
        "combine": helper + shlex.quote(rebuild),
        "swap": helper + shlex.quote(swap_in_helper),
        "start": f"{docker} start {container_q}",
    }
    if dry_run:
        return {"db_type": "postgresql", "level": level, "plan": plan,
                "action": action, "dry_run": True}

    # Read through the same helper the rebuild uses - the target's own volumes, as the database user -
    # so it answers for a target that is stopped or crash-looping, and BEFORE the target is stopped:
    # a restore that is refused leaves it running as it was.
    held = _target_holds(lambda check: run(on_host, helper + shlex.quote(check), timeout=300), data_dir,
                         overwrite=overwrite)
    stopped = run(on_host, plan["stop"], timeout=300)
    if stopped["exit_code"] != 0:
        raise RestoreStepError(f"could not stop {host.container}: {stopped['stderr'][-200:]}")
    try:
        combined = run(on_host, plan["combine"], timeout=stated_seconds(request, "timeout_seconds",
                                                                        what="how long the combine may run"))
        if combined["exit_code"] != 0:
            raise RestoreStepError(
                f"{action} failed (exit {combined['exit_code']}): "
                f"{(combined['stderr'] or combined['stdout']).strip()[-400:]}")
        # The swap moves the combined cluster into place - under the step's stated limit,
        # not half an hour of this module's own.
        swapped = run(on_host, plan["swap"], timeout=stated_seconds(request, "timeout_seconds",
                                                                    what="how long the swap may run"))
        if swapped["exit_code"] != 0:
            raise RestoreStepError(
                f"could not move the combined cluster into place: "
                f"{(swapped['stderr'] or swapped['stdout']).strip()[-300:]}")
    finally:
        # Always brought back, even when a step failed: leaving a lab node down is a second
        # incident on top of the first, and the caller can see what happened from the error.
        run(on_host, plan["start"], timeout=300)
    recovery = (_wait_for_recovery(on_host, host, run_as=run_as,
                                   timeout=stated_seconds(request, "recovery_timeout_seconds",
                                                          what="how long the WAL replay may take"))
                if wal_dir else None)  # no WAL given: started at the end of the backup, nothing waited for
    if wal_dir:
        # Recovery has ended: nothing reads the copy again, and it is the WAL in the clear. It stayed until
        # the target's next restore - 6.9 GB of the store's changes on a lab host, under a run whose last step
        # said every plain file was gone. A recovery that did not end keeps it: the server is still reading
        # it.
        cleared = run(on_host, helper + shlex.quote(f"rm -rf {wal_q}"), timeout=300)
        if cleared["exit_code"] != 0:
            raise RestoreStepError(
                f"{host.container} is restored and open, but the plain copy of its WAL could not be removed from "
                f"{wal_copy}: {(cleared['stderr'] or cleared['stdout']).strip()[-300:]}")

    return {"db_type": "postgresql", "level": level, "applied": paths,
            "data_dir": data_dir, "action": action, "container": host.container,
            "read_from_host": readable, "wal_copy": wal_copy if wal_dir else None,
            "recovery": recovery, "recovery_target_time": target_time or None,
            "target_held": held,
            "note": "rebuilt in a helper container while the target was stopped, recovery "
                    "configured before the first start, waited for until recovery ended"}
