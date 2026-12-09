"""Verify tests the tree it is run in: every package of ``src/`` must import from THIS checkout (#1429).

A worktree whose interpreter is another checkout's venv (an editable install pointing at the MAIN checkout's
``src/``) measured the main tree and reported a false PASS for the worktree. Before anything runs, each top-level
package under ``<root>/src`` is resolved WITHOUT importing it; one that resolves outside *root*, or not at all, is
refused with the door: bootstrap this tree's own environment.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from importlib.machinery import ModuleSpec

__all__ = ['foreign_import_refusal']


def _located(spec: ModuleSpec | None) -> Path | None:
    """The directory *spec* loads from, or ``None`` when it names none."""
    if spec is None:
        return None
    if spec.submodule_search_locations:
        return Path(next(iter(spec.submodule_search_locations))).resolve()
    return Path(spec.origin).resolve().parent if spec.origin else None


def foreign_import_refusal(
    root: Path, *, find: Callable[[str], ModuleSpec | None] = importlib.util.find_spec
) -> str | None:
    """The refusal when a ``src/`` package of *root* would import from elsewhere; ``None`` when all are its own."""
    src = root / 'src'
    names = sorted(p.parent.name for p in src.glob('*/__init__.py')) if src.is_dir() else []
    here = src.resolve()
    for name in names:
        where = _located(find(name))
        if where is not None and where.is_relative_to(here):
            continue
        found = f'resolves to {where}' if where is not None else 'is not importable'
        return (
            f'verify: refused -- package {name} {found}, not {here / name}: this interpreter ({sys.executable}) '
            f"would test another checkout. Door: bootstrap this tree's env "
            f'(python -m dev_lab.dev.dep --bootstrap {root}), then run verify with it'
        )
    return None
