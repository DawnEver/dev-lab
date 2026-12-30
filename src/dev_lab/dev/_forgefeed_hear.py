"""The forge hearer's feed pass: each declared repository read once, each changed thread routed to its listeners.

Its tasks' queues and the inboxes of the sessions subscribed to it (never its own poster's); the tick that calls
it is :func:`dev_lab.dev.forgefeed.poll_once`.

BOARD-SEAT-WAKE: a changed issue labeled :data:`BOARD` has its new comments read (one read per changed board, from
its own cursor); a comment line opening ``**<SEAT>:**`` or ``**<SEAT> or <SEAT>:**`` (:data:`SEAT_LINE`), each SEAT
a seat the task ledger assigns (:func:`ledger_seats`), wakes every session here whose subscribed tasks that seat
holds (:func:`session_seats`) with the comment's id and first line -- once per session (:func:`wake`).

MAIL (PROPOSED): a changed issue labeled :data:`~dev_lab.dev.mailgitea.MAILBOX` is an addressee's inbox; each
new message on it is delivered WHOLE to every session here whose subscribed tasks hold that seat, or whose id it is,
once per session (:func:`hear_mailbox`).

SERVER MAIL (toolchain B161, D267: the primary path between hosts): with a server mailbox declared
(:func:`~dev_lab.dev.mailserver.server_for`), a thread beside the tick (:mod:`dev_lab.dev._forgefeed_mail`) beats
every session here as live and hearing it, then reads the server for each seat and session id held here, past a machine
cursor (:func:`hear_server`); each message is delivered WHOLE once per session through the same inbox door and
receipted on the server (``mail status``). A ``ping`` is answered by the hearer itself with a ``pong``
(:func:`dev_lab.dev.mailtransport.pong`), never shown to the agent.
"""

from __future__ import annotations

import contextlib
import functools
import json
import re
import time
from typing import TYPE_CHECKING, Final

from lab_commons import home as _home

from dev_lab.dev import (
    _forgefeed_inbox,
    mailgitea,
    mailserver,
    mailtransport,
    native_session,
    sessionfeed,
    sessionprs,
    taskjournal,
    taskledger,
)
from dev_lab.dev.forgefailure import ForgeCallFailed
from dev_lab.dev.forgethreads import Thread, feed_dir, is_own, own, read_feed, read_json, route
from dev_lab.dev.issuecomments import IssueComment, issue_comments
from dev_lab.dev.mailtransport import MailTransport

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping
    from pathlib import Path

    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client


#: The label of a board issue: its comments are read for the seats they name.
BOARD: Final = 'board'
#: A line naming seats: ``**<SEAT>:**`` or ``**<SEAT> or <SEAT>:**`` at its start.
SEAT_LINE: Final = re.compile(r'^\*\*(?P<names>[^*\n]+?):\*\*', re.MULTILINE)


def ledger_seats() -> dict[str, str]:
    """Open task slug -> its seat, for every open task of the machine's ledger with a seat; empty without a ledger."""
    try:
        root = taskledger.ledger()
    except OSError, ValueError, taskledger.LedgerUnresolvedError:
        return {}
    seats: dict[str, str] = {}
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith('.')):
        with contextlib.suppress(OSError, ValueError):
            found = taskjournal.record(folder, strict=False)
            if found is not None and found.status == 'open' and (seat := found.fields.get('seat', '').strip()):
                seats[folder.name] = seat
    return seats


def named_seats(body: str, seats: Iterable[str]) -> set[str]:
    """The seats *body* names on a :data:`SEAT_LINE`, only those among *seats*."""
    known = set(seats)
    named = {one.strip() for found in SEAT_LINE.finditer(body) for one in found['names'].split(' or ')}
    return named & known


def session_seats(subs: dict[str, sessionfeed.Subs], by_task: dict[str, str]) -> dict[str, set[str]]:
    """Session -> the seats it answers for: those it sent mail under, and its tasks' (*by_task*: slug -> seat).

    A seat it only follows is left to the session that IS that seat, once one said so and this one said it is another
    (toolchain B388: one message woke 13 sessions of a machine). A seat nobody claimed reaches every follower.
    """
    claimed = {seat for sub in subs.values() for seat in sub.seats}
    return {
        s: sub.seats | {by_task[t] for t in sub.tasks if t in by_task and not (sub.seats and by_task[t] in claimed)}
        for s, sub in subs.items()
    }


def _woken_path(session: str) -> Path:
    return _home.home() / native_session.SESSIONS / f'{session}.woken'


