"""Trees the worktree door makes: ``--add`` a lane, ``--scratch`` a DISPOSABLE one, ``--discard`` removes it now.

Split from :mod:`dev_lab.dev.reclaim`, which keeps the disposable declaration (:mod:`dev_lab.dev.disposable`)
because its reclaim pass judges such a tree too.

EVERY TREE THIS DOOR MAKES IS WIRED (HOOKS-ARE-WIRED, v1 FAM-14 2026-11-27): under ``extensions.worktreeConfig`` a
``git worktree add`` starts with no ``core.hooksPath`` of its own, so each lane committed, merged and pushed with zero
family stages. :func:`lane` adds the branch, bootstraps the tree's venv and installs its hooks; :func:`scratch`
installs the hooks of its detached tree. A tree the door could not wire is reported ``FAILED`` by name.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING

import lab_commons.launch as _door
from lab_commons.proc import kill_process_tree

from dev_lab.dev import heavybox, nativelane, sessionworktrees, venvcurrent, venvfollow, venvshare
from dev_lab.dev._git_config import ConfigWriteError
from dev_lab.dev.checkout import git_answer, git_out, locked_trees, worktrees, worktrees_or_why
from dev_lab.dev.disposable import disposable_base, marker
from dev_lab.dev.hook_install import HookInstallError, install
from dev_lab.dev.native_session import session_of
from dev_lab.dev.reclaim import (
    LIVE_REASON,
    declared_generated,
    delete_whole,
    occupancy,
    repository_at,
    scrap_unsaved,
)
from dev_lab.dev.sessioncheck import integration_wall
from dev_lab.dev.venvpath import running_interpreter
from dev_lab.dev.venvpointer import homes, named
from dev_lab.dev.worktreeplace import home as worktree_home
from dev_lab.dev.worktreeunbare import unbare

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ['bootstrap', 'discard', 'lane', 'scratch']


def _scratch_path(root: Path, name: str, home: Path | None, door: str) -> tuple[Path, Path] | str:
    """(main checkout, ``<home>/<name>``) when *name* is one plain segment and git reads *root*; else the refusal.

    Each cause is refused on its own with its door: *door* is the verb template (``--discard {}``) filled with the
    bare name. *home* None is the repository's worktree home (:func:`dev_lab.dev.worktreeplace.home`).
    """
    if name in {'', '.', '..'} or any(sep in name for sep in '/\\:'):
        bare = Path(name.replace('\\', '/')).name or '<name>'
        return (
            f"refused: {name!r} is not one plain directory name -- give the tree's bare name under the worktree "
            f'home: {door.format(bare)}'
        )
    trees = worktrees_or_why(root)
    if isinstance(trees, str) or not trees:
        return (
            f'refused: git cannot read the worktrees of {root} ({trees or "no worktree listed"}) -- run from the '
            f'repository or pass --root <checkout>'
        )
    main = trees[0][0].resolve()
    return main, (main / home if home is not None else worktree_home(main)) / name


def scratch(root: Path, name: str, sha: str, *, home: Path | None = None) -> str:
    """Make a DETACHED tree ``<home>/<name>`` of *root*'s main checkout at *sha* and declare it DISPOSABLE.

    The throwaway comparison checkout (a base to diff tests against): its untracked and ignored content is scratch,
    so :func:`discard` removes it, and :func:`reclaim` once it is quiet, with no landing to wait for. One line --
    ``made ...`` or ``refused: ...`` quoting git, a failed add rolled back and its ``Door:`` line after.
    """
    place = _scratch_path(root, name, home, '--scratch {} <sha>')
    if isinstance(place, str):
        return place
    main, tree = place
    if tree.exists():
        return f'refused: {tree} already exists'
    added, why = git_answer(main, 'worktree', 'add', '--detach', str(tree), sha, timeout=ADD_TIMEOUT_S)
    if added is None:
        return f'refused: {why}{_rolled_back(main, tree)}\n  Door: fix the cause git names, then --scratch {name} <sha>'
    unbare(tree)
    commit = (git_out(tree, 'rev-parse', 'HEAD') or '').strip()
    declared = marker(tree)
    if not commit or declared is None:
        return f'FAILED   {tree} was made but not declared disposable; it is an ordinary lease'
    declared.write_text(commit + '\n', encoding='utf-8')
    if unwired := _wire(tree):
        return unwired
    return f'made     {tree}  [detached {commit[:12]}, disposable, hooks wired]'


def _wire(tree: Path) -> str:
    """Install *tree*'s hook shims; ``''`` when it is protected, else the ``FAILED`` line naming why."""
    try:
        install(tree)
    except (HookInstallError, ConfigWriteError, subprocess.SubprocessError, OSError) as why:
        return f'FAILED   {tree} was made but its hooks are not wired: {why}'
    return ''


#: Seconds ``git worktree add`` may take: it checks out the whole tree, measured past 120 s on a loaded box
#: (2026-11-30), where the 30 s bound of a ref read killed it mid-checkout.
ADD_TIMEOUT_S = 900


