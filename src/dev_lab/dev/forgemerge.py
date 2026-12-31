"""INTEGRATION-TAKES-ONLY-FORGE-MERGES: the forge merges a reviewed, safe, clean PR into integration, server side.

User ruling 2026-10-19: every change is a short-lived branch returning by a PR to the integration branch,
which takes ONLY server-side merges. THE TEST PARTS GATE THAT MERGE (user ruling 2026-11-04, superseding
2026-10-29's "parts never gate", after dev-lab#78 merged with ``tests/base`` FAILED and reddened integration): every
part the head needs is DECIDED (:func:`dev_lab.dev.platformparts.standing`): PASS, or a FAIL that RAN, which lands
(user rulings D166, D167: integrate/main needs its tests run, not all green; main needs all green); absent or pending
waits, and promotion still asks every part PASS at scope full (:func:`dev_lab.dev.integrate.promote`) -- every
GATING part (``base``,
``cargo``, a pull request's hosted parts, and the parts of each OS ``[tool.dev_lab.integrator] merge_systems`` names,
Windows by default: user ruling 2026-11-27, :func:`~dev_lab.dev.forgemergewaits.gates`): a hand part
(:func:`~dev_lab.dev.forgemergewaits.hand_parts`, user ruling 2026-11-10) is named and tested later, never waited on.
Opted into by declaring ``[tool.dev_lab.integrator] pr_merges_since = "<sha>"``; from then on the integration
tick (:func:`dev_lab.dev.forgeintegration.tick`) asks :func:`decide` of each open PR into integration and, when
nothing is missing, asks the forge to merge it (:func:`dev_lab.dev.forgemergecall.merge`). A client push adding a
commit to the branch is refused at pre-push (:mod:`dev_lab.dev.sessionbranch`, P5).

THIS MODULE DECIDES; it writes nothing. The status readings are :mod:`dev_lab.dev.forgemergewaits`, the forge's
merge calls :mod:`dev_lab.dev.forgemergecall`, and posting the decision (``forge merge ready``)
:mod:`dev_lab.dev.forgemergeready`.

ONE DECISION ON BOTH FORGES (user ruling 2026-10-29); only who MERGES differs. :func:`judged` reads a PR's head and
decides; a workflow job runs ``forge merge ready [--pr <N>]`` (:func:`dev_lab.dev.forgemergeready.ready`; no
number: every open PR into integration), which posts the decision as ONE status,
:data:`~dev_lab.dev.forgecontexts.MERGE_READY_CONTEXT`, and on ``success`` asks the forge to merge that head itself
(:func:`~dev_lab.dev.forgemergecall.merge`, as the job's own token). WHO merges is the family's binding of
``merge`` (:mod:`dev_lab.dev.roles`, D73): bound to ``ci``, that job merges (GitHub's ``ci.yml`` and merge tick,
Gitea's ``merge.yml`` on the light runner) and the serve tick only says the decision; bound to an ``hpc`` executor,
its serve tick merges on the same :func:`judged`.
GitHub still enforces the branch's required checks on that merge; one still pending refuses it,
and a native auto-merge ``forge pr create --auto-merge`` armed merges once they are green (none
armed unasked, B58). GitHub refuses to enable auto-merge on a PR
that is already mergeable (dev-lab#15), which is why the job that posts ready merges rather than waiting on it.
The PR base is :attr:`~dev_lab.dev.lanepolicy.Policy.integration`.

A PR IS MERGED WHEN, and only when, read from the object store and the forge (a repo declaring
``[tool.dev_lab.integrator] merge_checks`` -- one no serve host serves, user ruling 2026-11-12 -- reads its declared
checks standing ``success`` (:func:`~dev_lab.dev.forgemergewaits.checks_wait`) IN PLACE of the first, fourth and
fifth conditions, which a serve host posts):

* its head's GATING test parts all stand PASS (:func:`~dev_lab.dev.forgemergewaits.parts_wait`): ``tests/base``,
  ``tests/cargo``, its hosted parts, and ``tests/windows`` and ``tests/base@windows`` under the family's default
  ``merge_systems``; a hand part is
  named, never waited on (:func:`~dev_lab.dev.forgemergewaits.hand_parts`, user ruling 2026-11-10);
* its review is ADVISORY and never a condition (user rulings 2026-11-11/12, both forges): the review still runs at
  the PR's first merge-ready head (:mod:`dev_lab.dev.reviewturn`) and posts its comment and ``tests/review``; a head
  whose review is not a forge-posted ``success`` (:func:`dev_lab.dev.forgereview_gate.review_gate`) merges WARNED --
  the decision names why, and the merged PR gets a comment saying so. A review that did not run and left its
  recorded cause (:func:`dev_lab.dev.reviewcap.unreviewed_waiver`) carries ``Unreviewed: ...`` into the commit message;
* it is an INTERNAL PR (:func:`external`, user ruling 2026-11-05): a fork's, or a non-writer's, is never merged by
  the forge -- ``tests/merge-ready`` stays ``pending`` :data:`EXTERNAL`;
* its head's ``tests/security`` stands ``success`` (:mod:`dev_lab.dev.forgesecurity`): ``failure`` names the
  findings, ``error`` is a scan that gave no answer, and both wait;
* its head's push-row GATES stand ``success`` (:func:`dev_lab.dev.forgeheadgate.gates_wait`: ``session-branch``,
  user ruling 2026-11-07) -- the same judge the pre-push row calls, posted by the forge, so a consumer's stale hook
  never disarms it; absent, ``error`` or ``failure`` waits. ``pr-current``, ``lock/lag`` and ``hooks-wired`` are
  ALARMS, never waited on (W5, dev-lab#644): a stale head is judged by the trial merge below, at merge time;
* its head merges into ``origin/<integration>`` with no conflict (it contains integration, or the
  three-way merge is clean -- :func:`dev_lab.dev.trialmerge.trial`); a conflict in ``uv.lock`` ALONE on an ephemeral
  head is never a refusal (D125 (d)) -- the PR waits (:data:`LOCK_ALONE`) while auto-sync relocks its head
  (:func:`dev_lab.dev.forgeautosync.relocked_tree` builds that same tree);
* the merge commit the forge will write passes the merge audit
  (:func:`dev_lab.dev.mergeaudit.judge`, the same judgment the commit-msg hook makes) -- its message
  names the branch (``Merged-Branch:``), so INTEGRATION-IS-MERGES-ONLY holds of it too;
* every commit its head adds over integration passes the repo's OWN declared message row -- the pre-push row
  running ``cz-push-range``, run here on the range ``origin/<integration>..<head>`` with that row's env in its
  ``--merge-decision`` mode -- commits the base already holds are history, the PR's own are all judged, none
  exempt (:func:`message_wait`). A worktree with no venv skips that row at commit and push, so the
  merge is the one place no client can skip it; a repo declaring no such row is not judged on messages;
* a head that adds a crate (a ``Cargo.toml``) carries a measured ``Port-Measured:`` trailer
  (:func:`dev_lab.dev.portmeasure.unmeasured`, MEASURE-BEFORE-PORTING);
* every merge commit its head adds over integration declares each file its parents conflict on
  (:func:`dev_lab.dev.mergeresolution.unresolved`, MERGE-RESOLUTION-DECLARED) -- the one place no client and no
  web-UI merge can skip it.

THE MACHINE RELOCK ALONE WAITS ON A FAILURE IT ADDS (:func:`relock_waits`; "it merges like every other once its parts
pass"): nobody reads what is said beside its landing (2026-12-23: one landed with 14 new failures it had named, and
every verification account that took it crashed). A pin that needs a change here lands with it, on a task's branch.

A red integrate/main tip is never a condition (user ruling D167): it is said as a trunk-debt note
(:func:`dev_lab.dev.forgetipred.tip_red`) and ``integrate promote`` keeps it off main.

Otherwise the PR stays open and the missing conditions are said in its one integration comment. The merge
is a MERGE COMMIT (``Do: merge``, never squash or rebase), pinned to the judged head (``head_commit_id``: a
head that moved since is refused by the forge, and judged afresh next tick). A head in a declared ephemeral
namespace is deleted by the forge with the merge.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, NamedTuple

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import seatreview
from dev_lab.dev.branchset import BranchSetNotDeclared, declared_branchset
from dev_lab.dev.failprint import Fingerprints, new_subjects, refusal, uncompared
from dev_lab.dev.forgecontexts import MERGE_READY_CONTEXT
from dev_lab.dev.forgedraft import WAITING
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgegates import changed_paths, merge_walls
from dev_lab.dev.forgeheadgate import alarms_said
from dev_lab.dev.forgehold import HELD, is_held
from dev_lab.dev.forgelanding import REVIEW as NEEDS_REVIEW
from dev_lab.dev.forgelanding import landing_walls
from dev_lab.dev.forgemergewaits import (
    decided_as_ran,
    hand_note,
    red_checks,
    status_waits,
)
from dev_lab.dev.forgemessages import MESSAGES_NOT_DECLARED, message_row, message_wait
from dev_lab.dev.forgereview_declared import load_review
from dev_lab.dev.forgereview_gate import review_gate
from dev_lab.dev.forgereview_independent import independence
from dev_lab.dev.forgestatus import known_reds, status_list
from dev_lab.dev.forgetipred import tip_red
from dev_lab.dev.hostedparts import pull_request_parts
from dev_lab.dev.lockcheck import LOCK
from dev_lab.dev.mergeaudit import judge
from dev_lab.dev.mergeloss import said
from dev_lab.dev.mergeresolution import unresolved
from dev_lab.dev.portmeasure import unmeasured
from dev_lab.dev.prcontinue import continued
from dev_lab.dev.relock import BRANCH as RELOCK_BRANCH
from dev_lab.dev.relock import WRITES as RELOCK_WRITES
from dev_lab.dev.reviewcap import unreviewed_waiver
from dev_lab.dev.roles import REVIEW, TESTS, Unbound, roles_at
from dev_lab.dev.sessionbranch import MERGED_BRANCH
from dev_lab.dev.testsource import MergeAuditError
from dev_lab.dev.trialmerge import trial

if TYPE_CHECKING:
    from dev_lab.dev.forgestatus import CommitStatus
    from dev_lab.dev.forgework import Client, PullRequest
    from dev_lab.dev.lanepolicy import Policy
    from dev_lab.dev.reviewgate import Reviewed

__all__ = [
    'EXTERNAL',
    'FORGE_PULL',
    'LOCK_ALONE',
    'Decision',
    'decide',
    'external',
    'hidden_reds',
    'judged',
    'merge_message',
]  # fmt: skip

#: The merge decision's ``pending`` line for a PR the forge never merges (:func:`external`).
EXTERNAL: Final = (
    'external PR: a maintainer merges it (one that continues a landed PR: put "(continues #N)" back at the end of its '
    'title and "Continues #N:" at the start of its body)'
)

#: The wait of an ephemeral head whose merge conflicts in the lock ALONE (D125 (d)): a wait, never a refusal.
LOCK_ALONE: Final = (
    f'its {LOCK} relocked: it and `{{into}}` differ in {LOCK} alone -- auto-sync merges `{{into}}` into the head, '
    f'relocking it through the dependency door; it then merges'
)

#: The trailer naming the pull request a forge merge closed.
FORGE_PULL: Final = 'Forge-Pull'


@dataclass(frozen=True)
class Decision:
    """Whether one PR may be merged now: what is missing (nothing, when it may), and the message it merges with."""

    others: tuple[str, ...]  # every missing condition; the review is never one (advisory)
    message: str
    review: str | None = None  # why the head is not reviewed (reviewturn asks for it); ``None``: none is needed
    unreviewed: str = ''  # the unreviewed warning (:mod:`dev_lab.dev.reviewcap`) when the review was waived
    notes: tuple[str, ...] = ()
    waiting: bool = False  # every missing condition is a check not yet terminal: posted ``pending``, not ``failure``

    @property
    def missing(self) -> tuple[str, ...]:
        """Every missing condition: never the review, which is advisory (user rulings 2026-11-11/12)."""
        return self.others

    @property
    def ready(self) -> bool:
        """Whether nothing is missing."""
        return not self.missing


def merge_message(branch: str, number: int, policy: Policy) -> str:
    """The merge commit's message: a conventional subject, then the ``Merged-Branch``/``Forge-Pull`` trailers."""
    return (
        f'chore(merge): {branch} into {policy.integration} (#{number})\n\n'
        f'{MERGED_BRANCH}: {branch}\n{FORGE_PULL}: {number}\n'
    )


