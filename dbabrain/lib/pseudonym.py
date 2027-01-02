"""Stable fake names for a real estate's identifiers, so a real page can be shown to strangers.

Pure. The caller decides *which* strings are identifiers — from the operator's own configuration and
store, never from a pattern — and this module decides *what each one becomes*.

Three properties, and every one of them is what makes the output usable rather than merely scrubbed:

* **Stable.** The same real name yields the same fake name on every page and on every day of the
  window. A showcase where `SALESDB` is one thing on Monday's inventory page and another on
  Tuesday's index page is not a record of an estate, it is noise.
* **Shaped like the original.** `PAYROLL_Prod` becomes another `<Word>_Prod`, a `server_id` keeps its
  `ORG-ADDRESS-ENGINE-PORT` construction, an index keeps its `IX_` prefix. The point of publishing
  real pages is that they read like real pages; a column of `db_1`, `db_2` teaches nothing about
  what the tool shows.
* **Safe by construction, not by hope.** Every fake address comes from RFC 5737 documentation
  ranges, which can never be a real machine, and every fake host name is under RFC 2606
  `example.com`. Those are exactly the strings `identifier_scan.ALWAYS_ALLOWED` permits, so the
  output of this module is verifiable by the checker that already exists - and the caller is
  expected to run it and refuse to publish anything it flags.

The mapping is derived by hashing, not by a counter, so it does not depend on the order terms were
discovered in: two runs a week apart over a changed estate still agree about the machines they share.
It is deliberately **not** reversible - there is no key and no table written out. A showcase that
could be turned back into the estate would be the estate.
"""

from __future__ import annotations

import hashlib
import re
import string
from collections.abc import Iterable
from typing import Any

from dbabrain.lib import errors, trie_regex

#: RFC 5737. Reserved for documentation, so a fake address can never route to a real machine, and
#: `identifier_scan` already allows all three in every spelling.
DOC_NETWORKS: tuple[str, ...] = ("192.0.2", "198.51.100", "203.0.113")

#: RFC 2606. Same guarantee for anything that looks like a host or a domain.
DOC_DOMAIN = "example.com"

#: The organisation prefix every fake `server_id` carries. Short, obviously not a company.
ORG = "ACME"

#: Word pools. Deliberately dull and business-shaped: a showcase page has to look like somebody's
#: estate, and whimsical names read as a toy. Sized past the largest estate measured (22 databases,
#: ~90 tables on one page) so collisions are rare rather than merely unlikely.
_SUBJECTS: tuple[str, ...] = (
    "Sales", "Orders", "Billing", "Ledger", "Payroll", "Staffing", "Roster", "Shift",
    "Invoice", "Customer", "Supplier", "Catalog", "Pricing", "Shipment", "Warehouse",
    "Booking", "Contract", "Claim", "Policy", "Ticket", "Asset", "Meter", "Route",
    "Batch", "Reconcile", "Settlement", "Forecast", "Quota", "Territory", "Campaign",
)
_QUALIFIERS: tuple[str, ...] = (
    "Header", "Detail", "Line", "Entry", "History", "Summary", "Daily", "Monthly",
    "Audit", "Archive", "Staging", "Queue", "Log", "Snapshot", "Result", "Status",
)
_SCHEMAS: tuple[str, ...] = (
    "dbo", "sales", "billing", "ops", "hr", "core", "staging", "report", "audit", "ref",
)
_ENV_SUFFIXES: tuple[str, ...] = ("Prod", "Test", "Stg", "Dev", "UAT", "BK")


def _digest(term: str, salt: str = "") -> int:
    """A stable integer for one term. Order-independent, so two runs agree."""
    return int.from_bytes(
        hashlib.sha256(f"{salt}:{term.casefold()}".encode()).digest()[:8], "big")


def _pick(pool: tuple[str, ...], term: str, salt: str = "", attempt: int = 0) -> str:
    """``attempt`` is the next pick for a term whose first one may not be used - see :meth:`Mapping.add`."""
    return pool[_digest(term, f"{salt}{attempt or ''}") % len(pool)]


#: How many picks are tried before a number is put behind one: about as many as there are pairs of a subject and a qualifier.
_PICKS = 480


def _numbered(name: str, attempt: int) -> str:
    return name if attempt < _PICKS else f"{name}{attempt - _PICKS + 2}"


#: The hosts of one documentation network: 1 to 254.
_HOSTS = 254

#: Every made-up address there is.
ADDRESSES = len(DOC_NETWORKS) * _HOSTS


def address(term: str, *, attempt: int = 0) -> str:
    """A documentation-range address, stable per real address.

    The last octet avoids 0 and 255 so the result is a plausible host rather than a network or a
    broadcast address - a reader who knows subnets should not be distracted by an impossible one.
    ``attempt`` is the next address for a machine whose first one another machine already holds - see
    :meth:`Mapping.add`.
    """
    value = _digest(term, "addr")
    place = (value % len(DOC_NETWORKS)) * _HOSTS + (value >> 8) % _HOSTS
    network, host = divmod((place + attempt) % ADDRESSES, _HOSTS)
    return f"{DOC_NETWORKS[network]}.{host + 1}"


