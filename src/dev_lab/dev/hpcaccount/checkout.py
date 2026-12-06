"""A DEPLOYED CHECKOUT CONVERGES ON ITS DECLARED REF: the ``checkouts`` step for a repo that already has a ``.git``.

A deployed checkout is the account's RENDERING of the declared ref and holds nothing of its own, so the step makes
it that ref whatever an interrupted deploy left behind. Measured 2026-11-22 on an account at its file quota: the
first deploy's ``git clone`` died mid-checkout ("Clone succeeded, but checkout failed"), leaving a ``.git``, no
index and a partial work tree git saw as UNTRACKED; every later deploy's ``git checkout -B`` then exited 1
("untracked working tree files would be overwritten by checkout") and the repo was "refused, skipped by every later
step" forever.

:func:`converge` fetches the ref and forces it (``checkout -f -B``: an untracked file in the way is the interrupted
clone's, overwritten). A ``.git`` git itself cannot read is removed and cloned again.

A DEPLOY CLONE IS DISPOSABLE (user ruling 2026-12-05: an HPC account holds no commits). What it holds of its own --
a commit no ``origin`` branch has, a local-only ref, a modified tracked file of a checkout that has an index (a
half-clone has none, so its missing files are not "deletions") -- is REPORTED FIRST, every commit and ref by name
(:func:`salvage_report`: the salvage record, recoverable from the clone's reflog by its sha), and then the clone is
reset to ``origin`` all the same: the local-only branches are deleted and the work tree forced to the ref.

AN HPC CLONE IS READ-ONLY (user ruling 2026-12-05): the deploy is its ONLY writer. :func:`read_only` points the
clone's ``core.hooksPath`` at hooks the deploy owns (:data:`READ_ONLY_HOOKS` under the home) whose ``pre-commit``,
``pre-merge-commit`` and ``pre-push`` refuse with :data:`READ_ONLY`; a worktree of the clone inherits them.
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

__all__ = ['READ_ONLY', 'READ_ONLY_HOOKS', 'TICK_HELD', 'clone', 'converge', 'read_only', 'salvage_report', 'unticked']

#: How many modified files a refusal lists.
_SHOWN = 5

#: The exit of a kit checkout whose tick lock stayed held past the wait -- ``flock -E 75``'s, as the kit move's.
TICK_HELD: Final = 75

#: Seconds between two tries of a held tick lock.
_POLL_S: Final = 5.0

#: What a commit or push from an HPC clone is refused with (user ruling 2026-12-05).
READ_ONLY: Final = 'HPC is read-only; change code on a workstation and deploy'
#: The deploy-owned hooks directory under the account's home every HPC clone's ``core.hooksPath`` names.
READ_ONLY_HOOKS: Final = '.lab-deploy/read-only-hooks'
_GUARDED: Final = ('pre-commit', 'pre-merge-commit', 'pre-push')


def read_only(step: Step, home: Path, checkout: Path) -> int:
    """Make *checkout* refuse a commit, a merge commit and a push naming :data:`READ_ONLY`; the hooks written once."""
    hooks = home / READ_ONLY_HOOKS
    script = f'#!/bin/sh\necho "refused: {READ_ONLY}" >&2\nexit 1\n'
    if not step.dry:
        hooks.mkdir(parents=True, exist_ok=True)
        for name in _GUARDED:
            (hooks / name).write_text(script, encoding='utf-8', newline='\n')
            (hooks / name).chmod(0o755)
    return step.change(
        f'{checkout.name}: read-only (core.hooksPath -> {hooks})',
        [*step.tools.git, '-C', str(checkout), 'config', 'core.hooksPath', str(hooks)],
    )


def clone(step: Step, checkout: Path, repo: Repo) -> int:
    """Clone *repo* at its declared ref into *checkout*; a failed clone removes what it wrote (user, 2026-11-22)."""
    argv = [*step.tools.git, 'clone', '-q', '-b', repo.ref, repo.url, str(checkout)]
    if rc := step.change(f'git clone -b {repo.ref} {repo.url} {checkout}', argv):
        remove_tree(checkout)  # nothing half-checked-out is left behind
    return rc


def _local_branches(step: Step, checkout: Path, keep: str) -> list[str]:
    """Every local branch of *checkout* but *keep*: a deploy clone holds its declared ref alone."""
    git = [*step.tools.git, '-C', str(checkout)]
    listed = step.read([*git, 'for-each-ref', '--format=%(refname:short)', 'refs/heads'])
    names = listed.stdout.split() if listed.returncode == 0 else []
    return [name for name in names if name != keep]


def salvage_report(step: Step, checkout: Path, ref: str) -> list[str]:
    """What *checkout* holds of its own, one line each (``[]``: nothing); said BEFORE it is reset (module docstring)."""
    git = [*step.tools.git, '-C', str(checkout)]
    lines: list[str] = []
    own = step.read([*git, 'log', '--format=%H %s', '--branches', '--not', '--remotes=origin'])
    lines += [f'commit on no origin branch: {line}' for line in own.stdout.splitlines() if line.strip()]
    lines += [f'local-only branch: {name}' for name in _local_branches(step, checkout, ref)]
    if step.read([*git, 'ls-files']).stdout.strip():  # no index: an interrupted clone, whose missing files are none
        changed = step.read([*git, 'status', '--porcelain', '--untracked-files=no']).stdout.splitlines()
        shown = ', '.join(line[3:] for line in changed[:_SHOWN]) + (', ...' if len(changed) > _SHOWN else '')
        lines += [f'{len(changed)} modified tracked file(s): {shown}'] if changed else []
    return lines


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
    if own := salvage_report(step, checkout, repo.ref):
        emit(f'  {repo.name}: salvage -- {checkout} held work of its own; a deploy clone is disposable, so it is '
             f'reset to origin/{repo.ref} (each commit stays in the clone reflog by its sha):', err=True)  # fmt: skip
        for line in own:
            emit(f'    {line}', err=True)
    if rc := step.change(
        f'{repo.name}: git checkout -f -B {repo.ref} origin/{repo.ref}',
        [*git, 'checkout', '-q', '-f', '-B', repo.ref, remote],
    ):
        return rc
    for branch in _local_branches(step, checkout, repo.ref):
        step.change(f'{repo.name}: git branch -D {branch} (local only, reported above)', [*git, 'branch', '-D', branch])
    return 0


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
