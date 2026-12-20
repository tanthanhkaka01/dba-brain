"""What a secret looks like on its way out, and taking it out (0.34.0; moved down in 0.38.0, 1.312).

Two layers, and both are needed:

* :func:`mask_sensitive_text` - the SHAPES a secret is printed in (``password=x``, ``-P x``,
  ``--key x``, ``sys/x@tns``, ``IDENTIFIED BY x``). It catches a value nobody told it about.
* :class:`Redactor` - every VALUE of the encrypted secret store, taken out wherever it appears, as
  itself and as it is spelt inside JSON. It catches a password printed in plain prose.

Moved here from ``telegram`` when a second app needed them: the MCP server (``dbabrain mcp``) hands
every answer to a model, exactly as the Telegram assistant does. Pure.
"""

from __future__ import annotations

import json
import re


def mask_sensitive_text(text: str) -> str:
    # On one line (1.5.0, 1.481): `\s*` crossed line breaks, so the assistant's "it holds the password:"
    # followed by a blank line and `Remove-Item instance.json` came out "the password=*** instance.json" -
    # the command to delete the file with the password in it was what got masked.
    masked = re.sub(r"(?i)(password|token|secret|pwd)[ \t]*[:=][ \t]*([^,\s]+)",
                    lambda found: found.group(0) if found.group(2).lower() in _PROSE_WORDS else f"{found.group(1)}=***",
                    str(text))
    masked = re.sub(r"(?i)(-P\s+)(\"[^\"]+\"|'[^']+'|\S+)", r"\1***", masked)
    masked = re.sub(r"(?i)(--key(?:-base64|_base64)?[=\s]+)(\"[^\"]+\"|'[^']+'|\S+)", r"\1***", masked)
    # Oracle/SQL shapes a DB tool echoes back on failure, which the key=value rules above
    # do not cover: `sys/secret@TNS` in a connect string, and `IDENTIFIED BY "secret"`.
    masked = re.sub(r"(?i)\b([A-Za-z][\w$#]*)/(\"[^\"]+\"|'[^']+'|[^\s@/]+)(@\S+)", r"\1/***\3", masked)
    masked = re.sub(r"(?i)(identified\s+by\s+)(\"[^\"]+\"|'[^']+'|\S+)", r"\1***", masked)
    return masked


#: Words that follow "password:" in a sentence, never as the password: the assistant's "username and password: the
#: monitoring login" came out "password=*** monitoring login" (ORD 535 P15, 2026-12-15). A secret the store holds is
#: still taken out by its value, whatever word it is.
_PROSE_WORDS = frozenset({"the", "a", "an", "your", "its", "their", "this", "that", "these", "those", "each", "every",
                          "one", "any", "some", "both", "no", "not", "and", "or", "it", "is", "are"})


class Redactor:
    """Every value of the encrypted secret store, taken out of a text wherever it appears."""

    def __init__(self, secrets: dict[str, str] | None = None) -> None:
        # The account a node was linked for is no secret of this file since 2.3 (it lives in the runtime store beside
        # the node's token), so it is no longer taken out of `asked_by` (ORD 535 P14) - and no ref is let through here.
        values = {str(value) for value in (secrets or {}).values() if len(str(value or "").strip()) >= 4}
        spellings: set[str] = set()
        for value in values:
            spellings.add(value)
            spellings.add(json.dumps(value)[1:-1])  # as it appears inside JSON
        # Longest first, so a secret that contains another is taken out whole.
        self.values = sorted(spellings, key=len, reverse=True)

    def __call__(self, text: str) -> str:
        out = str(text)
        for value in self.values:
            if value and value in out:
                out = out.replace(value, "***")
        return mask_sensitive_text(out)
