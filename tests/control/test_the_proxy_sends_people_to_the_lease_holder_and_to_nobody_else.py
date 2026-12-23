"""The proxy in front of two nodes sends people to the lease holder - and to nobody when there is none.

Two nodes each serve a console; people keep one address, held by a small reverse proxy on the host
(2.7.0.20, the operator's D6). ``control proxy-compose`` writes that proxy - ``haproxy.cfg`` and its
``docker-compose.yml`` - from what ``config.json`` and ``webhost_config.json`` state. Four things are
held of what it writes, because each is a way the address people open goes quietly wrong:

- **only the node that schedules is sent anybody.** Each node is asked the console's health path and
  taken on a 200 alone. Every server starts *down*, there is no backup server, nothing is
  re-dispatched: while no node holds the lease the proxy answers 503 with one plain sentence - never
  a node that stands by, whose pages say what the other node ran;
- **the client's address is the proxy's word.** It sets the forwarded header from the connection, so
  what a client wrote under that name never reaches a console - and it stands at exactly the address
  the consoles believe that header from, because both read it from one field;
- **nothing of it is in the code.** The image and its digest, the port, every interval and timeout,
  each node's address: stated, or the proxy is not written and the field is named;
- **nothing is sent or started.** Two files, here.

The last tests run the path from the files a person edits - a ``config.json`` and a
``webhost_config.json`` in a temporary tree - through the two commands, and read the three files they
write against each other and against what the console reads from the same tree.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from conftest import worker_compose_file

from dbabrain.control import _support, cli, node_compose, proxy_compose
from dbabrain.lib import config as config_lib
from dbabrain.lib import web_proxy
from dbabrain.lib.config import ClusterNode, WorkerProxy
from dbabrain.webhost.app import WebSettings

FIRST = ClusterNode(node_id="worker-a", host="192.0.2.115", container="dbabrain", remote_dir="/opt/dbabrain",
                    unlock_dir="/run/dbabrain", network="db_ops_default", network_external=False,
                    network_subnet="172.30.240.0/24", web_address="172.30.240.11:8080",
                    reports_dir="/opt/dbabrain/runtime/reports", sla_dir="/opt/dbabrain/runtime/sla")
SECOND = ClusterNode(node_id="worker-b", host="192.0.2.115", container="dbabrain_b", remote_dir="/opt/dbabrain_b",
                     unlock_dir="/run/dbabrain_b", network="db_ops_default", network_external=True,
                     web_address="172.30.240.12:8080",
                     reports_dir="/opt/dbabrain/runtime/reports", sla_dir="/opt/dbabrain/runtime/sla")
NODES = (FIRST, SECOND)
DIGEST = "sha256:" + "5e" * 32
PROXY = WorkerProxy(host="192.0.2.115", container="dbabrain_proxy", remote_dir="/opt/dbabrain_proxy",
                    image="haproxy:3.2.4-alpine", image_digest=DIGEST, publish="8080",
                    check_seconds=2, check_fall=3, check_rise=1, connect_timeout_seconds=4,
                    idle_timeout_seconds=120)
ADDRESS = "172.30.240.10"


def _config(proxy=PROXY, nodes=NODES, address=ADDRESS) -> str:
    return proxy_compose.render_config(proxy, nodes, address)


def _lines(text: str) -> list[str]:
    """What HAProxy reads: every line that is not a comment, stripped."""
    return [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]


def _section(text: str, name: str) -> list[str]:
    lines, inside, found = _lines(text), False, []
    for line in lines:
        if re.match(r"^(global|defaults|frontend|backend)\b", line):
            inside = line == name
        elif inside:
            found.append(line)
    return found


# --------------------------------------------------------------------------- #
# config.json states it
# --------------------------------------------------------------------------- #
def test_a_proxy_entry_is_read_as_it_is_stated():
    (proxy,) = config_lib._parse_worker_proxies([{
        "host": "192.0.2.115", "container": "dbabrain_proxy", "remote_dir": "/opt/dbabrain_proxy/",
        "image": "haproxy:3.2.4-alpine", "image_digest": DIGEST, "publish": "8080", "check_seconds": 2,
        "check_fall": 3, "check_rise": 1, "connect_timeout_seconds": 4, "idle_timeout_seconds": 120}])

    assert proxy == PROXY


def test_an_entry_that_states_only_its_host_has_no_other_value():
    (proxy,) = config_lib._parse_worker_proxies([{"host": "192.0.2.115"}])

    assert [getattr(proxy, name) for name in proxy_compose.FIELDS] == [""] * 5
    assert [getattr(proxy, name) for name in proxy_compose.NUMBERS] == [None] * 5


def test_a_number_that_is_a_word_true_or_a_fraction_is_not_stated():
    (proxy,) = config_lib._parse_worker_proxies([{"host": "h", "check_seconds": "2", "check_fall": True,
                                                  "check_rise": 1.5, "connect_timeout_seconds": None}])

    assert (proxy.check_seconds, proxy.check_fall, proxy.check_rise, proxy.connect_timeout_seconds) == (None,) * 4


def test_config_json_carries_the_proxies_beside_the_workers(tmp_path, monkeypatch):
    monkeypatch.delenv("DBABRAIN_NODE_ROLE", raising=False)
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"timezone": "UTC", "worker": [{"node_id": "w", "host": "192.0.2.115"}],
                                "worker_proxy": [{"host": "192.0.2.115", "publish": "8080"}, {"container": "x"}]}),
                    encoding="utf-8")

    config = config_lib.load_config(path)

    assert [proxy.host for proxy in config.worker_proxy] == ["192.0.2.115"], "an entry with no host fronts nothing"
    assert config_lib.load_config(_tree(tmp_path / "none", worker_proxy=None)).worker_proxy == ()


# --------------------------------------------------------------------------- #
# only the node that schedules is sent anybody
# --------------------------------------------------------------------------- #
def test_each_node_is_asked_the_consoles_health_path_and_taken_on_a_200_alone():
    backend = _section(_config(), "backend nodes")

    assert "option httpchk" in backend
    assert f"http-check send meth GET uri {web_proxy.HEALTH_PATH}" in backend
    assert "http-check expect status 200" in backend


def test_every_node_is_a_server_at_the_address_it_states_and_every_one_is_checked():
    backend = _section(_config(), "backend nodes")

    assert [line for line in backend if line.startswith("server ")] == [
        "server worker-a 172.30.240.11:8080", "server worker-b 172.30.240.12:8080"]
    (default,) = [line for line in backend if line.startswith("default-server ")]
    assert default.split()[1] == "check", "set once for every server: a server with no check is always up"


def test_every_server_starts_down():
    """A proxy that has just started knows nothing. Up until proven down, its first requests go to
    whichever node is listed first - a standby as often as not."""
    (default,) = [line for line in _section(_config(), "backend nodes") if line.startswith("default-server ")]

    assert "init-state fully-down" in default


def test_while_nobody_holds_the_lease_the_answer_is_503_and_one_plain_sentence():
    (answer,) = [line for line in _section(_config(), "backend nodes") if line.startswith("http-error ")]

    assert answer == ('http-error status 503 content-type "text/plain; charset=utf-8" '
                      f'string "{proxy_compose.NOBODY_SCHEDULES}"')
    assert "no node holds the scheduler lease" in proxy_compose.NOBODY_SCHEDULES
    for unsafe in ('"', "\\", "$", "%", "\n"):
        assert unsafe not in proxy_compose.NOBODY_SCHEDULES, "it stands inside a quoted string of the configuration"


def test_the_sentence_names_no_node_no_host_and_no_address():
    """It is said to whoever reaches the port, signed in or not."""
    for node in NODES:
        for told in (node.node_id, node.host, node.web_address.split(":")[0], node.remote_dir, PROXY.container):
            assert told not in proxy_compose.NOBODY_SCHEDULES
    assert not re.search(r"\d", proxy_compose.NOBODY_SCHEDULES), "no address, no port, no version, no count"


def test_there_is_no_way_round_the_check_to_a_node_that_stands_by():
    """Each of these is how a proxy "helpfully" keeps serving when its checks say nobody should: a
    backup server, the last server kept alive, a request moved to another server, a check switched off."""
    said = " ".join(_lines(_config()))

    for way_round in (" backup", "redispatch", "allbackups", "no-check", "force-persist", "use-server",
                      "on-error", "option persist", "disabled"):
        assert way_round not in said, way_round
    assert said.count("backend ") == 2, "one backend, named once by the frontend: no second pool to fall to"


def test_the_proxy_never_answers_from_what_it_remembers():
    """No cache and no stick table: a page is whatever the lease holder says now."""
    said = " ".join(_lines(_config()))

    assert "cache" not in said and "stick" not in said


# --------------------------------------------------------------------------- #
# the client's address is the proxy's word
# --------------------------------------------------------------------------- #
def test_the_forwarded_header_is_set_from_the_connection_never_added_to():
    frontend = _section(_config(), "frontend console")

    assert f"http-request set-header {web_proxy.FORWARDED_HEADER} %[src]" in frontend
    said = " ".join(_lines(_config()))
    assert "option forwardfor" not in said and "add-header" not in said, "each of these keeps the client's own claim"


def test_the_proxy_stands_at_the_address_the_consoles_believe():
    service = yaml.safe_load(proxy_compose.render_compose(PROXY, NODES, ADDRESS))["services"]["proxy"]

    assert service["networks"] == {"default": {"ipv4_address": ADDRESS}}


# --------------------------------------------------------------------------- #
# nothing of it is in the code
# --------------------------------------------------------------------------- #
def test_the_intervals_and_timeouts_are_the_ones_stated():
    other = replace(PROXY, check_seconds=7, check_fall=5, check_rise=4, connect_timeout_seconds=9,
                    idle_timeout_seconds=333)

    stated, changed = _lines(_config()), _lines(_config(other))

    assert "default-server check inter 2s fall 3 rise 1 init-state fully-down" in stated
    assert "default-server check inter 7s fall 5 rise 4 init-state fully-down" in changed
    assert ["timeout connect 4s", "timeout client 120s", "timeout server 120s"] == [
        line for line in stated if line.startswith("timeout ")]
    assert ["timeout connect 9s", "timeout client 333s", "timeout server 333s"] == [
        line for line in changed if line.startswith("timeout ")]


def test_the_image_is_pinned_by_its_version_and_by_its_digest():
    service = yaml.safe_load(proxy_compose.render_compose(PROXY, NODES, ADDRESS))["services"]["proxy"]

    assert service["image"] == f"haproxy:3.2.4-alpine@{DIGEST}"


def test_the_compose_file_publishes_the_stated_port_and_joins_the_nodes_network():
    document = yaml.safe_load(proxy_compose.render_compose(replace(PROXY, publish="127.0.0.1:8088"), NODES, ADDRESS))
    service = document["services"]["proxy"]

    assert service["ports"] == ["127.0.0.1:8088:8088"]
    assert "bind :8088" in _lines(_config(replace(PROXY, publish="127.0.0.1:8088")))
    assert service["container_name"] == "dbabrain_proxy" and document["name"] == "dbabrain_proxy"
    assert document["networks"] == {"default": {"name": "db_ops_default", "external": True}}
    assert service["volumes"] == ["./haproxy.cfg:/usr/local/etc/haproxy/haproxy.cfg:ro"]
    assert service["read_only"] is True
    assert service["logging"]["driver"] == "json-file" and service["logging"]["options"]["max-size"] == "10m", \
        "a line for every request: without a cap Docker's file grows until the host's disk is full"


@pytest.mark.parametrize("field", proxy_compose.FIELDS + proxy_compose.NUMBERS)
def test_a_field_left_out_is_named_and_nothing_is_written(field):
    left_out = replace(PROXY, **{field: None if field in proxy_compose.NUMBERS else ""})

    for write in (proxy_compose.render_config, proxy_compose.render_compose):
        with pytest.raises(proxy_compose.ProxyComposeRefused) as refused:
            write(left_out, NODES, ADDRESS)

        assert f"the proxy of 192.0.2.115 states no {field} in config.json (worker_proxy[])" in str(refused.value)
        assert "none has a value in the code" in str(refused.value) and "Nothing was written" in str(refused.value)


@pytest.mark.parametrize("field", proxy_compose.NUMBERS)
@pytest.mark.parametrize("value", [0, -1, True, "2", 2.5])
def test_a_number_that_is_not_one_or_more_is_not_stated(field, value):
    assert field in proxy_compose.missing(replace(PROXY, **{field: value}))


@pytest.mark.parametrize("image", ["haproxy", "haproxy:latest", "haproxy:lts", "registry.example:5000/haproxy",
                                   f"haproxy:3.2.4-alpine@{DIGEST}"])
def test_an_image_with_no_version_tag_is_refused(image):
    with pytest.raises(proxy_compose.ProxyComposeRefused) as refused:
        _config(replace(PROXY, image=image))

    assert f"states image {image!r}: an image is pinned by a version tag" in str(refused.value)


@pytest.mark.parametrize("digest", ["3.2.4", "sha256:abc", "sha256:" + "G" * 64, "md5:" + "a" * 64, DIGEST.upper()])
def test_a_digest_that_is_not_one_is_refused(digest):
    with pytest.raises(proxy_compose.ProxyComposeRefused) as refused:
        _config(replace(PROXY, image_digest=digest))

    assert f"states image_digest {digest!r}" in str(refused.value)


@pytest.mark.parametrize("publish", ["http", "8080:8080", "0", "70000", "999.1.1.1:8080", "localhost:8080"])
def test_a_publish_that_is_not_a_host_port_is_refused(publish):
    with pytest.raises(proxy_compose.ProxyComposeRefused) as refused:
        _config(replace(PROXY, publish=publish))

    assert f"states publish {publish!r}" in str(refused.value)


# --------------------------------------------------------------------------- #
# fails: the proxy's own address, and the nodes it fronts
# --------------------------------------------------------------------------- #
def test_with_no_proxy_address_stated_no_proxy_is_written_and_the_field_is_named():
    """The consoles would believe nobody: the proxy would work, and one person's wrong passwords would
    refuse everybody behind it. Refused before the first file, by the name of the field to state."""
    for write in (proxy_compose.render_config, proxy_compose.render_compose):
        with pytest.raises(proxy_compose.ProxyComposeRefused) as refused:
            write(PROXY, NODES, "")

        assert "webhost_config.json states no web.proxy_address" in str(refused.value)
        assert "one person's wrong passwords refuse everybody" in str(refused.value)


def test_the_proxys_address_cannot_be_a_nodes_own():
    with pytest.raises(proxy_compose.ProxyComposeRefused) as refused:
        _config(address="172.30.240.12")

    assert "web.proxy_address 172.30.240.12 is node worker-b's own address" in str(refused.value)


def test_the_proxys_address_is_on_the_nodes_network():
    with pytest.raises(proxy_compose.ProxyComposeRefused) as refused:
        _config(address="172.31.0.10")

    assert "web.proxy_address 172.31.0.10 is outside the subnet 172.30.240.0/24 of the network db_ops_default" \
        in str(refused.value)


@pytest.mark.parametrize("address", ["", "dbabrain_b:8080", "172.30.240.12"])
def test_a_node_with_no_address_the_proxy_can_reach_stops_the_proxy(address):
    with pytest.raises(proxy_compose.ProxyComposeRefused) as refused:
        _config(nodes=(FIRST, replace(SECOND, web_address=address)))

    assert "node worker-b on 192.0.2.115 states no web_address the proxy can reach" in str(refused.value)


def test_a_host_with_no_node_has_nothing_to_front():
    with pytest.raises(proxy_compose.ProxyComposeRefused) as refused:
        _config(nodes=())

    assert "config.json names no worker node on 192.0.2.115" in str(refused.value)


def test_nodes_on_two_networks_cannot_share_one_proxy():
    with pytest.raises(proxy_compose.ProxyComposeRefused) as refused:
        proxy_compose.render_compose(PROXY, (FIRST, replace(SECOND, network="other_net")), ADDRESS)

    assert "the nodes on 192.0.2.115 state different networks (db_ops_default, other_net)" in str(refused.value)


def test_a_node_whose_name_cannot_be_a_server_name_is_refused():
    with pytest.raises(proxy_compose.ProxyComposeRefused) as refused:
        _config(nodes=(FIRST, replace(SECOND, node_id="worker b")))

    assert "node 'worker b' on 192.0.2.115 cannot be named in the proxy's configuration" in str(refused.value)


# --------------------------------------------------------------------------- #
# from the files a person edits to the files that go to the host
# --------------------------------------------------------------------------- #
def _entry(node: ClusterNode) -> dict:
    stated = {name: value for name, value in node.__dict__.items() if value not in ("", None) and name != "port"}
    return stated


def _tree(root: Path, *, worker_proxy=PROXY, web: dict | None = None, nodes=NODES) -> Path:
    """A tool root as a person keeps one: ``config.json`` and ``data/webhost_config.json``."""
    (root / "data").mkdir(parents=True, exist_ok=True)
    document = {"timezone": "UTC", "worker": [_entry(node) for node in nodes]}
    if worker_proxy is not None:
        document["worker_proxy"] = [dict(worker_proxy.__dict__)]
    (root / "config.json").write_text(json.dumps(document), encoding="utf-8")
    if web is not None:
        (root / "data" / "webhost_config.json").write_text(json.dumps({"web": web}), encoding="utf-8")
    return root / "config.json"


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """Point the control app at a temporary tool root. Nothing of this repository's own ``config.json``
    or ``data/`` is read: the worker it names and the store behind it are production."""
    monkeypatch.delenv("DBABRAIN_NODE_ROLE", raising=False)

    def build(**given) -> Path:
        root = tmp_path / "root"
        monkeypatch.setattr(_support, "DEFAULT_CONFIG_PATH", _tree(root, **given))
        monkeypatch.setattr(_support, "DBABRAIN_ROOT", root)
        return root

    return build


def _written(root: Path, tmp_path: Path) -> dict:
    """Run the two commands for a whole host; every file they wrote, parsed."""
    out = tmp_path / "out"
    out.mkdir()
    assert cli.main(["proxy-compose", "--host", "192.0.2.115", "--output-dir", str(out)]) == 0
    files = {"haproxy.cfg": (out / "haproxy.cfg").read_text(encoding="utf-8"),
             "proxy": yaml.safe_load((out / "docker-compose.yml").read_text(encoding="utf-8"))}
    for node in NODES:
        target = out / f"{node.node_id}.yml"
        assert cli.main(["node-compose", "--node", node.node_id, "--template", worker_compose_file(tmp_path),
                         "--output", str(target)]) == 0
        files[node.node_id] = yaml.safe_load(target.read_text(encoding="utf-8"))
    return files


def test_the_files_of_one_host_agree_with_each_other_and_with_what_the_console_reads(tree, tmp_path, capsys):
    """One edit of two files, two commands, four files for the host. Read against each other:

    - the proxy sends to exactly the addresses the two containers are pinned to;
    - the proxy is pinned to exactly the address the console - reading the same ``webhost_config.json``
      a node is given - believes a forwarded address from;
    - all three containers are on one network, and both nodes mount one folder of pages.
    """
    root = tree(web={"mount": "ops", "proxy_address": ADDRESS})

    files = _written(root, tmp_path)

    # A node's file states its address through the variable a one-off run sets to nothing; what stands
    # when the node itself starts is the address after the dash.
    pinned = {name: files[name]["services"]["dbabrain"]["networks"]["default"]["ipv4_address"]
              .removeprefix("${DBABRAIN_NODE_ADDRESS-").removesuffix("}")
              for name in ("worker-a", "worker-b")}
    servers = dict(line.split()[1:3] for line in _lines(files["haproxy.cfg"]) if line.startswith("server "))
    assert servers == {name: f"{address}:8080" for name, address in pinned.items()}

    console = WebSettings.from_payload(json.loads((root / "data" / "webhost_config.json").read_text("utf-8")))
    proxy_at = files["proxy"]["services"]["proxy"]["networks"]["default"]["ipv4_address"]
    assert proxy_at == console.proxy_address == ADDRESS
    assert proxy_at not in pinned.values()

    assert {files[name]["networks"]["default"]["name"] for name in ("proxy", "worker-a", "worker-b")} == {
        "db_ops_default"}
    pages = [sorted(bind for bind in files[name]["services"]["dbabrain"]["volumes"]
                    if bind.endswith(("/runtime/reports", "/runtime/sla"))) for name in ("worker-a", "worker-b")]
    assert pages[0] == pages[1] and len(pages[0]) == 2

    assert files["proxy"]["services"]["proxy"]["ports"] == ["8080:8080"], "the address people have today"
    assert all("ports" not in files[name]["services"]["dbabrain"] for name in ("worker-a", "worker-b"))
    assert "nothing was sent or started" in capsys.readouterr().out


def test_printed_when_no_folder_is_given(tree, capsys):
    tree(web={"proxy_address": ADDRESS})

    assert cli.main(["proxy-compose", "--host", "192.0.2.115"]) == 0

    out = capsys.readouterr().out
    assert "# ----- haproxy.cfg -----" in out and "# ----- docker-compose.yml -----" in out
    assert "server worker-b 172.30.240.12:8080" in out and f"@{DIGEST}" in out


def test_a_tree_whose_console_states_no_proxy_address_gets_no_proxy(tree, tmp_path, capsys):
    """The link between the two files, broken at the console's end: no ``web.proxy_address`` - or no
    ``webhost_config.json`` at all - and neither file of the proxy is written."""
    for web in ({"mount": "ops"}, None):
        tree(web=web)
        out = tmp_path / f"out-{bool(web)}"
        out.mkdir()

        with pytest.raises(SystemExit) as refused:
            cli.main(["proxy-compose", "--host", "192.0.2.115", "--output-dir", str(out)])

        assert "webhost_config.json states no web.proxy_address" in str(refused.value)
        assert list(out.iterdir()) == []


def test_a_proxy_address_that_is_not_one_address_is_refused_as_the_console_refuses_it(tree):
    tree(web={"proxy_address": "172.30.240.0/24"})

    with pytest.raises(web_proxy.ProxyAddressInvalid) as refused:
        cli.main(["proxy-compose", "--host", "192.0.2.115"])

    assert "web.proxy_address must be one IP address" in str(refused.value)


def test_a_host_config_json_states_no_proxy_for_is_told_which_hosts_have_one(tree, capsys):
    tree(web={"proxy_address": ADDRESS})

    assert cli.main(["proxy-compose", "--host", "192.0.2.9"]) == 2
    assert "config.json states 0 proxies for that host (worker_proxy[])" in capsys.readouterr().err

    tree(web={"proxy_address": ADDRESS}, worker_proxy=None)
    assert cli.main(["proxy-compose", "--host", "192.0.2.115"]) == 2
    assert "It states one for: no host" in capsys.readouterr().err


def test_two_nodes_that_collide_stop_the_proxy_too(tree, capsys):
    tree(web={"proxy_address": ADDRESS}, nodes=(FIRST, replace(SECOND, unlock_dir="/run/dbabrain")))

    assert cli.main(["proxy-compose", "--host", "192.0.2.115"]) == 2

    assert "both state unlock_dir '/run/dbabrain'" in capsys.readouterr().err


def test_a_folder_that_is_not_there_is_not_made(tree, tmp_path, capsys):
    tree(web={"proxy_address": ADDRESS})

    assert cli.main(["proxy-compose", "--host", "192.0.2.115", "--output-dir", str(tmp_path / "absent")]) == 2

    assert "is not a folder" in capsys.readouterr().err and not (tmp_path / "absent").exists()
