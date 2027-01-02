"""The report pages and what each is made of, as rows of the store (2.11).

The six reports are declared in full in the store; each declares its blocks; every table has its primary key and the
foreign keys that belong to it. Which blocks there are ships with the code that draws the
pages (``lib.report_pages``, ``lib.report_blocks``), since a block nobody can draw is no block - a page is built from it
and refused when it differs. Here it is written down where everything else about the estate is asked: which pages there
are, in which order, what stands on each and when. What a block is called and where it stands is this store's to say.

* ``report_pages`` - a row a page. ``parent_page_id`` names the report a page of one server is reached from.
* ``report_blocks`` - a row a first-level block of a page; ``report_page_id`` names its page. ``number`` is where it stands
  on the page, the lowest first, and is a measure and no count: a float, so that one can stand between 1 and 2. A block
  put between 1 and 2 is 1.5, and no other row is written. ``number`` and ``title`` are what a version ships, and a build writes
  them; ``set_number`` and ``set_title`` are the operator's (:meth:`ReportPagesStore.set_block`, ``db report-block``), no build
  writes them, and where there is one it is in force: every page is drawn by it (:func:`page_blocks`).
* ``report_block_settings`` - a row a setting of a block: how far back it looks (``period_seconds``), and what else of it is a
  number to be chosen. ``subject`` is empty for the block as a whole, or names the metric, or the kind of alert, the row is for.
  ``shipped_value`` is the code's and a build writes it; ``set_value`` is the operator's, no build writes it, and where there is
  one it is in force (:meth:`ReportPagesStore.set_value`, ``db report-setting``). A row may be the operator's alone: a metric of
  a block that needs a period of its own.

:meth:`ReportPagesStore.sync` writes what differs and nothing else, so a build of the pages reads two small tables. A
page or a block that is declared no more is marked (``deleted_at``), never deleted; one that comes back is the same row.
"""

from __future__ import annotations

from typing import Any, Iterable

from dbabrain.db import backend as backend_mod
from dbabrain.db import lockdown_store
from dbabrain.db.backend import StoreTarget
from dbabrain.db.store_base import utc_now_text
from dbabrain.lib import report_blocks, report_pages, report_settings
from dbabrain.lib.version import __version__

#: Bumped when these tables change. 2: ``report_blocks.number`` is a measure (``NUMERIC``), an ``INTEGER`` until then.
#: 3: ``report_block_settings``. 4: ``report_blocks`` has the operator's number and name (``set_number``, ``set_title``).
REPORT_PAGES_SCHEMA_VERSION = 4

_KINDS = ", ".join(f"'{kind}'" for kind in (report_pages.LANDING, report_pages.REPORT, report_pages.DETAIL))
_BLOCK_KINDS = ", ".join(f"'{kind}'" for kind in report_blocks.KINDS)

_PAGES_SQL = f"""
CREATE TABLE IF NOT EXISTS report_pages
(
    report_page_id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(100) NOT NULL,
    parent_page_id INTEGER NULL,
    kind VARCHAR(20) NOT NULL,
    number INTEGER NOT NULL,
    label VARCHAR(200) NOT NULL,
    heading VARCHAR(200) NOT NULL,
    file_name VARCHAR(200) NOT NULL,
    icon VARCHAR(100) NOT NULL,
    answers VARCHAR(1000) NOT NULL,
    made_by VARCHAR(1000) NOT NULL,
    written_by VARCHAR(100) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    deleted_at TIMESTAMPTZ NULL,
    CONSTRAINT uq_report_pages_code UNIQUE (code),
    CONSTRAINT ck_report_pages_kind CHECK (kind IN ({_KINDS})),
    CONSTRAINT fk_report_pages_parent FOREIGN KEY (parent_page_id) REFERENCES report_pages (report_page_id)
);
"""

_BLOCKS_SQL = f"""
CREATE TABLE IF NOT EXISTS report_blocks
(
    report_block_id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_page_id INTEGER NOT NULL,
    code VARCHAR(100) NOT NULL,
    number NUMERIC(10,4) NOT NULL,
    kind VARCHAR(20) NOT NULL,
    title VARCHAR(200) NOT NULL,
    shown_when VARCHAR(1000) NOT NULL,
    repeats VARCHAR(1000) NOT NULL,
    set_number NUMERIC(10,4) NULL,
    set_title VARCHAR(200) NULL,
    set_at TIMESTAMPTZ NULL,
    set_by VARCHAR(200) NULL,
    written_by VARCHAR(100) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    deleted_at TIMESTAMPTZ NULL,
    CONSTRAINT uq_report_blocks_code UNIQUE (report_page_id, code),
    CONSTRAINT ck_report_blocks_kind CHECK (kind IN ({_BLOCK_KINDS})),
    CONSTRAINT fk_report_blocks_page FOREIGN KEY (report_page_id) REFERENCES report_pages (report_page_id)
);
"""

