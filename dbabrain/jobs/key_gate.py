"""The scheduler's half of the gate (1.0.0, plan K4; 2.3: the node's registration certificate).

The rules are :mod:`dbabrain.lib.node_registration`'s (``may_run``) for every premium feature and
:mod:`dbabrain.lib.dbabrain_key`'s for the link alone; this is where the daemon asks them, once per scan, before it
starts a due command:

* a command whose module needs a premium feature (:data:`lib.dbabrain_key.COMMAND_FEATURES` - reports,
  backup / restore, SRE) is **not started** while the node's registration certificate does not allow it (2.3, the
  operator 2026-12-17: *a node not registered does not run them at all* - whatever dbabrain key it holds); the
  scheduled ``mcp connect`` is the link, and the dbabrain key still decides it - a node is linked before it can
  register. A refusal is logged as a skip like a closed window, and **said on Telegram once** per process for each
  reason, never every tick (the house rule: a state, not a failure). The gate says only what it refuses: the
  certificate's end coming and having come are the watch's (``key_watch``), said once a day for the node;
* the metric alerts are reports, and need the certificate as every report does (the operator, 2026-12-17: *no
  exceptions* - until 2.3 ``reports run-scheduled`` started with no key and ran the two alert reports alone);
* metrics, SLA, SQL tasks, the console and everything else are not asked about at all;
* a run a person **requested** is held as a scheduled one: without a valid certificate a restore does not start
  either (the operator, 2026-12-17 - until 2.2 an asked-for restore went on, said CRITICAL);
* a gate that **cannot be built** (the daemon's ``KeyGate.unreadable``) refuses every command that needs a feature,
  saying why - never "nothing is gated" because the gate could not be read.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from dbabrain.db import node_certificate
from dbabrain.lib import dbabrain_key as dk
from dbabrain.lib import node_registration as nr
from dbabrain.lib.secret_text import resolve_key as resolve_store_key

#: What this process has said already: (state, feature, level). A restart says it again, once.
_SAID: set[tuple[str, str, str]] = set()


class KeyGate:
    """One standing for one scan of the scheduler: the certificate's (``standing``) and the key's, for the link."""

    def __init__(self, standing: nr.CertificateStanding, key_standing: dk.KeyStanding | None = None) -> None:
        self.standing = standing
        self.key_standing = key_standing if key_standing is not None else dk.standing(None, now=datetime.now(timezone.utc))

    @classmethod
    def for_scan(cls, data_dir: str | Path, *, now: datetime | None = None, public_keys: Any = None,
                 store: Any = None) -> "KeyGate":
        moment = now or datetime.now(timezone.utc)
        key = resolve_store_key() or None
        return cls(node_certificate.node_standing(data_dir, key=key, now=moment, store=store, public_keys=public_keys),
                   dk.node_standing(data_dir, key=key, now=moment, public_keys=public_keys))

    @classmethod
    def unreadable(cls, why: str) -> "KeyGate":
        """The gate of a scan whose standing could not be read at all: every gated command refused, with ``why``."""
        standing = nr.CertificateStanding("invalid", f"cannot be read - the scheduler's gate failed ({why})")
        key = dk.KeyStanding("invalid", None, f"the scheduler's gate failed ({why})")
        return cls(standing, key)

    def decide(self, command_text: str, *, requested: bool) -> tuple[str, dk.Decision] | None:
        """``(feature, decision)`` for a gated command; None for one that needs neither."""
        feature = dk.feature_of_command(command_text)
        if feature is None:
            return None
        if feature == dk.LINK_FEATURE:
            return feature, dk.may_run(self.key_standing, feature)
        return feature, nr.may_run(self.standing, feature)

    @staticmethod
    def reason_of(feature: str) -> str:
        """What decided a gated command, as the skip's ``reason`` and the Telegram note name it: the dbabrain key for
        the link alone, the node's registration certificate for every premium feature. Until 2026-12-17 every skip
        said ``dbabrain_key`` - since 2.3 a reports or backup skip is the certificate's, and the log sent its reader
        to the wrong thing."""
        return "dbabrain_key" if feature == dk.LINK_FEATURE else "node_certificate"

    def say_once(self, feature: str, decision: dk.Decision, push: Callable[[str, str], None]) -> bool:
        """Push a refusal's sentence once per process for its (state, feature, level)."""
        if decision.allowed or not decision.sentence:
            return False
        mark = (decision.state, feature, decision.level)
        if mark in _SAID:
            return False
        _SAID.add(mark)
        push(decision.level, decision.sentence)
        return True


def forget_what_was_said() -> None:
    """For the tests: a new process, as far as :meth:`KeyGate.say_once` can tell."""
    _SAID.clear()
