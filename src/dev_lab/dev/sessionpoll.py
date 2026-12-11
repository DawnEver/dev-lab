"""TASK-HEARS-ITS-FORGE-EVENTS, one read: a session PR as the forge holds it, its reds, its one green, and one poll.

The session watch (:mod:`dev_lab.dev.forgewatch`) and the machine forge hearer (:mod:`dev_lab.dev.forgefeed`) both
read a session's PRs through :func:`poll_session`; the ``Stop`` gate's red check reads :func:`pull_of` and
:func:`reds`. Each line said is recorded as heard (:func:`dev_lab.dev.sessionprs.hear`), so no reader repeats it.
"""

from __future__ import annotations

import urllib.parse
from typing import TYPE_CHECKING, Final

from dev_lab.dev import sessionprs
from dev_lab.dev.forgecontexts import CONTEXT_PREFIX
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgepulls import ListingIncomplete, pr_by_head, pr_list
from dev_lab.dev.forgestatus import CommitStatus, status_list
from dev_lab.dev.partfacts import failures_door
from dev_lab.dev.platformparts import BASE
from dev_lab.dev.producer import Owner, owner_of

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client, PullRequest

__all__ = ['RED', 'REQUIRED', 'TESTS', 'green', 'poll_session', 'pull_of', 'red_line', 'reds']

_NOT_FOUND: Final = 404
#: The context prefix a part's verdict is posted under.
TESTS: Final = 'tests/'
#: The states a check reads red in, on both forges.
RED: Final = frozenset({'failure', 'error'})


def _branch(client: Client, name: str) -> dict | None:
    """The forge's record of branch *name*; ``None`` when it is gone."""
    try:
        return client.call('GET', f'{client.repo}/branches/{urllib.parse.quote(name, safe="/")}')
    except ForgeCallFailed as failed:
        if failed.report.attempts and failed.report.attempts[-1].returncode == _NOT_FOUND:
            return None
        raise


def pull_of(session: str, row: sessionprs.Row, client: Client) -> tuple[sessionprs.Row, PullRequest | None]:
    """*row*'s PR as the forge holds it, ``None`` when it has none.

    A branch row is resolved to its open PR, else to its newest PR into the default branch in any state (a
    merge no watch saw); with none, a protected or gone branch can never have one and the row is closed with
    the reason, while a live lane branch stays pending (:func:`~dev_lab.dev.sessionprs.pending_rows`).
    """
    if row.number:
        return row, client.pr_view(row.number)
    found = [pr for pr in pr_list(client) if pr.head == row.branch]
    pr = max(found, key=lambda one: one.number) if found else None
    if pr is None:
        pr = pr_by_head(client, row.branch, str(client.call('GET', client.repo)['default_branch']))
    if pr is not None:
        return sessionprs.resolve(session, row, pr.number), pr
    branch = _branch(client, row.branch)
    if branch is None:
        return sessionprs.close(session, row, 'closed', reason='the branch is gone and no PR had it as head'), None
    if branch.get('protected'):
        return sessionprs.close(session, row, 'closed', reason='a protected branch, never a PR head'), None
    return row, None


def reds(statuses: Sequence[CommitStatus]) -> list[CommitStatus]:
    """The red checks among *statuses* the author owns: ``class=code`` or naming no class (fail closed).

    W5 (dev-lab#644): an ``error`` naming another class (environment, scheduling, a part refusal...) is requeued by
    its class (:mod:`dev_lab.dev.requeue`) and is never the session's red to fix.
    """
    return [status for status in statuses if status.state in RED and _authors(status)]


def red_line(sha: str, status: CommitStatus) -> str:
    """*status* as an event line; a part's ``failure`` ends with its door: its record and the verb that reads it."""
    line = f'{status.context} {status.state} {status.description}'.rstrip()
    if status.state != 'failure' or not status.context.startswith(TESTS):
        return line
    record = f' record {status.url};' if status.url else ''
    return f'{line} -- door:{record} {failures_door(sha, status.context.removeprefix(TESTS))}'


