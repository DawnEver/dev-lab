"""A PUSH THAT TIMED OUT, of :mod:`dev_lab.dev.netverb`: what it carried, and the chunks that land it.

Measured 2026-12-05: an aggregate branch of 73+ commits against a slow Gitea (7-13 s per git op) exhausted every
bounded attempt with exit 124 and no git diagnostic -- the wall killed git before it said anything. A push's cost is
the range the remote lacks, so this reads that range (:func:`scope`), names it with the bound it ran past, and lands
a range over :data:`CHUNK_COMMITS` commits in first-parent steps (:func:`chunks`), each a push of an intermediate
commit to the same branch, before the original push itself.
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

__all__: Final = ('CHUNK_COMMITS', 'Push', 'chunks', 'parse', 'scope')

#: A timed-out push whose range exceeds this many commits is retried in first-parent chunks of this many.
CHUNK_COMMITS: Final = 20

_GIT: Final = shutil.which('git') or 'git'


@dataclass(frozen=True, slots=True)
class Push:
    """One ``git push <remote> <src>:<dst>`` read off a command: its repository, remote, source and branch ref."""

    repo: Path
    remote: str
    src: str
    dst: str


def parse(command: Sequence[str], cwd: Path) -> Push | None:
    """The single-refspec push *command* is, or ``None`` (another verb, a flag-laden or multi-ref push).

    ``-C <path>`` names the repository; a bare ``<branch>`` refspec pushes the local branch to its namesake.
    """
    words = list(command)
    repo = cwd
    if words[1:2] == ['-C'] and len(words) > 2:  # noqa: PLR2004 -- `git -C <path>`
        repo, words = cwd / words[2], [words[0], *words[3:]]
    if words[1:2] != ['push']:
        return None
    rest = words[2:]
    if len(rest) != 2 or any(w.startswith('-') for w in rest):  # noqa: PLR2004 -- exactly <remote> <refspec>
        return None
    remote, refspec = rest
    src, sep, dst = refspec.removeprefix('+').partition(':')
    dst = dst if sep else src
    if not src or not dst:
        return None
    return Push(repo, remote, src, dst if dst.startswith('refs/') else f'refs/heads/{dst}')


def _git(repo: Path, *argv: str) -> str | None:
    done = _door.run([_GIT, '-C', str(repo), *argv], capture_output=True, text=True, encoding='utf-8',
                     errors='replace', check=False)  # fmt: skip
    return done.stdout.strip() if done.returncode == 0 else None


def _missing(push: Push) -> list[str]:
    """The first-parent commits of *push*'s source the remote's tracking refs lack, oldest first."""
    out = _git(push.repo, 'rev-list', '--first-parent', '--reverse', push.src, '--not', f'--remotes={push.remote}')
    return out.split() if out else []


def scope(push: Push) -> str:
    """A phrase naming what *push* carries: commits and objects the remote lacks, read locally."""
    commits = _git(push.repo, 'rev-list', '--count', push.src, '--not', f'--remotes={push.remote}')
    objects = _git(push.repo, 'rev-list', '--objects', '--count', push.src, '--not', f'--remotes={push.remote}')
    if commits is None:
        return f'{push.src} (its range could not be read)'
    return f'{push.src} carrying {commits} commit(s) and {objects or "?"} object(s) {push.remote} lacks'


def chunks(push: Push, size: int = CHUNK_COMMITS) -> list[str]:
    """The intermediate first-parent commits to push first, every *size*-th of the missing range; ``[]`` when small.

    The last missing commit is the original push's own, so it is never a chunk.
    """
    missing = _missing(push)
    return missing[size - 1 : -1 : size] if len(missing) > size else []
