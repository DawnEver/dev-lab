"""TWO-FATES: every local branch and linked worktree is MERGED, or CLEANED when it holds nothing unlanded.

User ruling 2026-11-15. The doors before it each covered one state: :func:`dev_lab.dev.reclaim.reclaim` removes a
LANDED and CLEAN tree, :func:`dev_lab.dev.branchset.apply_local` deletes a LANDED branch no tree holds, and
``branchset --discard`` drops ONE unlanded lane the user names. Every other state had no fate and lingered -- an
unlanded lane nobody works on, a never-pushed branch with no tree, a landed tree with a stray tracked edit (incident
2026-10-31: the door refused them and offered no path, so they stayed). :func:`settle` runs after those doors and
gives each local branch and linked tree still standing exactly ONE verdict, with its reason. NOTHING IS PARKED
(D31, user 2026-11-17, restating 2026-11-05: merged, never parked in output/): no
bundle, patch or file copy is written anywhere; what is not landed is LISTED with its doors.

* ``owned``: it has a LIVE OWNER and is kept, listed with that owner -- a process works in the tree (the removal
  lock, :func:`dev_lab.dev.reclaim.occupancy`), a ``git worktree lock``, a host runtime lives in it
  (:func:`dev_lab.dev.reclaim.runtime_of`), a session touched its index or tip within the window -- *quiet_s*
  (reclaim's live-session hour) for MERGED work, :data:`ABANDONED_S` for UNMERGED work -- or, unlanded, origin
  carries the branch: its open PR or pushed lane is origin's to judge (:mod:`dev_lab.dev.branchprune` deletes it
  once the PR is gone, and the next run here finds it ownerless);
* ``merged``: no owner, its tip is on a holder -- or, for a lane ``pr/<task>/<feature>``, every commit is on its
  task's integration branch, an ancestor or patch-equivalent (:func:`task_holder`) -- and its tree (if any) holds no
  tracked change and no untracked, not-ignored file (:func:`dev_lab.dev.reclaim.unlanded_work`) but leftovers the
  tool proves spent (:func:`dev_lab.dev._worktree_spent.spent`, its run records promoted to the main checkout's
  ``output/logs`` first; user ruling 2026-12-14: cleaning a landed lane needs no words). CLEANED: the tree is removed
  (:func:`dev_lab.dev.reclaim.removed_approved`: its output/ deleted with it, all or nothing) and the branch
  deleted, pinned to the judged sha. A step that fails keeps the rest and is a ``FAILED`` line naming why; the next
  run retries it.
* ``unlanded``: no owner, but commits no holder has or work in its tree. KEPT and LISTED with its doors
  (:data:`dev_lab.dev.reclaim.UNLANDED_DOORS`): commit it on its branch and land it through a PR, or the user
  discards it with ``branchset --discard``. Nothing of it is touched.

THE ONE LANE THE USER NAMES is :func:`discard` (``branchset --discard <branch> --approved "<words>"``, ruling
2026-11-13): it needs no abandonment, only the user's words. ``python -m dev_lab.dev.branchset --apply`` is the
door; the ``SessionStart`` reclaim (:mod:`dev_lab.dev.reclaimrun`) runs it in the background.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from dev_lab.dev._worktree_spent import promote, spent
from dev_lab.dev.checkout import Ancestry, ancestry, git_out, locked_trees, unmerged_changes, worktrees
from dev_lab.dev.forgereview_runtimes import host_runtimes
from dev_lab.dev.livesession import live_session, moved_age_s
from dev_lab.dev.reclaim import (
    DEFERRED,
    QUIET_S,
    UNLANDED_DOORS,
    occupancy,
    removed_approved,
    runtime_of,
    unlanded_work,
)
from dev_lab.dev.taskhead import default_head, task_of

if TYPE_CHECKING:
    from dev_lab.dev.branchset import BranchSet

__all__ = ['ABANDONED_S', 'Fate', 'discard', 'judge', 'settle', 'task_holder']

#: How long UNMERGED work must sit untouched (index and tip) before it counts as abandoned: sessions pause
#: overnight and lanes wait on long forge runs, so the 1 h live-session window that suffices for MERGED trees is
#: far too short here. 24 h -- the same value as the orphaned-PR age of the integrator hand-off (``ORPHAN_AGE``),
#: stated here rather than imported.
ABANDONED_S: Final = 24 * 3600.0

#: The verdict words, padded so every line's subject starts in one column.
_OWNED: Final = 'owned    '
_DETACHED: Final = 'detached'
#: A task lane's name: ``pr/<task>/<feature>``, the task captured.
_LANE: Final = re.compile(r'^pr/([^/]+)/')


@dataclass(frozen=True)
class Fate:
    """One local branch or linked tree, and its fate: kept for *owner*, else cleaned when merged, else listed."""

    branch: str
    sha: str
    tree: Path | None
    owner: str
    merged: bool

    @property
    def label(self) -> str:
        """The branch name, or the tree's name for a detached HEAD."""
        return self.branch if self.branch != _DETACHED else f'{_DETACHED}:{self.tree.name if self.tree else "?"}'


