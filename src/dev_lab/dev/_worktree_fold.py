"""THE FOLD DOOR: a side tree's uncommitted tracked work enters the lane that receives it, its provenance recorded.

``worktrees --fold NAME`` runs from the RECEIVING lane: it applies side tree NAME's full tracked diff against its
HEAD (``git apply -3 --index``) and commits it with the trailer ``Folds: <side branch> <sha256 of that diff>``
(:data:`dev_lab.dev._worktree_spent.FOLDS`). A conflict is left in the lane for the agent to resolve; the line
names the trailer its commit carries. :func:`dev_lab.dev._worktree_spent.spent` then takes the side tree as spent
on that exact identity, whatever the holder did to the lines afterwards; an edit after the fold changes the hash.

``--fold NAME --record`` (work folded by hand before the door existed): the side's edits become a commit of their own
(:func:`_kept`) and the lane takes it by a merge that changes none of its files (``-s ours``), carrying the trailer.
THE EDITS STAY IN THE HISTORY, since a path another commit merely touched proves nothing: on a trunk that moves by
hundreds of files a day an edit nobody folded looks folded (review of #2236, 2026-12-23), and a saved patch is no way
out (NO-BACKUP-COPIES). A path neither proven held (:func:`dev_lab.dev._worktree_spent.superseded_proof`) nor touched
by a holder commit since the side's base is still refused by name: that work is not folded at all.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from lab_commons import launch
from lab_commons.temp import TEMP_PREFIX

from dev_lab.dev._worktree_spent import FOLDS, diff_hash, holder_refs, superseded_proof, tracked_diff
from dev_lab.dev.harness import child_env
from dev_lab.dev.reclaim import blockers

__all__ = ['fold']


def _git(cwd: Path, *args: str, stdin: bytes | None = None, index: Path | None = None) -> tuple[int, str]:
    env = None if index is None else child_env({'GIT_INDEX_FILE': str(index)})
    done = launch.run(['git', '-C', str(cwd), *args], input=stdin, capture_output=True, check=False, env=env)
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace').strip()


def _unheld(tree: Path, lane_head: str, since: str, changed: tuple[str, ...]) -> list[str]:
    """The changed paths neither proven held nor touched by a holder commit (or the lane) since *since*."""
    holders = (lane_head,)
    refs = holder_refs(tree, holders)
    left: list[str] = []
    for path in changed:
        if not superseded_proof(tree, (path,), holders, since=since):
            continue
        code, touched = _git(tree, 'log', '-1', '--format=%H', *refs, f'^{since}', '--', path)
        if code or not touched:
            left.append(path)
    return left


def _side(lane: Path, tree: Path) -> tuple[str, str, str, bytes] | str:
    """``(branch, base, lane head, tracked diff)`` of side *tree* folding into *lane*; else why it cannot."""
    code, branch = _git(tree, 'branch', '--show-current')
    if code or not branch:
        return f'{tree}: detached -- a fold names the side branch; a detached tree goes by --remove'
    since = _git(tree, 'rev-parse', 'HEAD')[1]
    head = _git(lane, 'rev-parse', 'HEAD')[1]
    if _git(lane, 'merge-base', '--is-ancestor', since, head)[0]:
        return f'{branch}: {lane} does not hold its base {since[:10]}; merge that into the lane first'
    if not (diff := tracked_diff(tree)) or not blockers(tree):
        return f'{branch}: {tree} has no tracked diff to fold'
    return branch, since, head, diff


def _commit(lane: Path, message: str) -> str:
    code, out = _git(lane, 'commit', '-q', '-F', '-', stdin=message.encode())
    return f'the commit failed: {out}' if code else ''


def _kept(tree: Path, branch: str, since: str) -> tuple[str, str]:
    """``(the commit holding side *tree*'s tracked edits on its base *since*, '')``, else ``('', why)``.

    Written through a copy of the tree's index, so the side tree, its index and its branch stay as they are.
    """
    held = Path(_git(tree, 'rev-parse', '--path-format=absolute', '--git-path', 'index')[1])
    with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as scratch:
        index = Path(scratch) / 'index'
        shutil.copyfile(held, index)
        code, out = _git(tree, 'add', '-u', '--', ':/', index=index)
        if not code:
            code, out = _git(tree, 'write-tree', index=index)
    if not code:
        code, out = _git(tree, 'commit-tree', out, '-p', since, '-m', f'chore(fold): the uncommitted edits of {branch}')
    return ('', f'its edits could not be kept as a commit: {out}') if code else (out, '')


def _recorded(lane: Path, tree: Path, side: tuple[str, str, str], trailer: str) -> tuple[bool, str]:
    """Record *side* (its branch, base and the lane's head) as folded by an ``ours`` merge of its edits' own commit."""
    branch, since, head = side
    if left := _unheld(tree, head, since, blockers(tree) or ()):
        return False, (
            f'refused  {branch}: no holder commit since {since[:10]} touched {", ".join(left)} -- that work is not '
            f'folded; fold it: python -m dev_lab.dev.worktrees --fold {tree.name}'
        )
    kept, why = _kept(tree, branch, since)
    if why:
        return False, f'refused  {branch}: {why}'
    message = f'chore(fold): record {branch} as folded\n\nIts edits as they stood: {kept}\n\n{trailer}'
    code, out = _git(lane, 'merge', '-q', '--no-ff', '-s', 'ours', '-m', message, kept)
    if code:
        return False, f'refused  {branch}: the record merge failed: {out}'
    return True, f'recorded {branch} as folded, its edits kept at {kept} -- {trailer}'


def fold(lane: Path, tree: Path, *, record: bool = False) -> tuple[bool, str]:
    """Fold side *tree*'s tracked diff into *lane* (or, *record*, record it as folded); ``(done, the line)``."""
    side = _side(lane, tree)
    if isinstance(side, str):
        return False, f'refused  {side}'
    branch, since, head, diff = side
    trailer = f'{FOLDS}: {branch} {diff_hash(diff)}'
    if record:
        return _recorded(lane, tree, (branch, since, head), trailer)
    if blockers(lane):
        return False, f'refused  {branch}: {lane} has tracked changes; commit them first, the fold is its own commit'
    code, out = _git(lane, 'apply', '-3', '--index', stdin=diff)
    if code:
        return False, (
            f'conflict folding {branch} into {lane} -- resolve the conflicts, git add them, then commit with the '
            f'trailer line "{trailer}" (the side tree must not change meanwhile): {out}'
        )
    if why := _commit(lane, f'feat(fold): fold {branch}\n\n{trailer}\n'):
        return False, f'refused  {branch}: {why}'
    return True, f'folded   {branch} into {lane} -- {trailer}'
