"""The node's own reader is asked about a configuration file before the file is given to it.

A reader refuses a whole file for one field it does not know (``lib.config_check``, the strict models), so a file of
a new version on a node of the old one stops whatever reads it: a report file with a new retention field stops every
page build, a metric file with a new flag every metric. The master's own check (``cli._gate_config_records``) cannot
see it - it judges by the master's models, and the file is right by those.

So the push asks **the node's code**, in the node's container, about the exact bytes that would land there:

- the question is the reader's own function, ``lib.config_check.refused``, run by the ``dbabrain`` installed in the
  container. No command of the product judges a file handed to it (``check-objects`` walks a folder on disk, against
  the node's copy of the reference and not its models), and a new command would exist only on the versions that need
  no asking. The function is there since 2.2;
- the bytes travel on stdin and are judged in memory. Nothing is written in the container or on its host, and no
  value is on a command line: the program's text is, and it holds none;
- it needs no passphrase and no ``data/`` folder - the models are the package's - so a locked node, its files still
  sealed, is asked like any other. A container that is not running cannot be.

What the node answers is judged as the master judges its own files: a file it cannot read, or an **active** record it
would leave out, stops the push; an inactive one is said.
"""

from __future__ import annotations

import base64
import json
import shlex
from dataclasses import dataclass, field
from typing import Any, Mapping

from dbabrain.lib import errors
from dbabrain.lib.remote_host import RemoteError

#: Run by the node's own Python: one line in - ``{file name: its bytes, base64}`` - and one line out. ``Handed`` is a
#: path of the file's name that opens to the bytes handed in; its folder exists nowhere, so a reader that opened the
#: name itself finds no file, never the one the node holds now.
PROGRAM = '''\
import base64, io, json, sys
from pathlib import PurePosixPath
import dbabrain
from dbabrain.lib import config_check
handed = {name: base64.b64decode(text) for name, text in json.loads(sys.stdin.buffer.readline()).items()}
class Handed(PurePosixPath):
    def open(self, *args, **kwargs):
        return io.StringIO(handed[self.name].decode("utf-8-sig"))
files = {}
for name in handed:
    path = Handed("handed-to-the-reader", name)
    try:
        files[name] = {"held": config_check.is_config_file(path), **config_check.refused(path)}
    except Exception as exc:
        files[name] = {"held": True, "ok": False, "left_out": [], "whole": [f"{type(exc).__name__}: {exc}"]}
print(json.dumps({"version": dbabrain.__version__, "files": files}))
'''


class NodeNotAsked(errors.DbaBrainError):
    """The node's reader gave no answer: the container is down or is not there, the host did not answer."""

    kind = errors.KIND_FAILED


@dataclass(frozen=True)
class NodeAnswer:
    """What the node's reader said of each file: the lines to print, and whether any of them stops the push."""

    node: str
    version: str
    refused: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    read: tuple[str, ...] = ()
    not_held: tuple[str, ...] = field(default=())

    @property
    def ok(self) -> bool:
        return not self.refused


def script(container: str) -> str:
    """The shell that runs :data:`PROGRAM` in *container*, its stdin the question. ``-B``: no bytecode is written."""
    return ("# dbabrain: may this node read a configuration file\n"
            f"docker exec -i {shlex.quote(container)} python -B -c {shlex.quote(PROGRAM)}\n")


def question(documents: Mapping[str, bytes]) -> str:
    """What the program reads: one line, so the end of the question needs no end of the session's stdin."""
    return json.dumps({name: base64.b64encode(content).decode("ascii")
                       for name, content in documents.items()}) + "\n"


def ask(client: Any, *, container: str, node: str, documents: Mapping[str, bytes]) -> NodeAnswer:
    """The answer of the reader in *container* on each of *documents* (``{file name: the bytes that would land}``)."""
    try:
        result = client.run_script(script(container), stdin=question(documents))
    except RemoteError as exc:
        raise NodeNotAsked(str(exc)) from exc
    if not result.ok:
        raise NodeNotAsked(_why(result.stderr or result.stdout) or f"exit {result.exit_code} and no word")
    try:
        answer = json.loads(result.stdout.strip().splitlines()[-1])
        version, files = str(answer["version"]), dict(answer["files"])
        missing = sorted(set(documents) - set(files))
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise NodeNotAsked(f"its answer could not be read: {_why(result.stdout) or 'nothing was printed'}") from exc
    if missing:
        raise NodeNotAsked(f"its answer names no word on {', '.join(missing)}")
    return _judged(node, version, files)


def _why(text: str) -> str:
    """The last line said - Docker's own sentence, or the end of a Python traceback - with nothing of the question."""
    lines = [line.strip() for line in str(text).splitlines() if line.strip()]
    return lines[-1][:400] if lines else ""


def _judged(node: str, version: str, files: dict[str, dict[str, Any]]) -> NodeAnswer:
    refused, notes, read, not_held = [], [], [], []
    for name, said in files.items():
        whole = [f"{name} cannot be read: {why}" for why in said.get("whole") or []]
        left: dict[bool, list[str]] = {True: [], False: []}
        for item in said.get("left_out") or []:
            fields = "; ".join(f"{finding['field']}: {finding['detail']}" for finding in item["findings"])
            left[bool(item["active"])].append(
                f"{name}: {item['record']}{' (' + item['name'] + ')' if item.get('name') else ''} "
                f"({'ACTIVE' if item['active'] else 'inactive'}) would be left out - it breaks {item['object']}: {fields}")
        refused += whole + left[True]
        notes += left[False]
        if not whole and not left[True]:
            (read if said.get("held") else not_held).append(name)
    return NodeAnswer(node=node, version=version, refused=tuple(refused), notes=tuple(notes),
                      read=tuple(read), not_held=tuple(not_held))


__all__ = ["NodeAnswer", "NodeNotAsked", "PROGRAM", "ask", "question", "script"]
