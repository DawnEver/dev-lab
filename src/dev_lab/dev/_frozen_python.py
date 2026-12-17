"""The paths an INTERPRETER line may write -- the Python half of the USER-FROZEN-FILES shell judge.

A ``python -c``/heredoc line writes through code, not a shell verb, so :func:`dev_lab.dev.frozen.shell_targets`'s
redirects and verbs never see it (2026-11-30: a frozen file rewritten by ``python -c "open(...).write(...)"``).
Code is not parsed: when the line runs an interpreter AND its text holds a write call (:data:`WRITE_CALL`), every
quoted literal in it is a candidate target, and :func:`dev_lab.dev.frozen.refuse_write` refuses only a frozen one.
A candidate is the REPO-RELATIVE path the code spells: literals joined by ``/`` or an all-literal ``os.path.join``
are one path, and a literal joined onto a base the line does not spell (``root / 'pyproject.toml'``) is that unknown
base's child, never the same-named file at the checkout root (2026-12-14: ``scratch/row3/pyproject.toml`` was
refused as the frozen ``pyproject.toml``). A script file's writes are not visible here; the commit stage judges those.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ['INTERPRETER', 'WRITE_CALL', 'python_targets']

#: An interpreter invocation: ``python``, ``python3.14``, ``py``, a venv's ``python.exe``.
INTERPRETER: Final = r'(?:^|[\s/\\;&|(])(?:python[\d.]*|py)(?:\.exe)?(?=\s)'
#: A call that writes, moves or removes a file.
WRITE_CALL: Final = (
    r"open\([^)]*,\s*(?:mode\s*=\s*)?['\"](?:[wax]|r\+)"
    r'|\.write_(?:text|bytes)\(|\.(?:unlink|rename|replace|touch|rmdir)\('
    r'|\bos\.(?:remove|unlink|rename|replace)\(|\bshutil\.'
)
_LITERAL: Final = re.compile(r"""(['"])([^'"\s;|&<>]+)\1""")


#: An ``os.path.join(...)`` call with no nested call, its arguments in group 1.
_JOIN: Final = re.compile(r'os\.path\.join\(([^()]*)\)')
#: What sits between two literals ``/``-joined into one path: ``'a' / 'b'`` or ``Path('a') / 'b'``.
_JOINED: Final = re.compile(r'\s*\)?\s*/\s*')
#: A ``/`` right before a literal: the literal is a child of whatever stands left of it.
_CHILD: Final = re.compile(r'/\s*$')


def _joined(command: str) -> tuple[list[str], set[int]]:
    """The all-literal ``os.path.join`` paths of *command*, and the start of every literal inside any join call."""
    paths: list[str] = []
    inside: set[int] = set()
    for call in _JOIN.finditer(command):
        args = [arg for arg in call.group(1).split(',') if arg.strip()]
        literals = list(_LITERAL.finditer(command, call.start(1), call.end(1)))
        inside.update(literal.start() for literal in literals)
        if literals and len(literals) == len(args):
            paths.append('/'.join(literal.group(2) for literal in literals))
    return paths, inside


def python_targets(command: str) -> list[str]:
    """Every path *command*'s literals spell when it runs an interpreter on code holding a write call, else none."""
    if not re.search(INTERPRETER, command) or not re.search(WRITE_CALL, command):
        return []
    found, inside = _joined(command)
    chain: list[str] = []
    end = -1
    for match in _LITERAL.finditer(command):
        if match.start() in inside:
            continue
        if chain and _JOINED.fullmatch(command, end, match.start()):
            chain.append(match.group(2))
        else:
            if chain:
                found.append('/'.join(chain))
            chain = [] if _CHILD.search(command, 0, match.start()) else [match.group(2)]
        end = match.end() if chain else -1
    if chain:
        found.append('/'.join(chain))
    return found
