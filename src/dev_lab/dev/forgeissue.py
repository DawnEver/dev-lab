"""An issue is INTENT; its state is DERIVED from git and the forge, never hand-kept (docs-src/dev/issues.md).

WHY NO STATUS LABELS. A label is a second copy of a fact the refs already hold, written by hand and
read as if it were measured -- the "in progress" label on an issue whose branch was deleted a week
ago. The family's readiness signal is ref movement on ``origin`` (the-three-participants.md), so the
state of an issue is computed from exactly that, every time it is asked:

    done         the issue is closed, or ``Closes #N`` is on the default branch
    ready        a lane referencing it has a tip whose ``tests/<part>`` parts stand PASS
    in-progress  an origin branch carries a commit ``Refs #N`` (or ``Closes``/``Fixes``), or is
                 named ``fix/<N>-...``
    todo         open, and nothing on origin references it

FETCH-FREE, AND THAT IS THE CALLER'S HALF. The branches read are the local REMOTE-TRACKING refs
(``refs/remotes/origin/*``); a network verb belongs to the caller, who runs ``git fetch --prune``
first when freshness matters. A read that silently fetched would be a network call hidden in a
query, and a stale answer here is visible (the tips are printed) where a hung fetch is not.

A CLAIM IS A COMMENT, ``claim <branch>``, with the provenance line the door already stamps. Every
agent on a box shares one forge account, so an assignee cannot say WHICH agent; the provenance line
can. Two claims naming different branches are a CONFLICT this module reports and never resolves --
that is the human's call.

A LEASED CLAIM IS UNIQUE (CLAIM-UNIQUE). ``claim <branch> until=<ISO>`` holds the issue until the forge time it
names: the holder is replayed from the leased claim comments in forge order (:func:`holder`), as
:mod:`~dev_lab.dev.forgeclaim` replays status claims -- the first takes it, another claimant only once the
holder's lease lapsed by that comment's own time, the holder's claimant renews it. A second claimant is refused
while the lease lives, naming the holder and its expiry; a lapsed lease is reclaimable. ``forge queue --render N``
regenerates issue N's body from those claims on every tracked task issue (:func:`render_queue`), never by hand.

A TRACKED TASK IS PLANNED, SCOPED AND VERIFIED HERE. ``forge task plan <file>`` writes the plan (:class:`TaskPlan`)
as an :data:`~dev_lab.dev.issuetracked.TRACKED` issue's body; ``forge pr ready`` refuses a PR whose changed paths
leave the declared ``Scope`` of a task it references (:func:`scope_refusals`, TASK-SCOPE); ``forge task verify N``
derives the closure from origin (:func:`verify`, CLOSURE-IS-VERIFICATION) and ``--close`` closes through the one
close door, :func:`dev_lab.dev.issuetracked.close`, with the verification line it measured.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
import tomllib
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path, PurePosixPath
from typing import Any, Final, cast

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import issuekind, issuetracked
from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S, Transport, forge_transport
from dev_lab.dev.forgeclaim import forge_now
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgestatus import CommitStatus, status_list
from dev_lab.dev.forgework import Client, Comment, Issue, PullRequest
from dev_lab.dev.integrator import lane_ready
from dev_lab.dev.issueref import CLOSING_VERBS, REF_VERBS
from dev_lab.dev.lanepolicy import load_policy

__all__ = [
    'DEFAULT_LEASE',
    'DONE',
    'IN_PROGRESS',
    'READY',
    'TODO',
    'Claim',
    'ClaimRefused',
    'IssueComment',
    'IssueState',
    'IssueThread',
    'Lane',
    'TaskPlan',
    'Verification',
    'claim',
    'claims_of',
    'comment_view',
    'comments_since',
    'derive',
    'holder',
    'issue_comments',
    'issue_status',
    'issue_thread',
    'lanes_for',
    'lease_of',
    'main',
    'plan_task',
    'render_queue',
    'scope_refusals',
    'shown',
    'task_main',
    'verify',
]

TODO: Final = 'todo'
IN_PROGRESS: Final = 'in-progress'
READY: Final = 'ready'
DONE: Final = 'done'

_REMOTE: Final = 'origin'
_TRACKING: Final = f'refs/remotes/{_REMOTE}/'
_CLAIM: Final = re.compile(r'^claim\s+(\S+)(?:\s+until=(\S+))?\s*$', re.MULTILINE)
_ISO: Final = '%Y-%m-%dT%H:%M:%SZ'
#: How long a ``forge issue claim`` holds when no ``--lease`` is given.
DEFAULT_LEASE: Final = timedelta(hours=12)
_LEASE: Final = re.compile(r'^(\d+)([mhd])$')
_COMMENT_PAGE: Final = 50
_COMMENT_PAGES: Final = 20
_ISSUE_OF: Final = re.compile(r'/issues/(\d+)/?$')


@dataclass(frozen=True)
class Lane:
    """An origin branch that references the issue, its tip, and whether that tip's parts stand PASS."""

    branch: str
    tip: str
    ready: bool