def _done(session: str, mark: str, act: Callable[[], object]) -> bool:
    """Run *act* for *session* unless *mark* was done for it before, then mark it; whether it ran now."""
    path = _woken_path(session)
    with contextlib.suppress(OSError):
        if mark in path.read_text(encoding='utf-8').split('\n'):
            return False
    act()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as out:
        out.write(mark + '\n')
    return True


def _once(session: str, mark: str, line: str, thread: str) -> bool:
    """Deliver *line* to *session* unless *mark* was delivered to it before; whether it was delivered now."""
    return _done(session, mark, lambda: _forgefeed_inbox.deliver(session, line, thread=thread))


def wake(thread: str, comment: IssueComment, seats: set[str], held: dict[str, set[str]]) -> list[str]:
    """Deliver *comment* on *thread* to each session holding one of *seats*, once per session; who was woken."""
    first = next((line.strip() for line in comment.body.splitlines() if line.strip()), '')
    return [
        session
        for session in sorted(s for s, mine in held.items() if mine & seats)
        if _once(
            session,
            f'{thread}/{comment.id}',
            f'{thread} comment {comment.id} names seat {" ".join(sorted(held[session] & seats))}: {first}',
            thread,
        )
    ]


def _board_cursor(thread: Thread) -> Path:
    forge = thread.forge
    return feed_dir() / 'boards' / forge.host / forge.owner / forge.repo / f'{thread.number}.json'


def hear_board(client: Client, thread: Thread, by_task: dict[str, str], subs: dict[str, sessionfeed.Subs]) -> None:
    """Read *thread*'s comments since its board cursor (first sight: since its change) and wake the seats named."""
    path = _board_cursor(thread)
    since = str(read_json(path).get('since') or thread.updated)
    comments = issue_comments(client, thread.number, since=since or None)
    seats, held = set(by_task.values()), session_seats(subs, by_task)
    for comment in comments:
        if named := named_seats(comment.body, seats):
            wake(thread.key, comment, named, held)
    newest = max([since, *(c.created for c in comments)])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'since': newest}), encoding='utf-8')


def hear_mailbox(
    transport: MailTransport, thread: Thread, by_task: dict[str, str], subs: dict[str, sessionfeed.Subs]
) -> None:
    """Deliver each new message on inbox *thread* WHOLE to the sessions its addressee names, once per session.

    The addressee (the title after :data:`~dev_lab.dev.mailgitea.TITLE`) is a seat held by a session's subscribed tasks,
    or a session id; its messages are read through *transport* from the thread's own cursor (first sight: since its
    change).
    """
    if not thread.title.startswith(mailgitea.TITLE):
        return
    name = thread.title.removeprefix(mailgitea.TITLE)
    path = _board_cursor(thread)
    cursor = read_json(path) or {'since': thread.updated}
    messages, moved = transport.since(name, cursor)
    held = session_seats(subs, by_task)
    for session in sorted({*(s for s, mine in held.items() if name in mine), *(s for s in subs if s == name)}):
        for message in messages:
            _once(session, f'{thread.key}/{message.id}', message.rendered(), thread.key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(moved), encoding='utf-8')


#: On first sight of an addressee (no machine cursor yet), only server mail this recent is delivered: older mail
#: was the business of whoever held the seat before, and stays readable through ``mail inbox``.
FIRST_SIGHT_S: Final = 3600.0
#: The thread name server mail is delivered under in a session's inbox.
SERVER_THREAD: Final = 'mail'


def _server_cursor(name: str) -> Path:
    return feed_dir() / 'mail-server' / f'{name}.json'


def addressees(held: Mapping[str, set[str]]) -> set[str]:
    """Every name mail reaches a session of *held* under: its own id, and each seat it holds."""
    return {*held, *(seat for seats in held.values() for seat in seats)}


