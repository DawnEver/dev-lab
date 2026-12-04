"""DRAFT-UNTIL-READY (D53, user ruling 2026-11-01): a PR opens as a draft, and only a ready PR is reviewed or merged.

A DRAFT RUNS NOTHING (user ruling 2026-11-05): no test part, no merge-ready, no review, on either forge, until an
agent marks it ready. Every job of a PR-triggered workflow is guarded by :data:`READY_ONLY` (rendered by
:mod:`dev_lab.dev.ciworkflows`), and the serve produces no part, syncs and gates no head of a draft
(:func:`dev_lab.dev.forgeschedule.candidates`, :func:`dev_lab.dev.forgeintegration.tick`).

A PR is reviewed once, at its first ready head (D52, user ruling 2026-11-06): an author mid-task pushes many heads,
and a review of an unfinished one is spent on work its author had not finished. So the DOOR opens a draft --
``forge pr create`` unless it is given ``--ready`` -- and the author marks it ready when its own work is done. One
mechanism per forge,
behind the client:

* GitHub: ``draft: true`` on create; GraphQL ``markPullRequestReadyForReview`` / ``convertPullRequestToDraft``.
* Gitea (1.27 has no draft field on create or edit): the title prefix it reads as work in progress,
  :data:`~dev_lab.dev._forge_records.DRAFT_PREFIX` -- the same ``WIP:``
  :func:`~dev_lab.dev._forge_records.pull_of` reads back as ``draft``.

Only a ready PR is reviewed (:mod:`dev_lab.dev.forgereview`, both the serve tick and the review job) or merged
(:func:`dev_lab.dev.forgemerge.judged` names :data:`WAITING`). Marking ready is a review trigger
(``ready_for_review`` in the workflows' types; the serve's next tick, Gitea's one trigger). A push after ready
keeps the PR ready, and its review stands: a fix push is not reviewed again.

A DRAFT NEVER STALLS SILENTLY -- a session that has not read this rule would not know to mark it ready:

* ``forge pr create`` prints the exact next step on stdout (:func:`opened_line`);
* a draft head carries ``tests/merge-ready`` ``pending`` naming the ready door (:func:`waiting`);
* a draft whose head is older than :data:`STALE_DRAFT` raises ONE ``integration`` alarm (:func:`alarms`, raised by
  the serve's integration step onto the host card, never an issue), naming the PR, its author and session and the
  ready door; marking ready stops deriving it.

``python -m dev_lab.dev.forge pr ready <N>`` / ``pr draft <N>`` (:func:`main`) move a PR between the two.

READY BY A TAP (PROPOSED; user ruling restated 2026-12-04): ``pr ready <N> --via telegram`` first asks the user to
approve a ``pr.ready`` consent for this PR's CURRENT head in Telegram (:func:`dev_lab.ops.consent.tapgrant.tap_grant`),
redeems it once, then marks ready through the same :func:`mark_ready` -- every condition below still holds -- and
posts the audit comment naming the approver and the credential (:func:`tap_ready`).

READY IS EARNED (user ruling 2026-11-07, narrowed by D452): :func:`mark_ready` refuses, naming which condition
failed, only on what :func:`dev_lab.dev.prcurrent.ready_refusals` and the declared gates find -- a head origin cannot
serve, a conflict. Being behind integration, however far, never refuses: the landing catches the head up.
The head's test statuses are NOT a condition: a draft is tested like any head (D395) yet never ready by them, and the
merge gate already requires them to pass.

READY IS A FORGE CALL (user ruling 2026-11-13): it judges the pushed head as origin holds it, never the checkout it
runs from, so it works from any checkout of the repo -- a main checkout with an unrelated ``M uv.lock`` included.
:func:`main` prints ONE stdout line naming the outcome (``#N is ready for review`` / ``#N stays a DRAFT: <why>``)
and exits 1 on any refusal or forge/git failure; nothing is swallowed.

READY AT THE RIGHT TIME (user ruling 2026-11-13): ``forge pr create --ready-when-current`` opens the draft with the
:data:`READY_WHEN` line in its body. The serve's integration step (:func:`ready_when_current`) marks such a draft
ready on the first tick its head judges current -- the same judgment as the door, so automation never readies
what the door would refuse. Deleting the line from the body withdraws the declaration.

THE UPPER LAYER IS READY WHEN THE LOWER LANDS (user ruling 2026-11-26): ``forge pr create --stacked-on N`` writes
the :data:`STACKED_ON` line, declaring PR ``N`` its predecessor. The serve's integration step (:func:`upper_ready`)
marks such a draft ready on the first tick every predecessor it declares stands MERGED -- retargeting it onto the
integration branch first when its base is still a lower layer's branch -- through :func:`mark_ready`, the same
judgment and gates as the door, with one audit comment on the PR naming the landed predecessor. A predecessor
closed unmerged holds it, said each tick, for its author to decide.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev import walls
from dev_lab.dev._forge_records import WIP_PREFIXES, draft_title, ready_title
from dev_lab.dev._ready_approval import approval_refusals
from dev_lab.dev.forgealarm import INTEGRATION, Alarm, pull_context
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgecontexts import MERGE_READY_CONTEXT
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehold import HOLD_DOOR
from dev_lab.dev.forgepr import pr_retarget
from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.forgestatus import status_list, status_post
from dev_lab.dev.forgework import GITHUB
from dev_lab.dev.labsession import sessions
from dev_lab.ops.consent.client import verify_held
from dev_lab.ops.consent.credential import ConsentRefused
from dev_lab.ops.consent.tapgrant import TELEGRAM, tap_grant

if TYPE_CHECKING:
    from dev_lab.dev.forgegates import Wall
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = [
    'READY_ACTION',
    'READY_DOOR',
    'READY_ONLY',
    'READY_WHEN',
    'STACKED_ON',
    'STALE_DRAFT',
    'WAITING',
    'Approve',
    'Judge',
    'NotReady',
    'Redeem',
    'alarms',
    'main',
    'mark_draft',
    'mark_ready',
    'opened_line',
    'predecessors',
    'pushed',
    'ready_when_current',
    'tap_ready',
    'upper_ready',
    'waiting',
]  # fmt: skip

#: The door that marks PR ``{n}`` ready.
READY_DOOR: Final = 'python -m dev_lab.dev.forge pr ready {n}'

#: The PR-body line declaring "mark me ready once my head is current" (``forge pr create --ready-when-current``).
READY_WHEN: Final = 'Ready-When: current'

#: The PR-body line declaring PR ``{n}`` the lower layer this one stacks on (``forge pr create --stacked-on N``).
STACKED_ON: Final = 'Stacked-On: #{n}'
_STACKED: Final = re.compile(r'^Stacked-On: #(\d+)\s*$')

#: What a draft head's ``tests/merge-ready`` says (``pending``), and what the merge decision names as missing.
WAITING: Final = 'draft: mark ready with `' + READY_DOOR + '` -- nothing reviews or merges a draft'


def _wip(field: str) -> str:
    return ' || '.join(f"startsWith({field}, '{prefix}')" for prefix in WIP_PREFIXES)  # startsWith is case-blind


#: The Actions guard of every job a PR event starts: the PR is no draft as :func:`~dev_lab.dev._forge_records.pull_of`
#: reads one (GitHub's ``draft``, Gitea's work-in-progress title). An event with no PR (a push, a schedule) passes.
#: No workflow subscribes ``edited``: Gitea readies by a title edit, but an edit of any kind joins the PR's
#: cancel-in-progress group and would cancel a live review for nothing, so a Gitea ready is the serve's next tick.
READY_ONLY: Final = f'!(github.event.pull_request.draft || {_wip("github.event.pull_request.title")})'

#: How long a draft's head may go without a push before the integrator is told it waits on its author.
STALE_DRAFT: Final = timedelta(hours=24)

_READY: Final = 'mutation($id: ID!) { markPullRequestReadyForReview(input: {pullRequestId: $id}) { clientMutationId } }'
_DRAFT: Final = 'mutation($id: ID!) { convertPullRequestToDraft(input: {pullRequestId: $id}) { clientMutationId } }'


def opened_line(pull: PullRequest) -> str:
    """The line ``forge pr create`` prints on stdout: what the PR is, and for a draft the exact next step."""
    if not pull.draft:
        return f'opened #{pull.number} ready for review'
    door = READY_DOOR.format(n=pull.number)
    return f'opened #{pull.number} as a DRAFT: nothing reviews or merges it until `{door}`'


def _graphql(client: Client, number: int, mutation: str) -> None:
    node = client.call('GET', f'{client.repo}/pulls/{number}')['node_id']
    answer = client.call('POST', '/graphql', {'query': mutation, 'variables': {'id': node}})
    if errors := (answer or {}).get('errors'):
        msg = f'#{number}: {errors[0].get("message", errors[0])}'
        raise ValueError(msg)


#: Why a PR may not be marked ready, one line per failed condition (:func:`dev_lab.dev.prcurrent.ready_refusals`).
Judge = Callable[['Path', 'Client', 'PullRequest'], Sequence[str]]

#: The declared gates' refusals as walls: :func:`dev_lab.dev.forgegates.ready_walls`, passed by every door that readies.
Gates = Callable[['Path', 'Client', 'PullRequest'], Sequence['Wall']]


def _no_gates(_root: Path, _client: Client, _pull: PullRequest) -> Sequence[Wall]:
    return ()


class NotReady(ValueError):
    """``pr ready`` refused: the conditions that failed; the gates' own refusals also as :class:`Wall` s."""

    def __init__(self, message: str, gates: Sequence[Wall] = ()) -> None:
        """*message* names every failed condition; *gates* are the walls among them, each shown and recorded."""
        super().__init__(message)
        self.gates = tuple(gates)


