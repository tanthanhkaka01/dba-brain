"""R61: a restore, a copy, a prune and a release act on a catalog row only when it verifies against the node's data key.

The behaviour is held in ``tests/backup_restore/test_a_restore_refuses_an_unsigned_catalog_row_by_name.py``; this
holds the tree to it. Read the code rather than run it: a new path that copies or deletes a backup file is a module
nobody wrote a test for yet, and that is exactly the path a copy of the code would take round the readers' check
(2.4.0.1 - the operator, 2026-12-18: *only to stop others changing the code and using it without registering*). So
every door that acts on a row is named here with the call that checks it, and every function of
``dbabrain/backup_restore`` that sends a delete command is named with why it may - a new one fails until it is
added, with its reason, by a person who read it.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACKAGE = REPO / "dbabrain" / "backup_restore"

#: Each door that acts on a catalog row: ``(module, function) -> the call that checks the row first``.
DOORS = {
    ("copy_gate", "copy_verified_batch"): "refuse_unsigned",
    ("prune", "_prune_one"): "unsigned_paths",
    ("offload", "release_sources"): "file_verdicts",
    ("offload", "prune_repository"): "file_verdicts",
    ("restore_by_id", "_where_it_lands"): "plan_verdicts",
}

#: Every function here that sends a delete command, and why it may.
DELETES = {
    ("offload", "release_sources"): "a released source: its row and its copy's verified first (a door)",
    ("offload", "_release_directory"): "a base backup directory's files, called only by release_sources",
    ("offload", "prune_repository"): "a repository copy past its retention: its row verified first (a door)",
    ("verified_cleanup", "delete_files"): "prune's files (withheld: the rows that do not verify) and a restore's "
                                          "own staged copies on its target",
    ("backup", "discard_unproven"): "a backup file that never proved itself - no row a restore may use",
    ("certificate_take", "take_certificate"): "the engine's certificate export once read into the store",
    ("repository_encryption", "_encrypt_row"): "a plain repository copy once its encrypted copy is proven - the "
                                               "bytes stay, sealed",
    ("restore_by_id", "_remove_staged_key"): "the key a restore staged on its target for itself",
}

_DELETE_COMMANDS = {"delete-verified-file", "delete-verified-files", "delete-file"}


def _functions(module: str) -> dict[str, ast.FunctionDef]:
    tree = ast.parse((PACKAGE / f"{module}.py").read_text(encoding="utf-8"))
    return {node.name: node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _calls(function: ast.AST) -> list[ast.Call]:
    return sorted((node for node in ast.walk(function) if isinstance(node, ast.Call)),
                  key=lambda node: (node.lineno, node.col_offset))


def _name(call: ast.Call) -> str:
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


@pytest.mark.parametrize(("module", "function"), sorted(DOORS))
def test_each_door_checks_the_row_before_it_acts(module, function):
    found = _functions(module).get(function)
    assert found is not None, f"{module}.{function} is gone - name the door that replaced it in DOORS"
    names = [_name(call) for call in _calls(found)]
    assert DOORS[(module, function)] in names, (
        f"{module}.{function} acts on catalog rows without {DOORS[(module, function)]}() - R61")


def test_the_copy_gate_refuses_before_it_hashes_anything():
    calls = [_name(call) for call in _calls(_functions("copy_gate")["copy_verified_batch"])]
    assert calls.index("refuse_unsigned") < calls.index("hash_sources"), (
        "the whole run is refused before its first file is asked")


def test_prune_hands_the_rows_that_do_not_verify_to_the_delete_as_withheld():
    deletes = [call for call in _calls(_functions("prune")["_prune_one"]) if _name(call) == "delete_files"]
    assert deletes and all(any(word.arg == "withheld" for word in call.keywords) for call in deletes), (
        "prune never deletes a file whose row does not verify, not even forced")


def test_every_function_that_sends_a_delete_is_named_with_why():
    found = set()
    for path in sorted(PACKAGE.glob("*.py")):
        for name, function in _functions(path.stem).items():
            if any(isinstance(node, ast.Constant) and node.value in _DELETE_COMMANDS for node in ast.walk(function)):
                found.add((path.stem, name))
    assert found - set(DELETES) == set(), (
        f"a new path deletes backup files: {sorted(found - set(DELETES))} - check the row first (R61) and name it")
    assert set(DELETES) - found == set(), f"named but no longer deleting: {sorted(set(DELETES) - found)}"
