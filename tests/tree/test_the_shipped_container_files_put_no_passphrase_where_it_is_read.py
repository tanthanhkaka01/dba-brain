"""The container files that ship start dbabrain without its passphrase on a command line or in a container's settings.

Why it matters: the passphrase opens every credential the node holds. `docker-compose.yml` and `docker/build_and_package.ps1`
showed `daemon --key "<passphrase>"`, and what a file shows is what its reader types: `ps` gives a command line to every
login of the host, `docker inspect` gives it to the `docker` group, and Docker keeps it on disk with the container's
settings. The rest of the tool had stopped long before. So the shipped compose file starts the daemon locked, waiting for
the passphrase in a file in memory, and no container file shows another way.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "docker-compose.yml"
FILES = [path for path in (COMPOSE, ROOT / "docker-compose.runtime.yml", ROOT / "Dockerfile",
                           *sorted((ROOT / "docker").glob("*"))) if path.is_file()]
#: The passphrase as an argument, or as a value Docker would keep.
SHOWN = re.compile(r"--key(?:[-_]base64)?[= ]|(?:-e|--env)[= ]DBABRAIN_(?:SECRET_KEY|KEY_BASE64)"
                   r"|^\s*-?\s*DBABRAIN_(?:SECRET_KEY|KEY_BASE64)\s*[:=]", re.MULTILINE)


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_no_container_file_shows_the_passphrase_as_an_argument_or_a_setting(path):
    found = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if SHOWN.search(line)]

    assert not found, f"{path.name}: {found}"


def test_the_shipped_compose_file_starts_the_daemon_locked_on_a_file_in_memory():
    text = COMPOSE.read_text(encoding="utf-8")
    unlock = re.search(r"^\s+DBABRAIN_UNLOCK_FILE: (\S+)$", text, re.MULTILINE).group(1)
    socket = re.search(r"^\s+DBABRAIN_SECRET_SOCKET: (\S+)$", text, re.MULTILINE).group(1)
    folder, options = re.search(r"^    tmpfs:\n      - ([^:\s]+):(\S+)$", text, re.MULTILINE).groups()

    assert unlock.startswith(folder + "/") and socket.startswith(folder + "/")
    uid = re.search(r"^ARG APP_UID=(\d+)$", (ROOT / "Dockerfile").read_text(encoding="utf-8"), re.MULTILINE).group(1)
    assert f"uid={uid}" in options and "mode=0700" in options, "the image's own user, and nobody else, reads it"


@pytest.mark.parametrize("line", [
    'docker compose run -d dbabrain daemon --key "<passphrase>"', "daemon --key-base64 QUJD", "daemon --key_base64=QUJD",
    "docker run -e DBABRAIN_SECRET_KEY dbabrain", "      DBABRAIN_SECRET_KEY: ${KEY}", "      - DBABRAIN_KEY_BASE64=QUJD"])
def test_a_line_that_would_show_it_is_recognised(line):
    assert SHOWN.search(line)
