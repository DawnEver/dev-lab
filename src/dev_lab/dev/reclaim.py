"""WORKTREE LEASES: a worktree is a lease on a branch for one task, reclaimed once that task is over.

Worktrees created for a task (by an agent, a human, codex) were never reclaimed: :mod:`dev_lab.dev.checkout`
DETECTED them and ``branchset --apply`` deleted merged local branches but skipped every branch checked out in a
worktree, so a finished tree pinned its branch forever. First principles: a lease ends when its branch's CONTENT
is landed (or its PR closed and its origin ref deleted after a squash merge) AND it holds nothing unlanded: no
TRACKED change and no UNTRACKED, NOT-IGNORED file (D31, user 2026-11-17: a worktree's work is MERGED or the tree
is CLEANED, never parked -- what ``.gitignore`` names is regenerable and goes with the tree; anything else
untracked keeps it, listed with its doors). Run outputs move home first: user ruling
2026-11-12 (replacing 11-09's keep-as-writer-defect) makes reclaiming useless trees a REQUIRED part of the
workflow, so every reclaimable tree's outputs are moved into the main checkout, VERIFIED, and only then is it
deleted; a move that fails keeps the tree and names the failure.
:func:`reclaimable` is that one decision, built on :mod:`dev_lab.dev.checkout`'s readings (content
by ``git cherry``, never ancestry; ``None`` when git cannot answer); :func:`reclaim` acts on it. The doors are
``python -m dev_lab.dev.worktrees --prune`` and ``python -m dev_lab.dev.branchset --apply``, which reclaims
first so the freed branch is deleted in the same run; hooks never run either inline, they detach
:mod:`dev_lab.dev.reclaimrun`.
"""

from __future__ import annotations

import fnmatch
import subprocess
import time
import tomllib
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.census import processes

from dev_lab.dev import venvhandover
from dev_lab.dev.checkout import (
    _GIT,
    _GIT_TIMEOUT_S,
    Ancestry,
    ancestry,
    git_bytes,
    git_out,
    locked_trees,
    never_checked_out,
    orphan_directories,
    split_drifted,
    unmerged_changes,
    worktrees,
)
from dev_lab.dev.diskusage import held_file, remove_tree
from dev_lab.dev.disposable import disposable_base, unheld_head
from dev_lab.dev.family import declared_table
from dev_lab.dev.forgereview_runtimes import host_runtimes
from dev_lab.dev.liverun import Census, removal_holders
from dev_lab.dev.livesession import LIVE_SESSION, live_session
from dev_lab.dev.reclaimmemo import Memo, branch_tips
from dev_lab.dev.reclaimmemo import key as memo_key
from dev_lab.dev.toolmade import tool_made
from dev_lab.dev.venvshare import lends

__all__ = [
    'ASIDE',
    'DEFERRED',
    'LIVE_REASON',
    'QUIET_S',
    'UNLANDED_DOORS',
    'Lease',
    'blockers',
    'declared_generated',
    'delete_whole',
    'half_removed',
    'orphan_reason',
    'reclaim',
    'reclaimable',
    'removal_refusal',
    'remove_tree',
    'removed_approved',
    'repository_at',
    'runtime_of',
    'unlanded_work',
    'untracked_work',
]

#: The suffix :func:`delete_whole` moves a tree aside under before deleting it. A directory carrying it is a
#: deletion ALREADY DECIDED (past the reclaim judgment or the user's approval) that stopped halfway: an interrupted
#: ``worktrees --remove`` left ``x.reclaiming`` (and, renaming again, ``x.reclaiming.reclaiming``) that git lists
#: nowhere. The reclaim pass and ``--reap-orphans`` finish it; :func:`delete_whole` resumes it, never renaming twice.
ASIDE: Final = '.reclaiming'

#: How many paths a kept line names before it counts the rest.
_SHOWN: Final = 5
#: A tree whose HEAD moved this recently is a LIVE SESSION (it committed or checked out): never reclaimed.
QUIET_S: Final = 3600.0


