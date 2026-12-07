"""SINCE WHEN A REF'S PART HAS WAITED -- its queue age, surviving the pushes that replace its tip.

A candidate is a ref's newest sha (coalesced), so dating it by that sha's commit time restarted the aging term at
every push: a branch pushed more often than a saturated pool reached it never aged past the tips ahead of it and
never got a verdict (measured 2026-12-07, a v1 integration branch pushed every 30-60 min, ~40 tips ahead). A part
now waits since the commit time of the OLDEST first-parent ancestor of the tip still lacking it: the walk goes back
from the tip and stops at the first commit carrying any status of the part (a host reached it: claimed, passed or
failed), at the integration branch (another ref's queue), or after :data:`DEPTH` commits. Carved out of
``forgeschedule`` to keep it inside the module-size band.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

from dev_lab.dev.fetchedrefs import commit_times, first_parents
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX
from dev_lab.dev.forgestatus import CommitStatus

__all__ = ['DEPTH', 'waiting_since']

#: How many predecessors of a tip are read at most: each unsettled one is a status read per pass.
DEPTH: Final = 12


def waiting_since(
    root: Path,
    tip: str,
    parts: Sequence[str],
    history: Callable[[str], Sequence[CommitStatus]],
    *,
    integration: str,
    tip_at: datetime,
) -> dict[str, datetime]:
    """Each of *parts* (the tip lacks them) -> since when its ref has waited for it (module docstring)."""
    since = dict.fromkeys(parts, tip_at)
    if not parts:
        return since
    ancestors = first_parents(root, tip, DEPTH, not_on=integration)  # integration '': its own branch, walked whole
    whens = commit_times(root, ancestors)
    open_ = set(parts)
    for sha in ancestors:
        if not open_ or sha not in whens:
            break
        reached = {one.context.removeprefix(CONTEXT_PREFIX) for one in history(sha)}
        open_ -= reached
        for part in open_:
            since[part] = whens[sha]
    return since


__provenance__ = ('original',)
