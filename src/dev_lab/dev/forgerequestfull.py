"""``forge request full --sha <sha> | --pr <N>`` -- re-queue a served head's parts when its claim stalled.

User ruling D134. A part is claimed while it is OPEN (:func:`dev_lab.dev.forgeclaim.assess`); a release whose
class has spent its retries (:mod:`dev_lab.dev.requeue`), or a ``tests/security`` that is not ``success``, leaves a
promotion waiting with nobody claiming it. This door opens it again, once, on the record: it posts ``pending`` with
:data:`REQUEUED` (no claim, so the next claim pass takes it) in each context the promotion reads
(:func:`dev_lab.dev.integrate.decide`):

* every part the head derives (``tests/base`` and every posted or handed-to part), every part last RELEASED there (an
  ``error``: it never posted a verdict to derive it from), and every part its declaration
  REQUIRES (:func:`~dev_lab.dev.platformparts.required_at`) -- unless it stands PASS at scope full under the head's
  verdict policy (kept), or a live claim holds it (left to its holder);
* ``tests/security`` unless it stands ``success`` (the serve step judges a head without a settled one again).

A SERVED PR HEAD is re-queued the same way (D97: a task's ``pr/<task>/integration`` is its only PR head, so a PR
gets its parts nowhere else): ``--pr <N>`` names it by its PR, or ``--sha`` by the head a served ref carries. Off the
integration branch a part standing PASS at any scope is kept: a PR head's verdict is at its own scope.

A part forge Actions produces (``tests`` bound to ``ci``, :mod:`dev_lab.dev.partdoor`) no serve host ever claims,
so nothing is posted for it: ``ci.yml`` is dispatched ONCE on the head's branch instead -- the full run, the one
``workflow_dispatch`` the merge-ready step uses (``gh workflow run ci.yml --ref <branch>``), with ``pr=<N>`` for a PR
head (continue.yml's dispatch). A workflow runs a branch, never a bare sha: a head no ``origin`` branch tips is
refused, naming the tip to re-queue or the run to re-run.

REFUSED, nothing posted: a sha that is not the full 40 hex, neither a commit of ``origin/<integration>`` nor the head of
a served ref, an integration commit no served ref heads (no serve host would read it), or a PR heading no served ref --
each naming its door.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from lab_commons.hpc.shell import FULL
from lab_commons.log import emit
from lab_commons.outcomes import Conclusion

from dev_lab.dev.fetchedrefs import origin_tips
from dev_lab.dev.forge import NoCredential, Transport, UnreadableRemote, fetch_origin, forge_transport
from dev_lab.dev.forgeclaim import holder
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX, NOT_PARTS, SECURITY_CONTEXT
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepublish import RequestRefused, served_number
from dev_lab.dev.forgerequest import is_full_sha
from dev_lab.dev.forgeschedule import load_schedule, served_refs
from dev_lab.dev.forgestatus import CommitStatus, status_history, status_post
from dev_lab.dev.forgework import Client
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.partdoor import by_ci, tests_kind
from dev_lab.dev.partrows import is_row
from dev_lab.dev.platformparts import UndeclaredPart, derived, part_context, parts_of, required_at
from dev_lab.dev.rolecheck import CI_WORKFLOW
from dev_lab.dev.trialmerge import contains, rev
from dev_lab.dev.verdictenv import verdict_policy_at

__all__ = ['REQUEUED', 'dispatch_ci', 'main', 'pr_head', 'requeue_full']

#: The description of a re-queue post: never a claim, so the context reads OPEN.
REQUEUED: Final = 'requeued by {login}: a full run asked (forge request full)'
_OFF_DOOR = (
    "name a commit of origin/{into} (git fetch origin {into}; git rev-parse origin/{into}) or an open PR's served "
    'head: forge request full --pr <N>'
)
_FULL_SHA_DOOR = 'supply the full 40-hex commit SHA to --sha (use git rev-parse <ref>)'
_UNSERVED_DOOR = (
    'no served ref heads {sha}, so no serve host would claim it: re-queue the integration tip, or a PR head with '
    'forge request full --pr <N>'
)
_UNTIPPED_DOOR = (
    'forge Actions produces {contexts} and runs ci.yml on a branch, never a bare sha: {sha} tips no origin branch. '
    'Re-queue the tip (forge request full --sha $(git rev-parse origin/{into})), or re-run the run that tested it '
    '(forge ci logs {sha} lists its runs; gh run rerun <id>)'
)
_HEAD_DOOR = 'name the head: --sha <40-hex> or --pr <N>'
_NO_PR_DOOR = (
    'PR #{number} heads no served ref (closed, or not into the integration branch): see forge pr view {number}; '
    "a task PR's head is its pr/<task>/integration (D558)"
)


def _served_rows(root: Path, client: Client) -> list[tuple[str, str, str, tuple[str, ...], int, str]]:
    return served_refs(root, client, load_schedule(root), load_policy(root), say=lambda _line: None)


def pr_head(root: Path, client: Client, number: int) -> str:
    """The head sha a serve host reads for PR *number*.

    Raises:
        RequestRefused: no served ref is that PR's head; the message names the door.

    """
    found = next((at for _ref, at, _kind, _labels, pr, _by in _served_rows(root, client) if pr == number), None)
    if found is None:
        raise RequestRefused(_NO_PR_DOOR.format(number=number))
    return found


def _live_claim(history: Sequence[CommitStatus], context: str, now: datetime) -> str | None:
    posts = [status for status in history if status.context == context]
    settled = max((i for i, status in enumerate(posts) if status.state != 'pending'), default=-1)
    held = holder(posts[settled + 1 :], now=now)
    return None if held is None or held.until <= now else f'{held.login}@{held.machine} until {held.until:%H:%MZ}'


def _released(history: Sequence[CommitStatus]) -> set[str]:
    """The parts whose latest status in *history* is ``error``: claimed once, given back, no verdict ever posted."""
    last = {one.context: one.state for one in history if one.context not in NOT_PARTS}
    names = {name.removeprefix(CONTEXT_PREFIX) for name, state in last.items() if state == 'error'}
    return {name for name in names if part_context(name) in last and is_row(name)}


def _branch(root: Path, sha: str, into: str) -> str | None:
    """The ``origin`` branch *sha* tips, the integration branch first; ``None`` when none does."""
    tips = origin_tips(root)
    return into if tips.get(into) == sha else next((b for b, at in sorted(tips.items()) if at == sha), None)


def dispatch_ci(client: Client, ref: str, number: int) -> None:
    """Run ``ci.yml`` on branch *ref* (``pr=<number>`` for a PR head): the full run, through the forge door."""
    inputs = {'pr': str(number)} if number else {}
    client.call('POST', f'{client.repo}/actions/workflows/{CI_WORKFLOW}/dispatches', {'ref': ref, 'inputs': inputs})


def _to_open(
    root: Path,
    found: str,
    history: Sequence[CommitStatus],
    required: Collection[str],
    *,
    integrated: bool,
    now: datetime,
    said: list[str],
) -> list[str]:
    """The contexts of *found* to open again; a kept or held one is said into *said* instead."""
    parts, _ = parts_of(history, policy=verdict_policy_at(root, found))
    opened: list[str] = []
    for name in sorted({*derived(history), *_released(history), *required}):
        context = part_context(name)
        part = parts.get(name)
        if part is not None and part.result is Conclusion.PASS and (part.scope == FULL or not integrated):
            said.append(f'{context}: PASS at scope {part.scope}, kept')
        elif held := _live_claim(history, context, now):
            said.append(f'{context}: claimed by {held}, left to its holder')
        else:
            opened.append(context)
    security = [status for status in history if status.context == SECURITY_CONTEXT]
    if security and security[-1].state == 'success':
        said.append(f'{SECURITY_CONTEXT}: success, kept')
    else:
        opened.append(SECURITY_CONTEXT)
    return opened


def requeue_full(
    root: Path,
    client: Client,
    sha: str,
    *,
    now: datetime,
    served: Callable[[str], int | None] | None = None,
    tests: str | None = None,
) -> list[str]:
    """Re-queue every context of *sha* that is neither PASS (at full, on integration) nor held; the lines.

    A serve host's context gets the re-queue post; forge Actions' (*tests*, the ``tests`` role's kind, read from
    *root* when ``None``) gets nothing posted and ``ci.yml`` dispatched once on the branch *sha* tips.

    Raises:
        RequestRefused: *sha* is not 40 hex, neither a commit of ``origin/<integration>`` nor a served head, an
            unserved integration commit, its declaration names no part, or a CI context waits on a sha no branch
            tips; nothing was posted.

    """
    if not is_full_sha(sha):
        raise RequestRefused(_FULL_SHA_DOOR)
    into = load_policy(root).integration
    found, published = rev(root, sha.lower()), rev(root, f'origin/{into}')
    if found is None:
        msg = f'{sha[:12]} is not a commit of origin/{into}; ' + _OFF_DOOR.format(into=into)
        raise RequestRefused(msg)
    number = served(found) if served is not None else served_number(root, client, found)
    integrated = published is not None and contains(root, published, found)
    if not integrated and number is None:
        msg = f'{sha[:12]} is not a commit of origin/{into} nor a served head; ' + _OFF_DOOR.format(into=into)
        raise RequestRefused(msg)
    if number is None:
        raise RequestRefused(_UNSERVED_DOOR.format(sha=found[:12]))
    try:
        required = required_at(root, found)
    except UndeclaredPart as why:
        raise RequestRefused(str(why)) from None
    history = status_history(client, found)
    said: list[str] = []
    opened = _to_open(root, found, history, required, integrated=integrated, now=now, said=said)
    ci = by_ci(root, found, tests_kind(root) if tests is None else tests)
    actions = [context for context in opened if ci(context)]
    ref = _branch(root, found, into) if actions else None
    if actions and ref is None:  # before any post: a refusal posts nothing
        contexts = ', '.join(actions)
        raise RequestRefused(_UNTIPPED_DOOR.format(contexts=contexts, sha=found[:12], into=into))
    line = REQUEUED.format(login=client.whoami())
    for context in opened:
        if context in actions:
            said.append(f'{context}: forge Actions produces it, ci.yml dispatched on {ref}')
        else:
            status_post(client, found, context=context, state='pending', description=line)
            said.append(f'{context}: re-queued')
    if ref is not None:
        dispatch_ci(client, ref, number)
    return said


def main(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str],
    transport: Transport = forge_transport,
    fetch: Callable[[Path], None] = fetch_origin,
) -> int:
    """``request full --sha <sha> | --pr <N>``; 0 done, 2 refused, 1 the forge failed."""
    parser = argparse.ArgumentParser(
        prog='dev_lab.dev.forge request full', description="re-queue a served head's stalled parts"
    )
    parser.add_argument('--sha', default='', help='the 40-hex integration commit or served head to re-queue')
    parser.add_argument('--pr', type=int, default=0, help='an open PR whose served head to re-queue')
    args = parser.parse_args(list(argv))
    root = Path.cwd() if cwd is None else cwd
    if bool(args.sha) == bool(args.pr):  # before any fetch or credential
        emit(f'[request full] refused, nothing posted: {_HEAD_DOOR}', err=True)
        return 2
    if args.sha and not is_full_sha(args.sha):  # before any fetch or credential: a short sha is refused here
        emit(f'[request full] refused, nothing posted: {_FULL_SHA_DOOR}', err=True)
        return 2
    sha = args.sha.lower()
    try:
        fetch(root)
        built = client_for(root, env=env, transport=transport)
        sha = sha or pr_head(root, built, args.pr)
        lines = requeue_full(root, built, sha, now=datetime.now(UTC))
    except RequestRefused as refused:
        emit(f'[request full] refused, nothing posted: {refused}', err=True)
        return 2
    except (ForgeCallFailed, NoCredential, UnreadableRemote, OSError) as failed:
        emit(f'[request full] {failed}', err=True)
        return 1
    for one in lines:
        emit(f'[request full] {sha[:12]} {one}')
    return 0


# a new capability, superseding nothing (O54, D87)
__provenance__ = ('original',)