def hostname(term: str) -> str:
    """A host name under the reserved documentation domain, or a bare label if the original was."""
    label = f"host-{_digest(term, 'host') % 900 + 100}"
    return label if "." not in term else f"{label}.{DOC_DOMAIN}"


def server_id(term: str, *, address_of=None) -> str:
    """A `server_id`, keeping the shape `ORG-ADDRESS-ENGINE-PORT` where the original had it.

    The address inside is mapped through the **same** function the dotted form uses, so
    `192.0.2.10` and `ACME-192-0-2-10-MSSQL-1433` stay recognisably one machine on the page. That
    is not cosmetic: the whole value of a real page is that a reader can follow one server across
    the inventory, the metrics page and the index report.
    """
    parts = term.split("-")
    rebuilt: list[str] = [ORG]
    index = 0
    while index < len(parts):
        # An address inside a server_id is four numeric parts joined by the same separator.
        window = parts[index:index + 4]
        if len(window) == 4 and all(part.isdigit() for part in window):
            dotted = ".".join(window)
            mapped = (address_of or address)(dotted)
            rebuilt.append(mapped.replace(".", "-"))
            index += 4
            continue
        # The leading part is the organisation label, and :data:`ORG` has already replaced it.
        # This used to keep it whenever it was not purely alphabetic, which let a real prefix
        # through the moment it carried a digit - `ORG1-192-0-2-15-MSSQL25-1433` came back as
        # `ACME-ORG1-192-0-2-15-...`, the estate's own label in front of the fake one.
        if index > 0:
            rebuilt.append(parts[index])
        index += 1
    # A server_id that carried no address still has to change, or the organisation half leaks.
    if len(rebuilt) == 1:
        rebuilt.append(f"NODE-{_digest(term, 'node') % 900 + 100}")
    return "-".join(rebuilt)


def database(term: str, *, attempt: int = 0) -> str:
    """A database name, keeping an environment suffix when the original carried one.

    ``attempt`` is the next pick for a term whose first one another database already holds - see
    :meth:`Mapping.add`. Past the pool, the subject carries the attempt as a number."""
    subject = _pick(_SUBJECTS, term, "db" if not attempt else f"db{attempt}").upper()
    if attempt >= len(_SUBJECTS):
        subject = f"{subject}{attempt - len(_SUBJECTS) + 2}"
    for suffix in _ENV_SUFFIXES:
        if term.casefold().endswith(suffix.casefold()):
            separator = "_" if "_" in term else ""
            return f"{subject}{separator}{suffix}"
    return subject


def schema(term: str) -> str:
    """A schema name. `dbo` and `public` are the engine's own and are left alone by the caller."""
    return _pick(_SCHEMAS, term, "schema")


def table(term: str, *, attempt: int = 0) -> str:
    """A table name, in the two-or-three word shape real application tables have."""
    subject = _pick(_SUBJECTS, term, "table", attempt)
    qualifier = _pick(_QUALIFIERS, term, "tableq", attempt)
    return _numbered(f"{subject}{qualifier}", attempt)


#: What the last word of a column says is the same on every estate, and is what a reader needs of it.
_COLUMN_ENDINGS = ("Id", "Key", "Date", "Time", "Code", "Name", "No", "Qty", "Count", "Flag", "Type", "Status", "By", "At", "Hour",
                   "Day", "Month", "Year", "Desc", "Total", "Number", "Size", "Rate", "Note")


def column(term: str, *, attempt: int = 0) -> str:
    """A column, a variable, a value of a statement - written the way the original is, its generic last word kept."""
    text = str(term or "")
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", text) or [text]
    ending = next((known for known in _COLUMN_ENDINGS if len(words) > 1 and words[-1].casefold() == known.casefold()), "")
    made = [_pick(_SUBJECTS, text, "col", attempt), *([_pick(_QUALIFIERS, text, "colq", attempt)] if len(words) > 2 or not ending else []),
            *([ending] if ending else [])]
    if attempt >= _PICKS:
        made.append(str(attempt - _PICKS + 2))
    if "_" in text.strip("_"):
        joined = "_".join(made)
        return joined.upper() if text.isupper() else joined.lower() if text.islower() else joined
    joined = "".join(made)
    return joined[:1].lower() + joined[1:] if text[:1].islower() else joined


def index(term: str, *, table_of=None, attempt: int = 0) -> str:
    """An index name, keeping the prefix that says what kind of index it is.

    `PK_`, `UQ_`, `IX_`, `FK_` are a convention every SQL Server estate uses and a reader of the
    page relies on: an index report where nothing says which row is a primary key has lost the one
    distinction that decides whether it may be dropped.
    """
    text = str(term or "")
    body = _numbered(f"{_pick(_SUBJECTS, text, 'ix', attempt)}{_pick(_QUALIFIERS, text, 'ixq', attempt)}", attempt)
    for prefix in ("PK_", "UQ_", "UX_", "IX_", "NCI_", "CI_", "FK_", "AK_"):
        if text.upper().startswith(prefix):
            return f"{prefix}{body}"
    return f"IX_{body}"


