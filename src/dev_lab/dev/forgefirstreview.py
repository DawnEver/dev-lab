"""SEAT FIRST REVIEW (D441, adjusted by D442, D445 (6)): any seat posts a per-PR verdict; the integrator lands.

* THE VERDICT (:func:`post_verdict`): ``approve`` or ``changes`` with findings, and the lens its reviewer missed
  (:func:`dev_lab.dev.reviewlenses.missed_lens`). ANY seat may post -- no roster, no count -- except the PR's own
  author seat (:func:`author_seat`, the provenance stamp opening the PR body). It is ONE comment per seat and head
  (seat, verdict, findings, missed lens, head sha, own change), the seat being the session's machine
  (:func:`dev_lab.dev.taskauthority.seat`).
* WHAT STANDS: a seat's LATEST verdict. A ``changes`` verdict stands across pushes until the same seat approves a
  later head or the integrator (the session or task holding the integrator consent credential,
  :func:`dev_lab.dev.hpcaccount.session.holder`) overrides it by name with a reason (:func:`override`, recorded
  on the PR). An
  ``approve`` stands only on the change it read: a new push voids it, a pure sync with integration keeps it -- the
  PR's own change from its merge base (:func:`own_change`), the rule ``forgereview`` measures by, never grows on a
  sync.
* THE STATUS: one aggregate :data:`~dev_lab.dev.forgecontexts.FIRST_REVIEW_CONTEXT` per head (:func:`aggregate`),
  ``success`` when no changes verdict stands, else ``failure`` naming the seats.
* LANDING (:func:`first_review_walls`, asked by :mod:`dev_lab.dev.forgelanding`): with no verdict nothing is asked;
  a standing changes verdict is :data:`FIRST_REVIEW` naming its seat and both doors. Break-glass waives it.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from dev_lab.dev.forgecontexts import FIRST_REVIEW_CONTEXT
from dev_lab.dev.forgegates import Wall
from dev_lab.dev.forgepulls import Marker, comment_list, comment_upsert, marker
from dev_lab.dev.forgestatus import status_post
from dev_lab.dev.reviewlenses import missed_lens

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = [
    'FIRST_REVIEW',
    'FirstReviewRefused',
    'Verdict',
    'aggregate',
    'approvals',
    'author_seat',
    'first_review_walls',
    'override',
    'own_change',
    'post_verdict',
    'standing_changes',
    'verdicts',
]

FIRST_REVIEW: Final = 'LANDING-NEEDS-FIRST-REVIEW-ANSWERED'

_FIELD: Final = re.compile(r'^- (?P<name>[a-z ]+): (?P<value>.*)$', re.MULTILINE)
_FINDINGS: Final = '\nFindings:\n'
_FORGE: Final = 'python -m dev_lab.dev.forge review'
_GRANT: Final = (
    'python -m dev_lab.dev.hpcaccount.session request [--task SLUG] > req.json && '
    'python -m dev_lab.ops.consent grant req.json --code <code>'
)


class FirstReviewRefused(ValueError):
    """A first-review verdict or override the rules refuse; the message names its cause and its door."""


@dataclass(frozen=True)
class Verdict:
    """One seat's verdict as its comment records it."""

    seat: str
    approve: bool
    head: str
    change: str
    missed: str
    findings: str


def author_seat(pull: PullRequest) -> str:
    """The seat that opened *pull*: the machine of the ``[machine · agent · branch]`` stamp opening its body."""
    first = pull.body.splitlines()[0] if pull.body else ''
    return first.strip('[]').split(' · ')[0] if first.startswith('[') and first.endswith(']') else ''


def own_change(client: Client, number: int) -> str:
    """A fingerprint of PR *number*'s own change from its merge base: its diff's changed lines, which a sync keeps."""
    lines = (line for line in client.pull_diff(number).splitlines()
             if line[:1] in '+-' or line.startswith('diff --git'))  # fmt: skip
    return hashlib.sha256('\n'.join(lines).encode('utf-8')).hexdigest()[:16]


def _parsed(body: str) -> Verdict | None:
    head, _, findings = body.partition(_FINDINGS)
    fields = {found['name']: found['value'].strip() for found in _FIELD.finditer(head)}
    if not {'seat', 'verdict', 'head'} <= fields.keys():
        return None
    return Verdict(fields['seat'], fields['verdict'] == 'approve', fields['head'], fields.get('change', ''),
                   fields.get('missed lens', ''), findings.strip())  # fmt: skip


def verdicts(client: Client, number: int) -> list[Verdict]:
    """Every first-review verdict on PR *number*, oldest first."""
    # the kind's keyed prefix, which the override's kind never matches
    tag = marker(Marker.FIRST_REVIEW, ' ').removesuffix(' -->').rstrip()
    return [one for c in comment_list(client, number) if tag in c.body and (one := _parsed(c.body))]


def _latest(client: Client, number: int) -> dict[str, Verdict]:
    return {one.seat: one for one in verdicts(client, number)}


def _overridden(client: Client, number: int, verdict: Verdict) -> bool:
    key = marker(Marker.FIRST_REVIEW_OVERRIDE, f'{verdict.seat}:{verdict.head}')
    return any(key in comment.body for comment in comment_list(client, number))


