"""The names of a user's objects that a capture of the report pages holds: learned to be replaced, and looked for afterwards.

A procedure, a view, a table's column says what a company does, in its own words, and no configuration names one: the
databases answered them when the collectors asked. A certification that asks what the inventory names cannot find one:
it was never told of any.

So the capture is read as data, once, for both ends of a build:

* **Where the pages have a name as a field, it is taken from the field** (:data:`FIELDS`, :data:`ITEMS`, :data:`MESSAGE_KEYS`,
  :data:`COLUMNS`): the object of a statement, a job, an index, a constraint, a segment, a certificate.
* **Where it stands in SQL text, the text is read as SQL** (:func:`read_sql`): what follows ``FROM`` is a table and what follows
  ``EXEC`` a procedure; a compound name anywhere else in it is a column's. The engines' own words stay.
* **Where it stands in prose, it is known by its form** (:data:`FORMS`): ``usp_``, ``PK_``, ``sp_`` where it is not one of SQL
  Server's own - which is asked of the product's list (:mod:`dbabrain.lib.sqlserver_objects`), not guessed.
* **A name cut by a field's width** is learned as the beginning of the name it was cut from, and is replaced by as much of that
  one's made-up name.

:func:`left_in` then reads the written pages for the same names, and for any name of those forms the capture has, whether or not
the reading above found it. That is what makes the next place nobody thought of fail the build instead of being published.

A name of one plain word - ``Machine``, ``Contract`` - is replaced like the others and not looked for: it identifies nobody, and
the made-up names are made of such words.
"""

from __future__ import annotations

import bisect
import collections
import functools
import html
import itertools
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dbabrain.lib import trie_regex
from dbabrain.lib.sqlserver_objects import sqlserver_objects

#: The shortest name that is learned. ``identifier_scan`` draws the same line: three letters are an abbreviation.
MIN_LENGTH = 4

#: One name as the engines let it be written without quotes.
_NAME = r"[A-Za-z_][A-Za-z0-9_$#]*"
_NAME_RE = re.compile(_NAME)

#: A name built of more than one word: an underscore, a capital inside, letters beside digits.
_COMPOUND_RE = re.compile(r"[A-Za-z0-9]_+[A-Za-z0-9]|[a-z][A-Z]|[A-Z]{2}[a-z]|[A-Za-z]\d|\d[A-Za-z]|\$")

#: What an ORM or a query builder calls a table for the length of one statement: ``tk1_0``, ``t2_``, ``c_3``. Nobody's name.
_ALIAS_RE = re.compile(r"[A-Za-z]{1,4}\d+(?:_\d+)?_?|[A-Za-z]{1,3}_|Tbl\d+|Expr\d+", re.IGNORECASE)

#: What SQL Server and Oracle call an object nobody named, where only numbers stand for the name. ``PK__EmployeeP__3214EC07`` is
#: not one: SQL Server makes it of the table's name.
_GENERATED_RE = re.compile(r"_WA_Sys_[0-9A-F]{8}_[0-9A-F]{8}\Z|SYS_[A-Z]{1,4}\d+|BIN\$", re.IGNORECASE)

#: The forms by which a name is known where it stands in prose, and the kind each says.
FORMS: tuple[tuple[str, str], ...] = (
    (r"(?:usp|sp|xp|proc|prc|prd)_", "procedure"), (r"(?:ufn|udf|fn)_", "function"), (r"(?:uvw|vw)_", "view"),
    (r"(?:trg|tgr)_", "trigger"), (r"(?:PK|UQ|UX|IX|IDX|NCI|CI|AK)_", "index"), (r"(?:FK|DF|CK|CHK)_", "constraint"),
)
_FORM_RE = re.compile(rf"(?<![A-Za-z0-9_$#])(?:{'|'.join(form for form, _kind in FORMS)})[A-Za-z0-9_$#]{{3,}}", re.IGNORECASE)

#: Oracle's own schemas (``ALL_USERS.ORACLE_MAINTAINED = 'Y'``) and PostgreSQL's: what lives in one is the product's.
ENGINE_SCHEMAS: frozenset[str] = frozenset("""
    sys system xdb ctxsys mdsys ordsys orddata ordplugins outln dbsnmp appqossys audsys gsmadmin_internal gsmcatuser gsmuser
    dvsys dvf lbacsys ojvmsys olapsys wmsys sysbackup sysdg syskm sysrac sys$umf xs$null remote_scheduler_agent ggsys ggshareduser
    vecsys anonymous dbsfwuser dip dgpdb_int baasys pdbadmin sysman mgmt_view exfsys dmsys tsmsys flows_files
    pg_catalog information_schema pg_toast mysql performance_schema
""".split())

#: The databases an engine or its own services keep.
ENGINE_DATABASES: frozenset[str] = frozenset("master model msdb tempdb mssqlsystemresource postgres template0 template1".split())