def constraint(term: str, *, attempt: int = 0) -> str:
    """A constraint, keeping what it constrains: ``FK_``, ``CK_``, ``DF_``."""
    text = str(term or "")
    prefix = next((known for known in ("FK_", "CK_", "DF_", "UQ_", "PK_") if text.upper().startswith(known)), "CK_")
    return prefix + index(text, attempt=attempt).partition("_")[2]


def _routine(term: str, attempt: int, prefixes: tuple[str, ...]) -> str:
    """``<prefix><Subject>_<Qualifier>``: the prefix the original has, or the first of the kind's own."""
    text = str(term or "")
    prefix = next((text[:len(known)] for known in prefixes if text.lower().startswith(known)), prefixes[0])
    return _numbered(f"{prefix}{_pick(_SUBJECTS, text, 'proc', attempt)}_{_pick(_QUALIFIERS, text, 'procq', attempt)}", attempt)


def procedure(term: str, *, attempt: int = 0) -> str:
    """A routine name, keeping the prefix that says it is one.

    Same reasoning as :func:`index`: `usp_` and `sp_` are a convention a reader of the page uses to
    tell a procedure from a table at a glance, and a showcase that loses it reads as a different
    product. The rest is replaced - a routine called `usp_CancelBooking_ByCustomer` says
    what somebody's business does, in their own language.
    """
    return _routine(term, attempt, ("usp_", "sp_", "xp_", "fn_", "udf_", "proc_", "prc_"))


def function(term: str, *, attempt: int = 0) -> str:
    return _routine(term, attempt, ("fn_", "ufn_", "udf_"))


def view(term: str, *, attempt: int = 0) -> str:
    return _routine(term, attempt, ("vw_", "uvw_", "view_"))


def trigger(term: str, *, attempt: int = 0) -> str:
    return _routine(term, attempt, ("trg_", "tgr_", "tr_"))


def job(term: str, *, attempt: int = 0) -> str:
    """A scheduled job. Its name is a sentence as often as an identifier; one shape is enough for a reader of the page."""
    return _routine(term, attempt, ("job_",)).replace("job_", "Job_")


def certificate(term: str, *, attempt: int = 0) -> str:
    return _routine(term, attempt, ("cert_",)).upper()


def tablespace(term: str, *, attempt: int = 0) -> str:
    return _numbered(f"{_pick(_SUBJECTS, str(term or ''), 'ts', attempt).upper()}_TS", attempt)


def lock(term: str, *, attempt: int = 0) -> str:
    """The name an application gives a lock of its own."""
    return _numbered(f"{_pick(_SUBJECTS, str(term or ''), 'lock', attempt)}-{_pick(_QUALIFIERS, str(term or ''), 'lockq', attempt)}-lock".lower(), attempt)


def note(term: str) -> str:
    """A comment of a statement. What it said is not told, that there was one is."""
    return "/* a note */" if str(term or "").startswith("/*") else "-- a note"


def value(term: str, *, attempt: int = 0) -> str:
    """A value between its quotes, in the case it was written in."""
    word = str(term or "").strip("'")
    made = _numbered(_pick(_SUBJECTS, word, "value", attempt), attempt)
    return f"'{made.upper() if word.isupper() else made.lower() if word.islower() else made}'"


def folder(term: str, *, attempt: int = 0) -> str:
    """A folder or a file somebody keeps backups in."""
    return _numbered(f"{_pick(_SUBJECTS, str(term or ''), 'dir', attempt)}{_pick(_QUALIFIERS, str(term or ''), 'dirq', attempt)}_Backup", attempt)


def share(term: str, *, attempt: int = 0) -> str:
    """A folder a host shares, called after a team, a person or what lies in it."""
    return _numbered(f"{_pick(_SUBJECTS, str(term or ''), 'share', attempt)}{_pick(_QUALIFIERS, str(term or ''), 'shareq', attempt)}", attempt)


def entry(term: str, *, attempt: int = 0) -> str:
    """What a restore is called in the configuration of this tool."""
    made = f"{_pick(_SUBJECTS, str(term or ''), 'entry', attempt)}_{_pick(_QUALIFIERS, str(term or ''), 'entryq', attempt)}"
    return _numbered(f"{ORG}_{made}_RESTORE".upper(), attempt)


def windows_service(term: str, *, attempt: int = 0) -> str:
    return _numbered(f"{_pick(_SUBJECTS, str(term or ''), 'svc', attempt)}{_pick(_QUALIFIERS, str(term or ''), 'svcq', attempt)}Service", attempt)


def thumbprint(term: str) -> str:
    """A certificate's SHA-1, of the same length and of no certificate."""
    return hashlib.sha256(f"thumbprint:{term.casefold()}".encode()).hexdigest()[:40].upper()


