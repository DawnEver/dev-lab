"""FOLDS-CLEANED-AT-LANDING: a landing task PR closes and deletes what it folds, in the same landing.

User ruling 2026-12-06: a task's PR (``pr/<slug>/integration``, D558) that lands takes its folds with it -- not a
later sweep. Every landing path (the merge tick, :mod:`dev_lab.dev.forgemergeready`; break-glass,
:mod:`dev_lab.ops.breakglass`, ``--at`` included) calls :func:`clean_after_landing` once the integration branch
holds the merge. THE FOLDED SET is every PR the task PR names on a ``Folds:`` line of its body
(:func:`~dev_lab.dev._branch_sweep.fold_list`) or whose head is ``pr/<slug>/*`` of the same task, judged by the
sweep's one judge (:class:`~dev_lab.dev._branch_sweep.Judge`: ancestry, else content on integration): each one
judged landed is closed ``folded into #N (landed as <sha>)`` and its head lease-deleted. A task integration head
(``pr/<task>/integration`` or ``-<n>``, the landed PR's own included) is NEVER deleted: the task keeps iterating on
it after the landing (D103/D104/D558). A branch a merged PR supersedes (its body's ``Supersedes: <branch>`` line,
D217) or whose every patch is already on the trunk is landed too, and the task PR's own
``Supersedes:`` lines name candidates.
NEVER closed or deleted: a named PR whose content is NOT on integration (said on the
task PR as ``named but not folded`` with its door), a rescue branch (D533), a long-lived (non-ephemeral) head (its PR
is closed, the branch stays). A cleanup that fails never undoes the merge: it is said on the task PR and in the
landing's log, and the serve sweep (:func:`dev_lab.dev._branch_sweep.sweep`), which judges folds the same way,
retries it.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev._branch_supersede import push_verdict, superseded, supersedes_list
from dev_lab.dev._branch_sweep import RESCUE, Judge, closed_listing, fold_list, pr_holds
from dev_lab.dev.branchdelete import DELETED_EVENT, origin_branches, push_delete
from dev_lab.dev.checkout import ancestry
from dev_lab.dev.deletejudge import ORIGIN
from dev_lab.dev.forgepulls import Marker, comment_upsert, pr_list
from dev_lab.dev.taskhead import task_of
from dev_lab.dev.taskledger import PREFIX, slug_on

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client, PullRequest
    from dev_lab.dev.lanepolicy import Policy

__all__ = ['EVENT', 'clean_after_landing', 'clean_folds']

#: The ``event`` of the one structured line a landing's cleanup writes.
EVENT: Final = 'lab_commons.forge.landing-folds'


def clean_folds(
    root: Path,
    client: Client,
    task: PullRequest,
    *,
    policy: Policy,
    landed_as: str,
    ephemeral: Callable[[str], bool],
    session: str,
    say: Callable[[str], None],
    push: Callable[[Path, str, str], str] = push_delete,
) -> list[str]:
    """Close and delete what landed *task* folds, judged on *root*'s fetched origin refs; the failures said.

    *landed_as* is the integration commit holding the landing; *ephemeral* says which heads may be deleted.
    """
    opened = {pr.head: pr for pr in pr_list(client)}
    listed = closed_listing(client, opened)
    refused, merged_heads = listed.refused, listed.merged_heads
    named = fold_list(task.body)
    slug = slug_on(task.head)
    numbered = {pr.number: pr.head for pr in opened.values()} | {n: h for h, n in refused.items()}
    candidates = {head for number, head in numbered.items() if number in named} | supersedes_list(task.body)
    own = f'{PREFIX}{slug}/' if slug else None
    on_origin = set(origin_branches(root))
    candidates |= {name for name in on_origin if own and name.startswith(own)}
    candidates -= {policy.integration, policy.trunk}
    folds = dict.fromkeys(candidates - {task.head}, task.number)
    tips = ancestry(root, tuple(f'{ORIGIN}{name}' for name in (policy.integration, policy.trunk)))
    judge = Judge(
        root,
        policy,
        opened,
        refused,
        merged_heads,
        tips,
        {},
        lambda: 0.0,
        None,
        folds,
        listed.merges,
        listed.noted,
    )
    unnamed = sorted(n for n in named if n not in numbered)
    failed: list[str] = [f'#{n}: named on the Folds line but no open or refused PR has that number' for n in unnamed]
    closed: list[str] = []
    deleted: list[str] = []
    text = f'folded into #{task.number} (landed as {landed_as[:12]})'
    for name in sorted(candidates & on_origin):
        _kind, line, found = superseded(root, name, listed.superseded, opened) or judge.verdict(name)
        if found is None:
            if RESCUE in name.lower():
                say(line)
            elif name != task.head:
                failed.append(
                    f'{name}: named but not folded -- {line.strip()}. Door: merge it into {task.head} and push '
                    f'(the next landing folds it); when a landed re-land replaced it, a line "Supersedes: {name}" '
                    f'in that merged PR body (D217); or close its PR by its own decision'
                )
            continue
        if why := pr_holds(root, client, opened, found, tip=landed_as, session=session, say=say, text=text):
            failed.append(f'{name}: not closed -- {why}')
            continue
        closed += [name] if name in opened else []
        if task_of(name) is not None:
            say(f'{name}: kept -- a task integration head outlives its landing (D103/D558)')
            continue
        if not ephemeral(name):
            say(f'{name}: kept -- a long-lived branch, never deleted by a landing')
            continue
        if why := push_verdict(root, found, push):
            failed.append(f'{name}: the delete failed: {why}. The serve sweep retries it')
            continue
        say(json.dumps({'event': DELETED_EVENT, 'ref': name, 'sha': found.sha, 'container': found.container}))
        deleted.append(name)
    record = {'event': EVENT, 'pr': task.number, 'landed_as': landed_as, 'closed': closed, 'deleted': deleted}
    say(json.dumps(record | {'failed': failed, 'session': session or None}))
    if closed or deleted or failed:
        _report(client, task.number, landed_as, closed=closed, deleted=deleted, failed=failed)
    return failed


def _report(
    client: Client, number: int, landed_as: str, *, closed: list[str], deleted: list[str], failed: list[str]
) -> None:
    lines = [f'landing {landed_as[:12]} cleaned its folds:']
    lines += [f'- closed {name}' for name in closed] + [f'- deleted {name}' for name in deleted]
    lines += [f'- NOT cleaned: {why}' for why in failed]
    comment_upsert(client, number, kind=Marker.FOLDS, key=landed_as, text='\n'.join(lines))


def clean_after_landing(
    root: Path,
    client: Client,
    number: int,
    *,
    policy: Policy,
    landed_as: str,
    ephemeral: Callable[[str], bool],
    session: str,
    say: Callable[[str], None],
    fetch: Callable[[Path], None],
    push: Callable[[Path, str, str], str] = push_delete,
) -> str:
    """The landing's step after its merge: :func:`clean_folds` of PR *number*; one line for the landing's log.

    *landed_as* empty: the PR's own merge commit, read from the forge.

    NEVER raises: whatever fails is said in that line and on the PR (best effort), and the merge stands.
    """
    try:
        fetch(root)
        task = client.pr_view(number)
        landed_as = landed_as or task.merge_sha or task.head_sha
        failed = clean_folds(
            root, client, task, policy=policy, landed_as=landed_as, ephemeral=ephemeral, session=session, say=say,
            push=push,
        )  # fmt: skip
    except Exception as error:  # noqa: BLE001 -- any cause is the cleanup's, never the merge's
        cause = f'folds NOT cleaned -- {type(error).__name__}: {error}; the merge stands and the serve sweep retries'
        try:
            comment_upsert(client, number, kind=Marker.FOLDS, key=landed_as, text=cause)
        except Exception as unposted:  # noqa: BLE001 -- the line returned already says it
            cause += f' (not said on the PR: {unposted})'
        return cause
    return f'folds cleaned ({len(failed)} not cleaned, said on the PR)' if failed else 'folds cleaned'


__provenance__ = ('original',)
