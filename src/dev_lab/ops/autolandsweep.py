"""The auto-land sweep (PROPOSED, OFF until the user's receipt): each reviewed PR the gates clear is landed, unattended.

The break-glass host's tick (:meth:`dev_lab.ops.breakglass.Server.tick`) runs it when the host file's
``[ops.breakglass.autoland] enabled`` is true. For every open, non-draft PR into a served repo's integration branch it
reads the :class:`~dev_lab.ops.autoland.Evidence` -- the author seat, the changed paths, the PR thread and board
comments, and (only once the comment gates pass) the tree's conflict and frozen judges and, where the roster requires
them for the repo, the tests (:func:`tests_wait`) -- and asks
:func:`dev_lab.ops.autoland.judge`. Cleared: *land* (the server's admission and merge). Held: *wait* with the missing
gates, which the server says ONCE per (PR, head, cause) (:mod:`dev_lab.ops.notices`). One PR never stops the sweep:
a read the forge refuses is logged and the sweep goes on.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from typing import Protocol

from lab_commons.log import emit

from dev_lab.dev.failprint import Fingerprints
from dev_lab.dev.forge import forge_of_url
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgemerge import hidden_reds
from dev_lab.dev.forgemergewaits import green_waits
from dev_lab.dev.forgestatus import CommitStatus
from dev_lab.dev.hostedparts import pull_request_parts
from dev_lab.dev.lanepolicy import Policy
from dev_lab.dev.roles import TESTS, roles_of_url
from dev_lab.ops import request as requests
from dev_lab.ops.autoland import Evidence, Missing, Roster, judge, tree_judge_owed
from dev_lab.ops.wavesweep import Listing, Pull, policy_at_base

__all__ = ['Reviewed', 'reason_of', 'sweep', 'tests_wait']


class Reviewed(Listing, Protocol):
    """What the sweep reads of one served repository's forge beyond the wave sweep's listing."""

    @property
    def fingerprints(self) -> Callable[[str], Fingerprints]:
        """A ref's failure fingerprints (:func:`dev_lab.dev.forgestatus.fingerprints_at`)."""
        ...

    def author(self, number: int) -> tuple[str, str]:
        """``(seat, login)``: the seat of the stamp opening PR *number*'s body (``''``: none) and its forge author."""
        ...

    def changed_paths(self, number: int) -> tuple[str, ...]:
        """Every path PR *number* changes against its base."""
        ...

    def board_comments(self, number: int) -> Sequence[tuple[int, str, str]]:
        """``(id, login, body)`` of every comment on PR *number*'s thread and on each open issue labeled ``board``."""
        ...

    def tree_walls(self, number: int, base: str, head: str) -> tuple[str, tuple[str, ...]]:
        """``(conflict, frozen)`` of *head* into *base*: the conflict (``''``: clean) and unreceipted frozen changes."""
        ...


def reason_of(head: str) -> str:
    """The reason an auto-landed merge records."""
    return f'auto-land: LAND {head[:12]} by a declared reviewer seat, every gate passed'


def tests_wait(forge: Reviewed, url: str, policy: Policy, base: str, head: str) -> str:
    """Gate 7: ``''`` when every required ``tests/<part>`` of *head* stands PASS, or its red is INHERITED; else why.

    Green is merge-ready's own reading (:func:`dev_lab.dev.forgemergewaits.green_waits`). A head whose only wait is
    a red -- the same reading passes once each ``failure`` is read as ``success`` -- is admitted when every failing
    id it records is also red on *base* (D18's reading, :func:`dev_lab.dev.forgemerge.hidden_reds`). A red that
    records no failing id cannot be shown inherited, so it holds.
    """
    posted = forge.statuses(head)
    tests, hosted = roles_of_url(url).kind(TESTS), pull_request_parts(forge.declaration(base))

    def waits(statuses: Sequence[CommitStatus]) -> list[str]:
        return green_waits(head, statuses, tests=tests, systems=policy.merge_systems, hosted=hosted)

    if not (said := waits(posted)):
        return ''
    if waits([replace(one, state='success') if one.state == 'failure' else one for one in posted]):
        return '; '.join(said)  # pending, unrun or missing: not a red to judge
    if not any(subjects for nodes in forge.fingerprints(head).values() for subjects in nodes.values()):
        return f'{"; ".join(said)} (the red records no failing id, so it cannot be shown inherited from {base})'
    return hidden_reds(forge.fingerprints, head, base, posted) or ''


def _evidence(forge: Reviewed, url: str, policy: Policy, pull: Pull, roster: Roster) -> Evidence:
    seat, login = forge.author(pull.number)
    found = Evidence(pull.number, pull.head, seat, login, forge.changed_paths(pull.number),
                     tuple(forge.board_comments(pull.number)))  # fmt: skip
    if not tree_judge_owed(found, roster):
        return found
    conflict, frozen = forge.tree_walls(pull.number, pull.base, pull.head)
    required = roster.requires_tests(forge_of_url(url).identity)
    tests = tests_wait(forge, url, policy, pull.base, pull.head) if required else ''
    return replace(found, conflict=conflict, frozen=frozen, tests=tests)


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
                if (policy := policy_at_base(forge, pull.base, url)).integration != pull.base:
                    continue
                missing = judge(_evidence(forge, url, policy, pull, roster), roster)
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
