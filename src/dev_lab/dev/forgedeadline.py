"""FORGE-VERB-DEADLINE: one forge verb ends within one deadline, naming the phase it was in -- never a silent hang.

Measured 2026-12-01 (a consumer's integrator): ``forge pr create`` ran MORE THAN 70 MINUTES and created nothing. Every
call under it was bounded -- 30 s a git subprocess, 30 s a socket wait -- but nothing bounded their SUM: a create
reads every open pull request, asks git several questions about each, retries each forge call three times, and the
whole verb reruns on a git timeout. A bound per call is not a bound on the verb.

:func:`bounded` gives the verb :data:`DEADLINE_S`, declared here once. Past it the verb is STOPPED with one refusal
that names the phase the main thread was in (:func:`phase_of`: ``network wait``, ``git``, ``lock wait``, ``stdin``,
else ``working``), the function waiting there, and the door. The phase is READ from the stack when the deadline
fires, so no call site declares it and none can forget to. A verb whose WORK is to wait or to build
(:data:`WAITS`: the harness, a watch, a sync's environment build) is not judged by this deadline; it carries its own.
"""

from __future__ import annotations

import os
import subprocess
import sys
import sysconfig
import threading
from pathlib import PurePath
from typing import TYPE_CHECKING, Final, cast

from lab_commons.log import emit

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from types import FrameType

__all__ = ['DEADLINE_S', 'RULE_ID', 'WAITS', 'bounded', 'child_of', 'phase_of', 'refusal', 'stdlib_roots']

RULE_ID: Final = 'FORGE-VERB-DEADLINE'
#: The whole time one forge verb may take, in seconds: every wait under it (network, git, lock, stdin) summed.
DEADLINE_S: Final = 900.0
#: The nouns, or noun and verb, whose work IS to wait or to build, each with its own bound (``land``: one per PR;
#: ``pr breakglass`` compiles each merged result, :mod:`dev_lab.dev.mergecompiles`): this deadline does not judge them.
WAITS: Final = frozenset({'serve', 'tick', 'watch', 'try', 'sync', 'review', 'land', 'pr breakglass'})
#: The stdlib files a stack waits in, by phase; the first phase with a file on the stack names it.
_PHASES: Final = (
    ('git', frozenset({'subprocess.py'})),
    ('network wait', frozenset({'socket.py', 'ssl.py', 'client.py'})),
    ('lock wait', frozenset({'filelock.py', 'portalocker.py', 'sqlite3'})),
)
_OWN: Final = 'forgedeadline'
#: The functions that read a verb's text from stdin (:mod:`dev_lab.dev._forgecli_args`).
_STDIN_READERS: Final = frozenset({'stdin_bytes', '_body_read'})


def stdlib_roots(*places: str) -> tuple[str, ...]:
    """Every spelling of the standard library at *places*, each as given and resolved, ``/``-separated.

    A frame carries the file as it was loaded (``os.__file__``'s directory), which on macOS differs from a venv's
    ``sysconfig`` stdlib by a symlink; matching only the latter took ``socket.py`` for the verb's own code (dev-lab CI
    ``tests/base@macos``, 2026-12).
    """
    spelled = {one for place in places for one in (place, os.path.realpath(place))}
    return tuple(sorted(one.replace('\\', '/') for one in spelled))


_STDLIB: Final = stdlib_roots(sysconfig.get_paths()['stdlib'], str(PurePath(os.__file__).parent))


def _stack(frame: FrameType | None) -> list[FrameType]:
    """*frame* and its callers, innermost first."""
    out: list[FrameType] = []
    while frame is not None:
        out.append(frame)
        frame = frame.f_back
    return out


def _ours(filename: str) -> bool:
    """Whether *filename* is code of the verb -- not the standard library, an installed package, or this watcher."""
    path = filename.replace('\\', '/')
    foreign = path.startswith((*_STDLIB, '<frozen')) or '/site-packages/' in path
    return PurePath(path).stem != _OWN and ('/dev_lab/' in path or not foreign)


