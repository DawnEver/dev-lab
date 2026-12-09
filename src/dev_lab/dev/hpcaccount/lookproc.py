"""The ``look`` reads of one tick process and of the kit's code: ``proc``, ``stack`` and ``code``.

A pid read is refused on the host unless the pid is a tick holder (``<root>/serve/*.lock.holder``) or its
descendant; the refusal starts with :data:`OUTSIDE_TICK` and names :data:`PID_DOOR`.
"""

from __future__ import annotations

import shlex
from typing import Final

from dev_lab.dev.venvpointer import shell_interpreter

__all__ = [
    'FD_LINES',
    'OUTSIDE_TICK',
    'PID_DOOR',
    'code_command',
    'in_tick',
    'pid_of',
    'proc_command',
    'stack_command',
]

#: How many open files ``proc`` lists.
FD_LINES: Final = 60
#: The first words of the host's answer when a pid is no tick holder's descendant: the read is refused.
OUTSIDE_TICK: Final = 'look: refused -- pid'
#: Where a pid read sends a pid it refused: the reads that name a tick's processes.
PID_DOOR: Final = 'look ... ticks gives the tick holder pid, look ... processes its descendants'


def pid_of(text: str) -> int:
    """*text* as a pid: ASCII decimal digits only, above 1.

    Raises:
        ValueError: anything else -- named with the door that gives a pid, nothing run.

    """
    if not (text.isascii() and text.isdigit()) or int(text) < 2:  # noqa: PLR2004 -- 0 and 1 are no tick's
        msg = f'look: {text!r} is not a pid (decimal digits) -- {PID_DOOR}'
        raise ValueError(msg)
    return int(text)


def in_tick(pid: int, root: str) -> str:
    """The host line that refuses *pid* unless it is a tick holder's pid or its descendant, then reads on."""
    serve = shlex.quote(f'{root}/serve')
    return (
        f"holders=$(cat {serve}/*.lock.holder 2>/dev/null | grep -o '\"pid\": *[0-9]*' | grep -o '[0-9]*$'); "
        f'p={pid}; under=; while [ -n "$p" ] && [ "$p" -gt 1 ]; do '
        'for h in $holders; do [ "$h" = "$p" ] && under=$h; done; [ -n "$under" ] && break; '
        'p=$(ps -o ppid= -p "$p" 2>/dev/null | tr -d " "); done; '
        f'if [ -z "$under" ]; then echo "{OUTSIDE_TICK} {pid} is not a tick holder nor its descendant '
        f'(holders: ${{holders:-none}})"; exit 0; fi; echo "== under tick holder $under"; '
    )


def proc_command(pid: int) -> str:
    """The read of process *pid*: ``ps`` state and wait channel, ``/proc/<pid>/wchan``, its first open files."""
    return (
        f'echo "== ps"; ps -o pid,stat,%cpu,etime,wchan:30 -p {pid} 2>&1; '
        f'echo "== wchan"; cat /proc/{pid}/wchan 2>&1; echo; '
        f'echo "== fd"; ls -l /proc/{pid}/fd 2>&1 | head -n {FD_LINES}'
    )


def stack_command(pid: int) -> str:
    """*pid*'s Python stack by ``py-spy dump`` (on PATH, else ``uvx``); unavailable or failing, said, then ``proc``."""
    return (
        'PATH="$HOME/.local/bin:$PATH"; '
        f'if command -v py-spy >/dev/null 2>&1; then py-spy dump --pid {pid} 2>&1; '
        f'elif command -v uvx >/dev/null 2>&1; then uvx py-spy dump --pid {pid} 2>&1; else false; fi '
        f'|| {{ echo "== py-spy unavailable or refused here: the process read instead"; {proc_command(pid)}; }}'
    )


def code_command(root: str) -> str:
    """Which dev_lab the kit's current venv imports, whether it defines ``staleness``, the kit HEAD and venv link."""
    kit = shlex.quote(f'{root}/repos/dev-lab')
    probe = (
        'import inspect, dev_lab, dev_lab.dev.forgehosts as f; print(dev_lab.__file__); '
        "print('staleness:', 'def staleness' in inspect.getsource(f))"
    )
    return (
        f'echo "== import"; {shell_interpreter(kit)} -c {shlex.quote(probe)} 2>&1 | tail -n 5; '
        f'echo "== HEAD"; git -C {kit} rev-parse HEAD 2>&1; '
        f'echo "== .venv"; ls -ld {kit}/.venv 2>&1; readlink -f {kit}/.venv 2>&1'
    )


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)