def decide(
    root: Path,
    policy: Policy,
    *,
    branch: str,
    number: int,
    head: str,
    statuses: Sequence[CommitStatus],
    reviewed: Reviewed,
    waiver: str | None = None,
) -> Decision:
    """What PR *number* (*branch* at *head*) lacks to be merged into ``origin/<integration>``; writes nothing.

    *waiver* (:func:`dev_lab.dev.reviewcap.unreviewed_waiver`) waives the review condition alone, and the message and
    the decision carry it. A gating test part that RAN and failed reads as ran (RED-INTEGRATION-MERGES, user ruling
    D166: integration only needs its tests run, red or green; :func:`~dev_lab.dev.forgemergewaits.decided_as_ran`);
    an absent, pending or unsettled part still waits, and promote to main still demands PASS.
    """
    hosted = _hosted(root)
    systems = policy.merge_systems
    statuses = decided_as_ran(statuses, systems=systems, hosted=hosted)
    into = policy.integration
    base = f'refs/remotes/origin/{into}'
    message = merge_message(branch, number, policy)
    missing: list[str] = []
    try:  # a review config that cannot review is named here, never silently mergeable
        load_review(root)
    except ValueError as config:
        missing.append(f'its review config: {config}')
    waived = ''
    if (unreviewed := reviewed(statuses)) is not None and waiver:  # waived: satisfied, warned
        waived, unreviewed = waiver, None
        title, _, trailers = message.partition('\n\n')
        message = f'{title}\n\n{waiver}\n\n{trailers}'
    try:
        waits = status_waits(policy, head, statuses, tests=roles_at(root).kind(TESTS), hosted=hosted)
    except Unbound as undeclared:  # a malformed producer is named, never merged
        waits = [f'its producer: {undeclared}']
    missing += waits
    lock_alone, merging = _merge_waits(root, policy, branch=branch, base=base, head=head, message=message,
                                       number=number)  # fmt: skip
    waits += lock_alone
    missing += lock_alone + merging
    if (off := message_wait(root, base, head)) is not None:
        missing.append(f'conventional commit messages: {off}')
    try:
        port = unmeasured(root, base, head)
    except ValueError as unread:
        port = f'its port record cannot be read: {unread}'
    if port is not None:
        missing.append(f'a measured port: {port}')
    try:
        undeclared = unresolved(root, base, head)
    except MergeAuditError as error:
        undeclared = (('?', (str(error),)),)
    missing += [
        f'merge {sha[:12]} declaring its resolution (MERGE-RESOLUTION-DECLARED): {"; ".join(problems)} -- a merge '
        f'message cannot be amended, so redo that merge with one `<path>: <class> -- <why>` line per conflicted '
        f'file and push the redone branch'
        for sha, problems in undeclared
    ]
    if not missing:  # asked last: it reads every merge the PR adds, minutes on a long branch that lost a test
        lost = said(root, base, head, roots=policy.test_roots)
        missing += [f'a merge the audit passes: {one}' for one in lost]
    # the review is never in missing
    waiting = len(missing) == len(waits) and not red_checks(statuses, systems=policy.merge_systems, hosted=hosted)
    notes = _notes(root, statuses, systems=policy.merge_systems, hosted=hosted)
    return Decision(tuple(missing), message, unreviewed, waived, notes, waiting)