#: SQL as the engines define it, where it is a compound word or stands where a name could: the rest of the language never comes
#: into question. What is not here and not printed by the product is taken for somebody's name.
_SQL_WORDS = frozenset("""
    all and any apply as asc between by case cast char check close cluster coalesce collate column commit connect constraint continue
    convert create cross current cursor database datetime datetime2 datetimeoffset deallocate decimal declare default delete deleted desc
    distinct dual else end escape except exec execute exists fetch first float for from full function go grant group having holdlock
    identity if in index inner insert inserted instead int bigint smallint tinyint integer intersect into is isnull join key last left
    len length like limit lock lower merge minus money natural nchar next nocount nolock nologging not null nullif number numeric nvarchar
    nvarchar2 varchar varchar2 of off offset on only open option or order outer output over partition percent pivot prepare primary
    print prior proc procedure public query raise raiserror readpast real recompile references replace return revoke right rollback
    row rowcount rowlock rownum rows schema select sequence set some statistics synonym sysdate systimestamp table tablock tablockx
    text then throw time timestamp to top tran transaction trigger trim truncate try union unique uniqueidentifier unpivot update
    updlock upper use using value values varbinary view waitfor when where while with within without work xlock xml
    row_number dense_rank last_value first_value cume_dist percent_rank percentile_cont percentile_disc string_agg string_split
    object_id object_name schema_name schema_id db_name db_id col_name col_length type_name user_name user_id suser_name suser_sname
    scope_identity ident_current app_name host_name host_id original_login session_user system_user current_user current_timestamp
    current_date current_time error_message error_number error_severity error_state error_line error_procedure xact_state xact_abort
    ansi_nulls ansi_warnings ansi_padding quoted_identifier arithabort concat_null_yields_null numeric_roundabort implicit_transactions
    lock_timeout deadlock_priority language_us try_convert try_cast try_parse json_value json_query json_modify openjson openrowset
    opendatasource openquery bulk_logged checksum_agg count_big grouping_id rowguidcol newsequentialid sql_variant hierarchyid
    getutcdate sysutcdatetime sysdatetime sysdatetimeoffset switchoffset todatetimeoffset at_time_zone date_bucket generate_series
    isolation read_committed read_uncommitted repeatable_read snapshot_isolation optimize_for unknown force_order maxdop max_dop
    fast_forward read_only forward_only scroll_locks local_fast_forward hash_join merge_join loop_join force_seek force_scan
    drop_existing sort_in_tempdb statistics_norecompute allow_row_locks allow_page_locks fill_factor pad_index ignore_dup_key
    data_compression online resumable max_duration wait_at_low_priority abort_after_wait
    to_char to_date to_number to_timestamp to_clob nvl nvl2 decode add_months months_between last_day next_day regexp_replace
    regexp_like regexp_substr regexp_instr regexp_count sys_context sys_guid sys_connect_by_path connect_by_root connect_by_isleaf
    connect_by_iscycle dbms_output dbms_job dbms_scheduler dbms_lob dbms_sql dbms_stats dbms_utility dbms_random utl_file utl_http
    pls_integer binary_integer first_rows all_rows index_desc no_merge use_nl use_hash full_outer grouping_sets
    date_trunc date_part make_interval array_agg jsonb_agg json_agg jsonb_build_object json_build_object row_to_json to_json to_jsonb
    jsonb_array_elements json_array_elements array_length array_to_string string_to_array split_part regexp_matches regexp_split_to_table
    setval nextval currval lastval group_concat find_in_set date_format str_to_date unix_timestamp from_unixtime last_insert_id
    on_error_stop datediff_big escape_squote escape_none escape_rbracket escape_dquote
""".split())

#: The jobs SQL Server makes itself: they stand in no list of objects.
_ENGINE_JOBS = frozenset({"syspolicy_purge_history", "ssis server maintenance job"})

#: What a statement says next is a name of this kind.
_SQL_NEXT = {"from": "table", "join": "table", "into": "table", "update": "table", "table": "table", "using": "table", "merge": "table",
             "apply": "function", "exec": "procedure", "execute": "procedure", "procedure": "procedure", "proc": "procedure",
             "view": "view", "trigger": "trigger", "function": "function", "index": "index", "constraint": "constraint", "use": "database",
             "references": "table", "synonym": "table"}

_SQL_TOKEN_RE = re.compile(
    r"(?P<note>--[^\n]*|/\*.*?(?:\*/|\Z))|(?P<text>'(?:[^']|'')*(?:'|\Z))|\[(?P<bracket>[^\]\n]{1,128})\]"
    r"|\"(?P<quoted>[^\"\n]{1,128})\"|(?P<variable>@{1,2}[A-Za-z_][A-Za-z0-9_$#]*)|(?P<temp>\#{1,2}" + _NAME + r")"
    r"|(?P<name>" + _NAME + r")|(?P<mark>[.(),;=])|(?P<other>\S)", re.DOTALL)

#: A field that holds one thing: ``(the key above it or "", the key)`` -> how it is read. ``""`` is any place.
FIELDS: dict[tuple[str, str], str] = {
    ("queries", "object"): "routine", ("queries", "text"): "sql", ("", "sql"): "sql", ("jobs", "command"): "sql",
    ("", "last_or_running_sql"): "sql", ("jobs", "name"): "job", ("", "segment"): "qualified", ("invalidObjects", "examples"): "qualified",
    ("", "sample"): "in_database", ("", "tablespace"): "tablespace", ("tablespaces", "name"): "tablespace",
    ("linkedServers", "name"): "host", ("", "container"): "label", ("files", "server"): "label", ("files", "host"): "label",
    ("lastRestore", "source"): "label", ("databaseUsers", "name"): "login", ("databases", "owners"): "login", ("files", "file"): "datafile",
    ("physicalFiles", "name"): "file_name", ("physicalFiles", "path"): "file_name", ("physicalFiles", "group"): "tablespace",
}

