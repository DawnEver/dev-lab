"""THE ACCOUNT HALF OF ``hpcaccount archive-clean``: one file, standard library only, streamed to the account.

The data lives on the account, so the account hashes it: the workstation streams THIS FILE on stdin (``python -
<spec>``, :mod:`dev_lab.dev.hpcaccount.archive`) with the sha256 of every object a declared lock of the family
repos names. Nothing is imported from the account's kit, so its version never decides what is kept.

THE RELEASE (user ruling 2026-12-03, option \u7532): Oracle holds lock-named objects only (D332), so a directory is
released for the clean door when EVERY regular file under it either hashes to a sha256 a declared lock names
(published through ``baselines put --lock``) or the caller declared the rest regenerable (``spec['regenerable']``,
its reason). Anything else refuses, naming the unpublished files and both doors. Symlinks are not followed and
other filesystems are not entered; a link or special file holds no data of its own.

Every outcome is the last line, ``ARCHIVE-VERDICT <json>``; a refusal exits 0 with ``ok`` false so its words reach
the caller intact.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = ['DOORS', 'SHOWN', 'VERDICT', 'Refused', 'main', 'release', 'unpublished']

#: The verdict line's head; the rest of the line is JSON.
VERDICT = 'ARCHIVE-VERDICT '
#: How many unpublished files a refusal names before it counts the rest.
SHOWN = 20
#: The two doors that release an unpublished file.
DOORS = (
    'publish each result of record through `python -m dev_lab.dev.baselines put <file> --lock <references.lock> '
    "--kind reference|raw-input ...` in its repo, or declare the rest regenerable with --regenerable '<why>'"
)
_CHUNK = 1 << 20


class Refused(Exception):
    """A release that cannot proceed; the message names why and what to do."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def unpublished(path: Path, locked: set[str]) -> tuple[int, list[str]]:
    """The regular files under *path* (one filesystem, links not followed): how many a lock names, the rest by name."""
    device, published, rest = path.lstat().st_dev, 0, []
    for here, dirs, names in os.walk(path):
        dirs[:] = sorted(d for d in dirs if Path(here, d).lstat().st_dev == device and not Path(here, d).is_symlink())
        for name in sorted(names):
            file = Path(here, name)
            if not stat.S_ISREG(file.lstat().st_mode):
                continue
            if _sha256(file) in locked:
                published += 1
            else:
                rest.append(file.relative_to(path).as_posix())
    return published, rest


def _source(spec: dict[str, Any]) -> Path:
    path = Path.home() / spec['path']
    if not path.is_dir():
        msg = f'{path} is not a directory on this account'
        raise Refused(msg)
    return path


def release(spec: dict[str, Any], say: Callable[[str], None]) -> dict[str, object]:
    """The clean door's precondition: every file named by a lock, or the rest declared regenerable."""
    path = _source(spec)
    why = str(spec.get('regenerable') or '')
    published, rest = unpublished(path, set(spec['locked']))
    if rest and not why:
        shown = ', '.join(rest[:SHOWN]) + (f' and {len(rest) - SHOWN} more' if len(rest) > SHOWN else '')
        msg = f'{len(rest)} file(s) under {path} are named by no declared lock: {shown} -- {DOORS}'
        raise Refused(msg)
    said = f', {len(rest)} declared regenerable ({why})' if rest else ''
    say(f'release: {path}: {published} file(s) named by a declared lock{said}')
    return {
        'ok': True, 'verdict': 'released', 'source': str(path), 'parent': str(path.parent), 'name': path.name,
        'published': published, 'regenerable': len(rest),
    }  # fmt: skip


def main(argv: list[str]) -> int:
    """Run the release; the verdict is the last line."""
    spec = json.loads(argv[0])

    def say(line: str) -> None:
        sys.stdout.write(line + '\n')
        sys.stdout.flush()

    try:
        verdict = release(spec, say)
    except (Refused, OSError) as refused:
        verdict = {'ok': False, 'verdict': 'refused', 'why': str(refused)}
    say(VERDICT + json.dumps(verdict))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
