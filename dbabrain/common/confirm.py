"""The one place dbabrain asks a human before doing something it cannot undo.

Every dangerous operation — restart a host, stop a database service, patch an instance, and
whatever is added next — goes through :func:`require_confirmation`. Not a copy per command: the
whole point of a safety control is that it behaves identically everywhere, so an operator learns
it once and cannot be surprised by the one command that spells it differently.

**Two locks, and they are not the same lock.**

* ``"confirm": true`` in the request is *intent*: whoever composed this payload meant to change
  the machine. A payload is a file, a Telegram action, a shell history entry — it can be reused,
  copied, or replayed against a target it was never written for.
* Typing ``yes`` at the prompt is *presence*: a human is looking at **this** target, right now,
  reading what is about to happen to it.

Intent without presence is how the right command reaches the wrong host. So at a terminal both
are required, and the prompt names the target and the consequence rather than asking a bare
"are you sure?" — a question with no content trains people to answer it without reading.

**Automation is a declaration, not a default.** With no terminal to ask on, the operation is
refused unless the request says ``"assume_yes": true``. A scheduled job that forgot to say "no
human will be asked here" fails loudly instead of quietly restarting a production host at 03:00.
A request piped in on stdin is *not* the unattended case: the question is asked on the
controlling terminal, which the pipe did not take away (see :func:`open_terminal`).

**And the asking is bounded.** On Windows no test this module can make tells a human from a
scheduler — a detached process opens ``CON`` and reports an interactive stdin — so a prompt with
no deadline is how a backgrounded ``--force`` run waited for ever on an answer nobody could give,
having written nothing. Silence past :data:`ANSWER_DEADLINE_SECONDS` is a refusal.

Whatever authorized the run is recorded on the gate and in ``report.facts["authorization"]``, so
the evidence file answers *who allowed this* — a typed confirmation and an unattended one are
different facts and must not read the same afterwards.
"""

from __future__ import annotations

from dbabrain.lib.json_io import load_json_file
import json
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence, TextIO

from dbabrain.common.evidence import FAIL, OK, GateReport
from dbabrain.lib import confirmation_ladder
from dbabrain.lib.timezone import format_display

__all__ = [
    "ANSWER_DEADLINE_SECONDS",
    "CONFIRM_FORMS",
    "CONFIRM_WORD",
    "ask_request",
    "authorize_operation",
    "authorize_request",
    "banner",
    "is_interactive",
    "load_operation",
    "rules_for",
    "open_terminal",
    "open_terminal_write",
    "read_answer",
    "require_confirmation",
]

# The whole word, nothing shorter. "y" is what a hand types while reading something else.
CONFIRM_WORD = "yes"

#: What ``confirm`` takes, said the way the reference states it (``true | "yes"``) and the MCP schema offers it
#: (``"yes"``, the only form that passes with no terminal to ask on) - one sentence for every refusal that names it.
#: Until 2026-12-17 run-cmd's refusal asked for ``"confirm": true`` while its MCP parameter takes only ``"yes"``.
CONFIRM_FORMS = (f'"confirm": "{CONFIRM_WORD}" (a person\'s answer, carried in the request), or "confirm": true '
                 f'with {CONFIRM_WORD} typed at a terminal ("assume_yes": true when unattended)')

#: How long a prompt waits for a typed answer before silence is read as "no".
#:
#: Generous, because a person is meant to read the banner first, and finite, because on
#: Windows nothing this module can ask distinguishes a human from a scheduler - see
#: :func:`read_answer`. An unattended run belongs on `"assume_yes": true` or an answer
#: carried in the request; this is the floor under everything that is neither.
ANSWER_DEADLINE_SECONDS = 120

_RULE = "=" * 72

#: The ladder this package ships - what an operation costs when its request states no ``rules``.
#: Never this node's ``data/emergency_operations.json``: ``common.cli`` reads no configuration
#: (rules R09), so the app that calls it reads the node's ladder and sends the operation's rules
#: (``dbabrain.lib.data_sources.request_fill.operation_rules``). Without it an install that had not
#: been given a ladder priced every operation at the strictest level while every command collects
#: one answer, so each one was refused for a reason that read like a defect in the command. The
#: strictest default still applies to an operation the ladder does not list.
PACKAGED_OPERATIONS_PATH = Path(__file__).parent / "catalogue" / "emergency_operations.json"