def domain_sid(term: str) -> str:
    """The three numbers that say which Windows domain an account is of."""
    return "-".join(str(_digest(term, f"sid{place}") % 4_000_000_000 + 100_000_000) for place in range(3))


def person(term: str) -> str:
    """A Telegram display name or username. People are the one term kind with no shape to keep."""
    return f"operator{_digest(term, 'person') % 90 + 10}"


def credential(term: str) -> str:
    """A credential or secret ref. Kept SHOUTY, because that is how every ref in the estate reads."""
    return f"CRED_{_digest(term, 'cred') % 9000 + 1000}"


#: An address, dotted or written into a `server_id`/secret ref with the separator that file uses.
_ADDRESS_SHAPE = re.compile(r"^(?:\d{1,3}[._-]){3}\d{1,3}$")


def inventory(term: str, *, address_of=None) -> str:
    """Anything `db_instances.json` names, rendered by **shape** rather than by field.

    `identifier_scan.collect_identifiers` reports the whole inventory under one kind, because it
    harvests values and does not model what each field means. Left to fall through to
    :func:`generic`, that made every address, host and `server_id` on a showcase page read
    `redacted4187` — and a showcase whose addresses are not addresses documents nothing, which is
    the one failure this module's docstring promises it does not have.

    The shapes are unambiguous and this project wrote all three: four numeric parts joined by one
    separator is an address; a hyphenated value carrying one is a `server_id`; anything else is a
    host name.
    """
    text = str(term or "").strip()
    if _ADDRESS_SHAPE.match(text):
        return (address_of or address)(text.replace("-", ".").replace("_", "."))
    if "-" in text and any(part.isdigit() for part in text.split("-")):
        return server_id(text, address_of=address_of)
    return hostname(text)


#: Which function renders each kind `identifier_scan.collect_identifiers` reports. A kind with no
#: entry falls back to `generic`, which is safe but shapeless — see `Mapping.unmapped_kinds`.
BY_KIND = {
    "address": address,
    # Everything `collect_identifiers` harvests out of the inventory arrives under this one kind.
    "inventory": inventory,
    "ip": address,
    "host": hostname,
    "hostname": hostname,
    "server_id": server_id,
    "database": database,
    "db_name": database,
    "service": database,
    "schema": schema,
    "table": table,
    "index": index,
    "procedure": procedure,
    "routine": procedure,
    "function": function,
    "view": view,
    "trigger": trigger,
    "constraint": constraint,
    "column": column,
    "job": job,
    "certificate": certificate,
    "tablespace": tablespace,
    "lock": lock,
    "windows service": windows_service,
    "folder": folder,
    "share": share,
    "value": value,
    "note": note,
    "entry": entry,
    "thumbprint": thumbprint,
    "domain sid": domain_sid,
    "credential": credential,
    "credential_name": credential,
    "secret_ref": credential,
    "person": person,
    "telegram_user": person,
    "telegram_group": person,
}


#: The kinds whose made-up name is picked again when the first pick may not be used.
_PICKED = frozenset({table, index, procedure, function, view, trigger, constraint, column, job, certificate, tablespace, lock, windows_service, folder, share, entry, value})

#: Of those, the ones no two names of may share: a page lists them beside one another, and two procedures under one name read as
#: one that ran twice. Tables and indexes come by the ten thousand and repeat, as they do across the databases of a real estate.
_UNSHARED = frozenset({procedure, function, view, trigger, job, certificate, tablespace, lock, windows_service, folder, share, entry})


def generic(term: str) -> str:
    """The fallback: recognisably fake, and it does not pretend to keep a shape it never knew."""
    return f"redacted{_digest(term, 'generic') % 9000 + 1000}"


def replacement(term: str, kind: str, *, address_of=None) -> str:
    """One fake name for one real term of one kind. ``address_of`` gives the address wherever the term carries one."""
    render = BY_KIND.get(str(kind or "").strip().lower(), generic)
    if render is address:
        return (address_of or address)(term)
    if render in (server_id, inventory):
        return render(term, address_of=address_of)
    if render is index:
        return index(term)
    return render(term)


