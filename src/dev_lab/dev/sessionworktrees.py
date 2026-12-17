"""SESSION-WORKTREE-CAP: the most live linked worktrees one agent session holds in one checkout.

The cap is ``[dev] session_worktrees`` (:data:`dev_lab.dev.devschema.SESSION_WORKTREES`): the family default in
``family.toml``, a host's own value over it, read through :func:`dev_lab.dev.devdeclared.this_machine`. A lane cut by
:func:`dev_lab.dev.scratchtree.lane` records its session in its OWN git admin directory (:data:`SESSION_MARK`), so
the record is born with the registration and goes with its prune -- no second registry to drift from
``git worktree list``. A session already holding the cap is refused a new lane, naming the cap, its live lanes and
the door that frees one; from :func:`warn_at` (half the cap, at least one) each new worktree is told the count
(:func:`held_line`). EVERY worktree a session adds is marked, not only a lane: the post-checkout row and the agent
guard of :mod:`dev_lab.dev.sessionworktreeguard` see a raw ``git worktree add``. A tree marked by ANOTHER session
that a hook heard within :data:`dev_lab.dev._scratch_owners.LIVE_S` is that session's (:func:`foreign`): no other
session's removal door takes it; an owner gone that long frees it.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Final

from dev_lab.dev import devdeclared
from dev_lab.dev._scratch_owners import live
from dev_lab.dev.checkout import worktrees
from dev_lab.dev.devschema import SESSION_WORKTREES
from dev_lab.dev.gitdirs import git_dir
from dev_lab.dev.native_session import session_of
from dev_lab.dev.venvpath import running_interpreter

__all__ = [
    'SESSION_MARK',
    'claim',
    'declared_cap',
    'foreign',
    'held',
    'held_line',
    'mark',
    'me',
    'owner',
    'refusal',
    'stop_line',
    'warn_at',
]

#: The file in a lane's own git admin directory holding the session that cut it.
SESSION_MARK: Final = 'dev-lab-session'


def declared_cap() -> int | None:
    """The ``[dev] session_worktrees`` of this machine; ``None`` when undeclared or unreadable (no cap)."""
    try:
        cap = devdeclared.this_machine().get(SESSION_WORKTREES)
    except OSError, ValueError:
        return None
    return cap if isinstance(cap, int) and not isinstance(cap, bool) else None


def _marker(tree: Path) -> Path | None:
    """*tree*'s own admin-directory mark, read from git's files (no subprocess: the Stop census asks every lane)."""
    own = git_dir(tree) if (tree / '.git').exists() else None
    return own / SESSION_MARK if own is not None else None


def mark(tree: Path, session: str) -> None:
    """Record *session* as the one that cut lane *tree*."""
    if session and (path := _marker(tree)) is not None:
        path.write_text(session, encoding='utf-8')


def owner(tree: Path) -> str:
    """The session that marked *tree*; ``''`` for an unmarked or unreadable tree."""
    path = _marker(tree) if tree.is_dir() else None
    try:
        return path.read_text(encoding='utf-8').strip() if path and path.is_file() else ''
    except OSError:
        return ''


def me() -> str:
    """The running native session; ``''`` outside a harness or under a bad identity (it owns nothing)."""
    try:
        return session_of()
    except ValueError:
        return ''


def foreign(tree: Path, session: str | None = None) -> str:
    """Why *tree* is not *session*'s to remove: another LIVE session marked it; ``''`` when it may go."""
    held_by = owner(tree)
    session = me() if session is None else session
    if not held_by or held_by == session or not live(held_by):
        return ''
    return (
        f'held by live session {held_by} (SESSION-WORKTREE-CAP: a worktree belongs to the session that made it) '
        '-- ask that session to land and remove it, or wait until it ends (an hour with no hook from it frees it)'
    )


def warn_at(cap: int) -> int:
    """The count from which a new worktree is told how many its session holds: half the cap, at least one."""
    return max(1, cap // 2)


def _doors(trees: list[Path]) -> str:
    return ' or '.join(f'{running_interpreter()} -m dev_lab.dev.worktrees --remove {tree.name}' for tree in trees)


def held_line(main: Path, session: str, cap: int | None) -> str | None:
    """``<n> of <cap> worktrees held by this session: ...`` once *session* holds :func:`warn_at` or more."""
    trees = held(main, session) if session and cap is not None else []
    if cap is None or len(trees) < warn_at(cap):
        return None
    names = ', '.join(tree.name for tree in trees)
    return f'{len(trees)} of {cap} worktrees held by this session: {names}; land and remove one: {_doors(trees)}'


def stop_line(root: Path) -> str | None:
    """The running session's count in *root*'s checkout for the Stop reap line; ``None`` when it holds none."""
    found, session = worktrees(root), me()
    if not found or not session or not (trees := held(found[0][0], session)):
        return None
    cap = declared_cap()
    if said := held_line(found[0][0], session, cap):
        return said
    names = ', '.join(tree.name for tree in trees)
    return f'{len(trees)} of {cap if cap is not None else "uncapped"} worktrees held by this session: {names}'


def held(main: Path, session: str) -> list[Path]:
    """The live linked worktrees of *main* that *session* cut."""
    return [tree for tree, _ in (worktrees(main) or [])[1:] if owner(tree) == session]


def refusal(main: Path, session: str, cap: int | None) -> str | None:
    """Why *session* may not cut another lane in *main*: it already holds *cap* live ones; ``None`` otherwise."""
    if not session or cap is None:
        return None
    trees = held(main, session)
    if len(trees) < cap:
        return None
    names = ', '.join(tree.name for tree in trees)
    return (
        f'SESSION-WORKTREE-CAP: this session already holds {len(trees)} live worktree(s) in {main.as_posix()} '
        f'({names}) and [dev] {SESSION_WORKTREES} = {cap} -- land one (commit, push, merge) and remove it: '
        f'{_doors(trees)}'
    )


def claim(main: Path, session: Callable[[], str], cap: Callable[[], int | None]) -> tuple[str, str | None]:
    """The session about to cut a lane in *main*, and why it may not (:func:`refusal`); a bad identity refuses."""
    try:
        owner = session()
    except ValueError as unnamed:  # a misconfigured harness identity refuses, never bypasses the cap
        return '', str(unnamed)
    return owner, refusal(main, owner, cap())


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)
