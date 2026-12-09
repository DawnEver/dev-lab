"""The task ledger's I/O, for :mod:`dev_lab.dev.task`: its refusal, the forge issue, the git commit and the lock.

Split out of :mod:`dev_lab.dev.task` (2026-11-25, MODULE-SIZE-ALARM) along its own seam: that module is the verbs
over a journal; this one is what every verb writes THROUGH -- one commit per write, under one lock.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import re
import shutil
import subprocess
import time
from collections.abc import Generator
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.gitenv import unlocated
from dev_lab.dev.native_session import current

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = [
    'GIT',
    'LOCAL_GIT_TIMEOUT_S',
    'LOCK_WAIT_S',
    'NON_INTERACTIVE',
    'Branches',
    'Forge',
    'ForgeIssues',
    'TaskRefused',
    'checkout_branches',
    'commit',
    'dry_run',
    'git',
    'holding',
    'locked',
    'refuse_if_dry',
    'today',
]

GIT: Final = shutil.which('git') or 'git'
#: How long a verb waits in the ledger lock's queue: a hold is a local commit, so a long wait means a stuck holder.
LOCK_WAIT_S: Final = 120.0
#: How long one local ledger git step (merge, commit, rev-list ...) may run before it is cut and refused by name.
LOCAL_GIT_TIMEOUT_S: Final = 60.0
#: A ledger git never waits on a reader that is not there: no editor, no terminal or credential prompt.
#: The environment keys that close every prompt off a git call: a prompt with no reader is a silent hang.
NON_INTERACTIVE: Final = {'GIT_TERMINAL_PROMPT': '0', 'GIT_EDITOR': 'true', 'GCM_INTERACTIVE': 'never'}


class TaskRefused(ValueError):
    """A task verb refused: the message names the cause and the door."""


class Forge(Protocol):
    """A task's identity on the forge: one issue labeled ``task:<slug>`` in the ledger's origin."""

    def open(self, slug: str, goal: str) -> str:
        """Open the issue; its URL."""
        ...

    def close(self, url: str) -> None:
        """Close the issue at *url*."""
        ...


class ForgeIssues:
    """The default :class:`Forge`: dev-lab's forge client for the ledger clone's origin (*client* stands in for it)."""

    def __init__(self, root: Path, *, client: Client | None = None) -> None:
        from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415 -- the network client, only for open/close

        self._client = client if client is not None else client_for(root)

    def open(self, slug: str, goal: str) -> str:
        """The open issue labeled ``task:<slug>`` -- the one already there, else a new one (the label IS the id)."""
        from dev_lab.dev.issuekind import create  # noqa: PLC0415

        if held := self._client.issue_list(state='open', labels=(f'task:{slug}',)):
            return held[0].url
        body = f"The identity of task `{slug}`: the tasks repo's {slug}/ journals it and links here.\n\nGoal: {goal}"
        return create(self._client, f'task: {slug} -- {goal}', body, 'need', [f'task:{slug}']).url

    def close(self, url: str) -> None:
        if (number := re.search(r'/issues/(\d+)/?$', url)) is not None:
            self._client.issue_close(int(number[1]))


class Branches(Protocol):
    """A task's ``pr/<slug>/*`` heads: what blocks its close, and the prune once it is closed."""

    def unmerged(self, slug: str) -> list[str]:
        """One line per head integration does not contain; ``[]`` lets the close run."""
        ...

    def prune(self, slug: str) -> list[str]:
        """Delete every merged head, origin's and local; the lines said."""
        ...


def checkout_branches(cwd: Path) -> Branches:
    """The default :class:`Branches`: *cwd*'s checkout, its forge client and the real fetch."""
    from dev_lab.dev.branchdelete import TaskBranches  # noqa: PLC0415 -- the network client, only for close
    from dev_lab.dev.forge import fetch_origin  # noqa: PLC0415
    from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415

    code, top = git(Path(cwd), 'rev-parse', '--show-toplevel')
    if code != 0:
        msg = f'{Path(cwd).as_posix()} is no git checkout.\nDoor: run task close from the checkout holding pr/<slug>/*'
        raise TaskRefused(msg)
    root = Path(top.strip())
    return TaskBranches(root, client=client_for(root), session=current(), fetch=fetch_origin)


def today() -> str:
    return dt.datetime.now(dt.UTC).date().isoformat()


def _git_argv(root: Path, args: tuple[str, ...]) -> list[str]:
    return [GIT, '-c', 'core.editor=true', '-C', str(root), *args]