class Mapping:
    """Real term -> fake term, with the replacement order that makes a rewrite correct.

    **Longest first, always.** `PAYROLL` is a substring of `PAYROLL_Prod`; replacing the short one first
    leaves `<fake>_Prod` behind, which is both wrong and a partial leak of the original. The same
    trap caught this project once already, in the opposite direction: a four-letter database code
    was replaced and its sibling was not.
    """

    def __init__(self, terms: dict[str, str] | None = None, *, avoid: Iterable[str] = ()) -> None:
        #: Names no made-up one may be: the real ones. ``SalesDetail`` is a likely name for a table of anybody's.
        self._avoid: frozenset[str] = frozenset(str(name).casefold() for name in avoid)
        #: Each made-up name of a kind that shares none -> the real one that holds it, both casefolded.
        self._held: dict[str, str] = {}
        self._map: dict[str, str] = {}
        #: Terms that must not match inside a longer number - see :meth:`add_pair`.
        self._bounded: set[str] = set()
        #: Terms to rewrite **wherever they appear**, including inside a longer name - see
        #: :meth:`add`. What the operator names by hand is not a guess that needs a word boundary.
        self._loose: set[str] = set()
        #: The words of the product's own prose, casefolded, and those of them that were met with a term inside - see
        #: :meth:`keep_words`.
        self._words: frozenset[str] = frozenset()
        self._names: frozenset[str] = frozenset()
        self.words_left: set[str] = set()
        #: The compiled rewrite, thrown away whenever a term is added. See :meth:`_passes`.
        self._compiled: tuple | None = None
        self.unmapped_kinds: set[str] = set()
        #: Configured values the caller judged ordinary words rather than
        #: identifiers, recorded so the decision is visible in the result.
        self.skipped_as_ordinary: list[str] = []
        #: Each database fake (casefolded) -> the real database (casefolded) that holds it. See
        #: :meth:`add`: no fake database name is given to two databases.
        self._database_fakes: dict[str, str] = {}
        #: ``(a key of a page's data, the text it holds)`` -> the whole text written instead: a cell whose names are plain words, which
        #: are replaced nowhere else (``common/showcase_names.py``).
        self.cells: dict[tuple[str, str], str] = {}
        #: Each made-up address -> the real one that holds it, and the way back.
        self._address_fakes: dict[str, str] = {}
        self._addresses: dict[str, str] = {}
        # Sorted, so a collision between two databases resolves the same way on every run over the
        # same estate, whatever order the caller discovered them in.
        for term, kind in sorted((terms or {}).items(), key=lambda pair: (pair[0].casefold(), pair[0])):
            self.add(term, kind)

    def add(self, term: str, kind: str, *, loose: bool = False) -> str:
        """Record one term. ``loose`` rewrites it inside a longer name as well as on its own.

        The default is a whole name, matching how `identifier_scan` searches for one: nothing
        writes `PAYROLL_Prod` inside a longer word, and a rewrite that fired there would be
        scrubbing something the checker would not flag.

        ``loose`` is for a term the **operator named by hand**, where that reasoning does not
        apply - they are naming it precisely because it is buried somewhere the shapes do not
        reach. Measured: `jane_dba` inside `sqlserver_2.10_MSSQLSERVER_jane_ dba`, and the
        organisation label `ORG1` inside every `ORG1-…-MSSQLAG-1533` the page built for itself.
        Both survived a clean certification, because `_` is a word character. The one place it is not
        rewritten in is a word of the product's own - :meth:`keep_words`.
        """
        text = str(term or "").strip()
        if not text:
            return ""
        # A domain's number is always the middle of an account's: `S-1-5-21-<domain>-500`.
        if loose or BY_KIND.get(str(kind or "").strip().lower()) is domain_sid:
            self._loose.add(text)
            self._compiled = None
        if text not in self._map:
            if str(kind or "").strip().lower() not in BY_KIND:
                self.unmapped_kinds.add(str(kind or "?"))
            render = BY_KIND.get(str(kind or "").strip().lower())
            self._map[text] = (self._unique_database(text) if render is database
                               else self._picked(text, render) if render in _PICKED
                               else replacement(text, kind, address_of=self._unique_address))
            self._compiled = None
        return self._map[text]

    def _picked(self, text: str, render: Any) -> str:
        attempt = 0
        while True:
            fake = render(text, attempt=attempt)
            held = fake.casefold()
            if held not in self._avoid and (render not in _UNSHARED or self._held.setdefault(held, text.casefold()) == text.casefold()):
                return fake
            attempt += 1

    def keep_words(self, words: Iterable[str], names: Iterable[str] = ()) -> None:
        """Words that stay as they are though a term stands inside them: ``stored`` where a shop's database is called ``Store``.

        A loose term is looked for inside longer names, and the page's own words are longer names too: the pages said the
        made-up name with a *d* after it, and a term of three letters broke ``contact`` and the names the page's script
        finds its data by. The word is the whole run of letters the term stands in, and it has to be one the product
        prints. How the letters go on would not do for a rule: ``payrolladmin`` goes on in small letters as ``stored``
        does, and is a login.

        ``names`` are the product's own of more than one word - a metric's code, a field - and are kept where the whole of one
        stands: `SECURITY_FAILED_LOGINS` is no place for a machine called by its middle.
        """
        self._words = frozenset(str(word).casefold() for word in words)
        self._names = frozenset(str(name).casefold() for name in names)

    def _stands_in_a_word(self, match: re.Match[str]) -> bool:
        text, (begins, ends) = match.string, match.span()
        start, end = begins, ends
        while start and text[start - 1] in _LETTERS:
            start -= 1
        while end < len(text) and text[end] in _LETTERS:
            end += 1
        word = text[start:end].casefold()
        if (start, end) != (begins, ends) and word in self._words:
            self.words_left.add(word)
            return True
        first, last = begins, ends
        while first and text[first - 1] in _NAMING:
            first -= 1
        while last < len(text) and text[last] in _NAMING:
            last += 1
        name = text[first:last].casefold()
        if (first, last) != (begins, ends) and name in self._names:
            self.words_left.add(name)
            return True
        # A machine's shorthand is not left there: the checker reads `54-8` in a UUID as the machine it is short for.
        if match.group(0).isalnum() and _in_a_number(text, begins, ends):
            return True
        if (start, end) == (begins, ends):
            return False
        # Three or four letters with the word going on at both sides are letters of it: `OpenInventory` came out as
        # `OpenInTICKET3ory` for a customer called by the four in its middle, half a name and half a made-up one.
        return ends - begins <= _SHORT and not _parted(text, begins) and not _parted(text, ends)

    def _unique_address(self, real: str) -> str:
        """An address no other machine of this mapping holds.

        There are 762 of them and they were given out by hash alone, so an estate of a hundred addresses had two
        machines on one about every time: 77 servers' data files came out as 73, four of them written over by another
        server's, and the fleet page showed both under one id."""
        if real not in self._addresses:
            for attempt in range(ADDRESSES):
                fake = address(real, attempt=attempt)
                if self._address_fakes.setdefault(fake, real) == real:
                    self._addresses[real] = fake
                    break
            else:
                raise errors.InvalidRequest(
                    f"the documentation ranges hold {ADDRESSES} addresses and these pages name more: two machines would "
                    "share one. Take fewer pages (pattern).")
        return self._addresses[real]

    def _unique_database(self, text: str) -> str:
        """A database's fake that no other database in this mapping holds.

        Found on 0.36.0's showcase: two databases of one server, 16 and 10 characters, hashed to
        the one fake `PAYROLL`, and the coverage table read as one database backed up twice. One
        fake name on two *different* servers is acceptable, never within one server. A database
        name reaches the scrub as text, with no server beside it, so it is kept unique across the
        whole mapping - which is that, and more. The same database spelt in another case is the
        same database and keeps one fake."""
        real = text.casefold()
        attempt = 0
        while True:
            fake = database(text, attempt=attempt)
            holder = self._database_fakes.setdefault(fake.casefold(), real)
            if holder == real:
                return fake
            attempt += 1

    def add_pair(self, term: str, fake: str, *, bounded: bool = False) -> str:
        """Record a replacement the caller has already worked out.

        For a term whose fake is **not** independent of another term's: the two-octet shorthand a
        note writes a machine by (`sqlserver_100.86_...`) has to land on the *same* fake machine the
        full address did, or the showcase says two things about one server. An independently
        generated fake would be safe and meaningless.

        ``bounded`` refuses a match that sits **inside a longer number**, and a shorthand must
        always ask for it. Measured: `168.1` rewrote the middle of `192.168.1.120`, an address no
        term named, and the page came out carrying `192.100.108.120` - a string that is not the
        estate's and not a documentation address either, invented by the scrub and flagged by the
        certifier as a leak. A fragment is only a machine when it stands alone.
        """
        text = str(term or "").strip()
        if text and text not in self._map:
            self._map[text] = str(fake)
            self._compiled = None
            if bounded:
                self._bounded.add(text)
        return self._map.get(text, "")

    def __len__(self) -> int:
        return len(self._map)

    def as_dict(self) -> dict[str, str]:
        return dict(self._map)

    def ordered(self) -> list[tuple[str, str]]:
        """Every pair, longest real term first, so no replacement can eat another's prefix."""
        return sorted(self._map.items(), key=lambda pair: (-len(pair[0]), pair[0]))

    def apply(self, text: str, *, words: bool = True) -> str:
        """Rewrite every occurrence, in every spelling the estate writes it in.

        ``words=False`` leaves out the whole-name pass and keeps the two that match inside a token:
        terms carrying an address, the operator's hand-named ones, and shorthands. For a page's code
        - an `id="inst-<server_id>"` - where a whole word is the product's (`class="area"`) but a
        `server_id` inside it is still the estate's.

        Case-insensitive: SQL Server compares object names case-insensitively by default, so the
        same table is `EmployeeShift` in one page and `EMPLOYEESHIFT` in a message built by an
        uppercasing query. A rewrite that only knew one of them would publish the other.

        **One pass over the text, not one per term.** This used to run a `re.sub` for every term
        and every spelling of it, which is fine for the couple of hundred names a configuration
        file holds and impossible for the vocabulary a real page carries: an estate's index report
        names 52,000 objects, and 52,000 scans of 15 MB does not finish. The alternation is ordered
        longest-first, which is what preserves the property the loop had — `PAYROLL` must not be
        replaced inside `PAYROLL_Prod` — and a single pass buys one more: a fake can no longer be
        rewritten by a later term, which the sequential version could do.
        """
        result = str(text or "")
        phrases, tokens, loose, bounded = self._passes()
        if phrases is not None:
            pattern, table = phrases
            result = pattern.sub(lambda match: match.group(0) if _inside_words(match) else table[match.group(0).casefold()], result)
        if tokens and words:
            result = _TOKEN_RE.sub(lambda match: _of_token(tokens, match.group(0)), result)
        for entry in (loose, bounded):
            if entry is not None:
                pattern, table = entry
                result = pattern.sub(lambda match: match.group(0) if self._stands_in_a_word(match)
                                     else table[match.group(0).casefold()], result)
        return result

    def _passes(self) -> tuple:
        r"""The compiled rewrite, built once per mapping and kept until a term is added.

        Four passes, because four kinds of term are matched by four different rules — and the
        split is what makes a real page's vocabulary affordable at all:

        * **a name of several words** (`Nightly - 02 - Close`, `SALESDB.Orders`) goes first: one of its words may be a name of its
          own, and once that is replaced the whole is not found and half of it stays.
        * **a name** (`IX_VendorLine_Type`, `PAYROLL_Prod`) is matched as a whole **token** and
          looked up in a dict. This is where the volume is: an estate's index report names 52,000
          objects, and neither a `re.sub` per term nor one 200,000-branch alternation finishes —
          `re` walks alternatives linearly, so the second is as quadratic as the first. Reading
          each token once and asking a dict is linear in the page. It also matches the checker:
          `identifier_scan` searches a name with `(?<![\w-])…(?![\w-])`, a whole word, so a
          rewrite that fires inside a longer token would be scrubbing what nothing flags.
        * **anything carrying an address** must match *inside* a token, exactly as the checker's
          `certain` tier does: `10.1.2.3` sits inside `ACME-10-1-2-3-MSSQL`, and that `server_id`
          in turn sits inside `index-usage_acme-10-1-2-3-mssql-1433.html`, which is a file name a
          folder listing shows. One alternation covers them, longest first so no replacement eats
          another's prefix — there are a hundred of these on a real estate, not fifty thousand.
          (A term with no address in it does not need this: nothing writes `PAYROLL_Prod` inside a
          longer word, and the checker would not flag it there either.)
        * **a bounded term** — an address shorthand — needs its own guard, and there are fewer
          still.
        """
        if self._compiled is None:
            phrases: dict[str, str] = {}
            tokens: dict[str, str] = {}
            loose: dict[str, str] = {}
            bounded: dict[str, str] = {}
            for term, fake in self.ordered():
                if term in self._bounded:
                    into = bounded
                elif not _TOKEN_RE.fullmatch(term) and not _CARRIES_ADDRESS.search(term) and not term.startswith("$"):
                    into = phrases
                elif (term in self._loose or _CARRIES_ADDRESS.search(term)
                      or not _TOKEN_RE.fullmatch(term)):
                    into = loose
                else:
                    into = tokens
                for spelling, fake_spelling in _spelling_pairs(term, fake):
                    into.setdefault(spelling.casefold(), fake_spelling)
            self._compiled = (_compile_pass(phrases, bounded=False),
                              tokens,
                              _compile_pass(loose, bounded=False),
                              _compile_pass(bounded, bounded=True))
        return self._compiled

