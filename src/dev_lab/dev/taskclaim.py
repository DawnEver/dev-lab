"""THE CLAIM: one branch, one PR, one owner at a time (ONE-BRANCH-ONE-OWNER, user design 2026-11-29).

Three layers, each owning one thing. INTENT is the task ledger (``<slug>/TASK.md``, :mod:`dev_lab.dev.taskledger`).
COORDINATION is the forge branch ``pr/<slug>/<feature>`` and its PR: THE CLAIM IS THE BRANCH. EXECUTION is its
worktree, ``<worktree home>/<slug>-<feature>`` (:func:`dev_lab.dev.worktreeplace.home`).

* :func:`start` (``python -m dev_lab.dev.task start <slug>/<feature>``): a claim commit (empty, on the integration
  tip, carrying the session's trailers) is pushed as a NEW ref -- never forced, so the forge refusing an existing
  ref IS the atomic claim -- then the worktree is made and a DRAFT PR opened. A branch already there is refused
  naming its holder, since when, and the door. (The task door checks the task is open first.)
* OWNER is the tip commit's ``Lab-Session`` trailer (:func:`dev_lab.dev.labsession.holder`, the one reader);
  nothing else records ownership. LEASE is the tip's time; there is NO heartbeat.
* TAKEOVER (``start --take``): once the tip is older than ``[tasks] takeover_after`` (the family layer, a duration
  with its unit, default :data:`TAKEOVER_AFTER`). LOCAL FIRST: a branch with a worktree on THIS machine is taken in
  that worktree (its unpushed work is visible there); one held elsewhere waits ``[tasks] remote_takeover_after``
  (default twice ``takeover_after``). The taker continues ON the branch by fast-forward, never force; its next
  commit's trailer records the handoff.
* the end-of-turn push reminder is :mod:`dev_lab.dev.taskremind` (a light ``Stop`` row, never a block).
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, cast

import lab_commons.launch as _door
from lab_commons import config as machineconfig
from lab_commons.quantity import parse

from dev_lab.dev._task_io import TaskRefused
from dev_lab.dev._task_record import slug_of
from dev_lab.dev.checkoutfollow import integration
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.labsession import holder, trailers
from dev_lab.dev.taskledger import LEDGER_TABLE, PREFIX, ledger, task_in
from dev_lab.dev.worktreeplace import home

__all__ = [
    'TAKEOVER_AFTER',
    'Opener',
    'Windows',
    'claim',
    'leaf',
    'start',
    'windows',
]

_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 120
#: The default lease of a claim: a branch with no push for this long may be taken (``[tasks] takeover_after``).
TAKEOVER_AFTER: Final = '2 h'

#: How a task is opened: the user's grant, then the door.
_OPEN_DOOR: Final = '`/task open <slug>` in the user prompt, then `python -m dev_lab.dev.task open <slug> "<goal>"`'
#: Opens the draft PR: ``(head, base, title) -> its URL``.
Opener = Callable[[str, str, str], str]


@dataclass(frozen=True, slots=True)
class Windows:
    """The declared takeover waits: for a branch held on this machine, and for one held elsewhere."""

    local: timedelta
    remote: timedelta


def _duration(table: Mapping[str, object], key: str, default: str) -> timedelta:
    """``[tasks] <key>`` as a duration with its unit (a bare number is refused by the family parser)."""
    return timedelta(seconds=parse(f'{LEDGER_TABLE}.{key}', str(table.get(key, default)), 'duration'))


def windows(table: object = None) -> Windows:
    """The family layer's ``[tasks] takeover_after`` / ``remote_takeover_after`` (*table* stands in for it)."""
    raw: object = machineconfig.machine().get(LEDGER_TABLE) if table is None else table
    found: Mapping[str, object] = cast('dict[str, object]', raw) if isinstance(raw, dict) else {}
    local = _duration(found, 'takeover_after', TAKEOVER_AFTER)
    return Windows(local, _duration(found, 'remote_takeover_after', f'{2 * local.total_seconds()} s'))


