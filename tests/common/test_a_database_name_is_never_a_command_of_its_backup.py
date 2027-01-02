"""A database's name is whatever a login that may create a database typed, and the backup runs as an administrator.

Both SQL Server backup scripts put the name into their statement with no `]` doubled, and the Linux one also into the
text of a `sh -c`. So a name could end the bracket it stood in and go on as T-SQL of its own - run by the login that
takes the backup, which is commonly a sysadmin - or as a shell command of the engine's user. The Linux script also split
the list at spaces: a database named `a b` was backed up as `a` and as `b`, and so not at all.

The scripts are run here to their end, as they ship, against a made-up `sqlcmd` that answers the names, writes the file
a BACKUP names and records every batch it is given. What is asked of each name: one statement, that database's, whose
file lies in the folder of that name - or the name is refused, said, and the next database is backed up.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from dbabrain.lib import script_receipt

SCRIPTS = Path(__file__).resolve().parents[2] / "dbabrain" / "common" / "backup_scripts" / "sqlserver"
BASH = shutil.which("bash")
POWERSHELL = shutil.which("powershell.exe") if sys.platform == "win32" else None

#: One BACKUP of one database: one bracketed name, one literal, and options with no text of anybody's in them.
STATEMENT = re.compile(r"BACKUP (?:DATABASE|LOG) \[((?:[^\]]|\]\])*)\] TO DISK = '((?:[^']|'')*)' WITH INIT, [A-Z, ]+;")
VERIFY = re.compile(r"RESTORE VERIFYONLY FROM DISK = '((?:[^']|'')*)' WITH CHECKSUM;")

SHELL = "x'$(touch${IFS}PWNED)'y"
TSQL = "a]; ALTER SERVER ROLE sysadmin ADD MEMBER eve--"
VARIABLE = "v$(SQLCMDPASSWORD)w"
NAMES = ["ordinary", "a b", "x]y", "it's", "[z]", TSQL, VARIABLE]


def _said(name: str) -> str:
    """The engine's own words about a backup: the logical file name in them is the database owner's to choose."""
    return f"Processed 8 pages for database '{name}', file 'f\n{{\"backup_file\":{{\"db\":\"made up\"}}}}\n' on file 1."


# --------------------------------------------------------------------------- Linux
FAKE_SH = r'''#!/bin/bash
printf '%s\n' "$*" >> "$FAKE_ARGS"
q=""; while [ $# -gt 0 ]; do [ "$1" = "-Q" ] && { q="$2"; shift; }; shift; done
case "$q" in
  *"ORDER BY CASE"*) cat "$FAKE_PASSED" ;;
  *"FROM sys.databases"*) cat "$FAKE_NAMES"; exit "${FAKE_LIST_EXIT:-0}" ;;
  *EngineEdition*) echo 3 ;;
  *backupset*) case "$q" in *"= '${FAKE_NO_FULL:-none}'"*) echo 0 ;; *"= '${FAKE_NO_HISTORY:-none}'"*) echo "no answer" ;; *) echo 1 ;; esac ;;
  "BACKUP "*)
    printf '%s\0' "$q" >> "$FAKE_LOG"; cat "$FAKE_SAID"
    case "$q" in *"[${FAKE_FAIL:-none}]"*) printf '%s\n' "${FAKE_FAIL_SAYS:-}"
      [ -z "${FAKE_LEAVES:-}" ] || printf '%s' "$FAKE_LEAVES" > "$(printf '%s' "$q" | sed "s/^.* TO DISK = '//;s/' WITH INIT.*//;s/''/'/g")"; exit 1 ;; esac
    printf x > "$(printf '%s' "$q" | sed "s/^.* TO DISK = '//;s/' WITH INIT.*//;s/''/'/g")" ;;
  *) printf '%s\0' "$q" >> "$FAKE_LOG" ;;
esac
'''


def _run_sh(root: Path, names: list[str], level: str = "full", passed: tuple[str, ...] = (),
            **env: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    tools = root / "bin"
    tools.mkdir(exist_ok=True)
    fake = tools / "sqlcmd"
    fake.write_bytes(FAKE_SH.encode())
    fake.chmod(0o755)
    log, listed, said, args = (root / name for name in ("log", "names", "said", "args"))
    log.write_bytes(b"")
    listed.write_bytes("".join(f"[{name}]\n" for name in names).encode())
    said.write_bytes((_said("d") + "\n").encode())
    (root / "passed").write_bytes("".join(f"{line}\n" for line in passed).encode())
    done = subprocess.run(
        [BASH, (SCRIPTS / "mssql_backup_database.sh").as_posix()], cwd=root, capture_output=True, timeout=120,
        env={**os.environ, "BACKUP_FILES_READABLE_BY": "owner", "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "FAKE_LOG": log.as_posix(),
             "FAKE_NAMES": listed.as_posix(), "FAKE_SAID": said.as_posix(), "FAKE_ARGS": args.as_posix(),
             "FAKE_PASSED": (root / "passed").as_posix(),
             "BACKUP_DIR": (root / "bk").as_posix(), "BACKUP_LEVEL": level, "MSSQL_USER": "backup_login",
             "MSSQL_PASSWORD": "made-up", **env})
    done.stdout, done.stderr = done.stdout.decode("utf-8"), done.stderr.decode("utf-8")
    assert all(" -x " in line for line in args.read_text(encoding="utf-8").splitlines() if " -Q " in line), (
        "a $(NAME) in a name is a variable of sqlcmd's own without -x")
    return done, [batch for batch in log.read_bytes().decode("utf-8").split("\0") if batch]


needs_bash = pytest.mark.skipif(BASH is None, reason="no bash on this machine")


def _backed_up(batches: list[str], *, separator: str = "/") -> list[str]:
    """The names of the databases the batches back up, each batch held to be one statement about that name alone."""
    found = []
    for batch in batches:
        if VERIFY.fullmatch(batch) or batch == "SELECT 1;" or "xp_create_subdir" in batch:
            continue
        match = STATEMENT.fullmatch(batch)
        assert match, f"more than one statement, or another one: {batch}"
        name, path = match.group(1).replace("]]", "]"), match.group(2).replace("''", "'")
        folder, kind, file_name = path.split(separator)[-3:]
        assert folder == name and re.fullmatch(re.escape(f"{name}_{kind}_") + r"\d{8}_\d{6}Z\.(bak|trn)", file_name), path
        found.append(name)
    return found


@needs_bash
@pytest.mark.parametrize("level, folder, ext", [("full", "FULL", "bak"), ("diff", "DIFF", "bak"), ("log", "LOG", "trn")])
def test_linux_each_name_is_one_statement_of_its_own_database(tmp_path, level, folder, ext):
    names = [*NAMES, SHELL]
    done, batches = _run_sh(tmp_path, names, level)

    assert _backed_up(batches) == names
    assert done.returncode == 0, done.stderr
    answer = script_receipt.read(done.stdout, where="t")
    assert answer["problems"] == [], "a line of the engine's own words was read as the script's receipt"
    assert [item["db"] for item in answer["backup_files"]] == names
    assert answer["results"][-1]["databases"] == names
    for item in answer["backup_files"]:
        assert Path(item["path"]).parent == tmp_path / "bk" / item["db"] / folder and item["path"].endswith(ext)
        assert item["size"] == 1 and len(item["sha256"]) == 64 and item["verify"] == "passed"


@needs_bash
def test_linux_no_name_is_run_by_the_shell(tmp_path):
    """The retention's `ls` and `find` held the name inside the text `sh -c` runs: this name made a file there."""
    for per_type in ({}, {f"RETENTION_{kind}_SECONDS": "60" for kind in ("FULL", "DIFF", "LOG")}):
        done, _ = _run_sh(tmp_path, [SHELL, "ordinary"], **per_type)

        assert done.returncode == 0 and not done.stderr, done.stderr
        assert not [path for path in tmp_path.rglob("*") if path.name == "PWNED"]
        assert f"retention: {SHELL} " in done.stdout


