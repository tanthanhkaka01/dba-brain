"""Ship the code only: a new image to the worker, its own ``data/``, ``assets/`` and ``config.json`` kept.

0.28.0 was the first version soaked on the worker itself, and the tool had no command for it until
0.29.0: ``build-image`` opens the store for the config-drift gate and ``copy`` / ``deploy`` carry
the master's ``data/`` and ``assets/`` with the image - on 2026-10-09 the master's
``restore_config.json`` had the worker's one nightly restore switched off, and a full deploy would
have ended it without a word. So it was done by hand: build, save, send, load, one line of the
compose file, ``upgrade-config`` and ``sync-config`` in the new image, start. This is that run,
written down once.

What it changes on the worker, and nothing else:

- the image: built here from this tree, sent as a tar, loaded, its id compared with the one built;
- the compose file: the tool's ``image:`` line, and - through ``lib.package_rename``, the rules
  ``upgrade-config`` applies to ``data/`` - the environment-variable names and the container paths
  that name the code (0.29.0 renamed both). And the passphrase's line (1.0.0): the
  ``DBABRAIN_SECRET_KEY`` environment entry becomes ``DBABRAIN_UNLOCK_FILE`` and the host's
  ``/run/dbabrain`` (a ``tmpfs``) is mounted, so the daemon starts locked and is handed the
  passphrase after the start (``control.worker_unlock``) - never again in Docker's configuration,
  which kept it in clear on the host's disk. Every other line is the worker's and stays;
- the node's ``data/``: what ``upgrade-config`` and ``sync-config`` in the new image change.

**The image may be built elsewhere** (``--image-tar`` with ``--image-id``), on a build host: the tar
``docker save`` wrote there, and the id ``docker image inspect`` gave there. Nothing then needs Docker here;
the worker's loaded image is still held to that id, and a tar that is not of this version's tag is refused
by the load check.

Before it writes anything it keeps the compose file and a tar of ``data/``, ``assets/`` and
``config.json`` under ``runtime/pre_deploy_<version>_<stamp>/`` - the way back **for the switch
only**. Once the new container runs, that folder, the loaded tar, ``upgrade-config``'s copies and
every other ``dbabrain`` image are removed (``worker_prune``; *the worker holds a single dbabrain,
no backup, no old version*). A failed switch keeps them. Rolling back is a rebuild of the previous
tag, sent the same way. Without ``--apply`` it builds nothing and changes nothing: it reads the
worker and prints the plan.

The passphrase reaches the one-off ``docker compose run`` containers and the new daemon through a
script on stdin, never an argv, never a container's configuration, and not on the script's first
line, which is the only line the remote gate echoes.

**On an estate of two nodes the schedule does not stop** (``control.scheduler_handover``):
before the container is stopped, the running one is asked who holds the scheduler lease. A node that
stands by is switched at once. A node that schedules, with one other node reporting, first has that
node take the lease, then waits for its own runs in flight - up to its ``handover_wait_seconds``.
Deploy the node that stands by first, read it, then this one: the lease moves to the upgraded node
and nothing scheduled waits for a container. A node that schedules with nobody standing by - every
estate of one node - is stopped for the switch exactly as before. **A version that takes store steps
is not rolled:** with another node running on the store, a step left refuses the deploy before
anything is stopped - the other node is stopped first, by hand, and that version is a deploy with a
stop.

**Nothing that runs is interrupted, and the new version takes the work only when it is OK**
(``control.rolling_deploy``). ``--rolling`` upgrades the two nodes of a host in the one order that keeps
that: the standby first, the new container held to a list, the lease moved, the old holder's runs left
to end, then the second container. The same rules hold a deploy of one node (``--node``): the lease is
handed only to a node that already runs this version, and a container is never stopped while a run it
started under the lease is in flight - the deploy stops there and says so.
"""

from __future__ import annotations

import difflib
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from dbabrain.control._support import (
    BUNDLE_DIR,
    DBABRAIN_ROOT,
    DEFAULT_CONTAINER,
    DEFAULT_REMOTE_DIR,
    IMAGE_REPO,
    read_version,
    require_docker,
    run_local,
    ssh_capture,
    ssh_run,
    worker_connect,
)
from dbabrain.control import host_swap, node_config, rolling_deploy, scheduler_handover, sealed_worker
from dbabrain.lib import common_cli, sealed_tree, web_proxy
from dbabrain.control.worker_prune import prune_worker
from dbabrain.control.worker_unlock import (
    READ_KEY_LINE,
    UNLOCK_DIR,
    UNLOCK_FILE,
    SECRET_SOCKET,
    key_stdin,
    keyed_compose_run,
    read_state,
    unlock_worker,
)
from dbabrain.lib import package_rename
from dbabrain.lib.timezone import file_stamp

#: An image line that is the tool's: this repository's name before or after 0.29.0, or the published one.
_TOOL_IMAGE = re.compile(rf"^(?P<lead>\s*image:\s*)(?P<image>(?:{package_rename.OLD_PACKAGE}|dbabrain|"
                         r"[\w.\-]+/[\w.\-]+/dbabrain)(?::\S+)?)\s*$")

#: The environment variables a compose file hands the tool - the new spellings the rename may write.
COMPOSE_ENV_NAMES = frozenset({"DBABRAIN_CONFIG", "DBABRAIN_DAEMON_DELAY", "DBABRAIN_NODE_ROLE",
                               "DBABRAIN_SECRET_KEY", "DBABRAIN_TIMEZONE", "DBABRAIN_HOME",
                               "DBABRAIN_DATA_DIR", "DBABRAIN_KEY_BASE64"})


class DeployCodeError(SystemExit):
    """A refusal that stops the run before (or instead of) changing the worker."""


@dataclass
class ComposePlan:
    text: str
    changes: list[tuple[str, str]] = field(default_factory=list)
    previous_image: str = ""


