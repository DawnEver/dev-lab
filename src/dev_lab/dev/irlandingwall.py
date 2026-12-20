"""IR-VERSION-HAND-EDITED: a head that edits the IR version file does not land (user rulings D220, D221).

The version is derived at landing (:mod:`dev_lab.dev.irstamp`); a branch carries no version edit. The landing gate
(:func:`dev_lab.dev.forgelanding.landing_walls`) asks :func:`hand_edit_walls` at the merge decision; break-glass
waives it with every gate but a security finding (user ruling D172), and the promote replay still judges the span.
The edit is judged against the head's merge base with its PR base (so a sync bringing integration's stamps is no
edit), and only where that merge base declares a
``version_file`` -- the change introducing the file is the migration itself, not a hand edit -- and a head declaring
a catch-up (``IR-Schema-Settles``, :func:`dev_lab.dev.irstamp.catch_up`) is no hand edit: the promote replay judges it.
"""

from __future__ import annotations

import shutil
import tomllib
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev._ir_version_file import KEY
from dev_lab.dev.forgegates import Wall
from dev_lab.dev.irstamp import declared_settles

if TYPE_CHECKING:
    from pathlib import Path

    from dev_lab.dev.forgework import PullRequest

__all__ = ['HAND_EDITED', 'hand_edit_walls']

HAND_EDITED: Final = 'IR-VERSION-HAND-EDITED'
_GIT: Final = shutil.which('git') or 'git'


def _git(root: Path, *args: str) -> tuple[int, str]:
    done = _door.run([_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8',
                     errors='replace', check=False, timeout=60)  # fmt: skip
    return done.returncode, done.stdout


def _version_file(root: Path, commit: str) -> str:
    code, text = _git(root, 'show', f'{commit}:pyproject.toml')
    try:
        table = tomllib.loads(text) if code == 0 else {}
    except tomllib.TOMLDecodeError:
        return ''
    found = table.get('tool', {}).get('dev_lab', {}).get('ir_schema', {}).get(KEY, '')
    return found if isinstance(found, str) else ''


def hand_edit_walls(root: Path, pull: PullRequest, head: str = '') -> list[Wall]:
    """:data:`HAND_EDITED` when *pull*'s head (*head*: an ``--at`` sha) changes the declared version file."""
    head = head or pull.head_sha
    code, since = _git(root, 'merge-base', f'origin/{pull.base}', head)
    path = _version_file(root, since.strip()) if code == 0 else ''
    if not path or _git(root, 'diff', '--quiet', since.strip(), head, '--', path)[0] == 0:
        return []
    if declared_settles(root, since.strip(), head):
        return []
    return [Wall(
        HAND_EDITED,
        f'#{pull.number} head {head[:12]} edits {path}, which only a landing writes: the IR version is derived from '
        f'the change at landing (D220), never declared by a branch',
        f'restore it (git checkout {since.strip()[:12]} -- {path}), commit, push; the landing stamps the version. A '
        f'MAJOR step is the one hand-declared opt-in: a commit trailer `IR-Schema-Major: <reason>` (D221)',
    )]  # fmt: skip


# ORIGINAL: 2026-12-13, D220/D221: the landing wall refusing a hand edit of the derived IR version
__provenance__ = ('original',)