def _sha(root: Path, rev: str) -> str:
    return (git_out(root, 'rev-parse', '--verify', '--quiet', f'{rev}^{{commit}}') or '').strip()


def task_holder(root: Path, branch: str, sha: str) -> str:
    """The ref of *branch*'s task integration branch holding every commit of *sha*; ``''`` when none does.

    MERGE-OR-DELETE (user ruling 2026-12-14: cleaning a landed lane needs no words): a lane ``pr/<task>/<feature>``
    whose commits ``pr/<task>/integration`` (local or origin) holds -- an ancestor, or each patch-equivalent
    (``git cherry``: a cherry-picked or rebased lane) -- is MERGED. The integration branch itself is never its own.
    """
    found = _LANE.match(branch)
    if not found or task_of(branch):
        return ''
    head = default_head(found[1])
    for ref in (f'refs/heads/{head}', f'refs/remotes/origin/{head}'):
        if not _sha(root, ref):
            continue
        if git_out(root, 'merge-base', '--is-ancestor', sha, ref) is not None or unmerged_changes(root, ref, sha) == 0:
            return ref
    return ''


def _tip_age_s(root: Path, sha: str) -> float | None:
    out = (git_out(root, 'log', '-1', '--format=%ct', sha) or '').strip()
    return time.time() - int(out) if out.isdigit() else None


def _owner(root: Path, fate: Fate, *, occupied: Callable[[Path], bool], quiet_s: float, abandoned_s: float,
           locked: frozenset[Path],
           runtimes: Mapping[str, Mapping[str, Any]]) -> str:  # fmt: skip
    """Who keeps *fate* alive, in words; ``''`` when nobody does."""
    tree = fate.tree
    if tree is not None:
        if tree in locked:
            return 'locked (git worktree lock)'
        if runtime := runtime_of(tree, runtimes):
            return runtime
        if occupied(tree):
            return 'live -- a process works in, executes from or reads it'
    ages = [_tip_age_s(root, fate.sha), moved_age_s(tree) if tree is not None else None]
    window = quiet_s if fate.merged else max(quiet_s, abandoned_s)
    if (age := min((a for a in ages if a is not None), default=None)) is not None and age < window:
        return f'live session -- touched {age / 3600:.1f} h ago, quiet less than {window / 3600:g} h'
    on_origin = fate.branch != _DETACHED and _sha(root, f'refs/remotes/origin/{fate.branch}')
    if on_origin and not fate.merged:
        return 'on origin -- its PR or lane is judged there (branchprune)'
    return ''


