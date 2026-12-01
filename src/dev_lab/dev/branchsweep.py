"""LANDED-BRANCHES-SWEPT: every origin branch integration now contains is deleted; every idle PR-less one is NAMED.

User ruling 2026-10-29 ("after a merge, clean up every branch it now includes -- as a mechanism, in every repo") and
v1 #442 item 1 (2026-11-30: "MERGE-OR-DELETE becomes a verb, not a rule"). :func:`sweep` judges EVERY undeclared
origin branch, with no grace, by one question -- does integration (or the trunk) now contain it? By ancestry, else
by CONTENT (:func:`dev_lab.dev.branchdelete.landed`, built on the judge LOSSLESS-DELETE uses: a squash-landed or
forge-synced branch carries other shas). A landed open PR is closed (:func:`dev_lab.dev.prlanded.close_pr`), then
its branch is lease-deleted. A kept branch with no open PR idle past :data:`IDLE_H` (its last push or PR activity,
:mod:`dev_lab.dev.branchactivity`) is NAMED with its owner (:func:`owner`) -- never deleted: its commits exist
nowhere else; the rest are said with their reason. ``--local`` then reclaims the clean landed worktrees and deletes
the landed local branches (:func:`dev_lab.dev.branchset.apply_local`, then the content judge for those checked out
nowhere).

It runs on the forge serve's every tick (:func:`serve_sweep`, the prune duty of :mod:`dev_lab.dev.branchpolicy`), on
demand (``python -m dev_lab.dev.branchprune sweep``), and in the GitHub job a push to integration runs
(``ci_base.toml``); on a workstation, :mod:`dev_lab.dev.reclaimrun` reclaims the local half.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev.backgroundrun import held
from dev_lab.dev.branchactivity import UNKNOWN, activity_of, idle_hours
from dev_lab.dev.branchdelete import DELETED_EVENT, landed, origin_branches, push_delete
from dev_lab.dev.branchset import BranchSetNotDeclared, apply_local, checked_out, declared_branchset
from dev_lab.dev.checkout import git_out
from dev_lab.dev.deletejudge import ORIGIN, Verdict
from dev_lab.dev.forgealarm import PRUNED, STALE_BRANCH, Alarm, sound
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete, pr_list
from dev_lab.dev.lanepolicy import Policy, load_policy
from dev_lab.dev.prlanded import close_pr

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['IDLE_H', 'NAMED', 'Idle', 'idle_of', 'owner', 'serve_sweep', 'sweep']

#: Hours a PR-less unlanded branch may sit idle before the sweep names it (#442 item 1).
IDLE_H: Final = 24.0
#: How the sweep names an idle PR-less branch it keeps: never deleted, its owner told.
NAMED: Final = 'named    {branch}: idle {idle}, no open PR, owner {owner} -- {why}'

#: A branch name -> its idle hours, ``None`` when UNKNOWN.
type Idle = Callable[[str], float | None]


def owner(root: Path, ref: str) -> str:
    """Who answers for *ref*: its ``pr/<task>/`` task and its tip's author, as far as each is known."""
    branch = ref.removeprefix(ORIGIN)
    author = (git_out(root, 'log', '-1', '--format=%an <%ae>', ref) or '').strip() or 'unknown author'
    task, _, feature = branch.removeprefix('pr/').partition('/')
    return f'task {task} ({author})' if branch.startswith('pr/') and feature else author


def idle_of(root: Path, client: Client, integration: str, *, now: datetime) -> Idle:
    """:func:`~dev_lab.dev.branchactivity.idle_hours` of origin's branches, bounded by :data:`IDLE_H`."""
    activity = activity_of(client, integration)

    def hours(branch: str) -> float | None:
        stamp = (git_out(root, 'log', '-1', '--format=%cI', f'{ORIGIN}{branch}') or '').strip()
        if not stamp:
            return None
        return idle_hours(branch, datetime.fromisoformat(stamp), now=now, bound=IDLE_H, activity=activity)

    return hours


def _kept(root: Path, found: Verdict, *, opened: bool, idle: Idle) -> tuple[str, bool]:
    """The line a kept branch is said with, and whether it is NAMED (idle, PR-less)."""
    if opened:
        return found.refused, False
    hours = idle(found.branch)
    if hours is not None and hours < IDLE_H:
        return found.refused, False
    shown = UNKNOWN if hours is None else f'{hours:.0f} h'
    who = owner(root, f'{ORIGIN}{found.branch}')
    return NAMED.format(branch=found.branch, idle=shown, owner=who, why=found.refused), True


