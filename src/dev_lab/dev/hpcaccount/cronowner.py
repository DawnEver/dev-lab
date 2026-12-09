"""ONE LIVE LOGIN NODE OWNS AN ACCOUNT'S CRON: the owner stamp a tick checks in the shared home (user 2026-12-05).

One declaration covers every login node and the home is shared, so a cron line can exist on two nodes (a deploy
from each, a node back from an outage). The tick's lock file has a stamp beside it, ``<lock>.owner``, holding
``<node> <epoch>``: a node that is not the owner refuses to tick while the owner's stamp is fresh, and takes the
cron over once the owner has been silent past *stale_after* (its node died). Each tick of the owner refreshes it.
"""

from __future__ import annotations

from pathlib import Path

__all__ = ['claim', 'stamp_of']


def stamp_of(lock: Path) -> Path:
    """The owner stamp beside the tick's *lock*."""
    return lock.with_name(lock.name + '.owner')


def claim(stamp: Path, node: str, *, now: float, stale_after: float) -> str:
    """Take or keep *stamp* for *node* (``''``), or why another node owns the cron and this tick must not run."""
    try:
        owner, _, when = stamp.read_text(encoding='utf-8').strip().partition(' ')
        age = now - float(when)
    except OSError, ValueError:
        owner, age = '', float('inf')
    if owner and owner != node and age < stale_after:
        return (
            f'the cron of this account is owned by {owner} (stamped {age:.0f} s ago in {stamp}); this node ({node}) '
            f"does not tick until it is silent {stale_after:.0f} s -- remove this node's line: "
            'python -m dev_lab.dev.hpcaccount deploy --remove (run on this node)'
        )
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(f'{node} {now:.0f}\n', encoding='utf-8')
    return ''


__provenance__ = ('original',)