def _merge_waits(
    root: Path, policy: Policy, *, branch: str, base: str, head: str, message: str, number: int
) -> tuple[list[str], list[str]]:
    """``(waits, walls)`` of the merge itself: the lock-alone wait (D125 (d)), else a clean merge the audit passes."""
    into = policy.integration
    tried = trial(root, base, head)
    if tried.conflicts == (LOCK,) and _ephemeral(root, branch):  # auto-sync relocks it: a wait, never a refusal
        return [LOCK_ALONE.format(into=into)], []
    if not tried.clean:
        files = ', '.join(f'`{name}`' for name in tried.conflicts)
        conflicted = (
            f'a clean merge: it conflicts with `{into}` in {files} -- merge `{into}` '
            f'into the branch (python -m dev_lab.dev.forge sync) and push it'
        )
        return [], [conflicted]
    try:
        problems = judge(root, [base, head], tried.tree, message, roots=policy.test_roots, label=f'#{number}')
    except MergeAuditError as error:
        problems = (str(error),)
    return [], [f'a merge the audit passes: {problem}' for problem in problems]


def _ephemeral(root: Path, branch: str) -> bool:
    """Whether auto-sync relocks *branch* (``[tool.dev_lab.branchset] ephemeral``)."""
    try:
        return declared_branchset(root).is_ephemeral(branch)
    except BranchSetNotDeclared:
        return False


