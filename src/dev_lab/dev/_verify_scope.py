"""WHICH LINT STEPS A RUN TAKES: the tree's own for a full run, the change's for a targeted one (ruling D653).

A targeted ``verify`` names tests, and the four tree-wide steps ran before them: minutes of a memory claim, and a red
over files nobody touched, so a small host never reached the tests it asked for. Under a selection each step is given
the files the change touches since its base (:func:`dev_lab.dev.judges.change_of`): ruff and the spelling check those
files, pyright the lines written in them (:mod:`dev_lab.dev.typechanged`). A step with no file of its kind is left out.
A change no base can be found for is judged as the tree is.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from dev_lab.dev.judges import change_of
from dev_lab.dev.selection import is_targeted

__all__ = ['scoped_steps']

type Steps = tuple[tuple[str, tuple[str, ...]], ...]

#: A command line's room for file names (Windows allows 32 767 characters): a change past it is judged as the tree.
_ROOM: Final = 24_000


def scoped_steps(root: Path, steps: Steps, pytest_args: tuple[str, ...]) -> Steps:
    """*steps* as this run takes them: whole for a full run, over the change's files for a targeted one."""
    change = change_of(root) if is_targeted(root, pytest_args) else None
    if change is None:
        return steps
    base, changed = change
    files = tuple(path for path in changed if (root / path).is_file())
    python = tuple(path for path in files if path.endswith(('.py', '.pyi')))
    if sum(len(path) + 3 for path in files) > _ROOM:
        return steps
    out: list[tuple[str, tuple[str, ...]]] = []
    for name, arguments in steps:
        if arguments[0] == 'ruff':
            if python:
                out.append((name, (*(one for one in arguments if one != '.'), *python)))
        elif name == 'typos':
            if files:
                out.append((name, (*arguments, *files)))
        elif name == 'pyright':
            if python:
                out.append((name, ('dev_lab.dev.typechanged', base)))
        else:
            out.append((name, arguments))
    return tuple(out)


# ORIGINAL: 2027-01-01, a targeted verify's lint steps judge its change (ruling D653)
__provenance__ = ('original',)
