"""EVERY COMMIT IS PUSHED: a commit on ``pr/<task>/...`` is on origin without anybody pushing it.

User ruling 2026-12-31: "not pushing is a defect" -- 34 local branches of one repository held commits no remote had, the
oldest five weeks old, ten of them the cure of tests still red. A reminder had listed them at every stop.

``commit`` (the ``post-commit`` row, and the stop for the session's own branch) starts ONE background push per branch
(:func:`dev_lab.dev.backgroundrun.detach_argv`); it never delays the commit. ``run`` is that push: it holds the branch's
lock, pushes the branch as itself through :mod:`dev_lab.dev.netverb` with every hook, and starts over while the branch
moved meanwhile, so the newest tip wins and a commit made during a push needs no push of its own. A SIDE branch
(:func:`dev_lab.dev.taskhead.side_task`) or a local lane ``lane/<task>/<name>`` goes at once, TO NO BRANCH: origin keeps
it as ``refs/lanes/<task>/<name>`` (:func:`place`), for a task has one branch there (user ruling 2027-01-02: pushed
under its own name, every lane came back as a branch after each cleaning). An INTEGRATION branch waits until its head
has stood still for :data:`SETTLED_S`: its push starts a round, and one round per settled head is what a cluster can
carry.

THE WAIT HOLDS NOTHING (:data:`_WAITER`): the first version waited in the worktree, on its interpreter, and so refused
the lane's own next merge for ten minutes (``TREE-HAS-A-LIVE-RUN``). It is a few lines of the standard library, run by
the interpreter the environment was made from, in the repository's git directory; only the push itself uses the tree.

NOT PUSHED: a merge or rebase in progress and a detached tree (their next commit asks again), a branch outside
``pr/<task>/``, a repository without ``origin``. WHAT A PUSH WAS REFUSED FOR is kept beside the lock and said at every
stop with its door (:func:`refused`) until the branch is on origin.

:func:`unpublished` is the census: one walk over the local refs, for every branch, with or without a worktree.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import backgroundrun, taskhead
from dev_lab.dev._task_io import GIT
from dev_lab.dev.checkout import git_answer
from dev_lab.dev.taskledger import LANE_PREFIX, slug_on

__all__ = ['LANES', 'SETTLED_S', 'Unpublished', 'main', 'place', 'pushable', 'refused', 'run', 'start', 'unpublished']

#: How long an integration branch's head stands still before it is pushed: its push starts a round.
SETTLED_S: Final = 600.0
#: How often a waiting push looks at the head again.
_LOOK_S: Final = 20.0
#: The wait of an integration branch, told by ONE option, ``--order <json>``: git, the repository, the ref, the settled
#: and look seconds, its own beat file, the worktree and the push to run in it. It stands outside every checkout and no
#: operand of it is a path, so it is no run of the tree (TREE-HAS-A-LIVE-RUN): with its directory under ``.git`` and the
#: worktree among its words it refused every merge and pick for ten minutes after a commit (2027-01-01). ONE per
#: branch: a second one leaves while the beat of the first is fresh.
_WAITER: Final = """
import json, os, subprocess, sys, time
told = json.loads(sys.argv[2])
settled, look, beat = told["settled"], told["look"], told["beat"]
if os.path.exists(beat) and time.time() - os.path.getmtime(beat) < 3 * look:
    sys.exit()
def tip():
    argv = [told["git"], "--git-dir", told["repository"], "rev-parse", told["ref"]]
    return subprocess.run(argv, capture_output=True, text=True).stdout.strip()
last, since = tip(), time.monotonic()
while time.monotonic() - since < settled:
    open(beat, "w").close()
    time.sleep(look)
    if (now := tip()) != last:
        last, since = now, time.monotonic()
