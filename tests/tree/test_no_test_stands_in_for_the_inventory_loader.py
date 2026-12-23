"""No test puts targets of its own in the place of ``load_config_metric_targets`` (2.7.0.37).

Four test files did. Each made a target with the fields it needed, so each proved its reader against a target the
loader had never answered: the alerts read ``metrics_config``, which only the tests' targets had, and every lowered
alert of the estate was sent at its grade from 2026-12-18 to 2026-12-22 under a green suite. A test writes the
inventory it needs (``estate.db_instances``, ``tests/conftest.py``) and lets the loader read it.
"""

from __future__ import annotations

import ast
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
LOADERS = ("load_config_metric_targets", "resolve_config_metric_target")


def _stand_ins(source: str) -> list[int]:
    """The lines of ``setattr(...)`` calls that replace a loader, by attribute name or by dotted path."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if name != "setattr":
            continue
        said = [arg.value for arg in node.args[:2] if isinstance(arg, ast.Constant) and isinstance(arg.value, str)]
        if any(text.rsplit(".", 1)[-1] in LOADERS for text in said):
            lines.append(node.lineno)
    return lines


def test_no_test_replaces_the_loader_of_the_reports_targets():
    found = [f"{path.relative_to(TESTS).as_posix()}:{line}" for path in sorted(TESTS.rglob("test_*.py"))
             for line in _stand_ins(path.read_text(encoding="utf-8"))]

    assert found == [], "write the inventory with the estate fixture and let the loader read it: " + ", ".join(found)


def test_a_replacement_is_seen_however_it_is_written():
    assert _stand_ins('monkeypatch.setattr(mr, "load_config_metric_targets", lambda **_: [])') == [1]
    assert _stand_ins('monkeypatch.setattr("dbabrain.lib.data_sources.load_config_metric_targets", f)') == [1]
    assert _stand_ins('monkeypatch.setattr(mr, "load_metric_targets", lambda **_: [])') == []
