"""Two nodes that are two containers on one host: each states what is its own, and every command says
which of the two it acts on.

The operator, 2026-12-22: the two nodes of 2.7.0.20 are two Docker containers on the worker's host, not
two machines. Everything `control` knew about "the worker" was one of a kind until then - one container
name, one folder, one published port, one `/run/dbabrain`, one network with a fixed subnet - and each
of those, shared by two containers, fails in its own way:

- one **`runtime/`** is one `node_identity`: the two daemons would close each other's runs;
- one **`/run/dbabrain`** is one unlock file and one secret broker socket: each daemon takes the
  passphrase file meant for the other and overwrites the other's socket;
- one **container name** or **host port** fails at `docker compose up` - the least bad of them;
- one **network created twice** with the same subnet is refused by Docker, or silently re-used.

So each is a field of the node's `worker[]` entry in `config.json` - **no value of them is in the
code** - `control node-compose` writes a node's compose file from them, changing exactly those lines of
the runtime file, and a command that reaches a host with two nodes must be told which (`--node`). A
command not built for a second node says so by name instead of acting on the first node's folder.

A host with one node states none of this and is asked for none of it.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import worker_compose, worker_compose_file

from dbabrain.control import cli, node_compose
from dbabrain.control.worker_prune import prune_script
from dbabrain.lib import config as config_lib
from dbabrain.lib import sealed_tree
from dbabrain.lib.config import ClusterNode

TEMPLATE = worker_compose()

FIRST = ClusterNode(node_id="worker-a", host="192.0.2.115", user="dev", container="dbabrain",
                    remote_dir="/opt/dbabrain", web_publish="127.0.0.1:8081", unlock_dir="/run/dbabrain",
                    network="db_ops_default", network_external=False, network_subnet="172.30.240.0/24")
SECOND = ClusterNode(node_id="worker-b", host="192.0.2.115", user="dev", container="dbabrain_b",
                     remote_dir="/opt/dbabrain_b", web_publish="127.0.0.1:8082", unlock_dir="/run/dbabrain_b",
                     network="db_ops_default", network_external=True)
ELSEWHERE = ClusterNode(node_id="worker-c", host="192.0.2.116", user="ops")


def _changed(text: str) -> list[tuple[str, str]]:
    before, after = TEMPLATE.splitlines(), text.splitlines()
    kept = [line for line in before if line in after]
    return [line.strip() for line in before if line not in after], [line.strip() for line in after if line not in kept]


# --------------------------------------------------------------------------- #
# config.json states them
# --------------------------------------------------------------------------- #
def test_a_worker_entry_states_where_its_node_is_on_the_host():
    (node,) = config_lib._parse_cluster_nodes([{
        "node_id": "worker-b", "host": "192.0.2.115", "user": "dev", "container": "dbabrain_b",
        "remote_dir": "/opt/dbabrain_b/", "web_publish": "127.0.0.1:8082", "unlock_dir": "/run/dbabrain_b/",
        "network": "db_ops_default", "network_external": True}])

    assert (node.container, node.remote_dir, node.web_publish, node.unlock_dir) == (
        "dbabrain_b", "/opt/dbabrain_b", "127.0.0.1:8082", "/run/dbabrain_b")
    assert (node.network, node.network_external, node.network_subnet) == ("db_ops_default", True, "")


def test_an_entry_that_states_none_of_it_reads_as_not_stated_never_as_a_value():
    (node,) = config_lib._parse_cluster_nodes([{"node_id": "worker-a", "host": "192.0.2.115"}])

    assert (node.container, node.remote_dir, node.web_publish, node.unlock_dir, node.network) == ("",) * 5
    assert node.network_external is None, "not stated is not false: false means 'this node creates the network'"


def test_network_external_is_true_or_false_and_a_word_is_not_stated():
    (node,) = config_lib._parse_cluster_nodes([{"node_id": "w", "host": "h", "network_external": "yes"}])

    assert node.network_external is None


# --------------------------------------------------------------------------- #
# What two nodes on a host must not share
# --------------------------------------------------------------------------- #
def test_two_nodes_that_each_state_their_own_collide_on_nothing():
    assert node_compose.collisions((FIRST, SECOND, ELSEWHERE)) == []


@pytest.mark.parametrize("field, value, why", [
    ("container", "dbabrain", "Docker has one container of a name"),
    ("remote_dir", "/opt/dbabrain", "its runtime/ holds the node's identity"),
    ("web_publish", "127.0.0.1:8081", "a host port is published once"),
    ("unlock_dir", "/run/dbabrain", "would be taken by the other"),
])
def test_two_nodes_on_one_host_that_state_the_same_are_refused_with_why(field, value, why):
    twin = ClusterNode(**{**SECOND.__dict__, field: value})

    (found,) = node_compose.collisions((FIRST, twin))

    assert f"nodes worker-a and worker-b on 192.0.2.115 both state {field} {value!r}" in found and why in found


def test_a_node_on_a_shared_host_that_leaves_one_out_is_told_to_state_it():
    silent = ClusterNode(node_id="worker-b", host="192.0.2.115")

    found = node_compose.collisions((FIRST, silent))

    assert len(found) == 4 and all("node worker-b on 192.0.2.115 states no " in one for one in found)


def test_a_host_with_one_node_is_asked_for_nothing():
    assert node_compose.collisions((ELSEWHERE,)) == []
    assert node_compose.collisions((ClusterNode(node_id="only", host="192.0.2.115"),)) == []


def test_the_same_values_on_two_hosts_are_two_machines_not_a_collision():
    other_machine = ClusterNode(**{**FIRST.__dict__, "node_id": "worker-z", "host": "192.0.2.200"})

    assert node_compose.collisions((FIRST, other_machine)) == []


# --------------------------------------------------------------------------- #
# The node's compose file
# --------------------------------------------------------------------------- #
def test_a_second_nodes_file_differs_from_the_runtime_file_in_its_own_lines_only():
    removed, added = _changed(node_compose.render(TEMPLATE, SECOND))

    assert removed == ["container_name: dbabrain_daemon", '- "8080:8080"', "- /run/dbabrain:/run/dbabrain",
                       "ipam:", "config:", "- subnet: 172.30.240.0/24"]
    assert added == ["container_name: dbabrain_b", '- "127.0.0.1:8082:8080"', "- /run/dbabrain_b:/run/dbabrain",
                     "external: true"]


def test_inside_the_container_nothing_differs_between_the_two_nodes():
    """The unlock file, the broker socket and the console's port are the same in each: one image, two nodes."""
    text = node_compose.render(TEMPLATE, SECOND)

    assert "DBABRAIN_UNLOCK_FILE: /run/dbabrain/unlock" in text
    assert ":8080\"" in text and "./runtime:/app/tools/dbabrain/runtime" in text
    assert "name: db_ops_default" in text


