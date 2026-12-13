"""The DOORS a failed tool call's text names, answered by the walls post-tool hook (:mod:`dev_lab.dev.walls`).

* A git refusal on a stale ``index.lock``: the lane door of :func:`dev_lab.dev.indexlock.remedy`.
* A tree write -- ``git [-C dir] worktree add``, ``checkout`` or ``switch`` -- that ran out of space: the DISK-FULL
  line of :func:`dev_lab.dev.diskfull.tree_refusal` (the volume, its free space, the doors that free whole trees).
  :mod:`dev_lab.dev.diskfull` imports the process census and venvprune (measured 0.45 s), so it is imported only on
  a tree command: every other post-tool call stays inside the hook budget.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from lab_commons.log import emit

from dev_lab.dev import indexlock

__all__ = ['TREE_COMMAND', 'answer']

#: A command that writes a worktree's files: ``git [-C dir] worktree add``, ``checkout`` or ``switch``.
TREE_COMMAND: Final = re.compile(r'\bgit(?:\.exe)?(?:\s+-[Cc]\s+\S+)*\s+(?:worktree\s+add|checkout|switch)\b')


def answer(payload: dict[str, Any], texts: Sequence[str]) -> None:
    """Emit the first door each kind names in *texts*, the streams of the call *payload* describes."""
    if door := next((said for text in texts if (said := indexlock.remedy(text))), ''):
        emit(door)
    if not TREE_COMMAND.search(str((payload.get('tool_input') or {}).get('command') or '')):
        return
    from dev_lab.dev.diskfull import tree_refusal  # noqa: PLC0415 -- its census imports only on a tree command

    root = Path(payload.get('cwd') or Path.cwd())
    if full := next((said for text in texts if (said := tree_refusal(text, root))), ''):
        emit(full)
