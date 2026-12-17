"""OPEN FIX AT TASK NEXT (D442): ``task next`` names an open FIX on the task's integration head.

D442: a head judged FIX fixes its regressions before new work. A push onto it that is not the fix is REFUSED (user
ruling B37, 2026-12-10: :mod:`dev_lab.dev.landwait`, PUSH-WAITS-FOR-ITS-LAND, door "land #N first"; the fix is told
by its conventional ``fix`` commit subjects); this is the same word said where a seat TAKES
new work: when the task's ``pr/<task>/integration`` PR is open and its latest verdict at its head
(:func:`dev_lab.dev.landwait.latest_at`, the one reader) is ``fix``, ``task next`` prints one line naming the PR, the
head and the warning.

Here it stays a line, not a refusal: taking work is not stacking it -- the push is where the wall stands.
The forge read is bounded by :data:`DEADLINE_S`; a
failure or the deadline says :data:`UNREAD` with its cause and ``task next`` goes on.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev import taskhead

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['DEADLINE_S', 'UNREAD', 'task_line']

#: The wall-clock bound on the forge read, in seconds; past it ``task next`` goes on.
DEADLINE_S: Final = 5.0
#: What an unreadable review says (its cause follows).
UNREAD: Final = 'could not read the review'
_TAG: Final = '[open-fix]'
_FIX_WORD: Final = 'fix'


def task_line(
    root: Path,
    slug: str,
    *,
    integration: str = '',
    client: Callable[[], Client] | None = None,
    deadline_s: float = DEADLINE_S,
) -> str:
    """The open-FIX warning for task *slug*'s open integration PR (:mod:`dev_lab.dev.taskhead`); ``''`` with none."""
    from dev_lab.dev.forgeclient import client_for  # noqa: PLC0415 -- a network leaf, read only by task next
    from dev_lab.dev.forgepulls import pr_list  # noqa: PLC0415
    from dev_lab.dev.landwait import FIX_WARNING, latest_at  # noqa: PLC0415
    from dev_lab.dev.lanepolicy import load_policy  # noqa: PLC0415

    head = taskhead.default_head(slug)
    found: list[str] = []
    failed: list[Exception] = []

    def read() -> None:
        try:
            forge = client_for(root) if client is None else client()
            pulls = pr_list(forge)
            heads = taskhead.open_heads(pulls, integration or load_policy(root).integration, slug)
            pull = next((p for p in pulls if heads and p.head == heads[0] and p.state == 'open'), None)
            live = pull is not None and not pull.merged and bool(pull.head_sha)
            if pull is None or not live or latest_at(forge, pull, pull.head_sha) != _FIX_WORD:
                found.append('')
            else:
                found.append(
                    f'{_TAG} {pull.head}: PR #{pull.number} judged FIX at {pull.head_sha[:12]} -- {FIX_WARNING}'
                )
        except Exception as exc:  # noqa: BLE001 -- a warning must never fail task next
            failed.append(exc)

    worker = threading.Thread(target=read, name='open-fix', daemon=True)
    worker.start()
    worker.join(deadline_s)
    if failed:
        return f'{_TAG} {head}: {UNREAD} ({type(failed[0]).__name__}: {failed[0]}); D442 not checked'
    if not found:
        return f'{_TAG} {head}: {UNREAD} (timed out after {deadline_s:g} s); D442 not checked'
    return found[0]


__provenance__ = ('original',)