@needs_bash
@pytest.mark.parametrize("name", ["sl/ash", "../up", "..", ".", "ba\\ck", "two\x01lines", "tab\there", " in front", ""])
def test_linux_a_name_that_is_no_folder_is_refused_and_the_next_database_is_backed_up(tmp_path, name):
    done, batches = _run_sh(tmp_path, [name, "ordinary"])

    assert _backed_up(batches) == ["ordinary"]
    assert done.returncode == 1
    shown = "'" + re.sub(r"[\x00-\x1f]", "?", name) + "'"
    assert shown in script_receipt.error_reason(done.stdout, done.stderr), "the run's error does not name it"
    assert {path.relative_to(tmp_path / "bk").parts[0] for path in (tmp_path / "bk").rglob("*.bak")} == {"ordinary"}


@needs_bash
def test_linux_a_list_that_cannot_be_read_is_an_error_not_an_empty_server(tmp_path):
    """sqlcmd's exit code was lost to the `sed` after it: a list that failed was *no database to back up*, and ok."""
    done, batches = _run_sh(tmp_path, [], FAKE_LIST_EXIT="1")

    assert done.returncode == 1 and not _backed_up(batches)
    assert "cannot read which databases this instance has" in script_receipt.error_reason(done.stderr)
    # An empty server is told apart from it: a failure of its own since 2.10.0.7, by its own reason.
    empty, _ = _run_sh(tmp_path, [])
    assert empty.returncode == 1
    assert "the instance has no user database" in script_receipt.error_reason(empty.stderr)


