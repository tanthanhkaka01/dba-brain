"""The scheduler watching the node's registration certificate: the contact with dbabrain.dev, and the warnings (2.3).

Since 2.3 the certificate is what runs the premium features (the operator, 2026-12-17, plan
``audits/20261217_plan_mcp_users_levels_grants.md`` 0b item 10) - 14 days at most, and nothing renews it but the
admin running ``dbabrain mcp register`` again. Backups that stop because it ran out are the most dangerous thing a
DBA tool can do - a schedule that silently stops is a restore that will not exist (1.0.0's rule for the key, D1). So:

* **inside the window before ``valid_until``** - ``certificate_warn_days`` of ``data/mcp_tools.json`` - the admin is
  warned on Telegram **once a day**, WARNING, CRITICAL on its last day; outside the window nothing is said;
* **every day once it no longer holds** (expired, revoked, superseded, another node's or token's, its admin no
  longer an active admin, no contact with dbabrain.dev within the window) - CRITICAL: new reports and backups have
  stopped, and so has everything else the certificate runs - a restore a person asks for included;
* **a warning window that cannot be read** (``mcp_tools.json`` missing or broken) is said once a day, CRITICAL, naming
  the file - never "no warning" in silence;
* **no certificate at all** is not repeated here: the scheduler's gate says it once per process (``key_gate``).

**dbabrain.dev is asked within the contact window** (the operator, 2026-12-17: the node must have had a successful
contact with dbabrain.dev within ``N`` seconds, ``N`` dbabrain.dev's, signed into the certificate - plan 0b item 16,
``lib.node_registration``): the
daemon asks ``GET /node/status`` at the node's server record's address and keeps dbabrain.dev's signed answer in the
node's row of the store (``db.node_certificate.keep_status_on`` - until 2.3 ``common.cli key-status``, into the secret
file). The watch asks once every quarter of ``N`` (whatever the last try did), so a check that fails is tried again three times
before the last signed answer is older than ``N``; with no certificate that carries ``N`` nothing is asked - nothing
premium runs then, and the gate says why and names ``dbabrain mcp register``. When a try was made is kept in ``runtime/node_certificate_said.json`` with
what was said, so a restart neither asks again at once nor says a day's warning twice; it is a record of what this
watch did, never a proof of anything - the proof is the signed answer.

The dbabrain key is no longer watched here: it decides only the link to dbabrain.dev (``dbabrain mcp connect``), and
``dbabrain key-status`` says its term.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from dbabrain.jobs.key_gate import KeyGate
from dbabrain.lib import node_registration as nr

SAID_FILENAME = "node_certificate_said.json"
#: The watch asks dbabrain.dev once every ``N // CONTACT_TRIES`` seconds: a check that fails has three more tries
#: before the last signed answer is ``N`` old.
CONTACT_TRIES = 4


def said_file(data_dir: str | Path) -> Path:
    """``<tool root>/runtime/node_certificate_said.json`` - beside ``data/``, which a deploy ships."""
    return Path(data_dir).resolve().parent / "runtime" / SAID_FILENAME


def warn_days_of(data_dir: str | Path) -> int:
    """``certificate_warn_days`` of the node's ``mcp_tools.json`` - raises, naming the file, when the node has none
    or it cannot be read (``lib.mcp_users.load_relay_settings``)."""
    from dbabrain.lib.mcp_users import load_relay_settings

    return load_relay_settings(data_dir=Path(data_dir)).certificate_warn_days


def _read(path: Path, *, now: datetime, push: Callable[[str, str], None]) -> dict[str, Any]:
    """What this watch said and tried, as its record holds it - ``{}`` only when there is no record yet.

    A record that cannot be read is never taken for "nothing said" in silence (2.3, the operator 2026-12-17: *no
    fallback*): it is moved aside whole (``<name>.unreadable-<UTC moment>``, kept for whoever looks), that is said
    CRITICAL - so the day's warnings that follow may repeat one already said, and the reader knows why - and the watch
    starts a new record. A record that cannot even be moved aside raises: the scan's gate then refuses, naming it."""
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"holds a {type(raw).__name__}, not an object")
        return raw
    except (OSError, ValueError) as exc:
        why = f"{type(exc).__name__}: {str(exc)[:200]}"
    aside = path.with_name(f"{path.name}.unreadable-{now.strftime('%Y%m%dT%H%M%SZ')}")
    try:
        path.replace(aside)
    except OSError as exc:
        raise OSError(f"the certificate watch's record {path} cannot be read ({why}) nor moved aside ({exc}) - "
                      "nothing the certificate runs is decided on it; repair or remove that file") from exc
    push("critical", f"The certificate watch's record {path.name} could not be read ({why}); it was moved aside as "
                     f"{aside.name} and a new one begun - a warning already said today may be said again.")
    return {}