def plan_compose(text: str, image: str) -> ComposePlan:
    """The worker's compose file pointed at *image*, with the names the rename moved; what changed.

    Only the tool's own ``image:`` line is replaced - a compose file that runs another service
    keeps it - and exactly one such line has to be there, or the file is not one this command
    understands and nothing is written.
    """
    lines = text.splitlines(keepends=True)
    hits = [index for index, line in enumerate(lines) if _TOOL_IMAGE.match(line.rstrip("\r\n"))]
    if len(hits) != 1:
        raise DeployCodeError(f"the compose file has {len(hits)} image line(s) of the tool; expected one")
    plan = ComposePlan(text="")
    index = hits[0]
    match = _TOOL_IMAGE.match(lines[index].rstrip("\r\n"))
    plan.previous_image = match["image"]
    ending = lines[index][len(lines[index].rstrip("\r\n")):]
    lines[index] = f"{match['lead']}{image}{ending}"
    for number, line in enumerate(lines):
        renamed = package_rename.renamed(line, COMPOSE_ENV_NAMES) if number != index else line
        if renamed != line:
            lines[number] = renamed
    lines = unlock_through_a_file(lines, service_index=index)
    new_text = "".join(lines)
    if sealed_tree.compose_is_sealed(new_text):
        # A worker sealed by an earlier version lacks the memory mounts a later one needs (runtime/output):
        # without them its daemon would write task outputs to the host's disk.
        new_text = sealed_tree.with_every_tmpfs(new_text)
        # And the cap on what Docker keeps of the container's output: uncapped, it is every day's daemon
        # lines in clear under /var/lib/docker for as long as the container lives.
        new_text = sealed_tree.with_log_cap(new_text)
    plan.changes = _changed_lines(text.splitlines(), new_text.splitlines())
    plan.text = new_text
    return plan


def _changed_lines(old_lines: list[str], new_lines: list[str]) -> list[tuple[str, str]]:
    """Pairs of (before, after); a line only added or only removed is paired with ``""``."""
    changes: list[tuple[str, str]] = []
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    for tag, a0, a1, b0, b1 in matcher.get_opcodes():
        if tag == "equal":
            continue
        old, new = old_lines[a0:a1], new_lines[b0:b1]
        width = max(len(old), len(new))
        old += [""] * (width - len(old))
        new += [""] * (width - len(new))
        changes.extend(zip(old, new))
    return changes


_KEY_ENTRY = re.compile(r"^(?P<lead>\s*)(?:(?P<dash>-\s*)DBABRAIN_SECRET_KEY(?:=.*)?|DBABRAIN_SECRET_KEY:.*)\s*$")
_UNLOCK_ENTRY = re.compile(r"^(?P<lead>\s*)(?P<dash>-\s*)?DBABRAIN_UNLOCK_FILE[:=]")
_SOCKET_ENTRY = re.compile(r"^\s*(?:-\s*)?DBABRAIN_SECRET_SOCKET[:=]")
#: A mount of the unlock folder: whatever the host side, the container side is the one the image reads.
#: Two containers on one host each mount their own host folder there - a file that already
#: has such a mount must not be given the shared one beside it.
_UNLOCK_MOUNT = re.compile(rf"""^\s*-\s*["']?(?P<host>[^:\s"']+):{re.escape(UNLOCK_DIR)}(?::\w+)?["']?\s*$""")
_UNLOCK_COMMENT = ("# The passphrase is NOT here: the daemon starts locked and the master hands it over",
                   "# into this file (tmpfs), read once and removed - `control unlock-worker`.")


def unlock_through_a_file(lines: list[str], *, service_index: int) -> list[str]:
    """The tool's service with its passphrase entry turned into the unlock file, and its tmpfs mounted.

    The ``DBABRAIN_SECRET_KEY`` entry - either compose spelling - and the comment block right above
    it are replaced by ``DBABRAIN_UNLOCK_FILE``; ``/run/dbabrain`` is added to the service's
    volumes. A file already converted is returned unchanged. A service that neither hands the
    passphrase over nor names an unlock file is not one this command understands: the daemon it
    would start could decrypt nothing.
    """
    lines = list(lines)
    start, end = _service_span(lines, service_index)
    ending = lines[service_index][len(lines[service_index].rstrip("\r\n")):] or "\n"
    if not any(_UNLOCK_ENTRY.match(line.rstrip("\r\n")) for line in lines[start:end]):
        hits = [n for n in range(start, end) if _KEY_ENTRY.match(lines[n].rstrip("\r\n"))]
        if len(hits) != 1:
            raise DeployCodeError("the tool's service hands over no passphrase (DBABRAIN_SECRET_KEY) and names no "
                                  "unlock file (DBABRAIN_UNLOCK_FILE); expected exactly one of them")
        at = hits[0]
        match = _KEY_ENTRY.match(lines[at].rstrip("\r\n"))
        lead = match["lead"]
        entry = (f"{lead}- DBABRAIN_UNLOCK_FILE={UNLOCK_FILE}" if match["dash"] is not None
                 else f"{lead}DBABRAIN_UNLOCK_FILE: {UNLOCK_FILE}")
        top = at
        while top - 1 > service_index and lines[top - 1].startswith(lead + "#"):
            top -= 1
        lines[top:at + 1] = [*(f"{lead}{comment}{ending}" for comment in _UNLOCK_COMMENT), f"{entry}{ending}"]
        start, end = _service_span(lines, service_index)
    if not any(_SOCKET_ENTRY.match(line.rstrip("\r\n")) for line in lines[start:end]):
        # The unlocked daemon's secret broker (2.0.0): its children - and `docker exec` - find it
        # here and hold no passphrase. Named beside the unlock file, in the same compose spelling.
        at = next(n for n in range(start, end) if _UNLOCK_ENTRY.match(lines[n].rstrip("\r\n")))
        match = _UNLOCK_ENTRY.match(lines[at].rstrip("\r\n"))
        entry = (f"{match['lead']}- DBABRAIN_SECRET_SOCKET={SECRET_SOCKET}" if match["dash"] is not None
                 else f"{match['lead']}DBABRAIN_SECRET_SOCKET: {SECRET_SOCKET}")
        lines[at + 1:at + 1] = [f"{entry}{ending}"]
        start, end = _service_span(lines, service_index)
    if not any(_UNLOCK_MOUNT.match(line.rstrip("\r\n")) for line in lines[start:end]):
        volumes = [n for n in range(start, end) if re.match(r"^\s+volumes:\s*$", lines[n].rstrip("\r\n"))]
        if len(volumes) != 1:
            raise DeployCodeError(f"the tool's service has {len(volumes)} volumes: key(s); expected one, "
                                  f"to mount {UNLOCK_DIR}")
        item = next((line for line in lines[volumes[0] + 1:end] if line.lstrip().startswith("- ")), None)
        if item is None:
            raise DeployCodeError("the tool's service's volumes: list is empty; cannot place the unlock mount")
        indent = item[:len(item) - len(item.lstrip())]
        lines[volumes[0] + 1:volumes[0] + 1] = [
            f"{indent}# tmpfs on the host: the daemon's unlock file, gone with a reboot{ending}",
            f"{indent}- {UNLOCK_DIR}:{UNLOCK_DIR}{ending}"]
    return lines