@needs_bash
def test_linux_a_backup_the_engine_refused_is_a_failure_whatever_its_words_pass_through(tmp_path):
    """The engine's words go through a `sed` that marks them, and a pipe's own exit code is the `sed`'s."""
    done, _ = _run_sh(tmp_path, ["a b", "ordinary"], FAKE_FAIL="a b")

    assert done.returncode == 1 and "ERROR backup failed: a b (full)" in done.stderr
    assert [item["db"] for item in script_receipt.read(done.stdout, where="t")["backup_files"]] == ["ordinary"]


KILLED = "Msg 596, Level 21, State 1, Server S, Line 1\nCannot continue the execution because the session is in the kill state."
FULL_DISK = ("Msg 3202, Level 16, State 1, Server S, Line 1\nWrite on \"/bk/a.bak\" failed: 112(There is not enough space on the disk.)\n"
             "BACKUP DATABASE is terminating abnormally.")


@needs_bash
@pytest.mark.parametrize("says, leaves, reason", [(KILLED, "", "Msg 596"), (FULL_DISK, "half a file", "not enough space on the disk")], ids=["killed", "disk full"])
def test_linux_a_backup_cut_by_a_kill_or_a_full_disk_fails_by_its_reason_and_half_a_file_is_no_backup(tmp_path, says, leaves, reason):
    """UC-230-TC09, TC11: the next database is taken, the run fails and names the one that was cut, and what stands in the folder of it is in
    no receipt, so that no catalogue ever offers it."""
    done, batches = _run_sh(tmp_path, ["cut", "ordinary"], FAKE_FAIL="cut", FAKE_FAIL_SAYS=says, FAKE_LEAVES=leaves)

    assert _backed_up(batches) == ["cut", "ordinary"] and done.returncode == 1
    assert "ERROR backup failed: cut (full)" in done.stderr and reason in done.stdout + done.stderr
    assert [item["db"] for item in script_receipt.read(done.stdout, where="t")["backup_files"]] == ["ordinary"]
    assert not [batch for batch in batches if VERIFY.fullmatch(batch) and "/cut/" in batch], "nor is it proven as one"


@needs_bash
def test_linux_the_names_a_job_states_are_split_at_its_commas_alone(tmp_path):
    done, batches = _run_sh(tmp_path, ["another"], MSSQL_DATABASES="a b, x]y ,ordinary")

    assert done.returncode == 0, done.stderr
    assert _backed_up(batches) == ["a b", "x]y", "ordinary"]


# --------------------------------------------------------------------------- Windows
#: A real .exe, as Windows' own rules for an argument with a quote in it are a part of what is tested.
FAKE_CS = r'''
using System; using System.IO; using System.Text; using System.Text.RegularExpressions;
public static class Fake { public static int Main(string[] args) {
  string q = ""; bool x = false;
  for (int i = 0; i < args.Length; i++) { if (args[i] == "-Q" && i + 1 < args.Length) q = args[i + 1]; if (args[i] == "-x") x = true; }
  Console.OutputEncoding = new UTF8Encoding(false);
  if (q.Contains("SELECT 1")) return 0;
  if (!x) { Console.WriteLine("no -x"); return 1; }
  if (q.Contains("ORDER BY CASE")) { Console.Write(File.ReadAllText(Environment.GetEnvironmentVariable("FAKE_PASSED"))); return 0; }
  if (q.Contains("FROM sys.databases")) { Console.Write(File.ReadAllText(Environment.GetEnvironmentVariable("FAKE_NAMES"))); return 0; }
  if (q.Contains("EngineEdition")) { Console.WriteLine("3"); return 0; }
  if (q.Contains("backupset")) {
    Console.WriteLine(q.Contains("= '" + Environment.GetEnvironmentVariable("FAKE_NO_FULL") + "'") ? "0" :
                      q.Contains("= '" + Environment.GetEnvironmentVariable("FAKE_NO_HISTORY") + "'") ? "no answer" : "1"); return 0; }
  string cut = Environment.GetEnvironmentVariable("FAKE_CUT");
  if (cut != null && q.StartsWith("BACKUP ") && q.Contains("[" + cut + "]")) {
    Console.Error.WriteLine("Sqlcmd: Error: Communication link failure"); return 1; }
  File.AppendAllText(Environment.GetEnvironmentVariable("FAKE_LOG"), q + "\0");
  Match m = Regex.Match(q, "xp_create_subdir '((?:[^']|'')*)'");
  if (m.Success) Directory.CreateDirectory(m.Groups[1].Value.Replace("''", "'"));
  m = Regex.Match(q, "^BACKUP .* TO DISK = '((?:[^']|'')*)' WITH INIT");
  if (m.Success) File.WriteAllText(m.Groups[1].Value.Replace("''", "'"), "x");
  return 0;
} }
'''