def mark_ready(client: Client, number: int, *, root: Path, judge: Judge, gates: Gates = _no_gates) -> PullRequest:
    """Mark PR *number* ready for review once *judge* finds nothing; RAISES :class:`NotReady` naming what failed.

    The PR as the forge holds it now. *judge* is read on the PR as the forge holds it before the move, and so is
    D299's before-merge guard (:func:`dev_lab.dev._ready_approval.approval_refusals`) and the declared ready gates
    *gates* (:func:`dev_lab.dev.forgegates.ready_walls`), on every path that readies.
    """
    before = client.pr_view(number)
    walled = gates(root, client, before)
    if found := [*judge(root, client, before), *approval_refusals(root, client, before), *map(str, walled)]:
        raise NotReady('; '.join(found), walled)
    if client.backend is GITHUB:
        _graphql(client, number, _READY)
    title = client.pr_view(number).title
    if ready_title(title) != title:  # Gitea's only draft mark; on GitHub a legacy prefix still reads as a draft
        client.call('PATCH', f'{client.repo}/pulls/{number}', {'title': ready_title(title)})
    after = client.pr_view(number)
    if after.draft:  # never report a move the forge did not make (a sibling PR: ready said, draft read back)
        msg = f'#{number} still reads as a draft after the ready move (title {after.title!r}); nothing was readied'
        raise NotReady(msg)
    return after


