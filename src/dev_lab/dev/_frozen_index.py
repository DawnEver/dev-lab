"""How a frozen path is read from the index: a file's blob, a directory's tree, or why it could not be read.

Split from :mod:`dev_lab.dev.frozen`, whose judge reads it: a failed read of a PRESENT path is
:class:`InspectionFailed`, never an absent one (consumer #2048).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from lab_commons.launch import run

from dev_lab.dev._frozen_since import git

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['InspectionFailed', 'index_object']


class InspectionFailed(OSError):
    """A frozen path's object could not be read (git failed on a present path): its state is UNKNOWN, not absent."""


def index_object(root: Path, path: str) -> tuple[str, str] | None:
    """*path*'s ``(kind, id)`` in *root*'s index: a file's blob, a directory's tree; ``None`` when it holds neither."""
    staged = git(root, '-c', 'core.quotepath=off', 'ls-files', '-s', '-z', '--', path).decode('utf-8')
    for entry in filter(None, staged.split('\0')):
        meta, name = entry.split('\t', 1)
        if name == path:
            return 'blob', meta.split()[1]
    if not staged:
        return None
    tree = run(['git', 'write-tree', f'--prefix={path}/'], cwd=root, capture_output=True, check=False, timeout=60)
    if tree.returncode != 0:
        # Staged descendants exist, so the path is PRESENT: a failed inspection is never a deletion (consumer #2048).
        said = tree.stderr.decode('utf-8', 'replace').strip().splitlines()
        msg = f'git write-tree --prefix={path}/ exited {tree.returncode}: {said[0][:200] if said else "no output"}'
        raise InspectionFailed(msg)
    return 'tree', tree.stdout.decode().strip()
