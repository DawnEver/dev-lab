"""The GNU userland the hpcaccount lines are written for, put first on a test's PATH.

The fixed shell lines run on Linux login hosts (GNU ``find -printf``, ``stat --printf``, ``xargs -r``,
``timeout``). A test runs them in a local shell; where that shell's userland is BSD (macOS), Homebrew's
``coreutils`` and ``findutils`` carry the GNU tools under ``libexec/gnubin`` and go first on PATH.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Final

#: The Homebrew formulae carrying the GNU tools the lines use, and where each puts its unprefixed names.
_FORMULAE: Final = ('coreutils', 'findutils')
_PREFIXES: Final = ('/opt/homebrew', '/usr/local')


def _gnu(path: str) -> bool:
    """Whether the shell's ``find`` on *path* is GNU's (the shell's, not Python's: Windows has its own ``find``)."""
    sh = shutil.which('sh')
    assert sh is not None, 'no sh on PATH: every runner (Linux, Git for Windows, macOS) carries one'
    env = {**os.environ, 'PATH': path}
    done = subprocess.run(
        [sh, '-c', 'find --version'], capture_output=True, text=True, encoding='utf-8', env=env, check=False
    )
    return done.returncode == 0 and 'GNU' in done.stdout


def gnu_path(path: str | None = None) -> str:
    """*path* (default ``$PATH``) with the GNU userland first; unchanged where ``find`` already is GNU's.

    Raises:
        AssertionError: no GNU userland on this host -- names the formulae that install it.

    """
    path = os.environ.get('PATH', '') if path is None else path
    if _gnu(path):
        return path
    bins = [f'{p}/opt/{f}/libexec/gnubin' for p in _PREFIXES for f in _FORMULAE]
    found = [b for b in bins if Path(b).is_dir()]
    gnu = os.pathsep.join([*found, path])
    assert _gnu(gnu), (
        f'no GNU userland here: the hpcaccount lines target GNU hosts; install it: brew install {" ".join(_FORMULAE)}'
    )
    return gnu