def unlock_host_folder(text: str) -> str:
    """The host folder a compose file mounts as the unlock folder - :data:`UNLOCK_DIR` itself for a file
    that mounts none yet (the one this command then writes)."""
    for line in text.splitlines():
        match = _UNLOCK_MOUNT.match(line)
        if match:
            return match["host"].rstrip("/") or "/"
    return UNLOCK_DIR


def _service_span(lines: list[str], index: int) -> tuple[int, int]:
    """The lines of the service the line at *index* belongs to: from its name to the next one."""
    top = index
    while top > 0 and not re.match(r"^  [A-Za-z0-9_.\-]+:\s*$", lines[top].rstrip("\r\n")):
        top -= 1
    end = top + 1
    while end < len(lines):
        bare = lines[end].rstrip("\r\n")
        if bare.strip() and not bare.lstrip().startswith("#") and len(bare) - len(bare.lstrip()) <= 2:
            break
        end += 1
    return top, end


def compose_service(text: str) -> str:
    """The first service's name - the one the tool runs as."""
    in_services = False
    for line in text.splitlines():
        if re.match(r"^services:\s*$", line):
            in_services = True
            continue
        if in_services:
            match = re.match(r"^  ([A-Za-z0-9_.\-]+):\s*$", line)
            if match:
                return match.group(1)
            if line and not line.startswith(" ") and not line.startswith("#"):
                break
    raise DeployCodeError("the compose file names no service")


def switch_script(remote_dir: str, service: str, *, before_compose: str, sealed: bool = False,
                  apply_store_steps: bool = False, taking: node_config.Taking | None = None) -> str:
    """Plan the configuration's upgrade in the new image, then stop the old container, upgrade, start the new one.

    The plan runs **first, beside the running container**: on 2026-12-09 it ran after ``stop`` and
    ``rm``, met two conflicts, and left the worker with no container for 2.5 minutes. A plan that fails now
    puts the compose file back from ``before_compose`` and exits 3 - the running container never stopped.

    So does a store that still holds what the new version's start refuses (``db store-steps``): on
    2026-12-19 two such steps were met after the switch and every backup was refused for 13 minutes. With
    *apply_store_steps* they are taken there, before the stop.

    Run with :func:`~dbabrain.control.worker_unlock.key_stdin` as its stdin: the passphrase is not in
    the script, which is a file on the host while it runs. The first line is ``cd`` - the remote gate
    echoes that line alone. The passphrase is in no shell's environment and no container's
    configuration: each one-off run reads it on stdin (:func:`keyed_compose_run`), and the daemon
    ``up -d`` starts is locked until it is handed over.

    *taking*: on a rolling deploy, the configuration of the node that schedules - staged before the stop,
    put in place after it, so that ``upgrade-config`` upgrades what is in force (``control.node_config``).
    """
    return "\n".join([
        f"cd {shlex.quote(remote_dir)} || exit 1",
        READ_KEY_LINE,
        "if ! " + keyed_compose_run(service, "common upgrade-config '{}'", sealed=sealed) + "; then",
        f"  cp -p {shlex.quote(before_compose)} docker-compose.yml",
        "  echo 'REFUSED: the configuration does not upgrade cleanly in the new image (its plan above) - the "
        "compose file is put back and the running container was never stopped'",
        "  exit 3",
        "fi",
        "if ! " + keyed_compose_run(service, "db --config config.json store-steps"
                                    + (" --apply" if apply_store_steps else ""), sealed=sealed) + "; then",
        f"  cp -p {shlex.quote(before_compose)} docker-compose.yml",
        "  echo 'REFUSED: the store is not ready for the new version (the steps above) - the compose file is put back "
        "and the running container was never stopped. Take the steps, or run again with --apply-store-steps'",
        "  exit 3",
        "fi",
        *(taking.stage(before_compose=before_compose) if taking else ()),
        "set -e",
        "docker compose stop -t 120",
        "docker compose rm -f",
        *(taking.put() if taking else ()),
        keyed_compose_run(service, "common upgrade-config '{\"dry_run\": false}'", sealed=sealed),
        keyed_compose_run(service, "db --config config.json sync-config '{}'", sealed=sealed),
        "docker compose up -d",
    ]) + "\n"


def checks_script(remote_dir: str, service: str, *, before_compose: str, others: str, sealed: bool = False) -> str:
    """The switch's two checks alone, for a node that is not the only one on its store.

    They run **before the lease is handed over**: a deploy that is going to be refused must not have moved
    the schedule first. The store's steps are only read here, never taken - *others* (the nodes running on
    the store, as a sentence) would have the store changed under them, and which steps an older version
    still reads is not something this can know. So a step left is a refusal that says the way: that version
    is deployed with a stop. Exit 3 - the configuration; exit 4 - the store. Either puts the compose file
    back; nothing was stopped and the lease has not moved.
    """
    return "\n".join([
        f"cd {shlex.quote(remote_dir)} || exit 1",
        READ_KEY_LINE,
        "if ! " + keyed_compose_run(service, "common upgrade-config '{}'", sealed=sealed) + "; then",
        f"  cp -p {shlex.quote(before_compose)} docker-compose.yml",
        "  echo 'REFUSED: the configuration does not upgrade cleanly in the new image (its plan above) - the "
        "compose file is put back, the running container was never stopped and the scheduler lease has not moved'",
        "  exit 3",
        "fi",
        "if ! " + keyed_compose_run(service, "db --config config.json store-steps", sealed=sealed) + "; then",
        f"  cp -p {shlex.quote(before_compose)} docker-compose.yml",
        "  echo " + shlex.quote(
            "REFUSED: this version takes store steps (above) and another node is running on the same store: "
            f"{others}. A version that takes store steps is deployed with a stop - stop the other node's "
            "container (docker compose stop, on its host), run this again with --apply-store-steps, then deploy "
            "that node. The compose file is put back, the running container was never stopped and the scheduler "
            "lease has not moved"),
        "  exit 4",
        "fi",
    ]) + "\n"


