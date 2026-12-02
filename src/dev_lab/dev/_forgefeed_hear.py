"""The forge hearer's feed pass: each declared repository read once, each changed thread routed to its listeners.

Its tasks' queues and the inboxes of the sessions subscribed to it (never its own poster's); the tick that calls
it is :func:`dev_lab.dev.forgefeed.poll_once`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import _forgefeed_inbox, issuesla, sessionfeed, sessionprs, taskledger
from dev_lab.dev.forgethreads import Thread, is_own, own, read_feed, route

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client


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
    clients: Callable[[Forge], Client],
    forges: Iterable[Forge],
    routes: Callable[[Forge], Mapping[str, str]] = lambda _forge: issuesla.policy_of({}).routes,
) -> tuple[str, ...]:
    """One read per declared repository; each changed thread to its tasks' queues and its sessions' inboxes.

    *routes* is each repository's label -> role declaration (:mod:`dev_lab.dev.issuesla`).
    """
    pr_tasks, mine, subs = open_pr_tasks(), own(), sessionfeed.subscribers()
    heard_repos: list[str] = []
    for forge in sorted(set(forges), key=lambda f: f.identity):
        threads, routed = read_feed(clients(forge)), routes(forge)
        heard_repos.append(forge.identity)
        for thread in threads:
            deliver_thread(thread, route(thread, thread.labels, pr_tasks, routed), subs, mine)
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
