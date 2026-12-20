"""A deploy whose configuration will not upgrade leaves the worker running (1.517, 2026-12-09).

`deploy-code`'s switch stopped and removed the running container, then planned `upgrade-config` in the new
image. On 2026-12-09 that plan met two conflicts (a retention stated on an entry and on its job), the script
stopped there, and the estate's scheduler had no container for 2.5 minutes until the config was fixed and the
deploy run again. The plan now runs beside the running container, and a plan that fails puts the compose file
back and exits before anything is stopped.
"""

from __future__ import annotations

from dbabrain.control.deploy_code import switch_script

BEFORE = "runtime/pre_deploy_9.9.9_x/docker-compose.yml.before"


def _lines() -> list[str]:
    return switch_script("/opt/dbabrain", "dbabrain", before_compose=BEFORE, sealed=True).splitlines()


def test_the_upgrade_is_planned_before_the_running_container_is_stopped():
    lines = _lines()
    plan = next(i for i, line in enumerate(lines) if "upgrade-config '{}'" in line)
    stop = lines.index("docker compose stop -t 120")
    assert plan < stop
    assert lines[plan].startswith("if ! ")


def test_a_plan_that_fails_puts_the_compose_file_back_and_stops_nothing():
    lines = _lines()
    plan = next(i for i, line in enumerate(lines) if "upgrade-config '{}'" in line)
    branch = lines[plan:lines.index("fi", plan)]
    assert any(line.strip() == f"cp -p {BEFORE} docker-compose.yml" for line in branch)
    assert any(line.strip() == "exit 3" for line in branch)
    assert not any("docker compose stop" in line or "docker compose rm" in line for line in branch)


def test_the_stores_steps_are_asked_before_the_stop_and_one_left_stops_nothing():
    """2026-12-19: two steps met after the switch, and every backup refused for 13 minutes."""
    lines = _lines()
    asked = next(i for i, line in enumerate(lines) if "store-steps" in line and line.startswith("if ! "))
    branch = lines[asked:lines.index("fi", asked)]

    assert asked < lines.index("docker compose stop -t 120") and "--apply" not in lines[asked]
    assert any(line.strip() == f"cp -p {BEFORE} docker-compose.yml" for line in branch)
    assert branch[-1].strip() == "exit 3" and "--apply-store-steps" in "".join(branch)


def test_the_steps_are_taken_before_the_stop_only_when_the_operator_says_so():
    lines = switch_script("/opt/dbabrain", "dbabrain", before_compose=BEFORE, apply_store_steps=True).splitlines()
    taken = next(i for i, line in enumerate(lines) if "store-steps --apply" in line)

    assert taken < lines.index("docker compose stop -t 120")


def test_the_upgrade_is_applied_only_after_the_plan_passed_and_the_old_container_is_gone():
    lines = _lines()
    apply = next(i for i, line in enumerate(lines) if "upgrade-config '{\"dry_run\": false}'" in line)
    assert lines.index("set -e") < lines.index("docker compose rm -f") < apply < lines.index("docker compose up -d")
