"""SPENT LEFTOVERS a seat removes with its tree on the TOOL'S OWN PROOF, never on its say-so (every-wall-teaches).

``worktrees --remove`` refuses a tree holding unlanded work and sends it to the user. Two kinds of leftover are not
work, and the door proves it itself:

* :func:`scratch_proof` -- the tree's only untracked content sits in its scratch directory and every top-level entry
  there passes a PROVABLE discard reason of the scratch door (:data:`PROVABLE`: ``empty``, ``pycache``, ``landed``);
  an entry that passes none is named with its own scratch door, run in that tree.
* :func:`superseded_proof` -- a DETACHED tree's uncommitted tracked edits are an OLDER state of landed work: every
  changed path's working-tree content and index content (as git would store them, its filters applied) is a blob
  that path held at some commit of a holder (the trunk, the integration branch, a session, a task integration
  branch), or the path is deleted (its committed content stays in the HEAD a ref holds). One path that fails names
  the remove refusal; anything not proven stays the user's call.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from lab_commons import launch

from dev_lab.dev._scratch_verdict import DISCARD_DOOR, misfits
from dev_lab.dev.codeplace import PlacementNotDeclared, scratch_placement

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['PROVABLE', 'scratch_proof', 'superseded_proof']

#: The scratch discard reasons whose fit the tool proves from content alone: no file, only caches, only landed copies.
PROVABLE: Final = ('empty', 'pycache', 'landed')
#: The field of a ``--raw`` row naming the path's blob after the commit (``:mode mode old new status``).
_NEW_BLOB: Final = 3
_TASK_HEADS: Final = ('refs/heads/pr/*/integration*', 'refs/remotes/origin/pr/*/integration*')


def _git(tree: Path, *args: str, stdin: str | None = None) -> str | None:
    done = launch.run(
        ['git', '-C', str(tree), *args], input=stdin, capture_output=True, text=True, encoding='utf-8', check=False
    )
    return done.stdout if done.returncode == 0 else None


def scratch_proof(tree: Path, untracked: tuple[str, ...]) -> tuple[bool, str]:
    """Whether *untracked* (tree-relative POSIX paths) is all scratch the tool proves spent; ``(proven, why)``.

    ``(False, '')``: something lies outside scratch, so this proof has nothing to say. ``(False, why)``: an entry
    fits no provable reason, *why* naming each such entry with the scratch door to judge it. ``(True, what)``: every
    entry fits one, *what* naming each with its reason.
    """
    try:
        prefix = scratch_placement(tree).scratch.strip('/') + '/'
    except PlacementNotDeclared:
        return False, ''
    if not untracked or any(not path.startswith(prefix) for path in untracked):
        return False, ''
    entries = sorted({prefix + path.removeprefix(prefix).split('/', 1)[0] for path in untracked})
    fits = {entry: next((r for r in PROVABLE if not misfits(tree / entry, r)), '') for entry in entries}
    if unproven := [entry for entry, reason in fits.items() if not reason]:
        doors = '; '.join(
            f'{entry} (no provable reason fits: {", ".join(misfits(tree / entry, "landed")[:3])}; judge it in the '
            f'tree: {DISCARD_DOOR} {entry} --as <reason>)'
            for entry in unproven
        )
        return False, f'untracked scratch no proof clears -- {doors}'
    return True, ', '.join(f'{entry} ({reason})' for entry, reason in fits.items())


def _holder_refs(tree: Path, holders: tuple[str, ...]) -> tuple[str, ...]:
    listed = _git(tree, 'for-each-ref', '--format=%(refname)', *_TASK_HEADS) or ''
    return (*holders, *listed.split())


def _path_blobs(tree: Path, refs: tuple[str, ...], path: str) -> frozenset[str] | None:
    """Every blob *path* held at a commit reachable from *refs* (merges included); ``None`` when git cannot say."""
    out = _git(tree, 'log', '-m', '--no-renames', '--raw', '--no-abbrev', '--format=', *refs, '--', path)
    if out is None:
        return None
    rows = (row.split() for row in out.splitlines() if row.startswith(':'))
    return frozenset(fields[_NEW_BLOB] for fields in rows if len(fields) > _NEW_BLOB)


def superseded_proof(tree: Path, changed: tuple[str, ...], holders: tuple[str, ...]) -> str:
    """Why *tree*'s tracked edits *changed* are NOT an older state of work on *holders*; ``''`` when every one is.

    Each changed path: absent in the working tree and the index (a deletion loses nothing the held HEAD lacks), or
    its working-tree blob AND its index blob each one *path* held at a commit of a holder.
    """
    refs = _holder_refs(tree, holders)
    if not refs:
        return 'no holder ref to prove the edits against'
    staged = _git(tree, 'ls-files', '--stage', '-z', '--', *changed)
    if staged is None:
        return 'git could not read the index'
    index = {row.split('\t', 1)[1]: row.split()[1] for row in staged.split('\0') if '\t' in row}
    for path in changed:
        present = (tree / path).is_file()
        if not present and path not in index:
            continue
        blobs = _path_blobs(tree, refs, path)
        if blobs is None:
            return f'git could not read the history of {path}'
        work = (_git(tree, 'hash-object', '--', path) or '').strip() if present else ''
        if present and work not in blobs:
            return f'{path}: its working-tree content is in no commit of {", ".join(refs)}'
        if path in index and index[path] not in blobs:
            return f'{path}: its staged content is in no commit of {", ".join(refs)}'
    return ''
