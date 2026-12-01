"""FORGE-GIT-TIMEOUT: a git subprocess timing out under a forge verb is a named diagnosis after a bounded retry.

Measured 2026-11-30 (v1 #442 item 4): ``forge pr create`` died on ``subprocess.TimeoutExpired`` from
``git merge-base --is-ancestor`` and from ``git credential fill`` -- a traceback, no cause, no door.
"""

from __future__ import annotations

import subprocess

import pytest

from dev_lab.dev import forgecli, forgegittimeout


def _timeout(argv: list[str]) -> subprocess.TimeoutExpired:
    return subprocess.TimeoutExpired(argv, 30)


def test_a_transient_git_timeout_is_retried_and_recovers() -> None:
    calls: list[int] = []

    def verb() -> int:
        calls.append(1)
        if len(calls) < 2:
            raise _timeout(['git', 'credential', 'fill'])
        return 0

    assert forgegittimeout.bounded(verb, pause=lambda _s: None) == 0
    assert len(calls) == 2


def test_a_persistent_git_timeout_is_a_named_diagnosis_not_a_traceback(capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[int] = []

    def verb() -> int:
        calls.append(1)
        raise _timeout(['git', 'merge-base', '--is-ancestor', 'a', 'b'])

    assert forgegittimeout.bounded(verb, pause=lambda _s: None) == 1
    assert len(calls) == forgegittimeout.ATTEMPTS
    said = capsys.readouterr().err
    assert 'FORGE-GIT-TIMEOUT' in said
    assert 'git merge-base --is-ancestor a b timed out after 30 s' in said
    assert f'{forgegittimeout.ATTEMPTS} attempts' in said
    assert 'netverb' in said, 'the diagnosis names its door'


def test_a_timeout_of_another_program_is_not_this_wall() -> None:
    def verb() -> int:
        raise _timeout(['cargo', 'build'])

    with pytest.raises(subprocess.TimeoutExpired):
        forgegittimeout.bounded(verb, pause=lambda _s: None)


def test_every_forge_verb_runs_under_the_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    def route(_args: list[str]) -> int:
        raise _timeout(['git', 'credential', 'fill'])

    monkeypatch.setattr(forgecli, '_route', route)
    monkeypatch.setattr(forgegittimeout, 'PAUSE_S', 0.0)
    assert forgecli.main(['pr', 'create', '--title', 't']) == 1
