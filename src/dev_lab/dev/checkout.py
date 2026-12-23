"""SHARED-CHECKOUT: what exists only on this box, and therefore exists for nobody.

THE RULE, AND WHY IT LOOKED UNCHECKABLE. "A box holds a SHARED, possibly concurrent checkout: there
is NO single-agent mode, the remote IS the only shared medium, pushing is the obligation rather than
the last step of landing, and a verdict cannot be delegated to someone who cannot see the code."
Both siblings declared it absent for the same stated reason -- ``consumer-b``'s, verbatim: *"the push
obligation is a fact about origin, not about any file in this checkout"*. That reason is true and
the conclusion drawn from it was wrong. A guard does not have to be about a FILE. ``git`` answers
"what is here that origin does not have" exactly, cheaply, and without a network call, and this
module is that question asked three ways:

* :func:`classify` -- every worktree's branch against the trunk, in four classes. It makes UNKNOWING
  maintenance of several branches impossible, which is the state that produced a 107-commit lane
  nobody had pushed while its trunk sat two months stale.
* :func:`survey` -- every ``origin/<branch>``, and how many of its CHANGES are not on the base.
* :func:`debris` -- worktree directories git no longer knows about, and local branches with no
  origin counterpart and no worktree holding them.

MEASURED AGAINST THE REMOTE, NEVER AGAINST A LOCAL POINTER, and this is the trap the shared half
exists to carry. A local trunk ref goes stale the moment another party pushes: MEASURED in
consumer-a 2026-09-05, a main checkout sat at ``integrate/main`` 0aa61ec5 while origin was at
c043827c, and against that stale ref a fully-integrated lane showed 24 unintegrated commits and was
reported as a second pushable branch -- the audit that exists to stop debt accumulating was itself
manufacturing it. The same trap in the other direction was measured on the origin-branch survey:
``vs local main: 0`` unmerged, ``vs origin/main: 352``.

``git cherry``, NEVER ``merge-base --is-ancestor``, FOR CONTENT. Ancestry answers a question about
commit identity; ``cherry`` compares patch-ids, so a change that was cherry-picked or rebased
upstream is correctly reported as already there. Reading ancestry as content membership is the
measured mistake that nearly cost two merged lanes their directories.

AN UNREADABLE REPOSITORY IS ``None``, NEVER AN EMPTY LIST. That is the vacuous-green shape this
family pays for most often, and it has been paid for here already: a census that returned nothing on
a box with damaged instrumentation reported "no worker process running" whether or not any existed.

Provenance: consumer-a's ``scripts/lanes/session_branches.py``,
``scripts/lanes/prune_origin_branches.py`` and ``scripts/repo/worktree_debris.py``, migrated
2026-09-16. Every repo-shaped fact in them -- where worktrees live, which branch is the trunk, which
names are protected -- arrives here as an ARGUMENT, because those three differ per repo and the
question does not.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Final

import lab_commons.launch as _door

from dev_lab.dev.gitdirs import common_dir

__all__ = [
    'DEFAULT_PROTECTED',
    'SUBMODULE_DOOR',
    'Ancestry',
    'Debris',
    'OriginBranch',
    'Registered',
    'WorktreeBranch',
    'ancestry',
    'authority_for',
    'classify',
    'debris',
    'git_answer',
    'git_bytes',
    'git_out',
    'gitlinks',
    'linked',
    'locked_trees',
    'never_checked_out',
    'origin_branches',
    'orphan_directories',
    'registered_worktrees',
    'split_drifted',
    'stale_branches',
    'survey',
    'unmerged_changes',
    'worktrees',
    'worktrees_or_why',
]

#: Resolved once: a bare name is a PATH lookup at every call site, and a PATH that answers
#: differently between a terminal and a detached launcher describes an environment nobody meant.
_GIT = shutil.which('git') or 'git'

#: Every call here reads LOCAL refs -- no network, no hook, no editor -- so a run that has not
#: answered in half a minute is hung rather than slow. A child this waits on forever parks a whole
#: suite at 0% CPU until something far away times out, and the verdict is then evidence about
#: nothing.
_GIT_TIMEOUT_S = 30

#: Branch names that are never debris and never deletion candidates, whatever their merge state.
#: A DEFAULT rather than a law: a repo whose trunk is not called ``main`` passes its own.
DEFAULT_PROTECTED = frozenset({'main', 'HEAD'})


@dataclass(frozen=True)
class WorktreeBranch:
    """One worktree, its branch, and the class the integration state puts it in.

    A branch is NOT classified by its NAME. A naming convention is a hint; the test is integration
    state, so a branch whose commits are all in the trunk is ``stale`` whatever it is called, and a
    branch with commits nowhere else is ``fan-out`` whatever it is called.
    """

    path: Path
    branch: str
    kind: str
    note: str


@dataclass(frozen=True)
class OriginBranch:
    """One ``origin/<name>`` and the measurement that decides it."""

    name: str
    unmerged: int

    @property
    def deletable(self) -> bool:
        """Zero CHANGES not already on the base. Patch-id equality, never ancestry."""
        return self.unmerged == 0


@dataclass(frozen=True)
class Debris:
    """What nothing will clean up on its own. ``None`` in a field means it could not be read."""

    orphan_directories: tuple[Path, ...] | None
    stale_branches: tuple[str, ...] | None

    @property
    def readable(self) -> bool:
        """Whether BOTH questions were answered. An unread repo is not a clean one."""
        return self.orphan_directories is not None and self.stale_branches is not None


def git_answer(root: Path, *args: str, timeout: float = _GIT_TIMEOUT_S) -> tuple[str | None, str]:
    """``(stdout, '')`` of ``git <args>`` in *root*, or ``(None, why)`` quoting git's own error or the timeout."""
    try:
        done = _door.run(
            [_GIT, *args],
            cwd=root,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return None, f'git {" ".join(args)} did not answer within {timeout:g} s'
    except OSError as why:
        return None, f'git could not start: {why}'
    if done.returncode == 0:
        return done.stdout, ''
    said = ' '.join((done.stderr or done.stdout or '').split()) or 'no message'
    return None, f'git {" ".join(args)} exited {done.returncode}: {said}'


def git_out(root: Path, *args: str) -> str | None:
    """``git <args>`` in *root*, or ``None`` when git could not answer.

    ``None`` IS NOT THE EMPTY STRING, and every caller in this module depends on the distinction:
    an unreadable repository must never render as a clean one.
    """
    return git_answer(root, *args)[0]


def git_bytes(root: Path, *args: str) -> bytes | None:
    """:func:`git_out` without decoding: a binary diff of a file in any encoding survives byte for byte."""
    try:
        done = _door.run([_GIT, *args], cwd=root, capture_output=True, check=False, timeout=_GIT_TIMEOUT_S)
    except OSError, subprocess.TimeoutExpired:
        return None
    return done.stdout if done.returncode == 0 else None


@dataclass(frozen=True)
class Registered:
    """One worktree git has registered: its path, its branch (``'detached'`` off a branch), and its lock."""

    path: Path
    branch: str
    locked: bool


def _head_branch(head: Path) -> str:
    """The branch a ``HEAD`` file names, ``'detached'`` when it holds a sha; raises ``OSError`` when unreadable."""
    said = head.read_text(encoding='utf-8').strip()
    return said.removeprefix('ref: refs/heads/') if said.startswith('ref: refs/heads/') else 'detached'


def registered_worktrees(root: Path) -> tuple[Registered, ...] | str:
    """EVERY worktree of *root*'s repository, the MAIN checkout first; else the cause it could not be read.

    THE ONE READER (worktrees, reclaim, branchset, sessionlanes all derive from it), and it starts no git: it reads
    ``<common-dir>/worktrees/*/`` (``gitdir``, ``HEAD``, ``locked``) exactly as ``git worktree list --porcelain``
    does. That command stats every registered tree and measured 41 s+ on 165 lanes (2026-12-07), so a bounded
    verb killed it and refused a healthy repository as unreadable; these are a few small file reads per lane.
    """
    common = common_dir(root)
    if common is None:
        return f'{root} is not inside a git checkout'
    main = common.parent if common.name == '.git' else common
    try:
        found = [Registered(main, _head_branch(common / 'HEAD'), locked=False)]
        admin = common / 'worktrees'
        for entry in sorted(admin.iterdir()) if admin.is_dir() else ():
            gitdir = entry / 'gitdir'
            if not gitdir.is_file() or not (entry / 'HEAD').is_file():
                continue
            tree = Path(gitdir.read_text(encoding='utf-8').strip()).parent
            found.append(Registered(tree, _head_branch(entry / 'HEAD'), locked=(entry / 'locked').exists()))
    except OSError as why:
        return f'the worktree records under {common} could not be read: {why}'
    return tuple(found)


def worktrees(root: Path) -> tuple[tuple[Path, str], ...] | None:
    """``((path, branch-or-'detached'), ...)`` for EVERY worktree, main first (:func:`registered_worktrees`)."""
    found = worktrees_or_why(root)
    return None if isinstance(found, str) else found


def worktrees_or_why(root: Path) -> tuple[tuple[Path, str], ...] | str:
    """:func:`worktrees`, or the cause they could not be read."""
    found = registered_worktrees(root)
    return found if isinstance(found, str) else tuple((tree.path, tree.branch) for tree in found)


def linked(main: Path, name: str) -> Path | str:
    """The one LINKED worktree *name* names (never a main checkout), resolved; else why not, naming the trees there are.

    *name* is a tree's directory name among *main*'s linked trees -- wherever it sits, nested under another tree's
    home included -- compared as the filesystem compares names (case-blind on Windows); or a PATH to the tree, which
    is looked up in the repository the path itself belongs to, so a tree of another repository is found by its path.
    """
    given = Path(name)
    path_like = given.is_absolute() or len(given.parts) > 1
    where = given.resolve() if path_like else main
    registered = worktrees(where if where.is_dir() else main)
    if registered is None:
        return f'git could not list the worktrees of {where}'
    trees = [path.resolve() for path, _ in registered[1:]]
    key = os.path.normcase(str(given.resolve()) if path_like else name)
    found = [tree for tree in trees if os.path.normcase(str(tree) if path_like else tree.name) == key]
    if len(found) == 1:
        return found[0]
    listed = ', '.join(sorted(tree.name for tree in trees)) or 'none'
    return (
        f'{len(found)} linked worktrees of {registered[0][0]} are named {name!r} (its linked trees: {listed}); '
        'name the tree by its directory name or its path'
    )


def _has_origin(root: Path, branch: str) -> bool:
    """Does origin carry this branch at all?"""
    return git_out(root, 'show-ref', '--verify', '--quiet', f'refs/remotes/origin/{branch}') is not None


def _is_ancestor(root: Path, branch: str, of: str) -> bool:
    """Is *branch* an ancestor of *of*? Identity, not content -- see the module docstring."""
    if branch in ('detached', 'HEAD'):
        return False
    return git_out(root, 'merge-base', '--is-ancestor', branch, of) is not None


def authority_for(root: Path, trunk: str) -> str:
    """``origin/<trunk>`` when origin carries it, else *trunk* -- THE REMOTE IS THE AUTHORITY.

    A verdict must not depend on when somebody last fetched. Falls back to the local name rather
    than raising, because a repo with no origin is a legitimate state -- an offline box, a fresh
    init -- and the audit is still meaningful there; it just answers about the only authority
    available, which is what the caller can act on.
    """
    return f'origin/{trunk}' if _has_origin(root, trunk) else trunk


@dataclass(frozen=True)
class Ancestry:
    """Which ref tips are ancestors of a holder, read in ONE ``for-each-ref --merged`` call per run.

    Measured 2026-12-06 (v1: 175 trees, 1141 refs, 17 holders): asking ``merge-base --is-ancestor`` per tip per holder
    meant ~19 000 git processes before the first verdict. Every ref tip is answered by the batch; only a sha no ref
    points at (a detached HEAD) falls back to one ``merge-base`` per holder.
    """

    root: Path
    holders: tuple[str, ...]
    #: Every ref read (``refs/heads/x``) and the commit its tip names, a tag peeled.
    commits: Mapping[str, str]
    #: The refs whose tip is reachable from at least one holder.
    held_refs: frozenset[str]

    @cached_property
    def _tips(self) -> frozenset[str]:
        return frozenset(self.commits.values())

    @cached_property
    def _held(self) -> frozenset[str]:
        return frozenset(self.commits[ref] for ref in self.held_refs if ref in self.commits)

    def held_ref(self, ref: str) -> bool:
        """Whether full refname *ref* (``refs/heads/x``) has its tip on a holder; an unread ref is not held."""
        return ref in self.held_refs

    def held(self, sha: str) -> bool:
        """Whether commit *sha* is an ancestor of (or equal to) at least one holder."""
        if sha in self._tips:
            return sha in self._held
        return any(git_out(self.root, 'merge-base', '--is-ancestor', sha, h) is not None for h in self.holders)


#: The namespaces whose tips :func:`ancestry` reads in one call.
_TIP_SPACES: Final = ('refs/heads/', 'refs/remotes/origin/', 'refs/tags/')
_TIP_FORMAT: Final = '--format=%(refname) %(objectname) %(*objectname)'


def _tips(out: str) -> dict[str, str]:
    rows = (line.split() for line in out.splitlines())
    return {row[0]: row[-1] for row in rows if row[1:]}


def ancestry(root: Path, holders: tuple[str, ...]) -> Ancestry | None:
    """:class:`Ancestry` of *root*'s branch and tag tips against *holders*; ``None`` when git cannot answer.

    git ORs repeated ``--merged`` filters: a ref is listed when its tip is reachable from at least one of them.
    """
    every = git_out(root, 'for-each-ref', _TIP_FORMAT, *_TIP_SPACES)
    merged = [f'--merged={h}' for h in holders]
    held = git_out(root, 'for-each-ref', _TIP_FORMAT, *merged, *_TIP_SPACES) if holders else ''
    if every is None or held is None:
        return None
    return Ancestry(root, holders, _tips(every), frozenset(_tips(held)))


def unmerged_changes(root: Path, base: str, head: str) -> int | None:
    """How many of *head*'s commits have no patch-id equivalent on *base*, or ``None``.

    ``git cherry`` prints ``+`` for a commit whose CHANGE is not in base and ``-`` for one that is,
    so counting the ``+`` lines answers "is this change already there" for a cherry-picked or
    rebased lane, which ancestry cannot.
    """
    out = git_out(root, 'cherry', base, head)
    return None if out is None else sum(1 for line in out.splitlines() if line.startswith('+'))


def classify(root: Path, *, trunk: str | None = None) -> tuple[WorktreeBranch, ...] | None:
    """Classify every worktree's branch into ``trunk`` / ``primary`` / ``fan-out`` / ``stale``.

    * ``trunk`` -- the main checkout's branch, the one branch a session pushes.
    * ``primary`` -- a non-trunk branch that origin CARRIES and that is not fully integrated: a
      SECOND pushable branch, which is the violation this audit exists to make visible.
    * ``fan-out`` -- commits not on origin and not integrated: temporary, must reconcile or go.
    * ``stale`` -- fully contained in the trunk: safe to delete with its tree.

    *trunk* defaults to the MAIN checkout's current branch. Two names, two questions: the identity
    test ("is this worktree the trunk?") uses the LOCAL name, because the main checkout is on
    ``integrate/main`` and not on ``origin/integrate/main``, while INTEGRATION is measured against
    :func:`authority_for`.
    """
    trees = worktrees(root)
    if trees is None or not trees:
        return None
    name = trunk or trees[0][1]
    authority = authority_for(root, name)
    rows: list[WorktreeBranch] = []
    for path, branch in trees:
        if branch == name:
            rows.append(WorktreeBranch(path, branch, 'trunk', 'the one branch a session pushes'))
            continue
        if branch == 'detached':
            rows.append(WorktreeBranch(path, branch, 'fan-out', 'detached HEAD is not a maintained branch'))
            continue
        unmerged = unmerged_changes(path, authority, 'HEAD')
        if unmerged == 0 and _is_ancestor(root, branch, authority):
            rows.append(WorktreeBranch(path, branch, 'stale', 'all commits are in trunk; delete tree and branch'))
        elif _has_origin(root, branch):
            rows.append(
                WorktreeBranch(path, branch, 'primary', 'pushed to origin -- a SECOND pushable branch for one session')
            )
        else:
            rows.append(
                WorktreeBranch(
                    path,
                    branch,
                    'fan-out',
                    f'{"an unreadable number of" if unmerged is None else unmerged} commit(s) not in '
                    f'{authority}; reconcile or delete',
                )
            )
    return tuple(rows)


def origin_branches(root: Path, *, protected: frozenset[str] = DEFAULT_PROTECTED) -> tuple[str, ...] | None:
    """Every ``origin/<name>`` except the protected ones, with the remote prefix stripped."""
    listed = git_out(root, 'for-each-ref', '--format=%(refname:strip=3)', 'refs/remotes/origin')
    if listed is None:
        return None
    return tuple(sorted({n for n in listed.splitlines() if n and n not in protected}))


def survey(root: Path, base: str, *, protected: frozenset[str] = DEFAULT_PROTECTED) -> tuple[OriginBranch, ...] | None:
    """Every origin branch and how many of its CHANGES are not on *base*.

    *base* has no default ON PURPOSE. The branch a lane integrates into is a fact about the lane,
    and defaulting it would compare against a branch the work never targeted -- reporting a lane
    fully merged when nothing of it is. Pass ``origin/main``, not ``main``: the measured gap
    between those two spellings on one box was 0 against 352.
    """
    names = origin_branches(root, protected=protected)
    if names is None:
        return None
    rows = []
    for name in names:
        count = unmerged_changes(root, base, f'origin/{name}')
        if count is None:
            return None
        rows.append(OriginBranch(name, count))
    return tuple(rows)


def orphan_directories(root: Path, *, home: Path | None = None) -> tuple[Path, ...] | None:
    """Directories under *home* that git no longer calls worktrees.

    *home* defaults to the repository's worktree home: the machine's bound ``worktrees`` storage root, else
    ``.claude/worktrees`` (:func:`dev_lab.dev.storage.worktrees_root`). A repo that keeps none has no orphans,
    reported as an empty tuple rather than as an unreadable tree.

    Nested ONE level, because a lane may be named ``feat/<slug>`` and land two directories down: a
    directory whose CHILD is a registered worktree is not itself an orphan.
    """
    from dev_lab.dev.storage import worktrees_root  # noqa: PLC0415 -- storage is heavy; only this sweep reads it

    found = registered_worktrees(root)
    if isinstance(found, str):
        return None
    registered = {tree.path.resolve() for tree in found}
    base = (root / home if home is not None else worktrees_root(root)).resolve()
    if not base.is_dir():
        return ()
    orphans: list[Path] = []
    for entry in sorted(base.iterdir()):
        if not entry.is_dir() or entry.resolve() in registered:
            continue
        if any(child.resolve() in registered for child in entry.iterdir() if child.is_dir()):
            continue
        orphans.append(entry.resolve())
    return tuple(orphans)


def stale_branches(root: Path, *, protected: frozenset[str] = DEFAULT_PROTECTED) -> tuple[str, ...] | None:
    """Local branches with no ``origin/`` counterpart, no upstream, and no worktree holding them.

    A branch checked out SOMEWHERE is live by definition, however odd its name, and deleting a
    checked-out branch is how an agent loses work it has not pushed.
    """
    listed = git_out(root, 'for-each-ref', '--format=%(refname:short)|%(upstream)|%(worktreepath)', 'refs/heads/')
    remotes = git_out(root, 'for-each-ref', '--format=%(refname:short)', 'refs/remotes/origin/')
    if listed is None or remotes is None:
        return None
    published = {name.split('/', 1)[1] for name in remotes.split() if '/' in name}
    stale: list[str] = []
    for row in listed.splitlines():
        name, _, rest = row.partition('|')
        upstream, _, worktree = rest.partition('|')
        if not name or name in protected or worktree.strip() or upstream.strip() or name in published:
            continue
        stale.append(name)
    return tuple(stale)


def debris(root: Path, *, home: Path | None = None, protected: frozenset[str] = DEFAULT_PROTECTED) -> Debris:
    """The whole census as data, so a caller can render it or assert on it."""
    return Debris(
        orphan_directories=orphan_directories(root, home=home),
        stale_branches=stale_branches(root, protected=protected),
    )


#: The door of a submodule checked out at another commit than its tree records (dev-lab#791 wall 2): check out the
#: recorded one; a commit of its own lands in the submodule's repository first.
SUBMODULE_DOOR: Final = (
    'land any commit of its own in the submodule repository, then check out the recorded one: '
    'git -C {tree} submodule update --checkout -- <path>'
)


def gitlinks(tree: Path, paths: tuple[str, ...]) -> tuple[str, ...]:
    """The *paths* that are submodules (gitlinks, mode 160000) in *tree*'s index."""
    if not paths:
        return ()
    out = git_out(tree, 'ls-files', '--stage', '-z', '--', *paths) or ''
    return tuple(row.split('\t', 1)[1] for row in out.split('\0') if row.startswith('160000 '))


def never_checked_out(tree: Path, paths: tuple[str, ...]) -> frozenset[str]:
    """The *paths* that are submodules *tree* never checked out: recorded alike in HEAD and the index, no directory.

    D280 (6), 2026-11-29: a submodule never initialized whose directory is absent shows as `` D <path>`` and read
    as "another commit", whose door cannot run on a submodule never cloned. Nothing of the tree's own is in it, so
    it never keeps a tree; ``python -m dev_lab.dev.netverb -- git -C <tree> submodule update --init -- <path>``
    restores it. A staged change to the gitlink is not this.
    """
    linked = gitlinks(tree, paths)
    if not linked:
        return frozenset()
    staged = git_out(tree, 'diff', '--cached', '--name-only', '-z', 'HEAD', '--', *linked)
    if staged is None:
        return frozenset()
    moved = set(staged.split('\0'))
    return frozenset(p for p in linked if p not in moved and not _populated(tree / p))


def _populated(path: Path) -> bool:
    return path.is_dir() and any(path.iterdir())


def split_drifted(tree: Path, paths: tuple[str, ...]) -> tuple[tuple[str, ...], str]:
    """(*paths* that are real edits, the door for the rest -- submodules at another commit; ``''`` when none)."""
    drifted = gitlinks(tree, paths)
    door = f'submodules at another commit than recorded -- {SUBMODULE_DOOR.format(tree=tree)}' if drifted else ''
    return tuple(p for p in paths if p not in drifted), door


def locked_trees(root: Path) -> frozenset[Path] | None:
    """The resolved paths of every ``git worktree lock``-ed tree of *root*; ``None`` when they could not be read."""
    found = registered_worktrees(root)
    return None if isinstance(found, str) else frozenset(tree.path.resolve() for tree in found if tree.locked)
