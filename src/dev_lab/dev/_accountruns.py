"""THE FINISHED RUNS OF AN ACCOUNT, AS THE STREAMED SWEEP READS THEM: standard library only.

Half of :mod:`dev_lab.dev.accountsweep`, streamed in front of it: which runs under ``<root>/runs`` are finished, what
their jobs built in the tree, and which stored results there name the vendor program that computed them
(``record.json``, :mod:`lab_commons.compute.store`). Those last are never removed by the sweep: the account kit puts
them aside first (:mod:`dev_lab.dev._retention_vendor`, integrator D292).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

__all__ = [
    'STORE', 'VENDOR_RECORD', 'finished_runs', 'held_for_kit', 'mtime', 'real_path', 'tree_caches', 'vendor_results',
]  # fmt: skip

#: A checkout's store of computed results, and the file in each result that says what made it.
STORE = 'output/store'
VENDOR_RECORD = 'record.json'


def real_path(path: object) -> str:
    return os.path.realpath(str(path))


def mtime(path: Path) -> float:
    try:
        return path.lstat().st_mtime
    except OSError:
        return time.time()  # unreadable reads as just touched: kept


def _parts_recorded(run: Path, record: str) -> bool:
    """Whether *run* holds parts and every part's ``state.json`` names *record* (unreadable: not recorded)."""
    parts = [p for p in run.iterdir() if p.is_dir() and p.name != 'tree']  # the markers are files
    for part in parts:
        try:
            state = json.loads((part / 'state.json').read_text(encoding='utf-8'))
        except OSError, ValueError:
            return False
        if not isinstance(state, dict) or record not in state:
            return False
    return bool(parts)


def finished_runs(root: Path, record: str, jobs: str | None) -> list[tuple[Path, float]]:
    """Each ``(tree, seconds idle)`` of a FINISHED run under *root* no job of *jobs* names (``None``: none is)."""
    runs = root / 'runs'
    if jobs is None or not runs.is_dir():
        return []
    found: list[tuple[Path, float]] = []
    for run in sorted(runs.iterdir()):
        tree = run / 'tree'
        if not tree.is_dir() or run.name in jobs or not _parts_recorded(run, record):
            continue
        lab = tree / '.lab-ci'
        touched = [tree, *run.glob('*/state.json'), *([lab, *lab.iterdir()] if lab.is_dir() else [])]
        found.append((tree, time.time() - max(mtime(one) for one in touched)))
    return found


def tree_caches(tree: Path, spec: dict[str, Any]) -> list[Path]:
    """What a finished *tree*'s jobs built: the spec's caches, its ``__pycache__``s, its non-current venvs."""
    found = [tree / one for one in spec['tree_caches'] if (tree / one).is_dir()]
    skip = {'.git', spec['envs'], *(Path(one).name for one in spec['tree_caches'])}
    for here, dirs, _ in os.walk(tree):
        if spec['pycache'] in dirs:
            found.append(Path(here, spec['pycache']))
        dirs[:] = [d for d in dirs if d != spec['pycache'] and d not in skip]
    envs, current = tree / spec['envs'], real_path(tree / spec['pointer'])
    found += (
        [env for env in sorted(envs.iterdir()) if env.is_dir() and real_path(env) != current] if envs.is_dir() else []
    )
    return found


def vendor_results(store: Path) -> list[Path]:
    """Each result in *store* whose record names the vendor program that computed it."""
    found: list[Path] = []
    for record in sorted(store.glob(f'*/*/{VENDOR_RECORD}')):
        try:
            read: dict[str, Any] = json.loads(record.read_text(encoding='utf-8'))
            if read.get('program'):
                found.append(record.parent)
        except OSError, ValueError, AttributeError:  # unreadable, or no record
            continue
    return found


def held_for_kit(path: Path, tree: Path) -> str:
    """Why *path* stays: it takes along results a vendor program computed, which the kit holds apart first."""
    store = tree / STORE
    if path != store and path not in store.parents:
        return ''
    held = len(vendor_results(store))
    return (
        f"{held} result(s) of a vendor program are in it: the account kit's retention holds them apart" if held else ''
    )


# ORIGINAL: 2027-01-01, split from dev_lab.dev.accountsweep (D170 (1)); the vendor results by integrator D292
__provenance__ = ('original',)
