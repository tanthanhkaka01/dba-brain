"""The scrub checker has to be trustworthy in both directions, and the second one is harder.

Missing a real address ships it. But **reporting things that are not leaks is the failure that
actually happens**, because a checker that cries wolf gets switched off and then misses everything.
This module's own first run proved it: deriving terms from the inventory and matching them as
substrings produced **1,550 hits** — the estate has databases genuinely called `Export`,
`Inventory`, `Damage` and `Maintenance`, so every occurrence of the word "inventory" in
`inventory_report.py` was a finding. The same run, tiered by confidence and matched on word
boundaries, reports 80.

So these tests pin both edges: the spellings that must be found, and the coincidences that must
not be reported.
"""

from __future__ import annotations

import json

import pytest
from conftest import whole

from dbabrain.common import identifier_scan
from dbabrain.common.identifier_scan import CERTAIN, LIKELY, REVIEW


# --------------------------------------------------------------------------- #
# One identifier, three spellings
# --------------------------------------------------------------------------- #
def test_an_address_is_searched_dotted_hyphenated_and_underscored() -> None:
    """The three forms are one machine, and each hid from a different earlier grep.

    Hyphenated is how a `server_id` spells it; underscored is how a secret ref does, and a `\\b`
    in a grep does not match there because `_` is a word character. That is exactly how
    `ORACLE_..._SYS` survived the first scrub.
    """
    assert identifier_scan._spellings("192.0.2.248") == {
        "192.0.2.248", "192-0-2-248", "192_0_2_248",
    }


def test_a_hyphenated_identifier_also_gets_its_underscore_form() -> None:
    assert "ACME_192_0_2_248" in identifier_scan._spellings("ACME-192-0-2-248")


# --------------------------------------------------------------------------- #
# Confidence — what a hit is worth acting on
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("term", ["192.0.2.248", "192-0-2-248", "192_0_2_248"])
def test_an_address_in_any_spelling_is_certain(term: str) -> None:
    assert identifier_scan.confidence(term) == CERTAIN


@pytest.mark.parametrize("term", ["ACME-192-0-2-248", "ORACLE_203_0_113_121_1522_SYS"])
def test_a_token_with_a_digit_and_a_separator_is_certain(term: str) -> None:
    """Nothing in ordinary prose looks like this, so a match is the estate rather than a word."""
    assert identifier_scan.confidence(term) == CERTAIN


def test_a_digit_without_a_separator_is_only_likely() -> None:
    """`FINDB7` is distinctive but not unmistakable, and the difference is the separator.

    A separator plus a digit is a shape prose never produces. `FINDB7` on its own could be a
    variable, a version or a column, so it is matched on a word boundary and reported one tier
    down rather than treated as proof.
    """
    assert identifier_scan.confidence("FINDB7") == LIKELY


@pytest.mark.parametrize("term", ["SALESDB", "SALESDB_STG", "SALESCLUSTER"])
def test_a_distinctive_token_is_likely(term: str) -> None:
    assert identifier_scan.confidence(term) == LIKELY


@pytest.mark.parametrize("term", ["Export", "Inventory", "Maintenance", "Damage"])
def test_an_ordinary_word_that_is_also_a_database_name_is_review_only(term: str) -> None:
    """These are real database names in this estate *and* ordinary English.

    Acting on them mechanically is how a scrub renames a Python function called `export`, so they
    are reported and deliberately kept out of the headline count.
    """
    assert identifier_scan.confidence(term) == REVIEW


# --------------------------------------------------------------------------- #
# Matching — the part that decides whether anyone trusts the number
# --------------------------------------------------------------------------- #
def _scan(tmp_path, text: str, terms: list[str], **over):
    (tmp_path / "sample.py").write_text(text, encoding="utf-8")
    request = {
        "root": str(tmp_path),
        "paths": ["sample.py"],
        "from_inventory": False,
        "extra_terms": terms,
    }
    request.update(over)
    return identifier_scan.scan(request)


def test_an_address_is_found_inside_a_longer_token(tmp_path) -> None:
    """An address must be found inside a `server_id`, so addresses match loosely, not whole-word.

    The address here is invented rather than taken from RFC 5737, because a documentation range is
    suppressed by design — using one would make this test pass for the wrong reason and stop
    proving that loose matching works at all.
    """
    outcome = _scan(tmp_path, 'TARGET = "ACME-10-1-2-3-MSSQL-1433"\n', ["10.1.2.3"])

    assert outcome["certain"] == 1
    assert outcome["hits"] == 1


def test_a_word_shaped_term_does_not_match_inside_an_identifier(tmp_path) -> None:
    """The single change that took this module from 1,550 hits to 80.

    A database called `Inventory` must not make every line of `inventory_report.py` a finding.
    """
    text = "from dbabrain.reports import inventory_report\ninventory_rows = build_inventory()\n"
    outcome = _scan(tmp_path, text, ["Inventory"])

    assert outcome["hits"] == 0
    assert outcome["review"] == 0, "a lowercase variable is not the database name"


