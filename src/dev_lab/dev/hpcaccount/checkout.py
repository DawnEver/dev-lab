"""A DEPLOYED CHECKOUT CONVERGES ON ITS DECLARED REF: the ``checkouts`` step for a repo that already has a ``.git``.

A deployed checkout is the account's RENDERING of the declared ref and holds nothing of its own, so the step makes
it that ref whatever an interrupted deploy left behind. Measured 2026-11-22 on an account at its file quota: the
first deploy's ``git clone`` died mid-checkout ("Clone succeeded, but checkout failed"), leaving a ``.git``, no
index and a partial work tree git saw as UNTRACKED; every later deploy's ``git checkout -B`` then exited 1
("untracked working tree files would be overwritten by checkout") and the repo was "refused, skipped by every later
step" forever.

:func:`converge` fetches the ref and forces it (``checkout -f -B``: an untracked file in the way is the interrupted
clone's, overwritten). A ``.git`` git itself cannot read is removed and cloned again. WHAT IS THE ACCOUNT'S OWN IS
STILL REFUSED BY NAME, never forced away: a commit no ``origin`` branch has, and a modified tracked file of a
checkout that has an index (a half-clone has none, so its missing files are not "deletions").
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev import tickholder
from dev_lab.dev.diskusage import remove_tree
from dev_lab.dev.servelock import held

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_lab.dev.hpcaccount.spec import Repo
    from dev_lab.dev.hpcaccount.steps import Step

__all__ = ['TICK_HELD', 'clone', 'converge', 'unticked']

#: How many modified files a refusal lists.
_SHOWN = 5

#: The exit of a kit checkout whose tick lock stayed held past the wait -- ``flock -E 75``'s, as the kit move's.
TICK_HELD: Final = 75

#: Seconds between two tries of a held tick lock.
_POLL_S: Final = 5.0


def clone(step: Step, checkout: Path, repo: Repo) -> int:
    """Clone *repo* at its declared ref into *checkout*; a failed clone removes what it wrote (user, 2026-11-22)."""
    argv = [*step.tools.git, 'clone', '-q', '-b', repo.ref, repo.url, str(checkout)]
    if rc := step.change(f'git clone -b {repo.ref} {repo.url} {checkout}', argv):
        remove_tree(checkout)  # nothing half-checked-out is left behind
    return rc


def _own(step: Step, checkout: Path) -> str:
    """What *checkout* holds that is the account's own, as a refusal (``''``: nothing; it is forced to the ref)."""
    git = [*step.tools.git, '-C', str(checkout)]
    ahead = step.read([*git, 'rev-list', '--count', 'HEAD', '--not', '--remotes=origin'])
    if ahead.returncode == 0 and int(ahead.stdout.strip() or 0):
        return (
            f'{ahead.stdout.strip()} commit(s) no origin branch has (git log HEAD --not --remotes=origin): push them '
            'through a pull request, or drop them'
        )
    if ahead.returncode or not step.read([*git, 'ls-files']).stdout.strip():
        return ''  # no commit checked out, or no index: an interrupted clone, which holds nothing of its own
    changed = step.read([*git, 'status', '--porcelain', '--untracked-files=no']).stdout.splitlines()
    if changed:
        shown = ', '.join(line[3:] for line in changed[:_SHOWN]) + (', ...' if len(changed) > _SHOWN else '')
        return f'{len(changed)} modified tracked file(s) ({shown}): commit them through a pull request, or restore them'
    return ''


def converge(step: Step, checkout: Path, repo: Repo) -> int:
    """Make the existing *checkout* its declared ref; 2, named, when it holds something of its own."""
    git = [*step.tools.git, '-C', str(checkout)]
    if step.read([*git, 'rev-parse', '--git-dir']).returncode:
        emit(f'  {repo.name}: git cannot read {checkout}/.git (a clone that died mid-way): removed and cloned again')
        if step.dry:
            return 0
        remove_tree(checkout)
        return clone(step, checkout, repo)
    remote = f'refs/remotes/origin/{repo.ref}'
    if rc := step.change(
        f'{repo.name}: git fetch origin {repo.ref}', [*git, 'fetch', '-q', 'origin', f'+refs/heads/{repo.ref}:{remote}']
    ):
        return rc
    if own := _own(step, checkout):
        emit(
            f'  {repo.name}: refused -- {checkout} holds {own}. A deployed checkout is the rendering of {repo.ref} '
            'and takes nothing of its own; then redeploy',
            err=True,
        )
        return 2
    return step.change(
        f'{repo.name}: git checkout -f -B {repo.ref} origin/{repo.ref}',
        [*git, 'checkout', '-q', '-f', '-B', repo.ref, remote],
    )


def unticked(
    lock: Path,
    wait_s: float,
    act: Callable[[], int],
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """``act()`` holding the account's tick *lock*, waited for up to *wait_s*; :data:`TICK_HELD`, said, if still held.

    The deploy's own checkout of the kit is a second writer of what the cron tick rewrites, so it takes the tick's
    lock, as the workstation's kit move does (:func:`dev_lab.dev.hpcaccount._fleet_kit.move_kit`). A live tick holds
    it up to its wall (:func:`~dev_lab.dev.hpcaccount.spec.tick_wait`); the wait starts with one line naming that
    tick. Never called from a tick, which already holds the lock.
    """
    deadline, said = clock() + wait_s, False
    while True:
        with held(lock) as mine:
            if mine:
                return act()
        if not said:
            holder = tickholder.read(tickholder.record_of(lock))
            who = f'pid {holder.pid}, since {holder.since}' if holder else 'no holder record'
            emit(f'  waiting for the live tick ({who}) to end, up to {round(wait_s / 60)} min')
            said = True
        if clock() >= deadline:
            emit(
                f'  refused -- {lock} held past {round(wait_s / 60)} min by a live tick; the kit stays behind', err=True
            )
            return TICK_HELD
        sleep(_POLL_S)
