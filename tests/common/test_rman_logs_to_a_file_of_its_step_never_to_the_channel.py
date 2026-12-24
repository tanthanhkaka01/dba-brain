"""An RMAN restore step writes its log to a private file of its own, never to the session's pipe (2.6.0.1).

``rman ... log=/dev/stdout`` opened the session's stdout once more, and a DUPLICATE restarts the instance
inside the session: its background processes inherited that descriptor and held the SSH channel open for
hours after RMAN had ended (restore runs 23605 and 23628). The step now prints the log after RMAN and ends
with RMAN's exit code; whatever RMAN started holds a file nobody waits on.
"""

import os
import shutil
import subprocess
import sys
import time

import pytest

from dbabrain.common.restorestep import oracle


def test_no_rman_command_writes_its_log_to_the_sessions_stdout():
    for auxiliary in (True, False):
        command = oracle._rman("EXIT;\n", auxiliary=auxiliary).command
        assert "/dev/stdout" not in command
        assert "</dev/null" in command and "umask 077" in command and "exit $rc" in command


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash") or not shutil.which("mktemp"),
                    reason="needs a POSIX bash - ci's Linux runners have it")
def test_a_child_rman_leaves_running_does_not_keep_the_step_waiting(tmp_path, monkeypatch):
    # A stand-in rman: writes its log where log= says, leaves a long-lived child behind holding
    # whatever rman's descriptors were - as the restarted instance did - and fails with 3.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "rman"
    fake.write_text(
        "#!/bin/bash\n"
        "for a in \"$@\"; do case \"$a\" in log=*) log=\"${a#log=}\";; esac; done\n"
        "printf 'Finished Duplicate Db\\nRMAN-03002: failure\\n' > \"$log\"\n"
        "echo 'on rman stdout'\n"
        "sleep 30 &\n"
        "exit 3\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr(oracle, "_WORK", str(tmp_path / "dbabrain_restore"))
    step = oracle._rman("EXIT;\n", auxiliary=True)
    started = time.monotonic()

    done = subprocess.run(["bash", "-c", step.command], input=step.stdin, capture_output=True, text=True, timeout=25,
                          env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"})

    assert time.monotonic() - started < 10
    assert done.returncode == 3
    assert "Finished Duplicate Db" in done.stdout and "on rman stdout" in done.stdout
    # The step's own files are gone: the log may carry what the script said (a decryption password).
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bin"]
