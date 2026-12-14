"""One git config write, safe beside the many sessions that share a repository's ``config``.

A concurrent writer's ``config.lock`` makes ``git config`` exit 255 (measured 2026-12-14, a hook install in a
fresh worktree): the write waits it out, bounded, and a lock still held is a named wall with its door.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev._hook_shim import INSTALL_COMMAND

__all__ = ['ConfigWriteError', 'config_value', 'set_config']

_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 60
#: A write that finds ``config.lock`` held waits this many times this long for the other writer.
_CONFIG_LOCK_TRIES: Final = 20
_CONFIG_LOCK_WAIT_S: Final = 0.25
_sleep = time.sleep


class ConfigWriteError(RuntimeError):
    """A git config write did not land; the message names git's stderr, a held lock, and the door."""


def set_config(repo: Path, *args: str) -> None:
    """Write one git config value, a no-op when it already holds; a held ``config.lock`` is waited out, bounded.

    Many sessions share one repository's ``config``: a concurrent writer's lock makes ``git config`` exit 255
    (measured 2026-12-14). A lock still held after the wait is a named wall, never a silent half-install.
    """
    *scope, key, value = args
    if config_value(repo, *scope, key) == value:
        return
    which = '--absolute-git-dir' if '--worktree' in scope else '--git-common-dir'
    git_dir = _door.run(
        [_GIT, '-C', str(repo), 'rev-parse', '--path-format=absolute', which],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=True,
        timeout=_GIT_TIMEOUT_S,
    ).stdout.strip()
    lock = Path(git_dir) / ('config.worktree.lock' if '--worktree' in scope else 'config.lock')
    for _ in range(_CONFIG_LOCK_TRIES):
        done = _door.run(
            [_GIT, '-C', str(repo), 'config', *args],
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=False,
            timeout=_GIT_TIMEOUT_S,
        )
        if done.returncode == 0:
            return
        if 'could not lock' not in done.stderr:
            break
        _sleep(_CONFIG_LOCK_WAIT_S)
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
    done = _door.run(
        [_GIT, '-C', str(repo), 'config', '--get', *args],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    return done.stdout.strip() if done.returncode == 0 else None