_SETTINGS_SQL = """
CREATE TABLE IF NOT EXISTS report_block_settings
(
    report_block_setting_id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_block_id INTEGER NOT NULL,
    name VARCHAR(100) NOT NULL,
    subject VARCHAR(200) NOT NULL,
    meaning VARCHAR(1000) NOT NULL,
    shipped_value NUMERIC(20,4) NULL,
    set_value NUMERIC(20,4) NULL,
    set_at TIMESTAMPTZ NULL,
    set_by VARCHAR(200) NULL,
    written_by VARCHAR(100) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    deleted_at TIMESTAMPTZ NULL,
    CONSTRAINT uq_report_block_settings_name UNIQUE (report_block_id, name, subject),
    CONSTRAINT fk_report_block_settings_block FOREIGN KEY (report_block_id) REFERENCES report_blocks (report_block_id)
);
"""

SCHEMA_SQL = _PAGES_SQL + _BLOCKS_SQL

#: The table ``report_blocks`` is kept as while it is made again with ``number`` a measure (SQLite alone).
_BLOCKS_BEFORE = "report_blocks_with_a_whole_number"
_BLOCK_ROW = ("report_block_id", "report_page_id", "code", "number", "kind", "title", "shown_when", "repeats", "written_by",
              "created_at", "updated_at", "deleted_at")

#: What schema 4 adds to ``report_blocks``: columns a row may leave empty, so a node still on the code before it goes on writing.
_SET_COLUMNS = (("set_number", "NUMERIC(10,4) NULL"), ("set_title", "VARCHAR(200) NULL"), ("set_at", "TIMESTAMPTZ NULL"),
                ("set_by", "VARCHAR(200) NULL"))

_PAGE_COLUMNS = ("parent_page_id", "kind", "number", "label", "heading", "file_name", "icon", "answers", "made_by")
_BLOCK_COLUMNS = ("number", "kind", "title", "shown_when", "repeats")
#: What the operator set, by the page and the block it is of: the numbers and names of blocks, and their settings.
_OWN_BLOCKS = ("SELECT p.code AS page, b.code AS block, b.set_number AS number, b.set_title AS title FROM report_blocks b "
               "JOIN report_pages p ON p.report_page_id = b.report_page_id "
               "WHERE (b.set_number IS NOT NULL OR b.set_title IS NOT NULL) AND b.deleted_at IS NULL AND p.deleted_at IS NULL")
_OWN_SETTINGS = ("SELECT p.code AS page, b.code AS block, s.name, s.subject, s.set_value FROM report_block_settings s "
                 "JOIN report_blocks b ON b.report_block_id = s.report_block_id JOIN report_pages p ON p.report_page_id = b.report_page_id "
                 "WHERE s.set_value IS NOT NULL AND s.deleted_at IS NULL AND b.deleted_at IS NULL AND p.deleted_at IS NULL")


def _pages() -> list[dict[str, Any]]:
    """The declared pages as rows, a report before the detail that names it."""
    rows = [{"code": page.code, "of": page.of, "kind": page.kind, "number": number, "label": page.label,
             "heading": page.heading, "file_name": page.file, "icon": page.icon, "answers": page.answers,
             "made_by": page.made_by} for number, page in enumerate(report_pages.PAGES)]
    return sorted(rows, key=lambda row: bool(row["of"]))


def _blocks(page: str) -> list[dict[str, Any]]:
    return [{"code": block.code, "number": float(block.number), "kind": block.kind, "title": block.title,
             "shown_when": block.when, "repeats": block.repeats, "settings": block.settings} for block in report_blocks.of(page)]