#: Where a bounded term - a two-octet address shorthand - may match: **touching a letter or an
#: underscore on one side, and not sitting inside a longer number on the other**. Deliberately the
#: same rule `identifier_scan._patterns` applies to its shorthand tier, because a scrub that
#: rewrites more than the checker looks for corrupts pages, and one that rewrites less can never
#: certify them.
#:
#: Both halves were measured on one published inventory page. Without the digit guard, `168.1`
#: rewrote the middle of `192.168.1.120`, inventing an address that belongs to nobody. Without the
#: letter requirement, `0.2` - the shorthand of a real `172.19.0.2` - rewrote every `"sharePct":
#: 0.2` in the file, and 53 measurements came out as `100.108`.
#:
#: Touching only on the right, the neighbour must be an underscore or a word of three letters or
#: more: a unit is shorter - `0.2x`, `17.1s`, `4.5ms`, `3.2GB` - and `3d 0.2x`, a burn rate, came out
#: as a machine's shorthand on 2026-11-02.
_BOUNDED = (r"(?:(?<=[A-Za-z_])(?:{core})(?!\d)(?![.\-_]\d)"
            r"|(?<![\d.])(?<!\d[-_])(?:{core})(?=_|[A-Za-z]{{3}}))")


#: An address in any of the three spellings this project writes - dotted in configuration,
#: hyphenated inside a `server_id`, underscored inside a secret ref. A term carrying one has to be
#: rewritten **inside** whatever token it sits in, because that is where it appears: the whole
#: `server_id` lives inside `index-usage_<server_id>.html`, and a folder listing shows that name.
_CARRIES_ADDRESS = re.compile(r"(?:\d{1,3}[.\-_]){3}\d{1,3}")