def _hosted(root: Path) -> frozenset[str]:
    """The hosted parts *root*'s pull requests produce (:func:`pull_request_parts`); none without a pyproject."""
    pyproject = root / 'pyproject.toml'
    return pull_request_parts(pyproject.read_text(encoding='utf-8')) if pyproject.is_file() else frozenset()


def _notes(
    root: Path, statuses: Sequence[CommitStatus], *, systems: Sequence[str], hosted: frozenset[str]
) -> tuple[str, ...]:
    """What the decision says without waiting on it: an undeclared message row, the hand parts and the alarms."""
    unjudged = () if message_row(root) is not None else (MESSAGES_NOT_DECLARED,)
    alarmed = alarms_said(statuses)
    alarm = f'alarms, never a merge condition: {alarmed}' if alarmed else None
    return (*unjudged, *filter(None, [hand_note(statuses, systems=systems, hosted=hosted), alarm]))


def external(client: Client, pull: PullRequest) -> bool:
    """Whether *pull* is an EXTERNAL contributor's, which the forge never merges (user ruling 2026-11-05).

    Only a forge that vets authors has one (:attr:`~dev_lab.dev._forgebackends.Backend.vets_authors`, GitHub): a
    fork's head, or an author it does not trust (:meth:`~dev_lab.dev.forgework.Client.trusts`). Gitea is private,
    so nothing on it is external (user ruling 2026-11-06). It is still tested and reviewed; a human merges it.
    The machine relock is never external (:func:`_machine_relock`): "it merges like every other once its parts pass".
    Nor is the continue workflow's continuation of a PR that was not external (:func:`_trusted_continuation`).
    """
    if not client.backend.vets_authors or _machine_relock(client, pull) or _trusted_continuation(client, pull):
        return False
    return pull.fork or not client.trusts(pull.author)


