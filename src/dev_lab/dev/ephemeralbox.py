"""An ephemeral box rebuilds what a reboot lost, at session start, with no hand-run step.

A box whose host file declares ``[dev] persist`` keeps only that root across a reboot
(:func:`dev_lab.dev.devdeclared.persisted`). Every tool home derives under it, so what is left to rebuild is what
cannot live there: a checkout's venv (rebuilt from the persisted uv cache and pythons) and the toolchain its
``rust-toolchain.toml`` pins when rustup's home was new. ``session-start`` (wired once, detached) finds those gaps
(:func:`gaps`) and closes them through the existing doors -- ``rustup toolchain install`` read from the pin, then
``dev_lab.dev.dep --bootstrap`` -- within :data:`BUDGET_S`, saying one line on the board when it starts and when it
ends (:func:`board_line`: a comment on the checkout's task broadcast issue, the task its branch names).

While it runs, a marker ``<checkout>/.venvs/REBUILDING.json`` carries the ETA: a forge or ledger verb refuses with
``ENV-REBUILDING`` and the ETA (:func:`refusal`) instead of failing on a half-built environment, and the hook launcher
says the same when the venv has no interpreter yet. An expired marker (a rebuild killed past its budget) is ignored.
A box that declares no ``persist`` keeps today's behavior: nothing here runs.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import devdeclared
from dev_lab.dev.harness import child_env
from dev_lab.dev.lazymodule import lazy

# The forge client and the ledger load only when a board line is posted.
_task_broadcast = lazy('dev_lab.dev._task_broadcast')
_task_record = lazy('dev_lab.dev._task_record')
taskledger = lazy('dev_lab.dev.taskledger')

__all__ = ['BUDGET_S', 'MARKER', 'board_line', 'gaps', 'main', 'marker_of', 'rebuild', 'refusal']

#: The whole rebuild's bound: past it the marker expires and the gap is said again next session.
BUDGET_S: Final = 30 * 60
#: The marker beside the checkout's environments while a rebuild runs.
MARKER: Final = 'REBUILDING.json'
_EXE: Final = '.exe' if os.name == 'nt' else ''


def marker_of(root: Path) -> Path:
    """The rebuild marker of the checkout at *root*."""
    return root / '.venvs' / MARKER


def _interpreter(root: Path) -> Path:
    venv = root / '.venv'
    return venv / 'Scripts' / 'python.exe' if os.name == 'nt' else venv / 'bin' / 'python'


def _pinned_channel(root: Path) -> str | None:
    try:
        pin = tomllib.loads((root / 'rust-toolchain.toml').read_text(encoding='utf-8'))
    except OSError, tomllib.TOMLDecodeError:
        return None
    channel = pin.get('toolchain', {}).get('channel')
    return str(channel) if channel else None


def gaps(root: Path, env: Mapping[str, str]) -> list[str]:
    """What the checkout at *root* lacks under *env* (the persisted homes): ``venv`` and/or ``rust``."""
    found = [] if _interpreter(root).is_file() else ['venv']
    channel = _pinned_channel(root)
    rustup_home = env.get('RUSTUP_HOME')
    if channel and rustup_home and not any((Path(rustup_home) / 'toolchains').glob(f'{channel}*')):
        found.append('rust')
    return found


def refusal(root: Path, *, now: float | None = None) -> str | None:
    """The ``ENV-REBUILDING`` line while *root*'s rebuild runs within its budget, else ``None``."""
    try:
        marker = json.loads(marker_of(root).read_text(encoding='utf-8'))
        eta = float(marker['eta'])
    except OSError, ValueError, KeyError, TypeError:
        return None
    if (time.time() if now is None else now) >= eta:
        return None
    when = datetime.fromtimestamp(eta, UTC).strftime('%H:%M UTC')
    return (
        f'ENV-REBUILDING: this ephemeral box is rebuilding {", ".join(marker.get("gaps", []))} for {root} after a '
        f'reboot -- ETA {when}. Door: wait for the board line saying it ended, then run the verb again.'
    )


