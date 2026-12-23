"""Two nodes of one host share the folders of built pages - and exactly those.

Two nodes are two containers on one host with a reverse proxy in front (2.7.0.20). The report pages
and the SLA months are files: built by the node that holds the scheduler lease, served by the node
the proxy sends people to. With a folder each, the address people open shows another set of pages
every time the lease moves - yesterday's, on the node that stood by yesterday. So the two nodes state
**one** folder for ``runtime/reports`` and one for ``runtime/sla`` (``reports_dir``, ``sla_dir`` of
their ``worker[]`` entries), and each node's compose file mounts them over its own.

That is the first thing two nodes may state the same value of, and the rule that kept them apart
(``collisions``) must open for it by exactly that much:

- **happens** - the same pages folders in both; the compose file of each mounts them, pins the
  container to the address the proxy reaches it at, and publishes no host port unless the node asks;
- **must not happen** - a "pages folder" that is, holds, or lies inside something that is one node's
  own: a tool root (its ``runtime/`` is the node's identity and its claims, its ``data/`` the secret
  store), an unlock folder (a passphrase file, a broker's socket). Everything two nodes had to keep
  apart before, they still do;
- **fails** - behind a proxy a node that leaves a folder or its address out, or states another
  folder than its neighbour, gets no file and is told which field.

A host with one node, and two nodes with no proxy, are asked for none of it.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from conftest import worker_compose, worker_compose_file

from dbabrain.control import cli, node_compose
from dbabrain.lib import config as config_lib
from dbabrain.lib.config import ClusterNode, WorkerProxy

TEMPLATE = worker_compose()
ROOT_IN_CONTAINER = "/app/tools/dbabrain"

FIRST = ClusterNode(node_id="worker-a", host="192.0.2.115", container="dbabrain", remote_dir="/opt/dbabrain",
                    unlock_dir="/run/dbabrain", network="db_ops_default", network_external=False,
                    network_subnet="172.30.240.0/24", web_address="172.30.240.11:8080",
                    reports_dir="/opt/dbabrain/runtime/reports", sla_dir="/opt/dbabrain/runtime/sla")
SECOND = ClusterNode(node_id="worker-b", host="192.0.2.115", container="dbabrain_b", remote_dir="/opt/dbabrain_b",
                     unlock_dir="/run/dbabrain_b", network="db_ops_default", network_external=True,
                     web_address="172.30.240.12:8080",
                     reports_dir="/opt/dbabrain/runtime/reports", sla_dir="/opt/dbabrain/runtime/sla")
PROXY = WorkerProxy(host="192.0.2.115", container="dbabrain_proxy", remote_dir="/opt/dbabrain_proxy",
                    image="haproxy:3.2.4-alpine", image_digest="sha256:" + "ab" * 32, publish="8080",
                    check_seconds=2, check_fall=2, check_rise=1, connect_timeout_seconds=3,
                    idle_timeout_seconds=120)


def _service(text: str) -> dict:
    return yaml.safe_load(text)["services"]["dbabrain"]


def _binds(text: str) -> dict[str, str]:
    """Container path -> host path, for every bind of the node's service."""
    return {bind.split(":")[1]: bind.split(":")[0] for bind in _service(text)["volumes"]}


# --------------------------------------------------------------------------- #
# config.json states them
# --------------------------------------------------------------------------- #
def test_a_worker_entry_states_its_pages_folders_and_the_address_the_proxy_reaches_it_at():
    (node,) = config_lib._parse_cluster_nodes([{
        "node_id": "worker-b", "host": "192.0.2.115", "web_address": " 172.30.240.12:8080 ",
        "reports_dir": "/srv/dbabrain_pages/reports/", "sla_dir": "/srv/dbabrain_pages/sla"}])

    assert (node.web_address, node.reports_dir, node.sla_dir) == (
        "172.30.240.12:8080", "/srv/dbabrain_pages/reports", "/srv/dbabrain_pages/sla")


