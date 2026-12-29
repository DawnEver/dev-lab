"""``frozen withdraw <file>``: drop one file's entry from the draft record, re-pinning the rest -- all or nothing.

A draft record holds every file drafted for one consent request and the freeze file pinning them. Withdrawing one
rebuilds the record from the root's own freeze file by re-pinning each remaining file's drafted bytes, IN MEMORY,
and replaces the stored record in one write only once every re-pin succeeded: a re-pin that fails (a remaining
file's row is no longer drafted whole, say) leaves the old record exactly as it was, never a half-withdrawn one.
The tracked files and every receipt stay untouched. :mod:`dev_lab.dev.frozen` owns the record and hands in its
draft operations (:class:`Drafting`), as it hands :mod:`dev_lab.dev._frozen_resolve` its file names.
"""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Any, NamedTuple

from dev_lab.dev._frozen_apply import base_of

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

__all__ = ['Drafting', 'withdraw']


class Drafting(NamedTuple):
    """What :mod:`dev_lab.dev.frozen` owns and hands in: read, base, re-pin, store and drop the draft record."""

    drafted: Callable[[Path], dict[str, Any] | None]
    base: Callable[[Path], str]
    pin: Callable[[Path, str, str, bytes | None], tuple[str, str, str | None]]
    store: Callable[[Path, dict[str, Any]], Path]
    drop: Callable[[Path], None]


def withdraw(drafting: Drafting, root: Path, path: str) -> str:
    """Remove *path*'s entry from *root*'s draft record and re-pin the remaining drafts; what it removed.

    Raises ValueError naming the drafted files when *path* has no entry, and lets a failing re-pin's error through
    with the stored record unchanged.
    """
    path = path.replace('\\', '/').strip('/')
    draft = drafting.drafted(root)
    files: dict[str, str | None] = draft['files'] if draft else {}
    if path not in files:
        msg = f'{path} has no draft entry; drafted: {", ".join(sorted(files)) or "nothing"}'
        raise ValueError(msg)
    kept = {p: d for p, d in sorted(files.items()) if p != path}
    text = base = drafting.base(root)
    for name, data in kept.items():
        text = drafting.pin(root, text, name, None if data is None else base64.b64decode(data))[0]
    if kept:  # each kept row is re-pinned from the root's pin: that pin is its new base
        bases = dict(base_of(base, name) for name in kept)
        drafting.store(root, {'files': kept, 'freeze': text, 'bases': bases})
    else:
        drafting.drop(root)
    left = ', '.join(kept) or 'nothing (the draft record is removed)'
    return f'withdrew the draft of {path}; still drafted: {left}'
