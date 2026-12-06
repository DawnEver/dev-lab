"""The landed-branch sweep: every undeclared branch integration now contains is deleted, origin then local.

Split from :mod:`dev_lab.dev.branchdelete` along its seam: that module judges and deletes NAMED branches
(LOSSLESS-DELETE), this one walks every branch of a checkout through the same judge.

Origin's branches are judged ONE AT A TIME and each verdict is said at once (measured 2026-12-06, v1: 924 origin
branches; the ancestry of every tip is one batched read, :func:`dev_lab.dev.checkout.ancestry`). A run is bounded by
a time budget, past which every branch not yet judged is said ``deferred`` and the next run takes it. Never deleted,
whatever its content: the head of an open PR, the head of a PR CLOSED UNMERGED (a refusal is a decision, never
cleaned away) -- unless its task's ``pr/<slug>/integration`` PR MERGED and its content is all on integration (it was
folded into the task PR that landed) -- and a rescue branch (:data:`RESCUE`). A run begins where the last one's
budget stopped (a cursor in the git common dir), so a repository larger than one budget is still covered in turn.
An unmerged branch idle past :data:`STALE_AFTER_S` with no open PR is LISTED ``stale`` with its owning task and seat
-- never deleted: only the user's discard door drops unlanded work. The last line counts every class.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev.backgroundrun import held
from dev_lab.dev.branchdelete import DELETED_EVENT, landed, origin_branches, push_delete
from dev_lab.dev.branchset import BranchSetNotDeclared, apply_local, checked_out, declared_branchset
from dev_lab.dev.checkout import Ancestry, ancestry, git_out
from dev_lab.dev.deletejudge import ORIGIN, Verdict
from dev_lab.dev.forgealarm import PRUNED, Alarm, sound
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete, open_pr_on, pr_list
from dev_lab.dev.lanepolicy import Policy, load_policy
from dev_lab.dev.prlanded import close_pr
from dev_lab.dev.taskledger import INTEGRATION_FEATURE, PREFIX, slug_on

if TYPE_CHECKING:
    from dev_lab.dev._forge_records import PullRequest
    from dev_lab.dev.forgework import Client

__all__ = [
    'RESCUE',
    'STALE_AFTER_S',
    'SWEEP_BUDGET_S',
    'Judge',
    'closed_listing',
    'fold_list',
    'owner_of',
    'pr_holds',
    'serve_sweep',
    'sweep',
]

#: How long an unmerged origin branch sits without a push before it is listed STALE (never deleted).
_DAY_S: Final = 24 * 3600.0
STALE_AFTER_S: Final = 7 * _DAY_S
#: The sweep's time budget when a caller names none: past it, every branch not yet judged is ``deferred``.
SWEEP_BUDGET_S: Final = 600.0
#: A branch whose name holds this word carries salvaged work (D533): never swept, whatever its content.
RESCUE: Final = 'rescue'
#: A task PR's fold list: a body line ``Folds: #12, #34`` naming the PRs its branch took in (D558).
_FOLDS: Final = re.compile(r'^\s*folds\b:?(?P<named>.*)$', re.IGNORECASE | re.MULTILINE)


def fold_list(body: str) -> frozenset[int]:
    """The PR numbers a task PR's *body* names on its ``Folds:`` lines (none: the empty set)."""
    return frozenset(int(n) for line in _FOLDS.finditer(body or '') for n in re.findall(r'#(\d+)', line['named']))