def test_an_entry_that_states_none_of_them_has_none_never_a_value():
    (node,) = config_lib._parse_cluster_nodes([{"node_id": "worker-a", "host": "192.0.2.115"}])

    assert (node.web_address, node.reports_dir, node.sla_dir) == ("", "", "")


# --------------------------------------------------------------------------- #
# happens: one set of pages, two nodes
# --------------------------------------------------------------------------- #
def test_two_nodes_that_state_the_same_pages_folders_collide_on_nothing():
    assert node_compose.collisions((FIRST, SECOND), (PROXY,)) == []


def test_each_nodes_file_mounts_the_one_folder_over_its_own_runtime():
    """Both containers see the same files at ``runtime/reports`` and ``runtime/sla``; the rest of
    ``runtime/`` is still each node's own folder - its identity, its claims, its logs' cursors."""
    for node in (FIRST, SECOND):
        binds = _binds(node_compose.render(TEMPLATE, node, behind_proxy=True))

        assert binds[f"{ROOT_IN_CONTAINER}/runtime/reports"] == "/opt/dbabrain/runtime/reports"
        assert binds[f"{ROOT_IN_CONTAINER}/runtime/sla"] == "/opt/dbabrain/runtime/sla"
        assert binds[f"{ROOT_IN_CONTAINER}/runtime"] == "./runtime", "the node's own, relative to its tool root"
        assert binds[f"{ROOT_IN_CONTAINER}/logs"] == "./logs"
        assert binds[f"{ROOT_IN_CONTAINER}/data"] == "./data"


def test_the_pages_folders_are_the_only_host_paths_the_two_files_share():
    """Read from the two files, not from the fields: every absolute host path that both containers
    mount is a pages folder, the Docker socket or the lab containers' folder the runtime file always
    shared - and not one path more."""
    shared_before = {"/var/run/docker.sock", "/opt/db_ops/containers"}
    first, second = (set(_binds(node_compose.render(TEMPLATE, node, behind_proxy=True)).values())
                     for node in (FIRST, SECOND))

    both = {path for path in first & second if path.startswith("/")}

    assert both - shared_before == {"/opt/dbabrain/runtime/reports", "/opt/dbabrain/runtime/sla"}


def test_a_folder_outside_every_tool_root_is_a_pages_folder_too():
    apart = [replace(node, reports_dir="/srv/dbabrain_pages/reports", sla_dir="/srv/dbabrain_pages/sla")
             for node in (FIRST, SECOND)]

    assert node_compose.collisions(apart, (PROXY,)) == []
    assert _binds(node_compose.render(TEMPLATE, apart[1], behind_proxy=True))[
        f"{ROOT_IN_CONTAINER}/runtime/reports"] == "/srv/dbabrain_pages/reports"


def test_each_container_is_pinned_to_the_address_the_proxy_reaches_it_at():
    """Both files name their service ``dbabrain`` on one network, so the name resolves to both
    containers: the proxy reaches a node by an address, and the file is what makes it the node's."""
    for node, address in ((FIRST, "172.30.240.11"), (SECOND, "172.30.240.12")):
        service = _service(node_compose.render(TEMPLATE, node, behind_proxy=True))

        assert service["networks"] == {"default": {"ipv4_address": "${DBABRAIN_NODE_ADDRESS-" + address + "}"}}


