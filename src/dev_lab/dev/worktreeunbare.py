"""A LINKED WORKTREE OF A REPO WHOSE SHARED CONFIG SAYS ``core.bare = true`` IS GIVEN ITS OWN ``bare = false``.

A repository whose shared ``.git/config`` carries ``core.bare = true`` (lab-commons, measured 2026-12-08) leaves a
new linked worktree unable to run ANY git command: git reads the shared flag and refuses the tree as a work tree.
The fix is git's own per-worktree configuration: ``extensions.worktreeConfig = true`` in the shared config, then
``core.bare = false`` in ``<gitdir>/worktrees/<name>/config.worktree``. :func:`unbare` writes both, from the files
alone -- no git command can run inside the tree before it -- and says so on stderr. Called by every worktree
creation dev-lab owns: ``worktrees --add``, ``--scratch`` and the target check of ``dep`` (``--bootstrap``).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from lab_commons.log import emit

__all__ = ['unbare']


def _config(file: Path, *args: str) -> str | None:
    """``git config --file <file> <args>``'s stdout, or ``None`` when it exits non-zero."""
    done = subprocess.run(
        ['git', 'config', '--file', str(file), *args],  # noqa: S607 -- git from PATH, as every checkout door
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )
    return done.stdout.strip() if done.returncode == 0 else None


def _gitdir(tree: Path) -> Path | None:
    """The admin directory a linked worktree's ``.git`` file names; ``None`` for a main checkout or no checkout."""
    dotgit = tree / '.git'
    if not dotgit.is_file():
        return None
    said = dotgit.read_text(encoding='utf-8').strip()
    if not said.startswith('gitdir:'):
        return None
    gitdir = Path(said.removeprefix('gitdir:').strip())
    return gitdir if gitdir.is_absolute() else (tree / gitdir).resolve()


def unbare(tree: Path) -> None:
    """Give the linked worktree *tree* ``core.bare = false`` when the shared config says ``true``; else nothing."""
    gitdir = _gitdir(tree)
    if gitdir is None or not (gitdir / 'commondir').is_file():
        return
    common = Path((gitdir / 'commondir').read_text(encoding='utf-8').strip())
    shared = (common if common.is_absolute() else gitdir / common).resolve() / 'config'
    own = gitdir / 'config.worktree'
    if _config(shared, '--bool', 'core.bare') != 'true' or _config(own, '--bool', 'core.bare') == 'false':
        return
    _config(shared, 'extensions.worktreeConfig', 'true')
    _config(own, 'core.bare', 'false')
    emit(
        f'[worktree] {shared} sets core.bare = true, which leaves a linked worktree unable to run git: wrote '
        f'core.bare = false into {own} (extensions.worktreeConfig enabled)',
        err=True,
    )