def owner_of(branch: str) -> str:
    """``task <slug>, seat <seat>`` of a ``pr/<slug>/<feature>`` head (its TASK.md's seat), else ``''``."""
    slug = slug_on(branch)
    if slug is None:
        return ''
    try:
        from dev_lab.dev import taskjournal  # noqa: PLC0415 -- the ledger is read only when a stale head names a task
        from dev_lab.dev.taskledger import ledger  # noqa: PLC0415

        found = taskjournal.record(ledger() / slug, strict=False)
    except OSError, ValueError:
        found = None
    seat = found.fields.get('seat', '') if found is not None else ''
    return f'task {slug}, seat {seat or "unassigned"}'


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
    budget_s: float | None = SWEEP_BUDGET_S,
    dry_run: bool = False,
    clock: Callable[[], float] = time.time,
) -> int:
    """Delete every undeclared branch integration now contains; 0 unless a landed branch failed to delete.

    Origin first: a landed open PR is closed, then its branch is lease-deleted at the judged sha. With *local*,
    the local branches and clean landed worktrees follow. A kept branch is said with its reason, never a failure.
    *budget_s* bounds the origin judging; *dry_run* says ``would delete`` and touches nothing (no PR closed, no push).
    """
    fetch(root)
    policy = load_policy(root)
    keep = declared_branchset(root).declared | {policy.integration, policy.trunk, 'HEAD'}
    opened = {pr.head: pr for pr in pr_list(client)}
    refused_prs, merged_heads, folds = closed_listing(client, opened)
    tip = (git_out(root, 'rev-parse', f'{ORIGIN}{policy.integration}') or '').strip()
    tips = ancestry(root, tuple(f'{ORIGIN}{name}' for name in (policy.integration, policy.trunk)))
    deadline = None if budget_s is None else time.monotonic() + budget_s
    judge = Judge(root, policy, opened, refused_prs, merged_heads, tips, _push_times(root), clock, deadline, folds)
    deleted: list[Verdict] = []
    counts: dict[str, int] = {}

    def count(kind: str) -> None:
        counts[kind] = counts.get(kind, 0) + 1

    deferred: list[str] = []
    for name in _from_cursor(root, origin_branches(root)):
        if name in keep:
            continue
        kind, line, found = judge.verdict(name)
        if found is None:
            deferred += [name] if kind == 'deferred' else []
            say(line)
            count(kind)
            continue
        if dry_run:
            say(f'would delete origin  {name}  ({found.sha[:10]}, held by {found.container})')
            count('would delete')
            continue
        if why := pr_holds(root, client, opened, found, tip=tip, session=session, say=say):
            say(f'{name}: kept -- {why}')
            continue
        why = push(root, name, found.sha)
        if why:
            say(f'{name}: the delete failed: {why}')
            count('failed')
            continue
        record = {'event': DELETED_EVENT, 'ref': name, 'sha': found.sha, 'container': found.container}
        say(json.dumps(record | {'session': session or None}))
        deleted.append(found)
        count('deleted')
    _set_cursor(root, deferred, dry_run=dry_run)
    say('summary  origin ' + (', '.join(f'{kind} {n}' for kind, n in sorted(counts.items())) or 'none judged'))
    if deleted:
        body = '\n'.join(f'{one.branch} {one.sha[:12]} held by {one.container}' for one in deleted)
        alarm(Alarm(PRUNED, client.forge.repo, f'{len(deleted)} landed branch(es) deleted from origin', body))
    if local:
        _sweep_local(root, policy, keep, say)
    return 1 if counts.get('failed') else 0


def pr_holds(
    root: Path,
    client: Client,
    opened: Mapping[str, PullRequest],
    found: Verdict,
    *,
    tip: str,
    session: str,
    say: Callable[[str], None],
    text: str = '',
) -> str:
    """Why an open PR still holds landed *found*: its landed PR would not close, or one opened since; ``''``: none.

    *text* is the closing comment (:func:`~dev_lab.dev.prlanded.close_pr`'s own when empty).
    """
    name = found.branch
    if name in opened:
        pr = opened[name]
        return close_pr(root, client, pr, head=found.sha, merged_by=tip, session=session, say=say, text=text)
    if (holder := open_pr_on(client, name)) is not None:
        return f'open PR #{holder.number} has it as head since the listing'
    return ''


