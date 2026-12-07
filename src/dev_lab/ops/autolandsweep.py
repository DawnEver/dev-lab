"""The auto-land sweep (PROPOSED, OFF until the user's receipt): each reviewed PR the gates clear is landed, unattended.

The break-glass host's tick (:meth:`dev_lab.ops.breakglass.Server.tick`) runs it when the host file's
``[ops.breakglass.autoland] enabled`` is true. For every open, non-draft PR into a served repo's integration branch it
reads the :class:`~dev_lab.ops.autoland.Evidence` -- the author seat, the changed paths, the PR thread and board
comments, and (only once the comment gates pass) the tree's conflict and frozen judges -- and asks
:func:`dev_lab.ops.autoland.judge`. Cleared: *land* (the server's admission and merge). Held: *wait* with the missing
gates, which the server says ONCE per (PR, head, cause) (:mod:`dev_lab.ops.notices`). One PR never stops the sweep:
a read the forge refuses is logged and the sweep goes on.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from typing import Protocol

from lab_commons.log import emit

from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.ops import request as requests
from dev_lab.ops.autoland import Evidence, Missing, Roster, judge, tree_judge_owed
from dev_lab.ops.wavesweep import Listing, policy_at_base

__all__ = ['Reviewed', 'reason_of', 'sweep']


class Reviewed(Listing, Protocol):
    """What the sweep reads of one served repository's forge beyond the wave sweep's listing."""

    def author_seat(self, number: int) -> str:
        """The seat of the provenance stamp opening PR *number*'s body, ``''`` when it carries none."""
        ...

    def changed_paths(self, number: int) -> tuple[str, ...]:
        """Every path PR *number* changes against its base."""
        ...

    def board_comments(self, number: int) -> Sequence[tuple[int, str]]:
        """``(id, body)`` of every comment on PR *number*'s thread and on each open issue labeled ``board``."""
        ...

    def tree_walls(self, number: int, base: str, head: str) -> tuple[str, tuple[str, ...]]:
        """``(conflict, frozen)`` of *head* into *base*: the conflict (``''``: clean) and unreceipted frozen changes."""
        ...


def reason_of(head: str) -> str:
    """The reason an auto-landed merge records."""
    return f'auto-land: LAND {head[:12]} by a declared reviewer seat, every gate passed'


def _evidence(forge: Reviewed, number: int, base: str, head: str, roster: Roster) -> Evidence:
    found = Evidence(number, head, forge.author_seat(number), forge.changed_paths(number),
                     tuple(forge.board_comments(number)))  # fmt: skip
    if not tree_judge_owed(found, roster):
        return found
    conflict, frozen = forge.tree_walls(number, base, head)
    return replace(found, conflict=conflict, frozen=frozen)


def sweep(
    repos: Iterable[str], forge_for: Callable[[str], Reviewed], roster: Roster, *,
    land: Callable[[requests.Merge], str | None], wait: Callable[[str, int, str, str, list[Missing]], None],
    refused: type[Exception],
) -> list[str]:  # fmt: skip
    """What *land* said for each PR of *repos* the gates clear, in order.

    *wait* gets ``(repo, pr, head, integration, missing)`` for each PR the gates hold.
    """
    said: list[str] = []
    for url in repos:
        forge, repo = forge_for(url), forge_of_url(url).identity
        for pull in forge.open_pulls():
            if pull.draft:
                continue
            try:
                if policy_at_base(forge, pull.base, url).integration != pull.base:
                    continue
                missing = judge(_evidence(forge, pull.number, pull.base, pull.head, roster), roster)
                if missing:
                    wait(repo, pull.number, pull.head, pull.base, missing)
                    continue
                landed = land(requests.Merge(repo, pull.number, pull.head, reason_of(pull.head)))
            except (refused, ForgeCallFailed, OSError, ValueError) as why:
                emit(f'[autoland] {url} #{pull.number} skipped: {str(why).splitlines()[0]}', err=True)
                continue
            if landed is not None:
                said.append(landed)
    return said


# ORIGINAL: 2026-12-07, auto-land on review (PROPOSED): the tick lands what LAND (+ CC) and every gate clear
__provenance__ = ('original',)
