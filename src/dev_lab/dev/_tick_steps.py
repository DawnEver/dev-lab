"""A tick's STEPS around its claim pass: outbox flushed, queue sliced, long waits told, a box's supply measured.

:mod:`dev_lab.dev.forgetick` orders one tick; this module holds the steps it calls that keep none of its state:
the status outbox flushed, the ranked queue considered under the pass's time slice, the long waits told, and a
box's whole supply measured.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from lab_commons.compute.model import REQUEST

from dev_lab.dev._tick_demand import box_now
from dev_lab.dev.forgeoutbox import PostFailed, flush
from dev_lab.dev.forgerequesthost import remind, unclaimed_cause
from dev_lab.dev.forgeschedule import SLICE_SPENT
from dev_lab.dev.forgewait import tell

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime
    from pathlib import Path

    from lab_commons.compute.model import Candidate, Ranked, Supply

    from dev_lab.dev.forgehosts import HostCard
    from dev_lab.dev.forgesettled import SettledHistories
    from dev_lab.dev.forgetake import ClaimPass
    from dev_lab.dev.forgework import Client

__all__ = ['consider', 'status_flushed', 'told', 'whole']


def status_flushed(root: Path, client: Callable[[Path], Client]) -> list[str]:
    """The status outbox flushed: one line per entry, a failed post's lines included, never raised out of a tick."""
    try:
        return flush(root, client=client)
    except PostFailed as failed:
        return str(failed).splitlines()


def consider(taken: ClaimPass, ranked: Sequence[Ranked], slice_s: float | None, elapsed: Callable[[], float]) -> None:
    """*taken* considers *ranked* in order; past *slice_s* (``None``: no slice) a part waits, a request is reached."""
    for item in ranked:
        if slice_s is not None and item.candidate.kind != REQUEST and elapsed() >= slice_s:
            taken.queue.append(
                dataclasses.replace(item, blocked=f'{SLICE_SPENT} ({slice_s:g} s): considered next tick')
            )
            continue
        taken.consider(item)


def told(
    built: Client,
    taken: ClaimPass,
    *,
    history: SettledHistories,
    hours: float,
    cards: Sequence[HostCard],
    room: Supply,
    me: str,
    now: datetime,
) -> list[str]:
    """Each request waiting past *hours* told once why no host took it; each part waiting too long told on its wait."""

    def cause(one: Candidate) -> str:
        return unclaimed_cause(taken.need_set(one), cards, here=room.present, me=me, now=now)

    lines = remind(built, taken.queue, hours=hours, host=me, cause=cause)
    return lines + tell(built, taken.queue, taken.claimed, history=history, hours=hours, host=me)


def whole(scope: str, *, cluster: bool) -> Supply:
    """A tick given no supply: this box as its providers measure it now; an account is never guessed.

    Raises:
        ValueError: on a cluster seat -- an account's supply is its measured standing, and an unmeasured one admits
            nothing rather than a default task.

    """
    if cluster:
        msg = f"{scope}: a cluster tick needs the account's measured supply (forgeslurm standing); none was given"
        raise ValueError(msg)
    return dataclasses.replace(box_now(), scope=scope)