def sweep(
    root: Path,
    *,
    client: Client,
    session: str,
    fetch: Callable[[Path], None],
    say: Callable[[str], None],
    local: bool = False,
    push: Callable[[Path, str, str], str] = push_delete,
    alarm: Callable[[Alarm], object] = sound,
    idle: Idle | None = None,
) -> int:
    """Delete every undeclared branch integration now contains; 0 unless a landed branch failed to delete.

    Origin first: a landed open PR is closed, then its branch is lease-deleted at the judged sha. A kept PR-less
    branch idle past :data:`IDLE_H` is named with its owner (one ``stale-branch`` alarm lists them); *idle* defaults to
    the forge's activity record. With *local*, the local branches and clean landed worktrees follow.
    """
    fetch(root)
    policy = load_policy(root)
    keep = declared_branchset(root).declared | {policy.integration, policy.trunk, 'HEAD'}
    opened = {pr.head: pr for pr in pr_list(client)}
    idle = idle or idle_of(root, client, policy.integration, now=datetime.now(UTC))
    tip = (git_out(root, 'rev-parse', f'{ORIGIN}{policy.integration}') or '').strip()
    deleted: list[Verdict] = []
    named: list[str] = []
    failed = 0
    for name in origin_branches(root):
        if name in keep:
            continue
        found = landed(root, policy, f'{ORIGIN}{name}')
        if found.refused:
            line, is_named = _kept(root, found, opened=name in opened, idle=idle)
            say(line)
            named += [line] * is_named
            continue
        if name in opened:
            close_pr(client, opened[name], head=found.sha, merged_by=tip, session=session, say=say)
        if why := push(root, name, found.sha):
            say(f'{name}: the delete failed: {why}')
            failed += 1
            continue
        record = {'event': DELETED_EVENT, 'ref': name, 'sha': found.sha, 'container': found.container}
        say(json.dumps(record | {'session': session or None}))
        deleted.append(found)
    if deleted:
        body = '\n'.join(f'{one.branch} {one.sha[:12]} held by {one.container}' for one in deleted)
        alarm(Alarm(PRUNED, client.forge.repo, f'{len(deleted)} landed branch(es) deleted from origin', body))
    if named:
        alarm(Alarm(STALE_BRANCH, client.forge.repo, f'{len(named)} idle unlanded branch(es) named', '\n'.join(named)))
    if local:
        _sweep_local(root, policy, keep, say)
    return 1 if failed else 0


def _sweep_local(root: Path, policy: Policy, keep: frozenset[str], say: Callable[[str], None]) -> None:
    """Reclaim clean landed worktrees, then delete the landed local branches; under the per-repo reclaim lock."""
    with held(root) as mine:
        if not mine:
            say('[sweep] local: another run holds the reclaim lock; nothing done locally')
            return
        for line in apply_local(root, declared_branchset(root)) or ('[sweep] local: git could not read branches',):
            say(line)
        busy = checked_out(root)
        for name in (git_out(root, 'for-each-ref', '--format=%(refname:short)', 'refs/heads/') or '').split():
            if name in keep or name in busy:
                say(f'kept     local   {name}: {"declared" if name in keep else "checked out in a worktree"}')
                continue
            found = landed(root, policy, f'refs/heads/{name}')
            if found.refused:
                say(f'kept     local   {found.refused}')
                continue
            done = git_out(root, 'update-ref', '-d', f'refs/heads/{name}', found.sha) is not None
            say(f'{"deleted " if done else "FAILED  "} local   {name}  ({found.sha[:10]}, held by {found.container})')


def serve_sweep(root: Path, client: Client, *, say: Callable[[str], None], alarm: Callable[[Alarm], object]) -> int:
    """The serve tick's step: :func:`sweep` of origin over the refs the tick fetched; a failure only alarms."""
    try:
        return sweep(root, client=client, session='forge-serve', fetch=lambda _r: None, say=say, alarm=alarm)
    except (BranchSetNotDeclared, ForgeCallFailed, ListingIncomplete, OSError, ValueError) as failed:
        alarm(Alarm(PRUNED, client.forge.repo, 'the landed-branch sweep failed', str(failed)))
        return 2
