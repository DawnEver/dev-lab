"""A queued PR head catches up with integration before its merge: integration merged in when clean, then pushed.

v1 D394: each break-glass landing moved integration, so the next queued PR conflicted with it and waited for a hand
sync. ``forge pr breakglass N1 N2 ... --queue`` (:func:`dev_lab.dev.forgebreakglass.merge_main`) runs
:func:`catch_up` on each head right before its merge, after a fresh fetch:

* a head already holding ``origin/<integration>`` is merged as it is;
* else git's own three-way merge of the head and integration (``git merge-tree --write-tree``, no checkout touched)
  is committed onto the head (parents: head, integration) and pushed, when it is clean or every conflicted path is
  a ONE-SOURCE file -- a lock (``*.lock``: ``uv.lock``, ``Cargo.lock``, ``references.lock``, ``baselines.lock``) or
  a pattern the caller adds (``--one-source``, e.g. a generated type record). Such a file is regenerated from one
  source, so integration's side is taken whole and the commit declares each as ``<path>: one-source -- ...``
  (:mod:`dev_lab.dev.mergeresolution`); a head that declares a dependency change and so loses its own lock to the
  merge is relocked on the merge commit by the family relock door (:func:`relock_merge`) -- a lock difference or lag
  alone is never a reason to send a PR back (D452, dev-lab #1372);
* a conflict on any other path is a real code conflict: nothing is committed or pushed, and the queue stops naming
  the PR and its paths (:data:`STOPS_ON_A_CODE_CONFLICT`), its door a hand ``forge sync`` on that head.

The push publishes the local branch of the head's own name (``PUBLISH-IS-THE-LOCAL-REF``): it is moved to the new
commit -- through a fast-forward of the worktree that has it checked out, refused by name when that worktree is dirty
-- and refused by name when it holds commits origin's head lacks.

:func:`fold` is the same merge without a head to publish: *head* folded onto any commit, committed by plumbing alone
(``git merge-tree --write-tree`` then ``git commit-tree``, no checkout, no hook), so ``forge land --batch`` builds the
combined tree of several PRs on the integration tip (:mod:`dev_lab.dev.forgeland`).
"""

from __future__ import annotations

import fnmatch
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev import harness
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.labsession import trailers
from dev_lab.dev.lockcheck import LOCK
from dev_lab.dev.netverb import run_network_verb
from dev_lab.dev.prcurrent import declares
from dev_lab.dev.relock import IN_HOUSE, SCOPE, TITLE, RelockFailed, door_upgrade, siblings
from dev_lab.dev.throwawaytree import CheckoutFailed, detached_worktree

__all__ = [
    'ONE_SOURCE',
    'STOPS_ON_A_CODE_CONFLICT',
    'CatchUp',
    'CatchUpError',
    'catch_up',
    'fold',
    'push_head',
    'relock_merge',
]

#: The files regenerated from one source: a conflict on one takes integration's side whole.
ONE_SOURCE: Final = ('*.lock',)
#: The rule a queue stop is recorded as: a real code conflict needs its owner's resolution.
STOPS_ON_A_CODE_CONFLICT: Final = 'QUEUE-STOPS-ON-A-CODE-CONFLICT'

_GIT: Final = shutil.which('git') or 'git'
_GIT_TIMEOUT_S: Final = 120
_CONFLICTS_EXIT: Final = 1

#: Publishes local branch *branch*, moved from *old* to *new*, to origin (:func:`push_head`).
Push = Callable[[Path, str, str, str], None]
#: Relocks commit *sha* after its head's declared dependency change: the commit carrying the new lock, or *sha*.
Relock = Callable[[Path, str], str]


class CatchUpError(RuntimeError):
    """The head cannot be caught up for a reason other than a conflict; the message names the cause and door."""


@dataclass(frozen=True)
class CatchUp:
    """What :func:`catch_up` did to one head."""

    #: The head to merge: the new merge commit, or the unchanged head.
    sha: str
    #: The paths of a REAL code conflict; non-empty means nothing was committed and the queue stops.
    conflicts: tuple[str, ...] = ()
    #: The one-source paths resolved to integration's side.
    taken: tuple[str, ...] = ()