def hear_server(
    server: mailserver.ServerTransport, held: Mapping[str, set[str]], *, machine: str, now: float | None = None,
    only: Collection[str] | None = None,
) -> list[tuple[str, str]]:  # fmt: skip
    """Deliver the server's new mail for each seat and session id in *held* to the sessions holding it; what was.

    *held* is session -> the seats its subscribed tasks hold; *only* narrows the addressees read. Each addressee is
    read past its machine cursor (first sight: the last :data:`FIRST_SIGHT_S`); each message reaches each holding
    session once (``mail/<id>`` in its woken marks) and is receipted on the server. A ping is answered with a pong
    instead; a pong is for the waiting ``mail ping`` and is delivered to no session. Answers ``(session, message id)``
    per delivery or pong.

    A refused receipt never holds the mail back: every message is delivered and every cursor kept first, then the
    refusal is raised. Measured 2026-12-24: an older server refused each receipt, so a tick delivered one message.
    """
    floor = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime((time.time() if now is None else now) - FIRST_SIGHT_S))
    done: list[tuple[str, str]] = []
    unreceipted: mailserver.MailRefused | None = None
    names = addressees(held)
    for name in sorted(names if only is None else names & set(only)):
        path = _server_cursor(name)
        cursor = read_json(path)
        messages, moved = server.since(name, cursor)
        sessions = sorted(s for s, mine in held.items() if s == name or name in mine)
        for m in messages if cursor else [m for m in messages if m.at >= floor]:
            if mailtransport.is_pong(m.body):
                continue
            for session in sessions:
                if mailtransport.is_ping(m.body):
                    pong = mailtransport.pong(m.id, session=session, machine=machine)
                    act: Callable[[], object] = functools.partial(
                        server.send, m.sender, pong, sender=session, harness='hearer', reply_to=m.id
                    )
                else:
                    act = functools.partial(_forgefeed_inbox.deliver, session, m.rendered(), thread=SERVER_THREAD)
                if _done(session, f'{SERVER_THREAD}/{m.id}', act):
                    done.append((session, m.id))
                    try:
                        server.receipt(m.id, session=session, machine=machine)
                    except mailserver.MailRefused as refused:
                        unreceipted = refused
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(moved), encoding='utf-8')
    if unreceipted is not None:
        raise unreceipted
    return done


def say_thread(thread: Thread) -> str:
    return f'{thread.key} ({thread.kind or "thread"}) changed at {thread.updated}: {thread.title}'


def open_pr_tasks() -> dict[str, set[str]]:
    """PR key -> the task its branch ``pr/<slug>/<feature>`` names, for every open PR a session here pushed."""
    tasks: dict[str, set[str]] = {}
    for session in _forgefeed_inbox.sessions():
        for row in sessionprs.open_rows(session):
            if slug := taskledger.slug_on(row.branch):
                tasks.setdefault(row.key, set()).add(slug)
    return tasks


def hear_feed(
    clients: Callable[[Forge], Client], forges: Iterable[Forge], faults: list[str] | None = None
) -> tuple[str, ...]:
    """One read per declared repository; each changed thread to its tasks' queues and its sessions' inboxes.

    A repository the forge cannot answer is a FAULT of this tick, appended to *faults*, and the rest are still read:
    measured 2026-12-03, one Gitea listing that failed its retries raised out of the tick and killed the machine's
    hearer, leaving every session on the box deaf.
    """
    pr_tasks, mine, subs = open_pr_tasks(), own(), sessionfeed.subscribers()
    by_task: dict[str, str] | None = None
    heard_repos: list[str] = []
    declared = sorted(set(forges), key=lambda f: f.identity)
    for forge in declared:
        try:
            threads = read_feed(clients(forge))
        except (ForgeCallFailed, OSError, ValueError) as failed:
            (faults if faults is not None else []).append(f'{forge.identity} feed: {str(failed).splitlines()[0]}')
            continue
        heard_repos.append(forge.identity)
        for thread in threads:
            deliver_thread(thread, route(thread, thread.labels, pr_tasks), subs, mine)
            if thread.kind == 'issue' and BOARD in thread.labels:
                by_task = ledger_seats() if by_task is None else by_task
                try:
                    hear_board(clients(forge), thread, by_task, subs)
                except (ForgeCallFailed, OSError, ValueError) as failed:
                    (faults if faults is not None else []).append(
                        f'{thread.key} board comments: {str(failed).splitlines()[0]}'
                    )
            if thread.kind == 'issue' and mailgitea.MAILBOX in thread.labels:
                by_task = ledger_seats() if by_task is None else by_task
                try:
                    hear_mailbox(mailgitea.GiteaMailbox(clients(forge)), thread, by_task, subs)
                except (ForgeCallFailed, OSError, ValueError) as failed:
                    (faults if faults is not None else []).append(
                        f'{thread.key} inbox messages: {str(failed).splitlines()[0]}'
                    )
    return tuple(heard_repos)


def deliver_thread(
    thread: Thread, tasks: set[str], subs: dict[str, sessionfeed.Subs], mine: dict[str, list[tuple[float, str]]]
) -> None:
    """*thread* into each of *tasks*' queues and the inbox of each session listening to it but its poster (D319)."""
    line = say_thread(thread)
    for slug in sorted(tasks):
        _forgefeed_inbox.keep(slug, line)
    for session in sorted(sessionfeed.listeners(thread.key, tasks, subs)):
        if not is_own(thread, mine, session):
            _forgefeed_inbox.deliver(session, line, thread=thread.key)