def test_a_word_shaped_term_is_still_found_when_it_stands_alone(tmp_path) -> None:
    """Case-sensitive and whole-word, but not blind: the real name still gets reported."""
    outcome = _scan(tmp_path, 'DATABASES = ["Inventory", "Export"]\n', ["Inventory"])

    assert outcome["review"] == 1
    assert outcome["hits"] == 0, "review findings never enter the number a gate acts on"


def test_a_short_code_does_not_match_a_longer_name_starting_with_it(tmp_path) -> None:
    """A short code against a longer name starting with it made the first run unreadable."""
    outcome = _scan(tmp_path, 'DB = "SALESDB7"\n', ["SALESDB"])

    assert outcome["hits"] == 0


# --------------------------------------------------------------------------- #
# Deliberate hits
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("line", [
    'HOST = "192.0.2.10"',
    'SERVER_ID = "ACME-198-51-100-31"',
    'REF = "ORACLE_203_0_113_121_1522_SYS"',
])
def test_the_documentation_ranges_are_never_reported(line: str, tmp_path) -> None:
    """RFC 5737 exists so an example can never be someone's machine. Reporting it inverts the rule.

    This is not cosmetic: the first version of the scrub script flagged its own output, and a
    checker that reports success as failure is one the next person turns off.
    """
    outcome = _scan(tmp_path, line + "\n", ["192.0.2.10", "198.51.100.31", "203.0.113.121"])

    assert outcome["hits"] == 0
    assert outcome["allowed"] >= 1


def test_dockers_address_pool_is_not_an_estate_address(tmp_path) -> None:
    """`172.17.0.0/16` is a fact about Docker. `CONTRIBUTING.md` records it as a rule, not a case."""
    outcome = _scan(tmp_path, "  - subnet: 172.17.0.0/16\n", ["172.17.0.0"])

    assert outcome["hits"] == 0


def test_an_oracle_version_is_not_an_address(tmp_path) -> None:
    """`11.2.0.2` matches an IPv4 pattern and is a version. A blind regex corrupts it."""
    outcome = _scan(tmp_path, 'MIN_VERSION = "11.2.0.2"\n', ["11.2.0.2"])

    assert outcome["hits"] == 0


def test_a_caller_can_allow_a_line_it_knows_about(tmp_path) -> None:
    outcome = _scan(
        tmp_path,
        'HOST = "10.1.2.3"  # example: not a real machine\n',
        ["10.1.2.3"],
        allow=["# example:"],
    )

    assert outcome["hits"] == 0
    assert outcome["allowed"] == 1


# --------------------------------------------------------------------------- #
# Deriving the terms from configuration, which is the whole design
# --------------------------------------------------------------------------- #
def test_the_terms_come_from_the_inventory_rather_than_a_maintained_map(tmp_path) -> None:
    """A machine added to `db_instances.json` is searched for from that moment.

    The alternative — a map in `CONTRIBUTING.md` — is a second copy of the estate, and the two
    disagree the first time somebody adds a server without updating the map.
    """
    data = tmp_path / "data"
    data.mkdir()
    (data / "db_instances.json").write_text(json.dumps({"db_instances": [whole("db_instance", {
        "server_id": "ACME-192-0-2-77",
        "ip": "192.0.2.77",
        "site": "ACME",
        "service_name": "SALESDB-PROD",
        "database_names": ["SALESDB", "Export"],
        "environment": "prod",
        "db_type": "sqlserver",
        "cmd_access": {"method": "winrm", "host": "192.0.2.77", "credential_name": "WIN_192_0_2_77_SVC"},
    })]}), encoding="utf-8")

    terms = identifier_scan.collect_identifiers(data)

    assert "192.0.2.77" in terms and "ACME-192-0-2-77" in terms
    assert "SALESDB" in terms and "WIN_192_0_2_77_SVC" in terms
    assert "prod" not in terms, "an environment label identifies nothing"
    assert "sqlserver" not in terms, "an engine name identifies nothing"


def test_a_vendor_default_is_not_treated_as_an_estate_name() -> None:
    """`MSSQLSERVER` is how Windows registers a default instance; every install has it.

    Scrubbing it would break the code that depends on the vendor's spelling, which is why the
    exclusion carries its reason rather than sitting in an unexplained set.
    """
    for term in ("mssqlserver", "freepdb1", "free_sb", "free"):
        assert term in identifier_scan.GENERIC_TERMS
        assert identifier_scan.GENERIC_TERMS[term], f"{term} is excluded without a stated reason"