def _authors(status: CommitStatus) -> bool:
    return owner_of(status.state, status.description) in {None, Owner.CODE}


#: The contexts a head is never green without: the base test part, whatever else has already ended.
REQUIRED: Final = (f'{CONTEXT_PREFIX}{BASE}',)


def green(statuses: Sequence[CommitStatus]) -> bool | None:
    """THE ONE GREEN of both watches: every :data:`REQUIRED` context and every posted test status ended ``success``.

    ``False`` once a posted test status is red; ``None`` while a required context is absent or a test status pends
    (2026-11-14: the sha watch said ``green`` on ``tests/security`` alone while ``tests/base`` was unclaimed).
    """
    posted = {s.context: s for s in statuses if s.context.startswith(TESTS)}
    if reds(list(posted.values())):
        return False
    latest = {context: s.state for context, s in posted.items()}
    if all(c in latest for c in REQUIRED) and all(state == 'success' for state in latest.values()):
        return True
    return None


def _poll(session: str, row: sessionprs.Row, client: Client, say: Callable[[str], None], seen: set[str]) -> bool:
    """Say each new change on *row*; whether it is still open."""
    row, pr = pull_of(session, row, client)
    if pr is None:
        if row.done:
            _say_once(session, f'{row.key} {row.done}: {row.reason}', say, seen)
        return False
    if pr.merged or pr.state == 'closed':
        done = 'merged' if pr.merged else 'closed'
        sessionprs.close(session, row, done)
        _say_once(session, f'{row.key} {done}', say, seen)
        return False
    statuses = status_list(client, pr.head_sha) if pr.head_sha else ()
    lines = [f'{row.key} {pr.head_sha[:12]} {red_line(pr.head_sha, s)}' for s in reds(statuses)]
    if green(statuses) is True:
        lines.append(f'{row.key} {pr.head_sha[:12]} green')
    for line in lines:
        _say_once(session, line, say, seen)
    return True


def _say_once(session: str, line: str, say: Callable[[str], None], seen: set[str]) -> None:
    """Say *line* unless this session already heard it (persisted: a re-armed watch repeats nothing)."""
    if line not in seen:
        seen.add(line)
        sessionprs.hear(session, line)
        say(line)


def poll_session(
    session: str,
    *,
    clients: Callable[[Forge], Client],
    say: Callable[[str], None],
    seen: set[str],
    faults: list[str] | None = None,
    spent: Callable[[], bool] | None = None,
) -> int:
    """ONE read of every open or pending PR of *session*, saying each change not in *seen*; how many are still open.

    The session watch and the machine forge hearer (:mod:`dev_lab.dev.forgefeed`) both poll through it. A row the
    forge cannot answer -- unreadable, or a listing that does not hold its PR (:class:`ListingIncomplete`) -- is
    isolated to that row: said once to the session, appended to *faults* (row, branch, the error), and read again
    next poll; it never stops the other rows.
    """
    live = 0
    for index, row in enumerate((*sessionprs.open_rows(session), *sessionprs.pending_rows(session))):
        if index and spent is not None and spent():  # the tick's budget: the rest is read next tick
            live += 1
            continue
        try:
            live += _poll(session, row, clients(row.forge), say, seen)
        except (ForgeCallFailed, ListingIncomplete, ValueError) as failed:
            live += 1  # an unreadable PR is still open: read again next poll
            first = str(failed).splitlines()[0] if str(failed) else type(failed).__name__
            _say_once(session, f'{row.key} unreadable: {first}', say, seen)
            if faults is not None:
                faults.append(f'session {session} row {row.key} branch {row.branch}: {type(failed).__name__}: {first}')
    return live


# ORIGINAL: split from forgewatch: one read of a session's PRs, shared by both watchers (2026-11-15)
__provenance__ = ('original',)
