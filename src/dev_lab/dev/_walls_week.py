"""The goal measured per week (D586): how long a wall stays a gap, and how many hangs said nothing.

Read off the wall ledger (:mod:`dev_lab.dev.walls`, ``docs-src/dev/feedback.md``) -- the one record of walls:

* **wall to fix** -- a gap is a wall that named no door (``remedy_present`` false); it is fixed by the first
  ``walls close`` line of its rule after it was first seen, and measured from that first sighting to that closure,
  in hours, in the ISO week the fix landed. ``found`` counts the gaps first seen in a week, ``fixed`` the closures.
* **silent hang** -- a gap whose recorded cause is a timeout (:data:`_HANG`): a wait that ended without naming its
  cause or its door. A bounded wait that refused by name (``FORGE-VERB-DEADLINE``, ``BACKGROUND-SHELL-IS-BOUNDED``)
  named its door and is no silent hang. A hang that killed the session before any hook ran leaves no line: this
  counts the silent hangs the ledger saw, a floor.
"""

from __future__ import annotations

import json
import re
import statistics
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_lab.dev import walls

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: A recorded cause that says a wait ran out.
_HANG = re.compile(r'(?i)\btimed? ?out\b|\btimeout\b|\bhung\b|\bhang')


@dataclass(frozen=True)
class Week:
    """One ISO week of the goal's measure; ``None`` where no gap was fixed."""

    week: str
    found: int
    fixed: int
    median_wall_to_fix_h: float | None
    silent_hangs: int


def _iso_week(at: datetime) -> str:
    year, week, _ = at.isocalendar()
    return f'{year}-W{week:02d}'


def weekly(lines: Iterable[Mapping[str, object]], *, since: datetime, until: datetime) -> list[Week]:
    """The weeks of ``[since, until)`` holding any gap found, fixed or hung, from wall-ledger *lines*, in order."""
    found: dict[str, int] = {}
    hangs: dict[str, int] = {}
    fixes: dict[str, list[float]] = {}
    seen: dict[str, datetime] = {}
    for line in sorted(lines, key=lambda one: str(one.get('ts', ''))):
        try:
            at = datetime.fromisoformat(str(line.get('ts', '')))
        except ValueError:
            continue
        rule, inside, week = str(line.get('rule', '')), since <= at < until, _iso_week(at)
        if 'closed_by' in line and rule in seen:
            if inside:
                fixes.setdefault(week, []).append((at - seen[rule]).total_seconds() / 3600)
            del seen[rule]
        elif line.get('remedy_present') is False:
            if rule not in seen and inside:
                found[week] = found.get(week, 0) + 1
            if _HANG.search(str(line.get('cause', ''))) and inside:
                hangs[week] = hangs.get(week, 0) + 1
            seen.setdefault(rule, at)
    weeks = sorted({*found, *hangs, *fixes})
    return [
        Week(w, found.get(w, 0), len(fixes.get(w, [])), statistics.median(fixes[w]) if fixes.get(w) else None,
             hangs.get(w, 0))
        for w in weeks
    ]  # fmt: skip


def ledger_lines(root: Path) -> list[dict[str, object]]:
    """Every line of every day's wall ledger of the checkout holding *root*; a torn line is skipped."""
    pattern = walls.ledger(root, ('*', '*', '*'))
    found: list[dict[str, object]] = []
    for path in sorted(Path(pattern.anchor).glob(str(pattern.relative_to(pattern.anchor)))):
        for raw in path.read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                found.append(json.loads(raw))
            except ValueError:
                continue
    return found
