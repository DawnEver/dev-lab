"""A LANE'S OWN RUNS: every process whose executable or cwd lies inside a lane is that lane's run.

Added 2026-12-03 (a consumer's 6.8 GB runaway froze a box): a ``cargo test`` executable built under the lane's
``target/`` carries no run signature, so :mod:`dev_lab.dev.stoprun` refused it and nothing else could stop it. A
signature trusts a command line's SHAPE; a lane run is proven by PLACE instead -- its executable (the command line's
first word) or its cwd lies under one of the lane's roots: the checkout itself (so ``<lane>/target/**``) and any
cargo target dir the lane declares (``.cargo/config.toml`` ``[build] target-dir``, or ``CARGO_TARGET_DIR``).

An agent session is never a lane run whatever its cwd (it is worked around, never stopped), nor is this process or
an ancestor of it (:func:`dev_lab.dev.proctable.unstoppable`). :func:`stop_lane` stops every lane run, each root's
subtree children first, and names every one it could not stop and why -- refused, or still alive after the kill.
"""

from __future__ import annotations

import os
import shlex
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path

from dev_lab.dev.processkinds import session_command
from dev_lab.dev.proctable import Proc, subtree, unstoppable

__all__ = ['executable_of', 'lane_roots', 'lane_run', 'stop_lane']

#: How long a killed lane process may take to exit before it is reported as not stopped, in seconds.
EXIT_GRACE_S = 10.0


def executable_of(cmdline: str) -> str:
    """The program a command line starts: its first word, quoted or bare (a Windows path keeps its backslashes)."""
    text = cmdline.strip()
    if text.startswith('"'):
        return text[1:].split('"', 1)[0]
    try:
        words = shlex.split(text, posix=False)
    except ValueError:
        words = text.split()
    return words[0] if words else ''


def _declared_target(lane: Path) -> Path | None:
    """The cargo target dir *lane*'s ``.cargo/config.toml`` declares, resolved against the lane; else ``None``."""
    config = lane / '.cargo' / 'config.toml'
    try:
        target = tomllib.loads(config.read_text(encoding='utf-8')).get('build', {}).get('target-dir')
    except OSError, tomllib.TOMLDecodeError:
        return None
    return lane / target if isinstance(target, str) and target else None


def lane_roots(lane: Path, env: Mapping[str, str] | None = None) -> tuple[Path, ...]:
    """Where *lane*'s runs live: the lane itself and every cargo target dir it declares (config, then env)."""
    env = os.environ if env is None else env
    roots = [lane, _declared_target(lane)]
    if target := env.get('CARGO_TARGET_DIR'):
        roots.append(Path(target) if Path(target).is_absolute() else lane / target)
    found: list[Path] = []
    for root in roots:
        if root is not None and (resolved := root.resolve()) not in found:
            found.append(resolved)
    return tuple(found)


def _inside(path: str | None, roots: tuple[Path, ...]) -> Path | None:
    """The root *path* lies in, else ``None``."""
    if not path:
        return None
    try:
        where = Path(path).resolve()
    except OSError, ValueError:
        return None
    return next((root for root in roots if where == root or root in where.parents), None)


def lane_run(
    pid: int, table: Mapping[int, Proc], cwds: Mapping[int, str | None], roots: tuple[Path, ...]
) -> str | None:
    """Why *pid* is a run of the lane whose *roots* are given (its executable or cwd lies inside), else ``None``."""
    cmdline = table[pid][1]
    if session_command(cmdline):
        return None
    program = executable_of(cmdline)
    if root := _inside(program, roots):
        return f'its executable {program!r} lies in {root}'
    if root := _inside(cwds.get(pid), roots):
        return f'its cwd {cwds.get(pid)!r} lies in {root}'
    return None


def stop_lane(
    table: Mapping[int, Proc],
    cwds: Mapping[int, str | None],
    roots: tuple[Path, ...],
    *,
    dry_run: bool,
    kill: Callable[[int], None],
    gone: Callable[[int, float], bool],
) -> tuple[int, list[str]]:
    """Stop every run of the lane, children first; ``(exit code, lines)``, 3 when any could not be stopped."""
    lines = [f'lane roots: {", ".join(str(root) for root in roots)}']
    # This process and its ancestors (the caller's own shells sit in the lane too) are never runs to stop.
    members = {pid: why for pid in table if not unstoppable(pid, table) and (why := lane_run(pid, table, cwds, roots))}
    tops = [pid for pid in members if table[pid][0] not in members]
    failed = False
    for top in tops:
        lines.append(f'lane run {top}: {members[top]}')
        for member in subtree(table, top):
            if session_command(table[member][1]):
                lines.append(f'not stopped {member}: an agent session is never stopped -- ask the user')
                failed = True
            elif dry_run:
                lines.append(f'would stop {member}  {table[member][1][:120]}')
            else:
                kill(member)
                if gone(member, EXIT_GRACE_S):
                    lines.append(f'stopped {member}  {table[member][1][:120]}')
                else:
                    lines.append(
                        f'not stopped {member}: still alive {EXIT_GRACE_S:.0f}s after the kill (access denied or '
                        f'unkillable) -- ask the user: {table[member][1][:120]}'
                    )
                    failed = True
    if not tops:
        lines.append('no run of this lane is live')
    return (3 if failed else 0), lines
