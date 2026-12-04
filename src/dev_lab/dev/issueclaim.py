"""Leased claims on an issue: who holds it, the claim door, and the queue body rendered from them.

A LEASED CLAIM IS UNIQUE (CLAIM-UNIQUE). ``claim <branch> until=<ISO>`` holds the issue until the forge time it
names: the holder is replayed from the leased claim comments in forge order (:func:`holder`), as
:mod:`~dev_lab.dev.forgeclaim` replays status claims -- the first takes it, another claimant only once the
holder's lease lapsed by that comment's own time, the holder's claimant renews it. A second claimant is refused
while the lease lives, naming the holder and its expiry; a lapsed lease is reclaimable. ``forge queue --render N``
regenerates issue N's body from those claims on every tracked task issue (:func:`render_queue`), never by hand.

A claim names its branch; :mod:`dev_lab.dev.forgeissue`'s ``issue claim`` door resolves the current one.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from lab_commons.log import emit

from dev_lab.dev import issuetracked
from dev_lab.dev.forge import Transport
from dev_lab.dev.forgeclaim import forge_now
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgework import Client, Comment, Issue
from dev_lab.dev.issuecomments import IssueComment, issue_comments

__all__ = [
    'DEFAULT_LEASE',
    'Claim',
    'ClaimRefused',
    'claim',
    'claims_of',
    'holder',
    'lease_of',
    'render_main',
    'render_queue',
]


_CLAIM: Final = re.compile(r'^claim\s+(\S+)(?:\s+until=(\S+))?\s*$', re.MULTILINE)


_ISO: Final = '%Y-%m-%dT%H:%M:%SZ'


#: How long a ``forge issue claim`` holds when no ``--lease`` is given.
DEFAULT_LEASE: Final = timedelta(hours=12)


_LEASE: Final = re.compile(r'^(\d+)([mhd])$')


@dataclass(frozen=True)
class Claim:
    """A ``claim <branch> [until=<ISO>]`` comment: the branch, who (the provenance line, empty for a human), where.

    *until* is the lease's end on the forge's clock (``''``: an unleased claim, which never holds the issue).
    """

    branch: str
    by: str
    url: str
    until: str = ''


class ClaimRefused(ValueError):
    """CLAIM-UNIQUE: another claimant's lease on the issue lives; the message names it, its expiry and the door."""


def claims_of(comments: Sequence[Comment]) -> tuple[Claim, ...]:
    """The LATEST claim per claimant, oldest first.

    A claimant is the ``machine · agent`` of the provenance line -- NOT the whole line, whose third
    part is the branch it was written from and so changes when the agent moves lanes. An unstamped
    (human) claim is its own claimant.
    """
    latest: dict[str, Claim] = {}
    for comment in comments:
        found = _claim_in(comment.body, comment.url)
        if found is None:
            continue
        who = _claimant(found)
        latest.pop(who, None)
        latest[who] = found
    return tuple(latest.values())


def _by(body: str) -> str:
    first = body.splitlines()[0] if body else ''
    return first if first.startswith('[') and first.endswith(']') else ''


def _claim_in(body: str, url: str) -> Claim | None:
    found = _CLAIM.findall(body)
    if not found:
        return None
    branch, until = found[-1]
    return Claim(branch, _by(body), url, until)


def _claimant(one: Claim) -> str:
    """``machine · agent`` of the provenance line; an unstamped (human) claim is its own claimant."""
    return _key(one.by) or one.url


def _key(by: str) -> str:
    return ' · '.join(by.strip('[]').split(' · ')[:2]) if by else ''


def _at(stamp: str) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp).astimezone(UTC)
    except ValueError:
        return None


def holder(comments: Sequence[IssueComment]) -> Claim | None:
    """The LEASED claim holding the issue whose comments are *comments* (forge order), or ``None``.

    Replayed comment by comment (module docstring): the first leased claim takes it; another claimant takes it only
    when the holder's lease had lapsed by that comment's own forge time; the holder's claimant renews it.
    """
    held: tuple[Claim, datetime] | None = None
    for comment in comments:
        found = _claim_in(comment.body, f'#{comment.id}')
        until = _at(found.until) if found is not None else None
        if found is None or until is None:
            continue
        at = _at(comment.created)
        same = held is not None and _claimant(found) == _claimant(held[0])
        if held is None or same or (at is not None and held[1] <= at):
            held = (found, until)
    return None if held is None else held[0]


type _Comments = Callable[[Client, int], Sequence[IssueComment]]


def _read(client: Client, number: int) -> Sequence[IssueComment]:
    return issue_comments(client, number)


