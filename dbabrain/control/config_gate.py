"""The gate a deploy passes before it ships ``data/`` — does the store still agree with it?

A deploy copies the master's ``data/`` over the worker's. That was safe while files were the only
way to change config. It stopped being safe the moment the web console could edit a record,
because the console writes to the **store**, which master and worker share, and to the *worker's*
files. The master's copy is not touched, so the next deploy from that master ships the old values
straight back over the operator's change — silently, and with a success message.

It is not hypothetical: on 2026-08-21 an operator set
``APP-REPORTS-INVENTORY-WORKFLOW.repeat_interval`` to 3600 in the console, and the master's
``app_commands.json`` still said 7200. A deploy at that moment would have reverted it.

So the deploy stops and asks, and the two answers are the two things an operator can actually
mean:

* **adopt** — the console's edits are the truth. The master's files are rebuilt from the store
  (:func:`dbabrain.db.config_sync.export`) and the deploy ships those.
* **keep** — the master's files are the truth. The store is re-synced from them, so the console's
  value is *replaced* rather than left to reappear as drift on the next deploy. The discarded
  value stays in ``config_item_revisions``; nothing is lost, it is superseded on the record.

There is no "ignore and carry on". Leaving the two disagreeing is what produces the next silent
revert, and a warning an operator can walk past is a warning that stops being read.

**Formatting-only drift never stops a deploy.** A file that was hand-formatted and has since been
normalised differs byte for byte and not in meaning; halting for that would train people to answer
the prompt without reading it, which is the failure mode the prompt exists to avoid.

Unattended runs declare their answer with ``--on-config-drift``; with no terminal and no
declaration the deploy **aborts**, because guessing which side is right is the one thing this gate
must not do.

**Whose edit is it.** Most drift on a master is its own: a file edited here and not yet shipped,
which the store has never seen. Telling that apart from a console edit took a hand-written script
twice in two days (2026-12-10 and 12-11: export the store into a scratch copy and compare it with
``git show HEAD``). So the gate does it: each drifted file is compared with the file as committed.
Equal means the store holds exactly what was committed and the difference is this master's own
edit since - ``keep`` drops nothing. Unequal means a change made elsewhere is in the store.
``--on-config-drift keep-own`` keeps only in the first case and stops in the second, so an
unattended push of a master-side edit needs no one to read the comparison by hand.
"""

from __future__ import annotations

from dbabrain.lib import errors
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

#: What may be decided about drift. ``ask`` is the interactive default.
DRIFT_CHOICES = ("ask", "adopt", "keep", "keep-own", "abort")

#: Whose edit a drifted file holds, as :func:`attribute` reads it.
OWN_EDIT = "this-master"
EDIT_ELSEWHERE = "elsewhere"
NOT_CHECKED = "not-checked"

_RULE = "-" * 78


class ConfigDriftAbort(errors.Refused):
    """The deploy was stopped because the store and ``data/`` disagree."""


def describe(drifted: list[dict[str, Any]]) -> str:
    """The report an operator reads before deciding. Names the files and what changed in them."""
    # ASCII only in the banner. This prints to a Windows console whose code page is cp1252,
    # where a character outside it does not merely look wrong: it can raise UnicodeEncodeError
    # and turn the gate itself into the crash it exists to prevent.
    lines = [_RULE,
             "  CONFIG DRIFT - the runtime store and this master's data/ disagree",
             _RULE,
             "  The store is shared with the worker and is what the web console writes to.",
             "  Deploying now would ship these files over the worker's copies.",
             ""]
    for item in drifted:
        lines.append(f"    {item['file']}")
        lines.append(f"        {item.get('detail', 'content differs')}")
        if item.get("source_detail"):
            lines.append(f"        {item['source_detail']}")
    lines.extend([
        "",
        "  adopt : rebuild this master's data/ from the store, then deploy that",
        "          (keeps what was changed in the console)",
        "  keep  : deploy this master's data/ as it is, and re-sync the store from it",
        "          (discards the console's values; the old ones stay in the revision history)",
        "  abort : change nothing and stop",
        _RULE,
    ])
    return "\n".join(lines)


def check(store: Any, *, data_dir: str | Path | None = None,
          files: tuple[str, ...] | list[str] = ()) -> list[dict[str, Any]]:
    """The drift that matters — content, not formatting. Empty list means the gate is open.

    ``files`` scopes the question to what this run actually ships: a partial push
    (``deploy --type config --file-name ...``) carries the files it names and no others, so drift
    elsewhere is neither caused by it nor resolvable by it.
    """
    from dbabrain.db import config_sync

    return config_sync.content_drift(store, data_dir=data_dir, files=files)


