"""A showcase folder holds pages that were read for a real name, or it holds what it held before.

The pages were written into the output and read there afterwards. A build stopped between the two - a closed terminal,
a timeout - left pages nobody had checked in the folder that is copied to a public site, and nothing in it said so.
They are written beside it now, and moved in once they are read clean.
"""

import json

import pytest
from conftest import whole

from dbabrain.common import cli, identifier_scan, showcase


@pytest.fixture
def reports(tmp_path, monkeypatch):
    monkeypatch.setattr(identifier_scan, "collect_identifiers", lambda _=None: {"10.1.2.3": "address"})
    source = tmp_path / "reports"
    source.mkdir()
    for day in range(1, 13):
        (source / f"202609{day:02d}_index-usage_ACME-10-1-2-3.html").write_text("<p>10.1.2.3</p>", encoding="utf-8")
    return source


def _finished(tmp_path):
    """An output that holds the page of an earlier build."""
    output = tmp_path / "showcase"
    output.mkdir()
    (output / "earlier.html").write_text("read clean", encoding="utf-8")
    return output


def test_a_build_stopped_before_its_pages_are_read_leaves_the_output_as_it_was(reports, tmp_path, monkeypatch):
    output = _finished(tmp_path)

    def stopped(folder, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(showcase, "certify", stopped)
    with pytest.raises(KeyboardInterrupt):
        showcase.build({"source": str(reports), "output": str(output), "force": True})

    assert [page.name for page in output.iterdir()] == ["earlier.html"]


def test_the_next_build_clears_what_a_stopped_one_left_aside(reports, tmp_path, monkeypatch):
    output = _finished(tmp_path)
    aside = tmp_path / ("showcase" + showcase.UNFINISHED)
    aside.mkdir()
    (aside / "never-read.html").write_text("10.1.2.3", encoding="utf-8")
    monkeypatch.setattr(showcase, "certify", lambda folder, **_kwargs: [])

    showcase.build({"source": str(reports), "output": str(output), "force": True})

    assert not aside.exists()
    assert len(list(output.iterdir())) == 12 and not (output / "never-read.html").exists()


def test_a_build_that_is_refused_leaves_the_page_of_the_one_before(reports, tmp_path, monkeypatch):
    output = _finished(tmp_path)
    monkeypatch.setattr(showcase, "certify", lambda folder, **_kwargs: ["10.1.2.3"])

    with pytest.raises(showcase.ShowcaseError):
        showcase.build({"source": str(reports), "output": str(output), "force": True})

    assert [page.name for page in output.iterdir()] == ["earlier.html"]
    assert not (tmp_path / ("showcase" + showcase.UNFINISHED)).exists()


def test_a_build_says_where_it_is_and_names_no_page(reports, tmp_path, monkeypatch):
    lines = []
    monkeypatch.setattr(showcase, "certify", lambda folder, **_kwargs: lines.append("(read here)") or [])

    showcase.build({"source": str(reports), "output": str(tmp_path / "out")}, say=lines.append)

    assert "reading 12 file(s)" in lines[0]
    assert [line.strip() for line in lines if " of 12 " in line] == ["10 of 12 written", "12 of 12 written"]
    assert lines.index("(read here)") == [n for n, line in enumerate(lines) if "for a real name" in line][0] + 1
    assert not any("ACME" in line or "10.1.2.3" in line for line in lines)


def test_the_command_says_it_on_stderr_and_answers_alone_on_stdout(tmp_path, monkeypatch, capsys):
    source = tmp_path / "reports"
    source.mkdir()
    (source / "sla.html").write_text("<p>nothing to scrub</p>", encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    (data / "db_instances.json").write_text(json.dumps({"db_instances": [
        whole("db_instance", {"server_id": "ACME-192-0-2-10", "ip": "192.0.2.10", "db_type": "sqlserver"})]}),
        encoding="utf-8")
    real = showcase.build
    monkeypatch.setattr(showcase, "build", lambda request, **more: real(request, data_dir=data, **more))

    code = cli.main(["build-showcase", json.dumps(
        {"source": str(source), "output": str(tmp_path / "out"), "verify": False})])

    said = capsys.readouterr()
    assert code == 0 and json.loads(said.out)["success"] is True
    assert "1 of 1 written" in said.err