def load_operation(
    operation: str, *, path: str | Path = PACKAGED_OPERATIONS_PATH
) -> dict[str, Any]:
    """How hard ``operation`` is to authorize: ``{"level", "confirmations", "challenge", "effects"}``.

    An operation the ladder does not list gets the **strictest** answer, not the weakest: two
    confirmations and a typed target. A command added to the CLI but forgotten in the ladder must
    become harder to run, never easier — the failure mode of the opposite default is a destructive
    command that quietly needs no confirmation at all.

    A ``path`` that is named and missing is refused (owner decision G3.6): it fell back to
    :data:`PACKAGED_OPERATIONS_PATH`, so a caller that named its own ladder was priced by another
    one without a word. One that exists and will not parse is the strictest answer, because there IS
    a ladder and it is broken - pricing from another table would be pricing from one nobody is
    looking at. The reading itself is :func:`dbabrain.lib.confirmation_ladder.operation_rules`, shared
    with the app side, where an install not yet initialised is priced by the shipped ladder.
    """
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(
            f"confirmation ladder {source} does not exist; name one that does, or none for the "
            "ladder the package ships.")
    try:
        document = load_json_file(source)
    except (OSError, ValueError):
        return dict(confirmation_ladder.STRICTEST)
    return confirmation_ladder.operation_rules(document, operation)


def rules_for(request: dict[str, Any], operation: str) -> dict[str, Any]:
    """The rules ``request`` states for its operation, else the shipped ladder's.

    The caller reads its node's own ladder and sends the operation's entry as ``"rules"``; a request
    run by hand with none is priced by the product's ladder, never by a file this process would have
    to find. A ``rules`` block that is there and malformed raises rather than falling back.
    """
    stated = confirmation_ladder.rules_from_request(
        request.get("rules") if isinstance(request, dict) else None)
    shipped = load_operation(operation)
    if stated is None:
        return shipped
    # A request may make an operation harder to confirm, never easier: `rules` arrives with the
    # request, and any caller - a script, an agent, a compromised app command - could otherwise
    # send `"confirmations": 0` and skip the ladder (review 0.25.0, F11.4).
    return {
        "level": max(int(stated["level"]), int(shipped["level"])),
        "confirmations": max(int(stated["confirmations"]), int(shipped["confirmations"])),
        "challenge": str(shipped.get("challenge") or "") or str(stated.get("challenge") or ""),
        "effects": list(dict.fromkeys([*shipped.get("effects", []), *stated.get("effects", [])])),
    }


def open_terminal() -> TextIO | None:
    """The controlling terminal, opened for reading — or ``None`` when there is none.

    Needed because ``stdin`` is not always free to ask on: the request itself may have arrived
    through it (``... host-restart - < request.json``). Reading the answer from an exhausted pipe
    returns EOF instantly, which would abort a perfectly legitimate operation and teach operators
    that the prompt is broken. The terminal is a separate device from the pipe, so it is still
    there. ``/dev/tty`` on POSIX, ``CON`` on Windows.

    **On POSIX this is a reliable test and on Windows it is not.** ``/dev/tty`` fails with no
    controlling terminal, which is the answer a container or a scheduler should get; ``CON``
    *opens* in a fully detached Windows process with no console at all (measured 2026-09-16, along
    with ``sys.stdin.isatty()`` answering true for a null stdin). So a caller cannot treat this as
    proof that somebody is there — only :data:`ANSWER_DEADLINE_SECONDS` in :func:`read_answer`
    can settle it, by waiting a bounded time for an answer that never comes.
    """
    for device in ("/dev/tty", "CON"):
        try:
            return open(device, "r", encoding="utf-8", errors="replace")
        except OSError:
            continue
    return None