def _local_image_id(tag: str) -> str:
    out = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", tag],
                         capture_output=True, text=True, check=False)
    if out.returncode != 0:
        raise DeployCodeError(f"no local image {tag}: {out.stderr.strip()[:200]}")
    return out.stdout.strip()


def _remote_script(client, script: str, what: str, *, stdin: str | None = None) -> str:
    result = client.run_script(script) if stdin is None else client.run_script(script, stdin=stdin)
    output = (result.stdout or "") + (result.stderr or "")
    print(output.rstrip())
    if not result.ok:
        raise DeployCodeError(f"{what} failed (exit {result.exit_code}); the worker's previous state "
                              "is kept under runtime/pre_deploy_*")
    return output


def _check_image_arguments(image_tar: str | Path | None, image_id: str) -> None:
    if bool(image_tar) != bool(image_id):
        raise DeployCodeError("--image-tar and --image-id go together: the tar built elsewhere, and the id "
                              "it was built with - the worker's loaded image is held to that id.")
    if image_tar and not re.fullmatch(r"sha256:[0-9a-f]{64}", str(image_id).strip()):
        raise DeployCodeError(f"--image-id must be the image's full id (sha256:<64 hex>); got {image_id!r}.")
    if image_tar and not Path(image_tar).is_file():
        raise DeployCodeError(f"--image-tar {image_tar} is not a file here.")


@dataclass
class _Place:
    """One node's place on the host, read before anything is changed: its compose file pointed at the new
    image, the service the tool runs as, and whether its tree is sealed."""

    compose_path: str
    plan: ComposePlan
    service: str
    sealed: bool


def _read_place(client, *, remote_dir: str, container: str, image: str, version: str,
                other_nodes: tuple[tuple[str, str, str], ...]) -> _Place:
    compose_path = f"{remote_dir.rstrip('/')}/docker-compose.yml"
    code, compose_text, err = ssh_capture(client, f"cat {shlex.quote(compose_path)}")
    if code != 0:
        raise DeployCodeError(f"cannot read {compose_path}: {err.strip()[:200]}")
    # The host folder this node's file mounts as its unlock folder - its own, where two containers
    # share a host - is the one held to a tmpfs, not a folder this code names.
    unlock_folder = unlock_host_folder(compose_text)
    code, fstype, _ = ssh_capture(client, f"stat -f -c %T {shlex.quote(unlock_folder.rsplit('/', 1)[0] or '/')}")
    if code == 0 and fstype.strip() and fstype.strip() != "tmpfs":
        raise DeployCodeError(f"{unlock_folder} is on {fstype.strip()}, not a tmpfs: the passphrase written "
                              "there would outlive a reboot and sit on the disk")
    # The unlock at the end of the switch would refuse this host: said here, with the old container still running.
    _, swaps, _ = ssh_capture(client, host_swap.listing_command())
    if refused := host_swap.refusal(swaps):
        raise DeployCodeError(f"{refused} Nothing was built or changed.")
    if other_nodes:
        _refuse_a_compose_project_two_nodes_share(client, remote_dir=remote_dir, container=container,
                                                  other_nodes=other_nodes)
    plan = plan_compose(compose_text, image)
    service = compose_service(compose_text)
    # A sealed worker (2.0.0): its tree and its compose file say the same, or nothing is changed.
    sealed = sealed_worker.is_sealed(client)
    if sealed != sealed_tree.compose_is_sealed(compose_text):
        raise DeployCodeError(
            f"the worker {'has' if sealed else 'has no'} sealed tree but its compose file "
            f"{'does not name' if sealed else 'names'} {sealed_tree.SEALED_TREE_ENV_VAR}: one of them is "
            "not what the other says - run `control seal-worker`, or fix the compose file by hand")
    if sealed:
        print(f"the worker keeps its files sealed ({remote_dir}/sealed): upgrade-config and sync-config "
              "open the tree in their own container, and seal what they change")
    print(f"version {version}: image {plan.previous_image} -> {image}; service '{service}', "
          f"container '{container}', root {remote_dir}")
    for old, new in plan.changes:
        print(f"  - {old.strip()}\n  + {new.strip()}")
    return _Place(compose_path=compose_path, plan=plan, service=service, sealed=sealed)


def _send_image(client, *, remote_dir: str, image: str, version: str, image_tar: str | Path | None,
                image_id: str, skip_build: bool, platform: str) -> str:
    """The image on the host, loaded and held to the id it was built with; that id."""
    if image_tar:
        local_id = str(image_id).strip()
        tar = Path(image_tar)
    else:
        require_docker()
        if not skip_build:
            run_local(["docker", "build", "--platform", platform,
                       "--label", f"org.opencontainers.image.version={version}", "-t", image, "."],
                      cwd=DBABRAIN_ROOT)
        local_id = _local_image_id(image)
        BUNDLE_DIR.mkdir(parents=True, exist_ok=True)
        tar = BUNDLE_DIR / f"{IMAGE_REPO}_image_{version}.tar"
        run_local(["docker", "save", image, "-o", str(tar)])
    remote_tar = f"{remote_dir.rstrip('/')}/runtime/images/{IMAGE_REPO}_image_{version}.tar"
    client.put(tar, remote_tar)
    ssh_run(client, f"docker load -i {shlex.quote(remote_tar)}")
    code, remote_id, _ = ssh_capture(client, f"docker image inspect -f '{{{{.Id}}}}' {shlex.quote(image)}")
    if code != 0 or remote_id.strip() != local_id:
        raise DeployCodeError(f"the loaded image is not the one built: {remote_id.strip()} != {local_id}")
    return local_id