def judge(
    root: Path,
    holders: tuple[str, ...],
    declared: frozenset[str],
    *,
    occupied: Callable[[Path], bool] | None = None,
    quiet_s: float = QUIET_S,
    abandoned_s: float = ABANDONED_S,
    runtimes: Mapping[str, Mapping[str, Any]] | None = None,
    deadline: float | None = None,
) -> Iterator[Fate] | None:
    """Every linked tree and undeclared local branch of *root*, judged ONE AT A TIME; ``None``: git could not answer.

    The main checkout and its branch, and every *declared* branch, are never judged: they are the repo's own.
    Ancestry comes from ONE batched read (:func:`dev_lab.dev.checkout.ancestry`); past *deadline*
    (``time.monotonic()``) a subject is not judged and its fate's owner is :data:`DEFERRED`.
    """
    trees = worktrees(root)
    locked = locked_trees(root)
    local = git_out(root, 'for-each-ref', '--format=%(refname:short)', 'refs/heads/')
    tips = ancestry(root, holders)
    if trees is None or locked is None or local is None or tips is None:
        return None
    is_occupied = occupied or occupancy()
    hosts = host_runtimes() if runtimes is None else runtimes
    held = {branch: path.resolve() for path, branch in trees[1:] if branch != _DETACHED}
    subjects = [(branch, path.resolve()) for path, branch in trees[1:] if branch not in declared]
    subjects += [(n, None) for n in sorted(set(local.split()) - declared - set(held) - {trees[0][1]})]
    known: Ancestry = tips

    def fates() -> Iterator[Fate]:
        for branch, tree in subjects:
            if deadline is not None and time.monotonic() > deadline:
                yield Fate(branch, '', tree, DEFERRED, merged=False)
                continue
            sha = _sha(tree, 'HEAD') if tree is not None else known.commits.get(f'refs/heads/{branch}', '')
            if not sha:
                continue
            merged = known.held(sha) or bool(branch != _DETACHED and task_holder(root, branch, sha))
            fate = Fate(branch, sha, tree, '', merged)
            owner = _owner(
                root, fate, occupied=is_occupied, quiet_s=quiet_s, abandoned_s=abandoned_s, locked=locked,
                runtimes=hosts,
            )  # fmt: skip
            yield Fate(branch, sha, tree, owner, fate.merged)

    return fates()


Records = tuple[tuple[Path, Path], ...]


def _tree_left(owner: Path, tree: Path, holders: tuple[str, ...], quiet_s: float) -> tuple[str, Records]:
    """What of *tree* is unlanded, in words, and ``()``; or ``''`` and the run records its spent leftovers promote.

    The leftovers are judged by :func:`dev_lab.dev._worktree_spent.spent`, the one judgment ``worktrees --remove``
    uses: a refusal names the entry and the reason that failed.
    """
    if not (work := unlanded_work(tree)):
        return '', ()
    left = spent(owner, tree, holders, quiet_s=quiet_s)
    if not left.said:
        return work + (f'; {left.why}' if left.why else ''), ()
    return '', left.records


def _unlanded(owner: Path, fate: Fate, holders: tuple[str, ...], quiet_s: float) -> tuple[str, Records]:
    """What of *fate* is landed nowhere, in words; ``''`` (with the records to promote) when it may be cleaned."""
    if not fate.merged:
        return f'commits on no holder -- {UNLANDED_DOORS}', ()
    return _tree_left(owner, fate.tree, holders, quiet_s) if fate.tree is not None else ('', ())


def _promoted(tree: Path, records: Records, quiet_s: float) -> str:
    """Promote *records* out of *tree* once it is judged free of a live session; ``''`` when done, else why not."""
    if records and (live := live_session(tree, quiet_s)):
        return live
    return promote(records)


def _cleaned(root: Path, fate: Fate, quiet_s: float, records: Records = ()) -> str:
    """Promote *records*, remove *fate*'s tree, then delete its branch pinned to the judged sha; ``''`` when done."""
    if fate.tree is not None and (refused := _promoted(fate.tree, records, quiet_s)):
        return refused
    if fate.tree is not None and (refused := removed_approved(root, fate.tree, quiet_s=quiet_s)):
        return refused
    if fate.branch == _DETACHED:
        return ''
    if git_out(root, 'update-ref', '-d', f'refs/heads/{fate.branch}', fate.sha) is None:
        return f'the branch delete pinned at {fate.sha[:10]} failed (it moved?)'
    return ''


