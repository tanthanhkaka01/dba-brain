"""The dependency direction is a rule the tree has to keep, so it is checked, not just written down.

Two rules, and the second is the one that kept breaking silently:

1. **No app imports another app.** Apps talk through ``common``, or across a
   process boundary (the module CLIs). This one has held.
2. **No shared layer imports an app.** ``common``, ``db`` and ``logging_ops``
   sit *below* every app, so an import pointing back up inverts the layering. Every app
   already depends on ``common``; when ``common`` depends back on one, the "shared" module
   is only shared until that app changes.

Rule 2 is checked here because it is invisible at runtime — Python resolves the cycle
happily, tests pass, and the layering is gone. The 2026-08-06 audit found seven such edges,
each one added by someone who needed one function and reached for the nearest copy. Two
resolutions were available and both are in the tree: move the shared thing down
(``metrics/storage.py`` → ``common/metric_store.py``, ``telegram/severity.py`` →
``common/telegram_severity.py``, each leaving a re-export shim), or declare the module a
composition root and list it below.

``ALLOWED_UPWARD_IMPORTS`` is deliberately awkward to extend: adding an entry means writing
down why an app-independent operation could not be expressed without an app, which is the
argument that should have to be made out loud. The default answer is to move the code down.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest


DBABRAIN_ROOT = Path(__file__).resolve().parents[2] / "dbabrain"

APPS = frozenset({
    "backup_restore", "control", "jobs", "metrics", "reports",
    "sla", "sql_tasks", "sre", "telegram", "webhost", "mcp",
})
SHARED_LAYERS = frozenset({"common", "db", "logging_ops", "lib", "transport"})

#: Composition roots: CLI entry points whose whole job is to drive several apps at once.
#: Each maps to the apps it is allowed to reach, so a new one is a visible diff.
ALLOWED_UPWARD_IMPORTS: dict[str, frozenset[str]] = {
    # Deliberately empty since 2026-08-15, and that is the point: the shared layers now import no
    # app at all, so there is nothing here to keep honest.
    #
    # Two entries lived here and both were closed by moving code rather than by writing the
    # exception down again:
    #
    # `db/cli.py` — `init`/`check` compose the store's schema from the classes that own its
    # tables, and two of them lived inside `sla` and `backup_restore`. Removed 2026-08-11 by
    # taking the resolution the header recommends: move the shared thing down.
    #
    # `common/cli.py` — `check-credentials` needs the metrics target loader and the Telegram
    # SQL-command resolver, because it has to ask the question the apps ask at runtime rather
    # than a config-only imitation of it. That argument was sound; what was wrong was the
    # *location*. A command that spans two apps is not shared-layer work, so it moved to
    # `dbabrain/cli.py`, a root module that is outside both rules by construction. Removed
    # 2026-08-15. It came back in 0.24.0 as `common/cli_check_credentials.py`, importing only
    # `lib`: the two resolvers moved *down* - the resolution this header recommends - once the
    # root package stopped being outside the rules (R41).
    #
    # Before adding an entry, check whether the code is in the wrong place instead. Twice now
    # the answer has been yes.
}


def _module_files() -> list[Path]:
    return sorted(
        path for path in DBABRAIN_ROOT.rglob("*.py")
        if "__pycache__" not in path.parts
    )


def _files_under(packages: frozenset[str]) -> list[Path]:
    """Only the modules a rule actually applies to.

    Parametrizing over the whole tree and skipping the rest would report ~160 skips, which
    buries the handful of genuine skips the suite has (a missing driver, a platform-specific
    restore path) in noise. A rule that does not apply to a file is not a skipped check.
    """
    return [path for path in _module_files() if _owner_of(path) in packages]


def _owner_of(path: Path) -> str:
    return _top_package(f"dbabrain.{_relative(path)}".replace("/", "."))


def _imported_dbabrain_modules(path: Path) -> set[str]:
    """Every ``dbabrain.<x>`` a file imports, at module level or inside a function."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            # `from . import x` has no module name; relative imports stay inside one
            # package and cannot cross a layer, so they are not interesting here.
            if node.level == 0 and node.module:
                found.add(node.module)
                found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return {name for name in found if name.startswith("dbabrain.")}


def _top_package(dotted: str) -> str:
    parts = dotted.split(".")
    return parts[1] if len(parts) > 1 else ""


def _relative(path: Path) -> str:
    return path.relative_to(DBABRAIN_ROOT).as_posix()