#: What counts as one name in a page: letters, digits, `_` and `-`. Deliberately the **same
#: characters `identifier_scan` treats as a word** (`(?<![\w-])…(?![\w-])`), because a scrub that
#: draws the boundary anywhere else disagrees with the checker about what a name is. `$` was in
#: this class for one afternoon and `HOST-NAME$INSTANCE` came out unscrubbed: the checker read a host
#: name ending at the `$`, the rewrite read one long token and found nothing.
#:
#: Also excludes the dot, so `METER_Prod.stock.VendorLine.IX_x` is four names rather than one -
#: which is the point, since each part is mapped separately and the item keeps its shape.
_TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]+")

#: What a word is written with, for :meth:`Mapping.keep_words`.
_LETTERS = frozenset(string.ascii_letters)

#: What one name is written with.
_NAMING = frozenset(string.ascii_letters + string.digits + "_")

#: A number written in sixteen digits: a statement's hash, a UUID. Its digits spell a label like `ACE` once in a few thousand.
_HEX_RE = re.compile(r"(?<![A-Za-z0-9_])(?:0x)?(?:[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}|[0-9A-Fa-f]{8,})(?![A-Za-z0-9_])")

#: The longest of them, with room for one more on either side.
_HEX_REACH = 130


def _in_a_number(text: str, begins: int, ends: int) -> bool:
    return any(found.start() < begins and ends <= found.end() or found.start() <= begins and ends < found.end()
               for found in _HEX_RE.finditer(text, max(0, begins - _HEX_REACH), ends + _HEX_REACH))


