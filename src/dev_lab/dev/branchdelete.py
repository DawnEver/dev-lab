"""LOSSLESS-DELETE and LANDED-BRANCHES-SWEPT: a branch is deleted only when its content is held elsewhere.

The command line is :mod:`dev_lab.dev.branchprune` (``delete``, ``sweep``); the idle-age prune is there too.

AN AGENT'S DELETION IS LOSSLESS-DELETE (user ruling 2026-10-21): never a raw push (``PUSH-REMOTE-DELETE``), only
:data:`DOOR`, which after a fresh fetch deletes a branch only when every commit on it is on integration or on
another live origin branch or open PR head (:func:`dev_lab.dev.deletejudge.judge` names that container) or, by
CONTENT, when no file its own commits wrote differs on integration, generated files aside -- a branch of forge sync
merges holds no work -- and otherwise refuses naming the commits and the files carrying unlanded content. The SAME
judgment runs at pre-push on every delete a push carries, however it was spelled (:mod:`dev_lab.dev.pushdelete`),
and this door's own push passes it there. A refused branch is told the two doors MERGE-OR-DELETE leaves (user
ruling D22, 2026-11-17: "no tags -- either merge or delete"): MERGE what is still wanted, or show the user what
dropping it discards and, on their words, :func:`discard` it (:data:`MERGE_OR_DISCARD`). Never a content-neutral
merge (``git merge -s ours``, dev-lab #611): it made commits ancestors while their content was lost, and the judge
now refuses a branch only such a merge holds (:func:`dev_lab.dev.deletejudge.discarded`). No tag holds a branch.
The delete is a lease on the judged sha through the network door, recorded as one
:data:`DELETED_EVENT` line and a ``pruned`` alarm naming the ``Lab-Session`` and the container.

LANDED-BRANCHES-SWEPT (user ruling 2026-10-29: "after a merge, clean up every branch it now includes -- as a
mechanism, in every repo"): :mod:`~dev_lab.dev._branch_sweep` judges EVERY undeclared origin branch, with no
grace, by one question -- does integration (or the trunk) now contain it? By ancestry, else by CONTENT
(:func:`landed`, built on the judge LOSSLESS-DELETE uses: a squash-landed or forge-synced branch carries other
shas). A landed open PR is
closed (:func:`dev_lab.dev.prlanded.close_pr`), then its branch is lease-deleted; anything else is kept and said
with its reason. ``--local`` then reclaims the clean landed worktrees and deletes the landed local branches
(:func:`dev_lab.dev.branchset.apply_local`, then the content judge for those checked out nowhere). It runs
wherever integration moves: the forge's repo-wide serve pass (``serve_sweep``) and the GitHub job a push to
integration runs (``ci_base.toml``); on a workstation, :mod:`dev_lab.dev.reclaimrun` reclaims the local half.

THE USER'S ORDER TO DROP A BRANCH is :func:`discard` (``branchprune discard <branch> --approved "<the user's
words>"``, 2026-11-24, and dev-lab #611): an unlanded branch the user approves dropping -- including a private second
root no merge may publish -- is deleted WITHOUT landing, only with the user's words, never integration, the trunk
or an open PR head. Its push passes the pre-push row by a grant naming that branch at that sha
(:func:`dev_lab.dev.deletejudge.grant`); it is recorded as one :data:`DISCARDED_EVENT` line and a ``pruned`` alarm
naming the sha and the words. No bundle or backup is kept (R2). A lossy refusal whose own commits carry a root of
their own names this door (:func:`second_root`).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

import lab_commons.launch as _door

from dev_lab.dev.branchlocal import main, reclaim_gone
from dev_lab.dev.branchset import checked_out, declared_branchset
from dev_lab.dev.checkout import git_out
from dev_lab.dev.deletejudge import (
    NOTHING_LANDED,
    ORIGIN,
    Verdict,
    grant,
    judge,
    patch_landed,
    unlanded,
    wrote_nothing,
)
from dev_lab.dev.forge import _GIT
from dev_lab.dev.forgealarm import PRUNED, Alarm, sound
from dev_lab.dev.forgepulls import pr_list
from dev_lab.dev.lanepolicy import Policy, load_policy
from dev_lab.dev.netverb import Report, run_network_verb

if TYPE_CHECKING:
    from dev_lab.dev.forgework import Client

__all__ = [
    'DELETED_EVENT',
    'DISCARDED_EVENT',
    'DISCARD_DOOR',
    'DOOR',
    'MERGE_OR_DISCARD',
    'TASK_HEAD_DOORS',
    'UNAPPROVED',
    'TaskBranches',
    'delete',
    'delete_landed',
    'delete_task',
    'discard',
    'landed',
    'ls_remote_heads',
    'push_verdict',
    'second_root',
]

#: The ``event`` of the one structured line each LOSSLESS-DELETE writes.
DELETED_EVENT: Final = 'lab_commons.forge.branch-delete'
#: The door an agent deletes a remote branch through (PUSH-REMOTE-DELETE's remedy names it).
DOOR: Final = 'python -m dev_lab.dev.branchprune delete <branch>...'
#: The ``event`` of the one structured line each approved discard writes (ref, sha, the user's words).
DISCARDED_EVENT: Final = 'lab_commons.forge.branch-discard'
#: The door for the user's order to drop a branch unlanded.
DISCARD_DOOR: Final = 'python -m dev_lab.dev.branchprune discard {branch} --approved "<the user\'s words>"'
#: The refusal of a discard without the user's words.
UNAPPROVED: Final = (
    '[branchprune] discard: --approved "<the user words>" is required: it drops commits held nowhere else, '
    'so only the user orders it'
)
#: What a LOSSY refusal adds: the two doors MERGE-OR-DELETE leaves (D22, no tags). Never a content-neutral merge
#: (dev-lab #611): ``git merge -s ours`` makes the commits ancestors, so every ancestry check reads them landed, and
#: their content is lost; the user approves what a discard drops, or the branch is left alone.
MERGE_OR_DISCARD: Final = (
    'MERGE-OR-DELETE (D22, no tags): MERGE what is still wanted through a PR; or show the user what dropping it '
    'discards and, only on their words, ' + DISCARD_DOOR + '; else leave it. Never `git merge -s ours`: it keeps '
    'the commits as ancestors and loses their content'
)


def second_root(verdict: Verdict) -> str:
    """The discard door, when *verdict*'s own commits carry a root of their own; else ``''``."""
    if not verdict.roots:
        return ''
    shown = ', '.join(one[:12] for one in verdict.roots)
    return (
        f'; it carries a root of its own ({shown}): a merge would publish that history into the '
        f"mainline, so on the user's order to drop it: {DISCARD_DOOR.format(branch=verdict.branch)}"
    )