@dataclass(frozen=True)
class Claim:
    """A ``claim <branch> [until=<ISO>]`` comment: the branch, who (the provenance line, empty for a human), where.

    *until* is the lease's end on the forge's clock (``''``: an unleased claim, which never holds the issue).
    """

    branch: str
    by: str
    url: str
    until: str = ''


class ClaimRefused(ValueError):
    """CLAIM-UNIQUE: another claimant's lease on the issue lives; the message names it, its expiry and the door."""


@dataclass(frozen=True)
class IssueComment:
    """One comment, normalized across forges: which issue, its id, who, what, and when (ISO 8601)."""

    issue: int
    id: int
    author: str
    body: str
    created: str


@dataclass(frozen=True)
class IssueThread:
    """An issue and its comments, oldest first: what ``issue view N --comments`` shows."""

    issue: Issue
    comments: tuple[IssueComment, ...]


@dataclass(frozen=True)
class IssueState:
    """The derived state of one issue, with the evidence it was derived from."""

    number: int
    title: str
    state: str
    lanes: tuple[Lane, ...]
    claims: tuple[Claim, ...]
    conflict: bool


def _mentions(number: int, *, closing: bool) -> re.Pattern[str]:
    verbs = '|'.join(CLOSING_VERBS if closing else REF_VERBS)
    return re.compile(rf'\b(?:{verbs})\s+#{number}\b', re.IGNORECASE)


def _git(root: Path, *args: str) -> str:
    done = _door.run(
        [_GIT, *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=_GIT_TIMEOUT_S,
        check=False,
    )
    return done.stdout if done.returncode == 0 else ''


def _branches(root: Path) -> dict[str, str]:
    listed = _git(root, 'for-each-ref', '--format=%(refname) %(objectname)', _TRACKING)
    pairs = (line.split(' ', 1) for line in listed.splitlines() if line.strip())
    return {ref.removeprefix(_TRACKING): sha for ref, sha in pairs if ref != f'{_TRACKING}HEAD'}


def _default(root: Path, branches: Mapping[str, str]) -> str | None:
    named = _git(root, 'symbolic-ref', '-q', f'{_TRACKING}HEAD').strip().removeprefix(_TRACKING)
    return named or next((name for name in ('main', 'master') if name in branches), None)


def lanes_for(root: Path, number: int) -> tuple[tuple[tuple[str, str], ...], bool]:
    """``((branch, tip), ...)`` of origin lanes referencing *number*, and whether the default branch closes it.

    A lane is a non-default origin branch named ``fix/<number>-...`` or holding a commit, not on the
    default branch, whose message references the issue.
    """
    branches = _branches(root)
    default = _default(root, branches)
    mentions = _mentions(number, closing=False)
    lanes = []
    for name, tip in sorted(branches.items()):
        if name == default:
            continue
        span = f'{_TRACKING}{name}' if default is None else f'{_TRACKING}{default}..{_TRACKING}{name}'
        if name.startswith(f'fix/{number}-') or mentions.search(_git(root, 'log', '--format=%B', span)):
            lanes.append((name, tip))
    closed = default is not None and bool(
        _mentions(number, closing=True).search(_git(root, 'log', '--format=%B', f'{_TRACKING}{default}'))
    )
    return tuple(lanes), closed


def claims_of(comments: Sequence[Comment]) -> tuple[Claim, ...]:
    """The LATEST claim per claimant, oldest first.

    A claimant is the ``machine · agent`` of the provenance line -- NOT the whole line, whose third
    part is the branch it was written from and so changes when the agent moves lanes. An unstamped
    (human) claim is its own claimant.
    """
    latest: dict[str, Claim] = {}
    for comment in comments:
        found = _claim_in(comment.body, comment.url)
        if found is None:
            continue
        who = _claimant(found)
        latest.pop(who, None)
        latest[who] = found
    return tuple(latest.values())


def _by(body: str) -> str:
    first = body.splitlines()[0] if body else ''
    return first if first.startswith('[') and first.endswith(']') else ''


def _claim_in(body: str, url: str) -> Claim | None:
    found = _CLAIM.findall(body)
    if not found:
        return None
    branch, until = found[-1]
    return Claim(branch, _by(body), url, until)


def _claimant(one: Claim) -> str:
    """``machine · agent`` of the provenance line; an unstamped (human) claim is its own claimant."""
    return _key(one.by) or one.url


def _key(by: str) -> str:
    return ' · '.join(by.strip('[]').split(' · ')[:2]) if by else ''


def _at(stamp: str) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp).astimezone(UTC)
    except ValueError:
        return None


