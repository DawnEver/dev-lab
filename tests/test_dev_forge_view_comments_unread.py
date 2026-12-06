"""``forge pr view`` / ``forge issue view`` never present an unread thread as an empty one.

A view whose comment read failed says so on stderr -- the cause (the HTTP status and the forge's words) and the
door -- and its ``--json`` carries ``comments_unavailable`` instead of ``comments``. PLANTED CONTROL: a read that
succeeds carries ``comments`` and no ``comments_unavailable``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from _forge_fake import Loopback, answer, credential_env, make_repo, serve

from dev_lab.dev.forgeissuepr import issue_and_pr

_ROOT = '/api/v1/repos/o/r'
_ISSUE = {'number': 7, 'title': 't', 'state': 'open', 'body': '', 'html_url': 'u', 'user': {'login': 'a'}}
_PR = {**_ISSUE, 'head': {'ref': 'feature'}, 'base': {'ref': 'main'}}
_ORDER = {'id': 1, 'body': 'take #12', 'created_at': 'now', 'user': {'login': 'boss'}, 'issue_url': 'x/issues/7'}
_THREAD = f'{_ROOT}/issues/7/comments?limit=50&page=1'


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    yield from serve()


def _view(server, tmp_path: Path, *argv: str) -> int:
    repo = make_repo(tmp_path, 'https://forge.example.org/o/r.git')
    env = credential_env(tmp_path)
    return issue_and_pr(list(argv), cwd=repo, env=env, transport=Loopback(server), budget_s=5.0)


@pytest.mark.parametrize('viewed', [('pr', 'pulls/7', _PR), ('issue', 'issues/7', _ISSUE)])
def test_a_view_whose_comment_read_fails_says_so_and_json_carries_the_reason(
    server, tmp_path: Path, capsys, viewed: tuple[str, str, dict]
) -> None:
    noun, path, body = viewed
    answer('GET', f'{_ROOT}/{path}', (200, body))
    answer('GET', _THREAD, (403, {'message': 'token lacks issue read scope'}))
    assert _view(server, tmp_path, noun, 'view', '7', '--json') == 0
    out, err = capsys.readouterr()
    data = json.loads(out)
    assert 'comments' not in data, 'an unread thread is never an empty list'
    assert '403' in data['comments_unavailable']
    assert 'COMMENTS UNREAD' in err
    assert '403' in err
    assert 'netverb' in err


@pytest.mark.parametrize('viewed', [('pr', 'pulls/7', _PR), ('issue', 'issues/7', _ISSUE)])
def test_a_view_shows_the_thread_it_read(server, tmp_path: Path, capsys, viewed: tuple[str, str, dict]) -> None:
    noun, path, body = viewed
    answer('GET', f'{_ROOT}/{path}', (200, body))
    answer('GET', _THREAD, (200, [_ORDER]))
    assert _view(server, tmp_path, noun, 'view', '7', '--json') == 0
    data = json.loads(capsys.readouterr().out)
    assert [one['body'] for one in data['comments']] == ['take #12']
    assert 'comments_unavailable' not in data
    (tmp_path / 'b').mkdir()
    assert _view(server, tmp_path / 'b', noun, 'view', '7') == 0
    out, err = capsys.readouterr()
    assert 'take #12' in out
    assert 'UNREAD' not in err