def _switch(client, place: _Place, *, remote_dir: str, container: str, secret_key: str, version: str,
            apply_store_steps: bool, before_the_stop, holder_root: str = "") -> tuple[str, dict, str]:
    """One node's switch to the image its compose plan names: the way back kept, the compose file written,
    *before_the_stop* (the lease's part - it may refuse, and then puts the compose file back), the stop,
    ``upgrade-config`` and ``sync-config`` in the new image, the start, the unlock, and the container read
    back. *holder_root*: the tool root of the node that schedules, whose configuration this one takes
    between its stop and its start. Returns the container's state, what *before_the_stop* answered, and the
    way back's folder."""
    backup = f"runtime/pre_deploy_{version}_{file_stamp()}"
    ssh_run(client, f"cd {shlex.quote(remote_dir)} && mkdir -p {backup} && "
                    f"cp -p docker-compose.yml {backup}/docker-compose.yml.before && "
                    f"tar czf {backup}/data.tgz {'sealed' if place.sealed else 'data assets config.json'}")
    client.put_bytes(place.plan.text.encode("utf-8"), place.compose_path)

    handed = before_the_stop(client, container=container, secret_key=secret_key, remote_dir=remote_dir,
                             service=place.service, sealed=place.sealed, version=version,
                             before_compose=f"{backup}/docker-compose.yml.before")
    _remote_script(client, switch_script(remote_dir, place.service, sealed=place.sealed,
                                         apply_store_steps=apply_store_steps,
                                         taking=node_config.Taking(holder_root, backup, place.sealed)
                                         if holder_root else None,
                                         before_compose=f"{backup}/docker-compose.yml.before"), "the switch",
                   stdin=key_stdin(secret_key))
    # The new daemon waits locked; the predecessor's state may still be on the tmpfs, hence force.
    if unlock_worker(client, container=container, secret_key=secret_key, force=True) != 0:
        raise DeployCodeError("the new container runs but its daemon is still locked - run "
                              "`control unlock-worker` (the way back is kept under runtime/pre_deploy_*)")
    code, state, _ = ssh_capture(client, "docker inspect -f '{{.RestartCount}} {{.State.Status}} "
                                         f"{{{{.Config.Image}}}}' {shlex.quote(container)}")
    print(f"container {container}: {state.strip()}")
    ssh_run(client, f"docker exec {shlex.quote(container)} dbabrain --version")
    # A file of the node's own goes on hiding the package's after its reason has gone: said when the package has just changed.
    _code, hidden, _err = ssh_capture(client, f"docker exec {shlex.quote(container)} dbabrain metrics own-files --hiding")
    if hidden.strip():
        print(f"container {container}: {hidden.strip()}")
    return state.strip(), handed, backup


def deploy_code(*, host: str, user: str, password: str, port: int = 22, secret_key: str,
                remote_dir: str = DEFAULT_REMOTE_DIR, container: str = DEFAULT_CONTAINER,
                apply: bool = False, skip_build: bool = False,
                platform: str = "linux/amd64", image_tar: str | Path | None = None,
                image_id: str = "", apply_store_steps: bool = False,
                other_nodes: tuple[tuple[str, str, str], ...] = ()) -> dict:
    """Plan, or with *apply* run, the code-only deployment described in the module docstring.

    *other_nodes* are the nodes config.json names on the same host beside the one acted on - each
    ``(node_id, container, remote_dir)`` - when two containers share a host: their compose
    project must not be this one's, and the image they run is kept.
    """
    _check_image_arguments(image_tar, image_id)
    version = read_version()
    image = f"{IMAGE_REPO}:{version}"

    client = worker_connect(host, user, password, port, remote_dir=remote_dir, passphrase=secret_key)
    try:
        place = _read_place(client, remote_dir=remote_dir, container=container, image=image, version=version,
                            other_nodes=other_nodes)
        plan = place.plan
        # Who schedules, asked of the container as it runs. Read here for the plan and for a
        # refusal before anything is built; read again just before the stop, which is the one that decides.
        move = scheduler_handover.read_move(client, container, secret_key)
        print(f"scheduler: {move.why}")
        if apply and move.kind == scheduler_handover.REFUSED:
            raise DeployCodeError(f"{move.why}. Nothing was built or changed. A node whose lease cannot be read "
                                  "is deployed with a stop: stop its container (docker compose stop) and run "
                                  "this again.")
        before_the_stop = []
        if move.others:
            before_the_stop.append("with another node running on the store: check upgrade-config's plan and "
                                   "that the store has no step left, before the lease moves")
        if move.kind == scheduler_handover.HAND_OVER:
            before_the_stop.append(f"ask node {move.to_node} to take the scheduler lease - it must run this "
                                   "version already - wait until it has, then wait for this node's runs in "
                                   "flight (the node's handover_wait_seconds); a run still open then is not cut: "
                                   "the deploy stops there")
        steps = [("use the image tar built elsewhere" if image_tar else
                  "build the image here" if not skip_build else "use the image already built here"),
                 "save it to a tar and send it", "docker load, and compare the image id",
                 "keep the compose file and a tar of data/, assets/, config.json",
                 "write the compose file",
                 "plan upgrade-config in the new image beside the running container - a plan that fails "
                 "puts the compose file back and stops nothing",
                 ("take the store's steps in the new image (store-steps --apply)" if apply_store_steps else
                  "read the store's steps in the new image (store-steps)")
                 + " - one left puts the compose file back and stops nothing",
                 *before_the_stop,
                 "stop and remove the running container",
                 "upgrade-config (apply) and sync-config in the new image",
                 "start (locked), then hand the daemon its passphrase (unlock-worker)",
                 "read the container and its version back",
                 "remove every other dbabrain image, the tar and the way back (worker_prune)"]
        if not apply:
            print("PLAN ONLY - nothing built, nothing changed. --apply would:\n  "
                  + "\n  ".join(f"{n}. {s}" for n, s in enumerate(steps, 1)))
            return {"applied": False, "image": image, "previous_image": plan.previous_image,
                    "compose_changes": plan.changes, "steps": steps, "scheduler": move.kind}

        local_id = _send_image(client, remote_dir=remote_dir, image=image, version=version, image_tar=image_tar,
                               image_id=image_id, skip_build=skip_build, platform=platform)
        state, handed, backup = _switch(client, place, remote_dir=remote_dir, container=container,
                                        secret_key=secret_key, version=version,
                                        apply_store_steps=apply_store_steps,
                                        before_the_stop=_move_the_lease_first)
        # The way back lived only for the switch. Once the new container runs, it goes, with every
        # other image and the tar just loaded: the worker holds one dbabrain (worker_prune). A
        # container that is not running keeps all of it - prune_worker refuses then.
        pruned = prune_worker(client, remote_dir=remote_dir, container=container, apply=True,
                              keep_running=tuple(other[1] for other in other_nodes))
        return {"applied": True, "image": image, "image_id": local_id,
                "backup": f"{remote_dir}/{backup}" if pruned != 0 else "",
                "pruned": pruned == 0, "scheduler": handed["kind"], "handover": handed["handover"],
                "previous_image": plan.previous_image, "container_state": state}
    finally:
        client.close()


