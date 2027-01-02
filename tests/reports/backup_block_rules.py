"""What must be true of each block of the *Backups* and the *Restores* page: the rule book of these two (``server_block_rules``
has the server page's). They are drawn whole by their builder, so a rule reads the page itself: what a head says is held to the
rows under it, a share to its whole, a calendar to the days of a year.

``faults(page, code, text)`` answers a sentence for each thing that is not so. ``text`` is the page as it is served.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import re
from collections import Counter
from collections.abc import Callable, Iterator

Faults = Iterator[str]
RULES: dict[tuple[str, str], Callable[[str], Faults]] = {}


def rule(*places: tuple[str, str]):
    def keep(function):
        RULES.update(dict.fromkeys(places, function))
        return function
    return keep


def faults(page: str, code: str, text: str) -> list[str]:
    return list(RULES[(page, code)](text))


def words(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def block(text: str, code: str) -> str:
    """The markup of one first-level block, up to the next one."""
    start = text.index(f'<div data-block="{code}">')
    after = [at for at in (text.find('<div data-block="', start + 10), text.find("<script>", start), text.find('<footer class="dbo-foot"', start)) if at > 0]
    return text[start:min(after)]


def _number(text: str) -> float:
    return float(text.replace(",", ""))


def _twice(what: str, names: list) -> Faults:
    more = [name for name, times in Counter(names).items() if times > 1]
    if more:
        yield f"{what}: listed twice: {more[:5]}"


def _grouped(part: str, what: str) -> Iterator[tuple[str, str, int | None, int]]:
    """``(name, its row, how many the button says, how many rows of it there are)`` of each instance of a folded table."""
    of = Counter(re.findall(r"<tr class='br-db' data-of='([^']+)'", part))
    for row in re.findall(r"<tr class='br-inst'>.*?</tr>", part, re.S):
        button = re.search(rf'data-group="([^"]+)"[^>]*>(\d+) {what}s?<', row)
        yield words(re.search(r"<b>(.*?)</b>", row)[1]), row, button and int(button[2]), of[button[1]] if button else 0


@rule(("backup", "title"), ("restore", "title"))
def _title(text: str) -> Faults:
    part = words(block(text, "title"))
    if not re.search(r"snapshot \d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d\d", part):
        yield f"no moment, or none with its clock: {part[-60:]}"


@rule(("backup", "repositories"), ("restore", "repositories"))
def _repositories(text: str) -> Faults:
    part = block(text, "repositories")
    for line in re.findall(r"<p class='br-repo'>.*?</p>", part, re.S):
        said = words(line)
        name = words(re.search(r"<b>(.*?)</b>", line)[1])
        size = re.search(r"([\d,.]+) GB used of ([\d,.]+) GB \( ?([\d.]+)% ?\), ([\d,.]+) GB free", said)
        if not size:
            continue     # never read: the line says so
        used, total, share, free = map(_number, size.groups())
        if abs(used + free - total) > 1:
            yield f"{name}: {used} used and {free} free of {total}"
        if abs(100 * used / total - share) > .06:
            yield f"{name}: {share} % of {total} is not {used}"
        servers = re.search(r"(\d+) server\(s\), (\d+) entr(?:y|ies): (.*)$", said)
        if servers and int(servers[1]) != len(servers[3].split(", ")):
            yield f"{name}: {servers[1]} server(s), and it names {len(servers[3].split(', '))}"


@rule(("backup", "backups"))
def _backups(text: str) -> Faults:
    part = block(text, "backups")
    instances = list(_grouped(part, "database"))
    yield from _twice("instances", [name for name, *_ in instances])
    for name, row, said, counted in instances:
        if said is not None and said != counted:
            yield f"{name}: {said} databases, and {counted} are listed"
        shown = words(row)
        within = re.search(r"(\d+) of (\d+) databases? within policy", shown)
        if within and int(within[1]) > int(within[2]):
            yield f"{name}: {within[0]}"
        if within and within[1] == within[2] and "st-CRITICAL" in row:
            yield f"{name}: every database is within policy, and it is red"
        if within and within[1] != within[2] and "st-OK" in row:
            yield f"{name}: {within[0]}, and it is green"
        for done, total in re.findall(r"<td[^>]*>(\d+) of (\d+)", row):
            if int(done) > int(total):
                yield f"{name}: {done} of {total} copied"
    known = {name for name, *_ in instances}
    unknown = re.search(r"Not known for (\d+) server\(s\).*?: (.*?)</", part)
    if unknown:
        names = [one.strip().rstrip(".") for one in words(unknown[2]).split(",")]
        if int(unknown[1]) != len(names) or set(names) & known:
            yield f"not known for {unknown[1]}, and it names {len(names)}, {sorted(set(names) & known)} of them listed above"


@rule(("backup", "files"))
def _files(text: str) -> Faults:
    at = text.index("const FILES = ") + len("const FILES = ")
    data, _end = json.JSONDecoder().raw_decode(text[at:])
    rows = data["files"]
    if data["shown"] != len(rows):
        yield f"shows {data['shown']}, and there are {len(rows)}"
    if sorted(data["types"]) != sorted({one["type"] for one in rows}):
        yield f"offers the types {sorted(data['types'])}, and the files are {sorted({one['type'] for one in rows})}"
    if {"LOG", "WAL", "ARCHIVELOG"} & {one["type"] for one in rows}:
        yield "a log among the files that are read with the page"
    yield from _twice("log lists", [one["file"] for one in data["logs"]])
    for one in data["logs"]:
        if not one["count"]:
            yield f"{one['server']}: a list of no log"
    for one in rows:
        if one["repo"] and one["repo"].get("state") == "verified" and not one["repo"].get("verifiedAt"):
            yield f"{one['name']}: verified on the repository, and nobody knows when"


def _days(row: str) -> list[tuple[dt.date, int, str]]:
    found = re.findall(r"<[a-z]+ class=[\"']k-cal__day[\"'] data-k-level=[\"'](\d)[\"'][^>]*aria-label=[\"']([^\"']*)", row)
    out = []
    for level, said in found:
        day = re.search(r"\b(\d\d) ([A-Z][a-z]{2}) (\d{4})\b", said)
        if day:
            out.append((dt.datetime.strptime(" ".join(day.groups()), "%d %b %Y").date(), int(level), html.unescape(said)))
    return out


@rule(("restore", "restore_points"))
def _restore_points(text: str) -> Faults:
    part = block(text, "restore_points")
    cards = part.split("<div class='card rp-card'>")[1:]
    names = [words(re.search(r"<h3 class='card-title'>(.*?)</h3>", card)[1]) for card in cards]
    yield from _twice("instances", names)
    ends = set()
    for name, card in zip(names, cards):
        rows = card.split("<div class='rp-row'>")[1:]
        said = re.search(r"(\d+) / (\d+|\?) databases", words(card.split("rp-body")[0]))
        # Those dbabrain backs up, of those a backup is asked of: one it holds files of may be its server's own by now.
        if said and int(said[1]) > len(rows):
            yield f"{name}: {said[0]}, and {len(rows)} calendars are drawn"
        if said and said[2] != "?" and int(said[1]) > int(said[2]):
            yield f"{name}: {said[0]}"
        for row in rows:
            days = _days(row)
            what = f"{name} {words(row.split('</div>')[0])}"
            if not days:
                yield f"{what}: no day is drawn"
                continue
            if [day for day, *_ in days] != [days[0][0] + dt.timedelta(days=n) for n in range(len(days))]:
                yield f"{what}: a day is missing, or stands twice"
            if len(days) < 30:
                yield f"{what}: {len(days)} days"
            ends.add(days[-1][0])
            for day, level, tells in days:
                if (level == 0) != tells.startswith("No "):
                    yield f"{what}, {day}: level {level} and {tells[:60]!r}"
    if len(ends) > 1:
        yield f"the calendars end on {sorted(map(str, ends))}"


@rule(("restore", "drills"))
def _drills(text: str) -> Faults:
    part = block(text, "drills").split("<details class='br-gone'>")[0]
    instances = list(_grouped(part, "drill"))
    yield from _twice("instances", [name for name, *_ in instances])
    for name, row, said, counted in instances:
        if said is not None and said != counted:
            yield f"{name}: {said} drills, and {counted} are listed"
        shares = [tuple(map(int, one)) for one in re.findall(r"<td>(\d+) / (\d+)</td>", row)]
        for done, ran in shares:
            if done > ran:
                yield f"{name}: {done} good of {ran}"
        if len(shares) == 2 and (shares[0][0] > shares[1][0] or shares[0][1] > shares[1][1]):
            yield f"{name}: more in 7 days than in 30: {shares}"
        if "st-proven" in row and "last restored" not in words(row):
            yield f"{name}: proven, and not said by what"


@rule(("restore", "restores"))
def _restores(text: str) -> Faults:
    runs = block(text, "restores").split("<div class='rs-run'>run ")[1:]
    yield from _twice("runs", [re.match(r"\d+", run)[0] for run in runs])
    started = []
    for run in runs:
        number = re.match(r"\d+", run)[0]
        moments = re.findall(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", run.split("<td class='st-")[0])
        ended = re.search(r"<td class='st-(\w+)'>.*?(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d|</td>)", run, re.S)
        if moments:
            started.append(moments[0])
            if ended and ended[2][0].isdigit() and ended[2] < moments[0]:
                yield f"run {number}: ended {ended[2]}, before it started {moments[0]}"
        if "&rarr;" not in run.split("<td class='st-")[0]:
            yield f"run {number}: not said from where, or onto what"
    if started != sorted(started, reverse=True):
        yield "not the newest first"
