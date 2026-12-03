"""``python -m dev_lab.dev.forge <noun> <verb>`` -- the one noun dispatch over the ``forge*`` doors.

``status`` for commit statuses, ``issue claim|status|comments|comments-since|comment-view|view --comments``
for derived issue state and comment reads (a bare ``issue view N`` prints the thread too), ``auth`` for the token,
``protect plan|check|apply`` for the declared branch protection,
``publish`` for the status outbox, ``records`` for
run records, ``run show <sha>`` for what a cluster run published (each round's losses, the final
failing ids), ``run supersede|withdraw --ref <ref>`` to settle or withdraw a ref's claims,
``tick`` for requests and claims, ``queue`` for the read-only status view, ``route <record>``
for failure routing and ``serve`` for the whole harness sequence, ``sync`` / ``integration``
for the branch flow, ``tidy`` for declared issue hygiene, ``hosts retire HOST`` to drop a host card,
``request <producer> --sha <sha>`` to publish a request,
``pr close-landed [N...]`` to close landed PRs, ``pr close-superseded N... --by <M|sha>``
to close salvaged ones (neither deletes a branch),
``cancel-stuck <sha>`` for the forge's own stuck tasks, ``watch <sha>`` to follow a verdict read-only,
``ci logs|artifact <sha|pr:N|run:ID>`` to read a CI run's job logs and artifacts (read-only),
``notices`` for a session's PR notices, ``review again <pr>`` to have a PR reviewed again,
``review takeover|plan <sha>`` for a session's advisory review, ``review verdict|override|queue|lenses`` for
the seat first review, ``security release <pr> --why`` for a head's new
security exemptions, ``headgate run --pr <N>`` for a PR head's gate statuses, ``secrets sync --task <task>`` for
a task's key bundle on every declared repo; anything else is the issue/PR door. The verbs
live in the sibling modules, which import :mod:`forge`, so :mod:`forge` reaches this module only from its
entry point.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final

from lab_commons.hpc.retired import refusal
from lab_commons.log import emit

from dev_lab.dev import (
    _forgecli_args,
    branchnotices,
    forgeadmission,
    forgeauth,
    forgebreakglass,
    forgeci,
    forgedeadline,
    forgedraft,
    forgefirstreview_cli,
    forgegittimeout,
    forgeheadgate,
    forgehold,
    forgehosts,
    forgeintegration,
    forgeissue,
    forgelabel,
    forgemergecall,
    forgemergeready,
    forgenotice,
    forgeoutbox,
    forgepr,
    forgeprotect,
    forgepublish,
    forgequeue,
    forgerecords,
    forgereview_bundle,
    forgeroute,
    forgerunshow,
    forgesecrets,
    forgesecurity,
    forgeserve,
    forgestatus,
    forgestuck,
    forgesync,
    forgetakeover,
    forgetask,
    forgetaskplan,
    forgetick,
    forgetidy,
    forgetrain,
    forgetry,
    forgewatch,
    issuekind,
    issuetracked,
    lockpins,
    metrics,
    pradmit,
    prcontinue,
    prcurrent,
    prlanded,
    prsuperseded,
    pushwatch,
    servelock,
    standby,
    walls,
)
from dev_lab.dev._forgecli_stop import stopped_said
from dev_lab.dev.checkout import git_out
from dev_lab.dev.forge import Transport, forge_transport
from dev_lab.dev.forgeclient import client_for
from dev_lab.dev.forgefailure import BudgetSpent, ForgeCallFailed, NetworkClock, within
from dev_lab.dev.forgefeedstatus import unheard_notice
from dev_lab.dev.forgegates import ready_walls
from dev_lab.dev.forgelabels import LabelMissing, relabel
from dev_lab.dev.forgepulls import ListingIncomplete, pr_list
from dev_lab.dev.forgework import GITHUB, GITHUB_NO_ATTACH, AttachRefused, Client, Comment, Issue, PullRequest, bounded
from dev_lab.dev.lanepolicy import load_policy
from dev_lab.dev.native_session import current, session_of
from dev_lab.dev.venvpath import current_os_name, remedy_interpreter

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

__all__ = ['ISSUE_VERBS', 'NOUNS', 'PR_VERBS', 'issue_and_pr', 'main']

#: ``forge review``'s doors by verb; every other verb is :mod:`~dev_lab.dev.forgetakeover`'s.
_REVIEW = {'judge': forgereview_bundle.main} | dict.fromkeys(forgefirstreview_cli.VERBS, forgefirstreview_cli.main)
NOUNS: dict[str, Callable[[list[str]], int]] = {
    'admission': forgeadmission.main,
    'auth': forgeauth.main,
    'breakglass': forgebreakglass.wave_main,
    'ci': forgeci.main,
    'status': forgestatus.main,
    'protect': forgeprotect.main,
    'publish': forgeoutbox.main,
    'records': forgerecords.main,
    'run': forgerunshow.main,
    'route': forgeroute.main,
    'serve': lambda argv: servelock.locked(argv, forgeserve.main),
    'tick': forgetick.main,
    'queue': forgequeue.main,
    'task': forgetaskplan.task_main,
    'sync': forgesync.main,
    'integration': forgeintegration.main,
    'merge': forgemergeready.main,
    'notices': forgenotice.main,
    'review': lambda argv: _REVIEW.get(argv[0] if argv else '', forgetakeover.main)(argv),
    'secrets': forgesecrets.main,
    'label': forgelabel.main,
    'headgate': forgeheadgate.main,
    'security': forgesecurity.main,
    'tidy': forgetidy.main,
    'hosts': forgehosts.main,
    'request': forgepublish.main,
    'cancel-stuck': forgestuck.main,
    'train': forgetrain.main,
    'try': forgetry.main,
    'watch': forgewatch.main,
}


def _ready_refusals(root: Path, client: Client, pull: PullRequest) -> list[str]:
    """The ready door's judgment: a current head (:mod:`prcurrent`) inside its task's scope (TASK-SCOPE)."""
    return [*prcurrent.ready_refusals(root, client, pull), *forgetaskplan.scope_refusals(root, client, pull)]


#: The ``pr`` verbs owned by a door module of their own; every other ``pr`` verb is the issue/PR door's.
PR_VERBS: dict[str, Callable[[list[str]], int]] = {
    'breakglass': forgebreakglass.merge_main,
    'close-landed': prlanded.main,
    'close-superseded': prsuperseded.main,
    'continue': prcontinue.main,
    'ready': lambda argv: forgedraft.main(['ready', *argv], judge=_ready_refusals, gates=ready_walls),
    'draft': lambda argv: forgedraft.main(['draft', *argv], judge=prcurrent.ready_refusals),
    'hold': lambda argv: forgehold.main(['hold', *argv]),
    'release': lambda argv: forgehold.main(['release', *argv]),
}

#: The ``issue`` verbs :mod:`forgeissue` owns; every other ``issue`` verb is the issue/PR door's.
ISSUE_VERBS = frozenset({'claim', 'status', 'comments', 'comments-since', 'comment-view'})


def main(argv: Sequence[str], *, deadline_s: float = forgedeadline.DEADLINE_S) -> int:
    """Route *argv* to the door owning its noun; returns that door's exit code, a hand verb's success logged.

    The verb ends within *deadline_s* (:mod:`dev_lab.dev.forgedeadline`), naming the phase it was stopped in.
    """
    if _stopped_behind_lock(argv):  # local and quick: said before the deadline clock starts
        return 1
    code = forgedeadline.bounded(
        lambda: forgegittimeout.bounded(lambda: _route(list(argv))),
        argv,
        deadline_s=deadline_s,
    )
    if code == 0:
        metrics.hand_action(Path.cwd(), argv)
    return code


#: The verbs an environment behind its lock only WARNS: reads, and the host loops that follow their own lock.
_RUN_ON_BEHIND: Final = frozenset({'queue', 'watch', 'ci', 'notices', 'records', 'serve', 'tick'})
_READ_VERBS: Final = frozenset({('pr', 'view'), ('pr', 'list'), ('issue', 'view'), ('issue', 'list')})


def env_behind_lock(args: Sequence[str], cwd: Path) -> tuple[str, bool] | None:
    """ENV-BEHIND-LOCK: this interpreter's git-installed family deps against the uv.lock of *cwd*'s checkout.

    Consumer v1 #1480/#1923: a seat ran ``forge pr create`` from the main checkout's interpreter, older than its
    lane's lock, and old code ran to the deadline unheard. :func:`lockpins.lock_freshness` (verify's check) is
    asked at verb start -- local, no network; the line, and whether the verb stops (a write) or runs on (a read).
    """
    top = (git_out(cwd, 'rev-parse', '--show-toplevel') or '').strip()
    if not top or not (stale := lockpins.lock_freshness(Path(top))):
        return None
    root = Path(top)
    own = remedy_interpreter(root, os_name=current_os_name())
    said = (f'ENV-BEHIND-LOCK: forge {" ".join(args[:2])} would run older code than {root.as_posix()} locks: '
            f'{stale} Or follow the checkout: {own} -m dev_lab.dev.venvfollow --root {root.as_posix()}')  # fmt: skip
    return said, not ((args[:1] and args[0] in _RUN_ON_BEHIND) or tuple(args[:2]) in _READ_VERBS)


def _stopped_behind_lock(args: Sequence[str]) -> bool:
    """Say :func:`env_behind_lock` at verb start; whether the verb stops there (a write, its wall recorded)."""
    if (behind := env_behind_lock(args, Path.cwd())) is None:
        return False
    said, stops = behind
    emit(said if stops else f'{said} (a read: it runs on)', err=True)
    if stops:
        walls.refused_text(Path.cwd(), said, reason=f'forge {" ".join(args[:2])}')
    return stops


def _route(args: list[str]) -> int:
    unknown = _forgecli_args.unknown_pr_verb(args[1:2]) if args[:1] == ['pr'] else None
    if args[:1] and (retired := refusal('forge', args[0]) or unknown):
        emit(retired, err=True)
        return 2
    if args[:1] and args[0] in NOUNS:
        if refused := next(filter(None, (refusal(f'forge {args[0]}', w.split('=', 1)[0]) for w in args[1:])), None):
            emit(refused, err=True)
            return 2
        return NOUNS[args[0]](args[1:])
    if args[:1] == ['pr'] and args[1:2] and args[1] in PR_VERBS:
        return PR_VERBS[args[1]](args[2:])
    if args[:1] == ['issue'] and ((args[1:2] and args[1] in ISSUE_VERBS) or _threaded(args)):
        return forgeissue.main(args[1:])
    return issue_and_pr(args)


def _threaded(args: Sequence[str]) -> bool:
    """``issue view N --comments``: the issue WITH its thread is :mod:`forgeissue`'s; the bare view stays here."""
    return args[1:2] == ['view'] and '--comments' in args