def holder(comments: Sequence[IssueComment]) -> Claim | None:
    """The LEASED claim holding the issue whose comments are *comments* (forge order), or ``None``.

    Replayed comment by comment (module docstring): the first leased claim takes it; another claimant takes it only
    when the holder's lease had lapsed by that comment's own forge time; the holder's claimant renews it.
    """
    held: tuple[Claim, datetime] | None = None
    for comment in comments:
        found = _claim_in(comment.body, f'#{comment.id}')
        until = _at(found.until) if found is not None else None
        if found is None or until is None:
            continue
        at = _at(comment.created)
        same = held is not None and _claimant(found) == _claimant(held[0])
        if held is None or same or (at is not None and held[1] <= at):
            held = (found, until)
    return None if held is None else held[0]


def derive(*, is_open: bool, closed_on_default: bool, lanes: Sequence[Lane]) -> str:
    """The table in the module docstring, as a function of its evidence."""
    if not is_open or closed_on_default:
        return DONE
    if any(lane.ready for lane in lanes):
        return READY
    return IN_PROGRESS if lanes else TODO


def _comments(client: Client, number: int) -> tuple[Comment, ...]:
    path = f'{client.repo}/issues/{number}/comments?{client.backend.page_param}={_COMMENT_PAGE}'
    listed = client.call('GET', path)
    return tuple(Comment(raw['id'], raw.get('body') or '', raw['html_url']) for raw in listed)


def _comment(raw: Mapping[str, Any]) -> IssueComment:
    matched = _ISSUE_OF.search(raw.get('issue_url') or '')
    author = (raw.get('user') or {}).get('login') or ''
    issue = int(matched.group(1)) if matched else 0
    return IssueComment(issue, raw['id'], author, raw.get('body') or '', raw.get('created_at') or '')


def _absent(failed: ForgeCallFailed, what: str, client: Client) -> ValueError | ForgeCallFailed:
    """A 404 is the forge saying *what* does not exist: a refusal by name, never a retry report."""
    if failed.report.attempts[-1].returncode != HTTPStatus.NOT_FOUND:
        return failed
    return ValueError(f'{what} does not exist on {client.forge.identity} (the forge answered 404)')


def issue_thread(client: Client, number: int, *, since: str | None = None, last: int | None = None) -> IssueThread:
    """Issue *number* and its comments, oldest first: those updated at or after *since*, or the newest *last*.

    Raises:
        ValueError: the issue does not exist.

    """
    try:
        issue = client.issue_view(number)
    except ForgeCallFailed as failed:
        raise _absent(failed, f'issue #{number}', client) from failed
    comments = issue_comments(client, number, since=since)
    if last is not None:
        comments = comments[len(comments) - max(last, 0) :]
    return IssueThread(issue, comments)


def comment_view(client: Client, comment: int) -> IssueComment:
    """One issue comment by its *comment* id: ``issues/comments/{id}`` on GitHub and Gitea alike.

    Raises:
        ValueError: no comment has that id.

    """
    try:
        return _comment(client.call('GET', f'{client.repo}/issues/comments/{comment}'))
    except ForgeCallFailed as failed:
        raise _absent(failed, f'comment {comment}', client) from failed


