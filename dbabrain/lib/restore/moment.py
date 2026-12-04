"""Reading the moment a caller asked to recover to - once, for every engine.

Its own module because the timezone decision here is the kind that is invisible when wrong. An
operator in +07:00 asking for ``14:00`` means 14:00 *their* time; SQL Server reads ``STOPAT`` in
the **server's** local clock and rejects an offset outright, Oracle's ``TO_DATE`` refuses one, and
the backup listings report finish times in the server's clock too. Restoring seven hours off is not
an error anyone sees - the database comes up, and the missing afternoon is discovered by someone
looking for a row that should be there.

So the offset is required to be explicit when it matters, converted once, and the naive result is
what reaches a statement or a comparison. In ``lib`` since 0.23.0: it was the SQL Server engine
path's alone, and the restore primitives - ``restore-log`` for SQL Server, the Oracle duplicate,
the listing's time window - each passed the operator's text through as it came, offset and all
(found by the point-in-time drill, 2026-09-25).
"""

from __future__ import annotations

from dbabrain.lib import errors
from datetime import datetime, timezone

#: Accepted forms, most explicit first. An offset is what makes the answer unambiguous.
_FORMATS = (
    "%Y-%m-%d %H:%M:%S %z",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
)


class MomentError(errors.RequestError):
    """The moment cannot be read."""


def parse_moment(text: str, *, server_utc_offset_hours: float | None = None) -> datetime:
    """Parse ``text`` into a naive datetime in the target server's clock.

    ``server_utc_offset_hours`` says what the server's clock is. Without it, a value carrying an
    offset is converted to UTC and returned naive - correct whenever the server runs on UTC, which
    every container in this estate does. A value with no offset is taken as already being in the
    server's clock, because that is the only thing it can mean.
    """
    raw = str(text or "").strip()
    if not raw:
        raise MomentError("point_in_time is empty.")
    for fmt in _FORMATS:
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            return parsed
        if server_utc_offset_hours is None:
            return parsed.astimezone(timezone.utc).replace(tzinfo=None)
        from datetime import timedelta

        server_zone = timezone(timedelta(hours=server_utc_offset_hours))
        return parsed.astimezone(server_zone).replace(tzinfo=None)
    raise MomentError(
        f"point_in_time {raw!r} is not a moment this understands. Use "
        "'YYYY-MM-DD HH:MM:SS +HH:MM' - the offset is what makes it unambiguous, since STOPAT is "
        "read in the server's own clock."
    )


def server_clock_text(text: str, *, server_utc_offset_hours: float | None = None) -> str:
    """``text`` as ``YYYY-MM-DD HH:MM:SS`` in the server's clock - what STOPAT, TO_DATE and the
    listings' finish times all are. UTC unless the server's offset is stated: every container
    target here runs on UTC."""
    return parse_moment(text, server_utc_offset_hours=server_utc_offset_hours).strftime("%Y-%m-%d %H:%M:%S")


def utc_moment_text(text: str, *, source_offset_minutes: int | None) -> str:
    """``text`` as ``YYYY-MM-DD HH:MM:SS +00:00`` - the moment in UTC, its offset stated (0.40.0, 1.385).

    A moment with an offset is converted. One without is in the SOURCE's clock (the module's rule: the
    only thing it can mean), so it needs that clock's offset - ``source_offset_minutes``, read off the
    source database; without it the moment is refused, never taken as UTC. An Oracle or PostgreSQL point
    in time is carried in this form from then on: the chain chosen by it, PostgreSQL's
    ``recovery_target_time`` honouring the offset, Oracle's ``UNTIL TIME`` turned back into the
    source's clock by :func:`server_clock_text`.
    """
    from datetime import timedelta

    raw = str(text or "").strip()
    if not raw:
        raise MomentError("point_in_time is empty.")
    for fmt in _FORMATS:
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        if parsed.tzinfo is not None:
            utc = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        elif source_offset_minutes is None:
            raise MomentError(
                f"point_in_time {raw!r} states no offset, so it is in the source's clock - and the source's "
                "clock could not be read. State it with its offset: 'YYYY-MM-DD HH:MM:SS +HH:MM'.")
        else:
            utc = parsed - timedelta(minutes=int(source_offset_minutes))
        return utc.strftime("%Y-%m-%d %H:%M:%S") + " +00:00"
    raise MomentError(
        f"point_in_time {raw!r} is not a moment this understands. Use 'YYYY-MM-DD HH:MM:SS +HH:MM'.")


def stored_moment(text: str) -> str:
    """``text`` as the store holds a moment: UTC ``YYYY-MM-DDTHH:MM:SSZ`` (2.0.0, 1.504).

    The store keeps one clock (the operator, 2026-12-03: *all +0, for consistency*). A moment must state
    its offset - ``Z`` or ``+HH:MM`` - to be stored: one without is in some server's clock, and is
    refused rather than taken for UTC."""
    from datetime import timezone

    raw = str(text or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    raise MomentError(f"{raw!r} is not a moment with its offset; the store holds a moment in UTC only.")


def source_moment_to_utc(text: str, offset_minutes: int | None) -> str | None:
    """A moment a SOURCE server stated - a backup header's end, a STOPAT - as the store's UTC text.

    One with an offset is converted as it says; one without is in that server's clock, so it takes the
    server's offset (minutes east of UTC). ``None`` when it states none and the offset is not known:
    never guessed (1.504)."""
    from datetime import timedelta

    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        return stored_moment(raw)
    except MomentError:
        pass
    if offset_minutes is None:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        return (parsed - timedelta(minutes=int(offset_minutes))).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def utc_to_source_clock(text: str, offset_minutes: int) -> str:
    """The store's UTC moment back in a source server's clock, ``YYYY-MM-DD HH:MM:SS`` - the form its
    headers and STOPAT take."""
    from datetime import timedelta

    utc = datetime.strptime(stored_moment(text), "%Y-%m-%dT%H:%M:%SZ")
    return (utc + timedelta(minutes=int(offset_minutes))).strftime("%Y-%m-%d %H:%M:%S")


def offset_between(source_clock: str, utc: str) -> int | None:
    """The offset, in minutes, of the clock ``source_clock`` was read in, given the same moment in UTC:
    their difference to the nearest quarter hour (a header's end and the catalog's record of the same
    backup differ by seconds). ``None`` when either does not read or the difference is no offset."""
    try:
        local = datetime.strptime(str(source_clock or "").strip()[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")
        base = datetime.strptime(stored_moment(utc), "%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, MomentError):
        return None
    minutes = round((local - base).total_seconds() / 900) * 15
    return minutes if abs(minutes) <= 14 * 60 else None
