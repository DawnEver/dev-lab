"""A REVIEW TREE LAYERS ON ITS BASE'S ENVIRONMENT when the lock and the Python match (D279, user ruling 2026-11-29).

THE DEFECT. Every fresh tree bootstrapped its own ~4 GiB environment, a read-only review tree included, and the
review trees of one afternoon put a workstation's disk under verify's 50 GiB floor.

WHAT A REVIEW TREE IS -- no new declaration: a tree :mod:`dev_lab.dev.scratchtree` made with ``worktrees
--scratch`` (declared DISPOSABLE, detached at the sha the declaration holds) whose HEAD is still that sha. A lane,
an undeclared detached tree, or a disposable tree that has moved off its sha is a mutating tree and keeps every
guard it had: it builds its own environment.

WHAT LAYERING IS. ``dep --bootstrap`` of a review tree makes a THIN environment of its own (``python -m venv
--without-pip``, a few MB) whose one ``.pth`` puts the TREE's own source roots first and then adds the base
environment's site-packages (:data:`OVERLAY`). So the tree's code is judged, the base's packages are reused, the
tree's ``.venv`` stays inside it (the own-environment guards of :mod:`dev_lab.dev._dep_project` and
:func:`~dev_lab.dev.venvpath.checkout_interpreter` hold unchanged), and nothing the tree runs can write into the
base environment: a later ``dep --sync`` there builds a full environment of its own, side by side.

WHEN IT MAY (:func:`differs` names the first that fails, and the bootstrap prints it before building its own):
the base environment holds the base's CURRENT lock (its name carries :func:`~dev_lab.dev.venvcurrent.lock_digest`),
the tree's ``uv.lock`` and ``.python-version`` are byte-identical to the base's, the base environment's Python
fits the tree's ``requires-python``, the tree selects no extra the base lacks, every local source the lock builds
(``directory``/``path``) is the same tree object at both HEADs and clean in both, and every editable install of
the base is a plain path line (an import-hook editable cannot be pointed at the tree).

LIMITS, STATED. A base environment built from a base working tree that differed from its HEAD in a local source
is not detectable here. The base reclaims an environment only once nothing runs from it, judged by executable;
an overlay's processes are not counted, so a review run that outlives a base relock may lose its packages: verify
then refuses by name (:func:`refusal`) and the bootstrap re-decides.
"""

from __future__ import annotations

import json
import sys
import tomllib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door

from lab_commons.log import emit

from dev_lab.dev import depneeds, venvcurrent
from dev_lab.dev._dep_project import env_fits, env_version, read_project
from dev_lab.dev._dep_publish import publish_built
from dev_lab.dev.checkout import git_out
from dev_lab.dev.disposable import disposable_base
from dev_lab.dev.familyroot import main_checkout
from dev_lab.dev.liverun import Census
from dev_lab.dev.venvpath import VENV_LAYOUTS
from dev_lab.dev.venvpointer import current

__all__ = ['OVERLAY', 'RECORD', 'bootstrap', 'differs', 'layer', 'refusal', 'review_base', 'source_roots']

#: The one ``.pth`` of a layered environment: the tree's source roots, then the base's site-packages.
OVERLAY: Final = 'dev-lab-review-overlay.pth'
#: The record beside a layered environment's ``pyvenv.cfg``: which base environment it layers on.
RECORD: Final = 'dev-lab-review.json'
_PURELIB: Final = 'import sysconfig; print(sysconfig.get_path("purelib"))'


def review_base(tree: Path) -> Path | None:
    """The main checkout whose environment review tree *tree* may layer on; ``None`` when *tree* is no review tree."""
    declared = disposable_base(tree)
    head = (git_out(tree, 'rev-parse', 'HEAD') or '').strip()
    return main_checkout(tree) if declared and head == declared else None


def _python(env: Path) -> Path:
    for layout in VENV_LAYOUTS.values():
        if (candidate := env.joinpath(*layout[1:])).is_file():
            return candidate
    return env.joinpath(*VENV_LAYOUTS['nt' if sys.platform == 'win32' else 'posix'][1:])


def _purelib(python: Path, run: Callable[..., Any]) -> Path:
    done = run([str(python), '-c', _PURELIB], capture_output=True, text=True, encoding='utf-8', check=True)
    return Path(done.stdout.strip())


def source_roots(base: Path, tree: Path, purelib: Path) -> tuple[Path, ...] | str:
    """*tree*'s counterpart of every editable path line under *base* in *purelib*'s ``.pth`` files; else why not."""
    roots: list[Path] = []
    for pth in sorted(purelib.glob('*.pth')):
        for line in filter(None, (raw.strip() for raw in pth.read_text(encoding='utf-8').splitlines())):
            if line.startswith('#'):
                continue
            if line.startswith(('import ', 'import\t')):
                if str(base).lower() in line.lower():
                    return f'{pth.name} installs the base through an import hook, which cannot point at the tree'
                continue
            path = Path(line)
            if path.is_absolute() and path.resolve().is_relative_to(base.resolve()):
                roots.append(tree / path.resolve().relative_to(base.resolve()))
    return tuple(roots)


