"""``python -m dev_lab.dev.forge issue|pr <verb>`` -- the issue/PR door the noun dispatch falls back to.

Every ``issue`` and ``pr`` verb no door module of its own owns (:data:`dev_lab.dev.forgecli.PR_VERBS`,
:data:`~dev_lab.dev.forgecli.ISSUE_VERBS`) lands here: list, view, create, comment, close, label, lock, reopen,
retarget, edit. ``board`` names the live board wherever ``issue comment|view|lock`` takes a number, and a post on a
retired board is refused first (:func:`dev_lab.dev.boardroll.door`, D656). Split from :mod:`dev_lab.dev.forgecli`
so the dispatch imports this door (and its forge client, admission and notices) only when an issue/PR verb runs, never
to start another verb.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.log import emit

from dev_lab.dev import (
    _forgecli_args,
    boardroll,
    branchnotices,
    forgedraft,
    forgehome,
    forgeissue,
    forgemergecall,
    forgepr,
    forgetask,
    issuecomments,
    issuekind,
    issuetracked,
    pradmit,
    pushwatch,
    seatreview,
    standby,
    taskledger,
    walls,
)
from dev_lab.dev._forgecli_stop import stopped_said
from dev_lab.dev.familymanifest import live_config
from dev_lab.dev.forge import Transport, forge_transport
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import BudgetSpent, ForgeCallFailed, NetworkClock, within
from dev_lab.dev.forgefeedstatus import unheard_notice
from dev_lab.dev.forgelabels import LabelMissing, relabel
from dev_lab.dev.forgepulls import ListingIncomplete, pr_list
from dev_lab.dev.forgestamp import checkout_branch
from dev_lab.dev.forgework import GITHUB, GITHUB_NO_ATTACH, AttachRefused, Client, Comment, Issue, PullRequest, bounded
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.native_session import current, session_of

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

__all__ = ['NOT_ARMED', 'READ_BUDGET_S', 'WRITE_BUDGET_S', 'issue_and_pr']

#: The ``issue`` verbs whose number the board door judges: ``board`` resolves for view/lock/comment, and a post
#: (comment, reopen) on a retired board is refused. Every other verb's number is a plain int the door returns as is.
_BOARD_VERBS: Final = frozenset({'view', 'lock', 'comment', 'reopen'})


def _dispatch(
    client: Client, args: argparse.Namespace, root: Path
) -> Issue | PullRequest | Comment | tuple[Issue | PullRequest, ...]:
    verbs: dict[tuple[str, str], Callable[[], Issue | PullRequest | Comment | tuple[Issue | PullRequest, ...]]] = {
        ('issue', 'list'): lambda: client.issue_list(state=args.state, limit=args.limit, labels=args.label),
        ('issue', 'view'): lambda: client.issue_view(args.number),
        ('issue', 'create'): lambda: _created(client, args, root),
        ('issue', 'comment'): lambda: _commented(client, args),
        ('issue', 'close'): lambda: issuetracked.close(client, root, args.number, None, load_policy(root).integration),
        ('issue', 'label'): lambda: _relabeled(client, args),
        ('issue', 'lock'): lambda: _locked(client, args.number),
        ('pr', 'create'): lambda: client.pr_create(
            args.title, _forgecli_args.declared_body(args), head=args.head, base=args.base, draft=not args.ready
        ),
        ('pr', 'list'): lambda: _pulls(client, args),
        ('pr', 'view'): lambda: client.pr_view(args.number),
        ('pr', 'close'): lambda: forgepr.pr_close(client, args.number, args.reason),
        ('pr', 'reopen'): lambda: forgepr.reopen(client, args.number, args.reason, pull=True),
        ('issue', 'reopen'): lambda: forgepr.reopen(client, args.number, args.reason, pull=False),
        ('pr', 'retarget'): lambda: forgepr.pr_retarget(
            client, args.number, args.base, allowed=forgepr.declared_bases(root), reason=args.reason
        ),
        ('pr', 'edit'): lambda: forgepr.pr_edit(
            client,
            args.number,
            body=args.body,
            append=args.append_line,
            title=args.title,
        ),
    }
    return verbs[args.noun, args.verb]()


def _commented(client: Client, args: argparse.Namespace) -> Comment:
    """Post the comment, then attach each ``--attach`` file to it, printing its link, size and sha256.

    Every file is read and bounded BEFORE the post, and GitHub (no attachment API) is refused there too, so a refusal
    leaves no half-made comment.
    """
    if client.backend is not GITHUB and (why := seatreview.unstamped(args.body, checkout_branch(Path.cwd()))):
        raise AttachRefused(why)
    if args.attach and client.backend is GITHUB:
        raise AttachRefused(GITHUB_NO_ATTACH)
    files: list[tuple[str, bytes]] = []
    for named in args.attach:
        try:
            files.append((Path(named).name, Path(named).read_bytes()))
        except OSError as unread:
            msg = f'--attach {named} cannot be read ({unread}), so nothing was posted. Door: name a readable file'
            raise AttachRefused(msg) from None
        bounded(*files[-1])
    posted = client.issue_comment(args.number, args.body)
    for name, content in files:
        done = client.comment_attach(posted.id, name, content)
        emit(f'attached {done.name} {done.url} sha256={done.sha256} bytes={done.size}', err=args.json)
    return posted


def _locked(client: Client, number: int) -> Issue:
    """Lock issue *number* through :func:`dev_lab.dev.boardroll.locked`; its NOT LOCKED line is the refusal."""
    if (said := boardroll.locked(client, number)).startswith(boardroll.NOT_LOCKED):
        raise boardroll.BoardRefused(said)
    return client.issue_view(number)


def _board(
    args: argparse.Namespace, root: Path, env: Mapping[str, str] | None, transport: Transport, *, posts: bool
) -> str | None:
    """Resolve ``board`` in *args* to the live board's number, and with *posts* refuse a post on a retired board.

    Run twice: resolving first (a number asks nothing), the post check after the local walls, so a text's private
    markers are refused before this door's first forge call.
    """
    if args.noun != 'issue' or args.verb not in _BOARD_VERBS:
        return None
    try:
        args.number = boardroll.door(
            lambda: client_for(root, env=env, transport=transport, repo=args.repo),
            args.number,
            posts=posts and args.verb in {'comment', 'reopen'},
        )
    except boardroll.BoardRefused as refused:
        return str(refused)
    return None


def _pulls(client: Client, args: argparse.Namespace) -> tuple[PullRequest, ...]:
    """EVERY pull in *args.state* (every page read), only those from *args.head* when it is named.

    ``--limit N`` shows the first N and SAYS what it left out; as data (``--json``) a cut list is refused.
    MEASURED 2026-12-01 (a consumer, 57 open): the default cut the list at 30 without a word, and a merge
    train's member list was built from the short read.
    """
    listed = tuple(pull for pull in pr_list(client, state=args.state) if args.head in {None, pull.head})
    if args.limit is None or len(listed) <= args.limit:
        return listed
    said = f'pr list: {args.limit} of {len(listed)} {args.state} pull requests'
    if args.json:
        msg = f'{said} would be listed -- a list read as data is whole: drop --limit (every one is the default)'
        raise ListingIncomplete(msg)
    emit(f'[forge] {said} shown; drop --limit (or raise it to {len(listed)}) to show the rest', err=True)
    return listed[: args.limit]


def _created(client: Client, args: argparse.Namespace, root: Path) -> Issue:
    """Open the issue; one labeled :data:`~dev_lab.dev.issuetracked.TRACKED` only when its body is a plan."""
    if issuetracked.TRACKED in args.label and (said := issuetracked.plan_refusal('the issue', args.body)):
        raise issuetracked.TrackedRefused(said)
    return issuekind.create(client, args.title, args.body, args.kind, [*args.label, *_subscription(root)])


def _subscription(root: Path) -> tuple[str, ...]:
    """``task:<slug>`` when *root* is on a head ``pr/<slug>/<feature>``: the task hears the issue it opened."""
    slug = taskledger.slug_on(taskledger.branch_of(root))
    return () if slug is None else (f'task:{slug}',)


def _relabeled(client: Client, args: argparse.Namespace) -> Issue:
    """Relabel issue *args.number* (:func:`~dev_lab.dev.forgelabels.relabel`) and show it as it now stands.

    Adding :data:`~dev_lab.dev.issuetracked.TRACKED` is refused unless the body is a plan.
    """
    if issuetracked.TRACKED in args.add:
        issuetracked.tracking(client, args.number)
    relabel(client, args.number, add=args.add, remove=args.remove)
    return client.issue_view(args.number)


def _show(
    args: argparse.Namespace,
    result: Issue | PullRequest | Comment | tuple[Issue | PullRequest, ...],
    *,
    thread: Sequence[issuecomments.IssueComment] | None = (),
    unread: str | None = None,
) -> None:
    """Print *result* (JSON with ``--json``); an issue verb that subscribed a task nobody hears says so.

    A view's JSON carries its *thread* as ``comments``, or ``comments_unavailable`` (*unread*) when it was not read.
    """
    items = result if isinstance(result, tuple) else (result,)
    if args.json:
        data = [dataclasses.asdict(item) for item in items]
        if args.verb == 'view':
            said = [dataclasses.asdict(one) for one in thread or ()]
            data[0] |= {'comments_unavailable': unread} if unread else {'comments': said}
        emit(json.dumps(data if isinstance(result, tuple) else data[0], indent=2))
    else:
        for item in items:
            emit(_render(item))
    if args.noun == 'issue' and (said := unheard_notice(_forgecli_args.labels(args))):
        emit(f'[forge] {said}', err=True)  # TASK-HEARS-ITS-FORGE-EVENTS: a subscription nobody hears is said


def _record_standby(args: argparse.Namespace, result: object, root: Path, env: Mapping[str, str] | None) -> None:
    """A standby comment this session posted is recorded for the stop hook (STANDBY-IS-RESTING)."""
    if isinstance(result, Comment) and standby.posted(args.body) and (who := session_of(env)):
        walls.standby(root, issue=result.url, session=who)


def _render(item: Issue | PullRequest | Comment) -> str:
    if isinstance(item, Comment):
        return item.url
    if isinstance(item, PullRequest):
        return f'#{item.number} [{item.state}] {item.head} -> {item.base}  {item.title}  {item.url}'
    return f'#{item.number} [{item.state}] {item.title}  {item.url}'


#: What ``pr create`` says when it arms nothing (B58, 2026-12-10): ``--ready`` armed GitHub's native auto-merge
#: unasked, so a head merged the moment its required checks went green, outside merge-ready's one decision.
NOT_ARMED: Final = (
    "auto-merge NOT armed (pass --auto-merge to arm the forge's native auto-merge); "
    'merge-ready merges the head once every condition stands'
)
#: The whole time a reading verb (``view``, ``list``) may wait on the forge: one full 30 s attempt and a cut second.
#: v1 #2: reads hung 90-120 s without a word -- three 30 s socket timeouts and two backoffs, the retry loop's whole
#: bound, while the forge did not answer. Past the budget the verb ends, naming what each attempt measured.
READ_BUDGET_S: Final = 45.0
#: The whole time any other issue/PR verb -- a WRITE: ``pr create`` with its admission reads before the POST and
#: its auto-merge after, ``pr edit``, ``retarget``, ``close`` -- may wait on the forge. Measured 2026-12-01: the
#: read budget left the writes out, so a create waited on every 30 s socket and every retry with no sum. ``issue
#: comment`` stood under the read budget until 2026-12-27: on a loaded box its admission reads spent the 45 s and the
#: comment was never sent.
WRITE_BUDGET_S: Final = 180.0


def _reads(verb: str) -> bool:
    return verb in {'view', 'list'}


def _say_archived(root: Path, client: Client | None, stopped: BaseException) -> None:
    """Say an "archived" refusal with the catalogued home (:func:`~dev_lab.dev.forgehome.archived_line`)."""
    if not isinstance(stopped, ForgeCallFailed) or client is None:
        return
    output = stopped.report.attempts[-1].output if stopped.report.attempts else ''
    where = forgehome.home(root, client.forge, live_config(None))
    if said := forgehome.archived_line(f'{stopped} {output}', where):
        emit(f'[forge] {said}', err=True)


def issue_and_pr(
    argv: Sequence[str] | None = None,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    transport: Transport = forge_transport,
    budget_s: float = READ_BUDGET_S,
    write_budget_s: float = WRITE_BUDGET_S,
) -> int:
    """``python -m dev_lab.dev.forge issue|pr <verb> ...`` (:mod:`forgework`); exit 1 with netverb's remedy.

    ``view`` and ``list`` end within *budget_s* (:data:`READ_BUDGET_S`), naming the cause;
    every other verb's forge waits end within *write_budget_s* (:data:`WRITE_BUDGET_S`).
    """
    parser = _forgecli_args.parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    budget = budget_s if _reads(args.verb) else write_budget_s
    clock = NetworkClock()  # local git work (pr create's trial walk) is set aside, off the budget
    transport = within(transport, clock() + budget, f'forge {args.noun} {args.verb}', budget, now=clock)
    refused = (
        _board(args, root, env, transport, posts=False)
        or _forgecli_args.refused(parser, args, root, env, transport)
        or _board(args, root, env, transport, posts=True)
    )
    if refused is not None:
        emit(refused, err=True)
        walls.refused_text(root, refused, reason=f'forge {args.noun} {args.verb}')
        return 1
    client: Client | None = None
    try:
        client = client_for(root, env=env, transport=transport, repo=args.repo)
        if (args.noun, args.verb) == ('pr', 'create') and (
            said := forgetask.head_advice(args.head, root)
            + pradmit.create_advice(root, client, head=args.head, base=args.base, aside=clock.aside)
        ):
            lines = [f'{pradmit.ADMISSION}: {line}' for line in said]
            emit('\n'.join(f'[forge] {line}' for line in lines), err=True)
            args.body = '\n\n'.join([*([args.body] if args.body else []), '\n'.join(lines)])
        result = _dispatch(client, args, root)
        viewed = args.verb == 'view'
        thread, unread = issuecomments.comments_unread(client, args.number) if viewed else ((), None)
        if (args.noun, args.verb) == ('pr', 'create') and isinstance(result, PullRequest):
            armed = forgemergecall.auto_merge(client, result.number) if args.auto_merge else NOT_ARMED
            emit(f'[forge] {armed}', err=True)
            if head := result.head_sha or pushwatch.pushed_sha(root, f'refs/remotes/origin/{result.head}'):
                emit(f'[forge] {pushwatch.heard_line(head)}', err=True)  # PUSHED-HEAD-IS-WATCHED
    except (
        ForgeCallFailed, BudgetSpent, LabelMissing, ListingIncomplete, KeyError, TypeError, ValueError, SystemExit,
    ) as stopped:  # fmt: skip
        _say_archived(root, client, stopped)
        return stopped_said(args, stopped)
    if unread is not None:  # EVERY-WALL-TEACHES: an unread thread is said, never shown as an empty one
        emit(f'[forge] COMMENTS UNREAD on #{args.number}: {unread}', err=True)
    _show(args, result, thread=thread, unread=unread)  # the opened PR is printed before a later step can end it
    if thread and not args.json:
        emit('\n\n'.join(map(forgeissue.shown, thread)))
    forgetask.record(args, result, root)
    _record_standby(args, result, root, env)
    if (args.noun, args.verb) == ('pr', 'create') and isinstance(result, PullRequest):
        emit(forgedraft.opened_line(result))  # the exact next step for a draft, on stdout (D53)
    if (args.noun, args.verb) == ('pr', 'create') and (
        said := branchnotices.report(root, [args.head], current(env), client=client)
    ):
        emit(said, err=True)
    return 0


__provenance__ = ('original',)
