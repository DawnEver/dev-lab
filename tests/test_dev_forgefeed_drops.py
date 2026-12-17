"""v1 #1285: a session subscribed to a busy thread heard 3 events while it took 8 comments -- the two drops.

Each test replays the forge sequence that lost an event and plants its control.
"""

from __future__ import annotations

import datetime as dt

from test_dev_forgefeed import HOST, RepoForge, _hear, _row

from dev_lab.dev import _forgefeed_inbox, forgethreads, sessionfeed
from dev_lab.dev.forge import Forge

THREAD = f'{Forge(HOST, "o", "r").identity}#3'


def _at(stamp: str) -> float:
    return dt.datetime.fromisoformat(stamp).timestamp()


def test_a_second_thread_changed_in_the_cursors_second_is_heard() -> None:
    """The cursor deduplicated by TIME: a thread changed in the same second as the cursor, after the read, was lost."""
    sessionfeed.subscribe('s1', tasks=('alpha',))
    forge = RepoForge([_row(3, '2026-12-01T10:00:00Z', ('task:alpha',))])
    _hear(forge)
    assert len(_forgefeed_inbox.take_unread('s1')) == 1
    forge.etag = 'v2'  # #4 changed in the very second the last read moved the cursor to
    forge.rows = [_row(3, '2026-12-01T10:00:00Z', ('task:alpha',)), _row(4, '2026-12-01T10:00:00Z', ('task:alpha',))]
    _hear(forge)
    said = _forgefeed_inbox.take_unread('s1')
    assert [line.split(' ')[0] for line in said] == [f'{Forge(HOST, "o", "r").identity}#4'], (
        'the thread new at the cursor second is heard, and PLANTED CONTROL: the one already heard there is not'
    )
    forge.etag = 'v3'  # the same listing again: both threads are already heard at the cursor second
    _hear(forge)
    assert _forgefeed_inbox.take_unread('s1') == [], 're-awaiting the same second delivers nothing twice'


def test_a_peers_comment_before_my_own_in_one_tick_is_still_news_to_me() -> None:
    """A session's own comment hid the whole thread from it: a peer's comment earlier in the same tick was lost."""
    for session in ('s-poster', 's-peer'):
        sessionfeed.subscribe(session, threads=(THREAD,))
    forge = RepoForge([_row(3, '2026-12-01T10:00:00Z') | {'comments': 1}])
    _hear(forge)
    _forgefeed_inbox.take_unread('s-poster')
    forge.etag, forge.rows = 'v2', [_row(3, '2026-12-01T10:01:00Z') | {'comments': 2}]
    forgethreads.record_own(THREAD, at=_at('2026-12-01T10:01:00Z'), session='s-poster')
    _hear(forge)
    assert _forgefeed_inbox.take_unread('s-poster') == [], 'PLANTED CONTROL: only its own comment: no news'
    forge.etag, forge.rows = 'v3', [_row(3, '2026-12-01T10:03:00Z') | {'comments': 4}]  # the peer at 10:02, then me
    forgethreads.record_own(THREAD, at=_at('2026-12-01T10:03:00Z'), session='s-poster')
    _hear(forge)
    assert [line.split(' ')[0] for line in _forgefeed_inbox.take_unread('s-poster')] == [THREAD], (
        "two new comments, one of them mine: the peer's is news"
    )
