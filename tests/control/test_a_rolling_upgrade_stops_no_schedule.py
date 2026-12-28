"""`deploy-code` on an estate of two nodes: one node at a time, and the schedule never stops.

The operator, 2026-12-19: *upgrade one node while the other works; only when it is up and stable,
upgrade the other.* And on 2026-12-22: the two nodes are **two containers on one host**. What
`deploy-code` must then never do, each a test below against a made-up worker (no SSH, no Docker):

- **Stop the node that schedules while aiming at the other.** `docker compose stop` finds "its"
  containers by project name - the folder's base name. Two tool roots whose folders end alike are one
  project, and the standby's deploy would stop the holder. Read on the host and refused before
  anything is built.
- **Move the lease and then be refused.** With another node on the store the configuration's plan and
  the store's steps are checked *before* the hand-over: a deploy that is going to be refused must not
  have moved the schedule first. A store step left is a refusal (the operator's D7: such a version is
  deployed with a stop, and its release note says so) - the store is not changed under a node that
  still runs the previous version.
- **Leave a compose file that names an image nothing runs.** Every refusal after the file was written
  puts it back.
- **Remove the other node's image.** "The worker holds one dbabrain" is one per node: during a rolling
  upgrade the two containers run two versions, and the prune keeps both.
- **Check the wrong unlock folder.** Each container has its own in place of `/run/dbabrain`; the one
  held to a tmpfs is the one this node's compose file mounts.

A single node is the case that must not change: it is asked who schedules, answers "this node, alone",
and is stopped and started as every deploy before.
"""

from __future__ import annotations

import pytest

from dbabrain.control import deploy_code, scheduler_handover
from dbabrain.control.scheduler_handover import Move

from tests.control.test_deploy_code_ships_the_code_only import COMPOSE, _Client