def test_the_node_that_creates_the_network_states_its_subnet():
    removed, added = _changed(node_compose.render(TEMPLATE, ClusterNode(
        **{**FIRST.__dict__, "network": "dbabrain_net", "network_subnet": "172.30.241.0/24"})))

    assert "- subnet: 172.30.241.0/24" in added and "name: dbabrain_net" in added
    assert "ipam:" not in removed, "it creates the network: the block stays, with the subnet it states"


def test_every_comment_and_every_other_line_of_the_runtime_file_is_kept():
    text = node_compose.render(TEMPLATE, SECOND)

    assert len(text.splitlines()) == len(TEMPLATE.splitlines()) - 2, "the three ipam lines became one"
    assert text.count("#") == TEMPLATE.count("#")
    assert "/var/run/docker.sock:/var/run/docker.sock" in text and "init: true" in text


@pytest.mark.parametrize("left_out, named", [
    ({"web_publish": ""}, "web_publish"), ({"unlock_dir": ""}, "unlock_dir"), ({"network": ""}, "network"),
    ({"container": ""}, "container"), ({"remote_dir": ""}, "remote_dir"),
    ({"network_external": None}, "network_external"),
    ({"network_external": False, "network_subnet": ""}, "network_subnet"),
])
def test_a_node_that_leaves_a_field_out_gets_no_file_and_is_told_which(left_out, named):
    node = ClusterNode(**{**FIRST.__dict__, **left_out})

    with pytest.raises(node_compose.NodeComposeRefused) as refusal:
        node_compose.render(TEMPLATE, node)

    assert f"node worker-a states no {named} in config.json" in str(refusal.value)
    assert "none has a value in the code" in str(refusal.value)


def test_a_runtime_file_that_moved_on_is_refused_not_guessed_at():
    two_ports = TEMPLATE.replace('      - "8080:8080"\n', '      - "8080:8080"\n      - "9090:9090"\n')

    with pytest.raises(node_compose.NodeComposeRefused, match="has 2 published ports"):
        node_compose.render(two_ports, SECOND)
    with pytest.raises(node_compose.NodeComposeRefused, match="has 0 container_name: lines"):
        node_compose.render(TEMPLATE.replace("container_name:", "container-name:"), SECOND)