def test_a_one_off_run_of_a_nodes_service_does_not_ask_for_the_nodes_address():
    """Found on two real containers (2026-12-22): `docker compose run` of a service pinned to an address,
    beside that service's running container, is refused by Docker - *Address already in use*. That run is
    how a deploy plans `upgrade-config` and reads the store's steps **before** it stops anything, so no
    node behind the proxy could have been deployed.

    The file states the address through a variable: unset (every `up`), the address; set to nothing (every
    one-off run the control app writes), no pinned address. `-`, not `:-` - with `:-` nothing reads as
    unset and the address comes back."""
    from dbabrain.control import deploy_code, worker_unlock

    written = node_compose.render(TEMPLATE, SECOND, behind_proxy=True)
    assert "ipv4_address: ${DBABRAIN_NODE_ADDRESS-172.30.240.12}" in written and ":-172.30.240.12" not in written
    assert worker_unlock.NODE_ADDRESS_VARIABLE == "DBABRAIN_NODE_ADDRESS"

    scripts = (deploy_code.switch_script("/opt/dbabrain_b", "dbabrain", before_compose="runtime/x/c.before")
               + deploy_code.checks_script("/opt/dbabrain_b", "dbabrain", before_compose="runtime/x/c.before",
                                           others="node a"))
    runs = [line for line in scripts.splitlines() if "docker compose run" in line]
    assert len(runs) == 6 and all("| DBABRAIN_NODE_ADDRESS= docker compose run " in line for line in runs)
    starts = [line for line in scripts.splitlines() if "docker compose up" in line]
    assert starts == ["docker compose up -d"], "the node itself starts at its own address"


def test_behind_the_proxy_a_node_publishes_no_host_port_unless_it_states_one():
    quiet = _service(node_compose.render(TEMPLATE, FIRST, behind_proxy=True))
    asked = _service(node_compose.render(TEMPLATE, replace(SECOND, web_publish="127.0.0.1:8082"), behind_proxy=True))

    assert "ports" not in quiet
    assert asked["ports"] == ["127.0.0.1:8082:8080"]


def test_everything_else_of_the_runtime_file_is_kept():
    """The new lines are added and the port taken out; no other line of the runtime file changes. (The
    node here keeps the runtime file's container, unlock folder, network and subnet, so nothing of the
    earlier fields shows.)"""
    text = node_compose.render(TEMPLATE, replace(FIRST, container="dbabrain_daemon"), behind_proxy=True)
    before, after = TEMPLATE.splitlines(), text.splitlines()

    assert [line.strip() for line in before if line not in after] == ["ports:", '- "8080:8080"']
    added = [line.strip() for line in after if line not in before]
    assert added == [
        "# No host port: this node states no web_publish, and its console is reached through the host's proxy "
        "at 172.30.240.11:8080.",
        "# Pinned: the host's proxy reaches this node's console at this address.",
        "networks:", "default:", "ipv4_address: ${DBABRAIN_NODE_ADDRESS-172.30.240.11}",
        "- /opt/dbabrain/runtime/reports:/app/tools/dbabrain/runtime/reports",
        "- /opt/dbabrain/runtime/sla:/app/tools/dbabrain/runtime/sla"]


def test_crlf_line_endings_are_kept_in_the_added_lines():
    text = node_compose.render(TEMPLATE.replace("\r\n", "\n").replace("\n", "\r\n"), FIRST, behind_proxy=True)

    assert "\n" not in text.replace("\r\n", "")


def test_two_nodes_with_no_proxy_may_share_their_pages_and_are_asked_for_no_address():
    """The pages folders do not need the proxy: two nodes that publish a port each can share them."""
    pair = (replace(FIRST, web_publish="127.0.0.1:8081", web_address=""),
            replace(SECOND, web_publish="127.0.0.1:8082", web_address=""))

    assert node_compose.collisions(pair) == []
    service = _service(node_compose.render(TEMPLATE, pair[1]))
    assert "networks" not in service and service["ports"] == ["127.0.0.1:8082:8080"]
    assert f"/opt/dbabrain/runtime/reports:{ROOT_IN_CONTAINER}/runtime/reports" in service["volumes"]


def test_a_host_with_one_node_is_asked_for_nothing_and_its_file_is_as_before():
    lone = ClusterNode(node_id="worker-a", host="192.0.2.115", container="dbabrain", remote_dir="/opt/dbabrain",
                       web_publish="8080", unlock_dir="/run/dbabrain", network="db_ops_default",
                       network_external=False, network_subnet="172.30.240.0/24")

    assert node_compose.collisions((lone,)) == []
    assert len(node_compose.render(TEMPLATE, lone).splitlines()) == len(TEMPLATE.splitlines())