def landing(store: Any, *, data_dir: str | Path | None = None,
            files: tuple[str, ...] | list[str] = ()) -> dict[str, bytes]:
    """The files *adopt* would write and their bytes, nothing written."""
    from dbabrain.db import config_sync

    return {name: text.encode("utf-8")
            for name, text in config_sync.texts_to_write(store, data_dir=data_dir, files=files).items()}


def committed_text(file: str, data_dir: str | Path | None = None) -> str | None:
    """``data/<file>`` as git HEAD holds it, or ``None`` when git cannot say (no repo, new file)."""
    from dbabrain.db import config_sync

    root = config_sync._data_dir(data_dir)
    try:
        done = subprocess.run(["git", "-C", str(root), "show", f"HEAD:./{file}"],
                              capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8-sig", errors="replace")


#: How many of a file's own commits are looked through for the one the store was given.
EARLIER_COMMITS = 20


def earlier_texts(file: str, data_dir: str | Path | None = None):
    """``(short id, text)`` of ``data/<file>`` in its commits before the newest, newest first; nothing when git cannot say."""
    from dbabrain.db import config_sync

    root = config_sync._data_dir(data_dir)
    try:
        listed = subprocess.run(["git", "-C", str(root), "log", f"-{EARLIER_COMMITS}", "--format=%h", "--", f"./{file}"],
                                capture_output=True, timeout=60, check=False)
        for commit in listed.stdout.decode("ascii", errors="replace").split()[1:] if listed.returncode == 0 else ():
            shown = subprocess.run(["git", "-C", str(root), "show", f"{commit}:./{file}"], capture_output=True, timeout=60, check=False)
            if shown.returncode == 0:
                yield commit, shown.stdout.decode("utf-8-sig", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return


def _committed_here(in_store: Any, file: str, data_dir: str | Path | None, earlier: Any) -> str:
    """The commit of this master that holds exactly what the store does; ``""`` when none of the last ones does."""
    for commit, text in earlier(file, data_dir):
        try:
            if json.loads(text) == in_store:
                return commit
        except ValueError:
            continue
    return ""


def attribute(store: Any, drifted: list[dict[str, Any]], *, data_dir: str | Path | None = None,
              committed: Any = None, earlier: Any = None) -> list[dict[str, Any]]:
    """Mark each drifted file with whose edit it holds: this master's, or one made elsewhere.

    The store is compared with the file as committed (``committed(file, data_dir)``, git HEAD by
    default), in meaning, not bytes, and then with the file's commits before that (``earlier``): a change that was
    committed here before it was pushed leaves the store at an older commit of this master, and was called an edit made
    ELSEWHERE - which nobody had made, and which taught its reader to answer *keep* without reading. A file git cannot
    show is ``not-checked`` and said so - not being able to tell is never read as "it is ours".
    """
    from dbabrain.db import config_sync

    read, before = committed or committed_text, earlier or (earlier_texts if committed is None else lambda *_: ())
    for item in drifted:
        verdict, said = NOT_CHECKED, "whose edit: not checked - git HEAD has no copy of this file to compare"
        text = read(item["file"], data_dir)
        if text is not None:
            try:
                as_committed = json.loads(text)
                in_store = config_sync.store_payload(
                    store, config_sync.spec_for(item["file"], data_dir=data_dir))
            except (ValueError, config_sync.ConfigSyncError) as exc:
                said = f"whose edit: not checked - {exc}"
            else:
                if in_store == as_committed:
                    verdict = OWN_EDIT
                    said = ("whose edit: this master's - the store equals this file as committed "
                            "(git HEAD), so keep drops no edit made elsewhere")
                elif commit := _committed_here(in_store, item["file"], data_dir, before):
                    verdict = OWN_EDIT
                    said = (f"whose edit: this master's - the store equals this file as committed here in {commit}, and "
                            "what differs was committed here since, so keep drops no edit made elsewhere")
                else:
                    verdict = EDIT_ELSEWHERE
                    said = ("whose edit: ELSEWHERE - the store differs from the committed file too: "
                            "a change made in the console, by the bot or from another master is in "
                            "the store; adopt it, or read it before keep")
        item["source"] = verdict
        item["source_detail"] = said
    return drifted


def resolve(
    store: Any,
    *,
    data_dir: str | Path | None = None,
    decision: str = "ask",
    files: tuple[str, ...] | list[str] = (),
    actor: str = "deploy",
    interactive: bool | None = None,
    ask: Any = None,
    out: Any = None,
    committed: Any = None,
    before_writing: Any = None,
) -> dict[str, Any]:
    """Run the gate. Returns what was found and what was done; raises to stop the deploy.

    ``ask`` and ``interactive`` are injectable so the whole gate is testable without a terminal —
    the same reason the console is a request -> response function. Without them the question is
    asked by ``common.cli ask`` (rules R03: this app runs ``common``, it does not import it), which
    also says when there is no terminal to ask on.

    ``before_writing`` is called once the answer is known and before it is applied, with ``{file: bytes}`` of the files
    *adopt* would write from the store (none, for *keep* and for no drift): the push asks the node there, about what will
    land, while neither side has been written. What it raises stops the gate with nothing changed.
    """
    from dbabrain.db import config_sync

    let_go = before_writing or (lambda _landing: None)
    stream = out or sys.stderr
    if decision not in DRIFT_CHOICES:
        raise ConfigDriftAbort(
            f"--on-config-drift must be one of {', '.join(DRIFT_CHOICES)}; got '{decision}'.")

    drifted = check(store, data_dir=data_dir, files=files)
    if not drifted:
        let_go({})
        return {"drifted": [], "decision": "none", "applied": False}
    attribute(store, drifted, data_dir=data_dir, committed=committed)

    print(describe(drifted), file=stream, flush=True)
    chosen = decision
    if chosen == "ask":
        # No terminal and no declared answer. Refusing is the only safe reading: both alternatives
        # destroy somebody's change, and neither is a default.
        if interactive is False:
            raise ConfigDriftAbort(NO_TERMINAL)
        chosen = _read_choice(ask or _ask_on_the_terminal)
        if chosen is None:
            raise ConfigDriftAbort(NO_TERMINAL)

    if chosen == "abort":
        raise ConfigDriftAbort("Deploy stopped: config drift was not resolved.")
    if chosen == "keep-own":
        others = [item["file"] for item in drifted if item.get("source") != OWN_EDIT]
        if others:
            raise ConfigDriftAbort(
                "Deploy stopped: keep-own keeps only this master's own edits, and the store holds "
                "a change that is not in the committed file for: " + ", ".join(others)
                + ". Read it, then answer adopt or keep.")
        chosen = "keep"

    let_go(landing(store, data_dir=data_dir, files=files) if chosen == "adopt" else {})
    if chosen == "adopt":
        result = config_sync.export(store, data_dir=data_dir, files=files)
        print(f"  adopted the store's values: {result['totals']['written']} file(s) rewritten.",
              file=stream, flush=True)
    else:
        result = config_sync.sync(store, data_dir=data_dir, files=files, actor=actor)
        print(f"  kept this master's files: {result['totals']['updated']} record(s) replaced in "
              "the store; the previous values stay in config_item_revisions.",
              file=stream, flush=True)

    remaining = check(store, data_dir=data_dir, files=files)
    if remaining:
        # The resolution has to actually resolve. Shipping after a half-applied fix would put the
        # deploy back in exactly the state the gate exists to catch.
        raise ConfigDriftAbort(
            "Config drift is still present after resolving it: "
            + ", ".join(item["file"] for item in remaining))
    return {"drifted": drifted, "decision": chosen, "applied": True, "result": result}


NO_TERMINAL = (
    "Config drift found and there is no terminal to ask on. Re-run with "
    "--on-config-drift adopt (take the store's values) or "
    "--on-config-drift keep (ship this master's files and re-sync the store).")

#: How long one question may take through ``common.cli ask``: its own deadline for a typed line is
#: two minutes, and this only stops a process that outlived it.
ASK_TIMEOUT_SECONDS = 300


def _ask_on_the_terminal(prompt: str) -> str | None:
    """One typed line, asked by ``common.cli ask`` - or ``None`` when there is no terminal."""
    from dbabrain.transport import common_cli

    answer = common_cli.run("ask", {"prompt": prompt}, timeout_seconds=ASK_TIMEOUT_SECONDS)
    return str(answer.get("answer") or "") if answer.get("interactive") else None


def _read_choice(reader: Any) -> str | None:
    """Ask until the answer is one of the three. An empty answer is abort, never a default action.

    Three tries, then abort: a prompt that loops forever is a deploy that hangs a CI job, and the
    safe end of that is stopping. ``None`` from the reader means nobody can be asked.
    """
    for _ in range(3):
        typed = reader("  adopt / keep / abort ? ")
        if typed is None:
            return None
        answer = str(typed or "").strip().lower()
        if answer in {"adopt", "keep", "abort"}:
            return answer
        if answer == "":
            return "abort"
    return "abort"
