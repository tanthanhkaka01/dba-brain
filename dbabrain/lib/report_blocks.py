"""What each published page is made of: its first-level blocks, in order (2.11).

The children of a page are declared in full; what is deeper is not. Until then only the
ten tables of the server page were stated anywhere; the order, the names and the number of everything else were lines of
six templates.

**A page is drawn by its declaration, so the two cannot differ.** The builder hands every declared block between
``<!--dbo:block:CODE-->`` marks and :func:`arrange` puts them in the declared order, each in an element that names it
(``data-block``). A block nobody declared, a declared one the builder forgot, anything that stands between two blocks:
the page is not built, and the error says which. The server page draws its own in the browser and is given the same list
(:func:`codes`).

**A block states its number, and the page is drawn by it**: a float, so that one can stand between 1 and 2. A block's
number was its place in the list: one put in or taken out moved every block after it, here and
in the store alike. A block put between 1 and 2 is 1.5 now, and no other is written. Whole numbers where nothing stands
between; a page is written here in the order of its numbers, and one that is not, or states a number twice, is not loaded.

**A block's name and number are the store's.** What stands here is what a version ships, and what the empty store of a new node
is filled with. What was set on a node stands beside it in the store (``db.report_declaration``), is in force there and is
handed to :func:`arrange` as ``own``: the page is drawn by it. :func:`settable` says what may be set.

**A block states how far back it looks** (:class:`Setting`), and whatever else of it is a number to be chosen. The value here
is the shipped one; the store holds it beside the operator's own, which is the one in force (:mod:`dbabrain.lib.report_settings`).

``db.report_declaration`` writes pages, blocks and settings to the store, with their keys. Pure.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from html import escape
from types import MappingProxyType
from typing import Any

from dbabrain.lib import errors, report_pages

#: What a block is to its reader.
KINDS = ("heading", "notice", "picker", "cards", "table", "charts", "list", "section")
#: ``when`` of a block that is on the page whatever the data says.
ALWAYS = "always"
#: The page's own title line with its verdict and key figures: the first block of every page, above the others.
TITLE = "title"
#: The settings a block may state (``lib.report_settings.NAMES`` says what each is).
PERIOD_SECONDS, LEAST_SERVERS = "period_seconds", "least_servers"
_DAY = 86400
#: As the store's columns take them: ``title`` VARCHAR(200), ``number`` NUMERIC(10,4).
LONGEST_NAME, DECIMALS, NUMBERS_UNDER = 200, 4, 1_000_000

#: What a node set for its blocks: ``{(page, block): {"number": 2.5, "title": "Filters"}}``, holding what was set alone.
Own = Mapping[tuple[str, str], Mapping[str, Any]]
AS_SHIPPED: Own = MappingProxyType({})


@dataclass(frozen=True)
class Setting:
    """A number of a block that somebody may want another way. ``subject``: a metric of the block, or what an alert is, where
    it is not the block's as a whole."""
    name: str
    value: float
    subject: str = ""


def _period(seconds: float, **subjects: float) -> tuple[Setting, ...]:
    return (Setting(PERIOD_SECONDS, seconds), *(Setting(PERIOD_SECONDS, value, subject) for subject, value in subjects.items()))


@dataclass(frozen=True)
class Block:
    number: float          # where it stands on its page, the lowest first; between 1 and 2 stands 1.5
    code: str
    kind: str
    title: str             # its name: the fixed words of its heading; of one the page has no heading for, a name in the store alone
    when: str = ALWAYS     # when it is on the page
    repeats: str = ""      # what there is one of it for, where the page has several
    settings: tuple[Setting, ...] = ()


def _title(says: str) -> Block:
    return Block(0, TITLE, "heading", says)


_RESTARTS = "a server restarted in the last restart_notice_hours"
_HAS_ROWS = "the server has rows for it"
_ORACLE, _SQL = "an Oracle instance", "a SQL Server instance"

