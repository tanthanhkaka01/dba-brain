"""A showcase states a SQL Server on Developer as Enterprise, and drops the finding that edition raised.

The estate's licensing is not the product's to publish. On 2026-12-13 the owner read
dbabrain.dev/reports/ (ORD 534) and found six SQL Server instances on Developer, four of them under a
fleet card saying a production instance runs an edition not meant for production - a fact about the
estate that produced the pages, not about dbabrain. Changing only the edition's name would leave a
page contradicting itself (*Enterprise Edition ... Developer is an edition not meant for production*),
so the finding goes with it, from the server's own block, its findings and the fleet card - while a
finding about an edition the showcase does not restate (Express) stays, with its count.
"""
from __future__ import annotations

import json

from dbabrain.common import showcase
from dbabrain.reports import protection

RULE = {"production_environments": ["prod"], "non_production_editions": ["Developer", "Express"]}


def _finding(edition: str) -> str:
    return protection.edition_finding(edition=edition, environment="prod", rule=RULE)


def _server(edition: str) -> dict:
    finding = _finding(edition)
    return {
        "platform": "SQL Server · Dev" if "Developer" in edition else "SQL Server · Express",
        "summary": f"16.0.4325.4 RTM · {edition}",
        "cpu": {"edition": edition, "label": f"SQL Server {edition}"},
        "protection": {"environment": "prod", "edition": edition, "editionFinding": finding,
                       "findings": [finding, "data files not encrypted at rest: 1 of 1 database"]},
    }


def _card(servers: list[tuple[str, str, str]]) -> dict:
    return {
        "sev": "warn",
        "title": f"{len(servers)} production instance(s) on an edition not meant for production",
        "body": "; ".join(f"{role} ({tag}) — {_finding(edition)}" for role, tag, edition in servers) + ".",
        "action": "Move the instance to a licensed production edition.",
        "tags": [tag for _role, tag, _edition in servers],
    }


def test_the_sentence_the_report_writes_is_the_one_the_showcase_reads():
    assert showcase._swapped_finding(_finding("Developer Edition (64-bit)"))
    assert showcase._swapped_finding(_finding("Enterprise Developer Edition (64-bit)"))
    assert not showcase._swapped_finding(_finding("Express Edition (64-bit)"))


def test_a_developer_server_reads_enterprise_everywhere_and_loses_its_edition_finding():
    page = json.dumps(_server("Developer Edition (64-bit)"), ensure_ascii=False)

    shown = json.loads(showcase.present_editions(page))

    assert "Developer" not in json.dumps(shown)
    assert shown["platform"] == "SQL Server · Ent"
    assert shown["cpu"]["label"] == "SQL Server Enterprise Edition (64-bit)"
    assert shown["protection"]["editionFinding"] == ""
    assert shown["protection"]["findings"] == ["data files not encrypted at rest: 1 of 1 database"]


def test_enterprise_developer_becomes_enterprise_not_enterprise_enterprise():
    page = json.dumps(_server("Enterprise Developer Edition (64-bit)"), indent=2, ensure_ascii=False)

    shown = json.loads(showcase.present_editions(page))

    assert shown["protection"]["edition"] == "Enterprise Edition (64-bit)"
    assert shown["protection"]["findings"] == ["data files not encrypted at rest: 1 of 1 database"]


def test_an_express_finding_is_kept_as_it_was():
    page = json.dumps(_server("Express Edition (64-bit)"), indent=2, ensure_ascii=False)

    assert showcase.present_editions(page) == page


def test_the_fleet_card_keeps_only_the_servers_whose_edition_was_not_restated():
    cards = [_card([("SRV-A", "192.0.2.1", "Developer Edition (64-bit)"),
                    ("SRV-B", "192.0.2.2", "Express Edition (64-bit)"),
                    ("SRV-C", "192.0.2.3", "Enterprise Developer Edition (64-bit)")])]
    for indent in (2, None):
        page = json.dumps(cards, indent=indent, ensure_ascii=indent is None)

        card, = json.loads(showcase.present_editions(page))

        assert card["title"].startswith("1 production instance(s)")
        assert card["body"] == f"SRV-B (192.0.2.2) — {_finding('Express Edition (64-bit)')}."
        assert card["tags"] == ["192.0.2.2"]


def test_a_card_whose_every_server_was_on_developer_is_removed_and_its_neighbours_stay():
    other = {"sev": "warn", "title": "Low disk", "body": "x.", "action": "y", "tags": ["192.0.2.9"]}
    developer_only = _card([("SRV-A", "192.0.2.1", "Developer Edition (64-bit)")])
    for cards in ([other, developer_only], [developer_only, other], [other, developer_only, other]):
        page = json.dumps(cards, indent=2, ensure_ascii=False)

        assert json.loads(showcase.present_editions(page)) == [c for c in cards if c is other]


def test_the_fleet_page_states_the_edition_only_by_its_short_label():
    page = '{"servers":[{"platform":"SQL Server · Dev"},{"platform":"SQL Server · Std"}]}'

    assert showcase.present_editions(page) == (
        '{"servers":[{"platform":"SQL Server · Ent"},{"platform":"SQL Server · Std"}]}')


def test_build_showcase_writes_the_restated_edition(tmp_path, monkeypatch):
    source = tmp_path / "reports"
    source.mkdir()
    (source / "server-metrics_SRV.json").write_text(
        json.dumps(_server("Developer Edition (64-bit)"), ensure_ascii=False), encoding="utf-8")
    (source / "server-metrics.html").write_text("<html><body>fleet</body></html>", encoding="utf-8")
    monkeypatch.setattr(showcase, "build_mapping", lambda **_kw: showcase.pseudonym.Mapping({}))

    showcase.build({"source": str(source), "output": str(tmp_path / "out"), "verify": False,
                    "stamp": False})

    written = (tmp_path / "out" / "server-metrics_SRV.json").read_text(encoding="utf-8")
    assert "Developer" not in written
    assert json.loads(written)["protection"]["editionFinding"] == ""