def number_as_a_measure(conn: Any) -> bool:
    """Make ``report_blocks.number`` a measure where a store has it as a whole number (made before schema 2). Every row
    stays, with its key. Answers whether it had to.

    PostgreSQL changes the column's type where it stands. SQLite cannot change a column, so the table is made again: set
    aside, made as this code declares it, its rows carried over, the old one dropped - in one transaction, so a step that
    is cut off leaves the table as it was."""
    if isinstance(conn, backend_mod.PostgresConnection):
        row = conn.execute(
            "SELECT data_type FROM information_schema.columns WHERE table_schema = current_schema() "
            "AND table_name = 'report_blocks' AND column_name = 'number'").fetchone()
        if row is None or str(row[0]) == "numeric":
            return False
        conn.execute("ALTER TABLE report_blocks ALTER COLUMN number TYPE NUMERIC(10,4)")
        return True
    if not any(str(row["name"]) == "number" and "INT" in str(row["type"]).upper()
               for row in conn.execute("PRAGMA table_info(report_blocks)").fetchall()):
        return False
    names = ", ".join(_BLOCK_ROW)
    conn.execute("BEGIN")
    conn.execute(f"ALTER TABLE report_blocks RENAME TO {_BLOCKS_BEFORE}")
    conn.execute(_BLOCKS_SQL)
    conn.execute(f"INSERT INTO report_blocks ({names}) SELECT {names} FROM {_BLOCKS_BEFORE}")
    conn.execute(f"DROP TABLE {_BLOCKS_BEFORE}")
    return True


def add_set_columns(conn: Any) -> None:
    """The columns of schema 4, where a store has ``report_blocks`` without them. No row is written."""
    if isinstance(conn, backend_mod.PostgresConnection):
        for name, sql in _SET_COLUMNS:
            conn.execute(f"ALTER TABLE report_blocks ADD COLUMN IF NOT EXISTS {name} {sql}")
        return
    present = {str(row["name"]) for row in conn.execute("PRAGMA table_info(report_blocks)").fetchall()}
    for name, sql in _SET_COLUMNS:
        if name not in present:
            conn.execute(f"ALTER TABLE report_blocks ADD COLUMN {name} {sql}")


def page_blocks() -> report_blocks.Own:
    """The numbers and names this node set for the blocks of its pages, for ``lib.report_blocks``: read once a run, from the
    store the run named (:func:`dbabrain.db.lockdown_store.watch_for_pages`). None named - a page drawn from given rows - and
    every block is as shipped. A store that cannot be read stops the page: it would be drawn as if nothing were set."""
    source = lockdown_store.page_source()
    if source is None:
        return report_blocks.AS_SHIPPED
    if "blocks" not in lockdown_store.READ_ONCE:
        store = ReportPagesStore.from_config(source) if hasattr(source, "store") else ReportPagesStore(source)
        lockdown_store.READ_ONCE["blocks"] = store.own_blocks()
    return lockdown_store.READ_ONCE["blocks"]


