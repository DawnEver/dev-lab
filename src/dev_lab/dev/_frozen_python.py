"""The paths an INTERPRETER line may write -- the Python half of the USER-FROZEN-FILES shell judge.

A ``python -c``/heredoc line writes through code, not a shell verb, so :func:`dev_lab.dev.frozen.shell_targets`'s
redirects and verbs never see it (2026-11-30: a frozen file rewritten by ``python -c "open(...).write(...)"``).
Code is not parsed: when the line runs an interpreter AND its text holds a write call (:data:`WRITE_CALL`), every
quoted literal in it is a candidate target, and :func:`dev_lab.dev.frozen.refuse_write` refuses only a frozen one,
so over-reading costs nothing. A script file's writes are not visible here; the commit stage judges those.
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


def python_targets(command: str) -> list[str]:
    """Every quoted literal of *command* when it runs an interpreter on code holding a write call, else none."""
    if not re.search(INTERPRETER, command) or not re.search(WRITE_CALL, command):
        return []
    return [match.group(2) for match in _LITERAL.finditer(command)]