SETTINGS = {"lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800}
OTHER = {"node": "node-b", "host": "dbabrain_b", "version": "2.87.37", "live": True}
#: The node a lease may go to: deployed first, so it runs this version already (the operator, 2026-12-22).
UPGRADED = {**OTHER, "version": "2.88.0"}
REPORT = {"this_node": "node-a", "settings": SETTINGS, "open_runs": []}

STANDBY = Move(scheduler_handover.SWITCH_AT_ONCE, "this node stands by - node node-b on dbabrain_b schedules",
               others=[OTHER], report=REPORT)
HOLDER = Move(scheduler_handover.HAND_OVER, "this node schedules; node node-b takes the scheduler lease",
              to_node="node-b", others=[UPGRADED], report=REPORT)
ALONE = Move(scheduler_handover.STOP_AS_BEFORE, "this node schedules and no other node is standing by",
             report=REPORT)
UNREADABLE = Move(scheduler_handover.REFUSED, "the running container did not answer scheduler-status (exit 137)")


class Worker:
    def __init__(self, monkeypatch, *, move, compose=COMPOSE, projects=None, made_in="/opt/dbabrain"):
        self.client = _Client()
        self.commands: list[str] = []
        self.events: list[str] = []
        self.moves = [move] if isinstance(move, Move) else list(move)
        self.projects = projects or {}
        self.failing_script = ""
        self.handover_error: Exception | None = None
        monkeypatch.setattr(deploy_code, "worker_connect", lambda *a, **k: self.client)
        monkeypatch.setattr(deploy_code, "read_version", lambda: "2.88.0")
        monkeypatch.setattr(deploy_code, "require_docker", lambda: None)
        monkeypatch.setattr(deploy_code, "run_local", lambda cmd, cwd=None: self.events.append("build"))
        monkeypatch.setattr(deploy_code, "_local_image_id", lambda tag: "sha256:abc")
        monkeypatch.setattr("dbabrain.control.worker_unlock.time.sleep", lambda _s: None)

        def capture(_client, command):
            self.commands.append(command)
            if command.startswith("stat -f"):
                return 0, "tmpfs\n", ""
            if "/proc/swaps" in command:
                return 0, "swaps-read\n", ""
            if command.startswith("cat "):
                return 0, compose, ""
            if "docker compose config" in command:
                folder = command.split(" ", 2)[1]
                return 0, self.projects.get(folder, folder.rstrip("/").rsplit("/", 1)[-1]) + "\n", ""
            if "com.docker.compose.project.working_dir" in command:
                return 0, made_in + "\n", ""
            if "image inspect" in command:
                return 0, "sha256:abc\n", ""
            return 0, "0 running dbabrain:2.88.0\n", ""

        def run(_client, command, **_kwargs):
            self.commands.append(command)
            if "docker-compose.yml.before docker-compose.yml" in command and "mkdir" not in command:
                self.events.append("compose put back")
            return 0

        def read_move(_client, _container, _key):
            return self.moves.pop(0) if len(self.moves) > 1 else self.moves[0]

        def hand_over(_ask, move, *, asked_by, **_kwargs):
            self.events.append(f"hand over to {move.to_node} asked by {asked_by}")
            if self.handover_error:
                raise self.handover_error
            return {"to_node": move.to_node, "lease_number": 5, "waited_seconds": 20, "left_open": []}

        def run_script(script, *, stdin=None):
            name = ("checks" if "the scheduler lease has not moved" in script
                    else "switch" if "docker compose up -d" in script else "unlock")
            self.events.append(name)
            self.client.calls.append(("script", script))
            ok = name != self.failing_script
            return type("R", (), {"ok": ok, "stdout": "", "stderr": "", "exit_code": 0 if ok else 4})()

        self.client.run_script = run_script
        monkeypatch.setattr(deploy_code, "ssh_capture", capture)
        monkeypatch.setattr(deploy_code, "ssh_run", run)
        monkeypatch.setattr(scheduler_handover, "read_move", read_move)
        monkeypatch.setattr(scheduler_handover, "hand_over", hand_over)
        monkeypatch.setattr(deploy_code, "unlock_worker", lambda _client, **_kwargs: self.events.append("unlock") or 0)
        monkeypatch.setattr(deploy_code, "prune_worker",
                            lambda _client, **kwargs: self.events.append(f"prune keeps {kwargs['keep_running']}") or 0)

    def deploy(self, **kwargs):
        return deploy_code.deploy_code(host="192.0.2.10", user="ops", password="pw", secret_key="k3y", **kwargs)


TWO = {"other_nodes": (("node-b", "dbabrain_b", "/opt/dbabrain_b"),)}


# --------------------------------------------------------------------------- #
# One node: as every deploy before
# --------------------------------------------------------------------------- #
def test_a_single_node_is_stopped_and_started_as_before(monkeypatch):
    worker = Worker(monkeypatch, move=ALONE)

    answer = worker.deploy(apply=True)

    assert worker.events == ["build", "build", "switch", "unlock", "prune keeps ()"]
    assert answer["applied"] and answer["scheduler"] == scheduler_handover.STOP_AS_BEFORE
    assert answer["handover"] is None


def test_the_plan_of_a_single_node_says_who_schedules_and_adds_no_step(monkeypatch, capsys):
    worker = Worker(monkeypatch, move=ALONE)

    answer = worker.deploy()

    assert "scheduler: this node schedules and no other node is standing by" in capsys.readouterr().out
    assert answer["scheduler"] == scheduler_handover.STOP_AS_BEFORE
    assert not any("scheduler lease" in step for step in answer["steps"])


# --------------------------------------------------------------------------- #
# Two nodes
# --------------------------------------------------------------------------- #
def test_a_standby_is_checked_and_switched_and_nothing_is_handed_over(monkeypatch):
    worker = Worker(monkeypatch, move=STANDBY)

    answer = worker.deploy(apply=True, **TWO)

    assert worker.events == ["build", "build", "checks", "switch", "unlock", "prune keeps ('dbabrain_b',)"]
    assert answer["scheduler"] == scheduler_handover.SWITCH_AT_ONCE and answer["handover"] is None


def test_the_holder_is_checked_then_hands_over_then_is_stopped_in_that_order(monkeypatch):
    worker = Worker(monkeypatch, move=HOLDER)

    answer = worker.deploy(apply=True, **TWO)

    assert worker.events == ["build", "build", "checks", "hand over to node-b asked by deploy-code 2.88.0",
                             "switch", "unlock", "prune keeps ('dbabrain_b',)"]
    assert answer["scheduler"] == scheduler_handover.HAND_OVER and answer["handover"]["lease_number"] == 5


def test_the_plan_of_the_holder_names_the_check_and_the_hand_over_before_the_stop(monkeypatch):
    worker = Worker(monkeypatch, move=HOLDER)

    steps = worker.deploy(**TWO)["steps"]

    stop = steps.index("stop and remove the running container")
    assert "before the lease moves" in steps[stop - 2]
    assert steps[stop - 1].startswith("ask node node-b to take the scheduler lease - it must run this version already - "
                                      "wait until it has")
    assert "a run still open then is not cut: the deploy stops there" in steps[stop - 1]
    assert worker.events == [], "a plan builds nothing, asks for no hand-over and stops nothing"


def test_who_schedules_is_read_again_just_before_the_stop(monkeypatch):
    """The image takes minutes to arrive: a node that stood by when the plan was read may hold the lease now."""
    worker = Worker(monkeypatch, move=[STANDBY, HOLDER])

    answer = worker.deploy(apply=True, **TWO)

    assert "hand over to node-b asked by deploy-code 2.88.0" in worker.events
    assert answer["scheduler"] == scheduler_handover.HAND_OVER


def test_a_store_step_left_refuses_before_the_lease_moves_and_nothing_is_stopped(monkeypatch):
    worker = Worker(monkeypatch, move=HOLDER)
    worker.failing_script = "checks"

    with pytest.raises(deploy_code.DeployCodeError, match="the check before the scheduler lease moves failed"):
        worker.deploy(apply=True, **TWO)

    assert worker.events == ["build", "build", "checks"], "no hand-over, no switch: the holder still schedules"


def test_the_check_says_that_a_version_with_store_steps_is_deployed_with_a_stop():
    script = deploy_code.checks_script("/opt/dbabrain", "dbabrain", before_compose="runtime/pre/x.before",
                                       others="node node-b on dbabrain_b (version 2.87.37)")

    assert "exit 3" in script and "exit 4" in script
    assert script.count("cp -p runtime/pre/x.before docker-compose.yml") == 2, "either refusal puts the file back"
    assert "another node is running on the same store: node node-b on dbabrain_b (version 2.87.37)" in script
    assert "is deployed with a stop" in script and "--apply-store-steps" in script
    assert "store-steps --apply" not in script, "the store is only read: it is not changed under the other node"
    assert "docker compose stop" not in script.replace("(docker compose stop, on its host)", ""), (
        "the check stops nothing")
    assert "k3y" not in script


def test_a_hand_over_nobody_takes_puts_the_compose_file_back_and_stops_nothing(monkeypatch):
    worker = Worker(monkeypatch, move=HOLDER)
    worker.handover_error = scheduler_handover.HandoverFailed("node node-b did not take the scheduler lease")

    with pytest.raises(scheduler_handover.HandoverFailed, match="did not take"):
        worker.deploy(apply=True, **TWO)

    assert worker.events[-1] == "compose put back"
    assert "switch" not in worker.events and "unlock" not in worker.events


def test_a_holder_whose_lease_cannot_be_read_is_refused_before_anything_is_built(monkeypatch):
    worker = Worker(monkeypatch, move=UNREADABLE)

    with pytest.raises(deploy_code.DeployCodeError, match="did not answer scheduler-status.*Nothing was built"):
        worker.deploy(apply=True)

    assert worker.events == [] and ("write", "/opt/dbabrain/docker-compose.yml") not in worker.client.calls


def test_a_lease_that_becomes_unreadable_after_the_file_was_written_puts_it_back(monkeypatch):
    worker = Worker(monkeypatch, move=[STANDBY, UNREADABLE])

    with pytest.raises(deploy_code.DeployCodeError, match="The compose file is put back and nothing was stopped"):
        worker.deploy(apply=True, **TWO)

    assert worker.events == ["build", "build", "compose put back"]


# --------------------------------------------------------------------------- #
# Two containers on one host
# --------------------------------------------------------------------------- #
def test_two_tool_roots_that_are_one_compose_project_are_refused_before_anything_is_built(monkeypatch):
    """/opt/a/dbabrain and /opt/b/dbabrain: `docker compose stop` in either stops both."""
    worker = Worker(monkeypatch, move=STANDBY, projects={"/opt/dbabrain": "dbabrain", "/opt/b/dbabrain": "dbabrain"})

    with pytest.raises(deploy_code.DeployCodeError) as refusal:
        worker.deploy(apply=True, other_nodes=(("node-b", "dbabrain_b", "/opt/b/dbabrain"),))

    assert "are one compose project ('dbabrain')" in str(refusal.value)
    assert "stops both nodes' containers" in str(refusal.value) and "Nothing was built or changed" in str(refusal.value)
    assert worker.events == []


def test_a_project_name_that_cannot_be_read_stops_the_deploy(monkeypatch):
    worker = Worker(monkeypatch, move=STANDBY, projects={"/opt/dbabrain": ""})

    with pytest.raises(deploy_code.DeployCodeError, match="project's name could not be read in /opt/dbabrain"):
        worker.deploy(apply=True, **TWO)

    assert worker.events == []


def test_a_container_made_from_another_folder_than_the_one_named_is_refused(monkeypatch):
    """--node names node-a's folder and node-b's container, or the other way round: two different nodes."""
    worker = Worker(monkeypatch, move=STANDBY, made_in="/opt/dbabrain_b")

    with pytest.raises(deploy_code.DeployCodeError, match="was made from /opt/dbabrain_b, not /opt/dbabrain"):
        worker.deploy(apply=True, **TWO)

    assert worker.events == []


def test_a_single_node_is_never_asked_for_its_compose_project(monkeypatch):
    worker = Worker(monkeypatch, move=ALONE)

    worker.deploy(apply=True)

    assert not any("docker compose config" in command for command in worker.commands)


OWN_UNLOCK = COMPOSE.replace("    volumes:\n", "    volumes:\n      - /run/dbabrain_b:/run/dbabrain\n")


def test_a_nodes_own_unlock_folder_is_the_one_held_to_a_tmpfs_and_is_left_as_it_is(monkeypatch):
    worker = Worker(monkeypatch, move=STANDBY, compose=OWN_UNLOCK)

    worker.deploy(**TWO)

    assert deploy_code.unlock_host_folder(OWN_UNLOCK) == "/run/dbabrain_b"
    assert "stat -f -c %T /run" in worker.commands
    plan = deploy_code.plan_compose(OWN_UNLOCK, "dbabrain:2.88.0")
    assert "      - /run/dbabrain_b:/run/dbabrain\n" in plan.text
    assert "      - /run/dbabrain:/run/dbabrain\n" not in plan.text, (
        "a second mount of the shared folder would give both containers one unlock file")


def test_an_unlock_folder_on_a_disk_is_refused_by_the_folder_this_node_states(monkeypatch):
    on_disk = COMPOSE.replace("    volumes:\n", "    volumes:\n      - /opt/dbabrain_b/unlock:/run/dbabrain\n")
    worker = Worker(monkeypatch, move=STANDBY, compose=on_disk)
    monkeypatch.setattr(deploy_code, "ssh_capture", lambda _c, command: (
        (0, on_disk, "") if command.startswith("cat ") else (0, "ext2/ext3\n", "")))

    with pytest.raises(deploy_code.DeployCodeError, match="/opt/dbabrain_b/unlock is on ext2/ext3, not a tmpfs"):
        worker.deploy(apply=True, **TWO)


def test_a_file_that_mounts_no_unlock_folder_yet_is_given_the_shipped_one():
    assert deploy_code.unlock_host_folder(COMPOSE) == "/run/dbabrain"
