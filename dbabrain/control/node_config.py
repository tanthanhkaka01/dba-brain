"""The node that is replaced takes the configuration of the node that schedules (2.7.0.20).

Two nodes on one host each keep a ``config.json``, ``data/`` and ``assets/`` of their own, so that the new
version of one can upgrade its configuration while the old version of the other goes on reading its own.
But what a person changes on a running estate - an entry registered over MCP, a record edited on the
console, a login stored - is written by the node that schedules, into *its* copy. A rolling deploy ends
with the lease on the other node: without this, each of them silently put an older configuration in force,
and nobody was told (found while the estate's second node was being stood up, 2026-12-22).

So the node being switched takes the lease holder's configuration, between its stop and its start:

* it is **staged before the stop** (a copy that fails stops nothing), put in place after it, and then
  upgraded by the new image like any configuration;
* ``config``, ``data`` and ``assets`` become exactly the holder's - what was deleted there is gone here
  too; the node's own copy is moved into the way back, never deleted. On a sealed node the files under
  ``sealed/runtime/`` (evidence, instance bundles) are **added**: each is a record, and a node may hold one
  the other never had;
* two sealed trees are copied as they are, sealed: they must be **one identity** - the same manifest - or
  the node could not open what it was given. Two manifests are refused before anything stops.

Taken at a moment that is marked on the node (:data:`TAKEN_MARK`), so that a file the holder changed after
it is found before the lease moves (:func:`changed_since_script`), and the configuration is taken again.

Pure text: every function returns the shell lines, and ``control.deploy_code`` runs them.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass

from dbabrain.lib import sealed_tree as T

#: In the taking node's ``runtime/``: an empty file whose time is the moment the holder's files were read.
TAKEN_MARK = "runtime/holder_configuration_taken"

#: What becomes exactly the holder's, in a clear tool root and in a sealed tree. The first two every node has;
#: ``assets`` holds the operator's own SQL and scripts, and a node with none has no such folder in its tree
#: (the first rehearsal of it, 2026-12-22, was refused for that).
CLEAR_ITEMS = ("config.json", "data", "assets")
SEALED_ITEMS = (f"config.json{T.SUFFIX}", "data", "assets")


@dataclass(frozen=True)
class Taking:
    """One node's taking of another's configuration: *holder_root* is the other node's tool root on the
    host, *way_back* this node's own folder (relative to its root) that the replaced files are moved to."""

    holder_root: str
    way_back: str
    sealed: bool

    @property
    def _here(self) -> str:
        return T.TREE_DIR if self.sealed else "."

    @property
    def _there(self) -> str:
        root = self.holder_root.rstrip("/")
        return f"{root}/{T.TREE_DIR}" if self.sealed else root

    @property
    def _items(self) -> tuple[str, ...]:
        return SEALED_ITEMS if self.sealed else CLEAR_ITEMS

    def stage(self, *, before_compose: str) -> list[str]:
        """Beside the running container: the holder's files copied into the way back. Exit 5, the compose
        file put back and nothing stopped, when they cannot be."""
        staged = f"{self.way_back}/holder"
        there, manifest = self._there, T.MANIFEST_NAME

        def refused(why: str) -> list[str]:
            return [f"  cp -p {shlex.quote(before_compose)} docker-compose.yml",
                    "  echo " + shlex.quote(f"REFUSED: {why} - the compose file is put back and the running "
                                            "container was never stopped"),
                    "  exit 5", "fi"]

        if self.sealed:
            same = f"cmp -s {shlex.quote(f'{there}/{manifest}')} {shlex.quote(f'{self._here}/{manifest}')}"
            lines = [f"if ! {same}; then",
                     *refused(f"the sealed trees of this node and of {self.holder_root} are not one identity "
                              f"({T.TREE_DIR}/{manifest} differs, or one node keeps no sealed tree), so this node "
                              "could not open the configuration it takes from the node that schedules")]
        else:
            lines = [f"if [ -e {shlex.quote(f'{there}/{T.TREE_DIR}')} ]; then",
                     *refused(f"{self.holder_root} keeps its files sealed and this node keeps them clear: the "
                              "configuration of the node that schedules cannot be taken")]
        *needed, optional = (shlex.quote(f"{there}/{item}") for item in self._items)
        # The mark first: a file the holder writes while the copy runs is newer than it, and is found.
        lines += [f"if ! {{ mkdir -p {shlex.quote(staged)} {shlex.quote(f'{self.way_back}/own')} && "
                  f"touch {TAKEN_MARK} && cp -a {' '.join(needed)} {shlex.quote(staged)}/ && "
                  f"{{ [ ! -e {optional} ] || cp -a {optional} {shlex.quote(staged)}/; }}; }}; then",
                  *refused(f"the configuration of the node that schedules ({there}) could not be copied")]
        if self.sealed:
            records = shlex.quote(f"{there}/runtime")
            lines += [f"if [ -d {records} ] && ! cp -a {records} {shlex.quote(staged)}/; then",
                      *refused(f"the sealed records of the node that schedules ({there}/runtime) could not be copied")]
        return lines

    def put(self) -> list[str]:
        """After the stop, under ``set -e``: this node's files moved to the way back, the staged ones in."""
        staged, own, here = f"{self.way_back}/holder", f"{self.way_back}/own", self._here
        # Every file of this node goes to the way back first - what the holder does not have is not left behind.
        lines = [f"for item in {' '.join(self._items)}; do if [ -e {shlex.quote(origin)}/$item ]; then "
                 f"mv {shlex.quote(origin)}/$item {shlex.quote(goal)}/; fi; done"
                 for origin, goal in ((here, own), (staged, here))]
        if self.sealed:
            lines.append(f"if [ -d {shlex.quote(f'{staged}/runtime')} ]; then mkdir -p {here}/runtime; "
                         f"cp -a {shlex.quote(f'{staged}/runtime')}/. {here}/runtime/; fi")
        lines.append("echo " + shlex.quote(f"configuration: taken from the node that schedules ({self.holder_root})"))
        return lines


def changed_since_script(holder_root: str, taker_root: str) -> str:
    """The holder's configuration files written after *taker_root* took them, one path a line.

    Nothing is printed when the node never took any: there is no moment to compare with. A temporary file
    of a writer and Python's own cache are not configuration."""
    root, mark = holder_root.rstrip("/"), f"{taker_root.rstrip('/')}/{TAKEN_MARK}"
    clear = " ".join(CLEAR_ITEMS)
    sealed = " ".join(SEALED_ITEMS)
    return (f"[ -e {shlex.quote(mark)} ] || exit 0; cd {shlex.quote(root)} || exit 1; items={shlex.quote(clear)}; "
            f"if [ -d {T.TREE_DIR} ]; then cd {T.TREE_DIR} || exit 1; items={shlex.quote(sealed)}; fi; "
            f"[ -e assets ] || items=${{items% assets}}; find $items -type f -newer {shlex.quote(mark)} ! -name '.*' ! -name '*.tmp' ! -name '*.lock' "
            "! -path '*/__pycache__/*'")


__all__ = ["CLEAR_ITEMS", "SEALED_ITEMS", "TAKEN_MARK", "Taking", "changed_since_script"]