def _refuse_a_compose_project_two_nodes_share(client, *, remote_dir: str, container: str,
                                              other_nodes: tuple[tuple[str, str, str], ...]) -> None:
    """Two containers on one host: the switch of one must not be able to reach the other.

    The switch stops and removes with ``docker compose stop`` / ``rm`` in the node's folder, and Compose
    finds "its" containers by the **project name** - the folder's base name unless the file says
    ``name:``. Two tool roots whose folders end alike (``/opt/a/dbabrain`` and ``/opt/b/dbabrain``) are
    one project to it, and stopping the node that stands by would stop the node that schedules. Read on
    the host before anything is built: the project's name in this folder and in each other node's, and
    the folder the container named was made from.
    """
    def project(folder: str) -> str:
        _code, out, _err = ssh_capture(
            client, f"cd {shlex.quote(folder)} 2>/dev/null && docker compose config 2>/dev/null "
                    "| sed -n 's/^name: *//p' | head -n 1")
        return out.strip().strip("\"'")

    mine = project(remote_dir)
    if not mine:
        raise DeployCodeError(f"the compose project's name could not be read in {remote_dir} (docker compose "
                              "config): with another node on this host nothing is stopped by a name that was "
                              "not read. Nothing was built or changed.")
    for node_id, _other_container, other_dir in other_nodes:
        if other_dir and project(other_dir) == mine:
            raise DeployCodeError(
                f"{remote_dir} and node {node_id}'s {other_dir} are one compose project ({mine!r}): `docker "
                "compose stop` in either stops both nodes' containers. Give each its own project - folders "
                "with different names, or `name:` at the top of each compose file. Nothing was built or changed.")
    _code, made_in, _err = ssh_capture(
        client, "docker inspect -f '{{index .Config.Labels \"com.docker.compose.project.working_dir\"}}' "
                f"{shlex.quote(container)} 2>/dev/null")
    made_in = made_in.strip().rstrip("/")
    if made_in and made_in != "<no value>" and made_in != remote_dir.rstrip("/"):
        raise DeployCodeError(f"container {container} was made from {made_in}, not {remote_dir}: the container "
                              "and the folder name two different nodes. Nothing was built or changed.")


def _move_the_lease_first(client, *, container: str, secret_key: str, remote_dir: str, service: str,
                          sealed: bool, version: str, before_compose: str) -> dict:
    """What comes between the new compose file and the stop on an estate of two nodes: read who
    schedules now - the image took minutes to arrive, and the lease may have moved since the plan - run the
    checks while nothing has changed, and have the other node take the lease.

    Every refusal here puts the compose file back: the running container was never stopped, and a compose
    file naming an image it does not run is the state the next ``docker compose up`` would act on.
    """
    def put_back() -> None:
        ssh_run(client, f"cd {shlex.quote(remote_dir)} && cp -p {shlex.quote(before_compose)} docker-compose.yml")

    move = scheduler_handover.read_move(client, container, secret_key)
    print(f"scheduler: {move.why}")
    if move.kind == scheduler_handover.REFUSED:
        put_back()
        raise DeployCodeError(f"{move.why}. The compose file is put back and nothing was stopped.")
    in_flight = scheduler_handover.leased_runs(move.report or {})
    if move.kind == scheduler_handover.SWITCH_AT_ONCE and in_flight:
        # It gave the lease away and is still finishing what it started (the daemon's own
        # handover_wait_seconds): the stop would cut those runs - the one thing a deploy on two nodes is for.
        put_back()
        raise DeployCodeError(
            f"this node stands by, but {len(in_flight)} run(s) it started under the lease are still in flight "
            f"({', '.join(sorted(str(run.get('code')) for run in in_flight))}): its container is not stopped "
            "while they run. The compose file is put back and nothing was stopped; run this again when they "
            "have ended.")
    if move.kind == scheduler_handover.HAND_OVER:
        taker = move.others[0]
        if str(taker.get("version") or "") != version:
            # The new version takes the work only once it is there and read: the lease does not go to the
            # node still on another version, to come back later.
            put_back()
            raise DeployCodeError(
                f"this node schedules, and node {taker.get('node')} - the one that would take the scheduler "
                f"lease - runs version {taker.get('version')}, not {version}. The lease is not handed to a node "
                "on another version: deploy the node that stands by first (deploy-code --node <its node_id>), "
                "or both in order with deploy-code --rolling. The compose file is put back and nothing was "
                "stopped.")
    if move.others:
        others = ", ".join(f"node {one['node']} on {one['host']} (version {one['version']})" for one in move.others)
        _remote_script(client, checks_script(remote_dir, service, sealed=sealed, others=others,
                                             before_compose=before_compose),
                       "the check before the scheduler lease moves", stdin=key_stdin(secret_key))
    handover = None
    if move.kind == scheduler_handover.HAND_OVER:
        try:
            handover = scheduler_handover.hand_over(
                lambda command, request: scheduler_handover.ask_the_node(client, container, secret_key,
                                                                         command, request),
                move, asked_by=f"deploy-code {version}")
        except scheduler_handover.HandoverFailed:
            put_back()
            raise
        if handover["left_open"]:
            put_back()
            raise DeployCodeError(
                f"the scheduler lease has moved to node {move.to_node}, and {len(handover['left_open'])} run(s) "
                "this node started are still in flight after its handover_wait_seconds ("
                + ", ".join(sorted(str(run.get("code")) for run in handover["left_open"]))
                + "): its container is not stopped while they run. The compose file is put back; run this again "
                  "when they have ended.")
    return {"kind": move.kind, "handover": handover}