def _dispatch(
    client: Client, args: argparse.Namespace, root: Path
) -> Issue | PullRequest | Comment | tuple[Issue | PullRequest, ...]:
    verbs: dict[tuple[str, str], Callable[[], Issue | PullRequest | Comment | tuple[Issue | PullRequest, ...]]] = {
        ('issue', 'list'): lambda: client.issue_list(state=args.state, limit=args.limit, labels=args.label),
        ('issue', 'view'): lambda: client.issue_view(args.number),
        ('issue', 'create'): lambda: _created(client, args),
        ('issue', 'comment'): lambda: _commented(client, args),
        ('issue', 'close'): lambda: issuetracked.close(
            client, root, args.number, args.verified, load_policy(root).integration
        ),
        ('issue', 'label'): lambda: _relabeled(client, args),
        ('pr', 'create'): lambda: client.pr_create(
            args.title, _declared_body(args), head=args.head, base=args.base, draft=not args.ready
        ),
        ('pr', 'list'): lambda: _pulls(client, args),
        ('pr', 'view'): lambda: client.pr_view(args.number),
        ('pr', 'close'): lambda: forgepr.pr_close(client, args.number, args.reason),
        ('pr', 'retarget'): lambda: forgepr.pr_retarget(
            client, args.number, args.base, allowed=forgepr.declared_bases(root), reason=args.reason
        ),
        ('pr', 'edit'): lambda: forgepr.pr_edit(
            client,
            args.number,
            body=forgepr.edit_text(args) if args.body_file else None,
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


def _created(client: Client, args: argparse.Namespace) -> Issue:
    """Open the issue; one labeled :data:`~dev_lab.dev.issuetracked.TRACKED` only when its body is a plan."""
    if issuetracked.TRACKED in args.label and (said := issuetracked.plan_refusal('the issue', args.body)):
        raise issuetracked.TrackedRefused(said)
    return issuekind.create(client, args.title, args.body, args.kind, args.label)


def _relabeled(client: Client, args: argparse.Namespace) -> Issue:
    """Relabel issue *args.number* (:func:`~dev_lab.dev.forgelabels.relabel`) and show it as it now stands.

    Adding :data:`~dev_lab.dev.issuetracked.TRACKED` is refused unless the body is a plan.
    """
    if issuetracked.TRACKED in args.add:
        issuetracked.tracking(client, args.number)
    relabel(client, args.number, add=args.add, remove=args.remove)
    return client.issue_view(args.number)


def _labels(args: argparse.Namespace) -> Sequence[str]:
    """The labels an issue verb names: ``label --add`` and ``list``/``create --label``; the other verbs name none."""
    if args.verb == 'label':
        return args.add
    return args.label if args.verb in {'list', 'create'} else ()


def _show(args: argparse.Namespace, result: Issue | PullRequest | Comment | tuple[Issue | PullRequest, ...]) -> None:
    """Print *result* (JSON with ``--json``); an issue verb that subscribed a task nobody hears says so."""
    items = result if isinstance(result, tuple) else (result,)
    if args.json:
        data = [dataclasses.asdict(item) for item in items]
        emit(json.dumps(data if isinstance(result, tuple) else data[0], indent=2))
    else:
        for item in items:
            emit(_render(item))
    if args.noun == 'issue' and (said := unheard_notice(_labels(args))):
        emit(f'[forge] {said}', err=True)  # TASK-HEARS-ITS-FORGE-EVENTS: a subscription nobody hears is said


def _record_standby(args: argparse.Namespace, result: object, root: Path, env: Mapping[str, str] | None) -> None:
    """A standby comment this session posted is recorded for the stop hook (STANDBY-IS-RESTING)."""
    if isinstance(result, Comment) and standby.posted(args.body) and (who := session_of(env)):
        walls.standby(root, issue=result.url, session=who)


def _declared_body(args: argparse.Namespace) -> str:
    """*args*' PR body, with :data:`~dev_lab.dev.forgedraft.READY_WHEN` as its last line when the author declared it."""
    if not args.ready_when_current:
        return args.body
    return '\n\n'.join([*([args.body] if args.body else []), forgedraft.READY_WHEN])


def _render(item: Issue | PullRequest | Comment) -> str:
    if isinstance(item, Comment):
        return item.url
    if isinstance(item, PullRequest):
        return f'#{item.number} [{item.state}] {item.head} -> {item.base}  {item.title}  {item.url}'
    return f'#{item.number} [{item.state}] {item.title}  {item.url}'


#: The whole time an issue verb (or ``pr view``) may wait on the forge: one full 30 s attempt and a cut second.
#: v1 #2: reads hung 90-120 s without a word -- three 30 s socket timeouts and two backoffs, the retry loop's whole
#: bound, while the forge did not answer. Past the budget the verb ends, naming what each attempt measured.
READ_BUDGET_S: Final = 45.0
#: The whole time any other issue/PR verb -- a WRITE: ``pr create`` with its admission reads before the POST and
#: its auto-merge after, ``pr edit``, ``retarget``, ``close`` -- may wait on the forge. Measured 2026-12-01: the
#: read budget left the writes out, so a create waited on every 30 s socket and every retry with no sum.
WRITE_BUDGET_S: Final = 180.0


def _budgeted(noun: str, verb: str) -> bool:
    return noun == 'issue' or (noun, verb) in {('pr', 'view'), ('pr', 'list')}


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

    An issue verb, ``pr view`` and ``pr list`` end within *budget_s* (:data:`READ_BUDGET_S`), naming the cause;
    every other verb's forge waits end within *write_budget_s* (:data:`WRITE_BUDGET_S`).
    """
    parser = _forgecli_args.parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    root = Path.cwd() if cwd is None else cwd
    budget = budget_s if _budgeted(args.noun, args.verb) else write_budget_s
    clock = NetworkClock()  # local git work (pr create's trial walk) is set aside, off the budget
    transport = within(transport, clock() + budget, f'forge {args.noun} {args.verb}', budget, now=clock)
    if (refused := _forgecli_args.refused(parser, args, root, env, transport)) is not None:
        emit(refused, err=True)
        walls.refused_text(root, refused, reason=f'forge {args.noun} {args.verb}')
        return 1
    try:
        client = client_for(root, env=env, transport=transport)
        if (args.noun, args.verb) == ('pr', 'create') and (
            said := forgetask.head_advice(args.head, root)
            + pradmit.create_advice(root, client, head=args.head, base=args.base, aside=clock.aside)
        ):
            lines = [f'{pradmit.ADMISSION}: {line}' for line in said]
            emit('\n'.join(f'[forge] {line}' for line in lines), err=True)
            args.body = '\n\n'.join([*([args.body] if args.body else []), '\n'.join(lines)])
        result = _dispatch(client, args, root)
        viewed = (args.noun, args.verb) == ('issue', 'view') and not args.json
        thread = forgeissue.issue_comments(client, args.number) if viewed else ()
        if (args.noun, args.verb) == ('pr', 'create') and isinstance(result, PullRequest):
            emit(f'[forge] {forgemergecall.auto_merge(client, result.number)}', err=True)
            if head := result.head_sha or pushwatch.pushed_sha(root, f'refs/remotes/origin/{result.head}'):
                emit(f'[forge] {pushwatch.heard_line(head)}', err=True)  # PUSHED-HEAD-IS-WATCHED
    except (
        ForgeCallFailed, BudgetSpent, LabelMissing, ListingIncomplete, KeyError, TypeError, ValueError, SystemExit,
    ) as stopped:  # fmt: skip
        return stopped_said(args, stopped)
    _show(args, result)  # the opened PR is printed before any later step can end the process
    if thread:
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
