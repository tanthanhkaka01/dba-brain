import pytest

from dbabrain.lib import target_flags
from dbabrain.lib.target_flags import is_metrics_enabled, is_reports_enabled, is_target_enabled


def test_target_flags_default_from_enabled_only():
    target = {"enabled": True}

    assert is_target_enabled(target) is True
    assert is_metrics_enabled(target) is True
    assert is_reports_enabled(target) is True


def test_metrics_enabled_false_cascades_to_reports_when_missing():
    target = {"enabled": True, "metrics": {"enabled": False}}

    assert is_metrics_enabled(target) is False
    assert is_reports_enabled(target) is False


def test_reports_can_be_disabled_independently():
    report_disabled = {"enabled": True, "metrics": {"enabled": True}, "reports": {"enabled": False}}

    assert is_metrics_enabled(report_disabled) is True
    assert is_reports_enabled(report_disabled) is False


def test_reports_enabled_can_override_metrics_disabled():
    target = {"enabled": True, "metrics": {"enabled": False}, "reports": {"enabled": True}}

    assert is_metrics_enabled(target) is False
    assert is_reports_enabled(target) is True


def test_the_cascade_ends_at_reports_since_alerts_was_retired():
    """2026-12-21 (ORD 552): `report_policy.disabled_metric_codes` (["*"] for every metric) is the one switch for a
    machine's alerts; the `alerts` flag that followed `reports` is gone, and nothing reads it."""
    assert not hasattr(target_flags, "is_alerts_enabled")
    with pytest.raises(ImportError):
        from dbabrain.lib.target_flags import is_alerts_enabled  # noqa: F401
