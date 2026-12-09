"""ONE RUN PER REF AND PART IN FLIGHT (D6, user ruling 2026-10-17) -- a coalesced tip waits behind its ref's run.

A ref of a ``coalesce`` class (:attr:`lab_commons.compute.model.Schedule.coalesce`) has at most one run of
a part in flight across the fleet: its current tip waits behind that run and is tested next as one batch --
per-test carry makes it cheap. At its holder's next tick that run's NOT-YET-STARTED tasks are withdrawn for the
tip and its STARTED ones drain (``draining``) to their learned deadline, past which one is cancelled and left to
the tip -- so the tip carries what finished (NEWEST-HEAD-ONLY, user rulings 2026-10-22 and 2026-10-24 "B",
:mod:`dev_lab.dev.forgerun`); one already ``publishing`` its gathered
record finishes. A ref of any other class is tested at every pushed sha. The run in
flight is read from the claims already on the forge (:mod:`dev_lab.dev.forgeclaim`), on the tip's
first-parent history: the same on every host, unlike a host's reflog -- for a child of integration (a PR, a
feature) only ITS OWN commits, never the integration commits it branched from, whose run is another ref's.
Both the claim pass (:mod:`dev_lab.dev.forgetake`) and the queue (:mod:`dev_lab.dev.forgequeue`) ask
:func:`behind`.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.compute.model import INTEGRATION, Candidate, Schedule

from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S
from dev_lab.dev.forgeclaim import CLAIMED, DONE, Claim, assess
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.platformparts import part_context

__all__ = ['DRAINING', 'EARLIER_TIPS', 'PUBLISHING', 'WAITING_BEHIND', 'behind', 'earlier_tips', 'tips_held']

#: The prefix of :attr:`Ranked.blocked` for a coalesced tip waiting on its ref's run in flight.
WAITING_BEHIND: Final = 'waiting behind'
#: How many first-parent commits before a tip :func:`behind` reads before it stops looking.
EARLIER_TIPS: Final = 16
#: The claim progress of a run posting its gathered record (:mod:`dev_lab.dev.forgerun`): never superseded.
PUBLISHING: Final = 'publishing'
#: What becomes of a held run of an integration tip (D111, :mod:`dev_lab.dev.forgerun`), and of any other's.
_STARTED_FINISHES: Final = 'a started one finishes, else it yields'
_PENDING_WITHDRAWN: Final = 'its pending tasks withdrawn at its next tick'
#: The claim progress of a superseded run whose started tasks finish (:mod:`dev_lab.dev.forgerun`).
DRAINING: Final = 'draining'


def behind(
    root: Path, wanted: Candidate, schedule: Schedule, history: Callable[[str], Sequence[CommitStatus]], now: datetime
) -> str:
    """Why *wanted* waits on its own ref's run in flight elsewhere; ``''`` when it does not (D6, ruling 2026-10-17).

    A COALESCED class (:attr:`Schedule.coalesce`) holds at most one run per (ref, part) across the fleet: the
    claims already live on the forge, on the tip's first-parent HISTORY -- the same on every host, unlike a
    host's reflog -- newest first, until one whose part is settled. A live claim there blocks the current
    tip until its holder withdraws its pending tasks and its started ones drain; one ``publishing`` finishes.
    An earlier tip nobody claimed is never a candidate at all (:func:`candidates` names only the tip).
    """
    if wanted.kind not in schedule.coalesce:
        return ''
    context, nobody = part_context(wanted.platform), Claim('', '', now)
    since = '' if wanted.kind == INTEGRATION else f'refs/remotes/origin/{load_policy(root).integration}'
    for sha in earlier_tips(root, wanted.sha, since=since):
        state, holder = assess(history(sha), context, me=nobody, now=now)
        if state == CLAIMED and holder is not None:
            where = holder.hpc or holder.machine or holder.login
            if holder.progress.startswith(DRAINING):
                return f'{WAITING_BEHIND} {sha[:12]} ({holder.progress} on {where})'
            if holder.progress.startswith(PUBLISHING):
                return f'{WAITING_BEHIND} {sha[:12]} ({PUBLISHING} on {where})'
            fate = _STARTED_FINISHES if wanted.kind == INTEGRATION else _PENDING_WITHDRAWN
            return f'{WAITING_BEHIND} {sha[:12]} (held on {where}: {fate})'
        if state == DONE:
            return ''
    return ''


def earlier_tips(root: Path, tip: str, *, since: str = '') -> list[str]:
    """*tip*'s first-parent history before it, newest first: the same on every host (module docstring).

    *since* names a ref whose commits are left out (a child's own commits only); one git cannot read leaves none out.
    Inside :func:`tips_held` each ``(tip, since)`` is read once.
    """
    key = (str(root), tip, since)
    held = _HELD_TIPS[-1] if _HELD_TIPS else None
    if held is not None and key in held:
        return list(held[key])
    exclude = [f'^{since}'] if since and _resolves(root, since) else []
    args = [_GIT, '-C', str(root), 'rev-list', '--first-parent', '-n', str(EARLIER_TIPS), f'{tip}~1', *exclude, '--']
    done = _door.run(args, capture_output=True, text=True, encoding='utf-8', timeout=_GIT_TIMEOUT_S, check=False)
    listed = done.stdout if done.returncode == 0 else ''  # a root commit has no history before it
    found = [sha for sha in listed.splitlines() if sha]
    if held is not None:
        held[key] = tuple(found)
    return found


_HELD_TIPS: list[dict[tuple[str, str, str], tuple[str, ...]]] = []  # the read in progress, innermost last


@contextmanager
def tips_held() -> Generator[None]:
    """Within it, :func:`earlier_tips` answers each ``(tip, since)`` once -- one READ, never a process.

    A queue read asks it of every row, and a sha has one row per part (both :func:`behind` and the docs-only carry
    ask), so the same ``rev-list`` ran ~10x per sha on a consumer (2026-12-03). *since* names a moving ref, so the
    answers are dropped when the read ends: a long-lived serve never reads a stale exclusion.
    """
    _HELD_TIPS.append(_HELD_TIPS[-1] if _HELD_TIPS else {})
    try:
        yield
    finally:
        _HELD_TIPS.pop()


_RESOLVED: set[tuple[str, str]] = set()


def _resolves(root: Path, ref: str) -> bool:
    """Whether *ref* resolves in *root*; a ref that resolved is held for the process (16 asks per queue read).

    Only a YES is held: a ref that appears later is still found. The ref asked is the integration branch, which a
    fetched clone never loses; were it deleted, ``rev-list`` with its exclusion lists nothing, never a wrong tip.
    """
    if (str(root), ref) in _RESOLVED:
        return True
    done = _door.run([_GIT, '-C', str(root), 'rev-parse', '--verify', '-q', ref], capture_output=True, text=True,
                     encoding='utf-8', timeout=_GIT_TIMEOUT_S, check=False)  # fmt: skip
    if done.returncode == 0:
        _RESOLVED.add((str(root), ref))
    return done.returncode == 0


__provenance__ = ('original',)
