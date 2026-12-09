"""A single-account verb ends a transport failure as ONE line: verb, account, cause, door -- no traceback."""

from __future__ import annotations

import importlib
import subprocess

import pytest
from lab_commons.hpc.cluster import Unreachable

from dev_lab.dev import hpcaccount
from dev_lab.dev.sshholdwire import HoldRefused

#: verb -> (module, function) the dispatcher calls for it.
ACCOUNT_VERBS = {
    'look': ('look', 'main'),
    'forget': ('forget', 'main'),
    'keys': ('keys', 'main'),
    'credential': ('credential', 'main'),
    'archive-clean': ('archive', 'main'),
    'salvage': ('salvage', 'main'),
    'reclaim-foreign': ('reclaim', 'main'),
    'storage-check': ('storagecheck', 'main'),
    'retention': ('storage', 'main'),
    'tick-status': ('tickstop', 'main_status'),
    'tick-stop': ('tickstop', 'main_stop'),
    'prep-retry': ('prepretry', 'main'),
    'drift': ('drift', 'main'),
    'ci-pause': ('cipause', 'main_pause'),
    'ci-resume': ('cipause', 'main_resume'),
    'deploy': ('deploy', 'main'),
}
FAILURES = {
    'unreachable': (Unreachable('no login host of alice answered'), 'no login host of alice answered; retry later'),
    'timeout': (subprocess.TimeoutExpired(['ssh'], 300), 'did not answer within 300 s; retry later'),
    'hold': (HoldRefused('no warm SSH hold: open it first'), 'no warm SSH hold: open it first'),
    'ssh-missing': (FileNotFoundError(2, 'No such file', 'ssh'), 'check that ssh runs on this machine'),
}


@pytest.mark.parametrize('failure', sorted(FAILURES))
@pytest.mark.parametrize('verb', sorted(ACCOUNT_VERBS))
def test_a_transport_failure_is_one_refusal_line(
    verb: str, failure: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    error, door = FAILURES[failure]

    def fail(_rest: list[str]) -> int:
        raise error

    module, name = ACCOUNT_VERBS[verb]
    monkeypatch.setattr(importlib.import_module(f'dev_lab.dev.hpcaccount.{module}'), name, fail)

    assert hpcaccount.main([verb, '--account', 'alice']) == 2
    out = capsys.readouterr()
    lines = (out.out + out.err).strip().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f'{verb}: alice: refused -- ')
    assert door in lines[0]
    assert 'Traceback' not in out.err


def test_a_verb_bug_still_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only transport failures are named; a programming error keeps its traceback."""

    def broken(_rest: list[str]) -> int:
        msg = 'bug'
        raise KeyError(msg)

    monkeypatch.setattr(importlib.import_module('dev_lab.dev.hpcaccount.keys'), 'main', broken)
    with pytest.raises(KeyError):
        hpcaccount.main(['keys', '--account', 'alice'])
