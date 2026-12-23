"""``forge merge ready [--pr <N>]``: post each PR head its ONE merge decision status, and merge a ready head.

Split out of :mod:`dev_lab.dev.forgemerge`, which DECIDES (:func:`~dev_lab.dev.forgemerge.judged`); this posts
that decision as :data:`~dev_lab.dev.forgecontexts.MERGE_READY_CONTEXT` and, where the job merges (a repo whose
``merge`` the family binds to ``ci``, :mod:`dev_lab.dev.roles`), asks the forge to merge
(:func:`dev_lab.dev.forgemergecall.merge`). One PR's failure never stops the tick.
"""

from __future__ import annotations

import argparse
import dataclasses
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev.branchset import declared_branchset
from dev_lab.dev.forge import fetch_origin
from dev_lab.dev.forgeadmission import fetch_pull
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgecontexts import MERGE_READY_CONTEXT
from dev_lab.dev.forgecred import authorization
from dev_lab.dev.forgedraft import waiting
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgehold import HELD, is_held
from dev_lab.dev.forgemerge import EXTERNAL, Decision, external, judged
from dev_lab.dev.forgemergecall import MergeRefused, delete_merged_head, merge
from dev_lab.dev.forgepause import paused, refusal
from dev_lab.dev.forgepulls import ListingIncomplete, pr_list
from dev_lab.dev.forgestatus import status_list, status_post
from dev_lab.dev.irstamp import declares_stamp
from dev_lab.dev.judgefindings import file_landed, file_recent
from dev_lab.dev.landingfolds import clean_after_landing
from dev_lab.dev.lanepolicy import (
    FAMILY_INTEGRATION,
    UNDECLARED_INTEGRATION,
    IntegrationNotDeclared,
    Policy,
    load_policy,
)
from dev_lab.dev.reviewturn import review_turn
from dev_lab.dev.roles import CI, MERGE, roles_at
from dev_lab.dev.stampedland import land_pull
from dev_lab.dev.trialmerge import present

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = ['READY', 'NotMerged', 'land', 'main', 'ready']

#: What a ``success`` :data:`~dev_lab.dev.forgecontexts.MERGE_READY_CONTEXT` says.
READY: Final = 'ready: every merge condition holds'
_GIT: Final = shutil.which('git') or 'git'


class NotMerged(Exception):
    """A head posted ready that the forge refused to merge: its line is the message; the decision stays posted."""


def ready(root: Path, client: Client, number: int) -> str:
    """Post PR *number*'s :func:`~dev_lab.dev.forgemerge.judged` decision as ONE :data:`MERGE_READY_CONTEXT` status.

    The line said is returned.

    ``success`` when nothing is missing, ``pending`` naming what is when it only waits on a check not yet terminal
    (:attr:`~dev_lab.dev.forgemerge.Decision.waiting`), else ``failure`` naming it (cut to the forge's description
    limit; the workflow log carries the whole line). A PR into another branch than the PR base is ``failure`` saying
    so. A checkout declaring no ``integration`` (:class:`~dev_lab.dev.lanepolicy.IntegrationNotDeclared`) -- the
    base of the very PR that adopts the table -- still judges a PR into
    :data:`~dev_lab.dev.lanepolicy.FAMILY_INTEGRATION`, noting :data:`~dev_lab.dev.lanepolicy.UNDECLARED_INTEGRATION`;
    a PR into any other base is ``failure`` naming the declaration that is the exit. Where the family binds ``merge``
    to ``ci`` (:mod:`dev_lab.dev.roles`), a ``success`` is followed by the merge
    of that judged head (:func:`~dev_lab.dev.forgemergecall.merge`); a refusal -- the head
    moved, a required check still pending, a token the branch protection does not let merge -- raises
    :class:`NotMerged` saying it (hosts-config #25, 2026-11-13: a ready PR the job could not merge left the job
    green): the decision stands posted either way. A failed call is NOT merged only when the forge's PR state says
    so: a PR the forge holds merged is said merged, naming what failed after it (cc-market #12, 2026-11-13).
    """
    pull, (policy, undeclared) = client.pr_view(number), _policy(root)
    if pull.base != policy.integration:
        decision = Decision((undeclared or f'a PR into {policy.integration}, not {pull.base}',), '')
    elif pull.draft:  # D53: pending, naming the ready door -- it waits on its author, not on a check
        return waiting(client, pull) or f'#{number} {pull.head_sha[:12]} {MERGE_READY_CONTEXT} pending: draft'
    elif said := _stopped(client, pull):  # pending, naming its door -- it waits on its holder, not on a check
        _decide(client, pull.head_sha, 'pending', said)
        return f'#{number} {pull.head_sha[:12]} {MERGE_READY_CONTEXT} pending: {said}'
    elif external(client, pull):  # pending: it waits on a maintainer, never on a check
        _decide(client, pull.head_sha, 'pending', EXTERNAL)
        return f'#{number} {pull.head_sha[:12]} {MERGE_READY_CONTEXT} pending: {EXTERNAL}'
    else:
        decision = _judged(root, client, policy, pull)
        if undeclared:
            decision = dataclasses.replace(decision, notes=(*decision.notes, UNDECLARED_INTEGRATION))
    missing = decision.missing
    suffix = f' ({"; ".join(decision.notes)})' if decision.notes else ''
    held = 'pending' if decision.waiting else 'failure'
    state, why = (held, 'waits on: ' + '; '.join(missing) + suffix) if missing else ('success', READY + suffix)
    if decision.unreviewed and not missing:
        why = f'{READY}{suffix}, WARNED -- {decision.unreviewed}'
    elif decision.review is not None and not missing:
        why = f'{READY}{suffix}, WARNED -- its advisory review: {decision.review}'
    _decide(client, pull.head_sha, state, why)
    turn = review_turn(client, number, pull.head_sha, decision)  # the advisory review is asked for here
    said = f'#{number} {pull.head_sha[:12]} {MERGE_READY_CONTEXT} {state}: {why}{turn}'
    if missing or roles_at(root).kind(MERGE) != CI:
        return said
    said = land(root, client, pull, decision.message, said)
    if unpassed := decision.unreviewed or decision.review:
        client.issue_comment(number, f'Merged WITHOUT a passing review (advisory) -- {unpassed}')
    return said


