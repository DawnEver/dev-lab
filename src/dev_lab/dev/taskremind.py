"""THE END-OF-TURN PUSH REMINDER of ONE-BRANCH-ONE-OWNER (:mod:`dev_lab.dev.taskclaim`), a light ``Stop`` row.

A claim's lease is its tip's push time and another session may take a lapsed branch over, so work left
uncommitted or unpushed on a ``pr/<slug>/<feature>`` branch is invisible to the taker. Its door
(:func:`publish_door`) pushes only the task's ``pr/<slug>/integration``; any other branch is merged into that one,
which is pushed (D103). At the end of each turn the
row ``python -m dev_lab.dev.taskremind stop`` (detached: three git reads) says so -- a reminder, never a block.
Split from the claim so the hook path imports no forge client (``tests/test_dev_hook_budget.py``).

A LAND HOLDS THE PUSH (#2030). A task integration branch whose open PR holds a LAND at the head origin holds refuses
a push (PUSH-WAITS-FOR-ITS-LAND), so demanding one would refuse the session both ways. Its unpushed commits are asked
of the land-wait row's own reader (:func:`dev_lab.dev.landwait.waiting`, loaded only then) and said as waiting for
the LAND, with no push demanded.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final, TextIO, cast

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import taskhead
from dev_lab.dev.taskledger import PREFIX, slug_on

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ['REMINDER', 'main', 'publish_door', 'reminder', 'unpublished']

_GIT: Final = shutil.which('git') or 'git'
#: A Stop row never stalls the turn: a git read slower than this (a slow object store) skips the reminder.
_GIT_TIMEOUT_S: Final = 5
#: What the reminder says after naming the work.
REMINDER: Final = 'push before ending the turn so another session can take it over'


def publish_door(branch: str) -> str:
    """The door that publishes *branch*'s work, through the retry wrapper's push (NETWORK-RETRY-THEN-REPORT).

    A task's integration branch is pushed; any other branch -- a lane, a ``pr/<task>/<feature>`` head -- is merged
    into its task's ``pr/<task>/integration`` (``<task>`` left to name where the branch names none) and that is
    pushed: a feature head is never pushed (D103).
    """
    if taskhead.task_of(branch) is not None:
        return f'python -m dev_lab.dev.netverb -- git push -u origin {branch}'
    return taskhead.fold(branch, taskhead.default_head(slug_on(branch) or '<task>'))


def _git(cwd: Path, *args: str) -> tuple[int, str]:
    done = _door.run(
        [_GIT, '-C', str(cwd), *args],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=_GIT_TIMEOUT_S,
    )  # fmt: skip
    return done.returncode, str(done.stdout).strip()


def _branch(cwd: Path) -> str | None:
    """The branch checked out at *cwd*, read from its ``HEAD`` file (no subprocess); ``None`` when detached or none."""
    for at in (cwd, *cwd.parents):
        dot = at / '.git'
        if dot.is_file():
            pointer = dot.read_text(encoding='utf-8').strip().removeprefix('gitdir:').strip()
            dot = (at / pointer).resolve()
        if dot.is_dir():
            head = (dot / 'HEAD').read_text(encoding='utf-8').strip()
            return head.removeprefix('ref: refs/heads/') if head.startswith('ref: refs/heads/') else None
    return None


def reminder(cwd: Path) -> str | None:
    """Uncommitted or unpushed work on the task branch checked out at *cwd*, said as a reminder; else ``None``.

    A git read past :data:`_GIT_TIMEOUT_S` skips the reminder with one line naming the cause, never stalling the hook.
    """
    try:
        branch = _branch(cwd)
    except OSError:
        return None
    if branch is None or not branch.startswith(PREFIX) or slug_on(branch) is None:  # a lane is never pushed (D103)
        return None
    try:
        return _said(cwd, branch)
    except subprocess.TimeoutExpired as slow:
        verb = ' '.join(map(str, slow.cmd[3:5]))
        return f'[task] reminder skipped: `{verb}` took over {_GIT_TIMEOUT_S} s (slow git).'


def unpublished(git: Callable[..., tuple[int, str]], branch: str) -> list[str]:
    """What *branch* (checked out where *git* runs) holds that no remote has; empty when nothing is to publish.

    A branch with no remote counterpart whose every commit is already on an ``origin`` branch (zero beyond
    integration: an observe-only lane, a merged branch whose remote was deleted) has NOTHING to publish -- pushing
    it would only recreate an empty branch, MERGE-OR-DELETE debt.
    """
    code, ahead = git('rev-list', '--count', f'refs/remotes/origin/{branch}..HEAD')
    if code == 0:
        return [] if ahead == '0' else [f'{ahead} unpushed commit(s)']
    code, fresh = git('rev-list', '--count', 'HEAD', '--not', '--remotes=origin')
    return [f'never been pushed ({fresh} commit(s) on no remote branch)'] if code == 0 and fresh != '0' else []


def _land_wait(cwd: Path, branch: str) -> str | None:
    """What the land-wait row says of *branch*'s commits ahead of origin when a LAND holds them; else ``None``."""
    code, ahead = _git(cwd, 'rev-list', '--count', f'refs/remotes/origin/{branch}..HEAD')
    if code != 0 or ahead in {'', '0'}:
        return None
    from dev_lab.dev.landwait import waiting  # noqa: PLC0415 -- the forge client only for a held task branch

    return waiting(cwd, branch, ahead)


def _said(cwd: Path, branch: str) -> str | None:
    dirty = bool(_git(cwd, 'status', '--porcelain', '--untracked-files=no')[1])
    pending = unpublished(lambda *a: _git(cwd, *a), branch)
    if pending and (wait := _land_wait(cwd, branch)):
        return f'[task] {branch} has uncommitted changes: commit it; {wait}.' if dirty else f'[task] {branch}: {wait}.'
    found = (['uncommitted changes'] if dirty else []) + pending
    if not found:
        return None
    door = ('commit it, then ' if dirty else '') + publish_door(branch)
    return f'[task] {branch} has {" and ".join(found)}: {REMINDER}. Door: {door}'


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """``stop``: the ``Stop`` agent hook on the payload in *stdin* -- a system message, never a block."""
    if (argv or [None])[0] != 'stop':
        emit('usage: python -m dev_lab.dev.taskremind stop', err=True)
        return 2
    try:
        payload: object = json.load(stdin or sys.stdin)
    except ValueError:
        return 0
    where = cast('dict[str, object]', payload).get('cwd') if isinstance(payload, dict) else None
    if said := reminder(Path(where) if isinstance(where, str) and where else Path.cwd()):
        emit(json.dumps({'systemMessage': said}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
