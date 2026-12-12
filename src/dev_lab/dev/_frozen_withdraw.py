"""``frozen withdraw <file>``: drop one file's entry from the draft record, re-pinning the rest -- all or nothing.

A draft record holds every file drafted for one consent request and the freeze file pinning them. Withdrawing one
rebuilds the record from the root's own freeze file by re-pinning each remaining file's drafted bytes, IN MEMORY,
and replaces the stored record in one write only once every re-pin succeeded: a re-pin that fails (a remaining
file's row is no longer drafted whole, say) leaves the old record exactly as it was, never a half-withdrawn one.
The tracked files and every receipt stay untouched.
"""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['withdraw']


def withdraw(root: Path, path: str) -> str:
    """Remove *path*'s entry from *root*'s draft record and re-pin the remaining drafts; what it removed.

    Raises ValueError naming the drafted files when *path* has no entry, and lets a failing re-pin's error through
    with the stored record unchanged.
    """
    from dev_lab.dev import frozen  # noqa: PLC0415 -- the freeze module imports this one

    path = path.replace('\\', '/').strip('/')
    draft = frozen.drafted(root)
    files: dict[str, str] = draft['files'] if draft else {}
    if path not in files:
        msg = f'{path} has no draft entry; drafted: {", ".join(sorted(files)) or "nothing"}'
        raise ValueError(msg)
    kept = {p: d for p, d in sorted(files.items()) if p != path}
    text = frozen._root_freeze(root) or frozen.FIRST_FREEZE  # noqa: SLF001 -- the owner's draft internals
    for name, data in kept.items():
        text = frozen._pin(root, text, name, base64.b64decode(data))[0]  # noqa: SLF001
    if kept:
        frozen._store(root, {'files': kept, 'freeze': text})  # noqa: SLF001
    else:
        frozen._drop(root, frozen.DRAFT_NAME)  # noqa: SLF001
    left = ', '.join(kept) or 'nothing (the draft record is removed)'
    return f'withdrew the draft of {path}; still drafted: {left}'
