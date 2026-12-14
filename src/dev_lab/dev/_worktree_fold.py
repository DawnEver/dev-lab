"""THE FOLD DOOR: a side tree's uncommitted tracked work enters the lane that receives it, its provenance recorded.

``worktrees --fold NAME`` runs from the RECEIVING lane: it applies side tree NAME's full tracked diff against its
HEAD (``git apply -3 --index``) and commits it with the trailer ``Folds: <side branch> <sha256 of that diff>``
(:data:`dev_lab.dev._worktree_spent.FOLDS`). A conflict is left in the lane for the agent to resolve; the line
names the trailer its commit carries. :func:`dev_lab.dev._worktree_spent.spent` then takes the side tree as spent
on that exact identity, whatever the holder did to the lines afterwards; an edit after the fold changes the hash.

``--fold NAME --record`` (work folded by hand before the door existed): an EMPTY commit carrying the trailer, only
when every changed path is proven held -- its content, or a clean merge-contains, by
:func:`dev_lab.dev._worktree_spent.superseded_proof` -- or touched by a holder commit since the side's base. A path
nothing on a holder touched since the base is refused by name.
"""

from __future__ import annotations

from pathlib import Path

from lab_commons import launch

from dev_lab.dev._worktree_spent import FOLDS, diff_hash, holder_refs, superseded_proof
from dev_lab.dev.reclaim import blockers

__all__ = ['fold']


def _git(cwd: Path, *args: str, stdin: bytes | None = None) -> tuple[int, str]:
    done = launch.run(['git', '-C', str(cwd), *args], input=stdin, capture_output=True, check=False)
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace').strip()


def _unheld(tree: Path, lane_head: str, since: str, changed: tuple[str, ...]) -> list[str]:
    """The changed paths neither proven held nor touched by a holder commit (or the lane) since *since*."""
    holders = (lane_head,)
    refs = holder_refs(tree, holders)
    left = []
    for path in changed:
        if not superseded_proof(tree, (path,), holders, since=since):
            continue
        code, touched = _git(tree, 'log', '-1', '--format=%H', *refs, f'^{since}', '--', path)
        if code or not touched:
            left.append(path)
    return left


def _side(lane: Path, tree: Path) -> tuple[str, str, str, str] | str:
    """``(branch, base, lane head, diff hash)`` of side *tree* folding into *lane*; else why it cannot."""
    code, branch = _git(tree, 'branch', '--show-current')
    if code or not branch:
        return f'{tree}: detached -- a fold names the side branch; a detached tree goes by --remove'
    since = _git(tree, 'rev-parse', 'HEAD')[1]
    head = _git(lane, 'rev-parse', 'HEAD')[1]
    if _git(lane, 'merge-base', '--is-ancestor', since, head)[0]:
        return f'{branch}: {lane} does not hold its base {since[:10]}; merge that into the lane first'
    if not (digest := diff_hash(tree)) or not blockers(tree):
        return f'{branch}: {tree} has no tracked diff to fold'
    return branch, since, head, digest


def _commit(lane: Path, message: str, *flags: str) -> str:
    code, out = _git(lane, 'commit', '-q', *flags, '-F', '-', stdin=message.encode())
    return f'the commit failed: {out}' if code else ''


def fold(lane: Path, tree: Path, *, record: bool = False) -> tuple[bool, str]:
    """Fold side *tree*'s tracked diff into *lane* (or, *record*, record it as folded); ``(done, the line)``."""
    side = _side(lane, tree)
    if isinstance(side, str):
        return False, f'refused  {side}'
    branch, since, head, digest = side
    trailer = f'{FOLDS}: {branch} {digest}'
    if record:
        if left := _unheld(tree, head, since, blockers(tree) or ()):
            why = (
                f'no holder commit since {since[:10]} touched {", ".join(left)} -- that work is not folded; fold '
                f'it: python -m dev_lab.dev.worktrees --fold {tree.name}'
            )
        else:
            why = _commit(lane, f'chore(fold): record {branch} as folded\n\n{trailer}\n', '--allow-empty')
        return (False, f'refused  {branch}: {why}') if why else (True, f'recorded {branch} as folded -- {trailer}')
    if blockers(lane):
        return False, f'refused  {branch}: {lane} has tracked changes; commit them first, the fold is its own commit'
    raw = launch.run(
        ['git', '-C', str(tree), 'diff', 'HEAD', '--binary', '--full-index', '--no-color', '--no-ext-diff'],
        capture_output=True,
        check=False,
    ).stdout
    code, out = _git(lane, 'apply', '-3', '--index', stdin=raw)
    if code:
        return False, (
            f'conflict folding {branch} into {lane} -- resolve the conflicts, git add them, then commit with the '
            f'trailer line "{trailer}" (the side tree must not change meanwhile): {out}'
        )
    if why := _commit(lane, f'feat(fold): fold {branch}\n\n{trailer}\n'):
        return False, f'refused  {branch}: {why}'
    return True, f'folded   {branch} into {lane} -- {trailer}'