def open_terminal_write() -> TextIO | None:
    """The controlling terminal, opened for **writing** — or ``None`` when there is none.

    The mirror of :func:`open_terminal`, and it exists for the caller that reaches a gate through
    ``dbabrain.transport.common_cli``: that transport captures the subprocess's stdout *and* stderr, so a
    question printed to stderr goes into a buffer nobody reads until after the answer was due —
    which is indistinguishable from a hang. The terminal is not the pipe, so the question still
    has somewhere to go.
    """
    for device in ("/dev/tty", "CON"):
        try:
            return open(device, "w", encoding="utf-8", errors="replace")
        except OSError:
            continue
    return None


def stdin_is_a_console() -> bool:
    """True only when stdin is a console a person types into - never the null device.

    ``sys.stdin.isatty()`` answers true on Windows for a stdin on ``NUL`` (measured 2026-09-16, see
    :func:`read_answer`), so a caller that must refuse when nobody is there cannot ask it alone. ORD 535
    P03 (2026-12-15): ``key-request`` run by an agent with a null stdin never met its refusal - it printed
    the link to stderr and waited ten minutes for an approval nobody had been shown. On Windows the
    console is the handle ``GetConsoleMode`` answers for; the null device is a character device it
    refuses.
    """
    try:
        if sys.stdin is None or not sys.stdin.isatty():
            return False
        if sys.platform != "win32":
            return True
        import ctypes
        import msvcrt

        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
        mode = ctypes.c_uint32()
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (AttributeError, ValueError, OSError):  # closed, replaced, or no file descriptor
        return False


def is_interactive() -> bool:
    """True when there is a human who can be asked — on stdin, or on the terminal behind it.

    A module-level function (rather than an inline ``sys.stdin.isatty()``) so the answer has one
    definition — and so a test can state which world it is in.
    """
    try:
        if sys.stdin is not None and sys.stdin.isatty():
            return True
    except (AttributeError, ValueError):  # closed or replaced stdin
        pass
    terminal = open_terminal()
    if terminal is None:
        return False
    terminal.close()
    return True


def banner(*, operation: str, target: str, effects: Sequence[str], reason: str = "") -> str:
    """The text shown before the prompt: what will happen, to what, and why.

    Everything an operator needs to catch a wrong target is on screen at the moment of the
    decision. A confirmation that does not name the host is a confirmation of nothing.
    """
    lines = [_RULE, "  DANGEROUS OPERATION — this changes a live system", _RULE,
             f"  Operation : {operation}", f"  Target    : {target}"]
    for index, effect in enumerate([str(item) for item in effects if str(item).strip()]):
        lines.append(f"  {'Effect    : ' if index == 0 else '            '}{effect}")
    if reason:
        lines.append(f"  Reason    : {reason}")
    lines.append(_RULE)
    return "\n".join(lines)


def read_answer(prompt: str, *, stream: TextIO | None = None,
                deadline_seconds: float | None = None) -> str:
    """Ask on the terminal and read one line, giving up after ``deadline_seconds``.

    The prompt is written to ``stream`` (stderr by default) rather than through ``input``'s own
    prompt argument, because stdout carries the JSON result — a question printed there would end
    up inside whatever is parsing it.

    **The deadline is the point.** This read had none, on the reasoning that a human reading a
    banner is not fast. On Windows neither test above can tell a human from a scheduler: measured
    2026-09-16, a fully detached process with its stdin on the null device reports
    ``sys.stdin.isatty()`` **true** and opens ``CON`` successfully. A forced SQL task run started
    in the background therefore asked a question into a void and waited on it for ever — selecting
    the task, writing no ``sql_runs`` row, and being discovered later as "the task never ran".
    A person who is there answers in a couple of minutes; silence past that is an answer too.
    """
    target = stream or sys.stderr
    try:
        print(prompt, end="", file=target, flush=True)
    except (OSError, ValueError):
        return ""
    # Read at call time, not captured as a default: a default argument freezes the module
    # constant at import, which would make the deadline unchangeable by anything - including the
    # test that proves it is there.
    if deadline_seconds is None:
        deadline_seconds = ANSWER_DEADLINE_SECONDS
    return _read_line_before(deadline_seconds)