def _git(root: Path, *args: str) -> tuple[int, str]:
    done = _door.run(
        [_GIT, '-C', str(root), *args],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=_GIT_TIMEOUT_S,
    )  # fmt: skip
    return done.returncode, (done.stdout.strip() or done.stderr.strip())


def _must(root: Path, *args: str) -> str:
    code, out = _git(root, *args)
    if code != 0:
        msg = f'git {" ".join(args)} failed in {root.as_posix()}: {out}'
        raise TaskRefused(msg)
    return out


def leaf(branch: str) -> str:
    """The worktree leaf of task branch *branch*: ``<slug>-<feature>``."""
    return branch.removeprefix(PREFIX).replace('/', '-')


def _place(root: Path, branch: str) -> Path:
    return home(Path(_must(root, 'rev-parse', '--path-format=absolute', '--git-common-dir')).parent) / leaf(branch)


def _worktree_of(root: Path, branch: str) -> Path | None:
    """The worktree on THIS machine that has *branch* checked out, or ``None``."""
    path = None
    for line in _must(root, 'worktree', 'list', '--porcelain').splitlines():
        if line.startswith('worktree '):
            path = Path(line.removeprefix('worktree '))
        elif line == f'branch refs/heads/{branch}' and path is not None:
            return path
    return None


def _exists(root: Path, branch: str) -> bool:
    return bool(_must(root, 'ls-remote', '--heads', 'origin', f'refs/heads/{branch}'))


def _fetch(root: Path, branch: str) -> str:
    _must(root, 'fetch', '-q', 'origin', f'+refs/heads/{branch}:refs/remotes/origin/{branch}')
    return f'refs/remotes/origin/{branch}'


def _held(root: Path, branch: str) -> tuple[str, datetime]:
    """The holder of origin's *branch* (its tip's trailer, else saying there is none) and its tip's time."""
    ref = _fetch(root, branch)
    who = holder(root, ref) or 'no Lab-Session (its tip was committed outside a session)'
    return who, datetime.fromtimestamp(int(_must(root, 'log', '-1', '--format=%ct', ref)), UTC)


def _when(moment: datetime) -> str:
    return moment.strftime('%Y-%m-%d %H:%M UTC')


