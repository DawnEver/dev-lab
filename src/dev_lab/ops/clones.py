"""THE HOST'S CLONES: one per configured repo under ``[ops] home``, owned by this module for every role.

:func:`sync` makes the clone on first use (no working tree, a detached HEAD so ``integrate promote`` may move the
trunk, pushes through the given credential store), fetches it and points ``origin/HEAD`` at the forge's default
branch. :func:`declared` reads the repo's own lane declaration at :data:`DECLARED_AT` -- the one place the roles learn
the trunk and integration branch names -- and raises :class:`CloneUnusable` naming the remedy when the clone is
missing or its declaration cannot be read. Only the promote role uses them; break-glass reads each declaration from
its forge (:mod:`dev_lab.ops.breakglass`).
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev.lanepolicy import Policy, policy_at
from dev_lab.ops.config import OpsConfig

__all__ = ['DECLARED_AT', 'CloneUnusable', 'declared', 'git', 'read_only_helper', 'sync']

#: The ref every clone resolves its declaration at: the forge's default branch, which carries the repo's table.
DECLARED_AT: Final = 'origin/HEAD'
_GIT: Final = shutil.which('git') or 'git'


class CloneUnusable(RuntimeError):
    """The clone is missing, cannot be fetched, or holds no readable declaration; the message names the remedy."""


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """One git command in *root*, never raising on its exit."""
    return _door.run(
        [_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=False, timeout=600
    )


def read_only_helper(credentials: str) -> str:
    """The ``credential.helper`` answering ``get`` from the store file *credentials* and doing nothing else.

    Git asks every helper to ``store`` after a success and ``erase`` after a refusal; the plain ``store`` helper then
    locks a file beside *credentials*, which the ops user may only read (forge-a1 2026-12-08: ``/etc/promote`` is
    ``root:promote 0750``, and every authenticated git said ``fatal: unable to get credential storage lock``).
    """
    return f'!f() {{ [ "$1" != get ] || git credential-store --file {shlex.quote(credentials)} get; }}; f'


def sync(config: OpsConfig, url: str, *, credentials: str) -> Path:
    """The clone of *url*, made when absent and fetched; raises :class:`CloneUnusable` with git's own words.

    Its ``credential.helper`` is (re)set to :func:`read_only_helper` each time, so a clone made before it reads too.
    """
    root = config.checkout(url)
    helper = read_only_helper(credentials)
    if not root.is_dir():
        config.home.mkdir(parents=True, exist_ok=True)
        done = git(config.home, 'clone', '--no-checkout', '-c', f'credential.helper={helper}', url, str(root))
        if done.returncode != 0:
            msg = f'clone {url}: {done.stderr.strip()}'
            raise CloneUnusable(msg)
        detached = git(root, 'update-ref', '--no-deref', 'HEAD', 'HEAD')
        if detached.returncode != 0:
            msg = f'detach {root}: {detached.stderr.strip()}'
            raise CloneUnusable(msg)
    git(root, 'config', '--replace-all', 'credential.helper', helper)
    fetched = git(root, 'fetch', '--prune', 'origin')
    if fetched.returncode != 0:
        msg = f'fetch {root}: {fetched.stderr.strip()}'
        raise CloneUnusable(msg)
    git(root, 'remote', 'set-head', 'origin', '--auto')
    return root


def declared(config: OpsConfig, url: str) -> tuple[Path, Policy]:
    """The clone of *url* and its declaration at :data:`DECLARED_AT`; raises :class:`CloneUnusable`."""
    root = config.checkout(url)
    if not root.is_dir():
        msg = f'no clone of {url} at {root}: the promote role makes it (python -m dev_lab.ops --config <toml> promote)'
        raise CloneUnusable(msg)
    try:
        return root, policy_at(root, DECLARED_AT)
    except (ValueError, subprocess.CalledProcessError) as unread:
        msg = f'the declaration of {root} at {DECLARED_AT} cannot be read: {unread}'
        raise CloneUnusable(msg) from unread