os.remove(beat)
subprocess.run(told["push"], cwd=told["root"])
"""
#: The bound of one push, its hooks and retries included.
_PUSH_S: Final = 1800.0
#: The records of this mechanism, under the repository's common git directory.
_HOME: Final = 'dev-lab-pushnow'
#: What says a merge, rebase or pick is under way in a worktree.
_UNFINISHED: Final = ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply')
#: Where origin keeps the side branches: refs in no branch list.
LANES: Final = 'refs/lanes/'
_REFS: Final = '%(refname:short) %(objectname) %(committerdate:unix)'
_KEPT: Final = 700


@dataclass(frozen=True)
class Unpublished:
    """A local branch whose tip no remote holds, and when it was committed."""

    branch: str
    sha: str
    committed: float


def _git(root: Path, *args: str) -> str:
    """What git answered, stripped; ``''`` when it could not."""
    return (git_answer(root, '--no-optional-locks', *args)[0] or '').strip()


def unpublished(root: Path) -> list[Unpublished]:
    """Every local branch of *root*'s repository whose tip is on no remote, the oldest first: two git calls for all."""
    lacking = set(_git(root, 'rev-list', '--branches', '--not', '--remotes').split())
    rows = (line.split() for line in _git(root, 'for-each-ref', f'--format={_REFS}', 'refs/heads').splitlines())
    found = [Unpublished(name, sha, float(when)) for name, sha, when in rows if sha in lacking]
    return sorted(found, key=lambda one: one.committed)


def pushable(root: Path) -> str:
    """The branch of *root*'s worktree the machine pushes, or ``''``: the module says which are not."""
    branch = _git(root, 'symbolic-ref', '--quiet', '--short', 'HEAD')
    if not _is_lane(branch) and taskhead.task_of(branch) is None:
        return ''
    own = Path(_git(root, 'rev-parse', '--path-format=absolute', '--git-dir'))
    if any((own / name).exists() for name in _UNFINISHED) or not _git(root, 'remote', 'get-url', 'origin'):
        return ''
    return branch


def _is_lane(branch: str) -> bool:
    """Whether *branch* is a task's unfinished work: its side branch, or its local lane ``lane/<task>/<name>``."""
    return taskhead.side_task(branch) is not None or (branch.startswith(LANE_PREFIX) and slug_on(branch) is not None)


def place(branch: str) -> tuple[str, str]:
    """Where origin keeps *branch* and the local ref that says so: a side branch is a lane there, never a branch."""
    if not _is_lane(branch):
        return f'refs/heads/{branch}', f'refs/remotes/origin/{branch}'
    lane = branch.removeprefix(LANE_PREFIX).removeprefix('pr/')
    return f'{LANES}{lane}', f'refs/remotes/lanes/{lane}'


def _record(root: Path, branch: str) -> Path:
    return backgroundrun.common_dir(root) / _HOME / f'{branch.replace("/", "~")}.json'


def start(root: Path) -> str:
    """Start the background push of *root*'s branch when it has something to push; the branch, else ``''``."""
    branch = pushable(root)
    if not branch or _pushed(root, branch):
        return ''
    argv = ['-m', 'dev_lab.dev.pushnow', 'run', branch]
    if _is_lane(branch):
        backgroundrun.detach_argv(root, argv)
        return branch
    home = _record(root, branch).parent
    home.mkdir(parents=True, exist_ok=True)
    beat = _record(root, branch).with_suffix('.wait')
    order = {
        'git': GIT, 'repository': str(home.parent), 'ref': f'refs/heads/{branch}', 'settled': SETTLED_S,
        'look': _LOOK_S, 'beat': str(beat), 'root': str(root), 'push': [sys.executable, *argv],
    }  # fmt: skip
    python = _base_python()
    backgroundrun.detach_argv(python.parent, ['-I', '-c', _WAITER, '--order', json.dumps(order)], python=python)
    return branch


def _base_python() -> Path:
    """The interpreter this environment was made from: a process of it holds no environment and no checkout."""
    base = Path(sys.base_prefix)
    return base / 'python.exe' if os.name == 'nt' else base / 'bin' / f'python{sys.version_info.major}'


