"""A command's standing form: what its two ends agree on (2.7.0.34).

A ``common.cli`` command that has a standing form (``metric-batch - --standing``) stays and answers
one request a line, instead of one request a process. Two modules speak it and neither may import
the other: its owner, ``transport.standing``, which starts the process and sends the requests, and
the process itself, ``common/cli_standing.py``, which answers them (``common`` never imports the
client of its own CLI, and ``transport`` never imports ``common``). What both must spell the same
way is here, as values and pure functions:

* the word on the command line that asks for the form;
* a request as one line - the JSON a one-shot is sent, and the newline that ends it;
* the line a standing process writes about itself: first when it is ready, then after every answer.

The answer itself is not here: it is the response the one-shot prints, on one line
(``lib.response.one_line``), read as a one-shot's stdout is (``lib.common_cli.read_answer``).
"""

from __future__ import annotations

import json
from typing import Any

#: After the ``-`` that says "the request is on stdin": ``<command> - --standing``.
FLAG = "--standing"

#: The one key of a state line - what tells it from a response, which never has it.
STATE_KEY = "standing"


def request_line(request: dict[str, Any]) -> bytes:
    """One request as the one line a standing process reads: the JSON a one-shot is sent, and a newline.

    ``json.dumps`` writes a line break inside a string as ``\\n``, so the payload holds none of its
    own and the newline that ends it is the only one - the frame needs no length. Encoded strictly,
    as a one-shot's request is: a character that cannot travel is the caller's bug.
    """
    return json.dumps(request, ensure_ascii=False, default=str).encode("utf-8") + b"\n"


def state_line(*, pid: int, served: int, retire: str = "", detail: str = "") -> str:
    """What a standing process says about itself, as one line (without its newline).

    ``served`` is how many requests it has answered; ``retire`` why it must be given no other (empty
    while it may), ``detail`` what that reason is about - a name, never a value.
    """
    return json.dumps({STATE_KEY: {"pid": int(pid), "served": int(served), "retire": retire, "detail": detail}})


def read_state(line: str) -> dict[str, Any] | None:
    """The state a line carries, or ``None`` when the line is not a state line.

    ``None`` leaves the reader knowing nothing about the process, and a process nothing is known
    about is not handed a request.
    """
    try:
        said = json.loads(line)
    except ValueError:
        return None
    state = said.get(STATE_KEY) if isinstance(said, dict) else None
    return state if isinstance(state, dict) else None