def push_delete(root: Path, branch: str, sha: str) -> str:
    """Delete origin's *branch* if still at *sha* (a lease), through the network door; ``''``, or why not.

    The push runs the pre-push ``lossless-delete`` row, which judges the delete again (:mod:`dev_lab.dev.pushdelete`).
    """
    report = run_network_verb(
        [_GIT, 'push', f'--force-with-lease=refs/heads/{branch}:{sha}', 'origin', '--delete', f'refs/heads/{branch}'],
        cwd=root,
        timeout=300,
    )
    return '' if report.ok else report.remedy


def push_verdict(root: Path, found: Verdict, push: Callable[[Path, str, str], str]) -> str:
    """*push* the delete of judged *found*; a branch superseded by a merged re-land (D217) under a one-shot grant."""
    if not found.superseded:
        return push(root, found.branch, found.sha)
    with grant(root, found.branch, found.sha):
        return push(root, found.branch, found.sha)


def delete(
    root: Path,
    branches: Sequence[str],
    *,
    client: Client,
    session: str,
    fetch: Callable[[Path], None],
    say: Callable[[str], None],
    push: Callable[[Path, str, str], str] = push_delete,
    alarm: Callable[[Alarm], object] = sound,
) -> int:
    """LOSSLESS-DELETE each of *branches* after a fresh fetch; 0 when every one was deleted, else 1.

    A branch refused for commits on it alone is told its two doors (:data:`MERGE_OR_DISCARD`); nothing deletes it.
    """
    fetch(root)
    policy = load_policy(root)
    heads = {pr.head: pr.number for pr in pr_list(client)}
    failed = 0
    for branch in branches:
        tip = (git_out(root, 'rev-parse', '--verify', '--quiet', f'{ORIGIN}{branch}^{{commit}}') or '').strip()
        if not tip and (gone := reclaim_gone(root, branch, policy.integration, say)) is not None:
            failed += not gone
            continue
        found = judge(root, policy, branch, tip, open_heads=heads)
        why = found.refused or push(root, branch, found.sha)
        if why:
            doors = f'. {MERGE_OR_DISCARD.format(branch=branch)}{second_root(found)}' if found.lost else ''
            say(why + doors if found.refused else f'{branch}: the delete failed: {why}')
            failed += 1
            continue
        record = {'event': DELETED_EVENT, 'ref': branch, 'sha': found.sha, 'container': found.container}
        say(json.dumps(record | {'session': session or None}))
        body = f'{branch} at {found.sha[:12]}, held by {found.container}; by session {session or "none"}'
        alarm(Alarm(PRUNED, client.forge.repo, f'{branch} deleted (lossless)', body))
        say(f'{branch}: deleted at {found.sha[:12]} -- held by {found.container}')
    return 1 if failed else 0


