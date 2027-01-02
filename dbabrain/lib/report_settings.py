"""How far back a block of a page looks, and its other settings: declared with the block, held in the store (2.11).

How far back a table looks stood in three places and never beside the table: ``page_rules.read_back_seconds`` for five
names, ``alert_history.shown_seconds`` by page and kind, and numbers inside collectors. Now a first-level block declares its
settings (``lib.report_blocks``), a build writes them to the store (``report_block_settings``), and the page reads them from
there and says them in the block's head.

**The shipped value and the operator's are two things.** A build writes the shipped one back whenever it differs from the
code; what the operator set is a column of its own that no build touches. Set, it is the one in force.

**A setting may be narrowed** to a ``subject``: a metric of the block, or what an alert is (``state``, ``event``,
``instant``). No row for a subject means the block's own value. A metric's word goes before a kind's.

How far back a *collector* reads is another thing: a setting of the metric. Pure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Mapping

from dbabrain.lib import report_blocks
from dbabrain.lib.report_blocks import LEAST_SERVERS, PERIOD_SECONDS

__all__ = ["ALERT_KINDS", "LEAST_SERVERS", "NAMES", "PERIOD_SECONDS", "Settings", "declared", "held", "period_text"]

#: ``{setting: (what it is, the least it may be)}``; each is a whole number.
NAMES = {
    PERIOD_SECONDS: ("how far back the block looks, in seconds", 60),
    LEAST_SERVERS: ("from how many servers on the block lists something", 1),
}
#: What an alert is (``lib.alert_history``): a subject beside the metric codes.
ALERT_KINDS = ("state", "event", "instant")

Key = tuple[str, str, str, str]          # page, block, setting, subject ("" = the block as a whole)


@dataclass(frozen=True)
class Settings:
    """The values in force: the shipped ones, and over them the operator's."""

    values: Mapping[Key, float]

    def value(self, page: str, block: str, name: str, *subjects: str) -> float:
        """The setting for the first of ``subjects`` that has one of its own, else the block's."""
        for subject in (*subjects, ""):
            found = self.values.get((page, block, name, subject))
            if found is not None:
                return found
        raise report_blocks.BlockError(f"the block {block} of the page {page} declares no {name} (lib.report_blocks).")

    def period(self, page: str, block: str, *subjects: str) -> float:
        return self.value(page, block, PERIOD_SECONDS, *subjects)

    def widest(self, page: str, block: str) -> float:
        """The longest period of the block, over every subject: what has to be read for it."""
        return max(value for (at, code, name, _subject), value in self.values.items()
                   if (at, code, name) == (page, block, PERIOD_SECONDS))

    def by_period(self, page: str, block: str, codes: Iterable[str]) -> dict[float, list[str]]:
        """``codes`` by the period each is read over: one read of the store for each."""
        groups: dict[float, list[str]] = {}
        for code in codes:
            groups.setdefault(self.period(page, block, code), []).append(code)
        return groups

    def said(self, page: str, block: str, *, most: float | None = None, label: Callable[[str], str] = str) -> str:
        """The period as the block's head says it: ``last 24 h; event: 3 days``. ``most``: how much the page has read at all;
        a longer period is told, not drawn as if it were whole. ``label``: what the page calls a metric. ``""`` for a block
        without one."""
        own = {subject: value for (at, code, name, subject), value in self.values.items()
               if (at, code, name) == (page, block, PERIOD_SECONDS)}
        if "" not in own:
            return ""

        def told(seconds: float) -> str:
            if most is None or seconds <= most:
                return period_text(seconds)
            return f"{period_text(most)}, all this page reads ({period_text(seconds)} is set)"

        whole = own.pop("")
        return "last " + "; ".join([told(whole), *(f"{subject if subject in ALERT_KINDS else label(subject)}: {told(value)}" for subject, value in sorted(own.items())
                                                   if value != whole)])


def period_text(seconds: float) -> str:
    """``45 min``, ``24 h``, ``30 days``."""
    for unit, length, most in (("min", 60, 90), ("h", 3600, 48)):
        if seconds / length < most:
            return f"{seconds / length:.1f}".removesuffix(".0") + f" {unit}"
    days = f"{seconds / 86400:.1f}".removesuffix(".0")
    return f"{days} days"


def declared(own: Mapping[Key, float] | None = None) -> Settings:
    """What the blocks declare, with ``own`` - the operator's values, as the store has them - over it."""
    values: dict[Key, float] = {(page, block.code, one.name, one.subject): float(one.value)
                                for page, blocks in report_blocks.BLOCKS.items() for block in blocks for one in block.settings}
    values.update({key: float(value) for key, value in (own or {}).items()})
    return Settings(values)


def held(page: str, block: str, name: str, subject: str, value: float, *, metrics: Iterable[str]) -> int:
    """``value`` as it may be set, or a ``ValueError`` that says what is wrong with it. ``metrics``: the node's metric codes."""
    if page not in report_blocks.BLOCKS:
        raise ValueError(f"there is no page {page!r}: {', '.join(report_blocks.BLOCKS)}")
    settings = {(code, one.name) for code, one in ((b.code, one) for b in report_blocks.of(page) for one in b.settings)}
    if (block, name) not in settings:
        known = ", ".join(f"{code} {setting}" for code, setting in sorted(settings)) or "none"
        raise ValueError(f"the page {page} has no setting {name!r} for a block {block!r} (it has: {known})")
    if subject and name != PERIOD_SECONDS:
        raise ValueError(f"{name} is the block's as a whole: it is not set for one metric")
    if subject and subject not in ALERT_KINDS and subject not in set(metrics):
        raise ValueError(f"{subject!r} is no metric of this node, and none of: {', '.join(ALERT_KINDS)}")
    least = NAMES[name][1]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value) or value < least:
        raise ValueError(f"{name} must be a whole number, {least} or more")
    return int(value)
