"""D319: forgefeed delivers per SESSION, not per checkout branch; each session's queue wakes it and never replays.

Several sessions on one host, on any branch (main, integrate/main, a review worktree), each hear their own
subscription: ``task:<slug>`` threads, PRs they authored, and threads they subscribed to by key (a coordination
issue addressed to their role). Each test plants the case its check must say no to.
"""

from __future__ import annotations

import io
import json
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from _task_ledger import on_branch, open_task, plant_ledger
from test_dev_forgefeed import RepoForge, _hear, _row

from dev_lab.dev import _forgefeed_hear, _forgefeed_inbox, _forgefeed_mail, forgefeed, sessionfeed, sessionprs
from dev_lab.dev.forge import Forge

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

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


def test_a_thread_key_without_its_forge_host_is_refused_at_subscribe(capsys: pytest.CaptureFixture[str]) -> None:
    """The reader splits ``<forge>/<owner>/<repo>#<n>``; a key missing a part would be held, then fail every read."""
    capsys.readouterr()
    for word in ('o/r#7', 'forge.example/o#7', 'forge.example//r#7', 'forge.example/o/r/x#7'):
        assert forgefeed.main(['subscribe', '--session', 's9', word]) == 2, f'PLANTED CONTROL: {word} refused'
        err = capsys.readouterr().err
        assert repr(word) in err, 'the refusal names the word it refused'
        assert '<forge>/<owner>/<repo>#<n>' in err, 'and the form it wants'
    assert sessionfeed.subscriptions('s9').threads == frozenset(), 'a refused key is never held'
    assert forgefeed.main(['subscribe', '--session', 's9', f'{REPO.identity}#7']) == 0
    assert sessionfeed.subscriptions('s9').threads == frozenset({f'{REPO.identity}#7'})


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


def test_a_held_thread_key_without_its_forge_host_is_never_read() -> None:
    """A key held before subscribe refused it failed every read and woke every await at once, with no door to drop it.

    Read through the same rule :func:`sessionfeed.parse` admits by, it is not heard; a well-formed key beside it is.
    """
    sessionfeed.subscribe('s-held', threads=('DawnEver/dev-lab#705', f'{REPO.identity}#8'))
    assert sessionfeed.subscriptions('s-held').threads == frozenset({f'{REPO.identity}#8'})


def test_mail_for_a_seat_reaches_the_session_that_is_it_and_not_the_one_that_follows_its_task() -> None:
    by_task = {'integrator': 'WSx-integrator', 'toolchain': 'WSx-toolchain'}
    mine, other, silent = (
        sessionfeed.Subs(frozenset(by_task), seats=frozenset(own))
        for own in (['WSx-toolchain'], ['WSx-integrator'], [])
    )
    seats = _forgefeed_hear.session_seats({'a': mine, 'b': other, 'c': silent}, by_task)
    assert seats == {'a': {'WSx-toolchain'}, 'b': {'WSx-integrator'}, 'c': set(by_task.values())}
    alone = _forgefeed_hear.session_seats({'a': mine, 'c': silent}, by_task)
    assert alone['a'] == set(by_task.values()), 'a seat no session claimed still reaches every follower'
    named = _forgefeed_hear.session_seats({'f': sessionfeed.Subs(seats=frozenset(['WSx-forum']))}, by_task)
    assert named == {'f': {'WSx-forum'}}, 'a seat that holds no task is reached once its session wrote as it'


def test_a_claimed_seat_survives_the_next_subscription() -> None:
    session = '00000000-0000-4000-8000-000000000001'
    sessionfeed.subscribe(session, seats=['WSx-toolchain'])
    sessionfeed.subscribe(session, tasks=['toolchain'])
    held = sessionfeed.subscriptions(session)
    assert (held.seats, held.tasks) == ({'WSx-toolchain'}, {'toolchain'})


def test_a_handed_over_message_makes_its_session_the_seat_it_wrote_as(monkeypatch: pytest.MonkeyPatch) -> None:
    session, ended = '00000000-0000-4000-8000-000000000002', threading.Event()
    row = {'to': 'G', 'body': 'x', 'sender': 'WSx-toolchain', 'harness': 'claude', 'reply_to': '', 'session': session}

    class Server:
        connect = staticmethod(lambda *_a: None)

        def send(self, *_a: object, **_k: object) -> str:
            return '9'

    def once(post: Callable[[Mapping[str, str]], str]) -> int:
        assert post(row) == '9'
        assert post({key: value for key, value in row.items() if key != 'session'}) == '9', 'an older sender names none'
        ended.set()
        return 1

    monkeypatch.setattr(_forgefeed_mail, 'POST_LOOK_S', 0.001)
    monkeypatch.setattr(_forgefeed_mail, '_server', lambda *_a: Server())
    monkeypatch.setattr(_forgefeed_mail, 'replace', lambda found, **_k: found)
    monkeypatch.setattr(_forgefeed_mail.mailpost, 'post_waiting', once)
    _forgefeed_mail.post_for_senders(lambda _f: pytest.fail('no forge is asked'), list, ended)
    assert sessionfeed.subscriptions(session).seats == {'WSx-toolchain'}