def _wait(left: timedelta) -> str:
    hours, minutes = divmod(max(1, -(-int(left.total_seconds()) // 60)), 60)
    return f'{hours} h {minutes} min' if hours else f'{minutes} min'


def claim(cwd: Path, target: str, *, take: bool, opener: Opener | None = None) -> str:
    """``task start [--take] <slug>/<feature>``: the task must be open in the ledger, then :func:`start` from *cwd*."""
    slug, _, feature = target.partition('/')
    if not slug or not feature or '/' in feature:
        msg = f'{target!r} is no <slug>/<feature>: the branch claimed is pr/<slug>/<feature>'
        raise TaskRefused(msg)
    try:
        task_in(ledger(), slug_of(slug))
    except ValueError as closed:
        msg = f'{closed}: a branch claims a feature of an OPEN task.\nDoor: {_OPEN_DOOR}'
        raise TaskRefused(msg) from None
    if (base := integration(cwd)) is None:
        msg = f'{cwd.as_posix()} declares no integration branch to cut a claim from.\nDoor: run it in a family checkout'
        raise TaskRefused(msg)
    return start(cwd, slug, feature, base=base, opener=opener or _draft(cwd), take=take)


def _draft(cwd: Path) -> Opener:
    """The default opener: a DRAFT PR on the checkout's forge (DRAFT-UNTIL-READY)."""
    client = client_for(cwd)
    return lambda head, base, title: client.pr_create(title, f'Claims `{head}`.', head=head, base=base, draft=True).url


def start(
    root: Path, slug: str, feature: str, *, base: str, opener: Opener, take: bool = False,
    now: datetime | None = None, policy: Windows | None = None, env: Mapping[str, str] | None = None,
) -> str:  # fmt: skip
    """Claim (with *take*: take over) ``pr/<slug>/<feature>`` from the checkout at *root*; what was done.

    *base* is the integration branch the claim is cut from; *opener* opens the draft PR; *env* stands in for this
    process's session environment (:func:`dev_lab.dev.labsession.trailers`).
    """
    branch = f'{PREFIX}{slug}/{feature}'
    if take:
        return _take(root, branch, now or datetime.now(UTC), policy or windows())
    if _exists(root, branch):
        raise TaskRefused(_refusal(root, branch))
    tip = _fetch(root, base)
    message = '\n'.join([f'chore(claim): {slug}/{feature}', '', *trailers(env)])
    sha = _must(root, 'commit-tree', f'{tip}^{{tree}}', '-p', tip, '-m', message)
    code, said = _git(root, 'push', 'origin', f'{sha}:refs/heads/{branch}')
    if code != 0:  # the forge refused a ref that appeared since the check: another session claimed it first
        raise TaskRefused(_refusal(root, branch, detail=said.splitlines()[-1] if said else ''))
    place = _place(root, branch)
    _fetch(root, branch)
    _must(root, 'worktree', 'add', '-q', '-b', branch, str(place), sha)
    _must(place, 'branch', '-q', f'--set-upstream-to=origin/{branch}', branch)
    url = opener(branch, base, f'{slug}: {feature}')
    return f'[task] claimed {branch} (draft PR {url}); work in {place.as_posix()}'


def _refusal(root: Path, branch: str, *, detail: str = '') -> str:
    who, since = _held(root, branch)
    pushed = f' (the push: {detail})' if detail else ''
    return (
        f'{branch} is claimed: held by {who} since {_when(since)}, its tip{pushed}.\n'
        f'Door: claim another feature (`python -m dev_lab.dev.task start <slug>/<feature>`), or take this one over '
        f'once its lease lapses: `python -m dev_lab.dev.task start --take {branch.removeprefix(PREFIX)}`'
    )


def _take(root: Path, branch: str, now: datetime, policy: Windows) -> str:
    if not _exists(root, branch):
        msg = (
            f'{branch} is not on origin: there is nothing to take over.\n'
            f'Door: claim it, `python -m dev_lab.dev.task start {branch.removeprefix(PREFIX)}`'
        )
        raise TaskRefused(msg)
    who, since = _held(root, branch)
    here = _worktree_of(root, branch)
    window, where = (policy.local, 'on this machine') if here else (policy.remote, 'on another machine')
    if (age := now - since) < window:
        msg = (
            f'{branch} is held by {who} {where}, last pushed {_when(since)}: it may be taken over after {window} '
            f'without a push, {_wait(window - age)} from now.\nDoor: ask its holder to push and hand it over, or '
            f'claim another feature of the task'
        )
        raise TaskRefused(msg)
    if here is None:
        here = _place(root, branch)
        if _git(root, 'rev-parse', '--verify', '-q', f'refs/heads/{branch}')[0] == 0:
            _must(root, 'worktree', 'add', '-q', str(here), branch)
        else:
            _must(root, 'worktree', 'add', '-q', '-b', branch, str(here), f'refs/remotes/origin/{branch}')
    _must(here, 'branch', '-q', f'--set-upstream-to=origin/{branch}', branch)
    code, said = _git(here, 'merge', '--ff-only', '-q', f'refs/remotes/origin/{branch}')
    if code != 0:
        msg = (
            f'{branch} in {here.as_posix()} diverged from origin ({said}): a takeover only fast-forwards.\n'
            f'Door: merge origin/{branch} there (never force), then push'
        )
        raise TaskRefused(msg)
    return f'[task] took over {branch} from {who}; continue in {here.as_posix()} (your next commit records the handoff)'
