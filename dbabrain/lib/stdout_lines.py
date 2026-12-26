"""What a command prints is read while it runs: each line leaves when it is written.

Python keeps the output of a process in a buffer of 8 KB when it goes to a file or a pipe, and writes line by line
only to a terminal. A deploy whose output went to a file had moved the schedule to the new node, and that node had
worked for two minutes, before the file held a word of it (2026-12-24). And a run that is stopped - a timeout, a
``kill`` - never empties that buffer: the log of the one run a person has to understand is the one that is empty.

The image sets ``PYTHONUNBUFFERED``; a node installed from the wheel, and a person who sends a command's output to a
file, have nobody who does. So each app's ``main`` asks for it itself, first.

Not for ``mcp``, whose stdout is the protocol's stream, and not for ``common.cli``, which prints one answer there and
says where it is on stderr - which Python writes line by line wherever it goes.
"""

from __future__ import annotations

import sys
from typing import Any


def line_by_line(stream: Any = None) -> None:
    """Write *stream* (``sys.stdout`` as it is now) out at the end of each line, wherever it goes.

    A stream that cannot be told - one a caller put in its place - is left as it is."""
    target = sys.stdout if stream is None else stream
    reconfigure = getattr(target, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(line_buffering=True)