def _listed(client: Client, collection: str, since: str | None) -> tuple[IssueComment, ...]:
    query = {client.backend.page_param: str(_COMMENT_PAGE)} | ({'since': since} if since else {})
    found: dict[int, IssueComment] = {}
    for page in range(1, _COMMENT_PAGES + 1):
        listed = client.call('GET', f'{client.repo}/{collection}?{urllib.parse.urlencode(query | {"page": page})}')
        fresh = {raw['id']: _comment(raw) for raw in listed if raw['id'] not in found}
        found |= fresh
        # Gitea's issue-comments listing has no paging: every page answers the whole thread, so a page bringing
        # nothing new is the end -- reading on repeated the thread once per page.
        if len(listed) < _COMMENT_PAGE or not fresh:
            break
    return tuple(found.values())


def issue_comments(client: Client, number: int, *, since: str | None = None) -> tuple[IssueComment, ...]:
    """Issue *number*'s comments, oldest first, optionally only those updated at or after *since*."""
    return tuple(dataclasses.replace(one, issue=number) for one in _listed(client, f'issues/{number}/comments', since))


def comments_since(client: Client, since: str) -> tuple[IssueComment, ...]:
    """Every comment on every issue updated at or after *since* (ISO 8601): the repo-wide listing."""
    return _listed(client, 'issues/comments', since)


def issue_status(
    client: Client,
    root: Path,
    number: int,
    *,
    statuses: Callable[[Client, str], Sequence[CommitStatus]] = status_list,
) -> IssueState:
    """Derive issue *number*'s state from *root*'s remote-tracking refs and the forge. Fetches nothing."""
    issue = client.issue_view(number)
    found, closed = lanes_for(root, number)
    lanes = tuple(Lane(branch, tip, lane_ready(statuses(client, tip), head=tip)) for branch, tip in found)
    claims = claims_of(_comments(client, number))
    state = derive(is_open=issue.state == 'open', closed_on_default=closed, lanes=lanes)
    conflict = len({one.branch for one in claims}) > 1
    return IssueState(number, issue.title, state, lanes, claims, conflict)


def _current_branch(root: Path) -> str | None:
    return _git(root, 'symbolic-ref', '--short', '-q', 'HEAD').strip() or None


type _Comments = Callable[[Client, int], Sequence[IssueComment]]


def _read(client: Client, number: int) -> Sequence[IssueComment]:
    return issue_comments(client, number)


def lease_of(text: str) -> timedelta:
    """``30m`` / ``12h`` / ``2d`` as a lease.

    Raises:
        ValueError: *text* is not ``<n>m|h|d``.

    """
    matched = _LEASE.match(text.strip())
    if matched is None:
        msg = f'a lease is <n>m, <n>h or <n>d (e.g. 12h); got {text!r}'
        raise ValueError(msg)
    return timedelta(**{{'m': 'minutes', 'h': 'hours', 'd': 'days'}[matched[2]]: int(matched[1])})


def _held_by_other(held: Claim | None, me: str, now: datetime) -> Claim | None:
    until = _at(held.until) if held is not None else None
    if held is None or until is None or until <= now or (me and _claimant(held) == me):
        return None
    return held


def _unique(number: int, held: Claim) -> ClaimRefused:
    who = held.by or f'an unstamped claimant ({held.url})'
    return ClaimRefused(
        f'CLAIM-UNIQUE: claim refused: #{number} is claimed by {who} with {held.branch} until {held.until}. '
        f'Door: forge issue claim {number} again after the lease lapses, or ask the integrator on the queue issue'
    )


def claim(
    client: Client,
    root: Path,
    number: int,
    *,
    branch: str | None = None,
    lease: timedelta = DEFAULT_LEASE,
    now: datetime | None = None,
    read: _Comments = _read,
) -> Comment:
    """Comment ``claim <branch> until=<forge now + lease>`` on *number*; the door prepends the provenance line.

    Refused before posting while another claimant's lease lives; re-read after posting, so a race lost to a claim
    posted first is refused the same way (the losing comment counts for nothing, :func:`holder`). The holder's own
    claimant (the ``machine · agent`` of :attr:`Client.stamp`) renews.

    Raises:
        ValueError: no *branch* was given and HEAD is detached, so there is nothing to claim WITH.
        ClaimRefused: another claimant holds a live lease (CLAIM-UNIQUE).

    """
    named = branch or _current_branch(root)
    if not named:
        msg = 'a claim names a branch: pass --branch, or run it on the lane branch (HEAD is detached)'
        raise ValueError(msg)
    clock = now or forge_now(client)
    me = _key(client.stamp or '')
    if other := _held_by_other(holder(read(client, number)), me, clock):
        raise _unique(number, other)
    until = (clock + lease).astimezone(UTC).strftime(_ISO)
    posted = client.issue_comment(number, f'claim {named} until={until}')
    won = holder(read(client, number))
    if won is not None and won.url != f'#{posted.id}' and (other := _held_by_other(won, me, clock)):
        raise _unique(number, other)
    return posted