def _machine_relock(client: Client, pull: PullRequest) -> bool:
    """Whether *pull* is the rolling relock: this repo's ``pr/relock`` changing only what a relock writes.

    Its author is the ops host's app, which no collaborator roster lists; a fork's, or one carrying any other
    path, is not the machine's. A file listing the forge cannot answer is no admission.
    """
    if pull.fork or pull.head != RELOCK_BRANCH:
        return False
    try:
        return set(changed_paths(client, pull.number)) <= RELOCK_WRITES
    except ForgeCallFailed:
        return False


def _trusted_continuation(client: Client, pull: PullRequest) -> bool:
    """Whether *pull* is LANDED-BRANCH-CONTINUES' continuation of a merged PR that was itself not external.

    The continue workflow's job token opens it (author the backend's Actions login), from this repo's head, titled
    and bodied as continuing #N (:func:`~dev_lab.dev.prcontinue.continued`); #N must be merged from the SAME head
    into the same base and not :func:`external` itself (a chain recurses to its first, human-opened PR). Any other
    bot PR, a fork's, or one the forge cannot answer for is no admission.
    """
    if pull.fork or pull.author != client.backend.actions_login or (number := continued(pull)) is None:
        return False
    if number >= pull.number:
        return False
    try:
        landed = client.pr_view(number)
    except ForgeCallFailed:
        return False
    same = landed.merged and landed.head == pull.head and landed.base == pull.base
    return same and not external(client, landed)


def hidden_reds(
    read: Callable[[str], Fingerprints], head: str, base: str, statuses: Sequence[CommitStatus]
) -> str | None:
    """Why *head*'s reds name subjects *base*'s tip does not carry under the same test (D13), or ``None``.

    *read* is a ref's fingerprints (:func:`dev_lab.dev.forgestatus.fingerprints_at`); the break-glass admission
    asks it; the integration merge no longer does (user ruling D166: a decided red lands).
    A head with no red reads no record, and one whose reds name no subject reads no base.
    Pass-to-fail is not judged here: a red the base lacks is its own wait.
    """
    if all(status.state == 'success' for status in statuses):
        return None
    try:
        mine = read(head)
        if not any(subjects for nodes in mine.values() for subjects in nodes.values()):
            return None
        theirs = read(base)
        if unsaid := uncompared(mine, theirs):
            named = ', '.join(f'{part} {node}' for part, node in unsaid)
            emit(f'[merge] not compared item by item: {base} is red there too and its record names none ({named})')
        new = new_subjects(mine, theirs)
        return refusal({at: subjects for at, subjects in new.items() if at not in unsaid})
    except (ForgeCallFailed, ValueError, KeyError, TypeError) as failed:
        return f'its failure fingerprints against {base} cannot be read ({failed}); the forge must answer first'


class Compared(NamedTuple):
    """A red *part* against *base*: its failing ids the base lacks and holds, and whether the base's are known."""

    part: str
    base: str
    new: frozenset[str]
    inherited: frozenset[str]
    known: bool

    def __str__(self) -> str:
        """The note a decision carries."""
        new, inherited = (', '.join(sorted(ids)) or 'none' for ids in (self.new, self.inherited))
        return f'{self.part} against the base {self.base[:12]}: NEW {new}; inherited {inherited}'


