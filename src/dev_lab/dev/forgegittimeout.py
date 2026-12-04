"""FORGE-GIT-TIMEOUT: a git subprocess timing out under a forge verb is retried, then named -- never a traceback.

Measured 2026-11-30 (a consumer): ``forge pr create`` died on ``subprocess.TimeoutExpired`` raised by
``git merge-base --is-ancestor`` and by ``git credential fill`` (each bounded at 30 s). Both are transient on a
loaded box or a slow credential helper, so the verb runs again up to :data:`ATTEMPTS` times with a pause; a timeout
that outlasts them exits 1 with the command, its bound and the door. Only a GIT timeout is this wall: any other
program's timeout propagates unchanged, since its cause is not known here.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING, Final, cast

from lab_commons.log import emit

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ['ATTEMPTS', 'PAUSE_S', 'bounded']

#: How many times a forge verb runs while a git subprocess under it keeps timing out.
ATTEMPTS: Final = 3
#: The pause before each retry, in seconds.
PAUSE_S: float = 5.0


def _say(line: str) -> None:
    """One diagnosis line on stderr, flushed."""
    emit(line, err=True, flush=True)


def _words(argv: object) -> list[str]:
    if isinstance(argv, str):
        return argv.split()
    if isinstance(argv, list | tuple):
        return [str(word) for word in cast('Iterable[object]', argv)]
    return [str(argv)]


def _is_git(argv: object) -> bool:
    words = _words(argv)
    return bool(words) and words[0].replace('\\', '/').rsplit('/', 1)[-1].removesuffix('.exe') == 'git'


def bounded(verb: Callable[[], int], *, pause: Callable[[float], None] = time.sleep) -> int:
    """Run *verb*; retry it on a git timeout up to :data:`ATTEMPTS` times, then exit 1 naming cause and door."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return verb()
        except subprocess.TimeoutExpired as why:
            if not _is_git(why.cmd):
                raise
            said = f'{" ".join(_words(why.cmd))} timed out after {why.timeout:g} s'
            if attempt < ATTEMPTS:
                _say(f'[forge] {said} (attempt {attempt}/{ATTEMPTS}); retrying')
                pause(PAUSE_S)
                continue
            _say(
                f'FORGE-GIT-TIMEOUT: {said} on all {ATTEMPTS} attempts -- the box or its credential helper is '
                'stalled, not the forge. Door: check `python -m dev_lab.dev.netverb -- git fetch origin` (the network '
                'and the credential store), then rerun the verb; a verb that already wrote reports it on rerun.',
            )
    return 1


# ORIGINAL: 2026-11-30, a git timeout under a forge verb is retried, then named
__provenance__ = ('original',)
