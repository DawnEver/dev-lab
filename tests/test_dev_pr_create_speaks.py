"""``forge pr create`` either prints the PR it opened or exits non-zero naming why: exit 0 with no PR is impossible.

Measured 2026-12-01 (a consumer on Gitea, kit at 453b381d): ``forge pr create --ready`` exited 0 with NO output and
opened nothing. A ``SystemExit(0)`` from any step under the verb passed through every wrapper to the shell unsaid.
The whole route is driven here (``forgecli.main``) against a Gitea-shaped loopback server.
"""

from __future__ import annotations

import functools
import io
import sys
import threading
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from _forge_fake import Loopback, Recorder, answer, credential_env, make_repo, run_git, serve

from dev_lab.dev import forgecli, forgedeadline, forgeissuepr, pradmit

_ARGV = ['pr', 'create', '--ready', '--head', 'pr/x/y', '--base', 'integrate/main', '--title', 't', '--body', 'b']
_PR = {
    'number': 9,
    'title': 't',
    'state': 'open',
    'body': 'b',
    'html_url': 'https://gitea.example.org/o/r/pulls/9',
    'user': {'login': 'alice'},
    'head': {'ref': 'pr/x/y'},
    'base': {'ref': 'integrate/main'},
}


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    """The Gitea-shaped recorder."""
    yield from serve()


def _gitea(server: ThreadingHTTPServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = make_repo(tmp_path, 'https://gitea.example.org/o/r.git', branch='pr/x/y')
    run_git(repo, 'commit', '-q', '--allow-empty', '-m', 'a')
    for ref in ('integrate/main', 'pr/x/y'):
        run_git(repo, 'update-ref', f'refs/remotes/origin/{ref}', 'HEAD')
    monkeypatch.chdir(repo)
    planted = functools.partial(
        forgeissuepr.issue_and_pr, cwd=repo, env=credential_env(tmp_path), transport=Loopback(server)
    )
    monkeypatch.setattr(forgeissuepr, 'issue_and_pr', planted)
    answer('GET', '/api/v1/repos/o/r', (200, {'private': True}))
    answer('GET', '/api/v1/repos/o/r/pulls', (200, []))
    answer('GET', '/api/v1/user', (200, {'login': 'alice'}))
    answer('POST', '/api/v1/repos/o/r/pulls', (201, _PR))


def test_a_silent_exit_zero_under_pr_create_is_a_named_refusal(
    server: ThreadingHTTPServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """PLANTED CONTROL: the same route with no planted exit opens #9, prints it and exits 0."""
    _gitea(server, tmp_path, monkeypatch)
    assert forgecli.main(_ARGV) == 0
    said = capsys.readouterr()
    assert '#9 [open] pr/x/y -> integrate/main' in said.out, 'CONTROL: an opened PR is printed'

    def silent(*_a: object, **_k: object) -> tuple[str, ...]:
        raise SystemExit(0)

    monkeypatch.setattr(pradmit, 'create_advice', silent)
    Recorder.received.clear()
    assert forgecli.main(_ARGV) == 1
    said = capsys.readouterr()
    assert 'pr create REFUSED -- no PR was opened from pr/x/y into integrate/main' in said.err
    assert 'ended it with exit 0' in said.err
    assert not [r for r in Recorder.received if r['method'] == 'POST'], 'nothing was opened'


def test_a_nonzero_exit_under_another_verb_is_raised_as_it_was(
    server: ThreadingHTTPServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only ``pr create`` converts an exit; a ``pr view`` stopped by ``SystemExit(3)`` still exits 3."""
    _gitea(server, tmp_path, monkeypatch)

    def ends(*_a: object, **_k: object) -> None:
        raise SystemExit(3)

    monkeypatch.setattr(forgeissuepr, '_show', ends)
    answer('GET', '/api/v1/repos/o/r/pulls/9', (200, _PR))
    with pytest.raises(SystemExit) as stopped:
        forgecli.main(['pr', 'view', '9'])
    assert stopped.value.code == 3


def test_the_deadline_flushes_stdout_before_it_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    """``os._exit`` drops buffered stdout (an opened PR's line); the deadline flushes it first, then stops with 1."""
    events: list[str] = []

    class Out(io.StringIO):
        def flush(self) -> None:
            events.append('flush')

    monkeypatch.setattr(sys, 'stdout', Out())
    stopped = threading.Event()

    def stop(code: int) -> None:
        events.append(f'stop {code}')
        stopped.set()

    # The verb blocks until the deadline has STOPPED it (os._exit never returns), so no scheduler delay can let the
    # verb finish first and cancel the timer, nor the assert read the events before stop is recorded.
    forgedeadline.bounded(lambda: int(stopped.wait(60)), ['pr', 'create'], deadline_s=0.05, stop=stop)
    assert stopped.is_set(), 'the deadline fired and stopped the verb'
    assert events[-2:] == ['flush', 'stop 1']
