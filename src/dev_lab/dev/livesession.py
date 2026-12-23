"""LIVE SESSION: a worktree is live while its HEAD moves -- judged by what a read can never write.

Issue dev-lab#1125 (2026-11-28): the guard read the index mtime, and ``git status`` refreshes the index stat
cache, so the reading session itself made a tree look live. A commit, checkout, reset or rebase writes ``HEAD``
or its reflog ``logs/HEAD``; nothing read-only does. Split from :mod:`dev_lab.dev.reclaim`, which, with
:mod:`dev_lab.dev.branchfate` and :mod:`dev_lab.dev.worktrees`, judges a tree by it. A tree ANOTHER live session
marked is live whatever its HEAD (:func:`dev_lab.dev.sessionworktrees.foreign`, user ruling 2026-12-10: one seat's
cleanup deleted another's worktrees). A ROLE CHECKOUT is live whatever its HEAD: every session started there holds
the role its branch's task was granted (:func:`dev_lab.dev.hpcaccount.session.role_checkout`; issue 2026-12-11:
``reclaim`` took the integrator's landed, quiet checkout twice and its session lost the role). It is the task's
INTEGRATION checkout alone (D558: a task has one): every side branch of a granted task was kept with it, so no landed
worktree of the task could ever be removed (2026-12-23: six of them).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Final

from dev_lab.dev.checkout import git_out
from dev_lab.dev.sessionworktrees import foreign

__all__ = ['LIVE_SESSION', 'ROLE_CHECKOUT', 'live_session', 'moved_age_s']

#: The stable head of a live-session refusal: the key a summary counts it under.
LIVE_SESSION: Final = 'live session'
#: The stable head of a role checkout's refusal: the key a summary counts it under.
ROLE_CHECKOUT: Final = 'role checkout'


def moved_age_s(tree: Path) -> float | None:
    """Seconds since *tree*'s HEAD last moved; ``None`` when it has none to read.

    A commit, checkout, reset or rebase writes the tree's ``HEAD`` or its reflog ``logs/HEAD``; a READ never does.
    Issue dev-lab#1125 (2026-11-28): liveness was the index mtime, and ``git status`` refreshes the index stat
    cache, so a session merely reading a tree looked live. A session that only stages is held by its process
    instead (:func:`dev_lab.dev.reclaim.occupancy`, the REMOVAL lock).
    """
    out = git_out(tree, 'rev-parse', '--path-format=absolute', '--git-path', 'HEAD', '--git-path', 'logs/HEAD')
    stamps: list[float] = []
    for line in (out or '').splitlines():
        try:
            stamps.append(Path(line.strip()).stat().st_mtime)
        except OSError:
            continue
    return time.time() - max(stamps) if stamps else None


def _on_integration(tree: Path) -> bool:
    """Whether *tree* works on a task's integration head, or on no branch that can be read."""
    from dev_lab.dev.taskhead import task_of  # noqa: PLC0415 -- as role_checkout below

    branch = (git_out(tree, 'rev-parse', '--abbrev-ref', 'HEAD') or '').strip()
    return not branch or bool(task_of(branch))


def live_session(tree: Path, quiet_s: float) -> str:
    """Why *tree* is a LIVE SESSION -- a role checkout, another live session's, or its HEAD moved within *quiet_s*.

    ``''`` when free.
    """
    # The role's credential check pulls the consent stack; the light merge door imports this module without it.
    from dev_lab.dev.hpcaccount.session import role_checkout  # noqa: PLC0415

    if (task := role_checkout(tree)) and _on_integration(tree):
        return f'{ROLE_CHECKOUT} -- {task} holds a granted role, held by every session there; never reclaimed'
    if held := foreign(tree):
        return f'{LIVE_SESSION}: {held}'
    age = moved_age_s(tree)
    if age is None or age >= quiet_s:
        return ''
    return (
        f'{LIVE_SESSION}: its HEAD moved {age / 60:.0f} min ago; re-run once it has been quiet '
        f'{quiet_s / 60:g} min (about {(quiet_s - age) / 60:.0f} min left)'
    )
