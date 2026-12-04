"""``control seal-worker``: move a worker's files from clear to its sealed tree, once (2.0.0, item 1.500, S5).

The operator, 2026-12-02: *on the worker the json files, the data, the secrets, even the sql, py, metric
sql files must all be encrypted*. A worker running 2.0.0 can keep them sealed (``docs/03``, *A sealed
worker*); this is the one step that turns a clear worker into a sealed one. A plan unless ``--apply``:

1. **Read**: the compose file is the clear layout this rewrites (``lib.sealed_tree.sealed_compose``) and
   the worker has no tree yet; the files to seal are counted.
2. **Stop** the container (``docker compose stop -t 120``, then ``rm``) - nothing writes while it seals.
3. **Seal**, in a one-off container of the same image with ``sealed/`` mounted and the passphrase on
   stdin (never on an argv or in a file): ``sealed-file init`` - the tree's identity into the worker's
   store, read back - then ``seal-tree``, which seals every clear file and opens each again against its
   SHA-256. The number of sealed files on the host is held to its answer.
4. **Move the clear tree aside**: ``config.json``, ``data/``, ``assets/``, ``runtime/instance_bundles/`` and
   ``runtime/evidence/`` to ``archive/clear_<stamp>/`` (0700), each under its own name, with the compose file as it was. **The tool deletes none of it**
   (the operator's rule): the run ends by printing the one command that does - until it is run, the
   clear copy is still on the disk, and ``worker-status`` says so.
5. **Switch** the compose file to the sealed layout, start the container - locked - and unlock it; the
   daemon opens the tree into memory. ``config.json`` must be the link into memory and ``data/`` a tmpfs,
   read back from inside the container.

A step that fails says which, and what state the worker is in. Up to step 3 nothing clear has moved: the
container is started again as it was and the ``sealed/`` it began is left for the operator to move away.
After it, nothing is retried behind the operator's back.
"""

from __future__ import annotations

import json
import shlex
from typing import Any, Callable

from dbabrain.control import sealed_worker
from dbabrain.control._support import DEFAULT_CONTAINER, DEFAULT_REMOTE_DIR, ssh_capture, ssh_connect, ssh_run
from dbabrain.control.deploy_code import compose_service
from dbabrain.control.worker_unlock import READ_KEY_LINE, key_stdin, keyed_compose_run, unlock_worker
from dbabrain.lib import sealed_tree as T
from dbabrain.lib.timezone import file_stamp
from dbabrain.lib.vault_file import check_recipient

#: Where the clear tree goes, under the worker's root: for the operator to delete.
ARCHIVE_DIR = "archive"
#: Where step 3 builds the tree on the host: renamed to ``sealed/`` only once it is complete and counted, so a
#: run that stops leaves nothing a deploy would take for a sealed worker.
STAGING_DIR = "sealed.new"
#: What leaves the host's disk: the clear tree's places in the root. The rest of ``runtime/`` (report pages,
#: the certificate vault's own sealed files, SLA months) stays where it is.
#: ``secrets/`` is the master's plaintext source, of no use on a worker (it reads the encrypted store only) - and
#: found there, 0644, on 2026-12-02.
CLEAR_PLACES = ("config.json", "data", "assets", "secrets", "runtime/instance_bundles", "runtime/evidence")


class SealWorkerRefused(SystemExit):
    """A refusal or a stop: the message says what state the worker is in."""


def seal_script(*, remote_dir: str, service: str, tool_root: str, recovery_recipients: list[str]) -> str:
    """The one-off runs of step 3, the passphrase read on stdin (:func:`key_stdin`) - never in the script."""
    on_host = remote_dir.rstrip("/") + "/" + STAGING_DIR
    mount = "-v " + shlex.quote(f"{on_host}:{tool_root}/{T.TREE_DIR}")
    init = json.dumps({"action": "init", "root": tool_root, "recovery_recipients": recovery_recipients})
    seal = json.dumps({"action": "seal-tree", "root": tool_root})
    return "\n".join([
        f"cd {shlex.quote(remote_dir)} || exit 1",
        READ_KEY_LINE,
        "set -e",
        f"mkdir -p {STAGING_DIR} && chmod 700 {STAGING_DIR}",
        keyed_compose_run(service, f"common sealed-file {shlex.quote(init)}", options=mount),
        keyed_compose_run(service, f"common sealed-file {shlex.quote(seal)}", options=mount),
    ]) + "\n"