#: What the health ask runs inside a node's container: the console's own address, the standard library, and
#: the status with the one word it answers. Not an app's CLI (rules R42) - a request, as the proxy makes it.
_HEALTH_ASK = (
    "import sys, urllib.request, urllib.error\n"
    "try:\n"
    "    answer = urllib.request.urlopen('http://' + sys.argv[1] + sys.argv[2], timeout=float(sys.argv[3]))\n"
    "    print(answer.status, answer.read(40).decode('ascii', 'replace').strip())\n"
    "except urllib.error.HTTPError as refused:\n"
    "    print(refused.code, refused.read(40).decode('ascii', 'replace').strip())\n")


class _RollingHost:
    """The operations ``rolling_deploy.roll`` asks for, on the host the two nodes share."""

    def __init__(self, clients: dict, nodes: tuple, *, secret_key: str, image: str, version: str) -> None:
        self.clients, self.nodes = clients, nodes
        self.secret_key, self.image, self.version = secret_key, image, version

    def read(self, node) -> rolling_deploy.Facts:
        client = self.clients[node.node_id]
        code, out, _err = ssh_capture(client, "docker inspect -f '{{.State.Status}} {{.Image}}' "
                                              + shlex.quote(node.container))
        parts = out.split() if code == 0 else []
        facts = {"node_id": node.node_id, "container": node.container}
        if not parts or parts[0] != "running":
            return rolling_deploy.Facts(**facts, status=parts[0] if parts else "no such container")
        code, said, _err = ssh_capture(client, f"docker exec {shlex.quote(node.container)} dbabrain --version")
        facts.update(running=True, image_id=parts[1] if len(parts) > 1 else "",
                     version=said.strip() if code == 0 else "")
        lock = read_state(client, node.container)
        # A daemon given its passphrase in its environment (before 1.0.0's unlock file) is unlocked by that.
        state = "unlocked" if lock.get("configured") is False else str(lock.get("state") or "")
        if state != "unlocked":
            return rolling_deploy.Facts(**facts, lock=state)
        answer = scheduler_handover.ask_the_node(client, node.container, self.secret_key, "scheduler-status", {})
        if answer.envelope is None or not answer.envelope.get("success"):
            return rolling_deploy.Facts(**facts, lock=state,
                                        why=str((answer.envelope or {}).get("error") or answer.detail or answer.why))
        return rolling_deploy.Facts(**facts, lock=state, report=answer.envelope.get("data") or {})

    def health(self, node, seconds: int):
        code, out, err = ssh_capture(
            self.clients[node.node_id],
            f"docker exec {shlex.quote(node.container)} python -c {shlex.quote(_HEALTH_ASK)} "
            f"{shlex.quote(node.web_address)} {shlex.quote(web_proxy.HEALTH_PATH)} {int(seconds)}")
        words = out.split()
        if code != 0 or len(words) < 2 or not words[0].isdigit():
            # Python's last line is the reason; the lines above it are where in our own script it was raised.
            said = [line.strip() for line in (err.strip() or out.strip()).splitlines() if line.strip()]
            return said[-1][:200] if said else f"exit {code}"
        return int(words[0]), words[1]

    def commands(self, node) -> str:
        answer = scheduler_handover.ask_the_node(self.clients[node.node_id], node.container, self.secret_key,
                                                 "self-status", {}, module=common_cli.DEFAULT_MODULE)
        if answer.envelope is None:
            return answer.detail[-200:] or answer.why
        return "" if answer.envelope.get("success") else str(answer.envelope.get("error") or "self-status failed")

    def _others(self, node) -> tuple:
        return tuple(other for other in self.nodes if other.node_id != node.node_id)

    def switch(self, node) -> None:
        client = self.clients[node.node_id]
        # What is in force is the lease holder's configuration: this node takes it with the new image. A node
        # that nobody schedules beside keeps its own - there is no other that is known to be in force.
        holder = next((other for other in self._others(node) if self._schedules(other)), None)
        print(f"configuration of node {node.node_id}: "
              + (f"taken from node {holder.node_id}, which schedules" if holder else "its own - no other node schedules"))
        place = _read_place(client, remote_dir=node.remote_dir, container=node.container, image=self.image,
                            version=self.version,
                            other_nodes=tuple((o.node_id, o.container, o.remote_dir) for o in self._others(node)))
        _switch(client, place, remote_dir=node.remote_dir, container=node.container, secret_key=self.secret_key,
                version=self.version, apply_store_steps=False, before_the_stop=self._still_free_to_stop,
                holder_root=holder.remote_dir if holder else "")

    def _schedules(self, node) -> bool:
        facts = self.read(node)
        return facts.answers and facts.holds

    def changed_since_taken(self, holder, taker) -> list[str]:
        """The configuration files *holder* wrote after *taker* took its configuration."""
        code, out, err = ssh_capture(self.clients[holder.node_id],
                                     node_config.changed_since_script(holder.remote_dir, taker.remote_dir))
        if code != 0:
            raise rolling_deploy.RollingStopped(
                f"whether node {holder.node_id}'s configuration changed since node {taker.node_id} took it could not "
                f"be read ({err.strip()[:200] or f'exit {code}'}). The scheduler lease was not moved.")
        return sorted(line.strip() for line in out.splitlines() if line.strip())

    def _still_free_to_stop(self, client, *, container: str, secret_key: str, remote_dir: str, service: str,
                            sealed: bool, version: str, before_compose: str) -> dict:
        """The last reading before a container is stopped - the compose file is written, the image was
        loaded minutes ago. A node that holds the lease now, or still has a run it started under it in
        flight, is not the node that was decided on: the file goes back and nothing is stopped."""
        move = scheduler_handover.read_move(client, container, secret_key)
        in_flight = scheduler_handover.leased_runs(move.report or {})
        if move.kind != scheduler_handover.SWITCH_AT_ONCE or in_flight:
            ssh_run(client, f"cd {shlex.quote(remote_dir)} && cp -p {shlex.quote(before_compose)} docker-compose.yml")
            raise rolling_deploy.RollingStopped(
                f"container {container} was about to be replaced and is no longer free to stop: "
                + (f"{len(in_flight)} run(s) it started under the lease are in flight" if in_flight else move.why)
                + ". The compose file is put back and nothing was stopped; run this again - it reads both "
                  "nodes anew.")
        others = ", ".join(f"node {one['node']} on {one['host']} (version {one['version']})" for one in move.others)
        if move.others:
            _remote_script(client, checks_script(remote_dir, service, sealed=sealed, others=others,
                                                 before_compose=before_compose),
                           "the check before a node is replaced", stdin=key_stdin(secret_key))
        return {"kind": move.kind, "handover": None}

    def hand_over(self, old, new_identity: str) -> dict:
        client = self.clients[old.node_id]
        move = scheduler_handover.read_move(client, old.container, self.secret_key)
        if move.kind != scheduler_handover.HAND_OVER or move.to_node != new_identity:
            raise rolling_deploy.RollingStopped(
                f"node {old.node_id} was to hand the scheduler lease to node {new_identity}, and as it is read "
                f"now: {move.why}. Nothing was asked of it and nothing was stopped; run this again.")
        return scheduler_handover.hand_over(
            lambda command, request: scheduler_handover.ask_the_node(client, old.container, self.secret_key,
                                                                     command, request),
            move, asked_by=f"deploy-code {self.version} --rolling")


