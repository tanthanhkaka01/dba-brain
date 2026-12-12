"""One head, identical on every page dbabrain publishes - since 2.1 (1.523) the kit's app frame.

Pure: the caller passes the title, the scope and the moment, and gets markup back. Reading a clock
or a config file is an operation and belongs to the caller.

Asked for on 2026-09-10. The four page families this tool publishes had grown four different heads:
`server-metrics.html` and `database-inventory.html` each carried a subtitle with a snapshot stamp,
in two different wordings; `sla.html` had a third; and `index-usage_<server>.html` had **no head at
all** — it opened straight on a server picker, so a reader could not tell what they were looking at,
which machine it was about, or how old it was. "How old is this page" is the first question anyone
asks of a generated report and the one it was cheapest to answer wrong.

Two rules the banner keeps, both learned the same week:

* **The stamp is rendered by the caller through `dbabrain.lib.timezone`**, so every page shows the
  one clock dbabrain shows, not the reader's browser. A report is a file that gets shared; it must
  say the same hour to everyone who opens it.
* **Every link here is relative.** These pages sit together under one mount, so a relative href
  resolves against whatever host served the page. An absolute one goes stale the moment the estate
  moves - which is exactly what `report_base_url` did for two days after the 2026-09-08 move.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

#: The product name every page leads with, so a page that has been mailed on, pasted into a ticket
#: or printed still says what produced it.
PRODUCT = "DBA Brain"

#: The sibling pages every page offers, as (label, relative href). Stable file names only - a
#: per-server page carries a slug, and naming one estate's server in shipped code is what
#: `check-identifiers` refuses.
SIBLING_PAGES: tuple[tuple[str, str], ...] = (
    # The landing page (2.1, 1.523): the frame's first menu entry, as every app of the family opens on one.
    ("Overview", "index.html"),
    ("Fleet inventory", "database-inventory.html"),
    ("Server metrics", "server-metrics.html"),
    ("SLA", "sla.html"),
    # The fleet's backup files and restores (0.34.0) - offered, like every sibling, only once it is
    # published: a report root whose catalog has never been opened has no such page. Two pages since
    # 2.0.0 (backup-restore.html was one, and is now only a pointer to the first).
    ("Backups", "backup.html"),
    ("Restores", "restore.html"),
)

#: The mark beside the product name - dbabrain.dev's own (its favicon), so a report and the
#: product's site read as one thing. Inline: a page opened from disk or mailed on still shows it.
MARK_SVG = (
    # No xmlns: an SVG inline in HTML needs none, and the banner carries no absolute URL at all.
    '<svg viewBox="0 0 64 64" aria-hidden="true"><defs>'
    '<linearGradient id="dbo-mark-g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2453d6"/>'
    '<stop offset="1" stop-color="#0d9488"/></linearGradient></defs>'
    '<rect width="64" height="64" rx="14" fill="url(#dbo-mark-g)"/>'
    '<g fill="none" stroke="#fff" stroke-width="4"><ellipse cx="32" cy="18" rx="14" ry="5"/>'
    '<path d="M18 18v28c0 2.8 6.3 5 14 5s14-2.2 14-5V18M18 32c0 2.8 6.3 5 14 5s14-2.2 14-5"/></g></svg>')

#: The kit's Phosphor icon (``lib/vendor/site_kit/icons``) each page's menu entry shows, by label (2.1, 1.523).
ICONS: dict[str, str] = {
    "Overview": "squares-four", "Fleet inventory": "hard-drives", "Server metrics": "chart-line-up",
    "SLA": "gauge", "Backups": "database", "Restores": "clock-counter-clockwise", "Index usage": "list-checks",
}

#: The frame's own few rules (2.1, 1.523): the rest is the kit's app frame (``lib.page_frame``). The snapshot sits
#: at the top bar's right, before the theme switch; the mark is dbabrain.dev's, at the kit's brand size.
CSS = """
.k-topbar .dbo-stamp{margin-left:auto;white-space:nowrap;color:var(--k-muted,var(--tblr-secondary));font-size:12px}
.k-topbar .dbo-stamp+.k-theme{margin-left:0}
.k-brand .dbo-mark{display:inline-block;width:2rem;height:2rem;flex:none}
.k-brand .dbo-mark svg{display:block;width:100%;height:100%}
.dbo-alert{margin:0 0 12px;font-weight:600}
.dbo-restarts ul{margin:6px 0 0;padding-left:20px;font-weight:400}
.dbo-restarts li{margin:2px 0}
@media (max-width:575.98px){.k-topbar .dbo-stamp{font-size:11px;white-space:normal;text-align:right}}
@media print{.k-side,.k-topbar button{display:none!important}.k-app__main{margin:0!important}}
@page{size:A4 landscape;margin:10mm}
@media print{.k-app .table-responsive{overflow:visible!important}.k-app table{max-width:100%!important}
.k-app th,.k-app td{white-space:normal!important;overflow-wrap:anywhere}}
"""
# A report printed in A4 landscape, its tables wrapping inside the paper (2.1, 1.565). The operator, 2026-12-11: the
# restore page "cannot print". Printed in portrait, 12 of its tables (Restores 1,483 px, the drills, each file chain)
# were wider than the paper and sat in an overflow:auto box, so the paper held their left half only; wrapping alone
# still left 51 nested chain tables past 718 px and made the page 2.3 times longer. At landscape's 1,047 px with the
# cells wrapping, none passes the edge. The Restores page was measured live in headless Chromium.


def _icon(name: str, extra: str = "") -> str:
    # The kit's markup for an icon (its build's ``icon()``); ``lib.page_frame`` inlines the symbol it names.
    cls = "k-icon" + (f" {extra}" if extra else "")
    return f'<svg class="{cls}" aria-hidden="true"><use href="#{name}"></use></svg>'


#: The label the per-server index report is offered under. It has no entry in
#: :data:`SIBLING_PAGES` for the reason stated there - its file name carries a `server_id`, and a
#: real one in shipped code is what `check-identifiers` refuses - so the **href is the caller's**
#: and only the word lives here.
INDEX_USAGE_LABEL = "Index usage"

#: The shape of a per-server index report's file name, as
#: :func:`dbabrain.lib.webhost_endpoints.PER_SERVER_PAGES` states it, with the slug left open.
_INDEX_USAGE_PREFIX = "index-usage_"


def pick_index_usage(names) -> str:
    """Which index report to offer as the way in, given the file names a report root holds.

    There is one per server and no fleet-wide one, so a banner has to choose. The choice is the
    **first in sorted order**, and it is a real choice rather than an arbitrary one: every index
    page carries a picker over all the others, so any of them is an entry point to all of them,
    and sorting makes the same root offer the same page every run instead of shuffling the link
    under the reader.

    Empty when the root holds none - a link that 404s is worse than no link.
    """
    candidates = sorted(str(name) for name in names
                        if str(name).startswith(_INDEX_USAGE_PREFIX)
                        and str(name).endswith((".html", ".htm")))
    return candidates[0] if candidates else ""


def siblings_present(exists, *, index_usage: str = "") -> tuple[tuple[str, str], ...]:
    """The sibling pages that are actually published, given a predicate over the file name.

    A predicate rather than a directory, because touching the filesystem is an operation and this
    module is pure. The filtering is not cosmetic: a report root that has never run the SLA app has
    no ``sla.html``, and offering it anyway produces the one thing every page rule here forbids —
    a link that 404s, which is worse than no link.

    ``index_usage`` adds the per-server index report, which was missing from every page's head
    until 2026-09-12: the estate had been publishing 14 of them nightly and the only way to reach
    one was a per-row link on a fleet page that happened to list the server. A report nobody can
    navigate to has not been published, it has been written.
    """
    pages = tuple((label, href) for label, href in SIBLING_PAGES if exists(href))
    if index_usage and exists(index_usage):
        pages += ((INDEX_USAGE_LABEL, index_usage),)
    return pages


def _escape(value: object) -> str:
    return (str(value if value is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def version_line() -> str:
    """``dbabrain 2.0.0 · kit 1.12.0``: the code that wrote the page and dbabrain.dev's kit it carries."""
    from dbabrain.lib.page_kit import site_kit_version
    from dbabrain.lib.version import __version__

    return f"dbabrain {__version__} · kit {site_kit_version()}"


