"""THE REVIEW READING: whether a head is reviewed, read as the trusted declaration says -- REPORTED, never waited on.

The review is ADVISORY on both forges (user rulings 2026-11-11/12): merge-ready names this function's answer as a
warning and merges anyway; nothing blocks on it. the declaration it reads is the base's
``[tool.dev_lab.review]`` (:func:`~dev_lab.dev.forgereview_declared.forge_review`), the verdicts are the forge's
(:mod:`~dev_lab.dev.reviewgate`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev._forgebackends import ADVISORY, JUDGE_HOST, require_producer
from dev_lab.dev.reviewgate import (
    forge_posted,
    status_gate,
)
from dev_lab.dev.roles import HOST

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client
    from dev_lab.dev.reviewgate import Reviewed

__all__ = ['review_gate']


def review_gate(client: Client, *, base: str, by: str) -> Reviewed:
    """THE ONE READING of whether a head is reviewed, which merge-ready reports and never waits on.

    *by* is the kind the family binds ``review`` to (:mod:`dev_lab.dev.roles`): reviewed by ``ci`` or ``hpc``, a head
    is reviewed when the forge posted a ``tests/review`` success (:func:`~dev_lab.dev.reviewgate.review_missing`);
    *base* names the trusted declaration (:func:`forge_review`). A ``host`` (judge) review's verdict is
    ADVISORY (:data:`~dev_lab.dev._forgebackends.ADVISORY`, user ruling 2026-11-11): posted as information on Gitea,
    never a merge condition on either forge, so its gate never waits.

    Raises:
        NotWired: review bound to a host on a forge that wires no judge host.

    """
    if by == HOST:
        require_producer(client.backend, JUDGE_HOST, f'review bound to a host (a judge) for {base}')
        if JUDGE_HOST in ADVISORY:  # posted as information, never waited on (user ruling 2026-11-11)
            return lambda _statuses: None
    return status_gate(forge_posted(client))


# the one review gate every merge door reads, split from forgereview_declared
__provenance__ = ('original',)