@pytest.mark.parametrize("path", _files_under(APPS), ids=_relative)
def test_an_app_never_imports_another_app(path: Path) -> None:
    owner = _owner_of(path)
    offenders = sorted(
        name for name in _imported_dbabrain_modules(path)
        if _top_package(name) in APPS and _top_package(name) != owner
    )
    assert not offenders, (
        f"{_relative(path)} imports another app: {offenders}. "
        "Move the shared part into dbabrain/common (a data shape goes there too, as its own "
        "module: dbabrain/contracts was folded in on 2026-08-15), "
        "or call the other app across its CLI."
    )


@pytest.mark.parametrize("path", _files_under(SHARED_LAYERS), ids=_relative)
def test_a_shared_layer_never_imports_an_app(path: Path) -> None:
    relative = _relative(path)
    allowed = ALLOWED_UPWARD_IMPORTS.get(relative, frozenset())
    offenders = sorted(
        name for name in _imported_dbabrain_modules(path)
        if _top_package(name) in APPS and _top_package(name) not in allowed
    )
    assert not offenders, (
        f"{relative} is a shared layer but imports an app: {offenders}. "
        "Every app already depends on this layer, so this inverts the layering. "
        "Move the shared code down (leaving a re-export shim if callers exist), or — if the "
        "module really is a composition root — add it to ALLOWED_UPWARD_IMPORTS with the reason."
    )


def test_every_allowlisted_composition_root_still_exists() -> None:
    """An allowlist entry that no longer matches a file is a rule nobody is checking."""
    missing = [name for name in ALLOWED_UPWARD_IMPORTS if not (DBABRAIN_ROOT / name).exists()]
    assert not missing, f"ALLOWED_UPWARD_IMPORTS names files that no longer exist: {missing}"


def test_every_allowlisted_exception_is_still_used() -> None:
    """Drop the exception once the import is gone, so the list keeps meaning something."""
    unused: list[str] = []
    for relative, allowed in ALLOWED_UPWARD_IMPORTS.items():
        imported = {_top_package(name) for name in _imported_dbabrain_modules(DBABRAIN_ROOT / relative)}
        stale = sorted(allowed - imported)
        if stale:
            unused.append(f"{relative} no longer imports {stale}")
    assert not unused, (
        "These allowlist entries are obsolete and should be removed: " + "; ".join(unused)
    )

def test_common_never_launches_a_dbabrain_cli():
    """``common`` is the layer that performs work; it must not shell out to an app to get its job
    done.

    A shared library that spawns a CLI has taken a dependency on whatever that CLI imports -
    invisible to the import checks above and just as binding. ``common/notify_route.py`` did
    exactly that: it ran ``dbabrain.common.cli telegram-route`` to read the *Telegram app's*
    settings, so the bottom layer depended on an app through a process boundary instead of an
    import. Running a command on a *target host* (``hostcmd``, ``remote_exec``) is a different
    thing entirely - that is the work, not a detour through another app.

    A module name appearing as an argparse ``prog=`` is **not** a launch, and is excluded: it is
    the label a command prints in its own ``--help``, and naming yourself is the opposite of
    shelling out. Without that exclusion ``config_admin`` could not tell its users what to type.
    """
    labels = set()
    offenders = []
    for path in sorted((DBABRAIN_ROOT / "common").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                labels |= {
                    id(kw.value) for kw in node.keywords
                    if kw.arg == "prog" and isinstance(kw.value, ast.Constant)
                }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) in labels:
                continue
            if node.value.startswith("dbabrain.") and node.value.endswith(".cli"):
                offenders.append(f"{path.relative_to(DBABRAIN_ROOT)}:{node.lineno} {node.value}")
    assert offenders == [], (
        "common must not launch a dbabrain CLI: " + "; ".join(offenders))




# --------------------------------------------------------------------------- #
# The operator's rule for common.cli, 2026-09-24: "imports nothing but lib, runs no other CLI,
# calls no app, reads no config JSON". The app half is test_a_shared_layer_never_imports_an_app
# above; these are the other two halves, and the config half is tests/tree/test_common_layers.py.
# --------------------------------------------------------------------------- #
#: `common` imports `common` and `lib`, and nothing else in dbabrain - except here, and this may only
#: shrink. `cli.py` is the layer's composition root: eight commands load `dbabrain.config` to find
#: this node's data folder and store (the resolver tier, moved out in 0.24), and two read the root
#: package's `__version__`.
COMMON_OUTSIDE_IMPORTS: dict[str, frozenset[str]] = {
    # Empty since 0.24.0 - rule R04 is absolute. `common/cli.py` was the one entry: it imported
    # `dbabrain.config` and the root package's `__version__`; both are `lib`'s now (`lib/config.py`,
    # `lib/version.py`).
}


