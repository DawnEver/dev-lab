"""A push that timed out names what it carried and its bound, and lands in first-parent chunks (measured 2026-12-05).

An aggregate branch of 73+ commits against a slow Gitea exhausted every attempt with exit 124 and no git diagnostic.
The remote here is a REAL bare repository; only the timeout is planted, as the report the first run returned.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

import pytest

from dev_lab.dev import _netverb_push, netverb
from dev_lab.dev.netverb import Attempt, Diagnosis, Report

_GIT = shutil.which('git') or 'git'


def _git(repo: Path, *argv: str) -> str:
    done = subprocess.run([_GIT, '-C', str(repo), *argv], capture_output=True, text=True, encoding='utf-8', check=True)
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key, value in {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't',
                       'GIT_COMMITTER_EMAIL': 't@x'}.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    remote, work = tmp_path / 'remote.git', tmp_path / 'work'
    subprocess.run([_GIT, 'init', '-q', '--bare', str(remote)], check=True)
    subprocess.run([_GIT, 'init', '-q', '-b', 'main', str(work)], check=True)
    _git(work, 'remote', 'add', 'origin', str(remote))
    _git(work, 'commit', '-q', '--allow-empty', '-m', 'base')
    _git(work, 'push', '-q', 'origin', 'main')
    for n in range(45):
        _git(work, 'commit', '-q', '--allow-empty', '-m', f'c{n}')
    return work


def _timed_out(argv: list[str]) -> Report:
    return Report(tuple(argv), (Attempt(1, 124, '(killed)', Diagnosis.TIMED_OUT),), 1, bound=60.0)


def test_a_push_is_parsed_and_its_range_named(repo: Path) -> None:
    push = _netverb_push.parse([_GIT, '-C', str(repo), 'push', 'origin', 'HEAD:refs/heads/main'], Path())
    assert push is not None
    assert push.dst == 'refs/heads/main'
    assert '45 commit(s)' in _netverb_push.scope(push)
    assert len(_netverb_push.chunks(push)) == 2, 'every 20th of 45 missing commits, never the last'
    assert _netverb_push.parse([_GIT, 'fetch', 'origin'], repo) is None, 'PLANTED CONTROL: not a push'
    assert _netverb_push.parse([_GIT, 'push', '--force', 'origin', 'main'], repo) is None


def test_a_timed_out_large_push_lands_in_chunks(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    argv = [_GIT, '-C', str(repo), 'push', 'origin', 'HEAD:refs/heads/main']
    push = _netverb_push.parse(argv, Path())
    assert push is not None
    args = argparse.Namespace(attempts=1, backoff=0.0, timeout=None, cwd=None)
    landed = netverb._chunked(_timed_out(argv), push, args)
    said = capsys.readouterr().err
    assert landed.ok, landed.remedy
    assert 'the push timed out carrying HEAD carrying 45 commit(s)' in said
    assert 'retrying in 2 first-parent chunk(s)' in said
    assert _git(repo, 'rev-parse', 'HEAD') == _git(repo, 'ls-remote', 'origin', 'refs/heads/main').split()[0]


def test_a_timed_out_small_push_names_its_bound_and_doors(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _git(repo, 'push', '-q', 'origin', 'HEAD~2:refs/heads/main')
    argv = [_GIT, '-C', str(repo), 'push', 'origin', 'HEAD:refs/heads/main']
    push = _netverb_push.parse(argv, Path())
    assert push is not None
    args = argparse.Namespace(attempts=1, backoff=0.0, timeout=60.0, cwd=None)
    report = netverb._chunked(_timed_out(argv), push, args)
    said = capsys.readouterr().err
    assert not report.ok
    assert '2 commit(s)' in said
    assert 'it ran with 60 s bound; pass --timeout N' in said
    assert ':refs/heads/main at intermediate first-parent commits' in said
    assert 'each attempt ran past its 60 s bound' in report.remedy


def test_a_silent_timeout_says_it_was_killed_at_its_bound() -> None:
    def _wall(argv: list[str], **kwargs: object) -> object:
        raise subprocess.TimeoutExpired(argv, float(kwargs['timeout']))  # type: ignore[arg-type]

    report = netverb.run_network_verb([_GIT, 'push', 'origin', 'main'], attempts=1, timeout=7.0, run=_wall)
    assert report.returncode == 124
    assert 'killed at its 7 s bound before it printed anything' in report.attempts[-1].output
    assert 'each attempt ran past its 7 s bound' in report.remedy


def test_a_timeout_after_partial_output_still_names_its_bound() -> None:
    """A slow box lets the command print before the kill: what it printed stays, and the bound is still named."""

    def _wall(argv: list[str], **_: object) -> object:
        raise subprocess.TimeoutExpired(argv, 1.0, output='Enumerating objects: 3', stderr='hook: waiting')

    output = (
        netverb.run_network_verb([_GIT, 'push', 'origin', 'main'], attempts=1, timeout=1.0, run=_wall)
        .attempts[-1]
        .output
    )
    assert 'Enumerating objects: 3' in output
    assert 'hook: waiting' in output
    assert 'killed at its 1 s bound' in output
