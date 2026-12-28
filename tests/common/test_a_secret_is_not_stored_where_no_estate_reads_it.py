"""``secret-set`` in a folder that is no tool root stores nothing, and says so.

The tool root it falls back to is the package's own place: after a ``pip install`` that is ``site-packages``. The secret went into an
encrypted store there, the answer was *stored*, and the next command, in the tool root, did not know the name (2.10.0.15).
"""

from __future__ import annotations

import io
import json

import pytest

from dbabrain.common import cli
from dbabrain.lib import paths


@pytest.mark.parametrize("folder, stored", [("site-packages", False), ("node", True)])
def test_a_secret_goes_into_a_tool_root_and_never_into_the_package(tmp_path, monkeypatch, capsys, folder, stored):
    root = tmp_path / folder
    (root / "data").mkdir(parents=True)
    monkeypatch.setattr(paths, "TOOL_ROOT", root)
    monkeypatch.setattr(paths, "DEFAULT_DATA_DIR", root / "data")
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", "a made-up passphrase")
    said = json.dumps({"ref": "BOT", "value": "the made-up value"}).encode()
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(said), encoding="utf-8"))

    code = cli.main(["secret-set", "-"])
    answer = json.loads(capsys.readouterr().out)

    assert (answer["success"], code == 0, (root / "data" / "encrypted_secret_text.json").exists()) == (stored, stored, stored)
    if not stored:
        assert "dbabrain init" in json.dumps(answer) and "Nothing was stored" in json.dumps(answer)
    assert "the made-up value" not in json.dumps(answer)
