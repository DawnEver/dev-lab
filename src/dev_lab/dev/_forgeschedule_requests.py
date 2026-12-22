"""Request statuses as :class:`~lab_commons.compute.model.Candidate` jobs, for :mod:`dev_lab.dev.forgeschedule`.

A request is ONE ``request/<producer>`` commit status on a served head (user ruling D525): :func:`requests_on` reads
every one a head's status history holds, its asker line kept from the post that asked it (a claim and a verdict
overwrite the head's latest status, never the history). :func:`request_candidates` turns the waiting ones into jobs,
their need-sets as their sha declares them; the declarations of every listed request are prefetched in ONE git child.
Carved out of ``forgeschedule`` to keep it inside the module-size band.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from lab_commons.compute.model import REQUEST, Candidate
from lab_commons.hpc.shell import FULL

from dev_lab.dev.forgeclaim import REFUSED_AT_COMMIT, Claim
from dev_lab.dev.forgerequest import (
    CONTEXT_PREFIX,
    UndeclaredRequest,
    context_producer,
    declared_request,
    prefetch_requests,
)
from dev_lab.dev.forgerequestline import Asked, parse_line

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime
    from pathlib import Path

    from dev_lab.dev.forgerequest import Declared
    from dev_lab.dev.forgestatus import CommitStatus

__all__ = ['Request', 'request_candidates', 'requests_on']


@dataclass(frozen=True)
class Request:
    """One request a head carries: its context, what its asker line says, the post that asked, and its latest post."""

    context: str
    asked: Asked
    asking: CommitStatus
    latest: CommitStatus

    @property
    def producer(self) -> str:
        """The producer it asks for: its context's ``request/<producer>[:<key>]``."""
        return context_producer(self.context)

    @property
    def unclaimed(self) -> bool:
        """Pending and no claim: its latest post is the asker line itself (nobody took it yet)."""
        return self.latest.state == 'pending' and Claim.parse(self.latest.description) is None

    @property
    def failed(self) -> bool:
        """Settled ``failure``: a need its asker still holds (carried onto a new head)."""
        return self.latest.state == 'failure'

    @property
    def waiting(self) -> bool:
        """Not settled: pending (asked or claimed), or an ``error`` release that is no refusal at its commit."""
        if self.latest.state == 'pending':
            return True
        return self.latest.state == 'error' and REFUSED_AT_COMMIT not in self.latest.description


def requests_on(statuses: Sequence[CommitStatus]) -> tuple[Request, ...]:
    """Every request a head's *statuses* (its history, oldest first) carry, by context; one never asked is none."""
    asking: dict[str, tuple[Asked, CommitStatus]] = {}
    latest: dict[str, CommitStatus] = {}
    for status in sorted(statuses, key=lambda one: one.id):
        if not status.context.startswith(CONTEXT_PREFIX):
            continue
        latest[status.context] = status
        if status.state == 'pending' and (asked := parse_line(status.description)) is not None:
            asking[status.context] = (asked, status)
    return tuple(Request(context, asked, post, latest[context]) for context, (asked, post) in sorted(asking.items()))


def request_candidates(
    root: Path,
    heads: Sequence[tuple[str, int]],
    history: Callable[[str], Sequence[CommitStatus]],
    repo: str,
    now: datetime,
    *,
    late: str,
    declare: Callable[..., Declared] = declared_request,
) -> list[Candidate]:
    """Every waiting request on *heads* (``(sha, PR number)``) as a job; one unclaimed past its deadline refused.

    A request whose producer is undeclared is still listed (part ``''``): the claim pass refuses it by name. Its
    origin is the login the forge recorded posting its asker line, never the line's own text.
    """
    found = [(sha, number, one) for sha, number in heads for one in requests_on(history(sha)) if one.waiting]
    prefetch_requests(root, [(sha, one.producer, one.asked.paths) for sha, _number, one in found])  # ONE git child
    jobs = []
    for sha, number, one in found:
        try:
            platform = declare(root, sha, one.producer, one.asked.paths).part
        except UndeclaredRequest:
            platform = ''
        deadline = one.asked.deadline
        late_now = deadline is not None and now > deadline and one.unclaimed
        jobs.append(
            Candidate(
                repo,
                one.context,
                sha,
                platform,
                REQUEST,
                one.asking.created or now,
                FULL,
                labels=one.asked.labels,
                number=number,
                origin=one.asking.creator,
                origin_host=one.asked.host,
                producer=one.producer,
                paths=one.asked.paths,
                refused=f'{late}: unclaimed at its deadline {deadline.isoformat()}' if late_now and deadline else '',
            )
        )
    return jobs