def _lease_row(issue: Issue, held: Claim | None, now: datetime) -> str:
    until = _at(held.until) if held is not None else None
    if held is None or until is None:
        return f'| #{issue.number} | {issue.title} | unclaimed | | |'
    state = f'held until {held.until}' if until > now else f'LAPSED at {held.until} (reclaimable)'
    return f'| #{issue.number} | {issue.title} | {state} | {held.branch} | {held.by or "(unstamped)"} |'


def render_queue(client: Client, number: int, *, now: datetime | None = None, read: _Comments = _read) -> Issue:
    """Regenerate issue *number*'s body from the leased claims on every open tracked task issue; the edited issue."""
    clock = now or forge_now(client)
    tasks = client.issue_list(state='open', limit=500, labels=[issuetracked.TRACKED])
    rows = [_lease_row(one, holder(read(client, one.number)), clock) for one in tasks if one.number != number]
    stamp = clock.astimezone(UTC).strftime(_ISO)
    body = '\n'.join([
        f'<!-- generated by `forge queue --render {number}` at {stamp} from claim comments; never hand-edited -->',
        '',
        '| task | title | lease | branch | claimant |',
        '|---|---|---|---|---|',
        *rows,
    ])  # fmt: skip
    return client.issue_edit(number, body)


#: The plan file's keys, each rendered as one ``<Field>: <text>`` line of the issue body (list keys joined by ``, ``).
_PLAN_KEYS: Final = (
    ('goal', 'Goal'),
    ('rulings', 'Rulings'),
    ('decisions', 'Decisions'),
    ('acceptance', 'Acceptance'),
    ('owner', 'Owner'),
    ('scope', 'Scope'),
    ('reviewers', 'Reviewers'),
)
_PLAN_DOOR: Final = 'amend the plan through the integrator: `forge task plan <file> --issue {n}`'


@dataclass(frozen=True)
class TaskPlan:
    """A tracked task's plan: what ``forge task plan`` writes as the issue body and every door reads back from it.

    *scope* holds the repo-relative path globs (``**`` spans directories) a PR of the task may change.
    """

    title: str
    goal: str
    rulings: tuple[str, ...]
    decisions: str
    acceptance: tuple[str, ...]
    owner: str
    scope: tuple[str, ...]
    reviewers: tuple[str, ...] = ()

    @classmethod
    def load(cls, path: Path) -> TaskPlan:
        """The plan a TOML file declares: ``title`` plus every key of the body.

        Raises:
            ValueError: a key is missing or of the wrong shape.

        """
        raw = tomllib.loads(path.read_text(encoding='utf-8'))
        if missing := [key for key in ('title', 'goal', 'decisions', 'owner') if key not in raw]:
            keys = ', '.join(key for key, _ in _PLAN_KEYS)
            msg = f'plan refused: {path.as_posix()} has no {", ".join(missing)} (keys: title, {keys})'
            raise ValueError(msg)

        def text(key: str) -> str:
            value: object = raw[key]
            if not isinstance(value, str):
                msg = f'plan refused: {path.as_posix()}: {key} is a string'
                raise TypeError(msg)
            return value

        def listed(key: str) -> tuple[str, ...]:
            value: object = raw.get(key, [])
            if not isinstance(value, list):
                msg = f'plan refused: {path.as_posix()}: {key} is a list of strings'
                raise TypeError(msg)
            return tuple(str(one) for one in cast('list[object]', value))

        return cls(
            text('title'), text('goal'), listed('rulings'), text('decisions'), listed('acceptance'), text('owner'),
            listed('scope'), listed('reviewers'),
        )  # fmt: skip

    @classmethod
    def parse(cls, title: str, body: str) -> TaskPlan:
        """The plan an issue body states (the inverse of :meth:`body`); a missing line reads empty."""
        fields: dict[str, str] = {}
        names = {name: key for key, name in _PLAN_KEYS}
        for line in body.splitlines():
            name, colon, text = line.strip().partition(':')
            if colon and name in names:
                fields.setdefault(names[name], text.strip())

        def listed(key: str) -> tuple[str, ...]:
            return tuple(filter(None, (one.strip() for one in fields.get(key, '').split(','))))

        return cls(
            title, fields.get('goal', ''), listed('rulings'), fields.get('decisions', ''), listed('acceptance'),
            fields.get('owner', ''), listed('scope'), listed('reviewers'),
        )  # fmt: skip

    def body(self) -> str:
        """The issue body: one ``<Field>: <text>`` line per key, the shape :mod:`issuetracked` reads."""
        lines: list[str] = []
        for key, name in _PLAN_KEYS:
            value: str | tuple[str, ...] = getattr(self, key)
            lines.append(f'{name}: {value if isinstance(value, str) else ", ".join(value)}')
        return '\n'.join(lines)

    def refusal(self) -> str | None:
        """PLAN-COMPLETE: why this plan may not be tracked, or ``None``."""
        if said := issuetracked.plan_refusal(repr(self.title), self.body()):
            return said
        if not self.scope:
            return (
                f'PLAN-COMPLETE: plan refused: {self.title!r} declares no scope (field scope). '
                'Door: name the path globs its PR may change; a PR leaving them is refused at ready'
            )
        return None