@dataclass(frozen=True)
class Judge:
    """What one sweep reads once -- the PR listings, the batched ancestry, the push clock -- to judge each branch.

    *folds* maps a head to the merged task PR whose fold list (:func:`fold_list`) names it.
    """

    root: Path
    policy: Policy
    opened: Mapping[str, object]
    refused_prs: Mapping[str, int]
    merged_heads: Mapping[str, int]
    tips: Ancestry | None
    pushed: Mapping[str, float]
    clock: Callable[[], float]
    deadline: float | None
    folds: Mapping[str, int] = field(default_factory=dict[str, int])

    def _landed(self, name: str) -> Verdict:
        """The batched ancestry answer when a holder contains the tip, else the content judge."""
        ref = f'{ORIGIN}{name}'
        sha = self.tips.commits.get(ref, '') if self.tips is not None else ''
        if self.tips is not None and sha and self.tips.held_ref(ref):
            return Verdict(name, sha, container=self.policy.integration)
        return landed(self.root, self.policy, ref)

    def verdict(self, name: str) -> tuple[str, str, Verdict | None]:
        """``(kind, line, None)``: the branch stays (deferred, kept, stale); ``('landed', '', verdict)``: it goes."""
        if self.deadline is not None and time.monotonic() > self.deadline:
            return 'deferred', f'deferred origin  {name}  (time budget reached; the next run takes it)', None
        refused = self.refused_prs.get(name) if name not in self.opened else None
        folded = self.folds.get(name) or (
            self.merged_heads.get(f'{PREFIX}{slug}/{INTEGRATION_FEATURE}') if (slug := slug_on(name)) else None
        )
        if why := _unjudged(name, refused, folded):
            return 'kept', f'kept     origin  {name}  ({why})', None
        found = self._landed(name)
        if not found.refused:
            if refused is not None:
                found = Verdict(name, found.sha, container=f'{found.container}; folded into merged task PR #{folded}')
            return 'landed', '', found
        if refused is not None:
            return (
                'kept',
                f'kept     origin  {name}  (its PR #{refused} was closed unmerged; not all on integration)',
                None,
            )
        age = self.clock() - self.pushed.get(name, self.clock())
        if name in self.opened or age <= STALE_AFTER_S:
            return 'kept', found.refused, None
        owner = owner_of(name) or 'no task named'
        return (
            'stale',
            f'stale    origin  {name}  ({owner}; no push for {age / _DAY_S:.0f} d, unmerged, no open PR)',
            None,
        )


def _unjudged(name: str, refused: int | None, folded: int | None) -> str:
    """Why *name* stays whatever its content: a rescue branch, or a PR closed unmerged no merged task PR folds."""
    if RESCUE in name.lower():
        return 'a rescue branch (D533): dropped only by the user discard door'
    if refused is not None and folded is None:
        return f'its PR #{refused} was closed unmerged and no merged task PR folds it: a refusal stays'
    return ''


def closed_listing(
    client: Client, opened: Mapping[str, PullRequest]
) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """From ONE closed listing, three ``{head: number}`` maps: refused, merged, and folded.

    Refused: whose latest PR closed UNMERGED (no open PR); merged: of MERGED PRs; folded: every PR a MERGED PR's
    fold list names (:func:`fold_list`), mapped to that merged PR.
    """
    latest: dict[str, tuple[int, bool]] = {}
    merged_heads: dict[str, int] = {}
    closed = pr_list(client, state='closed')
    heads = {pr.number: pr.head for pr in (*opened.values(), *closed)}
    folds = {heads[n]: pr.number for pr in closed if pr.merged for n in fold_list(pr.body) if n in heads}
    for pr in closed:
        if pr.number > latest.get(pr.head, (0, False))[0]:
            latest[pr.head] = (pr.number, pr.merged)
        if pr.merged:
            merged_heads[pr.head] = max(pr.number, merged_heads.get(pr.head, 0))
    refused = {head: number for head, (number, merged) in latest.items() if not merged and head not in opened}
    return refused, merged_heads, folds


def _cursor_path(root: Path) -> Path | None:
    common = (git_out(root, 'rev-parse', '--path-format=absolute', '--git-common-dir') or '').strip()
    return Path(common) / 'dev_lab' / 'sweep-cursor' if common else None


def _from_cursor(root: Path, names: list[str]) -> list[str]:
    """*names* starting where the last budgeted run stopped (wrapping), so every branch is reached in turn."""
    path = _cursor_path(root)
    cursor = path.read_text(encoding='utf-8').strip() if path is not None and path.is_file() else ''
    return [n for n in names if n >= cursor] + [n for n in names if n < cursor] if cursor else names


def _set_cursor(root: Path, deferred: list[str], *, dry_run: bool) -> None:
    """Remember the first branch this run deferred (none: the next run starts at the top); a dry run moves nothing."""
    if dry_run or (path := _cursor_path(root)) is None:
        return
    if deferred:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(deferred[0], encoding='utf-8')
    else:
        path.unlink(missing_ok=True)


def _push_times(root: Path) -> dict[str, float]:
    """``{origin branch: its tip's committer time}`` in ONE read: the idle clock of the stale list."""
    out = git_out(root, 'for-each-ref', '--format=%(refname)%09%(committerdate:unix)', ORIGIN) or ''
    rows = (line.split('\t') for line in out.splitlines())
    return {ref.removeprefix(ORIGIN): float(stamp) for ref, stamp in rows if stamp.isdigit()}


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
