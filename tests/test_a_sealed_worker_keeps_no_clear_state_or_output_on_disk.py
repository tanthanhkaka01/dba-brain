"""What S7 left clear on a sealed worker's disk is sealed, in memory or capped (2.0.0, 1.500, plan S9).

The operator's goal (2026-12-02): *with no key, nothing on the worker can be used*. After S7 the host still
held, in clear: the closed SLA months (availability per server), the collector's claim files (named by server
and category), and Docker's copy of everything the container printed - the daemon's event lines for the
container's whole life, under ``/var/lib/docker``. The live log of the day stays clear by the operator's choice
(*the old days sealed is enough*), so what Docker keeps is held to the same: the last hours.

- ``runtime/sla/`` is sealed in place like the report pages, and the SLA page reads a sealed month without
  counting it again from the archive;
- ``runtime/metric_claims`` is a tmpfs (a lock lives only as long as its handle);
- a sealed compose file caps what Docker keeps of the container's output, and ``deploy-code`` adds the cap and
  the new tmpfs to a worker sealed by an earlier version; a ``logging:`` the operator set is left alone.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

pytest.importorskip("pyrage")

from dbabrain.control.deploy_code import plan_compose  # noqa: E402
from dbabrain.lib import sealed_tree as T  # noqa: E402
from dbabrain.lib.vault_file import new_identity  # noqa: E402
from dbabrain.sla.models import SlaPolicy  # noqa: E402
from dbabrain.sla.months import get_month_availability, previous_month_cache_path  # noqa: E402

TEMPLATE = Path(__file__).resolve().parents[1] / "docker-compose.runtime.yml"


def _service(text: str) -> dict:
    return next(iter(yaml.safe_load(text)["services"].values()))


def _without_s9(text: str) -> str:
    """The compose file as a worker sealed by 2.88.06 has it: no claims tmpfs, no log cap."""
    lines = text.splitlines()
    at = next(n for n, line in enumerate(lines) if line.strip() == "logging:")
    del lines[at - 1:at + 5]
    lines = [line for line in lines if "runtime/metric_claims:" not in line]
    older = "\n".join(lines) + "\n"
    # The worker's file names its image bare, as deploy-code wrote it.
    return re.sub(r"(?m)^(\s*image:\s*)dbabrain:latest.*$", r"\g<1>dbabrain:2.88.06", older)


def test_the_sla_months_are_sealed_in_place_and_the_claims_are_in_memory():
    assert T.in_place_scope("runtime/sla/months/INSTANCE_AVAILABILITY_30D_2026-11.json")
    assert "runtime/metric_claims" in T.SCRATCH_FOLDERS
    assert T.TMPFS_OPTIONS["runtime/metric_claims"].startswith("mode=0700")
    assert not T.in_place_scope("runtime/metric_claims/A__availability.lock")


def test_a_sealed_compose_file_caps_what_docker_keeps_and_mounts_the_claims_in_memory():
    fresh = T.sealed_compose(TEMPLATE.read_text(encoding="utf-8"))
    service = _service(fresh)
    assert service["logging"] == {"driver": "json-file", "options": {"max-size": "10m", "max-file": "1"}}
    assert any(item.split(":")[0].endswith("/runtime/metric_claims") for item in service["tmpfs"])
    assert T.with_log_cap(fresh) == fresh
    assert T.with_every_tmpfs(fresh) == fresh


def test_a_worker_sealed_before_gets_the_cap_and_the_claims_tmpfs_at_its_next_deploy():
    fresh = T.sealed_compose(TEMPLATE.read_text(encoding="utf-8"))
    older = _without_s9(fresh)
    assert "logging" not in _service(older) and "metric_claims" not in older
    plan = plan_compose(older, "dbabrain:9.9.9")
    service = _service(plan.text)
    assert service["logging"]["options"] == {"max-size": "10m", "max-file": "1"}
    assert any("runtime/metric_claims" in item for item in service["tmpfs"])
    assert any("max-size" in after for _before, after in plan.changes)


def test_a_logging_key_the_operator_set_is_left_alone():
    fresh = T.sealed_compose(TEMPLATE.read_text(encoding="utf-8"))
    own = fresh.replace('max-size: "10m"', 'max-size: "50m"')
    assert T.with_log_cap(own) == own
    with pytest.raises(T.SealedTreeError):
        T.with_log_cap(TEMPLATE.read_text(encoding="utf-8"))


class _Store:
    """Counts only this month; a scan of the archive (the closed month) is recorded as the failure it is here."""

    def __init__(self):
        self.archive_scans = 0

    def minute_counts(self, **kwargs):
        if kwargs.get("include_archive"):
            self.archive_scans += 1
        return {}


def test_the_sla_page_reads_a_sealed_month_without_counting_it_again(tmp_path, monkeypatch):
    identity, recipient = new_identity()
    monkeypatch.setattr(T, "_NODE_IDENTITY", [identity])
    policy = SlaPolicy(policy_id="INSTANCE_AVAILABILITY_30D", name="Instance availability",
                       target_ids=("server/sqlserver/master",), metric_codes=("INSTANCE_STATUS",),
                       aggregation="minutes", policy_model="time_slo", objective_percent=99.9, window_hours=720,
                       good_statuses=("OK",), calendar_month_report=True)
    runtime = tmp_path / "runtime"
    month = previous_month_cache_path(runtime, policy.policy_id, "2026-04")
    month.parent.mkdir(parents=True)
    month.write_text(json.dumps({"policy_id": policy.policy_id, "month": "2026-04", "month_minutes": 43200,
                                 "targets": {"server/sqlserver/master": {"observed": 6, "good": 5}}}),
                     encoding="utf-8")
    assert T.seal_in_place(month, relative="runtime/sla/months/x.json", recipients=[recipient])
    assert T.file_is_sealed(month)
    store = _Store()
    answer = get_month_availability(store, policy, runtime_dir=runtime, window_end="2026-05-15T12:00:00Z")
    assert store.archive_scans == 0
    prev = answer["target_stats"]["server/sqlserver/master"]["prev_month"]
    assert (prev.observed_minutes, prev.good_minutes) == (6, 5)