def phase_of(frame: FrameType | None) -> tuple[str, str]:
    """``(phase, where)`` of the stack ending at *frame*: what it waits on, and the family function waiting there."""
    frames = _stack(frame)
    files = {PurePath(one.f_code.co_filename).name for one in frames}
    family = [one for one in frames if _ours(one.f_code.co_filename)]
    where = (
        f'{PurePath(family[0].f_code.co_filename).stem}.{family[0].f_code.co_name}:{family[0].f_lineno}'
        if family
        else 'no family code'
    )
    if any(one.f_code.co_name in _STDIN_READERS for one in frames):
        return 'stdin', where
    named = next((phase for phase, waits in _PHASES if files & waits), None)
    if named is None and any('lock' in one.f_code.co_name.lower() for one in frames):
        named = 'lock wait'
    return named or 'working', where


def child_of(frame: FrameType | None) -> str:
    """The command line of the child process the stack ending at *frame* waits on, ``''`` when none."""
    for one in _stack(frame):
        if PurePath(one.f_code.co_filename).name != 'subprocess.py':
            continue
        owner: object = one.f_locals.get('self')
        held: object = owner.args if isinstance(owner, subprocess.Popen) else None
        args: object = held or one.f_locals.get('args') or one.f_locals.get('popenargs')
        if isinstance(args, tuple) and len(cast('tuple[object, ...]', args)) == 1:  # run(*popenargs)
            args = cast('tuple[object, ...]', args)[0]
        if isinstance(args, (list, tuple)):
            return ' '.join(str(word) for word in cast('Sequence[object]', args))[:300]
        if args:
            return str(args)[:300]
    return ''


def refusal(argv: Sequence[str], deadline_s: float, frame: FrameType | None) -> str:
    """The refusal of the verb *argv* stopped at *deadline_s*: its phase, where it waited, and the door."""
    phase, where = phase_of(frame)
    child = child_of(frame) if phase == 'git' else ''
    running = f', running `{child}`' if child else ''
    verb = ' '.join(['forge', *[word for word in argv[:2] if not word.startswith('-')]])
    return (
        f'{RULE_ID}: {verb} ran past its {deadline_s:g} s deadline and was stopped in phase `{phase}` (at {where}'
        f'{running}); a verb is never left hanging.\n'
        'Door: clear what that phase waits on -- network wait: the forge is slow or unreachable '
        '(`python -m dev_lab.dev.netverb -- git fetch origin` measures it); git: one git read stalled (its credential '
        'helper, a locked object store) or a loop spawns git per item -- a spawn costs 0.3-1 s on a large Windows '
        'checkout, so that loop is a defect of the named function: give it one batched walk and its own bound that '
        'degrades to "not judged" (as `forge queue` and `pr create` do); lock wait: another run holds it; stdin: pass '
        'the text as a file -- then run the verb again. A write is journaled: read first (`forge pr list --head '
        '<branch>`, `forge issue view N`) to see whether it landed.'
    )


def bounded(
    verb: Callable[[], int],
    argv: Sequence[str],
    *,
    deadline_s: float = DEADLINE_S,
    stop: Callable[[int], object] = os._exit,
) -> int:
    """Run *verb* (the forge verb *argv*); past *deadline_s* say :func:`refusal` on stderr and *stop* with 1.

    The watcher is a timer thread reading the MAIN thread's stack, so it ends a verb blocked anywhere -- a socket, a
    child process, a lock, a read of stdin -- which no exception raised in the main thread could. *stop* ends the
    process at once (``os._exit``): the blocked call cannot be unwound, and every forge write is journaled before it
    is sent.
    """
    if WAITS & {' '.join(argv[:1]), ' '.join(argv[:2])}:
        return verb()
    main = threading.get_ident()

    def fire() -> None:
        emit(refusal(argv, deadline_s, sys._current_frames().get(main)), err=True, flush=True)  # noqa: SLF001
        sys.stdout.flush()  # os._exit drops buffered output: what the verb already printed (a PR opened) is kept
        stop(1)

    timer = threading.Timer(deadline_s, fire)
    timer.daemon = True
    timer.start()
    try:
        return verb()
    finally:
        timer.cancel()


# ORIGINAL: 2026-12-01, one deadline over a forge verb after a create hung 70 minutes
__provenance__ = ('original',)
