"""The pages dbabrain publishes, in one list: the menu, the landing page's cards and the console's links read it.

Four lists named them until 2.11 - ``lib.page_banner``'s menu, ``webhost.pages``' sidebar, ``sla.publish``'s cards,
``lib.webhost_endpoints``' addresses - each with its own order and words, and the landing page stood among the reports as if it were one. A page is added here
and nowhere else; one that is not here cannot be given the shared head (:func:`page`), so no report goes out without
its place in the menu, its notices and its footer.

Pure. The store's rows (``db.report_declaration``) are written from this list.
"""

from __future__ import annotations

from dataclasses import dataclass

from dbabrain.lib import errors

#: What a page is: the way in, a report, or the page a report has for each server.
LANDING, REPORT, DETAIL = "landing", "report", "detail"


@dataclass(frozen=True)
class ReportPage:
    """One published page. ``file`` is its stable name: a page of one server carries a slug, and is reached from its report."""

    code: str         # what `webhost-endpoints` answers it as: not renamed
    kind: str
    label: str        # in the menu and on its card
    file: str
    icon: str         # the kit's icon in the menu
    mark: str         # its mark on its card
    answers: str      # what a reader opens it for
    made_by: str      # what publishes it: what its card says while it is not there
    title: str = ""   # its own heading, where it says more than the menu has room for
    of: str = ""      # a detail: the report it is reached from
    dated: str = ""   # the pattern of its dated files, where the newest answers for ``file`` (the web host serves it so)

    @property
    def heading(self) -> str:
        return self.title or self.label


#: The run that writes five of them; on a node with no instance registered it reports NOT_CONFIGURED and publishes nothing.
INVENTORY_RUN = "reports inventory-workflow --beauty 1, hourly as shipped, once an instance is in data/db_instances.json"

#: In the order they are shown, everywhere.
PAGES: tuple[ReportPage, ...] = (
    ReportPage("overview", LANDING, "Overview", "index.html", "squares-four", "", "every report, with what it says of itself",
               "sla validate --publish-web"),
    ReportPage("inventory", REPORT, "Fleet inventory", "database-inventory.html", "hard-drives", "🗄️",
               "servers, storage, health triage · supports ?date=",
               INVENTORY_RUN, dated="*_database-inventory-report.html"),
    ReportPage("server_metrics", REPORT, "Server metrics", "server-metrics.html", "chart-line-up", "📈",
               "one server at a time: its verdict, its problems, its charts", INVENTORY_RUN),
    ReportPage("sla", REPORT, "SLA", "sla.html", "gauge", "📊", "what each objective asks, and which were met",
               "sla validate --publish-web, every five minutes as shipped",
               title="SLA / SLO compliance"),
    # The fleet's backup files and restores (0.34.0). Two pages since 2.0.0; backup-restore.html is a pointer to the first.
    ReportPage("backup", REPORT, "Backups", "backup.html", "database", "💾",
               "what backs each database up, and whether that is within backup_policy.json",
               INVENTORY_RUN + ", from the backup catalog"),
    ReportPage("restore", REPORT, "Restores", "restore.html", "clock-counter-clockwise", "⏪",
               "what each instance can be restored to, and the drills that prove it",
               INVENTORY_RUN + ", from the backup catalog"),
    # The list of the per-server index pages. The menu once opened one of them, the first by name: a server whose index
    # metric had stopped, on a page twelve days old.
    ReportPage("index_usage_list", REPORT, "Index usage", "index-usage.html", "list-checks", "📇",
               "which indexes are used, disabled, fragmented or never read",
               INVENTORY_RUN + ", from the index metrics"),
    # The slug is the caller's to fill in: a real server_id in shipped code is how an identifier leaks into a release.
    ReportPage("index_usage", DETAIL, "Index usage of a server", "index-usage_{server_id}.html", "list-checks", "",
               "one server's indexes: what is disabled, never read, fragmented", INVENTORY_RUN + ", from the index metrics",
               title="Index Usage", of="index_usage_list"),
)


class UnknownPage(errors.DbaBrainError, KeyError):
    """A page the list does not hold: it is declared here first."""

    def __str__(self) -> str:
        return str(self.args[0])


def page(file: str) -> ReportPage:
    """The page published as ``file``."""
    for item in PAGES:
        if item.file == file:
            return item
    raise UnknownPage(f"{file} is no page of lib.report_pages: a page is declared there before it is published.")


def in_the_menu() -> tuple[ReportPage, ...]:
    """The landing page and the reports; a detail is reached from its report."""
    return tuple(item for item in PAGES if item.kind != DETAIL)


def reports() -> tuple[ReportPage, ...]:
    """The reports alone, the landing page left out."""
    return tuple(item for item in PAGES if item.kind == REPORT)