BLOCKS: dict[str, tuple[Block, ...]] = {
    "overview": (
        _title("Overview"),
        Block(1, "reports", "cards", "Reports", repeats="report"),
    ),
    "inventory": (
        _title("Database Inventory & Health Report"),
        Block(1, "restarts", "notice", "Restarted in the last", _RESTARTS),
        Block(2, "attention", "cards", "Priority Attention"),
        # An event is told for longer: a deadlock of Friday is news on Monday, a disk that was full on Friday is not.
        Block(3, "came_and_went", "table", "Came and went", settings=_period(_DAY, event=3 * _DAY)),
        Block(3.5, "refused", "table", "Refused by several servers", "an address was refused by least_servers servers",
              settings=(*_period(30 * _DAY), Setting(LEAST_SERVERS, 2))),
        Block(4, "fleet", "table", "Fleet Health Matrix"),
    ),
    # The page of one server, as its reader asks: which server and how it is, what it is, what needs doing, what it does,
    # what it holds, whether that can be brought back, who gets in, what happened, and the curves last. The server's own
    # facts stood twelve screens down until 2.11, under the workload and the top queries.
    "server_metrics": (
        _title("Server health"),
        Block(1, "restarts", "notice", "Restarted in the last", _RESTARTS + ", of the one picked"),
        Block(2, "picker", "picker", "Servers"),
        # And what the page says while the server's data is on its way, or could not be loaded: no other block is there then.
        Block(3, "collection", "notice", "Collection", "the server is not collected, or not whole, or its data is not there"),
        Block(4, "verdict", "cards", "Verdict"),
        Block(5, "server", "section", "Server detail", _HAS_ROWS),
        Block(6, "status", "cards", "Current status"),
        Block(7, "problems", "table", "Problems — what needs doing"),
        Block(8, "coverage", "table", "Metric coverage"),
        Block(9, "workload", "section", "Workload", _HAS_ROWS, settings=_period(2 * _DAY)),
        Block(10, "log", "section", "Transaction log", _HAS_ROWS),
        Block(11, "queries", "section", "Top queries", _HAS_ROWS),
        Block(12, "memory", "section", "Memory — what the pool looked like", _HAS_ROWS),
        # The newest two intervals are what the percentiles are made of; the connection probe is a day of times.
        Block(13, "latency", "table", "Latency percentiles", _HAS_ROWS, settings=_period(2 * _DAY, INSTANCE_STATUS=_DAY)),
        Block(14, "query_store_findings", "table", "Query Store findings", _SQL, settings=_period(_DAY)),
        Block(15, "query_store", "table", "Query Store", _SQL),
        Block(16, "diagnostics", "table", "Diagnostics", _HAS_ROWS, settings=_period(_DAY)),
        Block(17, "oracle_instance", "section", "Oracle instance health", _ORACLE),
        Block(18, "oracle_objects", "table", "Segments & objects", _ORACLE),
        Block(19, "oracle_top_sql", "table", "Top SQL", _ORACLE),
        Block(20, "databases", "table", "Databases", _HAS_ROWS),
        Block(21, "tablespaces", "table", "Tablespaces & datafiles", _ORACLE),
        Block(22, "redo", "section", "Redo & archiving", _ORACLE),
        Block(23, "volumes", "table", "Volumes", _HAS_ROWS),
        Block(24, "files", "table", "Files", _HAS_ROWS),
        Block(25, "capacity", "table", "Capacity forecast", _HAS_ROWS),
        Block(26, "backup", "table", "Backup policy", _HAS_ROWS),
        Block(27, "backup_files", "table", "Backup & restore files", "the backup catalog holds files of it"),
        Block(28, "restores", "table", "Restores", "a restore read its backups or landed on it"),
        Block(29, "jobs", "table", "Scheduled jobs", _HAS_ROWS),
        Block(30, "linked_servers", "table", "Linked servers", _SQL),
        Block(31, "access", "table", "Access", _HAS_ROWS),
        Block(31.5, "refused", "table", "Refused — who tried to get in", "its failed logons are read", settings=_period(30 * _DAY)),
        Block(32, "protection", "table", "Protection — who can take this server's files", _HAS_ROWS),
        Block(33, "tables", "table", "Server lists", _HAS_ROWS, repeats="table of reports_config.json server_tables that states no section"),
        Block(34, "incidents", "table", "Recent incidents", _HAS_ROWS, settings=_period(7 * _DAY)),
        Block(35, "checks", "table", "Status checks", _HAS_ROWS),
        Block(36, "indicators", "charts", "Primary health indicators"),
        Block(37, "database_sizes", "charts", "Database size history"),
        Block(38, "performance", "charts", "Performance diagnostics"),
        Block(39, "raw", "charts", "Detailed / raw metrics"),
        Block(40, "not_charted", "notice", "Not charted", "an item is on no chart"),
    ),
    "sla": (
        _title("SLA / SLO compliance"),
        Block(1, "reading", "notice", "How to read this page"),
        Block(2, "filter", "picker", "Filters", "a system or an instance was graded"),
        Block(3, "by_system", "table", "By system"),
        Block(4, "by_engine", "table", "By engine"),
        Block(5, "legend", "notice", "Legend"),
        Block(6, "systems", "section", "Checks by system", repeats="system"),
        Block(7, "calendar_month", "table", "Availability by calendar month", "a policy asks for it"),
        Block(8, "tiers", "table", "Service tiers", "tiers are stated"),
        Block(9, "recent_runs", "table", "Recent runs"),
    ),
    "backup": (
        _title("Backups"),
        Block(1, "repositories", "section", "Backup repositories"),
        Block(2, "backups", "table", "Backups by instance"),
        Block(3, "files", "table", "Backup files"),
    ),
    "restore": (
        _title("Restores"),
        Block(1, "repositories", "section", "Backup repositories"),
        Block(2, "restore_points", "section", "Restore points"),
        Block(3, "drills", "table", "Restore drills"),
        Block(4, "restores", "table", "Restores"),
    ),
    "index_usage_list": (
        _title("Index usage"),
        Block(1, "servers", "table", "Reports by server"),
        Block(2, "not_collected", "table", "Not collected any more", "a page is left of a server no longer read"),
    ),
    "index_usage": (
        _title("Index Usage"),
        Block(1, "picker", "picker", "Index reports"),
        Block(2, "summary", "section", "Summary"),
        Block(3, "not_read", "table", "Not read", "a database could not be read"),
        Block(4, "clustered_disabled", "table", "CRITICAL — disabled CLUSTERED index(es)", "one is disabled"),
        Block(5, "unusable", "table", "CRITICAL — UNUSABLE index(es)", _ORACLE + " with one"),
        Block(6, "disabled", "table", "Disabled indexes", "one is disabled"),
        Block(7, "never_analyzed", "table", "Never analyzed", _ORACLE + " with one"),
        Block(8, "by_database", "table", "By database", "a database has something to do"),
        Block(9, "drop_candidates", "table", "Drop candidates", "one was never read"),
        Block(10, "fragmented", "table", "Fragmented", "one is over the threshold"),
        Block(11, "heaps", "table", "Heaps to rebuild", "a table without a clustered index is worth a rebuild"),
        Block(12, "all_indexes", "table", "All indexes", _HAS_ROWS),
    ),
}

