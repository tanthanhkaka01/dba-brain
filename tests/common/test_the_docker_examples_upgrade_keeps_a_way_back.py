"""``examples/docker-node/upgrade.sh`` leaves the node as it was, or a whole way back (2.10.0.33).

The walkthrough's backup was a ``tar`` without ``sudo`` over files of uid 10001: the secret store was left out of it, with a line nobody
read, and the SQLite store in ``runtime/`` was never in it. The script is run here with a made-up ``docker``, which writes down what it is
asked; on 2026-12-28 it was run with Docker on a lab host, 2.9.0 to 2.10.0 and back.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "examples" / "docker-node" / "upgrade.sh"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None or not SCRIPT.is_file(), reason="needs bash and the example")

DOCKER = r"""#!/usr/bin/env bash
echo "$*" >> "$FAKE/calls"
case "$*" in
  *"exec "*"--version"*) cat "$FAKE/runs" ;;
  "run "*"--version"*) echo 2.11.0 ;;
  *"python -c"*) [ "$DBABRAIN_SECRET_KEY" = right ] ;;
  *store-info*) echo "backend            : ${FAKE_BACKEND:-sqlite}" ;;
  *"ps --status"*) echo dbabrain ;;
  "inspect"*Running*) echo "true 0" ;;
  "inspect"*) echo sha256:made ;;
  *upgrade-config*dry_run*) echo '{"moved": true}' > data/app_commands.json; exit ${FAKE_CONFLICT:-0} ;;
  "compose up"*) sed -n 's/^DBABRAIN_TAG=//p' .env > "$FAKE/runs" ;;
esac
"""


def _said(path):
    """A path as the script's own shell names it: ``D:/x`` is another machine to GNU tar."""
    text = path.as_posix()
    return f"/{text[0].lower()}{text[2:]}" if text[1:2] == ":" else text


@pytest.fixture
def node(tmp_path):
    root, fake = tmp_path / "node", tmp_path / "fake"
    (root / "data").mkdir(parents=True)
    (root / "runtime").mkdir()
    (root / "assets").mkdir()
    fake.mkdir()
    for name, text in {"docker-compose.yml": "services: {}\n", ".env": "DBABRAIN_TAG=latest\n", "config.json": "{}\n", "data/app_commands.json": "{}\n",
                       "data/encrypted_secret_text.json": "sealed\n", "runtime/dbabrain.sqlite": "the store\n", "runtime/dbabrain.sqlite-wal": "its log\n"}.items():
        (root / name).write_text(text, "utf-8", newline="\n")
    (fake / "runs").write_text("2.10.0\n", "utf-8", newline="\n")
    for name, text in {"docker": DOCKER, "sudo": '#!/usr/bin/env bash\nexec "$@"\n', "sleep": "#!/usr/bin/env bash\n"}.items():
        (fake / name).write_text(text, "utf-8", newline="\n")
        (fake / name).chmod(0o755)

    def run(*args, key="right", **env):
        done = subprocess.run([BASH, SCRIPT.as_posix(), "--yes", *args], cwd=root, capture_output=True, text=True, timeout=60,
                              env={**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "FAKE": fake.as_posix(), "DBABRAIN_SECRET_KEY": key,
                                   "DBABRAIN_BACKUPS": _said(tmp_path / "kept"), "HOME": tmp_path.as_posix(), **env})
        return done.returncode, done.stderr + done.stdout, (fake / "calls").read_text("utf-8").splitlines()

    run.root, run.kept = root, tmp_path / "kept"
    return run


def _stated(root):
    return (root / ".env").read_text("utf-8").strip()


@pytest.mark.parametrize("asked, why", [({"key": "wrong"}, "that passphrase does not open"), ({"FAKE_BACKEND": "postgresql"}, "pg_dump"),
                                        ({"FAKE_BACKEND": "other"}, "names no backend")])
def test_what_is_not_as_it_needs_stops_it_before_the_node_is_touched(node, asked, why):
    code, said, calls = node("2.11.0", **asked)
    assert code == 1 and why in said
    assert not [call for call in calls if call.startswith(("compose stop", "compose up", "compose run", "pull"))] and _stated(node.root) == "DBABRAIN_TAG=latest"


def test_the_archive_holds_the_secret_store_and_the_store_and_the_node_was_stopped_first(node):
    code, said, calls = node("2.11.0")
    assert code == 0 and "DONE: 2.11.0 runs" in said, said
    [archive] = node.kept.glob("*_2.10.0.tgz")
    with tarfile.open(archive) as kept:
        names = set(kept.getnames())
    assert {"./data/encrypted_secret_text.json", "./runtime/dbabrain.sqlite", "./runtime/dbabrain.sqlite-wal", "./config.json", "./.env"} <= names
    stopped = calls.index("compose stop")
    assert calls.index("tag sha256:made ghcr.io/tanthanhkaka01/dbabrain:2.10.0") < next(n for n, call in enumerate(calls) if call.startswith("pull ")) < stopped
    assert stopped < next(n for n, call in enumerate(calls) if "upgrade-config" in call)
    assert _stated(node.root) == "DBABRAIN_TAG=2.11.0"


def test_a_node_with_no_secret_store_to_save_is_started_again_as_it_was(node):
    (node.root / "data" / "encrypted_secret_text.json").unlink()
    code, said, calls = node("2.11.0")
    assert code == 1 and "no secret store in it" in said and "2.10.0 runs again" in said
    assert calls[-1].startswith("compose up") and not [call for call in calls if "upgrade-config" in call]


def test_files_the_new_version_refuses_are_put_back_and_the_old_one_runs(node):
    code, said, _calls = node("2.11.0", FAKE_CONFLICT="1")
    assert code == 1 and "2.10.0 runs again" in said
    assert (node.root / "data" / "app_commands.json").read_text("utf-8") == "{}\n" and _stated(node.root) == "DBABRAIN_TAG=2.10.0"


def test_the_way_back_brings_the_files_and_the_store_and_sets_aside_what_was_there(node):
    assert node("2.11.0")[0] == 0
    [archive] = node.kept.glob("*.tgz")
    (node.root / "runtime" / "dbabrain.sqlite").write_text("moved by 2.11.0\n", "utf-8", newline="\n")
    (node.root / "data" / "new_in_2_11.json").write_text("{}\n", "utf-8")
    code, said, _calls = node("--back", _said(archive))
    assert code == 0 and "DONE: 2.10.0 runs" in said, said
    assert (node.root / "runtime" / "dbabrain.sqlite").read_text("utf-8") == "the store\n"
    assert (node.root / "data" / "app_commands.json").read_text("utf-8") == "{}\n" and not (node.root / "data" / "new_in_2_11.json").exists()
    [aside] = node.root.glob("before_back_*")
    assert (aside / "runtime" / "dbabrain.sqlite").read_text("utf-8") == "moved by 2.11.0\n" and (aside / "data" / "new_in_2_11.json").is_file()
    assert _stated(node.root) == "DBABRAIN_TAG=2.10.0"
