"""A metric's thresholds are stated in metric_definitions.json, not only as literals in its files.

The operator, 2026-12-11: *follow dbabrain's way - configuration in JSON, no hard code.* Two kinds of
collector kept their numbers where no configuration file showed them:

- an Oracle or PostgreSQL SQL file states its numbers in a ``params`` CTE, and ``sql_settings`` could
  fill only a T-SQL ``DECLARE``; it now also fills ``<number> AS name`` on a line of its own;
- a cmd script's numbers were its fallbacks (``${OS_PATCH_WARN_DAYS:-45}``), stated in JSON only per
  target; a metric now states them as its own ``collector_env``, and a target's word still wins.

The file keeps its default, so it still runs by hand - and the guards below hold the JSON to the
file's number, so a run by hand and a scheduled run grade alike until somebody changes the JSON.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from dbabrain.lib.sql_text import SqlSettingError, apply_sql_settings
from dbabrain.metrics.collector import _collector_env
from dbabrain.metrics.definitions import _parse_collector_env
from dbabrain.metrics.models import MetricDefinition, MetricTarget

ROOT = Path(__file__).resolve().parents[2]
COLLECTORS = ROOT / "dbabrain" / "metrics" / "collectors"
CATALOGUE = ROOT / "dbabrain" / "metrics" / "catalogue" / "metric_definitions.json"


def _metrics() -> list[dict]:
    return json.loads(CATALOGUE.read_text(encoding="utf-8"))["metrics"]


# -- sql_settings: the params shape ---------------------------------------------------------------

PARAMS = """WITH params AS (
    SELECT
        12 AS warn_per_hour,
        30 AS critical_per_hour -- every 2 minutes
    FROM dual
)
SELECT 1 FROM dual"""


def test_a_params_line_takes_the_configured_number():
    text = apply_sql_settings(PARAMS, {"warn_per_hour": 20, "critical_per_hour": 40})
    assert "        20 AS warn_per_hour,\n        40 AS critical_per_hour -- every 2 minutes" in text


def test_a_params_line_may_open_with_select():
    assert apply_sql_settings("    SELECT 24 AS window_hours\n    FROM dual", {"window_hours": 48}) == \
        "    SELECT 48 AS window_hours\n    FROM dual"


def test_a_number_sharing_its_line_with_another_is_not_a_setting():
    with pytest.raises(SqlSettingError, match="found 0"):
        apply_sql_settings("SELECT 300 AS warn_seconds, 3600 AS critical_seconds", {"warn_seconds": 60})


def test_a_name_stated_twice_is_refused_across_both_shapes():
    with pytest.raises(SqlSettingError, match="found 2"):
        apply_sql_settings("DECLARE @days int = 14;\n    14 AS days\n", {"days": 7})


# -- collector_env: a cmd metric's own defaults ---------------------------------------------------

def test_a_metric_states_its_scripts_numbers_as_words_the_environment_carries():
    errors: list[str] = []
    assert _parse_collector_env({"OS_PATCH_WARN_DAYS": 45, "OS_X_RATIO": 0.5}, "M", "cmd", errors) == \
        {"OS_PATCH_WARN_DAYS": "45", "OS_X_RATIO": "0.5"}
    assert errors == []


@pytest.mark.parametrize("raw, words", [
    ({"OS_DB_PASSWORD": "x"}, "secrets"),
    ({"DBABRAIN_TARGET_HOST": "10.0.0.1"}, "DBABRAIN_"),
    ({"os_lower": 1}, "capitals"),
    ({"OS_FLAG": True}, "number or a word"),
    ({"OS_EMPTY": ""}, "number or a word"),
])
def test_what_a_metric_may_not_state(raw, words):
    errors: list[str] = []
    _parse_collector_env(raw, "M", "cmd", errors)
    assert errors and words in errors[0]


def test_a_sql_metric_states_its_numbers_as_sql_settings_not_collector_env():
    errors: list[str] = []
    _parse_collector_env({"OS_X": 1}, "M", "sql", errors)
    assert errors and "sql_settings" in errors[0]


def _target(metrics_config: dict) -> MetricTarget:
    return MetricTarget(target_id="H/OS", server_id="H", ip="192.0.2.10", db_type="", db_name="",
                        credential_name="", platform="linux",
                        cmd_access={"enabled": True, "method": "ssh", "host": "192.0.2.10"},
                        metrics_config=metrics_config)


def _metric() -> MetricDefinition:
    return MetricDefinition(metric_code="OS_PATCH_AGE", db_type="multi", category="os", default_importance=3,
                            active=True, collector_type="cmd",
                            collector_env={"OS_PATCH_WARN_DAYS": "45", "OS_PATCH_CRITICAL_DAYS": "90"})


def test_the_definition_gives_the_default_and_a_target_writes_over_it():
    assert _collector_env(metric=_metric(), target=_target({}))["OS_PATCH_WARN_DAYS"] == "45"
    target_wide = _target({"collector_env": {"OS_PATCH_WARN_DAYS": "60"}})
    assert _collector_env(metric=_metric(), target=target_wide)["OS_PATCH_WARN_DAYS"] == "60"
    per_metric = _target({"collector_env": {"OS_PATCH_WARN_DAYS": "60"},
                          "metric_overrides": {"OS_PATCH_AGE": {"collector_env": {"OS_PATCH_WARN_DAYS": "30"}}}})
    env = _collector_env(metric=_metric(), target=per_metric)
    assert (env["OS_PATCH_WARN_DAYS"], env["OS_PATCH_CRITICAL_DAYS"]) == ("30", "90")


# -- the JSON states the file's own numbers -------------------------------------------------------

def _script_fallbacks(text: str, name: str) -> set[str]:
    found = set(re.findall(r"\$\{" + name + r":-([0-9.]+)\}", text))
    found |= set(re.findall(r"Get-Setting\s+'" + name + r"'\s+([0-9.]+)", text))
    found |= set(re.findall(r"\$env:" + name + r"\)\s*\{[^}]*\}\s*else\s*\{\s*([0-9.]+)\s*\}", text))
    # VBScript, for a host reached over WMI: Setting("NAME", "N") (ORACLE_ALERT_LOG_FILE, 2.1.0).
    found |= set(re.findall(r'Setting\("' + name + r'",\s*"([0-9.]+)"\)', text))
    # Python, a store collector run on the node (2.1.0): store_reads.setting(env, "NAME", N).
    found |= set(re.findall(r'setting\(env,\s*"' + name + r'",\s*([0-9.]+)\)', text))
    return found


def _variant_files(metric: dict) -> list[Path]:
    # A docker metric names its one script at the top (ORACLE_BACKUP_HEALTH), not in variants.
    # A store metric (2.1.0) names its Python file there too.
    top = [COLLECTORS / metric["file"]] if metric.get("file") and metric.get("collector_type") in ("docker", "store") else []
    # A grader (2.1.0, the clocks) is handed the same environment: its numbers are read there.
    graded = [COLLECTORS / metric["grader"]["file"]] if isinstance(metric.get("grader"), dict) else []
    return top + graded + [COLLECTORS / v["file"] for v in metric.get("variants") or []
                           if v.get("file") and v.get("supported", True)]


@pytest.mark.parametrize("metric", [m for m in _metrics() if m.get("collector_env")],
                         ids=lambda m: m["metric_code"])
def test_each_stated_env_number_is_the_scripts_own_fallback(metric):
    texts = {path.name: path.read_text(encoding="utf-8") for path in _variant_files(metric)}
    for name, value in metric["collector_env"].items():
        if isinstance(value, str) and not re.fullmatch(r"-?[0-9.]+", value):
            # A word - a status a change is reported at (2.1.0) - is no number: a file that reads it states
            # no fallback of its own, it is the metric's to say.
            continue
        readers = {file: _script_fallbacks(text, name) for file, text in texts.items() if name in text}
        assert readers, f"{metric['metric_code']}.collector_env.{name}: no variant reads it"
        for file, fallbacks in readers.items():
            if not fallbacks and "is not stated in the metric's collector_env" in texts[file]:
                continue        # No number of its own at all: absent, it is refused by name (2.7.0.39).
            assert fallbacks == {str(value)}, f"{file}: {name} falls back to {fallbacks}, the JSON says {value}"


def _sql_defaults(text: str, name: str) -> list[str]:
    declare = re.findall(r"^[ \t]*DECLARE[ \t]+@" + name + r"[ \t]+[A-Za-z][A-Za-z0-9(), \t]*=[ \t]*(-?[0-9.]+)[ \t]*;",
                         text, re.IGNORECASE | re.MULTILINE)
    param = re.findall(r"^[ \t]*(?:SELECT[ \t]+)?(-?[0-9.]+)[ \t]+AS[ \t]+" + name + r"[ \t]*,?[ \t]*(?:--.*)?$",
                       text, re.IGNORECASE | re.MULTILINE)
    return declare + param


def _stated_sql_settings():
    for metric in _metrics():
        for variant in metric.get("variants") or []:
            settings = {**(metric.get("sql_settings") or {}), **(variant.get("sql_settings") or {})}
            if settings and variant.get("file") and variant.get("supported", True):
                yield pytest.param(metric["metric_code"], variant["file"], settings,
                                   id=f"{metric['metric_code']}:{variant['file']}")


@pytest.mark.parametrize("code, file, settings", list(_stated_sql_settings()))
def test_each_stated_sql_number_is_the_files_own_default(code, file, settings):
    text = (COLLECTORS / file).read_text(encoding="utf-8")
    for name, value in settings.items():
        assert _sql_defaults(text, name) == [str(value)], f"{code} {file}: {name}"


def test_the_metrics_built_from_2026_12_10_state_their_numbers():
    by_code = {m["metric_code"]: m for m in _metrics()}
    for code in ("OS_TCP_PORT_STATUS", "OS_PATCH_AGE", "OS_TCP_HEALTH", "OS_DISK_LATENCY",
                 "OS_MEMORY_PRESSURE", "OS_CPU_SATURATION"):
        assert by_code[code].get("collector_env"), code
    for code in ("SQL_MEMORY_CONFIG", "REDO_LOG_SWITCHES", "TRANSACTION_PREPARED_IN_DOUBT", "UNDO_HEALTH"):
        assert any(v.get("sql_settings") for v in by_code[code]["variants"]), code
    oracle_login = next(v for v in by_code["SECURITY_LOGIN_HEALTH"]["variants"] if v.get("db_type") == "oracle"
                        and v.get("file"))
    assert oracle_login["sql_settings"] == {"expiring_days": 14}