@pytest.fixture(scope="module")
def fake_exe(tmp_path_factory) -> Path:
    if POWERSHELL is None:
        pytest.skip("Windows PowerShell only")
    folder = tmp_path_factory.mktemp("exe")
    (folder / "fake.cs").write_text(FAKE_CS, encoding="utf-8")
    done = subprocess.run(
        [POWERSHELL, "-NoProfile", "-Command", f"Add-Type -OutputType ConsoleApplication -OutputAssembly '{folder}\\sqlcmd.exe' "
         f"-TypeDefinition (Get-Content -Raw '{folder}\\fake.cs')"], capture_output=True, text=True, timeout=120)
    assert (folder / "sqlcmd.exe").is_file(), done.stdout + done.stderr
    return folder


def _run_ps1(root: Path, tools: Path, names: list[str], level: str = "full", passed: tuple[str, ...] = (),
             **env: str) -> tuple[subprocess.CompletedProcess, list[str]]:
    log, listed = root / "log", root / "names"
    log.write_bytes(b"")
    listed.write_bytes("".join(f"[{name}]\r\n" for name in names).encode())
    (root / "passed").write_bytes("".join(f"{line}\r\n" for line in passed).encode())
    done = subprocess.run(
        [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPTS / "mssql_backup_database.ps1")],
        cwd=root, capture_output=True, text=True, timeout=180,
        env={**os.environ, "BACKUP_FILES_READABLE_BY": "owner", "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "FAKE_LOG": str(log), "FAKE_NAMES": str(listed),
             "FAKE_PASSED": str(root / "passed"),
             "BACKUP_DIR": str(root / "bk"), "BACKUP_LEVEL": level, **env})
    return done, [batch for batch in log.read_bytes().decode("utf-8").split("\0") if batch]


@pytest.mark.parametrize("level", ["full", "log"])
def test_windows_each_name_is_one_statement_of_its_own_database(tmp_path, fake_exe, level):
    done, batches = _run_ps1(tmp_path, fake_exe, NAMES, level)

    assert _backed_up(batches, separator="\\") == NAMES
    assert done.returncode == 0, done.stdout + done.stderr
    answer = script_receipt.read(done.stdout, where="t")
    assert [item["db"] for item in answer["backup_files"]] == NAMES and answer["problems"] == []
    assert answer["results"][-1] == {"status": "ok", "level": level, "databases": NAMES, "encrypted": False}


def test_windows_a_name_that_is_no_folder_is_refused_and_the_next_database_is_backed_up(tmp_path, fake_exe):
    """A double quote ends the argument it stands in, so the rest of the name was another argument of sqlcmd's; a dot at
    the end is dropped by Windows, so `HR.` wrote into the folder of `HR`; a space in front the engine drops from the
    file it writes."""
    refused = ['a" -o "b', "sl/ash", "ba\\ck", "..", "HR.", " in front", "c:d", "st*r", "two\x01lines", ""]
    done, batches = _run_ps1(tmp_path, fake_exe, [*refused, "HR"])

    assert _backed_up(batches, separator="\\") == ["HR"]
    assert done.returncode == 1
    reason = " ".join(script_receipt.error_reason(done.stderr.replace("\r\n", "\n")).split())
    for name in refused:
        assert "'" + name.replace("\x01", "?") + "'" in reason, (name, done.stderr)
    assert [path.name for path in (tmp_path / "bk").iterdir()] == ["HR"]


