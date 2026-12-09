"""SESSION-WORKTREE-CAP: the most live linked worktrees one agent session holds in one checkout.

The cap is ``[dev] session_worktrees`` (:data:`dev_lab.dev.devschema.SESSION_WORKTREES`): the family default in
``family.toml``, a host's own value over it, read through :func:`dev_lab.dev.devdeclared.this_machine`. A lane cut by
:func:`dev_lab.dev.scratchtree.lane` records its session in its OWN git admin directory (:data:`SESSION_MARK`), so
the record is born with the registration and goes with its prune -- no second registry to drift from
``git worktree list``. A session already holding the cap is refused a new lane, naming the cap, its live lanes and
the door that frees one.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Final

from dev_lab.dev import devdeclared
from dev_lab.dev.checkout import git_out, worktrees
from dev_lab.dev.devschema import SESSION_WORKTREES
from dev_lab.dev.venvpath import running_interpreter

__all__ = ['SESSION_MARK', 'claim', 'declared_cap', 'held', 'mark', 'refusal']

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
    path = (git_out(tree, 'rev-parse', '--path-format=absolute', '--git-path', SESSION_MARK) or '').strip()
    return Path(path) if path else None


def mark(tree: Path, session: str) -> None:
    """Record *session* as the one that cut lane *tree*."""
    if session and (path := _marker(tree)) is not None:
        path.write_text(session, encoding='utf-8')


def held(main: Path, session: str) -> list[Path]:
    """The live linked worktrees of *main* that *session* cut."""
    found = []
    for tree, _ in (worktrees(main) or [])[1:]:
        path = _marker(tree) if tree.is_dir() else None
        try:
            if path and path.is_file() and path.read_text(encoding='utf-8').strip() == session:
                found.append(tree)
        except OSError:
            continue
    return found


def refusal(main: Path, session: str, cap: int | None) -> str | None:
    """Why *session* may not cut another lane in *main*: it already holds *cap* live ones; ``None`` otherwise."""
    if not session or cap is None:
        return None
    trees = held(main, session)
    if len(trees) < cap:
        return None
    names = ', '.join(tree.name for tree in trees)
    doors = ' or '.join(f'{running_interpreter()} -m dev_lab.dev.worktrees --remove {tree.name}' for tree in trees)
    return (
        f'this session already holds {len(trees)} live worktree(s) in {main.as_posix()} ({names}) and '
        f'[dev] {SESSION_WORKTREES} = {cap} -- land one (commit, push, merge) and remove it: {doors}'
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