#: The longest name that is taken for letters of a word it touches neither end of.
_SHORT = 4


def _parted(text: str, at: int) -> bool:
    """Whether one word of a joined name ends at ``at`` and the next begins: no letter on one side, or a capital after a small one."""
    before, after = text[at - 1:at], text[at:at + 1]
    return before not in _LETTERS or after not in _LETTERS or (before.islower() and after.isupper())


def _inside_words(match: re.Match[str]) -> bool:
    """Whether a name of several words begins or ends in the middle of one: `NT SERVICE` does not stand in *Assistant Service*.
    A comment is no name: where a longer one begins like it, as much of it goes."""
    said, text = match.group(0), match.string
    return not said.startswith(("--", "/*")) and (said[0] in _LETTERS and not _parted(text, match.start())
                                                  or said[-1] in _LETTERS and not _parted(text, match.end()))


def _of_token(tokens: dict[str, str], token: str) -> str:
    """The made-up name of a token; where it has none and is joined by hyphens - ``a.RosterId-1``, ``--OldTotal`` in a
    statement - of each part that is a compound name. A plain word between hyphens is a word: ``machine-readable``."""
    whole = tokens.get(token.casefold())
    if whole or "-" not in token:
        return whole or token
    return "-".join(tokens.get(part.casefold(), part) if _COMPOUND_RE.search(part) else part for part in token.split("-"))


#: A name built of more than one word: an underscore or a digit in it, a capital inside.
_COMPOUND_RE = re.compile(r"[A-Za-z0-9]_|[a-z][A-Z]|[A-Z]{2}[a-z]|[A-Za-z]\d")


def _compile_pass(table: dict[str, str], *, bounded: bool):
    """One alternation over every spelling in ``table``, longest first, or ``None`` if it is empty.

    Longest first is not a nicety: Python's alternation takes the **first** branch that matches at
    a position, so `PAYROLL` listed before `PAYROLL_Prod` would leave `<fake>_Prod` on the page -
    both wrong and a partial leak of the original.
    """
    if not table:
        return None
    # As a trie: a plain alternation of every spelling made the scrub try each one at every
    # position of 46 MB of pages. The trie keeps longest-first - a word that continues is tried on.
    core = trie_regex.alternation(table)
    pattern = _BOUNDED.format(core=core) if bounded else core
    return re.compile(pattern, re.IGNORECASE), table


def _spelling_pairs(term: str, fake: str) -> list[tuple[str, str]]:
    """Each way the estate writes ``term``, paired with the fake written the same way.

    Mirrors `identifier_scan._spellings`: an address is dotted in configuration, hyphenated inside
    a `server_id` and underscored inside a secret ref, and a rewrite that knows one spelling leaves
    the other two on the page. The fake is re-spelled to match, so a hyphenated original does not
    become a dotted replacement in the middle of a `server_id`.
    """
    pairs = [(term, fake)]
    if "." in term:
        pairs.append((term.replace(".", "-"), fake.replace(".", "-")))
        pairs.append((term.replace(".", "_"), fake.replace(".", "_")))
    if "-" in term:
        pairs.append((term.replace("-", "_"), fake.replace("-", "_")))
    if "_" in term:
        pairs.append((term.replace("_", "-"), fake.replace("_", "-")))
    # Longest first here too: `192.0.2.10` and `192-0-2-10` are the same length, but a term whose
    # spellings differ in length must not have the short one applied first.
    return sorted(set(pairs), key=lambda pair: (-len(pair[0]), pair[0]))
