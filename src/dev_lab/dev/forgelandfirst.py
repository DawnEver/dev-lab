"""WHAT IS READY LANDS FIRST: a serve turn merges the decided pull requests before it does anything long.

The merge was the last step of a turn, behind the claims, every run of the seat and the retention. On 2027-01-01 a
batch the user had put first stood ready for 65 minutes: two turns of the server, both long. Now the elected poller
(:mod:`dev_lab.dev.forgepoller`) asks the one merge decision of each open pull request that is no draft before it
reads the quota, those under :data:`~dev_lab.dev.forgeyield.USER_LABEL` before the others, then the current merge batch
(:mod:`dev_lab.dev.forgebatch`). The one condition a turn makes itself, ``tests/security``, is made here for each of
them: at the end of the turn it came after this pass, so a batch marked ready waited two whole turns for its landing
(70 minutes and counting, 2027-01-02). The sweep at the end of the
turn still asks it of every branch, so nothing waits for a label.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

from dev_lab.dev import ciworkflows
from dev_lab.dev.forgebatch import current
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgeintegration import MERGED, Child, feedback, fetch_pull, publish, settle
from dev_lab.dev.forgepoller import polls
from dev_lab.dev.forgepulls import ListingIncomplete, pr_list
from dev_lab.dev.forgesecurity import step as security_step
from dev_lab.dev.forgework import Client
from dev_lab.dev.forgeyield import USER_LABEL
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.roles import HPC, MERGE, roles_at
from dev_lab.dev.tickholder import phase

__all__ = ['land_first']


def land_first(
    root: Path,
    built: Client,
    *,
    host: str,
    ttl: timedelta,
    fetch: Callable[[Path], None],
    say: Callable[[str], None],
) -> list[int]:
    """Merge every pull request whose decision stands, where this *host* polls and merges; their numbers.

    A forge, fetch or git failure is said and leaves that merge to the sweep.
    """
    phase('landing what is ready')
    landed: list[int] = []
    try:
        policy = load_policy(root)
        if roles_at(root).kind(MERGE) != HPC or not policy.pr_merges_since:
            return landed
        ready = [pull for pull in pr_list(built) if pull.base == policy.integration and not pull.draft]
        if not ready or not polls(built, host, ttl, say):
            return landed
        fetch(root)
        batch = current((pull.number, pull.head) for pull in ready)
        light = ciworkflows.light_gates(root)
        for pull in sorted(ready, key=lambda one: (USER_LABEL not in one.labels, one.head != batch, one.number)):
            if not light:
                security_step(root, built, say=say, only=pull.number)
            try:  # one that fails keeps none of the others from landing
                child = Child(pull.head, fetch_pull(root, 'origin', pull.number), built, pull.number)
                said = settle(root, child, policy, feedback(root, child, policy))
                if said.summary == MERGED:
                    landed.append(pull.number)
                    say(f'[serve] landed first: #{pull.number} -- {publish(child, said)}')
            except (ForgeCallFailed, OSError, ValueError) as failed:
                say(f'[serve] #{pull.number} was not landed first, the sweep asks again: {failed}')
    except (ForgeCallFailed, ListingIncomplete, OSError, ValueError) as failed:
        say(f'[serve] what is ready was not landed first, the sweep asks again: {failed}')
    return landed


# ORIGINAL: 2027-01-01, a ready pull request waits for no long turn
__provenance__ = ('original',)