def _has_branch(main: Path, branch: str) -> bool:
    return git_answer(main, 'rev-parse', '--verify', '--quiet', f'refs/heads/{branch}')[0] is not None


def _rolled_back(main: Path, tree: Path, branch: str = '') -> str:
    """Undo a ``worktree add`` that failed part way; the clause saying nothing is left, or what still stands.

    Its registration (locked ``initializing`` or not), its directory and the *branch* it created (``-b``) all go.
    """
    git_answer(main, 'worktree', 'remove', '--force', '--force', str(tree))
    if tree.exists():
        delete_whole(tree)
    git_answer(main, 'worktree', 'prune')
    made = bool(branch) and _has_branch(main, branch)
    if made:
        git_answer(main, 'branch', '-D', branch)
        made = _has_branch(main, branch)
    left = [f'tree {tree}'] * tree.exists() + [f'branch {branch}'] * made
    return f'; left standing: {", ".join(left)}' if left else '; rolled back, nothing left'


#: Seconds of WORK a lane's venv bootstrap may take: a cold one resolves and installs the whole lock. The box queue is
#: not work: the native build's wait for admission is bounded by the box itself (:data:`heavybox.BUILD_WAIT_S`).
BOOTSTRAP_TIMEOUT_S = 1800
#: Seconds between two reads of whether the child ended and whether the box admitted its native build.
ADMISSION_POLL_S = 10.0


def bootstrap(
    tree: Path,
    *,
    admitted: Callable[[], bool] | None = None,
    clock: Callable[[], float] = time.monotonic,
    poll_s: float = ADMISSION_POLL_S,
) -> int:
    """The tree's own venv, through the family door: ``<this python> -m dev_lab.dev.dep --bootstrap <tree>``.

    The deadline covers WORK, never the box queue (v1 #2366 122692: cargo was still compiling after a MEMORY-WAIT
    when an 1800 s timer counting the wait fired). Until the box admits the native build (*admitted*, default
    :func:`heavybox.build_admitted`) the bound is :data:`BOOTSTRAP_TIMEOUT_S` plus the box's own queue bound -- the
    box decides admission and refuses past it, this only backstops; once admitted the work deadline restarts at
    :data:`BOOTSTRAP_TIMEOUT_S`. Past it the child's tree is stopped and ``TimeoutExpired`` raised.
    """
    argv = [running_interpreter(), '-m', 'dev_lab.dev.dep', '--bootstrap', str(tree)]
    is_admitted = admitted or (lambda: heavybox.build_admitted(tree))
    child = _door.popen(argv, cwd=tree)
    deadline = clock() + BOOTSTRAP_TIMEOUT_S + heavybox.BUILD_WAIT_S
    seen = False
    while True:
        try:
            return 0 if child.wait(timeout=poll_s) == 0 else 1
        except subprocess.TimeoutExpired:
            pass
        if not seen and is_admitted():
            seen, deadline = True, clock() + BOOTSTRAP_TIMEOUT_S
        if clock() >= deadline:
            kill_process_tree(child.pid)
            raise subprocess.TimeoutExpired(argv, BOOTSTRAP_TIMEOUT_S)


def _timed_out(tree: Path, branch: str, base: str) -> str:
    """The ``TIMEOUT`` line of a lane whose bootstrap outran its work deadline (v1 #2366): state, door.

    The timer covers the whole bootstrap -- a native build queued for the box, a cross-volume copy, the bytecode
    compile -- so a kit can land just before it fires, or a build it started can still be running. The line names the
    tree and branch (kept), the published generation and whether it is current for the tree's inputs, and what the
    wait was on (the build lock's holder, a build still marked :data:`~dev_lab.dev.venvcurrent.BUILDING`, or nothing).
    A current kit is continued in place (its hooks wired); otherwise the door is the same lane's ``dep --bootstrap``
    once the holder is gone -- never a discard, a second ``--add`` or a competing build.
    """
    env = named(tree)
    current = env is not None and venvfollow.stale(tree) is None
    builds = sorted(
        str(mark.with_name(mark.name.removesuffix(venvcurrent.BUILDING)))
        for home in homes(tree)
        for mark in home.glob(f'*{venvcurrent.BUILDING}')
        if venvcurrent.building(mark.with_name(mark.name.removesuffix(venvcurrent.BUILDING)))
    )
    holder = venvcurrent.build_holder(tree)
    waits = holder or (f'a build still marked building: {", ".join(builds)}' if builds else 'nothing (no build runs)')
    head = (
        f'TIMEOUT  {tree} was made [{branch} from {base}, kept] but its bootstrap outran its '
        f'{BOOTSTRAP_TIMEOUT_S} s work deadline (box queue not counted) and was stopped; '
        f'venv generation {env.name if env else "(none published)"} '
        f'({"current" if current else "NOT current"}); waiting on: {waits}; never discard the lane or rerun --add'
    )
    dep = f'`{running_interpreter()} -m dev_lab.dev.dep --bootstrap {tree}`'
    then = f'{"wait for it, then " if holder or builds else ""}run {dep}'
    if not current:
        return f'{head}; {then} then `{running_interpreter()} -m dev_lab.dev.hook_install --repo {tree} --install`'
    if wired := _wire(tree):
        return f'{head}; {wired}'
    pending = nativelane.refusal(tree, env) if env is not None else None
    tail = f'; {pending}' if pending else (f'; natives still building -- {then}' if holder or builds else '')
    return f'{head}; the published kit is current, so the lane continues: hooks wired{tail}'