#: The consent action a tap-approved ready-mark redeems (:mod:`dev_lab.ops.consent.actions`).
READY_ACTION: Final = 'pr.ready'

#: Approves one consent request; ``(credential file, approver)`` (:func:`dev_lab.ops.consent.tapgrant.tap_grant`).
type Approve = Callable[[dict[str, object]], tuple[Path, str]]
#: Redeems the held credential *id* once for ``(action, subject)`` (:func:`dev_lab.ops.consent.client.verify_held`).
type Redeem = Callable[..., object]


def tap_ready(
    client: Client, number: int, *, root: Path, judge: Judge, approve: Approve, redeem: Redeem,
    gates: Gates = _no_gates,
) -> PullRequest:  # fmt: skip
    """Mark PR *number* ready on the user's Telegram approval of its CURRENT head; the audit comment posted.

    The approval's subject names the head, so a push after the press refuses the ready-mark (its credential named
    another head) before anything moves.

    Raises:
        NotReady: the head moved since the approval, or :func:`mark_ready` refused.
        ConsentRefused: the approval was denied, expired, or could not be redeemed.

    """
    head = client.pr_view(number).head_sha
    subject = f'{client.repo}#{number}@{head}'
    held, approver = approve({'action': READY_ACTION, 'subject': subject, 'params': {}})
    if (now := client.pr_view(number).head_sha) != head:
        msg = f'the head moved to {now[:12]} after the approval of {head[:12]}: ask again for the new head'
        raise NotReady(msg)
    redeem(held.stem, action=READY_ACTION, subject=subject)
    pull = mark_ready(client, number, root=root, judge=judge, gates=gates)
    client.issue_comment(number, f'Ready-mark approved in Telegram by {approver} at head {head[:12]} '
                                 f'(consent credential {held.stem}).')  # fmt: skip
    return pull