#: The kinds of right SECURITY_PRIVILEGED_ACCESS lists, as its items begin.
_RIGHTS = frozenset({"server_role", "server_permission", "impersonate", "role", "sys_privilege", "password_file", "attribute", "member"})

#: A metric's ``item`` that names an object, by the metric's code. Every other code's item is a measurement, a disk, a service.
ITEMS: dict[str, str] = {
    "DATABASE_CONSTRAINT_HEALTH": "constraint_item", "MAINTENANCE_INDEX_FRAGMENTATION": "index_item",
    "MAINTENANCE_STATISTICS_AGE": "index_item", "MAINTENANCE_INDEX_USAGE": "index_item", "INDEX_INVENTORY": "qualified",
    "TOP_SEGMENT_SIZE": "qualified", "TABLESPACE_FREE_SPACE": "tablespace", "SQL_AGENT_JOB_INVENTORY": "job",
    "SQL_AGENT_JOB_RUNTIME": "job", "BACKUP_JOB_STATUS": "job", "JOB_FAILED": "job", "SECURITY_CERTIFICATE_EXPIRY": "certificate_item",
    "POSTGRES_XID_OLDEST_TABLES": "table_item", "MAINTENANCE_HEAP_FRAGMENTATION": "heap_item",
}

#: ``key=value`` in a message a collector wrote.
MESSAGE_KEYS: dict[str, str] = {
    "table": "qualified", "index": "qualified", "segment": "qualified", "object": "routine", "procedure": "routine", "trigger": "trigger",
    "view": "view", "constraint": "constraint", "highest": "identity", "most_modified": "counted_table", "job": "job", "backup_job": "job",
    "tablespace": "tablespace", "examples": "qualified", "linked_server": "host", "applock_names": "locks", "database": "database", "db": "database", "cluster": "host",
}
_MESSAGE_RE = re.compile(rf"(?:^|[,;(\s])({'|'.join(MESSAGE_KEYS)})=([^,;=|]{{3,200}}?)(?=\s*(?:[,;)|]|$|\s[a-z_]+=))")

#: A value a statement compares with, of one word: ``WHEN 'Northwind'``. It is somebody's data - a customer, a brand, a person - and
#: is learned with its quotes, so the word itself is let be wherever else it stands.
_VALUE_RE = re.compile(r"'[^\W\d_]{3,}'")

#: A comment somebody wrote for people: two words of prose beside each other. Who wrote it stands in it as often as what it is for,
#: so the whole of it goes, markers and all. Code that is commented out is read for its names like any other.
_PROSE_RE = re.compile(r"(?<![\w@#.\[])[^\W\d_]{2,}[ :,]{1,3}[^\W\d_]{2,}(?![\w(.\]])")

#: Where code begins again behind a ``--`` whose line was folded into one.
_CODE_AGAIN_RE = re.compile(r"\b(?:select|insert|update|delete|declare|exec|execute|create|alter|merge|drop|truncate|begin|while|where|join)\b",
                            re.IGNORECASE)

#: A statement inside a message: it is the last thing the message says. ``command=UPDATE, wait_type=...`` is the verb of one.
_SAID_SQL_RE = re.compile(r"(?:^|[,;(\s])(?:command|sql|last_sql|last_or_running_sql)=(?!\w*(?:,|\Z))(.+)\Z", re.DOTALL)

#: The date a job puts in the name of a file: that name is a job's, made of the database's.
_DATED_RE = re.compile(r"\d{8}|\d{4}_\d{2}_\d{2}")

#: Where somebody put a backup, on a drive or a share. The folders are called by people, and so is a file that carries no date.
_BACKUP_PATH_RE = re.compile(r"(?:[A-Za-z]:|\\\\)[\\/][^\"'<>|:*?,;=\n]{3,240}?\.(?:bak|trn|dif)\b", re.IGNORECASE)

#: Dynamics AX makes a table in ``tempdb`` with the name of the server that asked in it: ``t18181<HOST>_217120_<32 digits>``.
_AX_TEMP_RE = re.compile(r"\bt\d+[A-Za-z][A-Za-z0-9-]*_\d+_[0-9A-F]{32}\b")

#: The columns of a page's own tables that name an object, by their heading.
COLUMNS: dict[str, str] = {"Index": "dotted", "Table": "dotted", "Object": "dotted", "Procedure": "routine", "Trigger": "trigger", "View": "view",
                           "Database": "restored", "Restore": "entry", "File": "entry"}

#: Whom a server refused: ``Login failed for user 'x'``, in the two languages these servers speak.
_REFUSED_RE = re.compile(r"(?:user|\u7528\u6237)\s+'([^'\s]{4,128})'", re.IGNORECASE)

#: What is nobody's word and still leads to its owner: a certificate's thumbprint is looked up in the public logs of certificates and
#: answers with the domain, and a domain's own number stands in every account of it.
_THUMBPRINT_RE = re.compile(r"\bcert:([0-9A-Fa-f]{40})\b")
_DOMAIN_SID_RE = re.compile(r"\bS-1-5-21-(\d+-\d+-\d+)(?=-|\b)")

#: The metric that lists a host's services, and where its message says what the service is called for people.
_SERVICES = "OS_SERVICE_INVENTORY"
_SHOWN_RE = re.compile(r"(?:^|,\s*)display_name=([^,]+)")

#: The ways to read a place where the whole value is the name, and the way says its kind.
_WHOLE = frozenset({"job", "tablespace", "trigger", "view", "constraint", "host"})

