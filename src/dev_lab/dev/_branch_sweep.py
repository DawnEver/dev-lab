"""The landed-branch sweep: every undeclared branch integration now contains is deleted, origin then local.

Split from :mod:`dev_lab.dev.branchdelete` along its seam: that module judges and deletes NAMED branches
(LOSSLESS-DELETE), this one walks every branch of a checkout through the same judge.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from dev_lab.dev.backgroundrun import held
from dev_lab.dev.branchdelete import DELETED_EVENT, landed, origin_branches, push_delete
from dev_lab.dev.branchset import BranchSetNotDeclared, apply_local, checked_out, declared_branchset
from dev_lab.dev.checkout import git_out
from dev_lab.dev.deletejudge import ORIGIN, Verdict
from dev_lab.dev.forgealarm import PRUNED, Alarm, sound
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete, open_pr_on, pr_list
from dev_lab.dev.lanepolicy import Policy, load_policy
from dev_lab.dev.prlanded import close_pr

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = ['serve_sweep', 'sweep']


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
) -> int:
    """Delete every undeclared branch integration now contains; 0 unless a landed branch failed to delete.

    Origin first: a landed open PR is closed, then its branch is lease-deleted at the judged sha. With *local*,
    the local branches and clean landed worktrees follow. A kept branch is said with its reason, never a failure.
    """
    fetch(root)
    policy = load_policy(root)
    keep = declared_branchset(root).declared | {policy.integration, policy.trunk, 'HEAD'}
    opened = {pr.head: pr for pr in pr_list(client)}
    tip = (git_out(root, 'rev-parse', f'{ORIGIN}{policy.integration}') or '').strip()
    deleted: list[Verdict] = []
    failed = 0
    for name in origin_branches(root):
        if name in keep:
            continue
        found = landed(root, policy, f'{ORIGIN}{name}')
        if found.refused:
            say(found.refused)
            continue
        if name in opened and (
            unclosed := close_pr(root, client, opened[name], head=found.sha, merged_by=tip, session=session, say=say)
        ):
            say(f'{name}: kept -- {unclosed}')
            continue
        if name not in opened and (holder := open_pr_on(client, name)) is not None:
            say(f'{name}: kept -- open PR #{holder.number} has it as head since the listing')
            continue
        why = push(root, name, found.sha)
        if why:
            say(f'{name}: the delete failed: {why}')
            failed += 1
            continue
        record = {'event': DELETED_EVENT, 'ref': name, 'sha': found.sha, 'container': found.container}
        say(json.dumps(record | {'session': session or None}))
        deleted.append(found)
    if deleted:
        body = '\n'.join(f'{one.branch} {one.sha[:12]} held by {one.container}' for one in deleted)
        alarm(Alarm(PRUNED, client.forge.repo, f'{len(deleted)} landed branch(es) deleted from origin', body))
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
    """The serve pass's step: :func:`sweep` of origin over the refs the tick fetched; a failure only alarms."""
    try:
        return sweep(root, client=client, session='forge-serve', fetch=lambda _r: None, say=say, alarm=alarm)
    except (BranchSetNotDeclared, ForgeCallFailed, ListingIncomplete, OSError, ValueError) as failed:
        alarm(Alarm(PRUNED, client.forge.repo, 'the landed-branch sweep failed', str(failed)))
        return 2