def lease_of(text: str) -> timedelta:
    """``30m`` / ``12h`` / ``2d`` as a lease.

    Raises:
        ValueError: *text* is not ``<n>m|h|d``.

    """
    matched = _LEASE.match(text.strip())
    if matched is None:
        msg = f'a lease is <n>m, <n>h or <n>d (e.g. 12h); got {text!r}'
        raise ValueError(msg)
    return timedelta(**{{'m': 'minutes', 'h': 'hours', 'd': 'days'}[matched[2]]: int(matched[1])})


def _held_by_other(held: Claim | None, me: str, now: datetime) -> Claim | None:
    until = _at(held.until) if held is not None else None
    if held is None or until is None or until <= now or (me and _claimant(held) == me):
        return None
    return held


def _unique(number: int, held: Claim) -> ClaimRefused:
    who = held.by or f'an unstamped claimant ({held.url})'
    return ClaimRefused(
        f'CLAIM-UNIQUE: claim refused: #{number} is claimed by {who} with {held.branch} until {held.until}. '
        f'Door: forge issue claim {number} again after the lease lapses, or ask the integrator on the queue issue'
    )


def claim(
    client: Client,
    number: int,
    *,
    branch: str | None,
    lease: timedelta = DEFAULT_LEASE,
    now: datetime | None = None,
    read: _Comments = _read,
) -> Comment:
    """Comment ``claim <branch> until=<forge now + lease>`` on *number*; the door prepends the provenance line.

    Refused before posting while another claimant's lease lives; re-read after posting, so a race lost to a claim
    posted first is refused the same way (the losing comment counts for nothing, :func:`holder`). The holder's own
    claimant (the ``machine · agent`` of :attr:`Client.stamp`) renews.

    Raises:
        ValueError: no *branch* was given and HEAD is detached, so there is nothing to claim WITH.
        ClaimRefused: another claimant holds a live lease (CLAIM-UNIQUE).

    """
    named = branch
    if not named:
        msg = 'a claim names a branch: pass --branch, or run it on the lane branch (HEAD is detached)'
        raise ValueError(msg)
    clock = now or forge_now(client)
    me = _key(client.stamp or '')
    if other := _held_by_other(holder(read(client, number)), me, clock):
        raise _unique(number, other)
    until = (clock + lease).astimezone(UTC).strftime(_ISO)
    posted = client.issue_comment(number, f'claim {named} until={until}')
    won = holder(read(client, number))
    if won is not None and won.url != f'#{posted.id}' and (other := _held_by_other(won, me, clock)):
        raise _unique(number, other)
    return posted


def _lease_row(issue: Issue, held: Claim | None, now: datetime) -> str:
    until = _at(held.until) if held is not None else None
    if held is None or until is None:
        return f'| #{issue.number} | {issue.title} | unclaimed | | |'
    state = f'held until {held.until}' if until > now else f'LAPSED at {held.until} (reclaimable)'
    return f'| #{issue.number} | {issue.title} | {state} | {held.branch} | {held.by or "(unstamped)"} |'


def render_queue(client: Client, number: int, *, now: datetime | None = None, read: _Comments = _read) -> Issue:
    """Regenerate issue *number*'s body from the leased claims on every open tracked task issue; the edited issue."""
    clock = now or forge_now(client)
    tasks = client.issue_list(state='open', limit=500, labels=[issuetracked.TRACKED])
    rows = [_lease_row(one, holder(read(client, one.number)), clock) for one in tasks if one.number != number]
    stamp = clock.astimezone(UTC).strftime(_ISO)
    body = '\n'.join([
        f'<!-- generated by `forge queue --render {number}` at {stamp} from claim comments; never hand-edited -->',
        '',
        '| task | title | lease | branch | claimant |',
        '|---|---|---|---|---|',
        *rows,
    ])  # fmt: skip
    return client.issue_edit(number, body)


def render_main(root: Path, number: int, *, env: Mapping[str, str] | None, transport: Transport) -> int:
    """``forge queue --render N``: regenerate issue *number*'s body (:func:`render_queue`); exit 1 on a failure."""
    try:
        issue = render_queue(client_for(root, env=env, transport=transport), number)
    except (ForgeCallFailed, OSError, ValueError) as failed:  # a missing credential or remote is an OSError
        emit(f'[queue] {failed}', err=True)
        return 1
    emit(f'#{issue.number} rendered: {issue.url}')
    return 0


# leased issue claims and the queue render, split from forgeissue (2026-11-30)
__provenance__ = ('original',)