def settle(
    root: Path,
    holders: tuple[str, ...],
    declared: frozenset[str] = frozenset(),
    *,
    occupied: Callable[[Path], bool] | None = None,
    quiet_s: float = QUIET_S,
    abandoned_s: float = ABANDONED_S,
    limit: int | None = None,
    runtimes: Mapping[str, Mapping[str, Any]] | None = None,
    say: Callable[[str], None] | None = None,
    deadline: float | None = None,
) -> tuple[str, ...] | None:
    """Give every judged branch and tree its fate; one line each. ``None``: git could not answer, nothing touched.

    *limit* bounds the cleanups per run, *deadline* (``time.monotonic()``) its time; the rest are ``deferred`` to the
    next. *say* hears each line as decided.
    """
    fates = judge(
        root, holders, declared, occupied=occupied, quiet_s=quiet_s, abandoned_s=abandoned_s, runtimes=runtimes,
        deadline=deadline,
    )  # fmt: skip
    trees = worktrees(root)
    if fates is None or not trees:
        return None
    owner = trees[0][0]
    out: list[str] = []

    def add(line: str) -> None:
        out.append(line)
        if say:
            say(line)

    done = 0
    for fate in fates:
        where = f'  [{fate.tree}]' if fate.tree else ''
        if fate.owner == DEFERRED:
            add(f'deferred  {fate.label}{where}  (time budget reached; the next run takes it)')
            continue
        if fate.owner:
            add(f'{_OWNED} {fate.label}{where}  ({fate.owner})')
            continue
        kept, records = _unlanded(owner, fate, holders, quiet_s)
        if kept:
            named = fate.branch if fate.branch != _DETACHED else '<a branch made at its HEAD>'
            doors = kept.replace('<branch>', named).replace('<name>', fate.tree.name if fate.tree else '<name>')
            add(f'unlanded  {fate.label}{where}  ({doors})')
            continue
        if limit is not None and done >= limit:
            add(f'deferred  {fate.label}{where}  (batch of {limit} reached)')
            continue
        if why := _cleaned(root, fate, quiet_s, records):
            add(f'FAILED    {fate.label}{where}  ({why})')
            continue
        done += 1
        add(f'merged    {fate.label} ({fate.sha[:10]})  cleaned up')
    return tuple(out)


def discard(
    root: Path,
    branchset: BranchSet,
    branch: str,
    approved: str,
    *,
    quiet_s: float = QUIET_S,
    holders: tuple[str, ...] = (),
) -> tuple[int, str]:
    """Drop ONE lane: its worktree, then its local branch; ``(exit code, the one line)``.

    *approved* is the user's own words, echoed into the line so the record says who decided. A lane that loses
    nothing needs none: COMMIT-FREE (origin holds every commit, every worktree of it clean; O26), or LANDED (user
    ruling 2026-12-14: MERGE-OR-DELETE makes it merged) -- a ref of *holders* or its task integration branch
    (:func:`task_holder`) holds every commit, and each of its worktrees is clean or holds only leftovers
    :func:`dev_lab.dev._worktree_spent.spent` proves spent, its run records promoted to the main checkout first.
    Refused (exit 1, nothing touched): no approval where one is needed (naming what is unlanded), a declared branch
    (trunk or session), no local branch of that name, the main checkout's branch, a live session
    (:func:`dev_lab.dev.reclaim.removed_approved`).
    """
    ref = f'refs/heads/{branch}'
    sha = (git_out(root, 'rev-parse', '--verify', '--quiet', ref) or '').strip()
    trees = worktrees(root)
    held = [path for path, name in trees or () if name == branch]
    free = bool(sha) and _commit_free(root, sha, held)
    landed, records, left = '', {}, ''
    if sha and not free and not approved.strip() and trees:
        landed, records, left = _landed_lane(trees[0][0], branch, sha, held, holders, quiet_s=quiet_s)
    free = free or bool(landed)
    if why := f'landed: {left}' if left else _discard_refusal(root, branchset, branch, approved, sha=sha, trees=trees,
                                                               free=free):  # fmt: skip
        return 1, f'refused  {branch}  ({why})'
    for tree in held:
        if why := _promoted(tree, records.get(tree, ()), quiet_s) or removed_approved(root, tree, quiet_s=quiet_s):
            return 1, f'refused  {branch}  ({tree}: {why})'
    if git_out(root, 'update-ref', '-d', ref, sha) is None:
        return 1, f'FAILED   {branch}  (its worktree is gone; the branch delete at {sha[:10]} failed)'
    where = f'worktree {held[0]} and ' if held else ''
    if landed:
        return 0, f'discarded {where}local {branch} ({sha[:10]}) -- landed: {landed}'
    if not approved.strip():
        return 0, f'discarded {where}local {branch} ({sha[:10]}) -- commit-free: origin holds every commit'
    return 0, f'discarded {where}local {branch} ({sha[:10]}) -- approved: "{approved.strip()}"'


