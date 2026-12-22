"""The trunk falling behind integration is an ``integration`` alarm naming what ``integrate promote`` lacks."""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from dev_lab.dev.forgealarm import INTEGRATION
from dev_lab.dev.forgework import Client
from dev_lab.dev.integrate import Promotion
from dev_lab.dev.lanepolicy import Policy
from dev_lab.dev.taskledger import LedgerUnresolvedError
from dev_lab.dev.trunkbehind import ABOUT, alarm_of, behind

_CLIENT = cast('Client', object())
_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
_GIT = shutil.which('git') or 'git'


def _git(root: Path, *args: str, when: datetime = _EPOCH) -> str:
    stamp = f'{int(when.timestamp())} +0000'
    env = os.environ | {'GIT_AUTHOR_DATE': stamp, 'GIT_COMMITTER_DATE': stamp}
    env |= {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@x', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@x'}
    done = subprocess.run(
        [_GIT, '-C', str(root), *args], capture_output=True, text=True, encoding='utf-8', check=True, env=env
    )
    return done.stdout.strip()


def _repo(tmp_path: Path, ahead: int) -> Path:
    """A repo whose ``origin/main`` is one commit and ``origin/integrate/main`` is *ahead* commits past it."""
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', 'base')
    _git(tmp_path, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    for n in range(ahead):
        _git(tmp_path, 'commit', '-q', '--allow-empty', '-m', f'c{n}', when=_EPOCH + timedelta(hours=n + 1))
    _git(tmp_path, 'update-ref', 'refs/remotes/origin/integrate/main', 'HEAD')
    return tmp_path


def _refused(_root: Path, _client: Client, _policy: Policy, _sha: str) -> Promotion:
    return Promotion('refused', 'abcdef1234567890', ('the parts stand FAIL', 'tests/windows: FAIL'))


def test_a_trunk_within_both_bounds_raises_nothing(tmp_path: Path) -> None:
    """PLANTED CONTROL: three commits ahead, the oldest three hours old, under the defaults."""
    root = _repo(tmp_path, 3)
    policy = Policy('integrate/main')
    now = _EPOCH + timedelta(hours=4)
    assert behind(root, policy, now) == (3, 3 * 3600.0)
    assert alarm_of(root, _CLIENT, policy, 'r', now=now, judge=_refused) is None


def test_too_many_commits_ahead_alarms_naming_the_missing_parts(tmp_path: Path) -> None:
    root = _repo(tmp_path, 3)
    found = alarm_of(root, _CLIENT, Policy('integrate/main', trunk_behind_max=2), 'r', now=_EPOCH, judge=_refused)
    assert found is not None
    assert (found.kind, found.about) == (INTEGRATION, ABOUT)
    assert '3 commits (bound 2)' in found.subject
    assert 'tests/windows: FAIL' in found.body, 'the parts integrate promote found missing are named'
    assert 'integrate promote --newest' in found.body, 'the door is named'


def test_an_unpromoted_commit_older_than_the_age_bound_alarms(tmp_path: Path) -> None:
    root = _repo(tmp_path, 1)
    policy = Policy('integrate/main', trunk_behind_age='2 h')
    found = alarm_of(root, _CLIENT, policy, 'r', now=_EPOCH + timedelta(hours=10), judge=_refused)
    assert found is not None
    assert 'oldest unpromoted 9 h old (bound 2 h)' in found.subject


def test_a_ledger_the_account_does_not_hold_is_said_in_the_alarm_never_raised(tmp_path: Path) -> None:
    """Measured 2026-12-22: both verification accounts crashed here every sweep, and what follows it never ran."""

    def no_ledger(*_a: object) -> Promotion:
        msg = 'the task ledger is not a git clone'
        raise LedgerUnresolvedError(msg)

    root = _repo(tmp_path, ahead=3)
    found = alarm_of(root, _CLIENT, Policy('integrate/main', trunk_behind_max=2), 'r', now=_EPOCH, judge=no_ledger)
    assert found is not None
    assert 'could not decide: the task ledger is not a git clone' in found.body


def test_a_trunk_at_integration_never_alarms_however_old(tmp_path: Path) -> None:
    root = _repo(tmp_path, 0)
    policy = Policy('integrate/main', trunk_behind_max=0, trunk_behind_age='1 s')
    assert alarm_of(root, _CLIENT, policy, 'r', now=_EPOCH + timedelta(days=30), judge=_refused) is None
