"""ONE RETRY POLICY PER OWNER CLASS: whether a released part is claimed again (W5, dev-lab#644).

A release names its owner (:class:`~dev_lab.dev.producer.Owner`, ``class=<owner>``). Before W5 only a
:data:`~dev_lab.dev.producer.RETRYABLE` text reopened a claim, so a part refusal settled for good
and held the sha unsettled until a human re-ran it. Now the CLASS decides, from :data:`RETRIES`: ``code`` is never
retried (it is the author's red), a part refusal, an environment or a scheduling release until its limit, and a
class with no retries reopens only when its
release says :data:`~dev_lab.dev.producer.RETRYABLE` (no room, no network) -- a supersession or a deterministic
environment defect settles, never spinning every tick.

ONLY THE NEWEST HEAD IS RETRIED (user ruling 2026-11-16): a bounded class is requeued only while its sha is still
the newest head of its ref -- a PR's current head, the integration branch's tip (:func:`newest_head`). A superseded
run is never touched: it stays settled, its newer head is the candidate now.
:func:`dev_lab.dev.forgeclaim.assess` reads :func:`requeued`; the merge never waits on a non-code class
(:mod:`dev_lab.dev.forgemergewaits`).

A SPACED CLASS WAITS BEFORE EACH RETRY (:data:`SPACING`): its nth release is claimed again only ``n`` spacings after
it was posted, so one outage cannot spend every retry. Measured 2026-12-01: heads released ``class=environment`` at
20:22, 20:36 and 20:51Z -- each 15 min tick re-claimed them into the same broken environment (a ``deploy-fleet``
moving the kit), and the retries were gone inside 45 min, the heads settled for good.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Final

from dev_lab.dev.producer import REQUEUES, RETRYABLE, Owner, owner_of

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from dev_lab.dev.forgestatus import CommitStatus

__all__ = ['RETRIES', 'SPACING', 'newest_head', 'requeued']

#: How many releases of each class are requeued on one context of one sha beyond a RETRYABLE one. THE ONE TABLE.
RETRIES: Final[dict[Owner, int]] = {
    Owner.CODE: 0,
    Owner.ENVIRONMENT: 3,
    Owner.PART_REFUSAL: 3,
    Owner.SCHEDULING: 3,
    Owner.VENDOR_LICENSE: 0,
    Owner.NETWORK: 0,
    Owner.STATUS_PUBLISHING: 0,
    Owner.SETUP: 0,
}

#: How long a class's nth release waits, times ``n``, before it is claimed again; a class not here retries at once.
SPACING: Final[dict[Owner, timedelta]] = {Owner.ENVIRONMENT: timedelta(minutes=30)}


def newest_head(sha: str, tip: str) -> bool:
    """Whether *sha* is still its ref's newest head: the PR's current head, the integration branch's tip (*tip*)."""
    return bool(tip) and sha == tip


def requeued(history: Sequence[CommitStatus], *, newest: bool, now: datetime) -> bool:
    """Whether the last of *history* (one context's posts, oldest first) is a release the next tick claims again.

    A :data:`RETRYABLE` or :data:`~dev_lab.dev.producer.REQUEUES` release always is; otherwise its class decides
    (:data:`RETRIES`), counting every release of
    that class in *history*: ``code`` and an unowned ``error`` never are, a bounded class until its limit -- and
    only while its sha is the *newest* head (:func:`newest_head`); a superseded one stays settled. A spaced class
    (:data:`SPACING`) is due only once its spacing times the releases spent has passed since its last one, by the
    forge's *now*; a release the forge dated none is due.
    """
    if not history or history[-1].state != 'error':
        return False
    last = history[-1]
    if last.description.startswith((RETRYABLE, REQUEUES)):
        return True
    owner = owner_of(last.state, last.description)
    if owner is None or not newest:
        return False
    limit = RETRIES[owner]
    spent = sum(1 for one in history if one.state == 'error' and owner_of(one.state, one.description) is owner)
    due = last.created is None or now - last.created >= SPACING.get(owner, timedelta()) * spent
    return spent <= limit and due
