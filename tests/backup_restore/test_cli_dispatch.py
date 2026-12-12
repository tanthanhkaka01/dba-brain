"""One command, twelve apps — and the dispatcher stays a lookup, not a second parser.

Every app has always been reachable as `python -m dbabrain.<app>.cli`, which is what the daemon
runs and what the documentation shows. That is fine for a checkout and useless as a first
impression: an installed toolkit that answers nothing when you type its name has not really been
installed.

So the root CLI dispatches. Two properties hold it in shape:

**It routes and does not interpret.** The moment it starts reading an app's arguments there are
two parsers for one command, and they disagree the first time either changes. `main` looks the
first word up in a table and hands the rest over untouched.

**It imports the app it was asked for, and no other.** Importing all twelve to print a help
message would make `--help` depend on having an ODBC driver installed — on a slim install the
help would crash while explaining how to use the tool.
"""

from __future__ import annotations

import sys

import pytest

from dbabrain import cli


def test_every_app_directory_is_reachable_by_name() -> None:
    """A component nobody can invoke is a component nobody finds."""
    from pathlib import Path

    packages = {
        path.name
        for path in (Path(__file__).resolve().parents[2] / "dbabrain").iterdir()
        if path.is_dir() and not path.name.startswith("__") and (path / "__init__.py").exists()
    }
    # `lib` is imported, never run — it has no CLI by rule (ORD 14), `logging_ops` is a library too,
    # and `transport` is the client every component reaches `common` through (ORD 15), with nothing
    # of its own to run. Everything else answers to a name.
    expected = {name for name in packages if name not in {"lib", "logging_ops", "transport"}}
    reachable = {module.split(".")[1] for module in cli.APPS.values()}

    assert expected <= reachable, f"not reachable by name: {sorted(expected - reachable)}"


def test_the_table_points_at_modules_that_exist_and_can_run() -> None:
    """Every app this build actually has must be runnable by the name the table gives it.

    Asked of `installed_apps()` rather than `APPS`: the public distribution ships seven of the
    fourteen, and importing an entry it does not have raises `ModuleNotFoundError` — which says the
    install is broken when it is not. `APPS` stays the full table on purpose; it is the product's
    map, and the dispatcher already answers a missing name with a sentence.
    """
    import importlib

    present = cli.installed_apps()
    assert present, "no app is reachable at all, which cannot be right in any build"
    for name, module_path in present.items():
        module = importlib.import_module(module_path)
        assert callable(getattr(module, "main", None)), f"{name} -> {module_path} has no main()"


def test_help_needs_no_app_and_no_driver(capsys) -> None:
    """The failure this prevents: `--help` importing twelve apps and dying on a missing driver."""
    assert cli.main(["--help"]) == 0

    printed = capsys.readouterr().out
    assert "usage: dbabrain <app>" in printed
    # The apps this build has, not a fixed three: the help text lists what is installed, so naming
    # `backup-restore` here asserted the private tree's shape rather than the behaviour under test.
    for name in cli.installed_apps():
        assert name in printed


def test_no_arguments_inside_a_tool_root_is_the_same_as_help(tmp_path, monkeypatch, capsys) -> None:
    """Bare means "what can this do" once there is something to do it to.

    The working directory is pinned rather than inherited, and that is the point of the change to
    this test. It used to run wherever pytest was started, which in this repository is a tool root
    — so it passed here and failed in the public tree, where there is no `config.json`. Same code,
    two answers, decided by a directory nobody had noticed the test depended on.
    """
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "data").mkdir()
    monkeypatch.chdir(tmp_path)

    assert cli.main([]) == 0
    assert "usage: dbabrain <app>" in capsys.readouterr().out


def test_no_arguments_without_a_tool_root_says_what_to_type(tmp_path, monkeypatch, capsys) -> None:
    """And the other half: a reader who has just installed this is asking a different question."""
    monkeypatch.chdir(tmp_path)

    assert cli.main([]) == 0
    out = capsys.readouterr().out
    assert "no tool root in this directory" in out
    assert "dbabrain init" in out