#: How many branches one atomic delete push carries.
BATCH_CHUNK: Final = 100
#: The door that retries the branches whose lease failed (one at a time, judged again after a fresh fetch).
RETRY_DOOR: Final = 'python -m dev_lab.dev.branchprune delete {branches}'
#: A branch name holding this word carries salvaged work (D533): never deleted here.
_RESCUE: Final = 'rescue'
#: git's porcelain summary of a ref an atomic push refused only because another ref of the push failed.
_ATOMIC_ONLY: Final = 'atomic push failed'
#: A ``push --porcelain`` ref line: flag, ``from:to``, summary.
_PORCELAIN_FIELDS: Final = 3


def ls_remote_heads(root: Path) -> dict[str, str]:
    """``{branch: tip}`` of every origin head, read live in ONE ``ls-remote --heads`` (never the tracking refs).

    Raises:
        OSError: the forge did not answer; its diagnosis is the message.

    """
    report = run_network_verb([_GIT, 'ls-remote', '--heads', 'origin'], cwd=root, timeout=300)
    if not report.ok:
        msg = f'ls-remote origin failed: {report.remedy}'
        raise OSError(msg)
    rows = (line.split('\t') for line in report.attempts[-1].output.splitlines() if '\trefs/heads/' in line)
    return {ref.strip().removeprefix('refs/heads/'): sha.strip() for sha, ref in rows}


def _missing(root: Path, shas: Sequence[str]) -> set[str]:
    """The commits of *shas* this clone does not hold, read in one ``cat-file --batch-check``."""
    done = _door.run(
        [_GIT, 'cat-file', '--batch-check'], cwd=root, input='\n'.join(shas) + '\n', capture_output=True,
        text=True, encoding='utf-8', check=False, timeout=300,
    )  # fmt: skip
    out = done.stdout if done.returncode == 0 else ''
    return {line.split()[0] for line in out.splitlines() if line.endswith(' missing')}


def _rejected(report: Report) -> dict[str, str]:
    """``{branch: cause}`` of every ref a ``push --porcelain`` refused for a cause of its own."""
    out = report.attempts[-1].output if report.attempts else ''
    causes: dict[str, str] = {}
    for line in out.splitlines():
        parts = line.split('\t')
        if len(parts) >= _PORCELAIN_FIELDS and parts[0] == '!' and _ATOMIC_ONLY not in parts[2]:
            causes[parts[1].rpartition(':')[2].removeprefix('refs/heads/')] = parts[2].strip()
    return causes


