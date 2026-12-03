"""DEPLOY-FROM-INTEGRATION: ``deploy-fleet`` ships what origin's integration holds, never a stale local checkout.

THE INCIDENT (2026-12-01). ``deploy-fleet`` renders every remote line from the code of the checkout it runs in, so a
workstation checkout behind ``origin/<integration>`` deployed the fixes it lacked as if they were landed: two failed
redeploys before the checkout was pulled. A venv stamped at other lock inputs ships code its own environment cannot
run either.

So before any account is reached :func:`kit_behind` fetches ``origin/<integration>`` and refuses the run when the
checkout's HEAD lacks that tip or its venv is stale against its lock (:func:`dev_lab.dev.venvfollow.stale`), naming
both doors: pull and sync, or ``--at-integration``, which :func:`at_integration` serves by deploying from a
temporary detached worktree of ``origin/<integration>``, bootstrapped by ``dep``, removed when the run ends.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import lab_commons.launch as _door

from dev_lab.dev import venvfollow
from dev_lab.dev.checkout import git_out
from dev_lab.dev.checkoutfollow import integration
from dev_lab.dev.diskusage import remove_tree
from dev_lab.dev.prcurrent import fetch_ref
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.worktreeplace import home

__all__ = ['AT_INTEGRATION', 'RULE', 'at_integration', 'kit_behind', 'kit_checkout']

RULE = 'DEPLOY-FROM-INTEGRATION'
AT_INTEGRATION = '--at-integration'
Fetch = Callable[[Path, str], str | None]
Integration = Callable[[Path], str | None]


def kit_checkout() -> Path | None:
    """The source checkout this dev-lab runs from (an editable install), else ``None`` (a built kit)."""
    return next((up for up in Path(__file__).resolve().parents if (up / 'uv.lock').is_file()), None)


def kit_behind(
    root: Path,
    *,
    fetch: Fetch = fetch_ref,
    stale: Callable[[Path], str | None] = venvfollow.stale,
    integration_of: Integration = integration,
) -> str:
    """Why *root* cannot be the deploy's source (behind ``origin/<integration>``, a stale venv); ``''`` when it can."""
    if (name := integration_of(root)) is None:
        return f'{RULE}: {root} declares no integration branch, so the deploy cannot be judged current'
    if (why := fetch(root, name)) is not None:
        return f'{RULE}: origin/{name} could not be fetched, so {root} cannot be judged current: {why}'
    tip = (git_out(root, 'rev-parse', '--verify', '--quiet', f'refs/remotes/origin/{name}^{{commit}}') or '').strip()
    head = (git_out(root, 'rev-parse', 'HEAD') or '').strip()
    gaps: list[str] = []
    if not tip or not head or git_out(root, 'merge-base', '--is-ancestor', tip, head) is None:
        gaps.append(f'its HEAD {head[:12] or "?"} lacks origin/{name} {tip[:12] or "?"}')
    if stale(root) is not None:
        gaps.append('its venv is stale against its lock')
    if not gaps:
        return ''
    return (
        f'{RULE}: {root} would deploy what it holds, and {"; ".join(gaps)}. Pull and sync it, then rerun:\n'
        f'git -C {root} pull --ff-only && {sys.executable} -m dev_lab.dev.dep --root {root} --sync\n'
        f'or deploy origin/{name} itself: rerun with {AT_INTEGRATION}'
    )


def at_integration(
    root: Path,
    argv: Sequence[str],
    *,
    say: Callable[[str], None],
    fetch: Fetch = fetch_ref,
    run: Callable[..., Any] = _door.run,
    integration_of: Integration = integration,
) -> int:
    """Deploy ``origin/<integration>`` from a temporary worktree: bootstrap it, run ``deploy-fleet *argv*``, remove."""
    if (name := integration_of(root)) is None:
        say(f'deploy-fleet: refused -- {RULE}: {root} declares no integration branch')
        return 2
    if (why := fetch(root, name)) is not None:
        say(f'deploy-fleet: refused -- {RULE}: origin/{name} could not be fetched: {why}')
        return 2
    common = (git_out(root, 'rev-parse', '--path-format=absolute', '--git-common-dir') or '').strip()
    main = Path(common).parent if common else root
    tree = home(main) / f'deploy-at-integration-{time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())}'
    git = ['git', '-C', str(main)]
    if run([*git, 'worktree', 'add', '--detach', str(tree), f'refs/remotes/origin/{name}'], check=False).returncode:
        say(f'deploy-fleet: refused -- {RULE}: could not add a worktree of origin/{name} at {tree}')
        return 2
    say(f'deploy-fleet: deploying origin/{name} from {tree}')
    try:
        if run([sys.executable, '-m', 'dev_lab.dev.dep', '--bootstrap', str(tree)], check=False).returncode:
            say(f'deploy-fleet: refused -- {RULE}: the worktree of origin/{name} at {tree} did not bootstrap')
            return 2
        python = tree.joinpath(*VENV_LAYOUTS[os.name])
        return run(
            [str(python), '-m', 'dev_lab.dev.hpcaccount', 'deploy-fleet', *argv], cwd=tree, check=False
        ).returncode
    finally:
        _remove(git, tree, say=say, run=run)


def _remove(git: list[str], tree: Path, *, say: Callable[[str], None], run: Callable[..., Any]) -> None:
    r"""Remove the temporary *tree* past MAX_PATH; a tree left behind is reported by name.

    G-DEPLOY-TMP-LONGPATH: on Windows ``git worktree remove`` failed with 'Filename too long' on the tree's deep
    ``.venv`` and left it. Git runs with ``core.longpaths``; what it leaves is removed through the ``\\?\`` path
    (:func:`~dev_lab.dev.diskusage.remove_tree`) and its registration pruned.
    """
    if not run([*git, '-c', 'core.longpaths=true', 'worktree', 'remove', '--force', str(tree)], check=False).returncode:
        return
    try:
        remove_tree(tree)
    except OSError as why:
        say(f'deploy-fleet: {why}')
    run([*git, 'worktree', 'prune'], check=False)
    if tree.exists():
        say(f'deploy-fleet: LEFTOVER -- the temporary worktree {tree} could not be removed; delete it, then '
            f'git -C {git[2]} worktree prune')  # fmt: skip