_TABLE_RE = re.compile(r"<table\b.*?</table>", re.DOTALL | re.IGNORECASE)
_ROW_RE = re.compile(r"<tr\b.*?</tr>", re.DOTALL | re.IGNORECASE)
_CELL_RE = re.compile(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", re.DOTALL | re.IGNORECASE)
_TAGS_RE = re.compile(r"<[^>]+>")
_CODE_RE = re.compile(r"<(script|style|svg)\b[^>]*>.*?</\1\s*>", re.DOTALL | re.IGNORECASE)


@dataclass
class Names:
    """What a capture names: each real name and its kind, and the names cut short, each with the one it was cut from."""

    kinds: dict[str, str] = field(default_factory=dict)
    cut: dict[str, str] = field(default_factory=dict)
    #: ``(the key, the whole text of its cell)`` -> how the cell is read. A shared folder is called ``HR`` or by a person's name as often
    #: as not: one plain word, which is let be wherever else it stands, and in this cell is somebody's.
    whole: dict[tuple[str, str], str] = field(default_factory=dict)

    def by_kind(self) -> dict[str, int]:
        found = collections.Counter(self.kinds.values())
        if self.cut:
            found["cut short"] = len(self.cut)
        if self.whole:
            found["cell of a shared folder"] = len(self.whole)
        return dict(sorted(found.items()))


#: The accounts and groups every Windows has: of no company.
_EVERY_WINDOWS = frozenset({
    "administrator", "administrators", "users", "guest", "guests", "everyone", "system", "interactive", "network", "domain users", "domain admins",
    "domain guests", "domain computers", "enterprise admins", "authenticated users", "creator owner", "network service", "local service", "power users",
    "backup operators", "iis_iusrs", "trustedinstaller"})
#: ``CORP\\Payroll write``: one right of a list, parted by semicolons.
_RIGHT_RE = re.compile(r"(?:([^;|\\]+)\\)?([^;|\\]+?)( (?:read|write|nothing))(?=\s*;|\s*$)")


def as_written(value: str) -> set[str]:
    """A text as it stands between the quotes of a page's JSON, in each way a writer may put it down."""
    written = {json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]}
    return written | {one.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e") for one in written}


def cell_replacements(key: str, value: str, written: str) -> dict[tuple[str, str], str]:
    """``(the key, the cell as it may stand)`` -> what is written in its place."""
    [made] = {json.dumps(written, ensure_ascii=False)[1:-1]}
    return {(key, one): made for one in as_written(value)}


def cell_made_up(how: str, value: str, *, name: Any, domain: Any, account: Any) -> str:
    """The cell with every name in it replaced: ``name`` makes a folder's, ``domain`` a machine's or a domain's, ``account`` a login's."""
    if how == "share":
        return name(value)
    if how == "path":
        head, *folders = re.split(r"([\\/]+)", value)
        return head + "".join(part if not part or part[0] in "\\/" else name(part) for part in folders)
    if how == "rights":
        def one(found: re.Match[str]) -> str:
            owner, who, right = found.group(1), found.group(2).strip(), found.group(3)
            lead = found.group(0)[:len(found.group(0)) - len(found.group(0).lstrip())]
            shown = who if who.casefold() in _EVERY_WINDOWS else account(who)
            built_in = owner is None or owner.strip().upper() in ("BUILTIN", "NT AUTHORITY", "NT SERVICE")
            return lead + (f"{owner.strip() if built_in else domain(owner.strip())}\\" if owner else "") + shown + right
        return _RIGHT_RE.sub(one, value)
    return re.sub(r"(?<=share:)[^:]+(?=:|$)", lambda found: name(found.group(0)), value)  # a change: share:<name>, share:<name>: what of it


def is_compound(name: str) -> bool:
    return bool(_COMPOUND_RE.search(name))


def documents(text: str, *, page: bool) -> Iterator[Any]:
    """The JSON a data file is, or every JSON value a page's scripts hold."""
    if not page:
        try:
            yield json.loads(text)
        except ValueError:
            return
        return
    decoder = json.JSONDecoder()
    last = 0
    for opened in re.finditer(r"[=(]\s*([\[{])", text):
        start = opened.start(1)
        if start < last:
            continue
        try:
            value, end = decoder.raw_decode(text, start)
        except ValueError:
            continue
        if isinstance(value, (dict, list)) and value:
            last = end
            yield value


def cells(text: str) -> Iterator[tuple[str, str]]:
    """``(heading, what the cell says)`` for every row of every table that is written out in a page."""
    for table in _TABLE_RE.findall(_CODE_RE.sub(" ", text)):
        headings: list[str] = []
        for row in _ROW_RE.findall(table):
            said = [html.unescape(_TAGS_RE.sub(" ", cell)).strip() for cell in _CELL_RE.findall(row)]
            if "<th" in row.lower():
                headings = said
                continue
            yield from zip(headings, said, strict=False)


class _Reader:
    """Reads the places above into one table of names."""

    def __init__(self, own: frozenset[str]) -> None:
        self.found = Names()
        self._own = own
        self._tails: list[str] = []
        self._datafiles: list[str] = []
        self._folders: list[str] = []

    # -- one name ------------------------------------------------------------------------------- #
    def add(self, name: str, kind: str) -> None:
        name = str(name or "").strip().strip('[]"`')
        if kind == "note":
            self.found.kinds[name] = kind
            return
        if kind == "value":
            if name.strip("'").casefold() not in self._own | _SQL_WORDS | sqlserver_objects():
                self.found.kinds[name] = kind
            return
        if len(name) < MIN_LENGTH or name.startswith("<") or not re.search(r"[A-Za-z]", name):
            return
        folded = name.casefold()
        if folded in self._own or folded in _SQL_WORDS or folded in _ENGINE_JOBS or folded in sqlserver_objects() \
                or _GENERATED_RE.match(name) or re.fullmatch(r"__\w+__", name):
            return
        # What a field says of a name is worth more than where it stood in some statement: anything there is a column at least.
        if self.found.kinds.get(name, "column") == "column":
            self.found.kinds[name] = _kind_by_form(name) or kind

    # -- the ways a place is read --------------------------------------------------------------- #
    def read(self, how: str, value: Any, *, width: int = 0) -> None:
        if isinstance(value, list):
            for one in value:
                self.read(how, one, width=width)
            return
        if not isinstance(value, str) or not value.strip():
            return
        if how in _WHOLE:
            self.add(value, how)
        else:
            getattr(self, "_" + how)(value.strip(), width)

    def _named(self, parts: list[str], kind: str) -> None:
        """The last part is the object; before it its table where it is an index's, its schema, its database."""
        parts = [part.strip('[]"` ') for part in parts if part.strip('[]"` ')]
        if not parts or any(part.casefold() in ENGINE_SCHEMAS for part in parts[:-1]) or parts[0].casefold() in ENGINE_DATABASES:
            return
        self.add(parts[-1], kind)
        before = parts[:-1]
        if kind in ("index", "constraint") and before:
            self.add(before.pop(), "table")
        if before:
            self.add(before.pop(), "schema")
        if before:
            self.add(before.pop(), "database")

    def _qualified(self, value: str, _width: int) -> None:
        for one in re.split(r"[,;|]\s*", value):
            parts = one.split("(")[0].strip().split(".")
            self._named(parts, _kind_by_form(parts[-1]) or "table")

    def _dotted(self, value: str, _width: int) -> None:
        """``db.schema.table.index``, where an index's own name may have dots in it; ``owner.table`` on Oracle."""
        parts = value.split()[0].split(".") if value.split() else []
        if len(parts) >= 4:
            self._named([*parts[:3], ".".join(parts[3:])], "index")
        elif len(parts) in (2, 3) and not re.fullmatch(r"[\d.]+", value):
            self._named(parts, _kind_by_form(parts[-1]) or "table")

    def _index_item(self, value: str, _width: int) -> None:
        database, _, rest = value.partition("\\")
        if rest and "::" not in value:
            self.add(database, "database")
            parts = re.sub(r"#p\d+$", "", rest).split(".")
            self._named([".".join(parts[:1]), ".".join(parts[1:2]), ".".join(parts[2:])] if len(parts) > 2 else parts, "index")

    def _heap_item(self, value: str, _width: int) -> None:
        database, _, rest = value.removeprefix("not_read:").partition("\\")
        if rest and "::" not in value:
            self._named([database, *rest.split(".", 1)], "table")

    def _constraint_item(self, value: str, _width: int) -> None:
        database, _, rest = value.partition("\\")
        if rest and "::" not in value:
            self.add(database, "database")
            self._named(rest.split("."), "constraint")

    def _table_item(self, value: str, _width: int) -> None:
        database, _, rest = value.partition(" :: ")
        if "." in rest:
            self._named([database, *rest.split(".")], "table")

    def _certificate_item(self, value: str, _width: int) -> None:
        if "\\" in value:
            self.add(value.rpartition("\\")[2], "certificate")

    def _in_database(self, value: str, _width: int) -> None:
        for one in value.split(" | "):
            parts = one.strip().split(".")
            if len(parts) > 1:
                self._named(parts, _kind_by_form(parts[-1]) or "procedure")

    def _identity(self, value: str, _width: int) -> None:
        """``IDENTITY schema.table.column (type``; a sequence of PostgreSQL is ``schema.sequence (type``."""
        said = re.match(r"(IDENTITY\s+)?([^\s(]+)\s*\(", value)
        parts = said.group(2).split(".") if said else []
        if said and not said.group(1):
            self._named(parts, "table")
            return
        if len(parts) >= 2:
            self.add(parts[-1], "column") if is_compound(parts[-1]) else None
            self._named(parts[:-1], "table")

    def _counted_table(self, value: str, _width: int) -> None:
        self._qualified(value.split("(")[0], 0)

    def _label(self, value: str, _width: int) -> None:
        """What somebody called a machine, a container; an address or a server's id is the inventory's to know."""
        if _NAME_RE.fullmatch(value) and is_compound(value):
            self.add(value, "host")

    def _locks(self, value: str, _width: int) -> None:
        """``PAYROLL X 0:[night-close]:(7ef61468)``: an application's lock carries the name the application gave it."""
        for name in re.findall(r":\[([^\]]+)\]:", value):
            self.add(name, "lock")

    def _database(self, value: str, _width: int) -> None:
        """One of a plain word is left to the scrub's own rules for such words: *Export* is in every page's prose."""
        if _NAME_RE.fullmatch(value) and is_compound(value) and value.casefold() not in ENGINE_DATABASES:
            self.add(value, "database")

    def _entry(self, value: str, _width: int) -> None:
        """A restore's own name in this tool's configuration, which may be gone from it: the history keeps it. A file has a date."""
        name = value.split()[0]
        if _NAME_RE.fullmatch(name) and is_compound(name) and not _DATED_RE.search(name):
            self.add(name, "entry")

    def service(self, name: str, message: str) -> None:
        """A service shown to people by its bare name is one no vendor described: somebody's own program. A plain word of small
        letters (``Netlogon``, ``Power``) is Windows', which does the same."""
        shown = _SHOWN_RE.search(message)
        if shown and shown.group(1).strip() == name and _NAME_RE.fullmatch(name) and (is_compound(name) or name.isupper()):
            self.add(name, "windows service")

    def accounts(self, said: str) -> None:
        """``CORP\\j.doe write; SRV\\svc_copy (12)``: each account of a list, and the domain or machine it is of."""
        for domain, name in re.findall(r"([A-Za-z0-9_.-]+)\\([^;|\\]+?)(?= (?:write|read|nothing|\(\d+\))|\s*(?:;|$))", said):
            if domain.upper() not in ("BUILTIN", "NT AUTHORITY", "NT SERVICE"):
                name = name.strip()
                if is_compound(name) or re.search(r"[.\d]", name):  # j.doe, svc2: a plain word is let be, as everywhere here
                    self.add(name, "credential")
                if is_compound(domain):
                    self.add(domain, "host")

    def holder(self, item: str) -> None:
        """The last name of a change to who holds a right, ``<kind of right>:<right>:<holder>``. Those who hold one now stand in a
        field of their own."""
        kind, _, rest = item.partition(":")
        if kind in _RIGHTS:
            self._login(rest.partition(":")[2].rpartition("\\")[2], 0)

    def _login(self, value: str, _width: int) -> None:
        if is_compound(value) and re.fullmatch(r"[A-Za-z0-9_.$-]+", value):
            self.add(value, "credential")

    def _restored(self, value: str, _width: int) -> None:
        """``SALES as SALES_R2``: the name a restore gave its copy, made of the database's and of where it came from."""
        copied = re.fullmatch(r"\S+ as (\S+?)[.;,]?(?:\s.*)?", value, re.DOTALL)
        if copied and is_compound(copied.group(1)):
            self.add(copied.group(1), "database")

    def _datafile(self, value: str, _width: int) -> None:
        self._datafiles.append(re.split(r"[\\/]", value)[-1].rpartition(".")[0])

    def _file_name(self, value: str, _width: int) -> None:
        """A database's file is named after it as often as not, by whoever made it: ``SALES_ARCHIVE_2.ndf``, and so is a folder
        it lies in. A plain word is left, as a database's is."""
        *folders, name = re.split(r"[\\/]+", value)
        self._database(name.partition(".")[0], 0)
        self._folders += [one for one in folders if _NAME_RE.fullmatch(one) and is_compound(one) and not _DATED_RE.search(one)]

    def _routine(self, value: str, _width: int) -> None:
        self._named(value.rstrip("_").split("."), _kind_by_form(value.split(".")[-1]) or "procedure")

    def _sql(self, value: str, width: int) -> None:
        tail = re.search(_NAME + r"\Z", value) if width and len(value) >= width - 1 else None
        if tail:
            *_, last = _SQL_TOKEN_RE.finditer(value)
            if last.lastgroup == "note" and _comment(last.group("note")) == last.group("note"):
                tail = None  # The end of a comment goes with the comment.
        for name, kind in read_sql(value[:tail.start()] if tail else value):
            self.add(name, kind)
        if tail:
            self._tails.append(tail.group(0))

    def statement(self, text: str) -> None:
        """SQL in a message, which is cut at a width no field tells: a name at its very end may be the beginning of one."""
        self._sql(text, width=1)

    # -- the whole capture ----------------------------------------------------------------------- #
    def form(self, text: str) -> None:
        for match in _FORM_RE.finditer(text):
            self.add(match.group(0), "procedure")
        for login in _REFUSED_RE.findall(text):
            self._login(login, 0)
        for path in _BACKUP_PATH_RE.findall(text):
            for part in re.split(r"[\\/]+", path)[1:]:
                name = re.sub(r"\.(?:bak|trn|dif)\Z", "", part, flags=re.IGNORECASE)
                if _NAME_RE.fullmatch(name) and is_compound(name) and not _DATED_RE.search(name):
                    self._folders.append(name)
        for name in _AX_TEMP_RE.findall(text):
            self.add(name, "table")
        for found, kind in ((_THUMBPRINT_RE, "thumbprint"), (_DOMAIN_SID_RE, "domain sid")):
            for number in found.findall(text):
                self.found.kinds[number] = kind

    def datafiles(self) -> None:
        """Oracle's ``PAY_TS02.DBF``, a file of the tablespace ``PAY_TS``. Any other file's name is the engine's habit, or a database's."""
        spaces = {name.casefold() for name, kind in self.found.kinds.items() if kind == "tablespace"}
        for name in self._datafiles:
            if re.sub(r"\d+\Z", "", name).casefold() in spaces:
                self.add(name, "tablespace")

    def folders(self) -> None:
        """After everything else: a folder of backups is called by its database more often than not, and that is what it is then."""
        known = {name.casefold() for name in self.found.kinds}
        for name in self._folders:
            if name.casefold() not in known:
                self.add(name, "folder")

    def cut_names(self) -> None:
        """What stands at the end of a field's width may be the beginning of a name: of the shortest known one it begins, or, where
        none is known, of one that was only ever seen cut."""
        known = sorted(self.found.kinds, key=lambda name: (name.casefold(), name))
        folded = [name.casefold() for name in known]
        for tail in dict.fromkeys(self._tails):
            start = tail.casefold()
            at = bisect.bisect_left(folded, start)
            if len(tail) < MIN_LENGTH or start in self._own or start in _SQL_WORDS or (at < len(folded) and folded[at] == start):
                continue
            whole = min(itertools.takewhile(lambda name: name.casefold().startswith(start), known[at:]), key=len, default="")
            if whole:
                self.found.cut[tail] = whole
            elif is_compound(tail):
                self.add(tail, _kind_by_form(tail) or "column")


def _kind_by_form(name: str) -> str:
    for form, kind in FORMS:
        if re.match(form, name, re.IGNORECASE):
            return kind
    return ""


def _comment(said: str) -> str:
    """As much of a comment as is prose, from its marker on; nothing where it is code that was commented out."""
    again = _CODE_AGAIN_RE.search(said) if said.startswith("--") else None
    prose = said[:again.start()] if again else said
    return prose if _PROSE_RE.search(prose) else ""


def read_sql(text: str) -> Iterator[tuple[str, str]]:
    """``(name, kind)`` for what one piece of SQL names - whole, or cut where a field ended.

    What stands where the grammar wants an object is one, whatever it looks like. Anything else is a name only if it is built
    of more than one word: a column, a variable, a value between quotes, a word of a comment. ``status`` and ``qty`` in a
    statement say nothing about whose it is.
    """
    tokens = [(match.lastgroup, match.group(match.lastgroup)) for match in _SQL_TOKEN_RE.finditer(text) if match.lastgroup]
    wanted = ""
    at = 0
    while at < len(tokens):
        group, said = tokens[at]
        if group == "text" and _VALUE_RE.fullmatch(said) and not is_compound(said):
            yield said, "value"
            at += 1
            continue
        if group == "note":
            prose = _comment(said)
            if prose:
                yield prose.rstrip(), "note"
                said = said[len(prose):]
        if group in ("note", "text"):
            for name in _NAME_RE.findall(said):
                if is_compound(name) and not _ALIAS_RE.fullmatch(name):
                    yield name, _kind_by_form(name) or "column"
            at += 1
            continue
        if group in ("variable", "temp"):
            bare = said.lstrip("@#")
            if is_compound(bare):
                yield bare, "column" if group == "variable" else "table"
            wanted, at = "", at + 1
            continue
        if group not in ("name", "bracket", "quoted"):
            wanted, at = "", at + 1
            continue
        word = said.casefold()
        if group == "name" and word in _SQL_NEXT and not (at and tokens[at - 1][1] == "."):
            wanted, at = _SQL_NEXT[word], at + 1
            continue
        chain = [said]
        at += 1
        while at + 1 < len(tokens) and tokens[at][1] == "." and tokens[at + 1][0] in ("name", "bracket", "quoted"):
            chain.append(tokens[at + 1][1])
            at += 2
        called = at < len(tokens) and tokens[at][1] == "("
        if len(chain) > 1 and any(part.casefold() in ENGINE_SCHEMAS or part.casefold() in ENGINE_DATABASES for part in chain[:-1]):
            wanted = ""
            continue
        if wanted and chain[0].casefold() not in _SQL_WORDS:
            kinds = [wanted, "schema", "database"]
            for part, kind in zip(reversed(chain), kinds, strict=False):
                yield part, _kind_by_form(part) or kind
            wanted = ""
            continue
        last = chain[-1]
        if called and (len(chain) > 1 or is_compound(last)):
            yield last, _kind_by_form(last) or "function"
            if len(chain) > 1:
                yield chain[-2], "schema"
        elif is_compound(last) and not _ALIAS_RE.fullmatch(last):
            yield last, _kind_by_form(last) or "column"
        for part in chain[:-1]:
            if is_compound(part) and not _ALIAS_RE.fullmatch(part):
                yield part, _kind_by_form(part) or "table"
        if group == "name" and word in _SQL_WORDS:
            wanted = wanted if word in ("top", "only", "distinct", "statistics") else ""


def _walk(value: Any, above: str = "", code: str = "") -> Iterator[tuple[str, str, Any, str]]:
    """``(the key above, the key, the value, the record's metric code)`` for every field of a document, and every record whole before
    its fields, under the key ``""``."""
    if isinstance(value, dict):
        code = str(value.get("code") or code)
        yield above, "", value, code
        for key, one in value.items():
            yield above, str(key), one, code
            if isinstance(one, (dict, list)):
                yield from _walk(one, str(key), code)
    elif isinstance(value, list):
        for one in value:
            if isinstance(one, (dict, list)):
                yield from _walk(one, above, code)


def learn(sources: Iterable[tuple[bool, str]], *, own: frozenset[str]) -> Names:
    """Every name of a user's object in a capture. ``sources``: ``(is it a page, its text)`` for each file; ``own``: the words the
    product prints, casefolded, which are nobody's."""
    reader = _Reader(own)
    fields: list[tuple[str, Any, tuple[str, str]]] = []
    lengths: dict[tuple[str, str], collections.Counter[int]] = collections.defaultdict(collections.Counter)
    for page, text in sources:
        for document in documents(text, page=page):
            for above, key, value, code in _walk(document):
                if key == "":
                    if code == _SERVICES:
                        reader.service(str(value.get("item") or ""), str(value.get("message") or ""))
                    elif "display_name" in value:  # a row of the page's own table of services
                        reader.service(str(value.get("item") or ""), f"display_name={value['display_name']}, ")
                    elif "when_it_stops" in value:  # a row of the page's own table of containers
                        reader.read("label", str(value.get("name") or ""))
                        reader.read("label", re.split(r"[:@]", str(value.get("image") or "").rpartition("/")[2])[0])
                    elif "through_the_share" in value or "names_no_account_has" in value:  # a shared folder, a failed logon
                        reader.accounts(" ; ".join(str(value.get(name) or "") for name in ("through_the_share", "anyone_in_the_folder", "account")))
                        reader.read("file_name", str(value.get("path") or ""))
                        reader.read("label", str(value.get("share") or ""))
                        for cell, how in (("share", "share"), ("path", "path"), ("through_the_share", "rights"), ("anyone_in_the_folder", "rights")):
                            if value.get("share") and str(value.get(cell) or "").strip():
                                reader.found.whole[cell, str(value[cell])] = how
                    elif above == "changes" and str(value.get("item") or "").startswith("share:"):
                        for cell in ("item", "said"):
                            if "share:" in str(value.get(cell) or ""):
                                reader.found.whole[cell, str(value[cell])] = "change"
                    elif above == "changes":  # server_role:sysadmin:<login>: who was given a right, and may hold it no more
                        reader.holder(str(value.get("item") or ""))
                    continue
                how = FIELDS.get((above, key)) or FIELDS.get(("", key))
                if how:
                    fields.append((how, value, (above, key)))
                    if isinstance(value, str):
                        lengths[above, key][len(value)] += 1
                elif key == "item" and code in ITEMS and isinstance(value, str):
                    reader.read(ITEMS[code], value)
                if isinstance(value, str):
                    for name, said in _MESSAGE_RE.findall(value):
                        reader.read(MESSAGE_KEYS[name], said)
                    if statement := _SAID_SQL_RE.search(value):
                        reader.statement(statement.group(1))
                    reader.form(value)
        if page:
            for heading, said in cells(text):
                if heading in COLUMNS:
                    reader.read(COLUMNS[heading], said)
                reader.form(said)
            reader.form(html.unescape(_TAGS_RE.sub(" ", _CODE_RE.sub(" ", text))))
    for how, value, place in fields:
        seen = lengths[place]
        longest = max(seen, default=0)
        # Cut by its width: the longest there is, and not one of a kind.
        reader.read(how, value, width=longest if sum(count for length, count in seen.items() if length >= longest - 1) >= 3 else 0)
    reader.datafiles()
    reader.folders()
    reader.cut_names()
    return reader.found


# --------------------------------------------------------------------------- #
# After the build
# --------------------------------------------------------------------------- #
def _said(text: str) -> str:
    """A file as it is read by a person: the escapes of its JSON and its markup undone."""
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda found: chr(int(found.group(1), 16)), text)
    return html.unescape(text.replace("\\\\", "\\").replace('\\"', '"').replace("\\/", "/"))


