"""THE NAMED-TREE REMOVAL: ``worktrees --remove NAME`` -- who holds the tree, what it holds, and what is proven spent.

Split from :mod:`dev_lab.dev.worktrees`, which parses the command and lists and prunes trees. :func:`remove` is the
judgment and the removal; :func:`standing` and :func:`repository_of` find the tree and the repository it belongs to
for the other doors that name one (``--discard``, ``--fold``).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from lab_commons.census import processes

from dev_lab.dev import sessionworktrees
from dev_lab.dev._worktree_spent import promote, spent
from dev_lab.dev.branchset import BranchSetNotDeclared, declared_branchset, holders
from dev_lab.dev.checkout import authority_for, git_out, linked, worktrees
from dev_lab.dev.detachedtree import APPROVED_WORDS, keep_door
from dev_lab.dev.liverun import Census, removal_holders
from dev_lab.dev.livesession import LIVE_SESSION
from dev_lab.dev.processkinds import describe
from dev_lab.dev.reclaim import QUIET_S, removed_approved, unlanded_work
from dev_lab.dev.salvage import salvaged
from dev_lab.dev.soleholding import sole_holding
from dev_lab.dev.venvpath import running_interpreter

__all__ = ['PROBE_NAME', 'probe_holder', 'remove', 'repository_of', 'standing', 'unheld_head', 'worktrees_door']


def worktrees_door(main: Path, flags: str) -> str:
    """The runnable ``worktrees`` door of checkout *main* with *flags*: what a printed line hands out."""
    where = main.as_posix()
    where = f'"{where}"' if any(c.isspace() for c in where) else where
    return f'{running_interpreter()} -m dev_lab.dev.worktrees --root {where} {flags}'


def unheld_head(tree: Path) -> str:
    """The detached HEAD sha no ref contains, or ``''`` -- a branch's commits survive the tree in its ref."""
    if (git_out(tree, 'branch', '--show-current') or '').strip():
        return ''
    head = (git_out(tree, 'rev-parse', 'HEAD') or '').strip()
    holders = git_out(tree, 'for-each-ref', '--contains', head, '--format=%(refname)')
    if holders is None:
        msg = f'git could not say which refs contain {head} in {tree}'
        raise RuntimeError(msg)
    return '' if holders.strip() else head


#: A PROBE tree's name: ``probe`` as a whole dash/underscore segment (``probe``, ``merge-probe-2999``). WALL
#: (consumer #3116): a merge probe's detached tree, left mid-merge, was refused by ``--remove`` (tracked changes),
#: ``--salvage`` and ``--discard`` (not declared disposable) alike -- no door.
PROBE_NAME: Final = re.compile(r'(?:^|[-_])probe(?:[-_]|$)', re.IGNORECASE)


def probe_holder(tree: Path, name: str) -> str:
    """The ref holding probe tree *name*'s detached HEAD, origin's first; ``''`` when *tree* is not such a probe.

    A probe's uncommitted content (a half merge, its conflict markers) is the probe's own scratch: once its HEAD is
    held by a ref, removing the tree loses nothing that exists only there.
    """
    if not PROBE_NAME.search(name) or (git_out(tree, 'branch', '--show-current') or '').strip():
        return ''
    refs = (git_out(tree, 'for-each-ref', '--contains', 'HEAD', '--format=%(refname:short)') or '').split()
    remote = [ref for ref in refs if ref.startswith('origin/')]
    return (remote or refs or [''])[0]


def standing(main: Path, name: str) -> Path | tuple[bool, str]:
    """Linked tree *name* when its directory stands; else the removal's whole answer.

    dev-lab#791: a timed-out removal left the record but not the directory, and the next ``--remove`` crashed in
    ``unheld_head``. A gone directory holds nothing, so its stale record is pruned.
    """
    tree = linked(main, name)
    if isinstance(tree, str):
        return False, f'refused  {name}: {tree}; nothing was removed'
    if tree.is_dir():
        return tree
    if git_out(main, 'worktree', 'prune') is None:
        return False, f'refused  {name}: {tree} is already gone and git could not prune its record'
    return True, f'removed  {tree}  (its directory was already gone; its stale record was pruned)'


def repository_of(tree: Path, root: Path) -> Path:
    """The main checkout *tree* belongs to: a tree named by its path may be another repository's than *root*'s."""
    trees = worktrees(tree)
    return (trees[0][0] if trees else root).resolve()


def _judged_head(main: Path, tree: Path, name: str, census: Census) -> tuple[bool, str] | None:
    """The removal's whole answer from who holds *tree* and its HEAD: live, an unheld detached commit, a probe."""
    if live := removal_holders(tree, census=census):
        return False, f'refused  {name}: the tree is live; nothing was removed\n{describe(live)}'
    if head := unheld_head(tree):
        return False, (
            f'refused  {name}: detached {head} -- a commit no ref contains would go with it; '
            f'{keep_door(main, name, worktrees_door(main, f"--salvage {name}"))}; or, on the user words dropping it: '
            f'{worktrees_door(main, f"--discard {name} --approved {APPROVED_WORDS}")}'
        )
    if holder := probe_holder(tree, name):
        if why := removed_approved(main, tree, quiet_s=0):
            return False, f'refused  {name}: {why}'
        return True, (
            f'removed  {tree}  (a probe tree detached at a commit {holder} holds; its uncommitted content was the '
            f"probe's scratch)"
        )
    return None


