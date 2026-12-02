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

LEASED CLAIMS live in :mod:`dev_lab.dev.issueclaim`, comment reads in :mod:`dev_lab.dev.issuecomments`, a tracked
task's plan, scope and verification in :mod:`dev_lab.dev.forgetaskplan`.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import lab_commons.launch as _door
from lab_commons.log import emit

from dev_lab.dev import issuesla
from dev_lab.dev.forge import _GIT, _GIT_TIMEOUT_S, Transport, forge_transport
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgestatus import CommitStatus, status_list
from dev_lab.dev.forgework import Client, Comment
from dev_lab.dev.integrator import lane_ready
from dev_lab.dev.issueclaim import DEFAULT_LEASE, Claim, claim, claims_of, lease_of
from dev_lab.dev.issuecomments import (
    COMMENT_PAGE,
    IssueComment,
    IssueThread,
    comment_view,
    comments_since,
    issue_comments,
    issue_thread,
)
from dev_lab.dev.issueref import CLOSING_VERBS, REF_VERBS

__all__ = [
    'DONE',
    'IN_PROGRESS',
    'READY',
    'TODO',
    'TRACKING',
    'IssueState',
    'Lane',
    'derive',
    'git_read',
    'issue_status',
    'lanes_for',
    'main',
    'mentions',
    'shown',
]

TODO: Final = 'todo'


IN_PROGRESS: Final = 'in-progress'


READY: Final = 'ready'


DONE: Final = 'done'


_REMOTE: Final = 'origin'


TRACKING: Final = f'refs/remotes/{_REMOTE}/'


@dataclass(frozen=True)
class Lane:
    """An origin branch that references the issue, its tip, and whether that tip's parts stand PASS."""

    branch: str
    tip: str
    ready: bool


@dataclass(frozen=True)
class IssueState:
    """The derived state of one issue, with the evidence it was derived from."""

    number: int
    title: str
    state: str
    lanes: tuple[Lane, ...]
    claims: tuple[Claim, ...]
    conflict: bool


def mentions(number: int, *, closing: bool) -> re.Pattern[str]:
    """The pattern of a commit message referencing issue *number* (closing verbs only when *closing*)."""
    verbs = '|'.join(CLOSING_VERBS if closing else REF_VERBS)
    return re.compile(rf'\b(?:{verbs})\s+#{number}\b', re.IGNORECASE)


def git_read(root: Path, *args: str) -> str:
    """Git's output in *root*; ``''`` when git fails (a ref absent here reads empty, never raises)."""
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
    listed = git_read(root, 'for-each-ref', '--format=%(refname) %(objectname)', TRACKING)
    pairs = (line.split(' ', 1) for line in listed.splitlines() if line.strip())
    return {ref.removeprefix(TRACKING): sha for ref, sha in pairs if ref != f'{TRACKING}HEAD'}


def _default(root: Path, branches: Mapping[str, str]) -> str | None:
    named = git_read(root, 'symbolic-ref', '-q', f'{TRACKING}HEAD').strip().removeprefix(TRACKING)
    return named or next((name for name in ('main', 'master') if name in branches), None)


def lanes_for(root: Path, number: int) -> tuple[tuple[tuple[str, str], ...], bool]:
    """``((branch, tip), ...)`` of origin lanes referencing *number*, and whether the default branch closes it.

    A lane is a non-default origin branch named ``fix/<number>-...`` or holding a commit, not on the
    default branch, whose message references the issue.
    """
    branches = _branches(root)
    default = _default(root, branches)
    referencing = mentions(number, closing=False)
    lanes: list[tuple[str, str]] = []
    for name, tip in sorted(branches.items()):
        if name == default:
            continue
        span = f'{TRACKING}{name}' if default is None else f'{TRACKING}{default}..{TRACKING}{name}'
        if name.startswith(f'fix/{number}-') or referencing.search(git_read(root, 'log', '--format=%B', span)):
            lanes.append((name, tip))
    closed = default is not None and bool(
        mentions(number, closing=True).search(git_read(root, 'log', '--format=%B', f'{TRACKING}{default}'))
    )
    return tuple(lanes), closed


def derive(*, is_open: bool, closed_on_default: bool, lanes: Sequence[Lane]) -> str:
    """The table in the module docstring, as a function of its evidence."""
    if not is_open or closed_on_default:
        return DONE
    if any(lane.ready for lane in lanes):
        return READY
    return IN_PROGRESS if lanes else TODO


def _comments(client: Client, number: int) -> tuple[Comment, ...]:
    path = f'{client.repo}/issues/{number}/comments?{client.backend.page_param}={COMMENT_PAGE}'
    listed = client.call('GET', path)
    return tuple(Comment(raw['id'], raw.get('body') or '', raw['html_url']) for raw in listed)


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
    return git_read(root, 'symbolic-ref', '--short', '-q', 'HEAD').strip() or None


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
    silent = verbs.add_parser('unanswered', help='open issues nobody but the filer answered, oldest first')
    silent.add_argument('--older', type=lease_of, default=timedelta(0), help='only those waiting this long: 30m, 2h')
    silent.add_argument('--label', default='', help='only those carrying any of these labels: wall,question')
    for sub in (claiming, status, listing, wide, view, one, silent):
        sub.add_argument('--json', action='store_true', help='print the normalized result as JSON')
    return parser


type _Result = Comment | IssueState | IssueThread | IssueComment | tuple[IssueComment, ...]


def _unanswered(client: Client, root: Path, args: argparse.Namespace) -> int:
    """``unanswered``: the listing (:func:`dev_lab.dev.issuesla.unanswered`), oldest first, with its count."""
    now = datetime.now(UTC)
    labels = [one for one in args.label.split(',') if one]
    found = issuesla.unanswered(client, issuesla.load(root), now=now, older=args.older, labels=labels)
    if args.json:
        rows = [dataclasses.asdict(one) | {'age_s': one.age(now).total_seconds()} for one in found]
        emit(json.dumps(rows, indent=2, default=str))
        return 0
    emit('\n'.join([*(one.line(now) for one in found), f'{len(found)} unanswered issue(s)']))
    return 0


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
        return claim(client, args.number, branch=args.branch or _current_branch(root), lease=args.lease)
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
    ``comment-view <id>`` | ``unanswered [--older 30m] [--label wall,question]``.

    Exit 1 on a forge failure, 2 on a refusal.
    """
    args = _parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    client = client_for(root, env=env, transport=transport)
    try:
        if args.verb == 'unanswered':
            return _unanswered(client, root, args)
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
