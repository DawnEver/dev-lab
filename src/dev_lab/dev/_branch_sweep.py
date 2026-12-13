"""The landed-branch sweep: every undeclared branch integration now contains is deleted, origin then local.

Split from :mod:`dev_lab.dev.branchdelete` along its seam: that module judges and deletes NAMED branches
(LOSSLESS-DELETE), this one walks every branch of a checkout through the same judge.

Origin's branches are judged ONE AT A TIME and each verdict is said at once (measured 2026-12-06, v1: 924 origin
branches; the ancestry of every tip is one batched read, :func:`dev_lab.dev.checkout.ancestry`). A run is bounded by
a time budget, past which every branch not yet judged is said ``deferred`` and the next run takes it. A branch whose
tip is an ANCESTOR of integration or the trunk goes losslessly, whatever its PR's state (an open PR is closed
first). A head whose PR CLOSED UNMERGED with unlanded commits stays (a refusal is a decision, never cleaned away)
unless it was FOLDED: its task's ``pr/<slug>/integration`` PR merged with its content all on integration, or its PR's
body or a comment says ``folded into #N`` (D558) of a MERGED #N whose merge commit already holds its changes (a
``merge-tree`` of the tip into it changes nothing); a fold note whose merge lacks them keeps it, said so. A
branch a MERGED PR's body names on a ``Supersedes: <branch>`` line is landed (D217: a re-land replaced it), said
``superseded by #N``. The PR comments are read ONCE per sweep, in one repo-wide listing, and only when a fold note
is needed. Never deleted: a rescue branch (:data:`RESCUE`). A run begins where the last one's budget stopped (a
cursor in the git common dir), so a repository larger than one budget is still covered in turn.
An unmerged branch idle past :data:`STALE_AFTER_S` with no open PR is LISTED ``stale`` with its owning task and seat
-- never deleted: only the user's discard door drops unlanded work. The last line counts every class.
"""

from __future__ import annotations

import functools
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

from dev_lab.dev.backgroundrun import held
from dev_lab.dev.branchdelete import DELETED_EVENT, landed, origin_branches, push_delete, push_verdict
from dev_lab.dev.branchset import BranchSetNotDeclared, apply_local, checked_out, declared_branchset
from dev_lab.dev.checkout import Ancestry, ancestry, git_out
from dev_lab.dev.deletejudge import ORIGIN, Verdict, supersedes_list
from dev_lab.dev.forgealarm import PRUNED, Alarm, sound
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete, open_pr_on, pr_list
from dev_lab.dev.issuecomments import comments_since
from dev_lab.dev.lanepolicy import Policy, load_policy
from dev_lab.dev.prlanded import close_pr
from dev_lab.dev.taskledger import INTEGRATION_FEATURE, PREFIX, slug_on

if TYPE_CHECKING:
    from dev_lab.dev._forge_records import PullRequest
    from dev_lab.dev.forgework import Client

