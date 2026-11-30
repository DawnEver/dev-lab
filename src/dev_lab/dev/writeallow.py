"""The ``[writeroots] allow`` SPELLING judge: which entries no machine may allow, and the door to declare one.

Split out of :mod:`dev_lab.dev.writeroots` (the module-size band); judged on spelling alone, so ``configcheck`` runs it
on any OS. :mod:`dev_lab.dev.writeroots` expands the admitted entries into roots.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final, cast

__all__ = ['ALLOW_TOKENS', 'DOOR', 'allow_defects']

#: The tokens an ``allow`` entry may name instead of a path, each with what it stands for.
ALLOW_TOKENS: Final[Mapping[str, str]] = {
    '{repos}': "every family checkout the machine file's [repos] maps (its .claude/worktrees inside it)",
    '{lab_root}': "an HPC account's declared root (LAB_ROOT, which its deploy sets)",
}
#: Path segments no allowed root may be or lie under, each with its reason.
_NEVER_SEGMENTS: Final[Mapping[str, str]] = {
    'tmp': 'a temp dir is shared with every program on the machine',
    'temp': 'a temp dir is shared with every program on the machine',
    'src': 'a checkout under src is an abandoned old version (user ruling 2026-11-06)',
}
_ABSOLUTE: Final = re.compile(r'^(?:[A-Za-z]:/|/|~)')
_DRIVE_ROOT: Final = re.compile(r'^(?:[A-Za-z]:|/[A-Za-z]?|)$')
_HOME: Final = re.compile(r'^(?:~|[A-Za-z]:/Users/[^/]+|/home/[^/]+|/Users/[^/]+|/gpfs\d*/home/[^/]+)$', re.IGNORECASE)
DOOR: Final = (
    'declare it in the config source -- hosts/<machine>.toml [writeroots] allow, through its pull request -- then '
    'python -m dev_lab.dev.devhost render --host <machine> --from <clone> --write'
)


def allow_defects(entries: object) -> list[str]:
    """Why each ``[writeroots] allow`` entry is refused, judged on its SPELLING (``configcheck`` runs on any OS).

    Refused: a non-list, a non-string, a relative path, an unknown token, a drive root, the home itself, and anything
    at or under a ``tmp``/``temp``/``src`` segment or a OneDrive folder.
    """
    if not isinstance(entries, list):
        return [f'[writeroots] allow is {entries!r}; it must be a list of absolute paths or {sorted(ALLOW_TOKENS)}']
    found: list[str] = []
    for entry in cast('list[object]', entries):
        if not isinstance(entry, str) or not entry.strip():
            found.append(f'[writeroots] allow entry {entry!r} must be a non-empty string')
            continue
        if entry.startswith('{'):
            if entry not in ALLOW_TOKENS:
                found.append(f'[writeroots] allow entry {entry!r} is no token; the tokens are {sorted(ALLOW_TOKENS)}')
        elif never := _never(entry):
            found.append(f'[writeroots] allow entry {entry!r} is refused: {never}')
    return found


def _never(entry: str) -> str | None:
    """Why the path *entry* can never be a writable root, or ``None``."""
    spelled = entry.replace('\\', '/').rstrip('/')
    segments = [one.casefold() for one in spelled.split('/')]
    if not _ABSOLUTE.match(entry.replace('\\', '/')):
        return 'it is not an absolute path'
    if _DRIVE_ROOT.match(spelled):
        return 'it is a drive root'
    if _HOME.match(spelled):
        return 'it is the home itself'
    if any(one.startswith('onedrive') for one in segments):
        return 'OneDrive is a synced folder with a live human session on the other end'
    return next((why for one in segments if (why := _NEVER_SEGMENTS.get(one))), None)