# --------------------------------------------------------------------------- #
# must not happen: a "pages folder" that reaches what is one node's own
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("folder, why", [
    ("/opt/dbabrain_b", "which holds node worker-b's tool root /opt/dbabrain_b"),
    ("/opt", "which holds node worker-a's tool root /opt/dbabrain"),
    ("/opt/dbabrain/runtime", "inside node worker-a's tool root /opt/dbabrain"),
    ("/opt/dbabrain/data", "inside node worker-a's tool root /opt/dbabrain"),
    ("/opt/dbabrain_b/runtime/sealed", "inside node worker-b's tool root /opt/dbabrain_b"),
    ("/opt/dbabrain/runtime/reports/../..", "a full path on the host, with no .. in it"),
    ("runtime/reports", "a full path on the host, with no .. in it"),
    ("/run/dbabrain_b", "node worker-b's unlock folder /run/dbabrain_b"),
    ("/run/dbabrain/pages", "node worker-a's unlock folder /run/dbabrain"),
    ("/run", "node worker-a's unlock folder /run/dbabrain"),
])
def test_a_pages_folder_that_reaches_a_nodes_own_is_refused_with_why(folder, why):
    """Mounted into both containers, any of these hands one node's identity, secret store or unlock
    file to the other - the collision the per-node rule exists to stop, through a new door."""
    pair = [replace(node, reports_dir=folder) for node in (FIRST, SECOND)]

    found = node_compose.collisions(pair, (PROXY,))

    assert any(f"states reports_dir {folder!r}" in line and why in line for line in found), found


def test_the_only_folder_of_a_tool_root_that_is_a_pages_folder_is_its_own_place_for_them():
    """``<root>/runtime/reports`` is ``reports_dir`` and nothing else is: not ``runtime/sla`` as report
    pages, and not the first node's report folder as the second's SLA months."""
    crossed = [replace(node, reports_dir="/opt/dbabrain/runtime/sla", sla_dir="/opt/dbabrain/runtime/reports")
               for node in (FIRST, SECOND)]

    found = node_compose.collisions(crossed, (PROXY,))

    assert any("the only folder of a tool root that is a pages folder is /opt/dbabrain/runtime/reports" in line
               for line in found), found


def test_the_report_pages_and_the_sla_months_are_two_folders():
    one = [replace(node, reports_dir="/srv/pages", sla_dir="/srv/pages") for node in (FIRST, SECOND)]
    nested = [replace(node, reports_dir="/srv/pages", sla_dir="/srv/pages/sla") for node in (FIRST, SECOND)]

    assert any("the report pages and the SLA months are two folders" in line
               for line in node_compose.collisions(one, (PROXY,)))
    assert any("one is inside the other" in line for line in node_compose.collisions(nested, (PROXY,)))


@pytest.mark.parametrize("field, value, why", [
    ("container", "dbabrain", "Docker has one container of a name"),
    ("remote_dir", "/opt/dbabrain", "a tool root is one node's"),
    ("unlock_dir", "/run/dbabrain", "would be taken by the other"),
])
def test_what_two_nodes_kept_apart_before_they_keep_apart_behind_a_proxy(field, value, why):
    """Sharing was opened for two fields. The four that were each node's own are no less so."""
    found = node_compose.collisions((FIRST, replace(SECOND, **{field: value})), (PROXY,))

    assert any(f"both state {field} {value!r}" in line and why in line for line in found), found


def test_a_host_port_two_nodes_both_ask_for_is_still_published_once():
    pair = (replace(FIRST, web_publish="8081"), replace(SECOND, web_publish="8081"))

    assert any("both state web_publish '8081'" in line for line in node_compose.collisions(pair, (PROXY,)))


def test_two_nodes_cannot_state_one_address():
    found = node_compose.collisions((FIRST, replace(SECOND, web_address="172.30.240.11:8080")), (PROXY,))

    assert any("both state the address 172.30.240.11" in line for line in found), found