JOINS = re.sub(r"    ipam:\n      config:\n        - subnet: \S+\n", "    external: true\n", TEMPLATE)


def test_a_nodes_own_sealed_file_is_a_template_for_the_second_node():
    """The estate's worker is sealed and joins a network Docker already holds: its file has the lines no
    runtime template has, and the second node's is written from it. Refused until 2026-12-22, for having no
    `ipam:` line to change - found on the worker's real file."""
    worker = sealed_tree.sealed_compose(JOINS)
    text = node_compose.render(worker, SECOND)

    removed = [line.strip() for line in worker.splitlines() if line not in text.splitlines()]
    assert removed == ["container_name: dbabrain_daemon", '- "8080:8080"', "- /run/dbabrain:/run/dbabrain"]
    assert "DBABRAIN_SEALED_TREE: /app/tools/dbabrain/sealed" in text and "- ./sealed:/app/tools/dbabrain/sealed" in text
    assert text.count("external: true") == 1 and "ipam:" not in text


def test_a_node_that_creates_its_network_is_not_written_from_a_file_that_joins_one():
    with pytest.raises(node_compose.NodeComposeRefused, match="network_external false .* joins a network that exists"):
        node_compose.render(JOINS, FIRST)


def test_crlf_line_endings_of_the_runtime_file_are_kept():
    text = node_compose.render(TEMPLATE.replace("\n", "\r\n"), SECOND)

    assert "container_name: dbabrain_b\r\n" in text and "\r\r" not in text
    assert text.count("\r\n") == len(text.splitlines())


# --------------------------------------------------------------------------- #
# control node-compose
# --------------------------------------------------------------------------- #
def test_node_compose_writes_the_file_here_and_sends_nothing(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "worker_nodes", lambda: (FIRST, SECOND))
    out = tmp_path / "docker-compose.worker-b.yml"

    code = cli.main(["node-compose", "--node", "worker-b", "--template", worker_compose_file(tmp_path),
                     "--output", str(out)])

    assert code == 0 and b"container_name: dbabrain_b\n" in out.read_bytes() and b"\r" not in out.read_bytes()
    said = capsys.readouterr().out
    assert "/opt/dbabrain_b/docker-compose.yml on 192.0.2.115" in said and "nothing was sent or started" in said


def test_node_compose_refuses_a_node_config_json_does_not_name_and_a_colliding_pair(monkeypatch, capsys):
    monkeypatch.setattr(cli, "worker_nodes", lambda: (FIRST, SECOND))
    assert cli.main(["node-compose", "--node", "worker-x"]) == 2
    assert "names no such worker node. It names: worker-a, worker-b" in capsys.readouterr().err

    monkeypatch.setattr(cli, "worker_nodes", lambda: (FIRST, ClusterNode(**{**SECOND.__dict__,
                                                                              "unlock_dir": "/run/dbabrain"})))
    assert cli.main(["node-compose", "--node", "worker-b"]) == 2
    assert "both state unlock_dir '/run/dbabrain'" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# Which of the two a command acts on
# --------------------------------------------------------------------------- #
def _args(command="deploy-code", **given):
    return SimpleNamespace(**{"command": command, "host": None, "node": None, "user": "dev", "port": None,
                              "container": "dbabrain", "remote_dir": "/opt/dbabrain", **given})


@pytest.fixture
def two_nodes(monkeypatch):
    monkeypatch.setattr(cli, "worker_nodes", lambda: (FIRST, SECOND))
    monkeypatch.setattr(cli, "default_worker_host", lambda: "192.0.2.115")
    monkeypatch.setattr(cli, "worker_port", lambda _host: 22)
    monkeypatch.setattr(cli, "worker_login", lambda _host: ("dev", "REF"))


def test_a_host_with_two_nodes_and_no_node_named_is_refused_naming_them(two_nodes):
    with pytest.raises(SystemExit) as refusal:
        cli._resolve_host(_args())

    assert "config.json names 2 nodes on 192.0.2.115 (worker-a, worker-b): say which this acts on with --node" in str(
        refusal.value)


def test_node_points_the_command_at_that_nodes_container_and_folder(two_nodes):
    args = _args(node="worker-b")

    host = cli._resolve_host(args)

    assert host == "192.0.2.115"
    assert (args.container, args.remote_dir) == ("dbabrain_b", "/opt/dbabrain_b")
    assert args.other_nodes == (("worker-a", "dbabrain", "/opt/dbabrain"),), "the node it must leave alone"