def seal_tree_answer(output: str) -> dict[str, Any]:
    """The ``seal-tree`` answer's ``data`` out of the run's output - the last JSON object that has it."""
    found: dict[str, Any] = {}
    decoder = json.JSONDecoder()
    index = 0
    while True:
        start = output.find("{", index)
        if start < 0:
            return found
        try:
            value, end = decoder.raw_decode(output, start)
        except ValueError:
            index = start + 1
            continue
        data = value.get("data") if isinstance(value, dict) else None
        if isinstance(data, dict) and data.get("action") == "seal-tree":
            found = data
        index = end


def seal_worker(*, host: str, user: str, password: str, port: int = 22, secret_key: str,
                recovery_recipients: list[str], remote_dir: str = DEFAULT_REMOTE_DIR,
                container: str = DEFAULT_CONTAINER, apply: bool = False,
                say: Callable[[str], None] = print) -> int:
    recovery = [check_recipient(item) for item in recovery_recipients or []]
    if apply and not recovery:
        raise SealWorkerRefused("--recovery-recipient is required: at least one age1... key whose private half the "
                                "operator keeps off every machine (age-keygen), so a lost passphrase loses nothing")
    if apply and not secret_key:
        raise SealWorkerRefused("the passphrase is required (--key / --key-base64): the tree's identity goes into the "
                                "worker's store, and every sealed file is opened again to prove it")
    root = remote_dir.rstrip("/")
    compose_path = f"{root}/docker-compose.yml"
    client = ssh_connect(host, user, password, port)
    try:
        # 1. Read.
        if sealed_worker.read_manifest(client, root) is not None:
            raise SealWorkerRefused(f"{root}/{T.TREE_DIR} already holds a sealed tree: this worker is sealed")
        code, compose_text, err = ssh_capture(client, f"cat {shlex.quote(compose_path)}")
        if code != 0:
            raise SealWorkerRefused(f"cannot read {compose_path}: {err.strip()[:200]}")
        if T.compose_is_sealed(compose_text):
            raise SealWorkerRefused(f"{compose_path} already names {T.SEALED_TREE_ENV_VAR}, but there is no tree: "
                                    "fix the compose file by hand first")
        sealed_text = T.sealed_compose(compose_text)
        tool_root = T.compose_tool_root(compose_text)
        service = compose_service(compose_text)
        code, counted, _ = ssh_capture(client, f"cd {shlex.quote(root)} && find "
                                               f"{' '.join(shlex.quote(name) for name in CLEAR_PLACES)} "
                                               "-type f 2>/dev/null | wc -l")
        say(f"worker {host}:{root}, service '{service}', container '{container}', tool root {tool_root}")
        say(f"files under {', '.join(CLEAR_PLACES)} on the host's disk: {counted.strip() or '?'}")
        say("the compose file becomes:")
        for line in sealed_text.splitlines():
            if line not in compose_text.splitlines():
                say(f"  + {line}")
        for line in compose_text.splitlines():
            if line not in sealed_text.splitlines():
                say(f"  - {line}")
        steps = ["stop and remove the container",
                 "seal: sealed-file init (identity into the worker's store, read back), then seal-tree "
                 "(every clear file sealed and opened again against its SHA-256), in a one-off container",
                 f"move {', '.join(CLEAR_PLACES)} and the old compose file to {root}/{ARCHIVE_DIR}/"
                 "clear_<stamp>/ - for the operator to delete",
                 "write the sealed compose file, start (locked), unlock; read back the link and the tmpfs"]
        if not apply:
            say("PLAN ONLY - nothing changed. --apply would:\n  " + "\n  ".join(f"{n}. {s}" for n, s in
                                                                               enumerate(steps, 2)))
            return 0

        code, staged, _ = ssh_capture(client, f"test -e {shlex.quote(f'{root}/{STAGING_DIR}')} && echo yes")
        if staged.strip() == "yes":
            raise SealWorkerRefused(f"{root}/{STAGING_DIR} is there: a run that stopped. Move it away first "
                                    f"(it is not used): sudo mv {root}/{STAGING_DIR} {root}/{ARCHIVE_DIR}/")
        say("\n2. stop and remove the container")
        ssh_run(client, f"cd {shlex.quote(root)} && docker compose stop -t 120 && docker compose rm -f")
        # Nothing else may still write the clear tree while it is sealed (a daemon started by hand under
        # another name): every running container with the tool root's data/ mounted is one too many.
        code, still, _ = ssh_capture(client, f"docker ps --format '{{{{.Names}}}}' --filter "
                                             f"volume={shlex.quote(f'{root}/data')}")
        if code != 0 or still.strip():
            ssh_run(client, f"cd {shlex.quote(root)} && docker compose up -d", check=False)
            unlock_worker(client, container=container, secret_key=secret_key, force=True, say=say)
            raise SealWorkerRefused(f"a container still runs on {root}/data after the stop: {still.strip() or '?'} - "
                                    "stop it first; the worker was started again as it was")
        say("3. seal")
        try:
            result = client.run_script(seal_script(remote_dir=root, service=service, tool_root=tool_root,
                                                   recovery_recipients=recovery), stdin=key_stdin(secret_key))
            answer = seal_tree_answer(result.stdout or "")
            if not result.ok or not answer:
                raise SealWorkerRefused(f"sealing failed (exit {result.exit_code}): "
                                        f"{((result.stderr or '') + (result.stdout or '')).strip()[-600:]}")
            code, on_disk, _ = ssh_capture(client, f"find {shlex.quote(f'{root}/{STAGING_DIR}')} -type f "
                                                   f"-name '*{T.SUFFIX}' | wc -l")
            expected = int(answer["files"]) - len(answer.get("kept_as_is") or [])
            if code != 0 or int(on_disk.strip() or -1) != expected:
                raise SealWorkerRefused(f"the tree holds {on_disk.strip()} sealed files, seal-tree said {expected}")
            say(f"  {answer['files']} files sealed and opened again ({answer['size_bytes']} bytes); "
                f"kept as they are: {', '.join(answer.get('kept_as_is') or []) or 'none'}; "
                f"listing {answer['listing_sha256'][:16]}...")
        except BaseException as exc:
            say(f"\nSTOPPED at step 3: {exc}")
            say("Nothing clear has moved. Starting the container again as it was ...")
            ssh_run(client, f"cd {shlex.quote(root)} && docker compose up -d", check=False)
            unlock_worker(client, container=container, secret_key=secret_key, force=True, say=say)
            failed = f"{root}/{ARCHIVE_DIR}/failed_seal_{file_stamp()}"
            ssh_run(client, f"mkdir -p {shlex.quote(f'{root}/{ARCHIVE_DIR}')} && "
                            f"mv {shlex.quote(f'{root}/{STAGING_DIR}')} {shlex.quote(failed)}", sudo=True, check=False)
            say(f"The worker runs clear, as before. What this run began is in {failed} (not used; delete it). The "
                "tree's identity it made stays in the worker's store and is used again by the next run.")
            raise

        step = "4. move the clear tree aside"
        try:
            archive = f"{root}/{ARCHIVE_DIR}/clear_{file_stamp()}"
            say(step)
            places = " ".join(shlex.quote(name) for name in CLEAR_PLACES)
            ssh_run(client, f"cd {shlex.quote(root)} && mkdir -p {shlex.quote(archive)} && "
                            f"chmod 700 {shlex.quote(f'{root}/{ARCHIVE_DIR}')} && "
                            f"cp -p docker-compose.yml {shlex.quote(archive)}/docker-compose.yml.before && "
                            f"mv {STAGING_DIR} {T.TREE_DIR} && "
                            f"for x in {places}; do if [ -e \"$x\" ]; then mkdir -p {shlex.quote(archive)}/\"$(dirname \"$x\")\" "
                            f"&& mv \"$x\" {shlex.quote(archive)}/\"$x\" || exit 1; fi; done; "
                            f"chown -R {shlex.quote(f'{user}:{user}')} {T.TREE_DIR}", sudo=True)
            step = "5. switch the compose file, start, unlock"
            say(step)
            client.put_bytes(sealed_text.encode("utf-8"), compose_path)
            ssh_run(client, f"cd {shlex.quote(root)} && docker compose up -d")
            if unlock_worker(client, container=container, secret_key=secret_key, force=True, say=say) != 0:
                raise SealWorkerRefused("the sealed container runs but its daemon is still locked")
            inner = (f"test -L {shlex.quote(f'{tool_root}/config.json')} && "
                     f"df --output=fstype {shlex.quote(f'{tool_root}/data')} | tail -1")
            code, out, err = ssh_capture(client, f"docker exec {shlex.quote(container)} sh -c {shlex.quote(inner)}")
            if code != 0 or out.strip() != "tmpfs":
                raise SealWorkerRefused(f"read back: config.json is not the link into memory, or data/ is not a "
                                        f"tmpfs ({(out + err).strip()[:200]})")
            say("  config.json is the link into memory; data/ is a tmpfs")
        except BaseException as exc:
            say(f"\nSTOPPED at {step}: {exc}")
            say(f"State: the tree is sealed and complete; the clear tree is in {archive} if step 4 ran. Nothing was "
                "retried - read the worker (worker-status) before running anything else.")
            raise
    finally:
        client.close()

    say(f"\nThe worker is sealed. Its clear tree is still on the disk, in {archive}: read it if you want, then "
        "delete it - the tool deletes none of it:")
    say(f"  sudo rm -rf {shlex.quote(archive)}")
    say("A swap device on an unencrypted disk can still carry memory there (docs/03): that is the host's.")
    return 0
