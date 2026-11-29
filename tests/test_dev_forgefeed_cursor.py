"""D319 #5: the per-session cursor -- an event read once is never replayed after a restart, and never lost.

Each test plants the case its check must say no to.
"""

from __future__ import annotations

import importlib
from pathlib import Path

from lab_commons import home as _home
from test_dev_forgefeed import RepoForge, _hear, _row

from dev_lab.dev import _forgefeed_inbox, forgethreads, native_session, sessionfeed


def _half_write(path: Path, raw: str) -> None:
    with path.open('a', encoding='utf-8', newline='\n') as out:
        out.write(raw)


def test_a_read_event_is_never_replayed_after_restart_and_a_half_written_one_is_never_lost() -> None:
    _forgefeed_inbox.deliver('s7', 'one')
    assert _forgefeed_inbox.take_unread('s7') == ['one']
    inbox = _home.home() / native_session.SESSIONS / 's7.inbox.jsonl'
    _half_write(inbox, '{"at": 2.0, "li')  # the hearer is mid-append
    assert _forgefeed_inbox.take_unread('s7') == [], 'a half-written event is not read yet'
    _half_write(inbox, 'ne": "two"}\n')
    assert _forgefeed_inbox.take_unread('s7') == ['two'], 'PLANTED CONTROL: and it is not lost once complete'
    importlib.reload(_forgefeed_inbox)  # a restart: nothing but the persisted cursor survives
    assert _forgefeed_inbox.take_unread('s7') == [], 'read once, never replayed'
    _forgefeed_inbox.keep('delta', 'three')
    assert _forgefeed_inbox.take_task_unread('s7', 'delta') == ['three']
    _half_write(_forgefeed_inbox.queue('delta'), '{"at": 4.0, "line": "abc')
    assert _forgefeed_inbox.take_task_unread('s7', 'delta') == []
    _half_write(_forgefeed_inbox.queue('delta'), 'def"}\n')
    importlib.reload(_forgefeed_inbox)
    assert _forgefeed_inbox.take_task_unread('s7', 'delta') == ['abcdef']


def test_a_restarted_hearer_never_redelivers_a_thread_a_session_read() -> None:
    sessionfeed.subscribe('s8', tasks=('alpha',))
    forge = RepoForge([_row(3, '2026-11-29T12:00:00Z', ('task:alpha',))])
    _hear(forge)
    assert len(_forgefeed_inbox.take_unread('s8')) == 1
    importlib.reload(forgethreads)
    forge.etag = 'v2'  # the forge answers in full again after the restart
    _hear(forge)
    assert _forgefeed_inbox.take_unread('s8') == [], 'the feed cursor survived the restart'
    forge.rows = [_row(3, '2026-11-29T12:05:00Z', ('task:alpha',))]
    forge.etag = 'v3'
    _hear(forge)
    assert len(_forgefeed_inbox.take_unread('s8')) == 1, 'PLANTED CONTROL: a new change is heard'
