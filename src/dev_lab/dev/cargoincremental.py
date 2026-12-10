"""CARGO INCREMENTAL IS BOUNDED PER WORKTREE: after a build, each crate keeps its newest generations alone (B60).

Measured 2026-12-10: a checkout volume fell under its ``[storage]`` floor, filled by worktrees' cargo targets, most
of it ``<profile>/incremental/<crate>-<hash>`` directories -- one per crate per feature/profile set a build ever
compiled, never collected by cargo (rustc collects only the sessions INSIDE one). So after every boxed cargo run
(:mod:`dev_lab.dev.cargobox`, verify's cargo steps, :mod:`dev_lab.dev._verify_native`) :func:`bound` keeps the
newest :func:`keep` generations per crate in each target the worktree builds into (:func:`targets`) and removes the
rest; a removed generation costs only a slower next incremental compile of that crate.

THE BOUND IS DECLARED: :data:`KEEP` unless the repo's ``pyproject.toml`` says ``[tool.dev_lab.cargo]
incremental_keep = <n>`` (``0`` turns the bound off).
"""

from __future__ import annotations

import os
import shutil
import tomllib
from pathlib import Path
from typing import Final

from dev_lab.dev import storage

__all__ = ['KEEP', 'bound', 'keep', 'pruned', 'targets']

#: Generations kept per crate when the repo declares none: the current one and the one before it.
KEEP: Final = 2


def keep(root: Path) -> int:
    """The generations per crate *root* declares (``[tool.dev_lab.cargo] incremental_keep``), else :data:`KEEP`."""
    try:
        table = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    except OSError:
        return KEEP
    given = table.get('tool', {}).get('dev_lab', {}).get('cargo', {}).get('incremental_keep', KEEP)
    if not isinstance(given, int) or isinstance(given, bool) or given < 0:
        msg = f'[tool.dev_lab.cargo] incremental_keep must be a whole number >= 0 (0: no bound), not {given!r}'
        raise ValueError(msg)
    return given


def _configured(root: Path) -> Path | None:
    """The ``[build] target-dir`` of the nearest ``.cargo/config.toml`` under *root*, relative to its ``.cargo``."""
    for config in [*sorted(root.glob('*/.cargo/config.toml')), root / '.cargo' / 'config.toml']:
        try:
            given = tomllib.loads(config.read_text(encoding='utf-8')).get('build', {}).get('target-dir')
        except OSError, tomllib.TOMLDecodeError:
            continue
        if isinstance(given, str):
            return (config.parent.parent / given).resolve()
    return None


def targets(root: Path) -> list[Path]:
    """Every existing cargo target *root* builds into: ``CARGO_TARGET_DIR``, the bound ``build`` root, its config's."""
    found = [Path(os.environ['CARGO_TARGET_DIR'])] if os.environ.get('CARGO_TARGET_DIR') else []
    found += [one for one in (storage.bound_root('build', root), _configured(root), root / 'target') if one]
    return list(dict.fromkeys(one for one in found if one.is_dir()))


def pruned(target: Path, kept: int) -> list[Path]:
    """Remove all but the newest *kept* ``<crate>-<hash>`` generations per crate under *target*; the removed."""
    removed: list[Path] = []
    for incremental in (*target.glob('*/incremental'), *target.glob('*/*/incremental')):
        crates: dict[str, list[Path]] = {}
        for one in incremental.iterdir():
            if one.is_dir():
                crates.setdefault(one.name.rpartition('-')[0] or one.name, []).append(one)
        for generations in crates.values():
            for old in sorted(generations, key=lambda one: one.stat().st_mtime, reverse=True)[kept:]:
                shutil.rmtree(old, ignore_errors=True)
                removed.append(old)
    return removed


def bound(root: Path) -> str | None:
    """Keep :func:`keep` generations per crate in every target of *root*; the line said, ``None`` when none went."""
    kept = keep(root)
    if not kept:
        return None
    removed = [one for target in targets(root) for one in pruned(target, kept)]
    if not removed:
        return None
    return (
        f'cargo incremental: removed {len(removed)} generation(s) past the newest {kept} per crate '
        '([tool.dev_lab.cargo] incremental_keep)'
    )
