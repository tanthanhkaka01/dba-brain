"""What a lab is asked for by - its version, its folders, its names - goes into the compose file as a value and never as YAML.

The file is a template the values are written into as they are. A version was asked only not to be empty, and the two folders
nothing at all: one with a line break in it added lines of its own under the service, `privileged: true` or a mount of the
host's root, on a machine where whoever asked may have no login. The other values were held to a pattern that let one line
break stand at the end, which broke the file. So each is held to its own form, whole: an image tag, a folder, a name.
"""

from __future__ import annotations

import pytest

from dbabrain.common.docker_db import templates
from dbabrain.lib.docker_db_spec import DockerDbSpec

STATED = {"name": "lab", "engine": "postgres", "version": "18", "host_port": 5433, "password_env": "LAB_PW", "backup_mount": ""}
YAML_OF_ITS_OWN = "\n    privileged: true"


def _spec(**changed) -> DockerDbSpec:
    return DockerDbSpec(**{**STATED, **changed})


def test_a_version_with_a_line_break_would_make_the_service_privileged():
    """The template trusts what it is given: this is what `validate` stands in front of."""
    spec = _spec(version="18" + YAML_OF_ITS_OWN)

    written = templates.render(templates.load_template(spec.engine, spec.mode), templates.build_context(spec))

    assert "\n    privileged: true\n" in written


@pytest.mark.parametrize("version", ["18" + YAML_OF_ITS_OWN, "18\n", "18 ", "", "-18", ".18", "18@sha256:0", "a/b:18",
                                     "18#", "${X}", "1" * 129])
def test_a_version_that_is_no_image_tag_is_refused(version):
    with pytest.raises(ValueError, match="--version"):
        _spec(version=version).validate()


@pytest.mark.parametrize("version", ["18", "8.4", "2022-latest", "2025-CU6-ubuntu-24.04", "23.26.3", "_x", "1" * 128])
def test_an_image_tag_is_taken(version):
    _spec(version=version).validate()


@pytest.mark.parametrize("field, flag", [("backup_mount", "--backup-mount"), ("data_host_dir", "--data-host-dir")])
@pytest.mark.parametrize("folder", ["/b" + YAML_OF_ITS_OWN, "/b\n", '/b"', "/b:/etc", "/b/$X", "b", "/b\\x", "/b`id`"])
def test_a_folder_that_could_end_its_line_or_its_quotes_is_refused(field, flag, folder):
    with pytest.raises(ValueError, match=flag):
        _spec(**{field: folder}).validate()


@pytest.mark.parametrize("folder", ["/opt/dbabrain/backup", "/mnt/nas 01/lab_1", "/srv/dữ liệu"])
def test_a_folder_is_taken_with_a_space_and_letters_of_any_language(folder):
    _spec(backup_mount=folder, data_host_dir=folder).validate()


@pytest.mark.parametrize("field, value", [("name", "lab\n"), ("password_env", "LAB_PW\n"), ("timezone", "UTC\n"), ("run_as", "1:1\n")])
def test_a_line_break_at_the_end_of_a_value_is_not_overlooked(field, value):
    with pytest.raises(ValueError):
        _spec(**{field: value}).validate()