def _git(root: Path, *args: str, stdin: str | None = None, env: dict[str, str] | None = None) -> str:
    done = _door.run(
        [_GIT, '-C', str(root), *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='surrogateescape',
        check=False,
        timeout=_GIT_TIMEOUT_S,
        env=env,
    )
    if done.returncode:
        msg = f'git {args[0]} failed: {done.stderr.strip()}'
        raise CatchUpError(msg)
    return done.stdout


def _one_source(path: str, patterns: Sequence[str]) -> bool:
    name = PurePosixPath(path).name
    return any(fnmatch.fnmatchcase(path, glob) or fnmatch.fnmatchcase(name, glob) for glob in patterns)


def _merge_tree(root: Path, head: str, base: str) -> tuple[str, tuple[str, ...]]:
    """Git's three-way merge of *head* and *base*: its tree and the conflicted paths (none when clean)."""
    done = _door.run(
        [_GIT, '-C', str(root), 'merge-tree', '--write-tree', '--name-only', '--no-messages', '-z', head, base],
        capture_output=True,
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    if done.returncode not in {0, _CONFLICTS_EXIT}:
        msg = f'git merge-tree failed: {done.stderr.decode("utf-8", "replace").strip()}'
        raise CatchUpError(msg)
    tree, *names = done.stdout.decode('utf-8', 'surrogateescape').split('\0')
    return tree.strip(), tuple(dict.fromkeys(name for name in names if name))


def _take(root: Path, tree: str, base: str, paths: Sequence[str]) -> str:
    """*tree* with each of *paths* as *base* holds it (absent there: removed), through a scratch index."""
    index = Path(_git(root, 'rev-parse', '--git-path', 'catchup.index').strip())
    index = index if index.is_absolute() else root / index
    env = harness.child_env({'GIT_INDEX_FILE': str(index)})
    try:
        _git(root, 'read-tree', tree, env=env)
        for path in paths:
            entry = _git(root, 'ls-tree', '-z', base, '--', path).rstrip('\0')
            if entry:
                meta, _ = entry.split('\t', 1)
                mode, _, blob = meta.split()
                _git(root, 'update-index', '--add', '--cacheinfo', f'{mode},{blob},{path}', env=env)
            else:
                _git(root, 'update-index', '--force-remove', '--', path, env=env)
        return _git(root, 'write-tree', env=env).strip()
    finally:
        index.unlink(missing_ok=True)


def _resolved(
    root: Path, head: str, base: str, one_source: Sequence[str]
) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """The merge of *head* and *base*: its tree (one-source paths as *base* has them), those paths, real conflicts."""
    tree, conflicted = _merge_tree(root, head, base)
    if real := tuple(path for path in conflicted if not _one_source(path, one_source)):
        return tree, conflicted, real
    return (_take(root, tree, base, conflicted) if conflicted else tree), conflicted, ()


def fold(root: Path, onto: str, head: str, *, one_source: Sequence[str] = ONE_SOURCE) -> CatchUp:
    """*head* merged onto commit *onto* by plumbing alone: a new commit (parents *onto*, *head*), nothing pushed.

    One-source files take *onto*'s side, as :func:`catch_up` takes integration's; a real code conflict commits nothing
    and is returned. RAISES :class:`CatchUpError` when git cannot merge the two at all.
    """
    tree, conflicted, real = _resolved(root, head, onto, one_source)
    if real:
        return CatchUp(onto, conflicts=real)
    declared = [f"{path}: one-source -- {onto[:12]}'s side whole" for path in conflicted]
    message = '\n'.join((f'chore(merge): fold {head[:12]} onto {onto[:12]}', '', *declared)).rstrip() + '\n'
    sha = _git(root, 'commit-tree', tree, '-p', onto, '-p', head, '-F', '-', stdin=message).strip()
    return CatchUp(sha, taken=conflicted)


def _checkout_of(root: Path, ref: str) -> Path | None:
    """The worktree that has *ref* checked out, or None."""
    path = None
    for line in _git(root, 'worktree', 'list', '--porcelain').splitlines():
        if line.startswith('worktree '):
            path = Path(line.removeprefix('worktree '))
        elif line == f'branch {ref}':
            return path
    return None


def push_head(root: Path, branch: str, old: str, new: str) -> None:
    """Publish *new* as *branch*: the local branch of that name moved from *old* (origin's head) to it, then pushed.

    When a worktree has *branch* checked out, that checkout is fast-forwarded to *new* (``git merge --ff-only``) so
    ref and files move together; refused, naming the worktree, when it is dirty. Refused by name when the local
    branch holds commits *old* lacks (they would be published unasked) -- unless they are only merges adding
    nothing *new* lacks (:func:`_only_redundant_merges`, an earlier catch-up whose push never happened): then the
    local branch is moved to *new* all the same (``git reset --keep`` in a clean checkout), dropping only those
    merges. The push is always the local branch as itself, never a bare sha (``PUBLISH-IS-THE-LOCAL-REF``).
    """
    ref = f'refs/heads/{branch}'
    checkout = _checkout_of(root, ref)
    held = _door.run(
        [_GIT, '-C', str(root), 'rev-parse', '-q', '--verify', f'{ref}^{{commit}}'],
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
        timeout=_GIT_TIMEOUT_S,
    ).stdout.strip()
    ahead = bool(
        held
        and held != old
        and _door.run(
            [_GIT, '-C', str(root), 'merge-base', '--is-ancestor', held, old], check=False, timeout=_GIT_TIMEOUT_S
        ).returncode
    )
    if ahead and not _only_redundant_merges(root, held, old, new):
        msg = f'the local {branch} holds commits origin lacks; door: push or drop them, then re-queue'
        raise CatchUpError(msg)
    if checkout is None:
        _git(root, 'update-ref', ref, new)
    elif _git(checkout, 'status', '--porcelain', '--untracked-files=no').strip():
        msg = (
            f'{branch} is checked out in the dirty worktree {checkout}; door: commit or drop its changes, then re-queue'
        )
        raise CatchUpError(msg)
    else:
        _git(checkout, *(('reset', '--keep', '--quiet') if ahead else ('merge', '--ff-only', '--quiet')), new)
    _publish(root, ref)


def _only_redundant_merges(root: Path, held: str, old: str, new: str) -> bool:
    """Whether what *held* has beyond *old* is only merges: no non-merge commit outside *old* and *new*.

    *new* holds *old* and the integration head, so an unpushed catch-up merge of integration passes and any real
    local-only commit fails.
    """
    return not _git(root, 'rev-list', '--no-merges', held, f'^{old}', f'^{new}').strip()


def _publish(root: Path, ref: str) -> None:
    """Push the local branch *ref* as itself; RAISES :class:`CatchUpError` with the network door's remedy."""
    report = run_network_verb([_GIT, 'push', '--quiet', 'origin', f'{ref}:{ref}'], cwd=root)
    if not report.ok:
        raise CatchUpError(report.remedy)


def _message(branch: str, integration: str, taken: Sequence[str]) -> str:
    """The catch-up merge's message: its subject, each one-source path declared, the session trailers."""
    declared = [f"{path}: one-source -- regenerated from one source, {integration}'s side whole" for path in taken]
    parts = [f'chore(merge): {integration} into {branch}', '\n'.join(declared), '\n'.join(trailers())]
    return '\n\n'.join(part for part in parts if part) + '\n'


def _lock_of(root: Path, rev: str) -> str:
    """The blob *rev* holds as its lock; ``''`` when it holds none."""
    try:
        return _git(root, 'rev-parse', '--quiet', '--verify', f'{rev}:{LOCK}').strip()
    except CatchUpError:
        return ''


def relock_merge(root: Path, sha: str) -> str:
    """The family relock door (:func:`dev_lab.dev.relock.door_upgrade`) on *sha*, moving only in-house siblings.

    Returns the commit carrying the rewritten lock on top of *sha*, or *sha* when the lock did not move. RAISES
    :class:`CatchUpError` naming the door when the relock cannot run.
    """
    door = '; door: `python -m dev_lab.dev.dep --lock-upgrade` on the head, commit the lock, re-queue'
    try:
        with detached_worktree(root, sha) as tree:
            failed = door_upgrade(tree, sorted(siblings(tree)))
            moved = not failed and bool(_git(tree, 'status', '--porcelain', '--', LOCK).strip())
            written = ''
            if moved:
                _git(tree, 'add', '--', LOCK)
                written = _git(tree, 'write-tree').strip()
    except (RelockFailed, CheckoutFailed, CatchUpError) as unrun:
        msg = f'{unrun}{door}'
        raise CatchUpError(msg) from unrun
    if failed:
        msg = f'the relock door failed on {sha[:12]} (exit {failed}){door}'
        raise CatchUpError(msg)
    if not moved:
        return sha
    message = '\n\n'.join(part for part in (TITLE, f'{SCOPE}: {IN_HOUSE}', '\n'.join(trailers())) if part) + '\n'
    return _git(root, 'commit-tree', written, '-p', sha, '-F', '-', stdin=message).strip()


def catch_up(
    root: Path,
    branch: str,
    head: str,
    integration: str,
    *,
    one_source: Sequence[str] = ONE_SOURCE,
    fetch: Callable[[Path], None] = fetch_origin,
    push: Push = push_head,
    relock: Relock = relock_merge,
) -> CatchUp:
    """Merge ``origin/<integration>`` into PR head *branch* at *head* when clean, then push it.

    One-source files take integration's side; a real code conflict commits nothing and is returned (module docstring).
    When the merge's lock is not the head's own and the head declares a dependency change
    (:func:`dev_lab.dev.prcurrent.declares`), the merge is relocked through *relock*: the dependency is never dropped.
    """
    fetch(root)
    base = _git(root, 'rev-parse', '--verify', f'refs/remotes/origin/{integration}^{{commit}}').strip()
    if not _door.run(
        [_GIT, '-C', str(root), 'merge-base', '--is-ancestor', base, head], check=False, timeout=_GIT_TIMEOUT_S
    ).returncode:
        return CatchUp(head)
    tree, conflicted, real = _resolved(root, head, base, one_source)
    if real:
        return CatchUp(head, conflicts=real)
    message = _message(branch, integration, conflicted)
    sha = _git(root, 'commit-tree', tree, '-p', head, '-p', base, '-F', '-', stdin=message).strip()
    if _lock_of(root, sha) != _lock_of(root, head) and declares(root, head, base):
        sha = relock(root, sha)
    push(root, branch, head, sha)
    return CatchUp(sha, taken=conflicted)


# ORIGINAL: 2026-12-01, a queued break-glass head catches up with integration first (D394)
__provenance__ = ('original',)