def test_an_oracle_free_labs_sid_is_not_searched_for(tmp_path) -> None:
    """An Oracle Free lab's record says `"sid": "FREE"`. Harvested as a term, it matched every
    `FREE_SPACE` and "free memory" in the tree and refused the 0.23.0 export (2026-09-25)."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {"server_id": "LAB-192-0-2-49-ORA-1521", "db_type": "oracle", "ip": "192.0.2.49",
                              "sid": "FREE", "instance_name": "FREE", "service_name": "FREEPDB1"})]}),
        encoding="utf-8")

    terms = identifier_scan.collect_identifiers(data)

    assert "LAB-192-0-2-49-ORA-1521" in terms
    assert "FREE" not in terms and "FREEPDB1" not in terms


def test_the_toolkits_own_store_container_is_not_searched_for(tmp_path) -> None:
    """The container of the runtime store is in the inventory because it is backed up, and it names
    the tool. An export was refused over a worked example that used it (2026-10-03); the owner ruled
    the name publishable. Only the name: the machine it runs on and its login are still terms."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {"server_id": "ACME-192-0-2-15-PG-5433", "db_type": "postgresql", "ip": "192.0.2.15",
                              "db_instance_name": "db_ops_store", "instance_name": "db_ops_store",
                              "default_credential_name": "postgresql_db_ops_store_postgres"})]}),
        encoding="utf-8")

    terms = identifier_scan.collect_identifiers(data)

    assert "db_ops_store" not in terms
    assert "ACME-192-0-2-15-PG-5433" in terms and "192.0.2.15" in terms
    assert "postgresql_db_ops_store_postgres" in terms


def test_a_telegram_id_and_username_are_searched_for(tmp_path) -> None:
    """The loaders take a file path first; passing the folder there made every Telegram read fail
    in silence, and a person's id shipped in a test (found 2026-09-25)."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {"server_id": "ACME-192-0-2-77", "db_type": "sqlserver", "ip": "192.0.2.77"})]}),
        encoding="utf-8")
    (data / "telegram_users.json").write_text(json.dumps({"telegram_users": [
        {"user_id": "700000123", "username": "someone_real_42", "user_type": 0}]}), encoding="utf-8")
    (data / "telegram_groups.json").write_text(json.dumps({"telegram_groups": [
        {"group_id": "-100700000456", "title": "x"}]}), encoding="utf-8")

    terms = identifier_scan.collect_identifiers(data)

    assert terms.get("700000123") == "person" and terms.get("someone_real_42") == "person"
    assert terms.get("-100700000456") == "chat"


def test_a_persons_id_in_a_shipped_file_is_a_hit_not_a_review(tmp_path) -> None:
    """Digits with no separator read as an ordinary number by shape; a person's id is not one."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {"server_id": "ACME-192-0-2-77", "db_type": "sqlserver", "ip": "192.0.2.77"})]}),
        encoding="utf-8")
    (data / "telegram_users.json").write_text(json.dumps({"telegram_users": [
        {"user_id": "700000123", "username": "someonereal", "user_type": 0}]}), encoding="utf-8")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "test_x.py").write_text('USER = {"user_id": "700000123"}\n', encoding="utf-8")

    outcome = identifier_scan.scan({"root": str(tmp_path), "paths": ["pkg"]}, data_dir=data)

    assert outcome["hits"] == 1


def test_every_exclusion_states_why() -> None:
    """An unexplained exclusion is how a scan quietly stops covering something."""
    unexplained = sorted(
        term for term, reason in identifier_scan.GENERIC_TERMS.items() if not str(reason).strip()
    )
    assert not unexplained, f"these are excluded with no reason given: {unexplained}"

    for fragment, reason in identifier_scan.ALWAYS_ALLOWED.items():
        assert str(reason).strip(), f"{fragment} is allowed with no reason given"


def test_a_missing_inventory_is_a_usage_error_not_a_clean_result(tmp_path) -> None:
    """The dangerous failure is reporting zero because there was nothing to look for."""
    with pytest.raises(identifier_scan.IdentifierScanError):
        identifier_scan.collect_identifiers(tmp_path / "nowhere")


def test_scanning_with_no_terms_refuses_rather_than_reporting_clean(tmp_path) -> None:
    with pytest.raises(identifier_scan.IdentifierScanError):
        identifier_scan.scan({"root": str(tmp_path), "from_inventory": False})