def mark_draft(client: Client, number: int) -> PullRequest:
    """Move PR *number* back to draft: nothing reviews or merges it until it is marked ready again."""
    if client.backend is GITHUB:
        _graphql(client, number, _DRAFT)
    else:
        title = client.pr_view(number).title
        client.call('PATCH', f'{client.repo}/pulls/{number}', {'title': draft_title(title)})
    return client.pr_view(number)


def ready_when_current(root: Path, client: Client, base: str, *, judge: Judge, gates: Gates = _no_gates) -> list[str]:
    """Mark ready every open draft into *base* whose body declares :data:`READY_WHEN` and whose head *judge* passes.

    One line per PR acted on or still held, for the serve to say; a draft without the line is never touched.
    """
    lines = []
    for pull in pr_list(client):
        if pull.base != base or not pull.draft or READY_WHEN not in pull.body.splitlines():
            continue
        try:
            mark_ready(client, pull.number, root=root, judge=judge, gates=gates)
        except NotReady as held:
            lines.append(f'#{pull.number} stays a DRAFT until current: {held}')
            continue
        lines.append(f'#{pull.number} is ready for review: its head {pull.head_sha[:12]} is current ({READY_WHEN})')
    return lines


def predecessors(pull: PullRequest) -> tuple[int, ...]:
    """The PR numbers *pull*'s body declares as its lower layers (:data:`STACKED_ON`), in order, once each."""
    found = (_STACKED.match(line.strip()) for line in pull.body.splitlines())
    return tuple(dict.fromkeys(int(one.group(1)) for one in found if one))


def upper_ready(root: Path, client: Client, base: str, *, judge: Judge, gates: Gates = _no_gates) -> list[str]:
    """Mark ready every open draft whose declared predecessors all MERGED, retargeted onto *base* first if stacked.

    One line per PR acted on or held; each PR readied gets one audit comment. A draft declaring no predecessor, or
    one still open, is never touched.
    """
    lines: list[str] = []
    for pull in pr_list(client):
        lower = predecessors(pull)
        if not pull.draft or not lower:
            continue
        held = [client.pr_view(number) for number in lower]
        if any(one.state == 'open' for one in held):
            continue
        if dropped := [one.number for one in held if not one.merged]:
            lines.append(f'#{pull.number} stays a DRAFT: its predecessor #{dropped[0]} closed unmerged')
            continue
        landed = ', '.join(f'#{one.number}' for one in held)
        if pull.base != base:
            why = f'its predecessor {landed} landed in `{base}`; the upper layer follows it'
            pr_retarget(client, pull.number, base, allowed=(base,), reason=why)
        try:
            mark_ready(client, pull.number, root=root, judge=judge, gates=gates)
        except NotReady as refused:
            lines.append(f'#{pull.number} stays a DRAFT after {landed} landed: {refused}')
            continue
        said = f'its predecessor {landed} landed (Stacked-On): marked ready for review'
        client.issue_comment(pull.number, said)
        lines.append(f'#{pull.number} is ready for review: {said}')
    return lines


def waiting(client: Client, pull: PullRequest) -> str | None:
    """Post :data:`WAITING` (``pending``) as *pull*'s draft head's ``tests/merge-ready``, once; the line or ``None``."""
    said = WAITING.format(n=pull.number)
    latest = next((one for one in status_list(client, pull.head_sha) if one.context == MERGE_READY_CONTEXT), None)
    if latest is not None and latest.state == 'pending' and latest.description and said.startswith(latest.description):
        return None
    status_post(client, pull.head_sha, context=MERGE_READY_CONTEXT, state='pending', description=said)
    return f'#{pull.number} {pull.head_sha[:12]}: {said}'


