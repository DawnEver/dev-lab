"""The tree a checkout's index records, read WITHOUT taking ``index.lock``.

``git write-tree`` is not a read: it writes the index's cache-tree back, so it takes ``index.lock`` and fails
("Unable to create .../index.lock: File exists") whenever anything else holds it -- ``git commit`` itself while a
commit-msg hook runs (``commit -a``, ``-i``, a pathspec), or a concurrent ``git status`` refresh -- and a write-tree
killed by a timeout leaves the lock stale (v1 2026-12-07, a clean merge refused by USER-FROZEN-FILES). Every hook
that needs the tree being committed reads it here instead: the index git is committing (``GIT_INDEX_FILE`` when git
set it, else the checkout's own) is copied to a scratch index inside the git dir and written from the copy, so the
real index and its lock are never touched.
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from lab_commons.launch import run

__all__ = ['IndexTreeError', 'index_file', 'index_tree']

_TIMEOUT_S = 60


class IndexTreeError(RuntimeError):
    """The index could not be read as a tree; the message names the cause and the door."""


def _git(root: Path, *args: str, index: Path | None = None) -> str:
    env = {'GIT_INDEX_FILE': str(index)} if index else None
    done = run(['git', *args], cwd=root, capture_output=True, check=False, timeout=_TIMEOUT_S, env_set=env)
    if done.returncode != 0:
        said = done.stderr.decode('utf-8', 'replace').strip().splitlines()
        msg = f'git {" ".join(args)} exited {done.returncode} in {root}: {said[0][:200] if said else "no output"}'
        raise IndexTreeError(msg)
    return done.stdout.decode('utf-8').strip()


def index_file(root: Path) -> Path:
    """The index git is committing in *root*: ``GIT_INDEX_FILE`` when git set it, else the checkout's.

    ``git rev-parse --git-path index`` resolves ``GIT_INDEX_FILE`` itself (the child inherits the hook's environment),
    so this module reads no environment (ENV-IS-READ-ONCE).
    """
    found = Path(_git(root, 'rev-parse', '--git-path', 'index'))
    return found if found.is_absolute() else root / found


def index_tree(root: Path, prefix: str = '') -> str:
    """The tree id *root*'s index records (under *prefix* when given), written from a scratch copy of the index.

    Raises:
        IndexTreeError: the index could not be copied or written as a tree -- the message names the cause and the door.

    """
    source = index_file(root)
    scratch = source.with_name(f'dev-lab-read-{uuid.uuid4().hex}.index')
    try:
        shutil.copyfile(source, scratch)
    except OSError as error:
        msg = (
            f'the index {source} could not be copied to read its tree ({error}). '
            'Door: check the checkout is a git work tree and the index is readable, then retry the git command.'
        )
        raise IndexTreeError(msg) from error
    try:
        args = ['write-tree', f'--prefix={prefix}/'] if prefix else ['write-tree']
        try:
            return _git(root, *args, index=scratch)
        except IndexTreeError as error:
            msg = (
                f'{error} (read from a scratch copy of {source}, so no index.lock is involved). '
                'Door: an unmerged path makes the index no tree -- resolve and `git add` it, then retry.'
            )
            raise IndexTreeError(msg) from error
    finally:
        scratch.unlink(missing_ok=True)


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)
