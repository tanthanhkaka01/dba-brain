"""Where a node keeps its lab databases, when its configuration says so.

A lab database lives in two folders on its host: one holds each instance's compose file and
volumes, the other is the backup folder bind-mounted into the container at the same path. Until
0.29.0 both were constants (``/opt/<the earlier name>/containers`` and ``.../backup``), on the
reasoning that they are the tool's own layout and not an operator's choice.

They are a node's facts all the same. Nothing reads the ``compose_path`` a lab's record carries:
``move-db-docker`` and ``create-db-docker --force`` find an existing lab by putting the folder and
the lab's name together, so the folder is where that node's labs are - not something the code can
know. Since 0.29.0 the node states both in ``sre_config.json`` (``sre.docker_db``) and the code
holds neither (*a field, so the code hard-codes nothing and falls back to nothing*).
``upgrade-config`` writes the two earlier constants into a node that states none
(``lib.earlier_defaults``), and the shipped ``sre_config.json`` states them for a new one.

This module is the one reader of that statement. It is for the apps: a ``common.cli`` command
reads no configuration (rules R09), so the app resolves the folder - a flag, else the node's own -
and puts it in the request; a request that states none is refused by name.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator, NamedTuple

from dbabrain.lib.json_io import load_json_file

#: The file, and the block of it, a node states its lab folders in.
FILE_NAME = "sre_config.json"
BLOCK = "docker_db"


class LabFolders(NamedTuple):
    """What the node states; an empty string where it states nothing."""

    containers_dir: str = ""
    backup_mount: str = ""


def read(document: Any) -> LabFolders:
    """The lab folders a parsed ``sre_config.json`` states: ``sre.docker_db``."""
    settings = document.get("sre") if isinstance(document, dict) else None
    block = settings.get(BLOCK) if isinstance(settings, dict) else None
    if not isinstance(block, dict):
        return LabFolders()
    return LabFolders(containers_dir=str(block.get("containers_dir") or "").strip(),
                      backup_mount=str(block.get("backup_mount") or "").strip())


def stated_by_a_backup_or_restore(folder: str, data_dir: str | Path) -> str:
    """The first folder of ``restore_config.json`` that is ``folder`` or lies in it; ``""`` for none.

    A lab asked for in a chat sees its own backup folder, and whoever asks names the lab. Named as the folder a
    restore stages in - empty until the next restore runs - it would be handed that backup, decrypted."""
    path = Path(data_dir) / "restore_config.json"
    if not path.is_file():
        return ""
    own = folder.rstrip("/")

    def texts(node: Any) -> Iterator[str]:
        if isinstance(node, dict):
            node = list(node.values())
        if isinstance(node, list):
            for item in node:
                yield from texts(item)
        elif isinstance(node, str) and node.startswith("/"):
            yield node.strip()

    return next((text for text in texts(load_json_file(path))
                 if text.rstrip("/") == own or text.startswith(own + "/")), "")


def load(data_dir: str | Path) -> LabFolders:
    """The lab folders the node under ``data_dir`` states. A node without the file states none;
    a file that cannot be read raises, because falling back to the default there would send the
    next move to a folder the node's labs are not in."""
    path = Path(data_dir) / FILE_NAME
    if not path.is_file():
        return LabFolders()
    return read(load_json_file(path))
