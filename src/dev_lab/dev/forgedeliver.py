"""TASK-HEARS-ITS-FORGE-EVENTS, the routing half: each changed thread to its tasks' queues and its sessions' inboxes.

Split from :mod:`dev_lab.dev.forgefeed` (module-size band): the hearer owns the tick, this module what one tick's read
delivers (docs-src/dev/forgefeed.md). A thread belongs to every task its ``task:<slug>`` label names and every task a
session's PR branch ``pr/<slug>/<feature>`` names; it reaches every session listening to it but its poster (D319),
and a session hearing it only by its key is woken only by new content (:func:`dev_lab.dev.forgethreads.has_content`).
Each task's queue (:func:`dev_lab.dev._forgefeed_inbox.task_pending`) is read by every session working on the task
through its own cursor. A thread whose newest change is a session's own comment
(:func:`dev_lab.dev.forgethreads.record_own`, within its window) is not news to THAT session.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_lab.dev import _forgefeed_inbox, sessionfeed, sessionprs, taskledger
from dev_lab.dev.forgethreads import Thread, has_content, is_own, own, read_feed, route

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_lab.dev.forge import Forge
    from dev_lab.dev.forgework import Client

__all__ = ['hear_feed']


def _say(thread: Thread) -> str:
    return f'{thread.key} ({thread.kind or "thread"}) changed at {thread.updated}: {thread.title}'


def _pr_tasks() -> dict[str, set[str]]:
    """PR key -> the task its branch ``pr/<slug>/<feature>`` names, for every open PR a session here pushed."""
    tasks: dict[str, set[str]] = {}
    for session in _forgefeed_inbox.sessions():
        for row in sessionprs.open_rows(session):
            if slug := taskledger.slug_on(row.branch):
                tasks.setdefault(row.key, set()).add(slug)
    return tasks


def hear_feed(clients: Callable[[Forge], Client], forges: Iterable[Forge]) -> tuple[str, ...]:
    """One read per declared repository; each changed thread to its tasks' queues and its sessions' inboxes."""
    pr_tasks, mine, subs = _pr_tasks(), own(), sessionfeed.subscribers()
    heard_repos: list[str] = []
    for forge in sorted(set(forges), key=lambda f: f.identity):
        threads = read_feed(clients(forge))
        heard_repos.append(forge.identity)
        for thread in threads:
            _deliver_thread(thread, route(thread, thread.labels, pr_tasks), subs, mine)
    return tuple(heard_repos)


def _deliver_thread(
    thread: Thread, tasks: set[str], subs: dict[str, sessionfeed.Subs], mine: dict[str, list[tuple[float, str]]]
) -> None:
    """*thread* into each of *tasks*' queues and the inbox of each session listening to it but its poster (D319).

    A session hearing the thread only by its key is woken only by new content (:func:`has_content`: a new comment or
    a state change), never by a bare ``updated_at`` bump from an edit or a label change.
    """
    line = _say(thread)
    for slug in sorted(tasks):
        _forgefeed_inbox.keep(slug, line)
    hearing = sessionfeed.listeners(thread.key, tasks, subs)
    if not has_content(thread):
        by_task = {s: sessionfeed.Subs(sub.tasks, frozenset(), sub.since) for s, sub in subs.items()}
        hearing = sessionfeed.listeners(thread.key, tasks, by_task)
    for session in sorted(hearing):
        if not is_own(thread, mine, session):
            _forgefeed_inbox.deliver(session, line)
