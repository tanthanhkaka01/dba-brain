""""Not configured" is a state, not a failure — and the backup/restore app was the exception.

Reported on 2026-09-11 from a fresh install where the operator had just switched the backup/restore
command on:

    APP-BACKUP-RESTORE: error at 2026-09-11T03:58:20Z, still failing (1/1 failed in 24h)
        ERROR: 'prod_backup_share'

That string is the whole of the error text, and it is a dict key. It names neither the file that is
missing, nor the app that wanted it, nor what to put in it. `load_restore_configs` fell through to
parsing `RESTORE_PARSER_DEFAULTS` as if it were a restore entry, and the first required field it
read raised `KeyError`.

Two things were wrong and they compound:

* **The loader treated "nothing declared" as "one entry, malformed".** An install with no restore
  configured has no restore entries — an empty list, which every caller already handles.
* **`init` wrote no `restore_config.json` at all**, while `data/data_files.json` listed it as one
  of the toolkit's files. So an operator reading the manifest went looking for a file that was
  never created, and the only signal was a `KeyError` once a day.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.common import scaffold
from dbabrain.backup_restore import backup as backup_module
from dbabrain.backup_restore import config as config_module
from dbabrain.backup_restore import restore_script as script_module


@pytest.fixture
def empty_root(tmp_path, monkeypatch):
    """A tool root with a `data/` folder and nothing in it.

    `DEFAULT_RESTORE_CONFIG_PATH` is resolved once at import from the tool root, so `chdir` alone
    leaves the loader reading THIS repository's estate config — which is how a test for "nothing
    configured" quietly ran against fourteen real restore entries.
    """
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config_module, "DEFAULT_RESTORE_CONFIG_PATH", data / "restore_config.json")
    monkeypatch.setattr(backup_module, "DEFAULT_RESTORE_CONFIG_PATH", data / "restore_config.json",
                        raising=False)
    # `restore_script` imported the constant by value, so patching the config module alone left
    # the script-driven loader reading this repository's own fourteen entries.
    monkeypatch.setattr(script_module, "DEFAULT_RESTORE_CONFIG_PATH", data / "restore_config.json",
                        raising=False)
    return tmp_path


@pytest.mark.parametrize("command", ["restore-workflow"])
def test_a_manual_command_with_nothing_configured_says_so_rather_than_index_error(
        empty_root, monkeypatch, capsys, command):
    """The loader's `[]` is right for the scheduled `workflow`: nothing is due. A command asked to
    act on one restore has nothing to act on, and it reached `restore_configs[0]` - so the fix for
    `KeyError: 'prod_backup_share'` would have turned it into `IndexError: list index out of
    range`, equally silent about what is missing. It must fail, and name the file."""
    from dbabrain.backup_restore import cli
    from dbabrain.lib.config import DbaBrainConfig

    monkeypatch.setattr(cli, "load_config", lambda _path: DbaBrainConfig(
        log_dir=empty_root / "logs", runtime_dir=empty_root / "runtime",
        sqlite_path=empty_root / "runtime" / "dbabrain.sqlite"))
    monkeypatch.setattr(cli, "patch_stdout", lambda *a, **k: None)
    monkeypatch.setattr(cli, "setup_app_logger", lambda *a, **k: None)
    monkeypatch.setattr(cli, "emit_backup_restore_event", lambda **_k: None)

    assert cli.main([command, "--config", "config.json", "--restore-id", "ANY"]) == 1

    error = capsys.readouterr().err
    assert "IndexError" not in error and "list index out of range" not in error
    assert "data/restore_config.json" in error and command in error


def test_a_first_run_writes_the_file_the_manifest_promises(tmp_path):
    """`data_files.json` has listed `restore_config.json` all along; `init` did not write it.

    Empty is the content, not a placeholder: a restore target is an estate fact and there is no
    sensible default for somebody else's share, credential or instance. What the file carries is
    the shape and the word "empty", so an operator finds a file to edit rather than an absence to
    infer.
    """
    scaffold.initialise(tmp_path, app_name="probe")
    written = json.loads((tmp_path / "data" / "restore_config.json").read_text(encoding="utf-8"))

    assert written["backup_restore"] == {"backups": [], "restores": []}
    assert written["notes"], "the shape has to be written down somewhere the operator will look"

    manifest = json.loads((tmp_path / "data" / "data_files.json").read_text(encoding="utf-8"))
    listed = {item["file"] for item in (manifest.get("data_files") or manifest)}
    assert "restore_config.json" in listed


def test_the_workflow_signature_matches_what_the_cli_passes():
    """`run_workflow` and the CLI disagreed on a parameter name after the retention rename, which
    is a `TypeError` on the one path the daemon actually runs and no test exercised."""
    import inspect

    from dbabrain.backup_restore import cli, workflow

    accepted = set(inspect.signature(workflow.run_workflow).parameters)
    source = inspect.getsource(cli.main)
    call = source[source.index("summary = run_workflow("):]
    call = call[:call.index(")\n")]
    passed = {line.split("=")[0].strip() for line in call.splitlines()[1:] if "=" in line}

    unknown = {name for name in passed if name and not name.startswith("#")} - accepted
    assert not unknown, f"cli.main passes arguments run_workflow does not accept: {sorted(unknown)}"