class ReportPagesStore:
    def __init__(self, source: Any, *, key: str | None = None, password: str | None = None) -> None:
        self.target = StoreTarget.coerce(source, key=key, password=password)

    @classmethod
    def from_config(cls, config: Any, *, key: str | None = None, password: str | None = None) -> "ReportPagesStore":
        return cls(StoreTarget.from_config(config, key=key, password=password))

    def connect(self):
        return self.target.connect()

    def initialize(self) -> None:
        if backend_mod.schema_is_ready("ReportPagesStore", self.target):
            return
        if not backend_mod.remote_schema_is_current(self.target, "ReportPagesStore", REPORT_PAGES_SCHEMA_VERSION):
            self.target.prepare()
            with self.connect() as conn:
                backend_mod.acquire_schema_lock(conn)
                conn.executescript(SCHEMA_SQL)
                number_as_a_measure(conn)
                add_set_columns(conn)
                # After it: SQLite makes the blocks again there under another name, and a table that already named them as its
                # parent would follow that name, to a table dropped a line later.
                conn.executescript(_SETTINGS_SQL)
                backend_mod.record_schema_version(conn, "ReportPagesStore", REPORT_PAGES_SCHEMA_VERSION)
        backend_mod.mark_schema_ready("ReportPagesStore", self.target)

    def sync(self) -> dict[str, int]:
        """Bring the rows to what this code declares, in one transaction. Answers how many were written, by table."""
        self.initialize()
        now, written = utc_now_text(), {"report_pages": 0, "report_blocks": 0, "report_block_settings": 0}
        with self.connect() as conn:
            ids: dict[str, int] = {}
            held = {row["code"]: dict(row) for row in conn.execute("SELECT * FROM report_pages").fetchall()}
            for page in _pages():
                wanted = {**{name: page.get(name) for name in _PAGE_COLUMNS}, "parent_page_id": ids.get(page["of"])}
                ids[page["code"]] = self._bring(conn, "report_pages", "report_page_id", {"code": page["code"]}, wanted,
                                                held.pop(page["code"], None), now, written)
            blocks = {(row["report_page_id"], row["code"]): dict(row)
                      for row in conn.execute("SELECT * FROM report_blocks").fetchall()}
            settings = {(row["report_block_id"], row["name"], row["subject"]): dict(row)
                        for row in conn.execute("SELECT * FROM report_block_settings").fetchall()}
            for code, page_id in ids.items():
                for block in _blocks(code):
                    block_id = self._bring(
                        conn, "report_blocks", "report_block_id", {"report_page_id": page_id, "code": block["code"]},
                        {name: block[name] for name in _BLOCK_COLUMNS}, blocks.pop((page_id, block["code"]), None), now, written)
                    for one in block["settings"]:
                        self._bring(conn, "report_block_settings", "report_block_setting_id",
                                    {"report_block_id": block_id, "name": one.name, "subject": one.subject},
                                    {"meaning": report_settings.NAMES[one.name][0], "shipped_value": float(one.value)},
                                    settings.pop((block_id, one.name, one.subject), None), now, written)
            # Declared no more: what the operator set stays, as a row of theirs alone; one nobody set is marked.
            for row in settings.values():
                if row["deleted_at"] is not None or (row["set_value"] is not None and row["shipped_value"] is None):
                    continue
                conn.execute("UPDATE report_block_settings SET shipped_value = NULL, deleted_at = ?, updated_at = ?, written_by = ? "
                             "WHERE report_block_setting_id = ?",
                             (now if row["set_value"] is None else None, now, __version__, row["report_block_setting_id"]))
                written["report_block_settings"] += 1
            for table, key, left in (("report_blocks", "report_block_id", blocks.values()),
                                     ("report_pages", "report_page_id", held.values())):
                for row in left:
                    if row["deleted_at"] is None:
                        conn.execute(f"UPDATE {table} SET deleted_at = ?, updated_at = ?, written_by = ? WHERE {key} = ?",
                                     (now, now, __version__, row[key]))
                        written[table] += 1
        return written

    @staticmethod
    def _bring(conn: Any, table: str, key: str, names: dict[str, Any], wanted: dict[str, Any],
               held: dict[str, Any] | None, now: str, written: dict[str, int]) -> int:
        """One row as declared: inserted, changed where it differs or was marked deleted, or left. Answers its key."""
        if held is not None and held["deleted_at"] is None and all(held[name] == value for name, value in wanted.items()):
            return int(held[key])
        written[table] += 1
        if held is None:
            row = {**names, **wanted, "written_by": __version__, "created_at": now, "updated_at": now}
            conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
            where = " AND ".join(f"{name} = ?" for name in names)
            return int(conn.execute(f"SELECT {key} FROM {table} WHERE {where}", tuple(names.values())).fetchone()[key])
        changed = {**wanted, "written_by": __version__, "updated_at": now, "deleted_at": None}
        conn.execute(f"UPDATE {table} SET {', '.join(f'{name} = ?' for name in changed)} WHERE {key} = ?",
                     (*changed.values(), held[key]))
        return int(held[key])

    def own_blocks(self) -> report_blocks.Own:
        """What the operator set for the blocks here, each with what was set of it alone (``lib.report_blocks.Own``)."""
        self.initialize()
        with self.connect() as conn:
            rows = conn.execute(_OWN_BLOCKS).fetchall()
        return {(row["page"], row["block"]): {**({} if row["number"] is None else {"number": float(row["number"])}),
                                              **({} if row["title"] is None else {"title": str(row["title"])})} for row in rows}

    def set_block(self, *, page: str, block: str, by: str, number: float | None = None, title: str | None = None) -> dict[str, Any]:
        """Set the operator's number or name of a block, or both; with neither take back what was set, which leaves the shipped
        ones. Raises ``ValueError`` for what may not be. Answers the block as it was and as it is in force after it."""
        own = self.own_blocks()
        kept = report_blocks.settable(page, block, number=number, title=title, own=own)
        mine = own.get((page, block), {})
        if not kept and not mine:
            raise ValueError(f"{page} {block}: nothing is set to take back, the block is as shipped")
        after = {**mine, **kept} if kept else {}
        self.sync()
        now = utc_now_text()
        with self.connect() as conn:
            conn.execute("UPDATE report_blocks SET set_number = ?, set_title = ?, set_at = ?, set_by = ?, updated_at = ?, written_by = ? "
                         "WHERE code = ? AND report_page_id = (SELECT report_page_id FROM report_pages WHERE code = ?)",
                         (after.get("number"), after.get("title"), now, by, now, __version__, block, page))

        def said(of: report_blocks.Own) -> dict[str, Any]:
            return next({"number": float(one.number), "title": one.title} for one in report_blocks.of(page, of) if one.code == block)

        return {"page": page, "block": block, "before": said(own), "now": said({(page, block): after}), "shipped": not after}

    def settings(self) -> report_settings.Settings:
        """The settings in force: what the blocks of this code declare, and over it what the operator set here."""
        self.initialize()
        with self.connect() as conn:
            rows = conn.execute(_OWN_SETTINGS).fetchall()
        return report_settings.declared({(row["page"], row["block"], row["name"], row["subject"]): float(row["set_value"]) for row in rows})

    def set_value(self, *, page: str, block: str, name: str, subject: str = "", value: float | None, by: str,
                  metrics: Iterable[str]) -> dict[str, Any]:
        """Set the operator's value of a setting, or with ``None`` take it back, which leaves the shipped one. Raises ``ValueError``
        for one that may not be. Answers the setting as it is in force after it."""
        kept = None if value is None else report_settings.held(page, block, name, subject, value, metrics=metrics)
        self.sync()
        before, now = self.settings(), utc_now_text()
        with self.connect() as conn:
            place = conn.execute("SELECT b.report_block_id FROM report_blocks b JOIN report_pages p ON p.report_page_id = b.report_page_id "
                                 "WHERE p.code = ? AND b.code = ?", (page, block)).fetchone()
            row = place and conn.execute("SELECT * FROM report_block_settings WHERE report_block_id = ? AND name = ? AND subject = ?",
                                         (place["report_block_id"], name, subject)).fetchone()
            if row is None and value is None:
                raise ValueError(f"{page} {block} {name}{' for ' + subject if subject else ''}: there is no such setting to take back")
            if row is None:
                conn.execute("INSERT INTO report_block_settings (report_block_id, name, subject, meaning, set_value, set_at, set_by, "
                             "written_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (place["report_block_id"], name, subject, report_settings.NAMES[name][0], kept, now, by, __version__, now, now))
            else:
                gone = now if kept is None and row["shipped_value"] is None else None
                conn.execute("UPDATE report_block_settings SET set_value = ?, set_at = ?, set_by = ?, updated_at = ?, written_by = ?, "
                             "deleted_at = ? WHERE report_block_setting_id = ?",
                             (kept, now, by, now, __version__, gone, row["report_block_setting_id"]))
        after = self.settings()
        return {"page": page, "block": block, "setting": name, "for": subject or "the block",
                "before": before.value(page, block, name, subject), "value": after.value(page, block, name, subject),
                "shipped": kept is None}

    def declared(self) -> list[dict[str, Any]]:
        """The live pages in their order, each with its live blocks in theirs - as the store has them. ``number`` and ``title``
        of a block are the ones in force, ``shipped_number`` and ``shipped_title`` what the version ships."""
        self.initialize()
        with self.connect() as conn:
            pages = [dict(row) for row in conn.execute(
                "SELECT p.report_page_id, p.code, p.kind, p.number, p.label, p.heading, p.file_name, p.answers, p.made_by, "
                "r.code AS of, p.written_by, p.updated_at FROM report_pages p LEFT JOIN report_pages r "
                "ON r.report_page_id = p.parent_page_id WHERE p.deleted_at IS NULL ORDER BY p.number").fetchall()]
            blocks = [dict(row) for row in conn.execute(
                "SELECT report_page_id, report_block_id, COALESCE(set_number, number) AS number, code, kind, "
                "COALESCE(set_title, title) AS title, shown_when, repeats, number AS shipped_number, title AS shipped_title, set_at, set_by "
                "FROM report_blocks WHERE deleted_at IS NULL "
                "ORDER BY report_page_id, COALESCE(set_number, report_blocks.number), report_blocks.number").fetchall()]
            settings = [dict(row) for row in conn.execute(
                "SELECT report_block_id, name, subject, shipped_value, set_value, set_at, set_by FROM report_block_settings "
                "WHERE deleted_at IS NULL ORDER BY report_block_id, name, subject").fetchall()]
        for page in pages:
            page_id = page.pop("report_page_id")
            page["blocks"] = [{**{name: value for name, value in block.items() if name not in ("report_page_id", "report_block_id")},
                               "settings": [{name: value for name, value in one.items() if name != "report_block_id"}
                                            for one in settings if one["report_block_id"] == block["report_block_id"]]}
                              for block in blocks if block["report_page_id"] == page_id]
        return pages