#: The blocks the server page holds itself; its script draws the others, once a server is picked.
IN_THE_SERVER_PAGE = (TITLE, "restarts", "picker")

_MARKED = re.compile(r"<!--dbo:block:([a-z_]+)-->(.*?)<!--/dbo:block:\1-->", re.DOTALL)
_REGION = re.compile(r"<!--dbo:blocks-->(.*)<!--/dbo:blocks-->", re.DOTALL)
#: Where the server page's script draws the blocks the page itself does not hold.
_LATER = re.compile(r"<!--dbo:later-->(.*?)<!--/dbo:later-->", re.DOTALL)
_HEADING = re.compile(r"<(h[1-6]|summary)\b[^>]*>.*?</\1>", re.DOTALL)


class BlockError(errors.DbaBrainError):
    """A page and its declaration say different things: the page is not built."""


def of(page: str, own: Own = AS_SHIPPED) -> tuple[Block, ...]:
    """The first-level blocks of the page ``page`` (its code in ``lib.report_pages``) by their numbers, each with the number
    and the name in force: the node's ``own`` where it set one."""
    if page not in BLOCKS:
        raise BlockError(f"the page {page} declares no blocks (lib.report_blocks).")
    # A later version may ship a block on a number the node gave another: the shipped numbers decide between the two.
    return tuple(replace(block, **own.get((page, block.code), {})) for block in sorted(
        BLOCKS[page], key=lambda block: (own.get((page, block.code), {}).get("number", block.number), block.number)))