def test_windows_a_line_on_stderr_is_one_databases_failure_not_the_end_of_the_run(tmp_path, fake_exe):
    """sqlcmd writes a broken connection to stderr. Merged into the output under `Stop` it is a terminating error: a
    database whose backup broke ended the script there, with the ones after it never tried and no result said."""
    done, batches = _run_ps1(tmp_path, fake_exe, ["a b", "broken", "ordinary"], FAKE_CUT="broken")

    assert _backed_up(batches, separator="\\") == ["a b", "ordinary"]
    said = " ".join(done.stderr.split())
    assert done.returncode == 1 and "ERROR backup failed: broken (full) - Sqlcmd: Error: Communication link failure" in said
    assert script_receipt.error_reason(done.stderr.replace("\r\n", "\n")).startswith("one or more full backups failed.")


# --------------------------------------------------------------------------- a DIFF and the full it stands on
BASELESS = {"FAKE_NO_FULL": "no FULL backup exists for it's", "FAKE_NO_HISTORY": "cannot read the backup history of it's"}


def _the_diff_of_the_others(done, batches, separator, said):
    assert _backed_up(batches, separator=separator) == ["a b", "ordinary"], "one database's state stopped the others' DIFF"
    assert done.returncode == 1 and f"ERROR not backed up, {said}" in " ".join(done.stderr.split())
    reason = script_receipt.error_reason(done.stderr.replace("\r\n", "\n"))
    assert "Not backed up, no FULL backup of it is known to the server" in reason and "'it's'. Run the full job first." in reason
    assert not script_receipt.read(done.stdout, where="t")["results"], "a run with a database left out is no ok"


@needs_bash
@pytest.mark.parametrize("which, said", BASELESS.items())
def test_linux_a_database_with_no_full_is_refused_and_the_others_get_their_diff(tmp_path, which, said):
    done, batches = _run_sh(tmp_path, ["a b", "it's", "ordinary"], "diff", **{which: "it''s"})
    _the_diff_of_the_others(done, batches, "/", said)


@pytest.mark.parametrize("which, said", BASELESS.items())
def test_windows_a_database_with_no_full_is_refused_and_the_others_get_their_diff(tmp_path, fake_exe, which, said):
    done, batches = _run_ps1(tmp_path, fake_exe, ["a b", "it's", "ordinary"], "diff", **{which: "it''s"})
    _the_diff_of_the_others(done, batches, "\\", said)


def test_the_two_scripts_ask_for_the_names_in_the_same_words():
    """Each name in brackets and its line breaks made one character: nothing a line loses is a part of a name."""
    asked = [re.search(r"SELECT (N'\['.*?) FROM sys\.databases", path.read_text(encoding="utf-8")).group(1)
             for path in sorted(SCRIPTS.glob("mssql_backup_database.*"))]
    assert asked[0] == asked[1] and "NCHAR(13)" in asked[0] and "NCHAR(10)" in asked[0]


def test_a_line_of_a_receipt_ends_at_a_line_feed_alone():
    """U+2028 and U+0085 may stand in a database's name and unescaped in a JSON text; Python's `splitlines` ends a line at
    them, so the receipt of such a database was two halves and its whole run failed."""
    line = json.dumps({"result": {"status": "ok", "level": "full", "databases": ["a\u2028b\u0085c"], "encrypted": False}},
                      ensure_ascii=False)
    answer = script_receipt.read(f"-- first\r\n{line}\r\n", where="t")
    assert answer["problems"] == [] and answer["results"][-1]["databases"] == ["a\u2028b\u0085c"]


# --------------------------------------------------------------------------- a retry's names
#: What a retry leaves out, each a text the name of another database holds a part of, or a pattern to a shell.
LEFT_OUT = ["a b", "x]y", "it's", "[z]", VARIABLE, "st,op"]
TAKEN = ["a", "HR", "x", "z", "st", "A B"]
LISTED = [name for name in TAKEN + LEFT_OUT if "," not in name]


@needs_bash
@pytest.mark.parametrize("stated", [False, True], ids=["found", "stated"])
def test_linux_a_retry_leaves_out_the_names_it_is_given_and_no_other(tmp_path, stated):
    names = LISTED if stated else sorted(TAKEN + LEFT_OUT)
    done, batches = _run_sh(tmp_path, names, "log", MSSQL_TAKEN_ALREADY="\n".join(LEFT_OUT),
                            **({"MSSQL_DATABASES": ",".join(names)} if stated else {}))

    assert done.returncode == 0, done.stderr
    assert sorted(_backed_up(batches)) == sorted(TAKEN) == sorted(script_receipt.read(done.stdout, where="t")["results"][-1]["databases"])


