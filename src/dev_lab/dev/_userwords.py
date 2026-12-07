"""THE USER'S WORDS ARE RECORDED BYTE-EXACT: every door taking ``--approved "<the user's words>"`` shares this.

Two places lose them, both measured:

* ON THE WAY IN (v1 #1 52053): Git Bash handed Windows Python ``?????17???`` for Chinese words -- the argv is gone
  before Python runs. :func:`approval` refuses words a console already replaced, naming ``--approved-file``, which
  carries every character whatever the code page.
* ON THE WAY OUT (2026-12-07): the ``worktrees --remove``, ``branchset --discard`` and ``scratch clear`` doors
  recorded a CJK approval as ``????``. Their record IS the line they print, read back from a pipe (the agent's
  shell, a background log), and a piped stdout on Windows defaults to the locale code page (cp1252), so
  :func:`lab_commons.log.emit` degraded each character to ``?`` -- right for a console VIEW, wrong for a record of
  who decided. :func:`record_in_utf8` makes a piped stream UTF-8; a console (a TTY) is written as wide characters
  whatever its code page, so it is left alone.
"""

from __future__ import annotations

import contextlib
import re
import sys
from pathlib import Path
from typing import Final, TextIO

__all__ = ['APPROVED_FILE_HELP', 'approval', 'record_in_utf8']

#: The ``--approved-file`` option's help, one wording for every door.
APPROVED_FILE_HELP: Final = "the user's approval words from a UTF-8 file (- is stdin): carries every character"

#: What a console that could not carry the user's words left of them: U+FFFD, or a run of ``?`` (v1 #1 52053).
#: A lone ``?`` is a word the user may have typed.
_LOST: Final = re.compile('�|\\?{2,}')


def approval(words: str, file: str = '', *, speaker: str) -> str:
    """The user's approval words, whitespace-normalized: from *file* (UTF-8; ``-`` is stdin) when named, else *words*.

    A provenance quote is never recorded lossy: words a console already replaced raise :class:`ValueError` naming
    the file door. *speaker* prefixes the refusal (``[<speaker>]``).
    """
    raw = (sys.stdin.buffer.read() if file == '-' else Path(file).read_bytes()) if file else None
    try:
        text = words if raw is None else raw.decode('utf-8')
    except UnicodeDecodeError as undecodable:
        msg = f'[{speaker}] the approval file {file} is not UTF-8 ({undecodable.reason}): save it as UTF-8'
        raise ValueError(msg) from undecodable
    text = ' '.join(text.split())
    if _LOST.search(text):
        msg = (
            f'[{speaker}] the approval words "{text}" were lost in transit (a console code page replaced them), '
            'so they cannot be the record of the user order. Door: write the words to a UTF-8 file and pass '
            '--approved-file <path> (or - for stdin)'
        )
        raise ValueError(msg)
    return text


def record_in_utf8(*streams: TextIO | None) -> None:
    """Make each piped stream of *streams* (default stdout and stderr) write UTF-8; a TTY or UTF-8 one is left."""
    for stream in streams or (sys.stdout, sys.stderr):
        if stream is None or (stream.encoding or '').replace('-', '').lower() == 'utf8':
            continue
        with contextlib.suppress(AttributeError, ValueError, OSError):  # a stream without reconfigure stays as is
            if not stream.isatty():
                stream.reconfigure(encoding='utf-8')  # type: ignore[attr-defined]
