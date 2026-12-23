"""One git config write, safe beside the many sessions that share a repository's ``config``.

A concurrent writer's ``config.lock`` makes ``git config`` exit 255 (measured 2026-12-14, a hook install in a
fresh worktree): the write waits it out, bounded, and a lock still held is a named wall with its door. A git that
does not answer within its bound (:func:`run_git`; live 2026-11-30, a ``git config --worktree`` hung) is one too,
:class:`GitDidNotAnswer`, never an escaping ``TimeoutExpired``.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev._hook_shim import INSTALL_COMMAND

__all__ = ['ConfigWriteError', 'GitDidNotAnswer', 'config_value', 'run_git', 'set_config']

_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 60
#: A write that finds ``config.lock`` held waits this many times this long for the other writer.
_CONFIG_LOCK_TRIES: Final = 20
_CONFIG_LOCK_WAIT_S: Final = 0.25
_sleep = time.sleep


class ConfigWriteError(RuntimeError):
    """A git config write did not land; the message names git's stderr, a held lock, and the door."""


class GitDidNotAnswer(RuntimeError):
    """A git call of the hook install did not answer within its bound; the message names the call and the door."""


def run_git(repo: Path, *args: str, check: bool) -> subprocess.CompletedProcess[str]:
    """``git -C <repo> *args``, its text captured, bounded by :data:`_GIT_TIMEOUT_S`.

    Raises:
        GitDidNotAnswer: git did not answer within the bound (a held lock, a scan, a hung helper).
        subprocess.CalledProcessError: *check* and git exited non-zero.

    """
    try:
        return _door.run(
            [_GIT, '-C', str(repo), *args],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=check,
            timeout=_GIT_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        msg = (
            f'`git {" ".join(args)}` in {repo} did not answer within {_GIT_TIMEOUT_S}s (another git process holding '
            f'the repository, a virus scan, or a hung credential helper). The hooks of {repo} are NOT installed. '
            f'Door: once `git -C {repo} status` answers, re-run `{INSTALL_COMMAND}`'
        )
        raise GitDidNotAnswer(msg) from None


def set_config(repo: Path, *args: str) -> None:
    """Write one git config value, a no-op when it already holds; a held ``config.lock`` is waited out, bounded.

    Many sessions share one repository's ``config``: a concurrent writer's lock makes ``git config`` exit 255
    (measured 2026-12-14). A lock still held after the wait is a named wall, never a silent half-install.
    """
    *scope, key, value = args
    if config_value(repo, *scope, key) == value:
        return
    which = '--absolute-git-dir' if '--worktree' in scope else '--git-common-dir'
    git_dir = run_git(repo, 'rev-parse', '--path-format=absolute', which, check=True).stdout.strip()
    lock = Path(git_dir) / ('config.worktree.lock' if '--worktree' in scope else 'config.lock')
    done = run_git(repo, 'config', *args, check=False)
    for _ in range(_CONFIG_LOCK_TRIES - 1):
        if done.returncode == 0 or 'could not lock' not in done.stderr:
            break
        _sleep(_CONFIG_LOCK_WAIT_S)
        done = run_git(repo, 'config', *args, check=False)
    if done.returncode == 0:
        return
    held = (
        f' {lock} is held (age {time.time() - lock.stat().st_mtime:.0f}s): another git process is writing it, or '
        f'one crashed and left it. If no git process runs, delete {lock};'
        if lock.exists()
        else ''
    )
    msg = (
        f'`git config {" ".join(args)}` in {repo} failed (exit {done.returncode}): {done.stderr.strip()}.'
        f'{held} then re-run `{INSTALL_COMMAND}`. The hooks of {repo} are NOT installed.'
    )
    raise ConfigWriteError(msg)


def config_value(repo: Path, *args: str) -> str | None:
    """The value ``git config --get *args`` reads in *repo*, ``None`` where it is unset."""
    done = run_git(repo, 'config', '--get', *args, check=False)
    return done.stdout.strip() if done.returncode == 0 else None