def tokens_of(texts: Iterable[str]) -> set[str]:
    return {name.casefold() for text in texts for name in _NAME_RE.findall(_said(text))}


def left_in(folder: str | Path, names: Names, *, capture: set[str], own: frozenset[str]) -> list[str]:
    """The real names that still stand in the written pages. Empty means none does.

    Two questions, and the second does not trust the reading that answered the first: is any name the capture was found to
    hold there; and is there any name of a form an object is known by (:data:`FORMS`) that the capture has too, is not the
    engine's and not the product's. ``capture`` is every word of the pages it was made from.
    """
    single = {name.casefold(): name for name in (*names.kinds, *names.cut) if _NAME_RE.fullmatch(name) and is_compound(name)}
    # A database's name and a machine's are written into longer ones - `PAYROLL_Prod_LOG_20260916.trn` - so they are looked for there.
    phrases = {name.casefold(): name for name, kind in names.kinds.items()
               if not _NAME_RE.fullmatch(name) or kind in ("database", "host") and is_compound(name)}
    phrase = re.compile(r"(?:(?<![A-Za-z0-9])|(?='))(?:" + trie_regex.alternation(phrases) + r")(?![A-Za-z0-9])", re.IGNORECASE) if phrases else None
    # A cell nothing in it was a name of - `BUILTIN\\Users read` - stands as it was.
    cells_of_shares = {value: [f'"{key}":{space}"{one}"' for one in as_written(value) for space in ("", " ")] for (key, value), how in names.whole.items()
                       if cell_made_up(how, value, name=lambda _: "", domain=lambda _: "", account=lambda _: "") != value}
    found: set[str] = set()
    for path in sorted(Path(folder).rglob("*")):
        if not path.is_file():
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        found.update(value for value, fragments in cells_of_shares.items() if any(one in raw for one in fragments))
        text = _said(path.name + "\n" + raw)
        for word in set(_NAME_RE.findall(text)):
            folded = word.casefold()
            if folded in single:
                found.add(single[folded])
            elif folded in capture and _FORM_RE.fullmatch(word) and folded not in own and folded not in sqlserver_objects() \
                    and not _GENERATED_RE.match(word):
                found.add(word)
        if phrase is not None:
            found.update(phrases[match.group(0).casefold()] for match in phrase.finditer(text))
    return sorted(found)


@functools.lru_cache(maxsize=1)
def engine_words() -> frozenset[str]:
    """The words that are an engine's, whoever writes them."""
    return _SQL_WORDS | sqlserver_objects() | ENGINE_SCHEMAS | ENGINE_DATABASES