def test_help_gives_the_full_listing_wherever_it_is_run(tmp_path, monkeypatch, capsys) -> None:
    """`--help` is an explicit request for everything, and must not depend on the directory."""
    monkeypatch.chdir(tmp_path)

    assert cli.main(["--help"]) == 0
    assert "usage: dbabrain <app>" in capsys.readouterr().out


def test_the_version_is_the_package_version(capsys) -> None:
    from dbabrain import __version__

    assert cli.main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == __version__


def test_an_unknown_app_says_so_and_lists_the_real_ones(capsys) -> None:
    assert cli.main(["nosuchapp"]) == 2

    printed = capsys.readouterr().err
    assert "unknown app" in printed and "nosuchapp" in printed
    assert "metrics" in printed, "a rejection that does not say what is valid teaches nothing"


def test_underscores_and_hyphens_both_work() -> None:
    """The modules use underscores and the help prints hyphens, so a reader may type either."""
    assert "backup-restore" in cli.APPS
    assert cli.APPS["backup-restore"] == "dbabrain.backup_restore.cli"


def test_the_app_receives_its_arguments_untouched(monkeypatch) -> None:
    """Routing, not parsing: whatever follows the app name is the app's business."""
    seen: list[list[str]] = []

    class _Fake:
        @staticmethod
        def main(argv):
            seen.append(list(argv))
            return 7

    monkeypatch.setattr("importlib.import_module", lambda path: _Fake)

    assert cli.main(["metrics", "collect", "--dry-run", "--config", "x.json"]) == 7
    assert seen == [["collect", "--dry-run", "--config", "x.json"]]


def test_the_console_script_reads_the_real_arguments(monkeypatch, capsys) -> None:
    """setuptools calls `main()` with nothing, so the default has to be `sys.argv`."""
    monkeypatch.setattr(sys, "argv", ["dbabrain", "--version"])

    assert cli.main() == 0
    assert capsys.readouterr().out.strip()


def test_the_usage_text_is_ascii() -> None:
    """It prints to whatever console the operator has, and the Windows one is cp1252."""
    usage = cli._usage()

    usage.encode("ascii")  # raises if a dash or a quote sneaks back in


@pytest.mark.parametrize("word", ["-h", "help"])
def test_the_other_spellings_of_help_work(word, capsys) -> None:
    assert cli.main([word]) == 0
    assert "usage: dbabrain <app>" in capsys.readouterr().out


def test_the_usage_text_lists_apps_and_shared_layers_as_the_rules_do() -> None:
    """`--help` listed all twelve under "apps:", `common` and `db` included, while the README and
    docs/rules.md call those two shared layers (2026-09-29). The groups are held to the one list
    of kinds the import guards use, so the help cannot say another thing again."""
    from tests.tree.test_import_boundaries import APPS as APP_PACKAGES, SHARED_LAYERS

    for name, module in cli.APPS.items():
        package = module.split(".")[1]
        expected = SHARED_LAYERS if name in cli.SHARED_LAYER_COMMANDS else APP_PACKAGES
        assert package in expected, f"{name} ({package}) is listed in the wrong group"

    usage = cli._usage()
    apps_part, shared_part = usage.split("shared layers:", 1)
    assert "  common " in shared_part and "  db " in shared_part
    assert "  common " not in apps_part and "  db " not in apps_part.split("apps:", 1)[1]
    assert "daemon" in apps_part and "(the jobs app)" in apps_part


def test_the_usage_text_lists_every_word_it_dispatches() -> None:
    """`key-request`, `key-renew` and `key-status` ran from 1.0.0 and `--help` never named them, so
    the first thing a node without a key needs was a word only the docs knew. Every alias is listed,
    held here against the table that dispatches, so the next one added cannot be missed the same way."""
    usage = cli._usage()

    for word in cli.ALIASES:
        assert f"\n  {word} " in usage, f"{word} is dispatched but not listed by --help"
    for word in ("key-request", "key-renew", "key-status"):
        assert f"\n  {word} " in usage