__all__ = [
    'NOT_IN_MERGE',
    'REFUSAL',
    'RESCUE',
    'STALE_AFTER_S',
    'SWEEP_BUDGET_S',
    'Closed',
    'Judge',
    'closed_listing',
    'comment_notes',
    'fold_list',
    'fold_note',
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
#: A closed PR's fold note: ``folded into #N`` in its body or a comment, the integrator's closing words (D558).
_FOLDED_INTO: Final = re.compile(r'folded into #(\d+)', re.IGNORECASE)
#: How many pages of the repo-wide comment listing one sweep reads at most (50 comments a page).
_NOTE_PAGES: Final = 400
#: The kinds a fold note keeps a branch under.
REFUSAL: Final = 'kept (refusal)'
NOT_IN_MERGE: Final = 'kept (folded, changes not in the merged tree)'


def fold_note(text: str) -> int | None:
    """The PR number *text* says it was ``folded into``, the last one named; ``None``: no note."""
    found = _FOLDED_INTO.findall(text or '')
    return int(found[-1]) if found else None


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
    except LookupError, OSError, ValueError:  # an unresolved ledger names no task here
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
    closed = closed_listing(client, opened)
    tip = (git_out(root, 'rev-parse', f'{ORIGIN}{policy.integration}') or '').strip()
    tips = ancestry(root, tuple(f'{ORIGIN}{name}' for name in (policy.integration, policy.trunk)))
    deadline = None if budget_s is None else time.monotonic() + budget_s
    judge = Judge(
        root, policy, opened, closed.refused, closed.merged_heads, tips, _push_times(root), clock, deadline,
        closed.folds, closed.merges, closed.noted, functools.cache(lambda: comment_notes(client)), closed.superseded,
    )  # fmt: skip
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
        why_goes = kind.removeprefix('landed ')
        if dry_run:
            say(f'would delete origin  {name}  ({found.sha[:10]}, held by {found.container})')
            count(f'would delete {why_goes}')
            continue
        if why := pr_holds(root, client, opened, found, tip=tip, session=session, say=say):
            say(f'{name}: kept -- {why}')
            continue
        why = push_verdict(root, found, push)
        if why:
            say(f'{name}: the delete failed: {why}')
            count('failed')
            continue
        record = {'event': DELETED_EVENT, 'ref': name, 'sha': found.sha, 'container': found.container}
        say(json.dumps(record | {'session': session or None}))
        deleted.append(found)
        count(f'deleted {why_goes}')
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

    *folds* maps a head to the merged task PR whose fold list (:func:`fold_list`) names it; *merges* a merged PR to
    its merge commit; *noted* a refused head to the PR its body says it was folded into; *comments* reads, once and
    only when asked, every refused PR's comment fold note (:func:`comment_notes`); *superseded* a branch to the
    merged PR whose ``Supersedes:`` line names it (D217).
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
    merges: Mapping[int, str] = field(default_factory=dict[int, str])
    noted: Mapping[str, int] = field(default_factory=dict[str, int])
    comments: Callable[[], Mapping[int, int]] = dict
    superseded: Mapping[str, int] = field(default_factory=dict[str, int])

    def _held(self, name: str) -> str:
        """The tip of origin's *name* when integration or the trunk holds it (an ancestor), else ``''``."""
        ref = f'{ORIGIN}{name}'
        if self.tips is None or not self.tips.held_ref(ref):
            return ''
        return self.tips.commits.get(ref, '')

    def _note(self, name: str, refused: int) -> int | None:
        """The MERGED PR *name*'s closed PR says it was folded into (its body, else a comment); ``None``: none."""
        number = self.noted.get(name)
        if number is None or number not in self.merges:
            number = self.comments().get(refused)
        return number if number in self.merges else None

    def _by_note(self, name: str, refused: int, folded: int) -> tuple[str, str, Verdict | None]:
        """Landed when #*folded*'s merge commit already holds *name*'s changes (merge-tree is a no-op), else kept."""
        ref = f'{ORIGIN}{name}'
        sha = (git_out(self.root, 'rev-parse', '--verify', '--quiet', ref) or '').strip()
        merge = self.merges[folded]
        merged = (git_out(self.root, 'merge-tree', '--write-tree', merge, sha) or '').split('\n', 1)[0].strip()
        before = (git_out(self.root, 'rev-parse', '--verify', '--quiet', f'{merge}^{{tree}}') or '').strip()
        if sha and merged and merged == before:
            return 'landed (folded)', '', Verdict(name, sha, container=f'folded into merged #{folded} ({merge[:12]})')
        why = 'its changes are not in that merge' if before else f'its merge {merge[:12]} is not fetched here'
        return (
            NOT_IN_MERGE,
            f'kept     origin  {name}  (PR #{refused} says folded into #{folded}, merged, but {why}; not in #{folded})',
            None,
        )

    def _landed(self, name: str) -> Verdict:
        """The batched ancestry answer when a holder contains the tip, else the content judge."""
        ref = f'{ORIGIN}{name}'
        sha = self.tips.commits.get(ref, '') if self.tips is not None else ''
        if self.tips is not None and sha and self.tips.held_ref(ref):
            return Verdict(name, sha, container=self.policy.integration)
        return landed(self.root, self.policy, ref)

    def _ancestor_or_superseded(self, name: str) -> tuple[str, str, Verdict] | None:
        """Landed as an ancestor of a holder, else as a branch a merged PR's ``Supersedes:`` line names (D217)."""
        if sha := self._held(name):
            return 'landed (ancestor)', '', Verdict(name, sha, container=self.policy.integration)
        by = self.superseded.get(name)
        ref = f'{ORIGIN}{name}^{{commit}}'
        sha = (git_out(self.root, 'rev-parse', '--verify', '--quiet', ref) or '').strip() if by else ''
        if not sha or name in self.opened:
            return None
        return 'landed (superseded)', '', Verdict(name, sha, container=f'superseded by #{by}', superseded=by or 0)

    def _before_content(self, name: str) -> tuple[str, str, Verdict | None] | None:
        """The verdict read before any content judge: deferred, rescue, ancestor, a fold note or a refusal."""
        if self.deadline is not None and time.monotonic() > self.deadline:
            return 'deferred', f'deferred origin  {name}  (time budget reached; the next run takes it)', None
        if RESCUE in name.lower():
            return (
                'kept (rescue)',
                f'kept     origin  {name}  (a rescue branch (D533): dropped only by the user discard door)',
                None,
            )
        if (early := self._ancestor_or_superseded(name)) is not None:
            return early
        refused = self.refused_prs.get(name) if name not in self.opened else None
        folded = self.folds.get(name) or (
            self.merged_heads.get(f'{PREFIX}{slug}/{INTEGRATION_FEATURE}') if (slug := slug_on(name)) else None
        )
        if refused is not None and folded is None:
            if (noted := self._note(name, refused)) is not None:
                return self._by_note(name, refused, noted)
            why = f'its PR #{refused} was closed unmerged with no fold note and unlanded commits: a refusal stays'
            return REFUSAL, f'kept     origin  {name}  ({why})', None
        return None

    def verdict(self, name: str) -> tuple[str, str, Verdict | None]:
        """``(kind, line, None)``: the branch stays (deferred, kept, stale); ``('landed (..)', '', verdict)``: it goes.

        The kind names the reason, counted per reason in the sweep's summary.
        """
        if (early := self._before_content(name)) is not None:
            return early
        refused = self.refused_prs.get(name) if name not in self.opened else None
        folded = self.folds.get(name) or (
            self.merged_heads.get(f'{PREFIX}{slug}/{INTEGRATION_FEATURE}') if (slug := slug_on(name)) else None
        )
        found = self._landed(name)
        if not found.refused:
            if refused is not None:
                found = Verdict(name, found.sha, container=f'{found.container}; folded into merged task PR #{folded}')
            return 'landed (content)', '', found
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


@dataclass(frozen=True)
class Closed:
    """What ONE closed listing says: ``{head: number}`` refused, merged and folded; merge commits; body fold notes.

    Refused: whose latest PR closed UNMERGED (no open PR); merged: of MERGED PRs; folds: every PR a MERGED PR's fold
    list names (:func:`fold_list`), mapped to that merged PR; merges: ``{merged PR: its merge commit}``; noted:
    ``{refused head: the PR its body says it was folded into}`` (:func:`fold_note`); superseded: ``{branch: the
    MERGED PR whose body's Supersedes: line names it}`` (D217).
    """

    refused: dict[str, int]
    merged_heads: dict[str, int]
    folds: dict[str, int]
    merges: dict[int, str]
    noted: dict[str, int]
    superseded: dict[str, int]


def closed_listing(client: Client, opened: Mapping[str, PullRequest]) -> Closed:
    """The :class:`Closed` of *client*'s closed PRs, read in one listing."""
    latest: dict[str, PullRequest] = {}
    merged_heads: dict[str, int] = {}
    closed = pr_list(client, state='closed')
    heads = {pr.number: pr.head for pr in (*opened.values(), *closed)}
    folds = {heads[n]: pr.number for pr in closed if pr.merged for n in fold_list(pr.body) if n in heads}
    for pr in closed:
        if pr.number > (latest[pr.head].number if pr.head in latest else 0):
            latest[pr.head] = pr
        if pr.merged:
            merged_heads[pr.head] = max(pr.number, merged_heads.get(pr.head, 0))
    refused = {head: pr.number for head, pr in latest.items() if not pr.merged and head not in opened}
    merges = {pr.number: pr.merge_sha for pr in closed if pr.merged}
    noted = {head: n for head in refused if (n := fold_note(latest[head].body)) is not None}
    superseded = {name: pr.number for pr in sorted(closed, key=lambda pr: pr.number) if pr.merged
                  for name in supersedes_list(pr.body)}  # fmt: skip
    return Closed(refused, merged_heads, folds, merges, noted, superseded)


def comment_notes(client: Client) -> dict[int, int]:
    """``{PR: the PR a comment says it was folded into}``, from ONE repo-wide comment listing (the newest wins)."""
    notes: dict[int, int] = {}
    for one in sorted(comments_since(client, '1970-01-01T00:00:00Z', pages=_NOTE_PAGES), key=lambda c: c.id):
        if (number := fold_note(one.body)) is not None:
            notes[one.issue] = number
    return notes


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