def declared_generated(main: Path) -> tuple[str, ...]:
    """The globs ``[tool.dev_lab.worktrees] generated`` of *main* declares: TRACKED files a tool regenerates.

    A change to one is not work (a re-rendered lock or settings file), so it never keeps a tree. Default none.
    """
    manifest = main / 'pyproject.toml'
    if not manifest.is_file():
        return ()
    with manifest.open('rb') as handle:
        table = declared_table(tomllib.load(handle), 'worktrees', {})
    globs = table.get('generated', [])
    if not isinstance(globs, list) or not all(isinstance(one, str) and one for one in globs):
        msg = f'[tool.dev_lab.worktrees] generated in {manifest} must be a list of path globs'
        raise ValueError(msg)
    return tuple(globs)


def blockers(tree: Path, generated: tuple[str, ...] = ()) -> tuple[str, ...] | None:
    """Every TRACKED path really changed in *tree* against HEAD, staged or not (untracked work: :func:`untracked_work`).

    What git IGNORES (``.venv``, caches, builds) goes with the tree, its run outputs moved home first
    (:func:`reclaim`); untracked, not-ignored files are work and keep it (D31, 2026-11-17).
    Ruling 2026-10-27: a change that is only CR/LF at line ends (``--ignore-cr-at-eol``: line-ending churn of a
    checkout) or only to a path matching a *generated* glob is not work either, nor a submodule the tree never
    checked out (:func:`dev_lab.dev.checkout.never_checked_out`, D280 (6)).
    """
    out = git_out(tree, 'diff', 'HEAD', '--ignore-cr-at-eol', '--no-renames', '--numstat', '-z')
    if out is None:
        return None
    rows = (row.split('\t', 2)[-1] for row in out.split('\0') if row.strip())
    paths = tuple(p for p in rows if not any(fnmatch.fnmatchcase(p, glob) for glob in generated))
    absent = never_checked_out(tree, paths)
    return tuple(p for p in paths if p not in absent)


def repository_at(root: Path, path: Path) -> str:
    """Why *path* must never be deleted as a lease: it is, or holds, *root*'s main checkout, or any repository.

    Incident 2026-10-27: a cleanup that took its leases from ``git worktree list`` and matched branches deleted
    a main checkout whose branch had landed -- ``.git``, unpushed work and ``output/`` with it. A linked
    worktree's ``.git`` is a FILE; a directory there is a repository of its own. Checked at the delete, not
    trusted to the listing. ``''`` when *path* is an ordinary linked tree.
    """
    tree, main = path.resolve(), root.resolve()
    if tree == main or main.is_relative_to(tree):
        return f'refused: {tree} is or holds the main checkout {main}'
    if (tree / '.git').is_dir():
        return f'refused: {tree} is a repository (its .git is a directory), never a linked worktree'
    return ''


def _shown(paths: tuple[str, ...] | list[str]) -> str:
    more = f' (+{len(paths) - _SHOWN} more)' if len(paths) > _SHOWN else ''
    return ', '.join(paths[:_SHOWN]) + more


@dataclass(frozen=True)
class Lease:
    """One linked worktree (or orphan directory under the worktree home) and why it may not be reclaimed.

    A worktree is a LEASE on a branch for one task: its life ends when the branch's CONTENT is landed on a
    holder and the tree holds nothing that exists nowhere else, and *reason* is empty exactly then. *branch*
    is ``''`` for an orphan directory, which leases nothing.
    """

    path: Path
    branch: str
    reason: str

    @property
    def reclaimable(self) -> bool:
        """Every criterion of :func:`reclaimable` holds."""
        return not self.reason


def _patch_ids(root: Path, patch: bytes) -> frozenset[str]:
    try:
        done = _door.run(
            [_GIT, 'patch-id', '--stable'], cwd=root, input=patch, capture_output=True, check=False,
            timeout=_GIT_TIMEOUT_S,
        )  # fmt: skip
    except OSError, subprocess.TimeoutExpired:
        return frozenset()
    text = done.stdout.decode('utf-8', 'replace') if done.returncode == 0 else ''
    return frozenset(line.split()[0] for line in text.splitlines() if line.strip())


