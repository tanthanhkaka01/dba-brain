"""A field's text in the MCP catalogue is whole and current - never half a sentence, never a field kept only to be
refused.

A field's description is its request reference's ``purpose``, written for a person at the node. Until 2.7.0.23 one
over 300 characters was cut at 297 in mid-word, and a field kept only so an older request is still answered - an old
spelling, a field a request is refused for - was offered beside the one to use. The reference now marks such a field
``retired``; no tool's own request takes it, and what is said is whole sentences. Each of the 49 tools' own files holds the result on
its catalogue (``mcp_tool_case.says_plainly``); this file holds the two rules underneath it.
"""

from __future__ import annotations

import re

from dbabrain.lib import mcp_tools as M
from dbabrain.lib import shared_objects


def test_a_long_purpose_keeps_its_whole_sentences():
    """A purpose over the limit keeps the sentences that fit - never half of one."""
    field = {"field": "x", "type": "string", "purpose": "First sentence. " + "Word " * 120 + "end."}

    assert M.said_to_an_agent(field, {"fields": [field]}) == "First sentence."


def test_a_purpose_that_fits_is_kept_as_it_is():
    assert M.whole_sentences("One. Two.", 300) == "One. Two."


def test_a_retired_field_is_not_offered():
    """Each operation's own entry names the fields it takes: none of them is one its command keeps for old requests."""
    offered = sorted(f"{key}.{field['field']}" for key, entry in M.tool_entries(shared_objects.load()).items()
                     for field in entry.get("fields") or [] if field.get("retired"))

    assert offered == []


#: Words that say a field is kept only to be refused, or is another's old name.
_RETIRED_WORDS = re.compile(r"former name|earlier spelling|old name|\bremoved in \d|\brefused since \d|REFUSED since",
                            re.IGNORECASE)
#: The words said of another name, which the entry does not declare: ``backup-stop``'s ``timeout_seconds`` says
#: "`timeout`, its earlier spelling, is refused" - of `timeout`, not of itself.
_OF_ANOTHER_NAME = re.compile(r"`[a-z_]+`,\s+its\s+(?:former name|earlier spelling|old name)", re.IGNORECASE)


def _says_it_is_retired(purpose: str) -> bool:
    return bool(_RETIRED_WORDS.search(_OF_ANOTHER_NAME.sub("", purpose)))


def test_a_purpose_that_says_its_field_is_retired_carries_the_mark():
    """The reference says so in words; the mark is what the generator reads, so the two never part."""
    entries = M.command_entries(shared_objects.load())
    unmarked = sorted(f"{command}.{field['field']}" for command, entry in entries.items()
                      for field in entry.get("fields") or []
                      if _says_it_is_retired(str(field.get("purpose") or "")) and not field.get("retired"))

    assert unmarked == []
