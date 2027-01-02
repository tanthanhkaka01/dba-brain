"""The restarts of the last day, as a block of the pages that tell them: the fleet page, which has every server's, and the
server page, which has the picked one's (``db.restart_notice``).

It stood in the shared head until 2.11, on one page of seven and as a parameter of all of them. The head, the banner, the
menu and the footer are the same for every report (``lib.page_banner``); this is what two pages have to say, so it is in
their own content, first in it. Pure.
"""

from __future__ import annotations

from collections.abc import Iterable
from html import escape

#: The block's own rules, for the two pages that carry it; its red box is the pages' alert.
CSS = """
.dbo-restarts ul{margin:6px 0 0;padding-left:20px;font-weight:400}
.dbo-restarts li{margin:2px 0}
.dbo-restarts summary{cursor:pointer;font-weight:400}
.dbo-restarts-quiet{margin:0 0 12px;font-size:13px;color:var(--k-muted,var(--tblr-secondary))}
"""


def render(hours: float, loud: Iterable[tuple[str, Iterable[str]]], quiet: Iterable[tuple[str, Iterable[str]]] = ()) -> str:
    """The restarts of the last ``hours``, each server one line with its earlier ones folded under it; "" when none.

    ``loud`` is the red block. ``quiet`` - clean, asked for, of a quiet environment (``db.restart_notice``) - is one folded
    line under it: they happened, and nobody has to act on them."""
    def listed(entries: list[tuple[str, tuple[str, ...]]]) -> str:
        return "<ul>" + "".join(
            f"<li>{escape(line)}" + (
                f"<details><summary>{len(earlier)} earlier</summary><ul>" + "".join(f"<li>{escape(one)}</li>" for one in earlier)
                + "</ul></details>" if earlier else "") + "</li>" for line, earlier in entries) + "</ul>"

    def counted(entries: list) -> str:
        return f"{len(entries)} server{'' if len(entries) == 1 else 's'}"

    loud, quiet = ([(str(line), tuple(earlier)) for line, earlier in entries] for entries in (loud, quiet))
    span = f'{escape(f"{float(hours):g}")} h'
    return ((f'<div class="dbo-alert dbo-restarts" role="alert"><b>Restarted in the last {span} - {counted(loud)}</b>'
             f"{listed(loud)}</div>" if loud else "")
            + (f'<details class="dbo-restarts dbo-restarts-quiet"><summary>{counted(quiet)} restarted cleanly, '
               f"as asked, in the last {span}</summary>{listed(quiet)}</details>" if quiet else ""))