def _squash_landed(tree: Path, holder: str) -> bool:
    """Whether the branch's WHOLE change since its fork point is one commit's change on *holder* (a squash)."""
    base = (git_out(tree, 'merge-base', holder, 'HEAD') or '').strip()
    if not base:
        return False
    whole = git_bytes(tree, 'diff', base, 'HEAD')
    landed = git_bytes(tree, 'log', '-p', '--no-merges', f'{base}..{holder}')
    if not whole or landed is None:
        return False
    return bool(_patch_ids(tree, whole) & _patch_ids(tree, landed))


class _OutOfTime(Exception):
    """The run's deadline passed in the middle of one tree's content check."""


def _in_time(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() > deadline:
        raise _OutOfTime


def _landed(tree: Path, branch: str, judge: _Judge) -> bool:
    """HEAD an ancestor of a holder (the batched read), CONTENT on one (``git cherry`` empty), or a squash of it.

    The cheap ancestry answer comes first; each per-holder content check is taken only while the run has time, and a
    squash is looked for only when the branch's origin ref is gone.
    """
    head = (git_out(tree, 'rev-parse', '--verify', '--quiet', 'HEAD') or '').strip()
    if head and judge.ancestry is not None and judge.ancestry.held(head):
        return True
    for holder in judge.holders:
        _in_time(judge.deadline)
        if unmerged_changes(tree, holder, 'HEAD') == 0:
            return True
    track = git_out(tree, 'for-each-ref', '--format=%(upstream:track)', f'refs/heads/{branch}')
    if branch == 'detached' or (track or '').strip() != '[gone]':
        return False
    for holder in judge.holders:
        _in_time(judge.deadline)
        if _squash_landed(tree, holder):
            return True
    return False


def occupancy(*, census: Census = processes, me: int | None = None) -> Callable[[Path], bool]:
    """The REMOVAL lock (:func:`dev_lab.dev.liverun.removal_holders`) over ONE process snapshot."""
    table = tuple(census())
    return lambda path: bool(removal_holders(path, census=lambda: table, me=me))


LIVE_REASON: Final = 'live -- a process works in, executes from or reads it'
#: Why a tree was not judged: the run's time budget ran out first. Never a removal; the next run takes it.
DEFERRED: Final = 'deferred -- the time budget ran out before this tree was judged; the next run takes it'


@dataclass(frozen=True)
class _Judge:
    holders: tuple[str, ...]
    generated: tuple[str, ...]
    quiet_s: float
    ancestry: Ancestry | None = None
    deadline: float | None = None


#: The doors of a tree holding unlanded work (D31): it is merged, or the user discards it -- never parked.
UNLANDED_DOORS: Final = (
    'commit it on its branch and land it through a PR; or fold it into the receiving lane, run from there: '
    'python -m dev_lab.dev.worktrees --fold <name> (--record when already folded by hand); or the user discards it: '
    'python -m dev_lab.dev.branchset --discard <branch> --approved "<the user words>" '
    '(a detached tree: python -m dev_lab.dev.worktrees --remove <name> --approved "<the user words>")'
)


def untracked_work(tree: Path, generated: tuple[str, ...] = ()) -> tuple[str, ...] | None:
    """Every UNTRACKED, NOT-IGNORED file of *tree* outside the *generated* globs; ``None`` when git cannot say.

    What ``.gitignore`` names (a ``.venv``, caches, run outputs) is regenerable; anything else untracked is work.
    A checked-out submodule's own untracked files count too (``<submodule>/<file>``): ``ls-files --others`` stops
    at a gitlink and ``diff HEAD`` never shows them, so a tree holding only those read as empty (D280 (6) control).
    What a tool leaves whatever a branch ignores is no work either (:func:`~dev_lab.dev.toolmade.tool_made`).
    """
    out = git_out(tree, 'ls-files', '--others', '--exclude-standard', '-z')
    staged = git_out(tree, 'ls-files', '--stage', '-z')
    if out is None or staged is None:
        return None
    found = [p for p in out.split('\0') if p]
    for sub in (row.split('\t', 1)[1] for row in staged.split('\0') if row.startswith('160000 ')):
        if (tree / sub / '.git').exists():
            inner = untracked_work(tree / sub)
            if inner is None:
                return None
            found += (f'{sub}/{p}' for p in inner)
    return tuple(p for p in found if not any(fnmatch.fnmatchcase(p, g) for g in generated) and not tool_made(tree, p))


def unlanded_work(tree: Path, generated: tuple[str, ...] = ()) -> str:
    """Why *tree* holds work that exists nowhere else -- a tracked change or untracked work; ``''`` when none."""
    blocking = blockers(tree, generated) if tree.is_dir() else None
    loose = untracked_work(tree, generated) if blocking is not None else None
    if blocking is None or loose is None:
        return 'unreadable'
    edits, door = split_drifted(tree, blocking)
    if blocking:
        return f'tracked changes -- {UNLANDED_DOORS}: {_shown(edits)}' if edits else f'{door}: {_shown(blocking)}'
    return f'untracked work -- {UNLANDED_DOORS}: {_shown(loose)}' if loose else ''


def scrap_unsaved(tree: Path, base: str, generated: tuple[str, ...]) -> str:
    """Why disposable *tree* holds work: a tracked change or a HEAD no ref holds; untracked files are scratch."""
    blocking = blockers(tree, generated) if tree.is_dir() else None
    if blocking:
        return f'tracked changes -- commit or revert first: {_shown(blocking)}'
    return 'unreadable' if blocking is None else unheld_head(tree, base)


def _tree_reason(tree: Path, branch: str, judge: _Judge, *, locked: bool) -> str:
    if locked:
        return 'locked (git worktree unlock first)'
    base = disposable_base(tree)
    unsaved = scrap_unsaved(tree, base, judge.generated) if base else unlanded_work(tree, judge.generated)
    if unsaved and (base or not unsaved.startswith('untracked')):
        return unsaved
    if live := live_session(tree, judge.quiet_s):
        return live
    if not base and not _landed(tree, branch, judge):
        return f'not landed -- its content is on none of {", ".join(judge.holders)}'
    return unsaved


#: Why an orphan that was a worktree is kept: its repository is gone, so its files may be the only copy.
_SEVERED: Final = 'a severed worktree (its .git points nowhere) -- its files may be the only copy; salvage them first'


def runtime_of(tree: Path, runtimes: Mapping[str, Mapping[str, Any]]) -> str:
    """Why *tree* stays because the host runs from it: ``runtime of <name>``; ``''`` when no runtime lives there.

    Issue dev-lab#26 (2026-11-01): ``branchset --apply`` reclaimed the detached, landed tree whose ``.venv`` the
    machine file named as the forge serve's review interpreter (since built from the lock under the forge home,
    :mod:`dev_lab.dev.reviewruntime`). A tree holding
    any path a ``[runtimes.<name>]`` value declares is that host's runtime, never a finished lease. A value is
    judged by where it LIVES, never where its leaf points: a POSIX venv's ``bin/python`` links outside the tree.
    """
    home = tree.resolve()

    def lives_in_tree(value: str) -> bool:
        path = Path(value).expanduser()
        return (path.parent.resolve() / path.name).is_relative_to(home)

    names = sorted(
        name
        for name, row in runtimes.items()
        for value in row.values()
        if isinstance(value, str) and value and lives_in_tree(value)
    )
    return (
        f'runtime of {", ".join(dict.fromkeys(names))} -- the host config [runtimes] names a path in it'
        if names
        else ''
    )


def half_removed(path: Path) -> bool:
    """True when *path* is a deletion :func:`delete_whole` moved aside and did not finish (:data:`ASIDE`)."""
    return path.name.endswith(ASIDE)


def orphan_reason(orphan: Path, is_occupied: Callable[[Path], bool]) -> str:
    """Why *orphan* stays: occupied, or SEVERED -- it still has a ``.git`` file (incident 2026-10-27).

    A directory git no longer lists that holds a ``.git`` FILE was a linked worktree whose repository record is
    gone (a deleted main checkout, a re-clone): nothing else holds what was never pushed. A :func:`half_removed`
    home is no such copy -- its deletion was already decided -- so only a live process keeps it.
    """
    if is_occupied(orphan):
        return LIVE_REASON
    if half_removed(orphan):
        return ''
    return _SEVERED if (orphan / '.git').is_file() else ''


def reclaimable(
    root: Path,
    holders: tuple[str, ...],
    *,
    home: Path | None = None,
    occupied: Callable[[Path], bool] | None = None,
    quiet_s: float = QUIET_S,
    runtimes: Mapping[str, Mapping[str, Any]] | None = None,
    deadline: float | None = None,
    memo: Memo | None = None,
    gate: Callable[[Path], str] = lambda _tree: '',
) -> Iterator[Lease] | None:
    """Every LINKED worktree and orphan directory of *root*, judged ONE AT A TIME; ``None`` when git could not answer.

    The listings are read up front; each lease is judged only when the caller takes it, so a caller says each
    verdict the moment it exists (measured 2026-12-06, v1: judging 175 trees before the first line was silent for
    40 min). Past *deadline* (``time.monotonic()``) a tree is not judged at all: its lease carries :data:`DEFERRED`.

    A linked worktree (never the main one) is reclaimable iff ALL hold, checked in this order:

    * not ``git worktree lock``-ed;
    * no TRACKED change, staged or not (:func:`blockers`), and no untracked NOT-IGNORED file
      (:func:`untracked_work`) -- ignored files, CR/LF-only changes and declared generated paths never block;
    * QUIET: its HEAD unmoved for *quiet_s* seconds (:func:`dev_lab.dev.livesession.moved_age_s`: a commit or
      checkout is live, a read is not);
    * LANDED: its HEAD's content is on one of *holders* (``git cherry`` empty -- content, not ancestry), or
      its branch's origin ref is gone and its whole change is one commit's change on a holder (squash merge);
    * NOT A RUNTIME: no ``[runtimes.<name>]`` value of *runtimes* (default this host's machine file,
      :func:`dev_lab.dev.forgereview_runtimes.host_runtimes`) names a path inside it (:func:`runtime_of`);
    * UNOCCUPIED: no process works in, executes from or reads it -- the sweep's own ancestors included
      (:func:`occupancy` by default);
    * NOT A GATE: *gate* names no reason to keep it (:func:`dev_lab.dev.reclaimrun.gate_of`: its HEAD is the head an
      open PR asks a review for) -- reclaiming it would strand that review;
    * NOT A LENDER: no other worktree's overlay borrows one of its environments (:func:`dev_lab.dev.venvshare.lends`)
      -- removing it would take the packages from under every process that overlay runs.

    An orphan directory under *home* is reclaimable iff nothing occupies it and it is not SEVERED (a ``.git``
    file) and holds no runtime. *holders* are the refs whose content counts
    as landed: the trunk's authority and every declared session (``dev_lab.dev.branchset.holders``).

    With a *memo* (:class:`dev_lab.dev.reclaimmemo.Memo`), a tree neither locked nor live whose HEAD, index and
    holder tips are unchanged keeps its remembered KEEP reason unjudged; a fresh keep reason is remembered.
    """
    trees = worktrees(root)
    locked = locked_trees(root)
    orphans = orphan_directories(root, home=home)
    if trees is None or locked is None or orphans is None:
        return None
    is_occupied = occupied or occupancy()
    judge = _Judge(holders, declared_generated(root), quiet_s, ancestry(root, holders), deadline)
    declared = host_runtimes() if runtimes is None else runtimes
    tips = branch_tips(root, holders) if memo is not None else {}

    def judged(tree: Path, branch: str) -> str:
        if memo is None or tree in locked or live_session(tree, quiet_s):
            return _tree_reason(tree, branch, judge, locked=tree in locked) or runtime_of(tree, declared)
        stamp = memo_key(tree, tips, holders)
        if (known := memo.recall('trees', tree, stamp)) is not None:
            return known
        reason = _tree_reason(tree, branch, judge, locked=False)
        memo.remember('trees', tree, stamp, reason)
        return reason or runtime_of(tree, declared)

    def leases() -> Iterator[Lease]:
        for path, branch in trees[1:]:
            tree = path.resolve()
            try:
                _in_time(deadline)
                reason = judged(tree, branch) or lends(tree, checkouts=tuple(p for p, _b in trees))
            except _OutOfTime:
                yield Lease(tree, branch, DEFERRED)
                continue
            yield Lease(tree, branch, reason or gate(tree) or (LIVE_REASON if is_occupied(tree) else ''))
        for orphan in orphans:
            yield Lease(orphan, '', runtime_of(orphan, declared) or orphan_reason(orphan, is_occupied))

    return leases()


def delete_whole(tree: Path) -> str:
    """Delete *tree* all or nothing; ``''`` when gone, else the line saying why it stays and in what state.

    Incident 2026-10-31: a deletion refused partway by a held interpreter left every tracked file deleted. So a
    tree a process holds an executable image of (:func:`dev_lab.dev.diskusage.held_file`) is kept untouched --
    Windows lets a directory whose ``python.exe`` runs be moved (measured 2026-12-04: a venv moved aside and gutted
    around its running interpreter), and nothing restores its untracked files. A free tree is MOVED ASIDE first,
    and a deletion that still fails moves it back and restores its tracked files from HEAD. A tree already
    carrying :data:`ASIDE` is a removal that stopped halfway: it is resumed in place, never renamed again.
    """
    if held := held_file(tree):
        return f'kept     {{label}}  (in use -- a process holds {held}; nothing was deleted)'
    if half_removed(tree):
        try:
            remove_tree(tree)
        except OSError as error:
            return f'FAILED   {{label}}  ({error}; left half-deleted at {tree}, the next run resumes it)'
        return ''
    aside = tree.with_name(f'{tree.name}{ASIDE}')
    gitfile = (tree / '.git').read_bytes() if (tree / '.git').is_file() else None
    try:
        if aside.exists():  # an earlier removal of the same name stopped halfway: finish it first
            remove_tree(aside)
        tree.rename(aside)
    except OSError as error:
        return f'kept     {{label}}  (in use -- {error}; nothing was deleted)'
    try:
        remove_tree(aside)
    except OSError as error:
        return f'FAILED   {{label}}  ({error}; {_restored(aside, tree, gitfile)})'
    return ''


def _restored(aside: Path, tree: Path, gitfile: bytes | None) -> str:
    """Put a half-deleted *aside* back at *tree*, its ``.git`` link and tracked files from HEAD; the state, in words."""
    try:
        aside.rename(tree)
    except OSError as error:
        return f'left half-deleted at {aside}: {error}'
    if gitfile is not None and not (tree / '.git').exists():
        (tree / '.git').write_bytes(gitfile)
    restore = git_out(tree, 'restore', '--source=HEAD', '--worktree', '--', '.')
    return 'restored from HEAD' if restore is not None else f'left half-deleted at {tree}: git restore failed'


def _kind(reason: str) -> str:
    """The stable head of a kept *reason*: the key the summary line counts it under."""
    if reason.startswith(LIVE_SESSION):
        return LIVE_SESSION
    return reason.split(' -- ', 1)[0].split(' (', 1)[0].split(':', 1)[0].split(';', 1)[0].strip()


def _taken(root: Path, tree: Path, label: str) -> tuple[str, str]:
    """Delete a reclaimable *tree*, its ``output/`` with it (NO-BACKUP-COPIES: nothing moves home); line, verdict."""
    if unmoved := repository_at(root, tree):
        return f'kept     {label}  ({unmoved}; nothing was deleted)', _kind(unmoved)
    if refused := delete_whole(tree):
        line = refused.replace('{label}', label)
        return line, 'in use' if line.startswith('kept') else 'failed'
    return f'removed  {label}', 'removed'


def removal_refusal(root: Path, tree: Path, quiet_s: float) -> str:
    """Why *tree* may not be removed whatever its content; ``''`` when it may.

    It is the main checkout or a repository, a live session (a HEAD moved within *quiet_s*,
    :func:`dev_lab.dev.livesession.live_session`), or a LENDER whose borrower runs (:mod:`dev_lab.dev.venvhandover`).
    """
    return repository_at(root, tree) or live_session(tree, quiet_s) or venvhandover.stuck(tree)


def removed_approved(root: Path, tree: Path, *, quiet_s: float = QUIET_S) -> str:
    """Remove ONE linked worktree a user approved discarding, unlanded work included; ``''`` when gone, else why not.

    The approval replaces only the landed-and-clean judgment: :func:`removal_refusal` still refuses, and the delete
    is the same all-or-nothing :func:`delete_whole`.
    """
    if refused := removal_refusal(root, tree, quiet_s) or venvhandover.hand_over(tree) or delete_whole(tree):
        return refused.replace('{label}', str(tree))
    git_out(root, 'worktree', 'prune')
    return ''


def _summary(counts: Mapping[str, int], kept: Mapping[str, int]) -> str:
    done = ', '.join(f'{verb} {n}' for verb, n in counts.items())
    why = ', '.join(f'{kind} {n}' for kind, n in sorted(kept.items()))
    return f'summary  {done}, kept {sum(kept.values())}' + (f' ({why})' if why else '')


def _lease_line(
    root: Path, lease: Lease, label: str, *, apply: bool, limit: int | None, removed: int
) -> tuple[str, str]:
    """One lease's line and verdict: deferred (out of time, or *removed* reached *limit*), kept, prunable, or taken."""
    if lease.reason == DEFERRED:
        return f'deferred {label}  (time budget reached; the next run takes it)', 'deferred'
    if not lease.reclaimable:
        return f'kept     {label}  ({lease.reason})', _kind(lease.reason)
    if not apply:
        return f'prunable {label}', 'prunable'
    if limit is not None and removed >= limit:
        return f'deferred {label}  (batch of {limit} reached)', 'deferred'
    return _taken(root, lease.path, label)


def reclaim(
    root: Path,
    holders: tuple[str, ...],
    *,
    home: Path | None = None,
    occupied: Callable[[Path], bool] | None = None,
    apply: bool = True,
    limit: int | None = None,
    quiet_s: float = QUIET_S,
    runtimes: Mapping[str, Mapping[str, Any]] | None = None,
    say: Callable[[str], None] | None = None,
    deadline: float | None = None,
    memo: Memo | None = None,
    gate: Callable[[Path], str] = lambda _tree: '',
) -> tuple[str, ...] | None:
    """Remove every reclaimable lease; one line per lease, then a summary line. ``None``: unreadable.

    *say* hears each line the moment it is decided, so a long run is never silent.


    A reclaimable lease is deleted WHOLE, its ``output/`` included -- regenerable logs and cache; nothing moves
    into the main checkout (NO-BACKUP-COPIES, user 2026-11-23: moving outputs home was a backup) -- and git's
    registration is pruned. A removed tree's branch stays for ``dev_lab.dev.branchset.apply_local``, which
    deletes it pinned to its sha. *runtimes* and *gate* are :func:`reclaimable`'s. Without *apply* nothing is touched;
    past *limit* removals, or past *deadline* (``time.monotonic()``, :func:`reclaimable`), the rest are
    ``deferred`` to a later run. The last line counts the verdicts and every
    kept tree BY REASON, so what stays is visible at a glance.
    """
    leases = reclaimable(
        root, holders, home=home, occupied=occupied, quiet_s=quiet_s, runtimes=runtimes, deadline=deadline,
        memo=memo, gate=gate,
    )  # fmt: skip
    if leases is None:
        return None
    out: list[str] = []
    counts = {'removed': 0, 'deferred': 0, 'failed': 0} if apply else {'prunable': 0, 'deferred': 0}
    kept: dict[str, int] = {}
    for lease in leases:
        bare = '(half-removed: finishing its deletion)' if half_removed(lease.path) else '(unregistered)'
        label = f'{lease.path}  [{lease.branch}]' if lease.branch else f'{lease.path}  {bare}'
        line, verdict = _lease_line(root, lease, label, apply=apply, limit=limit, removed=counts.get('removed', 0))
        out.append(line)
        if say:
            say(line)
        bucket = counts if verdict in counts else kept
        bucket[verdict] = bucket.get(verdict, 0) + 1
    if apply:
        git_out(root, 'worktree', 'prune')
    shown = {verb: n for verb, n in counts.items() if n or verb in {'removed', 'prunable'}}
    summary = _summary(shown, kept)
    if say:
        say(summary)
    return (*out, summary)