def test_a_container_typed_that_is_not_the_nodes_is_two_places_and_refused(two_nodes):
    with pytest.raises(SystemExit, match="--container dbabrain_x and node worker-b's container dbabrain_b"):
        cli._resolve_host(_args(node="worker-b", container="dbabrain_x"))


def test_node_and_a_host_that_is_not_its_host_are_refused(two_nodes):
    with pytest.raises(SystemExit, match="--node worker-b is on 192.0.2.115 .* and --host says 192.0.2.9"):
        cli._resolve_host(_args(node="worker-b", host="192.0.2.9"))


def test_a_node_nobody_named_in_config_json_is_refused(two_nodes):
    with pytest.raises(SystemExit, match="--node worker-x: config.json names no such worker node"):
        cli._resolve_host(_args(node="worker-x"))


@pytest.mark.parametrize("command", ["copy", "seal-worker", "worker-pull-data-config",
                                     "worker-config-compare", "inventory-health"])
def test_a_command_not_built_for_a_second_node_says_so_instead_of_acting_on_the_first(two_nodes, command):
    with pytest.raises(SystemExit) as refusal:
        cli._resolve_host(_args(command, node="worker-b"))

    assert f"{command} is not built for a second node on one host yet" in str(refusal.value)
    assert "Built for it: deploy-code, scheduler-handover, unlock-worker, worker-prune, worker-run, worker-status" in str(
        refusal.value)


@pytest.mark.parametrize("named", [{"node": "worker-a"}, {"node": "worker-b"}, {"host": "192.0.2.115"}, {"port": 2222},
                                   {"container": "dbabrain_b"}, {"remote_dir": "/opt/dbabrain_b"}])
def test_the_passphrase_is_never_changed_on_one_node_of_two(two_nodes, named):
    """Until 2.7.0.82 the first node was let through: its store is the other's too, and the other kept the old passphrase."""
    with pytest.raises(SystemExit) as refusal:
        cli._nodes_to_rekey(_args("rotate-passphrase", **named))

    assert "every node that reads the runtime store (worker-a, worker-b), or of none: it takes no --" in str(refusal.value)
    assert "Nothing was changed" in str(refusal.value)


def test_every_node_is_taken_each_with_its_own_place_and_login_on_whatever_host(two_nodes, monkeypatch):
    from dataclasses import replace

    first, second = cli.worker_nodes()
    monkeypatch.setattr(cli, "worker_nodes", lambda: (
        replace(first, user="dev", password_ref="SSH_A"),
        replace(second, host="192.0.2.99", user="ops", password_ref="SSH_B")))
    monkeypatch.setattr(cli, "worker_port", lambda host: {"192.0.2.99": 2222}.get(host, 22))

    taken = cli._nodes_to_rekey(_args("rotate-passphrase", user=cli._FirstWorkers("dev")))

    assert [(n.node_id, n.host, n.user, n.port, n.remote_dir, n.container, n.password_ref) for n in taken] == [
        ("worker-a", "192.0.2.115", "dev", 22, "/opt/dbabrain", "dbabrain", "SSH_A"),
        ("worker-b", "192.0.2.99", "ops", 2222, "/opt/dbabrain_b", "dbabrain_b", "SSH_B")]


def test_two_nodes_that_state_one_container_are_refused_before_a_passphrase_is_asked_for(two_nodes, monkeypatch):
    from dataclasses import replace

    first, second = cli.worker_nodes()
    monkeypatch.setattr(cli, "worker_nodes", lambda: (first, replace(second, container=first.container)))
    with pytest.raises(SystemExit, match="config.json"):
        cli._nodes_to_rekey(_args("rotate-passphrase"))


def test_one_worker_node_alone_has_its_passphrase_changed(two_nodes, monkeypatch):
    first, _second = cli.worker_nodes()
    monkeypatch.setattr(cli, "worker_nodes", lambda: (first,))

    taken = cli._nodes_to_rekey(_args("rotate-passphrase", node=first.node_id))

    assert [(n.node_id, n.host, n.container, n.password_ref) for n in taken] == [
        ("worker-a", first.host, first.container, "REF")]


@pytest.mark.parametrize("command", sorted(cli._NODE_AWARE))
def test_the_commands_built_for_it_take_the_second_node(two_nodes, command):
    args = _args(command, node="worker-b")

    cli._resolve_host(args)

    assert args.container == "dbabrain_b"