def _judged(root: Path, client: Client, policy: Policy, pull: PullRequest) -> Decision:
    """:func:`judged` on *pull*'s head, fetched first when absent: a run started for an older head reads the new one."""
    if not present(root, (pull.head_sha,)):  # document-lab#170: else git cannot compare it and the post is error
        fetch_pull(root, policy.integration, pull.number)
    return judged(root, client, policy, branch=pull.head, number=pull.number, head=pull.head_sha)


def _stopped(client: Client, pull: PullRequest) -> str:
    """Why a holder stops *pull* -- its HOLD, naming the release door, or the landing pause (D132) -- else ``''``."""
    if is_held(pull.labels):
        return HELD.format(n=pull.number)
    stop = paused(client)
    return '' if stop is None else refusal(stop)


def _decide(client: Client, head: str, state: str, why: str) -> None:
    """Post *head* its decision -- ONLY when it differs from the one standing there (dev-lab #1066).

    The decision is RE-TAKEN on every pass (a part's status event, the scheduled tick, the serve), so a head judged
    waiting before its last part settled is judged again once it has; an unchanged decision posts nothing new.
    """
    standing = next((one for one in status_list(client, head) if one.context == MERGE_READY_CONTEXT), None)
    if standing is None or (standing.state, standing.description) != (state, why):
        status_post(client, head, context=MERGE_READY_CONTEXT, state=state, description=why)


def land(root: Path, client: Client, pull: PullRequest, message: str, said: str) -> str:
    """THE one landing of a decided PR: merge *pull* at its judged head; *said* naming the outcome.

    NOT merged only when the forge's PR state says so.

    The PR is read first: one the forge already merged (GitHub's native auto-merge fires on the ready just posted)
    is said merged and never asked again (dev-lab #1148). Its HOLD is re-read from that same view, never taken from
    the one read before judging: a PR held meanwhile (``forge pr hold``) is posted ``pending`` naming the release
    door and not merged. A merge request REFUSED on a PR the forge holds merged
    was merged by the forge meanwhile: said merged. Another failed call on a merged PR (a head-branch delete refused
    after it, an answer lost) is said merged, naming what failed (cc-market #12, 2026-11-13); an unmerged one raises
    :class:`NotMerged`.
    """
    now = client.pr_view(pull.number)
    if now.merged:
        return f'{said}; merged (by the forge before this call); {_cleaned(root, client, pull.number)}'
    if is_held(now.labels):  # HOLD RE-READ at the merge: a hold put on while it was judged stops it
        held = HELD.format(n=pull.number)
        _decide(client, pull.head_sha, 'pending', held)
        return f'{said}; NOT merged -- held while judged: {held}'
    try:
        number, ephemeral = pull.number, declared_branchset(root).is_ephemeral(pull.head)
        if stamped := _stamped(root, client, pull, message):  # D220: a due IR version stamp is the landing's
            deleted = delete_merged_head(client, number, head=pull.head_sha) if ephemeral else ''
            said = f'{said}; merged, {stamped}' + (f'; {deleted}' if deleted else '')
            return f'{said}; {_cleaned(root, client, number)}'
        deleted = merge(client, number, head=pull.head_sha, message=message, delete_branch=ephemeral)
    except ForgeCallFailed as refused:
        if not client.pr_view(pull.number).merged:
            refusal = f'{said}; NOT merged -- {refused}'
            raise NotMerged(refusal) from refused
        cleaned = _cleaned(root, client, pull.number)
        if isinstance(refused, MergeRefused):
            return f'{said}; merged (by the forge before this call); {cleaned}'
        return f'{said}; merged, but after it: {refused}; {cleaned}'
    return f'{said}; merged' + (f'; {deleted}' if deleted else '') + f'; {_cleaned(root, client, pull.number)}'