def relock_waits(pull: PullRequest, compared: Sequence[Compared]) -> tuple[str, ...]:
    """What the rolling relock *pull* waits on: each part whose base is known and lacks a failure it adds."""
    if pull.head != RELOCK_BRANCH:
        return ()
    return tuple(
        f'a relock that adds no failure: {one} -- repair the sibling, or land its pin with the change it needs on a '
        "task's branch; the next relock then finds nothing to add"
        for one in compared if one.new and one.known
    )  # fmt: skip


def against_base(root: Path, client: Client, policy: Policy, head: str) -> tuple[Compared, ...]:
    """Each red part of *head* with its NEW and inherited ids -- said, and waited on by the relock alone (D166).

    Judged against its merge base with the integration branch (user ruling D141); a base git or the forge cannot
    name says nothing.
    """
    try:
        mine = known_reds(client, head)
        if not any(mine.values()):
            return ()
        found = _door.run(
            ['git', '-C', str(root), 'merge-base', f'refs/remotes/origin/{policy.integration}', head],
            capture_output=True, text=True, encoding='utf-8', check=False, timeout=120,
        )  # fmt: skip
        base = found.stdout.strip() if found.returncode == 0 else ''
        theirs = known_reds(client, base) if base else {}
        green = {one.context for one in status_list(client, base) if one.state == 'success'} if base else set[str]()
    except ForgeCallFailed, OSError, ValueError, KeyError, TypeError:
        return ()
    return tuple(
        Compared(part, base, nodes - held, nodes & held, known=bool(held) or part in green)
        for part, nodes in sorted(mine.items())
        if nodes
        for held in (theirs.get(part, frozenset[str]()),)
    )


def judged(root: Path, client: Client, policy: Policy, *, branch: str, number: int, head: str) -> Decision:
    """:func:`decide` on PR *number*'s *head* as the forge holds it now: its statuses."""
    statuses = [one for one in status_list(client, head) if one.context != MERGE_READY_CONTEXT]
    try:
        reviewed = review_gate(client, base=policy.integration, by=roles_at(root).kind(REVIEW))
    except ValueError as config:  # a declaration that cannot gate is this PR's wait, never the tick's crash

        def reviewed(_statuses: Sequence[CommitStatus], why: str = str(config)) -> str:
            return f'the review gate cannot be read: {why}'

    waiver = unreviewed_waiver(client, number, base=policy.integration)
    pull = client.pr_view(number)
    compared = against_base(root, client, policy, head)
    found = decide(
        root,
        policy,
        branch=branch,
        number=number,
        head=head,
        statuses=statuses,
        reviewed=reviewed,
        waiver=waiver,
    )
    others = (*relock_waits(pull, compared), *found.others)
    if external(client, pull):  # INTERNAL-ONLY (2026-11-05): never merged by the forge, whatever else is green
        others = (EXTERNAL, *others)
    independent = independence(root, client, number, base=f'refs/remotes/origin/{policy.integration}', head=head)
    others = (*independent.refusals, *others)  # REVIEW BY ANOTHER SESSION (2026-11-29, F)
    others = (*map(str, merge_walls(root, client, pull)), *others)  # D323-REVIEWER: contracts tier only (D335 (2))
    walls = landing_walls(root, client, pull, breakglass=False)  # the landing gate
    others = (*map(str, walls), *others)
    # THE ONE 'needs a review': the wall that refuses an unreviewed substantive head is what reviewturn asks with
    review = found.review or next((str(one) for one in walls if one.rule == NEEDS_REVIEW), None)
    if branch != RELOCK_BRANCH:  # D269: another seat says LAND, but of the machine's relock
        others = (*filter(None, [seatreview.unlanded(client, pull)]), *others)
    if pull.draft:  # DRAFT-UNTIL-READY (D53): a draft never lands, whatever else is green
        others = (WAITING.format(n=number), *others)
    if is_held(pull.labels):  # HOLD: a held PR never lands, on a forge that refuses its draft too
        others = (HELD.format(n=number), *others)
    waiting = found.waiting and len(others) == len(found.others)
    debt = tip_red(root, client, policy)  # a red integrate/main tip: reported, never a wait (D167)
    notes = (*found.notes, *map(str, compared), *independent.notes, *filter(None, [debt]))
    return Decision(others, found.message, review, found.unreviewed, notes, waiting)


__provenance__ = ('original',)
