"""A container's state as Docker itself answers it, in one declared JSON object (2.2, 1.615).

A PostgreSQL restore watches the container while the server recovers: one that exits, or that its restart
policy brings back to fail again, ends the wait at once. That was read from ``{{.State.Status}}
{{.RestartCount}}`` split on a space, so an inspect that answered nothing gave a count of ``""``, and the next
answer's real count differed from it: a restart that never happened, and a restore stopped for it.

Docker builds the object (``{{json ...}}`` quotes each value as JSON); it is read only when it matches
``output_container_state`` in shared_config_objects.json, and an answer that does not is no state - never a
count of nothing.
"""
from __future__ import annotations

from typing import Any

from dbabrain.lib import shared_objects

OBJECT = "output_container_state"

#: ``docker inspect -f`` with this format answers the object on one line.
FORMAT = '{"status":{{json .State.Status}},"restart_count":{{json .RestartCount}}}'



def read(output: str) -> dict[str, Any] | None:
    """The object from ``docker inspect -f FORMAT``'s output, or ``None`` when it gave none that matches."""
    answers = shared_objects.declared_lines(OBJECT, output, where="docker inspect's answer",
                                            reference=shared_objects.loaded_once())
    return answers[-1] if answers else None
