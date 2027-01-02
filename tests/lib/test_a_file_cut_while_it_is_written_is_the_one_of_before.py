"""A configuration file whose writer dies is whole, and what it had begun beside it is read by nobody (UC-271-TC05).

A process of its own registers a restore and is ended at the moment the new file would take the old one's place.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from dbabrain.common import config_upgrade
from dbabrain.lib import json_io

DYING = """
import os, sys
from pathlib import Path
from dbabrain.lib import json_io
def ended(*_a):
    os._exit(9)
if sys.argv[2] == "before":
    json_io.os.replace = ended
else:
    json_io.os.fdopen = lambda fd, *a, **k: (os.write(fd, b'{"backup_restore": {"rest'), ended())
json_io.atomic_write_text(Path(sys.argv[1]), '{"backup_restore": {"restores": [{"restore_id": "NEW"}]}}')
"""


@pytest.mark.parametrize("moment", ["before", "half written"])
def test_the_old_file_is_whole_and_the_copy_aside_is_read_by_nobody(tmp_path, moment):
    path = tmp_path / "restore_config.json"
    before = b'{"backup_restore": {"restores": [{"restore_id": "OLD"}]}}'
    path.write_bytes(before)
    ended = subprocess.run([sys.executable, "-c", DYING, str(path), moment], cwd=Path(__file__).resolve().parents[2], timeout=60)
    assert ended.returncode == 9
    assert path.read_bytes() == before
    aside = [item.name for item in tmp_path.iterdir() if item != path]
    assert len(aside) == 1 and not aside[0].endswith(".json") and not list(tmp_path.glob("*.json")) != [path]
    config_upgrade._refuse_unreadable(tmp_path)
    json_io.atomic_write_text(path, '{"backup_restore": {"restores": []}}')
    assert json.loads(path.read_bytes()) == {"backup_restore": {"restores": []}}, "and the next write is not held up by it"