def _stamped(root: Path, client: Client, pull: PullRequest, message: str) -> str:
    """*pull* landed by a stamped merge (:func:`dev_lab.dev.stampedland.land_pull`) when a stamp is due, else ``''``.

    Only a checkout declaring an IR ``version_file`` can owe one. A push the forge refuses is :class:`NotMerged`
    naming git's lines: the PR stays open and its decision stands.
    """
    pyproject = root / 'pyproject.toml'
    if not pyproject.is_file() or not declares_stamp(pyproject.read_text(encoding='utf-8')):
        return ''
    url = _door.run([_GIT, '-C', str(root), 'remote', 'get-url', 'origin'], capture_output=True, text=True,
                    encoding='utf-8', check=False, timeout=60).stdout.strip()  # fmt: skip
    header = f'Authorization: {authorization("x-access-token", client.token, "")}'
    try:
        return land_pull(client, url, header, pull.number, head=pull.head_sha, base=pull.base, message=message)
    except (OSError, ValueError) as refused:  # a push refused, or IR-SCHEMA-MAJOR-UNDECLARED
        msg = f'#{pull.number} NOT merged -- its IR version stamp could not land: {refused}'
        raise NotMerged(msg) from refused


def _said(line: str) -> None:
    emit(f'[merge] {line}')


def _cleaned(root: Path, client: Client, number: int) -> str:
    """The landing's after-work, in the same tick: the judge's findings filed, then the fold cleanup.

    D173: :func:`~dev_lab.dev.judgefindings.file_landed`, the newest merged PRs caught up too; the cleanup is
    :func:`~dev_lab.dev.landingfolds.clean_after_landing`.
    """
    filed = [*file_landed(client, client.pr_view(number)), *file_recent(client)]
    return ''.join(f'{line}; ' for line in filed) + clean_after_landing(
        root, client, number, policy=_policy(root)[0], landed_as='',
        ephemeral=declared_branchset(root).is_ephemeral, session='forge-merge',
        say=_said,
        fetch=fetch_origin,
    )  # fmt: skip


def _policy(root: Path) -> tuple[Policy, str]:
    """*root*'s policy and ``''``; a checkout naming no integration: the family's, and the refusal naming the exit.

    The PR adding ``[tool.dev_lab.integrator]`` is judged from a base lacking it (cc-market #11, 2026-11-13).
    """
    try:
        return load_policy(root), ''
    except IntegrationNotDeclared as refused:
        return Policy(integration=FAMILY_INTEGRATION), str(refused)


def main(argv: Sequence[str] | None = None, *, cwd: Path | None = None, client: Client | None = None) -> int:
    """``forge merge ready [--pr <N>]``: post the merge decision of PR *N*, else of every open PR into integration.

    Exit 0 posted (ready or not), 2 refused.
    """
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge merge', description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest='verb', required=True)
    verbs.add_parser('ready', help=f'post the PR head its {MERGE_READY_CONTEXT} decision').add_argument(
        '--pr', type=int, help='one PR; omitted: every open PR into the integration branch'
    )
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    try:
        built = client or client_for(root)
        if args.pr is not None:
            numbers = [args.pr]
        else:
            into = load_policy(root).integration
            numbers = [pull.number for pull in pr_list(built) if pull.base == into]
    except (ForgeCallFailed, ListingIncomplete, OSError, ValueError) as failed:
        emit(f'[merge] refused: {failed}', err=True)
        return 2
    failed = [number for number in numbers if not _ready_or_said(root, built, number)]
    if failed:
        emit(
            f'[merge] refused: {len(failed)} PR(s) could not be judged or merged: {", ".join(f"#{n}" for n in failed)}',
            err=True,
        )
        return 2
    return 0


def _ready_or_said(root: Path, client: Client, number: int) -> bool:
    """Run :func:`ready` on PR *number*; whether it ran and, when ready, merged. ONE PR'S FAILURE NEVER STOPS THE TICK.

    Any exception judging it (a forge call, an audit's git timing out) is that PR's ``error`` status naming the
    cause, said on stderr; the PRs after it are still judged, and :func:`main` exits non-zero at the end.
    """
    try:
        emit(f'[merge] {ready(root, client, number)}')
    except NotMerged as refused:  # its decision is posted and stands; the tick fails so the refusal is seen
        emit(f'[merge] {refused}', err=True)
        return False
    except Exception as error:  # noqa: BLE001 -- any cause is this PR's, never the tick's
        why = f'could not be judged: {_cause(error)}'
        emit(f'[merge] #{number} {why}', err=True)
        try:
            head = client.pr_view(number).head_sha
            status_post(client, head, context=MERGE_READY_CONTEXT, state='error', description=why)
        except Exception as unposted:  # noqa: BLE001 -- the line above already said it
            emit(f'[merge] #{number} its error status was not posted: {unposted}', err=True)
        return False
    return True


def _cause(error: BaseException) -> str:
    """What went wrong, in one line: a timeout names the command and its limit."""
    if isinstance(error, subprocess.TimeoutExpired):
        argv = error.cmd if isinstance(error.cmd, str) else ' '.join(map(str, error.cmd[:4]))
        return f'`{argv}` timed out after {error.timeout:g} s'
    return f'{type(error).__name__}: {error}'


__provenance__ = ('original',)