def plan_task(client: Client, plan: TaskPlan, *, number: int | None = None) -> Issue:
    """Write *plan* as a tracked task issue's body: a new issue, or issue *number*'s body replaced (an amendment).

    Raises:
        TrackedRefused: the plan is incomplete (:meth:`TaskPlan.refusal`).

    """
    if said := plan.refusal():
        raise issuetracked.TrackedRefused(said)
    if number is None:
        return issuekind.create(client, plan.title, plan.body(), 'need', [issuetracked.TRACKED])
    return client.issue_edit(number, plan.body())


def _changed(root: Path, base: str, head: str) -> tuple[str, ...]:
    fork = _git(root, 'merge-base', f'{_TRACKING}{base}', head).strip()
    return tuple(_git(root, 'diff', '--name-only', fork, head).split()) if fork else ()


def _within(path: str, scope: Sequence[str]) -> bool:
    return any(PurePosixPath(path).full_match(glob) for glob in scope)


def scope_refusals(root: Path, client: Client, pull: PullRequest) -> list[str]:
    """TASK-SCOPE: a path *pull* changes outside the declared scope of a tracked task its body references.

    The changed paths are ``git diff --name-only`` from its fork point off ``origin/<base>`` to its head, read from
    *root*'s objects (the ready door fetched the head first). An untracked or unreferenced issue declares no scope.
    """
    numbers = sorted({int(n) for n in re.findall(rf'\b(?:{"|".join(REF_VERBS)})\s+#(\d+)\b', pull.body, re.IGNORECASE)})
    found: list[str] = []
    for number in numbers:
        issue = client.issue_view(number)
        if issuetracked.TRACKED not in issue.labels:
            continue
        scope = TaskPlan.parse(issue.title, issue.body).scope
        outside = [path for path in _changed(root, pull.base, pull.head_sha or pull.head) if not _within(path, scope)]
        if outside:
            found.append(
                f"TASK-SCOPE: ready refused: #{pull.number} touches {', '.join(outside)} outside #{number}'s "
                f'declared scope ({", ".join(scope) or "none"}). Door: {_PLAN_DOOR.format(n=number)}'
            )
    return found


@dataclass(frozen=True)
class Verification:
    """What ``forge task verify`` measured on origin: the integration tip and every reason it is not verified."""

    number: int
    integration: str
    tip: str
    refusals: tuple[str, ...]
    acceptance: str = ''

    @property
    def line(self) -> str:
        """The verification line :func:`dev_lab.dev.issuetracked.close` checks and posts."""
        return f'Verified: {self.tip} on origin/{self.integration}; acceptance: {self.acceptance}'


def _ancestor(root: Path, sha: str, ref: str) -> bool:
    """Whether *sha* is on *ref*: their merge-base is *sha* itself (a lane tip is a full sha)."""
    return _git(root, 'merge-base', sha, ref).strip() == sha