def standing_changes(client: Client, number: int) -> list[Verdict]:
    """The changes verdicts that stand on PR *number*: each seat's latest, unless the integrator overrode it."""
    latest = _latest(client, number).values()
    return [one for one in latest if not one.approve and not _overridden(client, number, one)]


def approvals(client: Client, pull: PullRequest) -> list[str]:
    """The seats whose latest verdict approves the change *pull*'s head carries (a sync keeps it, a push voids it)."""
    latest = [one for one in _latest(client, pull.number).values() if one.approve]
    change = own_change(client, pull.number) if any(one.head != pull.head_sha for one in latest) else ''
    return [one.seat for one in latest if one.head == pull.head_sha or (one.change and one.change == change)]


def aggregate(client: Client, pull: PullRequest) -> tuple[str, str]:
    """``(state, description)`` of *pull*'s head: ``failure`` naming the seats whose changes stand, else success."""
    if standing := [one.seat for one in standing_changes(client, pull.number)]:
        return 'failure', f'first review: changes stand from {", ".join(standing)}'
    approved = approvals(client, pull)
    return 'success', f'first review: {len(approved)} approve' + (f' ({", ".join(approved)})' if approved else '')


def _post_aggregate(client: Client, pull: PullRequest) -> str:
    state, said = aggregate(client, pull)
    status_post(client, pull.head_sha, context=FIRST_REVIEW_CONTEXT, state=state, description=said)
    return f'#{pull.number} {pull.head_sha[:12]}: {FIRST_REVIEW_CONTEXT} {state} -- {said}'


def post_verdict(
    client: Client, pull: PullRequest, *, seat: str, approve: bool, findings: str, missed: str
) -> str:  # fmt: skip
    """Record *seat*'s verdict on *pull*'s head and post the head's aggregate status; the line said."""
    if seat and seat == author_seat(pull):
        msg = (f'#{pull.number}: seat {seat} authored this PR, so it may not first-review it; another seat '
               f'runs `{_FORGE} verdict {pull.number}`')  # fmt: skip
        raise FirstReviewRefused(msg)
    if not approve and not findings.strip():
        msg = f'#{pull.number}: a changes verdict says its findings: `{_FORGE} verdict {pull.number} --changes "..."`'
        raise FirstReviewRefused(msg)
    try:
        lens = missed_lens(missed)
    except ValueError as e:
        raise FirstReviewRefused(str(e)) from e
    said = 'approve' if approve else 'changes'
    text = '\n'.join((
        f'First review of #{pull.number} by seat {seat}: **{said}**', '',
        f'- seat: {seat}', f'- verdict: {said}', f'- head: {pull.head_sha}',
        f'- change: {own_change(client, pull.number)}', f'- missed lens: {lens}',
    )) + (f'{_FINDINGS}{findings.strip()}' if findings.strip() else '')  # fmt: skip
    comment_upsert(client, pull.number, kind=Marker.FIRST_REVIEW, key=f'{seat}:{pull.head_sha}', text=text)
    return _post_aggregate(client, pull)


def override(client: Client, pull: PullRequest, *, seat: str, reason: str, by: str | None) -> str:
    """Record the integrator *by*'s override of *seat*'s standing changes verdict, with *reason*; the line said.

    *by* is the identity holding the integrator role (:func:`dev_lab.dev.hpcaccount.session.holder`); ``None``
    -- no session or task credential proves the role -- is refused naming the grant door.
    """
    if not by:
        msg = (f'#{pull.number}: only the integrator overrides a first review, and this session holds no integrator '
               f'role; the user grants it with `{_GRANT}`, then rerun the override')  # fmt: skip
        raise FirstReviewRefused(msg)
    if not reason.strip():
        door = f'{_FORGE} override {pull.number} --seat {seat} --reason "..."'
        msg = f'#{pull.number}: an override names its reason: `{door}`'
        raise FirstReviewRefused(msg)
    standing = {one.seat: one for one in standing_changes(client, pull.number)}
    if seat not in standing:
        named = ', '.join(standing) or 'none'
        msg = f'#{pull.number}: seat {seat} has no standing changes verdict to override (standing: {named})'
        raise FirstReviewRefused(msg)
    verdict = standing[seat]
    text = f'First review of seat {seat} at `{verdict.head[:12]}` overridden by integrator {by}: {reason.strip()}'
    comment_upsert(client, pull.number, kind=Marker.FIRST_REVIEW_OVERRIDE, key=f'{seat}:{verdict.head}', text=text)
    return _post_aggregate(client, pull)


def first_review_walls(client: Client, pull: PullRequest) -> list[Wall]:
    """:data:`FIRST_REVIEW` for each standing changes verdict on *pull*; empty with none (or no verdict at all)."""
    return [
        Wall(
            FIRST_REVIEW,
            f'#{pull.number}: seat {one.seat} requested changes at {one.head[:12]} and has not approved since: '
            f'{one.findings.splitlines()[0] if one.findings else "(no findings said)"}',
            f'fix it and have seat {one.seat} run `{_FORGE} verdict {pull.number} --approve --missed-lens ...` on '
            f'the new head, or the integrator runs `{_FORGE} override {pull.number} --seat {one.seat} --reason "..."`',
        )
        for one in standing_changes(client, pull.number)
    ]


# ORIGINAL: seat first review, any seat's verdict on a PR head (D441/D442, 2026-12-02)
__provenance__ = ('original',)