def test_a_bare_decimal_is_a_number_and_a_shorthand_touching_a_name_is_a_machine(tmp_path):
    """`"sharePct": 0.2` is two tenths of a percent. `sqlserver_0.2_MSSQL` is a machine.

    The two-octet tier is what catches an address written the way people actually write one, and it
    was bought by 30 real misses - every one of them `<something>_<octet>_<octet>`, a name with the
    shorthand inside it. What it could not tell apart was a number: measured on 2026-09-12 over a
    published inventory page, it produced 53 hits on `"sharePct": 0.2`, `"logGB": 0.01` and
    `memory_percent=17.1`, and not one on a machine.

    That mattered beyond noise, because such a page can then never be certified for publication and
    the scrub cannot help: rewriting `0.2` inside `"sharePct": 0.2` corrupts the very page it is
    publishing. So the shorthand must **touch a letter or an underscore** on one side.
    """
    from dbabrain.common import identifier_scan

    numbers = tmp_path / "measurements.html"
    numbers.write_text('{"sharePct": 0.2, "logGB": 0.01}\nmemory_percent=0.2, x=1\n'
                       "Low disk: D: 0.2 GB free\n", encoding="utf-8")
    names = tmp_path / "names.html"
    names.write_text("sqlserver_0.2_MSSQLSERVER and cred_0-2_SA\n", encoding="utf-8")

    request = {"root": str(tmp_path), "extensions": [".html"],
               "from_inventory": False, "extra_terms": ["172.19.0.2"]}

    assert identifier_scan.scan({**request, "paths": ["measurements.html"]})["hits"] == 0
    assert identifier_scan.scan({**request, "paths": ["names.html"]})["hits"] == 2


def test_the_requests_allow_list_reaches_the_address_backstop(tmp_path):
    """`AXService.exe; version: 2.53.1.0` is a build number, and nothing else can say so.

    The backstop reports every IPv4-shaped literal the inventory does not name, and says outright
    that it cannot tell a third party's address from a version. `ALWAYS_ALLOWED` answers the ones
    this project meets often enough to name, by reading 8 characters either side - not far enough
    to see the word `version`. Until 2026-09-12 the request's own `allow` list was consulted for
    every other tier and not for this one, which left a caller that refuses on unrecognised
    addresses - `showcase.certify` does - with no way past a page it could not rewrite either.
    """
    from dbabrain.common import identifier_scan

    page = tmp_path / "page.html"
    page.write_text('{"msg": "AXService.exe; version: 2.53.1.0; stamp"}\n'
                    '{"host": "10.9.8.7"}\n', encoding="utf-8")
    request = {"root": str(tmp_path), "paths": ["page.html"], "extensions": [".html"],
               "from_inventory": False, "extra_terms": ["192.0.2.1"]}

    assert sorted(identifier_scan.scan(request)["unrecognised_addresses"]) == ["10.9.8.7", "2.53.1.0"]
    allowed = identifier_scan.scan({**request, "allow": ["version: "]})
    # The one a person judged, gone; the one nobody has explained, still reported.
    assert sorted(allowed["unrecognised_addresses"]) == ["10.9.8.7"]


def test_an_allowed_fragment_speaks_for_what_stands_beside_it_not_for_the_whole_line(tmp_path):
    """A report page's data is one line of millions of characters.

    `version: ` was allowed for a build number, and it stood somewhere in that line - so every address of the page
    was excused with it, and a showcase holding a real client address was certified clean.
    """
    page = tmp_path / "page.json"
    page.write_text('{"note":"AXService.exe; version: 2.53.1.0","pad":"' + "x" * 200 + '","client_ip=10.9.8.7"}',
                    encoding="utf-8")
    outcome = identifier_scan.scan({"root": str(tmp_path), "paths": ["page.json"], "extensions": [".json"],
                                    "from_inventory": False, "extra_terms": ["NOTHING_HERE"],
                                    "allow": ["version: "]})
    assert sorted(outcome["unrecognised_addresses"]) == ["10.9.8.7"]


def test_a_named_machine_far_from_an_allowed_fragment_is_still_a_hit(tmp_path):
    """The same reach for the names the inventory holds as for the addresses it does not."""
    page = tmp_path / "page.json"
    page.write_text('{"note":"version: 2.53.1.0","pad":"' + "x" * 200 + '","host=ESTATE_BOX_01"}', encoding="utf-8")
    outcome = identifier_scan.scan({"root": str(tmp_path), "paths": ["page.json"], "extensions": [".json"],
                                    "from_inventory": False, "extra_terms": ["ESTATE_BOX_01"],
                                    "allow": ["version: "]})
    assert outcome["hits"] == 1


def test_the_same_address_twice_on_a_line_is_judged_where_each_stands(tmp_path):
    """The first one is a build number and allowed; the second is a machine. Judging only the first hid the second."""
    page = tmp_path / "page.json"
    page.write_text('{"note":"version: 10.9.8.7","pad":"' + "x" * 200 + '","client_ip=10.9.8.7"}', encoding="utf-8")
    outcome = identifier_scan.scan({"root": str(tmp_path), "paths": ["page.json"], "extensions": [".json"],
                                    "from_inventory": False, "extra_terms": ["NOTHING_HERE"],
                                    "allow": ["version: "]})
    assert sorted(outcome["unrecognised_addresses"]) == ["10.9.8.7"]
