"""``forge integration``: the integration tick -- integration's standing for EVERY open child branch.

A child branch is an ``origin`` branch the schedule's one rule classes (``classes_by_ref``) or the head
of an open pull request on ``origin`` (fetched as ``pull/N/head``). PRs are opened on the forge only; on GitHub
the same merge decision is a workflow job's (:func:`dev_lab.dev.forgemergeready.ready`). The tick never writes a child;
it REPORTS on it -- and, where ``[tool.dev_lab.integrator] pr_merges_since`` is declared, asks the forge to
MERGE a PR that is green, clean and audit-passing (:mod:`dev_lab.dev.forgemerge`), saying in its comment
what is missing otherwise. Per child branch, against ``origin/<integration>`` and with no
checkout (:mod:`dev_lab.dev.trialmerge`):

* merged into integration at <sha>, or deferred and why (conflicts, or clean and waiting on review and
  security -- the parts gate only the trunk);
* behind N, clean or the conflicting files;
* its watched upstream set (``DOWNSTREAM-SYNCS-INTEGRATION``: integration unless opted in);
* the head's ``tests/<part>`` states, with the open ``area:*`` issues that cite the head;
* promoted to the trunk at <sha>, once the trunk holds it.

A LANE GETS ITS PR (:func:`open_lanes`). A pushed branch in a declared ephemeral namespace (``pr/*``) holding
content integration lacks, with no open PR, gets ONE opened -- titled by its newest subject, on auto-merge where
GitHub merges -- unless its owner closed one unmerged: that is "do not land", said and never reopened.

WHERE IT IS SAID. On a PR, as ONE comment found by a hidden marker and updated in place
(:func:`dev_lab.dev.forgepulls.comment_upsert`) -- a second tick changes nothing. Without a PR, as
a commit status in context :data:`CONTEXT` on the head, posted only when it differs. A PR opened
against the trunk is first RETARGETED to integration, with a comment saying why.

The tick FETCHES (origin, and each PR head) through the retry wrapper; everything after is a read
of the object store and the forge. Last, every undeclared origin branch idle past its grace is listed
(:func:`dev_lab.dev.branchprune.listing`): ``deletable`` when the repo has not opted into pruning. Deleting
is the serve tick's, never this verb's, and so is issue hygiene (:func:`dev_lab.dev.forgetidy.tidy`).

``forge serve`` runs this tick every tick, and a child that CONFLICTS with integration or is more than the
lane policy's ``behind_max`` behind it is an ``integration`` alarm (:func:`alarms`), kept as one forge issue
beside the integrator's prompts.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from lab_commons.compute.model import Schedule
from lab_commons.log import emit
from lab_commons.outcomes import Conclusion

from dev_lab.dev import forgeautosync, forgecandidate, forgeheadgate, forgenotice
from dev_lab.dev.branchprune import listing
from dev_lab.dev.branchset import BranchSetNotDeclared, declared_branchset
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.forgealarm import INTEGRATION, Alarm
from dev_lab.dev.forgebreakglass import carry_catch_up
from dev_lab.dev.forgeclaim import forge_now
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgelanes import TRACKING, fetch_pull, open_lanes, read_git, tracked
from dev_lab.dev.forgemerge import EXTERNAL, judged, merge_message
from dev_lab.dev.forgemergecall import merge
from dev_lab.dev.forgepulls import (
    ListingIncomplete,
    Marker,
    comment_list,
    comment_upsert,
    marker,
    pr_list,
    pr_retarget,
)
from dev_lab.dev.forgescarce import unreached
from dev_lab.dev.forgeschedule import load_schedule
from dev_lab.dev.forgestatus import CommitStatus, status_list, status_post
from dev_lab.dev.forgesync import upstreams
from dev_lab.dev.forgework import GITEA, Client, PullRequest
from dev_lab.dev.labsession import sessions
from dev_lab.dev.lanepolicy import Policy, load_policy
from dev_lab.dev.lockcheck import LOCK
from dev_lab.dev.platformparts import CONTEXT_PREFIX, standing
from dev_lab.dev.reviewturn import review_turn
from dev_lab.dev.roles import CI, MERGE, roles_at
from dev_lab.dev.trialmerge import contains, merged_at, rev, trial
from dev_lab.dev.unproduced import unproduced_waived

__all__ = [
    'CONTEXT',
    'Child',
    'Feedback',
    'Ticked',
    'alarms',
    'feedback',
    'main',
    'retarget_note',
    'settle',
    'tick',
]

#: The commit-status context a child branch without a PR carries its integration line in.
CONTEXT: Final = 'integration'

#: The summary of a PR the forge merged this tick.
_MERGED: Final = 'merged by the forge'


@dataclass(frozen=True)
class Child:
    """One child branch: its name, its head commit, where its feedback goes (a PR number, or none)."""

    branch: str
    head: str
    client: Client
    pr: int | None = None


@dataclass(frozen=True)
class Feedback:
    """What the tick says about one child: the full text, and the one-line status form of it."""

    text: str
    state: str
    summary: str
    behind: int = 0
    conflicts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Ticked:
    """One tick: a line per child (and per retarget), and each child with what was said about it."""

    lines: tuple[str, ...]
    said: tuple[tuple[Child, Feedback], ...]


def alarms(said: Sequence[tuple[Child, Feedback]], policy: Policy, repo: str, *, now: datetime) -> list[Alarm]:
    """An ``integration`` alarm per child that conflicts or is past ``behind_max``, and per notice the integrator takes.

    The integrator TAKES a notice no live session answered ``notice_escalate`` after it opened
    (:func:`forgenotice.escalated`): one issue row per notice id, closed when its head goes green.
    """
    found = []
    escalate = forgenotice.duration('notice_escalate', policy.notice_escalate)
    for child, one in said:
        block = forgenotice.read(one.text)
        for notice in block.notices:
            if not notice.acked and forgenotice.escalated(notice, block, now, escalate):
                subject = f'the integrator takes #{notice.pr} {notice.branch}: {notice.kind}, no live owner'
                found.append(Alarm(INTEGRATION, repo, subject, notice.line(), about=f'notice {notice.id}'))
        why = [f'conflicts in {", ".join(one.conflicts)}'] if one.conflicts else []
        why += [f'{one.behind} behind (bound {policy.behind_max})'] if one.behind > policy.behind_max else []
        if why:
            subject = f'{child.branch} needs a sync with {policy.integration}'
            body = f'{child.branch} at {child.head[:12]}: {"; ".join(why)} (python -m dev_lab.dev.forge sync)'
            found.append(Alarm(INTEGRATION, repo, subject, body, about=f'sync {child.branch}@{child.head[:12]}'))
    return found


def _line(statuses: Sequence[CommitStatus]) -> list[str]:
    return [
        f'  - `{s.context}` {s.state}: {s.description}' + (f' ([record]({s.url}))' if s.url else '')
        for s in statuses
        if s.context.startswith(CONTEXT_PREFIX)
    ] or ['  - no `tests/<part>` part posted yet']


def _areas(client: Client, head: str) -> list[str]:
    issues = client.issue_list(state='open', limit=50)
    return [f'#{i.number} [{i.title}]({i.url})' for i in issues if i.title.startswith('area:') and head[:12] in i.body]


def feedback(root: Path, child: Child, policy: Policy) -> Feedback:
    """The integration text for *child*, from the object store and the forge; writes nothing."""
    base, trunk = f'{TRACKING}{policy.integration}', f'{TRACKING}{policy.trunk}'
    statuses = status_list(child.client, child.head)
    scarce = unreached(root, child.client, policy.integration, child.head, statuses) if child.pr else frozenset()
    waived = scarce | unproduced_waived(root, child.head, statuses)
    standing_now = standing(statuses, head=child.head, waived=waived)
    merge = merged_at(root, base, child.head)
    tried = trial(root, base, child.head)
    if merge is not None:
        state, verdict = 'success', f'merged into `{policy.integration}` at {merge}'
    elif not tried.clean:
        state, verdict = 'failure', f'deferred: conflicts with `{policy.integration}`'
    else:
        state, verdict = 'pending', 'clean; its `tests/<part>` parts gate the promotion to the trunk, not this merge'
    position = 'clean' if tried.clean else 'conflicts in ' + ', '.join(f'`{f}`' for f in tried.conflicts)
    promoted = (
        f'promoted to `{policy.trunk}` (it holds {merge})'
        if merge is not None and rev(root, trunk) is not None and contains(root, trunk, merge)
        else f'not yet on `{policy.trunk}`'
    )
    watched = ', '.join(f'`{r}`' for r in upstreams(root, child.branch, policy))
    areas = _areas(child.client, child.head)
    text = '\n'.join(
        [
            f'**Integration** of `{child.branch}` at `{child.head[:12]}`',
            f'- {verdict}',
            f'- behind `{policy.integration}` by {tried.behind}; {position}',
            f'- syncs from: {watched}',
            f'- parts (standing {standing_now.reading}):',
            *_line(statuses),
            *(
                [f'- waived, unreached by this diff (run on `{policy.integration}` after the merge): {sorted(waived)}']
                if waived
                else []
            ),
            f'- area issues: {", ".join(areas) if areas else "none cite this head"}',
            f'- {promoted}',
        ]
    )
    summary = f'{verdict.replace("`", "")}; behind {tried.behind}' + (
        '' if tried.clean else f'; {len(tried.conflicts)} conflict(s)'
    )
    return Feedback(text, state, summary, tried.behind, tuple(tried.conflicts))


def retarget_note(policy: Policy) -> str:
    """The comment a trunk-targeted PR receives when it is pointed at integration."""
    return (
        f'Retargeted from `{policy.trunk}` to `{policy.integration}`: every pull request lands on '
        f'`{policy.integration}`, the coordination branch only the integrator merges into. '
        f'`{policy.trunk}` moves only by fast-forward to an `{policy.integration}` commit whose every '
        f'`tests/<part>` part is a full PASS.'
    )


def _lanes(root: Path, policy: Policy, schedule: Schedule) -> list[tuple[str, str]]:
    found = []
    for branch, sha in tracked(root):
        if schedule.class_of(branch) is not None and branch not in {policy.trunk, policy.integration}:
            found.append((branch, sha))
    return found


def _publish(child: Child, said: Feedback) -> str:
    if child.pr is not None:
        action, _ = comment_upsert(child.client, child.pr, kind=Marker.INTEGRATION, text=said.text)
        return f'comment {action}'
    current = next((s for s in status_list(child.client, child.head) if s.context == CONTEXT), None)
    if current is not None and (current.state, current.description) == (said.state, said.summary[:140]):
        return 'status unchanged'
    status_post(child.client, child.head, context=CONTEXT, state=said.state, description=said.summary)
    return 'status posted'


def settle(root: Path, child: Child, policy: Policy, said: Feedback) -> Feedback:
    """Merge PR *child* through the forge when nothing is missing; *said* with the outcome added as a line.

    Only where ``pr_merges_since`` is declared and the forge is gitea; an already-merged child is left alone. A repo
    whose ``merge`` the family binds to ``ci`` (:mod:`dev_lab.dev.roles`) is merged by its forge's job on the same
    decision (:func:`dev_lab.dev.forgemergeready.ready`): here it is only said.
    """
    if child.pr is None or not policy.pr_merges_since or child.client.backend is not GITEA or said.state == 'success':
        return said
    found = judged(root, child.client, policy, branch=child.branch, number=child.pr, head=child.head)
    turn = review_turn(child.client, child.pr, child.head, found)  # the advisory review is asked for here too
    if found.ready and roles_at(root).kind(MERGE) == CI:
        line, summary = 'ready: its CI merge job merges it', f'{said.summary}; ready for its CI merge job'
        if found.unreviewed:
            line = f'{line}, WARNED -- {found.unreviewed}'
    elif found.ready:
        ephemeral = declared_branchset(root).is_ephemeral(child.branch)
        deleted = merge(child.client, child.pr, head=child.head, message=found.message, delete_branch=ephemeral)
        line, summary = f'merged by the forge into `{policy.integration}` (a merge commit)', _MERGED
        line += f'; {deleted}' if deleted else ''
        if found.unreviewed:
            line = f'{line} WITHOUT a passing review -- {found.unreviewed}'
    elif EXTERNAL in found.missing:  # never merged by the forge: the rest is a maintainer's to read
        line, summary = EXTERNAL, f'{said.summary}; {EXTERNAL}'
    else:
        line = 'the forge merges it once it has: ' + '; '.join(found.missing) + turn
        summary = f'{said.summary}; auto-merge waits'
    return dataclasses.replace(said, text=f'{said.text}\n- {line}', summary=summary)


def tick(
    root: Path,
    origin: Client,
    policy: Policy,
    *,
    fetch_pull: Callable[[Path, str, int], str] = fetch_pull,
    host: str = '',
    clock: Callable[[Client], datetime] = forge_now,
    sync: Callable[..., str] = forgeautosync.sync,
    gate: Callable[..., list[str]] = forgeheadgate.judge,
    monotonic: Callable[[], float] = time.monotonic,
    head_gates: bool = True,
    relocked: Callable[..., str] = forgeautosync.relocked_tree,
) -> Ticked:
    """One pass over every child branch on *origin*: its open PRs into integration, then the classed lanes.

    Given the serving *host* and ``pr_merges_since`` declared (auto-sync rides auto-merge), a PR the forge did not
    merge is auto-synced (:mod:`dev_lab.dev.forgeautosync`), and every open PR head carries its lock and branch-set
    statuses (:mod:`dev_lab.dev.forgeheadgate`) -- unless *head_gates* is off: a Gitea light runner posts them
    (:func:`dev_lab.dev.ciworkflows.light_gates`) -- and gets its merge candidate (:func:`_candidate`; *relocked*
    builds the tree of one whose lock alone conflicts). ``forge integration`` passes no host and only reports.
    """
    lines: list[str] = []
    said: list[tuple[Child, Feedback]] = []
    children: list[Child] = []
    listed_open = pr_list(origin)
    drafts = {pr.number for pr in listed_open if pr.draft}  # a draft is never synced or gated (D53)
    for listed in listed_open:
        pr = _retarget(origin, listed, policy) if listed.base == policy.trunk else listed
        if pr is not listed:
            lines.append(f'#{pr.number} retargeted {policy.trunk} -> {policy.integration}')
        if pr.base != policy.integration:
            continue
        children.append(Child(pr.head, fetch_pull(root, 'origin', pr.number), origin, pr.number))
    opening, opened = open_lanes(root, origin, policy, {pr.head for pr in listed_open})
    lines += opening
    children += [Child(branch, sha, origin, number) for branch, sha, number in opened]
    with_pr = {child.branch for child in children}
    children += [Child(b, sha, origin) for b, sha in _lanes(root, policy, load_schedule(root)) if b not in with_pr]
    pulls = [forgeautosync.Open(c.pr, c.branch, c.head) for c in children if c.pr is not None]
    now = clock(origin) if host and pulls else None
    for child in children:
        lines += _candidate(root, origin, policy, child, host=host, relocked=relocked)
        one = settle(root, child, policy, feedback(root, child, policy))
        if (
            now is not None and policy.pr_merges_since and child.pr is not None and child.pr not in drafts
            and one.summary != _MERGED and one.state != 'success'
        ):  # fmt: skip
            others = [pull for pull in pulls if pull.number != child.pr]
            line = forgeautosync.step(
                root, origin, policy, branch=child.branch, number=child.pr, head=child.head, others=others,
                host=host, now=now, run=sync,
            )  # fmt: skip
            if line is not None:
                one = dataclasses.replace(one, text=f'{one.text}\n- {line}', summary=f'{one.summary}; {line}')
        if child.pr is not None:
            one = dataclasses.replace(one, text=_noticed(root, child, policy, one, number=child.pr, now=now))
        said.append((child, one))
        where = f'#{child.pr}' if child.pr is not None else child.head[:12]
        lines.append(f'{child.branch} {where}: {one.summary} -- {_publish(child, one)}')
    lines += _pruned(root, policy, [pull.number for pull in listed_open], host=host)
    if host and head_gates:
        lines += forgeheadgate.judge_heads(
            root,
            origin,
            [c for c in children if c.pr is not None and c.pr not in drafts],
            gate,
            monotonic,
            integration=policy.integration,
        )
    return Ticked(tuple(lines), tuple(said))


def _pruned(root: Path, policy: Policy, numbers: list[int], *, host: str) -> list[str]:
    """Delete the merge candidates of PRs no longer open (:func:`forgecandidate.prune`): the line said, if any."""
    if not host or not policy.pr_merges_since or not (pruned := forgecandidate.prune(root, numbers)):
        return []
    return ['merge candidates of closed PRs deleted: ' + ', '.join(f'#{number}' for number in pruned)]


def _candidate(
    root: Path, client: Client, policy: Policy, child: Child, *, host: str, relocked: Callable[..., str]
) -> list[str]:
    """Build and publish *child*'s merge candidate ``merge(tip, head)`` (D125 (b)): the line said, if any.

    Only a serving *host* where the forge merges builds one, and only for a PR. A head that conflicts with the tip has
    none -- the decision names its conflict -- unless the lock ALONE conflicts: then the candidate holds the lock
    relocked through auto-sync's door (*relocked*, :func:`forgeautosync.relocked_tree`, D125 (e)), so its parts run
    while auto-sync relocks the head the same way.
    """
    if not host or not policy.pr_merges_since or child.pr is None:
        return []
    said = _built(root, client, policy, child, child.pr, relocked=relocked)
    return [f'{child.branch} #{child.pr}: {said}'] if said else []


def _built(
    root: Path, client: Client, policy: Policy, child: Child, number: int, *, relocked: Callable[..., str]
) -> str:
    head = child.head
    tip = rev(root, f'refs/remotes/origin/{policy.integration}')
    if tip is None:
        return ''
    tried, tree = trial(root, tip, head), ''
    if tried.clean:
        tree = tried.tree
    elif tried.conflicts == (LOCK,):
        try:
            tree = relocked(root, tip, head)
        except forgeautosync.SyncRefused as refused:
            return f'its merge candidate could not relock {LOCK}: {refused}'
    if not tree:
        return ''
    sha = forgecandidate.build(root, tip, head, tree, merge_message(child.branch, number, policy))
    return forgecandidate.publish(root, client, number, head=head, sha=sha, carry=carry_catch_up)


def _noticed(root: Path, child: Child, policy: Policy, said: Feedback, *, number: int, now: datetime | None) -> str:
    """*said*'s text with the PR's notices (:mod:`dev_lab.dev.forgenotice`); carried unchanged without a host."""
    line = marker(Marker.INTEGRATION)
    prior = next((c.body for c in comment_list(child.client, number) if line in c.body), '')
    block = forgenotice.read(prior)
    if now is not None:
        statuses = status_list(child.client, child.head)
        result = standing(statuses, head=child.head).result
        committed = int(read_git(root, 'show', '-s', '--format=%ct', child.head).strip() or now.timestamp())
        found = forgenotice.kinds(
            statuses, conflicts=said.conflicts, settled=result in {Conclusion.PASS, Conclusion.FAIL},
            age=now - datetime.fromtimestamp(committed, UTC),
            stall=forgenotice.duration('notice_stall', policy.notice_stall),
        )  # fmt: skip
        block = forgenotice.update(
            block, pr=number, branch=child.branch, head=child.head, found=found,
            sessions=sorted(sessions(root, f'{TRACKING}{policy.integration}', child.head)),
            green=said.summary == _MERGED or said.state == 'success' or result is Conclusion.PASS, now=now,
        )  # fmt: skip
    rendered = forgenotice.render(block)
    return f'{said.text}\n{rendered}' if rendered else said.text


def _retarget(client: Client, pr: PullRequest, policy: Policy) -> PullRequest:
    moved = pr_retarget(client, pr.number, policy.integration)
    client.issue_comment(pr.number, retarget_note(policy))
    return moved


def main(
    argv: Sequence[str] | None = None, *, cwd: Path | None = None, fetch: Callable[[Path], None] = fetch_origin
) -> int:
    """``forge integration``: one tick; exit 1 when the forge or a fetch fails."""
    argparse.ArgumentParser(prog='dev_lab.dev.forge integration', description=__doc__.splitlines()[0]).parse_args(
        list(sys.argv[1:] if argv is None else argv)
    )
    root = Path.cwd() if cwd is None else cwd
    try:
        fetch(root)
        origin, policy = client_for(root), load_policy(root)
        branches = (f'branch: {row.line()}' for row in listing(root, origin, now=datetime.now(UTC)))
        lines = [*tick(root, origin, policy).lines, *branches]
    except (BranchSetNotDeclared, ForgeCallFailed, ListingIncomplete) as failed:
        emit(f'[integration] {failed}', err=True)
        return 1
    except (OSError, ValueError) as exc:
        emit(f'[integration] {exc}', err=True)
        return 1
    for line in lines or ['no open child branch']:
        emit(f'[integration] {line}')
    return 0