def delete_landed(
    root: Path,
    *,
    client: Client,
    session: str,
    say: Callable[[str], None],
    chunk: int = BATCH_CHUNK,
    remote_heads: Callable[[Path], dict[str, str]] = ls_remote_heads,
    network: Callable[..., Report] = run_network_verb,
) -> int:
    """Delete EVERY landed undeclared origin branch in chunked atomic pushes; 0 unless a lease or push failed.

    ONE ``ls-remote`` gives each tip (the lease is that live sha, never a stale tracking ref); a tip this clone lacks
    is fetched by its ref; each tip is then judged LOCALLY an ancestor of integration or the trunk at their live
    tips. The landed ones go *chunk* at a time in ``push --atomic --force-with-lease=refs/heads/b:<sha> ...``; a
    chunk a lease refused is retried once without the refused refs, each of which is named with git's cause and
    :data:`RETRY_DOOR`. Declared branches, open PR heads and rescue branches are never touched.
    """
    policy = load_policy(root)
    tips = remote_heads(root)
    holders = [tips[name] for name in (policy.integration, policy.trunk) if name in tips]
    keep = declared_branchset(root).declared | {policy.integration, policy.trunk}
    opened = {pr.head for pr in pr_list(client)}
    wanted = {n: sha for n, sha in tips.items() if n not in keep and n not in opened and _RESCUE not in n.lower()}
    absent = _missing(root, [*holders, *wanted.values()])
    if absent:
        names = [n for n, sha in tips.items() if sha in absent]
        specs = [f'+refs/heads/{n}:refs/remotes/origin/{n}' for n in names]
        report = network([_GIT, 'fetch', '--no-tags', 'origin', *specs], cwd=root, timeout=600)
        if not report.ok:
            say(f'[branchprune] fetching {len(names)} unseen tip(s) failed: {report.remedy}')
    landed_now = {
        n: sha
        for n, sha in sorted(wanted.items())
        if any(git_out(root, 'merge-base', '--is-ancestor', sha, h) is not None for h in holders)
    }
    say(f'[branchprune] {len(landed_now)} landed of {len(wanted)} undeclared origin branch(es); deleting')
    failed: dict[str, str] = {}
    names = list(landed_now)
    for at in range(0, len(names), max(chunk, 1)):
        batch = names[at : at + max(chunk, 1)]
        for _ in range(2):
            leases = [f'--force-with-lease=refs/heads/{n}:{landed_now[n]}' for n in batch]
            argv = [_GIT, 'push', '--atomic', '--porcelain', 'origin', *leases, *(f':refs/heads/{n}' for n in batch)]
            report = network(argv, cwd=root, timeout=900)
            if report.ok:
                for n in batch:
                    record = {'event': DELETED_EVENT, 'ref': n, 'sha': landed_now[n], 'container': policy.integration}
                    say(json.dumps(record | {'session': session or None}))
                    say(f'deleted  origin  {n}  ({landed_now[n][:10]}, held by {policy.integration} or {policy.trunk})')
                break
            own = _rejected(report) or dict.fromkeys(batch, report.remedy)
            failed |= {n: why for n, why in own.items() if n in batch}
            batch = [n for n in batch if n not in failed]
            if not batch:
                break
        else:
            failed |= dict.fromkeys(batch, 'the atomic push failed twice')
    for n, why in sorted(failed.items()):
        say(f'FAILED   origin  {n}  (lease at {landed_now.get(n, "?")[:10]}: {why})')
    if failed:
        say(f'retry just those: {RETRY_DOOR.format(branches=" ".join(sorted(failed)))}')
    kept = len(wanted) - len(landed_now)
    say(f'summary  origin deleted {len(landed_now) - len(failed)}, failed {len(failed)}, kept {kept}')
    return 1 if failed else 0


def discard(
    root: Path,
    branches: Sequence[str],
    *,
    approved: str,
    client: Client,
    session: str,
    fetch: Callable[[Path], None],
    say: Callable[[str], None],
    push: Callable[[Path, str, str], str] = push_delete,
    alarm: Callable[[Alarm], object] = sound,
) -> int:
    """Delete each of *branches* from origin WITHOUT landing it, on the user's *approved* words.

    0 when every one went, 1 when one was kept, 2 with no words. Integration, the trunk and an open PR head are
    never discarded (the judgment's own refusal). The push is a lease on the fetched tip, passing the pre-push row
    by a one-shot grant for that branch at that sha.
    """
    words = ' '.join(approved.split())
    if not words:
        say(UNAPPROVED)
        return 2
    fetch(root)
    policy = load_policy(root)
    heads = {pr.head: pr.number for pr in pr_list(client)}
    failed = 0
    for branch in branches:
        tip = (git_out(root, 'rev-parse', '--verify', '--quiet', f'{ORIGIN}{branch}^{{commit}}') or '').strip()
        found = judge(root, policy, branch, tip, open_heads=heads)
        if found.refused and not found.lost:
            say(found.refused)
            failed += 1
            continue
        with grant(root, branch, found.sha):
            why = push(root, branch, found.sha)
        if why:
            say(f'{branch}: the discard failed: {why}')
            failed += 1
            continue
        record = {'event': DISCARDED_EVENT, 'ref': branch, 'sha': found.sha, 'approved': words}
        say(json.dumps(record | {'session': session or None}))
        body = f'{branch} at {found.sha}, discarded unlanded; approved: "{words}"; by session {session or "none"}'
        alarm(Alarm(PRUNED, client.forge.repo, f'{branch} discarded (approved)', body))
        say(f'{branch}: discarded at {found.sha[:12]} -- approved: "{words}"')
    return 1 if failed else 0


