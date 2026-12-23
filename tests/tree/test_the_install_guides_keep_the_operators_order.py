"""The install guides give the first commands in the order the operator set (ORD 535, 2026-12-14).

The operator: *the first commands stay - first `init` and `dbabrain`, then the key, then the AI helps with the rest of
the install.* The rest - the clock, the first database, the checks - is what the assistant walks a person through,
so a guide that puts `instance-add` before the key, or the key before `init` (docs/installation.md had it as step 0,
"after step 1"), sends the reader down a road the assistant cannot help on yet. Measured the same day by walking
every guide on a clean machine: the three below disagreed with each other.

Each guide is read for where it first shows each command; the order of those places is the order a reader meets them.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# What a reader types, in the order they must type it. `dbabrain` alone is the first line of every guide that has it;
# it is matched as a whole line of a code block so that every other `dbabrain ...` does not count as it.
# The clock before the first database (ORD 535 P07): the README alone set it at the daemon, after a scheduled `--once`.
ORDER = ("dbabrain init", "dbabrain key-request", "dbabrain telegram ai-ask", "timezone --set", "instance-add")


def _section(path: str, start: str, end: str) -> str:
    text = (ROOT / path).read_text(encoding="utf-8")
    begin = text.index(start)
    return text[begin:text.index(end, begin + len(start))]


GUIDES = {
    "README.md From nothing": ("README.md", "### 1. Install, and write the starting files", "### 5."),
    "docs/installation.md First run": ("docs/installation.md", "## First run", "### If another machine"),
    "docs/first_run.md": ("docs/first_run.md", "## 1. What both paths need", "### 2.3"),
}


@pytest.mark.parametrize("name", sorted(GUIDES))
def test_init_comes_first_then_the_key_then_the_assistant_then_the_first_database(name: str) -> None:
    text = _section(*GUIDES[name])
    places = {command: text.find(command) for command in ORDER}

    missing = [command for command, at in places.items() if at < 0]
    assert not missing, f"{name} never shows {missing}"
    assert sorted(ORDER, key=places.get) == list(ORDER), (
        f"{name} shows them as {sorted(ORDER, key=places.get)}; the operator's order is {list(ORDER)}")


@pytest.mark.parametrize("name", sorted(GUIDES))
def test_dbabrain_alone_is_typed_before_init(name: str) -> None:
    """`dbabrain` with nothing after it proves the venv's install runs, before `init` writes anything."""
    text = _section(*GUIDES[name])
    lines = [line.split("#")[0].strip() for line in text.splitlines()]

    assert "dbabrain" in lines, f"{name} never shows `dbabrain` on its own"
    assert lines.index("dbabrain") < next(i for i, line in enumerate(lines) if line.startswith("dbabrain init"))


def test_what_init_prints_next_is_one_numbered_list_in_the_same_order(tmp_path: Path) -> None:
    """ORD 535 G03 (2026-12-14): `init` printed the key outside its numbered "Next", saying it "can wait", and step 1
    was the clock - the opposite of the guides and of the operator's order. What `init` prints is the first guide a
    new install reads; it says the same thing."""
    from dbabrain.common import scaffold

    steps = scaffold.next_steps(tmp_path)
    order = ("DBABRAIN_SECRET_KEY", "dbabrain key-request", "dbabrain telegram ai-ask", "timezone --set", "instance-add")
    places = [steps.index(command) for command in order]

    assert places == sorted(places), dict(zip(order, places))
    assert "can wait" not in steps
    assert steps.index("2. A dbabrain key") < steps.index("3. The AI assistant") < steps.index("4. The clock")


def test_what_init_prints_registers_the_node_in_an_order_that_works(tmp_path: Path) -> None:
    """2.7.0.83: `init` gave `mcp register` without the `critical` chat it is refused without, never the second
    `mcp connect` the calls come through, and the assistant through dbabrain.dev to everybody - it is offered to the
    accounts dbabrain.dev names; anybody else needs `ai-key` first."""
    from dbabrain.common import scaffold

    steps = scaffold.next_steps(tmp_path)
    order = [steps.index("dbabrain key-request"), steps.index('chat for the "critical" level'),
             steps.index("dbabrain mcp connect"), steps.index("dbabrain mcp register"),
             steps.rindex("dbabrain mcp connect"), steps.index("dbabrain ai-key"), steps.index("dbabrain telegram ai-ask")]

    assert order == sorted(set(order))
    assert "no Anthropic key of yours" not in steps
