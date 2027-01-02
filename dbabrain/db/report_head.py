"""The head and the foot of a published page: one call, the same for every report.

Each page called ``lib.page_banner.render`` with what that page had thought of: one of seven had a footer, and a new
report would have had whatever its author remembered. Now a page says which it is, what it shows and as of when. The
menu, the top bar, the banner of a lockdown and the footer are the same for all of them and not a page's to leave out or
to add to: they are read here, from the store and the node's files, and a page nobody declared (``lib.report_pages``) is
refused. What one page alone has to say is a block in its own content, and where each block stands and what it is called is
read here too (:func:`body`): a node's store decides it, for every report alike.
"""

from __future__ import annotations

from typing import Callable

from dbabrain.db import lockdown_store, report_declaration
from dbabrain.lib import data_sources, page_banner, report_blocks, report_pages


def head(file: str, *, snapshot_at: str = "", held: Callable[[str], bool] | None = None, scope: str = "",
         state: tuple[str, str] = ("", "")) -> str:
    """The frame parts of the page published as ``file`` (``page_banner.render``).

    ``held`` says which files the report folder holds: the menu offers those and this page, never a link that answers
    404. Without a folder every page is offered."""
    page = report_pages.page(file)
    return page_banner.render(
        title=page.heading, here=file, snapshot_at=snapshot_at, scope=scope, state=state,
        alert=lockdown_store.page_notice(), console=data_sources.console_href(),
        links=None if held is None else page_banner.siblings_present(lambda name: name == file or held(name)))


def body(page: str, html: str) -> str:
    """``html`` with its blocks by the numbers and names this node's store has for them (``lib.report_blocks.arrange``).
    ``page``: its code in ``lib.report_pages``."""
    return report_blocks.arrange(page, html, report_declaration.page_blocks())
