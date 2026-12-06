"""THE END-OF-TURN PUSH REMINDER of ONE-BRANCH-ONE-OWNER (:mod:`dev_lab.dev.taskclaim`), a light ``Stop`` row.

A claim's lease is its tip's push time and another session may take a lapsed branch over, so work left
uncommitted or unpushed on a ``pr/<slug>/<feature>`` branch is invisible to the taker. At the end of each turn the
row ``python -m dev_lab.dev.taskremind stop`` (detached: three git reads) says so -- a reminder, never a block.
Split from the claim so the hook path imports no forge client (``tests/test_dev_hook_budget.py``).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Final, TextIO, cast

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.taskledger import slug_on

__all__ = ['REMINDER', 'main', 'reminder']

_GIT: Final = shutil.which('git') or 'git'
#: A Stop row never stalls the turn: a git read slower than this (a slow object store) skips the reminder.
_GIT_TIMEOUT_S: Final = 5
#: What the reminder says after naming the work.
REMINDER: Final = 'push before ending the turn so another session can take it over'


def _git(cwd: Path, *args: str) -> tuple[int, str]:
    done = _door.run(
        [_GIT, '-C', str(cwd), *args],
        capture_output=True, text=True, encoding='utf-8', check=False, timeout=_GIT_TIMEOUT_S,
    )  # fmt: skip
    return done.returncode, str(done.stdout).strip()


def _branch(cwd: Path) -> str | None:
    """The branch checked out at *cwd*, read from its ``HEAD`` file (no subprocess); ``None`` when detached or none."""
    for at in (cwd, *cwd.parents):
        dot = at / '.git'
        if dot.is_file():
            pointer = dot.read_text(encoding='utf-8').strip().removeprefix('gitdir:').strip()
            dot = (at / pointer).resolve()
        if dot.is_dir():
            head = (dot / 'HEAD').read_text(encoding='utf-8').strip()
            return head.removeprefix('ref: refs/heads/') if head.startswith('ref: refs/heads/') else None
    return None


def reminder(cwd: Path) -> str | None:
    """Uncommitted or unpushed work on the task branch checked out at *cwd*, said as a reminder; else ``None``.

    A git read past :data:`_GIT_TIMEOUT_S` skips the reminder with one line naming the cause, never stalling the hook.
    """
    try:
        branch = _branch(cwd)
    except OSError:
        return None
    if branch is None or slug_on(branch) is None:
        return None
    try:
        return _said(cwd, branch)
    except subprocess.TimeoutExpired as slow:
        verb = ' '.join(map(str, slow.cmd[3:5]))
        return f'[task] reminder skipped: `{verb}` took over {_GIT_TIMEOUT_S} s (slow git).'


def _said(cwd: Path, branch: str) -> str | None:
    found = ['uncommitted changes'] if _git(cwd, 'status', '--porcelain', '--untracked-files=no')[1] else []
    code, ahead = _git(cwd, 'rev-list', '--count', f'refs/remotes/origin/{branch}..HEAD')
    if code != 0:
        found.append('never been pushed')
    elif ahead != '0':
        found.append(f'{ahead} unpushed commit(s)')
    return f'[task] {branch} has {" and ".join(found)}: {REMINDER}.' if found else None


def main(argv: list[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """``stop``: the ``Stop`` agent hook on the payload in *stdin* -- a system message, never a block."""
    if (argv or [None])[0] != 'stop':
        emit('usage: python -m dev_lab.dev.taskremind stop', err=True)
        return 2
    try:
        payload: object = json.load(stdin or sys.stdin)
    except ValueError:
        return 0
    where = cast('dict[str, object]', payload).get('cwd') if isinstance(payload, dict) else None
    if said := reminder(Path(where) if isinstance(where, str) and where else Path.cwd()):
        emit(json.dumps({'systemMessage': said}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