def _pushed(root: Path, branch: str) -> bool:
    """Whether origin holds *branch*'s tip: an integration branch under its name, a side branch in anything there."""
    if _is_lane(branch):
        return not _git(root, 'rev-list', '-1', f'refs/heads/{branch}', '--not', '--remotes')
    return _git(root, 'rev-parse', branch) == _git(root, 'rev-parse', '--quiet', '--verify', place(branch)[1])


def _push(root: Path, branch: str) -> tuple[int, str]:
    argv = [sys.executable, '-m', 'dev_lab.dev.netverb', '--', 'git', 'push', 'origin',
            f'refs/heads/{branch}:{place(branch)[0]}']  # fmt: skip
    done = _door.run(argv, cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace', check=False,
                     timeout=_PUSH_S)  # fmt: skip
    return done.returncode, f'{done.stdout}\n{done.stderr}'.strip()


def run(
    root: Path,
    branch: str,
    *,
    push: Callable[[Path, str], tuple[int, str]] = _push,
) -> int:
    """Push *branch* until origin holds its newest tip; 1 when a push was refused, its words kept for the stop.

    While another run holds the branch this one ends: that run sees the new tip.
    """
    record = _record(root, branch)
    record.parent.mkdir(parents=True, exist_ok=True)
    with backgroundrun.held(root, at=record.with_suffix('.lock'), stale_s=2 * _PUSH_S) as mine:
        if not mine:
            return 0
        pushed = ''
        while (tip := _git(root, 'rev-parse', f'refs/heads/{branch}')) and tip != pushed:
            if _pushed(root, branch):
                break
            status, said = push(root, branch)
            if status:
                kept = {'branch': branch, 'sha': tip, 'said': said[-_KEPT:]}
                record.write_text(json.dumps(kept), encoding='utf-8')
                return 1
            _git(root, 'update-ref', place(branch)[1], tip)  # git tracks no ref outside the branches by itself
            pushed = tip
        record.unlink(missing_ok=True)
    return 0


def refused(root: Path) -> list[str]:
    """One line per branch whose background push was refused and which origin still lacks, with the push's own words."""
    said = []
    home = backgroundrun.common_dir(root) / _HOME
    for record in sorted(home.glob('*.json')) if home.is_dir() else ():
        try:
            row = json.loads(record.read_text(encoding='utf-8'))
            branch, words = str(row['branch']), str(row['said'])
        except OSError, ValueError, KeyError:
            continue
        tip = _git(root, 'rev-parse', '--quiet', '--verify', f'refs/heads/{branch}')
        if not tip or not _git(root, 'rev-list', '-1', tip, '--not', '--remotes'):
            record.unlink(missing_ok=True)  # pushed by hand since, joined, or gone
            continue
        said.append(
            f'EVERY-COMMIT-IS-PUSHED: the push of {branch} was refused: {" | ".join(words.split(chr(10))[-6:])}\n'
            f'Door: do what it names, then python -m dev_lab.dev.pushnow run {branch}'
        )
    return said


def main(argv: Sequence[str] | None = None) -> int:
    """``commit`` starts the push of the cwd's branch, ``run <branch>`` is that push, ``list`` prints the census."""
    parser = argparse.ArgumentParser(prog='python -m dev_lab.dev.pushnow', description=__doc__)
    verbs = parser.add_subparsers(dest='verb', required=True)
    verbs.add_parser('commit')
    verbs.add_parser('run').add_argument('branch')
    verbs.add_parser('list')
    args = parser.parse_args(argv)
    root = Path.cwd()
    if args.verb == 'commit':
        start(root)
        return 0
    if args.verb == 'run':
        return run(root, args.branch)
    for one in unpublished(root):
        emit(f'{time.strftime("%Y-%m-%d", time.localtime(one.committed))}  {one.sha[:12]}  {one.branch}')
    return 0


# ORIGINAL: 2026-12-31, 34 branches of one repository held commits no remote had, for a reminder pushes nothing
__provenance__ = ('original',)

if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
