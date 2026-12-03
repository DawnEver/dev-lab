"""DEP-SURVIVES-A-STALE-COMMONS: ``dep --sync`` / ``--bootstrap`` rebuilds a venv whose lab-commons it cannot import.

THE INCIDENT (2026-12-02). A lab-commons bump removed names ``dep`` itself imports (``TREE`` from
``lab_commons.box.disk``, then ``UV_CACHE_LOCK_FD`` from ``lab_commons.hpc.shell``): the venv's own ``dep --sync``
died at import, before it could sync -- the one door that heals the venv was the thing broken by it.
:mod:`dev_lab.dev.commonsfloor` named a sibling interpreter as the door, but a box whose every checkout moved
together has none.

THE FALLBACK. When :func:`dev_lab.dev.commonsfloor.importing` catches the missing lab-commons name at ``dep``'s
entry and the argv asks for a sync or a bootstrap, :func:`rescue` runs a plain ``uv sync --frozen`` (the committed
lock, no extras, no overlay) into a fresh ``ROOT/.venvs/<lock digest>-<stamp>`` and publishes it by swapping the
``.venv`` pointer, saying what happened and what to run next: the same ``dep`` again, now importable, for the full
declared extras. Any other mode keeps the refusal.

IMPORTS ONLY THE STANDARD LIBRARY and stdlib-only dev-lab modules, so it loads against any lab-commons.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from dev_lab.dev.harness import child_env
from dev_lab.dev.venvpointer import HOME, POINTER, is_link, lock_digest, swap

__all__ = ['RULE', 'rescue', 'rescue_argv']

RULE = 'DEP-SURVIVES-A-STALE-COMMONS'
_PYTHON = ('Scripts', 'python.exe') if os.name == 'nt' else ('bin', 'python')


def rescue_argv(argv: Sequence[str]) -> Path | None:
    """The checkout a ``dep`` *argv* syncs or bootstraps, else ``None`` (a mode the fallback does not serve)."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--bootstrap', type=Path)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--sync', action='store_true')
    parser.add_argument('--lock-upgrade', nargs='?', const='')
    parser.add_argument('--dry-run', action='store_true')
    try:
        args, _ = parser.parse_known_args(list(argv))
    except SystemExit:
        return None
    if args.lock_upgrade is not None or args.dry_run or not (args.sync or args.bootstrap is not None):
        return None
    return (args.bootstrap or args.root or Path.cwd()).resolve()


def rescue(
    root: Path,
    why: str,
    *,
    run: Callable[..., Any] = subprocess.run,
    uv: str | None = None,
    say: Callable[[str], object] = lambda line: os.write(2, f'{line}\n'.encode()),
) -> int:
    """Rebuild *root*'s venv from its lock with plain uv and publish it; the exit code. *why* is the import failure."""
    say(f'[{RULE}] dep cannot import its lab-commons ({why}); rebuilding {root} from its uv.lock with plain uv.')
    uv = uv or shutil.which('uv')
    if uv is None:
        say(f'REFUSED: [{RULE}] no uv on PATH to rebuild {root}; install uv (https://docs.astral.sh/uv/), then rerun.')
        return 2
    link = root / POINTER
    if link.is_dir() and not is_link(link):
        say(f'REFUSED: [{RULE}] {link} is a plain directory, not a published pointer; move it aside, then rerun.')
        return 2
    env = root / HOME / f'{lock_digest(root)}-{time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())}'
    env.parent.mkdir(parents=True, exist_ok=True)
    # an ambient UV_PYTHON never selects: the project's requires-python decides (consumer #1934)
    child = child_env({'UV_PROJECT_ENVIRONMENT': str(env)}, drop=('VIRTUAL_ENV', 'UV_PYTHON'))
    ran = run([uv, 'sync', '--frozen'], cwd=root, env=child, check=False)
    if ran.returncode or not env.joinpath(*_PYTHON).is_file():
        say(f'REFUSED: [{RULE}] `uv sync --frozen` into {env} failed (exit {ran.returncode}); {link} is unchanged.')
        return ran.returncode or 1
    swap(link, env)
    say(
        f'[{RULE}] published {link} -> {env} (plain lock, no extras). Run the same dep again for the declared '
        f'extras:\n{env.joinpath(*_PYTHON)} -m dev_lab.dev.dep {" ".join(sys.argv[1:])}'
    )
    return 0