def test_the_push_of_named_files_takes_the_second_node_and_the_full_deploy_does_not(two_nodes):
    push = _args("deploy", node="worker-b", push_type=["data"])
    cli._resolve_host(push)
    assert push.remote_dir == "/opt/dbabrain_b"

    with pytest.raises(SystemExit, match="use deploy-code --rolling for the code"):
        cli._resolve_host(_args("deploy", node="worker-b", push_type=None))


@pytest.mark.parametrize("command", ["deploy", "start-daemon"])
@pytest.mark.parametrize("node", ["worker-a", "worker-b"])
def test_a_deploy_that_stops_the_node_is_refused_beside_another_node(two_nodes, command, node):
    """Two nodes are there so that a deploy stops nothing (the operator, 2026-12-22: *from now on deploy the
    two-container way with no downtime*). The full deploy was refused for the second node only: on the first
    one it would have stopped the schedule and taken the port the proxy holds."""
    with pytest.raises(SystemExit, match="so that a deploy stops nothing: use deploy-code --rolling"):
        cli._resolve_host(_args(command, node=node, push_type=None))


def test_a_host_with_one_node_keeps_the_full_deploy(two_nodes, monkeypatch):
    monkeypatch.setattr(cli, "worker_nodes", lambda: (FIRST,))
    args = _args("deploy", push_type=None)

    cli._resolve_host(args)

    assert args.remote_dir == "/opt/dbabrain"


def test_every_command_still_acts_on_the_node_that_keeps_the_shipped_container_and_folder(two_nodes):
    """The first node did not move: what worked on it before the second arrived still does - named."""
    args = _args("worker-pull-data-config", node="worker-a")

    cli._resolve_host(args)

    assert (args.container, args.remote_dir) == ("dbabrain", "/opt/dbabrain")


def test_a_colliding_pair_stops_every_command_before_it_reaches_the_host(two_nodes, monkeypatch):
    monkeypatch.setattr(cli, "worker_nodes", lambda: (FIRST, ClusterNode(**{**SECOND.__dict__,
                                                                              "remote_dir": "/opt/dbabrain"})))
    with pytest.raises(SystemExit, match="both state remote_dir '/opt/dbabrain'"):
        cli._resolve_host(_args(node="worker-b"))


def test_a_host_with_one_node_needs_no_node_and_keeps_what_was_typed(monkeypatch):
    lone = ClusterNode(node_id="worker-a", host="192.0.2.115", user="dev")
    monkeypatch.setattr(cli, "worker_nodes", lambda: (lone,))
    monkeypatch.setattr(cli, "default_worker_host", lambda: "192.0.2.115")
    monkeypatch.setattr(cli, "worker_port", lambda _host: 22)
    args = _args("deploy", container="dbabrain_daemon", remote_dir="/srv/dbabrain")

    assert cli._resolve_host(args) == "192.0.2.115"
    assert (args.container, args.remote_dir) == ("dbabrain_daemon", "/srv/dbabrain")
    assert args.other_nodes == ()


def test_an_install_with_no_worker_at_all_is_told_what_a_worker_is(monkeypatch):
    monkeypatch.setattr(cli, "worker_nodes", lambda: ())
    monkeypatch.setattr(cli, "default_worker_host", lambda: None)

    with pytest.raises(SystemExit, match="no worker node in config.json: this node runs everything itself"):
        cli._resolve_host(_args())


# --------------------------------------------------------------------------- #
# One dbabrain per node
# --------------------------------------------------------------------------- #
def test_the_prune_keeps_the_image_the_other_container_runs():
    script = prune_script(remote_dir="/opt/dbabrain_b", container="dbabrain_b", apply=True,
                          keep_running=("dbabrain",))

    assert "other=$(docker inspect -f '{{.Image}}' dbabrain 2>/dev/null)" in script
    assert 'keep="$keep $other"' in script
    assert script.index('keep="$keep $other"') < script.index("docker rmi"), "known before anything is removed"
    assert "the other node on this host" in script


def test_the_prune_of_a_single_node_reads_no_other_container():
    assert "other=" not in prune_script(apply=True)


def test_an_other_container_that_is_not_there_keeps_nothing_and_fails_nothing():
    """A second node that is stopped has no image to keep: the read is empty and the prune goes on."""
    script = prune_script(apply=True, keep_running=("dbabrain_b",))

    assert 'if [ -n "$other" ]; then keep="$keep $other"' in script