def _rustup(env: Mapping[str, str]) -> str | None:
    home = env.get('CARGO_HOME')
    beside = Path(home) / 'bin' / f'rustup{_EXE}' if home else None
    return str(beside) if beside and beside.is_file() else shutil.which('rustup', path=env.get('PATH'))


Step = Callable[[Sequence[str], Path, Mapping[str, str], float], int]


def _run(argv: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float) -> int:
    try:
        done = _door.run(list(argv), cwd=cwd, env=dict(env), check=False, timeout=max(timeout, 1.0))
    except OSError as why:
        emit(f'[ephemeralbox] {argv[0]} could not start: {why}', err=True)
        return 127
    except subprocess.TimeoutExpired:
        emit(f'[ephemeralbox] {" ".join(argv)} passed the {BUDGET_S // 60} min rebuild budget', err=True)
        return 124
    return done.returncode


def rebuild(root: Path, missing: Sequence[str], env: Mapping[str, str], *, step: Step = _run) -> list[str]:
    """Close each gap of *missing* through its door within :data:`BUDGET_S`; the gaps still open after."""
    started = time.time()
    marker = marker_of(root)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({'eta': started + BUDGET_S, 'gaps': list(missing)}), encoding='utf-8')
    left: list[str] = []
    try:
        for gap in missing:
            remaining = started + BUDGET_S - time.time()
            if gap == 'rust':
                rustup = _rustup(env)
                code = step([rustup, 'toolchain', 'install'], root, env, remaining) if rustup else 127
            else:
                code = step([sys.executable, '-m', 'dev_lab.dev.dep', '--bootstrap', str(root)], root, env, remaining)
            if code != 0:
                left.append(gap)
    finally:
        marker.unlink(missing_ok=True)
    return left


def board_line(root: Path, line: str) -> None:
    """Post *line* on the broadcast issue of the task *root*'s branch names; a post that cannot land is SAID."""
    try:
        slug = taskledger.task_of(root)
        if slug is None:
            emit(f'[ephemeralbox] {line} (not posted: {root} is on no task branch)', err=True)
            return
        board = _task_broadcast.ForgeBroadcast(root)
        board.comment(_task_broadcast.issue_of(_task_record.open_record(taskledger.ledger(), slug), board), line)
    except (ValueError, LookupError, OSError, RuntimeError) as why:  # the announcement never fails the rebuild
        emit(f'[ephemeralbox] {line} (not posted: {why})', err=True)


def session_start(
    root: Path,
    live: Mapping[str, Any] | None = None,
    *,
    step: Step = _run,
    say: Callable[[Path, str], None] = board_line,
) -> int:
    """Rebuild *root*'s gaps on a box declaring ``persist``; a box declaring none is untouched. Always 0."""
    try:
        if devdeclared.persisted(door='ephemeralbox', live=live) is None:
            return 0
    except devdeclared.UvCacheRefused as why:
        emit(f'[ephemeralbox] {why}', err=True)
        return 0
    env = devdeclared.uv_env(child_env(), door='ephemeralbox', live=live)
    missing = gaps(root, env)
    if not missing or refusal(root) is not None:
        return 0
    host = platform.node() or 'this box'
    say(root, f'[{host}] ephemeral box: rebuilding {", ".join(missing)} after a reboot (bound {BUDGET_S // 60} min)')
    left = rebuild(root, missing, env, step=step)
    said = f'still missing {", ".join(left)} -- see the session log' if left else 'environment rebuilt'
    say(root, f'[{host}] ephemeral box: rebuild ended: {said}')
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m dev_lab.dev.ephemeralbox session-start``: the SessionStart row, for the session's checkout."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args != ['session-start']:
        emit('usage: python -m dev_lab.dev.ephemeralbox session-start', err=True)
        return 2
    return session_start(Path.cwd())


if __name__ == '__main__':
    raise SystemExit(main())