def _local_sources(root: Path) -> tuple[str, ...]:
    lock = root / 'uv.lock'
    data = tomllib.loads(lock.read_text(encoding='utf-8')) if lock.is_file() else {}
    found = (package.get('source', {}) for package in data.get('package', ()))
    return tuple(sorted({source.get('directory') or source.get('path') for source in found} - {None}))


def _same_source(base: Path, tree: Path, where: str) -> str:
    objects = {git_out(root, 'rev-parse', f'HEAD:{where}') for root in (base, tree)}
    if len(objects) != 1 or None in objects:
        return f'the local source {where} the lock builds differs between the two HEADs'
    dirty = [root for root in (base, tree) if (git_out(root, 'status', '--porcelain', '--', where) or '').strip()]
    return f'the local source {where} the lock builds has uncommitted changes in {dirty[0]}' if dirty else ''


def _bytes(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b''


def differs(base: Path, tree: Path, env: Path, *, extras: tuple[Sequence[str], Sequence[str]]) -> str:
    """Why *tree* may NOT layer on *base*'s environment *env*; ``''`` when the lock and the Python match exactly.

    *extras* is ``(the base's selected extras, the tree's)``.
    """
    python = _python(env)
    reasons = (
        (not python.is_file(), f'the base {base} has no environment ({env})'),
        (
            not env.name.startswith(f'{venvcurrent.lock_digest(base)}-'),
            f'the base environment {env.name} was built from another lock than the base now holds',
        ),
        (_bytes(base / 'uv.lock') != _bytes(tree / 'uv.lock'), "the tree's uv.lock differs from the base's"),
        (
            _bytes(base / '.python-version') != _bytes(tree / '.python-version'),
            "the tree's .python-version differs from the base's",
        ),
        (
            not env_fits(tree, str(python)),
            f"the base environment's Python {env_version(str(python))} does not fit the tree's requires-python",
        ),
        (
            bool(missing := sorted(set(extras[1]) - set(extras[0]))),
            f'the tree selects extras the base environment lacks: {missing}',
        ),
    )
    if why := next((why for failed, why in reasons if failed), ''):
        return why
    return next(filter(None, (_same_source(base, tree, where) for where in _local_sources(tree))), '')


def layer(base: Path, tree: Path, env: Path, *, run: Callable[..., Any] = _door.run) -> Path | str:
    """Build *tree*'s thin environment layered on *base*'s *env*, unpublished; its prefix, or why it was not built."""
    base_python = _python(env)
    base_lib = _purelib(base_python, run)
    roots = source_roots(base, tree, base_lib)
    if isinstance(roots, str):
        return roots
    prefix = venvcurrent.fresh(tree)
    run([str(base_python), '-m', 'venv', '--without-pip', str(prefix)], check=True, capture_output=True)
    lines = [*(str(root) for root in roots), f'import site; site.addsitedir({str(base_lib)!r})']
    (_purelib(_python(prefix), run) / OVERLAY).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    (prefix / RECORD).write_text(json.dumps({'base_env': str(env)}) + '\n', encoding='utf-8')
    return prefix


def refusal(root: Path, prefix: Path | None = None) -> str | None:
    """Verify's refusal when the running environment layers on a base environment that no longer fits *root*."""
    prefix = Path(sys.prefix if prefix is None else prefix)
    record = prefix / RECORD
    if not record.is_file():
        return None
    env = Path(json.loads(record.read_text(encoding='utf-8'))['base_env'])
    why = (
        f'the base environment {env} it layers on is gone'
        if not _python(env).is_file()
        else f"the tree's uv.lock moved since {prefix.name} was layered"
        if not prefix.name.startswith(f'{venvcurrent.lock_digest(root)}-')
        else ''
    )
    if not why:
        return None
    door = f'{sys.executable} -m dev_lab.dev.dep --bootstrap {root}'
    return f'verify: refused -- {root} runs on a review layer and {why}; re-decide its environment: {door}'


def bootstrap(
    tree: Path, selected: Sequence[str], *, census: Census, run: Callable[..., Any] = _door.run
) -> int | None:
    """Layer review tree *tree* on its base and publish it: the exit code; ``None`` when *tree* builds its own.

    A review tree that may not layer says why, once, before the caller builds: *selected* is the tree's extras.
    """
    base = review_base(tree)
    if base is None:
        return None
    env = current(base).resolve()
    why = differs(base, tree, env, extras=(read_project(base, depneeds.task_extras(base))[1], selected))
    built = why or layer(base, tree, env, run=run)
    if isinstance(built, str):
        emit(f'[dep] review tree {tree} builds its own environment: {built}')
        return None
    emit(f'[dep] review tree {tree} layers on its base environment {env}: the lock and the Python match, no build')
    return publish_built(tree, built, current(tree), ok=True, census=census)