def git(root: Path, *args: str) -> tuple[int, str]:
    """``git -C root <args>``, non-interactive and bounded by :data:`LOCAL_GIT_TIMEOUT_S`, with no repository locator.

    A hook's GIT_DIR would override ``-C``; an editor or prompt with no reader, or a stuck ``index.lock``, would hang
    the verb silently -- the overrun is returned as a failure naming its cause and door.
    """
    try:
        done = _door.run(
            _git_argv(root, args),
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
            env={**unlocated(), **NON_INTERACTIVE},
            timeout=LOCAL_GIT_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return 124, (
            f'git {" ".join(args)} in {root.as_posix()} did not finish within {LOCAL_GIT_TIMEOUT_S:g} s and was '
            f'stopped (a stalled hook or a held {(root / ".git" / "index.lock").as_posix()} left by a dead git).\n'
            f'Door: if no git runs on that clone, delete that index.lock, then retry python -m dev_lab.dev.taskpublish'
        )
    return done.returncode, (done.stderr or done.stdout).strip()


_DRY: ContextVar[bool] = ContextVar('task_dry_run', default=False)


@contextlib.contextmanager
def dry_run(*, on: bool) -> Generator[None]:
    """Run a task verb as a dry run when *on*: every ledger commit, publish and lock below refuses or stands aside.

    The ONE guard over every writing verb (2026-12-07: ``--dry-run backlog add`` committed and pushed a row): a verb
    that forgets its own ``dry_run`` parameter is refused here, by name, before git or the network is reached.
    """
    token = _DRY.set(on)
    try:
        yield
    finally:
        _DRY.reset(token)


def refuse_if_dry(what: str) -> None:
    """Refuse *what* (a commit, a push, a forge write) inside a dry run, naming the gap and its door."""
    if _DRY.get():
        msg = (
            f'a dry run reached {what}; nothing was committed or published, but the verb ignores --dry-run '
            '(a mechanism gap).\nDoor: drop --dry-run to write, and report the verb so its dry path is fixed'
        )
        raise TaskRefused(msg)


def commit(root: Path, message: str, *paths: str) -> None:
    """Commit *paths* in the ledger at *root*; once the lock is released, a background publisher pushes it.

    Refused inside a dry run (:func:`dry_run`), before git is reached.
    """
    refuse_if_dry(f'the ledger commit {message!r}')
    # A path already moved by `git mv` is on neither disk nor index: `add` would refuse it; `commit` records it.
    present = [p for p in paths if (root / p).exists()]
    status, said = git(root, 'add', '-A', '--', *present) if present else (0, '')
    if status == 0:
        status, said = git(root, 'commit', '-q', '-m', message, '--', *paths)
    if status != 0:
        msg = (
            f'the ledger write landed but its commit failed ({said.splitlines()[-1] if said else status}).\n'
            f'Door: git -C {root.as_posix()} commit -m "{message}" -- {" ".join(paths)}'
        )
        raise TaskRefused(msg)
    if root in _HELD:  # published once the lock is released: never a network call under it
        _HELD[root] = True
    else:
        _publish(root)


#: The ledgers this process holds the lock of, each with whether a commit under it still awaits its publish.
_HELD: dict[Path, bool] = {}


def _publish(root: Path) -> None:
    """Hand the fresh local commit to the background publisher (:func:`dev_lab.dev.taskpublish.request`): no wait."""
    from dev_lab.dev.taskpublish import request  # noqa: PLC0415 -- it reads GIT and git from here

    try:
        request(root)
    except OSError as failed:  # the local write still stands; every later verb names the clone ahead
        emit(f'[task] the ledger write committed locally but its publisher did not start ({failed}).\n'
             'Door: python -m dev_lab.dev.taskpublish', err=True)  # fmt: skip


def holding(root: Path) -> bool:
    """Whether this process holds the ledger lock of *root* (:func:`locked`): a commit then needs no second take."""
    return root in _HELD


@contextlib.contextmanager
def locked(root: Path) -> Generator[None]:
    """Hold the ledger's write lock for the block; waiters QUEUE first-come first-served, at most :data:`LOCK_WAIT_S`.

    Each waiter takes a ticket (``.git/task.lock.queue/<ns>-<pid>``) and tries the lock only at the head of the live
    queue (a dead waiter's ticket is reaped), so a burst of writers is served in arrival order, never by who polls
    luckiest. The lock names its holder (:mod:`dev_lab.dev._task_lock`); a waiter says once whom it waits for and its
    place, and the refusal past the bound names the holder's pid, verb and hold time, and the door. A :func:`commit`
    inside the block is handed to the background publisher only AFTER the release: no network call ever runs under
    the ledger lock, so a hold is a local commit -- seconds, not the minutes a publish under it took.
    """
    if _DRY.get():  # a dry run writes nothing: no lock, no lock file
        yield
        return
    from dev_lab.dev import _task_lock  # noqa: PLC0415
    from dev_lab.dev.servelock import held  # noqa: PLC0415

    lock = root / '.git' / 'task.lock'
    ticket = _task_lock.enqueue(lock)
    deadline = time.monotonic() + LOCK_WAIT_S
    announced = False
    try:
        while True:
            ahead = _task_lock.ahead(lock, ticket)
            if not ahead:
                with held(lock) as mine:
                    if mine:
                        ticket.unlink(missing_ok=True)  # served: the next in line may queue up behind the holder
                        _task_lock.record(lock)
                        _HELD[root] = False
                        try:
                            yield
                        finally:
                            pending = _HELD.pop(root, False)
                            _task_lock.release(lock)
                        break
            if not announced:
                who, _ = _task_lock.describe(lock)
                emit(
                    f'[task] waiting up to {LOCK_WAIT_S:g} s for the ledger lock {lock.as_posix()}, held by {who}; '
                    f'{ahead} waiter(s) ahead in line',
                    err=True,
                )
                announced = True
            if time.monotonic() > deadline:
                who, door = _task_lock.describe(lock)
                msg = (
                    f'the task ledger {root.as_posix()} stayed locked {LOCK_WAIT_S:g} s by another task verb '
                    f'({lock.as_posix()}): {who}; {ahead} waiter(s) were still ahead in line.\nDoor: {door}'
                )
                raise TaskRefused(msg)
            time.sleep(0.02)
    finally:
        ticket.unlink(missing_ok=True)
    if pending:
        _publish(root)
