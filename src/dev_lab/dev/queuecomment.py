"""QUEUE-IS-GENERATED: ``forge issue comment`` refuses a hand comment on the repo's declared queue issue.

The queue issue (``[tool.dev_lab.forum] queue``, v1's #13) is an index the serve regenerates from the task issues
(:mod:`dev_lab.dev.taskindex`); an assignment, question, ruling or verdict posted there by hand is one no task issue
holds, and no seat owning that task hears it. The door is the task issue itself. Same shape as
BROADCAST-FROM-JOURNAL on the broadcast issue: the forge door is the one place a hand post is stopped, since every
other forge client is already refused (``FORGE-WRITE-VIA-*``). An undeclared or unreadable queue admits.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from dev_lab.dev import forumthreads

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ['QUEUE_IS_GENERATED', 'comment_refusal']

QUEUE_IS_GENERATED: Final = 'QUEUE-IS-GENERATED'


def comment_refusal(root: Path, number: int) -> str | None:
    """Why a hand comment on issue *number* from the checkout at *root* is refused; ``None`` admits."""
    try:
        queue = forumthreads.queue_of(root)
    except OSError, ValueError:
        return None
    if queue != number:
        return None
    return (
        f'{QUEUE_IS_GENERATED}: #{number} is the queue index, regenerated from the task issues by '
        f'`forge queue --render {number}`, so a hand comment there reaches no task and no owner seat. Door: comment '
        'on the task issue (forge issue comment <task issue> --body ...); set its state with '
        'forge task state <task issue> <state> [--blocked "<what>"]\n'
        f'details: docs-src/dev/refusals.md#{QUEUE_IS_GENERATED.lower()} (dev-lab)'
    )


# ORIGINAL: 2026-11-30, QUEUE-IS-GENERATED: a hand comment on the queue issue refused
__provenance__ = ('original',)