def test_the_proxy_shares_no_container_folder_or_port_with_a_node():
    for change, said in (({"container": "dbabrain_b"}, "both state container 'dbabrain_b'"),
                         ({"remote_dir": "/opt/dbabrain"}, "both state remote_dir '/opt/dbabrain'"),
                         ({"container": "dbabrain_B"}, "`docker compose stop` in one would stop both")):
        found = node_compose.collisions((FIRST, SECOND), (replace(PROXY, **change),))
        assert any(said in line for line in found), (change, found)
    found = node_compose.collisions((FIRST, replace(SECOND, web_publish="8080")), (PROXY,))
    assert any("both publish '8080'" in line for line in found), found


# --------------------------------------------------------------------------- #
# fails: behind a proxy, a field left out or stated differently
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("field, said", [
    ("reports_dir", "node worker-b on 192.0.2.115 states no reports_dir"),
    ("sla_dir", "node worker-b on 192.0.2.115 states no sla_dir"),
    ("web_address", "node worker-b on 192.0.2.115 states no web_address"),
])
def test_behind_a_proxy_a_node_that_leaves_one_out_is_told_which(field, said):
    found = node_compose.collisions((FIRST, replace(SECOND, **{field: ""})), (PROXY,))

    assert any(said in line for line in found), found


def test_behind_a_proxy_two_folders_for_one_set_of_pages_are_refused():
    found = node_compose.collisions((FIRST, replace(SECOND, reports_dir="/opt/dbabrain_b/runtime/reports")), (PROXY,))

    assert any("state different reports_dir" in line and "another set of pages each time the scheduler lease moves"
               in line for line in found), found


def test_with_no_proxy_each_node_may_keep_its_own_pages_as_before():
    own = (replace(FIRST, web_publish="8081", web_address="", reports_dir="", sla_dir=""),
           replace(SECOND, web_publish="8082", web_address="", reports_dir="", sla_dir=""))

    assert node_compose.collisions(own) == []


def test_a_node_behind_a_proxy_that_states_no_address_gets_no_file():
    with pytest.raises(node_compose.NodeComposeRefused) as refused:
        node_compose.render(TEMPLATE, replace(SECOND, web_address=""), behind_proxy=True)

    assert "node worker-b states no web_address in config.json (worker[])" in str(refused.value)
    assert "Nothing was written" in str(refused.value)


@pytest.mark.parametrize("address, said", [
    ("dbabrain_b:8080", "it is the node's own IPv4 address on the Docker network and the console's port"),
    ("172.30.240.12", "it is the node's own IPv4 address on the Docker network and the console's port"),
    ("172.30.240.12:80800", "it is the node's own IPv4 address on the Docker network and the console's port"),
    ("172.30.240.12:9090", "console listens on port 8080 inside the container: state that port"),
])
def test_an_address_that_is_not_one_or_names_another_port_gets_no_file(address, said):
    with pytest.raises(node_compose.NodeComposeRefused) as refused:
        node_compose.render(TEMPLATE, replace(SECOND, web_address=address), behind_proxy=True)

    assert said in str(refused.value)


def test_an_address_outside_the_nodes_network_is_refused():
    with pytest.raises(node_compose.NodeComposeRefused) as creates:
        node_compose.render(TEMPLATE, replace(FIRST, web_address="172.31.0.11:8080"), behind_proxy=True)
    joins = node_compose.collisions((FIRST, replace(SECOND, web_address="172.31.0.12:8080")), (PROXY,))

    assert "outside the network_subnet 172.30.240.0/24 it creates" in str(creates.value)
    assert any("node worker-b on 192.0.2.115 states web_address '172.31.0.12:8080', outside the subnet "
               "172.30.240.0/24 of the network db_ops_default node worker-a creates" in line for line in joins), joins


