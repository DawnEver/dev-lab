"""``forge pr create`` beside many open PRs: one paged listing, and its local walk never spends the write budget.

Measured 2026-12-03 on a Gitea with ~299 open PRs: ``pr create`` was refused "spent its 180 s read budget before
asking gitea". The listing took ~6 s; the LOCAL trial-merge walk over every open head ran on the verb's wall clock
(:func:`dev_lab.dev.forgefailure.within`), so the POST found the budget gone. The walk is now set aside
(:class:`dev_lab.dev.forgefailure.NetworkClock`): the budget counts forge waits only.
"""

from __future__ import annotations

import contextlib
import functools
import time
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from _forge_fake import Loopback, Recorder, answer, credential_env, make_repo, run_git, serve

from dev_lab.dev import forgecli, forgefailure, forgeissuepr, pradmit

_ARGV = ['pr', 'create', '--ready', '--head', 'pr/x/y', '--base', 'integrate/main', '--title', 't', '--body', 'b']
_OPEN = 299
_PAGE = 50
_BUDGET_S = 10.0
#: Fixed reads beside the listings: visibility, credential, the POST and slack.
_FIXED = 12


def _pr(number: int, head: str) -> dict[str, object]:
    return {
        'number': number,
        'title': 't',
        'state': 'open',
        'body': 'b',
        'html_url': f'https://gitea.example.org/o/r/pulls/{number}',
        'user': {'login': 'alice'},
        'head': {'ref': head, 'sha': f'{number:040x}'},
        'base': {'ref': 'integrate/main'},
    }


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    """The Gitea-shaped recorder."""
    yield from serve()


def _plant(server: ThreadingHTTPServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, 'https://gitea.example.org/o/r.git', branch='pr/x/y')
    run_git(repo, 'commit', '-q', '--allow-empty', '-m', 'a')
    for ref in ('integrate/main', 'pr/x/y'):
        run_git(repo, 'update-ref', f'refs/remotes/origin/{ref}', 'HEAD')
    monkeypatch.chdir(repo)
    planted = functools.partial(
        forgeissuepr.issue_and_pr,
        cwd=repo,
        env=credential_env(tmp_path),
        transport=Loopback(server),
        write_budget_s=_BUDGET_S,
    )
    monkeypatch.setattr(forgeissuepr, 'issue_and_pr', planted)
    others = [_pr(n, f'pr/t{n}/f') for n in range(1, _OPEN + 1)]
    for page in range(1, _OPEN // _PAGE + 2):
        listed = others[(page - 1) * _PAGE : page * _PAGE]
        answer('GET', f'/api/v1/repos/o/r/pulls?state=open&limit={_PAGE}&page={page}', (200, listed))
    answer('GET', '/api/v1/repos/o/r', (200, {'private': True}))
    answer('GET', '/api/v1/user', (200, {'login': 'alice'}))
    answer('POST', '/api/v1/repos/o/r/pulls', (201, _pr(900, 'pr/x/y')))

    def slow_walk(*_a: object, **_k: object) -> tuple[str, ...]:
        time.sleep(_BUDGET_S * 1.5)  # a large checkout's walk over every open head, longer than the budget
        return ()

    monkeypatch.setattr(pradmit, '_judged', slow_walk)
    Recorder.received.clear()


def test_a_long_local_walk_beside_many_open_prs_never_spends_the_write_budget(
    server: ThreadingHTTPServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """299 open PRs and a walk past the budget: the PR opens, with paged listings and fixed reads only."""
    _plant(server, tmp_path, monkeypatch)
    assert forgecli.main(_ARGV) == 0, capsys.readouterr().err
    calls = [f'{r["method"]} {r["path"]}' for r in Recorder.received]
    assert 'POST /api/v1/repos/o/r/pulls' in calls
    assert not [c for c in calls if '/pulls/' in c.split('?')[0]], f'a per-PR read: {calls}'
    pages = _OPEN // _PAGE + 1
    assert len(calls) <= 2 * pages + _FIXED, f'{len(calls)} forge calls beside {_OPEN} open PRs: {calls}'


def test_control_the_walk_on_the_verbs_clock_is_refused_before_asking(
    server: ThreadingHTTPServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """PLANTED CONTROL: the old shape -- the walk on the budget's clock -- reproduces the measured refusal."""
    _plant(server, tmp_path, monkeypatch)
    monkeypatch.setattr(forgefailure.NetworkClock, 'aside', lambda _self: contextlib.nullcontext())
    assert forgecli.main(_ARGV) == 1
    assert f'spent its {_BUDGET_S:g} s read budget before asking' in capsys.readouterr().err
    assert not [r for r in Recorder.received if r['method'] == 'POST'], 'nothing was opened'
