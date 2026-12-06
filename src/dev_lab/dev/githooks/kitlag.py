"""KIT-BEHIND-INTEGRATION (user ruling D134): a hook kit older than the one ``origin/<integration>`` pins is refused.

ENV-BEHIND-LOCK (:func:`dev_lab.dev.lockpins.lock_freshness`) compares a venv with its checkout's OWN ``uv.lock``; a
lane cut from an old integration head carries an old lock, so its old venv matches it and kept firing walls the
family had already removed (v1, 2026-12: 40 of 172 worktrees). This compares the dev-lab the hook RUNS with the one
``origin/<integration>`` of this repo pins -- read off the remote-tracking ref, no network.

"Behind" without dev-lab's history at hand: the kit is the one the lane's MERGE-BASE with integration pinned (the lane
never moved it) and integration pins another since. A lane that relocked its kit itself is its author's, not judged.
An editable kit (dev-lab's own checkout) has no git commit (PEP 610 ``dir_info``) and is exempt; an absent ref or a
lock pinning no dev-lab is skipped quietly. Cost: three git reads.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Final

from dev_lab.dev import lockpins
from dev_lab.dev.githooks._gitread import git
from dev_lab.dev.lanepolicy import load_policy

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

__all__ = ['KIT', 'kit_behind_integration']

#: The canonical name of the kit whose pin is judged.
KIT: Final = 'dev-lab'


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
    if kit is None:
        return None
    try:
        name = load_policy(root).integration
    except OSError, ValueError, RuntimeError:
        return None
    ref = f'refs/remotes/origin/{name}'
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
        f'(1) merge origin/{name} into the lane (DOWNSTREAM-SYNCS-INTEGRATION); (2) python -m dev_lab.dev.dep '
        f'--bootstrap {root.as_posix()}; (3) retry.'
    )
