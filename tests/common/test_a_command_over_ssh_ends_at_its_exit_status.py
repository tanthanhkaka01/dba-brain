"""A command over SSH is over when its shell ends, not when the last process it started lets go (2.6.0.1).

Restore run 23605 waited 27 minutes on a database already open: the Oracle instance RMAN restarted inside
the session had inherited a descriptor on the session's stdout, so the channel never reached its end, and
``remote_exec`` read the output to its end before it looked at the exit status that had long since come.
Only the restore's two-hour limit would have ended it - as a failed step of a good restore. The status is
the end; what sshd still sends after it is read for a stated moment, and no longer than its EOF.
"""

import time

import pytest

from dbabrain.common import remote_exec as rx
from tests.common.test_common_remote_exec import _fake_paramiko

ACCESS = {"method": "ssh", "host": "192.0.2.7", "username": "oracle", "auth_type": "password", "password": "pw"}


def test_a_command_whose_child_keeps_the_channel_open_returns_at_its_status_with_its_output_whole(monkeypatch):
    # No ("eof",) ever: an instance holds the channel for as long as it runs.
    captured = _fake_paramiko(monkeypatch, events=[("out", b"Finished Duplicate Db\n"), ("err", b"note\n"),
                                                   ("status", 0)])
    started = time.monotonic()

    result = rx.run_command({**ACCESS, "output_after_exit_seconds": 0.3}, "rman auxiliary / cmdfile=x")

    assert time.monotonic() - started < 3
    assert (result.exit_code, result.stdout, result.stderr) == (0, "Finished Duplicate Db\n", "note\n")
    assert captured["channels"][0].closed  # the held channel is let go, not left on a borrowed session


def test_output_sshd_sends_after_the_status_is_still_read(monkeypatch):
    _fake_paramiko(monkeypatch, events=[("out", b"first\n"), ("status", 0), ("out", b"last\n"), ("eof",)])

    result = rx.run_command(ACCESS, "true")

    assert result.stdout == "first\nlast\n"


def test_an_ordinary_command_does_not_wait_the_moment_after_its_status(monkeypatch):
    # EOF right after the status: the stated moment is the most it waits, not what it always waits.
    _fake_paramiko(monkeypatch, stdout=b"ok\n")
    started = time.monotonic()

    result = rx.run_command({**ACCESS, "output_after_exit_seconds": 30}, "true")

    assert result.stdout == "ok\n" and time.monotonic() - started < 3


def test_a_long_output_is_read_to_its_last_byte(monkeypatch):
    body = b"".join(b"line %06d\n" % n for n in range(50_000))  # ~550 KB, many reads of a channel
    _fake_paramiko(monkeypatch, events=[("out", body[:200_000]), ("out", body[200_000:]), ("status", 0), ("eof",)])

    result = rx.run_command(ACCESS, "find / -type f")

    assert result.stdout.encode() == body


def test_the_streaming_run_follows_the_same_rule(monkeypatch):
    _fake_paramiko(monkeypatch, events=[("out", b"10 percent\n"), ("out", b"100 percent\n"), ("status", 0)])
    lines: list[str] = []

    with rx.open_session({**ACCESS, "output_after_exit_seconds": 0.3}) as session:
        result = session.run("restore", on_output=lines.append)

    assert lines == ["10 percent\n", "100 percent\n"] and result.exit_code == 0


def test_a_command_that_really_runs_past_its_limit_still_times_out_with_what_it_said(monkeypatch):
    _fake_paramiko(monkeypatch, events=[("out", b"still going\n")])  # no status: the shell never ends

    with pytest.raises(rx.RemoteCommandTimeoutError, match="timed out after 1 seconds") as raised:
        rx.run_command(ACCESS, "sleep 600", timeout_seconds=1)

    assert raised.value.stdout == "still going\n"


def test_a_failing_command_still_says_its_status_and_stderr(monkeypatch):
    _fake_paramiko(monkeypatch, stderr=b"RMAN-03002: failure of Duplicate Db\n", exit_code=1)

    result = rx.run_command(ACCESS, "rman")

    assert (result.exit_code, result.stderr) == (1, "RMAN-03002: failure of Duplicate Db\n")


@pytest.mark.parametrize("stated", ["-1", "601", "soon"])
def test_a_wrong_moment_after_the_status_is_refused_by_name(stated):
    with pytest.raises(rx.RemoteExecError, match="output_after_exit_seconds"):
        rx.RemoteAccess.from_json({**ACCESS, "output_after_exit_seconds": stated})