def _landed_lane(
    owner: Path, branch: str, sha: str, held: Sequence[Path], holders: tuple[str, ...], *, quiet_s: float
) -> tuple[str, dict[Path, Records], str]:
    """Whether discarding lane *branch* at *sha* loses nothing.

    ``(what holds the lane, each tree's records to promote, '')`` when so; else ``('', {}, what is unlanded)``.
    """
    holder = next((h for h in holders if git_out(owner, 'merge-base', '--is-ancestor', sha, h) is not None), '')
    task = '' if holder else task_holder(owner, branch, sha)
    if not holder and not task:
        return '', {}, ''
    said = f'its task integration holds every commit ({task})' if task else f'{holder} holds every commit'
    records: dict[Path, Records] = {}
    for tree in held:
        kept, records[tree] = _tree_left(owner, tree, holders, quiet_s)
        if kept:
            return '', {}, f'{said}, but {tree} is not proven spent: {kept}'
    return said, records, ''


def _commit_free(root: Path, sha: str, held: Sequence[Path]) -> bool:
    """Origin holds every commit of *sha* and no worktree in *held* has a change: discarding it loses nothing."""
    if (git_out(root, 'rev-list', '--count', sha, '--not', '--remotes=origin') or '').strip() != '0':
        return False
    return all(git_out(tree, 'status', '--porcelain') == '' for tree in held)


def _no_branch(trees: tuple[tuple[Path, str], ...], name: str) -> str:
    """Why no local branch *name* can be discarded, naming the detached tree's own door when *name* is one."""
    detached = [path for path, branch in trees[1:] if branch == _DETACHED and name in (path.name, str(path))]
    if detached:
        return (
            f'{detached[0]} is a DETACHED worktree, no branch; its door: python -m dev_lab.dev.worktrees '
            f'--remove {detached[0].name} --approved "<the user words>"'
        )
    return (
        'no local branch of that name; an origin branch has its own doors: a landed one '
        f'python -m dev_lab.dev.branchprune delete {name}; an unlanded one, on the user words, '
        f'python -m dev_lab.dev.branchprune discard {name} --approved "<the user words>"; a DETACHED worktree has '
        f'no branch, its door names the tree: python -m dev_lab.dev.worktrees --remove <tree name> --approved '
        f'"<the user words>"'
    )


def _discard_refusal(
    root: Path,
    branchset: BranchSet,
    branch: str,
    approved: str,
    *,
    sha: str,
    trees: tuple[tuple[Path, str], ...] | None,
    free: bool = False,
) -> str:
    """Why :func:`discard` touches nothing, read before any delete; ``''`` when it may go on."""
    if not approved.strip() and not free:
        return '--approved "<the user words>" is required: the lane holds work origin lacks; the user decides'
    if branch in branchset.declared:
        return 'declared in [tool.dev_lab.branchset]: the trunk and sessions are never discarded'
    if trees is None:
        return f'git could not list the worktrees of {root}'
    if not sha:
        return _no_branch(trees, branch)
    if trees and trees[0][1] == branch:
        return f'the main checkout holds it at {trees[0][0]}'
    return ''
