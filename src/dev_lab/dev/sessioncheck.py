"""THE SESSION-START SELF-CHECK: what a session in a family repo must know before it works, each with its door.

Run by :mod:`dev_lab.dev.machinehooks` from the machine's dev-lab environment, so a checkout whose own kit is frozen
still hears it. Each check is silent when it holds:

* ``MAIN-CHECKOUT-ON-INTEGRATION`` (user ruling 2026-11-30) -- the MAIN checkout of the repo stays on its declared
  integration branch and lanes are worktrees. A main checkout detached or on another branch is said with its door:
  remove the worktree holding the integration branch, when one does, then switch the main checkout to it;
* ``ENV-FITS-ITS-PROJECT`` -- the checkout's own environment runs a Python its ``requires-python`` admits;
* the repository's object store within its pack and loose thresholds (:func:`dev_lab.dev.repomaint.wall`).

The checkout volume's ``[storage]`` floor is :mod:`dev_lab.dev.volumefloor`'s, said by ``devhost session-start``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from dev_lab.dev import repomaint
from dev_lab.dev._dep_python import env_fits, env_version, requires_python
from dev_lab.dev.checkout import git_out
from dev_lab.dev.checkoutfollow import integration
from dev_lab.dev.venvfollow import venv_python
from dev_lab.dev.venvpath import running_interpreter

__all__ = ['MAIN_RULE', 'env_wall', 'integration_wall', 'lines', 'main_checkout']

MAIN_RULE: Final = 'MAIN-CHECKOUT-ON-INTEGRATION'


def main_checkout(tree: Path) -> Path | None:
    """The main checkout of the repository *tree* belongs to; ``None`` outside a repository."""
    common = git_out(tree, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    return Path(common.strip()).parent if common else None


def _holder(main: Path, branch: str) -> Path | None:
    """The worktree that has *branch* checked out, from ``git worktree list``; ``None`` when none does."""
    current: Path | None = None
    for line in (git_out(main, 'worktree', 'list', '--porcelain') or '').splitlines():
        if line.startswith('worktree '):
            current = Path(line.removeprefix('worktree '))
        elif line == f'branch refs/heads/{branch}':
            return current
    return None


def integration_wall(tree: Path) -> str | None:
    """The line saying the main checkout of *tree*'s repo is off its integration branch; ``None`` when it is on it."""
    main = main_checkout(tree)
    if main is None or (name := integration(main)) is None:
        return None
    branch = (git_out(main, 'symbolic-ref', '--quiet', '--short', 'HEAD') or '').strip()
    if branch == name:
        return None
    head = (git_out(main, 'rev-parse', '--short', 'HEAD') or '').strip()
    state = f'on {branch}' if branch else f'detached at {head}'
    switch = f'git -C {main.as_posix()} switch {name}'
    holder = _holder(main, name)
    if holder is not None and holder.resolve() != main.resolve():
        door = (
            f'the worktree {holder.as_posix()} holds {name}: land or move its work, remove it '
            f'({running_interpreter()} -m dev_lab.dev.worktrees --root {main.as_posix()} --remove {holder.name}), '
            f'then {switch}'
        )
    else:
        door = switch
    said = f'the main checkout {main.as_posix()} is {state}, not its integration branch {name}'
    return f'{MAIN_RULE}: {said}. Door: {door}'


def env_wall(root: Path, python: Path) -> str | None:
    """The line saying *python*'s environment misfits *root*'s ``requires-python``; ``None`` when fit or absent."""
    if not python.is_file() or env_fits(root, str(python)):
        return None
    built = '.'.join(map(str, env_version(str(python)) or ()))
    return (
        f'ENV-FITS-ITS-PROJECT: {python.as_posix()} runs Python {built}, which {root.as_posix()} refuses '
        f'(requires-python {requires_python(root)}). Door: {running_interpreter()} -m dev_lab.dev.dep --bootstrap '
        f'{root.as_posix()}'
    )


def lines(cwd: Path) -> list[str]:
    """Every session-start line for a session whose cwd is *cwd*; ``[]`` outside a repository or when all hold."""
    top = git_out(cwd, 'rev-parse', '--show-toplevel')
    if top is None:
        return []
    root = Path(top.strip())
    return [said for said in (integration_wall(root), env_wall(root, venv_python(root)), repomaint.wall(root)) if said]