def pushed(client: Client, sha: str) -> datetime:
    """When *sha* was committed, as the forge records it (its committer date: the closest the forge has to a push)."""
    path = f'{client.repo}/commits/{sha}' if client.backend is GITHUB else f'{client.repo}/git/commits/{sha}'
    return datetime.fromisoformat(client.call('GET', path)['commit']['committer']['date'])


def alarms(root: Path, client: Client, base: str, repo: str, *, now: datetime) -> list[Alarm]:
    """One ``integration`` alarm per open draft into *base* whose head is older than :data:`STALE_DRAFT`.

    Keyed by the head sha; it is derived no more once the PR is ready, pushed again or gone.
    Every draft head also gets :func:`waiting`.
    """
    out = []
    for pull in pr_list(client):
        if pull.base != base or not pull.draft or not pull.head_sha:
            continue
        waiting(client, pull)
        if now - pushed(client, pull.head_sha) < STALE_DRAFT:
            continue
        who = ', '.join(sorted(sessions(root, f'origin/{base}', pull.head_sha))) or 'no Lab-Session trailer'
        door = READY_DOOR.format(n=pull.number)
        out.append(Alarm(
            INTEGRATION, repo, f'draft #{pull.number} idle {pull.head_sha[:12]}',
            f'#{pull.number} ({pull.title}) by {pull.author} [{who}] is a draft with no push for {STALE_DRAFT}: '
            f'nothing reviews or merges it. If its work is done, its author runs `{door}`; else it waits on them.',
            context=pull_context(pull),
        ))  # fmt: skip
    return out


def main(
    argv: Sequence[str],
    *,
    judge: Judge,
    gates: Gates = _no_gates,
    cwd: Path | None = None,
    client: Client | None = None,
    approve: Approve = tap_grant,
) -> int:
    """``forge pr ready <N>`` / ``forge pr draft <N>``: exit 0 moved, 1 refused (by *judge* or the forge)."""
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge pr', description=__doc__.splitlines()[0])
    parser.add_argument('verb', choices=('ready', 'draft'))
    parser.add_argument('number', type=int)
    parser.add_argument('--via', choices=(TELEGRAM,), default=None,
                        help='ready: the user approves this head by a Telegram tap first (PROPOSED)')  # fmt: skip
    args = parser.parse_args(list(argv))
    root = Path.cwd() if cwd is None else cwd
    try:
        client = client or client_for(root)
        if args.verb == 'ready' and args.via == TELEGRAM:
            pull = tap_ready(client, args.number, root=root, judge=judge, gates=gates, approve=approve,
                             redeem=verify_held)  # fmt: skip
        elif args.verb == 'ready':
            pull = mark_ready(client, args.number, root=root, judge=judge, gates=gates)
        else:
            pull = mark_draft(client, args.number)
    except (ForgeCallFailed, ConsentRefused, ValueError, OSError, subprocess.SubprocessError) as refused:
        said = ' '.join(str(refused).split())  # one line: a multi-line reason never hides the verdict
        stays = 'stays a DRAFT' if args.verb == 'ready' else 'is unchanged'
        door = (
            ''
            if args.verb == 'ready'
            else f'; hold it from the merge tick instead: `{HOLD_DOOR.format(n=args.number)}`'
        )
        emit(f'#{args.number} {stays}: pr {args.verb} refused: {said}{door}')
        for gate in refused.gates if isinstance(refused, NotReady) else ():
            emit(gate.text(), err=True)
            walls.refused_text(root, gate.text(), reason=f'forge pr {args.verb}', rule=gate.rule)
        return 1
    emit(f'#{pull.number} is {"a DRAFT" if pull.draft else "ready for review"}: {pull.title}')
    return 0


# a PR opens as a draft until its author marks it ready (D53), new here
__provenance__ = ('original',)
