"""``forge asks``: an ``Ask:`` stays open until a LATER comment from its addressee seat, over a loopback forge."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from _forge_fake import Loopback, answer, credential_env, make_repo, serve

from dev_lab.dev.forgeasks import OpenAsk, ask_of, main, open_ask, open_asks, seats_of
from dev_lab.dev.issuecomments import IssueComment

_NOW = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)
_ROOT = '/api/v1/repos/o/r'


def _c(cid: int, body: str, *, author: str = 'bot', day: int = 1, issue: int = 5) -> IssueComment:
    return IssueComment(issue, cid, author, body, f'2026-10-{day:02d}T12:00:00Z')


_ASK = '[alpha · claude · pr/t/x]\nwhy?\nAsk: beta -- which seam owns the cache?'


def test_the_marker_line_is_parsed_and_the_last_one_counts() -> None:
    assert ask_of('Ask: beta -- one\nmore\nAsk: gamma -- two') == ('gamma', 'two')
    assert ask_of('no ask here; Ask: inline -- is not a line start') is None


def test_a_seat_is_the_stamp_seat_and_agent_and_the_author() -> None:
    assert seats_of(_c(1, _ASK)) == {'alpha', 'claude', 'bot'}
    assert seats_of(_c(1, 'plain', author='human')) == {'human'}


def test_an_unanswered_ask_is_open_with_its_age_and_asker() -> None:
    assert open_ask((_c(1, 'hello'), _c(2, _ASK, day=3), _c(3, '[alpha · claude]\nping', day=4)), _NOW) == OpenAsk(
        5, 'beta', 'which seam owns the cache?', 'alpha · claude', '2026-10-03T12:00:00Z', 8
    )


def test_a_later_comment_from_the_addressee_closes_it_an_earlier_one_does_not() -> None:
    reply = _c(9, '[beta · codex · pr/t/y]\nthe loader', day=5)
    assert open_ask((_c(2, _ASK, day=3), reply), _NOW) is None
    assert open_ask((reply, _c(2, _ASK, day=6)), _NOW) is not None
    assert open_ask((_c(2, _ASK, day=3), _c(3, 'unstamped', author='beta', day=4)), _NOW) is None


def test_only_the_latest_ask_counts_and_older_than_filters() -> None:
    answered = (_c(1, 'Ask: gamma -- old', day=1), _c(2, '[gamma · x]\nok', day=2), _c(3, _ASK, day=9))
    found = open_ask(answered, _NOW)
    assert found is not None
    assert found.addressee == 'beta'
    threads = [(_c(1, _ASK, day=1, issue=1),), (_c(2, _ASK, day=10, issue=2),), (_c(3, 'none', issue=3),)]
    assert [one.issue for one in open_asks(threads, _NOW)] == [1, 2]
    assert [one.issue for one in open_asks(threads, _NOW, older_than=3)] == [1]


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


def _raw(cid: int, issue: int, body: str, day: int) -> dict[str, object]:
    url = f'https://forge.example.org/o/r/issues/{issue}'
    return {
        'id': cid,
        'body': body,
        'user': {'login': 'bot'},
        'created_at': f'2026-10-{day:02d}T12:00:00Z',
        'issue_url': url,
    }


def _issue(number: int, labels: tuple[str, ...] = ()) -> dict[str, object]:
    return {
        'number': number,
        'title': 't',
        'state': 'open',
        'html_url': f'https://forge.example.org/o/r/issues/{number}',
        'body': '',
        'user': {'login': 'a'},
        'labels': [{'name': one} for one in labels],
    }


def test_the_cli_reads_every_open_issue_board_and_pr(server, tmp_path: Path, capsys) -> None:
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git')
    answer('GET', f'{_ROOT}/issues', (200, [_issue(7, ('board',)), _issue(8)]), (200, []))
    answer('GET', f'{_ROOT}/pulls', (200, []))
    answer('GET', f'{_ROOT}/issues/7/comments', (200, [_raw(1, 7, _ASK, 2)]))
    answer('GET', f'{_ROOT}/issues/8/comments', (200, [_raw(2, 8, _ASK, 2), _raw(3, 8, '[beta · c]\nyes', 3)]))
    argv = ['--older-than', '2', '--json']
    code = main(argv, cwd=repo, env=credential_env(tmp_path), transport=Loopback(server), clock=lambda: _NOW)
    assert code == 0
    assert [(row['issue'], row['addressee'], row['age_days']) for row in json.loads(capsys.readouterr().out)] == [
        (7, 'beta', 9)
    ]
