"""``forge run withdraw --ref <ref>``: a PR tip's own claims released RETRYABLE, its unstarted cluster tasks cancelled.

``forge run supersede`` settles only the claims on a ref's EARLIER heads; nothing withdrew a tip's OWN claim, and
the one cancel door (``lab_commons.hpc cancel``) runs on an account's login node. An integrator freeing the shared
Slurm allocation for an integration run needs that door (user ruling 2026-12-02, dev-lab #1305).

:func:`withdraw_tip` posts each live claim on the ref's CURRENT tip ``error`` :data:`WITHDRAWN` -- a
:data:`~dev_lab.dev.producer.RETRYABLE` release, so the part is back in the queue and offered again on a later
tick, never judged failed. That forge write IS the cancel request: the serving seat's next tick reads it
(:func:`withdrawn`) and withdraws the run's pending tasks, its started ones draining
(:func:`dev_lab.dev.forgesupersede.drain_settled`); nothing is ssh'd from a workstation. The integration branch and
the trunk are refused by name: withdrawing them is never this verb's job.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from dev_lab.dev.forgeclaim import Claim
from dev_lab.dev.forgecoalesce import PUBLISHING
from dev_lab.dev.forgeschedule import tip_of
from dev_lab.dev.forgestatus import status_history, status_post
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.producer import RETRYABLE, Owner, owned

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from dev_lab.dev.forgestatus import CommitStatus
    from dev_lab.dev.forgework import Client

__all__ = ['WITHDRAWN', 'withdraw_tip', 'withdrawn']

#: The description prefix of a withdrawn claim: RETRYABLE (open again), and the seat's cue to cancel the run.
WITHDRAWN: Final = f'{RETRYABLE} -- withdrawn by forge run withdraw'
#: The status contexts a part's claim lives in (:func:`dev_lab.dev.platformparts.part_context`).
_PART_CONTEXT: Final = 'tests/'


def withdraw_tip(root: Path, client: Client, ref: str, reason: str = '') -> tuple[str, list[str]]:
    """Release every live claim on *ref*'s tip :data:`WITHDRAWN`; ``(tip, contexts released)``.

    A claim ``publishing`` its record finishes; a verdict stands. Raises :class:`ValueError` for the integration
    branch or the trunk, and for a ref with no tip -- before anything is written.
    """
    policy = load_policy(root)
    if ref in {policy.integration, policy.trunk}:
        kind = 'the integration branch' if ref == policy.integration else 'the trunk'
        msg = f'{ref} is {kind}: forge run withdraw never withdraws it; name a pull-request head'
        raise ValueError(msg)
    tip = tip_of(root, ref)
    if not tip:
        msg = f'{ref} has no tip on origin as last fetched: fetch, or name a live ref'
        raise ValueError(msg)
    history = status_history(client, tip)
    released: list[str] = []
    for context in sorted({one.context for one in history if one.context.startswith(_PART_CONTEXT)}):
        last = [one for one in history if one.context == context][-1]
        holder = Claim.parse(last.description) if last.state == 'pending' else None
        if holder is None or holder.progress.startswith(PUBLISHING):
            continue
        why = f'was {holder.progress or "claimed"} by {holder.login}@{holder.machine}' + (
            f'; {reason}' if reason else ''
        )
        status_post(
            client, tip, context=context, state='error', description=owned(Owner.SCHEDULING, f'{WITHDRAWN}: {why}')
        )
        released.append(context)
    return tip, released


def withdrawn(history: Sequence[CommitStatus], context: str, owner: Claim) -> bool:
    """Whether *context* was withdrawn after *owner*'s last claim post on it: the seat cancels that run."""
    posts = [one for one in history if one.context == context]
    mine = [at for at, one in enumerate(posts) if (held := Claim.parse(one.description)) and held.same_owner(owner)]
    after = posts[mine[-1] + 1 :] if mine else posts
    return any(one.state == 'error' and one.description.startswith(WITHDRAWN) for one in after)


# ORIGINAL: forge run withdraw, a PR tip's own claims released retryable (ruling 2026-12-02)
__provenance__ = ('original',)