def _present(root: Path, tip: str, test: str) -> bool:
    path, _, name = test.partition('::')
    source = _git(root, 'show', f'{tip}:{path}')
    leaf = name.rsplit('::', 1)[-1].split('[', 1)[0]
    return bool(source) and (
        not leaf or re.search(rf'^\s*(?:async\s+)?def\s+{re.escape(leaf)}\b', source, re.MULTILINE) is not None
    )


def _parts_pass(client: Client, sha: str) -> bool:
    return lane_ready(status_list(client, sha), head=sha)


def verify(
    client: Client,
    root: Path,
    number: int,
    integration: str,
    *,
    green: Callable[[Client, str], bool] = _parts_pass,
) -> Verification:
    """Derive from origin whether tracked task *number* is verified (CLOSURE-IS-VERIFICATION). Fetches nothing.

    Verified iff a commit on ``origin/<integration>`` references the issue, every origin lane referencing it has its
    tip on ``origin/<integration>`` (merge-base ancestry), every acceptance test id of the plan exists in the
    integration tip's tree, and that tip's ``tests/<part>`` parts stand PASS
    (:func:`~dev_lab.dev.integrator.lane_ready`).
    """
    issue = client.issue_view(number)
    plan = TaskPlan.parse(issue.title, issue.body)
    ref = f'{_TRACKING}{integration}'
    tip = _git(root, 'rev-parse', '--verify', '-q', ref).strip()
    door = 'Door: the owner lands it; the task stays integrated'
    if issuetracked.TRACKED not in issue.labels or not plan.acceptance:
        why = f'verify refused: #{number} is not a planned task (no {issuetracked.TRACKED} plan with acceptance ids)'
        return Verification(number, integration, tip, (f'{why}. Door: forge task plan <file> --issue {number}',))
    if not tip:
        return Verification(number, integration, tip, (f'verify refused: no {ref} here. Door: git fetch origin first',))
    refusals: list[str] = []
    if not _mentions(number, closing=False).search(_git(root, 'log', '--format=%B', ref)):
        refusals.append(f'verify refused: no commit on origin/{integration} references #{number}. {door}')
    found, _closed = lanes_for(root, number)
    refusals += [
        f'verify refused: lane {branch} ({lane[:12]}) is not on origin/{integration}. {door}'
        for branch, lane in found
        if branch != integration and not _ancestor(root, lane, ref)
    ]
    refusals += [
        f'verify refused: {test} is not on origin/{integration}. {door}'
        for test in plan.acceptance
        if not _present(root, tip, test)
    ]
    if not green(client, tip):
        refusals.append(
            f'verify refused: the tests/<part> parts of origin/{integration} at {tip[:12]} do not all stand PASS. '
            'Door: read the parts with forge status, and verify again once they are green'
        )
    said = f'{", ".join(plan.acceptance)} present; tests/<part> PASS at {tip[:12]}'
    return Verification(number, integration, tip, tuple(refusals), said)


def _task_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge task', description='plan and verify a tracked task')
    verbs = parser.add_subparsers(dest='verb', required=True)
    planning = verbs.add_parser('plan', help='write a plan file as a tracked task issue body')
    planning.add_argument('file', type=Path)
    planning.add_argument('--issue', type=int, default=None, help='amend this issue instead of opening one')
    verifying = verbs.add_parser('verify', help='derive closure from origin; --close closes only when verified')
    verifying.add_argument('number', type=int)
    verifying.add_argument('--close', action='store_true')
    return parser


def task_main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
) -> int:
    """``forge task plan <file> [--issue N]`` | ``forge task verify N [--close]``: exit 1 forge failure, 2 refusal."""
    args = _task_parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    client = client_for(root, env=env, transport=transport)
    try:
        if args.verb == 'plan':
            issue = plan_task(client, TaskPlan.load(args.file), number=args.issue)
            emit(f'#{issue.number} planned: {issue.url}')
            return 0
        integration = load_policy(root).integration
        measured = verify(client, root, args.number, integration)
        if measured.refusals:
            emit('\n'.join(measured.refusals), err=True)
            return 2
        emit(measured.line)
        if args.close:
            issuetracked.close(client, root, args.number, measured.line, integration)
            emit(f'#{args.number} closed')
    except ForgeCallFailed as failed:
        emit(f'[forge] {failed}', err=True)
        return 1
    except (ValueError, TypeError, OSError) as exc:
        emit(f'[forge] {exc}', err=True)
        return 2
    return 0