def codes(page: str, *, without: tuple[str, ...] = (), own: Own = AS_SHIPPED) -> tuple[str, ...]:
    return tuple(block.code for block in of(page, own) if block.code not in without)


def renamed(page: str, own: Own) -> dict[str, tuple[str, str]]:
    """``{block: (the name it ships with, the node's)}`` of the blocks the node named: what a heading says, and is to say."""
    return {block.code: (block.title, own[(page, block.code)]["title"]) for block in BLOCKS[page]
            if "title" in own.get((page, block.code), {})}


def settable(page: str, code: str, *, number: float | None = None, title: str | None = None, own: Own = AS_SHIPPED) -> dict[str, Any]:
    """``number`` and ``title`` as they may be set for the block ``code``, what is given alone; a ``ValueError`` says what is
    wrong. ``own``: what is set on the node already."""
    if page not in BLOCKS:
        raise ValueError(f"there is no page {page!r}: {', '.join(BLOCKS)}")
    if code not in codes(page):
        raise ValueError(f"the page {page} has no block {code!r} (it has: {', '.join(codes(page))})")
    kept: dict[str, Any] = {}
    if title is not None:
        kept["title"] = " ".join(title.split())
        if not 0 < len(kept["title"]) <= LONGEST_NAME:
            raise ValueError(f"a block's name is 1 to {LONGEST_NAME} characters")
    if number is not None:
        if code == TITLE:
            raise ValueError("the title stands above every other block of its page: it takes no other number")
        if (isinstance(number, bool) or not isinstance(number, (int, float)) or not 0 < number < NUMBERS_UNDER
                or round(number, DECIMALS) != number):
            raise ValueError(f"a block's number is over 0 and under {NUMBERS_UNDER}, with {DECIMALS} decimals at most")
        taken = [block.code for block in of(page, own) if block.number == number and block.code != code]
        if taken:
            raise ValueError(f"{number:.10g} is the number of {taken[0]} on the page {page}: between two blocks there is always another")
        kept["number"] = float(number)
        first = codes(page, own={**own, (page, code): kept})[:len(IN_THE_SERVER_PAGE)]
        if page == "server_metrics" and set(first) != set(IN_THE_SERVER_PAGE):
            raise ValueError(f"the page {page} holds {', '.join(IN_THE_SERVER_PAGE)} itself and its script draws the others "
                             "under them: these stay the first")
    return kept


def mark(code: str, html: str) -> str:
    """``html`` handed over as the block ``code``; empty where it has nothing to show."""
    return f"<!--dbo:block:{code}-->{html}<!--/dbo:block:{code}-->"


