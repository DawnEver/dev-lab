"""A LENT ENVIRONMENT OUTLIVES ITS WORKTREE: a named removal hands it to the main checkout and the borrowers follow.

An overlay reads the environment another worktree built (:mod:`dev_lab.dev.venvshare`), so a lender could not go
while one did, and two worktrees that borrowed from each other could neither of them: deleting a landed tree cost a
whole new sync in the borrower first (2026-12-31, a cleanup the user had ordered). The packages do not care where they
lie: the environment moves by one rename into the main checkout's ``.venvs/``, each overlay's two pointers to it are
rewritten, and it goes when its last borrower does, as any environment there (:func:`dev_lab.dev.venvcurrent.reclaim`).
A main checkout's published environment is the one its pointer names, so a handed one never donates to a new overlay.

A borrower that RUNS keeps the lender: its process holds the old path (:func:`stuck`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import venvshare
from dev_lab.dev.checkout import worktrees
from dev_lab.dev.diskusage import held_file
from dev_lab.dev.liverun import removal_holders
from dev_lab.dev.venvpointer import home, homes

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['hand_over', 'stuck']


def _lent(tree: Path) -> dict[Path, tuple[Path, ...]]:
    """Each environment of *tree* an overlay outside it borrows, with those overlays."""
    mine = homes(tree)
    found: dict[Path, tuple[Path, ...]] = {}
    for env in sorted(one for at in mine for one in at.iterdir() if one.is_dir()):
        if users := tuple(user for user in venvshare.borrowers(env) if user.parent not in mine):
            found[env] = users
    return found


def stuck(tree: Path) -> str:
    """Why *tree*'s lent environments cannot be handed over now; ``''`` when they can, or none is lent."""
    for env, users in _lent(tree).items():
        for one in (env, *users):
            if held_file(one) or removal_holders(one):
                return f'lends {env} to an overlay, and a process runs from {one}: retry once it exits'
    return ''


def hand_over(tree: Path) -> str:
    """Move every lent environment of *tree* to its main checkout, its borrowers after it; why it stopped, or empty.

    Stopped halfway, what moved is served from its new place and the rest from its old: every borrower still runs.
    """
    if why := stuck(tree):
        return why
    if not (lent := _lent(tree)):
        return ''
    main = (worktrees(tree) or ((tree, ''),))[0][0]
    if main.resolve() == tree.resolve():
        return f'lends {next(iter(lent))}, and its main checkout cannot be read'
    for env, users in lent.items():
        target = home(main) / env.name
        if target.exists():
            return f'lends {env}, and {target} stands in its new place: remove one of them'
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            env.rename(target)
        except OSError as held:
            return f'lends {env}, which cannot move to {target} ({held})'
        for overlay in users:
            venvshare.point(overlay, target)
    return ''


# ORIGINAL: 2026-12-31, two landed worktrees that lent to each other could neither be removed
__provenance__ = ('original',)
