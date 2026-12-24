"""A term named by hand is scrubbed inside longer names, and left alone inside a word of the pages' own.

A database really called ``Store`` is named by hand, because the scanner takes it for an ordinary word. What is named by hand is
rewritten wherever it stands, and *stored* is a longer name too: the published inventory showed its own word with
the made-up name inside, and three letters of a host's name broke *contact* and ``rowActions`` in the
page's script.

What tells the two apart is the whole word, and whether the code that writes the pages prints it. How the letters go on does not: on
the estate's own pages ``<name>admin`` goes on in small letters exactly as *stored* does, and is a login. So a name joined to
anything the product does not say itself is still replaced, however it is joined.
"""

from __future__ import annotations

import pytest

from dbabrain.common import showcase
from dbabrain.lib import pseudonym


@pytest.fixture()
def mapping():
    found = pseudonym.Mapping()
    found.add("Store", "database", loose=True)
    found.add("ACT", "host", loose=True)
    found.keep_words(["stored", "contact", "rowActions"])
    return found


FAKE = pseudonym.database("Store")


@pytest.mark.parametrize("text", ["how it is kept (stored)", "Stored", "STORED", "is_stored = 0", "stored=0, no_checksum=0",
                                  "contact", "rowActions"])
def test_a_word_the_pages_print_stays_whole(mapping, text):
    assert mapping.apply(text) == text


@pytest.mark.parametrize("name, scrubbed", [
    ("Store", FAKE), ("Store_FULL_20261218", f"{FAKE}_FULL_20261218"), ("Store-old", f"{FAKE}-old"),
    ("Store2", f"{FAKE}2"), ("StoreProd", f"{FAKE}Prod"), ("storeadmin", f"{FAKE}admin"), ("mystore", f"my{FAKE}"),
    ("storedata", f"{FAKE}data"), ("StoredProd", f"{FAKE}dProd"), (r"D:\bak\Store_log.ldf", rf"D:\bak\{FAKE}_log.ldf"),
])
def test_a_name_joined_to_anything_else_is_still_replaced(mapping, name, scrubbed):
    assert mapping.apply(name) == scrubbed


def test_the_words_left_whole_are_told(mapping):
    mapping.apply("stored and Store_FULL and contact")

    assert mapping.words_left == {"stored", "contact"}


def test_a_name_that_is_itself_a_word_of_the_pages_is_replaced(mapping):
    mapping.keep_words(["store", "stored"])

    assert mapping.apply("Store stored") == f"{FAKE} stored"


def test_the_words_are_the_ones_the_pages_code_prints(tmp_path, monkeypatch):
    """The whole build: a page, the terms of the request, the words read off the product's own source."""
    monkeypatch.setattr(showcase.identifier_scan, "collect_identifiers", lambda _data_dir=None: {"192.0.2.77": "address"})
    monkeypatch.setattr(showcase, "certify", lambda *a, **k: [])
    source = tmp_path / "pages"
    source.mkdir()
    (source / "inventory.html").write_text(
        "<html><body><td>1 backup, encrypted (stored)</td><td>Store_FULL_1.bak</td></body></html>", "utf-8")

    answer = showcase.build({"source": str(source), "output": str(tmp_path / "out"), "stamp": False,
                             "extra_terms": {"Store": "database"}})

    [page] = (tmp_path / "out").iterdir()
    text = page.read_text("utf-8")
    assert "(stored)" in text and "Store" not in text and f"{FAKE}_FULL_1.bak" in text
    assert answer["left_inside_words"] == ["stored"]
    assert "stored" in showcase.page_code_words()
