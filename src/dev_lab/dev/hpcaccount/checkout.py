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

import getpass
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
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


#: What git says when another process holds the credential store's lock (``credential-store``'s 1000 ms wait).
CREDENTIAL_LOCKED: Final = 'unable to get credential storage lock'
#: How old an empty credential lock must be before the tick takes it for a crashed git's leftover.
CREDENTIAL_LOCK_STALE_S: Final = 3600


def credential_home() -> Path:
    """Where ``git credential-store`` keeps ``.git-credentials`` and its lock: the account's home."""
    return Path.home()


def git_alive() -> bool:
    """Whether any git process of this account runs now (``pgrep``; one that cannot be asked counts as alive)."""
    pgrep = shutil.which('pgrep')
    if pgrep is None:
        return True
    try:
        found = _door.run([pgrep, '-u', getpass.getuser(), '-x', 'git'], capture_output=True, check=False)
    except OSError:
        return True
    return found.returncode != 1


def credential_lock(
    said: str, *, home: Path | None = None, alive: Callable[[], bool] | None = None, now: float | None = None
) -> str | None:
    """``None`` unless *said* is git failing on the credential-store lock; then ``''`` once removed, else why not.

    MEASURED 2026-12-06 22:16 on ezztz: a crashed git left a zero-byte ``~/.git-credentials.lock`` and every tick's
    fetch failed for ~24 h, logged and carried on with stale code. Only a lock that is EMPTY, older than
    :data:`CREDENTIAL_LOCK_STALE_S` and held by no live git process is a leftover; any other is refused by its path.
    """
    if CREDENTIAL_LOCKED not in said:
        return None
    lock = (credential_home() if home is None else home) / '.git-credentials.lock'
    alive = alive or git_alive
    door = f'once no git of this account runs, rm {lock}; the next tick fetches'
    try:
        stat = lock.stat()
    except FileNotFoundError:
        return f'git could not take the credential-store lock {lock}, now gone: the next tick fetches'
    age = (time.time() if now is None else now) - stat.st_mtime
    why = (
        f'not empty ({stat.st_size} bytes)' if stat.st_size
        else f'younger than {CREDENTIAL_LOCK_STALE_S // 60} min ({age / 60:.0f} min)' if age < CREDENTIAL_LOCK_STALE_S
        else 'a git process is alive' if alive()
        else ''
    )  # fmt: skip
    if why:
        return f'the credential-store lock {lock} blocks every fetch and is {why}, so it may be held: {door}'
    lock.unlink()
    emit(f'  removed the stale credential-store lock {lock} (empty, {age / 60:.0f} min old, no git alive)', err=True)
    return ''


def _fetch(step: Step, git: list[str], repo: Repo, remote: str) -> int:
    """Fetch *repo*'s ref; a stale credential-store lock is removed and the fetch retried ONCE, a live one refused."""
    what = f'{repo.name}: git fetch origin {repo.ref}'
    argv = [*git, 'fetch', '-q', 'origin', f'+refs/heads/{repo.ref}:{remote}']
    rc = step.change(what, argv)
    if not rc or (why := credential_lock(step.output)) is None:
        return rc
    if why:
        emit(f'  {repo.name}: fetch REFUSED -- {why}', err=True)
        return rc
    return step.change(f'{what} (retried)', argv)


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
    if rc := _fetch(step, git, repo, remote):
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