def restart_block(hours: float, lines: Iterable[str]) -> str:
    """The red block of restarts: ``lines`` one per server, in the last ``hours``; "" when none. The
    inventory page leads with every server's, the server page shows the one server picked (the
    operator, 2026-12-11: *on the inventory and the server_id of that critical only*)."""
    lines = [str(line) for line in (lines or ()) if str(line).strip()]
    if not lines:
        return ""
    return ('<div class="dbo-alert dbo-restarts" role="alert">'
            f'<b>Restarted in the last {_escape(f"{float(hours):g}")} h - {len(lines)} '
            f'server{"" if len(lines) == 1 else "s"}</b><ul>'
            + "".join(f"<li>{_escape(line)}</li>" for line in lines) + "</ul></div>")


def render(*, title: str, snapshot_at: str = "", scope: str = "",
           here: str = "", links: Iterable[tuple[str, str]] | None = None, alert: str = "",
           console: str = "", restarts: tuple[float, Iterable[str]] = (0, ())) -> str:
    """The page's frame parts - side menu, top bar, alert - each between ``<!--dbo:NAME-->`` markers.

    ``lib.page_frame.wrap`` (through ``lib.page_kit.inline``, which every page passes) moves them out of wherever
    the page placed them and builds the kit's app frame around the page (2.1, 1.523): a page that is not inlined
    keeps them in place, a plain column of links and a title.

    ``snapshot_at`` is already-rendered display text (``2026-09-10 10:57:00 +07``) — this module
    never reads a clock, because a pure function of its arguments is what lets the page be
    rebuilt for a past day and still say that day. Empty prints nothing rather than "unknown":
    a page with no honest stamp should not imply it has one.

    ``here`` is the file name of the page being rendered: its menu entry is marked ``aria-current``.

    ``console`` is the console's relative href (``lib.data_sources.console_href``): a node whose own web host
    serves the pages offers it at the menu's foot; empty offers nothing (the showcase drops it too).

    ``alert`` is a sentence every page must lead with while it holds - a lockdown (2.1.0, 1.509): lockdown
    3 held for 34 hours with nothing on any page. The caller reads it; empty prints nothing.

    ``restarts`` is ``(hours, lines)`` - the hosts and instances that restarted in the last ``hours``, one
    line per server (``db.restart_notice.page_restarts``, 1.557): a red block under the alert, so a page
    read the day after a host's two Windows Update restarts still says so. No line prints nothing.
    """
    entries = SIBLING_PAGES if links is None else tuple(links)
    overview = next((href for label, href in entries if label == "Overview"), "")
    mark = f'<span class="k-brand__mark dbo-mark">{MARK_SVG}</span><span class="k-brand__name">{_escape(PRODUCT)}</span>'
    # The brand opens the overview when the root holds one - a link that 404s is worse than none.
    brand = (f'<a class="k-brand" href="{_escape(overview)}">{mark}</a>' if overview
             else f'<span class="k-brand">{mark}</span>')
    items = []
    for label, href in entries:
        name = ICONS.get(label, "squares-four")
        current = ' aria-current="page"' if here and href == here else ""
        items.append(f'<a class="k-side__link" href="{_escape(href)}"{current}>{_icon(name)}'
                     f'<span class="k-side__text">{_escape(label)}</span></a>')
    from dbabrain.lib.page_kit import site_kit_version
    from dbabrain.lib.version import __version__

    # Which dbabrain wrote the page and which kit it wears, at the foot of the menu as the kit's own pages say
    # theirs (its README: two versions, independent). kit.js rewrites the kit's span; written here too, for a
    # page read without scripts.
    side = ('<aside class="k-side" data-k-side data-k-tiles aria-label="Reports">'
            f'<div class="k-side__head">{brand}</div>'
            '<nav class="k-side__nav">' + "".join(items) + "</nav>"
            '<div class="k-side__foot">'
            + (f'<a class="dbo-console" href="{_escape(console)}">{_icon("terminal-window")}<span>Console</span></a>'
               if console else "")
            + f'<span>dbabrain {_escape(__version__)}</span>'
            f'<span data-k-kit-version>kit {_escape(site_kit_version())}</span></div></aside>')
    stamp = f'<span class="dbo-stamp">snapshot {_escape(snapshot_at)}</span>' if snapshot_at else ""
    top = ('<header class="k-topbar">'
           f'<button class="k-icon-btn" type="button" data-k-side-open aria-label="Menu">{_icon("list")}</button>'
           f'<button class="k-icon-btn" type="button" data-k-side-fold aria-label="Fold the menu">{_icon("sidebar-simple")}</button>'
           f'<div class="k-topbar__title"><small>{_escape(scope or PRODUCT)}</small><b>{_escape(title)}</b></div>'
           + stamp
           # Print / save as PDF and save as a picture on every page (2.1, 1.563; the kit's [data-k-print] and
           # [data-k-capture], 1.18.0). The operator, 2026-12-11: the inventory had a print button and the restore
           # page none - put it in the shared header, and a picture too, as the engine viewer has.
           + f'<button class="k-icon-btn" type="button" data-k-print aria-label="Print or save as PDF" title="Print / Save as PDF">{_icon("printer")}</button>'
           + f'<button class="k-icon-btn" type="button" data-k-capture aria-label="Save the page as a picture" title="Save as picture (PNG)">{_icon("camera")}</button>'
           + '<button class="k-icon-btn k-theme" type="button" data-theme-toggle aria-label="Switch theme">'
           f'{_icon("moon", "k-icon--moon")}{_icon("sun", "k-icon--sun")}</button></header>')
    warn = (f'<div class="dbo-alert" role="alert">{_escape(alert)}</div>' if str(alert or "").strip() else "")
    hours, lines = restarts if restarts else (0, ())
    warn += restart_block(hours, lines)
    return ("<!--dbo:alert-->" + warn + "<!--/dbo:alert-->"
            "<!--dbo:side-->" + side + "<!--/dbo:side-->"
            "<!--dbo:top-->" + top + "<!--/dbo:top-->")


#: What :func:`render` writes for the moment, read back. A pattern rather than an HTML parser
#: because this module writes the markup it is matching: the span is one line, one class and no
#: attributes, and a parser dependency to read back six words we ourselves emitted would be the
#: heavier of the two lies.
_STAMP_PATTERN = re.compile(r'<span class="dbo-stamp">snapshot ([^<]+)</span>')


def snapshot_stamp(markup: str) -> str:
    """The rendered moment a published page carries, or ``""`` if it carries none.

    The inverse of :func:`render`'s ``snapshot_at``, and it lives here so the writer and the reader
    of that span are edited in one file.

    Why a *page* is asked rather than a clock: a snapshot taken from a node's archive is not from
    now — ``20260825_sla.html`` is three weeks old — and naming the file after the moment it was
    *downloaded* would put every day of a captured window under one date. The page already states
    the only honest answer, in the display zone with its offset, which
    :func:`dbabrain.lib.timezone.parse_display` turns back into an instant.
    """
    match = _STAMP_PATTERN.search(str(markup or ""))
    return match.group(1).strip() if match else ""
