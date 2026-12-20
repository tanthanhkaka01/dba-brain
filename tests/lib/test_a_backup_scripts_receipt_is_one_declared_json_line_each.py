"""A backup script's receipt is JSON lines, each one held to its declaration (2.2, 1.620).

Until 2.2 a script printed ``FILE<TAB>db=...<TAB>path=...`` per file and ``RESULT=ok level=...`` at its end,
and Python split the text back into fields: a value holding a tab, a quote or a newline broke the line, a size
of "12G" was a size, and nothing said which step had not finished. The operator, 2026-12-15: *JSON in, JSON
out, declared in the shared config*, and where the tool has no JSON, *print a compact JSON string and load it
in Python*. So every script now prints ``{"backup_file": ...}`` per file and ``{"result": ...}`` as its last
line - ``output_script_line`` - built by its own helpers (bash ``json_text``, PowerShell 2 ``Get-JsonText``,
the 8i host's JScript ``jt``), and ``lib.script_receipt`` loads each line and checks it against the declaration.

These tests hold both halves: the reader refuses a line that breaks its object, and each script's helper
turns any text - quotes, backslashes, tabs, newlines, Vietnamese - into JSON that loads back to the same text.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import receipt_file, receipt_result

from dbabrain.lib import integrity, script_receipt

SCRIPTS = Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "backup_scripts"
BASH = shutil.which("bash")
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
CSCRIPT = shutil.which("cscript")
BASH_SCRIPTS = ["sqlserver/mssql_backup_database.sh", "postgresql/pg_basebackup_database.sh",
                "postgresql/pg_archive_wal.sh", "oracle/oracle_rman_database.sh", "oracle/oracle_rman_archivelog.sh"]
HARD = 'a "quoted" C:\\path\\x.bak\twith a tab\nand a line - Sao lưu đầy đủ'


# --------------------------------------------------------------------------- #
# The reader
# --------------------------------------------------------------------------- #
def test_a_receipt_is_read_one_json_line_at_a_time():
    out = "\n".join(["RMAN says something", receipt_file("APP", "FULL", "/b/a.bak"),
                     receipt_result(level="full", databases=["APP"], encrypted=False)])
    found = script_receipt.read(out, where="test")

    assert found["problems"] == []
    assert [f["path"] for f in found["backup_files"]] == ["/b/a.bak"]
    assert found["results"] == [{"status": "ok", "level": "full", "databases": ["APP"], "encrypted": False}]
    assert script_receipt.ended_ok(out)


def test_a_text_receipt_from_before_the_json_one_is_no_file_and_no_success():
    old = f"FILE\tdb=APP\ttype=FULL\tsize=1\tsha256={'a' * 64}\tverify=passed\tpath=/b/a.bak\nRESULT=ok level=full"

    assert integrity.parse_file_lines(old) == []
    assert not script_receipt.ended_ok(old)


@pytest.mark.parametrize("line, field", [
    (receipt_file("APP", "FULL", "/b/a.bak", size="12G"), "size"),
    (receipt_file("APP", "FULL", "/b/a.bak", encrypted="yes"), "encrypted"),
    (receipt_result(level=0), "level"),
    (receipt_result(status="okay"), "status"),
])
def test_a_receipt_line_that_breaks_its_declaration_is_a_problem_and_the_run_is_not_ok(line, field):
    out = line + "\n" + receipt_result(level="full")
    found = script_receipt.read(out, where="test")

    assert any(field in problem for problem in found["problems"]), found["problems"]
    assert not script_receipt.ended_ok(out), "a broken receipt never passes for a finished run"


def test_a_line_that_names_a_receipt_key_but_is_no_json_is_a_problem():
    out = '{"backup_file":{"db":"APP","path":"/b/a.bak"\n' + receipt_result(level="full")
    found = script_receipt.read(out, where="test")

    assert found["problems"] and "no JSON" in found["problems"][0]
    assert not script_receipt.ended_ok(out)


def test_two_receipt_objects_on_one_line_are_refused():
    line = json.dumps({"backup_file": json.loads(receipt_file("A", "FULL", "/b/a.bak"))["backup_file"],
                       "result": {"status": "ok"}})
    found = script_receipt.read(line, where="test")

    assert any("one receipt object per line" in problem for problem in found["problems"])


def test_only_the_last_result_speaks_for_the_run():
    early_ok = receipt_result(level="0") + "\n" + receipt_result("error", reason="RMAN failed")
    late_ok = receipt_result("error", reason="first try") + "\n" + receipt_result(level="0")

    assert not script_receipt.ended_ok(early_ok)
    assert script_receipt.ended_ok(late_ok)


def test_the_reason_of_a_refusal_is_read_from_stderr_as_the_scripts_die_writes_it():
    stderr = "some tool noise\n" + receipt_result("error", reason="backup_dir is not writable")

    assert script_receipt.error_reason("", stderr) == "backup_dir is not writable"
    assert script_receipt.error_reason("no receipt here") == ""


# --------------------------------------------------------------------------- #
# Each script's helper: any text in, JSON that loads back to it out
# --------------------------------------------------------------------------- #
def _bash_helpers(script: str) -> str:
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    return text[text.index("json_text() {"):text.index("die() {")]


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", BASH_SCRIPTS)
def test_each_bash_scripts_helpers_print_json_that_loads_back_to_the_same_value(script, tmp_path):
    value = tmp_path / "value.txt"
    value.write_bytes(HARD.encode("utf-8"))
    harness = "\n".join([
        _bash_helpers(script),
        f'v="$(cat "{value.as_posix()}"; printf x)"; v="${{v%x}}"',
        'printf \'{"t":%s,"n":%s,"z":%s,"bad":%s,"empty":%s,"y":%s,"no":%s,"what":%s}\\n\' '
        '"$(json_text "$v")" "$(json_int 0042)" "$(json_int 0)" "$(json_int 12G)" "$(json_int "")" '
        '"$(json_bool yes)" "$(json_bool false)" "$(json_bool maybe)"'])
    out = subprocess.run([BASH, "-s"], input=harness.encode("utf-8"), capture_output=True, timeout=60)

    assert out.returncode == 0, out.stderr.decode("utf-8", "replace")
    loaded = json.loads(out.stdout.decode("utf-8"))
    assert loaded == {"t": HARD, "n": 42, "z": 0, "bad": None, "empty": None, "y": True, "no": False, "what": None}


@pytest.mark.skipif(BASH is None, reason="needs bash")
@pytest.mark.parametrize("script", BASH_SCRIPTS)
def test_each_bash_scripts_refusal_is_a_json_result_on_stderr(script):
    text = (SCRIPTS / script).read_text(encoding="utf-8")
    die = next(line for line in text.splitlines() if line.startswith("die() {"))
    harness = "\n".join([_bash_helpers(script), die, 'die "the dump \\"x\\" is not there"'])
    out = subprocess.run([BASH, "-s"], input=harness.encode("utf-8"), capture_output=True, timeout=60)

    assert out.returncode == 1 and out.stdout == b""
    assert script_receipt.error_reason(out.stderr.decode("utf-8")) == 'the dump "x" is not there'


@pytest.mark.skipif(POWERSHELL is None, reason="needs PowerShell")
def test_the_windows_sql_server_scripts_helper_prints_json_that_loads_back_to_the_same_value(tmp_path):
    text = (SCRIPTS / "sqlserver" / "mssql_backup_database.ps1").read_text(encoding="utf-8")
    helpers = text[text.index("function Get-JsonText"):text.index("function Die")]
    value = tmp_path / "value.txt"
    value.write_bytes(HARD.encode("utf-8"))
    out_file = tmp_path / "out.json"
    script = tmp_path / "t.ps1"
    script.write_text("\n".join([
        helpers,
        f"$v = [IO.File]::ReadAllText('{value}', [Text.Encoding]::UTF8)",
        "$line = '{\"t\":' + (Get-JsonText $v) + ',\"n\":' + (Get-JsonInt '0042') + ',\"bad\":' + (Get-JsonInt '12G') + '}'",
        f"[IO.File]::WriteAllText('{out_file}', $line, (New-Object Text.UTF8Encoding $false))"]), encoding="utf-8-sig")
    run = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                         capture_output=True, timeout=120)

    assert run.returncode == 0, run.stderr.decode("utf-8", "replace")
    assert json.loads(out_file.read_text(encoding="utf-8")) == {"t": HARD, "n": 42, "bad": None}


@pytest.mark.skipif(os.name != "nt" or CSCRIPT is None, reason="needs cmd.exe and cscript")
@pytest.mark.parametrize("mode", ["file", "ok", "error"])
def test_the_8i_hosts_jscript_helper_prints_json_that_loads_back_to_the_same_value(tmp_path, mode):
    # The 8i hosts are Windows Server 2003: cmd.exe and cscript only. The helper is written by the script's
    # own `>"%HELPER%" echo` lines, run here as they run there.
    lines = [line for line in (SCRIPTS / "oracle" / "oracle_exp_windows.cmd").read_text(encoding="utf-8").splitlines()
             if line.startswith(('>"%HELPER%"', '> "%HELPER%"', '>>"%HELPER%"'))]
    helper = tmp_path / "h.js"
    maker = tmp_path / "mk.cmd"
    maker.write_text("@echo off\r\n" + f'set "HELPER={helper}"\r\n' + "\r\n".join(lines) + "\r\n", encoding="utf-8")
    assert subprocess.run(["cmd.exe", "/c", str(maker)], capture_output=True, timeout=60).returncode == 0
    plain = HARD.replace("đầy đủ", "day du").replace("lưu", "luu")   # cscript speaks the host's code page
    env = {**os.environ, "ORACLE_SID": "LBR", "SIZE": "0042", "VERIFY": "passed", "STARTED": "2026-12-16T01:00:00Z",
           "NOTE": plain, "DUMP": r"D:\dump\LBR_FULL.dmp", "EXP_NOTE": "with warnings", "RETENTION_DAYS": "7",
           "INSTANCE_METADATA": plain, "REASON": plain}
    out = subprocess.run([CSCRIPT, "//nologo", "//E:jscript", str(helper), mode], capture_output=True, env=env,
                         timeout=60).stdout.decode("mbcs", "replace").strip()
    [line] = out.splitlines()
    found = script_receipt.read(line, where="8i")

    assert found["problems"] == []
    if mode == "file":
        [item] = found["backup_files"]
        assert (item["size"], item["note"], item["path"], item["type"]) == (42, plain, r"D:\dump\LBR_FULL.dmp", "EXP_DUMP")
    elif mode == "ok":
        [result] = found["results"]
        assert (result["status"], result["export"], result["instance_metadata"]) == ("ok", "warnings", plain)
    else:
        assert script_receipt.error_reason(line) == plain