def _read_line_before(deadline_seconds: float) -> str:
    """One line from stdin or the terminal, or ``""`` if none arrives in time.

    The read runs on a daemon thread because there is no portable way to interrupt a blocking
    ``readline`` on a Windows console handle. Left behind on a timeout, that thread holds nothing
    the process needs and does not keep it alive.
    """
    answer: list[str] = []

    def read_it() -> None:
        try:
            if sys.stdin is not None and sys.stdin.isatty():
                answer.append(sys.stdin.readline())
                return
            terminal = open_terminal()
            if terminal is None:
                return
            with terminal:
                answer.append(terminal.readline())
        except (EOFError, KeyboardInterrupt, OSError, ValueError):
            # Ctrl-C, a closed stdin, or no readable terminal at a confirmation prompt all mean
            # no — never "carry on".
            return

    if deadline_seconds is None or float(deadline_seconds) <= 0:
        read_it()
        return answer[0] if answer else ""

    reader = threading.Thread(target=read_it, name="dbabrain-confirm-answer", daemon=True)
    reader.start()
    reader.join(float(deadline_seconds))
    return answer[0] if answer else ""


def require_confirmation(
    report: GateReport,
    request: dict[str, Any],
    *,
    operation: str,
    target: str,
    effects: Sequence[str] = (),
    gate_name: str = "confirm",
    stream: TextIO | None = None,
    interactive: bool | None = None,
    input_fn: Callable[[str], str] | None = None,
    confirmations: int = 1,
    challenge: str = "",
) -> bool:
    """Authorize one dangerous operation. Returns True only if it may proceed.

    Records exactly one gate (``gate_name``) either way, so a refusal is as visible in the
    evidence as an approval. Callers check ``dry_run`` **before** calling this: rehearsing an
    operation is not performing one, and asking for confirmation of something that will not
    happen teaches people to type ``yes`` without reading.

    ``confirmations`` is how many answers the operation costs, and ``challenge`` is what the
    second one must be — the target's own id, for the operations that take a machine down. Two
    identical ``yes`` answers in a row are one answer typed twice: the hand learns the rhythm and
    stops reading. Having to copy the target's id out of the prompt cannot be done without
    looking at it, and it makes a payload written for one host fail against another.

    **Answers may arrive in the request instead of at a terminal** — ``"confirm": "yes"`` and
    ``"confirm_target": "<id>"``. That is not a bypass: it is how a human answers when the
    terminal is not the channel. The Telegram command processor asks its prompts one at a time and
    puts the replies here, so the same gate, the same words and the same target check apply to a
    phone at 3 a.m. and to a shell. ``"confirm": true`` stays *intent only* — a bare boolean has
    answered nothing, so a terminal run still asks.
    """
    reason = str(request.get("reason") or "").strip()
    decided_at = format_display()
    channel = str((request.get("authorized_by") or {}).get("channel") or "").strip() \
        if isinstance(request.get("authorized_by"), dict) else ""

    if not bool(request.get("confirm")):
        report.add(
            gate_name,
            FAIL,
            f"this operation changes a live system; the request must carry {CONFIRM_FORMS} - or "
            '"dry_run": true to rehearse it. Nothing was executed.',
        )
        report.note("authorization", {"authorized": False, "by": "none",
                                      "reason": "confirm not set", "at": decided_at})
        return False

    if interactive is None:
        interactive = is_interactive()

    if bool(request.get("assume_yes")):
        # An explicit, greppable waiver. Honoured at a terminal too: a scripted run must behave
        # the same whether or not someone happens to be logged in.
        report.add(
            gate_name,
            OK,
            'authorized by "assume_yes": true in the request — no human was prompted',
        )
        report.note("authorization", {"authorized": True, "by": "assume_yes",
                                      "interactive": interactive, "at": decided_at})
        return True

    # What this operation costs, in order. Each step is answered from the request when the answer
    # is already there, and asked on the terminal when it is not.
    steps: list[dict[str, str]] = [{
        "field": "confirm",
        "expected": CONFIRM_WORD,
        "prompt": f'  Type "{CONFIRM_WORD}" to proceed (anything else aborts): ',
    }]
    if confirmations >= 2:
        wanted = str(challenge or target).strip()
        steps.append({
            "field": "confirm_target",
            "expected": wanted,
            "prompt": f"  Still sure? Type the target id exactly to proceed: {wanted}\n  > ",
        })

    banner_shown = False
    answered_by: list[str] = []
    for index, step in enumerate(steps, start=1):
        raw = request.get(step["field"])
        # A bare boolean is intent, not an answer; only text can have been typed by somebody.
        supplied = str(raw).strip() if isinstance(raw, str) else ""

        if not supplied:
            if not interactive:
                report.add(
                    gate_name,
                    FAIL,
                    f"there is no terminal to ask on and the request does not carry answer "
                    f"{index} of {len(steps)} ({step['field']!r}). Run it from a terminal, or "
                    f"send {step['field']!r} in the request if a human answered it elsewhere, or "
                    'add "assume_yes": true if this is genuinely unattended automation. '
                    "Nothing was executed.",
                )
                report.note("authorization", {"authorized": False, "by": "none",
                                              "reason": f"missing {step['field']}",
                                              "at": decided_at})
                return False
            if not banner_shown:
                print(banner(operation=operation, target=target, effects=effects, reason=reason),
                      file=stream or sys.stderr, flush=True)
                banner_shown = True
            ask = input_fn or (lambda prompt: read_answer(prompt, stream=stream))
            supplied = str(ask(step["prompt"]) or "").strip()
            source = "prompt"
        else:
            source = "request"

        if source == "prompt" and not supplied:
            # Nobody answered - which on Windows is the only way to find out that nobody was
            # there. Said in its own words, because "expected 'yes', got ''" reads like a typo
            # and sends the operator back to the keyboard rather than to `--assume-yes`.
            report.add(
                gate_name,
                FAIL,
                f"no answer at confirmation {index} of {len(steps)} - nothing is reading this "
                f"prompt (waited {ANSWER_DEADLINE_SECONDS:g}s). Run it from a "
                f"terminal, or send {step['field']!r} in the request if a human answered it "
                'elsewhere, or add "assume_yes": true if this is genuinely unattended '
                "automation. Nothing was executed.",
            )
            report.note("authorization", {"authorized": False, "by": "none",
                                          "reason": f"no answer for {step['field']}",
                                          "at": decided_at})
            return False

        if supplied.casefold() != step["expected"].casefold():
            # The wrong target id is the interesting failure: it usually means a payload aimed at
            # another host, so the evidence says what was expected as well as what arrived.
            report.add(
                gate_name,
                FAIL,
                f"aborted at confirmation {index} of {len(steps)}: expected "
                f"{step['expected']!r} for {step['field']!r}, got {supplied or '<empty>'!r}. "
                "Nothing was executed.",
            )
            report.note("authorization", {"authorized": False, "by": source,
                                          "step": step["field"], "answer": supplied,
                                          "expected": step["expected"], "at": decided_at})
            return False
        answered_by.append(source)

    how = " and ".join(f"{step['field']} via {src}" for step, src in zip(steps, answered_by))
    report.add(
        gate_name,
        OK,
        f"confirmed at {decided_at} — {len(steps)} of {len(steps)} answers accepted ({how})"
        + (f", channel={channel}" if channel else ""),
    )
    report.note("authorization", {
        "authorized": True,
        "by": answered_by[-1],
        "confirmations": len(steps),
        "answered_by": answered_by,
        "channel": channel,
        "at": decided_at,
    })
    return True