@needs_bash
def test_linux_a_retry_with_nothing_left_ends_ok(tmp_path):
    done, batches = _run_sh(tmp_path, ["HR"], MSSQL_TAKEN_ALREADY="HR")

    assert done.returncode == 0 and _backed_up(batches) == []
    assert script_receipt.read(done.stdout, where="t")["results"][-1]["status"] == "ok"


@pytest.mark.parametrize("stated", [False, True], ids=["found", "stated"])
def test_windows_a_retry_leaves_out_the_names_it_is_given_and_no_other(tmp_path, fake_exe, stated):
    names = LISTED if stated else sorted(TAKEN + LEFT_OUT)
    done, batches = _run_ps1(tmp_path, fake_exe, names, "log", MSSQL_TAKEN_ALREADY="\n".join(LEFT_OUT),
                             **({"MSSQL_DATABASES": ",".join(names)} if stated else {}))

    assert done.returncode == 0, done.stdout + done.stderr
    assert sorted(_backed_up(batches, separator="\\")) == sorted(TAKEN)
    assert script_receipt.read(done.stdout, where="t")["results"][-1]["status"] == "ok"


# --------------------------------------------------------------------------- no database to back up (2.10.0.7)
#: What the engine says of the databases a run passed over, the broken ones first.
BROKEN = ("[HR] SUSPECT, FULL", "[PAY] RECOVERY_PENDING, FULL", "[OLD] ONLINE, read-only, SIMPLE")
NO_LOG_CHAIN = ("[OLD] ONLINE, read-only, FULL", "[WEB] ONLINE, SIMPLE")

#: (level, what was passed over, what the failure says - or nothing: the run ends ok, as it did)
NOTHING_TAKEN = [
    ("full", BROKEN, ("[HR] SUSPECT, FULL", "[PAY] RECOVERY_PENDING, FULL", "[OLD] ONLINE, read-only, SIMPLE")),
    ("diff", BROKEN, ("[HR] SUSPECT, FULL",)),
    ("log", BROKEN, ("[HR] SUSPECT, FULL",)),
    ("full", (), ("the instance has no user database, or this login sees none",)),
    ("log", NO_LOG_CHAIN, ()),
    ("log", (), ()),
]


def _ended(done: subprocess.CompletedProcess, batches: list[str], level: str, says: tuple[str, ...]) -> None:
    """A run that backed nothing up: failed and naming what it passed over, or ok where no log is to be had."""
    assert not [batch for batch in batches if batch.startswith("BACKUP ")]
    if not says:
        assert done.returncode == 0, done.stdout + done.stderr
        assert script_receipt.read(done.stdout, where="t")["results"][-1]["status"] == "ok"
        return
    assert done.returncode == 1, done.stdout + done.stderr
    # Windows PowerShell wraps a long line of stderr when nobody reads it at a terminal.
    said = re.sub(r"\s+", " ", done.stderr)
    assert f"no database to back up at level {level}" in said and '"status":"error"' in said
    for part in says:
        assert part in said, said


@needs_bash
@pytest.mark.parametrize(("level", "passed", "says"), NOTHING_TAKEN)
def test_linux_a_backup_that_finds_no_database_fails_and_names_what_it_passed_over(tmp_path, level, passed, says):
    """It ended ok: an instance whose databases were all SUSPECT was backed up every night, by its record."""
    done, batches = _run_sh(tmp_path, [], level, passed)

    _ended(done, batches, level, says)


@pytest.mark.parametrize(("level", "passed", "says"), NOTHING_TAKEN)
def test_windows_a_backup_that_finds_no_database_fails_and_names_what_it_passed_over(tmp_path, fake_exe, level, passed, says):
    done, batches = _run_ps1(tmp_path, fake_exe, [], level, passed)

    _ended(done, batches, level, says)


def test_windows_a_retry_with_nothing_left_ends_ok(tmp_path, fake_exe):
    done, batches = _run_ps1(tmp_path, fake_exe, ["HR"], MSSQL_TAKEN_ALREADY="HR")

    assert done.returncode == 0 and _backed_up(batches, separator="\\") == []


def test_the_two_scripts_ask_why_a_database_was_passed_over_in_the_same_words():
    asked = [re.sub(r"\s+", " ", re.search(r"SELECT N'\[' \+ REPLACE\(REPLACE\(name.*?name;", (SCRIPTS / f"mssql_backup_database.{ext}")
                                          .read_text(encoding="utf-8"), re.S).group(0)) for ext in ("sh", "ps1")]
    assert asked[0] == asked[1]