#: Why the sweep keeps a branch: content integration lacks.
NOT_LANDED: Final = '{branch}: kept -- {count} commit(s) not on {integration}, with unlanded content in: {files}'


def landed(root: Path, policy: Policy, ref: str) -> Verdict:
    """Whether *ref* (a full ref name) is contained in origin's integration or trunk: by ancestry, else by content.

    The content judge is :func:`~dev_lab.dev.deletejudge.unlanded` against integration -- every file *ref*'s own
    commits wrote must be identical there -- so a squash-landed or forge-synced branch is landed under other
    shas, and one unlanded line keeps it. No other branch is a holder: that is LOSSLESS-DELETE's wider
    question (:func:`~dev_lab.dev.deletejudge.judge`); the sweep asks only whether integration now includes the branch.

    NO FILE IS EXEMPT HERE, generated ones included: "landed" closes an open PR, and a commit that only relocks
    ``uv.lock`` is work integration lacks (acme-consumer PR #439 was closed and its branch deleted so, 2026-11-02).
    """
    branch = ref.removeprefix(ORIGIN).removeprefix('refs/heads/')
    sha = (git_out(root, 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}') or '').strip()
    names = (policy.integration, policy.trunk)
    holders = [name for name in names if git_out(root, 'rev-parse', '--verify', '--quiet', f'{ORIGIN}{name}')]
    if not sha or policy.integration not in holders:
        return Verdict(branch, sha, refused=f'{branch}: kept -- it or origin/{policy.integration} is unreadable')
    for name in holders:
        if git_out(root, 'merge-base', '--is-ancestor', sha, f'{ORIGIN}{name}') is not None:
            return Verdict(branch, sha, container=name)
    if wrote_nothing(root, sha, holders):
        lost = (git_out(root, 'rev-list', sha, '--not', *(f'{ORIGIN}{name}' for name in holders)) or '').split()
        return Verdict(branch, sha, lost=tuple(lost), refused=NOTHING_LANDED.format(branch=branch))
    files = unlanded(root, sha, holders, policy.integration, exempt=frozenset())
    if not files:
        return Verdict(branch, sha, container=f'{policy.integration} (by content: no content it lacks)')
    if patches := patch_landed(root, sha, holders):
        return Verdict(branch, sha, container=patches)
    lost = (git_out(root, 'rev-list', sha, '--not', *(f'{ORIGIN}{name}' for name in holders)) or '').split()
    refused = NOT_LANDED.format(branch=branch, count=len(lost), integration=policy.integration, files=', '.join(files))
    return Verdict(branch, sha, lost=tuple(lost), refused=refused)


def delete_task(
    root: Path,
    slug: str,
    *,
    client: Client,
    session: str,
    fetch: Callable[[Path], None],
    say: Callable[[str], None],
    push: Callable[[Path, str, str], str] = push_delete,
    alarm: Callable[[Alarm], object] = sound,
) -> int:
    """LOSSLESS-DELETE every ``pr/<slug>/*`` head on origin: a closed task prunes its branches (user ruling D25).

    Each head goes through :func:`delete`, so one with an open PR or unlanded content is kept and said by name;
    0 when every head went (or none existed), else 1. Never approved: a closed task's refusals are the user's.
    """
    if not slug or any(c in slug for c in '/*?[\\ '):
        msg = f'{slug!r} is not a task slug (one path segment, no glob characters)'
        raise ValueError(msg)
    fetch(root)
    heads = [name for name in origin_branches(root) if name.startswith(f'pr/{slug}/')]
    if not heads:
        say(f'task {slug}: no pr/{slug}/* head on origin')
        return 0
    code = delete(root, heads, client=client, session=session, fetch=lambda _r: None, say=say, push=push, alarm=alarm)
    kept = [name for name in heads if git_out(root, 'rev-parse', '--verify', '--quiet', f'{ORIGIN}{name}')]
    say(
        f'task {slug}: {len(heads) - len(kept)} of {len(heads)} head(s) pruned'
        + (f'; kept: {", ".join(kept)}' if kept else '')
    )
    return code


#: The doors an unmerged ``pr/<slug>/*`` head that blocks ``task close`` is told (user ruling 2026-11-24).
TASK_HEAD_DOORS: Final = (
    'Door: MERGE each through a PR; or discard it -- a local one: python -m dev_lab.dev.branchset --discard <branch> '
    '--approved "<the user\'s words>"; an origin one: show the user what it discards, then '
    'on their words python -m dev_lab.dev.branchprune discard <branch> --approved "<the user\'s words>"; a landed one: '
    '{door}'
)


def _task_refs(root: Path, slug: str) -> list[str]:
    """Every ``pr/<slug>/*`` head of *root*: local (``refs/heads/``) and origin's (``refs/remotes/origin/``)."""
    if not slug or any(c in slug for c in '/*?[\\ '):
        msg = f'{slug!r} is not a task slug (one path segment, no glob characters)'
        raise ValueError(msg)
    listed = git_out(root, 'for-each-ref', '--format=%(refname)', f'refs/heads/pr/{slug}/', f'{ORIGIN}pr/{slug}/')
    if listed is None:
        msg = f'git could not list the branches of {root}; the task branches were not judged'
        raise OSError(msg)
    return sorted(listed.split())


@dataclass(frozen=True)
class TaskBranches:
    """A task's ``pr/<slug>/*`` heads in one checkout, local and on origin: judged before a close, pruned after it.

    ``task close`` (user ruling 2026-11-24) refuses while :meth:`unmerged` names any head, and once closed runs
    :meth:`prune`: origin's heads through :func:`delete_task` (LOSSLESS-DELETE), the local ones by a pinned
    ``update-ref -d`` when :func:`landed` and checked out nowhere.
    """

    root: Path
    client: Client
    session: str
    fetch: Callable[[Path], None]
    push: Callable[[Path, str, str], str] = push_delete
    alarm: Callable[[Alarm], object] = field(default=sound)

    def unmerged(self, slug: str) -> list[str]:
        """After a fresh fetch, one line per ``pr/<slug>/*`` head integration does not contain; ``[]`` when none."""
        self.fetch(self.root)
        refs = _task_refs(self.root, slug)
        if not refs:
            return []
        policy = load_policy(self.root)
        return [found.refused for ref in refs if (found := landed(self.root, policy, ref)).refused]

    def prune(self, slug: str) -> list[str]:
        """Delete every merged ``pr/<slug>/*`` head, origin's then the local ones; the lines said."""
        said: list[str] = []
        delete_task(self.root, slug, client=self.client, session=self.session, fetch=self.fetch, say=said.append,
                    push=self.push, alarm=self.alarm)  # fmt: skip
        policy, busy = load_policy(self.root), checked_out(self.root)
        for ref in _task_refs(self.root, slug):
            if not ref.startswith('refs/heads/'):
                continue
            name = ref.removeprefix('refs/heads/')
            found = landed(self.root, policy, ref)
            if found.refused or name in busy:
                said.append(f'kept     local   {found.refused or f"{name}: checked out in a worktree"}')
                continue
            done = 'deleted ' if git_out(self.root, 'update-ref', '-d', ref, found.sha) is not None else 'FAILED  '
            said.append(f'{done} local   {name}  ({found.sha[:10]}, held by {found.container})')
        return said


def origin_branches(root: Path) -> list[str]:
    listed = git_out(root, 'for-each-ref', '--format=%(refname)', ORIGIN)
    if listed is None:
        msg = f'git could not list the origin refs of {root}; nothing was swept'
        raise OSError(msg)
    return sorted(ref.removeprefix(ORIGIN) for ref in listed.split())


if __name__ == '__main__':
    raise SystemExit(main())