def deploy_code_rolling(*, host: str, user: str, password: str, port: int = 22, secret_key: str, nodes: tuple,
                        apply: bool = False, skip_build: bool = False, platform: str = "linux/amd64",
                        image_tar: str | Path | None = None, image_id: str = "") -> dict:
    """``deploy-code --rolling``: both nodes of one host to this version, in the order that stops nothing
    (``control.rolling_deploy``). *nodes* are the host's two ``worker[]`` entries. A plan unless *apply*."""
    _check_image_arguments(image_tar, image_id)
    if len(nodes) != 2:
        raise DeployCodeError(f"--rolling upgrades the two nodes of one host; {len(nodes)} were given.")
    for node in nodes:
        unstated = [name for name in ("container", "remote_dir", "web_address") if not getattr(node, name, "")]
        if unstated:
            # web_address: the node's console as the host's proxy reaches it - where its health path is asked.
            raise DeployCodeError(f"--rolling: node {node.node_id} states no {', '.join(unstated)} in config.json "
                                  "(worker[]). A node is not replaced on a guess of where it is, and a new "
                                  "container is not trusted with the work before its console was asked.")
    version = read_version()
    image = f"{IMAGE_REPO}:{version}"
    clients = {}
    try:
        for node in nodes:
            clients[node.node_id] = worker_connect(host, user, password, port, remote_dir=node.remote_dir,
                                                   passphrase=secret_key)
        ops = _RollingHost(clients, tuple(nodes), secret_key=secret_key, image=image, version=version)
        first, second = (ops.read(node) for node in nodes)
        print(f"rolling deploy of {image}: {first.says()}; {second.says()}")
        if not apply:
            # The image is not built for a plan, so a node "on it" is one that says this version.
            on_it = {facts.node_id: facts.running and version in facts.version.split() for facts in (first, second)}
            stand_in = "sha256:" + "0" * 64
            step = rolling_deploy.next_step(*(rolling_deploy.Facts(**{**facts.__dict__, "image_id": stand_in
                                              if on_it[facts.node_id] else "not-this-image"})
                                              for facts in (first, second)), stand_in)
            print(f"PLAN ONLY - nothing built, nothing changed. The next step would be: {step.kind.replace('_', ' ')}"
                  + (f" node {step.node_id}" if step.node_id else "") + f" - {step.why}.\n"
                  "--apply does, one step at a time, each read from the two containers as they are then:\n"
                  "  1. load the image on the host and compare its id\n"
                  "  2. switch the node that stands by, with the holder's configuration taken over its own; the "
                  "holder goes on working\n"
                  "  3. hold the new container to its list: image, version, unlocked, reporting to the store, "
                  "health path 'standby', command layer - or stop there, the holder untouched\n"
                  "  4. take the holder's configuration once more if it changed meanwhile; then move the "
                  "scheduler lease; hold the new holder to its list: health path 'holder', "
                  "every service of the lease holder running on it\n"
                  "  5. wait for the old holder's runs in flight - none is cut; still open after its "
                  "handover_wait_seconds, stop there\n"
                  "  6. switch the second container, and hold it to the standby's list\n"
                  "  7. remove the other dbabrain images, the tar and the ways back (worker_prune)")
            return {"applied": False, "image": image, "next": step.kind, "node": step.node_id}
        local_id = _send_image(clients[nodes[0].node_id], remote_dir=nodes[0].remote_dir, image=image,
                               version=version, image_tar=image_tar, image_id=image_id, skip_build=skip_build,
                               platform=platform)
        result = rolling_deploy.roll(ops, tuple(nodes), image_id=local_id, version=version)
        for node in nodes:
            prune_worker(clients[node.node_id], remote_dir=node.remote_dir, container=node.container, apply=True,
                         keep_running=tuple(other.container for other in nodes if other.node_id != node.node_id))
        return {"applied": True, "image": image, **result}
    finally:
        for client in clients.values():
            client.close()