def _render(state: IssueState) -> str:
    lines = [f'#{state.number} [{state.state}] {state.title}']
    lines += [f'  lane  {lane.branch}  {lane.tip[:12]}  parts={"ready" if lane.ready else "-"}' for lane in state.lanes]
    lines += [f'  claim {one.branch}  by {one.by or "(unstamped)"}  {one.url}' for one in state.claims]
    if state.conflict:
        named = sorted({one.branch for one in state.claims})
        lines.append(f'  CONFLICT: claims name {len(named)} branches ({", ".join(named)}) -- the human resolves it')
    return '\n'.join(lines)


def shown(comment: IssueComment) -> str:
    """*comment* as a reader sees it: a ``--- #<id> <author> <created>`` head over its body."""
    return f'--- #{comment.id} {comment.author} {comment.created}\n{comment.body}'


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='dev_lab.dev.forge issue', description='derived issue state')
    verbs = parser.add_subparsers(dest='verb', required=True)
    claiming = verbs.add_parser('claim')
    claiming.add_argument('--branch', default=None)
    claiming.add_argument(
        '--lease', type=lease_of, default=DEFAULT_LEASE, help='how long the claim holds: 30m, 12h, 2d'
    )
    status = verbs.add_parser('status')
    listing = verbs.add_parser('comments')
    listing.add_argument('--since', default=None)
    for sub in (claiming, status, listing):
        sub.add_argument('number', type=int)
    wide = verbs.add_parser('comments-since')
    wide.add_argument('since')
    view = verbs.add_parser('view', help='the issue and its comments, oldest first')
    view.add_argument('number', type=int)
    view.add_argument('--comments', action='store_true', required=True)
    window = view.add_mutually_exclusive_group()
    window.add_argument('--since', default=None, help='only comments updated at or after this ISO 8601 time')
    window.add_argument('--last', type=int, default=None, metavar='K', help='only the newest K comments')
    one = verbs.add_parser('comment-view', help='one comment by its id')
    one.add_argument('id', type=int)
    for sub in (claiming, status, listing, wide, view, one):
        sub.add_argument('--json', action='store_true', help='print the normalized result as JSON')
    return parser


type _Result = Comment | IssueState | IssueThread | IssueComment | tuple[IssueComment, ...]


def _run(client: Client, root: Path, args: argparse.Namespace) -> _Result:
    if args.verb == 'view':
        return issue_thread(client, args.number, since=args.since, last=args.last)
    if args.verb == 'comment-view':
        return comment_view(client, args.id)
    if args.verb == 'comments':
        return issue_comments(client, args.number, since=args.since)
    if args.verb == 'comments-since':
        return comments_since(client, args.since)
    if args.verb == 'claim':
        return claim(client, root, args.number, branch=args.branch, lease=args.lease)
    return issue_status(client, root, args.number)


def main(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
) -> int:
    """The ``forge issue`` verbs this module owns: derived state, claims and comment reads.

    ``claim|status|comments <N>`` | ``view <N> --comments [--since ISO|--last K]`` | ``comments-since <ISO>`` |
    ``comment-view <id>``.

    Exit 1 on a forge failure, 2 on a refusal.
    """
    args = _parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    client = client_for(root, env=env, transport=transport)
    try:
        result = _run(client, root, args)
    except ForgeCallFailed as failed:
        emit(f'[forge] {failed}', err=True)
        emit(failed.report.attempts[-1].output, err=True)
        return 1
    except ValueError as exc:
        emit(f'[forge] {exc}', err=True)
        return 2
    if isinstance(result, tuple):
        rows = [dataclasses.asdict(one) for one in result]
        lines = [f'#{row["issue"]} {row["author"]}: {row["body"]}' for row in rows]
        emit(json.dumps(rows, indent=2) if args.json else '\n'.join(lines))
    elif args.json:
        emit(json.dumps(dataclasses.asdict(result), indent=2))
    elif isinstance(result, IssueThread):
        head = f'#{result.issue.number} [{result.issue.state}] {result.issue.title}  {result.issue.url}'
        emit('\n\n'.join([head, *map(shown, result.comments)]))
    elif isinstance(result, IssueComment):
        emit(shown(result))
    else:
        emit(result.url if isinstance(result, Comment) else _render(result))
    return 0
