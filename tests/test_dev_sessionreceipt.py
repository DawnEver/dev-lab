"""v1 #705: asks addressed to a seat went unseen for hours -- cut to three lines, or a bare "changed at" with no body.

Every comment naming the session's seat or task is said WHOLE; any other carries its id, author, first lines and the
door that reads it whole; a change with no new comment says so with its door; a comment that arrived while no await
ran is said on the next await's start, from the session's durable receipt. Fakes stand in for the forge.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from _forge_fake import Loopback, answer, client, serve

from dev_lab.dev import _forgefeed_hear, _forgefeed_inbox, _forgefeed_session, forgefeed, sessionfeed, sessionreceipt
from dev_lab.dev.forge import Forge
from dev_lab.dev.forgeissue import IssueComment

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from http.server import ThreadingHTTPServer

KEY = 'forge.example/o/r#705'
LONG = '\n'.join(f'line {n}' for n in range(2, 12))


def _reader(thread: list[IssueComment]) -> Callable[[str], Callable[[str | None], list[IssueComment]]]:
    def reader(named: str) -> Callable[[str | None], list[IssueComment]]:
        assert named == KEY
        return lambda since: [one for one in thread if since is None or one.created >= since]

    return reader


def test_a_comment_naming_the_seat_or_task_is_said_whole_and_any_other_names_its_door() -> None:
    thread = [
        IssueComment(
            705, 21, 'integrator', f'**G-toolchain:** freeze-936565ff3c74 asks you\n{LONG}', '2026-12-10T01:00:00Z'
        ),
        IssueComment(705, 22, 'integrator', f're-seat ask -> toolchain\n{LONG}', '2026-12-10T02:00:00Z'),
        IssueComment(705, 23, 'someone', f'unrelated note\n{LONG}', '2026-12-10T03:00:00Z'),
        IssueComment(705, 24, 'someone', 'the toolchains of others', '2026-12-10T04:00:00Z'),
    ]
    said = '\n'.join(sessionreceipt.unread('s1', KEY, lambda _since: thread, names=('G-toolchain', 'toolchain')))
    assert said.count('line 11') == 2, 'both addressed comments are said whole'
    assert 'more lines' not in said.split('comment 23')[0], 'nothing addressed is cut'
    tail = said.split('comment 23')[1]
    assert 'someone' in tail
    assert 'unrelated note' in tail
    assert 'line 11' not in tail, 'PLANTED CONTROL: an unaddressed comment keeps its short form'
    assert 'python -m dev_lab.dev.forge issue comment-view 23 in a checkout of forge.example/o/r' in tail
    assert 'comment 24' in said
    assert 'comment-view 24' not in said, 'a one-line comment needs no door'


def test_the_names_a_session_answers_to_are_its_tasks_and_their_seats(monkeypatch: pytest.MonkeyPatch) -> None:
    sessionfeed.subscribe('s2', tasks=('toolchain',))
    monkeypatch.setattr(_forgefeed_hear, 'ledger_seats', lambda: {'toolchain': 'G-toolchain', 'mesh': 'G-mesh'})
    assert set(_forgefeed_session.names_of('s2')) == {'toolchain', 'G-toolchain'}


def test_a_change_with_no_new_comment_is_never_said_bare(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    thread = [IssueComment(705, 31, 'a', 'seen', '2026-12-10T01:00:00Z')]
    monkeypatch.setattr(_forgefeed_session, 'reader', _reader(thread))
    _forgefeed_inbox.deliver('s3', f'{KEY} (issue) changed at 2026-12-10T01:00:00Z: board', thread=KEY)
    assert forgefeed.main(['await', '--session', 's3', '--timeout', '1 s']) == 0
    assert 'seen' in capsys.readouterr().out
    _forgefeed_inbox.deliver('s3', f'{KEY} (issue) changed at 2026-12-10T05:00:00Z: board', thread=KEY)
    assert forgefeed.main(['await', '--session', 's3', '--timeout', '1 s']) == 0
    out = capsys.readouterr().out
    assert 'no new comment since comment 31' in out
    assert 'python -m dev_lab.dev.forge issue view 705 in a checkout of forge.example/o/r' in out


def test_a_comment_that_arrived_while_no_await_ran_is_said_when_the_next_await_starts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    thread = [IssueComment(705, 41, 'a', 'first', '2026-12-10T01:00:00Z')]
    monkeypatch.setattr(_forgefeed_session, 'reader', _reader(thread))
    _forgefeed_inbox.deliver('s4', f'{KEY} (issue) changed at 2026-12-10T01:00:00Z: board', thread=KEY)
    assert forgefeed.main(['await', '--session', 's4', '--timeout', '1 s']) == 0
    capsys.readouterr()
    thread.append(IssueComment(705, 42, 'b', 'missed while nobody listened', '2026-12-10T02:00:00Z'))
    assert forgefeed.main(['await', '--session', 's4', '--timeout', '1 s']) == 0, 'no inbox event this time'
    out = capsys.readouterr().out
    assert 'missed while nobody listened' in out
    assert 'first' not in out
    assert forgefeed.main(['await', '--session', 's4', '--timeout', '1 s']) == 0
    assert 'missed while nobody listened' not in capsys.readouterr().out, 'said once: the receipt moved'


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


def test_a_session_never_hears_the_comments_it_posted_and_another_session_hears_them(
    server: ThreadingHTTPServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every seat posts as one forge login, so only the door that posted can say which session's words they are."""
    forge = Forge('forge.example.org', 'o', 'r')
    key = f'{forge.identity}#705'
    posted = [{'id': n, 'body': f'body {n}', 'html_url': f'u{n}', 'user': {'login': 'seat'}} for n in (51, 52)]
    answer('POST', '/api/v1/repos/o/r/issues/705/comments', *((201, one) for one in posted))
    door = client(forge, Loopback(server))
    for session, body in (('S-poster', 'from the poster -> toolchain'), ('S-peer', 'from the peer')):
        monkeypatch.setenv('CLAUDE_CODE_SESSION_ID', session)
        door.issue_comment(705, body)
    thread = [
        IssueComment(705, 51, 'seat', 'from the poster -> toolchain', '2026-12-10T01:00:00Z'),
        IssueComment(705, 52, 'seat', 'from the peer', '2026-12-10T02:00:00Z'),
    ]
    heard = '\n'.join(sessionreceipt.unread('S-poster', key, lambda _since: thread, names=('toolchain',)))
    assert 'comment 51' not in heard, 'its own words are never news, and never name it'
    assert 'from the peer' in heard, "another session's comment on the same login is news"
    assert sessionreceipt.receipt('S-poster', key)[0] == 52, 'the receipt moves past its own comment'
    both = '\n'.join(sessionreceipt.unread('S-listener', key, lambda _since: thread, names=('toolchain',)))
    assert 'comment 51' in both, 'PLANTED CONTROL: a session that did not post it hears it'
    assert '[names you: said whole]' in both
    assert 'comment 52' in both