def _headed(html: str, shipped: str, name: str) -> str:
    """``html`` with ``name`` in the place of ``shipped`` in the first heading that holds it. A block without one stays as it
    is: its name is the store's alone."""
    said, new = (escape(words, quote=False) for words in (shipped, name))
    for heading in _HEADING.finditer(html):
        if said in heading.group():
            return html[:heading.start()] + heading.group().replace(said, new, 1) + html[heading.end():]
    return html


def arrange(page: str, html: str, own: Own = AS_SHIPPED) -> str:
    """``html`` with the blocks between its ``<!--dbo:blocks-->`` marks by their numbers, each in an element that names it.
    ``own``: the numbers and names the node set. Raises :class:`BlockError` for one that is not declared, one that was not
    handed over, or anything outside a block."""
    declared, names = codes(page, own=own), renamed(page, own)

    def drawn(code: str, content: str) -> str:
        if not content.strip():
            return ""
        return f'<div data-block="{code}">{_headed(content, *names[code]) if code in names else content}</div>'

    region = _REGION.search(html)
    if region is None:
        raise BlockError(f"the page {page} marks no place for its blocks.")
    later = _LATER.search(region.group(1))
    held = _LATER.sub("", region.group(1), count=1) if later else region.group(1)
    found: dict[str, str] = {}
    for code, content in _MARKED.findall(held):
        if code in found:
            raise BlockError(f"the page {page} hands the block {code} over twice.")
        found[code] = content
    loose = _MARKED.sub("", held).strip()
    if loose:
        raise BlockError(f"the page {page} holds something outside its blocks: {loose[:160]}")
    title = _MARKED.search(html[:region.start()])
    if title is None or title.group(1) != TITLE:
        raise BlockError(f"the page {page} hands no {TITLE} over.")
    unknown = sorted(set(found) - set(declared))
    if unknown:
        raise BlockError(f"the page {page} draws {', '.join(unknown)}, which it does not declare (lib.report_blocks).")
    missing = [code for code in declared if code != TITLE and code not in found]
    if missing and later is None:
        raise BlockError(f"the page {page} declares {', '.join(missing)}, and its builder hands nothing over.")
    body = "\n".join(filter(None, (drawn(code, found[code]) for code in declared if code in found)))
    return (html[:title.start()] + drawn(TITLE, title.group(2)) + html[title.end():region.start()] + body
            + (later.group(1) if later else "") + html[region.end():])


def _held_to_their_pages() -> None:
    published = {page.code for page in report_pages.PAGES}
    if set(BLOCKS) != published:
        raise BlockError(f"pages and blocks do not agree: {sorted(set(BLOCKS) ^ published)}")
    for page, blocks in BLOCKS.items():
        held_to_their_numbers(page, blocks)


def held_to_their_numbers(page: str, blocks: tuple[Block, ...]) -> None:
    """Raises :class:`BlockError` for a page whose blocks are declared twice, without the title first, of no known kind,
    or not by their numbers: one stated twice, or a block written above one that stands before it."""
    names = [block.code for block in blocks]
    if len(set(names)) != len(names) or names[0] != TITLE or any(block.kind not in KINDS for block in blocks):
        raise BlockError(f"the blocks of {page} are declared twice, without a title first, or of no known kind.")
    for block in blocks:
        stated = [(one.name, one.subject) for one in block.settings]
        if len(set(stated)) != len(stated) or any((name, "") not in stated for name, _subject in stated):
            raise BlockError(f"the block {block.code} of {page} states a setting twice, or for one metric and not for itself.")
    numbers = [block.number for block in blocks]
    if any(isinstance(number, bool) or not isinstance(number, (int, float)) for number in numbers):
        raise BlockError(f"a block of {page} states no number.")
    for above, below in zip(blocks, blocks[1:]):
        if not above.number < below.number:
            raise BlockError(f"the blocks of {page} are not written by their numbers: {below.code} ({below.number:g}) "
                             f"stands under {above.code} ({above.number:g}).")


_held_to_their_pages()
