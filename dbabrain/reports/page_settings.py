"""The settings of the pages' blocks as this node's store has them (:mod:`dbabrain.lib.report_settings`), read once a build.

A build calls :func:`load` with its store before it draws anything; the builders ask :func:`block_settings`. Drawn without a
store - a page made from given rows - a block has the values it declares, which are the ones a build writes to the store."""

from __future__ import annotations

from typing import Any

from dbabrain.lib import report_settings

_LOADED: report_settings.Settings | None = None


def load(source: Any) -> report_settings.Settings:
    """Read them from the store ``source``. One that cannot be read stops the build, as every other read of it does: a
    period the operator changed would be drawn as the shipped one."""
    global _LOADED
    from dbabrain.db.report_declaration import ReportPagesStore

    _LOADED = ReportPagesStore(source).settings()
    return _LOADED


def block_settings() -> report_settings.Settings:
    return _LOADED if _LOADED is not None else report_settings.declared()