def authorize_operation(
    report: GateReport,
    request: dict[str, Any],
    *,
    operation: str,
    target_id: str,
    target_label: str,
    extra_effects: Sequence[str] = (),
    stream: TextIO | None = None,
) -> bool:
    """One gate for a named operation, with the cost read from ``emergency_operations.json``.

    Lives here rather than beside any one caller because it is the pairing that makes the two
    config files agree: ``load_operation`` decides *how hard* to confirm, ``require_confirmation``
    performs it, and the typed challenge is the target's own id.

    The challenge is deliberately ``target_id`` and never the free-text label — the operator has
    to reproduce the thing the payload will actually act on, so a payload written for one host is
    rejected by another rather than waved through by muscle memory.
    """
    rules = rules_for(request, operation)
    return require_confirmation(
        report,
        request,
        operation=operation,
        target=target_label,
        effects=[*rules["effects"], *extra_effects],
        confirmations=int(rules["confirmations"]),
        challenge=target_id,
        stream=stream,
    )


def authorize_request(
    request: dict[str, Any], *,
    echo: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """``common.cli authorize`` — the gate on its own, for work ``common`` does not perform.

    Every other gate here belongs to the operation it guards: ``kill-spid`` confirms and then
    kills. A forced SQL task run is the first case where the *operation* lives in an app —
    ``sql_tasks`` runs it — and only the authorization belongs here. An app may not import
    ``common`` (ORD 13, ``tests/tree/test_app_common_imports.py``), and the alternative to a face of its
    own is a second yes/no prompt written app-side, which is exactly the thing this module exists
    to prevent: a safety control spelled differently per command is one an operator cannot learn
    once.

    The caller reaches this through ``dbabrain.transport.common_cli``, which captures both streams, so the
    prompt goes to the controlling terminal (:func:`open_terminal_write`) rather than to stderr.
    How hard an operation is to confirm is the request's ``rules`` - its caller read them from the
    node's ladder - else the ladder this package ships (:func:`rules_for`); nothing is read here.
    """
    operation = str(request.get("operation") or "").strip()
    if not operation:
        raise ValueError(
            'authorize needs "operation" — the name of the row in emergency_operations.json. '
            "An operation the ladder does not list is confirmed at the strictest level, not waved "
            "through, so a typo costs two answers rather than none.")
    target_id = str(request.get("target_id") or "").strip()
    label = str(request.get("target_label") or "").strip() or target_id or operation
    effects = [str(item) for item in (request.get("effects") or ()) if str(item).strip()]

    report = GateReport(operation, target=label, echo=echo)
    terminal = open_terminal_write()
    try:
        authorize_operation(
            report, request, operation=operation, target_id=target_id, target_label=label,
            extra_effects=effects, stream=terminal,
        )
    finally:
        if terminal is not None:
            terminal.close()
    return report.to_dict()


def ask_request(request: dict[str, Any], *,
                echo: Callable[[str], None] | None = None) -> dict[str, Any]:
    """``common.cli ask`` - one question on the controlling terminal, for a caller that asks it.

    The deploy's config-drift gate asks *adopt / keep / abort*: not a yes that authorizes an
    operation, so :func:`authorize_request` is the wrong door, but the same terminal, the same
    deadline and the same "silence is no answer". An app may not import this module (rules R03),
    and a prompt written app-side is a second copy of :func:`read_answer` - the one that forgot the
    deadline is how a backgrounded run waited for ever. So the question comes here.

    The caller reaches this through ``dbabrain.transport.common_cli``, which captures both streams, so
    the question goes to the controlling terminal (:func:`open_terminal_write`), like the gate's.

    ``answer`` in the request is a reply already collected - held to ``choices`` exactly as a typed
    one is, so an unattended caller and a person answer from the same list. An empty typed answer,
    or none before the deadline, is ``""``: never a choice made for the person. Nothing is read.
    """
    prompt = str(request.get("prompt") or "")
    if not prompt.strip():
        raise ValueError('ask needs "prompt" - the question to show.')
    choices = [str(item).strip().lower() for item in (request.get("choices") or ()) if str(item).strip()]
    tries = max(1, int(request.get("tries") or 1))
    raw_deadline = request.get("deadline_seconds")
    deadline = ANSWER_DEADLINE_SECONDS if raw_deadline in (None, "") else float(raw_deadline)

    def accepted(text: Any) -> str | None:
        answer = str(text or "").strip()
        if not choices:
            return answer
        return answer.lower() if answer.lower() in choices else None

    if "answer" in request:
        answer = accepted(request.get("answer"))
        if answer is None:
            raise ValueError(f"answer {request.get('answer')!r} is not one of {choices}.")
        return {"interactive": False, "answer": answer, "source": "request"}
    if not is_interactive():
        return {"interactive": False, "answer": "", "source": "none"}

    terminal = open_terminal_write()
    try:
        for _ in range(tries):
            typed = read_answer(prompt, stream=terminal, deadline_seconds=deadline)
            if not typed.strip():
                break
            answer = accepted(typed)
            if answer is not None:
                return {"interactive": True, "answer": answer, "source": "terminal"}
    finally:
        if terminal is not None:
            terminal.close()
    return {"interactive": True, "answer": "", "source": "terminal"}