def _dbabrain_imports_of(path: Path) -> set[str]:
    """Top-level dbabrain modules a file imports - `dbabrain.lib.x` is `dbabrain.lib`, `import dbabrain` is `dbabrain`."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        for name in names:
            parts = name.split(".")
            if parts[0] == "dbabrain":
                found.add(".".join(parts[:2]))
    return found


@pytest.mark.parametrize("path", _files_under(frozenset({"common"})), ids=_relative)
def test_common_imports_only_common_and_lib(path: Path) -> None:
    allowed = {"dbabrain.common", "dbabrain.lib"} | COMMON_OUTSIDE_IMPORTS.get(_relative(path), frozenset())
    outside = sorted(_dbabrain_imports_of(path) - allowed)
    assert not outside, (
        f"{_relative(path)} imports {outside}. common imports nothing but lib (and itself): a fact "
        "it needs comes in the request, and the caller looks it up.")


def test_the_outside_imports_only_shrink() -> None:
    stale = {name: sorted(allowed - _dbabrain_imports_of(DBABRAIN_ROOT / name))
             for name, allowed in COMMON_OUTSIDE_IMPORTS.items()}
    stale = {name: gone for name, gone in stale.items() if gone}
    assert not stale, f"no longer imported - delete from COMMON_OUTSIDE_IMPORTS: {stale}"


def test_common_launches_no_python_module_by_any_spelling() -> None:
    """The literal check above sees `"dbabrain.x.cli"` and nothing else. A module name built at run
    time - `f"{python} -m {module}"`, `[sys.executable, "-m", name]` - or the one client that exists
    to launch a CLI, `lib.common_cli`, passes it untouched; the rule is about the launch, not the
    spelling. Text for a person is not a launch either, as with `prog=`: a usage text naming
    `common.cli` itself, or telling the reader which other command to run."""
    offenders = []
    for path in sorted((DBABRAIN_ROOT / "common").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        where = _relative(path)
        # Strings assigned to a *USAGE name are printed for a reader, never run.
        for_a_reader = {
            id(inner) for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id.endswith("USAGE") for target in node.targets)
            for inner in ast.walk(node.value)
        }
        for node in ast.walk(tree):
            if id(node) in for_a_reader:
                continue
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                module = getattr(node, "module", "") or ""
                names = {alias.name for alias in node.names}
                if "common_cli" in module or "common_cli" in names or "runpy" in names | {module}:
                    offenders.append(f"{where}:{node.lineno} imports a launcher ({module or names})")
            elif (isinstance(node, ast.Attribute) and node.attr == "executable"
                  and getattr(node.value, "id", "") == "sys"):
                offenders.append(f"{where}:{node.lineno} sys.executable")
            elif isinstance(node, ast.Constant) and node.value == "-m":
                offenders.append(f"{where}:{node.lineno} a '-m' argument")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                for chunk in node.value.split("-m dbabrain.")[1:]:
                    if not chunk.startswith("common.cli"):
                        offenders.append(f"{where}:{node.lineno} -m dbabrain.{chunk.split()[0][:40]}")
            elif isinstance(node, ast.JoinedStr):
                values = node.values
                for piece, following in zip(values, values[1:]):
                    if (isinstance(piece, ast.Constant) and isinstance(piece.value, str)
                            and piece.value.rstrip().endswith("-m")
                            and isinstance(following, ast.FormattedValue)):
                        offenders.append(f"{where}:{node.lineno} -m followed by a value built at run time")
    assert offenders == [], "common must not launch a Python module: " + "; ".join(offenders)

#: Direction inside the shared tier. `common` is the bottom: it answers from what it is given, so
#: it may not reach the store. `db` owns the runtime store and may use `common` as the library it
#: is — secrets, the severity vocabulary, the shared JSON-request parser.
#: `lib` is below both: it imports nothing at all (tests/lib/test_lib_is_pure.py).
SHARED_LAYER_ORDER = ("common", "db")


def test_the_shared_layers_do_not_import_each_other_both_ways() -> None:
    """`common` and `db` may not be mutually dependent — one direction only.

    They were, until 2026-08-15: `common/metric_store.py`, `sla_store.py` and
    `backup_restore_history.py` imported `db.backend`/`db.store` while `db/cli.py` imported
    `common.secret_text`. Nothing crashed — both ``__init__`` files are thin, so Python resolved it
    happily — and no test said a word. A cycle that runs is still a cycle: neither package can be
    reasoned about, packaged, or imported first without the other coming along.

    It was closed by moving the four store modules into `db`, which is where ORD 01 owns them
    anyway. One arrow was left, `db` -> `common`, and since 2026-09-28 not even that (the next test).
    """
    lower, upper = SHARED_LAYER_ORDER
    offenders = sorted(
        f"{_relative(path)} -> {name}"
        for path in _files_under(frozenset({lower}))
        for name in _imported_dbabrain_modules(path)
        if _top_package(name) == upper
    )
    assert not offenders, (
        f"`{lower}` imports `{upper}`: {offenders}. The shared tier is a stack, not a pair: "
        f"`{upper}` may import `{lower}`, never the reverse. If `{lower}` needs something from "
        f"`{upper}`, it needs it passed in as a value — that is the whole point of the layer."
    )


def test_db_does_not_import_common_either() -> None:
    """The two shared layers are independent both ways (rules R03, the operator, 2026-09-28).

    This test used to hold that `db` -> `common` was the one arrow left, and said to drop or
    restate it the day `db` stopped importing `common`. That day came: the three modules `db.cli`
    answered from moved into `db`, and the request reader into `lib.json_io`. So it is restated -
    `db` reaches `common` the way every app does, through `common.cli`, or not at all.
    """
    lower, upper = SHARED_LAYER_ORDER
    offenders = sorted(
        f"{_relative(path)} -> {name}"
        for path in _files_under(frozenset({upper}))
        for name in _imported_dbabrain_modules(path)
        if _top_package(name) == lower
    )
    assert not offenders, (
        f"`{upper}` imports `{lower}`: {offenders}. Neither shared layer imports the other (R03, R04); "
        f"what `{upper}` needs from `{lower}` is a `common.cli` command, or it belongs in `lib`."
    )


#: The row shapes the runtime store persists. They live in `db` beside the store that writes them
#: (moved from `common` on 2026-08-15, and from `dbabrain/contracts/` before that).
SHAPE_MODULES = ("job_runs.py", "metric_results.py", "metric_definitions.py", "sla_results.py")


@pytest.mark.parametrize("name", SHAPE_MODULES)
def test_a_shape_module_imports_nothing_at_all(name: str) -> None:
    """A row shape is a leaf: it may not import anything from ``dbabrain``, sibling included.

    Stricter than the rule for ``lib``, and deliberately so. ``db/store.py`` imports ``JobRun``,
    and ``common`` imports ``db``; the moment a shape reaches sideways for a helper, opening the
    store starts pulling that helper — and whatever it pulls — behind it. Today
    ``import dbabrain.db.store`` costs seven modules and no library code, which is the property that
    lets the lowest layer stay the lowest layer.

    The guard used to live in ``tests/tree/test_common_layers.py`` because the shapes used to live in
    ``common``. It moved with them: a rule left behind at the old address is a rule that stops
    being checked without anyone deciding to stop checking it.
    """
    path = DBABRAIN_ROOT / "db" / name
    assert path.exists(), f"shape module missing: db/{name}"
    offenders: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import):
            offenders |= {a.name for a in node.names if a.name.startswith("dbabrain")}
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                offenders.add("." * node.level + (node.module or ""))
            elif node.module and node.module.startswith("dbabrain"):
                offenders.add(node.module)
    assert not offenders, (
        f"db/{name} is a row shape but imports {sorted(offenders)}. Shapes are leaves — the store "
        "and its writer both depend on them, so anything they pull in is inherited by both. Move "
        "the behaviour to the store or to the writer and leave the shape a shape."
    )


def test_the_shape_module_list_has_not_silently_shrunk() -> None:
    """Deleting a shape and its entry together would leave this rule guarding nothing."""
    missing = [name for name in SHAPE_MODULES if not (DBABRAIN_ROOT / "db" / name).exists()]
    assert not missing, f"SHAPE_MODULES names files that no longer exist: {missing}"