def test_a_runtime_file_whose_runtime_bind_moved_on_is_refused_not_guessed_at():
    moved = TEMPLATE.replace("- ./runtime:/app/tools/dbabrain/runtime", "- runtime_volume:/app/tools/dbabrain/runtime")

    with pytest.raises(node_compose.NodeComposeRefused) as refused:
        node_compose.render(moved, FIRST, behind_proxy=True)

    assert "the runtime compose file has 0 binds of ./runtime" in str(refused.value)


# --------------------------------------------------------------------------- #
# the command
# --------------------------------------------------------------------------- #
def test_node_compose_writes_the_file_of_a_node_behind_its_hosts_proxy(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "worker_nodes", lambda: (FIRST, SECOND))
    monkeypatch.setattr(cli, "worker_proxies", lambda: (PROXY,))
    out = tmp_path / "docker-compose.yml"

    assert cli.main(["node-compose", "--node", "worker-b", "--template", worker_compose_file(tmp_path),
                     "--output", str(out)]) == 0

    service = _service(out.read_text(encoding="utf-8"))
    assert service["container_name"] == "dbabrain_b" and "ports" not in service
    assert service["networks"]["default"]["ipv4_address"] == "${DBABRAIN_NODE_ADDRESS-172.30.240.12}"
    assert "nothing was sent or started" in capsys.readouterr().out


def test_node_compose_prints_the_file_on_a_console_whose_code_page_lacks_its_characters(monkeypatch, tmp_path):
    """Printed, the file goes out as it is written - UTF-8. The runtime file's comments hold an arrow
    and long dashes; a Windows console (cp1252) has neither, and printing through it died on the first
    (found by the first hand run on the master)."""
    import io
    import sys

    monkeypatch.setattr(cli, "worker_nodes", lambda: (FIRST, SECOND))
    monkeypatch.setattr(cli, "worker_proxies", lambda: (PROXY,))
    template = worker_compose_file(tmp_path)
    console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", console)

    assert cli.main(["node-compose", "--node", "worker-b", "--template", template]) == 0

    printed = console.buffer.getvalue().decode("utf-8")
    assert printed == node_compose.render(TEMPLATE, SECOND, behind_proxy=True)
    with pytest.raises(UnicodeEncodeError):
        TEMPLATE.encode("cp1252")


def test_node_compose_refuses_two_nodes_whose_pages_folder_is_a_tool_root(monkeypatch, capsys):
    monkeypatch.setattr(cli, "worker_nodes", lambda: (FIRST, replace(SECOND, reports_dir="/opt/dbabrain")))
    monkeypatch.setattr(cli, "worker_proxies", lambda: (PROXY,))

    assert cli.main(["node-compose", "--node", "worker-b"]) == 2

    said = capsys.readouterr().err
    assert "which holds node worker-a's tool root /opt/dbabrain" in said


def test_every_command_on_a_node_is_stopped_by_a_pages_folder_that_reaches_a_tool_root(monkeypatch):
    """`deploy-code`, `unlock-worker`, the push: each resolves its node through the same check, so a
    wrong pages folder stops them before they reach the host - not only the command that writes files."""
    import argparse

    monkeypatch.setattr(cli, "worker_nodes", lambda: (FIRST, replace(SECOND, sla_dir="/run/dbabrain")))
    monkeypatch.setattr(cli, "worker_proxies", lambda: (PROXY,))
    monkeypatch.setattr(cli, "default_worker_host", lambda: "192.0.2.115")
    monkeypatch.setattr(cli, "worker_port", lambda _host: 22)
    monkeypatch.setattr(cli, "worker_login", lambda _host: ("dev", "REF"))
    args = argparse.Namespace(command="deploy-code", host=None, node="worker-b", user=None, password_ref=None,
                              port=None, container="dbabrain", remote_dir="/opt/dbabrain", push_type=None)

    with pytest.raises(SystemExit) as refused:
        cli._resolve_host(args)

    assert "node worker-a's unlock folder /run/dbabrain" in str(refused.value)