def _write(path: Path, said: dict[str, Any]) -> None:
    from dbabrain.lib.json_io import atomic_write_text

    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(said, indent=2, sort_keys=True) + "\n")


def contact_due(said: dict[str, Any], *, now: datetime, contact_seconds: int | None) -> bool:
    """Is a try at dbabrain.dev due: ``N`` known (the certificate's), and no try in the last ``N // CONTACT_TRIES``
    seconds."""
    if contact_seconds is None:
        return False
    last = said.get("contact_tried_at")
    if not isinstance(last, int | float) or isinstance(last, bool):
        return True
    return now.timestamp() - last >= max(1, contact_seconds // CONTACT_TRIES) or now.timestamp() < last


def watch(
    data_dir: str | Path,
    gate: KeyGate,
    *,
    now: datetime,
    push: Callable[[str, str], None],
    check_online: Callable[[], None] | None = None,
    regate: Callable[[], KeyGate] | None = None,
    warn_days: int | None = None,
    warn_unreadable: str = "",
    contact_seconds: int | None = None,
) -> KeyGate:
    """One scan's watch: maybe a try at dbabrain.dev, then whatever is due to be said.

    ``warn_days`` is ``certificate_warn_days``; ``warn_unreadable`` why it could not be read (said, CRITICAL, once a
    day). ``contact_seconds`` is ``N`` as the certificate carries it (None: no certificate that carries one - nothing is
    asked). Returns the gate to use - a new one when the try changed what the node holds."""
    path = said_file(data_dir)
    said = _read(path, now=now, push=push)
    today = now.date().isoformat()
    if gate.standing.state != "none" and check_online is not None and contact_due(said, now=now,
                                                                                 contact_seconds=contact_seconds):
        said["contact_tried_at"] = int(now.timestamp())
        _write(path, said)  # first: one try per period, whatever the check does
        tried = ""
        try:
            check_online()
        except Exception as exc:  # noqa: BLE001 - said below; the gate reads only what was signed and kept
            tried = f"{type(exc).__name__}: {str(exc)[:200]}"
        said["contact_failed"] = tried
        _write(path, said)
        if regate is not None:
            gate = regate()
    if warn_unreadable and said.get("warn_unreadable_on") != today:
        said["warn_unreadable_on"] = today
        _write(path, said)
        push("critical", f"The end of this node's registration certificate cannot be warned of: "
                         f"{warn_unreadable}. Put data/mcp_tools.json right (certificate_warn_days).")
    sentence = _due(gate.standing, said, today, warn_days)
    if sentence is not None:
        level, text, mark = sentence
        said.update(mark)
        _write(path, said)
        push(level, text)
    return gate


def _due(standing: nr.CertificateStanding, said: dict[str, Any], today: str,
         warn_days: int | None) -> tuple[str, str, dict[str, Any]] | None:
    if standing.state == "none":
        return None
    cert = standing.cert_id or "(unread)"
    if said.get("said_on", {}).get(cert) == today:
        return None
    mark = {"said_on": {**said.get("said_on", {}), cert: today}}
    admin = standing.admin_account or "its admin"
    if standing.state == "active":
        if not nr.warning_due(standing, warn_days):
            return None
        days = max(0, int(standing.days_left or 0))
        until = standing.valid_until
        level = "critical" if (standing.days_left or 0) <= 1 else "warning"
        return level, (f"This node's registration certificate (admin {admin}) ends in {days} day(s), "
                       f"{until.strftime('%Y-%m-%d %H:%M') if until else '?'} UTC - then new reports and backups "
                       f"stop. Renew it: {nr.REGISTER}."), mark
    return "critical", (f"Reports, backups and restores have STOPPED: this node's registration certificate "
                        f"{standing.reason}. Nothing the certificate runs starts until it holds again - a restore "
                        f"you ask for included. To renew it, {nr.REGISTER}."), mark