def _lane_refusal(main: Path, tree: Path, branch: str) -> str | None:
    """Why no lane is cut: the main checkout off its integration branch first, then a tree or branch that stands."""
    if (wall := integration_wall(main)) is not None:
        return wall
    if tree.exists():
        return f'{tree} already exists'
    if _has_branch(main, branch):
        return f'branch {branch} already exists -- pick a new name or remove it first'
    return None


def lane(
    root: Path,
    name: str,
    branch: str,
    base: str,
    *,
    home: Path | None = None,
    venv: Callable[[Path], int] = bootstrap,
    session: Callable[[], str] = session_of,
    cap: Callable[[], int | None] = sessionworktrees.declared_cap,
) -> str:
    """Make the lane ``<home>/<name>`` on a NEW *branch* cut from *base*, bootstrap its venv and wire its hooks.

    One line: ``made ...``, ``refused: ...`` (nothing made), or ``FAILED ...`` (the tree stands, named unwired). A main
    checkout off its integration branch refuses first (``MAIN-CHECKOUT-ON-INTEGRATION``, v1 #1187): a lane is cut
    only beside a main checkout that holds integration; the tree the door is asked from does not matter.
    """
    place = _scratch_path(root, name, home, '--add {} <branch> <base>')
    if isinstance(place, str):
        return place
    main, tree = place
    owner, capped = sessionworktrees.claim(main, session, cap)
    if (refused := _lane_refusal(main, tree, branch) or capped) is not None:
        return f'refused: {refused}'
    added, why = git_answer(main, 'worktree', 'add', '-b', branch, str(tree), base, timeout=ADD_TIMEOUT_S)
    if added is None:
        return f'refused: {why}{_rolled_back(main, tree, branch)}'
    unbare(tree)
    sessionworktrees.mark(tree, owner)
    try:
        exited = venv(tree)
    except subprocess.TimeoutExpired:
        return _timed_out(tree, branch, base)
    if exited != 0:
        return (
            f'FAILED   {tree} was made but its venv was not: the bootstrap exited {exited}; run '
            f'`{running_interpreter()} -m dev_lab.dev.dep --bootstrap {tree}` then '
            f'`{running_interpreter()} -m dev_lab.dev.hook_install --repo {tree} --install`'
        )
    made = _wire(tree) or f'made     {tree}  [{branch} from {base}, venv bootstrapped, hooks wired]'
    warned = sessionworktrees.held_line(main, owner, cap())
    return f'{made}\n{warned}' if warned else made


def discard(root: Path, name: str, *, home: Path | None = None, occupied: Callable[[Path], bool] | None = None) -> str:
    """Remove the DISPOSABLE tree ``<home>/<name>`` of *root*'s main checkout now; one line, ``removed`` or why not.

    Refused: a path that is not a registered linked worktree, a main checkout or repository
    (:func:`repository_at`), a tree :func:`scratch` did not declare, a locked one, one with a tracked change or a
    HEAD no ref holds, one any process works in, executes from or reads (:func:`occupancy`, the asker's own family
    included), one holding run outputs (a writer defect), and a LENDER (:func:`dev_lab.dev.venvshare.lends`: another
    worktree's overlay borrows its environment; the line names that borrower's doors). Submodule checkouts inside it
    go with it: git keeps their repositories in the tree's admin directory, which the prune removes.
    """
    place = _scratch_path(root, name, home, '--discard {}')
    if isinstance(place, str):
        return place
    locked = locked_trees(root)
    trees = worktrees(root)
    if locked is None or trees is None:
        return f'refused: git cannot read the worktrees of {root} -- run from the repository or pass --root <checkout>'
    main, tree = place[0], place[1].resolve()
    if tree not in {path.resolve() for path, _ in trees[1:]}:
        return f'refused: {tree} is not a linked worktree of {main}'
    base = disposable_base(tree)
    reason = (
        repository_at(main, tree)
        or (
            ''
            if base
            else f'not declared disposable -- only a tree made by --scratch is discarded; an ordinary or '
            f'detached tree holding nothing unlanded goes by: --remove {name}; one holding unlanded work, '
            f'untracked files included, on the user words: --remove {name} --approved "<the user words>"'
        )
        or ('locked (git worktree unlock first)' if tree in locked else '')
        or sessionworktrees.foreign(tree)
        or scrap_unsaved(tree, base, declared_generated(main))
        or (LIVE_REASON if (occupied or occupancy())(tree) else '')
        or venvshare.lends(tree)
    )
    if reason:
        return f'refused: {tree} ({reason})'
    if refused := delete_whole(tree):
        return refused.replace('{label}', str(tree))
    git_out(main, 'worktree', 'prune')
    return f'removed  {tree}'
