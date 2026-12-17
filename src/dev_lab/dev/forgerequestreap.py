"""WHAT BECOMES OF A REQUEST STATUS once its head moves on, its deadline passes, or it was an issue (user ruling D525).

A request is ONE ``request/<producer>`` status on its head (:mod:`dev_lab.dev.forgerequest`), so nothing piles up
to close: a later ask overwrites it, and the verdict settles it in place. Three rules remain, each idempotent:

* CARRIED: when an open PR's head changes, each request still waiting unclaimed or settled ``failure`` on the old
  head is posted onto the new head, its asker line verbatim (:func:`carry_requests`) -- a need its asker still
  holds. A request settled ``success``, claimed, or refused at its commit stays where it was. A request the new head
  already carries is never posted twice.
* EXPIRED: an unclaimed request past its ``until`` deadline is settled ``error`` on its own context, refused at its
  commit as ``no room`` (:func:`expire`): an answer, never a wait, whether or not a host considered it. An ask with
  no deadline is bounded by its class's ``starve_after`` (``[tool.lab_commons.schedule]``, ``request`` 48 h by
  default; toolchain 2026-12-14: an undated ask otherwise waited forever, alarmed and never answered).
* DRAINED: an open issue still labeled the request label is closed ONCE, its comment naming the cause
  (:data:`MIGRATED`, :func:`close_request`; :mod:`dev_lab.dev.forgetidy` applies it) -- no host reads one.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

from lab_commons.compute.model import REQUEST

from dev_lab.dev._forge_records import PullRequest
from dev_lab.dev._forgeschedule_requests import requests_on
from dev_lab.dev.forgeclaim import REFUSED_AT_COMMIT, forge_now
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete, pr_list
from dev_lab.dev.forgeschedule import load_schedule
from dev_lab.dev.forgesettled import SettledHistories
from dev_lab.dev.forgestatus import CommitStatus, status_history, status_post
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy

__all__ = ['MIGRATED', 'carry_requests', 'close_request', 'expire', 'serve_step']

#: The cause the one-time drain of request issues names (user ruling D525).
MIGRATED: Final = 'migrated D525: a request is now the `request/<producer>` status on its PR head'
#: What an unclaimed request past its deadline is settled with (the scheduler's ``NO_ROOM`` answer).
_NO_ROOM: Final = 'no room'
_HOUR: Final = timedelta(hours=1)


def carry_requests(
    client: Client,
    pull: PullRequest,
    previous_head: str,
    *,
    history: Callable[[Client, str], Sequence[CommitStatus]] = status_history,
) -> list[str]:
    """Re-post onto *pull*'s head each request waiting unclaimed or failed on *previous_head*; a line each.

    Nothing when the head did not move. A context the new head already carries is left alone, so a second call
    in one tick (or the next) posts nothing.
    """
    head = pull.head_sha
    if not previous_head or not head or previous_head == head:
        return []
    carried = [one for one in requests_on(history(client, previous_head)) if one.unclaimed or one.failed]
    if not carried:
        return []
    present = {status.context for status in history(client, head)}
    said = []
    for one in carried:
        if one.context in present:
            continue
        status_post(client, head, context=one.context, state='pending', description=one.asking.description)
        said.append(f'carried {one.context} of PR #{pull.number} from {previous_head[:12]} to {head[:12]}')
    return said


def expire(
    client: Client, sha: str, statuses: Sequence[CommitStatus], now: datetime, *, undated: timedelta | None = None
) -> list[str]:
    """Settle ``error`` each unclaimed request on *sha* (*statuses* oldest first) past its deadline; a line each.

    An ask with no deadline expires once it has waited *undated* since it was posted (``None``: never).
    """
    said = []
    for one in requests_on(statuses):
        if not one.unclaimed:
            continue
        deadline = one.asked.deadline
        if deadline is not None and now > deadline:
            short, why = 'unclaimed at its deadline', f'unclaimed at its deadline {deadline.isoformat()}'
        elif deadline is None and undated is not None and one.asking.created and now - one.asking.created > undated:
            waited = (now - one.asking.created) / _HOUR
            why = f'unclaimed {waited:.1f} h, past the {undated / _HOUR:g} h starve_after bound'
            short = why
        else:
            continue
        status_post(
            client, sha, context=one.context, state='error', description=f'{REFUSED_AT_COMMIT} {_NO_ROOM}: {why}'
        )
        said.append(f'expired {one.context} at {sha[:12]}: {short}')
    return said


def serve_step(root: Path, built: Client, *, say: Callable[[str], None]) -> None:
    """Each open PR's request statuses on the poller's tick: carried onto a moved head, expired past their deadline.

    The head each PR had when this step last ran is kept beside the settled histories
    (:meth:`~dev_lab.dev.forgesettled.SettledHistories.previous_head`). Idempotent; a failure is said, never raised.
    """
    integration = load_policy(root).integration
    hours = load_schedule(root).starve_after_hours.get(REQUEST)
    undated = None if hours is None else timedelta(hours=hours)
    try:
        history = SettledHistories(built)
        now = forge_now(built)
        for pull in pr_list(built):
            if pull.base != integration or not pull.head_sha or pull.fork:
                continue
            before = history.previous_head(pull.number, pull.head_sha)
            carried = carry_requests(built, pull, before)
            for line in carried + expire(built, pull.head_sha, history.fresh(pull.head_sha), now, undated=undated):
                say(f'[serve] {line}')
    except (ForgeCallFailed, ListingIncomplete, ValueError, OSError) as failed:
        say(f'[serve] the request carry did not run: {failed}')


def close_request(client: Client, number: int, why: str, *, by: str) -> None:
    """Close request issue *number*, its comment naming *why* and who closed it (*by*); reopening undoes it."""
    client.issue_comment(number, f'Closed by `{by}`: {why}. Reopen to undo.')
    client.issue_close(number)


__provenance__ = ('original',)
