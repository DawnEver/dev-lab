"""THE TRAIN'S LOCK AND STOP: one train runs per repository, named by its pid, and ``forge train stop`` ends its tree.

v1 forum #1 67251 (integrator, measured at trains bq and br): stopping a background train loop on Windows left its
bash and git children merging, and ``stoprun --pid`` refused the orphan ("not started from this session; parent
gone"). So the train OWNS its children:

* :func:`hold` -- every ``build`` and ``land`` runs under the lock ``<git common dir>/forge-train.lock`` naming the
  holder's pid, the train and its worktree. A second train while the holder lives is refused BY NAME with the door
  ``forge train stop``; a lock whose pid is dead is taken over.
* :func:`stop` -- kills the recorded pid's WHOLE process tree (:func:`lab_commons.proc.kill_process_tree`: one
  snapshot of the process table, descendants before the root, so a child orphaned by its parent's death is still
  found by its recorded parent), then says what it stopped and the state it left: the members already merged into
  the train, a member merge left in progress, and that nothing was closed or deleted (landing closes only after the
  train is on integration). The lock goes with it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

from lab_commons.proc import kill_process_tree, pid_alive

from dev_lab.dev.checkout import git_out

__all__ = ['LOCK', 'Holder', 'TrainBusy', 'hold', 'holder', 'lock_path', 'stop']

#: The lock's file name in the repository's common git directory: one train per repository at a time.
LOCK: Final = 'forge-train.lock'
_STOP: Final = 'python -m dev_lab.dev.forge train stop'


class TrainBusy(RuntimeError):
    """Another train holds the lock; the message names its pid, train and the stop door."""


def lock_path(root: Path) -> Path:
    """The train lock of *root*'s repository."""
    common = (git_out(root, 'rev-parse', '--path-format=absolute', '--git-common-dir') or '').strip()
    if not common:
        msg = f'git cannot read the repository of {root}: run from the checkout'
        raise OSError(msg)
    return Path(common) / LOCK


@dataclass(frozen=True)
class Holder:
    """The train holding the lock: its pid, its name, its worktree."""

    pid: int
    name: str
    tree: str


def holder(root: Path) -> Holder | None:
    """The recorded lock, or ``None`` when no train holds it (or the record is unreadable)."""
    try:
        raw: object = json.loads(lock_path(root).read_text(encoding='utf-8'))
    except OSError, ValueError:
        return None
    if not isinstance(raw, dict):
        return None
    record = cast('dict[str, object]', raw)
    pid = record.get('pid')
    if not isinstance(pid, int):
        return None
    return Holder(pid, str(record.get('name', '')), str(record.get('tree', '')))


@contextmanager
def hold(root: Path, name: str, tree: Path, *, pid: int | None = None) -> Generator[None]:
    """Run the body as THE train of the repository; :class:`TrainBusy` while a live train holds it."""
    path = lock_path(root)
    found = holder(root)
    if found is not None and pid_alive(found.pid):
        msg = f'train {found.name} (pid {found.pid}, {found.tree}) is running. Door: wait for it, or {_STOP}'
        raise TrainBusy(msg)
    mine = Holder(pid or os.getpid(), name, str(tree))
    record = {'pid': mine.pid, 'name': name, 'tree': mine.tree, 'started': datetime.now(UTC).isoformat()}
    path.write_text(json.dumps(record), encoding='utf-8')
    try:
        yield
    finally:
        if holder(root) == mine:
            path.unlink(missing_ok=True)


def stop(root: Path, *, say: Callable[[str], None], state: Callable[[str], str]) -> int:
    """Kill the recorded train's process tree and say what it left (*state*: the train name -> its state line).

    0 stopped (or nothing ran), 1 a process survived.
    """
    found = holder(root)
    if found is None:
        say('[train] stop: no train holds the lock; nothing stopped')
        return 0
    pid, name = found.pid, found.name
    killed = kill_process_tree(pid)
    survived = pid_alive(pid)
    shown = ' '.join(str(one) for one in sorted(killed)) or 'none alive'
    say(f'[train] stop: train {name} (pid {pid}): killed {shown}' + ('; the root SURVIVED' if survived else ''))
    say(f'[train] {state(name)}')
    say('[train] nothing was closed or deleted: landing closes members only once the train is on integration')
    if not survived:
        lock_path(root).unlink(missing_ok=True)
    return 1 if survived else 0
