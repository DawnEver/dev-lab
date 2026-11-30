"""D319: forgefeed delivers per SESSION, not per checkout branch; each session's queue wakes it and never replays.

Several sessions on one host, on any branch (main, integrate/main, a review worktree), each hear their own
subscription: ``task:<slug>`` threads, PRs they authored, and threads they subscribed to by key (a coordination
issue addressed to their role). Each test plants the case its check must say no to.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest
from _task_ledger import on_branch, open_task, plant_ledger
from test_dev_forgefeed import RepoForge, _hear, _row

from dev_lab.dev import _forgefeed_inbox, forgefeed, sessionfeed, sessionprs
from dev_lab.dev.forge import Forge

SHA = 'b' * 40
REPO = Forge('forge.example', 'o', 'r')


def test_sessions_on_any_branch_each_hear_their_own_subscription() -> None:
    sessionfeed.subscribe('s-main', tasks=('alpha',))
    sessionfeed.subscribe('s-review', threads=(f'{REPO.identity}#7',))
    sessionfeed.subscribe('s-idle', tasks=('beta',))
    forge = RepoForge(
        [
            _row(3, '2026-11-29T10:00:00Z', ('task:alpha',)),
            _row(7, '2026-11-29T10:01:00Z'),  # a coordination issue: a comment moved it, no label
            _row(8, '2026-11-29T10:02:00Z', pull=True),
            _row(9, '2026-11-29T10:03:00Z'),
        ]
    )
    assert sessionprs.record_pr('s-author', forge.forge, 8, branch='main', sha=SHA), 'authored from a flat branch'
    _hear(forge)
    said = {s: _forgefeed_inbox.take_unread(s) for s in ('s-main', 's-review', 's-author', 's-idle')}
    assert [line.split(' ')[0] for line in said['s-main']] == [f'{REPO.identity}#3']
    assert [line.split(' ')[0] for line in said['s-review']] == [f'{REPO.identity}#7']
    assert [line.split(' ')[0] for line in said['s-author']] == [f'{REPO.identity}#8']
    assert said['s-idle'] == [], 'PLANTED CONTROL: a session subscribed elsewhere hears nothing'
    assert not any('#9' in line for lines in said.values() for line in lines), 'PLANTED CONTROL: #9 has no subscriber'


def test_the_subscribe_verb_names_tasks_and_threads_for_the_running_session(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', 'sess-abc123')
    assert forgefeed.main(['subscribe', 'task:alpha', f'{REPO.identity}#7']) == 0
    subs = sessionfeed.subscriptions('sess-abc123')
    assert subs.tasks == frozenset({'alpha'})
    assert subs.threads == frozenset({f'{REPO.identity}#7'})
    assert 'sess-abc123' in capsys.readouterr().out
    monkeypatch.delenv('CLAUDE_CODE_SESSION_ID')
    assert forgefeed.main(['subscribe', 'task:alpha']) == 1, 'PLANTED CONTROL: no session, refused'
    assert '--session' in capsys.readouterr().err, 'the refusal names its door'
    assert forgefeed.main(['subscribe', '--session', 's9', 'nonsense']) == 2, 'PLANTED CONTROL: not a subscription'


def test_a_branch_task_is_subscribed_at_the_first_prompt_and_heard_once(
    tmp_path: os.PathLike, capsys: pytest.CaptureFixture[str]
) -> None:
    open_task(plant_ledger(), 'gamma')
    work = on_branch(Path(tmp_path) / 'work', 'pr/gamma/x')
    payload = json.dumps({'session_id': 's5', 'cwd': str(work)})
    assert forgefeed.main(['inbox'], stdin=io.StringIO(payload)) == 0
    capsys.readouterr()
    assert sessionfeed.subscriptions('s5').tasks == frozenset({'gamma'})
    _hear(RepoForge([_row(4, '2026-11-29T11:00:00Z', ('task:gamma',))]))
    assert forgefeed.main(['inbox'], stdin=io.StringIO(payload)) == 0
    said = json.loads(capsys.readouterr().out)['hookSpecificOutput']['additionalContext']
    assert said.count('#4 ') == 1, 'heard once, though both the task queue and the inbox carry it'


def test_a_subscribed_thread_wakes_only_on_new_content_never_on_a_bare_update() -> None:
    """v1 2026-11-30: an edit or label change moved ``updated_at`` and woke the session with nothing new to read.

    PLANTED CONTROL: a new comment, and a close, still wake it.
    """
    key = f'{REPO.identity}#7'
    sessionfeed.subscribe('s-coord', threads=(key,))

    def tick(updated: str, comments: int, state: str = 'open') -> list[str]:
        _hear(RepoForge([_row(7, updated) | {'comments': comments, 'state': state}], etag=updated))
        return _forgefeed_inbox.take_unread('s-coord')

    assert len(tick('2026-11-30T10:00:00Z', 3)) == 1, 'first heard: news'
    assert tick('2026-11-30T10:05:00Z', 3) == [], 'an edit or a label change is no news'
    assert len(tick('2026-11-30T10:06:00Z', 4)) == 1, 'a new comment wakes'
    assert len(tick('2026-11-30T10:07:00Z', 4, 'closed')) == 1, 'a close wakes'
