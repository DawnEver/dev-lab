"""A LINKED WORKTREE OF A REPO WHOSE SHARED CONFIG SAYS ``core.bare = true`` IS GIVEN ITS OWN ``bare = false``.

A repository whose shared ``.git/config`` carries ``core.bare = true`` (lab-commons, measured 2026-12-08) leaves a
new linked worktree unable to run ANY git command: git reads the shared flag and refuses the tree as a work tree.
The fix is git's own per-worktree configuration: ``extensions.worktreeConfig = true`` in the shared config, then
``core.bare = false`` in ``<gitdir>/worktrees/<name>/config.worktree``. :func:`unbare` writes both, from the files
alone -- no git command can run inside the tree before it -- and says so on stderr. Called by every worktree
creation dev-lab owns: ``worktrees --add``, ``--scratch`` and the target check of ``dep`` (``--bootstrap``) -- and,
for a raw ``git worktree add`` that reaches none of them (B44), the ``unbare`` post-checkout row (:func:`main`), the
one event a new worktree fires; git runs it with the tree's ``GIT_DIR`` and ``GIT_WORK_TREE`` set, so it runs.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

import lab_commons.launch as _door
from lab_commons.log import emit

__all__ = ['main', 'unbare']


def _config(file: Path, *args: str) -> str | None:
    """``git config --file <file> <args>``'s stdout, or ``None`` when it exits non-zero."""
    done = _door.run(
        ['git', 'config', '--file', str(file), *args],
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
        f'core.bare = false into {own} (extensions.worktreeConfig enabled)\n'
        f'Door: a tree this did not reach is repaired by python -m dev_lab.dev.dep --bootstrap {tree}',
        err=True,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """The post-checkout row: :func:`unbare` the checkout git runs the hook in; never refuses the checkout."""
    del argv  # git passes the old and new heads and the branch flag; the tree is the cwd
    unbare(Path.cwd())
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