def _holder_refs(main: Path) -> tuple[str, ...]:
    """The refs whose history proves work landed: the declared trunk, integration and sessions, else the trunk."""
    try:
        return holders(main, declared_branchset(main))
    except BranchSetNotDeclared:
        trees = worktrees(main)
        return (authority_for(main, trees[0][1]),) if trees else ()


def _settled(main: Path, tree: Path, work: str, *, quiet_s: float, wait_s: float) -> tuple[str, str]:
    """``(what the tool proved spent, '')`` with its run records promoted home; else ``('', the refusal)``.

    *quiet_s* is how long a scratch input must lie untouched to be proven spent, whoever asks; *wait_s* how long the
    tree's HEAD must be still before anything moves (none for the session that made it).
    """
    left = spent(main, tree, _holder_refs(main), quiet_s=quiet_s)
    if not left.said:
        return '', f'{work}{f"; {left.why}" if left.why else ""}; nothing was removed'
    lost = promote(main, tree, left.records, quiet_s=wait_s)
    return ('', lost) if lost else (left.said, '')


def _marked_by(why: str, marked: str) -> str:
    """Refusal *why*, naming the session that *marked* the tree when only the quiet wait stands in the way."""
    if not why.startswith(LIVE_SESSION):  # only the quiet wait is the session's to skip
        return why
    whose = f'session {marked}' if marked else 'no session'
    return f'{why}; the tree is marked by {whose}, and only the session that made it removes it at once (#2001)'


def remove(
    root: Path, name: str, *, approved: str = '', census: Census = processes, quiet_s: float = QUIET_S
) -> tuple[bool, str]:
    """THE NAMED-TREE REMOVAL DOOR: remove linked worktree *name*, branch or detached; ``(removed, the line)``.

    Refused, nothing touched: no linked tree of that name (the main checkout never is one); a process holding it
    (the REMOVAL lock, :func:`dev_lab.dev.liverun.removal_holders`); a detached commit no ref contains (its doors:
    :mod:`dev_lab.dev.detachedtree`); a PROBE tree (:data:`PROBE_NAME`) detached at a commit a ref holds goes with
    its uncommitted scratch (:func:`probe_holder`); unlanded work in it -- a tracked change or an untracked,
    not-ignored file (:func:`dev_lab.dev.reclaim.unlanded_work`), named with its doors (D31:
    merged or cleaned, never parked) -- unless the tool PROVES it spent (:func:`dev_lab.dev._worktree_spent.spent`,
    user ruling 2026-12-14: a landed tree's cleanup needs no words): every untracked scratch entry settles -- a
    provable discard reason, run records promoted to this checkout's ``output/logs/`` (moved there before the
    delete, after the tree is judged free of a live session), small inputs quiet for *quiet_s* that no tracked file
    names discarded as ``spent-helper`` -- and a detached tree's edits are an older landed state; a refusal names the
    entry and the reason that failed -- or unless *approved* carries the user's words (issue dev-lab#1123: a
    DETACHED tree has no branch for ``branchset --discard``), echoed into the line as that door's record is.
    Then the same all-or-nothing delete ``branchset --discard`` uses (:func:`dev_lab.dev.reclaim.removed_approved`),
    whose own refusals stand: a live session, a lent environment. Its ``output/`` goes with it, so a tree whose
    repository names a file only this tree holds is refused first (:mod:`dev_lab.dev.soleholding`), but for *approved*.
    A branch stays for ``branchset --apply``.
    The session that MADE the tree (its :data:`~dev_lab.dev.sessionworktrees.SESSION_MARK`) skips the quiet wait
    (#2001: its own baseline tree blocked verify for an hour); every other session, and an unmarked tree, waits.
    """
    tree = standing(root.resolve(), name)
    if isinstance(tree, tuple):
        return tree
    main = repository_of(tree, root)
    if answer := _judged_head(main, tree, name, census):
        return answer
    recorded = salvaged(tree, name)
    words = approved.strip()
    proven = ''
    marked = sessionworktrees.owner(tree)
    own = bool(marked) and marked == sessionworktrees.me()
    wait_s = 0 if recorded or own else quiet_s
    if not recorded and not words and (work := unlanded_work(tree)):
        proven, refused = _settled(main, tree, work.replace('<name>', name), quiet_s=quiet_s, wait_s=wait_s)
        if refused:
            return False, f'refused  {name}: {_marked_by(refused, marked)}'
    if why := ('' if words else sole_holding(main, tree)) or removed_approved(main, tree, quiet_s=wait_s):
        return False, f'refused  {name}: {_marked_by(why, marked)}'
    went = proven or 'it held nothing unlanded'
    kept = f'{went}; its output/ went with it; a branch it held stays for branchset --apply'
    return True, f'discarded {tree} -- approved: "{words}"' if words else f'removed  {tree}  ({kept})'
