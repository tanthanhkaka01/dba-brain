"""A person at a console reads the answer, not which config file was read (ORD 535 P06).

The tanthanhkaka02 install saw `[dbabrain.config] app=telegram source=shared_fallback config=...` mixed into every
`ai-ask`, `ai-show` and `db timezone` answer. The line is for the logs - a run the daemon starts, output kept in a
file - so it is still written there, and a terminal is not told.
"""

from __future__ import annotations

import io
from pathlib import Path

from dbabrain.lib import config


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_a_terminal_is_not_told_which_config_was_read(monkeypatch):
    stream = _Terminal()
    monkeypatch.setattr(config.sys, "stderr", stream)
    config._print_config_source("telegram", "shared_fallback", Path("config.json"))
    assert stream.getvalue() == ""


def test_a_log_still_says_which_config_was_read(monkeypatch):
    stream = io.StringIO()
    monkeypatch.setattr(config.sys, "stderr", stream)
    config._print_config_source("telegram", "shared_fallback", Path("config.json"))
    assert "[dbabrain.config] app=telegram source=shared_fallback" in stream.getvalue()
