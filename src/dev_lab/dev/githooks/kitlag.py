"""KIT-BEHIND-INTEGRATION (user ruling D134): a hook kit older than the one ``origin/<integration>`` pins is refused.

ENV-BEHIND-LOCK (:func:`dev_lab.dev.lockpins.lock_freshness`) compares a venv with its checkout's OWN ``uv.lock``; a
lane cut from an old integration head carries an old lock, so its old venv matches it and kept firing walls the
family had already removed (v1, 2026-12: 40 of 172 worktrees). This compares the dev-lab the hook RUNS with the one
``origin/<integration>`` of this repo pins -- read off the remote-tracking ref, no network.

"Behind" without dev-lab's history at hand: the kit is the one the lane's MERGE-BASE with integration pinned (the lane
never moved it) and integration pins another since. A lane that relocked its kit itself is its author's, not judged.
An editable kit (dev-lab's own checkout) has no git commit (PEP 610 ``dir_info``) and is exempt; an absent ref or a
lock pinning no dev-lab is skipped quietly. Cost: three git reads.

Only a PUSH is refused (:data:`JUDGED`): the doors are commits -- the lane's work in progress, then the merge of
integration, or the commit of integration's ``uv.lock`` taken into the lane (door 2, which a dirty tree can take
without a merge; bootstrapping the lane's OWN old lock never cleared the wall) -- so refusing ``pre-commit``/
``commit-msg`` refused the doors themselves while a stash is denied (v1 c164662).
A dirty lane is told to commit the named paths first (door 0), so the merge never meets a dirty tree.

ENV-BEHIND-LOCK at the hook (:func:`kit_behind_lock`, v1 D82 follow-up): the lane's OWN venv ran a kit an EARLIER
revision of the lane's ``uv.lock`` pinned while its current lock pins another -- a USER-FROZEN-FILES refusal D82 had
removed fired from it. Every judged stage (:data:`JUDGED_LOCK`) refuses it by name before any rule: its door is a
bootstrap, not a commit. "Older" is told from the lock's own history (a kit no revision pinned is its author's).
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Final

from dev_lab.dev import lockpins
from dev_lab.dev.githooks import fitting
from dev_lab.dev.githooks._gitread import git

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

__all__ = ['JUDGED', 'JUDGED_LOCK', 'KIT', 'kit_behind_integration', 'kit_behind_lock']

#: The canonical name of the kit whose pin is judged.
KIT: Final = 'dev-lab'
#: The stages this wall refuses: a push publishes stale walls; a commit is the way out, never refused.
JUDGED: Final = frozenset({'pre-push'})
#: The stages :func:`kit_behind_lock` refuses: every one that applies the kit's rules to the lane's work.
JUDGED_LOCK: Final = frozenset({'pre-commit', 'commit-msg', 'pre-push'})
#: How many revisions of the lane's ``uv.lock`` :func:`kit_behind_lock` reads back to tell "older".
_LOCK_HISTORY: Final = 64
#: How many dirty paths door (0) names before it counts the rest.
_NAMED: Final = 8
#: The width of ``git status --porcelain``'s status column (``XY `` before the path).
_STATUS: Final = 3


def _dirty(root: Path) -> list[str]:
    try:
        lines = git(root, 'status', '--porcelain', '--untracked-files=all').splitlines()
    except subprocess.CalledProcessError:
        return []
    return [line[_STATUS:] for line in lines if line[_STATUS:]]


def _commit_door(root: Path) -> str:
    dirty = _dirty(root)
    if not dirty:
        return ''
    named = ', '.join(dirty[:_NAMED]) + (f' and {len(dirty) - _NAMED} more' if len(dirty) > _NAMED else '')
    return f'(0) commit the work in progress on the lane (commits are not refused by this wall): {named}; '


def _pin(root: Path, rev: str) -> str | None:
    try:
        return lockpins.pinned_git(git(root, 'show', f'{rev}:uv.lock')).get(KIT)
    except subprocess.CalledProcessError, ValueError:
        return None


def kit_behind_integration(
    stage: str, root: Path, *, installed: Sequence[lockpins.Installed] | None = None
) -> str | None:
    """The refusal when the running kit lags ``origin/<integration>``'s pin; ``None`` when it does not or cannot tell.

    *installed* defaults to this interpreter's git-installed distributions (:func:`lockpins.installed_git`).
    """
    present = lockpins.installed_git() if installed is None else installed
    kit = next((one.commit for one in present if one.name == KIT), None)
    if stage not in JUDGED or kit is None:
        return None
    from dev_lab.dev.mainsync import registered, tracking  # noqa: PLC0415 -- mainsync's graph imports the hook runner

    try:
        name, ref = registered(root), tracking(root)
    except OSError, ValueError, RuntimeError:
        return None
    upstream = _pin(root, ref)
    if upstream is None or upstream == kit:
        return None
    try:
        base = git(root, 'merge-base', 'HEAD', ref).strip()
    except subprocess.CalledProcessError:
        return None
    if _pin(root, base) != kit:
        return None
    return (
        f'[githooks] {stage}: KIT-BEHIND-INTEGRATION -- this hook runs dev-lab {kit[:12]}, but origin/{name} pins '
        f'{upstream[:12]}: the lane was cut before integration moved its kit, so its walls are stale. Doors, in order: '
        f'{_commit_door(root)}(1) merge origin/{name} into the lane (DOWNSTREAM-SYNCS-INTEGRATION); '
        f'(2) else take its lock into the lane: git -C {root.as_posix()} checkout origin/{name} -- uv.lock, then '
        f'{fitting.bootstrap_interpreter(root)} -m dev_lab.dev.dep --bootstrap {root.as_posix()} (syncs the venv '
        'to that lock), then commit uv.lock; '
        f'(3) retry.'
    )


def kit_behind_lock(stage: str, root: Path, *, installed: Sequence[lockpins.Installed] | None = None) -> str | None:
    """The refusal when the running kit is one an earlier ``uv.lock`` of *root* pinned, not its current pin.

    ``None`` off :data:`JUDGED_LOCK`, for an editable kit, a lock pinning no dev-lab, a matching kit, or a kit no
    revision of the lock pinned (not provably older).
    """
    present = lockpins.installed_git() if installed is None else installed
    kit = next((one.commit for one in present if one.name == KIT), None)
    if stage not in JUDGED_LOCK or kit is None:
        return None
    pin = lockpins.locked_git(root / 'uv.lock').get(KIT)
    if pin is None or pin == kit:
        return None
    try:
        revisions = git(root, 'log', f'-{_LOCK_HISTORY}', '--format=%H', 'HEAD', '--', 'uv.lock').split()
    except subprocess.CalledProcessError:
        return None
    if not any(_pin(root, rev) == kit for rev in revisions):
        return None
    python = fitting.bootstrap_interpreter(root)  # the lane's own venv runs this hook: a bare `python` is ambiguous
    return (
        f"[githooks] {stage}: ENV-BEHIND-LOCK -- the hook kit {kit[:12]} is older than this lane's lock "
        f'{pin[:12]}: its rules are stale, so none was applied.\n'
        f'[githooks] {stage}: Door: {python} -m dev_lab.dev.dep --bootstrap {root.as_posix()} --no-native (syncs the '
        "venv's Python packages to the lock, no native: a hook needs none, verify still does), then retry."
    )


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)
