"""The byte rules: build caches in FINISHED run trees, and the served checkouts' non-current venvs.

User order 2026-12-05: an account sat at 1001/1000 GB and retention deleted 0 paths.

Split from :mod:`dev_lab.dev.retentionplan` (MODULE-SIZE-ALARM); its module docstring states the rules:

* ``build-cache-finished``: a run tree retention KEEPS although its run is FINISHED (every part recorded, not live, no
  job of it queued or running -- a failed run cited within ``failed_keep``) still holds what its jobs built:
  :data:`TREE_CACHES` (``output/`` among them) and every ``__pycache__``. A verdict never reads them, and a re-run
  rebuilds them, so they go and the tree's sources and streams stay. A tree in flight is never entered.
* ``venv-not-current`` (the streamed rule of :mod:`dev_lab.dev.accountsweep`, now every tick too): a
  ``<root>/repos/<repo>/.venvs/<name>`` the repo's ``.venv`` pointer does not name, past ``min_age`` and not being
  built. A checkout holding a commit on no remote is SALVAGED, never touched (``hpcaccount salvage``): none of its
  venvs goes, and the plan's note names it.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev._retention_paths import Doomed, age, entries
from dev_lab.dev.venvcurrent import BUILD_WALL_S, BUILDING
from dev_lab.dev.venvpointer import HOME as ENVS_HOME
from dev_lab.dev.venvpointer import POINTER

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = [
    'CACHE_RULE', 'PYCACHE', 'TREE_CACHES', 'VENV_RULE', 'byte_rules', 'finished_tree_caches', 'venvs_not_current',
]  # fmt: skip

CACHE_RULE: Final = 'build-cache-finished'
VENV_RULE: Final = 'venv-not-current'
#: What a run's jobs build inside its tree, relative to it: the cargo target, the checkout's native build, and the
#: run's ``output/`` (records, stores, exports a verdict never reads -- user order 2026-12-05).
TREE_CACHES: Final = ('rust/target', '.lab-native', 'output')
#: Python's bytecode cache, wherever it lies in a tree.
PYCACHE: Final = '__pycache__'
#: Never walked for a bytecode cache: git's own, and what goes whole by :data:`TREE_CACHES`.
_UNWALKED: Final = frozenset({'.git', 'target', '.lab-native', 'output', '.lab-ci'})


def _pycaches(tree: Path) -> list[Path]:
    found: list[Path] = []
    for here, dirs, _ in os.walk(tree):
        if PYCACHE in dirs:
            found.append(Path(here, PYCACHE))
        dirs[:] = [d for d in dirs if d != PYCACHE and d not in _UNWALKED]
    return sorted(found)


def finished_tree_caches(trees: Iterable[Path], *, recheck_hours: float) -> list[Doomed]:
    """The build caches of each of *trees* -- kept trees of FINISHED runs only, the caller's proof.

    Each is re-checked at removal over *recheck_hours* (a re-run of the sha starting meanwhile keeps it).
    """
    out: list[Doomed] = []
    for tree in trees:
        caches = [tree / one for one in TREE_CACHES if (tree / one).is_dir()] + _pycaches(tree)
        out += [Doomed(cache, CACHE_RULE, idle_hours=recheck_hours) for cache in caches]
    return out


def _building(env: Path, now: datetime) -> bool:
    marker = env.with_name(env.name + BUILDING)
    return marker.exists() and age(marker, now) < timedelta(seconds=BUILD_WALL_S)


def venvs_not_current(
    root: Path, *, now: datetime, min_age: float, salvage: Iterable[Path] | None
) -> tuple[list[Doomed], tuple[str, ...]]:
    """Every non-current venv of ``<root>/repos/*`` (module docstring), and the note naming what was salvaged.

    *salvage* holds the checkouts with a commit on no remote; ``None`` (git could not tell) decides nothing.
    """
    repos = [repo for repo in entries(root / 'repos') if (repo / ENVS_HOME).is_dir()]
    if salvage is None:
        why = 'venv-not-current decided nothing: whether the checkouts under repos/ hold unpushed commits is unread'
        return [], (why,) if repos else ()
    held = {Path(one).resolve() for one in salvage}
    young = timedelta(seconds=min_age)
    out: list[Doomed] = []
    kept: list[str] = []
    for repo in repos:
        if repo.resolve() in held:
            kept.append(repo.name)
            continue
        current = os.path.realpath(repo / POINTER)
        out += [
            Doomed(env, VENV_RULE)
            for env in entries(repo / ENVS_HOME)
            if env.is_dir() and os.path.realpath(env) != current and age(env, now) >= young
            and not _building(env, now)
        ]  # fmt: skip
    note = (
        f'venv-not-current kept every venv of {", ".join(kept)}: a commit on no remote is salvaged, never deleted '
        '(python -m dev_lab.dev.hpcaccount salvage)'
    )
    return out, (note,) if kept else ()


def byte_rules(
    root: Path,
    finished_kept: Iterable[Path],
    *,
    now: datetime,
    min_age: float,
    recheck_hours: float,
    salvage: Iterable[Path] | None,
) -> tuple[list[Doomed], tuple[str, ...]]:
    """Both rules at once for :func:`dev_lab.dev.retentionplan.cluster_plan`: what goes, and the notes."""
    venvs, notes = venvs_not_current(root, now=now, min_age=min_age, salvage=salvage)
    return [*finished_tree_caches(finished_kept, recheck_hours=recheck_hours), *venvs], notes
